"""NEON review leftovers (0.34.3): multiACE unit index, stale estimate, screen error after a switch, setup commands
bound to the printer, firmware values, non-finite numbers, G-code comments, preview tools, thumbnail type, ledger
tracking, Spooler's Spoolman, file replace and names. Fakes only; never a real printer.
Run: python3 -m unittest tests/test_neon_leftovers_core.py -v"""

import base64
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import agent  # noqa: E402
import extended  # noqa: E402
import fakes  # noqa: E402
import files  # noqa: E402
import gcode  # noqa: E402
import mcp_ops  # noqa: E402
import peers  # noqa: E402
import preview  # noqa: E402
import test_review_cov_plugin as cov  # noqa: E402
import u1  # noqa: E402
import usage  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402

REAL_REPLACE = os.replace


def status():
    return fakes.FakePrinter.status(types.SimpleNamespace(state="standby", task=fakes.task_config(), tags={}, extra={}))


def make(test, **target):
    client = mock.MagicMock()
    client.query.return_value = status()
    client.address = "10.0.0.7"
    pub, logs = [], []
    svc = Service(pub.append, log=logs.append, client_factory=lambda h, k: client)
    test.addCleanup(svc.close)
    svc.set_target(Target("10.0.0.7", **target))
    return svc, client, pub, logs


def ace(idx):
    return u1.ace_view({"api_version": 1, "mode": "multi", "aces": [{"idx": idx, "slots": []}]})


class AceIndexTests(unittest.TestCase):   # M10
    def test_unit_index_outside_0_to_15_falls_back_to_its_place(self):
        for idx, want in ((-1, 0), (10 ** 6, 0), (16, 0), (True, 0), ("2", 0), (1, 1), (15, 15)):
            with self.subTest(idx=idx):
                self.assertEqual(ace(idx)["units"][0]["index"], want)

    def test_negative_index_does_not_crash_the_device_tab(self):
        heads = u1.summarize(status())["heads"]
        self.assertIn("ams", agent.ams_block(heads, ace=ace(-1)))

    def test_labels_follow_the_same_index(self):
        state = {"aces": [{"idx": -1, "unit_name": "Left", "slots": []}]}
        self.assertEqual(u1.ace_with_labels(ace(-1), state)["units"][0]["name"], "Left")


class EstimateTests(unittest.TestCase):   # M11
    def test_no_file_gives_no_estimate_and_forgets_the_last_one(self):
        svc, client, _, _ = make(self)
        client.metadata.return_value = {"estimated_time": 3600}
        self.assertEqual(svc._estimate(client, "benchy.gcode"), 3600)
        self.assertIsNone(svc._estimate(client, ""))
        self.assertEqual(svc.job_estimate, (None, None))


class ScreenErrorTests(unittest.TestCase):   # L10
    def test_screen_error_of_the_previous_printer_is_dropped(self):
        svc, client, pub, _ = make(self)
        svc.firmware = {**svc.firmware, "kind": "extended"}
        client.raw.side_effect = PrinterError("down")
        gen = svc.generation
        with svc._bound(gen, client, svc.target):
            svc._push_screen()
        self.assertEqual([m["error"] for m in pub if m.get("type") == "screen_error"], ["down"])
        with svc.lock:
            svc.generation += 1
        with svc._bound(gen, client, svc.target):
            svc._push_screen()
        self.assertEqual(len([m for m in pub if m.get("type") == "screen_error"]), 1)


class SetupCommandTests(cov.Base):   # M18
    def test_setup_command_runs_bound_to_the_service_printer(self):
        host = "10.0.0.9"
        target = types.SimpleNamespace(ident=self.ns["usage"].printer_ident(host))
        seen = []

        class Bound:
            def __init__(self, *ctx, **k):
                self.ctx = ctx

            def __enter__(self):
                seen.append(("bound", self.ctx))

            def __exit__(self, *a):
                seen.append(("unbound",))

        svc = types.SimpleNamespace(target=None, _snapshot=lambda: (7, "client", target), _bound=Bound,
                                    cmd_spools=lambda: seen.append(("ran",)) or ["spool"])
        self.ns["_service"] = svc
        self.addCleanup(self.ns.__setitem__, "_service", None)
        window = cov.ScriptWindow(None, None, None)
        self.ns["_run_setup_command"](window, host, {"cmd": "spools", "id": 3}, lambda: None, threading.Event())
        self.assertEqual(window.posted, [{"type": "reply", "id": 3, "result": ["spool"]}])
        self.assertEqual(seen, [("bound", (7, "client", target)), ("ran",), ("unbound",)])


class ExtendedValueTests(unittest.TestCase):   # L2
    def test_dot_segments_are_refused(self):
        sent = []
        e = extended.Extended(types.SimpleNamespace(raw=lambda *a, **k: sent.append(a) or (b"SUCCESS: ok\n", {})))
        for value in (".", ".."):
            with self.subTest(value=value):
                with self.assertRaises(PrinterError):
                    e.set("spoolman", value)
                with self.assertRaises(ValueError):
                    extended._option(value, {})
        self.assertEqual(sent, [])


class NonFiniteTests(unittest.TestCase):   # L3
    def test_time_left_gives_no_estimate_for_non_finite_numbers(self):
        for view in ({"file_progress": 0.5, "estimated_time": math.inf},
                     {"file_progress": 0.5, "estimated_time": math.nan},
                     {"file_progress": 0.5, "print_duration": math.inf}):
            with self.subTest(view=view):
                self.assertIsNone(u1.time_left(view))

    def test_set_temperature_refuses_non_finite_targets(self):
        ops = mcp_ops.Ops(lambda: [], lambda: {}, lambda m: None, lambda m: None, lambda: [])
        for target in (math.inf, math.nan):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "temperature"):
                ops.set_temperature({"name": "U1"}, {"heater": "bed", "target": target})


class GcodeNumberTests(unittest.TestCase):   # L4
    def test_a_lone_dot_is_not_a_height(self):
        lines = ["; print_sequence = by object", "; max_print_height = .", "G1 Z. F600"]
        self.assertEqual(gcode.by_object_toolchange_lift(lines), lines)
        self.assertEqual(gcode._print_facts(["; max_print_height = 250.5"])[1], 250.5)


class PreviewToolTests(unittest.TestCase):   # L5
    def test_tool_255_and_up_are_ignored(self):
        lines = ["T0", ";LAYER_CHANGE", "G1 X0 Y0", "M83", "G1 X10 Y0 E1", "T256", "G1 X10 Y10 E1",
                 "T255", "G1 X0 Y10 E1"]
        view = preview.top_view(lines)
        self.assertIsNotNone(view)
        runs = base64.b64decode(view["runs"])
        tools = {runs[i + 1] for i in range(0, len(runs), 4) if runs[i + 2]}
        self.assertEqual(tools, {0})
        self.assertEqual(preview.tool_changes(["T0", "T300", "T1"]), 1)


class ThumbnailTypeTests(unittest.TestCase):   # L6
    def test_jpeg_thumbnail_is_labelled_jpeg(self):
        client = types.SimpleNamespace(thumbnail=lambda rel: b"\xff\xd8\xff\xe0jpeg")
        f = mcp_ops._Files(client)
        self.assertTrue(f.cmd_thumbnail("gcodes/a.gcode", ".thumbs/a.jpg").startswith("data:image/jpeg;base64,"))
        client.thumbnail = lambda rel: b"\x89PNG\r\n\x1a\nxx"
        self.assertTrue(f.cmd_thumbnail("gcodes/a.gcode", ".thumbs/a.png").startswith("data:image/png;base64,"))


class LockCheckDict(dict):
    def __init__(self, data, lock, seen):
        super().__init__(data)
        self.lock, self.seen = lock, seen

    def pop(self, *a):
        self.seen.append(self.lock.locked())
        return super().pop(*a)


class TrackingTests(unittest.TestCase):   # M22
    def test_booking_changes_per_head_under_the_ledger_lock(self):
        ledger, seen, notices = usage.Ledger(), [], []
        job = usage.Job("10.0.0.7", "", "a.gcode", {0: 3.0, 1: 2.0}, {0: 5}, "U1", "http://sm:7912")
        job.per_head = LockCheckDict(job.per_head, ledger.lock, seen)
        ledger.add(job)
        smc = mock.MagicMock(via_moonraker=False)
        fake = types.SimpleNamespace(client_factory=lambda h, k: None, _job_on_extended=lambda j, c: False,
                                     ledger=ledger, _notice=notices.append, log=lambda m: None)
        with mock.patch.object(usage.sm, "Spoolman", return_value=smc):
            usage.UsageMixin._book(fake, job)
        smc.use_weight.assert_called_once_with(5, 3.0)
        self.assertEqual(seen, [True, True])

    def test_usage_reply_holds_a_copy_of_per_head(self):
        svc, _, _, _ = make(self)
        job = usage.Job("10.0.0.7", "", "a.gcode", {0: 3.0}, None, "U1", "http://sm:7912")
        svc.ledger.add(job)
        grams = svc.cmd_usage()["pending"][0]["grams"]
        self.assertEqual(grams, {0: 3.0})
        self.assertIsNot(grams, job.per_head)

    def test_tracker_survives_an_unexpected_error(self):
        closing, logs, rounds = threading.Event(), [], []

        def due():
            rounds.append(1)
            if len(rounds) == 1:
                raise RuntimeError("boom")
            closing.set()
            return []
        fake = types.SimpleNamespace(_closing=closing, ledger=types.SimpleNamespace(due=due, hosts=lambda: [], stale=lambda: []),
                                     log=logs.append)
        with mock.patch.object(usage, "JOB_POLL", 0):
            usage.UsageMixin._track(fake)
        self.assertEqual(len(rounds), 2)
        self.assertTrue(any("boom" in m for m in logs))


class SpoolerSpoolmanTests(unittest.TestCase):   # M25
    URL = "http://spooler-sm:7912"

    def setUp(self):
        patcher = mock.patch.object(Service, "spooler_spoolman", return_value=self.URL)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_usage_is_booked_on_spoolers_spoolman(self):
        svc, _, _, _ = make(self)
        job = svc.remember_job("a.gcode", {0: 0}, [{"index": 0, "weight": 4.0}],
                               options={"spoolman_url": "", "spoolman_report_usage": True})
        self.assertIsNotNone(job)
        self.assertEqual(job.spoolman_url, self.URL)
        svc.set_target(Target("10.0.0.7"))   # selected again: the pending job is kept
        self.assertEqual([j.path for j in svc.ledger.pending()], ["a.gcode"])

    def test_auto_follow_runs_on_spoolers_spoolman(self):
        svc, _, _, _ = make(self)
        svc.firmware = {**svc.firmware, "kind": "stock"}
        view = u1.summarize(status())
        svc._spoolman_follow(view, svc.generation)
        changed = {**view, "heads": [dict(h) for h in view["heads"]]}
        changed["heads"][0].update(colour="#123456", official=False)
        with mock.patch.object(svc, "cmd_spools", return_value=[]) as spools:
            svc._spoolman_follow(changed, svc.generation)
        spools.assert_called_once()


class FileReplaceTests(unittest.TestCase):   # L13
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def busy_once(self):
        calls = []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) == 1:
                raise PermissionError("in use")
            return REAL_REPLACE(src, dst)
        return mock.patch("os.replace", side_effect=replace)

    def test_ledger_save_retries_a_busy_file(self):
        store = usage.LedgerStore(os.path.join(self.tmp, "ledger.json"), log=lambda m: None)
        self.addCleanup(lambda: __import__("locks").release(store.path + ".lock"))
        with self.busy_once():
            store.save([], [])
        with open(store.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["jobs"], [])

    def test_presence_write_retries_a_busy_file(self):
        path = os.path.join(self.tmp, "p.json")
        with self.busy_once():
            peers.write_json(path, {"a": 1})
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})

    def test_failed_move_leaves_no_empty_file(self):
        src, dst = os.path.join(self.tmp, "src.part"), os.path.join(self.tmp, "a.gcode")
        with open(src, "wb") as f:
            f.write(b"G28\n")
        with mock.patch("os.link", side_effect=OSError("no hard links")), \
                mock.patch("os.replace", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                files._link_new(src, dst)
        self.assertFalse(os.path.exists(dst))
        self.assertTrue(os.path.exists(src))

    def test_windows_device_names_are_not_used(self):
        for given, want in (("gcodes/CON.gcode", "_CON.gcode"), ("gcodes/nul", "_nul"), ("gcodes/com1.tar.gz", "_com1.tar.gz"),
                            ("gcodes/LPT9.gcode", "_LPT9.gcode"), ("gcodes/console.gcode", "console.gcode"),
                            ("gcodes/COM10.gcode", "COM10.gcode")):
            with self.subTest(name=given):
                self.assertEqual(files._local_name(given), want)


if __name__ == "__main__":
    unittest.main()
