"""Own Spoolman reads and cached links must agree on a single active spool per ID."""

import io
import json
import os
import sys
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "u1control"))

import spoolman as sm  # noqa: E402
import stockview  # noqa: E402
import u1  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402


def spool(sid, location, name, pa, fid=501):
    return {"id": sid, "location": location,
            "filament": {"id": fid, "vendor": "Lume", "name": name, "material": "PLA", "color_hex": "C43153"},
            "extra": {sm.PRESET_FIELD: name + " @ U1", sm.PA_FIELD: {"0.4_standard": pa}}}


A = spool(73, "QA U1 T3", "Rubi", 0.031)
B = spool(73, "Shelf", "Mar", 0.067, 502)
C = spool(74, "QA U1 T1", "Rubi", 0.062)
INVALID = (True, False, 0, -1, 1.0, "1", None, [], {})


class SpoolIdentity(unittest.TestCase):
    def setUp(self):
        # Only the read side, with no service workers or printer connection.
        svc = self.svc = Service.__new__(Service)
        svc.lock, svc._op, svc.client = threading.RLock(), threading.local(), object()
        svc.target = Target("u1.invalid", name="QA U1", spoolman_url="http://stock.invalid")
        svc.generation = svc.spoolman_gen = 1
        svc.spoolman = sm.Spoolman(svc.target.spoolman_url, opener=mock.Mock())
        svc.spool_cache_path = None
        svc.spools, svc.bindings = [], {}
        svc.spools_fresh = svc.links_cached = False
        svc.firmware = {"kind": "stock"}

    def read(self, *rows):
        self.svc.spoolman._open.return_value = io.BytesIO(json.dumps(rows).encode())
        return self.svc.cmd_spools()

    def load(self, rows, links):
        target = self.svc.target
        doc = {"version": stockview.SPOOL_CACHE_VERSION, "spools": {target.spoolman_url: rows},
               "bindings": {target.job_ident: links}}
        with mock.patch.object(stockview.peers, "read_json", return_value=(doc, "")):
            self.svc.load_spool_cache(target)
        return self.svc.cached_spools()

    def names(self):
        return self.svc.spool_names(self.svc.target.host)

    def test_follow_does_not_assign_a_similar_spare_while_the_winning_id_is_ambiguous(self):
        svc = self.svc
        svc.last_heads = [None] * u1.TOOLHEADS
        svc.spoolman_link, svc.written = "direct", {}
        svc.follow_retry_at = svc.follow_wait = 0
        svc._bind, svc._notice = mock.Mock(), mock.Mock()
        spare = dict(C, location="Rack")
        heads = [None, None, dict(loaded=True, official=False, type="PLA", colour="#C43153"), None]
        view = dict(heads=heads, rfid=[None] * u1.TOOLHEADS, state="standby", machine_state="IDLE", heads_read=True)
        svc.spoolman._open.return_value = io.BytesIO(json.dumps([spare, A, B]).encode())
        svc._spoolman_follow(view, svc.generation)
        svc._bind.assert_not_called()
        self.assertGreater(svc.follow_wait, 0)
        svc.follow_retry_at = 0
        svc.spoolman._open.return_value = io.BytesIO(json.dumps([spare]).encode())
        svc._spoolman_follow(view, svc.generation)
        svc._bind.assert_called_once_with(2, sm.spool_view(spare), state=heads[2], auto=True)

    def test_manual_link_never_rounds_a_fraction_or_converts_a_boolean_to_an_id(self):
        self.read(dict(A, id=1))
        self.svc.target.spoolman_write_printer = False
        self.svc._bind = mock.Mock()
        for sid in (True, 1.5, 1.0):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                self.svc.cmd_bind_spool(1, sid, reset_pa=True)
        self.svc._bind.assert_not_called()
        self.svc.cmd_bind_spool(1, "1", reset_pa=True)
        self.svc._bind.assert_called_once()

    def test_relabel_rejects_conflicts_before_writing_other_locations(self):
        client = mock.Mock()
        client.spools.return_value = [C, A, B]
        with self.assertRaises(sm.SpoolmanError):
            sm.relabel(client, "QA U1", "New U1")
        client.set_location.assert_not_called()
        client.spools.return_value = [C, A, dict(B, archived=True, location="QA U1 T2")]
        self.assertEqual(sm.relabel(client, "QA U1", "New U1"), 2)
        self.assertEqual(client.set_location.call_args_list, [mock.call(74, "New U1 T1"), mock.call(73, "New U1 T3")])

    def test_duplicate_hidden_in_both_orders_then_corrected_in_place(self):
        for first, last in ((A, B), (B, A)):
            with self.subTest(first=first["location"]):
                self.read(A, C)
                out = self.read(first, C, last)
                self.assertEqual(out["spools"], [sm.spool_view(C)])
                self.assertEqual(out["bindings"], {"0": 74})
                self.assertEqual([s["id"] for s in self.svc.own_stock(self.svc.target)["rows"]], [74])
                self.assertIsNone(self.svc.cached_spool(73))
                self.assertNotIn("2", self.names())
                self.assertEqual(self.read(A, {**B, "id": 75}, C)["bindings"], {"0": 74, "2": 73})
                self.assertEqual(self.svc.cached_spool(73)["orca_preset"], "Rubi @ U1")
                self.assertEqual(self.names()["2"]["pa"], {"0.4_standard": 0.031})

    def test_identical_triple_and_one_field_conflicts_are_ambiguous(self):
        for rows in ((A, A, A), (A, {**A, "extra": {**A["extra"], sm.PRESET_FIELD: "Mar @ U1"}}),
                     (A, {**A, "extra": {**A["extra"], sm.PA_FIELD: {"0.4_standard": 0.067}}})):
            with self.subTest(rows=rows):
                self.assertEqual(self.read(*rows)["spools"], [])
                self.assertEqual(self.svc.bindings, {})
                self.assertEqual(self.names(), {})

    def test_ambiguous_winner_cannot_promote_a_weaker_or_tied_location(self):
        for location in ("U1 T3", A["location"]):
            other = {**C, "location": location}
            for rows in ((other, A, B), (B, A, other)):
                with self.subTest(location=location, first=rows[0]["id"]):
                    out = self.read(*rows)
                    self.assertEqual(out["bindings"], {})
                    self.assertEqual(out["spools"], [sm.spool_view(other)])
        # A strictly stronger, independent location still wins.
        exact = {**C, "location": A["location"]}
        self.assertEqual(self.read({**A, "location": "U1 T3"}, B, exact)["bindings"], {"2": 74})

    def test_archived_neither_wins_nor_counts_as_a_duplicate(self):
        archived = {**B, "archived": True, "location": A["location"]}
        for rows in ((A, archived), (archived, A)):
            with self.subTest(rows=rows):
                self.assertEqual(self.read(*rows)["spools"], [sm.spool_view(A)])
                self.assertEqual(self.names()["2"]["name"], "Lume Rubi")
                self.assertEqual(self.svc.cached_spool(73)["orca_preset"], "Rubi @ U1")
        self.assertEqual(self.read(archived)["spools"], [])
        self.assertIsNone(self.svc.cached_spool(73))

    def test_two_ids_of_the_same_filament_keep_order_and_per_head_adjustments(self):
        for rows in ((A, C), (C, A)):
            out = self.read(*rows)
            self.assertEqual(out["spools"], [sm.spool_view(s) for s in rows])
            self.assertEqual(out["bindings"], {"0": 74, "2": 73})
            self.assertEqual(u1.stored_pa([{}] * 4, [0.4] * 4, self.names()), {0: 0.062, 2: 0.031})

    def test_saved_duplicates_and_links_are_hidden_until_a_good_read(self):
        rows = [sm.spool_view(s) for s in (A, C, B)]
        shown = self.load(rows, {"0": 74, "2": 73, "3": 99})
        self.assertEqual(shown, {"spools": [sm.spool_view(C)], "bindings": {"0": 74}, "stale": True})
        self.assertEqual(set(self.names()), {"0"})
        self.assertIsNone(self.svc.cached_spool(73))
        self.read(A, C)
        self.assertFalse(self.svc.cached_spools()["stale"])
        self.assertFalse(self.svc.links_cached)
        self.assertEqual(self.names()["2"]["name"], "Lume Rubi")

    def test_cache_drops_archived_and_rejects_coerced_links(self):
        valid = {**sm.spool_view(A), "id": 1}
        rows = [None, {}, {**sm.spool_view(B), "id": 1, "archived": True}, valid]
        rows.extend({**valid, "id": sid} for sid in INVALID)
        shown = self.load(rows, {"0": True, "1": 1.0, "2": 1, "3": "1"})
        self.assertEqual(shown, {"spools": [valid], "bindings": {"2": 1}, "stale": True})
        self.assertEqual(self.names()["2"]["name"], "Lume Rubi")

    def test_only_positive_integer_ids_can_match(self):
        valid = {**A, "id": 1}
        out = self.read(*({**B, "id": sid, "location": A["location"]} for sid in INVALID), valid)
        self.assertEqual(out["spools"], [sm.spool_view(valid)])
        self.assertIs(type(out["bindings"]["2"]), int)
        for sid in INVALID:
            with self.subTest(sid=sid):
                self.assertIsNone(self.svc.cached_spool(sid))
                self.svc.bindings = {2: sid}
                self.assertEqual(self.names(), {})

    def test_lookups_also_guard_an_unfiltered_list_in_memory(self):
        self.svc.bindings = {0: 74, 2: 73}
        for first, last in ((A, B), (B, A)):
            self.svc.spools = [sm.spool_view(s) for s in (first, C, last)]
            self.assertIsNone(self.svc.cached_spool(73))
            self.assertEqual(set(self.names()), {"0"})
            self.svc.spools[0]["archived"] = True
            self.assertEqual(self.svc.cached_spool(73), sm.spool_view(last))
            self.assertEqual(self.names()["2"]["pa"], last["extra"][sm.PA_FIELD])

    def test_firmware_links_must_not_alias_integer_ids(self):
        self.svc.firmware = {"kind": "extended"}
        self.svc.bindings = {0: True, 1: 1.0, 2: 1, 3: "1"}
        self.assertEqual(self.read({**A, "id": 1})["bindings"], {"2": 1})
        self.assertEqual(self.svc.bindings, {2: 1})

    def test_firmware_link_recovers_without_using_a_different_location(self):
        self.svc.firmware = {"kind": "extended"}
        self.svc.bindings = {2: 73}
        self.read(A, B, {**C, "location": A["location"]})
        self.assertEqual(self.names(), {})
        self.assertIsNone(self.svc.cached_spool(73))
        self.read({**A, "location": "Shelf"}, C)
        self.assertEqual(self.names()["2"]["name"], "Lume Rubi")

    def test_old_cache_failed_read_and_late_answer_do_not_replace_good_data(self):
        self.read(A)
        shown = self.svc.cached_spools()
        self.assertEqual(self.load([sm.spool_view(B)], {"0": 73}), shown)
        with mock.patch.object(self.svc.spoolman, "spools", side_effect=sm.SpoolmanError("offline")):
            with self.assertRaises(sm.SpoolmanError):
                self.svc.cmd_spools()
        self.assertEqual(self.svc.cached_spools(), shown)

        def late():
            self.svc.generation += 1
            return [C]

        with mock.patch.object(self.svc.spoolman, "spools", side_effect=late):
            with self.assertRaises(PrinterError):
                self.svc.cmd_spools()
        self.assertEqual(self.svc.cached_spools(), shown)


if __name__ == "__main__":
    unittest.main()
