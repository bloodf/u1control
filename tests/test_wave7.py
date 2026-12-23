"""bloodf U1 Extended Firmware, Wave 7 (33a7ccac): every addition is read where the firmware has it, and the stock
firmware and paxx12's Extended Firmware work exactly as before (each probe a 404, or not asked at all)."""

import email.message
import io
import os
import sys
import unittest
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
fakes.install_orca()
import agent  # noqa: E402
import extended as ext  # noqa: E402
import moonraker  # noqa: E402
import u1  # noqa: E402
import wave7  # noqa: E402
from test_review_fixes import call, make_service  # noqa: E402

NESTED_STATUS = {"version": {"title": "System Information", "hidden": False, "items": [
    {"label": "Base", "value": "1.0.0"}, {"label": "Version", "value": "2.1.0"}, {"label": "Active Layer", "value": "7.0.3"},
    {"label": "Profile", "value": "extended"}, {"label": "Source", "value": "https://github.com/bloodf/SnapmakerU1-Extended-Firmware"},
    {"label": "Device Name", "value": None}]},
    "secret": {"title": "Hidden", "hidden": True, "items": [{"label": "x", "value": "y"}]}}
CAPS = {"api_version": 1, "fork": "bloodf", "version": "2.1.0", "active_layer": "7.0.3",
        "source_url": "https://github.com/bloodf/SnapmakerU1-Extended-Firmware", "remote_screen_view_only": False,
        "features": ["spoollink_assign", "camera_controls"],
        "cameras": [{"id": "internal", "path": "/webcam/", "enabled": True}, {"id": "usb", "path": "/webcam2/", "enabled": True}]}
SETTINGS = {"web": {"label": "Web", "items": [
    {"id": "remote-screen", "label": "Remote Screen", "current": "false", "block_while_printing": False,
     "options": {"true": {"label": "On", "block_while_printing": False}, "false": {"label": "Off", "block_while_printing": False}}},
    {"id": "gui", "label": "Screen GUI", "current": "snapmaker", "block_while_printing": True,
     "options": {"snapmaker": {"label": "Snapmaker", "block_while_printing": True}}},
    {"id": "spoolman_mirror_location", "label": "Mirror", "current": "off", "block_while_printing": False,
     "options": {"on": {"label": "On", "block_while_printing": False,
                        "inputs": [{"name": "PRINTER_NAME", "label": "Printer name", "optional": True}]},
                 "off": {"label": "Off", "block_while_printing": False}}},
    {"id": "mixed", "label": "Mixed", "current": "a", "block_while_printing": False,
     "options": {"a": {"label": "A", "block_while_printing": False}, "b": {"label": "B", "block_while_printing": True}}}]}}
ACTIONS = {"troubleshooting": {"label": "Troubleshooting", "items": [
    {"id": "download-logs", "label": "Download logs", "confirm": True, "background": False,
     "download_file": "/userdata/logs.tar.gz", "hidden": False, "block_while_printing": False},
    {"id": "reboot-system", "label": "Reboot", "block_while_printing": True},
    {"id": "Bad Id", "label": "x"}, {"id": "secret", "label": "x", "hidden": True}]}}


def http_error(code, body, ctype):
    headers = email.message.Message()
    headers["Content-Type"] = ctype
    return urllib.error.HTTPError("http://x/", code, "x", headers, io.BytesIO(body))


class Detection(unittest.TestCase):
    def test_stock_paxx12_and_bloodf(self):
        self.assertEqual(u1.detect_firmware({"software_version": "2.0.0.205"}),
                         {"kind": "stock", "version": "2.0.0.205", "fork": "", "brand": "", "source_url": "",
                          "active_layer": ""})
        paxx = u1.detect_firmware({"software_version": "2.0.0-paxx12-24"}, {"Version": "2.0.0-paxx12-24", "Profile": "extended"})
        self.assertEqual((paxx["kind"], paxx["fork"], paxx["brand"]), ("extended", "paxx12", ""))
        nested = u1.detect_firmware({}, NESTED_STATUS)
        self.assertEqual(nested, {"kind": "extended", "version": "2.1.0", "fork": "bloodf", "brand": "ForgeU1",
                                  "active_layer": "7.0.3", "source_url": "https://github.com/bloodf/SnapmakerU1-Extended-Firmware"})
        self.assertEqual(u1.detect_firmware({"software_version": "2.1.0"}, {}, CAPS)["fork"], "bloodf")
        self.assertEqual(u1.detect_firmware({}, {"Source": "javascript:alert(1)"})["source_url"], "")

    def test_forgeu1_with_and_without_capabilities(self):
        info = {"software_version": "2.2.0-forgeu1-1"}
        caps = {**CAPS, "version": "2.2.0-forgeu1-1", "brand": "ForgeU1", "source_url": "https://github.com/bloodf/ForgeU1"}
        for got in (u1.detect_firmware(info), u1.detect_firmware(info, None, caps)):
            self.assertEqual((got["kind"], got["fork"], got["brand"], got["version"]),
                             ("extended", "bloodf", "ForgeU1", "2.2.0-forgeu1-1"))
        self.assertEqual(u1.detect_firmware(info, None, caps)["source_url"], "https://github.com/bloodf/ForgeU1")
        self.assertEqual(u1.detect_firmware({"software_version": "2.1.0-bloodf-3"})["brand"], "ForgeU1")
        only_brand = u1.detect_firmware({"software_version": "2.2.0"}, None, {"brand": "ForgeU1"})
        self.assertEqual((only_brand["kind"], only_brand["fork"]), ("extended", "bloodf"))
        # paxx12 and stock never pick up the ForgeU1 brand
        paxx = u1.detect_firmware({"software_version": "2.0.0-paxx12-24"}, {"Version": "2.0.0-paxx12-24"})
        self.assertEqual((paxx["kind"], paxx["fork"], paxx["brand"]), ("extended", "paxx12", ""))
        stock = u1.detect_firmware({"software_version": "2.0.0.205"}, None, {})
        self.assertEqual((stock["kind"], stock["fork"], stock["brand"]), ("stock", "", ""))

    def test_ext_facts_takes_text_only(self):
        self.assertEqual(u1.ext_facts(NESTED_STATUS)["Profile"], "extended")
        self.assertNotIn("Device Name", u1.ext_facts(NESTED_STATUS))
        self.assertEqual(u1.ext_facts({"Version": "1", "x": {"y": 1}, "b": True}), {"Version": "1"})
        self.assertEqual(u1.ext_facts(None), {})


class FirmwareConfig(unittest.TestCase):
    def test_status_sections_and_flat(self):
        self.assertEqual(ext.normalize_status(NESTED_STATUS), [{"id": "version", "title": "System Information", "items": [
            {"label": "Base", "value": "1.0.0"}, {"label": "Version", "value": "2.1.0"}, {"label": "Active Layer", "value": "7.0.3"},
            {"label": "Profile", "value": "extended"},
            {"label": "Source", "value": "https://github.com/bloodf/SnapmakerU1-Extended-Firmware"}]}])
        self.assertEqual(ext.normalize_status({"Version": "x", "Profile": "extended"}),
                         [{"id": "", "title": "", "items": [{"label": "Version", "value": "x"}, {"label": "Profile", "value": "extended"}]}])
        self.assertEqual(ext.normalize_status(None), [])

    def test_block_while_printing_per_setting_and_option(self):
        groups = ext.normalize_settings(SETTINGS)
        items = {i["id"]: i for i in groups[0]["items"]}
        self.assertTrue(items["remote-screen"]["print_safe"])
        self.assertFalse(items["gui"]["print_safe"])
        self.assertTrue(ext.print_safe(groups, "mixed", "a"))
        self.assertFalse(ext.print_safe(groups, "mixed", "b"))
        self.assertTrue(ext.print_safe(groups, "spoolman_mirror_location", "on"))   # PRINT_SAFE alone would not say so
        self.assertTrue(ext.print_safe([], "ssh", "true"))      # not listed: PRINT_SAFE
        self.assertFalse(ext.print_safe([], "rfid", "on"))

    def test_paxx12_settings_fall_back_to_print_safe(self):
        items = {i["id"]: i for g in ext.normalize_settings(fakes.ext_settings()) for i in g["items"]}
        self.assertTrue(items["ssh"]["print_safe"])
        self.assertFalse(items["spoolman"]["print_safe"])
        self.assertTrue(all(o["print_safe"] is False for o in items["spoolman"]["options"]))

    def test_optional_inputs_kept(self):
        items = {i["id"]: i for i in ext.normalize_settings(SETTINGS)[0]["items"]}
        on = next(o for o in items["spoolman_mirror_location"]["options"] if o["value"] == "on")
        self.assertEqual(on["inputs"][0]["optional"], True)
        spoolman = next(i for g in ext.normalize_settings(fakes.ext_settings()) for i in g["items"] if i["id"] == "spoolman")
        self.assertNotIn("optional", spoolman["options"][0]["inputs"][0])   # as before: required

    def test_actions_validated(self):
        groups = ext.normalize_actions(ACTIONS)
        self.assertEqual([a["id"] for a in groups[0]["items"]], ["download-logs", "reboot-system"])
        logs = ext.find_action(groups, "download-logs")
        self.assertEqual((logs["download"], logs["print_safe"], logs["confirm"]), (True, True, "Apply this change?"))
        self.assertFalse(ext.find_action(groups, "reboot-system")["print_safe"])
        self.assertIsNone(ext.find_action(groups, "nope"))
        self.assertEqual(ext.normalize_actions("x"), [])

    def test_plain_text_409_is_said(self):
        err = moonraker._http_error(http_error(409, b"ERROR: Another operation is already in progress\n", "text/plain; charset=utf-8"))
        self.assertEqual(err.status, 409)
        self.assertIn("Another operation is already in progress", str(err))
        html = moonraker._http_error(http_error(502, b"<html>bad gateway</html>", "text/html"))
        self.assertIn("HTTP 502", str(html))
        js = moonraker._http_error(http_error(400, b'{"error": {"message": "nope"}}', "application/json"))
        self.assertIn("nope", str(js))


class Printer(unittest.TestCase):
    def status(self, purifier=None, multi=None, mainboard=None):
        task = fakes.task_config()
        if multi is not None:
            task["filament_color_multi"] = [multi, {}, None, {"nums": 2, "colors": ["FF0000", "00FF00"], "mode": 0}]
        st = {"print_task_config": task, "purifier": purifier or {}}
        if mainboard is not None:
            st["temperature_sensor Mainboard"] = {"temperature": mainboard}
        return u1.summarize(st)

    def test_purifier_lock_fields(self):
        p = self.status({"mode": 3, "exhaust_manual_lock": True, "exhaust_manual_override": True, "exhaust_min_speed": 0.2})["purifier"]
        self.assertEqual((p["exhaust_lock"], p["exhaust_override"], p["exhaust_min"]), (True, True, 0.2))
        stock = self.status({"mode": 3})["purifier"]
        self.assertEqual((stock["exhaust_lock"], stock["exhaust_override"], stock["exhaust_min"]), (False, False, None))

    def test_exhaust_in_recirculation_only_with_lock(self):
        with self.assertRaises(ValueError):
            u1.cover_fan_command("exhaust", 50, 3)
        self.assertEqual(u1.cover_fan_command("exhaust", 50, 3, True), "SET_PURIFIER FAN=exhaust SPEED=0.50")
        with self.assertRaises(ValueError):
            u1.cover_fan_command("exhaust", 50, 2, "yes")   # only a real True

    def test_mainboard_temperature(self):
        self.assertIn("temperature_sensor Mainboard", u1.STATUS_OBJECTS)
        self.assertEqual(self.status(mainboard=41.5)["mainboard_temp"], 41.5)
        self.assertIsNone(self.status()["mainboard_temp"])

    def test_gradient_mode(self):
        heads = self.status(multi={"nums": 2, "colors": ["FF0000", "0000FF"], "mode": 1})["heads"]
        self.assertTrue(heads[0]["gradient"])
        self.assertEqual(heads[0]["colours"], ["#FF0000", "#0000FF"])
        self.assertEqual([h["gradient"] for h in heads[1:]], [False, False, False])
        self.assertFalse(self.status(multi={"nums": 2, "colors": ["FF0000", "0000FF"], "mode": True})["heads"][0]["gradient"])


class Helpers(unittest.TestCase):
    def test_cameras(self):
        self.assertEqual(wave7.cameras(CAPS, None), ["internal", "usb"])
        self.assertEqual(wave7.cameras({"cameras": [{"id": "internal", "enabled": False}]}, None), ["internal"])
        listed = {"webcams": [{"stream_url": "/webcam2/stream.mjpg", "enabled": True}, {"snapshot_url": "/webcam/snapshot.jpg"}]}
        self.assertEqual(wave7.cameras(None, listed), ["internal", "usb"])
        self.assertEqual(wave7.cameras(None, None), ["internal"])

    def test_control_state_and_checks(self):
        state = wave7.control_state({"available": True, "brightness": 10, "gain": True, "flip": {"horizontal": False},
                                     "controls": [{"name": "brightness", "min": -64, "max": 64, "step": 1}], "presets": ["light_on", "x"]})
        self.assertEqual((state["brightness"], state["gain"], state["flip"], state["ranges"], state["presets"]),
                         (10, None, {"horizontal": False, "vertical": None}, {"brightness": [-64, 64, 1]}, ["light_on"]))
        for bad in ({"brightness": "1"}, {"preset": "nope"}, {"save_preset": "default"}, {"rm": 1}):
            with self.assertRaises(ValueError, msg=bad):
                wave7.camera_controls(None, "internal", bad)
        with self.assertRaises(ValueError):
            wave7.camera_controls(None, "../x", None)

    def test_agent_iframe_player(self):
        cams = {"webcams": [{"service": "iframe", "stream_url": "/webcam/player", "snapshot_url": "/webcam/snapshot.jpg"}]}
        self.assertEqual(agent.camera_source(cams, "http://10.0.0.2"), ("HTTP", "http://10.0.0.2/webcam/stream.mjpg"))
        other = {"webcams": [{"service": "iframe", "stream_url": "/x/player", "snapshot_url": "/webcam/snapshot.jpg"}]}
        self.assertEqual(agent.camera_source(other, "http://10.0.0.2"), ("HTTP_SNAPSHOT", "http://10.0.0.2/webcam/snapshot.jpg"))


class Bloodf(unittest.TestCase):
    """The service against a fake bloodf printer."""

    def setUp(self):
        self.fake = fakes.FakePrinter(version="2.1.0", extended=True)
        self.addCleanup(self.fake.close)
        self.spoollink = {"enabled": True, "spoolman_connected": True, "mirror_location": False, "printer_name": "u1",
                          "tag_store": "native", "assign_supported": True}
        self.assigned = []
        self.fake.routes = {
            ("GET", "/firmware-config/api/status"): (200, NESTED_STATUS),
            ("GET", "/firmware-config/api/capabilities"): (200, CAPS),
            ("GET", "/firmware-config/api/settings"): (200, SETTINGS),
            ("GET", "/firmware-config/api/actions"): (200, ACTIONS),
            ("GET", "/server/spoollink/status"): lambda q, b: (200, {"result": self.spoollink}),
            ("POST", "/server/spoollink/assign"): lambda q, b: (self.assigned.append(b), (200, {"result": b}))[1],
            ("GET", "/screen/mode"): (200, {"view_only": False}),
            ("POST", "/firmware-config/api/action/download-logs/download"):
                (200, b"tarball", "application/octet-stream"),
            ("GET", "/server/camera_controls/usb"): (200, {"result": {"available": True, "brightness": 3}}),
        }
        self.svc, self.pub = make_service(self, self.fake, spoolman_url="http://" + self.fake.host)
        self.info = call(self, self.svc, self.pub, "connect")["result"]

    def test_connect_reads_capabilities(self):
        fw = self.info["firmware"]
        self.assertEqual((fw["kind"], fw["fork"], fw["active_layer"]), ("extended", "bloodf", "7.0.3"))
        self.assertEqual(fw["source_url"], CAPS["source_url"])
        self.assertEqual(self.info["capabilities"]["api_version"], 1)
        self.assertEqual(self.info["cameras"], ["internal", "usb"])
        self.assertTrue(self.info["camera_controls"])
        self.assertTrue(self.info["spoollink"]["assign_supported"])

    def test_bind_and_unbind_through_spoollink(self):
        self.svc.cmd_spools()
        self.svc._bind(1, self.svc.cached_spool(7))
        self.assertEqual(self.assigned, [{"channel": 1, "spool_id": 7}])
        self.assertFalse([s for s in self.fake.scripts if "SET_SPOOL_ID" in s])
        self.svc.cmd_unbind_spool(1)
        self.assertEqual(self.assigned[-1], {"channel": 1, "spool_id": 0})

    def test_assign_404_falls_back_to_the_macro(self):
        self.fake.routes[("POST", "/server/spoollink/assign")] = (404, {"error": {"message": "not found"}})
        self.svc.cmd_spools()
        self.svc._bind(2, self.svc.cached_spool(9))
        self.assertIn("SET_SPOOL_ID CHANNEL=2 SPOOL_ID=9", self.fake.scripts)

    def test_mirror_skipped_when_spoollink_mirrors(self):
        self.svc.spoollink = {**self.spoollink, "mirror_location": True}
        self.svc.target.spoolman_mirror_location = True
        self.svc.mirrored = (1, 2, 3, 4)
        self.svc._mirror_locations([7, 0, 0, 0], self.svc.generation)
        self.assertIsNone(self.svc.mirrored)
        self.assertEqual(self.fake.patches, [])

    def test_settings_use_block_while_printing(self):
        self.fake.state = "printing"
        r = call(self, self.svc, self.pub, "ext_set", setting_id="remote-screen", value="true")
        self.assertNotIn("error", r)
        r = call(self, self.svc, self.pub, "ext_set", setting_id="gui", value="snapmaker")
        self.assertIn("restarts Klipper", r["error"])
        self.assertIn("error", call(self, self.svc, self.pub, "ext_set", setting_id="mixed", value="b"))

    def test_settings_payload_has_sections_actions_and_source(self):
        r = call(self, self.svc, self.pub, "ext_settings")["result"]
        self.assertEqual(r["status"][0]["title"], "System Information")
        self.assertEqual(r["source_url"], CAPS["source_url"])
        self.assertEqual([a["id"] for a in r["actions"][0]["items"]], ["download-logs", "reboot-system"])

    def test_actions_checked_and_download_saved(self):
        self.fake.state = "printing"
        self.assertIn("would end the print", call(self, self.svc, self.pub, "ext_action", action_id="reboot-system")["error"])
        self.assertIn("unsupported", call(self, self.svc, self.pub, "ext_action", action_id="restart-klipper")["error"])
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, mock.patch("service.download_folder", return_value=d):
            path = call(self, self.svc, self.pub, "ext_download", action_id="download-logs")["result"]
            self.assertEqual(os.path.basename(path), "download-logs")   # no Content-Disposition: named after the action
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"tarball")

    def test_camera_pick_and_controls(self):
        self.assertIn("error", call(self, self.svc, self.pub, "select_camera", camera="other"))
        self.assertEqual(call(self, self.svc, self.pub, "select_camera", camera="usb")["result"], {"camera": "usb"})
        self.svc._camera_leases = {"tab": (float("inf"), True, False)}
        self.assertEqual(self.svc._camera_want()[4], "/webcam2/")
        self.assertEqual(call(self, self.svc, self.pub, "camera_controls", camera="usb")["result"]["brightness"], 3)

    def test_view_only_touch(self):
        self.fake.routes[("POST", "/screen/touch")] = (403, b"ERROR: view only\n", "text/plain")
        self.fake.routes[("GET", "/screen/mode")] = (200, {"view_only": True})
        r = call(self, self.svc, self.pub, "screen_touch", x=5, y=5)
        self.assertIn("view only", r["error"])
        self.assertTrue(self.svc.screen_view_only)

    def test_unlock_exhaust(self):
        self.assertIn("error", call(self, self.svc, self.pub, "unlock_exhaust"))
        self.fake.extra = {"purifier": {"mode": 3, "exhaust_manual_lock": True, "exhaust_manual_override": True}}
        self.assertTrue(call(self, self.svc, self.pub, "unlock_exhaust")["result"])
        self.assertIn("SET_PURIFIER EXHAUST_LOCK=0", self.fake.scripts)


class CameraAccess(unittest.TestCase):
    def test_401_is_an_error_to_retry_never_unsupported(self):
        import camera
        fake = fakes.FakePrinter(extended=True)
        self.addCleanup(fake.close)
        fake.routes = {("GET", "/webcam2/stream.mjpg"): (401, {"error": {"message": "login"}})}
        src = camera.MjpegStream(moonraker.Moonraker(fake.host), lambda *a: None, True, 5.0, lambda m: None, path="/webcam2/")
        with self.assertRaises(camera.StreamError) as cm:
            list(src._chunks(src.path + "stream.mjpg", ("multipart/x-mixed-replace",)))
        self.assertNotIsInstance(cm.exception, camera.Unsupported)
        self.assertIn("access denied", str(cm.exception))
        self.assertEqual(fake.hits[0][1], "/webcam2/stream.mjpg")


class StockAndPaxx12(unittest.TestCase):
    """Nothing of Wave 7 is asked of the official firmware; paxx12 gets only 404s and keeps working."""

    def test_stock_asks_nothing_new(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        fake.routes = {("GET", "/firmware-config/api/capabilities"): (500, {})}   # would fail the connect if asked
        svc, pub = make_service(self, fake)
        info = call(self, svc, pub, "connect")["result"]
        self.assertEqual(info["firmware"]["kind"], "stock")
        self.assertEqual((info["capabilities"], info["spoollink"], info["cameras"], info["screen_view_only"]),
                         (None, None, ["internal"], False))
        self.assertEqual(fake.hits, [])

    def test_paxx12_keeps_set_spool_id_and_legacy_actions(self):
        fake = fakes.FakePrinter(version="2.0.0-paxx12-24", extended=True)
        self.addCleanup(fake.close)
        svc, pub = make_service(self, fake, spoolman_url="http://" + fake.host)
        info = call(self, svc, pub, "connect")["result"]
        self.assertEqual((info["firmware"]["fork"], info["capabilities"], info["spoollink"]), ("paxx12", None, None))
        asked = {path.split("?")[0] for _, path in fake.requests}
        self.assertFalse(asked & {"/server/spoollink/status", "/screen/mode", "/server/webcams/list"}, asked)
        svc.screen_mode_due = True
        svc._screen_mode(svc._client(), svc.generation)
        self.assertNotIn("/screen/mode", {path.split("?")[0] for _, path in fake.requests})
        svc.cmd_spools()
        svc._bind(0, svc.cached_spool(7))
        self.assertIn("SET_SPOOL_ID CHANNEL=0 SPOOL_ID=7", fake.scripts)
        r = call(self, svc, pub, "ext_settings")["result"]
        self.assertIsNone(r["actions"])
        self.assertEqual(r["status"][0]["items"][0], {"label": "Version", "value": "2.0.0-paxx12-24"})
        self.assertIn("error", call(self, svc, pub, "ext_action", action_id="factory-reset"))
        fake.routes[("POST", "/firmware-config/api/action/restart-moonraker")] = (200, b"SUCCESS: done\n", "text/plain")
        self.assertTrue(call(self, svc, pub, "ext_action", action_id="restart-moonraker")["result"]["ok"])


if __name__ == "__main__":
    unittest.main()
