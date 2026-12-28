"""Orca Cloud report (2026-12-28): a file sent with Upload to a busy U1 did not level when it was started later, although
the print setup showed "Auto bed leveling" ticked (greyed out). A busy U1 refuses the print options (error 531) and its
firmware clears them when a print ends, so nothing of them can wait in the file. The print setup now shows them
unticked on a busy U1 (ui/tests/page/run.mjs), and Files > Print / Print again say the U1's own value and lead to
Settings > Printing > Printer print options. Here, with the project's fakes (no printer): Upload to a busy U1 sends no
command and writes no record into the file, whatever the saved defaults; Upload to an idle U1 is as before; the
existing preferences command turns leveling on for an idle U1 only, and Files > Print then starts exactly that file
with nothing else sent."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
from test_corrections import build_wheel, with_machine  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402


def send_through_print_setup(test, prefs, during_window):
    """OrcaSlicer's Print with the preset pointing at the U1: U1 Control's print setup answers `prefs`, then OrcaSlicer
    uploads the file itself (Upload or Upload and Print)."""
    fake = fakes.FakePrinter()
    test.addCleanup(fake.close)
    with_machine(fake)
    orca = fakes.install_orca(answer={"map": {}, "prefs": dict(prefs), "purifier": "auto"})
    ns = fakes.load_wheel(build_wheel())
    test.addCleanup(lambda: ns["service"]().close())
    create = orca.host.ui.create_window

    def window(*a, **kw):
        during_window(fake)
        return create(*a, **kw)
    orca.host.ui.create_window = window
    fd, path = tempfile.mkstemp(suffix=".gcode")
    os.close(fd)
    test.addCleanup(os.remove, path)
    Path(path).write_text(SAMPLE)
    ctx = types.SimpleNamespace(step="post", gcode_path=path, host="OctoPrint", output_name="part.gcode",
                                config_value=lambda k: {"print_host": fake.host}.get(k, ""))
    result = ns["U1PrintSetup"]().execute(ctx)
    return result, fake, Path(path).read_text()


def printing(fake):
    fake.state = "printing"
    with_machine(fake, "PRINTING")


class UploadToABusyU1(unittest.TestCase):
    def test_no_command_and_no_record_in_the_file_with_defaults_on_or_off(self):
        for level in (True, False):
            with self.subTest(bed_level=level):
                prefs = {"bed_level": level, "flow_calibrate": level, "time_lapse_camera": level}
                result, fake, text = send_through_print_setup(self, prefs, printing)
                self.assertEqual(result.status, "success", result.message)
                self.assertEqual(fake.scripts, [])            # nothing reaches a busy U1 (it refuses BED_LEVEL anyway)
                self.assertEqual(fake.started, [])            # nothing is started or scheduled
                self.assertNotIn("print setup sent", text)    # the file keeps no record of options or toolhead map
                self.assertNotIn("SET_PRINT_PREFERENCES", text)
                self.assertNotIn("SET_PRINT_EXTRUDER_MAP", text)

    def test_an_idle_u1_still_gets_the_options_when_the_setup_is_applied(self):
        result, fake, text = send_through_print_setup(self, {"bed_level": True, "flow_calibrate": False,
                                                             "time_lapse_camera": False}, lambda f: None)
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(len(fake.scripts), 1)
        self.assertIn("SET_PRINT_PREFERENCES BED_LEVEL=1", fake.scripts[0])
        self.assertIn("print setup sent", text)


class LevelingThenFilesPrint(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.fake.task["auto_bed_leveling"] = False   # what the firmware holds after any print ends
        self.replies = []
        self.svc = Service(self.replies.append, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host))

    def run_cmd(self, rid, cmd, args):
        self.svc.submit(rid, cmd, args, self.svc.generation)
        self.assertTrue(wait_for(lambda: any(m.get("id") == rid for m in self.replies)))
        return next(m for m in self.replies if m.get("id") == rid)

    def test_turned_on_while_idle_then_that_file_starts_with_nothing_else_sent(self):
        reply = self.run_cmd(1, "preferences", {"prefs": {"bed_level": True}})
        self.assertNotIn("error", reply)
        self.assertEqual(len(self.fake.scripts), 1)
        self.assertIn("SET_PRINT_PREFERENCES BED_LEVEL=1", self.fake.scripts[0])
        self.assertNotIn("FLOW_CALIBRATE", self.fake.scripts[0])   # only what was changed
        reply = self.run_cmd(2, "print_file", {"path": "gcodes/b.gcode"})
        self.assertNotIn("error", reply)
        self.assertEqual(self.fake.started, ["b.gcode"])
        self.assertEqual(len(self.fake.scripts), 1)   # Start print sends no print options or map of its own

    def test_refused_while_the_u1_is_busy(self):
        with_machine(self.fake, "PRINTING")
        with self.assertRaises(PrinterError):
            self.svc.cmd_preferences({"bed_level": True})
        self.assertEqual(self.fake.scripts, [])


if __name__ == "__main__":
    unittest.main()
