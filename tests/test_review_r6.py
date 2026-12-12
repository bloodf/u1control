"""Review round 6: a U1 known only from its printer preset (address kept in preset_hosts while the preset is on the
bridge) is reached through the bridge with Snapmaker Cloud off: the Device tab follows it (_bridge_target), and
Print/Send set it up (_postprocess) and upload to it (_bridge_upload). Fakes only: no printer, no Snapmaker Cloud."""

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

from test_owner_items_3 import OLD  # noqa: E402
from test_review_r4 import PresetAddressTests  # noqa: E402

BRIDGE = "127.0.0.1:8766"


class Stop(Exception):
    pass


class PresetOnlyBridgeTests(PresetAddressTests):
    def on_bridge(self, name="Shop A"):
        """Shop A's U1 (10.0.0.5) kept, the preset on the bridge, Snapmaker Cloud then turned off."""
        ns, store = self.window("Shop A", "10.0.0.5", "ka")
        self.cloud(store, True)
        self.assertEqual(ns["apply_host"](ns["host_plan"](store.effective())), "Shop A")
        ns, store = self.window(name, BRIDGE, ns["bridge_key"]())
        store.update({"printer_name": OLD})
        self.cloud(store, False)
        return ns, store

    def test_bridge_default_falls_back_to_the_kept_u1(self):
        ns, store = self.on_bridge()
        cfg = store.effective()
        self.assertIsNone(ns["bridge_target"](cfg))
        self.assertEqual(ns["bridge_default"](cfg, preset_name="Shop A"),
                         {"name": "", "host": "10.0.0.5", "api_key": "ka"})
        self.assertIsNone(ns["bridge_default"](cfg, preset_name="Shop C"))   # never another preset's U1
        self.assertEqual(ns["bridge_default"](cfg, "10.0.0.5")["host"], "10.0.0.5")   # routed to the kept U1
        self.assertIsNone(ns["bridge_default"](cfg, "10.0.0.9"))   # routed to an unknown U1: refused

    def test_the_device_tab_returns_to_the_kept_u1_when_cloud_goes_off(self):
        ns, store = self.on_bridge()
        agent = ns["U1Agent"]()
        self.addCleanup(agent.on_unload)
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host=BRIDGE)
        with mock.patch.dict(ns, {"Moonraker": mock.Mock()}), \
                mock.patch.object(type(agent), "_poll", lambda *a: None), \
                mock.patch.object(type(agent), "_refresh_catalog", lambda self: None):
            self.assertEqual(agent.connect_printer(conn), 0)
            cloud = types.SimpleNamespace(remote=True)   # it was on Snapmaker Cloud; Cloud is off now
            target = agent._bridge_target(cloud)
        self.assertIsNotNone(target)
        self.assertEqual(target[1:3], ("10.0.0.5", "ka"))

    def test_print_setup_reaches_the_kept_u1(self):
        ns, store = self.on_bridge()
        made = []

        def moonraker(host, key, **kw):
            made.append((host, key))
            raise Stop()
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, path)
        values = {"print_host": BRIDGE, "printer_settings_id": "Shop A"}
        ctx = types.SimpleNamespace(step="post", gcode_path=path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: values.get(k, ""))
        with mock.patch.dict(ns, {"Moonraker": moonraker, "bridge_problem": lambda: ""}):
            with self.assertRaises(Stop):
                ns["U1PrintSetup"]()._postprocess(ctx)
        self.assertEqual(made, [("10.0.0.5", "ka")])

    def test_the_bridge_uploads_to_the_kept_u1(self):
        ns, store = self.on_bridge()
        made = []

        def moonraker(host, key, **kw):
            made.append((host, key))
            raise Stop()
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with mock.patch.dict(ns, {"Moonraker": moonraker}):
            with self.assertRaises(Stop):
                ns["_bridge_upload"](path, "part.gcode", 1, False)
        self.assertEqual(made, [("10.0.0.5", "ka")])


    def test_an_unrouted_upload_never_guesses_between_kept_u1s(self):
        ns, store = self.on_bridge()
        store.update({"preset_hosts": {"Shop B": {"host": "10.0.0.6", "api_key": "kb"}}})   # merged: two kept now
        cfg = store.effective()
        self.assertEqual(len(cfg["preset_hosts"]), 2)
        self.assertIsNone(ns["bridge_default"](cfg))   # no preset known: two candidates, none taken
        self.assertIsNone(ns["bridge_default"](cfg, preset_name=""))
        self.assertEqual(ns["bridge_default"](cfg, preset_name="Shop B")["host"], "10.0.0.6")
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with mock.patch.dict(ns, {"Moonraker": mock.Mock(side_effect=Stop)}):
            with self.assertRaises(ns["bridge"].Refused):
                ns["_bridge_upload"](path, "part.gcode", 1, False)


del PresetAddressTests   # run once, in test_review_r4

if __name__ == "__main__":
    unittest.main()
