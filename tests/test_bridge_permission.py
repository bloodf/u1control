"""The print bridge's network permission on OrcaSlicer 2.5.3: register_capabilities runs on orca.base (no get_config)
and before plugin.storage() answers, so the saved printers and 127.0.0.1 were never asked for at load; the bridge's
socket was then refused with no prompt and Print and Send ended in curl's "Connection refused" on port 8766.
Fake orca host and fake U1s on 127.0.0.1; never a real printer.
Run: python3 -m unittest tests/test_bridge_permission.py -v"""

import os
import pathlib
import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402

TWO = [{"name": "Left", "host": "10.0.0.5", "api_key": ""}, {"name": "Right", "host": "u1-right.test:7125", "api_key": ""}]


def no_storage():
    raise RuntimeError("plugin.storage() must be called from a plugin callback")


class LoadTimeGrants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.tmp = tempfile.mkdtemp()
        cls.artifact = str(build.build(out_dir=pathlib.Path(cls.tmp)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def cloud_install(self, settings_text):
        """The wheel laid out as OrcaSlicer installs a cloud plugin, with its storage folder next to it."""
        data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        root = os.path.join(data, "orca_plugins", "_subscribed", "user-1", "key-1")
        os.makedirs(os.path.join(root, "__whl_extracted__"))
        os.makedirs(os.path.join(data, "system"))
        with open(os.path.join(root, ".install_state.json"), "w") as f:
            f.write("{}")
        with zipfile.ZipFile(self.artifact) as z:
            z.extractall(os.path.join(root, "__whl_extracted__"))
        storage = os.path.join(data, "orca_plugins", "plugin_data", "_subscribed", "user-1", "key-1")
        os.makedirs(storage)
        with open(os.path.join(storage, "settings.json"), "w") as f:
            f.write(settings_text)
        return os.path.join(root, "__whl_extracted__"), storage

    def register(self, package):
        orca = fakes.install_orca()
        orca.host.plugin.storage = no_storage   # OrcaSlicer 2.5.3 in register_capabilities
        ns = fakes.load_wheel(package)
        logged = []
        ns["log"] = logged.append
        ns["U1Control"]().register_capabilities()   # fakes' orca.base is object: no get_config, as in 2.5.3
        return orca, ns, logged

    def test_saved_printers_and_the_bridge_are_asked_for_at_load(self):
        import json
        package, storage = self.cloud_install(json.dumps({"printers": TWO, "spoolman_url": "http://box:7912"}))
        before = sorted(os.listdir(storage))
        orca, ns, logged = self.register(package)
        network = orca.permission_requests[-1]["network_http"]
        for origin in ("http://10.0.0.5", "http://u1-right.test", "http://box", "http://127.0.0.1"):
            self.assertIn(origin, network)
        self.assertEqual(sorted(os.listdir(storage)), before)   # read only: nothing written before the request
        self.assertFalse([line for line in logged if "get_config" in line or "not readable" in line], logged)
        self.assertIsNone(ns["_store"])   # the load-time read is not kept as the settings store

    def test_without_settings_nothing_on_the_network_is_asked_for(self):
        orca, ns, logged = self.register(self.artifact)   # zip import: no storage folder found from the path
        self.assertEqual(orca.permission_requests[-1]["network_http"], [])   # the bridge is asked for with a second U1 (#198)
        self.assertEqual(ns["_cap_config"](object()), {})
        self.assertFalse([line for line in logged if "get_config" in line], logged)


class BridgeRefused(unittest.TestCase):
    """The bridge's socket refused (no permission): the tab and the print setup say why; once allowed, saving a second
    U1 starts it."""

    @classmethod
    def setUpClass(cls):
        import build
        cls.tmp = tempfile.mkdtemp()
        cls.artifact = str(build.build(out_dir=pathlib.Path(cls.tmp)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.a, self.b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "host_type": "octoprint",
                                               "print_host": "127.0.0.1:0"})
        self.ns = ns = fakes.load_wheel(self.artifact)
        ns["bridge"].DEFAULT_PORT = 0   # a free port: never the real one an OrcaSlicer may hold
        self.addCleanup(fakes.unload_page, self, ns)
        self.page = ns["U1ControlPage"]()
        self.page.posted = []
        self.two = [{"name": "Left", "host": self.a.host, "api_key": ""}, {"name": "Right", "host": self.b.host, "api_key": ""}]

    def refused(self):
        err = PermissionError('Plugin attempted audited operation "socket.__new__" without permission')
        return mock.patch.object(self.ns["bridge"], "_Server", side_effect=err)

    def notices(self):
        return [m["text"] for m in self.page.posted if m.get("type") == "notice"]

    def test_refused_socket_is_said_in_the_tab_and_the_print_setup_then_starts_when_allowed(self):
        self.page._settings().update({"printers": self.two, "active_printer": self.a.host})
        with self.refused():
            self.page.on_load()
            self.assertIsNone(self.ns["_bridge"])
            self.page.on_message({"type": "hello", "id": 1})
            said = [t for t in self.notices() if "print bridge is not running" in t]
            self.assertTrue(said and "socket.__new__" in said[0], self.page.posted)
            fd, path = tempfile.mkstemp(suffix=".gcode")
            os.close(fd)
            self.addCleanup(os.remove, path)
            with open(path, "w", newline="") as f:
                f.write(SAMPLE)
            ctx = types.SimpleNamespace(step="post", gcode_path=path, host="OctoPrint", output_name="part.gcode",
                                        config_value=lambda k: {"print_host": "127.0.0.1:0"}.get(k, ""))
            result = self.ns["U1PrintSetup"]().execute(ctx)
            self.assertEqual(result.status, "failure")
            self.assertIn("print bridge is not running", result.message)
            self.assertEqual((self.a.uploads, self.b.uploads), ({}, {}))
        self.page.posted = []
        self.page.on_message({"type": "printers", "value": self.two})   # allowed now: the next save starts it
        self.assertIsNotNone(self.ns["_bridge"])
        self.assertFalse([t for t in self.notices() if "print bridge" in t], self.page.posted)

    def test_second_u1_saved_at_runtime_starts_the_bridge(self):
        self.page.on_load()
        self.assertIsNone(self.ns["_bridge"])   # one U1: no bridge
        self.page.on_message({"type": "printers", "value": self.two})
        self.assertIsNotNone(self.ns["_bridge"])

    def test_second_u1_saved_while_refused_says_why(self):
        self.page.on_load()
        with self.refused():
            self.page.on_message({"type": "printers", "value": self.two})
        self.assertIsNone(self.ns["_bridge"])
        self.assertTrue([t for t in self.notices() if "print bridge is not running" in t], self.page.posted)


if __name__ == "__main__":
    unittest.main()
