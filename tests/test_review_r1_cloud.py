"""Review round 1 (Snapmaker Cloud and the page): sign-out ends the cloud session, a refused broker certificate is
fetched again, Print and Send through the print bridge and the printer agent reach the account's U1, cancelled
uploads never start, the console reads printer replies over the cloud, the camera and screen cards say they are
LAN-only, and the page's links open in the system browser. Fakes only: no printer, no Snapmaker Cloud, no AWS."""

import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import cloudlink  # noqa: E402
import extended  # noqa: E402
import fakes  # noqa: E402
import mqtt  # noqa: E402
import service  # noqa: E402
import snapcloud  # noqa: E402
import snapid  # noqa: E402
from moonraker import PrinterError, UploadCancelled  # noqa: E402
from test_cloudlink import SN, Broker, FakeAccount  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402

CLOUD = {"snapmaker_cloud": True, "cloud_printer": {"sn": SN, "id": "42", "name": "Shop"}}


class FakeMqtt:
    """mqtt.Client stand-in: connect() raises `fail` once (then works); publish can end the session."""

    def __init__(self, owner, host, port, client_id, ssl_context=None, keepalive=60, timeout=10, on_message=None,
                 on_close=None):
        self.owner, self.on_close, self.connected = owner, on_close, False

    def connect(self):
        if self.owner.fail:
            fail, self.owner.fail = self.owner.fail, None
            raise fail
        self.connected = True

    def subscribe(self, topic):
        pass

    def publish(self, topic, payload):
        if self.owner.drop_on_publish:
            self.connected = False
            threading.Thread(target=self.on_close, args=("connection lost",), daemon=True).start()

    def close(self):
        self.connected = False


class LinkSessionTests(unittest.TestCase):
    def setUp(self):
        self.fail, self.drop_on_publish = None, False
        self.account = FakeAccount({"endpoint": "broker.example.com", "port": 8883, "cert": "c", "key": "k",
                                    "client_id": "user-77"})
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.link = cloudlink.Link(self.account, SN, folder, client_factory=lambda *a, **kw: FakeMqtt(self, *a, **kw))
        self.addCleanup(self.link.close)
        for name in ("_context", ):
            patch = mock.patch.object(cloudlink.Link, name, lambda link, cert: None)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(cloudlink, "ask_host_wide", lambda url: None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_closed_link_never_logs_in_again_and_drops_its_certificate(self):
        self.link._ensure()
        self.link.close()
        self.assertIsNone(self.link._cert)
        with self.assertRaises(snapid.SignedOut):
            self.link.call("printer.info")
        self.assertEqual(self.account.cert_calls, 1)

    def test_a_signed_out_account_stops_a_connected_link(self):
        self.link._ensure()
        self.account.signed_in = False
        with self.assertRaises(snapid.SignedOut):
            self.link.call("printer.info")
        self.account.signed_in, self.account.email = True, "someone@example.com"   # another account signed in
        with self.assertRaises(snapid.SignedOut):
            self.link.call("printer.info")

    def test_a_certificate_refused_in_the_tls_login_is_fetched_again(self):
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            for _ in range(2):   # twice in a row: a refusal, not the network
                self.fail = mqtt.MqttError(mqtt.CLOSED_IN_LOGIN, mqtt.TLS_REFUSED)
                with self.assertRaises(PrinterError):
                    self.link._ensure()
                clock[0] += cloudlink.RETRY_MAX
            self.link._ensure()
        self.assertEqual(self.account.cert_calls, 2)

    def test_one_reset_tls_login_keeps_the_certificate(self):
        self.fail = mqtt.MqttError(mqtt.CLOSED_IN_LOGIN, mqtt.TLS_REFUSED)
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            with self.assertRaises(PrinterError):
                self.link._ensure()
            clock[0] += cloudlink.RETRY_MAX
            self.link._ensure()
        self.assertEqual(self.account.cert_calls, 1)

    def test_a_plain_network_failure_keeps_the_certificate(self):
        self.fail = mqtt.MqttError("no answer on the printer's MQTT port")
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            with self.assertRaises(PrinterError):
                self.link._ensure()
            clock[0] += cloudlink.RETRY_MAX
            self.link._ensure()
        self.assertEqual(self.account.cert_calls, 1)

    def test_a_call_fails_at_once_when_the_session_ends(self):
        self.drop_on_publish = True
        started = time.monotonic()
        with self.assertRaises(PrinterError) as e:
            self.link.call("printer.info", timeout=10)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn("connection lost", str(e.exception))


class KeepaliveTests(unittest.TestCase):
    def test_a_silent_broker_is_pinged_even_while_publishing(self):
        client = mqtt.Client("h", 1, "id", keepalive=60)
        sent = []
        client._send = sent.append
        now = time.monotonic()
        client._last_in, client._last_out, client._last_ping = now - 40, now, now - 40   # publishing, nothing back
        client._keepalive()
        self.assertEqual(sent, [mqtt.packet(mqtt.PINGREQ << 4, b"")])
        client._keepalive()   # pinged just now: not again yet
        self.assertEqual(len(sent), 1)


class FakeCloudPrinter:
    def __init__(self, statuses):
        self.statuses, self.calls, self.sn = iter(statuses), [], SN
        self.account = FakeAccount({})
        self.identity = self.account.identity
        self.transfer = threading.Lock()
        self.meta = lambda: {}

    def _check_account(self):
        pass   # this fixture models one stable login

    def take_pull_news(self):   # no fetch notices: the status and the file tell
        return None

    def call(self, method, params=None, timeout=None):
        self.calls.append(method)
        if method == "server.files.get_status":
            return next(self.statuses)
        if method == "server.files.pull":
            return {"state": "success"}
        if method == "server.files.metadata":
            return self.meta()
        return {}


class CloudUploadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, "part.gcode")
        with open(self.path, "wb") as f:
            f.write(b"G28\n")

    def cloud(self, statuses):
        link = FakeCloudPrinter(statuses)
        return cloudlink.Cloud(link, "42"), link

    def test_a_failed_fetch_is_never_taken_for_a_finished_one(self):
        cloud, link = self.cloud([{"state": "downloading"}, {"state": "failed", "message": "checksum mismatch"}])
        with mock.patch.object(cloudlink, "PULL_POLL", 0.01), self.assertRaises(PrinterError) as e:
            cloud.upload(self.path, "part.gcode")
        self.assertIn("checksum mismatch", str(e.exception))
        after_pull = link.calls[link.calls.index("server.files.pull"):]
        self.assertNotIn("server.files.metadata", after_pull, "a failed fetch's file is never looked at as done")

    def test_cancelled_once_the_u1_has_it(self):
        cloud, link = self.cloud([{"state": "idle"}])
        with self.assertRaises(UploadCancelled):
            cloud.upload(self.path, "part.gcode", cancelled=lambda: True)

    def test_cancelled_while_the_u1_fetches_it(self):
        cloud, link = self.cloud([{"state": "downloading"}])
        with self.assertRaises(UploadCancelled):
            cloud.upload(self.path, "part.gcode", cancelled=lambda: "server.files.pull" in link.calls)
        self.assertIn("server.files.cancel_pull", link.calls)

    def test_how_an_earlier_fetch_ended_is_not_this_ones_failure(self):
        cloud, link = self.cloud([{"state": "cancelled"}, {"state": "downloading"}, {"state": "idle"}])
        link.meta = lambda: {"size": 4, "modified": link.calls.count("server.files.get_status")}   # written by this fetch
        with mock.patch.object(cloudlink, "PULL_POLL", 0.01):
            self.assertEqual(cloud.upload(self.path, "part.gcode")["item"]["path"], "1234_part.gcode")


class ServiceOverCloudTests(unittest.TestCase):
    def test_a_ledger_job_of_the_cloud_printer_gets_the_cloud_client(self):
        with mock.patch.object(cloudlink, "current", lambda: "the cloud client"):
            self.assertEqual(service.connect("http://" + snapcloud.HOST), "the cloud client")
            self.assertEqual(service.connect(snapcloud.HOST), "the cloud client")

    def test_console_replies_come_over_json_rpc(self):
        calls = []

        class Remote:
            remote = True

            def ws_call(self, method, params=None, timeout=None):
                calls.append((method, params))
                return {"gcode_store": [{"message": "ok", "time": 1.0}]}

            def request(self, *a, **kw):
                raise AssertionError("no HTTP through Snapmaker Cloud")
        self.assertEqual(service.Service._gcode_store(Remote(), 5), [{"message": "ok", "time": 1.0}])
        self.assertEqual(calls, [("server.gcode_store", {"count": 5})])

    def test_the_firmware_api_is_not_asked_through_the_cloud(self):
        class Remote:
            remote = True

            def raw(self, *a, **kw):
                raise AssertionError("the U1's web server is LAN-only")
        self.assertEqual(extended.Extended(Remote()).probe(), (None, True))


class PluginCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pathlib
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))


class CloudPrintSetupTests(PluginCase):
    """Print / Send with Snapmaker Cloud on: the print setup sets up the account's U1 and leaves no LAN route."""

    def setUp(self):
        self.fake = fakes.FakePrinter()   # stands for the U1 behind the cloud
        self.addCleanup(self.fake.close)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        with open(self.path, "w", newline="") as f:
            f.write(SAMPLE)
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1",
                                               "slicing_pipeline_plugin": '"U1 print setup"'})
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["log"] = lambda *a: None
        self.ns["bridge"].DEFAULT_PORT = 0
        self.cap = self.ns["U1PrintSetup"]()
        self.store = self.ns["get_store"](self.cap)
        self.store.update({**CLOUD, "print_dialog": False, "spoolman_url": "http://spoolman.test:7912"})
        self.ns["sync_bridge"]()
        self.port, self.key = self.ns["_bridge"].port, self.ns["bridge_key"]()
        self.client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        self.client.hostname, self.client.remote = "Shop", True
        self.client.device_id = "42"
        self.client.link = types.SimpleNamespace(sn=SN, since=12, identity=("global", "user@example.invalid", 12))

    def run_setup(self):
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": "127.0.0.1:%d" % self.port,
                                                            "printhost_apikey": self.key}.get(k, ""))
        return self.cap.execute(ctx)

    def test_the_print_setup_uses_the_cloud_printer_and_no_lan_route(self):
        from test_no_agent_mode import post
        with mock.patch("u1control.cloud_client", lambda cfg: self.client):
            result = self.run_setup()
            self.assertEqual(result.status, "success", result.message)
            self.assertEqual(self.fake.scripts, [])
            with open(self.path) as f:   # the account's U1 by an opaque id (U1-056), never a LAN address or its serial
                text = f.read()
            target = self.ns["cloud_route"](self.client)
            self.assertEqual(text.splitlines()[-2], self.ns["bridge"].route_line(target, self.key, snapcloud.HOST + "/"))
            self.assertNotIn("user@example.invalid", text)
            self.assertNotIn(SN, text)
            with open(self.path, "rb") as f:
                self.assertEqual(post(self.port, self.key, f.read(), True)[0], 201)
        self.assertIn("SET_PRINT_EXTRUDER_MAP", " ".join(self.fake.scripts))
        self.assertEqual([step for step, _ in self.fake.order], ["upload", "gcode", "start"])
        self.assertEqual(self.fake.started, ["part.gcode"])
        job, = self.ns["service"]().ledger.jobs.values()
        self.assertEqual(job.host, self.ns["usage"].printer_ident(snapcloud.HOST + "/" + SN))   # its own, by serial

    def test_signed_out_says_so_before_anything_is_sent(self):
        with mock.patch("u1control.cloud_client", lambda cfg: None):
            result = self.run_setup()
        self.assertEqual(result.status, "failure")
        self.assertIn("Signed out of Snapmaker", result.message)
        self.assertEqual((self.fake.scripts, self.fake.uploads), ([], {}))


class BridgeCloudTests(PluginCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        fakes.install_orca(storage=storage.name)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.ns["U1Control"]().register_capabilities()
        self.addCleanup(self.ns["stop_bridge"])
        self.path = os.path.join(storage.name, "job.gcode")
        with open(self.path, "w", newline="") as f:
            f.write(SAMPLE)
        self.ns["get_store"](None).update(CLOUD)
        self.client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        self.client.hostname = "Shop"

    def upload(self, cancelled):
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: self.client}):
            return self.ns["_bridge_upload"](self.path, "part.gcode", 1, True, cancelled=cancelled)

    def test_cancelled_during_the_upload_starts_nothing(self):
        self.client.upload = mock.Mock(return_value={})   # the file got there; OrcaSlicer cancelled meanwhile
        with self.assertRaises(self.ns["UploadCancelled"]):
            self.upload(lambda: True)
        self.assertEqual(self.client.upload.call_args.kwargs["cancelled"](), True)   # the upload is told too
        self.assertEqual(self.fake.started, [])

    def test_a_plain_upload_has_no_clock_only_orcaslicers_cancel(self):
        def cancelled():   # as the bridge's: its 240 s clock ran out, OrcaSlicer is still there
            return True
        cancelled.hung_up = lambda: False
        self.client.upload = mock.Mock(return_value={})
        self.upload(cancelled)
        self.assertIs(self.client.upload.call_args.kwargs["cancelled"], cancelled.hung_up)
        self.assertEqual(self.fake.started, ["part.gcode"])

    def test_the_storage_permission_being_asked_is_said(self):
        self.client.upload = mock.Mock(side_effect=PermissionError("waiting for your answer to OrcaSlicer's network "
                                                                   "permission for https://files.example.com"))
        with self.assertRaises(self.ns["bridge"].Refused) as e:
            self.upload(lambda: False)
        self.assertEqual(e.exception.status, 403)
        self.assertEqual(str(e.exception), "Allow the request OrcaSlicer shows, then send again")   # U1-052

    def test_the_clouds_own_reason_is_said(self):
        self.client.upload = mock.Mock()
        self.client.upload.side_effect = self.ns["snapid"].SignedOut(snapid.SIGNED_OUT)
        with self.assertRaises(self.ns["bridge"].Refused) as e:
            self.upload(lambda: False)
        self.assertIn("Signed out of Snapmaker", str(e.exception))


class AgentCloudTests(PluginCase):
    """OrcaSlicer's printer agent on a preset that Automagic pointed at the bridge for Snapmaker Cloud."""

    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.preset = {"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "127.0.0.1:8766"}   # the bridge
        self.orca = fakes.install_orca(preset=self.preset)
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["log"] = lambda *a: None
        self.ns["U1Control"]().register_capabilities()
        self.agent = self.ns["U1Agent"]()
        self.addCleanup(self.agent.on_unload)
        self.ns["get_store"](None).update({**CLOUD, "print_dialog": False})
        self.client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        self.client.hostname, self.client.remote = "Shop", True
        self.client.link = types.SimpleNamespace(sn=SN)   # as cloudlink.Cloud: the account's U1
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(SAMPLE)
        self.addCleanup(os.remove, self.path)

    def test_the_agent_reaches_the_cloud_printer(self):
        self.assertEqual(self.agent._announce_host(), snapcloud.HOST)
        with mock.patch("u1control.cloud_client", lambda cfg: self.client):
            conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=snapcloud.HOST)
            self.assertEqual(self.agent.connect_printer(conn), 0)
            self.assertTrue(wait_for(lambda: self.agent.view is not None))
            params = self.orca.printer_agent.PrintParams(filename=self.path, dev_ip=snapcloud.HOST, project_name="part",
                                                         ams_mapping="[0, 1]")
            self.assertEqual(self.agent.start_local_print(params, None, None), 0)
        self.assertEqual(self.fake.started, ["part.gcode"])

    def test_a_preset_with_a_lan_address_keeps_it(self):
        self.preset["print_host"] = self.fake.host
        self.assertNotEqual(self.agent._announce_host(), snapcloud.HOST)

    def test_signed_out_connects_nothing_until_a_sign_in(self):
        signed_in = []
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: self.client if signed_in else None,
                                       "AGENT_POLL": 0.05}):
            conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=snapcloud.HOST)
            self.assertEqual(self.agent.connect_printer(conn), 0)   # waits for a sign-in: never the LAN U1 instead
            self.assertIsNone(self.agent.client)
            time.sleep(0.3)
            self.assertIsNone(self.agent.view)
            signed_in.append(True)
            self.assertTrue(wait_for(lambda: self.agent.view is not None))
        self.assertIs(self.agent.client, self.client)


class PagePluginTests(PluginCase):
    def setUp(self):
        fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["log"] = lambda *a: None
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = self.ns["get_store"](self.page)

    def reply(self, rid):
        self.assertTrue(wait_for(lambda: any(m.get("id") == rid for m in self.posted if m.get("type") == "reply")))
        return next(m for m in self.posted if m.get("type") == "reply" and m.get("id") == rid)

    def test_links_open_in_the_system_browser_and_only_ours(self):
        opened = []
        with mock.patch("u1control._open_in_browser", opened.append):
            self.page.on_message({"type": "open_url", "id": 1, "url": "https://github.com/bloodf/u1control/issues"})
            self.assertEqual(self.reply(1)["result"], {"opened": True})
            for i, bad in enumerate(("https://evil.example.com/", "javascript:alert(1)", "file:///etc/passwd",
                                     "https://github.com/a b", "https://github.com/\"x", 42), 2):
                self.page.on_message({"type": "open_url", "id": i, "url": bad})
                self.assertEqual(self.reply(i)["result"], {"opened": False})
        self.assertEqual(opened, ["https://github.com/bloodf/u1control/issues"])

    def test_a_browser_that_does_not_start_is_said(self):
        with mock.patch("u1control._open_in_browser", mock.Mock(side_effect=PermissionError("denied"))):
            self.page.on_message({"type": "open_url", "id": 1, "url": "https://github.com/bloodf/spooler"})
        self.assertEqual(self.reply(1)["result"], {"opened": False})

    def test_a_new_language_sends_its_texts_again(self):
        self.page.on_message({"type": "ui_language", "value": "de"})
        configs = [m for m in self.posted if m.get("type") == "config"]
        self.assertTrue(configs, self.posted)
        self.assertNotEqual(configs[-1]["settings"]["cloud_text"]["title"], "")

    def test_sign_out_ends_the_session_off_the_ui_thread_and_the_tab_says_hello_again(self):
        account = self.ns["cloud_account"]()
        gate = threading.Event()
        real = account.sign_out

        def slow_sign_out():   # a token refresh holds the account meanwhile
            gate.wait(5)
            real()
        account.sign_out = slow_sign_out
        configured = []
        with mock.patch.object(self.ns["cloudlink"], "configure", lambda *a, **kw: configured.append(a)):
            started = time.monotonic()
            self.page.on_message({"type": "cloud_sign_out", "id": 3})
            self.assertLess(time.monotonic() - started, 1.0)
            self.assertEqual(configured, [(None, None, "")])   # the session ends at once
            gate.set()
            self.reply(3)
        self.assertTrue(wait_for(lambda: {"type": "selection_changed"} in self.posted))


class GuideTests(unittest.TestCase):
    def test_a_u1_picked_in_the_guide_is_used_on_the_lan(self):
        import guide
        saved = []
        store = types.SimpleNamespace(update=saved.append, effective=lambda: {})
        actions = guide.actions(lambda: store, lambda: ([], None), lambda host: ([], []), lambda: [])
        actions["use_printer"]({"typed": "192.168.1.50"})
        self.assertEqual(saved[-1]["snapmaker_cloud"], False)


if __name__ == "__main__":
    unittest.main()
