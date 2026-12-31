"""Snapmaker Cloud through Snapmaker Orca's local connection (read-only). A fake of that connection on loopback,
with answers shaped as Snapmaker Orca's own parsers read them (GatewayProtocol.cpp parse_health, GatewayAccount.cpp,
GatewayDevice.cpp: /api/health, /api/account, /api/cache/all). Nothing here reaches Snapmaker or a printer."""

import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
import snapcloud  # noqa: E402
import u1  # noqa: E402
from unittest import mock  # noqa: E402

import settings  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402

TOKEN = "eyJsecret.token.value"


def objects():
    """The U1's Moonraker objects as the connection's /api/cache/all carries them (data.objects)."""
    fake = type("F", (), {"state": "printing", "task": fakes.task_config(), "tags": {}, "extra": {
        "virtual_sdcard": {"progress": 0.31}, "machine_state_manager": {"main_state": "PRINTING"}}})()
    return fakes.FakePrinter.status(fake)


class FakeGateway:
    """Snapmaker Orca's local connection: health, account, the selected printer."""

    def __init__(self):
        self.health = {"status": "ok", "components": {"ipc_server": "ok", "web_server": "ok"}, "cli_version": "1.11.1",
                       "server_url": {"base_url": "http://127.0.0.1:0", "device_control": "/device"},
                       "device_connected": True, "sn": "U1SN0001"}
        self.account = {"is_login": True, "userid": "42", "nickname": "Maker", "token": TOKEN}
        self.device = {"data": {"identity": {"name": "Workshop U1", "productName": "Snapmaker U1"},
                                "info": {"product": {"machine_type": "Snapmaker U1", "nozzle_diameter": [0.4] * 4}},
                                "objects": objects()}}
        self.paths, self.methods = [], []
        self.fail = {}   # path -> an HTTP error code, or "cut" (the answer stops halfway)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.paths.append(self.path)
                fail = fake.fail.get(self.path)
                if fail == "cut":   # says 1000 bytes, sends a few, hangs up: http.client.IncompleteRead
                    self.send_response(200)
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.write(b'{"data"')
                    self.close_connection = True
                    return
                if fail:
                    self.send_error(fail)
                    return
                body = {"/api/health": fake.health, "/api/account": fake.account,
                        "/api/cache/all": fake.device}.get(self.path)
                if body is None:
                    self.send_error(404)
                else:
                    self._send(body)

            def do_POST(self):
                fake.methods.append(("POST", self.path))
                self.send_error(404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class GatewayCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGateway()
        self.addCleanup(self.fake.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = tmp.name
        self.lock = os.path.join(self.data, "snapmaker_control", "data", "snapmaker_control.lock")
        self.write_lock({"pid": 4242, "port": self.fake.port, "mode": "orca", "state": "serving"})

    def write_lock(self, value):
        os.makedirs(os.path.dirname(self.lock), exist_ok=True)
        with open(self.lock, "w") as f:
            f.write(value if isinstance(value, str) else json.dumps(value))

    def gateway(self):
        return snapcloud.Gateway(data_dirs=[self.data])


class GatewayTests(GatewayCase):
    # ---- the four states

    def test_connected_reads_the_selected_printer(self):
        state = self.gateway().state()
        self.assertEqual(state, {"state": "connected", "name": "Workshop U1", "sn": "U1SN0001", "version": "1.11.1"})

    def test_not_running(self):
        os.remove(self.lock)
        self.assertEqual(self.gateway().state()["state"], "not_running")
        for lock in ({"pid": 1, "port": self.fake.port, "mode": "standalone", "state": "serving"},
                     {"pid": 1, "port": self.fake.port, "mode": "orca", "state": "starting"},
                     {"pid": 1, "port": 0, "mode": "orca", "state": "serving"},
                     {"pid": 1, "port": "80", "mode": "orca", "state": "serving"},
                     {"pid": 1, "port": True, "mode": "orca", "state": "serving"}, "not json", "[1]"):
            with self.subTest(lock=lock):
                self.write_lock(lock)
                self.assertEqual(self.gateway().state()["state"], "not_running")
        self.write_lock({"pid": 1, "port": self.fake.port, "mode": "orca", "state": "serving"})
        self.fake.close()
        self.assertEqual(self.gateway().state()["state"], "not_running")

    def test_signed_out(self):
        for account in ({"is_login": False}, {"status": "offline"}, {"code": 401, "data": {}}):
            with self.subTest(account=account):
                self.fake.account = account
                self.assertEqual(self.gateway().state()["state"], "signed_out")
        self.fake.account = {"code": 200, "data": {"accessToken": TOKEN, "userid": 42}}   # older builds: wrapped
        self.assertEqual(self.gateway().state()["state"], "connected")

    def test_no_printer_selected(self):
        self.fake.health = {**self.fake.health, "device_connected": False}
        self.assertEqual(self.gateway().state()["state"], "no_printer")
        self.fake.health = {**self.fake.health, "device_connected": True}
        self.fake.device = {"data": {"identity": {}, "objects": objects()}}
        self.assertEqual(self.gateway().state()["state"], "no_printer")   # not a U1 (no machine type): not used
        self.fake.device = {"data": {"identity": {"productName": "Snapmaker J1"}, "objects": objects()}}
        self.assertEqual(self.gateway().state()["state"], "no_printer")

    def test_unhealthy_is_not_running(self):
        self.fake.health = {**self.fake.health, "components": {"ipc_server": "starting", "web_server": "ok"}}
        self.assertEqual(self.gateway().state()["state"], "not_running")

    # ---- status for the tab

    def test_query_answers_from_the_printer_objects(self):
        gw = self.gateway()
        status = gw.query(u1.STATUS_OBJECTS)
        view = u1.summarize(status)
        self.assertEqual((view["state"], view["progress"], view["file_progress"]), ("printing", 0.3, 0.31))
        self.assertEqual(set(status) - set(u1.STATUS_OBJECTS), set())   # only what was asked for
        self.assertEqual(gw.query({"heater_bed": ["target"]}), {"heater_bed": {"target": 60}})
        self.assertEqual(gw.info()["hostname"], "Workshop U1")

    def test_query_says_why_there_is_nothing(self):
        os.remove(self.lock)
        with self.assertRaisesRegex(PrinterError, "Snapmaker Orca isn't running"):
            self.gateway().query(u1.STATUS_OBJECTS)
        self.write_lock({"pid": 1, "port": self.fake.port, "mode": "orca", "state": "serving"})
        self.fake.account = {"is_login": False}
        with self.assertRaisesRegex(PrinterError, "Sign in"):
            self.gateway().query(u1.STATUS_OBJECTS)

    # ---- read-only

    def test_everything_else_is_refused_and_nothing_is_sent(self):
        gw = self.gateway()
        calls = [lambda: gw.gcode("M104 S200"), lambda: gw.pause(), lambda: gw.resume(), lambda: gw.cancel(),
                 lambda: gw.print_start("a.gcode"), lambda: gw.upload("/tmp/a.gcode", "a.gcode"),
                 lambda: gw.request("POST", "/printer/print/pause"), lambda: gw.raw("GET", "/x"),
                 lambda: gw.metadata("a.gcode"), lambda: gw.gcode_commands(), lambda: gw.ws_call("camera.start_monitor", {}),
                 lambda: gw.delete_file("gcodes/a.gcode"), lambda: gw.file_list("gcodes")]
        for call in calls:
            with self.subTest(call=call):
                with self.assertRaisesRegex(PrinterError, "Not available through Snapmaker Orca's connection") as e:
                    call()
                self.assertIsInstance(e.exception, snapcloud.ReadOnly)
                self.assertEqual(e.exception.status, 405)
        self.assertEqual(self.fake.methods, [])

    def test_the_token_is_never_kept_or_shown(self):
        gw = self.gateway()
        state = gw.state()
        self.assertNotIn(TOKEN, json.dumps(state))
        self.assertNotIn(TOKEN, repr(vars(gw)))
        self.assertNotIn(TOKEN, json.dumps(gw.info()))

    def test_lock_paths_per_system(self):
        self.assertEqual(snapcloud.data_dirs("darwin", {"HOME": "/h"}),
                         ["/h/Library/Application Support/Snapmaker_Orca"])
        self.assertEqual(snapcloud.data_dirs("win32", {"APPDATA": r"C:\h\AppData\Roaming"}),
                         [r"C:\h\AppData\Roaming\Snapmaker_Orca"])
        self.assertEqual(snapcloud.data_dirs("linux", {"HOME": "/h"}), ["/h/.config/Snapmaker_Orca"])
        self.assertEqual(snapcloud.data_dirs("linux", {"HOME": "/h", "XDG_CONFIG_HOME": "/x"}), ["/x/Snapmaker_Orca"])


class Clock:
    """snapcloud's clock, moved by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ReliabilityTests(GatewayCase):
    """Fewer requests, and a short failure never reads as a different state."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        patch = mock.patch.object(snapcloud, "_clock", self.clock)
        patch.start()
        self.addCleanup(patch.stop)

    def count(self, path):
        return self.fake.paths.count(path)

    def test_one_snapshot_for_every_caller(self):
        gw = self.gateway()
        gw.info()
        gw.query(u1.STATUS_OBJECTS)
        gw.state()
        threads = [threading.Thread(target=gw.query, args=(u1.STATUS_OBJECTS,)) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual([self.count(p) for p in ("/api/health", "/api/account", "/api/cache/all")], [1, 1, 1])
        self.clock.now += 1.5   # older than the snapshot: read again
        gw.query(u1.STATUS_OBJECTS)
        self.assertEqual(self.count("/api/cache/all"), 2)

    def test_one_fetch_at_a_time(self):
        gw = self.gateway()
        inside, most = [0], [0]
        real = snapcloud.Gateway._fetch

        def fetch(self_):
            inside[0] += 1
            most[0] = max(most[0], inside[0])
            try:
                threading.Event().wait(0.05)
                return real(self_)
            finally:
                inside[0] -= 1

        with mock.patch.object(snapcloud.Gateway, "_fetch", fetch):
            threads = [threading.Thread(target=gw.state) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(most[0], 1)

    def test_account_checked_every_30_s_and_after_a_failure(self):
        gw = self.gateway()
        for _ in range(5):
            gw.query(u1.STATUS_OBJECTS)
            self.clock.now += 2
        self.assertEqual(self.count("/api/account"), 1)
        self.assertEqual(self.count("/api/cache/all"), 5)
        self.clock.now += 21   # 31 s after the first check
        gw.query(u1.STATUS_OBJECTS)
        self.assertEqual(self.count("/api/account"), 2)
        self.fake.fail["/api/cache/all"] = 503
        self.clock.now += 2
        gw.query(u1.STATUS_OBJECTS)   # a failure (the last answer still shown) ...
        del self.fake.fail["/api/cache/all"]
        self.clock.now += 2
        gw.query(u1.STATUS_OBJECTS)   # ... so the next read asks about the account again
        self.assertEqual(self.count("/api/account"), 3)

    def test_signed_out_is_noticed_without_waiting(self):
        gw = self.gateway()
        gw.state()
        self.fake.account = {"is_login": False}
        self.fake.health = {**self.fake.health, "device_connected": False}   # Snapmaker Orca lost the printer
        self.clock.now += 2
        self.assertEqual(gw.state()["state"], "no_printer")
        self.fake.health = {**self.fake.health, "device_connected": True}
        self.clock.now += 2
        self.assertEqual(gw.state()["state"], "signed_out")   # rechecked after the printer came back

    def test_the_printer_cache_gets_a_longer_timeout(self):
        seen = {}
        real = snapcloud._LOOPBACK.open

        def spy(url, timeout=None):
            seen[url.rsplit("/api/", 1)[1]] = timeout
            return real(url, timeout=timeout)

        with mock.patch.object(snapcloud._LOOPBACK, "open", spy):
            self.gateway().state()
        self.assertEqual(seen["health"], seen["account"])
        self.assertGreater(seen["cache/all"], seen["health"])

    def test_a_server_error_or_a_cut_answer_is_not_a_state(self):
        for path, fail in (("/api/account", 503), ("/api/account", "cut"), ("/api/cache/all", 500),
                           ("/api/cache/all", "cut")):
            with self.subTest(path=path, fail=fail):
                self.fake.fail = {path: fail}
                self.assertEqual(self.gateway().state()["state"], "no_answer")
        self.fake.fail = {}
        self.assertEqual(self.gateway().state()["state"], "connected")

    def test_too_big_an_answer_is_an_error_not_a_cut(self):
        with mock.patch.object(snapcloud, "MAX_ANSWER", 1000):   # health and account fit, the printer doesn't
            self.assertEqual(self.gateway().state()["state"], "no_answer")

    def test_a_short_blip_keeps_the_last_reading(self):
        gw = self.gateway()
        first = gw.query(u1.STATUS_OBJECTS)
        self.fake.fail["/api/cache/all"] = 503
        for _ in range(snapcloud.GRACE_READS):
            self.clock.now += 2
            self.assertEqual(gw.query(u1.STATUS_OBJECTS), first)
        self.clock.now += 2
        with self.assertRaisesRegex(PrinterError, "isn't answering") as e:
            gw.query(u1.STATUS_OBJECTS)
        self.assertEqual(e.exception.state, "no_answer")
        del self.fake.fail["/api/cache/all"]
        self.clock.now += 2
        self.assertEqual(gw.query(u1.STATUS_OBJECTS), first)

    def test_a_blip_is_short_in_time_too(self):
        gw = self.gateway()
        gw.state()
        self.fake.fail["/api/health"] = 503
        self.clock.now += 2
        self.assertEqual(gw.state()["state"], "connected")
        self.clock.now += snapcloud.GRACE_SECONDS + 1
        self.assertEqual(gw.state()["state"], "not_running")

    def test_a_clear_answer_is_never_hidden_by_the_last_reading(self):
        gw = self.gateway()
        gw.state()
        self.fake.health = {**self.fake.health, "device_connected": False}
        self.clock.now += 2
        self.assertEqual(gw.state()["state"], "no_printer")

    def test_orcaslicer_refusing_access_has_its_own_reason(self):
        denied = urllib.error.URLError(PermissionError("audit hook: not allowed"))
        with mock.patch.object(snapcloud._LOOPBACK, "open", side_effect=denied):
            state = self.gateway().state()
        self.assertEqual(state["state"], "no_access")
        with mock.patch.object(snapcloud._LOOPBACK, "open", side_effect=PermissionError("not allowed")):
            self.assertEqual(self.gateway().state()["state"], "no_access")
        with mock.patch("builtins.open", side_effect=PermissionError("not allowed")):
            self.assertEqual(self.gateway().state()["state"], "no_access")
        with self.assertRaises(snapcloud.Unavailable) as e:
            with mock.patch.object(snapcloud._LOOPBACK, "open", side_effect=denied):
                self.gateway().query(u1.STATUS_OBJECTS)
        self.assertNotIn("isn't running", str(e.exception))
        self.assertIn("OrcaSlicer", str(e.exception))

    def test_a_restarted_snapmaker_orca_is_found_on_its_new_port(self):
        old = self.fake.port
        self.fake.close()
        self.fake = FakeGateway()
        self.addCleanup(self.fake.close)
        with mock.patch.object(snapcloud, "_port", side_effect=[old, self.fake.port]):
            self.assertEqual(self.gateway().state()["state"], "connected")

    def test_explicit_is_login_inside_data(self):
        self.fake.account = {"code": 0, "data": {"is_login": False, "userid": "42"}}
        self.assertEqual(self.gateway().state()["state"], "signed_out")
        self.fake.account = {"code": 200, "data": {"is_login": True}}
        self.assertEqual(self.gateway().state()["state"], "connected")

    def test_model_names_with_a_dash_or_underscore(self):
        for model in ("Snapmaker-U1", "Snapmaker_U1"):
            with self.subTest(model=model):
                self.fake.device = {"data": {"identity": {"name": "Shop", "productName": model},
                                             "objects": objects()}}
                self.assertEqual(self.gateway().state()["state"], "connected")
        self.fake.device = {"data": {"identity": {"productName": "Snapmaker-U10"}, "objects": objects()}}
        self.assertEqual(self.gateway().state()["state"], "no_printer")


class ServiceOverCloudTests(GatewayCase):
    """The tab's service, its target the printer Snapmaker Orca has selected."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(snapcloud, "data_dirs", lambda: [self.data])
        patch.start()
        self.addCleanup(patch.stop)
        self.pub = []
        self.svc = Service(self.pub.append, log=lambda *a: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(snapcloud.HOST, snapcloud.GATEWAY_KEY, name="Workshop U1"))

    def test_status_is_read_only_and_complete(self):
        self.svc._push_status()
        view = [m["data"] for m in self.pub if m.get("type") == "status"][-1]
        self.assertEqual(view["read_only"], "Not available through Snapmaker Orca's connection")
        self.assertEqual(view["state"], "printing")
        self.assertEqual(view["bed"]["target"], 60)
        self.assertEqual(len(view["heads"]), 4)
        self.assertEqual(view["firmware"]["kind"], "unknown")   # Snapmaker Orca gives no version: never "stock"
        self.assertTrue(self.svc.firmware_sure)   # and not asked again every status

    def test_commands_are_refused_with_the_reason(self):
        for command in (self.svc.cmd_pause, self.svc.cmd_resume, self.svc.cmd_cancel, self.svc.cmd_emergency_stop,
                        lambda: self.svc.cmd_gcode("M104 S200")):
            with self.subTest(command=command):
                with self.assertRaisesRegex(PrinterError, "Not available through Snapmaker Orca's connection"):
                    command()
        self.assertEqual(self.fake.methods, [])

    def test_nothing_is_written_to_the_printer_each_status(self):
        log = []
        self.svc.log = log.append
        self.svc._push_status()
        self.svc._push_status()
        self.assertFalse([line for line in log if "estimated time" in line], log)   # no file metadata asked for
        self.assertFalse([m for m in self.pub if m.get("type") == "notice"])

    def test_spoolman_auto_bind_is_skipped(self):
        self.svc.set_target(Target(snapcloud.HOST, snapcloud.GATEWAY_KEY, name="Workshop U1", spoolman_url="http://127.0.0.1:9",
                                   spoolman_auto=True))
        self.svc._push_status()
        view = dict([m["data"] for m in self.pub if m.get("type") == "status"][-1])
        view["heads"] = [dict(h) for h in view["heads"]]
        view["heads"][0].update(colour="#123456", type="PETG", vendor="Other", loaded=True, official=False)
        view["rfid"] = [None] * len(view["heads"])
        view.update(state="idle", machine_state="IDLE", busy=False, heads_read=True)   # read-only is what stops it
        with mock.patch.object(self.svc, "cmd_spools") as spools, mock.patch.object(self.svc, "_bind") as bind:
            self.svc._spoolman_follow(view, self.svc.generation)
        spools.assert_not_called()
        bind.assert_not_called()
        self.assertFalse([m for m in self.pub if m.get("type") == "notice"])

    def test_the_camera_and_screen_are_not_asked_for(self):
        self.svc.touch(camera=True, screen=True)
        threading.Event().wait(0.8)
        self.svc.touch(camera=False, screen=False)
        self.assertFalse([m for m in self.pub if m.get("type") in ("camera_error", "screen_error", "frame")])

    def test_off_by_default(self):
        self.assertIs(settings.EXTRA["snapmaker_cloud"], False)


class PluginBase(unittest.TestCase):
    """The setting, as the page saves it: off by default, then the tab's target and the load-time grants."""

    @classmethod
    def setUpClass(cls):
        import pathlib
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["log"] = lambda *a: None
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = self.ns["get_store"](self.page)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ns["snapcloud"].data_dirs = lambda: [tmp.name]   # no Snapmaker Orca here

    def _reply(self, rid, wait=5.0):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            found = [m for m in list(self.posted) if m.get("type") == "reply" and m.get("id") == rid]
            if found:
                return found[0]
            threading.Event().wait(0.02)
        self.fail("no reply %r" % rid)


class PluginTests(PluginBase):
    def test_off_the_tab_uses_the_lan_printer(self):
        self.assertNotEqual(self.page._target().host, snapcloud.HOST)
        self.assertNotIn("http://127.0.0.1", self.ns["network_grants"](self.page))

    def test_optional_gateway_asks_for_loopback_at_load(self):
        self.store.update({"snapmaker_cloud": True, "snapmaker_gateway": True})
        target = self.page._target()
        self.assertEqual((target.host, target.api_key), (snapcloud.HOST, snapcloud.GATEWAY_KEY))
        self.assertIn("http://127.0.0.1", self.ns["network_grants"](self.page))
        self.assertTrue(any(p.endswith("snapmaker_control.lock") for p in self.ns["cloud_reads"](self.page)))

    def test_the_page_asks_for_the_state(self):
        self.store.update({"snapmaker_cloud": True, "snapmaker_gateway": True})
        self.page.on_message({"type": "cloud_state", "id": 7})
        reply = self._reply(7)
        self.assertEqual(reply["result"]["state"], "not_running")
        self.assertEqual(reply["result"]["text"], snapcloud.SIGN_IN_HERE)   # no Snapmaker Orca: the sign-in here (U1-019)

    def test_the_state_is_read_off_the_ui_thread(self):
        self.store.update({"snapmaker_cloud": True, "snapmaker_gateway": True})
        gate, seen = threading.Event(), []

        def slow_state(gateway):
            seen.append(threading.current_thread() is threading.main_thread())
            gate.wait(5)
            return {"state": "not_running"}
        with mock.patch.object(self.ns["snapcloud"].Gateway, "state", slow_state):
            started = time.monotonic()
            self.page.on_message({"type": "cloud_state", "id": 8})
            self.assertLess(time.monotonic() - started, 1.0)   # the handler returned while the read still waits
            self.assertFalse([m for m in self.posted if m.get("id") == 8])
            gate.set()
            reply = self._reply(8)
        self.assertEqual(seen, [False])
        self.assertEqual(reply["result"]["state"], "not_running")

    def test_a_failed_state_read_still_answers(self):
        self.store.update({"snapmaker_cloud": True, "snapmaker_gateway": True})
        def broken(gateway):
            raise RuntimeError("boom")
        with mock.patch.object(self.ns["snapcloud"].Gateway, "state", broken):
            self.page.on_message({"type": "cloud_state", "id": 9})
            self.assertEqual(self._reply(9)["error"], "boom")

    def test_the_cloud_host_is_never_kept_as_a_network_origin(self):
        self.store.update({"network_origins": ["http://10.0.0.5", "http://" + snapcloud.HOST]})
        self.assertNotIn("http://" + snapcloud.HOST, self.ns["network_grants"](self.page))
        self.ns["remember_origins"](self.store, snapcloud.HOST, "http://10.0.0.9")
        origins = self.store.effective()["network_origins"]
        self.assertNotIn("http://" + snapcloud.HOST, origins)
        self.assertIn("http://10.0.0.9", origins)

    def test_the_settings_texts_come_with_the_config(self):
        self.store.update({"snapmaker_cloud": True})
        config = self.page._config_message()
        self.assertEqual(set(config["settings"]["cloud_text"]), set(snapcloud.TEXT) | {"read_only"})
        self.assertIn("Sign", config["settings"]["cloud_text"]["read_only"])   # no selection, no commands
        self.assertIs(config["settings"]["snapmaker_cloud"], True)


class AccountPluginBase(PluginBase):
    """Settings > Snapmaker Cloud signed in to the user's own account (snapid + cloudlink), the page's messages."""

    def setUp(self):
        super().setUp()
        from test_snapid import FakeServer, token_answer, PASSWORD
        self.server, self.password = FakeServer(), PASSWORD
        self.server.on("/api/oauth2/token", token_answer())
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": [{"id": 42, "sn": "U1SN0001", "name": "Shop",
                                                                             "online": 1}]}))
        snapid = self.ns["snapid"]
        real = snapid.Account.__init__
        server = self.server

        def init(account, path, opener=None, clock=time.time):
            real(account, path, opener=server, clock=clock)
        patch = mock.patch.object(snapid.Account, "__init__", init)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.ns["cloudlink"].configure, None, None, "")

    def _sign_in(self):
        # Repeated logins in one test must wait for the new worker, even when an earlier reply is still in posted.
        rid = -(1 + len(self.posted))
        self.page.on_message({"type": "cloud_sign_in", "id": rid, "email": "me@example.com", "password": self.password})
        return self._reply(rid)


class AccountPluginTests(AccountPluginBase):
    def choose_shop(self):
        owner = self.ns["cloud_owner"](self.ns["cloud_account"]())
        self.store.update({"snapmaker_cloud": True, "cloud_printer":
                           {"sn": "U1SN0001", "id": "42", "name": "Shop", "owner": owner}})

    def test_sign_in_answers_the_account_and_never_a_token_or_the_password(self):
        reply = self._sign_in()
        self.assertEqual(reply["result"], {"signed_in": True, "email": "me@example.com", "region": "global"})
        account = self.ns["cloud_account"]()
        self.assertTrue(account.path.startswith(self.ns["_storage"]()))
        dump = json.dumps(self.posted)
        for secret in ("eyJaccess", "refresh-token-one", self.password):
            self.assertNotIn(secret, dump)
        with open(account.path, encoding="utf-8") as f:
            self.assertNotIn(self.password, f.read())

    def test_a_second_sign_in_waits_for_its_own_reply(self):
        first = self._sign_in()
        self.assertTrue(first["result"]["signed_in"])
        self.server.routes["/api/oauth2/token"] = [(400, {"code": 400, "msg": "Incorrect account or password"})]
        second = self._sign_in()
        self.assertNotEqual(first["id"], second["id"])
        self.assertIn("Incorrect account or password", second["error"])

    def test_a_wrong_password_is_an_error_reply(self):
        self.server.routes["/api/oauth2/token"] = [(400, {"code": 400, "msg": "Incorrect account or password"})]
        reply = self._sign_in()
        self.assertIn("Incorrect account or password", reply["error"])
        self.assertNotIn(self.password, json.dumps(self.posted))

    def test_signed_out_and_in_again_the_tab_follows_the_new_session(self):   # review r3
        self._sign_in()
        self.choose_shop()
        first = self.page._target()
        self.ns["cloud_account"]().sign_out()   # e.g. a refused token refresh
        self.assertIsNone(self.ns["cloud_client"](self.store.effective()))   # a poll meanwhile closes the session
        self.page.on_message({"type": "cloud_sign_in", "id": 7, "email": "me@example.com", "password": self.password})
        self._reply(7)
        second = self.page._target()
        self.assertNotEqual(first.key(), second.key())   # Service.set_target makes a client on the new session
        client = sys.modules[self.ns["Service"].__module__].connect(second.host, second.api_key)
        self.assertFalse(client.link._closed)

    def test_printers_then_the_tab_controls_the_chosen_one(self):
        self._sign_in()
        self.page.on_message({"type": "cloud_printers", "id": 2})
        printers = self._reply(2)["result"]["printers"]
        self.assertEqual([p["sn"] for p in printers], ["U1SN0001"])
        self.choose_shop()
        target = self.page._target()
        self.assertEqual(target.host, snapcloud.HOST)
        self.assertRegex(target.api_key, r"^U1SN0001@me@example\.com#\d+$")   # + the broker session
        self.assertEqual(target.serial, "U1SN0001")
        client = sys.modules[self.ns["Service"].__module__].connect(target.host, target.api_key)
        self.assertEqual((type(client).__name__, client.read_only, client.hostname), ("Cloud", False, "Shop"))
        self.assertEqual(self.page._config_message()["settings"]["cloud_text"]["read_only"], "")
        self.assertIn("https://id.snapmaker.com", self.ns["network_grants"](self.page))

    def test_signed_out_with_explicit_fallback_uses_snapmaker_orca(self):
        self._sign_in()
        self.store.update({"snapmaker_gateway": True})
        self.choose_shop()
        self.page.on_message({"type": "cloud_sign_out", "id": 3})
        self.assertFalse(self._reply(3)["result"]["signed_in"])
        target = self.page._target()
        self.assertEqual(target.api_key, snapcloud.GATEWAY_KEY)
        self.assertEqual(type(sys.modules[self.ns["Service"].__module__].connect(target.host, target.api_key)).__name__, "Gateway")
        self.assertNotIn("https://id.snapmaker.com", self.ns["network_grants"](self.page))

    def test_a_bad_printer_choice_is_not_saved(self):
        for bad in ("U1", {"id": "1"}, {"sn": ""}, {"sn": "x" * 65}, {"sn": "+"}, {"sn": "a/b"}, {"sn": "#"}, {"sn": "a b"}):
            self.store.update({"cloud_printer": bad})
            self.assertEqual(self.store.effective()["cloud_printer"], {})


class CloudPrintTests(unittest.TestCase):
    """OrcaSlicer's Print button through the print bridge goes to the account's U1 when Snapmaker Cloud is on."""

    @classmethod
    def setUpClass(cls):
        import pathlib
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        from test_u1control import SAMPLE
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.fake = fakes.FakePrinter()   # stands for the U1 behind the cloud: the client is swapped in below
        self.addCleanup(self.fake.close)
        fakes.install_orca(storage=storage.name)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.ns["U1Control"]().register_capabilities()
        self.addCleanup(self.ns["stop_bridge"])
        self.path = os.path.join(storage.name, "job.gcode")
        with open(self.path, "w", newline="") as f:
            f.write(SAMPLE)
        self.store = self.ns["get_store"](None)
        self.store.update({"snapmaker_cloud": True, "cloud_printer": {"sn": "U1SN0001", "id": "42", "name": "Shop"}})

    def test_print_goes_to_the_cloud_printer(self):
        client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        client.hostname = "Shop"
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: client}):
            self.ns["_bridge_upload"](self.path, "part.gcode", 1, True)
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.assertTrue(self.ns["bridge_wanted"](self.store.effective()))

    def test_a_u1_the_print_setup_named_still_gets_it(self):
        from test_u1control import SAMPLE
        self.store.update({"printers": [{"name": "Bench", "host": self.fake.host, "api_key": ""}]})
        folder = os.path.join(self.ns["_storage"](), self.ns["JOBS_DIR"])
        with open(self.path, "w", newline="") as f:
            route = self.ns["bridge"].route_line(self.fake.host, self.ns["bridge_key"]())
            f.write(fakes.prepared_job(self.ns["agent"], folder, SAMPLE + "\n" + route, self.fake.host, self.fake.status()))
        with mock.patch.dict(self.ns, {"cloud_client": lambda cfg: self.fail("not the cloud")}):
            self.ns["_bridge_upload"](self.path, "part.gcode", 1, True)
        self.assertEqual(self.fake.started, ["part.gcode"])

    def test_the_password_is_only_taken_from_orcaslicers_own_tab(self):
        for kind in ("cloud_sign_in", "cloud_send_code"):
            self.assertIn(kind, self.ns["BROWSER_REFUSED"])

    def test_signed_out_says_so(self):
        with self.assertRaises(Exception) as e:
            self.ns["_bridge_upload"](self.path, "part.gcode", 1, True)
        self.assertIn("Signed out of Snapmaker", str(e.exception))
        self.assertEqual(self.fake.started, [])


if __name__ == "__main__":
    unittest.main()
