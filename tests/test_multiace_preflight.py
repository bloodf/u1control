"""Documented remote preflight only: fakes, never a physical printer."""
import copy
import io
import json
import os
import sys
import tempfile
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
        data = {"/multiace/api/version": self.version, "/multiace/openapi.json": self.schema,
                "/multiace/api/preflight/livedata": self.live,
                "/multiace/api/preflight": self.report, "/multiace/api/preflight/print": self.job,
                "/multiace/api/preflight/print/status": self.status,
                "/multiace/api/preflight/result": self.output}[route]
        return (data if isinstance(data, bytes) else json.dumps(data).encode()), {}


class PreflightTests(unittest.TestCase):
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
            with self.assertRaises(OSError):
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


class JobEntryTests(PreflightTests):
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
        self.client.gcode = lambda script: self.client.events.append(("gcode", script))
        self.client.print_start = lambda name: self.client.events.append(("start", name))
        self.options = {"multiace_preflight": True, "purifier": "auto"}

    def run_job(self, client=None, choose=None):
        return self.agent.run_job(client or self.client, self.path, "print", 1, "", self.options,
                                  lambda view: {"bed_level": True}, {}, "dev", self.folder.name,
                                  choose=choose)

    def test_native_print_prepares_uploads_then_explicit_start(self):
        result = self.run_job()
        events = self.client.events
        self.assertEqual([x[0] for x in events], ["upload", "gcode", "start"])
        self.assertEqual(events[0][2], OUTPUT)
        self.assertEqual(events[-1][1], events[0][1])
        self.assertRegex(events[0][1], r"^print-u1ma-[a-f0-9]{16}\.gcode$")
        self.assertEqual(result["mapping"], {})
        self.assertNotIn("ACE_", events[1][1])
        self.assertNotIn("EXTRUDER_MAP", events[1][1])
        self.assertEqual(self.content(), self.original)

    def test_native_print_never_starts_on_a_left_over_toolhead_map(self):
        # The firmware resets the map after every print; a map sent for a print that never started stays, and with
        # multiACE routing U1 Control sends none to replace it, so the job would run on the wrong toolheads.
        self.status["print_task_config"]["extruder_map_table"] = [3, 2, 1, 0] + [0] * 28
        with self.assertRaisesRegex(self.agent.JobError, "toolhead map"):
            self.run_job()
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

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

    def test_native_send_prepares_and_uploads_without_gcode_or_start(self):
        self.agent.send_job(self.client, self.path, "saved", 1, self.options, "dev", self.folder.name)
        self.assertEqual([e[0] for e in self.client.events], ["upload"])
        self.assertEqual(self.client.events[0][2], OUTPUT)
        self.assertEqual(self.content(), self.original)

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
    def test_signed_preferences_bind_to_source_bytes_and_host(self):
        import bridge
        with tempfile.TemporaryDirectory() as folder:
            source, target = os.path.join(folder, "source"), os.path.join(folder, "copy")
            with open(source, "wb") as f:
                f.write(b"T0\r\nG1 X2")
            key, host = "local-secret", "printer.example"
            line = bridge.preflight_line(host, key, {"bed_level": True}, ["SET_PRINT_PREFERENCES"], source)
            with open(source, "ab") as f:
                f.write(("\n" + bridge.route_line(host, key) + "\n" + line + "\n").encode())
            result = bridge.preflight_copy(source, target, key, host)
            self.assertEqual(result["prefs"], {"bed_level": True})
            with open(target, "rb") as f:
                self.assertEqual(f.read(), b"T0\r\nG1 X2")
            for bad_key, bad_host in (("wrong", host), (key, "other.example")):
                with self.assertRaises(bridge.Refused):
                    bridge.preflight_copy(source, target, bad_key, bad_host)
            with open(source, "r+b") as f:
                f.write(b"T1")
            with self.assertRaises(bridge.Refused):
                bridge.preflight_copy(source, target, key, host)


class BridgeEntryTests(JobEntryTests):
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
                                          ["SET_PRINT_PREFERENCES"], self.path)
        with open(self.path, "ab") as f:
            f.write(("\n" + self.bridge.route_line(self.picked["host"], self.key) + "\n" + line + "\n").encode())

    def bridge_job(self, start, cancelled=lambda: False):
        return self.plugin._bridge_upload(self.path, "bridge-job.gcode", 1, start, cancelled)

    def test_bridge_send_only_prepares_and_stores(self):
        self.signed()
        self.bridge_job(False)
        self.assertEqual([e[0] for e in self.client.events], ["upload"])
        self.assertEqual(self.client.events[0][2], OUTPUT)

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
        self.status["ace"]["mode"] = "multi"
        with self.assertRaises(self.bridge.Refused):
            self.bridge_job(True)
        self.assertEqual(self.client.events, [])

    def test_bridge_disconnect_after_upload_never_sends_prefs_or_starts(self):
        self.signed()
        with self.assertRaises(self.bridge.Refused) as refused:   # said as a refusal, not a bare 500
            self.bridge_job(True, cancelled=lambda: bool(self.client.events))
        self.assertEqual(refused.exception.status, 409)
        self.assertIn("timeout", str(refused.exception))
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

    def test_bridge_print_never_starts_on_a_left_over_toolhead_map(self):
        self.signed()
        self.status["print_task_config"]["extruder_map_table"] = [2, 1, 0, 3] + [0] * 28
        with self.assertRaises(self.bridge.Refused) as refused:
            self.bridge_job(True)
        self.assertIn("toolhead map", str(refused.exception))
        self.assertEqual([e[0] for e in self.client.events], ["upload"])

    def test_bridge_missing_liveness_guard_never_prepares_or_uploads(self):
        with self.assertRaises(self.bridge.Refused):
            self.plugin._bridge_upload(self.path, "bridge-job.gcode", 1, True)
        self.assertEqual(self.client.events, [])
        self.assertEqual(self.client.calls, [])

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
