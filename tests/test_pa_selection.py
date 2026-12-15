"""Save to spool through the real command queue, with in-memory printer and Spoolman reads."""

import json
import os
import queue
import sys
import unittest
from unittest.mock import Mock, call, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "u1control"))

import spoolman as sm  # noqa: E402
from service import Service, Target  # noqa: E402


SHOWN = {"head": 1, "expected_spool_id": 7, "expected_pa": 0.0375}
KEY = "0.4_high_flow"
CATALOG = "/v1/field/spool"
SPOOL = "/v1/spool/7"


class SaveSelection(unittest.TestCase):
    def setUp(self):
        self.replies, self.logs = queue.Queue(), []
        self.client = Mock(spec=["query", "gcode"])
        self.svc = Service(self.replies.put, log=self.logs.append, client_factory=lambda *_: self.client)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target("fixture.invalid"))
        self.svc.firmware["kind"] = "extended"
        self.api = sm.Spoolman()
        self.svc.spoolman, self.svc.spoolman_gen = self.api, self.svc.generation

    def save(self, args=SHOWN, *, at=None, change=None, create=False, reading=0.03751, diameter=0.4):
        def step(point):
            if point == at:
                with self.svc.lock:
                    if change:
                        change()
                    else:
                        self.svc.bindings[1] = 9

        def query(objects):
            step("query")
            return {"extruder1": {"pressure_advance": reading, "nozzle_volume_type": "High Flow"},
                    "configfile": {"settings": {"extruder1": {"nozzle_diameter": diameter}}}}

        def catalog(method, path, query=None, body=None):
            step(path if method == "GET" else method)
            if method == "GET":
                if path == CATALOG:
                    return [] if create else [{"key": sm.PA_FIELD}]
                if path == "/v1/spool":  # the existing refresh on success
                    return []
                return {"id": int(path.split("/")[-1]), "extra": {"batch": '"A"'}}

        self.client.reset_mock()
        self.client.query.side_effect = query
        self.api.call = Mock(side_effect=catalog)
        # submit takes the same RLock. The worker cannot check its generation until we release it.
        with self.svc.lock:
            self.svc.bindings = {0: 13, 1: 7}
            self.svc.submit("save", "save_pa", args.copy(), gen=self.svc.generation)
            step("queue")
        reply = self.replies.get(timeout=3)
        self.assertEqual(reply["id"], "save")
        self.assertEqual(self.logs, [])
        self.client.gcode.assert_not_called()
        self.assertLessEqual(self.client.query.call_count, 1)
        self.calls = [c.args[:2] for c in self.api.call.call_args_list]
        return reply

    def refused(self, *args, **options):
        reply = self.save(*args, **options)
        self.assertIn("error", reply)
        self.assertNotIn("result", reply)
        self.assertTrue(all(method == "GET" for method, _ in self.calls), self.calls)

    def test_duplicate_discovered_after_confirmation_blocks_the_save_until_a_clean_read(self):
        active = {"id": 7}
        with patch.object(self.api, "spools", return_value=[active, dict(active, location="Shelf")]):
            self.svc.cmd_spools()
        self.refused()
        self.client.query.assert_not_called()
        with patch.object(self.api, "spools", return_value=[active, {"id": 3}, {"id": 3}]):
            self.svc.cmd_spools()
        self.assertEqual(self.save()["result"]["spool"], 7)

    def test_only_the_shown_head_and_display_precision_with_no_extra_requests(self):
        reply = self.save(at=CATALOG, change=lambda: self.svc.bindings.update({0: 11}))
        self.assertEqual(reply["result"], {"spool": 7, "key": KEY, "value": 0.0375, "pa": {KEY: 0.0375}})
        self.assertEqual(self.client.method_calls, [
            call.query({"extruder1": ["pressure_advance", "nozzle_volume_type"], "configfile": ["settings"]})])
        self.assertEqual(self.calls, [("GET", CATALOG), ("GET", SPOOL), ("PATCH", SPOOL), ("GET", "/v1/spool")])
        extra = self.api.call.call_args_list[2].kwargs["body"]["extra"]
        self.assertEqual(extra, {"batch": '"A"', sm.PA_FIELD: json.dumps(json.dumps({KEY: 0.0375}))})

    def test_zero_and_legacy_head_only_still_save(self):
        for args in ({**SHOWN, "expected_pa": 0}, {"head": 1}, {"head": "1"}):
            with self.subTest(args=args):
                reply = self.save(args, reading=0, create=True)
                self.assertEqual(reply["result"]["pa"], {KEY: 0})
                self.assertEqual(self.calls, [("GET", CATALOG), ("GET", SPOOL), ("POST", CATALOG + "/" + sm.PA_FIELD),
                                              ("GET", SPOOL), ("PATCH", SPOOL), ("GET", "/v1/spool")])

    def test_rebound_in_queue_or_unbound_before_start_never_queries_the_printer(self):
        for change in (None, lambda: self.svc.bindings.pop(1)):
            self.refused(at="queue", change=change)
            self.client.query.assert_not_called()
            self.assertEqual(self.calls, [])

    def test_query_cannot_retarget_a_confirmed_or_legacy_save(self):
        for args in ({"head": 1}, SHOWN):
            with self.subTest(args=args):
                self.refused(args, at="query")
                self.client.query.assert_called_once()
                self.assertEqual(self.calls, [])

    def test_changed_or_invalid_reading_is_not_written(self):
        for pa in (0.0376, None, False, "0.0375", float("nan"), float("inf"), -0.00001, 2):
            with self.subTest(pa=pa):
                self.refused(reading=pa)
                self.assertEqual(self.calls, [])
        for diameter in (None, True, 0, "nan", float("inf")):
            with self.subTest(diameter=diameter):
                self.refused(diameter=diameter)
                self.assertEqual(self.calls, [])
        self.refused({"head": 1}, reading=-0.00001)

    def test_bad_or_partial_confirmation_never_falls_back_to_head_only(self):
        for args in ({"head": 1, "expected_pa": 0.0375}, {"head": 1, "expected_spool_id": 7},
                     {"head": 1, "expected_spool_id": None, "expected_pa": None},
                     *({**SHOWN, "head": h} for h in (True, 1.5, -1, 4)),
                     *({**SHOWN, "expected_spool_id": s} for s in (True, 7.0, "7", 0, -7, 9)),
                     *({**SHOWN, "expected_pa": p} for p in (False, "0.0375", float("nan"), float("inf"), -1, 2))):
            with self.subTest(args=args):
                self.refused(args)
                self.client.query.assert_not_called()
                self.assertEqual(self.calls, [])

    def test_binding_checked_after_catalog_and_spool_reads_before_either_write(self):
        for stage in (CATALOG, SPOOL):
            for create in (True, False):
                with self.subTest(stage=stage, create=create):
                    self.refused(at=stage, create=create)
                    self.assertIn(("GET", stage), self.calls)
        self.refused(at=SPOOL, change=lambda: self.svc.bindings.pop(1))
        self.refused(at=SPOOL, change=lambda: self.svc.bindings.update({1: 7.0}))
        self.refused({"head": 1}, at=SPOOL, create=True)

    def test_new_status_during_reads_only_invalidates_a_change_on_this_head(self):
        def refresh(pa):
            self.svc.last_view = {"extruders": [{"pa": 0.02}, {"pa": pa}]}

        self.svc.last_view = {"extruders": [{"pa": 0.01}, {"pa": 0.0375}]}
        self.assertIn("result", self.save(at=SPOOL, change=lambda: refresh(0.0375)))
        self.refused(at=SPOOL, change=lambda: refresh(0.04))
        self.assertIn(("GET", SPOOL), self.calls)

    def test_visible_nozzle_and_reported_nozzle_must_still_match(self):
        def refresh(kind):
            self.svc.last_view = {"extruders": [{}, {"pa": 0.0375}], "heads": [{}, {"nozzle": kind}]}

        refresh("standard")
        self.refused(SHOWN)
        self.assertEqual(self.calls, [])
        refresh("high_flow")
        shown = {**SHOWN, "expected_nozzle": "high_flow"}
        self.assertIn("result", self.save(shown))
        self.refused(shown, at=SPOOL, change=lambda: refresh("standard"))
        self.assertIn(("GET", SPOOL), self.calls)
        self.svc.last_view = None
        for kind in (None, False, 1, "", "standard"):
            with self.subTest(kind=kind):
                self.refused({**SHOWN, "expected_nozzle": kind})
                self.assertFalse(self.calls)
        self.refused({"head": 1, "expected_nozzle": "high_flow"})

    def test_same_spool_number_on_another_printer_does_not_authorize_the_write(self):
        def switch():
            self.svc.set_target(Target("other.invalid"))
            self.svc.bindings[1] = 7

        self.refused(at=SPOOL, change=switch)

    def test_binding_changed_during_field_creation_prevents_the_patch(self):
        self.assertIn("error", self.save(at="POST", create=True))
        self.assertEqual(self.calls, [("GET", CATALOG), ("GET", SPOOL), ("POST", CATALOG + "/" + sm.PA_FIELD)])


if __name__ == "__main__":
    unittest.main()
