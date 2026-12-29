"""Scheduled start (GitHub #266): the file itself waits before anything heats or homes. gcode.apply_schedule, the
print setup's answer, the printer-agent and slicing-pipeline routes."""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402  (fake orca module)

fakes.install_orca()
import gcode  # noqa: E402
import test_pa_nozzle_guard as guard  # noqa: E402  (the plugin's two send routes against a fake U1)

PART = ["; HEADER_BLOCK_START", "; total layer number: 2", "; HEADER_BLOCK_END", "", "; thumbnail begin 32x32 4",
        "; AAAA", "; thumbnail end", "; EXECUTABLE_BLOCK_START", "M73 P0 R10", "M140 S60", "M104 S220", "PRINT_START",
        "G28", ";LAYER_CHANGE", "G1 X1"]
FIRST = PART.index("M73 P0 R10")


def block(lines):
    begin = next(i for i, l in enumerate(lines) if l.startswith(gcode.SCHEDULE_BEGIN))
    return lines[begin:lines.index(gcode.SCHEDULE_END) + 1]


def waited_ms(lines):
    return sum(int(l[4:]) for l in lines if l.startswith("G4 P"))


class ApplySchedule(unittest.TestCase):
    def test_goes_before_the_first_command_and_nothing_heats_or_homes_before_the_wait(self):
        out = gcode.apply_schedule(PART, 3600)
        self.assertEqual(out[:FIRST], PART[:FIRST])   # header and thumbnail stay on top
        self.assertTrue(out[FIRST].startswith(gcode.SCHEDULE_BEGIN))
        self.assertEqual(out[FIRST + 1:FIRST + 6], ["M140 S0", "M104 T0 S0", "M104 T1 S0", "M104 T2 S0", "M104 T3 S0"])
        self.assertLess(FIRST + 5, out.index(next(l for l in out if l.startswith("G4 P"))))
        self.assertEqual(out[out.index(gcode.SCHEDULE_END) + 1:], PART[FIRST:])
        for line in block(out):
            self.assertRegex(line, r"^(;|M140 S0$|M104 T[0-3] S0$|G4 P\d+$|M117)")

    def test_before_print_start_when_it_is_the_first_command(self):
        out = gcode.apply_schedule(["; x", "PRINT_START"], 60)
        self.assertLess(out.index(gcode.SCHEDULE_END), out.index("PRINT_START"))

    def test_dwells_are_short_and_add_up(self):
        for delay in (1, 7, 60, 90, 3600, gcode.MAX_SCHEDULE_S):
            dwells = [int(l[4:]) for l in gcode.apply_schedule(PART, delay) if l.startswith("G4 P")]
            self.assertEqual(sum(dwells), delay * 1000, delay)
            self.assertLessEqual(max(dwells), gcode.SCHEDULE_CHUNK_MS)

    def test_countdown_once_a_minute_in_plain_ascii_then_cleared(self):
        wait = block(gcode.apply_schedule(PART, 3690))
        shown = [l for l in wait if l.startswith("M117")]
        self.assertEqual(len(shown), 62 + 1)
        self.assertEqual(shown[0], "M117 Scheduled: 1h 2m left")
        self.assertEqual(shown[-2], "M117 Scheduled: 0h 1m left")
        self.assertEqual(wait[-2:], ["M117", gcode.SCHEDULE_END])
        for line in shown:
            self.assertTrue(line.isascii() and ";" not in line and "\n" not in line)

    def test_applying_again_replaces_and_zero_removes(self):
        once = gcode.apply_schedule(PART, 120)
        self.assertEqual(gcode.apply_schedule(once, 120), once)
        self.assertEqual(waited_ms(gcode.apply_schedule(once, 30)), 30000)
        self.assertEqual(gcode.apply_schedule(once, 0), PART)
        self.assertEqual(gcode.apply_schedule(PART, -5), PART)
        self.assertEqual((gcode.has_schedule(PART), gcode.has_schedule(once)), (False, True))

    def test_limit_and_label(self):
        with self.assertRaises(ValueError):
            gcode.apply_schedule(PART, gcode.MAX_SCHEDULE_S + 1)
        out = gcode.apply_schedule(PART, 5, "at\n07:00")
        self.assertIn(gcode.SCHEDULE_BEGIN + " at 07:00", out)
        self.assertEqual(gcode.apply_schedule(out, 0), PART)


class Answer(guard.Base):
    """plugin._clean_answer: the window's schedule, checked again."""

    def clean(self, schedule, ace=False):
        answer = {} if schedule is None else {"schedule": schedule}
        return self.P._clean_answer(answer, [], {}, [], {}, "auto", True, ace)["delay_s"]

    def test_accepts_at_delay_and_now(self):
        self.assertEqual(self.clean(None), 0)
        self.assertEqual(self.clean({"mode": "now", "delay_s": 999}), 0)
        self.assertEqual(self.clean({"mode": "at", "delay_s": 60}), 60)
        self.assertEqual(self.clean({"mode": "delay", "delay_s": gcode.MAX_SCHEDULE_S}), gcode.MAX_SCHEDULE_S)

    def test_refuses_what_it_cannot_honour(self):
        for bad in ("later", {}, {"mode": "delay"}, {"mode": "soon", "delay_s": 60}, {"mode": "delay", "delay_s": -1},
                    {"mode": "delay", "delay_s": gcode.MAX_SCHEDULE_S + 1}, {"mode": "delay", "delay_s": 60.0},
                    {"mode": "delay", "delay_s": True}, {"mode": "delay", "delay_s": "60"}):
            with self.assertRaises(self.P.PrinterError, msg=bad):
                self.clean(bad)
        with self.assertRaises(self.P.PrinterError):
            self.clean({"mode": "delay", "delay_s": 60}, ace=True)


SCHEDULE = {"mode": "delay", "delay_s": 90}
PRINTING = {"print_stats": {"state": "printing", "filename": "other.gcode"}}


def never_remembered(case):
    saved = case.P.get_store(None).raw()
    case.assertNotRegex(repr(saved), r"delay_s|schedule")


class Pipeline(guard.Base):
    run_route = guard.PluginRoute.run_route

    def route(self, printer=None, **kw):
        self.answer["schedule"] = SCHEDULE
        result, writes = self.run_route(printer or guard.Printer(), **kw)
        return result, writes

    def test_the_wait_is_written_once_and_never_remembered(self):
        result, writes = self.route()
        self.assertEqual(result.status, "success", result.message)
        lines = writes[-1]
        self.assertEqual(waited_ms(lines), 90000)
        self.assertLess(lines.index(gcode.SCHEDULE_END), next(i for i, l in enumerate(lines) if l.startswith("PRINT_START")))
        never_remembered(self)

    def test_a_second_pass_never_sends_the_old_wait_again(self):
        _, writes = self.route()
        result, again = self.route(text="\n".join(writes[-1]))
        self.assertEqual(result.status, "failure", result.message)
        self.assertIn("scheduled start", result.message)
        self.assertEqual(again, [])

    def test_a_u1_that_turned_busy_stores_the_file_without_a_wait(self):
        printer = guard.Printer()
        result, writes = self.route(printer, after_window=lambda: printer.__dict__.update(state="printing"))
        self.assertEqual((result.status, writes), ("failure", []))
        self.assertIn("so nothing was sent", result.message)
        self.assertNotIn("script", printer.calls)
        printer = guard.Printer()
        result, writes = self.route(printer, bridged=True, after_window=lambda: printer.__dict__.update(state="printing"))
        self.assertEqual(result.status, "success", result.message)
        self.assertFalse(gcode.has_schedule(writes[-1]))
        self.assertTrue(guard.agent.stored_only(writes[-1]))
        self.assertNotIn("script", printer.calls)


class Agent(guard.Base):
    run_route = guard.RunJobRoute.run_route

    def setUp(self):
        super().setUp()
        self.work = os.path.join(self.tmp, "work")
        os.mkdir(self.work)

    def test_the_upload_waits_and_the_next_print_does_not(self):
        printer = guard.Printer()
        self.answer["schedule"] = SCHEDULE
        self.assertIsNone(self.run_route(printer)[1])
        self.assertEqual(waited_ms(printer.uploaded), 90000)
        never_remembered(self)
        del self.answer["schedule"]
        printer = guard.Printer()
        self.assertIsNone(self.run_route(printer)[1])
        self.assertEqual(waited_ms(printer.uploaded), 0)


if __name__ == "__main__":
    unittest.main()
