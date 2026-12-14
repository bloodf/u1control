"""Owner decisions on the Fable review, host glue (U1-008, U1-028, U1-029, U1-032, U1-052, U1-056). The built wheel
against a fake orca module; printers and Spoolman are local fakes. Nothing talks to a real U1, Spoolman or
Snapmaker Cloud. (U1-030 is in tests/test_automagic.py, next to the Expert HOST_ADDED test.)
Run: python3 -m unittest tests/test_fable_owner_host.py -v"""

import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import test_printer_picker as picker  # noqa: E402
from test_review_cov_plugin import _artifact  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402

U1 = {"name": "Snapmaker U1 (0.4 nozzle)", "printer_model": "Snapmaker U1"}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _artifact()

    def load(self, preset, system=False):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.storage, ignore_errors=True)
        self.preset = dict(preset)
        self.orca = fakes.install_orca(storage=self.storage, preset=self.preset)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.addCleanup(self.ns["stop_bridge"])
        if system:
            bundle = self.orca.host.preset_bundle()
            current = bundle.current_printer_preset

            def as_system():
                p = current()
                p.is_system = True
                return p
            bundle.current_printer_preset = as_system
        self.store = self.ns["get_store"](None)
        return self.ns

    def page(self):
        page = self.ns["U1ControlPage"]()
        page.posted = []
        page.post_message = page.posted.append
        return page

    def notices(self, page):
        return [m["text"] for m in page.posted if m.get("type") == "notice"]


class SystemPreset(Base):
    """U1-008: OrcaSlicer's own U1 preset with no address gets the address to type; it is never written."""

    def test_one_notice_with_the_address_and_no_write(self):
        self.load({**U1, "slicing_pipeline_plugin": '"U1 print setup"'}, system=True)
        self.store.update({"printers": [{"name": "Garage", "host": "10.0.0.8", "api_key": ""}],
                           "active_printer": "10.0.0.8"})
        page = self.page()
        page._auto_pipeline()
        page._auto_pipeline()   # the next selection: said once per session
        self.assertTrue(wait_for(lambda: any(m["type"] == "config" for m in page.posted)))
        time.sleep(0.2)
        said = [t for t in self.notices(page) if "10.0.0.8" in t]
        self.assertEqual(len(said), 1, self.notices(page))
        self.assertIn("Wi-Fi icon", said[0])
        self.assertEqual(self.orca.printer_calls, [])

    def test_the_guide_row_is_not_green_for_a_system_preset(self):
        self.load(U1, system=True)
        self.store.update({"host": "10.0.0.8"})
        self.ns["_guide_ask_send"]({})   # the guide's UI-thread step reads the preset
        out = self.ns["guide_actions"]()["check_send"]({})
        self.assertFalse(out["ok"])
        row = out["data"]["rows"][0]
        self.assertFalse(row["ok"])
        self.assertIn("10.0.0.8", row["detail"])

    def test_the_guide_row_stays_green_for_a_users_preset(self):
        self.load(U1)
        self.store.update({"host": "10.0.0.8"})
        self.ns["_guide_ask_send"]({})
        self.assertTrue(self.ns["guide_actions"]()["check_send"]({})["data"]["rows"][0]["ok"])


class Replan(Base):
    """U1-029: a written preset change is planned again on the next selection, so OrcaSlicer's Discard is undone."""

    def test_pipeline_is_offered_again_after_discard(self):
        ns = self.load({**U1, "slicing_pipeline_plugin": "Other"})
        cfg = self.store.effective()
        self.assertEqual(ns["ensure_pipeline"](cfg), U1["name"])
        self.assertIsNone(ns["ensure_pipeline"](cfg))   # still there: nothing to do
        self.preset["slicing_pipeline_plugin"] = "Other"   # the user switched away and answered Discard
        self.assertEqual(ns["ensure_pipeline"](cfg), U1["name"])
        self.assertEqual(len(self.orca.process_calls), 2)

    def test_a_failed_pipeline_write_is_not_retried_this_session(self):
        ns = self.load({**U1, "slicing_pipeline_plugin": "Other"})
        self.orca.host.preset.process.begin_update = mock.Mock(side_effect=RuntimeError("no"))
        with self.assertRaises(RuntimeError):
            ns["ensure_pipeline"](self.store.effective())
        self.assertIsNone(ns["pipeline_plan"](self.store.effective()))

    def test_address_is_offered_again_after_discard(self):
        ns = self.load(U1)
        self.store.update({"host": "192.168.1.5"})
        self.assertEqual(ns["apply_host"](ns["host_plan"](self.store.effective())), U1["name"])
        self.assertIsNone(ns["host_plan"](self.store.effective()))   # filled: nothing to do
        self.preset.pop("print_host")   # Discard
        self.assertEqual(ns["host_plan"](self.store.effective())[1], {"print_host": "192.168.1.5"})


class OwnU1(Base):
    """U1-032: a U1 only the preset knew joins the saved printers before the preset goes on the bridge."""

    def test_three_addresses(self):
        ns = self.load({**U1, "name": "Shop C", "print_host": "10.0.0.7", "printhost_apikey": "kc"})
        ns["_bridge"] = types.SimpleNamespace(port=8766, stop=lambda: None)
        self.store.update({"auto_add_pipeline": True, "printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""},
                                                                   {"name": "B", "host": "10.0.0.6", "api_key": ""}]})
        plan = ns["host_plan"](self.store.effective())
        self.assertEqual(plan[2], ns["BRIDGE_ADDED"])
        self.assertEqual(ns["apply_host"](plan), "Shop C")
        self.assertEqual(self.store.effective()["printers"][-1], {"name": "Shop C", "host": "10.0.0.7", "api_key": "kc"})
        self.assertEqual(self.orca.printer_calls[-1]["print_host"], ns["bridge"].address(8766))
        self.assertIn("10.0.0.7", [c["host"] for c in ns["settings"].printer_choices(self.store.effective())])

    def test_a_saved_u1_is_not_added_twice(self):
        ns = self.load({**U1, "print_host": "10.0.0.6"})
        ns["_bridge"] = types.SimpleNamespace(port=8766, stop=lambda: None)
        self.store.update({"auto_add_pipeline": True, "printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""},
                                                                   {"name": "B", "host": "10.0.0.6", "api_key": ""}]})
        plan = ns["host_plan"](self.store.effective())
        self.assertEqual(len(plan), 3)
        ns["apply_host"](plan)
        self.assertEqual(len(self.store.effective()["printers"]), 2)


class Rename(unittest.TestCase):
    """U1-028: Settings > Printer name moves the Spoolman links, as editing a saved printer does."""
    setUpClass = classmethod(picker.PipelineTests.setUpClass.__func__)

    def setUp(self):
        picker.PipelineTests.setUp(self)
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store.update({"host": self.a.host, "spoolman_url": "http://" + self.a.host})
        self.a.spools[0]["location"] = "Snapmaker U1 T1"
        self.page._select(self.ns["service"]())

    def save(self, **changes):
        self.page.on_message({"type": "save_settings", "id": 3, "settings": changes})

    def test_printer_name_moves_the_links(self):
        self.save(printer_name="Workshop")
        self.assertTrue(wait_for(lambda: self.a.spools[0]["location"] == "Workshop U1 T1"))

    def test_a_failed_move_is_said(self):
        with mock.patch.object(self.ns["sm"], "relabel", side_effect=OSError("Spoolman away")):
            self.save(printer_name="Workshop")
            self.assertTrue(wait_for(lambda: any(m.get("type") == "notice" and "Workshop U1" in m["text"]
                                                 and "Spoolman away" in m["text"] for m in self.posted)))
        self.assertEqual(self.a.spools[0]["location"], "Snapmaker U1 T1")

    def test_a_failed_move_after_editing_a_saved_printer_is_said(self):
        self.page.on_message({"type": "printers", "id": 4, "value": [{"name": "Garage", "host": self.a.host,
                                                                       "api_key": ""}]})
        with mock.patch.object(self.ns["sm"], "relabel", side_effect=OSError("Spoolman away")):
            self.page.on_message({"type": "printer_edit", "id": 5, "host": self.a.host, "name": "Shed",
                                  "address": self.a.host})
            self.assertTrue(wait_for(lambda: any(m.get("type") == "notice" and "Shed U1" in m["text"]
                                                 for m in self.posted)))


class PermissionAsked(Base):
    """U1-052: the 403 while OrcaSlicer asks for the cloud's storage host says what to do."""

    def test_allow_then_send_again(self):
        ns = self.load(U1)
        ns["U1Control"]().register_capabilities()
        path = os.path.join(self.storage, "job.gcode")
        with open(path, "w", newline="") as f:
            f.write(SAMPLE)
        self.store.update({"snapmaker_cloud": True, "cloud_printer": {"sn": "U1SN0001", "id": "42", "name": "Shop"}})
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        client = ns["Moonraker"](fake.host, "", timeout=10)
        client.hostname = "Shop"
        real, asked = client.upload, []

        def upload(*a, **kw):
            if not asked:
                asked.append(1)
                raise PermissionError("waiting for your answer to OrcaSlicer's network permission for https://s3.x")
            return real(*a, **kw)
        client.upload = upload
        with mock.patch.dict(ns, {"cloud_client": lambda cfg: client}):
            with self.assertRaises(ns["bridge"].Refused) as e:
                ns["_bridge_upload"](path, "part.gcode", 1, True)
            self.assertEqual(e.exception.status, 403)
            self.assertEqual(str(e.exception), "Allow the request OrcaSlicer shows, then send again")
            ns["_bridge_upload"](path, "part.gcode", 1, True)   # allowed meanwhile: the second try goes
        self.assertEqual(fake.started, ["part.gcode"])


class RouteLine(Base):
    """U1-056: the route line names the U1 by an opaque id; the bridge resolves it against the U1s it knows."""

    def setUp(self):
        self.load(U1)
        self.bridge, self.key = self.ns["bridge"], self.ns["bridge_key"]()
        self.path = os.path.join(self.storage, "job.gcode")

    def routed(self, line):
        with open(self.path, "w") as f:
            f.write("G1 X1\n" + line + "\n")
        cfg = self.store.effective()
        return self.bridge.resolve_route(self.bridge.routed_host(self.path, self.key), self.key, self.ns["_route_hosts"](cfg))

    def test_the_line_carries_no_address_or_serial(self):
        for host in ("10.0.0.6", "https://u1.example.com/u1"):
            line = self.bridge.route_line(host, self.key)
            self.assertNotIn(host, line)
            self.assertNotIn("10.0.0.6", line)
        cloud = self.bridge.route_line(self.ns["CLOUD_ROUTE"] + "U1SN0001", self.key, self.ns["CLOUD_ROUTE"])
        self.assertNotIn("U1SN0001", cloud)

    def test_the_bridge_resolves_saved_printers_and_the_cloud_u1(self):
        self.store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""},
                                        {"name": "B", "host": "10.0.0.6", "api_key": ""}],
                           "cloud_printer": {"sn": "U1SN0001", "id": "42", "name": "Shop"}})
        self.assertEqual(self.routed(self.bridge.route_line("10.0.0.6", self.key)), "10.0.0.6")
        cloud = self.ns["CLOUD_ROUTE"] + "U1SN0001"
        self.assertEqual(self.routed(self.bridge.route_line(cloud, self.key, self.ns["CLOUD_ROUTE"])), cloud)

    def test_an_unknown_id_names_no_printer(self):
        self.store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": ""},
                                        {"name": "B", "host": "10.0.0.6", "api_key": ""}]})
        routed = self.routed(self.bridge.route_line("10.9.9.9", self.key))
        self.assertTrue(routed)   # routed, so never the default printer
        self.assertIsNone(self.ns["bridge_default"](self.store.effective(), routed))   # refused as an unknown U1
        other = self.routed(self.bridge.route_line("10.0.0.6", "another install's key"))
        self.assertEqual(other, "")   # another install's line: not routed, as before

    def test_a_line_from_an_earlier_version_still_routes(self):
        old = "%s%s #%s" % (self.bridge.ROUTE, "10.0.0.6", self.bridge._route_tag("10.0.0.6", self.key))
        self.assertEqual(self.routed(old), "10.0.0.6")


if __name__ == "__main__":
    unittest.main()
