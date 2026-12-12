"""Review round 5 #7: after the upload (it can take minutes) the print bridge reads the U1 again before it starts the
print. A toolhead that changed (filament, colour, brand, spool, loaded or not), a toolhead map that changed, or a U1
that got busy meanwhile: the file stays on the U1, nothing is started, and OrcaSlicer is told what changed, so the user
checks and presses Print again. Nothing changed: the print starts as before. Fake U1 only."""

import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402


class BridgeRecheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pathlib
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        fakes.install_orca(storage=storage.name)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.ns["U1Control"]().register_capabilities()
        self.addCleanup(self.ns["stop_bridge"])
        self.path = os.path.join(storage.name, "job.gcode")
        with open(self.path, "w", newline="") as f:
            f.write(SAMPLE)
        self.ns["get_store"](None).update({"host": self.fake.host})

    def send(self, during_upload=None):
        """Print through the bridge to the fake U1; `during_upload` changes the U1 while the file goes up."""
        real = self.ns["Moonraker"].upload

        def upload(client, *a, **kw):
            answer = real(client, *a, **kw)
            if during_upload:
                during_upload()
            return answer
        with mock.patch.object(self.ns["Moonraker"], "upload", upload):
            return self.ns["_bridge_upload"](self.path, "part.gcode", 1, True)

    def refused(self, during_upload):
        with self.assertRaises(self.ns["bridge"].Refused) as e:
            self.send(during_upload)
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(self.fake.started, [], "nothing started")
        self.assertIn("part.gcode", self.fake.uploads, "the file stays on the U1")
        return str(e.exception)

    def test_nothing_changed_the_print_starts(self):
        self.send()
        self.assertEqual(self.fake.started, ["part.gcode"])

    def test_another_filament_on_a_toolhead_stops_the_start_and_says_what_changed(self):
        def swap():
            self.fake.task["filament_type"][1] = "TPU"
        message = self.refused(swap)
        self.assertIn("T2", message)
        self.assertIn("PETG → TPU", message)
        self.assertIn("Print again", message)

    def test_another_colour_stops_the_start(self):
        def recolour():
            self.fake.task["filament_color_rgba"][0] = "00FF00FF"
        self.assertIn("T1", self.refused(recolour))

    def test_a_toolhead_emptied_stops_the_start(self):
        def unload():
            self.fake.task["filament_exist"][3] = False
            self.fake.task["filament_type"][3] = "NONE"
        self.assertIn("T4", self.refused(unload))

    def test_a_toolhead_map_set_meanwhile_stops_the_start(self):
        def remap():
            self.fake.task["extruder_map_table"] = [1, 0, 2, 3]
        self.assertIn("toolhead map", self.refused(remap))

    def test_a_u1_that_got_busy_meanwhile_stores_the_file_and_starts_nothing(self):
        def busy():
            self.fake.state = "printing"
        self.refused(busy)

    def test_a_u1_busy_before_the_upload_and_done_after_still_starts_nothing(self):
        self.fake.state = "printing"   # its part may still be on the bed

        def finished():
            self.fake.state = "complete"
        self.refused(finished)

    def test_another_multiace_route_stops_the_start(self):
        ace = {"mode": "multi", "units": [], "heads": {"0": [0, 1]}}
        with mock.patch.object(self.ns["u1"], "ace_view", side_effect=[ace, {**ace, "heads": {"0": [0, 2]}}]):
            self.assertIn("toolhead map", self.refused(None))

    def test_a_left_over_map_under_multiace_stops_the_start(self):
        ace = {"mode": "multi", "units": [], "heads": {"0": [0, 1]}}
        self.fake.task["extruder_map_table"] = [1, 0, 2, 3]   # sent for a print that never started; unchanged since
        with mock.patch.object(self.ns["u1"], "ace_view", side_effect=[ace, ace]):
            self.assertIn("toolhead map from a print that didn't start", self.refused(None))

    def test_multiace_switched_on_during_the_upload_stops_the_start(self):
        ace = {"mode": "multi", "units": [], "heads": {"0": [0, 1]}}
        with mock.patch.object(self.ns["u1"], "ace_view", side_effect=[None, ace]):
            self.assertIn("toolhead map changed", self.refused(None))

    def test_multiace_switched_off_during_the_upload_stops_the_start(self):
        ace = {"mode": "multi", "units": [], "heads": {"0": [0, 1]}}
        with mock.patch.object(self.ns["u1"], "ace_view", side_effect=[ace, None]):
            self.assertIn("toolhead map changed", self.refused(None))

    def test_no_answer_after_the_upload_says_the_file_is_there(self):
        def gone():
            self.fake.close()
        self.assertIn("the file is on the U1", self.refused(gone))

    def test_send_only_never_reads_the_u1_again(self):
        def swap():
            self.fake.task["filament_type"][1] = "TPU"
        real = self.ns["Moonraker"].upload

        def upload(client, *a, **kw):
            answer = real(client, *a, **kw)
            swap()
            return answer
        with mock.patch.object(self.ns["Moonraker"], "upload", upload):
            self.ns["_bridge_upload"](self.path, "part.gcode", 1, False)
        self.assertIn("part.gcode", self.fake.uploads)
        self.assertEqual(self.fake.started, [])


class BridgeRecheckCloudTests(BridgeRecheckTests):
    """The same check through Snapmaker Cloud (the account's U1 chosen): a toolhead changed meanwhile starts nothing."""

    def setUp(self):
        super().setUp()
        self.ns["get_store"](None).update({"snapmaker_cloud": True, "cloud_printer": {"sn": "SN1", "id": "42", "name": "Shop"}})
        self.client = self.ns["Moonraker"](self.fake.host, "", timeout=10)
        self.client.hostname = "Shop"
        patch = mock.patch.dict(self.ns, {"cloud_client": lambda cfg: self.client, "_cloud_stored": lambda *a: None})
        patch.start()
        self.addCleanup(patch.stop)

    def test_through_the_cloud_a_toolhead_changed_meanwhile_starts_nothing(self):
        def swap():
            self.fake.task["filament_type"][1] = "TPU"
        message = self.refused(swap)
        self.assertIn("T2", message)

    def test_through_the_cloud_nothing_changed_the_print_starts(self):
        self.send()
        self.assertEqual(self.fake.started, ["part.gcode"])


for _name in [n for n in dir(BridgeRecheckTests) if n.startswith("test_")]:   # the LAN class runs those
    setattr(BridgeRecheckCloudTests, _name, None)


if __name__ == "__main__":
    unittest.main()
