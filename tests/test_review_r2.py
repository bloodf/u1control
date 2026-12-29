"""Review round 2 (Snapmaker Cloud end to end): a cloud print stays with the U1 it was set up for, filament use follows
the name the cloud stored the file under, the printer's own Spoolman is asked over JSON-RPC, cancels reach the storage
upload, the agent follows sign-in / sign-out / another printer, sign-in survives a broken or busy answer, and the
broker session ends with the plugin. Fakes only: no printer, no Snapmaker Cloud, no AWS."""

import errno
import http.client
import io
import os
import sys
import tempfile
import time
import types
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import agent  # noqa: E402
import cloudlink  # noqa: E402
import fakes  # noqa: E402
import mqtt  # noqa: E402
import snapcloud  # noqa: E402
import snapid  # noqa: E402
import spoolman as sm  # noqa: E402
import usage  # noqa: E402
from moonraker import PrinterError, UploadCancelled  # noqa: E402
from test_review_r1_cloud import CLOUD, SN, FakeCloudPrinter, FakeAccount, PluginCase  # noqa: E402
from test_snapid import Base as SnapidBase, token_answer  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402


class SnapidTests(SnapidBase):
    def test_a_broken_answer_is_no_answer(self):
        self.signed_in()
        self.server.on("/api/user/device/list", (http.client.IncompleteRead(b"{"), None))
        with self.assertRaises(snapid.Unreachable):
            self.account.devices()

    def test_orcaslicers_network_permission_comes_through(self):
        self.signed_in()
        self.server.on("/api/user/device/list", (urllib.error.URLError(PermissionError("not allowed yet")), None))
        with self.assertRaises(PermissionError):
            self.account.devices()

    def test_a_busy_refresh_inside_a_200_keeps_the_account(self):
        self.signed_in()
        self.now[0] += 7200   # the token ran out: refreshed first
        for code in (429, 503):
            self.server.routes.clear()
            self.server.on("/api/oauth2/token", (200, {"code": code, "msg": "busy"}))
            with self.assertRaises(snapid.Unreachable):
                self.account.devices()
            self.assertTrue(self.account.signed_in)
            self.assertTrue(os.path.exists(self.path))

    def test_the_account_file_is_replaced_with_retries(self):
        with mock.patch.object(snapid.locks, "replace", wraps=snapid.locks.replace) as replace:
            self.signed_in()
        replace.assert_called_once()

    def test_a_sign_out_during_a_call_never_sends_the_token_elsewhere(self):
        self.server.on("/api/oauth2/token", token_answer())
        self.account.sign_in("me@example.com", "pw", region="cn")
        self.server.requests.clear()
        account = self.account

        def region(self):   # signed out between reading the token and the region
            account._data = {}
            return "global"
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        with mock.patch.object(snapid.Account, "region", property(region)):
            self.account.devices()
        self.assertTrue(self.server.requests[0]["url"].startswith("https://api.snapmaker.cn/"))

    def test_a_cancel_stops_the_storage_upload_between_blocks(self):
        self.signed_in()
        path = os.path.join(os.path.dirname(self.path), "part.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n" * 1000)
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {
            "url": "https://bucket.s3.amazonaws.com/u/part.gcode", "method": "PUT", "uploadId": "up-1"}}))
        self.server.on("/api/user/device/upload/cancel", (200, {"code": 200, "data": None}))
        cancel = []
        real_open = self.server.open

        def opening(req, timeout=None):
            if "s3" in req.full_url:
                cancel.append(True)   # OrcaSlicer cancels while the file goes up
            return real_open(req, timeout)
        self.account._open = opening   # Account keeps opener.open
        with self.assertRaises(UploadCancelled):
            self.account.upload("42", path, "part.gcode", cancelled=lambda: bool(cancel))
        paths = [r["path"] for r in self.server.requests]
        self.assertNotIn("/api/user/device/upload/completed", paths)
        self.assertIn("/api/user/device/upload/cancel", paths)


class MqttTests(unittest.TestCase):
    def client(self, error):
        client = mqtt.Client("h", 1, "id")
        sock = mock.Mock()
        sock.pending.return_value = 1
        sock.recv.side_effect = error
        client._sock = sock
        return client

    def test_a_read_timeout_is_a_partial_record(self):
        self.assertIsNone(self.client(TimeoutError("timed out"))._recv())

    def test_the_os_giving_up_ends_the_session(self):
        with self.assertRaises(OSError):
            self.client(TimeoutError(errno.ETIMEDOUT, "Operation timed out"))._recv()


class CloudUploadTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.write(fd, b"G28\n")
        os.close(fd)
        self.addCleanup(os.remove, self.path)

    def cloud(self, statuses):
        link = FakeCloudPrinter(statuses)
        return cloudlink.Cloud(link, "42"), link

    def test_cancelled_before_the_fetch_asks_the_u1_for_nothing(self):
        cloud, link = self.cloud([{"state": "idle"}])
        with self.assertRaises(UploadCancelled):
            cloud.upload(self.path, "part.gcode", cancelled=lambda: True)
        self.assertEqual(link.calls, [])

    def test_a_cancel_the_u1_cannot_be_told_is_still_a_cancel(self):
        cloud, link = self.cloud([{"state": "downloading"}])
        real = link.call

        def call(method, params=None, timeout=None):
            if method == "server.files.cancel_pull":
                raise PrinterError("the U1 didn't answer")
            return real(method, params, timeout)
        link.call = call
        with self.assertRaises(UploadCancelled):
            cloud.upload(self.path, "part.gcode", cancelled=lambda: "server.files.pull" in link.calls)

    def test_an_unknown_method_is_a_404(self):
        link = cloudlink.Link(FakeAccount({}), SN, "")
        client = types.SimpleNamespace(connected=True, publish=lambda topic, payload: link._on_message(
            SN + "/response", ('{"id": %d, "error": {"code": -32601, "message": "Method not found"}}'
                    % next(iter(link._pending))).encode()))
        link._client = client
        with self.assertRaises(PrinterError) as e:
            link.call("server.spoolman.status")
        self.assertEqual(e.exception.status, 404)


class Remote:
    remote = True

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def ws_call(self, method, params=None, timeout=None):
        self.calls.append(method)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def request(self, *a, **kw):
        raise AssertionError("no HTTP through Snapmaker Cloud")


class SpoolmanOverCloudTests(unittest.TestCase):
    def connect(self, answer):
        smc = sm.Spoolman("http://spoolman.test:7912", Remote(answer))
        smc.call = mock.Mock(return_value={})   # the direct /v1/health
        smc.connect()
        return smc

    def test_the_printers_own_spoolman_is_asked_over_json_rpc(self):
        smc = self.connect({"spoolman_connected": True, "spool_id": 3})
        self.assertEqual((smc.printer_spoolman, smc.via_moonraker), (True, False))   # its proxy is HTTP: not used

    def test_no_spoolman_component_is_a_clear_no(self):
        e = PrinterError("printer said: Method not found")
        e.status = 404
        self.assertIs(self.connect(e).printer_spoolman, False)

    def test_no_answer_stays_unknown(self):
        self.assertIsNone(self.connect(PrinterError("no answer")).printer_spoolman)


class BookingOverCloudTests(unittest.TestCase):
    def booker(self, printer_spoolman, connect_error=None):
        svc = types.SimpleNamespace(ledger=mock.Mock(), log=lambda *a: None, _notice=mock.Mock(), lock=mock.MagicMock(),
                                    target=None, client_factory=lambda host, key: Remote({}))
        svc._job_on_extended = lambda job, client: False
        smc = mock.Mock(via_moonraker=False, printer_spoolman=printer_spoolman)
        smc.connect.side_effect = connect_error
        job = types.SimpleNamespace(spoolman_url="http://spoolman.test:7912", report=True, host=snapcloud.HOST,
                                    api_key="", path="part.gcode", bindings={0: 5}, per_head={0: 3.0})
        with mock.patch.object(sm, "Spoolman", return_value=smc):
            usage.UsageMixin._book(svc, job)
        return svc, smc

    def test_unknown_waits_through_the_cloud_too(self):
        svc, smc = self.booker(None)
        svc.ledger.retry_later.assert_called_once()
        smc.use_weight.assert_not_called()

    def test_the_printers_own_spoolman_books_it(self):
        svc, smc = self.booker(True)
        svc.ledger.retry_later.assert_not_called()
        smc.use_weight.assert_not_called()


    def test_the_printers_own_spoolman_books_it_with_the_url_here_down(self):
        svc, smc = self.booker(True, sm.SpoolmanError("Spoolman at home doesn't answer"))
        svc.ledger.retry_later.assert_not_called()
        svc._notice.assert_not_called()


class LedgerRenameTests(unittest.TestCase):
    def test_the_job_waits_for_the_stored_name(self):
        ledger = usage.Ledger()
        job = usage.Job("snapmaker-cloud", "", "part.gcode", {0: 3.0}, spoolman_url="http://s", now=time.time())
        ledger.add(job)
        ledger.rename("snapmaker-cloud", "part.gcode", "1234_part.gcode")
        self.assertEqual(list(ledger.jobs), [("snapmaker-cloud", "1234_part.gcode")])
        self.assertEqual(ledger.observe("snapmaker-cloud", "printing", "1234_part.gcode"), [])
        self.assertEqual(ledger.observe("snapmaker-cloud", "complete", "1234_part.gcode")[0][1], "book")


class AgentHelperTests(unittest.TestCase):
    def test_stored_name(self):
        self.assertEqual(agent.stored_name({"item": {"path": "1234_part.gcode"}}, "part.gcode"), "1234_part.gcode")
        self.assertEqual(agent.stored_name({}, "part.gcode"), "part.gcode")

    def test_no_thumbnail_address_without_a_web_server(self):
        meta = {"thumbnails": [{"relative_path": ".thumbs/part.png", "width": 300, "height": 300}]}
        self.assertEqual(agent.thumbnail_url(meta, "part.gcode", ""), "")
        self.assertTrue(agent.thumbnail_url(meta, "part.gcode", "http://u1").startswith("http://u1/server/files/"))


class BridgeTests(PluginCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        fakes.install_orca(storage=storage.name)
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["log"] = lambda *a: None
        self.ns["U1Control"]().register_capabilities()
        self.path = os.path.join(storage.name, "job.gcode")
        with open(self.path, "w", newline="") as f:
            f.write(SAMPLE)
        self.ns["get_store"](None).update(CLOUD)
        self.client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        self.client.hostname, self.client.remote = "Shop", True
        self.client.device_id = "42"
        self.client.link = types.SimpleNamespace(sn=SN, since=12, identity=("global", "user@example.invalid", 12))

    def routed(self, sn):
        link = types.SimpleNamespace(sn=sn, since=12, identity=self.client.link.identity)
        target = self.ns["cloud_route"](types.SimpleNamespace(link=link, device_id="42"))
        folder = os.path.join(self.ns["_storage"](), self.ns["JOBS_DIR"])
        text = SAMPLE + "\n" + self.ns["bridge"].route_line(target, self.ns["bridge_key"](), self.ns["CLOUD_ROUTE"])
        with open(self.path, "w", newline="") as f:
            f.write(fakes.prepared_job(self.ns["agent"], folder, text, target, self.fake.status()))

    def upload(self):
        with mock.patch("u1control.cloud_client", lambda cfg: self.client):
            return self.ns["_bridge_upload"](self.path, "part.gcode", 1, True, cancelled=lambda: False)

    def test_a_print_set_up_for_another_cloud_printer_is_refused(self):
        self.routed("OTHER-SN")
        with self.assertRaises(self.ns["bridge"].Refused) as e:
            self.upload()
        self.assertEqual(e.exception.status, 409)
        self.assertIn("Snapmaker Cloud", str(e.exception))
        self.assertEqual((self.fake.uploads, self.fake.started), ({}, []))

    def test_cloud_turned_off_since_is_refused_too(self):
        self.routed(SN)
        self.ns["get_store"](None).update({"snapmaker_cloud": False})
        with self.assertRaises(self.ns["bridge"].Refused):
            self.upload()
        self.assertEqual(self.fake.started, [])

    def test_the_printer_it_was_set_up_for_takes_it_and_its_use_follows_the_stored_name(self):
        self.routed(SN)
        svc = self.ns["service"]()
        svc.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": 3.0}],
                         host=snapcloud.host_for(SN),
                         options={"spoolman_url": "http://spoolman.test:7912", "printer_name": "Shop"})
        self.client.upload = mock.Mock(return_value={"item": {"path": "1234_part.gcode", "root": "gcodes"}})
        self.client.print_start = mock.Mock()
        self.upload()
        self.client.print_start.assert_called_once_with("part.gcode")
        self.assertEqual([j.path for j in svc.ledger.jobs.values()], ["1234_part.gcode"])


class PluginCloudTests(PluginCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.preset = {"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "127.0.0.1:8766"}   # the bridge
        self.orca = fakes.install_orca(preset=self.preset)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.ns["get_store"](None).update({**CLOUD, "print_dialog": False})
        self.client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        self.client.hostname, self.client.remote = "Shop", True
        self.client.link = types.SimpleNamespace(sn=SN)

    def test_unload_ends_the_cloud_session(self):
        for plugin in (self.ns["U1ControlPage"](), self.ns["U1Agent"]()):
            with mock.patch.object(self.ns["cloudlink"], "configure") as configure:
                plugin.on_unload()
            configure.assert_called_with(None, None, "")

    def test_a_lan_u1_on_the_bridge_stays_put(self):
        other = fakes.FakePrinter()
        self.addCleanup(other.close)
        self.ns["get_store"](None).update({"snapmaker_cloud": False, "host": self.fake.host})
        agent_ = self.ns["U1Agent"]()
        self.addCleanup(agent_.on_unload)
        with mock.patch.dict(self.ns, {"AGENT_POLL": 0.05}):
            conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host="127.0.0.1:8766")
            self.assertEqual(agent_.connect_printer(conn), 0)
            self.assertTrue(wait_for(lambda: agent_.view is not None))
            first = agent_.client
            self.ns["get_store"](None).update({"host": other.host})   # another U1 picked for a print
            time.sleep(0.4)
        self.assertIs(agent_.client, first)
        self.assertEqual(agent_.host, self.ns["host_of"](self.fake.host))

    def test_the_scripts_reach_the_cloud_printer(self):
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: self.client}):
            self.assertIs(self.ns["_selected_u1"](), self.client)
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: None}), self.assertRaises(ValueError) as e:
            self.ns["_selected_u1"]()
        self.assertIn("Signed out of Snapmaker", str(e.exception))

    def test_the_agent_follows_another_session_and_cloud_turned_off(self):
        agent_ = self.ns["U1Agent"]()
        self.addCleanup(agent_.on_unload)
        current = [self.client]
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: current[0] if cfg.get("snapmaker_cloud") else None,
                                       "AGENT_POLL": 0.05}):
            conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=snapcloud.HOST)
            self.assertEqual(agent_.connect_printer(conn), 0)
            self.assertTrue(wait_for(lambda: agent_.view is not None))
            again = self.ns["Moonraker"](self.fake.host, "", timeout=10)   # signed in again: a new session
            again.hostname, again.remote, again.link = "Shop", True, types.SimpleNamespace(sn=SN)
            current[0] = again
            self.assertTrue(wait_for(lambda: agent_.client is again))
            self.ns["get_store"](None).update({"snapmaker_cloud": False, "host": self.fake.host})
            self.assertTrue(wait_for(lambda: getattr(agent_.client, "remote", False) is not True
                                     and agent_.client is not None))
            self.assertEqual(agent_.host, self.ns["host_of"](self.fake.host))


if __name__ == "__main__":
    unittest.main()
