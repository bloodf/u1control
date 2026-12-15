"""Saving one nozzle must not erase other Spoolman data. All responses stay in memory."""

import json
import os
import sys
import unittest
from unittest.mock import Mock, call

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "u1control"))

import spoolman as sm  # noqa: E402

FIELD = sm.PA_FIELD
FIELDS = [{"key": FIELD, "field_type": "text"}]
SPOOL = "/v1/spool/1"
KEY = "0.4_standard"
OTHER = "0.6_high_flow"


def client(fields, spool):
    reads = {"/v1/field/spool": fields, SPOOL: spool}
    api = sm.Spoolman()
    api.call = Mock(side_effect=lambda method, path, **kw: reads[path] if method == "GET" else None)
    return api


class SavePressureAdvance(unittest.TestCase):
    def refused(self, fields, spool):
        api = client(fields, spool)
        with self.assertRaises(sm.SpoolmanError):
            api.save_pa(1, KEY, 0.032)
        self.assertTrue(all(c.args[0] == "GET" for c in api.call.call_args_list))

    def test_edit_keeps_other_nozzles_and_replaces_extra_in_full(self):
        old = {KEY: 0.01, OTHER: 0.045, "0.8_standard": 0}
        extras = {sm.PRESET_FIELD: '"My PLA"', "batch": '["A", "B"]'}
        for raw in (old.copy(), json.dumps(old), json.dumps(json.dumps(old))):
            with self.subTest(raw=raw):
                spool = {"id": 1, "extra": {**extras, FIELD: raw}}
                api = client(FIELDS, spool)
                expected = {**old, KEY: 0.032457}
                self.assertEqual(api.save_pa(1, KEY, 0.0324567), expected)
                self.assertEqual([c.args[0] for c in api.call.call_args_list], ["GET", "GET", "PATCH"])
                patch = api.call.call_args
                self.assertEqual(patch.args, ("PATCH", SPOOL))
                self.assertEqual(set(patch.kwargs["body"]), {"extra"})
                extra = patch.kwargs["body"]["extra"].copy()
                self.assertEqual(json.loads(json.loads(extra.pop(FIELD))), expected)
                self.assertEqual(extra, extras)
                self.assertEqual(sm.pa_matrix(spool), old)   # the read response was not edited in place

    def test_create_only_after_both_reads_and_only_if_absent(self):
        api = client([], {"id": 1, "extra": {"batch": '"A"'}})
        self.assertEqual(api.save_pa(1, KEY, 0.032), {KEY: 0.032})
        self.assertEqual(api.call.call_args_list, [
            call("GET", "/v1/field/spool"), call("GET", SPOOL),
            call("POST", "/v1/field/spool/" + FIELD, body={"name": "Pressure Advance Matrix", "field_type": "text"}),
            call("GET", SPOOL),
            call("PATCH", SPOOL, body={"extra": {"batch": '"A"', FIELD: json.dumps(json.dumps({KEY: 0.032}))}})])

    def test_bad_catalog_or_conflicting_registration_never_creates_or_patches(self):
        for fields in (None, {}, [None], [{}], [{"key": ""}], [{"key": FIELD, "field_type": "integer"}], FIELDS * 2):
            with self.subTest(fields=fields):
                self.refused(fields, {"id": 1, "extra": {}})
        self.refused([], {"id": 1, "extra": {FIELD: {OTHER: 0.04}}})

    def test_require_the_requested_spool_and_its_complete_extra_before_any_write(self):
        for spool in (None, [], {}, {"extra": {}}, {"id": True, "extra": {}}, {"id": 2, "extra": {}},
                      {"id": 1.0, "extra": {}}, {"id": "1", "extra": {}},
                      {"id": 1}, {"id": 1, "extra": None}, {"id": 1, "extra": []}):
            with self.subTest(spool=spool):
                self.refused([], spool)

    def test_an_archived_spool_is_never_updated_even_with_the_requested_id(self):
        for fields in ([], FIELDS):
            self.refused(fields, {"id": 1, "archived": True, "extra": {}})

    def test_unreadable_is_not_an_empty_matrix(self):
        for raw in (None, "", "{", "null", [], "false", json.dumps(json.dumps("{}")),
                    '{"x": NaN}', {OTHER: True}, {OTHER: [0.04]}, {OTHER: "0.04"}):
            with self.subTest(raw=raw):
                self.refused(FIELDS, {"id": 1, "extra": {FIELD: raw}})

    def test_a_partial_view_is_never_the_basis_for_an_edit(self):
        spool = {"id": 1, "extra": {FIELD: json.dumps(json.dumps({OTHER: 0.04, "future": "?"}))}}
        self.assertEqual(sm.spool_view(spool)["pa"], {OTHER: 0.04})
        self.refused(FIELDS, spool)
        spool["extra"][FIELD] = '{"0.6_high_flow": 0.04, "x": 1, "x": 2}'
        self.assertEqual(sm.pa_matrix(spool)[OTHER], 0.04)
        self.refused(FIELDS, spool)
        self.assertEqual(sm.pa_matrix({"extra": "broken"}), {})

    def test_invalid_new_value_or_id_cannot_create_a_field(self):
        for sid, value in ((1, True), (1, float("inf")), (True, 0.03), (1.5, 0.03)):
            with self.subTest(sid=sid, value=value):
                api = client([], {"id": 1, "extra": {}})
                with self.assertRaises(sm.SpoolmanError):
                    api.save_pa(sid, KEY, value)
                api.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
