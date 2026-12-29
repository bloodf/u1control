"""The u1control printer agent: status push, Device tab commands, and Print / Send from OrcaSlicer's dialog.
Fakes only (FakePrinter on 127.0.0.1); nothing here talks to a real U1."""

import json
import re
import os
import socket
import pathlib
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import agent  # noqa: E402
import spooler_bridge as sb  # noqa: E402
import fakes  # noqa: E402
import u1  # noqa: E402
from moonraker import Moonraker, UploadCancelled  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402

OPTIONS = {"purifier": "auto"}


def heads():
    return u1.describe_toolheads(fakes.task_config())


def view(**kw):
    return {"state": "standby", "machine_state": "IDLE", "heads": heads(), "progress": 0.25, "print_duration": 600,
            "extruders": [{"temp": 200, "target": 210, "active": True}], "bed": {"temp": 60, "target": 60},
            "fan": 0.5, "filename": "a.gcode", "layer": 3, "total_layers": 10, "light": True, **kw}


class AppliedPreferencesTests(unittest.TestCase):
    def applied(self, **task):
        return agent.applied(u1.summarize({"print_task_config": {"extruder_map_table": [1, 0, 2, 3], **task}}),
                             {0: 1, 1: 0}, self.prefs)

    def test_used_extruders_must_match_the_map_when_reported(self):
        self.prefs = {}
        self.assertTrue(self.applied())   # older firmware
        for bits in ([True, True, False, False], [1, 1, 0, 0]):
            self.assertTrue(self.applied(extruders_used=bits))
        for bits in ([0, 0, 0, 1], [1, 1], [1, 1, 0, 2], [1, 1, 0, "0"], None):
            self.assertFalse(self.applied(extruders_used=bits), bits)

    def test_unload_requires_the_exact_four_reported_heads(self):
        self.prefs = {"unload_when_done": True}
        for bits in ([True, True, False, False], [1, 1, 0, 0]):
            self.assertTrue(self.applied(end_unload_filament=bits))
        for bits in ([0, 0, 0, 1], [1, 1], [1, 1, 0, 0, 0], [1, 1, 0, 2], [1, 1, 0, "0"], None):
            self.assertFalse(self.applied(end_unload_filament=bits), bits)
        self.prefs["unload_when_done"] = False
        self.assertTrue(self.applied(end_unload_filament=[0] * 4))
        self.assertFalse(self.applied(end_unload_filament=[]))
        self.assertFalse(self.applied())

    def test_flow_requires_only_the_values_sent(self):
        self.prefs = {"flow_calibrate": True, "flow_calibrate_heads": []}
        self.assertTrue(self.applied(flow_calibrate=False, flow_calib_extruders=[1] * 4))
        self.assertFalse(self.applied(flow_calibrate=True, flow_calib_extruders=[]))
        self.assertFalse(self.applied(flow_calibrate=None, flow_calib_extruders=[0] * 4))
        self.prefs["flow_calibrate_heads"] = [0, 1]
        self.assertTrue(self.applied(flow_calibrate=True, flow_calib_extruders=[1, 1, 0, 0]))
        for bits in ([0, 0, 1, 1], [1, 1], [1, 1, 0, 0, 0], [2, 1, 0, 0], None):
            self.assertFalse(self.applied(flow_calibrate=True, flow_calib_extruders=bits), bits)


class PushTests(unittest.TestCase):
    def test_print_dialog_flags(self):
        p = agent.push_status(view())["print"]
        self.assertEqual(p["support_bed_leveling"], 1)
        self.assertIs(p["support_flow_calibration"], True)
        self.assertIs(p["support_timelapse"], True)
        self.assertIs(p["sdcard"], True)
        self.assertEqual(p["home_flag"] >> 8 & 3, agent.HAS_SDCARD_NORMAL)
        self.assertTrue(p["home_flag"] >> 16 & 1)   # PA calibration: keeps the dialog's Flow calibration box
        self.assertEqual((p["nozzle_temp_range"], p["bed_temp_range"]), ([0, u1.HOTEND_MAX], [0, u1.BED_MAX]))
        self.assertEqual(p["gcode_state"], "IDLE")

    def test_every_push_names_the_u1_model_for_orcaslicer_251(self):
        """OrcaSlicer 2.5.1 makes the device of a print_host preset with printer_type = "Snapmaker U1" (the preset's
        printer_model) and asks for discovery before the printer is connected, so the ssdp dev_type never fixes it:
        each push carries the model_id the dialogs compare with the preset's (DeviceManager.cpp: print.printer_type)."""
        p = agent.push_status(view())["print"]
        self.assertEqual((p["command"], p["msg"]), ("push_status", 0))   # a full push: parse_json reads printer_type
        self.assertEqual(p["printer_type"], "797581801")                  # resources/profiles/Snapmaker/machine/Snapmaker U1.json
        self.assertIsInstance(p["printer_type"], str)

    def test_toolheads_are_one_named_four_tray_unit_as_251_parses_it(self):
        """DevFilaSystemParser::ParseV1_0 reads print.ams.ams[] (an array directly under print.ams reads as no unit:
        0.15.2's Device tab showed only "Ext"), tray ids 0..3, tray_exist_bits in hex, multicolour in cols."""
        heads_ = heads()
        heads_[3] = {**heads_[3], "colours": ["#FF0000", "#00FF00"]}
        ams = agent.push_status(view(heads=heads_))["print"]["ams"]
        unit = ams["ams"][0]
        self.assertEqual((unit["id"], unit["info"], unit["display_name"]), ("0", "0002", "U1"))
        self.assertEqual([t["id"] for t in unit["tray"]], ["0", "1", "2", "3"])
        self.assertEqual(ams["ams_exist_bits"], "1")
        self.assertEqual(int(ams["tray_exist_bits"], 16), sum(1 << h["index"] for h in heads_ if h.get("loaded")))
        self.assertEqual(unit["tray"][3]["cols"], ["FF0000FF", "00FF00FF"])
        self.assertEqual(unit["tray"][3]["ctype"], 1)
        self.assertEqual(unit["tray"][2]["tray_slot_placeholder"], "1")   # empty toolhead: a slot, no filament

    def test_thumbnail_url_is_the_largest_beside_the_file(self):
        meta = {"thumbnails": [{"width": 32, "height": 32, "relative_path": ".thumbs/a-32x32.png"},
                               {"width": 300, "height": 300, "relative_path": ".thumbs/a-300x300.png"}]}
        self.assertEqual(agent.thumbnail_url(meta, "jobs/a b.gcode", "http://u1:7125/"),
                         "http://u1:7125/server/files/gcodes/jobs/.thumbs/a-300x300.png")
        self.assertEqual(agent.thumbnail_url(meta, "a.gcode", "http://u1"), "http://u1/server/files/gcodes/.thumbs/a-300x300.png")
        for bad in ({}, {"thumbnails": None}, {"thumbnails": [{"relative_path": "../x.png"}]}, None):
            self.assertEqual(agent.thumbnail_url(bad, "a.gcode", "http://u1"), "")
        self.assertEqual(agent.thumbnail_url(meta, "", "http://u1"), "")
        self.assertEqual(agent.push_status(view())["print"]["thumbnail_url"], "")
        self.assertEqual(agent.push_status(view(), thumbnail="http://u1/t.png")["print"]["thumbnail_url"], "http://u1/t.png")

    def test_tray_ids_prefer_the_linked_spools_preset_then_generic_by_material(self):
        block = agent.push_status(view(), lambda h: {1: "SPL00000000AB"}.get(h["index"], ""))["print"]
        self.assertEqual([t["tray_info_idx"] for t in block["ams"]["ams"][0]["tray"]],
                         ["OFhmxnYw", "SPL00000000AB", "", "OFmY0l6t"])   # Snapmaker PLA Basic, Spooler's, empty, Generic PLA Matte

    def test_a_snapmaker_spool_gets_snapmakers_own_preset(self):
        """A Snapmaker spool read from its tag loads Snapmaker's own U1 preset (PLA SnapSpeed), not Generic PLA High
        Speed; another vendor, or a sub-type Snapmaker has no U1 preset for, keeps the Generic one."""
        heads = [{"index": 0, "loaded": True, "vendor": "Snapmaker", "type": "PLA", "sub_type": "SnapSpeed", "colour": "#F4C032"},
                 {"index": 1, "loaded": True, "vendor": "Sunlu", "type": "PLA", "sub_type": "SnapSpeed", "colour": "#000DFF"},
                 {"index": 2, "loaded": True, "vendor": "snapmaker", "type": "PETG", "sub_type": "", "colour": "#FFFFFF"},
                 {"index": 3, "loaded": True, "vendor": "Snapmaker", "type": "PLA", "sub_type": "Unheard", "colour": "#FFFFFF"}]
        trays = agent.ams_block(heads, lambda h: "")["ams"]["ams"][0]["tray"]
        self.assertEqual([t["tray_info_idx"] for t in trays],
                         ["OFwhLMs4", agent.generic_filament_id("PLA HIGH SPEED"), "OF4WB37S", "OFDSrzZ8"])
        trays = agent.ams_block(heads, lambda h: "SPL00000000AB")["ams"]["ams"][0]["tray"]
        self.assertEqual({t["tray_info_idx"] for t in trays}, {"SPL00000000AB"})   # a linked preset still comes first

    def test_generic_id_by_the_real_material(self):
        self.assertEqual(agent.generic_filament_id("PETG"), "OFYPdQJh")
        self.assertEqual(agent.material_family("PLA WOOD"), "PLA")   # not in the table: by word
        self.assertEqual(agent.material_family("PETG-CF"), "PETG")
        self.assertEqual(agent.material_family("PLA-CF MATTE"), "PLA-CF")   # longest family
        self.assertEqual(agent.generic_filament_id("WEIRD"), "")
        self.assertTrue(set(agent.FILAMENT_FAMILIES.values()) <= set(agent.GENERIC_IDS))   # an id for every family

    def test_four_toolheads_are_one_four_tray_unit(self):
        block = agent.push_status(view())["print"]["ams"]   # print.ams.ams, as DevFilaSystemParser reads it
        self.assertEqual(block["ams_exist_bits"], "1")
        self.assertEqual(block["tray_exist_bits"], "B")   # heads 1, 2 and 4 loaded; 3 empty
        unit, = block["ams"]
        self.assertEqual(unit["id"], "0")
        trays = unit["tray"]
        self.assertEqual([t["id"] for t in trays], ["0", "1", "2", "3"])
        self.assertEqual((trays[0]["tray_type"], trays[0]["tray_color"], trays[0]["tray_info_idx"]), ("PLA", "FF0000FF", "OFhmxnYw"))   # Snapmaker PLA Basic
        self.assertEqual(trays[1]["tray_type"], "PETG")
        self.assertEqual(trays[2]["tray_slot_placeholder"], "1")
        self.assertEqual(trays[3]["tray_type"], "PLA")
        self.assertEqual(trays[3]["tray_color"], "000000FF")

    def test_toolheads_reach_orcaslicers_filament_parser(self):
        """Regression: with print.ams a flat list, OrcaSlicer took the pushes but found no trays, so Sync said "no
        filament system ... was found on it" (Plater.cpp NO_FILAMENT_SYSTEM: pushes seen, filament_ams_list empty)
        and the Device tab showed one external spool. DM parse_json calls DevFilaSystemParser::ParseV1_0 when print
        has "ams"; it reads only jj["ams"]["ams"] (an object's key: nlohmann contains() is false on a list) and the
        bits as hex strings beside it (DevFilaSystem.cpp:389-401). Replayed here on the JSON text the agent sends."""
        jj = json.loads(json.dumps(agent.push_status(view())))["print"]
        self.assertIsInstance(jj["ams"], dict)
        self.assertIn("ams", jj["ams"])
        self.assertEqual(int(jj["ams"]["ams_exist_bits"], 16), 0b1)       # one unit
        self.assertEqual(int(jj["ams"]["tray_exist_bits"], 16), 0b1011)   # T1, T2, T4 loaded
        unit, = jj["ams"]["ams"]
        self.assertEqual(len(unit["tray"]), u1.TOOLHEADS)
        self.assertNotIn("ams_exist_bits", jj)                              # not beside print.ams, where it is ignored

    def test_state_progress_and_light(self):
        p = agent.push_status(view(state="printing"))["print"]
        self.assertEqual((p["gcode_state"], p["mc_percent"], p["mc_remaining_time"]), ("RUNNING", 25, 30))
        self.assertEqual((p["layer_num"], p["total_layer_num"], p["fan_gear"]), (3, 10, 128))
        p = agent.push_status(view(aux_fan=0.2))["print"]   # DevFan ParseV1_0: aux fan (big_fan1) in the second byte
        self.assertEqual((p["fan_gear"] & 0xFF, p["fan_gear"] >> 8 & 0xFF, p["fan_gear"] >> 16), (128, 51, 0))
        self.assertIs(p["support_aux_fan"], True)            # DevFan ParseV2_0: the fan pop-up offers it
        self.assertEqual(p["lights_report"], [{"node": "chamber_light", "mode": "on"}])
        self.assertEqual(agent.push_status(view(state="complete"))["print"]["gcode_state"], "FINISH")

    def test_loading_or_calibrating_is_not_idle(self):
        self.assertEqual(agent.push_status(view(machine_state="AUTO_LOAD"))["print"]["gcode_state"], "PREPARE")

    def test_tray_type(self):
        self.assertEqual(agent.tray_type("PLA", "Basic"), "PLA")
        self.assertEqual(agent.tray_type("pla", "SnapSpeed"), "PLA")
        self.assertEqual(agent.tray_type("PETG", "CF"), "PETG-CF")
        self.assertEqual(agent.tray_type("", ""), "PLA")

    def test_finish_sub_types_keep_the_base_material_for_sync(self):
        for sub in ("SnapSpeed", "HS", "High Speed", "Matte", "Silk", "Wood", "Marble", "Basic", "NONE"):
            with self.subTest(sub=sub):
                self.assertEqual(agent.tray_type("PLA", sub), "PLA")
        for kind in ("PLA HIGH SPEED", "PLA-HS", "PLA HS", "PLA MATTE", "PLA SILK", "PLA-SILK", "PLA WOOD"):
            with self.subTest(kind=kind):
                self.assertEqual(agent.tray_type(kind), "PLA")

    def test_fibre_sub_types_stay_distinct_without_repeating_the_suffix(self):
        for kind, sub, want in (("PLA", "CF", "PLA-CF"), ("PETG", "GF", "PETG-GF"),
                                ("PA12", "CF10", "PA12-CF"), ("PPS", "GF20", "PPS-GF"),
                                ("PA12-CF", "CF10", "PA12-CF"), ("PLA-CF", "CF", "PLA-CF"),
                                ("PETG-GF", "GF30", "PETG-GF")):
            with self.subTest(kind=kind, sub=sub):
                self.assertEqual(agent.tray_type(kind, sub), want)
        for kind in ("PLA-CF", "PETG", "ABS", "TPU", "UNKNOWN"):
            with self.subTest(kind=kind):
                self.assertEqual(agent.tray_type(kind, "Matte"), kind)

    def test_sync_keeps_variant_presets_and_spooler_ids_with_a_base_tray_type(self):
        for kind, sub, family in (("PLA", "SnapSpeed", "PLA High Speed"), ("PLA", "HS", "PLA High Speed"),
                                  ("PLA", "Matte", "PLA Matte"), ("PLA", "Silk", "PLA Silk"),
                                  ("PLA", "Wood", "PLA"), ("PLA HIGH SPEED", "", "PLA High Speed"),
                                  ("PLA-HS", "", "PLA High Speed"), ("PLA MATTE", "", "PLA Matte"),
                                  ("PLA SILK", "", "PLA Silk"), ("PLA WOOD", "", "PLA"),
                                  ("", "", "PLA"), ("   ", "", "PLA")):
            with self.subTest(kind=kind, sub=sub):
                head = {"index": 1, "loaded": True, "vendor": "Generic", "type": kind,
                        "sub_type": sub, "colour": "#123456"}
                original = dict(head)
                tray = agent.ams_block([head])["ams"]["ams"][0]["tray"][0]
                self.assertEqual((tray["id"], tray["tray_type"], tray["tray_color"]), ("1", "PLA", "123456FF"))
                self.assertEqual(tray["tray_info_idx"], agent.GENERIC_IDS[family])
                tray = agent.ams_block([head], lambda h: "SPL00000000AB")["ams"]["ams"][0]["tray"][0]
                self.assertEqual((tray["tray_type"], tray["tray_info_idx"]), ("PLA", "SPL00000000AB"))
                self.assertEqual(head, original)   # the page and preset matcher still see the original sub-type


class CommandTests(unittest.TestCase):
    def kind(self, msg):
        return agent.parse_command(json.dumps(msg))

    def test_kinds(self):
        self.assertEqual(self.kind({"info": {"command": "get_version"}})["kind"], "get_version")
        self.assertEqual(self.kind({"pushing": {"command": "start"}})["kind"], "pushall")
        self.assertEqual(self.kind({"print": {"command": "pause", "sequence_id": "4"}}), {"kind": "pause", "seq": "4"})
        self.assertEqual(self.kind({"system": {"command": "ledctrl", "led_node": "chamber_light", "led_mode": "off"}}),
                         {"kind": "set_light", "on": False, "seq": ""})
        self.assertEqual(self.kind({"print": {"command": "gcode_line", "param": "M104 S200\n"}})["script"], "M104 S200\n")

    def test_device_tab_home_heater_and_fan_lines_are_guarded(self):
        idle, printing = view(), view(state="printing")
        self.assertEqual(agent.guarded_line("G28 \n"), [("G28", "G28", {})])
        self.assertEqual(agent.guarded_line("m140 s60 ; warm"), [("m140 s60 ; warm", "M140", {"S": 60.0})])
        self.assertEqual(agent.guarded_line("M117 hi"), [])          # anything else runs as given
        self.assertEqual(agent.guarded_line("G91 \nG1 X10 F3000\nG90 \n"), [])
        for script in ("G28\nM104 S900", "M104 S900\nM104 S200", "M117 x\nM140 S500"):   # every line is checked
            self.assertIn("out of range", agent.line_refusal(script, idle), script)
        self.assertIn("busy", agent.line_refusal("M117 x\nG28", printing))
        self.assertIsNone(agent.line_refusal("M117 x", printing))
        for line in ("G28 \n", "G28 X\n", "M140 S60\n", "M104 S200\n", "M104 T3 S200", "M106 P1 S255 \n", "M140 S0"):
            self.assertIsNone(agent.line_refusal(line, idle), line)
        for line in ("G28 \n", "G28 X\n", "M106 P1 S128 \n", "M106 P2 S0", "M109 S200", "M140 S60\nG28"):
            self.assertIn("busy", agent.line_refusal(line, printing), line)
            self.assertIn("busy", agent.line_refusal(line, view(state="paused")), line)
        for line in ("M140 S60\n", "M104 S200\n", "M104 T2 S0"):   # heater targets, as the dashboard's temperatures
            self.assertIsNone(agent.line_refusal(line, printing), line)
            self.assertIsNone(agent.line_refusal(line, view(state="paused")), line)
        for line in ("M140 S%d" % (u1.BED_MAX + 1), "M104 S%d" % (u1.HOTEND_MAX + 1), "M104 T4 S200"):
            self.assertIsNotNone(agent.line_refusal(line, printing), line)   # the limits hold while printing too
        self.assertIn("busy", agent.line_refusal("G28", view(machine_state="AUTO_LOAD")))
        for line, top in (("M140 S%d" % (u1.BED_MAX + 1), u1.BED_MAX), ("M104 S%d" % (u1.HOTEND_MAX + 1), u1.HOTEND_MAX),
                          ("M104 S-5", u1.HOTEND_MAX), ("M140", u1.BED_MAX), ("M140 Sabc", u1.BED_MAX), ("M106 S256", 255)):
            self.assertEqual(agent.line_refusal(line, idle), "%s out of range (0 to %d)" % (line, top))
        for line, top in (("M109 S%d" % (u1.HOTEND_MAX + 1), u1.HOTEND_MAX), ("M190 S%d" % (u1.BED_MAX + 1), u1.BED_MAX)):
            self.assertEqual(agent.line_refusal(line, idle), "%s out of range (0 to %d)" % (line, top))   # wait forms
        self.assertIn("busy", agent.line_refusal("M109 S200", printing))
        self.assertEqual(agent.line_refusal("M109 T4 S200", idle), "bad toolhead")
        for line in ("M104 T4 S200", "M104 T-1 S200", "M104 T1.5 S200", "M104 T S200"):
            self.assertEqual(agent.line_refusal(line, idle), "bad toolhead", line)

    def test_device_tab_fans_become_the_u1s_fan_lines(self):
        """DevFan command_control_fan sends M106 P<FanType> S<0..255>. The U1's firmware knows only P2 (fan.py
        aux_cool_fan_id: cavity_fan), so P1 runs as the dashboard's part fan line; P3 (chamber) is refused."""
        idle = view()
        self.assertEqual(agent.device_script("M106 P1 S255 \n"), u1.fan_command("part", 100))
        self.assertEqual(agent.device_script("M106 P1 S128"), "M106 S128")
        self.assertEqual(agent.device_script("M106 P2 S51 \n"), u1.fan_command("aux", 20))
        self.assertEqual(agent.device_script("M106 P2 S0"), "SET_FAN_SPEED FAN=cavity_fan SPEED=0.00")
        for line in ("M140 S60\n", "G28 \n", "M106 S100", "M117 hi"):
            self.assertEqual(agent.device_script(line), line)             # anything else is sent exactly as given
        for line in ("M106 P3 S255 \n", "M106 P0 S10", "M106 P1.5 S10", "M106 P S10"):
            self.assertEqual(agent.line_refusal(line, idle), "the U1 has no such fan (%s)" % " ".join(line.split()))
        self.assertIsNone(agent.line_refusal("M106 P2 S255", idle))

    def test_camera_is_moonrakers_first_enabled_webcam(self):
        base = "http://10.0.0.2:7125"
        cams = {"webcams": [{"enabled": False, "snapshot_url": "/off.jpg"}, {"name": "c", "snapshot_url": "/webcam/?action=snapshot"}]}
        self.assertEqual(agent.camera_source(cams, base), ("HTTP_SNAPSHOT", base + "/webcam/?action=snapshot"))
        self.assertEqual(agent.camera_source({"webcams": [{"snapshot_url": "http://cam/s.jpg"}]}, base),
                         ("HTTP_SNAPSHOT", "http://cam/s.jpg"))
        mjpeg = {"webcams": [{"service": "mjpegstreamer-adaptive", "stream_url": "/webcam/?action=stream",
                              "snapshot_url": "/webcam/?action=snapshot"}]}
        self.assertEqual(agent.camera_source(mjpeg, base), ("HTTP", base + "/webcam/?action=stream"))   # a stream plays
        webrtc = {"webcams": [{"service": "webrtc-camerastreamer", "stream_url": "/webcam/webrtc", "snapshot_url": "/s.jpg"}]}
        self.assertEqual(agent.camera_source(webrtc, base), ("HTTP_SNAPSHOT", base + "/s.jpg"))   # OrcaSlicer can't play it
        for folder in ("/webcam/", "/webcam2/", "https://u1.example.com/webcam/"):   # the Extended Firmware's MJPEG beside it
            webrtc = {"webcams": [{"service": "webrtc-camerastreamer", "stream_url": folder + "webrtc",
                                   "snapshot_url": folder + "snapshot.jpg"}]}
            whole = folder if "://" in folder else base + folder
            self.assertEqual(agent.camera_source(webrtc, base), ("HTTPS" if "https" in folder else "HTTP", whole + "stream.mjpg"))
        self.assertEqual(agent.camera_source({"webcams": [{"stream_url": "rtsp://10.0.0.2/live"}]}, base),
                         ("RTSP", "rtsp://10.0.0.2/live"))

    def test_without_a_webcam_the_camera_is_the_stock_picture(self):
        base = "http://10.0.0.2:7125"
        for none in (None, [], {"webcams": None}, {"webcams": []}, {"webcams": [{"snapshot_url": ""}, "x"]}):
            self.assertEqual(agent.camera_source(none, base), ("HTTP_SNAPSHOT", base + agent.STOCK_CAMERA))

    def test_stock_picture_kept_current_only_while_shown(self):
        self.assertTrue(agent.monitor_due(100.0, 99.0, None))            # shown, never asked
        self.assertFalse(agent.monitor_due(100.0, 99.0, 80.0))           # asked 20 s ago
        self.assertTrue(agent.monitor_due(100.0, 99.0, 50.0))            # asked 50 s ago: before the U1 stops
        self.assertFalse(agent.monitor_due(100.0, 80.0, None))           # not shown for 20 s
        self.assertFalse(agent.monitor_due(100.0, None, None))           # never shown

    def test_speed_level_and_m220(self):
        self.assertEqual([agent.speed_level(f) for f in (0.5, 1.0, 1.24, 1.66, 1.3, None)], [1, 2, 3, 4, 3, 2])
        self.assertEqual(agent.push_status(view(speed_factor=1.66))["print"]["spd_lvl"], 4)
        for lvl, pct in ((1, 50), (2, 100), (3, 124), (4, 166)):
            cmd = self.kind({"print": {"command": "print_speed", "param": str(lvl), "sequence_id": "9"}})
            self.assertEqual((cmd["kind"], cmd["script"], cmd["seq"]), ("gcode", "M220 S%d" % pct, "9"))
        self.assertEqual(self.kind({"print": {"command": "print_speed", "param": "5"}})["kind"], "unsupported")

    def test_chamber_temperature_shown_when_reported(self):
        p = agent.push_status(view(chamber=31.5))["print"]
        self.assertEqual((p["chamber_temper"], p["support_chamber_temp_display"]), (31.5, True))
        self.assertNotIn("chamber_temper", agent.push_status(view(chamber=None))["print"])

    def test_unsupported_and_invalid(self):
        self.assertEqual(self.kind({"print": {"command": "calibration"}})["kind"], "unsupported")
        self.assertEqual(self.kind({"print": {"command": "gcode_line", "param": "  "}})["kind"], "unsupported")
        self.assertEqual(agent.parse_command("not json")["kind"], "invalid")
        self.assertEqual(agent.parse_command("[1]")["kind"], "invalid")


class JobPartsTests(unittest.TestCase):
    FILS = [{"index": 0, "type": "PLA", "colour": "#FF0000"}, {"index": 1, "type": "PETG", "colour": "#FFFFFF"}]

    def test_mapping_from_dialog_trays(self):
        self.assertEqual(agent.job_mapping("[3, 1]", self.FILS, heads()), {0: 3, 1: 1})
        self.assertEqual(agent.job_mapping([3, 1], self.FILS, heads()), {0: 3, 1: 1})   # a list as well as JSON

    def test_unmapped_or_bad_trays_use_the_automatic_match(self):
        auto = u1.auto_map(self.FILS, heads())
        for trays in ("[-1, -1]", "", "nonsense", '["0", true]', "[7, 4]"):
            with self.subTest(trays=trays):
                self.assertEqual(agent.job_mapping(trays, self.FILS, heads()), auto)

    def test_an_option_is_on_only_when_its_box_and_the_setting_are(self):
        # OrcaSlicer's dialog starts every box ticked: the setting decides, the box can only turn it off
        prefs = agent.job_prefs({"bed_level": False, "flow_calibrate": True, "time_lapse_camera": False,
                                 "auto_refill": True}, 1, 1, 1)
        self.assertEqual(prefs, {"bed_level": False, "flow_calibrate": True, "time_lapse_camera": False, "auto_refill": True})
        on = {"bed_level": True, "flow_calibrate": True, "time_lapse_camera": True}
        self.assertEqual(agent.job_prefs(on, 1, 0, False),                    # unticked: off, setting or not
                         {"bed_level": True, "flow_calibrate": False, "time_lapse_camera": False})

    def test_upload_name(self):
        self.assertEqual(agent.upload_name("Part #1; v2.3mf", "/x/y.gcode"), "Part _1_ v2.gcode")
        self.assertEqual(agent.upload_name("", "/tmp/.plate_1.gcode"), "plate_1.gcode")
        self.assertEqual(agent.upload_name('a/b"c', "x"), "b_c.gcode")

    def test_plate_gcode_from_3mf(self):
        fd, path = tempfile.mkstemp(suffix=".gcode.3mf")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Metadata/plate_2.gcode", "G28\n")
            z.writestr("Metadata/plate_1.gcode", "G1\n")
        with tempfile.SpooledTemporaryFile() as out:
            agent.plate_gcode(path, 2, out)
            out.seek(0)
            self.assertEqual(out.read(), b"G28\n")
        with tempfile.SpooledTemporaryFile() as out, self.assertRaises(agent.JobError):
            agent.plate_gcode(path, 5, out)


class FakeJobTests(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.client = Moonraker(self.fake.host, timeout=5)
        self.work = tempfile.mkdtemp()
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(SAMPLE)
        self.addCleanup(os.remove, self.path)

    def run_job(self, ams="[3, 1]", task=None, **kw):
        task = task or {"bed_leveling": True, "flow_cali": False, "timelapse": True}
        return agent.run_job(self.client, self.path, "My part", 1, ams, OPTIONS,
                             lambda v: {"bed_level": False, "flow_calibrate": True, "time_lapse_camera": False,
                                        "auto_refill": v["options"]["auto_refill"]},
                             task, "0.10.0", self.work, **kw)

    def test_upload_streams_with_progress_and_can_stop(self):
        seen = []
        self.client.upload(self.path, "x.gcode", progress=lambda s, t: seen.append((s, t)))
        self.assertEqual(self.fake.uploads["x.gcode"], SAMPLE.encode())
        self.assertEqual(seen[-1], (len(SAMPLE), len(SAMPLE)))
        with self.assertRaises(UploadCancelled):
            self.client.upload(self.path, "y.gcode", cancelled=lambda: True)
        asked = []
        with self.assertRaises(UploadCancelled):   # stopped mid-way: the printer gets a cut-off body, keeps no file
            self.client.upload(self.path, "z.gcode", cancelled=lambda: asked.append(1) or len(asked) > 1)
        self.assertEqual(list(self.fake.uploads), ["x.gcode"])

    def test_marked_gcode_follows_the_map_the_print_setup_sent(self):
        # Owner 2026-12-09 (review r1 #14): no second script; the U1's held map is what prints and gets booked
        self.fake.task["extruder_map_table"] = [3, 0, 2, 1] + [0] * 28
        text = fakes.prepared_job(agent, self.work, SAMPLE, self.client.address, self.fake.status(),
                                  bridged=False, mapping={0: 3, 1: 0})
        pathlib.Path(self.path).write_text(text, newline="")
        job = self.run_job(ams="[1, 1]")
        self.assertEqual((job["script"], job["mapping"]), ("", {0: 3, 1: 0}))
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "start"])

    def test_marked_file_needs_the_same_heads_map_and_settings_and_is_single_use(self):
        for field, value in (("auto_bed_leveling", True), ("extruder_map_table", [1, 0, 2, 3]),
                             ("filament_type", ["PETG"] * 4)):
            self.fake.task = {**fakes.task_config(), "extruder_map_table": [0, 1, 2, 3]}
            text = fakes.prepared_job(agent, self.work, SAMPLE, self.client.address, self.fake.status(),
                                      bridged=False, mapping={0: 0, 1: 1}, prefs={"bed_level": False})
            pathlib.Path(self.path).write_text(text, newline="")
            old = self.fake.task[field]
            self.fake.task[field] = value
            with self.assertRaises(agent.JobError):
                self.run_job()
            self.fake.task[field] = old
            with self.assertRaises(agent.JobError):
                self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_print_maps_fixes_uploads_then_sets_options_then_starts(self):
        job = self.run_job()
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "gcode", "start"])
        self.assertEqual(job["filename"], "My part.gcode")
        self.assertEqual(self.fake.started, ["My part.gcode"])
        script = self.fake.scripts[-1]
        self.assertIn("SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=0 MAP_EXTRUDER=3", script)   # the dialog's pick, not
        self.assertIn("SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=1 MAP_EXTRUDER=1", script)   # the colour match (T1)
        self.assertIn("SET_PRINT_USED_EXTRUDERS EXTRUDERS=1,3", script)
        self.assertIn("BED_LEVEL=0 FLOW_CALIBRATE=0 TIME_LAPSE_CAMERA=0 AUTO_REPLENISH_FILAMENT=1", script)
        sent = self.fake.uploads["My part.gcode"].decode()
        self.assertIn("; u1control", sent)                                   # G-code fixes applied
        self.assertIn("BED_MESH_CALIBRATE PROBE_COUNT=11,11", sent)
        self.assertEqual(os.listdir(self.work), [])                            # work file removed
        with open(self.path) as f:
            self.assertEqual(f.read(), SAMPLE)                                 # OrcaSlicer's file untouched

    def test_preflight_read_busy_even_without_multiace(self):
        idle = self.fake.status()
        self.fake.state = "printing"
        with mock.patch.dict(OPTIONS, multiace_preflight=True), \
                mock.patch.object(self.client, "query", side_effect=[idle, self.fake.status(), idle]):
            with self.assertRaisesRegex(agent.JobError, "busy"):
                self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_later_comments_do_not_hide_storage_only(self):
        with open(self.path, "a") as f:
            f.write("\n" + agent.STORED_ONLY + "\n" + "; later comment\n" * 250)
        with self.assertRaisesRegex(agent.JobError, "busy"):
            self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_reformatted_storage_route_and_setup_cannot_be_printed_as_plain_gcode(self):
        for marker in (agent.STORED_ONLY, agent.SETUP_DONE, agent.SETUP_SENT, agent.bridge.ROUTE, agent.bridge.PREFLIGHT):
            for prefix in (" ; ", "\t;\t", ";  ", ";"):
                with self.subTest(marker=marker, prefix=prefix):
                    pathlib.Path(self.path).write_text(SAMPLE + "\n" + prefix + marker[2:] + "\n")
                    with self.assertRaises(agent.JobError):
                        self.run_job()
                    if marker in (agent.bridge.ROUTE, agent.bridge.PREFLIGHT):
                        with self.assertRaises(agent.JobError):
                            agent.send_job(self.client, self.path, "saved", 1, OPTIONS, "dev", self.work)
                    self.assertEqual(self.fake.order, [])

    def test_stored_only_job_cannot_be_started_by_the_agent(self):
        with open(self.path, "a") as f:
            f.write("\n" + agent.STORED_ONLY + "\n")
        with self.assertRaisesRegex(agent.JobError, "busy"):
            self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_busy_printer_gets_nothing(self):
        self.fake.state = "printing"
        with self.assertRaisesRegex(agent.JobError, "busy"):
            self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_warnings_refuse_the_job(self):
        with self.assertRaisesRegex(agent.JobError, "T3: toolhead is empty"):
            self.run_job(ams="[2, 1]")
        self.assertEqual(self.fake.order, [])
        self.assertEqual(os.listdir(self.work), [])

    def test_not_a_u1_print(self):
        with open(self.path, "w") as f:
            f.write("G28\n; printer_model = Other\n")
        with self.assertRaisesRegex(agent.JobError, "Snapmaker U1"):
            self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_cancel_during_upload_starts_nothing(self):
        with self.assertRaises(agent.Cancelled):
            self.run_job(cancelled=lambda: True)
        self.assertEqual(self.fake.started, [])
        self.assertEqual(self.fake.scripts, [])

    def test_busy_or_toolhead_change_during_the_upload_starts_nothing(self):
        real = self.client.upload
        for change, why in ((lambda: setattr(self.fake, "state", "printing"), "busy"),
                            (lambda: self.fake.task["filament_type"].__setitem__(3, "PETG"), "T4 changed")):
            with self.subTest(why=why):
                self.fake.state, self.fake.task, self.fake.order[:] = "standby", fakes.task_config(), []

                def upload(*a, **kw):
                    real(*a, **kw)
                    change()
                self.client.upload = upload
                with self.assertRaisesRegex(agent.JobError, why):
                    self.run_job()
                self.assertEqual([k for k, _ in self.fake.order], ["upload"])   # no options, no start
                self.assertEqual(os.listdir(self.work), [])

    def test_changed_ace_routing_during_upload_starts_nothing_without_preflight(self):
        from test_multiace_nozzle import ace_status
        upload = self.client.upload
        for change in ("mode", "source"):
            self.fake.extra["ace"] = ace_status(mode="head")

            def reroute(*args, **kw):
                result = upload(*args, **kw)
                if change == "mode":
                    self.fake.extra["ace"]["mode"] = "multi"
                else:
                    self.fake.extra["ace"]["head_source"]["0"]["slot"] = 2
                return result
            with self.subTest(change=change), mock.patch.object(self.client, "upload", reroute):
                with self.assertRaisesRegex(agent.JobError, "multiACE"):
                    self.run_job()
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "upload"])

    def test_wrong_used_extruders_after_the_script_starts_nothing(self):
        apply = fakes.apply_print_script

        def wrong_heads(task, script):
            apply(task, script)
            task["extruders_used"] = [False, False, False, True]
        with mock.patch.object(fakes, "apply_print_script", wrong_heads):
            with self.assertRaisesRegex(agent.JobError, "verify this print setup"):
                self.run_job(ams="[0, 1]")
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "gcode"])

    def test_wrong_level_after_the_script_starts_nothing(self):
        apply = fakes.apply_print_script

        def ignore_level(task, script):
            apply(task, script)
            task["auto_bed_leveling"] = True
        with mock.patch.object(fakes, "apply_print_script", ignore_level):
            with self.assertRaisesRegex(agent.JobError, "verify this print setup"):
                self.run_job()
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "gcode"])

    def test_busy_refusal_consumes_the_setup_for_send_and_print(self):
        for action in ("Send", "Print"):
            text = fakes.prepared_job(agent, self.work, SAMPLE, self.client.address, self.fake.status(), bridged=False)
            pathlib.Path(self.path).write_text(text, newline="")
            self.fake.state = "printing"
            with self.assertRaises(agent.JobError):
                if action == "Send":
                    agent.send_job(self.client, self.path, "a", 1, OPTIONS, "0.10.0", self.work)
                else:
                    self.run_job()
            self.fake.state = "standby"
            with self.assertRaisesRegex(agent.JobError, "verify this print setup"):
                self.run_job()
        self.assertEqual(self.fake.order, [])

    def test_cancel_after_the_options_starts_nothing(self):
        with self.assertRaises(agent.Cancelled):
            self.run_job(cancelled=lambda: bool(self.fake.scripts))
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "gcode"])
        self.assertEqual(self.fake.started, [])

    def test_send_refuses_the_name_being_printed(self):
        self.fake.state = "printing"                                 # FakePrinter prints a.gcode
        with self.assertRaisesRegex(agent.JobError, "printing a.gcode"):
            agent.send_job(self.client, self.path, "a", 1, OPTIONS, "0.10.0", self.work)
        self.assertEqual(self.fake.order, [])
        self.assertEqual(agent.send_job(self.client, self.path, "b", 1, OPTIONS, "0.10.0", self.work), "b.gcode")

    def test_sweep_removes_only_stale_job_files(self):
        old = time.time() - 2 * agent.JOB_STALE_S   # left by an earlier session
        for name in ("job-0a1b.gcode", "job-ff.gcode", "keep.gcode", "job-x.txt"):
            open(os.path.join(self.work, name), "w").close()
            os.utime(os.path.join(self.work, name), (old, old))
        self.assertEqual(agent.sweep_jobs(self.work), 2)
        self.assertEqual(sorted(os.listdir(self.work)), ["job-x.txt", "keep.gcode"])
        self.assertEqual(agent.sweep_jobs(os.path.join(self.work, "missing")), 0)

    def test_send_uploads_fixed_gcode_only(self):
        name = agent.send_job(self.client, self.path, "", 1, OPTIONS, "0.10.0", self.work)
        self.assertEqual(name, os.path.basename(self.path))
        self.assertEqual([k for k, _ in self.fake.order], ["upload"])
        self.assertIn("; u1control", self.fake.uploads[name].decode())


class PluginAgentTests(unittest.TestCase):
    """The agent class in the built wheel, against a fake orca module and FakePrinter."""

    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.orca = fakes.install_orca()
        self.ns = fakes.load_wheel(self.artifact)
        # A fresh storage folder is a new install: its setup guide (test_wizard) would open a second later and count
        # as a print setup window on a slow machine.
        self.ns["GUIDE_AFTER_INSTALL"] = False
        self.ns["U1Control"]().register_capabilities()
        self.agent = self.ns["U1Agent"]()
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.addCleanup(self.agent.on_unload)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(SAMPLE)
        self.addCleanup(os.remove, self.path)
        self.updates = []

    def params(self, **kw):
        return self.orca.printer_agent.PrintParams(**{"filename": self.path, "dev_ip": self.fake.host,
                                                      "project_name": "part", "ams_mapping": "[0, 1]", **kw})

    def update(self, stage, code, text):
        self.updates.append((stage, code, text))

    def test_registered_with_its_id_and_job_read_grant(self):
        self.assertIn("U1Agent", [c.__name__ for c in self.orca.registered])
        info = self.agent.get_agent_info()
        self.assertEqual(info.id, "u1control")
        reads = self.orca.permission_requests[0]["fs_read"]
        self.assertTrue(reads and all(r.endswith("/*") for r in reads))

    def test_printer_origin_is_asked_once_at_load(self):
        # GitHub #48: one scheme://host grant (every port and path) instead of one runtime prompt per URL.
        # Presets are never read at load (see test_no_preset_read_until_loaded): the origins come from the settings
        # and from the printers U1 Control already used, remembered in the settings store.
        storage = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, storage, ignore_errors=True)
        orca = fakes.install_orca(storage=storage)
        ns = fakes.load_wheel(self.artifact)
        ns["U1Control"]().register_capabilities()
        self.assertEqual(orca.permission_requests[-1]["network_http"], [])   # one U1 or none: no bridge, no search (#198)
        ns["remember_origins"](ns["get_store"](None), "https://U1.example.com:8443/u1/", "http://box:7912", "")
        orca = fakes.install_orca(storage=storage)
        fakes.load_wheel(self.artifact)["U1Control"]().register_capabilities()
        self.assertEqual(orca.permission_requests[-1]["network_http"], ["https://u1.example.com", "http://box"])
        self.assertTrue(orca.permission_requests[-1]["threading"])

    def test_raising_queued_callback_is_caught(self):
        """A callback queued to OrcaSlicer's UI thread that raises must not escape: OnExceptionInMainLoop would end
        OrcaSlicer."""
        queued, logged = [], []
        self.agent.set_queue_on_main_fn(queued.append)

        def boom(*args):
            raise RuntimeError("host gone")
        self.agent.set_on_printer_connected_fn(boom)
        self.agent._emit("printer_connected", "dev")
        old_log, self.ns["log"] = self.ns["log"], logged.append
        try:
            queued[0]()   # what OrcaSlicer's CallAfter runs later: must return normally
        finally:
            self.ns["log"] = old_log
        self.assertEqual(len(logged), 1)
        self.assertIn("printer_connected", logged[0])
        self.assertIn("host gone", logged[0])

    def test_no_preset_read_until_loaded(self):
        """OrcaSlicer 2.5.1 crashed (SIGSEGV in PresetBundle::full_fff_config on the plugin load thread, under
        PythonPluginBridge::finalize_plugin_capture) when a plugin read presets while the UI thread was still
        loading them. Nothing preset-related may run at import, class definition, capability construction,
        register_capabilities or on_load."""
        touched = []

        def guard(name):
            def call(*a, **k):
                touched.append(name)
                raise AssertionError("orca.host.%s read during plugin load" % name)
            return call
        orca = fakes.install_orca()
        orca.host.preset_bundle = guard("preset_bundle")
        orca.host.preset = type("Guard", (), {"__getattr__": lambda self, n: guard("preset." + n)()})()
        orca.registered.clear()
        ns = fakes.load_wheel(self.artifact)   # import and class definitions
        ns["U1Control"]().register_capabilities()
        for cls in list(orca.registered):
            cap = cls()
            if hasattr(cap, "on_load"):
                cap.on_load()
                self.addCleanup(cap.on_unload)
        self.assertEqual(touched, [])

    def test_default_settings_with_every_box_ticked(self):
        """OrcaSlicer's dialog starts every box ticked: U1 Control's defaults decide, time-lapse stays off."""
        p = self.params(task_bed_leveling=True, task_flow_cali=True, task_record_timelapse=True)
        self.assertEqual(self.agent.start_local_print(p, self.update, None), 0)
        self.assertIn("BED_LEVEL=1 FLOW_CALIBRATE=1 TIME_LAPSE_CAMERA=0", self.fake.scripts[-1])

    def test_unticked_box_wins_over_the_setting(self):
        # no print setup here: a remembered pop-up answer would become the next print's setting
        self.ns["get_store"](self.agent).update({"mode": "expert", "print_dialog": False,
                                                 "prefs": {"bed_level": True, "flow_calibrate": True,
                                                           "time_lapse_camera": True}})
        p = self.params(task_bed_leveling=False, task_flow_cali=True, task_record_timelapse=False)
        self.assertEqual(self.agent.start_local_print(p, self.update, None), 0)
        self.assertIn("BED_LEVEL=0 FLOW_CALIBRATE=1 TIME_LAPSE_CAMERA=0", self.fake.scripts[-1])
        p = self.params(task_bed_leveling=True, task_flow_cali=True, task_record_timelapse=True)
        self.fake.order[:] = []
        self.assertEqual(self.agent.start_local_print(p, self.update, None), 0)
        self.assertIn("BED_LEVEL=1 FLOW_CALIBRATE=1 TIME_LAPSE_CAMERA=1", self.fake.scripts[-1])   # both on

    def test_print_from_the_dialog(self):
        self.ns["get_store"](self.agent).update({"spoolman_url": "http://spoolman.test:7912"})   # else nothing to book
        p = self.params(task_bed_leveling=True, task_flow_cali=True, task_record_timelapse=False)
        self.assertEqual(self.agent.start_local_print(p, self.update, lambda: False), 0)
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.assertIn("BED_LEVEL=1 FLOW_CALIBRATE=1 TIME_LAPSE_CAMERA=0", self.fake.scripts[-1])
        self.assertEqual(self.updates[-1][0], self.ns["STAGE_FINISHED"])
        self.assertIn(self.ns["STAGE_UPLOAD"], [u[0] for u in self.updates])
        job, = self.ns["service"]().ledger.jobs.values()            # filament use booked for Spoolman
        self.assertEqual((job.path, job.per_head), ("part.gcode", {0: 3.5, 1: 1.2}))

    def test_refusal_is_reported_and_nothing_starts(self):
        self.fake.state = "paused"
        code = self.agent.start_local_print(self.params(), self.update, None)
        self.assertEqual(code, self.ns["ERR_LP_PUBLISH"])
        self.assertEqual(self.updates[-1][0], self.ns["STAGE_ERROR"])
        self.assertIn("busy", self.updates[-1][2])
        self.assertEqual(self.fake.order, [])

    def test_cancelled_before_start(self):
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, lambda: True), self.ns["ERR_CANCELED"])
        self.assertEqual(self.fake.order, [])

    # U1 print setup after OrcaSlicer's Print dialog --------------------------------------------------------
    def answer(self, reply, submit=True):
        """The print setup window answers `reply` at once (or never, submit=False); returns the windows opened."""
        windows = []

        class Silent(fakes.FakeWindow):
            def __init__(self, on_message, on_submit, answer):
                self.on_message, self.on_submit, self.answer, self.open, self.posted = on_message, on_submit, answer, True, []
                on_message({"ready": True})

        def create(html, on_message=None, on_submit=None, **kw):
            w = (fakes.FakeWindow if submit else Silent)(on_message, on_submit, reply)
            w.html = html
            windows.append(w)
            return w
        self.orca.host.ui.create_window = create
        return windows

    def setting(self, **kw):
        self.ns["get_store"](self.agent).update({"mode": "expert", **kw})

    def test_print_setup_choice_is_what_is_sent(self):
        windows = self.answer({"map": {"0": 3, "1": 1}, "prefs": {"bed_level": False, "flow_calibrate": True},
                               "purifier": "auto", "acknowledged": [], "remember": False})
        p = self.params(task_bed_leveling=True, task_flow_cali=True)
        self.assertEqual(self.agent.start_local_print(p, self.update, lambda: False), 0)
        self.assertEqual(len(windows), 1)                                  # first print: auto shows it
        data = json.loads(re.search(r'id="u1-boot">(.*?)</script>', windows[0].html, re.S).group(1))["data"]
        self.assertEqual(data["map"], {"0": 0, "1": 1})                    # starts from OrcaSlicer's slots
        self.assertIs(data["busy_refused"], True)
        self.assertEqual(data["printer"]["busy"], False)
        self.assertEqual(data["printer"]["doing"], ["", "standby"])   # what the U1 does, for the busy banner
        self.assertTrue(data["remember"])
        script = self.fake.scripts[-1]
        self.assertIn("CONFIG_EXTRUDER=0 MAP_EXTRUDER=3", script)
        self.assertIn("BED_LEVEL=0 FLOW_CALIBRATE=1", script)
        self.assertEqual(self.ns["get_store"](self.agent).effective()["prefs"], {})   # not remembered

    def test_print_setup_remembers_when_ticked(self):
        self.answer({"map": {}, "prefs": {"bed_level": False}, "purifier": "auto", "remember": True})
        self.assertEqual(self.agent.start_local_print(self.params(task_bed_leveling=True), self.update, None), 0)
        self.assertIs(self.ns["get_store"](self.agent).effective()["prefs"]["bed_level"], False)

    def boot(self, window):
        return json.loads(re.search(r'id="u1-boot">(.*?)</script>', window.html, re.S).group(1))["data"]

    def test_print_setup_remembers_the_top_cover_mode(self):
        """Orca Cloud comment: "Remember these options" kept every option but the top cover (purifier) mode."""
        for mode in ("automagic", "expert"):
            with self.subTest(mode=mode):
                self.ns["get_store"](self.agent).update({"mode": mode, "purifier_last": ""})
                windows = self.answer({"map": {}, "prefs": {}, "purifier": "strong", "remember": True})
                self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
                self.assertEqual(self.boot(windows[0])["purifier"], "auto")
                windows = self.answer({"map": {}, "prefs": {}, "purifier": "auto", "remember": True})
                self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
                self.assertEqual(self.boot(windows[0])["purifier"], "strong")   # the last choice, remembered
                windows = self.answer({"map": {}, "prefs": {}, "purifier": "auto", "remember": False})
                self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
                self.assertEqual(self.boot(windows[0])["purifier"], "auto")   # "auto" stored as auto, not as its result
                data = self.boot(windows[0])
                self.assertIn(data["auto_purifier"], ("off", "keep-warm", "weak", "strong"))   # worked out per print

    def test_print_setup_forgets_the_top_cover_mode_when_remember_is_off(self):
        store = self.ns["get_store"](self.agent)
        store.update({"purifier_last": "weak"})
        store.update({"mode": "expert", "remember_print_options": False})
        windows = self.answer({"map": {}, "prefs": {}, "purifier": "auto"})
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
        self.assertEqual(self.boot(windows[0])["purifier"], "auto")

    def test_print_setup_setting_off_and_on(self):
        windows = self.answer({"map": {}, "prefs": {}, "purifier": "auto"})
        self.setting(print_dialog=False)
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
        self.assertEqual(windows, [])
        self.setting(print_dialog=True, printed_before=True)
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
        self.assertEqual(len(windows), 1)

    def test_print_setup_cancel_sends_nothing(self):
        self.answer({"cancelled": True})
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_CANCELED"])
        self.assertEqual(self.fake.order, [])

    def test_print_setup_confirmed_while_it_showed_the_u1_busy_starts_nothing(self):
        """The window showed the U1 busy (options off and locked) when it was confirmed; free again now, the printer
        agent's Print would have sent the saved options and started it: nothing is uploaded, sent or started."""
        self.answer({"map": {}, "prefs": {"bed_level": True, "flow_calibrate": True}, "purifier": "auto", "shown_busy": True})
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
        self.assertEqual((self.fake.order, self.fake.scripts, self.fake.started), ([], [], []))
        self.assertIn("was busy when you confirmed the print setup", self.updates[-1][2])
        self.answer({"map": {}, "prefs": {"bed_level": True}, "purifier": "auto", "shown_busy": False})
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)   # confirmed while idle: as before
        self.assertIn("BED_LEVEL=1", self.fake.scripts[-1])

    def test_enabling_preflight_during_the_agent_dialog_refuses_the_job(self):
        from test_multiace_nozzle import ace_status
        self.fake.extra["ace"] = ace_status(mode="head")
        self.setting(multiace_preflight=False)
        self.answer({"map": {}, "prefs": {}, "purifier": "auto"})
        create = self.orca.host.ui.create_window

        def toggle(*args, **kw):
            self.setting(multiace_preflight=True)
            return create(*args, **kw)
        self.orca.host.ui.create_window = toggle
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
        self.assertIn("multiACE", self.updates[-1][2])
        self.assertEqual(self.fake.order, [])

    def test_enabling_preflight_during_agent_upload_stops_before_script(self):
        from test_multiace_nozzle import ace_status
        self.fake.extra["ace"] = ace_status(mode="head")
        self.setting(multiace_preflight=False)
        self.answer({"map": {}, "prefs": {"bed_level": True}, "purifier": "auto"})
        upload = self.fake.parse_upload

        def toggle(*args):
            self.setting(multiace_preflight=True)
            return upload(*args)
        with mock.patch.object(self.fake, "parse_upload", toggle):
            self.assertNotEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
        self.assertIn("multiACE", self.updates[-1][2])
        self.assertEqual([k for k, _ in self.fake.order], ["upload"])

    def test_another_window_enables_preflight_during_agent_upload(self):
        from test_multiace_nozzle import ace_status
        self.fake.extra["ace"] = ace_status(mode="head")
        self.setting(multiace_preflight=False)
        self.answer({"map": {}, "prefs": {"bed_level": True}, "purifier": "auto"})
        store = self.ns["get_store"](self.agent)
        upload = self.fake.parse_upload

        def toggle(*args):
            type(store)(store.path).update({"multiace_preflight": True})
            return upload(*args)
        with mock.patch.object(self.fake, "parse_upload", toggle):
            self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
        self.assertIn("multiACE", self.updates[-1][2])
        self.assertEqual([k for k, _ in self.fake.order], ["upload"])
        self.assertTrue(type(store)(store.path).effective()["multiace_preflight"])
        self.assertFalse(store.effective()["multiace_preflight"])

    def test_with_multiace_a_print_setup_shown_busy_starts_nothing_either(self):
        """multiACE routing, its preflight off or on: the window showed the U1 busy, so nothing is uploaded, sent or
        started; busy again by the check after the window, the same."""
        from test_multiace_nozzle import ace_status
        self.fake.extra["ace"] = ace_status(mode="head")
        for preflight in (False, True):
            self.setting(multiace_preflight=preflight)
            with self.subTest(preflight=preflight):
                self.answer({"map": {}, "prefs": {"bed_level": True}, "purifier": "auto", "shown_busy": True})
                self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
                self.assertIn("was busy when you confirmed the print setup", self.updates[-1][2])
                self.assertEqual((self.fake.order, self.fake.scripts, self.fake.started), ([], [], []))
                windows = self.answer({"map": {}, "prefs": {"bed_level": True}, "purifier": "auto", "shown_busy": False})
                real = self.fake.status

                def busy_after_the_window():
                    return {**real(), "print_stats": {**real()["print_stats"], "state": "printing"}} if windows else real()
                self.fake.status = busy_after_the_window
                try:
                    self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
                finally:
                    self.fake.status = real
                self.assertEqual((self.fake.order, self.fake.scripts, self.fake.started), ([], [], []))

    def test_print_setup_warnings_must_be_acknowledged(self):
        self.answer({"map": {"0": 2}, "prefs": {}, "purifier": "auto", "acknowledged": []})   # T3 is empty
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
        self.assertIn("weren't confirmed", self.updates[-1][2])
        self.assertEqual(self.fake.order, [])
        self.answer({"map": {"0": 2}, "prefs": {}, "purifier": "auto", "acknowledged": ["empty:0:2"]})
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
        self.assertIn("CONFIG_EXTRUDER=0 MAP_EXTRUDER=2", self.fake.scripts[-1])

    def test_busy_u1_is_refused_before_the_print_setup(self):
        windows = self.answer({"map": {}, "prefs": {}, "purifier": "auto"})
        self.fake.state = "printing"
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), self.ns["ERR_LP_PUBLISH"])
        self.assertEqual((windows, self.fake.order), ([], []))

    def test_orcaslicer_cancel_closes_the_print_setup(self):
        windows = self.answer(None, submit=False)
        code = self.agent.start_local_print(self.params(), self.update, lambda: bool(windows))
        self.assertEqual(code, self.ns["ERR_CANCELED"])
        self.assertFalse(windows[0].open)
        self.assertEqual(self.fake.order, [])

    def test_print_setup_shows_linked_spool_names(self):
        windows = self.answer({"map": {}, "prefs": {}, "purifier": "auto"})

        class Svc:
            @staticmethod
            def spool_names(host):
                return {"1": {"name": "Acme Cobalt", "colour": "#2850A8"}}
            target = None
        self.ns["_service"] = Svc()
        self.addCleanup(self.ns.__setitem__, "_service", None)
        self.assertEqual(self.agent.start_local_print(self.params(), self.update, None), 0)
        self.assertIn('"spools": {"1": {"name": "Acme Cobalt", "colour": "#2850A8"}}', windows[0].html)

    def test_send_and_verify(self):
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(self.params(), self.update, None, None), 0)
        self.assertEqual(list(self.fake.uploads), ["part.gcode"])
        self.assertEqual(self.fake.started, [])
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(self.params(project_name="verify_job"), None, None, None), 0)
        self.assertEqual(list(self.fake.uploads), ["part.gcode"])   # the check uploads nothing

    def test_a_job_goes_to_the_u1_it_names_not_the_connected_one(self):
        """OrcaSlicer's Multi-device tab names each printer in PrintParams.dev_ip; the connected U1 must not get
        another printer's job."""
        other = fakes.FakePrinter()
        self.addCleanup(other.close)
        self.connect()
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(self.params(dev_ip=other.host), self.update, None, None), 0)
        self.assertEqual(list(other.uploads), ["part.gcode"])
        self.assertEqual(list(self.fake.uploads), [])
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(self.params(project_name="mine"), self.update, None, None), 0)
        self.assertEqual(list(self.fake.uploads), ["mine.gcode"])   # the connected one, when the job names it

    def test_connect_pushes_status_and_answers_commands(self):
        messages, connected = [], []
        self.agent.set_on_local_message_fn(lambda dev, text: messages.append(json.loads(text)))
        self.agent.set_on_printer_connected_fn(connected.append)
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=self.fake.host)
        self.assertEqual(self.agent.connect_printer(conn), 0)
        self.assertTrue(wait_for(lambda: messages and connected))
        push = messages[0]["print"]
        self.assertEqual(push["ams"]["ams"][0]["tray"][1]["tray_type"], "PETG")
        self.assertIs(push["support_timelapse"], True)
        light = json.dumps({"system": {"command": "ledctrl", "led_node": "chamber_light", "led_mode": "on"}})
        self.assertEqual(self.agent.send_message_to_printer("u1", light, 0, 0), 0)
        self.assertTrue(wait_for(lambda: agent.LIGHT_ON in self.fake.scripts))
        line = json.dumps({"print": {"command": "gcode_line", "param": "M140 S50", "sequence_id": "9"}})
        self.agent.send_message_to_printer("u1", line, 0, 0)
        self.assertTrue(wait_for(lambda: any(m.get("print", {}).get("command") == "gcode_line" for m in messages)))
        reply = [m for m in messages if m.get("print", {}).get("command") == "gcode_line"][-1]["print"]
        self.assertEqual((reply["sequence_id"], reply["result"]), ("9", "success"))
        self.assertEqual(self.agent.send_message_to_printer("u1", json.dumps({"print": {"command": "calibration"}}), 0, 0),
                         agent.UNSUPPORTED)

    def test_agent_resolves_only_a_unique_active_spool_even_without_the_tab(self):
        self.agent.client = object()
        self.ns["_service"] = None
        active = {"id": 7, "location": "Studio U1 T3"}
        conflict = dict(active, location="Shelf")
        spare = {"id": 8, "location": "U1 T3"}
        with mock.patch.object(self.ns["sm"], "Spoolman") as smc:
            for rows in ([conflict, active, spare], [active, conflict], [active, dict(conflict, archived=True)]):
                smc.return_value.spools.return_value = rows
                self.agent._load_links("http://stock.invalid", "Studio U1")
                view = self.agent._bound_spools()
                self.assertEqual({h: s["id"] for h, s in view.items()}, {2: 7} if rows[-1].get("archived") else {})

    def test_fresh_empty_tab_invalidates_the_agents_older_links(self):
        import threading
        import types
        self.agent.host = self.fake.host
        self.agent._links = ([{"id": 7}], {2: 7})
        tab = types.SimpleNamespace(lock=threading.RLock(), target=types.SimpleNamespace(host=self.fake.host),
                                    spools=[], bindings={}, spools_fresh=False)
        with mock.patch.dict(self.ns, _service=tab):
            self.assertEqual(self.agent._bound_spools(), {2: {"id": 7}})
            tab.spools_fresh = True
            self.assertEqual(self.agent._bound_spools(), {})

    def test_the_agents_own_spool_lookup_uses_the_selected_proxy_path(self):
        a = "https://duo.invalid:8443/U1-A"
        printers = [{"host": a, "name": "East U1"}, {"host": a[:-1] + "B", "name": "West U1"}]
        self.ns["get_store"](self.agent).update({"printers": printers, "printer_name": "Default U1"})
        self.agent.host, self.agent.base, self.agent.client = self.ns["host_of"](a), a, object()
        with mock.patch.object(self.agent, "_load_links") as read:
            self.agent._refresh_catalog()
            self.assertTrue(wait_for(lambda: read.called))
            self.assertEqual(read.call_args.args[1], "East U1")
            self.assertIn("West U1", read.call_args.args[2])

    def test_a_deferred_lookup_never_reads_an_old_location_through_a_new_connection(self):
        self.agent.client = object()
        with mock.patch.object(self.ns["sm"], "Spoolman") as smc:
            self.agent._load_links("http://stock.invalid", "East U1", expected=object())
            smc.assert_not_called()
        self.assertEqual(self.agent._links, ([], {}))

    def test_tab_links_are_scoped_to_the_proxy_route_or_cloud_serial(self):
        import threading
        import types
        cloud = self.ns["snapcloud"].HOST
        self.agent._links = ([{"id": 7}], {2: 7})
        tab = types.SimpleNamespace(lock=threading.RLock(), spools=[{"id": 8}], bindings={2: 8})
        a = "https://duo.invalid:8443/U1-A"
        with mock.patch.dict(self.ns, _service=tab):
            for base, tab_host, serial, expected in (
                (a, a + "/", "", 8), (a, a.lower(), "", 7), (a, a[:-1] + "B", "", 7),
                (a, "duo.invalid:8443", "", 7), (a, a.replace("8443", "9443"), "", 7),
                ("http://duo.invalid:8100", "http://duo.invalid:8200", "", 7),
                ("http://duo.invalid", "http://duo.invalid:8200", "", 7),
                (cloud, cloud, "printer-A", 8), (cloud, cloud, "printer-B", 7), (cloud, cloud, "", 7),
            ):
                with self.subTest(base=base, tab=tab_host, serial=serial):
                    tab.target = types.SimpleNamespace(host=tab_host, serial=serial)
                    self.agent.host, self.agent.base = self.ns["host_of"](base), self.ns["base_url"](base)
                    self.agent.client = types.SimpleNamespace(link=types.SimpleNamespace(sn="printer-A"))
                    self.assertEqual(self.agent._bound_spools(), {2: {"id": expected}})

    def test_linked_toolhead_reports_its_spooler_preset_id(self):
        """OrcaSlicer's sync from AMS matches presets on tray_info_idx: a toolhead linked to a Spoolman spool carries
        the SPL id of the spool's standalone Spooler preset (per spool here, from profiles.json); the others the
        Generic id of their material. The links come from Spoolman at connect, without the tab."""
        import threading
        import types
        self.fake.task["filament_sub_type"][0] = "SnapSpeed"
        name = "_local/spooler/Acme PLA #5 @Snapmaker U1"
        mine = {"name": name, "bundle_id": "spooler", "vendor": "Acme", "colour": "#00FF00"}
        self.ns["filament_catalog"] = lambda: ([mine], "Snapmaker U1")
        profiles = {"version": 1, "filaments": {}, "spools": {"5": {"Snapmaker U1": name}}, "ids": {name: "SPL00000005AA"}}
        self.ns["spooler_bridge"].read_json = lambda folder, name: profiles   # the wheel's own module object
        spool = {"id": 5, "location": "U1 T1", "filament": {"id": 9, "vendor": {"name": "Acme"}, "material": "PLA",
                                                              "color_hex": "FF0000"},
                 "extra": {"orca_filament_preset": '"My PLA"'}}
        self.ns["user_presets"] = lambda: 1 / 0   # OrcaSlicer won't list user presets: the link is ignored
        seen = []

        class FakeSpoolman:
            def __init__(self, url, client):
                seen.append((url, client is not None))

            def connect(self):
                return {}

            def spools(self):
                return [spool]
        self.ns["sm"].Spoolman = FakeSpoolman
        self.ns["get_store"](self.agent).update({"printer_name": "U1", "spoolman_url": "http://sm:7912"})
        messages = []
        self.agent.set_on_local_message_fn(lambda dev, text: messages.append(json.loads(text)))
        self.agent.set_queue_on_main_fn(lambda task: task())
        self.connect()
        self.assertTrue(wait_for(lambda: self.agent._links[1]))
        self.assertEqual(seen[0], ("http://sm:7912", True))
        messages.clear()
        self.agent._wake.set()
        self.assertTrue(wait_for(lambda: messages))
        trays = messages[-1]["print"]["ams"]["ams"][0]["tray"]
        self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), ("PLA", "SPL00000005AA"))
        self.assertEqual((trays[1]["tray_type"], trays[1]["tray_info_idx"]), ("PETG", "OFYPdQJh"))
        self.ns["_service"] = types.SimpleNamespace(   # the tab showing this U1 wins: its links are up to date
            lock=threading.RLock(), target=types.SimpleNamespace(host="http://%s/" % self.fake.host.split(":")[0]),
            spools=[{"id": 5, "filament_id": 9}], bindings={2: 5})
        self.assertEqual(list(self.agent._bound_spools()), [2])
        self.ns["_service"].target.host = "10.9.9.9"   # another U1 in the tab: the agent's own links
        self.assertEqual(list(self.agent._bound_spools()), [0])
        self.agent.view = dict(self.agent.view or {}, spool_ids=[0, 0, 5, 0])   # Extended Firmware's own link wins
        self.assertEqual(list(self.agent._bound_spools()), [2])
        self.ns["_service"] = None   # no tab at all: the same
        self.assertEqual(list(self.agent._bound_spools()), [2])
        self.agent.view = dict(self.agent.view, spool_ids=[0, 0, 0, 0])   # none on the U1: Spoolman locations
        self.assertEqual(list(self.agent._bound_spools()), [0])

    def test_a_queued_refresh_never_brings_back_older_spooler_profiles(self):
        """_preferred reads profiles.json on the poll thread and queues a UI-thread refresh; a refresh that runs after
        a newer read must not put the older profiles back."""
        queued, reads = [], [{"v": 1}, {"v": 2}]
        self.ns["spooler_bridge"].read_json = lambda folder, name: reads.pop(0)
        self.ns["filament_catalog"] = lambda: (["new presets"], "U1")
        self.ns["user_presets"] = lambda: []
        self.agent.set_queue_on_main_fn(queued.append)
        self.agent._preferred()
        self.agent._catalog_at = 0.0
        self.agent._preferred()   # a newer read, before the first refresh ran
        queued[0]()   # the first read's refresh runs late: it must not carry its older profiles back
        self.assertEqual((self.agent._catalog, self.agent._profiles), ((["new presets"], "U1"), {"v": 2}))

    def test_toolhead_linked_to_a_standalone_user_preset_reports_its_id(self):
        """orca_filament_preset naming a standalone user preset: its filament_id (from its file), which OrcaSlicer's
        sync from AMS loads. One that inherits has its parent's id, so the sync can't load it: the usual id. Presets
        are read on OrcaSlicer's UI thread only (here: the test's main thread, or a queue_on_main task)."""
        import threading
        folder = tempfile.mkdtemp()
        standalone = os.path.join(folder, "My PLA.json")
        with open(standalone, "w", encoding="utf-8") as f:
            json.dump({"name": "My PLA", "inherits": "", "filament_id": "P1a2b3c"}, f)
        mine = [{"name": "My PLA", "file": standalone, "inherits": ""},
                {"name": "Child PETG", "file": standalone, "inherits": "Generic PETG @System"}]
        queued, off_ui = [], []

        def user_presets():
            if threading.current_thread() is not threading.main_thread() and not queued:
                off_ui.append(threading.current_thread().name)
            return mine
        self.ns["user_presets"] = user_presets
        self.ns["filament_catalog"] = lambda: ([], "Snapmaker U1")
        self.ns["spooler_bridge"].read_json = lambda folder, name: {}

        def extra(name):
            return {"orca_filament_preset": json.dumps(name)}
        spools = [{"id": 5, "location": "U1 T1", "extra": extra("my pla"), "filament": {"id": 1, "material": "PLA"}},
                  {"id": 6, "location": "U1 T2", "filament": {"id": 2, "material": "PETG", "extra": extra("Child PETG")}},
                  {"id": 7, "location": "U1 T4", "extra": extra("Ghost"), "filament": {"id": 3, "material": "PLA"}}]

        class FakeSpoolman:
            def __init__(self, url, client):
                pass

            def connect(self):
                return {}

            def spools(self):
                return spools
        self.ns["sm"].Spoolman = FakeSpoolman
        self.ns["get_store"](self.agent).update({"printer_name": "U1", "spoolman_url": "http://sm:7912"})
        messages = []
        self.agent.set_on_local_message_fn(lambda dev, text: messages.append(json.loads(text)))
        self.agent.set_queue_on_main_fn(lambda task: (queued.append(1), task(), queued.pop()))
        self.connect()
        self.assertTrue(wait_for(lambda: self.agent._links[1]))
        messages.clear()
        self.agent._wake.set()
        self.assertTrue(wait_for(lambda: messages))
        trays = messages[-1]["print"]["ams"]["ams"][0]["tray"]
        self.assertEqual([t["tray_info_idx"] for t in trays], ["P1a2b3c", "OFYPdQJh", "", "OFmY0l6t"])
        self.assertEqual(off_ui, [])
        ghost = [n for n in self.orca.notifications if '"Ghost"' in n]   # AMS sync says it too, once per name
        self.assertEqual(len(ghost), 1)
        self.assertIn("T4: no compatible user preset", ghost[0])
        self.agent._wake.set()
        self.assertTrue(wait_for(lambda: len(messages) > 1))
        self.assertEqual(len([n for n in self.orca.notifications if '"Ghost"' in n]), 1)

    def test_https_and_proxy_prefix_addresses_are_kept(self):
        """A reverse-proxy address keeps its scheme and path, for the connection and for a job naming it."""
        address = "https://u1.example.com/u1/"
        offline = mock.patch("socket.getaddrinfo", side_effect=socket.gaierror("offline"))   # no real lookup
        offline.start()
        self.addCleanup(offline.stop)
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=address)
        self.assertEqual(self.agent.connect_printer(conn), 0)
        self.addCleanup(self.agent.on_unload)   # joins the status thread before the lookup is real again
        self.assertEqual((self.agent.host, self.agent.base), ("u1.example.com", "https://u1.example.com/u1"))
        host, _, client = self.agent._job_client(self.params(dev_ip="https://other.example.com:8443/x"))
        self.assertEqual((host, client.candidates), ("other.example.com:8443", ["https://other.example.com:8443/x"]))

    def connect(self, **kw):
        conn = self.orca.printer_agent.PrinterConnectionParams(**{"dev_id": "u1", "host": self.fake.host, **kw})
        self.assertEqual(self.agent.connect_printer(conn), 0)
        self.assertTrue(wait_for(lambda: self.agent.view is not None))

    def test_device_commands_run_in_order_on_one_worker(self):
        self.connect()
        lines = ["M117 %d" % i for i in range(8)]
        workers = set()
        for i, line in enumerate(lines):
            msg = json.dumps({"print": {"command": "gcode_line", "param": line, "sequence_id": str(i)}})
            self.assertEqual(self.agent.send_message_to_printer("u1", msg, 0, 0), 0)
            workers.add(self.agent._worker)
        self.assertTrue(wait_for(lambda: len(self.fake.scripts) >= len(lines)))
        self.assertEqual(self.fake.scripts, lines)                    # in the order sent
        worker, = workers                                             # one worker for all of them
        self.agent.on_unload()
        worker.join(5)
        self.assertFalse(worker.is_alive())

    def test_stop_is_sent_at_once_while_a_long_gcode_line_runs(self):
        import threading
        self.fake.hold = threading.Event()
        self.addCleanup(self.fake.hold.set)
        self.connect()
        heat = json.dumps({"print": {"command": "gcode_line", "param": "M109 S220", "sequence_id": "1"}})
        light = json.dumps({"system": {"command": "ledctrl", "led_node": "chamber_light", "led_mode": "on"}})
        self.agent.send_message_to_printer("u1", heat, 0, 0)
        self.agent.send_message_to_printer("u1", light, 0, 0)          # queued behind M109
        for kind in ("pause", "resume", "stop"):
            self.assertEqual(self.agent.send_message_to_printer("u1", json.dumps({"print": {"command": kind}}), 0, 0), 0)
        self.assertTrue(wait_for(lambda: [k for k, _ in self.fake.order if k in ("pause", "resume", "cancel")]
                                 and ("cancel", None) in self.fake.order))
        self.assertEqual(self.fake.scripts, [])                         # M109 and the light still waiting
        self.fake.hold.set()
        self.assertTrue(wait_for(lambda: self.fake.scripts == ["M109 S220", agent.LIGHT_ON]))

    def test_queued_commands_never_reach_the_old_printer(self):
        import threading
        self.fake.hold = threading.Event()
        self.addCleanup(self.fake.hold.set)
        self.connect()
        heat = json.dumps({"print": {"command": "gcode_line", "param": "M109 S220", "sequence_id": "1"}})
        late = json.dumps({"print": {"command": "gcode_line", "param": "M117 late", "sequence_id": "2"}})
        self.agent.send_message_to_printer("u1", heat, 0, 0)
        self.assertTrue(wait_for(lambda: self.agent._commands.empty()))   # M109 taken, waiting on the printer
        self.agent.send_message_to_printer("u1", late, 0, 0)
        old = self.agent.client
        self.agent.disconnect_printer()
        self.assertTrue(self.agent._commands.empty())                   # dropped at disconnect
        self.agent._commands.put((old, {"kind": "gcode", "script": "M117 stale", "seq": "3"}))   # a race's leftover
        self.fake.hold.set()
        self.assertTrue(wait_for(lambda: self.agent._commands.empty()))
        self.agent._commands.put(None)
        self.agent._worker.join(5)
        self.assertEqual(self.fake.scripts, ["M109 S220"])              # only what was already running

    def test_connect_switches_printer_in_one_locked_step(self):
        """Every state a reader can see under the lock is all old printer or all new: id, host, key, client, stop."""
        import threading
        self.connect()
        old_stop = self.agent._stop
        seen, agent_ = [], self.agent

        class Recording:
            def __init__(self):
                self.lock = threading.Lock()

            def snap(self):
                seen.append((agent_.dev_id, agent_.host, agent_.api_key, agent_._stop is old_stop))

            def __enter__(self):
                self.lock.acquire()
                self.snap()

            def __exit__(self, *exc):
                self.snap()
                self.lock.release()
        self.agent._lock = Recording()
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1-b", host="127.0.0.1:1", password="k2")
        self.assertEqual(self.agent.connect_printer(conn), 0)
        self.agent.disconnect_printer()
        old = ("u1", self.fake.host, "")   # what connect() set: dev_id "u1", no key
        for dev_id, host, key, same_stop in seen:
            state = (dev_id, host, key)
            self.assertIn(state, (old, ("u1-b", "127.0.0.1:1", "k2")), seen)
            if state == old:
                continue
            self.assertFalse(same_stop, "new printer seen with the old printer's stop event: %r" % (seen,))
        self.assertIn(("u1-b", "127.0.0.1:1", "k2", False), seen)

    def test_device_gcode_waits_like_the_console(self):
        seen = []
        client = type("C", (), {"gcode": lambda self, script, timeout=30: seen.append(timeout)})()
        self.agent._run_command(client, {"kind": "gcode", "script": "G29", "seq": "1"})
        self.assertEqual(seen, [600])

    def test_port_and_ssl_as_orcaslicer_gives_them(self):
        base_url = self.ns["base_url"]
        self.assertEqual(base_url("10.0.0.5", "7125", False), "http://10.0.0.5:7125")
        self.assertEqual(base_url("10.0.0.5", "", True), "https://10.0.0.5")
        self.assertEqual(base_url("http://10.0.0.5:80/", "7125"), "http://10.0.0.5:80")   # a port in the host wins
        self.assertEqual(base_url("https://u1.example.com/u1/", "", False), "https://u1.example.com/u1")   # a proxy
        self.assertEqual(base_url("u1.example.com/u1", "8443", True), "https://u1.example.com:8443/u1")
        host, port = self.fake.host.split(":")
        self.connect(host=host, port=port)
        self.assertEqual(self.agent.base, "http://" + self.fake.host)
        self.assertEqual(self.agent.client.candidates, ["http://" + self.fake.host])

    def test_poll_resets_firmware_and_drops_a_stale_view(self):
        self.agent.firmware = "old printer"
        self.connect()
        self.assertTrue(wait_for(lambda: self.agent.firmware == self.fake.version))
        self.fake.close()                                             # the U1 stops answering
        self.assertTrue(wait_for(lambda: self.agent.view is None, timeout=15))

    def test_poll_answer_after_disconnect_is_dropped(self):
        import threading
        stop = threading.Event()

        class Late:   # answers only after the agent was disconnected
            def info(self):
                return {}

            def query(self, objects):
                stop.set()
                return fakes.FakePrinter.status(self_fake)
        self_fake = self.fake
        self.agent._poll(stop, Late())
        self.assertIsNone(self.agent.view)

    def test_poll_firmware_answer_after_disconnect_is_dropped(self):
        import threading
        stop = threading.Event()

        class Late:
            def info(self):
                stop.set()   # the agent was disconnected while this answer was on its way
                return {"software_version": "old printer"}

            def query(self, objects):
                raise AssertionError("no status query after the disconnect")
        self.agent.firmware = ""
        self.agent._poll(stop, Late())
        self.assertEqual(self.agent.firmware, "")

    def test_stale_work_files_are_swept_on_load(self):
        work = os.path.join(self.ns["_storage"](), "jobs")
        os.makedirs(work, exist_ok=True)
        open(os.path.join(work, "job-abc123.gcode"), "w").close()
        old = time.time() - 2 * agent.JOB_STALE_S
        os.utime(os.path.join(work, "job-abc123.gcode"), (old, old))
        self.agent.on_load()
        self.assertEqual(os.listdir(work), [])

    def test_send_refuses_the_running_file(self):
        self.fake.state = "printing"
        code = self.agent.start_send_gcode_to_sdcard(self.params(project_name="a"), self.update, None, None)
        self.assertEqual(code, self.ns["ERR_SG_UPLOAD"])
        self.assertIn("printing a.gcode", self.updates[-1][2])
        self.assertEqual(self.fake.uploads, {})

    def test_commands_need_a_connection(self):
        pause = json.dumps({"print": {"command": "pause"}})
        self.assertEqual(self.agent.send_message_to_printer("u1", pause, 0, 0), self.ns["ERR_CONNECT"])

    def device_line(self, messages, line, seq):
        self.agent.send_message_to_printer("u1", json.dumps({"print": {"command": "gcode_line", "param": line,
                                                                       "sequence_id": seq}}), 0, 0)
        self.assertTrue(wait_for(lambda: any(m.get("print", {}).get("sequence_id") == seq for m in messages)))
        return [m["print"]["result"] for m in messages if m.get("print", {}).get("sequence_id") == seq][-1]

    def test_device_tab_home_heater_and_fan_wait_for_an_idle_u1_and_their_range(self):
        messages = []
        self.agent.set_on_local_message_fn(lambda dev, text: messages.append(json.loads(text)))
        self.connect()
        self.fake.state = "printing"
        for i, line in enumerate(("G28 X\n", "M106 P1 S255 \n", "M140 S%d" % (u1.BED_MAX + 1))):
            self.assertEqual(self.device_line(messages, line, "p%d" % i), "failed")
        self.fake.state = "paused"
        self.assertEqual(self.device_line(messages, "G28 \n", "paused"), "failed")
        self.assertEqual(self.fake.scripts, [])                          # no homing or fan while printing or paused
        self.assertEqual(self.device_line(messages, "M104 S200\n", "heat"), "success")   # as the dashboard allows
        self.fake.state = "standby"
        for i, line in enumerate(("M140 S%d" % (u1.BED_MAX + 1), "M104 S%d" % (u1.HOTEND_MAX + 1), "M104 T4 S200",
                                  "M106 S300", "M106 P3 S255 \n")):
            self.assertEqual(self.device_line(messages, line, "r%d" % i), "failed")
        self.assertEqual(self.fake.scripts, ["M104 S200\n"])            # nothing refused reached the printer
        self.assertEqual(self.device_line(messages, "M140 S60\n", "ok"), "success")
        self.assertEqual(self.device_line(messages, "G28 \n", "home"), "success")
        self.assertEqual(self.device_line(messages, "M106 P1 S255 \n", "fan"), "success")
        self.assertEqual(self.device_line(messages, "M106 P2 S128 \n", "aux"), "success")
        self.assertEqual(self.fake.scripts, ["M104 S200\n", "M140 S60\n", "G28 \n", "M106 S255",
                                             "SET_FAN_SPEED FAN=cavity_fan SPEED=0.50"])

    def test_device_tab_camera_is_the_printers_webcam_read_at_connect(self):
        pa = self.orca.printer_agent
        self.fake.webcams = [{"name": "cam", "enabled": True, "service": "mjpegstreamer", "snapshot_url": "/webcam/?action=snapshot"}]
        self.assertEqual(self.agent.get_camera_stream_mode(), pa.CameraStreamMode.None_)
        self.connect()
        self.assertTrue(wait_for(lambda: self.agent.get_camera_url()))
        self.assertEqual(self.agent.get_camera_url(), "http://%s/webcam/?action=snapshot" % self.fake.host)
        self.assertEqual(self.agent.get_camera_stream_mode(), pa.CameraStreamMode.HTTP_SNAPSHOT)
        self.agent.disconnect_printer()
        self.assertEqual((self.agent.get_camera_url(), self.agent.get_camera_stream_mode()), ("", pa.CameraStreamMode.None_))

    def test_device_tab_camera_on_stock_firmware_is_its_camera_picture(self):
        pa = self.orca.printer_agent
        self.connect()   # FakePrinter lists no webcam, as the stock firmware
        self.assertTrue(wait_for(lambda: self.agent.get_camera_url()))
        self.assertEqual(self.agent.get_camera_url(), "http://%s%s" % (self.fake.host, agent.STOCK_CAMERA))
        self.assertEqual(self.agent.get_camera_stream_mode(), pa.CameraStreamMode.HTTP_SNAPSHOT)
        self.assertEqual(self.agent.command_start_camera("dev"), 0)

    def test_connected_push_reports_the_model_and_the_jobs_thumbnail(self):
        self.fake.thumbnails = [{"width": 300, "height": 300, "relative_path": ".thumbs/a-300x300.png"}]
        messages = []
        self.agent.set_on_local_message_fn(lambda dev, text: messages.append(json.loads(text)))
        self.connect()
        self.assertTrue(wait_for(lambda: messages))
        push = messages[0]["print"]
        self.assertEqual(push["printer_type"], agent.U1_MODEL_ID)
        self.assertEqual(push["thumbnail_url"], "http://%s/server/files/gcodes/.thumbs/a-300x300.png" % self.fake.host)

    def test_discovery_and_detect_report_the_u1_model_id(self):
        found = []
        self.agent.set_on_ssdp_msg_fn(lambda text: found.append(json.loads(text)))
        self.connect()
        self.assertTrue(self.agent.start_discovery(True, False))
        self.assertTrue(wait_for(lambda: found))
        self.assertEqual((found[-1]["dev_type"], found[-1]["dev_ip"]), ("797581801", self.fake.host))
        detect = type("Detect", (), {})()
        self.assertEqual(self.agent.bind_detect(self.fake.host, "secure", detect), 0)
        self.assertEqual((detect.dev_name, detect.model_id), ("Snapmaker U1", "797581801"))

    def select_preset(self, name="Snapmaker U1 (0.4 nozzle)", **values):
        """The printer preset OrcaSlicer has selected, as the plugin reads it (print_host is the preset's address)."""
        preset = type("Preset", (), {"name": name, "config_value": lambda s, k: values.get(k)})()
        self.orca.host.preset_bundle = lambda: type("Bundle", (), {
            "current_printer_preset": lambda b: preset, "full_config_value": lambda b, k: values.get(k)})()

    def discover(self):
        """What discovery announces; the callback runs on the calling thread when no queue_on_main is set."""
        found = []
        self.agent.set_on_ssdp_msg_fn(lambda text: found.append(json.loads(text)))
        self.assertTrue(self.agent.start_discovery(True, False))
        return found

    def test_discovery_announces_the_selected_u1_before_any_connect(self):
        """OrcaSlicer asks for discovery before it connects; the Device tab lists only what discovery announced."""
        self.select_preset(print_host=self.fake.host)
        found = self.discover()
        self.assertEqual([(f["dev_type"], f["dev_ip"], f["dev_id"]) for f in found],
                         [("797581801", self.fake.host, self.fake.host)])

    def test_the_announced_u1_connects_and_pushes_status(self):
        self.select_preset(print_host=self.fake.host)
        entry = self.discover()[0]
        messages = []
        self.agent.set_on_local_message_fn(lambda dev, text: messages.append((dev, json.loads(text))))
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id=entry["dev_id"], host=entry["dev_ip"])
        self.assertEqual(self.agent.connect_printer(conn), 0)
        self.assertTrue(wait_for(lambda: messages))
        self.assertEqual(messages[0][0], self.fake.host)
        self.assertIn("print", messages[0][1])

    def test_discovery_reads_the_preset_on_the_ui_thread(self):
        """From a plugin thread the preset read is handed to OrcaSlicer's UI thread (queue_on_main)."""
        import threading
        self.select_preset(print_host=self.fake.host)
        queued = []
        self.agent.set_queue_on_main_fn(lambda task: (queued.append(1), task()))
        box = []
        worker = threading.Thread(target=lambda: box.append(self.discover()))
        worker.start()
        worker.join(5)
        self.assertEqual(len(queued), 2)   # the preset read, then the callback
        self.assertEqual(box[0][0]["dev_ip"], self.fake.host)

    def test_discovery_prefers_the_connected_u1_then_the_host_setting_over_the_preset(self):
        self.select_preset(print_host="10.0.0.9")
        self.ns["get_store"](self.agent).update({"host": "10.0.0.8"})
        self.assertEqual(self.discover()[-1]["dev_ip"], "10.0.0.8")
        self.connect()
        self.assertEqual(self.discover()[-1]["dev_ip"], self.fake.host)

    def test_discovery_logs_why_it_lists_nothing(self):
        lines = []
        self.ns["log"] = lines.append
        cases = [
            (dict(name="Voron 2.4", print_host=self.fake.host, printer_model="Voron"), "not a Snapmaker U1"),
            (dict(), "no U1 address set")]
        for values, reason in cases:
            self.select_preset(**values)
            self.assertEqual(self.discover(), [])
            self.assertIn(reason, lines.pop())
        self.orca.host.preset_bundle = lambda: 1 / 0
        self.assertEqual(self.discover(), [])
        self.assertIn("not readable", lines.pop())

    def test_an_unreachable_u1_is_logged_once_not_every_poll(self):
        lines, failed = [], []
        self.ns["log"] = lines.append
        self.ns["AGENT_POLL"] = 0.02
        real = self.ns["Moonraker"]

        class Counting(real):
            def info(self):
                failed.append(1)
                return super().info()
        self.ns["Moonraker"] = Counting
        host = self.fake.host
        self.fake.close()
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=host)
        self.assertEqual(self.agent.connect_printer(conn), 0)
        # Windows takes about 2 s to give up on a refused local port, so allow for slow failures
        self.assertTrue(wait_for(lambda: len(failed) >= 3, timeout=30))   # three failed polls, one log line
        self.assertEqual(len([l for l in lines if "did not answer the first status read" in l]), 1)


def bridge_preset(name, vendor="Generic", colour="#FF0000"):
    return {"name": sb.NAME_PREFIX + name, "bundle_id": sb.BUNDLE_ID, "compatible_printers": ["Snapmaker U1"],
            "colour": colour, "vendor": vendor}


class TrayIdTests(unittest.TestCase):
    """tray_filament_id: the SPL id of a linked spool's standalone Spooler preset, from profiles.json "ids"."""
    LABEL = "Snapmaker U1"
    SPOOL = {"id": 12, "filament_id": 7, "vendor": "SUNLU", "material": "PLA", "colour": "#101010"}
    MATTE = "SUNLU PLA Matte Black @Snapmaker U1"

    def presets(self, *names):
        return [bridge_preset(n, vendor="SUNLU", colour="#101010") for n in names]

    def test_linked_spool_reports_its_spooler_preset_id(self):
        profiles = {"version": 1, "filaments": {"7": {self.LABEL: "_local/spooler/" + self.MATTE}},
                    "ids": {"_local/spooler/" + self.MATTE: "SPLAAAA000001"}}
        self.assertEqual(sb.tray_filament_id(self.SPOOL, self.presets(self.MATTE), profiles, self.LABEL), "SPLAAAA000001")
        by_colour = {"version": 1, "filaments": {}, "ids": profiles["ids"]}   # not listed: same vendor, material, colour
        self.assertEqual(sb.tray_filament_id(self.SPOOL, self.presets(self.MATTE), by_colour, self.LABEL), "SPLAAAA000001")

    def test_per_spool_preset_wins_over_the_filament_one(self):
        three, twelve = "SUNLU PLA #3 @Snapmaker U1", "SUNLU PLA #12 @Snapmaker U1"
        profiles = {"version": 1, "filaments": {"7": {self.LABEL: "_local/spooler/" + three}},
                    "spools": {"12": {self.LABEL: "_local/spooler/" + twelve}, "3": {self.LABEL: "_local/spooler/" + three}},
                    "ids": {"_local/spooler/" + three: "SPL0000000003", "_local/spooler/" + twelve: "SPL0000000012"}}
        self.assertEqual(sb.profile_lookup(profiles, 7, self.LABEL, 12), "_local/spooler/" + twelve)
        self.assertEqual(sb.profile_lookup(profiles, 7, self.LABEL, 99), "_local/spooler/" + three)
        presets = self.presets(three, twelve)
        self.assertEqual(sb.tray_filament_id(self.SPOOL, presets, profiles, self.LABEL), "SPL0000000012")
        self.assertEqual(sb.tray_filament_id({**self.SPOOL, "id": 3}, presets, profiles, self.LABEL), "SPL0000000003")

    def test_nozzle_labels_report_the_selected_printers_preset_id(self):
        """#296: the Device tab's tray id comes from the preset of the selected printer's nozzle, not the first label."""
        two, four = "SUNLU PLA Black @Snapmaker U1 0.2", "SUNLU PLA Black @Snapmaker U1 0.4"
        profiles = {"version": 1, "filaments": {"7": {self.LABEL + " 0.2": "_local/spooler/" + two,
                                                      self.LABEL + " 0.4": "_local/spooler/" + four}},
                    "ids": {"_local/spooler/" + two: "SPL0000000002", "_local/spooler/" + four: "SPL0000000004"}}
        decoy = "SUNLU PLA @Snapmaker U1 0.%d"   # same vendor, material and colour, shorter: the colour guess
        self.assertEqual(sb.tray_filament_id(self.SPOOL, self.presets(four, decoy % 4), profiles, self.LABEL), "SPL0000000004")
        self.assertEqual(sb.tray_filament_id(self.SPOOL, self.presets(two, decoy % 2), profiles, self.LABEL), "SPL0000000002")


        listed = {"version": 1, "filaments": {"7": {self.LABEL: "_local/spooler/" + self.MATTE}}}
        presets = self.presets(self.MATTE)
        self.assertEqual(sb.tray_filament_id(self.SPOOL, presets, listed, self.LABEL), "")   # an inheriting preset
        self.assertEqual(sb.tray_filament_id(self.SPOOL, presets, None, self.LABEL), "")     # no profiles.json
        self.assertEqual(sb.tray_filament_id(None, presets, listed), "")                     # nothing linked
        ids = {**listed, "ids": {"_local/spooler/" + self.MATTE: "SPLAAAA000001"}}
        self.assertEqual(sb.tray_filament_id({**self.SPOOL, "id": 1, "filament_id": 1, "material": "ASA"}, presets, ids), "")


if __name__ == "__main__":
    unittest.main()
