"""U1 Control in OrcaSlicer's Device tab (printer agents off, several U1s: Automagic points the U1 printer preset at the
print bridge, and the Device tab loads that URL): the bridge serves the page at GET / and carries its messages
(pagehost.py) into the tab's own handler, with replies routed to the page that asked. Same-origin and loopback only,
with the API key OrcaSlicer adds to the page's fetch(). What needs OrcaSlicer's UI thread says it works only in the
U1 Control tab. The last test loads the page in headless Chrome through a real bridge. Fake orca host and fake U1s
on 127.0.0.1; never a real printer.
Run: python3 -m unittest tests/test_device_tab.py -v"""

import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
from test_u1control import wait_for  # noqa: E402

NODE = os.environ.get("NODE") or shutil.which("node")
SID = "0123456789abcdef0123456789abcdef"
TAB_ONLY = "Works only in the U1 Control tab."


class DeviceTab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        self.a, self.b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "host_type": "octoprint",
                                               "print_host": "127.0.0.1:8766"})
        self.ns = ns = fakes.load_wheel(self.artifact)
        ns["bridge"].DEFAULT_PORT = 0   # a free port: never the real one an OrcaSlicer may hold
        self.page = ns["U1ControlPage"]()
        self.page._settings().update({"printers": [{"name": "Left", "host": self.a.host, "api_key": ""},
                                                   {"name": "Right", "host": self.b.host, "api_key": ""}],
                                      "active_printer": self.a.host})
        self.page.on_load()
        self.addCleanup(self.page.on_unload)
        self.assertIsNotNone(ns["_bridge"])
        self.port, self.key = ns["_bridge"].port, ns["bridge_key"]()
        self.got = []

    def request(self, method, path, body=None, key=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        origin = "http://127.0.0.1:%d" % self.port
        h = {"Host": host or "127.0.0.1:%d" % self.port, "Origin": origin, "Referer": origin + "/",
             "Sec-Fetch-Site": "same-origin", "X-Orca-Session": SID, "Content-Type": "application/json",
             "X-Api-Key": self.key if key is None else key}
        h.update(headers or {})
        conn.request(method, path, body=None if body is None else json.dumps(body),
                     headers={k: v for k, v in h.items() if v is not None})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data, resp

    def send(self, message):
        self.assertEqual(self.request("POST", "/orca/message", message)[0], 204)

    def reply(self, msg_id, timeout=15):
        """The page's reply with this id, from its polls (other messages are kept in self.got)."""
        end = time.monotonic() + timeout
        while True:   # an earlier poll may have brought it: a poll with nothing to take waits POLL_WAIT (25 s)
            found = [m for m in self.got if m.get("type") == "reply" and m.get("id") == msg_id]
            if found:
                return found[0]
            if time.monotonic() >= end:
                self.fail("no reply %r" % msg_id)
            status, data, _ = self.request("POST", "/orca/poll", {})
            self.assertEqual(status, 200)
            self.got.extend(json.loads(data)["messages"])

    def posted(self):
        return list(getattr(self.page, "posted", []))

    def test_get_serves_the_page_with_a_strict_csp(self):
        status, data, resp = self.request("GET", "/", key="", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": "none"})
        self.assertEqual(status, 200)
        self.assertIn(b'id="u1-boot"', data)
        self.assertNotIn(b"__BOOT__", data)
        self.assertNotIn(self.key.encode(), data)   # the page itself holds no key
        csp = resp.getheader("Content-Security-Policy")
        nonce = re.search(r"script-src 'nonce-([\w-]+)';", csp).group(1)
        self.assertEqual(csp, self.ns["pagehost"].CSP % nonce)
        self.assertIn(('<script nonce="%s"' % nonce).encode(), data)
        for part in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"):
            self.assertIn(part, csp)

    def test_hello_connects_and_the_reply_reaches_only_this_page(self):
        self.send({"type": "hello", "id": 1})
        self.assertEqual(self.reply(1)["result"]["address"], self.a.host.split("://")[-1].rstrip("/"))
        self.assertTrue(any(m.get("type") == "config" for m in self.got))
        self.assertFalse([m for m in self.posted() if m.get("type") == "reply"])   # not the tab's
        self.got.clear()
        self.page.on_message({"type": "cmd", "id": 1, "cmd": "noop_unknown"})       # the tab's own id 1
        self.assertTrue(wait_for(lambda: [m for m in self.posted() if m.get("type") == "reply" and m.get("id") == 1]))
        status, data, _ = self.request("POST", "/orca/poll", {})
        self.assertFalse([m for m in json.loads(data)["messages"] if m.get("type") == "reply"])

    def test_no_message_reaches_the_host_from_the_bridge(self):
        """Every kind the page sends, printer agents off: no host call on a bridge thread."""
        self.ns["_queue_on_main"] = None
        calls = []

        def refuse(name, real=None):
            def call(*a, **k):
                if threading.current_thread() is not threading.main_thread():
                    calls.append(name)
                    raise RuntimeError("host call off the UI thread")
                return real(*a, **k) if real else None
            return call
        host = self.orca.host
        kinds = [{"type": "hello"}, {"type": "requirements", "recheck": True}, {"type": "lease", "camera": False},
                 {"type": "frame_ack"}, {"type": "video_ack"}, {"type": "video_reset"}, {"type": "video_error"},
                 {"type": "cmd", "cmd": "status"}, {"type": "ui_language", "value": "de"},
                 {"type": "ui_theme", "value": "dark"}, {"type": "ui_clock", "value": "24"}, {"type": "camera_fps", "value": 2},
                 {"type": "dashboard", "value": {}}, {"type": "spoolman_refresh", "value": 30}, {"type": "preset_matches"},
                 {"type": "preset_pick", "head": 0, "name": "x"}, {"type": "sync_project"}, {"type": "sync_project", "auto": True},
                 {"type": "printers", "value": []}, {"type": "printer_edit", "host": self.a.host, "name": "X"},
                 {"type": "active_printer", "value": self.b.host},
                 {"type": "save_settings", "settings": {"printer_name": "U1", "camera_fps": 1}}]
        with mock.patch.object(host, "preset_bundle", refuse("preset_bundle", host.preset_bundle)), \
                mock.patch.object(host, "selected_printer", refuse("selected_printer"), create=True), \
                mock.patch.object(host, "app_language", refuse("app_language"), create=True), \
                mock.patch.object(host.preset.bundles, "list_ids", refuse("bundles.list_ids", host.preset.bundles.list_ids)):
            for n, message in enumerate(kinds, start=40):
                self.send({**message, "id": n})
            for n, message in enumerate(kinds, start=40):
                if message["type"] in ("hello", "cmd", "preset_matches", "preset_pick", "save_settings", "printer_edit") or (
                        message["type"] == "sync_project" and not message.get("auto")) or message["type"] == "printers":
                    self.reply(n)
            time.sleep(0.5)   # the worker threads the messages started
        self.assertEqual(calls, [])
        self.assertEqual(self.orca.printer_calls, [])   # Automagic never writes a preset for the Device tab's page

    def test_what_needs_orcaslicer_says_it_works_in_the_tab(self):
        self.ns["_queue_on_main"] = None
        before = self.page._settings().effective()["printers"]
        for n, message in enumerate([{"type": "sync_project"}, {"type": "printers", "value": before[:1]},
                                     {"type": "printer_edit", "host": self.a.host, "name": "Renamed"},
                                     {"type": "save_settings", "settings": {"printers": before[:1]}},
                                     {"type": "save_settings", "settings": {"external_print_setup": True}},
                                     {"type": "preset_matches"}, {"type": "preset_pick", "head": 0, "name": "x"}], start=10):
            self.send({**message, "id": n})
            self.assertEqual(self.reply(n).get("error"), TAB_ONLY, message)
        self.assertEqual(self.page._settings().effective()["printers"], before)
        self.assertIsNotNone(self.ns["_bridge"])   # the page's own bridge keeps running
        self.send({"type": "sync_project", "auto": True})   # RFID auto-sync: the tab does it, nothing is said here
        time.sleep(0.3)
        messages = json.loads(self.request("POST", "/orca/poll", {})[1])["messages"]
        self.assertFalse([m for m in messages if m.get("type") in ("notice", "reply")])

    def test_tab_only_text_is_translated(self):
        i18n = self.ns["i18n"]
        texts = set()
        for lang in i18n.LANGUAGES:
            i18n.use(lang)
            texts.add(i18n.tr(TAB_ONLY))
        i18n.use("en")
        self.assertEqual(len(texts), len(i18n.LANGUAGES))

    def test_with_printer_agents_on_preset_reads_go_through_queue_on_main(self):
        queued = []
        self.ns["_queue_on_main"] = lambda task: (queued.append(1), task())
        self.send({"type": "hello", "id": 29})
        self.reply(29)
        self.assertTrue(wait_for(lambda: self.ns["_service"].last_view, 15))   # the toolheads are known
        self.send({"type": "preset_matches", "id": 30})
        self.assertNotEqual(self.reply(30).get("error"), TAB_ONLY)
        self.assertTrue(queued)

    def test_foreign_pages_and_names_are_refused(self):
        for case in ({"host": "evil.example:%d" % self.port}, {"headers": {"Origin": "https://evil.example"}},
                     {"headers": {"Referer": "https://evil.example/"}}, {"headers": {"Sec-Fetch-Site": "cross-site"}}):
            for method, path in (("GET", "/"), ("POST", "/orca/message"), ("POST", "/orca/poll")):
                status, data, _ = self.request(method, path, {"type": "printers", "id": 1, "value": []}, **case)
                self.assertEqual(status, 403, (case, path))
                self.assertNotIn(b"u1-boot", data)
        self.assertEqual(self.request("POST", "/orca/message", {"type": "lease"}, key="")[0], 401)
        self.assertEqual(self.request("POST", "/orca/message", {"type": "lease"}, key="wrong")[0], 403)
        self.assertEqual(self.request("GET", "/api/version", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": None})[0], 200)

    def test_json_nested_too_deep_is_a_400(self):   # Python 3.13 and older raise RecursionError: answer, don't drop
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        origin = "http://127.0.0.1:%d" % self.port
        conn.request("POST", "/orca/message", body="[" * 100000 + "]" * 100000, headers={
            "Host": "127.0.0.1:%d" % self.port, "Origin": origin, "Referer": origin + "/", "Sec-Fetch-Site": "same-origin",
            "X-Orca-Session": SID, "Content-Type": "application/json", "X-Api-Key": self.key})
        status = conn.getresponse().status   # always an answer, never a dropped connection
        conn.close()
        # OrcaSlicer 2.5.3 runs Python 3.12: RecursionError there, a 400. Python 3.14+ parses it: a list, ignored.
        self.assertEqual(status, 400 if sys.version_info < (3, 14) else 204)

    def test_upload_api_unchanged_for_web_pages(self):   # the OctoPrint API still refuses anything a browser sends
        self.assertEqual(self.request("GET", "/api/version")[0], 403)   # same-origin headers, the right key

    def test_a_waiting_poll_does_not_hold_up_orcaslicer(self):
        done = []
        t = threading.Thread(target=lambda: done.append(self.request("POST", "/orca/poll", {})[0]), daemon=True)
        t.start()
        time.sleep(0.3)
        started = time.monotonic()
        status, _, _ = self.request("GET", "/api/version", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": None})
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - started, 2)
        self.ns["_bridge"].pages.channel.push({"type": "notice", "text": "x"})
        t.join(10)
        self.assertEqual(done, [200])

    def test_connections_are_capped(self):
        import socket
        cap = self.ns["bridge"].CONNECTIONS_MAX
        held = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(cap)]
        self.addCleanup(lambda: [s.close() for s in held])
        time.sleep(0.2)
        extra = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(extra.close)
        self.assertEqual(extra.recv(1), b"")   # closed at once, never queued behind the others

    def test_page_in_headless_chrome_through_the_bridge(self):
        """The built page from GET /, with OrcaSlicer's own fetch() wrapper adding the key: the dashboard connects to
        the U1, Apply to project filaments says it works only in the U1 Control tab; without the key it says where
        the page works."""
        if not NODE:
            self.fail("Node.js is needed for the page test: put node on PATH or set NODE")
        url = "http://127.0.0.1:%d/" % self.port
        proc = subprocess.run([NODE, os.path.join("tests", "page", "device.mjs"), url, self.key], capture_output=True,
                              text=True, timeout=180, cwd=os.path.join(ROOT, "ui"))
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        page = out["withKey"]
        self.assertEqual((page["orca"], page["syncDisabled"], page["refused"]), ("object", True, False))
        self.assertIn("firmware", page["firmware"].lower())
        self.assertEqual(page["syncTitle"], TAB_ONLY)
        self.assertEqual((page["violations"], page["errors"], page["rejections"]), ([], [], []))
        # the page shell's loader fetched app.js and app.css over the bridge and inserted them under the nonce CSP
        self.assertEqual(page["shell"], {"loading": False, "loader": True, "module": [True], "styles": True})
        self.assertEqual(page["polls"], {"sessions": 2, "aborted": 1})   # the loader's and the app's; the loader's poll aborted
        bare = out["withoutKey"]
        self.assertIn("only works in OrcaSlicer", bare["refused"])
        self.assertTrue(bare["fromShell"])   # /orca/message refused (401): the shell's own localized message
        self.assertFalse(bare["app"])   # without the key the shell's loader gets no parts: it says where the page works
        self.assertEqual((bare["violations"], bare["errors"]), ([], []))


if __name__ == "__main__":
    unittest.main()
