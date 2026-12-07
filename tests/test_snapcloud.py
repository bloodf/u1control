"""Snapmaker Cloud through Snapmaker Orca's local connection (read-only). A fake of that connection on loopback,
with answers shaped as Snapmaker Orca's own parsers read them (GatewayProtocol.cpp parse_health, GatewayAccount.cpp,
GatewayDevice.cpp: /api/health, /api/account, /api/cache/all). Nothing here reaches Snapmaker or a printer."""

import json
import os
import stat
import sys
import tempfile
import threading
import unittest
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
        self.assertEqual(snapcloud.data_dirs("darwin", {"HOME": "/Users/a"}),
                         ["/Users/a/Library/Application Support/Snapmaker_Orca"])
        self.assertEqual(snapcloud.data_dirs("win32", {"APPDATA": r"C:\Users\a\AppData\Roaming"}),
                         [os.path.join(r"C:\Users\a\AppData\Roaming", "Snapmaker_Orca")])
        self.assertEqual(snapcloud.data_dirs("linux", {"HOME": "/home/a"}), ["/home/a/.config/Snapmaker_Orca"])
        self.assertEqual(snapcloud.data_dirs("linux", {"HOME": "/home/a", "XDG_CONFIG_HOME": "/x"}), ["/x/Snapmaker_Orca"])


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
        self.svc.set_target(Target(snapcloud.HOST, name="Workshop U1"))

    def test_status_is_read_only_and_complete(self):
        self.svc._push_status()
        view = [m["data"] for m in self.pub if m.get("type") == "status"][-1]
        self.assertEqual(view["read_only"], "Not available through Snapmaker Orca's connection")
        self.assertEqual(view["state"], "printing")
        self.assertEqual(view["bed"]["target"], 60)
        self.assertEqual(len(view["heads"]), 4)
        self.assertEqual(view["firmware"]["kind"], "stock")

    def test_commands_are_refused_with_the_reason(self):
        for command in (self.svc.cmd_pause, self.svc.cmd_resume, self.svc.cmd_cancel, self.svc.cmd_emergency_stop,
                        lambda: self.svc.cmd_gcode("M104 S200")):
            with self.subTest(command=command):
                with self.assertRaisesRegex(PrinterError, "Not available through Snapmaker Orca's connection"):
                    command()
        self.assertEqual(self.fake.methods, [])

    def test_off_by_default(self):
        self.assertIs(settings.EXTRA["snapmaker_cloud"], False)


class PluginTests(unittest.TestCase):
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
        self.ns["log"] = lambda *a: None
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = self.ns["get_store"](self.page)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ns["snapcloud"].data_dirs = lambda: [tmp.name]   # no Snapmaker Orca here

    def test_off_the_tab_uses_the_lan_printer(self):
        self.assertNotEqual(self.page._target().host, snapcloud.HOST)
        self.assertNotIn("http://127.0.0.1", self.ns["network_grants"](self.page))

    def test_on_the_tab_uses_snapmaker_orca_and_asks_for_loopback_at_load(self):
        self.store.update({"snapmaker_cloud": True})
        target = self.page._target()
        self.assertEqual((target.host, target.api_key), (snapcloud.HOST, ""))
        self.assertIn("http://127.0.0.1", self.ns["network_grants"](self.page))
        self.assertTrue(any(p.endswith("snapmaker_control.lock") for p in self.ns["cloud_reads"](self.page)))

    def test_the_page_asks_for_the_state(self):
        self.page.on_message({"type": "cloud_state", "id": 7})
        reply = next(m for m in self.posted if m.get("type") == "reply" and m.get("id") == 7)
        self.assertEqual(reply["result"]["state"], "not_running")
        self.assertIn("isn't running", reply["result"]["text"])

    def test_the_settings_texts_come_with_the_config(self):
        self.store.update({"snapmaker_cloud": True})
        config = self.page._config_message()
        self.assertEqual(set(config["settings"]["cloud_text"]), {"title", "help", "enable", "note"})
        self.assertIs(config["settings"]["snapmaker_cloud"], True)


if __name__ == "__main__":
    unittest.main()
