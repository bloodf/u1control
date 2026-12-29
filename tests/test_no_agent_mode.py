"""OrcaSlicer's "Use printer agents" preference OFF (print-host mode), with several U1s: Automagic points the U1
printer preset at the print bridge on 127.0.0.1, the print setup's printer pick names the U1 in the G-code, and the
bridge sends OrcaSlicer's own upload there. Never contacts a printer: FakePrinter is a local HTTP server, the bridge
listens on 127.0.0.1 on a free port."""

import http.client
import json
import os
import re
import stat
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import bridge  # noqa: E402
import fakes  # noqa: E402
import requirements  # noqa: E402
from test_printer_picker import PickerWindow, answer  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402


def upload_body(data, start=True, name="part.gcode", boundary="----orcaslicer"):
    parts = []
    for field, value in (("print", "true" if start else "false"), ("path", "")):
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, field, value)).encode())
    parts.append(('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n' % (boundary, name)).encode() + data + b"\r\n")
    return b"".join(parts) + ("--%s--\r\n" % boundary).encode()


def post(port, key, data, start, name="part.gcode", host=None, headers=None):
    """OrcaSlicer's OctoPrint upload (src/slic3r/Utils/OctoPrint.cpp): multipart with print, path and file."""
    boundary = "----orcaslicer"
    body = upload_body(data, start, name, boundary)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/api/files/local", body, {
        "Host": host or "127.0.0.1:%d" % port, "X-Api-Key": key,
        "Content-Type": "multipart/form-data; boundary=%s" % boundary, **(headers or {})})
    reply = conn.getresponse()
    out = (reply.status, json.loads(reply.read() or b"{}"))
    conn.close()
    return out


class BridgeModule(unittest.TestCase):
    def test_bridge_address_is_recognised_in_every_form(self):
        for host in ("127.0.0.1:8766", "http://127.0.0.1:8766", "localhost:8766/", '"127.0.0.1:8766"'):
            self.assertTrue(bridge.is_bridge(host), host)
        self.assertTrue(bridge.is_bridge("127.0.0.1:9000", 9000))
        for host in ("192.168.1.5", "127.0.0.1", "10.0.0.5:7125", "127.0.0.1:7125", ""):
            self.assertFalse(bridge.is_bridge(host), host)   # a U1 tunnelled to this computer is not the bridge

    def test_route_is_read_from_the_last_lines(self):
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with open(path, "w") as f:
            f.write("G1 X1\n" * 5000 + bridge.route_line("10.0.0.6", "k") + "\n")
        self.assertEqual(bridge.resolve_route(bridge.routed_host(path, "k"), "k", ["10.0.0.6"]), "10.0.0.6")
        with open(path, "w") as f:
            f.write("G1 X1\n")
        self.assertEqual(bridge.routed_host(path, "k"), "")

    def test_two_windows_starting_at_once_agree_on_one_key(self):
        """Two OrcaSlicer windows each make the key when there is none: the first file wins, the second reads it."""
        folder = tempfile.mkdtemp()
        real = bridge.new_key

        def racing():   # another window saves its key between this one's read and its save
            bridge.write_key(folder, "w" * 32)
            return real()
        with mock.patch.object(bridge, "new_key", racing):
            key = bridge.key_for(folder)
        self.assertEqual(key, "w" * 32)
        self.assertEqual(bridge.read_key(folder), "w" * 32)
        self.assertEqual(bridge.key_for(folder), "w" * 32)   # and nothing rotates it later
        self.assertEqual(sorted(os.listdir(folder)), [bridge.KEY_FILE])

    def test_an_unreadable_key_file_is_kept(self):   # only a missing file makes a new key
        folder = tempfile.mkdtemp()
        key = bridge.key_for(folder)
        with mock.patch("builtins.open", side_effect=PermissionError("busy")):
            self.assertEqual(bridge.key_for(folder), "")
        self.assertEqual(bridge.key_for(folder), key)

    def test_key_file_is_private_and_kept(self):
        folder = tempfile.mkdtemp()
        key = bridge.key_for(folder)
        self.assertGreaterEqual(len(key), 20)
        self.assertEqual(bridge.key_for(folder), key)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(folder, bridge.KEY_FILE)).st_mode), 0o600)


class BridgeServer(unittest.TestCase):
    def setUp(self):
        self.calls, self.folder = [], tempfile.mkdtemp()

        def on_upload(path, filename, plate, start):
            with open(path, "rb") as f:
                self.calls.append((f.read(), filename, plate, start))
            return {"name": filename}
        self.server = bridge.Bridge(0, lambda: "k" * 24, on_upload, self.folder, log=lambda m: None).start()
        self.addCleanup(self.server.stop)

    def test_upload_and_print_reach_the_handler(self):
        self.assertEqual(post(self.server.port, "k" * 24, b"G1 X1\n", True)[0], 201)
        self.assertEqual(self.calls, [(b"G1 X1\n", "part.gcode", 1, True)])
        self.assertEqual(post(self.server.port, "k" * 24, b"G1 X2\n", False)[0], 201)
        self.assertFalse(self.calls[-1][3])
        self.assertEqual(os.listdir(self.folder), [])   # the upload's temporary file is gone

    def test_wrong_key_web_pages_and_other_hosts_are_refused(self):
        self.assertEqual(post(self.server.port, "nope", b"x", True)[0], 403)
        self.assertEqual(post(self.server.port, "k" * 24, b"x", True, headers={"Origin": "http://evil.test"})[0], 403)
        self.assertEqual(post(self.server.port, "k" * 24, b"x", True, host="evil.test:%d" % self.server.port)[0], 403)
        self.assertEqual(self.calls, [])

    def get(self, path, key=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.server.port}
        if key is not None:
            headers["X-Api-Key"] = key
        conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        out = (reply.status, json.loads(reply.read() or b"{}"))
        conn.close()
        return out

    def test_keyless_moonraker_polls_never_lock_out_the_upload(self):
        """OrcaSlicer 2.5.3's Moonraker printer agent polls /server/info on the preset's host, with no key, even with
        printer agents off: 0.30.0 counted each as a wrong key and answered OrcaSlicer's own upload with 429."""
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE + 3):
            self.assertEqual(self.get("/server/info")[0], 404)
        self.assertEqual(self.get("/api/version")[0], 401)   # OrcaSlicer's own call without its key: not counted
        self.assertEqual(self.get("/api/version")[0], 401)
        self.assertEqual(self.get("/api/version", "k" * 24)[0], 200)
        self.assertEqual(post(self.server.port, "k" * 24, b"G1 X1\n", True)[0], 201)
        self.assertEqual(len(self.calls), 1)

    def test_unserved_paths_are_404_before_the_key(self):
        for path in ("/server/info", "/printer/info", "/websocket", "/api/job", "/"):
            self.assertEqual(self.get(path, "nope")[0], 404, path)   # a wrong key there is not counted either
        self.assertEqual(self.get("/api/version", "k" * 24)[0], 200)

    def test_a_missing_key_is_401_and_not_counted(self):
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE + 3):
            self.assertEqual(post(self.server.port, "", b"x", True)[0], 401)
        self.assertEqual(post(self.server.port, "k" * 24, b"G1 X1\n", False)[0], 201)

    def test_the_wrong_key_lockout_says_what_it_is(self):
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE):
            self.assertEqual(self.get("/api/version", "nope")[0], 403)
        status, body = post(self.server.port, "k" * 24, b"x", True)
        self.assertEqual(status, 429)
        self.assertIn("wrong API keys", body["error"])
        self.assertNotIn("too many uploads", body["error"])
        self.assertEqual(self.calls, [])

    def test_the_rate_limit_keeps_its_own_text(self):
        for _ in range(bridge.REQUESTS_PER_MINUTE):
            self.get("/api/version", "k" * 24)
        status, body = self.get("/api/version", "k" * 24)
        self.assertEqual(status, 429)
        self.assertIn("too many uploads", body["error"])

    def test_a_read_spanning_pushed_back_bytes_and_the_stream_is_whole(self):
        import io
        body = bridge._Body(io.BufferedReader(io.BytesIO(b"-\r\nrest")), 7)
        body.push(b"-")   # one byte left over from the previous chunk
        self.assertEqual(body.read(2), b"--")
        self.assertEqual(body.read(100), b"\r\nrest")

    def test_a_65526_byte_part_is_accepted(self):   # the size review-u1 reproduced the short read with
        self.assertEqual(post(self.server.port, "k" * 24, b"G" * 65526, False)[0], 201)
        self.assertEqual(len(self.calls[-1][0]), 65526)

    def test_every_size_near_a_chunk_boundary_is_accepted(self):
        """The closing "--" may straddle two reads when the delimiter ends 1 byte before a read chunk's end. Every size
        around a chunk is parsed (Kobra Control found it with a file of CHUNK - 391 bytes)."""
        import io
        for size in range(bridge.CHUNK - 600, bridge.CHUNK + 50):
            body, out = upload_body(b"G" * size), io.BytesIO()
            bridge.parse_upload(io.BufferedReader(io.BytesIO(body)), len(body), b"----orcaslicer", lambda: out)
            self.assertEqual(len(out.getvalue()), size, size)

    def test_an_unreadable_key_is_not_the_clients_fault(self):
        self.server.key = lambda: ""
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE + 2):
            self.assertEqual(self.get("/api/version", "k" * 24)[0], 503)
        self.server.key = lambda: "k" * 24
        self.assertEqual(self.get("/api/version", "k" * 24)[0], 200)   # not locked out

    def test_a_second_window_keeps_the_first_windows_upload(self):
        """A second OrcaSlicer window's bridge can't bind the port; it must not sweep the first window's live upload,
        even an old one, while that window's process runs. A part of a process that is gone is swept."""
        live = os.path.join(self.folder, "bridge-%d-live.part" % os.getpid())
        with open(live, "wb") as f:
            f.write(b"x")
        os.utime(live, (time.time() - 30,) * 2)
        second = bridge.Bridge(self.server.port, lambda: "k" * 24, lambda *a: {"name": "x"}, self.folder, log=lambda m: None)
        with self.assertRaises(OSError):
            second.start()   # the port is the first window's
        self.assertTrue(os.path.exists(live))
        if os.name != "nt":
            gone = os.path.join(self.folder, "bridge-%d-gone.part" % 2 ** 22)   # no such process
            with open(gone, "wb") as f:
                f.write(b"x")
            self.server.stop()
            self.server = bridge.Bridge(0, lambda: "k" * 24, lambda *a: {"name": "x"}, self.folder, log=lambda m: None).start()
            self.addCleanup(self.server.stop)
            self.assertFalse(os.path.exists(gone))
            self.assertTrue(os.path.exists(live))

    def test_an_upload_part_names_its_process(self):
        seen = []
        real = bridge.tempfile.mkstemp
        with mock.patch.object(bridge.tempfile, "mkstemp", lambda **kw: (seen.append(kw["prefix"]), real(**kw))[1]):
            post(self.server.port, "k" * 24, b"G1\n", False)
        self.assertEqual(seen, ["bridge-%d-" % os.getpid()])

    def test_a_restart_keeps_a_live_uploads_temp_file(self):
        live, old = os.path.join(self.folder, "bridge-live.part"), os.path.join(self.folder, "bridge-old.part")
        for path in (live, old):
            with open(path, "wb") as f:
                f.write(b"x")
        os.utime(old, (time.time() - bridge.STALE_PART_S - 60,) * 2)
        self.server.stop()
        self.server = bridge.Bridge(0, lambda: "k" * 24, lambda *a: {"name": "x"}, self.folder, log=lambda m: None).start()
        self.addCleanup(self.server.stop)
        self.assertTrue(os.path.exists(live))
        self.assertFalse(os.path.exists(old))

    def test_version_answers_like_octoprint(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        conn.request("GET", "/api/version", headers={"Host": "127.0.0.1:%d" % self.server.port, "X-Api-Key": "k" * 24})
        reply = conn.getresponse()
        self.assertEqual(reply.status, 200)
        self.assertTrue(json.loads(reply.read())["text"].startswith("OctoPrint"))
        conn.close()


class PrintHostMode(unittest.TestCase):
    """Print / Send through OrcaSlicer's print host with two saved U1s, the preset on the bridge."""

    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=__import__("pathlib").Path(tempfile.mkdtemp())))

    def setUp(self):
        self.a, self.b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        with open(self.path, "w") as f:
            f.write(SAMPLE)
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1",
                                               "slicing_pipeline_plugin": '"U1 print setup"'})
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["bridge"].DEFAULT_PORT = 0   # a free port: never the real one an OrcaSlicer may hold
        self.cap = self.ns["U1PrintSetup"]()
        self.store = self.ns["get_store"](self.cap)
        self.store.update({"printers": [{"name": "Left", "host": self.a.host, "api_key": ""},
                                        {"name": "Right", "host": self.b.host, "api_key": ""}],
                           "spoolman_url": "http://spoolman.test:7912"})
        self.ns["sync_bridge"]()
        self.port, self.key = self.ns["_bridge"].port, self.ns["bridge_key"]()
        self.windows = []

    def window(self, pick=None, cancel=False):
        def create(html, on_message=None, on_submit=None, **kw):
            w = (fakes.FakeWindow(on_message, on_submit, {"cancelled": True}) if cancel
                 else PickerWindow(on_message, on_submit, answer(pick), pick))
            w.html = html
            self.windows.append(w)
            if cancel:
                on_submit({"cancelled": True})
            return w
        self.orca.host.ui.create_window = create

    def run_setup(self, host="OctoPrint"):
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host=host, output_name="part.gcode",
                                    config_value=lambda k: {"print_host": "127.0.0.1:%d" % self.port,
                                                            "printhost_apikey": self.key}.get(k, ""))
        return self.cap.execute(ctx)

    def orca_uploads(self, start=True):
        """What OrcaSlicer does after the print setup: its own upload to the preset's print host (the bridge)."""
        with open(self.path, "rb") as f:
            return post(self.port, self.key, f.read(), start)

    def test_print_to_the_second_u1_goes_there_with_no_error(self):
        self.window(pick=1)
        result = self.run_setup()
        self.assertEqual(result.status, "success", result.message)   # no "sent elsewhere" error any more
        self.assertEqual(self.b.scripts, [])
        self.assertEqual((self.a.scripts, self.a.uploads, self.b.uploads), ([], {}, {}))   # OrcaSlicer uploads next
        with open(self.path) as f:
            text = f.read().rstrip()
        self.assertEqual(text.splitlines()[-2], bridge.route_line(self.b.host, self.key))
        self.assertNotIn("127.0.0.1", text)   # U1-056: an opaque id, never the address
        self.assertEqual(self.orca_uploads()[0], 201)
        self.assertIn("SET_PRINT_EXTRUDER_MAP", " ".join(self.b.scripts))
        self.assertEqual([step for step, _ in self.b.order], ["upload", "gcode", "start"])
        self.assertIn("part.gcode", self.b.uploads)
        self.assertEqual(self.b.started, ["part.gcode"])
        self.assertEqual((self.a.uploads, self.a.started), ({}, []))
        self.assertEqual(self.store.effective()["active_printer"], self.b.host)
        job, = self.ns["service"]().ledger.jobs.values()   # Spoolman usage booked against the U1 that prints it
        self.assertEqual((job.host, job.path, job.printer_name), (self.ns["usage"].printer_ident(self.b.host),
                                                                 "part.gcode", "Right U1"))
        self.assertEqual(job.others, ("Left U1",))

    def test_print_to_the_first_u1(self):
        self.store.update({"active_printer": self.b.host})
        self.window(pick=0)
        self.assertEqual(self.run_setup().status, "success")
        self.assertEqual(self.data()["printers"], [{"name": "Left", "address": self.a.host},
                                                   {"name": "Right", "address": self.b.host}])   # never the bridge
        self.assertEqual(self.orca_uploads()[0], 201)
        self.assertEqual((self.a.started, self.b.started, self.b.uploads), (["part.gcode"], [], {}))
        job, = self.ns["service"]().ledger.jobs.values()
        self.assertEqual(job.host, self.ns["usage"].printer_ident(self.a.host))

    def test_send_uploads_without_starting(self):
        self.window(pick=1)
        self.assertEqual(self.run_setup().status, "success")
        self.assertEqual(self.orca_uploads(start=False)[0], 201)
        self.assertIn("part.gcode", self.b.uploads)
        self.assertEqual(self.b.started, [])

    def test_export_is_left_alone(self):
        self.window(pick=1)
        result = self.run_setup(host="File")
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(self.windows, [])
        with open(self.path) as f:
            self.assertNotIn("send to", f.read())
        self.assertEqual((self.a.scripts, self.b.scripts), ([], []))

    def test_cancel_sends_nothing(self):
        self.window(cancel=True)
        result = self.run_setup()
        self.assertEqual(result.status, "failure")
        self.assertIn("cancelled", result.message)
        with open(self.path) as f:
            self.assertNotIn("send to", f.read())
        self.assertEqual((self.a.scripts, self.b.scripts, self.a.uploads, self.b.uploads), ([], [], {}, {}))

    def test_busy_u1_stores_the_file_and_starts_nothing(self):
        """Upload and Print to a busy U1: the file is stored for later, the print isn't started, and OrcaSlicer is told."""
        self.window(pick=1)
        self.assertEqual(self.run_setup().status, "success")
        self.b.state = "printing"
        status, body = self.orca_uploads()
        self.assertEqual(status, 409)
        self.assertIn("nothing is started", body["error"])
        self.assertIn("Files", body["error"])
        self.assertEqual(list(self.b.uploads), ["part.gcode"])
        self.assertEqual(self.b.started, [])

    def test_upload_only_to_a_busy_u1_is_stored(self):
        self.window(pick=1)
        self.assertEqual(self.run_setup().status, "success")
        self.b.state = "printing"
        self.assertEqual(self.orca_uploads(start=False)[0], 201)
        self.assertEqual((list(self.b.uploads), self.b.started), (["part.gcode"], []))

    def test_the_name_a_busy_u1_prints_is_refused(self):
        self.window(pick=1)
        self.assertEqual(self.run_setup().status, "success")
        self.b.state = "printing"   # the fake prints a.gcode
        with open(self.path, "rb") as f:
            status, body = post(self.port, self.key, f.read(), False, name="a.gcode")
        self.assertEqual(status, 409)
        self.assertIn("is printing a.gcode now", body["error"])
        self.assertEqual(self.b.uploads, {})

    def test_unknown_route_is_refused(self):
        with open(self.path, "a") as f:
            f.write("\n" + bridge.route_line("10.9.9.9:7125", self.key) + "\n")
        status, body = self.orca_uploads()
        self.assertEqual(status, 409)
        self.assertIn("no longer in Settings", body["error"])

    def test_a_file_without_a_route_goes_to_the_u1_in_use(self):
        self.store.update({"active_printer": self.b.host})
        self.assertEqual(self.orca_uploads()[0], 201)
        self.assertEqual((self.b.started, self.a.uploads), (["part.gcode"], {}))

    def test_tab_never_targets_the_bridge(self):
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": "127.0.0.1:%d" % self.port}.get(k)
        self.store.update({"active_printer": self.a.host})
        page = self.ns["U1ControlPage"]()
        self.assertEqual(page._target().host, self.a.host)
        self.assertEqual(self.ns["preset_address"]()[0], self.a.host)

    def data(self):
        return json.loads(re.search(r'id="u1-boot">(.*?)</script>', self.windows[0].html, re.S).group(1))["data"]


class AutomagicBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=__import__("pathlib").Path(tempfile.mkdtemp())))

    def page(self, preset, printers, system=False):
        orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "host_type": "octoprint",
                                          "slicing_pipeline_plugin": '"U1 print setup"', **preset})
        ns = fakes.load_wheel(self.artifact)
        ns["bridge"].DEFAULT_PORT = 0
        bundle = orca.host.preset_bundle()
        real = bundle.current_printer_preset
        if system:
            def current():
                p = real()
                p.is_system = True
                return p
            bundle.current_printer_preset = current
        page = ns["U1ControlPage"]()
        self.addCleanup(page.on_unload)
        page._settings().update({"printers": printers})
        ns["sync_bridge"]()
        return orca, ns, page

    TWO = [{"name": "Left", "host": "10.0.0.5", "api_key": "a"}, {"name": "Right", "host": "10.0.0.6", "api_key": "b"}]

    def test_several_u1s_point_the_preset_at_the_bridge(self):
        orca, ns, page = self.page({"print_host": "10.0.0.5"}, self.TWO)
        page._auto_pipeline()
        self.assertTrue(wait_for(lambda: orca.printer_calls))
        port = ns["_bridge"].port
        self.assertEqual(orca.printer_calls, [{"print_host": "127.0.0.1:%d" % port, "printhost_apikey": ns["bridge_key"](),
                                               "printer_agent": "u1control"}])   # an agent keeps the filament sync button
        self.assertTrue(page._settings().effective()["bridge_used"])
        self.assertTrue(any("Print and Send go to the U1 you pick" in n for n in orca.notifications))
        page._auto_pipeline()   # on the bridge now: nothing more
        time.sleep(0.2)
        self.assertEqual(len(orca.printer_calls), 1)

    def test_the_bridge_preset_trades_its_moonraker_agent_for_ours(self):
        """OrcaSlicer's Moonraker agent polls the preset's host even with printer agents off; on the bridge it must not,
        and with no agent the sidebar's filament sync button is gone."""
        orca, ns, page = self.page({"print_host": "10.0.0.5", "printer_agent": "snapmaker"}, self.TWO)
        page._auto_pipeline()
        self.assertTrue(wait_for(lambda: orca.printer_calls))
        self.assertEqual(orca.printer_calls[0]["printer_agent"], "u1control")
        self.assertEqual(orca.printer_calls[0]["print_host"], "127.0.0.1:%d" % ns["_bridge"].port)

    def test_a_0_30_0_bridge_preset_still_on_moonraker_is_fixed(self):
        orca, ns, page = self.page({"print_host": "127.0.0.1:0", "printer_agent": "moonraker"}, self.TWO)
        port, key = ns["_bridge"].port, ns["bridge_key"]()
        bundle = orca.host.preset_bundle()
        real = bundle.current_printer_preset

        def current():   # already on the running bridge with its key, as 0.30.0 left it
            p = real()
            values = {"print_host": "127.0.0.1:%d" % port, "printhost_apikey": key, "printer_agent": "moonraker"}
            p.config_value = lambda k: values.get(k, {"name": "My U1", "printer_model": "Snapmaker U1", "host_type": "octoprint"}.get(k))
            return p
        bundle.current_printer_preset = current
        page._auto_pipeline()
        self.assertTrue(wait_for(lambda: orca.printer_calls))
        self.assertEqual(orca.printer_calls[0]["printer_agent"], "u1control")

    def test_a_bridge_preset_already_on_our_agent_is_left_alone(self):
        orca, ns, page = self.page({"print_host": "127.0.0.1:0"}, self.TWO)
        port, key = ns["_bridge"].port, ns["bridge_key"]()
        bundle = orca.host.preset_bundle()
        real = bundle.current_printer_preset

        def current():
            p = real()
            values = {"print_host": "127.0.0.1:%d" % port, "printhost_apikey": key, "printer_agent": "u1control"}
            p.config_value = lambda k: values.get(k, {"name": "My U1", "printer_model": "Snapmaker U1", "host_type": "octoprint"}.get(k))
            return p
        bundle.current_printer_preset = current
        page._auto_pipeline()
        time.sleep(0.2)
        self.assertEqual(orca.printer_calls, [])

    def test_a_key_that_cant_be_saved_is_not_called_a_port_problem(self):
        orca, ns, page = self.page({"print_host": "10.0.0.5"}, [])
        page._settings().update({"printers": self.TWO})
        with mock.patch.object(ns["bridge"].tempfile, "mkstemp", side_effect=PermissionError(13, "Permission denied")):
            ns["sync_bridge"]()
        self.assertIsNone(ns["_bridge"])
        self.assertIn("key not saved", ns["_bridge_error"])
        self.assertNotIn("port", ns["_bridge_error"])

    def test_an_unreadable_key_never_reaches_the_preset(self):
        orca, ns, page = self.page({"print_host": "10.0.0.5"}, self.TWO)
        with mock.patch.object(ns["bridge"], "read_key", return_value=""):
            page._auto_pipeline()
        time.sleep(0.3)
        self.assertEqual(orca.printer_calls, [])

    def test_system_preset_is_never_changed(self):
        orca, ns, page = self.page({"print_host": "10.0.0.5"}, self.TWO, system=True)
        page._auto_pipeline()
        self.assertTrue(wait_for(lambda: any("save a copy" in m.get("text", "") for m in getattr(page, "posted", []))))
        time.sleep(0.2)
        self.assertEqual(orca.printer_calls, [])

    def test_one_u1_keeps_the_direct_address_and_no_bridge(self):
        orca, ns, page = self.page({"print_host": "10.0.0.5"}, self.TWO[:1])
        self.assertIsNone(ns["_bridge"])
        page._auto_pipeline()
        time.sleep(0.3)
        self.assertEqual(orca.printer_calls, [])

    def test_back_to_one_u1_restores_its_address(self):
        orca, ns, page = self.page({"print_host": "127.0.0.1:8766"}, self.TWO[1:])
        ns["bridge"].DEFAULT_PORT = 8766   # not running with one U1: the preset still names the default port
        page._auto_pipeline()
        self.assertTrue(wait_for(lambda: orca.printer_calls))
        self.assertEqual(orca.printer_calls, [{"print_host": "10.0.0.6", "printhost_apikey": "b"}])

    def test_expert_mode_writes_no_bridge(self):
        orca, ns, page = self.page({"print_host": "10.0.0.5"}, self.TWO)
        page._settings().update({"mode": "expert", "auto_add_pipeline": False})
        page._auto_pipeline()
        time.sleep(0.3)
        self.assertEqual(orca.printer_calls, [])

    def test_bridge_is_asked_for_at_load_only_with_two_u1s(self):
        # GitHub #198: one U1 needs no bridge; a second one saved later asks for 127.0.0.1 then (sync_bridge), as a
        # refused socket gets no runtime prompt. With two saved, the load asks for it.
        for printers, asked in ((self.TWO, True), (self.TWO[:1], False)):
            orca, ns, page = self.page({}, printers)
            ns["U1Control"]().register_capabilities()
            self.assertEqual("http://127.0.0.1" in orca.permission_requests[-1]["network_http"], asked)


class RequirementsModeOff(unittest.TestCase):
    def test_printer_agents_off_is_never_missing(self):
        items = requirements.check(False, {"kind": "stock"}, "", "none", {"installed": False})
        agents = next(i for i in items if i["id"] == requirements.PRINTER_AGENTS)
        self.assertEqual(agents["status"], "unknown")   # shown as Optional, never as missing or an error
        self.assertEqual(next(i for i in requirements.check(True, {}, "", "")
                              if i["id"] == requirements.PRINTER_AGENTS)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
