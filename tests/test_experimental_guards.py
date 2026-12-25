"""A G-code an experimental feature changed (SwapLess, in-part prime) is sent once, by the choices of its own print setup:
never again without them, and never to a U1 whose filaments multiACE routes by now. The three ways a print leaves
(U1PrintSetup, the print bridge, the printer agent) on in-memory printers; no socket, no process."""

import contextlib
import importlib
import os
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

guard = importlib.import_module("test_pa_nozzle_guard")   # imported whole, so its tests are not collected here again
agent, u1 = guard.agent, guard.u1
ops = importlib.import_module("towerless_ops")
moonraker = importlib.import_module("moonraker")
sliced = importlib.import_module("towerless_gcode").sliced

MARKS = ("; SWAPLESS v0 batch=2", "; TOWERLESS v0 in-part prime")
FLAGS = dict.fromkeys((ops.HINT, ops.DIAGNOSTICS, ops.SWAPLESS, ops.INPART), True)
ACE = {"api_version": u1.ACE_API, "mode": "multi", "aces": []}
LINES = guard.GCODE.split("\n")


def changed(mark=MARKS[0], tail=()):
    at = LINES.index(";LAYER_CHANGE")
    return "\n".join([*LINES[:at], mark, *LINES[at:], *tail]) + "\n"


class Printer(guard.BridgePrinter):
    """ace: multiACE routes its filaments now."""

    def __init__(self, ace=False, **kw):
        super().__init__(**kw)
        self.ace = ace

    def raw(self):
        return {**super().raw(), **({"ace": ACE} if self.ace else {})}


class SetupTests(guard.Base):
    """U1PrintSetup.execute, OrcaSlicer's own upload behind it."""

    def run_route(self, printer, **kw):
        with mock.patch.object(ops, "remember_tower"):          # the borrowed route's service only books filament
            return guard.PluginRoute.run_route(self, printer, **kw)

    def setUp(self):
        super().setUp()
        self.spools = {}
        self.P.get_store(None).update({"mode": "expert", **FLAGS})
        self.lines = sliced(infill_first=True)
        self.answer.update(map={str(t): t for t in range(4)}, experimental={"swapless": True, "inpart": True})

    def printer(self, **kw):
        printer = Printer(**kw)
        printer.task.update(filament_exist=[True] * 4, filament_type=["PLA"] * 4, filament_sub_type=["Basic"] * 4,
                            filament_vendor=["Generic"] * 4)
        cfg = self.P.gcode.settings(self.lines)
        filaments = self.P.gcode.filaments(self.lines, cfg)
        self.answer["acknowledged"] = u1.warning_ids(filaments, printer.heads(), {t: t for t in range(4)})
        return printer

    def test_a_busy_printers_resend_is_refused(self):
        """The first send went to a busy U1: the file is changed, but no toolhead map went out, so it is not marked done.
        The same file again would go through a new print setup whose switches could not undo a thing."""
        printer = self.printer()
        printer.state = "printing"
        result, writes = self.run_route(printer, text="\n".join(self.lines))
        self.assertEqual((result.status, len(writes)), ("success", 1), result.message)
        first = writes[0]
        self.assertTrue(ops.rewritten(first))
        self.assertFalse(agent.setup_done(first))
        for state in ("standby", "printing"):
            self.answer["experimental"] = {}
            printer = self.printer()
            printer.state = state
            result, writes = self.run_route(printer, text="\n".join(first))
            self.assertEqual((result.status, writes), ("failure", []))
            self.assertIn("slice it again", result.message)
            self.assertNotIn("script", printer.calls)

    def test_either_mark_refuses_and_a_finished_setup_does_not(self):
        for mark in MARKS:
            result, writes = self.run_route(self.printer(), text=changed(mark))
            self.assertEqual((result.status, writes), ("failure", []))
            self.assertIn("slice it again", result.message)
            result, writes = self.run_route(self.printer(), text=changed(mark, [agent.SETUP_DONE]))
            self.assertEqual(result.status, "success", result.message)

    def test_multiace_switched_on_meanwhile_is_refused_whatever_the_preflight_setting(self):
        for preflight in (False, True):
            self.P.get_store(None).update({"multiace_preflight": preflight})
            printer = self.printer()
            result, writes = self.run_route(printer, text="\n".join(self.lines),
                                            after_window=lambda p=printer: setattr(p, "ace", True))
            with self.subTest(preflight=preflight):
                self.assertEqual((result.status, writes), ("failure", []))
                self.assertIn("multiACE", result.message)
                self.assertNotIn("script", printer.calls)
        self.P.get_store(None).update({"multiace_preflight": False})
        sent = self.P.setup_sent_line({0: 0, 1: 1}, {}, False)                  # printed again from OrcaSlicer
        printer = self.printer(ace=True)
        result, _ = self.run_route(printer, text=changed(tail=[agent.SETUP_DONE, sent]))
        self.assertEqual(result.status, "failure")
        self.assertIn("multiACE", result.message)
        self.assertNotIn("script", printer.calls)

    def test_the_window_shows_and_sends_the_same_times(self):
        """The times are read once for the window, also when the monitor learns more of them while it is open."""
        seen = []
        real = ops.apply

        def spy(lines, cfg, options, choice, *rest):
            seen.append(choice["swap_s"])
            return real(lines, cfg, options, choice, *rest)
        times = iter([((13.8, False), (21.0, True)), ((13.8, False), (99.0, True))])
        with mock.patch.object(ops, "seconds", lambda *a: next(times)), mock.patch.object(ops, "apply", spy):
            result, _ = self.run_route(self.printer(), text="\n".join(self.lines))
        self.assertEqual((result.status, seen), ("success", [21.0]), result.message)


class WindowTests(guard.Base):
    """The page asks for a new dry run when the toolheads or the printer it shows change."""

    def test_another_choice_is_answered_with_its_number(self):
        from test_review_cov_plugin import ScriptWindow
        asked = []

        class Dry:
            def preview(self, host, mapping, multiace):
                asked.append((host, mapping, multiace))
                return {"swapless": {"swaps_before": len(asked)}}

        def script(window):
            window.on_message({"ready": True})
            window.on_message({"trial": 3, "map": {"0": 1, "1": 0, "9": 1, "x": 2, "2": "3"}})
            window.on_message({"trial": True, "map": {}})
            for _ in range(200):
                if any(m.get("trial") == 3 for m in window.posted):
                    break
                time.sleep(0.02)
            window.on_submit({"cancelled": True})
        box = []

        def create(html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=0):
            box.append(ScriptWindow(on_message, on_submit, script))
            return box[0]
        printer = Printer()
        filaments = [{"index": t, "type": "PLA", "colour": "#FF0000"} for t in range(4)]
        extras = {"trial": mock.Mock(result=lambda timeout: {}), "dry": Dry(), "options": FLAGS}
        with mock.patch.object(self.P.orca.host.ui, "create_window", create), self.assertRaises(self.P.Cancelled):
            self.P.ask_setup({"name": "x"}, lambda: False, filaments, printer.heads(), {t: t for t in range(4)}, {}, "auto", printer,
                             extras, host="192.0.2.10")
        self.assertEqual(asked, [("192.0.2.10", {0: 1, 1: 0, 2: 2, 3: 3}, False)])
        self.assertIn({"experimental": {"swapless": {"swaps_before": 1}}, "trial": 3}, box[0].posted)


class BridgeTests(guard.Base):
    HOST, send = guard.BridgeRoute.HOST, guard.BridgeRoute.send

    def setUp(self):
        super().setUp()
        self.P.get_store(None).update({"host": self.HOST})

    def refused(self, printer, text, why="multiACE", **kw):
        with self.assertRaises(self.P.bridge.Refused) as caught:
            self.send(printer, text, **kw)
        self.assertEqual(caught.exception.status, 409)
        self.assertIn(why, str(caught.exception))
        self.assertNotIn("print_start", printer.calls)

    def test_multiace_before_and_after_the_upload(self):
        done = [agent.SETUP_DONE, self.P.bridge.route_line(self.HOST, self.P.bridge_key())]
        for preflight in (False, True):
            self.P.get_store(None).update({"mode": "expert", "multiace_preflight": preflight})
            for mark in MARKS:
                for start in (True, False):
                    printer = Printer(ace=True)
                    self.refused(printer, changed(mark, done), start=start)
                    self.assertNotIn("upload", printer.calls)
                printer = Printer()
                printer.on_upload = lambda p=printer: setattr(p, "ace", True)
                self.refused(printer, changed(mark, done), "nothing was started")
                self.assertIn("upload", printer.calls)
        printer = Printer()
        self.send(printer, changed(tail=done))
        self.assertEqual(printer.calls.count("print_start"), 1)


class AgentTests(guard.Base):
    def run_job(self, printer, text, **options):
        options = {**self.P.get_store(None).effective(), **options}
        return agent.run_job(printer, self.job_file(text, printer), "part", 1, "[0, 1]", options, lambda view: {}, {}, "0",
                             os.path.join(self.tmp, "work"))

    def test_multiace_before_and_after_the_upload(self):
        text = changed(tail=[agent.SETUP_DONE])
        for preflight in (False, True):
            printer = Printer(ace=True)
            with self.assertRaisesRegex(moonraker.PrinterError, "multiACE"):
                self.run_job(printer, text, multiace_preflight=preflight)
            self.assertNotIn("upload", printer.calls)
        printer = Printer()
        printer.on_upload = lambda: setattr(printer, "ace", True)
        with self.assertRaisesRegex(agent.JobError, "multiACE.*nothing was started"):
            self.run_job(printer, text)
        self.assertEqual([c for c in printer.calls if c != "status"], ["upload"])
        printer = Printer()
        self.run_job(printer, text)
        self.assertIn("print_start", printer.calls)

    def test_a_changed_file_without_a_finished_setup_is_not_printed(self):
        for mark in MARKS:
            printer = Printer()
            with self.assertRaisesRegex(agent.JobError, "slice it again"):
                self.run_job(printer, changed(mark))
            self.assertNotIn("upload", printer.calls)

    def test_send_stores_it_except_for_multiace(self):
        path, work = self.job_file(changed(), Printer()), os.path.join(self.tmp, "work")
        options = self.P.get_store(None).effective()
        self.assertEqual(agent.send_job(Printer(), path, "b", 1, options, "0", work), "b.gcode")
        printer = Printer(ace=True)
        with self.assertRaisesRegex(moonraker.PrinterError, "multiACE"):
            agent.send_job(printer, path, "b", 1, options, "0", work)
        self.assertNotIn("upload", printer.calls)


class PreflightTests(unittest.TestCase):
    def test_the_refusal_needs_both(self):
        for file, view, refused in ((True, {"ace": {"mode": "head"}}, True), (True, {"ace": None}, False), (True, None, False),
                                    (False, {"ace": {"mode": "head"}}, False)):
            with self.subTest(file=file, view=view):
                with self.assertRaises(moonraker.PrinterError) if refused else contextlib.nullcontext():
                    ops.refuse_multiace(file, view)


if __name__ == "__main__":
    unittest.main()
