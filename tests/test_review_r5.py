"""Review round 5: a U1 known only from its printer preset (its address kept in preset_hosts while Snapmaker Cloud
puts the preset on the bridge) stays a LAN U1: Snapmaker Cloud never moves its spools, and turning Cloud off connects
to it at once. The synthetic Snapmaker Cloud host is never a LAN U1, and Settings > Printer address is always one.
Fakes only: no printer, no Spoolman, no Snapmaker Cloud."""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import settings  # noqa: E402
import snapcloud  # noqa: E402
from test_owner_items_3 import OLD, SN1  # noqa: E402
from test_review_r4 import PresetAddressTests  # noqa: E402

BRIDGE = "127.0.0.1:8766"


class PresetOnlyU1Tests(PresetAddressTests):
    def on_bridge(self):
        """Shop A's U1 (10.0.0.5) kept, the preset on the bridge, Snapmaker Cloud on with U1 SN1 chosen."""
        ns, store = self.window("Shop A", "10.0.0.5", "ka")
        self.cloud(store, True)
        self.assertEqual(ns["apply_host"](ns["host_plan"](store.effective())), "Shop A")
        ns, store = self.window("Shop A", BRIDGE, ns["bridge_key"]())
        store.update({"printer_name": OLD})
        return ns, store

    def test_cloud_never_takes_the_spools_of_a_u1_known_from_its_preset_alone(self):
        ns, store = self.on_bridge()
        cfg = store.effective()
        self.assertEqual(ns["lan_locations"](cfg), [{"host": "10.0.0.5", "name": OLD}])
        page = ns["U1ControlPage"]()
        with mock.patch.dict(ns, {"cloud_use": lambda cfg: "%s@me#1" % SN1}):
            target = page._target()
        self.assertEqual(target.name, settings.cloud_label(SN1))   # its own name: nothing moves
        self.assertEqual(target.moved_to, "")
        self.assertIn(OLD, target.others)

    def test_cloud_off_connects_to_the_kept_u1_before_the_preset_is_restored(self):
        ns, store = self.on_bridge()
        self.cloud(store, False)
        self.assertEqual(ns["preset_address"](), ("10.0.0.5", "ka"))

    def test_the_printer_agent_connects_to_the_kept_u1_with_cloud_off(self):
        ns, store = self.on_bridge()
        self.cloud(store, False)
        agent = ns["U1Agent"]()
        self.addCleanup(agent.on_unload)
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=BRIDGE)
        with mock.patch.dict(ns, {"Moonraker": mock.Mock()}), \
                mock.patch.object(type(agent), "_poll", lambda *a: None), \
                mock.patch.object(type(agent), "_refresh_catalog", lambda self: None):
            self.assertEqual(agent.connect_printer(conn), 0)
        self.assertEqual(agent.host, "10.0.0.5")

    def test_another_preset_without_a_kept_address_still_has_none(self):
        ns, store = self.on_bridge()
        ns_c, store_c = self.window("Shop C", BRIDGE)
        self.cloud(store_c, False)
        with self.assertRaises(ValueError):
            ns_c["preset_address"]()


class LanDefaultTests(PresetAddressTests):
    def test_the_cloud_host_is_never_a_lan_u1(self):
        ns, _ = self.window("Shop A", "10.0.0.5")
        cfg = {"host": "", "printers": [], "printer_name": OLD, "cloud_printer": {"sn": SN1}, "cloud_links_moved": []}
        self.assertEqual(ns["lan_default"](cfg, snapcloud.HOST), "")
        known = settings.printer_locations(cfg, ns["lan_default"](cfg, snapcloud.HOST))
        self.assertEqual(known, [{"host": snapcloud.host_for(SN1), "name": settings.cloud_label(SN1)}])
        self.assertEqual(ns["job_label"](snapcloud.host_for(SN1), "", cfg, known), OLD)   # no LAN U1 has it
        self.assertEqual(settings.other_labels(known, snapcloud.host_for(SN1)), ())

    def test_the_fixed_address_is_a_lan_u1_through_the_bridge_too(self):
        ns, _ = self.window("Shop A", BRIDGE)
        cfg = {"host": "192.168.1.5", "printers": [], "printer_name": OLD, "cloud_printer": {"sn": SN1},
               "cloud_links_moved": []}
        known = settings.printer_locations(cfg, ns["lan_default"](cfg, ""))   # bridged: no preset address
        self.assertIn({"host": "192.168.1.5", "name": OLD}, known)
        self.assertEqual(ns["job_label"](snapcloud.host_for(SN1), "", cfg, known), settings.cloud_label(SN1))
        self.assertIn(OLD, settings.other_labels(known, snapcloud.host_for(SN1)))

    def test_a_connected_lan_u1_beats_a_kept_address(self):
        ns, _ = self.window("Shop A", "10.0.0.7")
        cfg = {"host": "", "printers": [], "preset_hosts": {"Shop A": {"host": "10.0.0.5", "api_key": ""}}}
        self.assertEqual(ns["lan_default"](cfg, "10.0.0.7"), "10.0.0.7")
        self.assertEqual(ns["lan_default"](cfg, snapcloud.HOST), "10.0.0.5")
        self.assertEqual(ns["lan_default"](cfg, snapcloud.HOST, kept=False), "")   # the one-time move never guesses
        cfg["printers"] = [{"name": "Shop", "host": "10.0.0.9", "api_key": ""}]
        self.assertEqual(ns["lan_default"](cfg, snapcloud.HOST), "")   # kept only while nothing else names a U1


del PresetAddressTests   # run once, in test_review_r4

if __name__ == "__main__":
    unittest.main()
