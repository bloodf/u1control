"""NEON review leftovers on the network side (H1, H2, M4, M8, L1, L7). Local servers on 127.0.0.1, a fake orca host
and stub searches; never a real printer.
Run: python3 -m unittest tests/test_neon_leftovers_net.py -v"""

import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import discover  # noqa: E402
import fakes  # noqa: E402
import moonraker  # noqa: E402
import settings  # noqa: E402
from moonraker import Moonraker, PrinterError, normalize_host  # noqa: E402


def serve(test, handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    test.addCleanup(srv.server_close)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    test.addCleanup(srv.shutdown)
    return srv


class Redirects(unittest.TestCase):
    """H1: a 302 never carries X-Api-Key to another place, and only http(s) goes through the opener."""

    def test_a_redirect_is_not_followed_and_the_key_stays_home(self):
        seen = []

        class Thief(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("X-Api-Key"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"result": {}}')

            def log_message(self, *a):
                pass
        thief = serve(self, Thief)

        class Printer(Thief):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:%d/steal" % thief.server_port)
                self.send_header("Content-Length", "0")
                self.end_headers()
        printer = serve(self, Printer)
        with mock.patch.object(moonraker, "ask_host_wide"):
            with self.assertRaises(PrinterError):
                Moonraker("127.0.0.1:%d" % printer.server_port, api_key="TOP-SECRET", timeout=3).raw("GET", "/x")
        self.assertEqual(seen, [])

    def test_only_http_and_https(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"secret")
        self.addCleanup(os.unlink, f.name)
        for url in (pathlib.Path(f.name).as_uri(), "data:text/plain,hi", "ftp://127.0.0.1:1/x"):
            with self.subTest(url=url), self.assertRaises(urllib.error.URLError):
                moonraker._NO_PROXY.open(url, timeout=1)


class AskAgain(unittest.TestCase):
    """M8: the user's own click asks OrcaSlicer again at once; automatic asks keep the back-off."""

    def setUp(self):
        moonraker._host_wide.clear()
        moonraker._host_asked.clear()
        self.addCleanup(moonraker._host_asked.clear)

    def test_force_asks_again_inside_the_back_off(self):
        no = PermissionError("no")
        with mock.patch.object(moonraker._PROBE, "open", side_effect=no) as ask:
            for _ in range(2):
                with self.assertRaises(PermissionError):
                    moonraker.ask_host_wide("http://224.0.0.251")
            self.assertEqual(ask.call_count, 1)   # back-off for automatic asks
            with self.assertRaises(PermissionError):
                moonraker.ask_host_wide("http://224.0.0.251", force=True)
            self.assertEqual(ask.call_count, 2)


class Addresses(unittest.TestCase):
    def test_l7_whitespace_or_control_in_the_prefix_is_refused(self):
        for bad in ("http://192.168.1.5/a HTTP/1.1", "http://192.168.1.5/a\x7fb"):
            with self.subTest(bad=bad), self.assertRaises(PrinterError) as ctx:
                normalize_host(bad)
            self.assertIn("address", str(ctx.exception))
        self.assertEqual(normalize_host("https://u1.example.com/u1/"), "https://u1.example.com/u1")

    OK = ("192.168.1.40", "u1.local:1", "http://u1:65535", "https://printer.example/", "https://u1.example.com/u1",
          "http://u1.lan:8080/a/b/")
    BAD = ("192.168.1.5:99999", "u1.lan:0", "u1.lan:65536", "10.0.0.2/x", "https://u1.example.com/a b")

    def test_l1_python(self):
        for ok in self.OK:
            self.assertTrue(settings.valid_address(ok), ok)
        for bad in self.BAD:
            self.assertFalse(settings.valid_address(bad), bad)

    def test_l1_settings_page_agrees(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        vue = pathlib.Path(ROOT, "ui", "src", "components", "SettingsView.vue").read_text(encoding="utf-8")
        code = "\n".join(re.findall(r"^const (?:ADDRESS|validAddress) = .*$", vue, re.M)).replace(": string", "")
        script = code + "\nconsole.log(JSON.stringify(%s.map(validAddress)));" % json.dumps(self.OK + self.BAD)
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [True] * len(self.OK) + [False] * len(self.BAD))

    def test_h2_loopback_is_no_lan_printer(self):
        self.assertFalse(discover.lan_address("127.0.0.1"))
        self.assertTrue(discover.lan_address("10.0.0.5"))


class Plugin(unittest.TestCase):
    """M4, M8 and H2 through the built wheel."""

    @classmethod
    def setUpClass(cls):
        import build
        cls.tmp = tempfile.mkdtemp()
        cls.artifact = str(build.build(out_dir=pathlib.Path(cls.tmp)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.storage, ignore_errors=True)
        self.orca = fakes.install_orca(storage=self.storage)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.ns["bridge"].DEFAULT_PORT = 0
        self.addCleanup(self.ns["stop_bridge"])
        self.page = self.ns["U1ControlPage"]()
        self.page.post_message = lambda m: None
        self.store = self.ns["get_store"](self.page)
        mr = self.ns["moonraker"]
        mr._host_wide.clear()
        mr._host_asked.clear()

    def test_m4_old_host_signature_grants_nothing(self):
        self.store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""}]})

        def old(**kw):
            if "network_http" in kw:
                raise TypeError("unexpected keyword argument 'network_http'")
        self.orca.request_permissions = old
        self.ns["U1Control"]().register_capabilities()
        self.assertFalse(self.ns["reachable"]("10.0.0.5"))

    def test_m4_unload_forgets_the_grants(self):
        self.store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""}]})
        self.ns["U1Control"]().register_capabilities()
        self.assertTrue(self.ns["reachable"]("10.0.0.5"))
        self.page.on_unload()
        self.assertEqual(self.ns["_granted"], set())

    def test_m8_allow_and_search_again_ask_again_at_once(self):
        self.ns["_scan"]["offers"] = {"10.0.0.7": {"ip": "10.0.0.7"}}
        with mock.patch.object(self.ns["moonraker"]._PROBE, "open", side_effect=PermissionError("no")) as ask:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    self.ns["allow_found"]("10.0.0.7")
            self.assertEqual(ask.call_count, 2)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    self.ns["allow_search"](self.store, True)
            self.assertEqual(ask.call_count, 4)

    def test_h2_a_serial_alone_never_gets_the_saved_key(self):
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.5", "api_key": "TOP-SECRET", "id": "SNA"}]})
        self.ns["_granted"].update({"http://224.0.0.251", "http://10.0.0.9"})
        self.ns["discover"].search = lambda *a, **k: [{"ip": "10.0.0.9", "name": "Workshop", "serial": "SNA"}]
        keys = []

        def probe(client):
            keys.append(client.api_key)
            return {"name": "Workshop", "serial": "SNA"}
        self.ns["discover"].probe = probe
        self.ns["scan_network"](self.store, force=True)
        self.assertEqual(keys, [""])


if __name__ == "__main__":
    unittest.main()
