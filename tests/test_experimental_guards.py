"""A G-code an experimental feature changed (SwapLess, in-part prime) is sent once, by the choices of its own print setup:
never again without them, and never to a U1 whose filaments multiACE routes by now. The three ways a print leaves
(U1PrintSetup, the print bridge, the printer agent) on in-memory printers; no socket, no process."""

import contextlib
import importlib
import os
import sys
import tempfile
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


def handoffs(plugin):
    return os.path.join(plugin._storage(), plugin.JOBS_DIR)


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
        self.assertEqual((result.status, writes), ("failure", []))
        self.assertIn("so nothing was sent", result.message)
        self.assertNotIn("script", printer.calls)
        result, writes = self.run_route(printer, text="\n".join(self.lines), bridged=True)
        self.assertEqual((result.status, len(writes)), ("success", 1), result.message)
        first = writes[0]
        self.assertTrue(agent.stored_only(first))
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

    def test_either_mark_refuses_also_with_a_finished_setup(self):
        sent = self.P.setup_sent_line({0: 0, 1: 1}, {}, False)
        for mark in MARKS:
            for tail in ([], [agent.SETUP_DONE], [agent.SETUP_DONE, sent]):
                printer = self.printer()
                result, writes = self.run_route(printer, text=changed(mark, tail))
                self.assertEqual((result.status, writes), ("failure", []))
                self.assertIn("slice it again", result.message)
                self.assertNotIn("script", printer.calls)
        result, _ = self.run_route(self.printer(), text=changed("; plain", [agent.SETUP_DONE, sent]))
        self.assertEqual(result.status, "failure", result.message)
        self.assertIn("Slice the file again", result.message)

    def test_what_this_setup_changed_may_be_uploaded_once(self):
        """The file as written goes on to the printer agent; sent again later, unticked or not, it is refused everywhere."""
        printer = self.printer()
        result, writes = self.run_route(printer, text="\n".join(self.lines))
        self.assertEqual(result.status, "success", result.message)
        self.assertTrue(ops.rewritten(writes[0]) and agent.setup_done(writes[0]))
        text, folder = "\n".join(writes[0]), handoffs(self.P)
        path, options = self.job_file(text, Printer()), self.P.get_store(None).effective()

        def run(printer):
            agent.run_job(printer, path, "part", 1, "[0, 1, 2, 3]", options, lambda view: {}, {}, "0", folder)
        run(printer)
        self.assertEqual(printer.calls.count("print_start"), 1)
        printer = self.printer()
        with self.assertRaisesRegex(agent.JobError, "slice it again"):
            run(printer)
        self.assertNotIn("upload", printer.calls)
        self.answer["experimental"] = {}
        result, again = self.run_route(self.printer(), text=text)
        self.assertEqual((result.status, again), ("failure", []))

    def test_a_second_print_setup_ends_the_first_ones_upload(self):
        _, writes = self.run_route(self.printer(), text="\n".join(self.lines))
        self.run_route(self.printer(), text="\n".join(writes[0]))
        self.assertFalse(ops.take_handoff(writes[0], handoffs(self.P)))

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


    def test_from_a_multiace_printer_to_an_ordinary_one(self):
        """The first printer has no map (multiACE routes there). The dry run for the second one gets the file's filaments
        on that printer's toolheads; a filament the file has not, or a toolhead the U1 has not, is left out."""
        from test_review_cov_plugin import ScriptWindow
        asked, box = [], []
        first, second = Printer(ace=True), Printer(address="192.0.2.20")
        filaments = [{"index": t, "type": "PLA", "colour": "#FF0000"} for t in range(2)]

        class Dry:
            def preview(self, host, mapping, multiace):
                asked.append((host, mapping, multiace))
                return {}

        def wait(until):
            for _ in range(250):
                if until():
                    return
                time.sleep(0.02)

        def script(window):
            window.on_message({"ready": True})
            window.on_message({"trial": 1, "map": {"0": 1}})
            wait(lambda: len(asked) == 1)
            window.on_message({"printer": 1})
            wait(lambda: any(m.get("printer") == 1 for m in window.posted))
            window.on_message({"trial": 2, "map": {"0": 2, "1": 2, "7": 1}})
            wait(lambda: len(asked) == 2)
            window.on_message({"trial": 3, "map": {"0": 9, "1": -1}})
            wait(lambda: len(asked) == 3)
            window.on_submit({"cancelled": True})

        def create(html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=0):
            box.append(ScriptWindow(on_message, on_submit, script))
            return box[0]
        own = {"commands": None, "multiace": False, "prefs": {}, "pa": {}}
        extras = {"trial": mock.Mock(result=lambda timeout: {}), "dry": Dry(), "options": FLAGS, "multiace": True, "reread": lambda *a: dict(own),
                  "printers": [{"name": "a", "host": "192.0.2.10", "api_key": ""}, {"name": "b", "host": "192.0.2.20", "api_key": ""}]}
        with mock.patch.object(self.P.orca.host.ui, "create_window", create), \
                mock.patch.object(self.P, "Moonraker", lambda host, key="", timeout=5, **kw: second), self.assertRaises(self.P.Cancelled):
            self.P.ask_setup({"name": "x"}, lambda: False, filaments, first.heads(), {}, {}, "auto", first, extras, host="192.0.2.10")
        self.assertEqual(asked, [("192.0.2.10", {}, True), ("192.0.2.20", {0: 2, 1: 2}, False),
                                 ("192.0.2.20", u1.auto_map(filaments, second.heads()), False)])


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
        route = self.P.bridge.route_line(self.HOST, self.P.bridge_key())
        done = [agent.SETUP_DONE, route]

        def fresh(mark=MARKS[0]):
            return guard.fakes.prepared_job(agent, handoffs(self.P), changed(mark, [route]), self.HOST, Printer().raw())
        for preflight in (False, True):
            self.P.get_store(None).update({"mode": "expert", "multiace_preflight": preflight})
            for mark in MARKS:
                for start in (True, False):
                    printer = Printer(ace=True)
                    self.refused(printer, changed(mark, done), start=start)
                    self.assertNotIn("upload", printer.calls)
                printer = Printer()
                printer.on_upload = lambda p=printer: setattr(p, "ace", True)
                self.refused(printer, fresh(mark), "nothing was started")
                self.assertIn("upload", printer.calls)
        printer, text = Printer(), fresh()
        self.send(printer, text)
        self.assertEqual(printer.calls.count("print_start"), 1)
        for again in (text, changed(tail=done)):                   # printed again later: a finished setup is no excuse
            printer = Printer()
            self.refused(printer, again, "slice it again")
            self.assertNotIn("upload", printer.calls)
        text = fresh()
        self.send(Printer(), text, start=False)                    # Send stores it, and that was its one upload
        self.refused(Printer(), text, "slice it again")

    def test_a_refused_upload_uses_up_the_handoff(self):
        """Whatever refuses it, the same file does not print later without a new print setup."""
        route = self.P.bridge.route_line(self.HOST, self.P.bridge_key())

        def refuse(name, text):
            printer = Printer(ace=name == "multiACE")
            if name == "running":
                printer.state, printer.filename = "printing", "part.gcode"
            with mock.patch.object(self.P, "external_setup", lambda cfg: name == "external"), \
                    self.assertRaises(self.P.bridge.Refused):
                self.send(printer, text)
            self.assertNotIn("upload", printer.calls)
        for name in ("multiACE", "running", "external"):
            text = changed(tail=[agent.SETUP_DONE, *ops.hand_off(handoffs(self.P)), route])
            with self.subTest(name=name):
                refuse(name, text)
                self.assertFalse([f for f in os.listdir(handoffs(self.P)) if f.startswith("handoff-")])
                printer = Printer()
                self.refused(printer, text, "slice it again")
                self.assertNotIn("upload", printer.calls)


class AgentTests(guard.Base):
    def fresh(self):
        printer = Printer()
        return guard.fakes.prepared_job(agent, os.path.join(self.tmp, "work"), changed(), printer.address,
                                        printer.raw(), bridged=False)

    def run_job(self, printer, text, **options):
        options = {**self.P.get_store(None).effective(), **options}
        return agent.run_job(printer, self.job_file(text, printer), "part", 1, "[0, 1]", options, lambda view: {}, {}, "0",
                             os.path.join(self.tmp, "work"))

    def test_multiace_before_and_after_the_upload(self):
        fresh = self.fresh
        for preflight in (False, True):
            printer = Printer(ace=True)
            with self.assertRaisesRegex(moonraker.PrinterError, "multiACE"):
                self.run_job(printer, fresh(), multiace_preflight=preflight)
            self.assertNotIn("upload", printer.calls)
        printer = Printer()
        printer.on_upload = lambda: setattr(printer, "ace", True)
        with self.assertRaisesRegex(agent.JobError, "multiACE.*nothing was started"):
            self.run_job(printer, fresh())
        self.assertEqual([c for c in printer.calls if c != "status"], ["upload"])
        printer, text = Printer(), fresh()
        self.run_job(printer, text)
        self.assertIn("print_start", printer.calls)
        for again in (text, changed(tail=[agent.SETUP_DONE])):
            printer = Printer()
            with self.assertRaisesRegex(agent.JobError, "slice it again"):
                self.run_job(printer, again)
            self.assertNotIn("upload", printer.calls)

    def test_the_printer_is_asked_again_right_before_the_upload_and_the_start(self):
        def on(printer, read):
            printer.at_read[read] = lambda: setattr(printer, "ace", True)
            return printer
        text = self.fresh
        printer = on(Printer(), 2)                      # read 1 opens the job, 2 comes after the work on the file
        with self.assertRaisesRegex(moonraker.PrinterError, "multiACE"):
            self.run_job(printer, text())
        self.assertNotIn("upload", printer.calls)
        printer = on(Printer(), 4)                      # 3 is the one after the upload, 4 the last before the start
        with self.assertRaisesRegex(agent.JobError, "multiACE.*nothing was started"):
            self.run_job(printer, text())
        self.assertNotIn("print_start", printer.calls)
        printer = on(Printer(), 2)                      # Send
        with self.assertRaisesRegex(moonraker.PrinterError, "multiACE"):
            agent.send_job(printer, self.job_file(changed(), printer), "b", 1, self.P.get_store(None).effective(), "0",
                           os.path.join(self.tmp, "work"))
        self.assertNotIn("upload", printer.calls)

    def test_a_cancel_or_a_print_during_the_last_status_read_starts_nothing(self):
        """Read 4 is the last one before the start; its answer can take seconds."""
        text = self.fresh
        options, stop = self.P.get_store(None).effective(), []
        printer = Printer()
        printer.at_read[4] = lambda: stop.append(True)
        with self.assertRaises(moonraker.UploadCancelled):
            agent.run_job(printer, self.job_file(text(), printer), "part", 1, "[0, 1]", options, lambda view: {}, {}, "0",
                          os.path.join(self.tmp, "work"), cancelled=lambda: bool(stop))
        self.assertEqual((stop, printer.calls.count("upload"), "print_start" in printer.calls), ([True], 1, False))
        printer = Printer()
        printer.at_read[4] = lambda: setattr(printer, "state", "printing")
        with self.assertRaisesRegex(agent.JobError, "nothing was started"):
            self.run_job(printer, text())
        self.assertEqual((printer.calls.count("upload"), "print_start" in printer.calls), (1, False))

    def test_the_printer_picked_in_the_window_is_the_one_asked(self):
        lines = sliced(infill_first=True)
        for read, uploaded in ((2, False), (4, True)):
            first, second = Printer(), Printer(address="192.0.2.20")
            second.task.update(filament_exist=[True] * 4, filament_type=["PLA"] * 4)
            second.at_read[read] = lambda p=second: setattr(p, "ace", True)      # 1: after the window, 2: before the upload

            def choose(view, filaments, mapping, prefs, *rest, second=second):
                return {"map": {t: t for t in range(4)}, "prefs": {}, "purifier": "off", "heads": second.heads(), "commands": False, "multiace": False,
                        "experimental": {"swapless": True, "inpart": True}, "printer": {"client": second, "host": second.address, "api_key": ""}}
            with self.subTest(read=read), self.assertRaisesRegex(moonraker.PrinterError if not uploaded else agent.JobError, "multiACE"):
                agent.run_job(first, self.job_file("\n".join(lines), first), "part", 1, "[0, 1, 2, 3]",
                              {**self.P.get_store(None).effective(), **FLAGS}, lambda view: {}, {}, "0", os.path.join(self.tmp, "work"),
                              choose=choose, switchable=True)
            self.assertEqual(("upload" in second.calls, "print_start" in second.calls, "upload" in first.calls), (uploaded, False, False))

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


class HandoffTests(unittest.TestCase):
    def test_once_soon_and_only_by_its_own_number(self):
        with tempfile.TemporaryDirectory() as folder:
            line, = ops.hand_off(folder)
            self.assertFalse(ops.take_handoff(["; other"], folder))
            self.assertFalse(ops.take_handoff([line[:-1] + ("0" if line[-1] != "0" else "1")], folder))
            self.assertFalse(ops.take_handoff([ops.HANDOFF + "../" + line[len(ops.HANDOFF):]], folder))
            self.assertEqual([ops.take_handoff(["G1", line, "; end"], folder) for _ in range(2)], [True, False])
            old, = ops.hand_off(folder)
            at = os.path.join(folder, old[len(ops.HANDOFF):])
            os.utime(at, (time.time() - ops.HANDOFF_S - 5,) * 2)
            self.assertFalse(ops.take_handoff([old], folder))
            left, = ops.hand_off(folder)
            os.utime(os.path.join(folder, left[len(ops.HANDOFF):]), (1, 1))
            ops.hand_off(folder)
            self.assertEqual(len(os.listdir(folder)), 1)                # one nobody took is swept
        self.assertEqual(ops.hand_off(""), [])
        self.assertFalse(ops.take_handoff([line], ""))


class PreflightTests(unittest.TestCase):
    def test_the_refusal_needs_both(self):
        for file, view, refused in ((True, {"ace": {"mode": "head"}}, True), (True, {"ace": None}, False), (True, None, False),
                                    (False, {"ace": {"mode": "head"}}, False)):
            with self.subTest(file=file, view=view):
                with self.assertRaises(moonraker.PrinterError) if refused else contextlib.nullcontext():
                    ops.refuse_multiace(file, view)


if __name__ == "__main__":
    unittest.main()
