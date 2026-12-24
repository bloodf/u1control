"""Discussion #158: U1 Control's operations for OrcaSlicer 2.6's built-in MCP server. Each operation against a fake
U1 on loopback at each AI-control level (Off, Pause and cancel, Full); idle-only heating and starting; the G-code
allow-list; upload only from the allowed folders; no API key in any reply; every call recorded. Then the plugin: a fake
orca.register_operation records what is offered, OrcaSlicer 2.5.3 (no register_operation) is offered nothing, and the
level is changed only by its own page message from the U1 Control tab. Never a real printer.
Run: python3 -m unittest tests/test_mcp_ops.py -v"""

import base64
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import mcp_ops  # noqa: E402
import settings  # noqa: E402

KEY = "secret-api-key-123"
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"
# operation -> (level needed, arguments that make it succeed on an idle fake U1)
CASES = {
    "status": ("off", {}), "toolheads": ("off", {}), "files": ("off", {}), "camera_snapshot": ("pause", {}),
    "filament_mapping": ("off", {}),
    "pause": ("pause", {}), "cancel": ("pause", {}),
    "resume": ("full", {}), "print_start": ("full", {"file": "a.gcode"}),
    "set_temperature": ("full", {"heater": "T2", "target": 215}), "light": ("full", {"on": True}),
    "gcode": ("full", {"command": "M105"}), "upload": ("full", {"path": None}),
}


class Ops(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.fake.camera = JPEG
        self.addCleanup(self.fake.close)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.job = os.path.join(self.tmp, "part.gcode")
        with open(self.job, "w") as f:
            f.write("G28\n")
        self.cfg = {"ai_control": {}}
        self.logged, self.pushed = [], []
        self.ops = mcp_ops.Ops(lambda: [{"name": "Garage U1", "host": self.fake.host, "api_key": KEY, "in_use": True}],
                               lambda: self.cfg, self.logged.append, self.pushed.append, lambda: [self.tmp],
                               lambda view, host: [{"head": 0, "name": "Generic PLA", "shown": "Generic PLA"}])
        self.ops_by_name = {}
        mcp_ops.register(lambda name, text, schema, handler, changes: self.ops_by_name.update({name: (handler, changes, schema)}),
                         self.ops)
        patcher = mock.patch.object(mcp_ops, "download_folder", lambda: self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_op(self, name, args):
        args = dict(args)
        if name == "upload":
            args["path"] = self.job
        return self.ops_by_name[name][0](args)

    def set_level(self, level):
        self.cfg = {"ai_control": settings.clean_ai_control({self.fake.host: level}) or {}}

    def test_every_operation_is_offered_with_its_read_or_change_flag(self):
        self.assertEqual(set(self.ops_by_name), set(CASES) | {"printers"})
        for name, (need, _) in CASES.items():
            self.assertEqual(self.ops_by_name[name][1], need != "off" and name != "camera_snapshot", name)   # it reads
            self.assertEqual(self.ops_by_name[name][2]["type"], "object")

    def test_each_operation_at_each_level(self):
        for level in mcp_ops.LEVELS:
            for name, (need, args) in CASES.items():
                with self.subTest(level=level, op=name):
                    self.set_level(level)
                    allowed = mcp_ops.LEVELS.index(level) >= mcp_ops.LEVELS.index(need)
                    if allowed:
                        reply = self.run_op(name, args)
                        self.assertNotIn(KEY, json.dumps(reply))
                        self.assertEqual(reply["printer"], "Garage U1")
                    else:
                        with self.assertRaises(mcp_ops.Refused) as caught:
                            self.run_op(name, args)
                        self.assertIn("U1 Control > Settings > AI assistants", str(caught.exception))
        # what reached the printer, only at the levels that allow it
        self.assertEqual([o for o, _ in self.fake.order if o in ("pause", "cancel", "resume")],
                         ["pause", "cancel", "pause", "cancel", "resume"])
        self.assertEqual(self.fake.started, ["a.gcode"])
        self.assertEqual(self.fake.scripts, ["M104 T1 S215", "SET_LED LED=cavity_led WHITE=1 SYNC=0", "M105"])
        self.assertEqual(list(self.fake.uploads), ["part.gcode"])

    def test_every_call_is_logged_and_listed_without_secrets(self):
        self.run_op("status", {})
        with self.assertRaises(mcp_ops.Refused):
            self.run_op("pause", {})
        self.assertEqual([(e["op"], e["ok"]) for e in self.ops.items()], [("pause", False), ("status", True)])
        self.assertEqual(self.pushed[-1], {"type": "ai_activity", "items": self.ops.items()})
        self.assertIn("refused", self.logged[-1])
        self.assertNotIn(KEY, json.dumps(self.pushed) + "".join(self.logged))

    def test_printers_lists_levels_and_no_keys(self):
        self.set_level("pause")
        reply = self.ops_by_name["printers"][0]({})
        self.assertEqual(reply, {"printers": [{"name": "Garage U1", "address": self.fake.host, "in_use": True,
                                               "ai_control": "pause"}]})

    def test_unknown_printer_and_no_address_from_arguments(self):
        with self.assertRaises(mcp_ops.Refused):
            self.run_op("status", {"printer": "10.9.9.9"})
        self.assertEqual(self.run_op("status", {"printer": "garage u1"})["state"], "standby")

    def test_heating_and_starting_wait_for_an_idle_u1(self):
        self.set_level("full")
        self.fake.state = "printing"
        for name in ("set_temperature", "print_start"):
            with self.subTest(op=name), self.assertRaises(mcp_ops.Refused):
                self.run_op(name, CASES[name][1])
        self.assertEqual((self.fake.scripts, self.fake.started), ([], []))
        self.assertEqual(self.run_op("pause", {})["done"], True)   # stopping is never held back

    def test_temperature_is_clamped_and_checked(self):
        self.set_level("full")
        self.run_op("set_temperature", {"heater": "bed", "target": 500})
        self.assertEqual(self.fake.scripts, ["M140 S%d" % mcp_ops.u1.BED_MAX])
        for bad in ({"heater": "T5", "target": 200}, {"heater": "bed", "target": -1}, {"heater": "bed", "target": "hot"}):
            with self.subTest(args=bad), self.assertRaises(ValueError):
                self.run_op("set_temperature", bad)

    def test_gcode_allow_list(self):
        self.set_level("full")
        for line in ("G28", "M104 S200", "M112", "M105\nG28", "FIRMWARE_RESTART", ""):
            with self.subTest(line=line), self.assertRaises(mcp_ops.Refused):
                self.run_op("gcode", {"command": line})
        self.run_op("gcode", {"command": "m114"})
        self.assertEqual(self.fake.scripts, ["m114"])

    def test_upload_reads_only_the_allowed_folders(self):
        self.set_level("full")
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        for path in (os.path.join(outside, "x.gcode"), os.path.join(self.tmp, "..", "x.gcode"), os.path.join(self.tmp, "x.txt")):
            with self.subTest(path=path), self.assertRaises(mcp_ops.Refused):
                self.ops_by_name["upload"][0]({"path": path})
        self.assertEqual(self.fake.uploads, {})
        self.assertEqual(self.ops_by_name["upload"][0]({"path": self.job, "name": "Bracket"})["file"], "Bracket.gcode")
        self.assertEqual(self.fake.started, [])   # uploading never starts a print

    def test_print_start_takes_only_a_printer_file(self):
        self.set_level("full")
        for file in ("../x.gcode", "", "a.txt"):
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.run_op("print_start", {"file": file})
        self.run_op("print_start", {"file": "gcodes/sub/a.gcode"})
        self.assertEqual(self.fake.started, ["sub/a.gcode"])

    def test_print_start_never_runs_on_a_left_over_toolhead_map(self):
        from test_multiace_nozzle import ace_status
        self.set_level("full")
        self.fake.extra["ace"] = ace_status(mode="head")
        self.fake.task["extruder_map_table"] = [1, 0, 2, 3] + [0] * 28
        with self.assertRaisesRegex(mcp_ops.Refused, "toolhead map"):
            self.run_op("print_start", {"file": "a.gcode"})
        self.assertEqual(self.fake.started, [])
        self.fake.extra.pop("ace")   # without multiACE: a map from a print that never started, not confirmed for this file
        with self.assertRaisesRegex(mcp_ops.Refused, r"toolhead map T1→T2, T2→T1 from an earlier print setup"):
            self.run_op("print_start", {"file": "a.gcode"})
        self.assertEqual(self.fake.started, [])
        self.fake.task["extruder_map_table"] = [0, 1, 2, 3] + [0] * 28   # the U1's own map: nothing left over
        self.run_op("print_start", {"file": "a.gcode"})
        self.assertEqual(self.fake.started, ["a.gcode"])

    def test_camera_snapshot_needs_pause_is_inline_and_saved_only_when_asked(self):
        """U1-049: not at "Off"; the picture comes back inline and a file is written only with save: true."""
        with self.assertRaises(mcp_ops.Refused):
            self.run_op("camera_snapshot", {})
        self.set_level("pause")
        reply = self.run_op("camera_snapshot", {})
        self.assertEqual((reply["mime"], base64.b64decode(reply["base64"])), ("image/jpeg", JPEG))
        self.assertNotIn("path", reply)
        self.assertEqual(os.listdir(self.tmp), ["part.gcode"])
        reply = self.run_op("camera_snapshot", {"save": True})
        with open(reply["path"], "rb") as f:
            self.assertEqual(f.read(), JPEG)

    def test_stock_camera_snapshot_is_a_new_picture(self):
        """Official firmware: monitor.jpg still holds the previous run's last picture for about 0.6 s after
        camera.start_monitor, so the snapshot waits for one that differs from it."""
        old, new = JPEG + b"old", JPEG + b"new"
        served, calls = iter([old, old, old, new]), []

        class Client:
            def raw(self, method, path, **kw):
                if path == mcp_ops.EXT_CAMERA:
                    raise mcp_ops.PrinterError("no Extended Firmware camera")
                return next(served), {}

            def ws_call(self, method, params, timeout=None):
                calls.append(method)

        with mock.patch.object(mcp_ops.time, "sleep"):
            self.assertEqual(mcp_ops.Ops._picture(Client()), new)
        self.assertEqual(calls, ["camera.start_monitor"])

    def test_files_and_toolheads(self):
        files = self.run_op("files", {"limit": 1})
        self.assertEqual((files["folders"], [f["name"] for f in files["files"]], files["more"]), (["sub"], ["b.gcode"], 1))
        heads = self.run_op("toolheads", {})["toolheads"]
        self.assertEqual([h["head"] for h in heads], ["T1", "T2", "T3", "T4"])
        self.assertEqual(self.run_op("filament_mapping", {})["toolheads"], [{"head": "T1", "preset": "Generic PLA"}])


class Levels(unittest.TestCase):
    def test_stored_levels_are_cleaned(self):
        self.assertEqual(settings.clean_ai_control({"HTTP://10.0.0.5/": "full", "10.0.0.6": "off", "10.0.0.7": "root",
                                                    "": "full", 3: "full"}), {"10.0.0.5": "full"})
        self.assertIsNone(settings.clean_ai_control(["full"]))
        self.assertEqual(mcp_ops.level_of({"ai_control": {"10.0.0.5": "pause"}}, "http://10.0.0.5"), "pause")
        self.assertEqual(mcp_ops.level_of({}, "10.0.0.5"), "off")


class Plugin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.tmp = tempfile.mkdtemp()
        cls.artifact = str(build.build(out_dir=pathlib.Path(cls.tmp)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def load(self, mcp=True):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.storage, ignore_errors=True)
        self.orca = fakes.install_orca(storage=self.storage)
        self.offered = {}
        if mcp:
            self.orca.register_operation = lambda name, text, schema, handler, changes=True: \
                self.offered.update({name: (handler, changes)})
        ns = fakes.load_wheel(self.artifact)
        ns["log"] = lambda *a: None
        ns["bridge"].DEFAULT_PORT = 0
        self.addCleanup(fakes.unload_page, self, ns)
        self.page, self.posted = ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = ns["get_store"](self.page)
        self.store.update({"printers": [{"name": "Garage", "host": "10.0.0.5", "api_key": KEY}]})
        ns["U1Control"]().register_capabilities()
        return ns

    def config(self):
        return [m for m in self.posted if m.get("type") == "config"][-1]["settings"]

    def test_orcaslicer_2_6_is_offered_the_operations(self):
        ns = self.load()
        self.assertEqual(set(self.offered), set(CASES) | {"printers"})
        self.assertIsNotNone(ns["_mcp"])
        reply = self.offered["printers"][0]({})
        self.assertEqual(reply["printers"][0]["name"], "Garage")
        self.assertNotIn(KEY, json.dumps(reply))
        with self.assertRaises(Exception):   # Off: the default
            self.offered["pause"][0]({})

    def test_orcaslicer_2_5_is_offered_nothing_and_loads_as_before(self):
        ns = self.load(mcp=False)
        self.assertIsNone(ns["_mcp"])
        self.page.on_message({"type": "spoolman_refresh", "value": 30})
        self.assertEqual(self.config()["ai"]["available"], False)

    def test_the_tab_sets_the_level_and_nothing_else_does(self):
        self.load()
        self.page.on_message({"type": "ai_control", "host": "10.0.0.5", "value": "full"})
        self.assertEqual(self.store.effective()["ai_control"], {"10.0.0.5": "full"})
        self.assertEqual(self.config()["ai"]["printers"], [{"name": "Garage", "address": "10.0.0.5", "level": "full"}])
        self.page.on_message({"type": "ai_control", "host": "10.0.0.5", "value": "root"})
        self.assertTrue(any(m.get("error") for m in self.posted if m.get("type") == "reply"))
        self.page.on_message({"type": "save_settings", "settings": {"ai_control": {"10.0.0.5": "off"}}})
        self.page.handle({"type": "ai_control", "host": "10.0.0.5", "value": "off"}, browser=True)   # Device tab page
        self.assertEqual(self.store.effective()["ai_control"], {"10.0.0.5": "full"})
        self.page.on_message({"type": "ai_control", "host": "10.0.0.5", "value": "off"})
        self.assertEqual(self.store.effective()["ai_control"], {})


if __name__ == "__main__":
    unittest.main()
