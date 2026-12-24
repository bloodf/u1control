"""bloodf U1 Extended Firmware, Wave 7 features (Slice 2): print scheduler, RFID Studio, chamber soak, pause at
layer, night mode, AI detection, preflight and quick reprint, health, calibration. Every one is used only where
GET /firmware-config/api/capabilities lists it: the stock firmware is never asked anything new, paxx12 (whose
capabilities answer 404) works as before, and a listed endpoint that answers 404 is "not supported", not a fault."""

import os
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
fakes.install_orca()
import gcode  # noqa: E402
import test_pa_nozzle_guard as guard  # noqa: E402
import test_setup_nontarget as nt  # noqa: E402
import wave7  # noqa: E402
import wave7_ops  # noqa: E402
from test_review_fixes import call, make_service  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402
from test_wave7 import NESTED_STATUS  # noqa: E402

FEATURES = ["rfid_api", "print_schedule", "calibration_api", "u1_health", "chamber_soak", "pause_at_layer", "quiet_mode",
            "night_mode_schedule", "ai_detection", "print_preflight", "quick_reprint"]
CAPS = {"api_version": 1, "fork": "bloodf", "version": "2.1.0", "features": FEATURES}
WAVE7_PATHS = ("/server/print_schedule", "/server/rfid", "/server/night_mode", "/server/ai_detection",
               "/server/print_preflight", "/server/u1_health", "/server/calibration")
WAVE7_OBJECTS = ("u1_chamber_soak", "u1_pause_at_layer", "u1_quiet_mode")
SCHEDULE = {"scheduled": True, "state": "waiting", "filename": "a.gcode", "start_at": 2e9, "remaining_s": 600,
            "preheat_lead_s": 900, "preheat_bed_temp": 60, "preheat_started": False}
NIGHT = {"active": False, "schedule_enabled": True, "start_time": "22:00", "end_time": "07:00", "velocity": 120,
         "manual_override": None}
HEALTH = {"emmc": {"pre_eol": "normal"}, "memory": {"oom_kills": 0}, "thermal": {}, "modular_layer": {"active": "7.0.3"},
          "toolchanger": {}, "alerts": [{"code": "emmc_wear", "severity": "warning", "message": "eMMC wear B 80%"}]}


def wave7_requests(fake):
    return [r for r in fake.requests if r[1].startswith(WAVE7_PATHS) or any(o in r[1] for o in WAVE7_OBJECTS)]


class Gating(unittest.TestCase):
    """Stock and paxx12: no Wave 7 request, no "wave7" in the status, every command refused before asking."""

    def connect(self, fake):
        self.addCleanup(fake.close)
        fake.routes = {("GET", path): (500, {}) for path in ("/server/print_schedule/status", "/server/u1_health")}
        svc, pub = make_service(self, fake)
        call(self, svc, pub, "connect")
        svc._push_status()
        svc._push_status()
        return svc, pub

    def assert_untouched(self, fake, svc, pub):
        self.assertNotIn("wave7", svc.last_view)
        for cmd, args in (("schedule_status", {}), ("rfid_peek", {"head": 0}), ("night_mode_status", {}),
                          ("chamber_soak", {"target": 40}), ("pause_at_layer", {"enable": True, "layer": 5}),
                          ("ai_status", {}), ("preflight", {}), ("quick_reprint", {}), ("health", {}),
                          ("calibration_summary", {}), ("smart_flow", {"action": "reset", "head": 0})):
            self.assertIn("not supported", call(self, svc, pub, cmd, **args).get("error", ""), cmd)
        self.assertEqual(wave7_requests(fake), [])
        self.assertFalse([s for s in fake.scripts if "SOAK" in s or "PAUSE_AT_LAYER" in s or "SMART_FLOW" in s])

    def test_stock(self):
        fake = fakes.FakePrinter()
        svc, pub = self.connect(fake)
        self.assertIsNone(svc.capabilities)
        self.assert_untouched(fake, svc, pub)
        self.assertFalse([r for r in fake.requests if "capabilities" in r[1]])

    def test_paxx12_capabilities_404(self):
        fake = fakes.FakePrinter(version="2.0.0-paxx12-24", extended=True)
        svc, pub = self.connect(fake)
        self.assertEqual(svc.firmware["fork"], "paxx12")
        self.assertIsNone(svc.capabilities)
        self.assert_untouched(fake, svc, pub)

    def test_bloodf_listing_nothing_new(self):
        fake = fakes.FakePrinter(version="2.1.0", extended=True)
        fake.routes = {("GET", "/firmware-config/api/status"): (200, NESTED_STATUS),
                       ("GET", "/firmware-config/api/capabilities"): (200, {**CAPS, "features": ["camera_controls"]})}
        self.addCleanup(fake.close)
        svc, pub = make_service(self, fake)
        call(self, svc, pub, "connect")
        svc._push_status()
        self.assertEqual(wave7_requests(fake), [])
        self.assertIn("not supported", call(self, svc, pub, "health")["error"])


class Bloodf(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter(version="2.1.0", extended=True)
        self.addCleanup(self.fake.close)
        self.posts = []
        post = lambda answer: lambda q, b: (self.posts.append(b), answer)[1]   # noqa: E731
        self.fake.routes = {
            ("GET", "/firmware-config/api/status"): (200, NESTED_STATUS),
            ("GET", "/firmware-config/api/capabilities"): (200, CAPS),
            ("GET", "/server/print_schedule/status"): (200, {"result": SCHEDULE}),
            ("POST", "/server/print_schedule/set"): post((200, {"result": SCHEDULE})),
            ("POST", "/server/print_schedule/cancel"): post((200, {"result": {"scheduled": False, "state": "cancelled"}})),
            ("GET", "/server/night_mode/status"): (200, {"result": NIGHT}),
            ("POST", "/server/night_mode/toggle"): post((200, {"result": {**NIGHT, "active": True, "manual_override": True}})),
            ("POST", "/server/night_mode/config"): post((200, {"result": NIGHT})),
            ("GET", "/server/u1_health"): (200, {"result": HEALTH}),
            ("POST", "/server/rfid/peek"): post((200, {"result": {"channel": 1, "uid": "04A1B2C3D4E5F6", "chip": "NTAG215",
                                                               "writable": True, "free_bytes": 400,
                                                               "current_openspool": {"VENDOR": "Acme", "MAIN_TYPE": "PLA"}}})),
            ("POST", "/server/rfid/write"): post((200, {"result": {"state": "writing", "progress": 0, "total": 5}})),
            ("GET", "/server/ai_detection/status"): (200, {"result": {"available": True, "lmd_running": True,
                                                                      "config": {"main_enable": 1, "noodle": {"enable": 1}}}}),
            ("POST", "/server/ai_detection/config"): post((200, {"result": {"ok": True}})),
            ("POST", "/server/ai_detection/trigger"): (409, {"error": {"message": "printing"}}),
            ("GET", "/server/print_preflight/last_job"): (200, {"result": {"ok": True, "filename": "a.gcode"}}),
            ("POST", "/server/print_preflight/reprint"): (409, {"error": {"message": "Preflight failed: T1 PLA != PETG"}}),
            ("GET", "/server/calibration/summary"): (200, {"result": {
                "smart_flow": {"e0": {"calibrated": True}}, "input_shaper": {"artifacts": [
                    {"name": "shaper_calibrate_x.png"}, {"name": "../etc/passwd.png"}, {"name": "other.png"}]}}}),
            ("GET", "/server/calibration/artifact"): lambda q, b: (200, {"result": {
                "name": q["name"], "content_type": "image/png", "data_base64": "iVBORw0KGgo="}}),
        }
        self.fake.commands = {**self.fake.commands, "SMART_FLOW_RESET": "", "APA_COIL_RUN_ALL": "", "CHAMBER_SOAK": ""}
        self.svc, self.pub = make_service(self, self.fake)
        call(self, self.svc, self.pub, "connect")

    def cmd(self, command, **args):
        return call(self, self.svc, self.pub, command, **args)

    def test_status_reads_objects_and_polls_on_own_clocks(self):
        self.fake.extra = {"u1_chamber_soak": {"active": True, "stage": "holding", "target_temp": 45, "hold_remaining_s": 300},
                           "u1_pause_at_layer": {"enabled": True, "target_layer": 12}}
        self.svc._push_status()
        w7 = self.svc.last_view["wave7"]
        self.assertEqual((w7["chamber_soak"]["stage"], w7["pause_at_layer"]["target_layer"], w7["quiet_mode"]), ("holding", 12, None))
        self.assertEqual(w7["schedule"]["filename"], "a.gcode")
        self.assertEqual(w7["night_mode"]["start_time"], "22:00")
        self.assertEqual(w7["health_alerts"][0]["code"], "emmc_wear")
        self.assertTrue(any(all(o in r[1] for o in WAVE7_OBJECTS) for r in self.fake.requests if "objects/query" in r[1]))
        polled = len(wave7_requests(self.fake))
        self.svc._push_status()   # too soon for any of the three: not asked again
        self.assertEqual(len([r for r in wave7_requests(self.fake) if "objects/query" not in r[1]]),
                         len([r for r in wave7_requests(self.fake)[:polled] if "objects/query" not in r[1]]))

    def test_listed_endpoint_404_backs_off(self):
        self.fake.routes[("GET", "/server/u1_health")] = (404, {"error": {"message": "not found"}})
        self.svc._push_status()
        self.svc._w7_at.clear()   # each clock due again; the 404 keeps health left alone
        self.svc._push_status()
        self.assertEqual(len([h for h in self.fake.hits if h[1] == "/server/u1_health"]), 1)
        self.assertIn("not supported", self.cmd("health")["error"])

    def test_schedule(self):
        self.assertTrue(self.cmd("schedule_status")["result"]["scheduled"])
        start = time.time() + 3600
        self.assertNotIn("error", self.cmd("schedule_set", filename="a.gcode", start_at=start, preheat_bed_temp=60,
                                           preheat_lead_s=900, extruder_map=[1, 0, 2, 3]))
        self.assertEqual(self.posts[-1], {"filename": "a.gcode", "start_at": start, "preheat_bed_temp": 60.0,
                                          "preheat_lead_s": 900.0, "extruder_map": [1, 0, 2, 3]})
        for bad in ({"filename": "../x.gcode", "start_at": start}, {"filename": "a.gcode", "start_at": time.time() - 5},
                    {"filename": "a.gcode", "start_at": start, "preheat_bed_temp": 200},
                    {"filename": "a.gcode", "start_at": start, "extruder_map": [0, 1]}):
            self.assertIn("error", self.cmd("schedule_set", **bad), bad)
        self.assertEqual(self.cmd("schedule_cancel")["result"]["state"], "cancelled")
        self.assertEqual(self.svc._w7["schedule"]["state"], "cancelled")

    def test_rfid(self):
        peek = self.cmd("rfid_peek", head=1)["result"]
        self.assertEqual((peek["chip"], peek["openspool"]["VENDOR"]), ("NTAG215", "Acme"))
        self.assertEqual(self.posts[-1], {"channel": 1})
        tag = {"uid": "04:A1:B2:C3:D4:E5:F6", "type": "PLA", "color_hex": "#ff0000", "brand": "", "min_temp": 190,
               "max_temp": None, "overwrite": True}
        self.assertEqual(self.cmd("rfid_write", head=1, payload=tag)["result"]["state"], "writing")
        self.assertEqual(self.posts[-1], {"channel": 1, "uid": "04A1B2C3D4E5F6", "type": "PLA", "color_hex": "FF0000",
                                          "min_temp": 190, "overwrite": True})
        for bad in ({**tag, "uid": "123"}, {**tag, "color_hex": "red"}, {**tag, "max_temp": 900}, {**tag, "x": 1},
                    {**tag, "additional_color_hexes": ["FF0000"] * 5}):
            self.assertIn("error", self.cmd("rfid_write", head=1, payload=bad), bad)
        self.assertIn("error", self.cmd("rfid_peek", head=4))
        self.fake.state = "printing"
        self.assertIn("busy", self.cmd("rfid_write", head=1, payload=tag)["error"])

    def test_soak_pause_quiet(self):
        self.assertTrue(self.cmd("chamber_soak", target=45, hold=600, bed_temp=100, inner_fan=0.5)["result"])
        self.assertIn("CHAMBER_SOAK TARGET=45 HOLD=600 BED_TEMP=100 INNER_FAN=0.50", self.fake.scripts)
        self.assertIn("error", self.cmd("chamber_soak", target=90))
        self.assertTrue(self.cmd("pause_at_layer", enable=True, layer=12)["result"])
        self.assertTrue(self.cmd("pause_at_layer", enable=False)["result"])
        self.assertEqual(self.fake.scripts[-2:], ["SET_PAUSE_AT_LAYER ENABLE=1 LAYER=12", "SET_PAUSE_AT_LAYER ENABLE=0"])
        self.fake.state = "printing"
        self.assertIn("busy", self.cmd("chamber_soak", target=45)["error"])
        self.assertTrue(self.cmd("chamber_soak_cancel")["result"])

    def test_night_mode(self):
        self.assertTrue(self.cmd("night_mode_toggle", enable=True)["result"]["manual_override"])
        self.assertEqual(self.posts[-1], {"enable": True})
        self.cmd("night_mode_toggle", clear_override=True)
        self.assertEqual(self.posts[-1], {"clear_override": True})
        self.assertNotIn("error", self.cmd("night_mode_config", cfg={"start_time": "23:30", "backlight_pct": 20, "velocity": 80}))
        for bad in ({"start_time": "25:00"}, {"backlight_pct": 150}, {"velocity": 0}, {"rm": 1}, {}):
            self.assertIn("error", self.cmd("night_mode_config", cfg=bad), bad)

    def test_ai(self):
        self.assertTrue(self.cmd("ai_status")["result"]["noodle"]["enable"])
        self.assertNotIn("error", self.cmd("ai_config", cfg={"noodle_enable": False, "noodle_sensitivity": "high"}))
        self.assertEqual(self.posts[-1], {"noodle_enable": 0, "noodle_sensitivity": "high"})
        self.assertIn("error", self.cmd("ai_config", cfg={"noodle_sensitivity": "max"}))
        self.assertIn("busy", self.cmd("ai_trigger", kind="bed")["error"])
        self.assertIn("error", self.cmd("ai_trigger", kind="rm"))

    def test_preflight_and_reprint_409(self):
        self.assertTrue(self.cmd("preflight")["result"]["ok"])
        r = self.cmd("quick_reprint")["result"]
        self.assertEqual((r["started"], r["reason"]), (False, "mismatch"))
        self.fake.routes[("POST", "/server/print_preflight/reprint")] = (409, {"error": {"message": "Cannot reprint while printer is printing"}})
        self.assertEqual(self.cmd("quick_reprint")["result"]["reason"], "busy")
        self.fake.routes[("POST", "/server/print_preflight/reprint")] = lambda q, b: (
            200, {"result": {"started": True, "preflight": {"ok": False, "filename": b["filename"]}}})
        r = self.cmd("quick_reprint", filename="a.gcode", force=True)["result"]
        self.assertEqual((r["started"], r["filename"]), (True, "a.gcode"))
        self.fake.routes[("POST", "/server/print_preflight/reprint")] = (403, {"error": {"message": "disabled"}})
        self.assertIn("disabled", self.cmd("quick_reprint")["error"])

    def test_health_and_calibration(self):
        self.assertEqual(self.cmd("health")["result"]["alerts"][0]["severity"], "warning")
        cal = self.cmd("calibration_summary")["result"]
        self.assertEqual([a["name"] for a in cal["input_shaper"]["artifacts"]], ["shaper_calibrate_x.png"])
        self.assertEqual(cal["macros"], {"smart_flow": True, "apa": True, "phase": False})
        self.assertEqual(self.cmd("calibration_artifact", name="shaper_calibrate_x.png")["result"]["png"], "iVBORw0KGgo=")
        for bad in ("../x.png", "other.png", "resonances_x.csv"):
            self.assertIn("error", self.cmd("calibration_artifact", name=bad), bad)
        self.assertTrue(self.cmd("smart_flow", action="reset", head=2)["result"])
        self.assertIn("SMART_FLOW_RESET EXTRUDER=2", self.fake.scripts)
        self.assertTrue(self.cmd("calibration_macro", kind="apa", head=0, temp=220)["result"])
        self.assertIn("APA_COIL_RUN_ALL EXTRUDER=0 TEMP=220", self.fake.scripts)
        self.assertIn("error", self.cmd("calibration_macro", kind="apa", head=0, temp=999))


class SchedulePlan(unittest.TestCase):
    def test_plan_line_round_trip(self):
        script = "SET_PRINT_EXTRUDER_MAP\nSET_PRINT_PREFERENCES BED_LEVEL=1 FLOW_CALIBRATE=0"
        planned = wave7_ops.plan(2e9, {0: 2}, script, {"preheat_bed_temp": 60, "preheat_lead_s": 600})
        self.assertEqual(planned, {"start_at": 2e9, "extruder_map": [2, 1, 2, 3],
                                   "preferences": {"BED_LEVEL": "1", "FLOW_CALIBRATE": "0"},
                                   "preheat_bed_temp": 60, "preheat_lead_s": 600})
        lines = ["G1 X1", wave7_ops.schedule_line(planned), "; bridge route"]
        self.assertEqual(wave7_ops.read_schedule_line(lines), planned)
        self.assertIsNone(wave7_ops.read_schedule_line(["G1", wave7_ops.SCHEDULE_LINE + "{bad"]))
        self.assertIsNone(wave7_ops.read_schedule_line(["G1"]))

    def test_arm_says_gone_on_404(self):
        gone = wave7_ops.PrinterError("not found")
        gone.status = 404
        client = mock.Mock()
        client.request.side_effect = gone
        with self.assertRaises(wave7_ops.PrinterError) as cm:
            wave7_ops.arm(client, "a.gcode", {"start_at": time.time() + 60})
        self.assertIn("no longer keeps a scheduled start", str(cm.exception))

    def test_arm_past_start_says_so_and_asks_nothing(self):
        client = mock.Mock()
        with self.assertRaises(wave7_ops.PrinterError) as cm:
            wave7_ops.arm(client, "a.gcode", {"start_at": time.time() - 60})
        self.assertIn("scheduled start time has passed", str(cm.exception))
        self.assertIn("nothing was started", str(cm.exception))
        self.assertEqual(client.mock_calls, [])

    def test_schedules_itself_only_for_the_followed_listed_printer(self):
        svc = mock.Mock(lock=mock.MagicMock(), target=mock.Mock(host="10.0.0.2"), capabilities=CAPS, client=mock.Mock(remote=False))
        same = lambda a, b: a == b   # noqa: E731
        self.assertTrue(wave7_ops.schedules_itself(svc, "10.0.0.2", same))
        self.assertFalse(wave7_ops.schedules_itself(svc, "10.0.0.3", same))
        self.assertFalse(wave7_ops.schedules_itself(None, "10.0.0.2", same))
        svc.capabilities = None   # stock, paxx12
        self.assertFalse(wave7_ops.schedules_itself(svc, "10.0.0.2", same))


class SchedulingPrinter(guard.Printer):
    def __init__(self):
        super().__init__()
        self.requests = []

    def request(self, method, path, params=None, json_body=None, timeout=None):
        self.requests.append((method, path, json_body))
        return {"scheduled": True, "state": "waiting", "filename": json_body["filename"], "start_at": json_body["start_at"]}


class AgentRoute(guard.Base):
    """The printer-agent route: a printer that keeps the start itself gets no G4 wait, and is armed instead of started."""
    run_route = guard.RunJobRoute.run_route

    def setUp(self):
        super().setUp()
        self.work = os.path.join(self.tmp, "work")
        os.mkdir(self.work)

    def test_armed_not_started_and_no_wait(self):
        printer = SchedulingPrinter()
        self.answer["schedule"] = {"mode": "delay", "delay_s": 3600, "preheat": {"bed": 60, "lead_min": 15}}
        with mock.patch.object(wave7_ops, "schedules_itself", lambda *a: True):
            self.assertIsNone(self.run_route(printer)[1])
        self.assertFalse(gcode.has_schedule(printer.uploaded))
        self.assertNotIn("print_start", printer.calls)
        method, path, body = printer.requests[-1]
        self.assertEqual((method, path, body["preheat_bed_temp"], body["preheat_lead_s"]), ("POST", "/server/print_schedule/set", 60.0, 900.0))
        self.assertAlmostEqual(body["start_at"], time.time() + 3600, delta=30)

    def test_stock_keeps_the_g4_wait(self):
        printer = SchedulingPrinter()
        self.answer["schedule"] = {"mode": "delay", "delay_s": 90}
        self.assertIsNone(self.run_route(printer)[1])
        self.assertTrue(gcode.has_schedule(printer.uploaded))
        self.assertIn("print_start", printer.calls)
        self.assertEqual(printer.requests, [])


class ResendScheduled(unittest.TestCase):
    """A G-code armed on the printer (its schedule line, no G4 wait) is one-shot too: a second Print refuses it."""
    setUp = nt.SetupTargetTests.setUp
    run_setup = nt.SetupTargetTests.run_setup

    def test_resend_of_a_printer_scheduled_gcode_is_refused(self):
        planned = wave7_ops.plan(time.time() - 60, {}, "")
        data = SAMPLE + "\n" + wave7_ops.schedule_line(planned) + "\n" + self.p.agent.SETUP_DONE + "\n"
        result = self.run_setup(data)
        self.assertEqual(result.status, "failure")
        self.assertIn("already holds a scheduled start", result.message)
        self.client.gcode.assert_not_called()


class Helpers(unittest.TestCase):
    def test_artifact_and_filename(self):
        self.assertTrue(wave7.artifact_name("resonances_x_20250101.csv"))
        self.assertFalse(wave7.artifact_name("x.png", False))
        for bad in ("", "/a.gcode", "a/../../b.gcode", "a\n.gcode", None):
            with self.assertRaises(ValueError, msg=bad):
                wave7.valid_filename(bad)
        self.assertEqual(wave7.valid_filename("sub/a.gcode"), "sub/a.gcode")

    def test_features_none_for_cloud(self):
        self.assertEqual(wave7.features(CAPS, mock.Mock(remote=True)), [])
        self.assertEqual(wave7.klipper_objects(None), {})

    def test_runtime_empty_object_is_none(self):
        """A listed feature whose Klipper module is not loaded answers {}: no such object, None as documented."""
        out = wave7.runtime({"u1_chamber_soak": {}, "u1_quiet_mode": {"enabled": True}}, CAPS)
        self.assertIsNone(out["chamber_soak"])
        self.assertIsNone(out["pause_at_layer"])
        self.assertEqual(out["quiet_mode"], {"enabled": True})


if __name__ == "__main__":
    unittest.main()
