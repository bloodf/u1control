"""The U1's OrcaSlicer model_id (GitHub #193): OrcaSlicer 2.5.x profiles say "797581801", OrcaSlicer main (2.6) renamed it
"snapmaker-snapmaker-u1" (OrcaSlicer#18146). The id is read from the Snapmaker profile OrcaSlicer loaded, else the
bundled one, else worked out from OrcaSlicer's version, so both work with nothing to set. Profiles here are written in
the 2.5.3 and 2.6 shapes; no OrcaSlicer is run.
Run: python3 -m unittest tests/test_model_id.py -v"""

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import agent  # noqa: E402
import fakes  # noqa: E402

V253 = {"type": "machine_model", "name": "Snapmaker U1", "model_id": "797581801", "nozzle_diameter": "0.4;0.2;0.6;0.8"}
V26 = {**V253, "model_id": "snapmaker-snapmaker-u1"}


def folder(test, profile=None, raw=None):
    d = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, d, ignore_errors=True)
    if profile is not None or raw is not None:
        path = os.path.join(d, agent.U1_PROFILE)
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps(profile))
    return d


class ModelId(unittest.TestCase):
    def test_from_the_loaded_profile(self):
        self.assertEqual(agent.model_id([folder(self, V253)], "2.6.0"), "797581801")   # the profile wins over the version
        self.assertEqual(agent.model_id([folder(self, V26)], "2.5.3"), "snapmaker-snapmaker-u1")

    def test_loaded_profile_before_the_bundled_one(self):
        self.assertEqual(agent.model_id([folder(self, V26), folder(self, V253)]), "snapmaker-snapmaker-u1")
        self.assertEqual(agent.model_id([folder(self), folder(self, V26)]), "snapmaker-snapmaker-u1")   # none loaded yet

    def test_unusable_profiles_fall_through(self):
        for raw in ("{", "[]", json.dumps({"model_id": ""}), json.dumps({"model_id": "bad id"}), json.dumps({"model_id": 7})):
            with self.subTest(raw=raw):
                self.assertEqual(agent.model_id([folder(self, raw=raw)], "2.6.0-dev"), "snapmaker-snapmaker-u1")

    def test_by_version_then_the_25_id(self):
        for version, want in (("2.5.3", "797581801"), ("2.5.4", "797581801"), ("2.6.0-dev", "snapmaker-snapmaker-u1"),
                              ("2.6.0", "snapmaker-snapmaker-u1"), ("3.0.0", "snapmaker-snapmaker-u1"), ("", "797581801"),
                              ("dev", "797581801")):
            self.assertEqual(agent.model_id([], version), want, version)

    def test_status_push_carries_it(self):
        view = {"state": "standby", "extruders": [], "heads": [], "rfid": []}
        self.assertEqual(agent.push_status(view, printer_type="snapmaker-snapmaker-u1")["print"]["printer_type"],
                         "snapmaker-snapmaker-u1")


class Installed(unittest.TestCase):
    """Through the built wheel laid out as OrcaSlicer installs it: <data>/orca_plugins/... next to <data>/system."""

    @classmethod
    def setUpClass(cls):
        import build
        import pathlib
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def install(self, profile):
        import zipfile
        data = folder(self)
        root = os.path.join(data, "orca_plugins", "_subscribed", "user-1", "key-1")
        os.makedirs(os.path.join(root, "__whl_extracted__"))
        with open(os.path.join(root, ".install_state.json"), "w") as f:
            f.write("{}")
        with zipfile.ZipFile(self.artifact) as z:
            z.extractall(os.path.join(root, "__whl_extracted__"))
        if profile is not None:
            path = os.path.join(data, "system", agent.U1_PROFILE)
            os.makedirs(os.path.dirname(path))
            with open(path, "w") as f:
                json.dump(profile, f)
        orca = fakes.install_orca()
        ns = fakes.load_wheel(os.path.join(root, "__whl_extracted__"))
        ns["log"] = lambda *a: None
        return orca, ns, data

    def test_26_profile_reaches_discovery_and_detect(self):
        orca, ns, data = self.install(V26)
        a = ns["U1Agent"]()
        found = []
        a.set_on_ssdp_msg_fn(lambda text: found.append(json.loads(text)))
        a.host = "10.0.0.5"
        a.start_discovery(True, False)
        detect = type("Detect", (), {})()
        a.bind_detect("10.0.0.5", "secure", detect)
        self.assertEqual((found[-1]["dev_type"], detect.model_id), ("snapmaker-snapmaker-u1",) * 2)

    def test_253_profile_and_the_read_asked_for_at_load(self):
        orca, ns, data = self.install(V253)
        self.assertEqual(ns["u1_model_id"](), "797581801")
        ns["U1Control"]().register_capabilities()
        self.assertIn(os.path.join(data, "system", agent.U1_PROFILE), orca.permission_requests[-1]["fs_read"])

    def test_without_a_profile_the_version_decides(self):
        orca, ns, data = self.install(None)
        orca.host.app_info = lambda: {"version": "2.6.0-dev"}
        self.assertEqual(ns["u1_model_id"](), "snapmaker-snapmaker-u1")
        ns["U1Control"]().register_capabilities()   # no system/ folder yet: nothing asked for there
        self.assertFalse([p for p in orca.permission_requests[-1]["fs_read"] if p.startswith(data)])
        self.assertEqual(len(ns["job_read_grants"]()), len(set(ns["job_read_grants"]())))


if __name__ == "__main__":
    unittest.main()
