"""GitHub #163: "Switch to U1 Control after a print" brings the U1 Control tab to the front once a print U1 Control
started on a U1 is running, through PagesPluginCapabilityBase.show_page (OrcaSlicer#18131). Off by default, hidden
and inert on an OrcaSlicer without show_page. The built wheel against a fake orca module and FakePrinter."""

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
import settings  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402


class ShowTabAfterPrintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.storage, ignore_errors=True)
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.orca = fakes.install_orca(storage=self.storage)
        self.ns = fakes.load_wheel(self.artifact)
        self.logged = []
        self.ns["log"] = lambda m: self.logged.append(str(m))
        self.ns["U1Control"]().register_capabilities()
        self.agent = self.ns["U1Agent"]()
        self.addCleanup(self.agent.on_unload)
        self.addCleanup(self.ns["stop_bridge"])
        self.page = self.ns["U1ControlPage"]()
        self.page.show_page = mock.Mock()
        self.ns["_page_ref"] = lambda: self.page
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(SAMPLE)
        self.addCleanup(os.remove, self.path)
        self.store = self.ns["get_store"](None)
        self.store.update({"host": self.fake.host})

    def turn_on(self):
        self.store.update({"show_tab_after_print": True})

    def bridge_print(self, start=True):
        return self.ns["_bridge_upload"](self.path, "part.gcode", 1, start)

    def agent_print(self):
        params = self.orca.printer_agent.PrintParams(filename=self.path, dev_ip=self.fake.host, project_name="part",
                                                     ams_mapping="[0, 1]")
        return self.agent.start_local_print(params, None, None)

    def test_off_by_default_and_not_an_automation(self):
        self.assertIs(settings.EXTRA["show_tab_after_print"], False)
        self.assertNotIn("show_tab_after_print", [a[0] for a in settings.AUTOMATIONS])
        self.bridge_print()
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.page.show_page.assert_not_called()

    def test_print_through_the_bridge_shows_the_tab(self):
        self.turn_on()
        self.bridge_print()
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.page.show_page.assert_called_once_with()

    def test_a_print_finishing_after_the_tab_unloads_does_not_reach_the_page(self):
        self.turn_on()
        self.page.on_unload()
        self.ns["show_tab_after_print"]()
        self.page.show_page.assert_not_called()

    def test_send_only_does_not_show_the_tab(self):
        self.turn_on()
        self.bridge_print(start=False)
        self.assertEqual(self.fake.started, [])
        self.page.show_page.assert_not_called()

    def test_busy_printer_stores_the_file_and_does_not_show_the_tab(self):
        self.turn_on()
        self.fake.state = "printing"
        with self.assertRaises(self.ns["bridge"].Refused):
            self.bridge_print()
        self.page.show_page.assert_not_called()

    def test_print_through_the_printer_agent_shows_the_tab(self):
        self.turn_on()
        self.assertEqual(self.agent_print(), 0)
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.page.show_page.assert_called_once_with()

    def test_refused_agent_print_does_not_show_the_tab(self):
        self.turn_on()
        self.fake.state = "paused"
        self.assertNotEqual(self.agent_print(), 0)
        self.page.show_page.assert_not_called()

    def sdcard_print(self):
        params = self.orca.printer_agent.PrintParams(filename="part.gcode", dev_ip=self.fake.host)
        return self.agent.start_sdcard_print(params, None, None)

    def test_print_of_a_file_on_the_printer_shows_the_tab(self):
        self.turn_on()
        self.assertEqual(self.sdcard_print(), 0)
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.page.show_page.assert_called_once_with()

    def test_refused_print_of_a_file_on_the_printer_does_not_show_the_tab(self):
        self.turn_on()
        self.fake.state = "printing"
        self.assertNotEqual(self.sdcard_print(), 0)
        self.page.show_page.assert_not_called()

    def test_multiace_prints_never_start_on_a_left_over_toolhead_map(self):
        from test_multiace_nozzle import ace_status
        self.fake.extra["ace"] = ace_status(mode="multi")
        self.fake.task["extruder_map_table"] = [3, 1, 2, 0] + [0] * 28
        self.assertNotEqual(self.sdcard_print(), 0)
        with self.assertRaises(self.ns["bridge"].Refused) as refused:
            self.bridge_print()
        self.assertEqual(refused.exception.status, 409)
        self.assertIn("toolhead map", str(refused.exception))
        self.assertEqual(self.fake.started, [])
        self.bridge_print(start=False)   # Send never checks: nothing starts
        self.fake.task.pop("extruder_map_table")   # an older firmware without the field: as before
        self.bridge_print()
        self.assertEqual(self.fake.started, ["part.gcode"])

    def test_older_orcaslicer_without_show_page_prints_as_before(self):
        self.turn_on()
        del self.page.show_page
        self.bridge_print()
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.assertEqual(self.logged and [m for m in self.logged if "tab" in m and "not shown" in m], [])

    def test_failure_never_fails_the_print_and_is_logged_once(self):
        self.turn_on()
        self.page.show_page.side_effect = RuntimeError("OrcaSlicer application is not initialized")
        self.bridge_print()
        self.fake.started.clear()
        self.bridge_print()
        self.assertEqual(self.page.show_page.call_count, 2)
        failures = [m for m in self.logged if "not initialized" in m]
        self.assertEqual(len(failures), 1, self.logged)

    def test_no_tab_loaded_is_quiet(self):
        self.turn_on()
        self.ns["_page_ref"] = lambda: None
        self.bridge_print()
        self.assertEqual(self.fake.started, ["part.gcode"])

    def test_config_message_says_whether_the_setting_is_offered(self):
        message = self.page._config_message()
        self.assertIs(message["can_show_page"], True)
        self.assertIs(message["settings"]["show_tab_after_print"], False)
        old = self.ns["U1ControlPage"]()
        self.assertIs(old._config_message()["can_show_page"], False)


if __name__ == "__main__":
    unittest.main()
