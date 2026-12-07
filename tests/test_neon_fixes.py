"""Findings of the 0.34.2 code review (NEON-u1control): each test fails on 0.34.2 and passes with its fix. Fakes
only; nothing here talks to a real U1."""

import os
import socket
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import agent  # noqa: E402
import moonraker  # noqa: E402
import peers  # noqa: E402
import projectsync  # noqa: E402
import settings  # noqa: E402
import spoolman as sm  # noqa: E402
import u1  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Target  # noqa: E402
from test_review_cov_core import frame, make, run  # noqa: E402

IDLE = {"state": "standby", "machine_state": "IDLE"}


class WebSocketLimit(unittest.TestCase):
    """H5: the size limit counts the whole message, not each fragment."""

    def test_fragments_together_over_the_limit_are_refused(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(frame(1, b"x" * 600, fin=False) + frame(0, b"x" * 600, fin=False) + frame(0, b"x" * 600))
        b.shutdown(socket.SHUT_WR)
        with self.assertRaisesRegex(PrinterError, "too large"):
            moonraker._ws_recv(moonraker._Reader(a), limit=1000)

    def test_fragments_under_the_limit_are_joined(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(frame(1, b"ab", fin=False) + frame(0, b"cd"))
        b.shutdown(socket.SHUT_WR)
        self.assertEqual(moonraker._ws_recv(moonraker._Reader(a), limit=4), "abcd")


class FeedBatchSwitch(unittest.TestCase):
    """H7: a printer switch mid-batch still ends the batch on the printer it started on (no nozzle left hot)."""

    def test_the_batch_is_ended_on_its_own_printer(self):
        svc, client, pub, logs = make(self)
        svc.gcode_cmds = frozenset([u1.BATCH_MACRO])
        sent = []

        def gcode(script, timeout=None):
            sent.append(script)
            if len(sent) == 2:   # the first step: the user picks another printer meanwhile
                svc.set_target(Target("10.0.0.9"))
        client.gcode.side_effect = gcode
        reply = run(svc, pub, "unload_many", heads=[0, 1])
        self.assertIn("selected printer changed", reply["error"])
        self.assertEqual(sent[-1], u1.BATCH_MACRO)   # AUTO_FEEDING_BATCH (the end) reached the first printer


class SettingsFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "settings.json")

    def test_deleting_a_printer_drops_its_ai_control(self):
        """H6: a deleted printer's AI level is not inherited by the next U1 at that address."""
        store = settings.Store(self.path, log=lambda m: None)
        store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""},
                                   {"name": "B", "host": "10.0.0.6", "api_key": ""}],
                      "ai_control": {"10.0.0.5": "full", "10.0.0.6": "pause", "10.0.0.7": "full"}})
        store.update({"printers": [{"name": "B", "host": "10.0.0.6", "api_key": ""}]})
        self.assertEqual(store.effective()["ai_control"], {"10.0.0.6": "pause", "10.0.0.7": "full"})

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "file modes")
    def test_an_unreadable_file_is_not_overwritten(self):
        """H8: settings that can't be read now refuse a save instead of replacing them with the new keys only."""
        with open(self.path, "w") as f:
            f.write('{"host": "10.0.0.5", "api_key": "secret"}')
        os.chmod(self.path, 0)
        self.addCleanup(os.chmod, self.path, 0o600)
        store = settings.Store(self.path, log=lambda m: None)
        with self.assertRaises(settings.Busy):
            store.update({"printer_name": "Bench"})
        os.chmod(self.path, 0o600)
        with open(self.path) as f:
            self.assertIn("secret", f.read())

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_files_with_api_keys_are_private(self):
        """H9: settings.json, its .bak and the mesh files are 0600."""
        with open(self.path, "w") as f:
            f.write("[damaged")
        store = settings.Store(self.path, log=lambda m: None)
        store.update({"api_key": "secret"})
        for path in (self.path, self.path + ".bak"):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path)
        other = os.path.join(os.path.dirname(self.path), "mesh", "peer.json")
        peers.write_json(other, {"api_key": "secret"})
        self.assertEqual(stat.S_IMODE(os.stat(other).st_mode), 0o600)


class GcodeGuard(unittest.TestCase):
    """M1: the Device tab's guard reads lines as Klipper does (no spaces needed, a line number first)."""

    def test_klipper_forms_are_guarded(self):
        for line, code in (("M104S500", "M104"), ("N10 M104 S500", "M104"), ("n10 m140s200", "M140"),
                           ("G28X", "G28"), ("M106S300 ; fan", "M106")):
            with self.subTest(line=line):
                self.assertEqual([c for _, c, _ in agent.guarded_line(line)], [code])
                if code != "G28":
                    self.assertIn("out of range", agent.line_refusal(line, IDLE))

    def test_plain_lines_still_pass(self):
        self.assertIsNone(agent.line_refusal("M104 S200 T1", IDLE))
        self.assertIsNone(agent.line_refusal("N3 M104 S200", IDLE))
        self.assertEqual(agent.guarded_line("M1040 S9\nSET_FAN_SPEED FAN=x SPEED=1"), [])


class LocalUrls(unittest.TestCase):
    def test_camera_takes_only_network_streams(self):
        """M2: a webcam entry pointing at a local file or script is skipped."""
        base = "http://10.0.0.7"
        for url in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,x"):
            with self.subTest(url=url):
                cams = {"webcams": [{"enabled": True, "stream_url": url, "snapshot_url": url, "service": "mjpegstreamer"}]}
                self.assertEqual(agent.camera_source(cams, base), ("HTTP_SNAPSHOT", base + "/" + agent.STOCK_CAMERA.lstrip("/")))
        cams = {"webcams": [{"stream_url": "rtsp://10.0.0.7/cam"}]}
        self.assertEqual(agent.camera_source(cams, base), ("RTSP", "rtsp://10.0.0.7/cam"))

    def test_spoolman_takes_only_http(self):
        """M3: file:// is no Spoolman address, and a password in the address stays out of the log."""
        self.assertEqual(sm.Spoolman("file:///etc").url, "")
        self.assertEqual(sm.Spoolman("box:7912").url, "http://box:7912")
        logged = []

        def refuse(req, timeout=None):
            raise OSError("refused")
        smc = sm.Spoolman("http://me:hunter2@box:7912", opener=mock.Mock(open=refuse))
        with mock.patch.object(sm, "log_once", logged.append), self.assertRaises(sm.SpoolmanError):
            smc.spools()
        self.assertTrue(logged and not any("hunter2" in m for m in logged), logged)
        self.assertTrue(any("box:7912" in m for m in logged), logged)


class ProjectColours(unittest.TestCase):
    def test_refused_tools_colour_goes_through_set_slot_color(self):
        """H4 (foundation 5.22.4): without the tools permission the colour still reaches the project slot."""
        from types import SimpleNamespace
        coloured, presets = {}, []

        class Tx:
            def __init__(self, slot, name):
                self.slot, self.name = slot, name

            def set(self, key, value):
                raise KeyError(key)

            def commit(self):
                presets.append((self.slot, self.name))

        def refuse(name, args=None):
            raise RuntimeError("tools_not_allowed")
        filament = SimpleNamespace(begin_update=Tx, set_slot_color=lambda n, c: coloured.__setitem__(n, c[0]))
        host = SimpleNamespace(tools=SimpleNamespace(call=refuse), preset=SimpleNamespace(filament=filament))
        printer = [{"type": "PLA", "colour": "#ff0000", "preset": "Brand PLA", "loaded": True}]
        planned = projectsync.plan(printer, [{"preset": "Generic PLA", "colour": "#FFFFFF"}])
        done, problems = projectsync.apply(planned, SimpleNamespace(host=host), log=lambda m: None)
        self.assertEqual((coloured, problems), ({1: "#FF0000"}, []))


if __name__ == "__main__":
    unittest.main()
