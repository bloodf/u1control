"""Documented remote preflight only: fakes, never a physical printer."""
import copy
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]
import multiace_preflight as preflight
from moonraker import Moonraker, PrinterError, UploadCancelled

TOKEN = "a" * 32
JOB = "b" * 32
OUTPUT = b"; multiACE processed: format=15\r\nACE_LOAD_HEAD HEAD=0 ACE=1 SLOT=2\r\nT0\r\n"
REPORT = {"token": TOKEN, "head_mode": True, "topology": "head",
          "slicer_colors": [{"t": 0, "material": "PLA", "hex": "#ff0000"},
                            {"t": 1, "material": "PLA", "hex": "#00ff00"}],
          "targets": [{"id": "slot-1-2", "kind": "ace", "head": 0, "ace": 1, "slot": 2,
                       "material": "PLA", "color": "#ff0000"},
                      {"id": "slot-1-3", "kind": "ace", "head": 0, "ace": 1, "slot": 3,
                       "material": "PLA", "color": "#00ff00"}],
          "plans": {"loadout": {"feasible": True, "mapping": [
              {"t": 0, "target_id": "slot-1-2"}, {"t": 1, "target_id": "slot-1-3"}]}},
          "copies": {}, "nozzles": {"0": 0.4, "1": 0.4}}
SCHEMA = {"paths": {"/api/preflight/print": {"post": {"requestBody": {"content": {
    "application/json": {"schema": {"$ref": "#/components/schemas/Preflight"}}}}}},
    "/api/preflight/result": {"get": {}}, "/api/preflight/print/status": {"get": {}}}, "components": {"schemas": {"Preflight": {
    "type": "object", "properties": {"deliver": {"type": "string", "default": "print"},
        "mode": {"type": "string"}, "head_plan": {"type": "string", "default": "loadout"},
        "head_assignment": {"anyOf": [{"type": "object", "additionalProperties": {"type": "string"}},
                                       {"type": "null"}], "default": None}}}}}}


DATA_ROUTES = {
    "/multiace/api/version", "/multiace/openapi.json", "/multiace/api/preflight/livedata",
    "/multiace/api/preflight", "/multiace/api/preflight/print",
    "/multiace/api/preflight/print/status", "/multiace/api/preflight/result",
}


class FakeClient:
    candidates = ["https://printer.example/prefix"]
    base = "https://printer.example/prefix:7125"
    timeout = 1

    def __init__(self):
        self.calls = []
        self.version = {"web": "1.99"}
        self.schema = copy.deepcopy(SCHEMA)
        self.live = {"live_slots": [{"ace": 1, "slot": 2, "material": "PLA", "color": "#ff0000"},
                                    {"ace": 1, "slot": 3, "material": "PLA", "color": "#00ff00"}],
                     "head_ctx": {"mode": "head", "head_ace": {"0": 1}, "ace_heads": [0], "feeders": [],
                                  "connected_aces": [1], "head_nozzles": {"0": 0.4}}, "cost_params": {}}
        self.report = copy.deepcopy(REPORT)
        self.job = {"job_id": JOB, "deliver": "return", "mode": "head"}
        self.status = {**self.job, "done": True, "error": None, "result": True, "size": len(OUTPUT)}
        self.output = OUTPUT
        self.fail = None

    def raw(self, method, path, body=None, headers=None, timeout=None, base=None, limit=None, key=True):
        if body is not None and not isinstance(body, (bytes, bytearray)):
            body = b"".join(body)
        self.calls.append((method, path, body, headers, base, key))
        if self.fail:
            raise self.fail
        route = path.split("?", 1)[0]
        if route not in DATA_ROUTES:
            raise AssertionError("unexpected preflight route: " + route)
        data = {"/multiace/api/version": self.version, "/multiace/openapi.json": self.schema,
                "/multiace/api/preflight/livedata": self.live,
                "/multiace/api/preflight": self.report, "/multiace/api/preflight/print": self.job,
                "/multiace/api/preflight/print/status": self.status,
                "/multiace/api/preflight/result": self.output}.get(route)
        if data is None:   # like Moonraker.raw on an HTTP 404
            raise PrinterError("HTTP 404")
        return (data if isinstance(data, bytes) else json.dumps(data).encode()), {}


class PreflightBase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = os.path.join(self.folder.name, "source.gcode")
        self.original = b"; printer_model = Snapmaker U1\n; filament_type = PLA;PLA\n; filament_colour = #ff0000;#00ff00\n; nozzle_diameter = 0.4,0.4\nT0\nT1\n"
        with open(self.path, "wb") as f:
            f.write(self.original)
        self.client = FakeClient()

    def content(self):
        with open(self.path, "rb") as f:
            return f.read()

    def rewrite(self, **kw):
        return preflight.rewrite(self.client, self.path, **kw)

    def assert_untouched(self):
        self.assertEqual(self.content(), self.original)
        self.assertFalse(any(x[1] in ("/printer/gcode/script", "/printer/print/start", "/server/files/upload")
                             for x in self.client.calls))



class PreflightTests(PreflightBase):
    def test_return_only_upstream_output_preserved_byte_for_byte(self):
        self.rewrite()
        self.assertEqual(self.content(), OUTPUT)
        posts = [x for x in self.client.calls if x[0] == "POST"]
        self.assertEqual(len(posts), 2)
        request = json.loads(posts[-1][2])
        self.assertEqual(request["deliver"], "return")
        self.assertEqual(request["token"], TOKEN)
        self.assertEqual(request["mode"], "head")
        self.assertEqual(request["head_plan"], "loadout")
        self.assertEqual(request["head_assignment"], {"0": "slot-1-2", "1": "slot-1-3"})
        for key in ("bed_mesh", "camera", "flow_cal", "queue"):
            self.assertIs(request[key], False)
        self.assertFalse(request.get("eject"))
        self.assertTrue(all(x[4] == self.client.candidates[0] and x[5] is False for x in self.client.calls))
        self.assertEqual(sum(x[1].startswith("/multiace/api/preflight/result?") for x in self.client.calls), 1)

    def test_preparation_uses_only_the_data_api(self):
        self.rewrite()
        self.assertEqual({c[1].split("?", 1)[0] for c in self.client.calls}, DATA_ROUTES)
        self.assertEqual(self.content(), OUTPUT)

    def test_unsupported_api_stops_before_upload_or_picker_for_every_selection(self):
        for select in preflight.SELECT_MODES:
            for version, schema in (({"web": "1.93"}, SCHEMA), ({"web": "1.99"}, {})):
                with self.subTest(select=select, version=version, schema=schema):
                    self.client = FakeClient()
                    self.client.version, self.client.schema = version, schema
                    with mock.patch.object(preflight, "_pick_assignment") as picker:
                        with self.assertRaisesRegex(PrinterError, "return-only"):
                            self.rewrite(options={"multiace_select": select})
                        picker.assert_not_called()
                    self.assertFalse(any(c[0] == "POST" for c in self.client.calls))
                    self.assert_untouched()

    def test_ace_mode_the_u1_reports_must_match_multiaces(self):
        with self.assertRaises(PrinterError):
            self.rewrite(mode="multi")
        self.assert_untouched()

    def test_bad_or_old_version_never_reaches_side_effect_endpoint(self):
        for version in (None, {}, {"web": "1.93"}, {"web": "bad"}, {"web": "1.94-dev"}, {"web": True}):
            with self.subTest(version=version):
                self.client = FakeClient()
                self.client.version = version
                with self.assertRaises(PrinterError):
                    self.rewrite()
                self.assertFalse(any(c[0] == "POST" for c in self.client.calls))
                self.assert_untouched()

    def test_schema_must_prove_deliver_support_and_result_route(self):
        for schema in ({}, {"paths": {}}, {**SCHEMA, "components": {}},
                       {**SCHEMA, "paths": {"/api/preflight/print": SCHEMA["paths"]["/api/preflight/print"]}}):
            with self.subTest(schema=schema):
                self.client = FakeClient()
                self.client.schema = schema
                with self.assertRaises(PrinterError):
                    self.rewrite()
                self.assertFalse(any(c[0] == "POST" for c in self.client.calls))
                self.assert_untouched()

    def test_report_is_strictly_head_mode_and_feasible(self):
        for key, value in (("head_mode", False), ("topology", "multi"), ("token", "../../bad")):
            with self.subTest(key=key):
                self.client = FakeClient()
                self.client.report[key] = value
                with self.assertRaises(PrinterError):
                    self.rewrite()
                self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
                self.assert_untouched()
        self.client = FakeClient()
        self.client.report["plans"]["loadout"]["feasible"] = False
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assert_untouched()

    def test_unassigned_duplicate_and_unknown_targets_refused(self):
        for mapping in ([{"t": 0, "target_id": "slot-1-2"}],
                        [{"t": 0, "target_id": "slot-1-2"}, {"t": 0, "target_id": "slot-1-3"}],
                        [{"t": 0, "target_id": "slot-1-2"}, {"t": 1, "target_id": "unknown"}],
                        [{"t": 0, "target_id": "slot-1-2"}, {"t": 1, "target_id": "slot-1-2"}]):
            with self.subTest(mapping=mapping):
                self.client = FakeClient()
                self.client.report["plans"]["loadout"]["mapping"] = mapping
                with self.assertRaises(PrinterError):
                    self.rewrite()
                self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
                self.assert_untouched()

    def test_return_mode_and_exact_job_must_be_echoed(self):
        for phase, key, value in (("job", "deliver", "print"), ("job", "job_id", "invalid"),
                                  ("status", "job_id", "c" * 32), ("status", "deliver", "print"),
                                  ("status", "mode", "slicer"), ("status", "result", False),
                                  ("status", "error", "loadout changed"), ("status", "size", 0)):
            with self.subTest(phase=phase, key=key):
                self.client = FakeClient()
                getattr(self.client, phase)[key] = value
                with self.assertRaises(PrinterError):
                    self.rewrite()
                self.assert_untouched()

    def test_incomplete_result_does_not_replace_original_and_is_not_retried(self):
        self.client.output = OUTPUT[:-1]
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assertEqual(sum(c[1].startswith("/multiace/api/preflight/result?") for c in self.client.calls), 1)
        self.assert_untouched()

    def test_cancel_before_work_touches_no_endpoint(self):
        with self.assertRaises(UploadCancelled):
            self.rewrite(cancelled=lambda: True)
        self.assertEqual(self.client.calls, [])
        self.assert_untouched()

    def test_cancel_after_report_prevents_rewrite_submission(self):
        with self.assertRaises(UploadCancelled):
            self.rewrite(cancelled=lambda: any(c[1] == "/multiace/api/preflight" for c in self.client.calls))
        self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
        self.assert_untouched()

    def test_loadout_changed_after_preview_refuses_submission(self):
        original = self.client.raw
        def changed(method, path, *a, **kw):
            result = original(method, path, *a, **kw)
            if path == "/multiace/api/preflight":
                self.client.live["live_slots"][0]["color"] = "#0000ff"
            return result
        self.client.raw = changed
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
        self.assert_untouched()

    def test_receipt_refuses_changed_loadout_or_different_printer(self):
        receipt = self.rewrite()
        preflight.revalidate(self.client, receipt)
        self.client.live["head_ctx"]["head_nozzles"]["0"] = 0.6
        with self.assertRaises(PrinterError):
            preflight.revalidate(self.client, receipt)
        other = FakeClient()
        other.candidates = ["https://different.example"]
        with self.assertRaises(PrinterError):
            preflight.revalidate(other, receipt)

    def test_network_error_does_not_retry_post_or_start_print(self):
        self.client.fail = PrinterError("offline")
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assertEqual(len(self.client.calls), 1)
        self.assert_untouched()




    def test_v194_stable_commit_and_newer_prerelease_are_supported_only_with_schema(self):
        for version in ("1.94+c7a7a4c8", "1.99-pre+1541df8a"):
            with self.subTest(version=version):
                with open(self.path, "wb") as f:
                    f.write(self.original)
                self.client.version = {"web": version}
                self.rewrite()
                self.assertEqual(self.content(), OUTPUT)

    def test_nozzle_mismatch_or_missing_nozzle_refused(self):
        for nozzle in (None, 0.6, True, "0.4"):
            with self.subTest(nozzle=nozzle):
                self.client = FakeClient()
                self.client.report["nozzles"]["0"] = nozzle
                with self.assertRaises(PrinterError):
                    self.rewrite()
                self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
                self.assert_untouched()

    def test_fallback_wrong_colour_and_malformed_live_data_are_refused(self):
        for change in (lambda c: c.report["plans"]["loadout"]["mapping"][0].update(tier="fallback"),
                       lambda c: c.report["slicer_colors"][0].update(hex="#ff00ff"),
                       lambda c: c.live["live_slots"][0].update(material=123),
                       lambda c: c.live["head_ctx"].update(connected_aces=[True]),
                       lambda c: c.live["head_ctx"].update(max_copies=2)):
            self.client = FakeClient()
            change(self.client)
            with self.assertRaises(PrinterError):
                self.rewrite()
            self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
            self.assert_untouched()

    def test_original_requirements_cannot_be_replaced_by_server_report(self):
        self.client.report["slicer_colors"][0]["material"] = "PETG"
        self.client.report["targets"][0]["material"] = "PETG"
        self.client.live["live_slots"][0]["material"] = "PETG"
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assert_untouched()

    def test_atomic_replace_failure_preserves_private_original(self):
        with mock.patch.object(preflight.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises((OSError, PrinterError)):   # the remote path says it as a PrinterError
                self.rewrite()
        self.assert_untouched()
        self.assertEqual(os.listdir(self.folder.name), ["source.gcode"])


    def test_known_same_diameter_nozzle_types_must_match(self):
        data = __import__("pathlib").Path(self.path).read_bytes()
        line = b"; nozzle_volume_type = standard;standard\n"
        data = data.replace(b"; CONFIG_BLOCK_END", line + b"; CONFIG_BLOCK_END") if b"; CONFIG_BLOCK_END" in data else data + line
        with open(self.path, "wb") as f:
            f.write(data)
        self.original = __import__("pathlib").Path(self.path).read_bytes()
        self.client.live["head_ctx"]["head_nozzle_types"] = {"0": "high_flow"}
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
        self.assert_untouched()

    def test_unknown_legacy_nozzle_type_is_not_treated_as_standard(self):
        data = __import__("pathlib").Path(self.path).read_bytes()
        line = b"; nozzle_volume_type = high_flow;high_flow\n"
        data = data.replace(b"; CONFIG_BLOCK_END", line + b"; CONFIG_BLOCK_END") if b"; CONFIG_BLOCK_END" in data else data + line
        with open(self.path, "wb") as f:
            f.write(data)
        self.client.live["head_ctx"].pop("head_nozzle_types", None)
        self.rewrite()
        self.assertEqual(self.content(), OUTPUT)


    def test_declared_assignment_plan_and_mode_capabilities_are_required(self):
        for key in ("head_assignment", "head_plan", "mode"):
            self.client = FakeClient()
            del self.client.schema["components"]["schemas"]["Preflight"]["properties"][key]
            with self.assertRaises(PrinterError):
                self.rewrite()
            self.assertFalse(any(c[0] == "POST" for c in self.client.calls))
            self.assert_untouched()

    def test_assignment_declaration_must_be_string_map_not_ignored_or_ambiguous(self):
        for schema in ({"type": "string"}, {"type": "object"},
                       {"anyOf": [{"type": "null"}, {"type": "object"}]},
                       {"type": "object", "additionalProperties": {"type": "integer"}}):
            self.client = FakeClient()
            self.client.schema["components"]["schemas"]["Preflight"]["properties"]["head_assignment"] = schema
            with self.assertRaises(PrinterError):
                self.rewrite()
            self.assertFalse(any(c[0] == "POST" for c in self.client.calls))
            self.assert_untouched()


def off_main(fn):
    """Run fn on a worker thread (the picker refuses OrcaSlicer's UI thread, the main one); its result or error."""
    box = {}

    def run():
        try:
            box["result"] = fn()
        except BaseException as e:
            box["error"] = e
    worker = threading.Thread(target=run)
    worker.start()
    worker.join(30)
    if "error" in box:
        raise box["error"]
    return box.get("result")


class PickerTests(PreflightBase):
    """multiace_select with OrcaSlicer's window (tests/fakes.py FakeWindow): auto never opens it, on_mismatch only when
    the automatic match fails, manual always."""

    def setUp(self):
        super().setUp()
        import fakes
        self.orca = fakes.install_orca()
        self.reply = None
        create = self.orca.host.ui.create_window

        def create_window(html, **kw):
            window = create(html, **kw)
            if self.reply is not None:
                kw["on_message"](self.reply)
            return window
        self.orca.host.ui.create_window = create_window

    def pick(self, select, **kw):
        return off_main(lambda: self.rewrite(options={"multiace_select": select}, **kw))

    def request(self):
        return json.loads([c for c in self.client.calls if c[1] == "/multiace/api/preflight/print"][-1][2])

    def mismatch(self):
        self.client.report["plans"]["loadout"]["mapping"][0]["tier"] = "fallback"

    def test_auto_never_opens_the_picker(self):
        self.pick("auto")
        self.assertEqual(self.orca.guides, [])
        self.mismatch()
        with self.assertRaises(PrinterError):
            self.pick("auto")
        self.assertEqual(self.orca.guides, [])

    def test_on_mismatch_opens_the_picker_only_when_the_match_fails(self):
        self.pick("on_mismatch")
        self.assertEqual(self.orca.guides, [])
        self.mismatch()
        self.reply = {"action": "ok", "assignment": {"0": "slot-1-2", "1": "slot-1-3"}, "plan": "loadout"}
        with open(self.path, "wb") as f:
            f.write(self.original)
        self.pick("on_mismatch")
        self.assertEqual(len(self.orca.guides), 1)
        self.assertIn("fallback", self.orca.guides[0].html)   # the reason is shown
        self.assertFalse(self.orca.guides[0].open)
        self.assertEqual(self.request()["head_assignment"], {"0": "slot-1-2", "1": "slot-1-3"})

    def test_manual_always_opens_the_picker_and_sends_its_choice(self):
        self.reply = {"action": "ok", "assignment": {"0": "slot-1-3", "1": "slot-1-2"}, "plan": "not-a-plan"}
        self.pick("manual")
        self.assertEqual(len(self.orca.guides), 1)
        self.assertEqual(self.request()["head_assignment"], {"0": "slot-1-3", "1": "slot-1-2"})
        self.assertEqual(self.request()["head_plan"], "loadout")   # only a plan it offered
        self.assertEqual(self.content(), OUTPUT)

    def test_manual_cancel_or_bad_answer_starts_nothing(self):
        for reply, error in (({"action": "cancel"}, UploadCancelled),
                             ({"action": "ok", "assignment": {"0": "slot-1-2"}}, PrinterError),
                             ({"action": "ok", "assignment": ["slot-1-2"]}, PrinterError)):
            with self.subTest(reply=reply):
                self.client = FakeClient()
                self.reply = reply
                with self.assertRaises(error):
                    self.pick("manual")
                self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
                self.assert_untouched()

    def test_picker_page_is_translated_and_text_cannot_end_its_script(self):
        import i18n
        self.addCleanup(i18n.use, "en")
        i18n.use("de")
        self.client.report["filename"] = "</script><script>alert(1)</script>"
        self.reply = {"action": "cancel"}
        with self.assertRaises(UploadCancelled):
            self.pick("manual")
        html = self.orca.guides[0].html
        self.assertNotIn("<script>alert", html)
        self.assertIn(i18n.tr("Cancel"), html)
        self.assertNotEqual(i18n.tr("Cancel"), "Cancel")

    def test_picker_that_never_shows_gives_up(self):
        create = self.orca.host.ui.create_window
        self.orca.host.ui.create_window = lambda html, **kw: create(html, **{**kw, "on_message": lambda m: None})
        with mock.patch.object(preflight, "PICKER_SHOW_WAIT", 0.3):
            with self.assertRaisesRegex(PrinterError, "didn't open"):
                self.pick("manual")
        self.assertFalse(self.orca.guides[0].open)
        self.assert_untouched()

    def test_picker_closes_when_the_job_is_cancelled(self):
        with self.assertRaises(UploadCancelled):
            self.pick("manual", cancelled=lambda: bool(self.orca.guides))
        self.assertFalse(self.orca.guides[0].open)
        self.assert_untouched()

    def test_picker_never_waits_on_orcaslicers_ui_thread(self):
        self.reply = {"action": "cancel"}
        with self.assertRaisesRegex(PrinterError, "didn't open"):
            self.rewrite(options={"multiace_select": "manual"})   # the main thread here
        self.assertEqual(self.orca.guides, [])

    def test_window_error_is_a_printer_error(self):
        def broken(*a, **kw):
            raise RuntimeError("no UI")
        self.orca.host.ui.create_window = broken
        with self.assertRaises(PrinterError):
            self.pick("manual")
        self.assert_untouched()

    def test_time_in_the_picker_does_not_count_against_the_printer(self):
        self.reply = {"action": "ok", "assignment": {"0": "slot-1-2", "1": "slot-1-3"}, "plan": "loadout"}
        clock = [1000.0]
        real_open = preflight._pick_assignment

        def slow_pick(*a, **kw):
            result = real_open(*a, **kw)
            clock[0] += preflight.DEADLINE + 60   # the user took longer than the whole printer deadline
            return result
        with mock.patch.object(preflight.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(preflight, "_pick_assignment", slow_pick):
            self.pick("manual")
        self.assertEqual(self.content(), OUTPUT)


class MultiModeTests(PreflightBase):
    def setUp(self):
        super().setUp()
        self.setUp_multi()

    def setUp_multi(self):
        self.client.live = {"live_slots": [{"ace": 0, "slot": 0, "material": "PLA", "color": "#ff0000"},
                                           {"ace": 0, "slot": 1, "material": "PLA", "color": "#00ff00"}],
                            "head_ctx": {"mode": "multi", "connected_aces": [0], "head_nozzles": {"0": 0.4, "1": 0.4}},
                       "cost_params": {}}
        self.client.report = {"token": TOKEN, "slicer_colors": copy.deepcopy(REPORT["slicer_colors"]),
                              "nozzles": {"0": 0.4, "1": 0.4}}
        self.client.job = {"job_id": JOB, "deliver": "return", "mode": "multi"}
        self.client.status = {**self.client.job, "done": True, "error": None, "result": True, "size": len(OUTPUT)}
        self.props()["remap"] = {"anyOf": [{"type": "object", "additionalProperties": {"type": "integer"}},
                                           {"type": "null"}], "default": None}

    def props(self):
        return self.client.schema["components"]["schemas"]["Preflight"]["properties"]

    def test_multi_selection_modes_use_the_same_return_only_data_api(self):
        for select in preflight.SELECT_MODES:
            with self.subTest(select=select):
                with open(self.path, "wb") as f:
                    f.write(self.original)
                self.client.calls.clear()
                # Explicit manual mode and an automatic mismatch both use the same guarded picker answer.
                mismatch = select == "on_mismatch"
                with mock.patch.object(preflight, "_plan_multi", side_effect=preflight._MismatchError("mismatch")) if mismatch else mock.patch.object(preflight, "_plan_multi", wraps=preflight._plan_multi):
                    with mock.patch.object(preflight, "_pick_assignment", return_value=({"0": 0, "1": 1}, "loadout")) as picker:
                        self.rewrite(mode="multi", options={"multiace_select": select})
                        self.assertEqual(picker.call_count, int(select != "auto"))
                request = json.loads([c for c in self.client.calls if c[1] == "/multiace/api/preflight/print"][-1][2])
                self.assertEqual(request["remap"], {"0": 0, "1": 1})
                self.assertEqual(request["deliver"], "return")
                self.assertFalse(any(request[k] for k in ("bed_mesh", "camera", "flow_cal", "queue")))
                self.assertEqual({c[1].split("?", 1)[0] for c in self.client.calls}, DATA_ROUTES)
                self.assertEqual(self.content(), OUTPUT)

    def test_multi_report_token_must_be_hex_before_any_picker(self):
        for select in preflight.SELECT_MODES:
            with self.subTest(select=select):
                self.client = FakeClient()
                self.setUp_multi()
                self.client.report["token"] = "../../bad"
                with mock.patch.object(preflight, "_pick_assignment") as picker:
                    with self.assertRaises(PrinterError):
                        self.rewrite(mode="multi", options={"multiace_select": select})
                picker.assert_not_called()
                self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
                self.assert_untouched()

    def test_multi_no_connected_unit_is_not_every_unit(self):
        # multiACE sends connected_aces None when Klipper gave no unit list, [] when no unit is connected.
        self.client.live["head_ctx"]["connected_aces"] = []
        with self.assertRaises(PrinterError):
            self.rewrite(mode="multi")
        self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
        self.assert_untouched()
        self.client = FakeClient()
        self.setUp_multi()
        self.client.live["head_ctx"]["connected_aces"] = None
        self.rewrite(mode="multi")
        self.assertEqual(self.content(), OUTPUT)

    def test_multi_picker_shows_each_slots_head_and_nozzle(self):
        live = {"mode": "multi", "live_slots": self.client.live["live_slots"],
                "head_ctx": {"head_nozzles": {"0": 0.4, "1": 0.6}}}
        targets = preflight._picker_data(self.client.report, live)[2]
        self.assertEqual([(t["slot"], t["head"], t["nozzle"]) for t in targets], [(0, 0, 0.4), (1, 1, 0.6)])

    def test_nan_nozzle_never_fits(self):
        live = {"mode": "multi", "live_slots": self.client.live["live_slots"],
                "head_ctx": {"head_nozzles": {"0": float("nan"), "1": 0.4}}}
        self.assertTrue(preflight._nozzle_problem(0, 0, {"nozzles": {"0": 0.4}}, live, ()))
        self.assertTrue(preflight._nozzle_problem(0, 1, {"nozzles": {"0": float("nan")}}, live, ()))
        self.assertEqual(preflight._nozzle_problem(0, 1, {"nozzles": {"0": 0.4}}, live, ()), "")

    def test_zero_or_negative_nozzle_never_fits(self):
        for bad in (0, 0.0, -0.4):
            live = {"mode": "multi", "live_slots": self.client.live["live_slots"],
                    "head_ctx": {"head_nozzles": {"0": bad}}}
            self.assertTrue(preflight._nozzle_problem(0, 0, {"nozzles": {"0": bad}}, live, ()), bad)

    def test_multi_api_must_declare_remap(self):
        del self.props()["remap"]
        with self.assertRaisesRegex(PrinterError, "1.94 or newer"):
            self.rewrite(mode="multi")
        self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
        self.assert_untouched()

    def test_multi_mode_refuses_a_filament_without_material(self):
        self.client.report["slicer_colors"][0]["material"] = ""
        with self.assertRaises(PrinterError):
            self.rewrite(mode="multi", options={"multiace_tolerance": "material"})
        self.assert_untouched()

    def test_picked_multi_slot_must_exist_live(self):
        live = {"mode": "multi", "live_slots": self.client.live["live_slots"], "head_ctx": {"head_nozzles": {"0": 0.4, "1": 0.4}}}
        preflight._check_picked({"0": 0, "1": 1}, self.client.report, live, ())
        for bad in ({"0": 0, "1": 5}, {"0": 0}, {"0": "0", "1": 1}):
            with self.assertRaises(PrinterError):
                preflight._check_picked(bad, self.client.report, live, ())

    def test_multi_mode_sends_slot_remap(self):
        self.rewrite(mode="multi")
        request = json.loads([c for c in self.client.calls if c[1] == "/multiace/api/preflight/print"][-1][2])
        self.assertEqual((request["mode"], request["remap"]), ("multi", {"0": 0, "1": 1}))
        self.assertNotIn("head_assignment", request)
        self.assertEqual(self.content(), OUTPUT)

    def test_multi_mode_wrong_colour_refused_unless_tolerated(self):
        self.client.live["live_slots"][1]["color"] = "#00f000"
        with self.assertRaises(PrinterError):
            self.rewrite(mode="multi")
        self.assert_untouched()
        self.rewrite(mode="multi", options={"multiace_tolerance": "near"})
        self.assertEqual(self.content(), OUTPUT)

    def test_u1_in_head_mode_never_runs_a_multi_plan(self):
        with self.assertRaises(PrinterError):
            self.rewrite(mode="head")
        self.assert_untouched()


class ReviewTests(PreflightBase):
    """Reviewer follow-up on #225: live data, picked answers and broken reports."""

    def setUp(self):
        super().setUp()
        import fakes
        self.orca = fakes.install_orca()
        self.reply = None
        create = self.orca.host.ui.create_window

        def create_window(html, **kw):
            window = create(html, **kw)
            if self.reply is not None:
                kw["on_message"](self.reply)
            return window
        self.orca.host.ui.create_window = create_window

    def pick(self, select="manual", **kw):
        return off_main(lambda: self.rewrite(options={"multiace_select": select, **kw.pop("options", {})}, **kw))

    def posted(self):
        return any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls)

    def test_live_slot_colour_must_match_not_only_the_reports(self):
        self.client.live["live_slots"][0]["color"] = "#0000ff"   # the report still says #ff0000
        with self.assertRaisesRegex(PrinterError, "incomplete or unsafe"):
            self.rewrite()
        self.assertFalse(self.posted())
        self.assert_untouched()

    def test_live_slot_colour_follows_the_tolerance(self):
        self.client.live["live_slots"][0]["color"] = "#fa0505"   # close to #ff0000
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.rewrite(options={"multiace_tolerance": "near"})
        self.assertEqual(self.content(), OUTPUT)

    def test_feeder_colour_must_match(self):
        self.client.report["targets"][1] = {"id": "feeder-1", "kind": "pin", "head": 1, "material": "PLA",
                                            "color": "#00ff00"}
        self.client.report["plans"]["loadout"]["mapping"][1]["target_id"] = "feeder-1"
        self.client.live["head_ctx"]["head_nozzles"]["1"] = 0.4
        self.client.live["head_ctx"]["feeders"] = [{"head": 1, "material": "PLA", "color": "#00ff00"}]
        self.rewrite()
        self.assertEqual(self.content(), OUTPUT)
        with open(self.path, "wb") as f:
            f.write(self.original)
        self.client = copy.deepcopy(self.client)
        self.client.calls = []
        self.client.live["head_ctx"]["feeders"][0]["color"] = "#000000"
        with self.assertRaises(PrinterError):
            self.rewrite()
        self.assertFalse(self.posted())

    def test_unknown_tolerance_is_exact(self):
        self.client.live["live_slots"][0]["color"] = "#fa0505"
        self.client.report["targets"][0]["color"] = "#fa0505"
        with self.assertRaises(PrinterError):
            self.rewrite(options={"multiace_tolerance": "anything"})
        self.assert_untouched()

    def test_broken_report_never_opens_the_picker(self):
        for change in (lambda r: r["slicer_colors"][0].update(material="PETG"),
                       lambda r: r["slicer_colors"][0].update(hex="#123456"),
                       lambda r: r["nozzles"].update({"0": 0.6}),
                       lambda r: r.update(slicer_colors=r["slicer_colors"][:1])):   # T2 used, not reported
            for select in ("on_mismatch", "manual"):
                with self.subTest(select=select):
                    self.client = FakeClient()
                    change(self.client.report)
                    self.reply = {"action": "ok", "assignment": {"0": "slot-1-2", "1": "slot-1-3"}}
                    with self.assertRaisesRegex(PrinterError, "incomplete or unsafe"):
                        self.pick(select)
                    self.assertEqual(self.orca.guides, [])
                    self.assertFalse(self.posted())
                    self.assert_untouched()

    def test_picked_spool_must_be_wired_live_and_fit_the_nozzle(self):
        changes = (lambda c: c.live["head_ctx"].update(head_ace={"0": 2}),          # wiring
                   lambda c: c.live["live_slots"].pop(1),                            # spool gone
                   lambda c: c.live["head_ctx"]["head_nozzles"].update({"0": 0.6}),  # nozzle
                   lambda c: c.live["head_ctx"].update(max_copies=2))
        for change in changes:
            with self.subTest():
                self.client = FakeClient()
                change(self.client)
                self.reply = {"action": "ok", "assignment": {"0": "slot-1-2", "1": "slot-1-3"}}
                with self.assertRaises(PrinterError):
                    self.pick("manual")
                self.assertFalse(self.posted())
                self.assert_untouched()

    def test_picked_material_or_colour_difference_is_the_users_call(self):
        self.reply = {"action": "ok", "assignment": {"0": "slot-1-3", "1": "slot-1-3"}}
        self.pick("manual")
        self.assertEqual(self.content(), OUTPUT)

    def test_picked_feeders_only_is_refused(self):
        self.client.report["targets"].append({"id": "feeder-1", "kind": "pin", "head": 1, "material": "PLA",
                                              "color": "#00ff00"})
        self.client.live["head_ctx"]["head_nozzles"]["1"] = 0.4
        self.client.live["head_ctx"]["feeders"] = [{"head": 1, "material": "PLA", "color": "#00ff00"}]
        self.reply = {"action": "ok", "assignment": {"0": "feeder-1", "1": "feeder-1"}}
        with self.assertRaisesRegex(PrinterError, "ACE slot"):
            self.pick("manual")
        self.assertFalse(self.posted())

    def test_remote_failure_after_a_pick_stops_without_a_second_picker(self):
        raw = self.client.raw
        def failed(method, path, *a, **kw):
            if path == "/multiace/api/preflight/print":
                raise PrinterError("preparation unavailable")
            return raw(method, path, *a, **kw)
        self.client.raw = failed
        self.reply = {"action": "ok", "assignment": {"0": "slot-1-2", "1": "slot-1-3"}}
        with self.assertRaisesRegex(PrinterError, "preparation unavailable"):
            self.pick("manual")
        self.assertEqual(len(self.orca.guides), 1)
        self.assert_untouched()

    def test_picker_html_takes_only_hex_colours(self):
        self.client.report["slicer_colors"][0]["hex"] = "red;background:url(http://x/)"
        self.client.report["targets"][0]["color"] = "blue\" onmouseover=\"x"
        self.client.report["filename"] = "job.gcode"
        self.reply = {"action": "cancel"}
        page = preflight._picker_data(self.client.report, {"mode": "head", "live_slots": [], "head_ctx": {}})
        self.assertEqual(page[1][0]["hex"], "")
        self.assertEqual(page[2][0]["color"], "")
        self.assertEqual(page[2][1]["color"], "#00ff00")

    def test_user_cancel_is_pick_cancelled(self):
        self.reply = {"action": "cancel"}
        with self.assertRaises(preflight.PickCancelled):
            self.pick("manual")


class OptionTests(unittest.TestCase):
    def test_u1_control_gcode_edits_are_refused(self):
        for options, choice in (({"stored_pa": True}, None), ({"purifier": "off"}, None),
                                ({}, {"purifier": "strong"}), ({}, {"pa": {0: 0.04}}),
                                ({}, {"prefs": {"exhaust_fan": 80}})):
            with self.subTest(options=options, choice=choice):
                with self.assertRaises(PrinterError):
                    preflight.check_options(options, choice)
        preflight.check_options({"purifier": "auto"}, {"purifier": "auto", "prefs": {"exhaust_fan": 60}})

    def test_new_settings_default_to_safe_behaviour(self):
        import settings
        with tempfile.TemporaryDirectory() as folder:
            store = settings.Store(os.path.join(folder, "settings.json"))
            for mode in ("automagic", "expert"):
                store.update({"mode": mode})
                eff = store.effective()
                self.assertEqual((eff["multiace_select"], eff["multiace_tolerance"], eff["multiace_preflight"]),
                                 ("auto", "exact", False), mode)

    def test_spool_selection_and_tolerance_apply_in_automagic_too(self):
        """They sit beside multiace_preflight (Settings > Printing, both modes), not in the Automagic list (#259)."""
        import settings
        self.assertNotIn("multiace_select", [a[0] for a in settings.AUTOMATIONS])
        self.assertNotIn("multiace_tolerance", [a[0] for a in settings.AUTOMATIONS])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.json")
            with open(path, "w") as f:   # chosen in Expert before this release, then back to Automagic
                json.dump({"mode": "expert", "multiace_select": "manual", "multiace_tolerance": "near"}, f)
            store = settings.Store(path)
            for mode in ("automagic", "expert"):
                eff = store.update({"mode": mode})
                self.assertEqual((eff["multiace_select"], eff["multiace_tolerance"]), ("manual", "near"), mode)
            eff = store.update({"multiace_select": "on_mismatch", "multiace_tolerance": "material"})
            self.assertEqual((eff["multiace_select"], eff["multiace_tolerance"]), ("on_mismatch", "material"))
            eff = store.update({"multiace_select": "always", "multiace_tolerance": 3})   # not a choice: ignored
            self.assertEqual((eff["multiace_select"], eff["multiace_tolerance"]), ("on_mismatch", "material"))
            store.data = {**store.data, "multiace_select": "bogus", "multiace_tolerance": "close"}   # hand-edited file
            eff = store.effective()
            self.assertEqual((eff["multiace_select"], eff["multiace_tolerance"]), ("auto", "exact"))

    def test_origin_keeps_a_reverse_proxy_prefix_and_drops_moonrakers_port(self):
        for host, origin in (("https://printer.example/prefix", "https://printer.example/prefix"),
                             ("http://10.0.0.5:7125", "http://10.0.0.5"), ("http://10.0.0.5", "http://10.0.0.5"),
                             ("https://printer.example:8443/u1/", "https://printer.example:8443/u1")):
            client = type("C", (), {"candidates": [host]})()
            self.assertEqual(preflight._origin(client), origin)


class JobEntryBase(PreflightBase):
    """The agent's job entry set up for a head-mode preflight (no tests: JobEntryTests and BridgeEntryTests)."""

    def setUp(self):
        super().setUp()
        import agent
        import fakes
        from test_multiace_nozzle import ace_status
        from test_u1control import SAMPLE
        self.agent = agent
        with open(self.path, "wb") as f:
            f.write(SAMPLE.encode())
        self.original = SAMPLE.replace("; CONFIG_BLOCK_END", "; nozzle_diameter = 0.4,0.4\n; CONFIG_BLOCK_END").encode()
        with open(self.path, "wb") as f:
            f.write(self.original)
        self.client.report["slicer_colors"][1].update(material="PETG", hex="#ffffff")
        self.client.report["targets"][1].update(material="PETG", color="#ffffff")
        self.client.live["live_slots"][1].update(material="PETG", color="#ffffff")
        self.client.events = []
        self.status = {"ace": ace_status(mode="head"), "print_task_config": fakes.task_config(),
                       "print_stats": {"state": "standby", "filename": ""}}
        self.client.query = lambda objects: copy.deepcopy(self.status)
        def upload(path, name, **kw):
            self.client.events.append(("upload", name, __import__("pathlib").Path(path).read_bytes()))
            return {"result": {"item": {"root": "gcodes", "path": name}}}
        self.client.upload = upload
        self.map_reset_takes = True
        def gcode(script):
            self.client.events.append(("gcode", script))
            if self.map_reset_takes:
                fakes.apply_print_script(self.status["print_task_config"], script)
        self.client.gcode = gcode
        self.client.print_start = lambda name: self.client.events.append(("start", name))
        self.options = {"multiace_preflight": True, "purifier": "auto"}

    def partial_reset(self):
        apply = self.client.gcode

        def gcode(script):
            apply(script)
            self.status["print_task_config"]["extruder_map_table"] = [1, 0]
        self.client.gcode = gcode

    def ignore_leveling(self):
        apply = self.client.gcode

        def gcode(script):
            apply(script)
            self.assertIn("BED_LEVEL=1", script)
            self.status["print_task_config"]["auto_bed_leveling"] = False
        self.client.gcode = gcode

    def run_job(self, client=None, choose=None):
        return self.agent.run_job(client or self.client, self.path, "print", 1, "", self.options,
                                  lambda view: {"bed_level": True}, {}, "dev", self.folder.name,
                                  choose=choose)


class JobEntryTests(JobEntryBase):
    def test_native_print_refuses_ignored_leveling(self):
        self.ignore_leveling()
        choice = {"map": {}, "multiace": True, "prefs": {"bed_level": True}, "purifier": "auto"}
        with self.assertRaises(self.agent.JobError):
            self.run_job(choose=lambda *args: choice)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])


    def test_common_setup_cannot_authorize_a_new_preflight(self):
        import fakes
        from pathlib import Path
        self.client.address = "printer.example"
        Path(self.path).write_text(fakes.prepared_job(self.agent, self.folder.name, self.original.decode(),
                                                      self.client.address, self.status, bridged=False), newline="\n")
        with self.assertRaisesRegex(self.agent.JobError, "multiACE"):
            self.run_job()
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.client.events, [])

    def test_native_print_prepares_uploads_then_explicit_start(self):
        result = self.run_job()
        events = self.client.events
        self.assertEqual([x[0] for x in events], ["upload", "gcode", "start"])
        self.assertEqual(events[0][2], OUTPUT)
        self.assertEqual(events[-1][1], events[0][1])
        self.assertRegex(events[0][1], r"^print-u1ma-[a-f0-9]{16}\.gcode$")
        self.assertEqual(result["mapping"], {})
        self.assertNotIn("ACE_", events[1][1])
        # #225: the U1's own toolhead map first (multiACE's T0-T3 are the heads), then the print options
        lines = events[1][1].splitlines()
        self.assertEqual(lines[:4], ["SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=%d MAP_EXTRUDER=%d" % (t, t)
                                     for t in range(4)])
        self.assertTrue(lines[4].startswith("SET_PRINT_PREFERENCES"))
        self.assertEqual(self.content(), self.original)

    def test_native_print_resets_a_left_over_toolhead_map_then_starts(self):
        # The firmware resets the map after every print; a map sent for a print that never started stays. The
        # preflight sends the U1's own map before the start, so that job is no longer refused.
        self.status["print_task_config"]["extruder_map_table"] = [3, 2, 1, 0] + [0] * 28
        self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])
        self.assertTrue(self.client.events[1][1].startswith("SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=0 MAP_EXTRUDER=0"))

    def test_native_print_rejects_a_partial_swapped_map_after_reset(self):
        self.partial_reset()
        with self.assertRaisesRegex(self.agent.JobError, "toolhead map"):
            self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_native_print_never_starts_when_the_map_reset_did_not_take(self):
        self.status["print_task_config"]["extruder_map_table"] = [3, 2, 1, 0] + [0] * 28
        self.map_reset_takes = False
        with self.assertRaisesRegex(self.agent.JobError, "toolhead map"):
            self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_print_without_multiace_sends_its_own_map_and_starts(self):
        self.options["multiace_preflight"] = False
        self.status.pop("ace")
        self.status["print_task_config"]["extruder_map_table"] = [3, 2, 1, 0] + [0] * 28
        self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])
        self.assertIn("SET_PRINT_EXTRUDER_MAP", self.client.events[1][1])

    def test_native_print_starts_on_the_u1s_own_map(self):
        self.status["print_task_config"]["extruder_map_table"] = [0, 1, 2, 3] + [0] * 28
        self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])

    def test_native_send_uploads_the_file_as_sliced(self):
        # Owner 2026-12-09: Send is upload only, so no multiACE preparation (that is Print's) and no G-code fixes
        for preflight_on in (True, False):
            with self.subTest(preflight_on=preflight_on):
                self.options["multiace_preflight"] = preflight_on
                self.client.events, self.client.calls = [], []
                name = self.agent.send_job(self.client, self.path, "saved", 1, self.options, "dev", self.folder.name)
                self.assertEqual(self.client.events, [("upload", "saved.gcode", self.original)])
                self.assertEqual((name, self.client.calls), ("saved.gcode", []))

    def test_default_off_does_not_use_any_multiace_preflight_endpoint(self):
        self.options["multiace_preflight"] = False
        self.run_job()
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.client.events[0][2], self.original)

    def test_busy_after_upload_prevents_prefs_and_start(self):
        upload = self.client.upload
        def busy(*args, **kw):
            result = upload(*args, **kw)
            self.status["print_stats"]["state"] = "printing"
            return result
        self.client.upload = busy
        with self.assertRaises(self.agent.JobError):
            self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

    def test_loadout_changed_after_upload_prevents_start(self):
        upload = self.client.upload
        def changed(*args, **kw):
            result = upload(*args, **kw)
            self.client.live["live_slots"][1]["color"] = "#eeeeee"
            return result
        self.client.upload = changed
        with self.assertRaises(PrinterError):
            self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

    def test_loadout_changed_by_prefs_prevents_start(self):
        gcode = self.client.gcode
        def changed(*args):
            gcode(*args)
            self.client.live["head_ctx"]["head_nozzles"]["0"] = 0.6
        self.client.gcode = changed
        with self.assertRaises(PrinterError):
            self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_printer_selected_in_setup_owns_all_preflight_work(self):
        first = FakeClient()
        first.candidates = ["https://first.example"]
        first.query = self.client.query
        def choose(view, filaments, mapping, prefs, lines, cfg):
            return {"map": {}, "multiace": True, "prefs": {"bed_level": True}, "purifier": "auto",
                    "commands": False, "printer": {"client": self.client}, "heads": view["heads"]}
        self.run_job(client=first, choose=choose)
        self.assertEqual(first.calls, [])
        self.assertEqual(self.client.events[-1][0], "start")
        self.assertTrue(self.client.calls)

    def test_mode_changed_after_prepare_never_uploads(self):
        def choose(view, filaments, mapping, prefs, lines, cfg):
            self.status["ace"]["mode"] = "normal"
            return {"map": {}, "multiace": True, "prefs": {}, "purifier": "auto", "heads": view["heads"]}
        with self.assertRaises(self.agent.JobError):
            self.run_job(choose=choose)
        self.assertEqual(self.client.events, [])


    def test_mcp_cannot_bypass_staged_reprint_guard(self):
        import mcp_ops
        ops = mcp_ops.Ops.__new__(mcp_ops.Ops)
        with mock.patch.object(ops, "_client") as client:
            with self.assertRaises(PrinterError):
                ops.print_start({"name": "Test"}, {"file": "gcodes/part-u1ma-" + "a" * 16 + ".gcode"})
            client.assert_not_called()


class EnvelopeTests(unittest.TestCase):
    def test_legacy_signed_preferences_without_a_mode_require_new_setup(self):
        import base64
        import bridge
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "source"), Path(folder, "copy")
            source.write_bytes(b"T0")
            key, host = "local-secret", "printer.example"
            line = bridge.preflight_line(host, key, {}, [], source, "head", selection=preflight.selection({}))
            data = json.loads(base64.urlsafe_b64decode(line[len(bridge.PREFLIGHT):].split()[0]))
            data.pop("mode")
            data["v"] = 1
            payload = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
            source.write_text("T0\n" + bridge.PREFLIGHT + payload + " #" + bridge._route_tag(payload, key) + "\n")
            with self.assertRaises(bridge.Refused) as refused:
                bridge.preflight_copy(source, target, key, host)
            self.assertEqual(refused.exception.status, 409)

    def test_signed_preferences_bind_to_source_bytes_and_host(self):
        import bridge
        with tempfile.TemporaryDirectory() as folder:
            source, target = os.path.join(folder, "source"), os.path.join(folder, "copy")
            with open(source, "wb") as f:
                f.write(b"T0\r\nG1 X2")
            key, host = "local-secret", "printer.example"
            line = bridge.preflight_line(host, key, {"bed_level": True}, ["SET_PRINT_PREFERENCES"], source, "head", selection=preflight.selection({}))
            with open(source, "ab") as f:
                f.write(("\n" + bridge.route_line(host, key) + "\n" + line + "\n").encode())
            result = bridge.preflight_copy(source, target, key, host)
            self.assertEqual(result["prefs"], {"bed_level": True})
            self.assertEqual(result["mode"], "head")
            with open(target, "rb") as f:
                self.assertEqual(f.read(), b"T0\r\nG1 X2")
            for bad_key, bad_host in (("wrong", host), (key, "other.example")):
                with self.assertRaises(bridge.Refused):
                    bridge.preflight_copy(source, target, bad_key, bad_host)
            with open(source, "r+b") as f:
                f.write(b"T1")
            with self.assertRaises(bridge.Refused):
                bridge.preflight_copy(source, target, key, host)


class BridgeEntryTests(JobEntryBase):
    def setUp(self):
        super().setUp()
        import fakes
        fakes.install_orca()
        import plugin
        import bridge
        self.plugin, self.bridge = plugin, bridge
        self.client.address = "printer.example"
        self.picked = {"host": self.client.candidates[0], "api_key": "", "name": "Test"}
        self.options.update({"host": self.picked["host"]})
        self.key = "local-test-key"
        patches = [mock.patch.object(plugin, "Moonraker", return_value=self.client),
                   mock.patch.object(plugin, "get_store", return_value=type("Store", (), {"effective": lambda _: self.options})()),
                   mock.patch.object(plugin, "bridge_target", return_value=self.picked),
                   mock.patch.object(plugin, "_storage", return_value=self.folder.name),
                   mock.patch.object(plugin, "bridge_key", return_value=self.key)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def signed(self):
        line = self.bridge.preflight_line(self.picked["host"], self.key, {"bed_level": True},
                                          ["SET_PRINT_PREFERENCES"], self.path, "head", selection=preflight.selection(self.options))
        with open(self.path, "ab") as f:
            f.write(("\n" + self.bridge.route_line(self.picked["host"], self.key) + "\n" + line + "\n").encode())

    def bridge_job(self, start, cancelled=lambda: False):
        return self.plugin._bridge_upload(self.path, "bridge-job.gcode", 1, start, cancelled)

    def test_changed_comment_spacing_never_turns_an_envelope_into_plain_preflight(self):
        from pathlib import Path
        self.signed()
        original = Path(self.path).read_bytes()
        for marker in (self.bridge.ROUTE, self.bridge.PREFLIGHT):
            for prefix in (b" ; ", b";\t"):
                Path(self.path).write_bytes(original.replace(marker.encode(), prefix + marker[2:].encode()))
                with self.assertRaises(self.bridge.Refused):
                    self.bridge_job(True)
                with self.assertRaises(self.bridge.Refused):
                    self.bridge.preflight_copy(self.path, self.path + ".copy", self.key, self.picked["host"])
                self.assertEqual(self.client.events, [])
                self.assertEqual(self.client.calls, [])

    def test_changed_or_unreadable_preflight_settings_block_preparation(self):
        from pathlib import Path
        path = Path(self.folder.name, "settings.json")
        store = self.plugin.settings.Store(str(path))
        store.update(self.options)
        store.update({"multiace_select": "auto"})
        saved = path.read_bytes()
        self.signed()
        with mock.patch.object(self.plugin, "get_store", return_value=store):
            for data in (b"{", b"[]", b'{"multiace_preflight":1}',
                         b'{"multiace_preflight":true,"multiace_select":"bad"}',
                         b'{"multiace_preflight":true,"multiace_tolerance":"near"}'):
                with self.subTest(data=data):
                    path.write_bytes(data)
                    with self.assertRaises(self.bridge.Refused) as err:
                        self.bridge_job(True)
                    self.assertEqual(err.exception.status, 409)
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(self.client.calls, [])
                    self.assertEqual(self.client.events, [])
            path.write_bytes(saved)
            self.bridge_job(True)
            self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])

    def test_another_window_changes_spool_selection_after_the_script(self):
        store = self.plugin.settings.Store(os.path.join(self.folder.name, "settings.json"))
        store.update(self.options)
        self.signed()
        apply = self.client.gcode

        def change(script):
            apply(script)
            type(store)(store.path).update({"multiace_select": "manual"})
        self.client.gcode = change
        with mock.patch.object(self.plugin, "get_store", return_value=store):
            with self.assertRaises(self.bridge.Refused) as err:
                self.bridge_job(True)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])
        self.assertEqual(type(store)(store.path).effective()["multiace_select"], "manual")

    def test_bridge_send_stores_the_file_as_sliced(self):
        self.signed()
        with open(self.path, "rb") as f:
            sent = f.read()
        self.bridge_job(False)
        self.assertEqual(self.client.events, [("upload", "bridge-job.gcode", sent)])
        self.assertEqual(self.client.calls, [])   # no multiACE preflight endpoint

    def test_bridge_print_defers_prefs_to_explicit_start(self):
        self.signed()
        self.bridge_job(True)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])
        self.assertEqual(self.client.events[0][2], OUTPUT)
        self.assertIn("BED_LEVEL=1", self.client.events[1][1])

    def test_bridge_disabled_after_setup_never_uploads_raw_marked_file(self):
        self.signed()
        self.options["multiace_preflight"] = False
        with self.assertRaises(self.bridge.Refused):
            self.bridge_job(True)
        self.assertEqual(self.client.events, [])

    def test_bridge_mode_changed_after_setup_never_uploads_raw_marked_file(self):
        self.signed()
        self.status["ace"]["mode"] = self.client.live["mode"] = "multi"
        with self.assertRaises(self.bridge.Refused) as refused:
            self.bridge_job(True)
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.client.events, [])

    def test_bridge_print_refuses_ignored_leveling(self):
        self.signed()
        self.ignore_leveling()
        with self.assertRaises(self.bridge.Refused) as refused:
            self.bridge_job(True)
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_bridge_refuses_a_mode_change_during_the_script(self):
        self.signed()
        apply = self.client.gcode

        def change(script):
            apply(script)
            self.status["ace"]["mode"] = "multi"
        self.client.gcode = change
        with self.assertRaises(self.bridge.Refused) as refused:
            self.bridge_job(True)
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_bridge_disconnect_after_upload_never_sends_prefs_or_starts(self):
        self.signed()
        with self.assertRaises(self.bridge.Refused) as refused:   # said as a refusal, not a bare 500
            self.bridge_job(True, cancelled=lambda: bool(self.client.events))
        self.assertEqual(refused.exception.status, 409)
        self.assertIn("timeout", str(refused.exception))
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

    def test_bridge_print_resets_a_left_over_toolhead_map_then_starts(self):
        self.signed()
        self.status["print_task_config"]["extruder_map_table"] = [2, 1, 0, 3] + [0] * 28
        self.bridge_job(True)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])
        lines = self.client.events[1][1].splitlines()
        self.assertEqual(lines[0], "SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=0 MAP_EXTRUDER=0")
        self.assertIn("BED_LEVEL=1", lines[-1])

    def test_bridge_rejects_a_partial_swapped_map_after_reset(self):
        self.signed()
        self.partial_reset()
        with self.assertRaisesRegex(self.bridge.Refused, "toolhead map"):
            self.bridge_job(True)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_bridge_print_never_starts_when_the_map_reset_did_not_take(self):
        self.signed()
        self.status["print_task_config"]["extruder_map_table"] = [2, 1, 0, 3] + [0] * 28
        self.map_reset_takes = False
        with self.assertRaises(self.bridge.Refused) as refused:
            self.bridge_job(True)
        self.assertIn("toolhead map", str(refused.exception))
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_bridge_deadline_during_the_spool_picker_is_a_clear_refusal(self):
        # The bridge gives an upload 240 s (cancelled() turns True), the picker waits longer: said as a 409, not a 500.
        orca = sys.modules["orca"]
        self.options["multiace_select"] = "manual"
        self.signed()
        with self.assertRaises(self.bridge.Refused) as refused:
            off_main(lambda: self.bridge_job(True, cancelled=lambda: bool(orca.guides)))
        self.assertEqual(refused.exception.status, 409)
        self.assertIn("4 minutes", str(refused.exception))
        self.assertFalse(orca.guides[0].open)
        self.assertEqual(self.client.events, [])

    def test_bridge_user_cancel_in_the_spool_picker_says_cancelled(self):
        orca = sys.modules["orca"]
        create = orca.host.ui.create_window

        def cancel_at_once(html, **kw):
            window = create(html, **kw)
            kw["on_message"]({"action": "cancel"})
            return window
        orca.host.ui.create_window = cancel_at_once
        self.options["multiace_select"] = "manual"
        self.signed()
        with self.assertRaises(self.bridge.Refused) as refused:
            off_main(lambda: self.bridge_job(True))
        self.assertEqual(refused.exception.status, 409)
        self.assertIn("cancelled", str(refused.exception))
        self.assertNotIn("timeout", str(refused.exception))
        self.assertEqual(self.client.events, [])

    def test_bridge_missing_liveness_guard_never_prepares_or_uploads(self):
        with self.assertRaises(self.bridge.Refused):
            self.plugin._bridge_upload(self.path, "bridge-job.gcode", 1, True)
        self.assertEqual(self.client.events, [])
        self.assertEqual(self.client.calls, [])

    # ---- the print host's side (U1PrintSetup._postprocess) of the same jobs (U1-025, U1-026)
    def post(self, preset_host=None, **options):
        import types
        import settings
        defaults = settings.Store(load=lambda: "{}", save=lambda text: None).effective()
        self.options.update({**defaults, **self.options, "print_dialog": False, **options})
        store = types.SimpleNamespace(effective=lambda: dict(self.options), update=lambda d: self.options.update(d) or self.options)
        host = preset_host or self.bridge.address(self.bridge.DEFAULT_PORT)   # the bridge, not running in this window
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": host}.get(k, ""))
        with mock.patch.object(self.plugin, "bridge_problem", return_value=""), \
                mock.patch.object(self.plugin, "get_store", return_value=store), \
                mock.patch.object(self.plugin, "service", return_value=mock.Mock()):
            return self.plugin.U1PrintSetup()._postprocess(ctx)

    def test_preflight_never_signs_a_replacement_seen_only_after_the_dialog(self):
        changed = self.original.replace(b"G1 Z2.4", b"G1 Z3.4")
        self.assertNotEqual(changed, self.original)

        def swap(*args, **kw):
            self.assertIn("G1 Z2.4", "\n".join(args[5]))
            with open(self.path, "wb") as f:
                f.write(changed)
            return {"map": {}, "prefs": {}, "purifier": "auto", "commands": False,
                    "multiace": True, "ace_mode": "head"}
        with mock.patch.object(self.plugin, "open_setup", swap):
            with self.assertRaisesRegex(PrinterError, "verify this print setup"):
                self.post(print_dialog=True)
        self.assertEqual(self.content(), changed)
        self.assertEqual((self.client.events, self.client.calls), ([], []))

    def test_enabling_preflight_in_direct_dialog_does_not_send_a_script(self):
        def toggle(*args, **kw):
            self.options["multiace_preflight"] = True
            return {"map": {}, "prefs": {"bed_level": True}, "purifier": "auto", "commands": False,
                    "multiace": True, "ace_mode": "head"}
        with mock.patch.object(self.plugin, "open_setup", toggle):
            with self.assertRaisesRegex(PrinterError, "multiACE"):
                self.post(preset_host=self.picked["host"], print_dialog=True, multiace_preflight=False)
        self.assertEqual((self.client.events, self.client.calls), ([], []))

    def test_signed_job_cannot_skip_manual_choice_or_relax_tolerance(self):
        self.post(multiace_select="manual", multiace_tolerance="exact")
        for select, tolerance in (("auto", "exact"), ("manual", "material")):
            self.options.update(multiace_select=select, multiace_tolerance=tolerance)
            with self.assertRaisesRegex(self.bridge.Refused, "multiACE"):
                self.bridge_job(True)
            self.assertEqual((self.client.events, self.client.calls), ([], []))

    def test_preflight_policy_changed_during_script_stops_before_start(self):
        self.signed()
        apply = self.client.gcode

        def toggle(script):
            apply(script)
            self.options["multiace_preflight"] = False
        self.client.gcode = toggle
        with self.assertRaisesRegex(self.bridge.Refused, "multiACE"):
            self.bridge_job(True)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode"])

    def test_print_host_signs_the_job_and_the_bridge_prepares_and_starts_it(self):
        self.assertEqual(self.post(), self.plugin.tr(self.plugin.MULTIACE_DEFERRED))
        self.assertTrue(self.bridge.has_preflight(self.path))
        self.assertEqual(self.bridge.resolve_route(self.bridge.routed_host(self.path, self.key), self.key,
                                                   [self.picked["host"]]), self.picked["host"])
        self.assertEqual(self.client.events, [])   # nothing sent at slice time
        self.bridge_job(True)
        self.assertEqual([e[0] for e in self.client.events], ["upload", "gcode", "start"])
        self.assertEqual(self.client.events[0][2], OUTPUT)

    def test_print_host_refuses_a_multiace_mode_changed_since_the_status_read(self):
        reads = []
        status = self.client.query

        def query(objects):
            reads.append(1)
            view = status(objects)
            if len(reads) > 1:
                view["ace"]["mode"] = "multi"
            return view
        self.client.query = query
        with self.assertRaises(PrinterError) as refused:
            self.post()
        self.assertEqual(str(refused.exception), preflight.CHANGED)
        self.assertEqual(self.content(), self.original)

    def test_print_host_refuses_snapmaker_cloud(self):
        with mock.patch.object(self.plugin, "cloud_chosen", return_value=True), \
                mock.patch.object(self.plugin, "cloud_client", return_value=self.client):
            with self.assertRaises(PrinterError) as refused:
                self.post()
        self.assertEqual(str(refused.exception), self.plugin.tr(self.plugin.cloudlink.LAN_ONLY))
        self.assertEqual(self.content(), self.original)

    def test_print_host_refuses_a_bare_upload_without_the_bridge(self):
        with self.assertRaises(PrinterError) as refused:
            self.post(preset_host=self.picked["host"])
        self.assertEqual(str(refused.exception), self.plugin.tr(self.plugin.MULTIACE_BRIDGE_REQUIRED))
        self.assertEqual(self.content(), self.original)

    def test_settings_another_window_holds_never_fail_the_deferred_job(self):   # U1-079
        import settings
        with mock.patch.object(self.plugin, "remember_choice", side_effect=settings.Busy("held")), \
                mock.patch.object(self.plugin, "open_setup", return_value={
                    "map": {}, "prefs": {}, "purifier": "auto", "commands": False, "multiace": True, "ace_mode": "head"}):
            self.assertEqual(self.post(print_dialog=True), self.plugin.tr(self.plugin.MULTIACE_DEFERRED))
        self.assertTrue(self.bridge.has_preflight(self.path))

    def test_bridge_work_copy_is_where_the_load_sweep_looks(self):   # U1-034
        self.signed()
        dirs = []
        copy_job = self.plugin.agent._copy_job
        with mock.patch.object(self.plugin.agent, "_copy_job",
                               lambda path, plate, work_dir: dirs.append(work_dir) or copy_job(path, plate, work_dir)):
            self.bridge_job(True)
        self.assertEqual(dirs, [os.path.join(self.folder.name, self.plugin.JOBS_DIR)])

    def test_busy_at_print_setup_idle_at_upload_is_stored_not_started(self):   # U1-026
        self.status.pop("ace")
        self.options["multiace_preflight"] = False
        self.status["print_stats"]["state"] = "printing"
        self.post()
        with open(self.path, encoding="utf-8") as f:
            self.assertNotIn("print setup done", f.read())   # no map was sent
        self.status["print_stats"]["state"] = "standby"   # the print ended meanwhile
        with self.assertRaises(self.bridge.Refused) as refused:
            self.bridge_job(True)
        self.assertEqual(refused.exception.status, 409)
        self.assertIn("busy during the print setup", str(refused.exception))
        self.assertEqual([e[0] for e in self.client.events], ["upload"])   # stored, never started

    def test_bridge_upload_follows_a_u1_that_moved(self):   # U1-025
        gone = mock.Mock()
        gone.query.side_effect = PrinterError("no route to host")
        self.signed()
        with mock.patch.object(self.plugin, "Moonraker", side_effect=[gone, self.client]) as made, \
                mock.patch.object(self.plugin, "relocated", return_value={"host": "10.0.0.99", "api_key": "k"}):
            self.bridge_job(False)
        self.assertEqual(made.call_args_list[-1][0][:2], ("10.0.0.99", "k"))
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

    def test_bridge_wrong_upload_identity_never_starts(self):
        def upload(*a, **kw):
            self.client.events.append(("upload",))
            return {"result": {"item": {"root": "gcodes", "path": "old.gcode"}}}
        self.client.upload = upload
        with self.assertRaises(self.bridge.Refused):
            self.bridge_job(True)
        self.assertEqual([e[0] for e in self.client.events], ["upload"])


if __name__ == "__main__":
    unittest.main()


class NozzleOnMappedExtruderTests(PreflightBase):
    """Owner 2026-12-09 (review r1 #13): a filament's nozzle is its extruder's (filament_map), checked against the
    nozzle fitted on the head it prints on; a mismatch says which filament, which head, sliced vs fitted."""

    def sliced(self, nozzles, fmap):
        self.original = ("; printer_model = Snapmaker U1\n; filament_type = PLA;PLA\n; filament_colour = #ff0000;#00ff00\n"
                         "; nozzle_diameter = %s\n; filament_map = %s\nT0\nT1\n" % (nozzles, fmap)).encode()
        with open(self.path, "wb") as f:
            f.write(self.original)
        # multiACE's report reads nozzle_diameter by position (preflight_core / parse_nozzle_diameters)
        self.client.report["nozzles"] = {str(i): float(v) for i, v in enumerate(nozzles.split(","))}

    def test_head_mode_reads_the_filaments_extruder_not_the_list_position(self):
        self.sliced("0.6,0.4", "2,2")   # both on extruder 2 (0.4); head 0 has 0.4 fitted
        self.rewrite()
        self.assertEqual(self.content(), OUTPUT)

    def test_head_mode_mismatch_names_filament_head_sliced_and_fitted(self):
        self.sliced("0.6,0.4", "1,2")   # filament 1 sliced for 0.6, head 0 has 0.4
        with self.assertRaisesRegex(PrinterError, "Filament 1 → T1: sliced for a 0.6 mm nozzle, 0.4 mm fitted"):
            self.rewrite()
        self.assertFalse(any(c[1] == "/multiace/api/preflight/print" for c in self.client.calls))
        self.assert_untouched()

    def test_more_filaments_than_nozzle_entries_is_no_broken_report(self):
        self.sliced("0.4", "1,1")   # a single-extruder list: before, filament 2 had "no nozzle" and was INVALID
        self.rewrite()
        self.assertEqual(self.content(), OUTPUT)

    def test_multi_mode_checks_the_head_the_slot_feeds(self):
        self.client.live = {"live_slots": [{"ace": 0, "slot": 0, "material": "PLA", "color": "#ff0000"},
                                           {"ace": 0, "slot": 1, "material": "PLA", "color": "#00ff00"}],
                            "head_ctx": {"mode": "multi", "connected_aces": [0], "head_nozzles": {"0": 0.4, "1": 0.6}},
                            "cost_params": {}}
        self.client.report = {"token": TOKEN, "slicer_colors": copy.deepcopy(REPORT["slicer_colors"])}
        self.client.job = {"job_id": JOB, "deliver": "return", "mode": "multi"}
        self.client.status = {**self.client.job, "done": True, "error": None, "result": True, "size": len(OUTPUT)}
        self.client.schema["components"]["schemas"]["Preflight"]["properties"]["remap"] = {
            "anyOf": [{"type": "object", "additionalProperties": {"type": "integer"}}, {"type": "null"}], "default": None}
        self.sliced("0.4,0.4", "1,2")
        with self.assertRaisesRegex(PrinterError, "Filament 2 → T2: sliced for a 0.4 mm nozzle, 0.6 mm fitted"):
            self.rewrite(mode="multi")
        self.assert_untouched()
        self.client.live["head_ctx"]["head_nozzles"]["1"] = 0.4
        self.rewrite(mode="multi")
        self.assertEqual(self.content(), OUTPUT)

    def test_unknown_fitted_nozzle_refuses(self):
        self.client.live["head_ctx"]["head_nozzles"] = {}
        with self.assertRaisesRegex(PrinterError, "Filament 1 → T1: sliced for a 0.4 mm nozzle, \\? mm fitted"):
            self.rewrite()
        self.assert_untouched()
