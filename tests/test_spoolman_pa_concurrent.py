"""Concurrent spool edits while the PA field is registered, entirely in memory."""

import json
import os
import sys
import unittest
from copy import deepcopy
from unittest.mock import Mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "u1control"))

import spoolman as sm  # noqa: E402

FIELD = sm.PA_FIELD
CATALOG = "/v1/field/spool"
SPOOL = "/v1/spool/1"
KEY = "0.4_standard"
OTHER = "0.6_high_flow"
REFRESH = [("GET", CATALOG), ("GET", SPOOL), ("POST", CATALOG + "/" + FIELD), ("GET", SPOOL)]


def client(second):
    api = sm.Spoolman()
    api.call = Mock(side_effect=[[], {"id": 1, "extra": {}}, None, second, None])
    return api


class FieldCreation(unittest.TestCase):
    def test_replacing_patch_keeps_the_label_saved_during_registration(self):
        spool = {"id": 1, "extra": {"batch": '"A"', "removed": '"old"'}}
        latest = {"batch": '"B"', "kobra_label": '"TAG-002"'}

        def request(method, path, body=None):
            if (method, path) == ("GET", CATALOG):
                return [{"key": "kobra_label", "field_type": "text"}]
            if (method, path) == ("GET", SPOOL):
                return deepcopy(spool)
            if (method, path) == ("POST", CATALOG + "/" + FIELD):
                spool["extra"] = latest.copy()  # another client commits before POST returns
            elif (method, path) == ("PATCH", SPOOL):
                spool["extra"] = body["extra"].copy()  # replace, never merge
            else:
                self.fail((method, path))

        api = sm.Spoolman()
        api.call = request
        matrix = api.save_pa(1, KEY, 0.032)
        self.assertEqual(matrix, {KEY: 0.032})
        self.assertEqual(spool["extra"], {**latest, FIELD: json.dumps(json.dumps(matrix))})

    def test_merge_new_pa_for_another_nozzle_in_each_supported_format(self):
        old = {OTHER: 0.045}
        for raw in (old.copy(), json.dumps(old), json.dumps(json.dumps(old))):
            with self.subTest(raw=raw):
                spool = {"id": 1, "extra": {FIELD: raw}}
                api = client(spool)
                expected = {OTHER: 0.045, KEY: 0.032}
                self.assertEqual(api.save_pa("1", KEY, 0.032), expected)
                self.assertEqual([c.args for c in api.call.call_args_list], REFRESH + [("PATCH", SPOOL)])
                saved = api.call.call_args.kwargs["body"]["extra"][FIELD]
                self.assertEqual(json.loads(json.loads(saved)), expected)
                self.assertEqual(sm.pa_matrix(spool), old)

    def refused(self, second):
        api = client(second)
        with self.assertRaises(sm.SpoolmanError):
            api.save_pa(1, KEY, 0.032)
        self.assertEqual([c.args for c in api.call.call_args_list], REFRESH)

    def test_bad_refresh_stops_before_patch(self):
        for second in (sm.SpoolmanError("offline"), None, {}, {"id": 2, "extra": {}}, {"id": True, "extra": {}},
                       {"id": 1.0, "extra": {}}, {"id": "1", "extra": {}}, {"id": 1}, {"id": 1, "extra": []},
                       {"id": 1, "extra": None}):
            with self.subTest(second=second):
                self.refused(second)
        for raw in (None, "{", '{"x": 1, "x": 2}', {OTHER: 0.04, "x": False}):
            with self.subTest(raw=raw):
                self.refused({"id": 1, "extra": {FIELD: raw}})

    def test_new_value_for_this_nozzle_stops_before_patch(self):
        for raw in ({KEY: 0}, json.dumps(json.dumps({KEY: 0.05, OTHER: 0.04}))):
            with self.subTest(raw=raw):
                self.refused({"id": 1, "extra": {FIELD: raw}})

    def test_cancellation_during_refresh_prevents_patch(self):
        api = client({"id": 1, "extra": {}})

        def check():
            if [c.args for c in api.call.call_args_list] == REFRESH:
                raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            api.save_pa(1, KEY, 0.032, before_write=check)
        self.assertEqual([c.args for c in api.call.call_args_list], REFRESH)


if __name__ == "__main__":
    unittest.main()
