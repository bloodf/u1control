"""Regression tests for the code-review fixes (urgent commands, RFID safety, races, websocket, build)."""

import http.server
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import gcode  # noqa: E402
import moonraker  # noqa: E402
import service as service_mod  # noqa: E402
import u1  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402


def make_service(test, fake, **target):
    pub = []
    svc = Service(pub.append, log=lambda m: None)
    test.addCleanup(svc.close)
    svc.set_target(Target(fake.host, **target))
    return svc, pub


def call(test, svc, pub, cmd, **args):
    rid = len(pub) + 5000
    svc.submit(rid, cmd, args, svc.generation)
    test.assertTrue(wait_for(lambda: any(m.get("id") == rid for m in pub)))
    return next(m for m in pub if m.get("id") == rid)


class UrgentTests(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)

    def test_estop_not_queued_behind_slow_command(self):
        svc, pub = make_service(self, self.fake)
        release = threading.Event()
        svc.cmd_slow = lambda: release.wait(10)
        self.addCleanup(release.set)
        svc.submit(1, "slow", {})
        time.sleep(0.2)
        calls = []
        svc.client.ws_call = lambda method, params=None, timeout=None: calls.append(method) or {"result": "ok"}
        started = time.monotonic()
        svc.submit(2, "emergency_stop", {})
        self.assertTrue(wait_for(lambda: any(m.get("id") == 2 for m in pub), 2))
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(calls, ["printer.emergency_stop"])
        self.assertEqual(self.fake.scripts, [])   # websocket worked: no M112 needed
        self.assertFalse(any(m.get("id") == 1 for m in pub))   # the slow job still holds the worker

    def test_estop_falls_back_to_m112(self):
        svc, pub = make_service(self, self.fake)
        svc.client.ws_call = mock.Mock(side_effect=PrinterError("no websocket"))
        self.assertNotIn("error", call(self, svc, pub, "emergency_stop"))
        self.assertEqual(self.fake.scripts, ["M112"])

    def test_connect_not_queued_behind_a_long_console_command(self):
        svc, pub = make_service(self, self.fake)
        release = threading.Event()
        svc.cmd_slow = lambda: release.wait(10)
        self.addCleanup(release.set)
        svc.submit(1, "slow", {})
        time.sleep(0.2)
        svc.submit(2, "connect", {})
        self.assertTrue(wait_for(lambda: any(m.get("id") == 2 for m in pub), 3))
        self.assertIn("result", next(m for m in pub if m.get("id") == 2))

    def test_power_loss_discard_waits_for_an_idle_printer(self):
        fake = fakes.FakePrinter(state="printing")
        self.addCleanup(fake.close)
        svc, pub = make_service(self, fake)
        self.assertIn("error", call(self, svc, pub, "power_loss", action="discard"))
        self.assertEqual(fake.scripts, [])

    def test_address_login_is_dropped(self):
        self.assertEqual(moonraker.normalize_host("http://user:secret@192.168.1.5:7125/u1"), "http://192.168.1.5:7125/u1")

    def test_unknown_klippy_state_is_not_a_running_print(self):
        import agent
        for state, want in (("startup", "PREPARE"), ("shutdown", "FAILED"), ("ready", "IDLE"), ("unknown", "PREPARE")):
            self.assertEqual(agent.push_status({"state": state})["print"]["gcode_state"], want, state)

    def test_pause_and_cancel_are_urgent(self):
        self.assertTrue({"pause", "cancel", "emergency_stop"} <= set(service_mod.URGENT))


class SpoolSafetyTests(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)

    def test_auto_follow_skips_official_and_tagged_heads(self):
        svc, pub = make_service(self, self.fake, spoolman_url="http://" + self.fake.host)
        svc.touch()
        self.assertTrue(wait_for(lambda: svc.last_view is not None))
        writes, patches = len(self.fake.scripts), len(self.fake.patches)
        self.fake.task["filament_color_rgba"][0] = "EE1111FF"   # head 0 is an official spool
        self.fake.task["filament_color_rgba"][3] = "EE1111FF"   # head 3 carries a third-party tag
        self.fake.tags[3] = {"VENDOR": "Polymaker", "MAIN_TYPE": "PLA", "RGB_1": 0xEE1111, "COLOR_NUMS": 1}
        end = time.time() + 5
        while time.time() < end:
            svc.touch()
            time.sleep(0.3)
        self.assertEqual((len(self.fake.scripts), len(self.fake.patches)), (writes, patches))
        self.assertEqual(svc.bindings, {})

    def test_force_only_when_asked(self):
        svc, pub = make_service(self, self.fake, spoolman_url="http://" + self.fake.host)
        call(self, svc, pub, "connect")
        call(self, svc, pub, "bind_spool", head=0, spool_id=9, reset_pa=True)
        self.assertNotIn("FORCE", self.fake.scripts[-1])
        call(self, svc, pub, "bind_spool", head=0, spool_id=9, force=True, reset_pa=True)
        self.assertTrue(self.fake.scripts[-1].endswith("FORCE=1"))

    def test_head_range(self):
        svc, pub = make_service(self, self.fake, spoolman_url="http://" + self.fake.host)
        for cmd, args in (("bind_spool", {"head": 4, "spool_id": 7}), ("unbind_spool", {"head": -1}),
                          ("load", {"head": 9}), ("unload", {"head": 4}), ("reread_rfid", {"head": 7})):
            self.assertIn("bad toolhead", call(self, svc, pub, cmd, **args).get("error", ""), cmd)
        self.assertEqual(self.fake.scripts, [])

    def test_default_target_name(self):
        self.assertEqual(Target("h").name, "Snapmaker U1")


class UsageTests(unittest.TestCase):
    def run_print(self, remember, filename="a.gcode"):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        svc, pub = make_service(self, fake, spoolman_url="http://" + fake.host)
        call(self, svc, pub, "connect")
        call(self, svc, pub, "bind_spool", head=3, spool_id=7, reset_pa=True)
        if remember:
            svc.remember_job(filename, {1: 3}, [{"index": 1, "weight": 2.0}])
        fake.state = "printing"
        svc.touch()
        self.assertTrue(wait_for(lambda: svc.last_state == "printing", 6))
        fake.state = "complete"
        svc.touch()
        self.assertTrue(wait_for(lambda: svc.last_state == "complete", 6))
        time.sleep(0.5)
        return fake, pub

    def test_case_insensitive_path_match_and_notice(self):
        fake, pub = self.run_print(True, "gcodes/A.GCODE")
        self.assertEqual(fake.uses, [(7, {"use_weight": 2.0})])
        self.assertTrue(any("Spoolman updated" in m.get("text", "") for m in pub))

    def test_same_name_in_another_folder_is_another_job(self):
        fake, pub = self.run_print(True, "Some/Dir/a.gcode")   # the printer reports "a.gcode" in the root
        self.assertEqual(fake.uses, [])

    def test_no_guessing_without_a_known_job(self):
        fake, pub = self.run_print(False)
        self.assertEqual(fake.uses, [])   # metadata weights are no longer trusted
        self.assertFalse(any("Spoolman updated" in m.get("text", "") for m in pub))

    def test_job_key(self):
        self.assertEqual(service_mod.job_key("Dir\\Sub/Part.GCode"), "dir/sub/part.gcode")
        self.assertEqual(service_mod.job_key("/gcodes/Part.gcode"), "part.gcode")


class GenerationTests(unittest.TestCase):
    def test_stale_status_dropped(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        other = fakes.FakePrinter()
        self.addCleanup(other.close)
        pub = []
        svc = Service(pub.append, log=lambda m: None)
        self.addCleanup(svc.close)
        svc.set_target(Target(fake.host))
        gen = svc.generation
        real_query = svc.client.query

        def slow_query(objects):
            result = real_query(objects)
            svc.set_target(Target(other.host))   # the user switched printers while we were asking
            return result
        svc.client.query = slow_query
        svc.firmware = {"kind": "stock", "version": ""}
        svc._push_status()
        self.assertEqual(svc.generation, gen + 1)
        self.assertIsNone(svc.last_view)
        self.assertEqual([m for m in pub if m.get("type") == "status"], [])


class _Dummy:
    host = "127.0.0.1:1"


class DownloadTests(unittest.TestCase):
    def test_streams_without_overwriting(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        fake.files["camera/t.mp4"] = b"x" * (3 * 1024 * 1024)
        home = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            svc, pub = make_service(self, fake)
            first = call(self, svc, pub, "download", path="camera/t.mp4")["result"]
            second = call(self, svc, pub, "download", path="camera/t.mp4")["result"]
        self.assertEqual(os.path.basename(first), "t.mp4")
        self.assertEqual(os.path.basename(second), "t (1).mp4")
        self.assertEqual(os.path.getsize(second), 3 * 1024 * 1024)

    def test_body_cut_short_is_not_saved_as_complete(self):
        class Short:
            headers = {"Content-Length": "10"}
            def __init__(self):
                self.parts = [b"12345", b""]
            def read(self, n):
                return self.parts.pop(0)
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        client = Moonraker("192.168.1.5", opener=types.SimpleNamespace(open=lambda req, timeout=None: Short()))
        with self.assertRaises(PrinterError) as e:
            client.download_to("camera/t.mp4", lambda: open(os.devnull, "wb"))
        self.assertIn("5 of 10", str(e.exception))

    @staticmethod
    def streaming(parts, length=None):
        class Stream:
            headers = {"Content-Length": length} if length else {}
            def read(self, n):
                return parts.pop(0) if parts else b""
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        client = Moonraker("192.168.1.5", opener=types.SimpleNamespace(open=lambda req, timeout=None: Stream()))
        client.base = client.candidates[0]   # the port is known: every read is the download's
        return client

    def test_download_announced_over_the_limit_creates_nothing(self):
        opened = []
        client = self.streaming([b"x" * 10], length="11")
        with self.assertRaises(moonraker.DownloadTooLarge):
            client.download_to("camera/t.mp4", lambda: opened.append(1), limit=10)
        self.assertEqual(opened, [])

    def test_download_streaming_past_the_limit_stops(self):
        written = []

        class Out:
            def write(self, data):
                written.append(data)
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        client = self.streaming([b"x" * 6, b"x" * 6, b"x" * 6])   # no length: only the stream tells
        with self.assertRaises(moonraker.DownloadTooLarge):
            client.download_to("camera/t.mp4", Out, limit=10)
        self.assertEqual(sum(map(len, written)), 6)

    def test_download_over_the_limit_leaves_no_file(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        fake.files["camera/big.mp4"] = b"x" * 2048
        home = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}), \
                mock.patch.object(Moonraker.download_to, "__defaults__", (30, 1024)):
            svc, pub = make_service(self, fake)
            reply = call(self, svc, pub, "download", path="camera/big.mp4")
        self.assertEqual(reply.get("error"), "big.mp4 is larger than 1 kB; nothing was saved")
        self.assertEqual(os.listdir(os.path.join(home, "Downloads", "u1control")), [])

    def test_download_limit_message_names_the_file_and_the_limit(self):
        client = self.streaming([b"x"], length=str(5 * 1024 ** 3))
        with self.assertRaises(moonraker.DownloadTooLarge) as e:
            client.download_to("timelapse/sub/print_20261126120000.mp4", lambda: None)
        self.assertEqual(str(e.exception), "print_20261126120000.mp4 is larger than 4 GB; nothing was saved")
        self.assertEqual([moonraker._size_text(n) for n in (4 * 1024 ** 3, 512 * 1024 ** 2, 1024, 1000)],
                         ["4 GB", "512 MB", "1 kB", "1000 B"])

    def test_download_past_the_limit_removes_its_part_file(self):
        folder = tempfile.mkdtemp()
        svc = types.SimpleNamespace(_client=lambda: self.streaming([b"x" * 6, b"x" * 6]))
        import files
        with mock.patch.object(files, "download_folder", return_value=folder), \
                mock.patch.object(Moonraker.download_to, "__defaults__", (30, 10)):
            with self.assertRaises(moonraker.DownloadTooLarge):
                files.FilesMixin.cmd_download(svc, "camera/t.mp4")
        self.assertEqual(os.listdir(folder), [])

    def test_failed_download_leaves_nothing(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        home = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            svc, pub = make_service(self, fake)
            self.assertIn("error", call(self, svc, pub, "download", path="camera/missing.mp4"))
        self.assertEqual(os.listdir(os.path.join(home, "Downloads", "u1control")), [])


class ApiKeyTests(unittest.TestCase):
    def test_line_breaks_in_the_key_never_reach_a_header(self):
        client = Moonraker("192.168.1.5", api_key=" abc123\r\nX-Injected: 1\t\x00 ")
        self.assertEqual(client.api_key, "abc123X-Injected:1")
        self.assertEqual(client._headers()["X-Api-Key"], "abc123X-Injected:1")

    def test_websocket_handshake_has_one_key_header(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        client = Moonraker("192.168.1.5", api_key="abc\r\nX-Injected: 1")
        client.base = client.candidates[0]   # no port probe
        # the peer has already said all it will (nothing): the handshake read sees the end at once. No thread, no
        # timing: what the client sends still lands in b's receive buffer.
        b.shutdown(socket.SHUT_WR)
        with mock.patch.object(moonraker, "ask_host_wide"), \
                mock.patch.object(moonraker.socket, "create_connection", return_value=a), \
                self.assertRaises(PrinterError):   # the peer closes before answering: the handshake fails
            client.ws_call("server.info", timeout=2)
        b.settimeout(2)
        sent = b.recv(65536).decode()
        self.assertIn("X-Api-Key: abcX-Injected:1\r\n", sent)
        self.assertNotIn("\r\nX-Injected", sent)


class WebsocketTests(unittest.TestCase):
    @staticmethod
    def frame(opcode, payload, fin=True):
        return struct.pack("!BB", (0x80 if fin else 0) | opcode, len(payload)) + payload

    def test_leftover_bytes_ping_and_binary(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        text = json.dumps({"id": 1, "result": "ok"}).encode()
        # frames that arrived together with the handshake headers are the start of the stream
        reader = moonraker._Reader(a, self.frame(0x9, b"hi") + self.frame(0x2, b"\x00\x01") + self.frame(0x1, text))
        self.assertEqual(json.loads(moonraker._ws_recv(reader)), {"id": 1, "result": "ok"})
        b.settimeout(1)
        pong = b.recv(64)
        self.assertEqual(pong[0], 0x8A)   # masked pong echoing the ping payload
        mask = pong[2:6]
        self.assertEqual(bytes(c ^ mask[i % 4] for i, c in enumerate(pong[6:])), b"hi")

    def test_handshake_split(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(b"HTTP/1.1 101 Switching\r\nUpgrade: websocket\r\n\r\n" + self.frame(0x1, b"{}"))
        head, rest = moonraker._read_handshake(a)
        self.assertTrue(head.startswith(b"HTTP/1.1 101"))
        self.assertEqual(rest, self.frame(0x1, b"{}"))


class _NotFound(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(self.server.code)
        self.send_header("Content-Length", "0")
        self.end_headers()


class PortFallbackTests(unittest.TestCase):
    def serve(self, code):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _NotFound)
        server.code = code
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d" % server.server_address[1]

    def test_next_candidate_on_404_502_503(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        for code in (404, 502, 503):
            mr = Moonraker(fake.host)
            mr.candidates = [self.serve(code), "http://" + fake.host]
            self.assertEqual(mr.info()["hostname"], "u1")
            self.assertEqual(mr.base, "http://" + fake.host)

    def test_other_errors_and_chosen_base_still_raise(self):
        mr = Moonraker("127.0.0.1:1")
        mr.candidates = [self.serve(500), self.serve(200)]
        with self.assertRaises(PrinterError):
            mr.info()
        mr = Moonraker("127.0.0.1:1")
        mr.base = self.serve(404)
        mr.candidates = [mr.base, self.serve(200)]
        with self.assertRaises(PrinterError):
            mr.info()


class GcodeFixTests(unittest.TestCase):
    def test_purifier_replaces_profile_line_before_first_layer(self):
        lines = ["PRINT_START", "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45", ";LAYER_CHANGE", "G1 X1",
                 "SET_PURIFIER_MODE MODE=0"]
        once = gcode.ensure_purifier(lines, "strong")
        self.assertEqual(once[:4], ["PRINT_START", "; u1control: purifier strong (was: SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45)",
                                    u1.PURIFIER["strong"], ";LAYER_CHANGE"])
        self.assertEqual(once[-1], "SET_PURIFIER_MODE MODE=0")   # the end G-code line is left alone
        self.assertEqual(gcode.ensure_purifier(once, "strong"), once)             # idempotent
        self.assertEqual(gcode.ensure_purifier(once, "off"), lines)               # "off" = as sliced
        self.assertIn(u1.PURIFIER["weak"], gcode.ensure_purifier(once, "weak"))   # re-run with another mode

    def test_purifier_reported_mode(self):
        lines = ["; filament_type = PLA", "G1 X1"]   # no PRINT_START: nothing was written
        _, mode = gcode.process(lines, gcode.settings(lines), {"purifier": "weak"})
        self.assertEqual(mode, "off")

    def test_lift_only_right_after_tool_change_block(self):
        lines = ["; print_sequence = by object", "; max_print_height = 270", "T0", "; Change Tool0 -> Tool1", "; note",
                 "G91", "G1 Z2.4 F600", "G90", "T1", "G1 X5", "G91", "G1 Z2.4 F600", "G90"]
        out = gcode.by_object_toolchange_lift(lines)
        self.assertEqual(out[5:8], ["; u1control: absolute tool-change lift (Snapmaker Orca #958)", "G90", "G1 Z2.4 F600"])
        self.assertEqual(out[-3:], ["G91", "G1 Z2.4 F600", "G90"])   # later unrelated relative lift untouched
        far = ["; print_sequence = by object", "; Change Tool0 -> Tool1", "G1 X5", "G91", "G1 Z2.4 F600", "G90"]
        self.assertEqual(gcode.by_object_toolchange_lift(far), far)  # not directly after the block

    def test_hop_without_max_height_stays_relative(self):
        """The 1.5 mm fallback hop with no max_print_height in the file: as an absolute Z1.5 the head would dive
        into the objects already printed, so it stays the relative hop it is."""
        lines = ["; print_sequence = by object", "; Change Tool0 -> Tool1", "G91", "G1 Z1.5 F600", "G90"]
        self.assertEqual(gcode.by_object_toolchange_lift(lines), lines)
        lines[3] = "G1 Z1 F600"
        self.assertEqual(gcode.by_object_toolchange_lift(lines), lines)

    def test_total_layers_by_layer_only(self):
        body = ["SET_PRINT_STATS_INFO TOTAL_LAYER=99", ";LAYER_CHANGE", ";LAYER_CHANGE"]
        self.assertIn("SET_PRINT_STATS_INFO TOTAL_LAYER=2", gcode.real_total_layers(["; print_sequence = by layer"] + body))
        self.assertEqual(gcode.real_total_layers(["; print_sequence = by object"] + body)[1], body[0])

    def test_split_list_commas_only_for_numbers(self):
        self.assertEqual(gcode.split_list("PLA,Matte;PETG"), ["PLA,Matte", "PETG"])
        self.assertEqual(gcode.split_list("Generic PLA, Silk"), ["Generic PLA, Silk"])
        self.assertEqual(gcode.split_list("45,70", numeric=True), ["45", "70"])
        self.assertEqual(gcode.split_list("45;70", numeric=True), ["45", "70"])


def build_modules():
    import build
    return build.MODULES


class SecondReviewTests(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)

    def test_print_of_the_gcodes_folder_itself_is_refused(self):
        svc, pub = make_service(self, self.fake)
        self.assertIn("bad path", call(self, svc, pub, "print_file", path="gcodes/")["error"])
        self.assertEqual(self.fake.started, [])

    def test_thumbnail_without_a_size_is_still_picked(self):
        svc, pub = make_service(self, self.fake)
        self.fake.thumbnails = [{"width": None, "height": None, "relative_path": ".thumbs/a.png"}]
        self.assertNotIn("failed", str(call(self, svc, pub, "thumbnail", path="gcodes/a.gcode").get("error")))

    def test_names_with_a_trailing_newline_are_refused(self):
        import extended
        import files
        for pattern, text in ((extended.VALUE_RE, "abc\n"), (extended.INPUT_NAME_RE, "ABC\n"),
                              (files.FOLDER_NAME_RE, "dir\n"), (files.THUMB_RE, "a.png\n")):
            self.assertIsNone(pattern.match(text), text)

    def test_gcode_write_replaces_the_file_whole(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.gcode")
            gcode.write(path, ["G28", "M104 S200"], "\n")
            with open(path) as f:
                self.assertEqual(f.read(), "G28\nM104 S200")
            with mock.patch.object(gcode.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    gcode.write(path, ["X"], "\n")
            with open(path) as f:
                self.assertEqual(f.read(), "G28\nM104 S200")   # the old file is untouched
            self.assertEqual(os.listdir(d), ["a.gcode"])        # no temp file left


class PluginFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=Path(tempfile.mkdtemp())))

    def load(self, **kw):
        orca = fakes.install_orca(**kw)
        return orca, fakes.load_wheel(self.artifact)

    def test_no_unprefixed_modules_in_sys_modules(self):
        code = ("import sys, json; sys.path.insert(0, %r); import fakes, build\n"
                "fakes.install_orca(); fakes.load_wheel(%r)\n"
                "print(json.dumps([m for m in build.MODULES if m in sys.modules]),"
                " '|', json.dumps(sorted(m for m in sys.modules if m.split('.')[0] == 'u1control')), sep='')"
                % (os.path.join(ROOT, "tests"), self.artifact))
        env = {**os.environ, "PYTHONPATH": os.path.join(ROOT, "scripts")}
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tempfile.mkdtemp(),
                             env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        bare, packaged = (json.loads(part) for part in out.stdout.strip().splitlines()[-1].split("|"))
        self.assertEqual(bare, [])   # no top-level u1 / gcode / settings / ... leaks into the shared interpreter
        # _assets too: imported with the package, not on first use (tests/test_audit_open.py)
        self.assertEqual(packaged, sorted(["u1control", "u1control._assets"] + ["u1control." + m for m in build_modules()]))

    def test_relative_imports(self):
        import build
        src = "import u1\nimport extended as ext\nfrom moonraker import X\n    import settings\nimport json\n"
        self.assertEqual(build.relative_imports(src), "from . import u1\nfrom . import extended as ext\n"
                         "from .moonraker import X\n    from . import settings\nimport json\n")

    def test_comment_lines_dropped_line_numbers_kept(self):
        import build
        src = '# head\nx = 1  # cut\n    # gone\ns = """\n# inside a string\n"""\n'
        out = build.strip_comments(src)
        self.assertEqual(out, '\nx = 1\n\ns = """\n# inside a string\n"""\n')
        self.assertEqual(out.count("\n"), src.count("\n"))
        src = '"""Module\ntext."""\nclass A:\n    """One."""\n    def f(self):\n        """Two\n        lines."""\n\n\ndef g():\n    """Only."""\n'
        out = build.strip_comments(src)   # docstrings blanked to "", every line kept, still valid
        self.assertEqual(out, '""\n\nclass A:\n    ""\n    def f(self):\n        ""\n\n\n\ndef g():\n    ""\n')
        compile(out, "x.py", "exec")

    def test_json_for_html(self):
        _, ns = self.load()
        text = ns["json_for_html"]({"a": "</script><!-- & <b>"})
        for ch in "<>&":
            self.assertNotIn(ch, text)
        self.assertEqual(json.loads(text), {"a": "</script><!-- & <b>"})

    def test_get_icon_rewrites_and_tolerates_missing_storage(self):
        orca, ns = self.load()
        page = ns["U1ControlPage"]()
        path = page.get_icon()
        with open(path, "w") as f:
            f.write("old")
        self.assertEqual(page.get_icon(), path)
        self.assertTrue(path.endswith("u1control-icon.png"))
        self.assertTrue(Path(path).read_bytes().startswith(b"\x89PNG"))
        orca.host.plugin.storage = mock.Mock(side_effect=RuntimeError("no storage"))
        fallback = page.get_icon()
        self.assertTrue(os.path.exists(fallback))

    def test_send_requires_print_host(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        with open(path, "w") as f:
            f.write(SAMPLE)
        _, ns = self.load()
        ctx = types.SimpleNamespace(step="post", gcode_path=path, host=fake.host, output_name="p.gcode",
                                    config_value=lambda k: "")
        result = ns["U1PrintSetup"]().execute(ctx)
        self.assertEqual(result.status, "failure")
        self.assertIn("no U1 address set", result.message)
        self.assertEqual(fake.scripts, [])

    def _hanging_ctx(self, fake, **extra):
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        with open(path, "w") as f:
            f.write(SAMPLE)
        return types.SimpleNamespace(step="post", gcode_path=path, host="OctoPrint", output_name="p.gcode",
                                     config_value=lambda k: {"print_host": fake.host}.get(k, ""), **extra)

    def _hanging_window(self, orca):
        windows = []

        class Window:
            def __init__(self, html, on_message=None, **kw):
                self.on_message, self.open, self.posted = on_message, True, []
                windows.append(self)
                on_message({"ready": True})

            def is_open(self):
                return self.open

            def close(self):
                self.open = False

            def post(self, data):
                self.posted.append(data)

        orca.host.ui.create_window = lambda html, **kw: Window(html, **kw)
        return windows

    def test_setup_window_cancelled_with_slicing(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        orca, ns = self.load()
        windows = self._hanging_window(orca)
        flag = threading.Event()
        threading.Timer(0.6, flag.set).start()
        result = ns["U1PrintSetup"]().execute(self._hanging_ctx(fake, cancelled=flag.is_set))
        self.assertEqual(result.status, "failure")
        self.assertIn("cancelled", result.message)
        self.assertFalse(windows[0].open)
        self.assertEqual(fake.scripts, [])

    def test_setup_window_times_out_and_refreshes_with_one_thread(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        orca, ns = self.load()
        windows = self._hanging_window(orca)
        ns["SETUP_TIMEOUT"] = 1.5   # the plugin's own value (the print setup reads it there)
        self.addCleanup(ns.__setitem__, "SETUP_TIMEOUT", 15 * 60)
        threading.Timer(0.4, lambda: [windows[0].on_message({"refresh": True}) for _ in range(5)]).start()
        result = ns["U1PrintSetup"]().execute(self._hanging_ctx(fake))
        self.assertEqual(result.status, "failure")
        self.assertIn("print setup timed out; nothing was sent", result.message)
        self.assertTrue(windows[0].posted)
        self.assertFalse(windows[0].open)
        self.assertEqual(fake.scripts, [])
        self.assertTrue(wait_for(lambda: not [t for t in threading.enumerate() if t.name == "u1control-refresh"], 3))

    def test_preset_updates_run_off_the_calling_thread(self):
        orca, ns = self.load(preset={"name": "Snapmaker U1 (0.4 nozzle)", "printer_model": "Snapmaker U1",
                                     "slicing_pipeline_plugin": ""})
        callers = []
        original = orca.host.preset.process.begin_update
        orca.host.preset.process.begin_update = lambda n: callers.append(threading.current_thread()) or original(n)
        page = ns["U1ControlPage"]()
        page.on_lifecycle_event(orca.LifecycleEvent.ProjectOpened, type("C", (), {"msg": ""})())
        self.assertTrue(wait_for(lambda: callers))
        self.assertIsNot(callers[0], threading.current_thread())
        self.assertEqual(callers[0].name, "u1control-presets")


    def _project_sync_rig(self, real=False):
        """project_auto_sync with the real sync path: a fake service whose status is read only after the plugin asks
        (touch), and sync_project recording what it was given. real: the real sync_project with its preset reads, only
        its write (projectsync.apply) recorded, with the plan it was given; "host": nothing replaced, the writes are
        the fake host's."""
        orca, ns = self.load()
        page = ns["U1ControlPage"]()
        page._settings().update({"mode": "expert", "project_auto_sync": True})
        applied, selected, done = [], [], threading.Event()

        class Svc:
            lock = threading.RLock()
            generation, spools, bindings, closed = 1, [], {}, False
            last_view = self.full()   # read before the opening: a spool changed since
            reads = 0
            def touch(self, page="tab"):
                self.reads += 1
            def submit(self, *a):
                pass
        svc = Svc()
        ns["service"] = lambda publish=None: svc
        ns["spooler_keeping_slots"] = lambda: False
        ns["bound_spool_lookup"] = lambda svc: None
        if real == "host":
            pass   # the real sync_project and projectsync.apply: the fake host's filament calls are the writes
        elif real:
            write = mock.patch.object(ns["projectsync"], "apply",
                                      side_effect=lambda planned, *a, **kw: (applied.append(planned), done.set(), ([], []))[2])
            write.start()
            self.addCleanup(write.stop)
        else:
            ns["sync_project"] = lambda heads, rfid, overrides, bound=None, **kw: (applied.append(heads), done.set(), ([], []))[2]
        page._select = lambda s: selected.append(threading.current_thread())
        opened = lambda: page.on_lifecycle_event(orca.LifecycleEvent.ProjectOpened, type("C", (), {"msg": ""})())
        return ns, page, svc, applied, selected, done, opened

    @staticmethod
    def full():
        """A complete status of the four heads (heads_read), as Service keeps it in last_view."""
        return {**u1.summarize({"print_task_config": fakes.task_config()}), "rfid": []}

    @staticmethod
    def partial():
        """A status read without print_task_config: empty heads, heads_read False."""
        return {**u1.summarize({"webhooks": {"state": "ready"}}), "rfid": []}

    def test_project_opened_applies_a_fresh_status_of_the_selected_u1(self):
        # project_auto_sync: on a project's opening the plugin runs the sync itself (no tab needed), with the U1
        # selected on the UI thread and a status read after the opening, never the one it already had
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        page._settings().update({"project_auto_sync": False})
        opened()
        self.assertFalse(done.wait(0.5), "off: nothing")
        self.assertEqual(selected, [])
        page._settings().update({"project_auto_sync": True})
        opened()
        self.assertEqual(selected, [threading.current_thread()], "the printer presets are read on the UI thread")
        self.assertFalse(done.wait(0.6), "the cached status is not applied")
        self.assertTrue(svc.reads > 0, "the service is kept reading")
        svc.last_view = fresh = self.full()
        self.assertTrue(done.wait(5))
        self.assertEqual(len(applied), 1)
        self.assertIs(applied[0], fresh["heads"])

    def test_project_auto_sync_is_off_by_default_in_automagic_too(self):
        ns, page, *_ = self._project_sync_rig()
        self.assertIs(ns["settings"].automagic_values()["project_auto_sync"], False)
        page._settings().update({"mode": "automagic"})
        self.assertIs(page._settings().effective()["project_auto_sync"], False)

    def test_project_opened_waits_past_a_partial_status_for_a_complete_one(self):
        # A status without the heads' records (print_task_config) is no reading of the toolheads: the wait goes on
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        opened()
        svc.last_view = self.partial()
        self.assertFalse(done.wait(1), "a partial status does not end the wait")
        svc.last_view = fresh = self.full()
        self.assertTrue(done.wait(5))
        self.assertEqual(len(applied), 1)
        self.assertIs(applied[0], fresh["heads"])

    def test_project_opened_without_a_complete_status_gives_up_in_time(self):
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        ns["PROJECT_SYNC_WAIT"] = 1
        opened()
        svc.last_view = self.partial()
        self.assertTrue(wait_for(lambda: not [t for t in threading.enumerate() if t.name == "u1control-project-sync"], 5))
        self.assertEqual(applied, [], "only partial reads: nothing applied, the wait ended")

    def test_project_opened_drops_the_sync_when_the_project_or_u1_changes(self):
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        opened()
        svc.generation += 1   # another U1 selected during the wait
        svc.last_view = self.full()
        self.assertFalse(done.wait(1), "a status of another U1 is dropped")
        opened()
        opened()   # a second project opens before the status: only the last opening applies
        svc.last_view = fresh = self.full()
        self.assertTrue(done.wait(5))
        time.sleep(0.6)
        self.assertEqual(len(applied), 1)
        self.assertIs(applied[0], fresh["heads"])

    def test_project_opened_drops_the_sync_when_the_plugin_closes(self):
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        opened()
        svc.closed = True   # on_unload closed the service during the wait
        svc.last_view = self.full()
        self.assertFalse(done.wait(1))
        self.assertTrue(wait_for(lambda: not [t for t in threading.enumerate() if t.name == "u1control-project-sync"], 3))

    def test_project_opened_waits_for_a_preset_edit_of_the_same_event(self):
        # _auto_pipeline can hold _presets_lock for the same ProjectOpened: the sync waits for it instead of dropping
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        lock = ns["_presets_lock"]
        self.assertTrue(lock.acquire(timeout=5))
        try:
            opened()
            svc.last_view = self.full()
            self.assertFalse(done.wait(1), "waits while the other edit runs")
            svc.last_view = latest = self.full()   # a head changed while the lock was held
        finally:
            lock.release()
        self.assertTrue(done.wait(5))
        self.assertEqual(len(applied), 1)
        self.assertIs(applied[0], latest["heads"], "the latest complete status, not the one seen before the wait")

    def _held_then(self, change):
        """Opening while _presets_lock is held; a fresh complete status arrives, change() runs, the lock goes."""
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        lock = ns["_presets_lock"]
        self.assertTrue(lock.acquire(timeout=5))
        try:
            opened()
            svc.last_view = self.full()
            self.assertFalse(done.wait(0.6))
            change(ns, page, svc)
        finally:
            lock.release()
        self.assertTrue(wait_for(lambda: not [t for t in threading.enumerate() if t.name == "u1control-project-sync"], 5))
        return applied, page

    def test_project_opened_checks_again_after_waiting_for_the_lock(self):
        # Whatever changed during the lock wait is read again before the project is written
        applied, _ = self._held_then(lambda ns, page, svc: setattr(svc, "last_view", self.partial()))
        self.assertEqual(applied, [], "the latest status is partial: nothing applied")
        applied, _ = self._held_then(lambda ns, page, svc: setattr(svc, "generation", svc.generation + 1))
        self.assertEqual(applied, [], "another U1 since")
        applied, _ = self._held_then(lambda ns, page, svc: page._settings().update({"project_auto_sync": False}))
        self.assertEqual(applied, [], "turned off since")
        applied, page = self._held_then(lambda ns, page, svc: ns.__setitem__("spooler_keeping_slots", lambda: True))
        self.assertEqual(applied, [], "Spooler keeps the slots now")
        self.assertEqual(page.posted[-1]["text"], "Spooler is keeping slots synced")

    def test_automatic_sync_never_applies_a_partial_status(self):
        # The tab's automatic syncs (RFID, project_auto_sync) need a complete reading; the header button is unchanged
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        svc.last_view = self.partial()
        page._sync_project(svc, None, auto=True)
        self.assertIn("No printer status", page.posted[-1]["text"])
        self.assertFalse(done.wait(0.3))
        page._sync_project(svc, 5, auto=False)
        self.assertTrue(done.wait(5), "the button still applies what it has")

    @staticmethod
    def _gone(name, timeout=5):
        return wait_for(lambda: not [t for t in threading.enumerate() if t.name == name], timeout)

    def _wait_on_ui(self, ns, page, svc, read, worker, change):
        """While the `worker` thread waits on the UI thread for `read` (on_ui_thread), the UI thread first handles
        change() and then answers. Returns the list of the worker's reads: one entry proves the wait happened."""
        answer, waited = ns[read], []

        def on_ui(*a, **kw):
            if threading.current_thread().name == worker:
                waited.append(read)
                change(ns, page, svc)
            return answer(*a, **kw)
        ns[read] = on_ui
        return waited

    def _opened_during(self, change, read="spooler_keeping_slots"):
        """A project opens with a complete status coming after it; change() lands while the sync waits on the UI thread
        for `read`: Spooler's Keep Slots before the last check, then sync_project's preset and project reads."""
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig(real=read != "spooler_keeping_slots")
        waited = self._wait_on_ui(ns, page, svc, read, "u1control-project-sync", change)
        opened()
        svc.last_view = self.full()
        self.assertTrue(self._gone("u1control-project-sync"))
        self.assertEqual(waited, [read], "the sync waited on the UI thread for %s" % read)
        return applied

    # What can change while an opening's sync waits on the UI thread, and what the sync must then write
    CHANGES = {
        "turned off": (lambda t, ns, page, svc: page._settings().update({"project_auto_sync": False}), 0),
        "another U1 selected": (lambda t, ns, page, svc: setattr(svc, "generation", svc.generation + 1), 0),
        "the plugin unloaded": (lambda t, ns, page, svc: setattr(svc, "closed", True), 0),
        "another project opened": (lambda t, ns, page, svc: ns.__setitem__("_project_seq", ns["_project_seq"] + 1), 0),
        "the latest status is partial": (lambda t, ns, page, svc: setattr(svc, "last_view", t.partial()), 0),
        "a newer complete status": (lambda t, ns, page, svc: setattr(svc, "last_view", t.full()), 1),
    }

    def test_project_opened_checks_again_after_waiting_for_spooler(self):
        # on_ui_thread(spooler_keeping_slots) can wait up to UI_WAIT: what it checked before is read again after it
        for name, (change, writes) in self.CHANGES.items():
            with self.subTest(name):
                seen = {}

                def during(ns, page, svc, change=change):
                    change(self, ns, page, svc)
                    seen["view"] = svc.last_view
                applied = self._opened_during(during)
                self.assertEqual(len(applied), writes)
                if writes:
                    self.assertIs(applied[0], seen["view"]["heads"], "the latest complete status, not the one before")

    def test_project_opened_checks_again_after_the_preset_reads(self):
        # sync_project reads the presets and the project's filaments on the UI thread (each up to UI_WAIT) before it
        # writes: an opening's sync still checks the opening, the U1, the plugin and the setting after those reads
        self.assertEqual(len(self._opened_during(lambda *a: None, "_project_filaments")), 1, "nothing changed: written")
        for read in ("_sync_reads", "_project_filaments"):
            for name in ("turned off", "another U1 selected", "the plugin unloaded", "another project opened"):
                with self.subTest(read=read, change=name):
                    change = self.CHANGES[name][0]
                    self.assertEqual(self._opened_during(lambda ns, page, svc: change(self, ns, page, svc), read), [])

    def _from_tab(self, message, settings, change=None):
        """The tab's sync_project message with these settings now; change() lands during the project's read."""
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig(real=True)
        page._settings().update(settings)
        svc.last_view = self.full()
        waited = self._wait_on_ui(ns, page, svc, "_project_filaments", "u1control-presets", change) if change else None
        page.on_message({"type": "sync_project", **message})
        self.assertTrue(self._gone("u1control-presets"))
        if change:
            self.assertEqual(waited, ["_project_filaments"], "the sync waited on the UI thread")
        return applied

    def test_tab_automatic_sync_runs_only_while_its_setting_is_on(self):
        # A tab can post an automatic sync with a config it had before (a debounce that fired just as the switch was
        # turned off): the plugin asks the setting itself. project_auto_sync's is "project", the RFID one's true.
        for message, settings, writes, why in (
                ({"auto": "project"}, {"project_auto_sync": False, "rfid_auto_sync": True}, 0, "project_auto_sync off"),
                ({"auto": True}, {"project_auto_sync": True, "rfid_auto_sync": False}, 0, "rfid_auto_sync off"),
                ({"auto": "project"}, {"project_auto_sync": True, "rfid_auto_sync": False}, 1, "project_auto_sync on"),
                ({"auto": True}, {"project_auto_sync": False, "rfid_auto_sync": True}, 1, "the RFID auto-sync as before"),
                ({"id": 3}, {"project_auto_sync": False, "rfid_auto_sync": False}, 1, "the header button needs neither")):
            with self.subTest(why):
                self.assertEqual(len(self._from_tab(message, settings)), writes)

    def test_tab_automatic_sync_checks_again_after_the_preset_reads(self):
        off = lambda ns, page, svc: page._settings().update({"project_auto_sync": False, "rfid_auto_sync": False})
        other_u1 = lambda ns, page, svc: setattr(svc, "generation", svc.generation + 1)
        on = {"project_auto_sync": True, "rfid_auto_sync": True}
        for message, change, writes, why in (
                ({"auto": "project"}, off, 0, "project_auto_sync turned off meanwhile"),
                ({"auto": True}, off, 0, "rfid_auto_sync turned off meanwhile"),
                ({"auto": "project"}, other_u1, 0, "another U1 selected meanwhile"),
                ({"id": 4}, off, 1, "the header button writes what it was asked")):
            with self.subTest(why):
                self.assertEqual(len(self._from_tab(message, on, change)), writes)

    def _project_switch(self, settings, when, start, change=None):
        """The real sync_project and projectsync.apply into the fake host, each write tagged with the project open when
        OrcaSlicer applies it (begin_update with a name assigns that preset to the slot at once, commit sets the rest).
        Project B opens (ProjectOpened) `when`: "reads", while the sync waits for the project's filaments on the UI
        thread, or "between", right after the first slot is written; change(page, svc) instead of B opening.
        start(page, svc, orca) begins the sync."""
        ns, page, svc, *_ = self._project_sync_rig(real="host")
        page._settings().update(settings)
        ns["PROJECT_SYNC_WAIT"] = 1   # B's own opening sync gets no status read after it: only the first sync writes
        orca, project, writes = ns["orca"], ["A"], []
        begin = orca.host.preset.filament.begin_update

        def open_b():
            project[0] = "B"
            page.on_lifecycle_event(orca.LifecycleEvent.ProjectOpened, type("C", (), {"msg": ""})())

        def begin_update(slot, name):
            tx = begin(slot, name)
            if name:
                writes.append((project[0], "preset", slot))
            commit = tx.commit

            def committed():
                commit()
                writes.append((project[0], "commit", slot))
                if when == "between" and len(writes) == 2:
                    change(page, svc) if change else open_b()
            tx.commit = committed
            return tx
        orca.host.preset.filament.begin_update = begin_update
        if when == "reads":
            read = ns["_project_filaments"]
            ns["_project_filaments"] = lambda: (open_b(), read())[1]
        start(page, svc, orca)
        self.assertTrue(self._gone("u1control-presets") and self._gone("u1control-project-sync"))
        return writes

    def test_an_automatic_sync_never_writes_into_a_project_opened_after_it_began(self):
        # OrcaSlicer's preset writes go to whatever project is open when the UI thread applies them: a sync begun for
        # project A writes nothing once B opened, during its reads or between two slots. The header button is unchanged.
        tab = lambda message: lambda page, svc, orca: page.on_message({"type": "sync_project", **message})

        def opening(page, svc, orca):
            page.on_lifecycle_event(orca.LifecycleEvent.ProjectOpened, type("C", (), {"msg": ""})())
            time.sleep(0.3)
            svc.last_view = self.full()   # read after A's opening
        first = [("A", "preset", 1), ("A", "commit", 1)]
        for why, settings, start, when, written in (
                ("RFID auto-sync, B opens during the reads", {"rfid_auto_sync": True, "project_auto_sync": False}, tab({"auto": True}), "reads", []),
                ("project_auto_sync from the tab, during the reads", {"project_auto_sync": True},
                 tab({"auto": "project"}), "reads", []),
                ("RFID auto-sync, B opens after the first slot", {"rfid_auto_sync": True, "project_auto_sync": False}, tab({"auto": True}),
                 "between", first),
                ("project_auto_sync from the tab, after the first slot", {"project_auto_sync": True},
                 tab({"auto": "project"}), "between", first),
                ("project_auto_sync on A's opening, after the first slot", {"project_auto_sync": True}, opening,
                 "between", first)):
            with self.subTest(why):
                self.assertEqual(self._project_switch(settings, when, start), written)
        # The same check before every write: the setting turned off, another U1 or an unload also stop the rest
        for why, change in (("turned off", lambda page, svc: page._settings().update({"project_auto_sync": False})),
                            ("another U1", lambda page, svc: setattr(svc, "generation", svc.generation + 1)),
                            ("unloaded", lambda page, svc: setattr(svc, "closed", True))):
            with self.subTest(why):
                self.assertEqual(self._project_switch({"project_auto_sync": True}, "between", tab({"auto": "project"}),
                                                      change), first)
        # The header button stops too once the project changed (B opened during slot 1's commit): nothing more written
        manual = self._project_switch({"rfid_auto_sync": False}, "between", tab({"id": 9}))
        self.assertEqual(manual, first, "the header button writes nothing into B")

    # --- a change of project during a sync, with or without ProjectOpened (#310 review of c4adb05) -----------------

    # a stop after a write names one filament, but a colour still queued in OrcaSlicer may be another, so every text
    # asks to check all of them, starting with that one (#310 review of 7eb9b8b)
    K_FILAMENT = ("The project changed while U1 Control was setting filament %d: check all the filaments of the project "
                  "now open, starting with that one.")
    K_SLOT = "The project changed while U1 Control was adding a filament slot: check the filaments of the project now open."
    K_STOPPED = ("U1 Control stopped while setting filament %d, as the setting or the U1 changed: check all the "
                 "project's filaments, starting with that one.")
    K_RETRY = "The project changed during the sync, so nothing was set in it; sync again."
    # the project's filaments changed or weren't read again, with no project event: never claimed as a new project
    K_CHECK = ("U1 Control stopped while setting filament %d, as the project's filaments changed or couldn't be read "
               "again: that filament may be partly set; check all the filaments of the project now open, starting with it.")
    K_CHECK_SLOT = ("U1 Control stopped while adding a filament slot, as the project's filaments changed or couldn't be "
                    "read again: check the filaments of the project now open.")
    K_CONFIRM = "The sync couldn't confirm the project's filaments, so it changed nothing; check them and sync again."
    TAB = {"rfid": ({"rfid_auto_sync": True, "project_auto_sync": False}, {"auto": True}),
           "project": ({"rfid_auto_sync": False, "project_auto_sync": True}, {"auto": "project"}),
           "header": ({"rfid_auto_sync": False, "project_auto_sync": False}, {"id": 9})}

    @staticmethod
    def _fire(page, orca, event):
        page.on_lifecycle_event(event, type("C", (), {"msg": ""})())

    # What OrcaSlicer does to the project, as Plater.cpp fires it: change(page, svc, orca, project)
    @classmethod
    def _load_silently(cls, page, svc, orca, project):   # reset() -> ProjectClosed, load; no ProjectOpened (Silence, published 3MF)
        cls._fire(page, orca, orca.LifecycleEvent.ProjectClosed)
        project[0] = "B"

    @classmethod
    def _load(cls, page, svc, orca, project):   # ProjectClosed, load, then ProjectOpened
        cls._load_silently(page, svc, orca, project)
        cls._fire(page, orca, orca.LifecycleEvent.ProjectOpened)

    @classmethod
    def _new_project(cls, page, svc, orca, project):   # NewProject, reset() -> ProjectClosed, no ProjectOpened
        cls._fire(page, orca, orca.LifecycleEvent.NewProject)
        cls._fire(page, orca, orca.LifecycleEvent.ProjectClosed)
        project[0] = "New"

    @classmethod
    def _new_empty_project(cls, page, svc, orca, project):   # from an untitled empty project: NewProject only
        cls._fire(page, orca, orca.LifecycleEvent.NewProject)
        project[0] = "New"

    def _switch(self, flow, at, change, fail=False, tools=None, slots=None):
        """The real sync_project and projectsync.apply into the fake host, each write tagged with the project open when
        OrcaSlicer applies it. flow: "rfid", "project" (the tab's automatic syncs), "header" or "opening"
        (project_auto_sync on A's opening, without the tab). at: "reads" (change() while the sync waits for the
        project's filaments on the UI thread) or (op, slot): change() inside OrcaSlicer's begin_update / commit /
        tools.call / set_slot_color of that slot, after the plugin's check and before the host applies it, so that
        write lands in the project open after change(); fail: that call then raises. tools: give the host
        orca.host.tools (filament_add, filament_set_colour); slots: the project's filament count."""
        ns, page, svc, *_ = self._project_sync_rig(real="host")
        settings, message = self.TAB.get(flow, ({"project_auto_sync": True}, None))
        page._settings().update(settings)
        page._auto_pipeline = lambda: None   # the print setup preset an opening also checks: not this test's
        ns["PROJECT_SYNC_WAIT"] = 1   # an opening during the sync gets no status read after it: it writes nothing
        orca, project, writes = ns["orca"], ["A"], []
        orca.LifecycleEvent.ProjectClosed, orca.LifecycleEvent.NewProject = 4, 5
        begin = orca.host.preset.filament.begin_update

        def host(op, slot):
            if at == (op, slot):
                change(page, svc, orca, project)
                if fail:
                    raise RuntimeError("OrcaSlicer refused")

        def begin_update(slot, name):
            host("begin", slot)
            tx = begin(slot, name)
            if name:
                writes.append((project[0], "preset", slot))
            commit = tx.commit

            def committed():
                host("commit", slot)
                commit()
                writes.append((project[0], "commit", slot))
            tx.commit = committed
            return tx
        orca.host.preset.filament.begin_update = begin_update
        if tools:
            def call(name, args=None):
                slot = (args or {}).get("filament_slot")
                host(name, slot)
                writes.append((project[0], name, slot))
            orca.host.tools = types.SimpleNamespace(call=call)
        read = ns["_project_filaments"]
        if slots is not None:
            read = lambda: [{"preset": "Generic PLA", "colour": "#000000"} for _ in range(slots)]
            ns["_project_filaments"] = read
        if at == "reads":
            ns["_project_filaments"] = lambda: (change(page, svc, orca, project), read())[1]
        svc.last_view = self.full()
        if flow == "opening":
            self._fire(page, orca, orca.LifecycleEvent.ProjectOpened)
            time.sleep(0.3)
            svc.last_view = self.full()   # read after A's opening
        else:
            page.on_message({"type": "sync_project", **message})
        self.assertTrue(self._gone("u1control-presets") and self._gone("u1control-project-sync"))
        return writes, page, orca

    @staticmethod
    def _said(page):
        """What the page was told: the notices, and the header button's reply texts."""
        posted = getattr(page, "posted", [])
        return [m["text"] for m in posted if m.get("type") == "notice"] + [
            m["result"]["text"] for m in posted if m.get("type") == "reply" and m.get("result")]

    def test_a_new_project_or_a_closed_one_stops_every_sync_before_it_writes(self):
        # Without a ProjectOpened (a new project, a silent load, a published 3MF) the project still changed: OrcaSlicer
        # fires ProjectClosed (and NewProject) before it replaces it. No write lands in the new one, nothing is said
        # by an automatic sync, the header button says to sync again.
        for flow in ("rfid", "project", "header"):
            for name, change in (("new project", self._new_project), ("new from an empty project", self._new_empty_project),
                                 ("silent load", self._load_silently), ("load", self._load)):
                with self.subTest(flow=flow, change=name):
                    writes, page, orca = self._switch(flow, "reads", change)
                    self.assertEqual(writes, [])
                    self.assertEqual(orca.notifications, [])
                    self.assertEqual(self._said(page), [self.K_RETRY] if flow == "header" else [])

    def test_a_write_already_in_orcaslicer_when_the_project_changes_is_named_and_ends_the_batch(self):
        # The residual window: the check passed, then OrcaSlicer's UI thread replaced the project before it ran the
        # call. That one write lands in the new project; nothing more is written, and one warning names the filament,
        # on the page and as an OrcaSlicer notification (seen without the tab), never a success.
        for flow in ("rfid", "project", "header", "opening"):
            for at, written in ((("begin", 1), [("B", "preset", 1)]),
                                (("commit", 1), [("A", "preset", 1), ("B", "commit", 1)]),
                                (("begin", 2), [("A", "preset", 1), ("A", "commit", 1), ("B", "preset", 2)])):
                for name, change in (("load", self._load), ("silent load", self._load_silently)):
                    with self.subTest(flow=flow, at=at, change=name):
                        writes, page, orca = self._switch(flow, at, change)
                        self.assertEqual(writes, written)
                        text = self.K_FILAMENT % at[1]
                        self.assertEqual(orca.notifications, [text], "one OrcaSlicer notification")
                        self.assertEqual(self._said(page), [text], "one warning on the page, no success")
                        if flow == "header":
                            self.assertEqual(page.posted[-1]["result"]["tone"], "warn")

    def test_a_write_that_fails_while_the_project_changes_still_ends_the_batch(self):
        # A call that raises once the project changed may have changed it before failing: never a per-slot failure
        # that lets projectsync go on to the next slot in the new project
        for flow in ("rfid", "header", "opening"):
            with self.subTest(flow):
                writes, page, orca = self._switch(flow, ("begin", 2), self._load_silently, fail=True)
                self.assertEqual(writes, [("A", "preset", 1), ("A", "commit", 1)])
                self.assertEqual(orca.notifications, [self.K_FILAMENT % 2])
                self.assertEqual(self._said(page), [self.K_FILAMENT % 2])
        # a failure with the project unchanged stays one slot's failure: the others are written
        writes, page, orca = self._switch("rfid", ("begin", 2), lambda *a: None, fail=True)
        self.assertEqual([w[2] for w in writes if w[1] == "commit"], [1, 4])
        self.assertEqual(orca.notifications, [])

    def test_a_write_stopped_by_the_setting_or_the_u1_is_not_blamed_on_the_project(self):
        off = lambda page, svc, orca, project: page._settings().update({"project_auto_sync": False, "rfid_auto_sync": False})
        other = lambda page, svc, orca, project: setattr(svc, "generation", svc.generation + 1)
        for flow in ("rfid", "project", "opening"):
            for name, change in (("turned off", off), ("another U1", other)):
                with self.subTest(flow=flow, change=name):
                    writes, page, orca = self._switch(flow, ("commit", 1), change)
                    self.assertEqual(writes, [("A", "preset", 1), ("A", "commit", 1)])
                    self.assertEqual(orca.notifications, [self.K_STOPPED % 1])
                    self.assertEqual(self._said(page), [self.K_STOPPED % 1])
        # the header button needs neither the setting nor that U1: it writes every head
        writes, page, orca = self._switch("header", ("commit", 1), off)
        self.assertEqual([w[2] for w in writes if w[1] == "commit"], [1, 2, 4])
        self.assertEqual(orca.notifications, [])

    def test_an_unload_during_a_write_ends_the_batch_without_a_host_call(self):
        unload = lambda page, svc, orca, project: setattr(svc, "closed", True)
        for flow in ("rfid", "project", "header", "opening"):
            with self.subTest(flow):
                writes, page, orca = self._switch(flow, ("begin", 1), unload)
                posted = list(getattr(page, "posted", []))
                self.assertEqual(writes, [("A", "preset", 1)], "no further host call")
                self.assertEqual(orca.notifications, [])
                self.assertEqual(self._said(page), [])
                self.assertEqual(getattr(page, "posted", []), posted)

    def test_slot_adds_and_colour_routes_are_checked_around_the_call_too(self):
        writes, page, orca = self._switch("rfid", ("filament_add", None), self._load_silently, tools=True, slots=1)
        self.assertEqual(writes, [("B", "filament_add", None)])
        self.assertEqual(orca.notifications, [self.K_SLOT])
        writes, page, orca = self._switch("rfid", ("filament_set_colour", 2), self._new_project, tools=True)
        self.assertEqual(writes[-1], ("New", "filament_set_colour", 2))
        self.assertNotIn("New", [w[0] for w in writes[:-1]])
        self.assertEqual(orca.notifications, [self.K_FILAMENT % 2])
        # nothing changes: every write goes in, the summary is said, no warning
        writes, page, orca = self._switch("rfid", "reads", lambda *a: None, tools=True)
        self.assertEqual({w[0] for w in writes}, {"A"})
        self.assertIn(("A", "filament_set_colour", 4), writes)
        self.assertEqual(orca.notifications, [])
        self.assertEqual(len(self._said(page)), 1)
        self.assertNotIn(self._said(page)[0], (self.K_FILAMENT % 1, self.K_RETRY))

    def test_the_next_opening_syncs_after_a_new_project_stopped_the_last_one(self):
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        orca = ns["orca"]
        orca.LifecycleEvent.ProjectClosed, orca.LifecycleEvent.NewProject = 4, 5
        opened()
        self._fire(page, orca, orca.LifecycleEvent.NewProject)   # File > New during the wait: no ProjectOpened follows
        svc.last_view = self.full()
        self.assertFalse(done.wait(1), "A's sync never writes into the new project")
        self.assertTrue(self._gone("u1control-project-sync"))
        opened()
        svc.last_view = fresh = self.full()
        self.assertTrue(done.wait(5), "the next ProjectOpened syncs as before")
        self.assertEqual(len(applied), 1)
        self.assertIs(applied[0], fresh["heads"])

    def test_project_events_on_an_older_orcaslicer(self):
        # Without ProjectClosed / NewProject (getattr's None) nothing is counted, and no event is taken for None
        ns, page, svc, applied, selected, done, opened = self._project_sync_rig()
        orca = ns["orca"]
        before = ns["_project_seq"]
        self.assertFalse(ns["project_changed"](None))
        self.assertFalse(ns["project_changed"](orca.LifecycleEvent.PresetSelected))
        self.assertEqual(ns["_project_seq"], before)
        orca.LifecycleEvent = types.SimpleNamespace(DeviceSelected=1, PresetSelected=2)   # no ProjectOpened either
        self._fire(page, orca, None)
        self.assertEqual((ns["_project_seq"], selected), (before, []))
        orca.LifecycleEvent.ProjectClosed, orca.LifecycleEvent.NewProject = 4, 5
        for event in (4, 5):
            self._fire(page, orca, event)
        self.assertEqual(ns["_project_seq"], before + 2)
        self.assertEqual(selected, [], "a closed or new project starts no sync")

    # --- a change of project with no event at all, seen in the project's filaments (#310 review of 0ee270c) -------

    # Project A as open when the sync begins, B another project: same four slots, other presets and colours
    PA = [("Generic PLA @System", "#00AE42"), ("Generic ABS @System", "#FFFFFF"), ("Generic PLA @System", "#123456"),
          ("Generic PLA @System", "#000000")]
    PB = [("Generic PETG @System", "#FFA500"), ("Generic TPU @System", "#0000FF"), ("Generic ASA @System", "#808080"),
          ("Generic PC @System", "#FF00FF")]

    def _filaments(self, flow, at, change=None, tools=False, a=PA, b=PB, resolve=None, side=None, fail=None,
                   late=False, read_at=None, hold=0):
        """_switch with OrcaSlicer's project as a filament list the bundle reads (current_filament_preset_names,
        filament_colour), A open first, B another project. begin_update(slot, name) assigns the resolved name
        (resolve) to the slot of the project open then, its colour following the preset, and side(project, slot,
        name) is what else it changes; commit applies a staged colour; set_slot_color and tools set one slot's colour,
        filament_add appends a slot. change(box) swaps or edits box["open"] with no event: inside the host call `at`
        before it applies, or at the project read number read_at (1 is the sync's own read). fail: that call raises.
        late: a tool answers before OrcaSlicer applies it ({"status": late} for a string, else "running"), which
        happens at the next host call, or hold host calls later."""
        ns, page, svc, *_ = self._project_sync_rig(real="host")
        settings, message = self.TAB.get(flow, ({"project_auto_sync": True}, None))
        page._settings().update(settings)
        page._auto_pipeline = lambda: None
        ns["PROJECT_SYNC_WAIT"] = 1
        orca = ns["orca"]
        pa, pb = [list(x) for x in a], [list(x) for x in b]
        box, writes, pending, reads = {"open": pa, "B": pb, "svc": svc, "page": page, "orca": orca}, [], [], [0]
        tag = lambda: "A" if box["open"] is pa else "B" if box["open"] is pb else "?"
        bundle = orca.host.preset_bundle()
        other = bundle.full_config_value

        def names():
            reads[0] += 1
            if reads[0] == read_at:
                change(box)
            if box.get("broken"):
                raise RuntimeError("OrcaSlicer did not answer in time")
            return [p for p, c in box["open"]]
        bundle.current_filament_preset_names = names
        bundle.full_config_value = lambda k: ";".join(c for p, c in box["open"]) if k == "filament_colour" else (
            None if k == "filament_is_mixed" else other(k))

        def host(op, slot):
            for p in list(pending):
                p[0] -= 1
                if p[0] < 0:
                    pending.remove(p)
                    p[1]()
            if at == (op, slot):
                change(box)
            if fail == (op, slot):
                raise RuntimeError("OrcaSlicer refused")

        class Tx:
            def __init__(self, slot):
                self.slot, self.values = slot, {}

            def set(self, key, value):
                self.values[key] = value

            def commit(self):
                host("commit", self.slot)
                if "filament_colour" in self.values:
                    box["open"][self.slot - 1][1] = self.values["filament_colour"]
                writes.append((tag(), "commit", self.slot))

        def begin_update(slot, name):
            host("begin", slot)
            if name:
                name = resolve(name) if resolve else name
                if side:
                    side(box["open"], slot, name)
                box["open"][slot - 1] = [name, "#F2F2F2"]
                writes.append((tag(), "preset", slot))
            return Tx(slot)
        orca.host.preset.filament.begin_update = begin_update

        def set_slot_color(slot, colours):
            host("set_slot_color", slot)
            box["open"][slot - 1][1] = colours[0]
            writes.append((tag(), "colour", slot))
        orca.host.preset.filament.set_slot_color = set_slot_color
        if tools:
            def call(name, args=None):
                slot = (args or {}).get("filament_slot")
                host(name, slot)

                def apply():
                    if name == "filament_add":
                        box["open"].append([box["open"][-1][0], "#26A69A"])
                    else:
                        box["open"][slot - 1][1] = args["colour"]
                    writes.append((tag(), name, slot))
                pending.append([hold, apply]) if late else apply()
                return {"status": late if isinstance(late, str) else "running", "job": 7} if late else {}
            orca.host.tools = types.SimpleNamespace(call=call)
        svc.last_view = self.full()
        if flow == "opening":
            self._fire(page, orca, orca.LifecycleEvent.ProjectOpened)
            time.sleep(0.3)
            svc.last_view = self.full()
        else:
            page.on_message({"type": "sync_project", **message})
        self.assertTrue(self._gone("u1control-presets") and self._gone("u1control-project-sync"))
        while pending:   # OrcaSlicer finishes a tool that answered "running"
            pending.pop(0)[1]()
        return writes, page, orca, box

    @staticmethod
    def _to_b(box):   # OrcaSlicer replaced the project and no event reached the plugin
        box["open"] = box["B"]

    ALL = [("A", "preset", 1), ("A", "commit", 1), ("A", "colour", 1), ("A", "preset", 2), ("A", "commit", 2),
           ("A", "preset", 4), ("A", "commit", 4)]

    def test_a_project_replaced_without_an_event_is_seen_in_its_filaments_and_ends_the_batch(self):
        # A load from an untitled empty project, a silent load or a published 3MF can replace the project with no
        # ProjectClosed, NewProject or ProjectOpened. The project's filaments, read again around each write, show it:
        # the write OrcaSlicer was running lands in B, nothing more does, one warning names it (page and OrcaSlicer).
        for flow in ("project", "opening", "rfid", "header"):
            for at, written in ((("begin", 1), [("B", "preset", 1)]),
                                (("commit", 1), [("A", "preset", 1), ("B", "commit", 1)]),
                                (("set_slot_color", 1), self.ALL[:2] + [("B", "colour", 1)]),
                                (("begin", 4), self.ALL[:5] + [("B", "preset", 4)])):
                with self.subTest(flow=flow, at=at):
                    writes, page, orca, box = self._filaments(flow, at, self._to_b)
                    self.assertEqual(writes, written)
                    text = self.K_CHECK % at[1]
                    self.assertEqual(orca.notifications, [text])
                    self.assertEqual(self._said(page), [text])
            with self.subTest(flow=flow, at="filament_add"):
                writes, page, orca, box = self._filaments(flow, ("filament_add", None), self._to_b, tools=True,
                                                          a=self.PA[:1])
                self.assertEqual(writes, [("B", "filament_add", None)])
                self.assertEqual((orca.notifications, self._said(page)), ([self.K_CHECK_SLOT], [self.K_CHECK_SLOT]))
            with self.subTest(flow=flow, at="between two writes"):
                # replaced after slot 1's preset went in and before its commit: nothing lands in B, and slot 1, left
                # half set, is named (#310 review of 11ff5f9: this was silent, the header said nothing was set)
                writes, page, orca, box = self._filaments(flow, None, self._to_b, read_at=4)
                self.assertEqual(writes, [("A", "preset", 1)])
                self.assertEqual(box["B"], [list(x) for x in self.PB])
                self.assertEqual(orca.notifications, [self.K_CHECK % 1])
                self.assertEqual(self._said(page), [self.K_CHECK % 1])
            with self.subTest(flow=flow, at="hand edit"):
                # filament 3 changed by hand in A meanwhile: not the sync's own change, so it stops the same way
                edit = lambda box: box["open"].__setitem__(2, ["Generic PVA @System", "#EEEEEE"])
                writes, page, orca, box = self._filaments(flow, ("begin", 2), edit)
                self.assertEqual(writes, self.ALL[:4])
                self.assertEqual(orca.notifications, [self.K_CHECK % 2])

    def test_the_filament_check_keeps_every_change_the_sync_itself_makes(self):
        # No change of project: every write goes in and the summary is said, through what OrcaSlicer does on a
        # write of its own: a resolved preset name, the filament tab's slot taking the preset, added slots, a
        # tool's answer before its change, a refused slot
        none = lambda box: None
        tab_slot = lambda project, slot, name: project.__setitem__(2, [name, project[2][1]])   # editing_filament 3
        for flow in ("project", "opening", "rfid", "header"):
            for why, kw, written in (
                    ("plain", {}, self.ALL),
                    ("resolved name", {"resolve": lambda n: n + " @Snapmaker U1"}, self.ALL),
                    ("tab slot", {"side": tab_slot}, self.ALL),
                    ("slot 2 refused", {"fail": ("begin", 2)}, self.ALL[:3] + self.ALL[5:]),
                    ("added slots", {"tools": True, "a": self.PA[:1]}, None),
                    ("late tool answers", {"tools": True, "a": self.PA[:1], "late": True}, None)):
                with self.subTest(flow=flow, why=why):
                    writes, page, orca, box = self._filaments(flow, None, none, **kw)
                    self.assertEqual(orca.notifications, [])
                    self.assertNotIn(self.K_RETRY, self._said(page))
                    if written is not None:
                        self.assertEqual(writes, written)
                    else:
                        self.assertEqual([w[1] for w in writes].count("filament_add"), 3)
                        self.assertEqual([w[2] for w in writes if w[1] == "filament_set_colour"], [1, 2, 4])
                        self.assertEqual({w[0] for w in writes}, {"A"})
                        self.assertEqual(len(box["open"]), 4)
                    said = self._said(page)
                    self.assertEqual(len(said), 1)
                    self.assertTrue(said[0].startswith("Project filaments set from the printer."), said)

    def test_what_the_filament_check_cannot_see(self):
        # Known limits: a B whose filaments are those of A at that moment can't be told from A, and a switch before
        # the sync's own read is a sync of B (planned from B's filaments)
        def same(box):
            box["B"][:] = [list(x) for x in box["open"]]
            box["open"] = box["B"]
        writes, page, orca, box = self._filaments("rfid", ("begin", 2), same)
        self.assertEqual(writes, self.ALL[:3] + [("B", w[1], w[2]) for w in self.ALL[3:]])
        self.assertEqual(orca.notifications, [])
        writes, page, orca, box = self._filaments("rfid", None, self._to_b, read_at=1)
        self.assertEqual({w[0] for w in writes}, {"B"})
        self.assertEqual(orca.notifications, [])
        # a project read that fails during the writes: not known, so nothing more is written, and it is said as a
        # failed read, never as a change of project
        writes, page, orca, box = self._filaments("rfid", ("commit", 1), lambda box: box.update(broken=True))
        self.assertEqual(writes, [("A", "preset", 1), ("A", "commit", 1)])
        self.assertEqual(orca.notifications, [self.K_CHECK % 1])

    def test_a_stop_seen_before_a_write_names_the_write_already_sent(self):
        # (#310 review of 11ff5f9) The project's filaments, read again before slot 1's commit (read 4), after slot 1's
        # preset went in: a failed read, a hand edit of another slot or a silent switch stops the batch there, and the
        # filament left half set is named on the page and as an OrcaSlicer notification in every flow, instead of
        # silence or "nothing was set". With no project event, a new project is never claimed.
        edit = lambda box: box["open"].__setitem__(2, ["Generic PVA @System", "#EEEEEE"])
        broken = lambda box: box.update(broken=True)
        switched_unread = lambda box: (self._to_b(box), box.update(broken=True))
        for flow in ("project", "opening", "rfid", "header"):
            for why, change, text in (("read fails", broken, self.K_CHECK % 1),
                                      ("switch, then the read fails", switched_unread, self.K_CHECK % 1),
                                      ("hand edit of filament 3", edit, self.K_CHECK % 1),
                                      ("silent switch", self._to_b, self.K_CHECK % 1)):
                with self.subTest(flow=flow, why=why):
                    writes, page, orca, box = self._filaments(flow, None, change, read_at=4)
                    self.assertEqual(writes, [("A", "preset", 1)], "nothing written after the stop")
                    self.assertEqual(box["B"], [list(x) for x in self.PB], "B untouched")
                    self.assertEqual(orca.notifications, [text])
                    self.assertEqual(self._said(page), [text])
                    if flow == "header":
                        self.assertEqual(page.posted[-1]["result"]["tone"], "warn")
            with self.subTest(flow=flow, why="read fails before the next slot"):
                # slot 1 written whole, read 6 (before slot 1's colour) fails: the last call sent, slot 1, is named
                writes, page, orca, box = self._filaments(flow, None, broken, read_at=6)
                self.assertEqual(writes, self.ALL[:2])
                self.assertEqual(orca.notifications, [self.K_CHECK % 1])
            with self.subTest(flow=flow, why="slot add, then the read fails"):
                writes, page, orca, box = self._filaments(flow, None, broken, tools=True, a=self.PA[:1], read_at=4)
                self.assertEqual(writes, [("A", "filament_add", None)])
                self.assertEqual(orca.notifications, [self.K_CHECK_SLOT])
            with self.subTest(flow=flow, why="before any write"):
                # read 2, before slot 1's preset: nothing was sent, so nothing is named; an automatic sync says
                # nothing, the header button says the filaments couldn't be confirmed and nothing was changed, never
                # that the project changed: no project event came (#310 review of 4c269cd)
                for change in (broken, self._to_b, edit):
                    writes, page, orca, box = self._filaments(flow, None, change, read_at=2)
                    self.assertEqual(writes, [], "zero writes")
                    self.assertEqual(orca.notifications, [])
                    self.assertEqual(self._said(page), [self.K_CONFIRM] if flow == "header" else [])
                    if flow == "header":
                        self.assertEqual(page.posted[-1]["result"]["tone"], "warn")
            with self.subTest(flow=flow, why="a project event, then the read fails, before any write"):
                # a real ProjectClosed keeps the project's change as the cause
                def closed(box):
                    box["orca"].LifecycleEvent.ProjectClosed = 4
                    self._fire(box["page"], box["orca"], 4)
                    box.update(broken=True)
                writes, page, orca, box = self._filaments(flow, None, closed, read_at=2)
                self.assertEqual(writes, [])
                self.assertEqual(orca.notifications, [])
                self.assertEqual(self._said(page), [self.K_RETRY] if flow == "header" else [])
            with self.subTest(flow=flow, why="unload, then the read fails"):
                # the unload wins: no further host call, nothing said
                gone = lambda box: (setattr(box["svc"], "closed", True), box.update(broken=True))
                for read_at in (3, 4):
                    writes, page, orca, box = self._filaments(flow, None, gone, read_at=read_at)
                    self.assertEqual(writes, [("A", "preset", 1)])
                    self.assertEqual((orca.notifications, self._said(page)), ([], []))

    def test_a_tool_call_still_running_when_the_project_changes_is_named(self):
        # (#310 review of 008bb53) Slot 1's colour answered "running" or "blocked_by_dialog" (OrcaSlicer's reply budget
        # ran out: the job is still queued, and projectsync doesn't wait for it), then ProjectClosed came before the
        # next call. That colour may still land in the project opened meanwhile: it is named on the page and as an
        # OrcaSlicer notification in every flow, never "nothing was set" or silence. Nothing more is written.
        def closed(box):
            box["orca"].LifecycleEvent.ProjectClosed = 4
            self._fire(box["page"], box["orca"], 4)
        sent = [("A", "preset", 1), ("A", "commit", 1), ("A", "filament_set_colour", 1)]
        for flow in ("project", "opening", "rfid", "header"):
            for status in ("running", "blocked_by_dialog"):
                with self.subTest(flow=flow, status=status):
                    # reads: 1 the sync's own, then 2 per call: begin 1 (2, 3), commit 1 (4, 5), colour 1 (6, 7)
                    writes, page, orca, box = self._filaments(flow, None, closed, tools=True, late=status, read_at=7)
                    self.assertEqual(writes, sent)
                    self.assertEqual(orca.notifications, [self.K_FILAMENT % 1])
                    self.assertEqual(self._said(page), [self.K_FILAMENT % 1])
            with self.subTest(flow=flow, why="still pending after a later call"):
                # slot 2's preset went in after it (read 9): the pending colour of slot 1 is still the one named
                writes, page, orca, box = self._filaments(flow, None, closed, tools=True, late=True, hold=1, read_at=9)
                self.assertEqual(writes, [("A", "preset", 1), ("A", "commit", 1), ("A", "preset", 2),
                                          ("A", "filament_set_colour", 1)])
                self.assertEqual((orca.notifications, self._said(page)), ([self.K_FILAMENT % 1], [self.K_FILAMENT % 1]))
            with self.subTest(flow=flow, why="the tool answered done"):
                # a tool call that answered with its result is applied: as before, nothing is named, an automatic sync
                # says nothing and the header button says to sync again
                writes, page, orca, box = self._filaments(flow, None, closed, tools=True, read_at=7)
                self.assertEqual(writes, sent)
                self.assertEqual(orca.notifications, [])
                self.assertEqual(self._said(page), [self.K_RETRY] if flow == "header" else [])
            with self.subTest(flow=flow, why="a running tool that lands two calls later"):
                # no change of project: the colour landing after slot 2's preset and commit is the sync's own change,
                # so every write goes in and the summary is said
                writes, page, orca, box = self._filaments(flow, None, lambda box: None, tools=True, late=True, hold=2)
                self.assertEqual(orca.notifications, [])
                self.assertEqual(writes, self.ALL[:2] + self.ALL[3:5] + [("A", "filament_set_colour", 1)] + self.ALL[5:])
                said = self._said(page)
                self.assertEqual(len(said), 1)
                self.assertTrue(said[0].startswith("Project filaments set from the printer."), said)

    def test_a_stop_with_more_than_one_write_at_risk_asks_to_check_every_filament(self):
        # (#310 review of 7eb9b8b) Slot 1's colour answered "running" and is still queued (hold=1) when the sync stops
        # during or just before slot 2's calls: read 8 is the check before slot 2's preset, read 10 the one before its
        # commit. The warning names filament 2, the call it stopped at, while slot 1's colour lands afterwards, in
        # another project after a silent switch. One filament can't stand for both, so the text keeps the number and
        # asks to check every filament of the project, starting with that one, on the page and as a notification.
        def closed(box):
            box["orca"].LifecycleEvent.ProjectClosed = 4
            self._fire(box["page"], box["orca"], 4)
        off = lambda box: box["page"]._settings().update({"project_auto_sync": False, "rfid_auto_sync": False})
        other = lambda box: setattr(box["svc"], "generation", box["svc"].generation + 1)
        before = [("A", "preset", 1), ("A", "commit", 1), ("A", "preset", 2)]
        cases = [(flow, why, change, self.K_FILAMENT) for flow in ("project", "opening", "rfid", "header")
                 for why, change in (("project closed", closed),)]
        cases += [(flow, why, change, self.K_STOPPED) for flow in ("project", "opening", "rfid")
                  for why, change in (("setting off", off), ("another U1", other))]
        for flow, why, change, key in cases:
            for read_at, written in ((8, before + [("A", "filament_set_colour", 1)]),
                                     (10, before + [("A", "filament_set_colour", 1), ("A", "commit", 2)])):
                with self.subTest(flow=flow, why=why, read_at=read_at):
                    writes, page, orca, box = self._filaments(flow, None, change, tools=True, late=True, hold=1,
                                                              read_at=read_at)
                    self.assertEqual(writes, written)
                    self.assertEqual((orca.notifications, self._said(page)), ([key % 2], [key % 2]))
        for flow in ("project", "opening", "rfid", "header"):
            with self.subTest(flow=flow, why="silent switch, slot 1's colour lands in B"):
                writes, page, orca, box = self._filaments(flow, None, self._to_b, tools=True, late=True, hold=1,
                                                          read_at=10)
                self.assertEqual(writes, before + [("B", "filament_set_colour", 1)])
                self.assertEqual((orca.notifications, self._said(page)), ([self.K_CHECK % 2], [self.K_CHECK % 2]))

if __name__ == "__main__":
    unittest.main()
