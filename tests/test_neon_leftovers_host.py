"""NEON review leftovers (host side): system presets, the Device tab page's thread, inherits paths, routed G-code,
settings held by another window, the bridge's start, plate extraction, spool links, storage logging, the tab icon."""

import errno
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import agent  # noqa: E402
import bridge  # noqa: E402
import fakes  # noqa: E402
import trays  # noqa: E402
import u1  # noqa: E402
import test_printer_picker as picker  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.dir, ignore_errors=True)

    def test_inherits_never_leaves_the_profile_folder(self):   # M6
        os.makedirs(os.path.join(self.dir, "filament"))
        write(os.path.join(self.dir, "secret.json"), json.dumps({"filament_id": "LEAK", "filament_type": "LEAK"}))
        for parent in ("../secret", "..", "/etc/secret", "sub/secret", "sub\\secret"):
            child = os.path.join(self.dir, "filament", "child.json")
            write(child, json.dumps({"inherits": parent}))
            trays._files.clear()
            self.assertEqual(trays._from_file(child), ("", ""), parent)
        write(os.path.join(self.dir, "filament", "Generic PLA @base.json"), json.dumps({"filament_id": "GFL99", "filament_type": "PLA"}))
        write(child, json.dumps({"inherits": "Generic PLA @base"}))
        trays._files.clear()
        self.assertEqual(trays._from_file(child), ("GFL99", "PLA"))   # a plain name next to it still counts

    def test_route_counts_only_with_this_installs_key(self):   # M9
        path = os.path.join(self.dir, "a.gcode")
        write(path, "G1 X1\n" + bridge.route_line("10.0.0.6", "k1") + "\n")
        self.assertEqual(bridge.resolve_route(bridge.routed_host(path, "k1"), "k1", ["10.0.0.6"]), "10.0.0.6")
        self.assertEqual(bridge.routed_host(path, "k2"), "")   # written by another install: not routed
        write(path, "G1 X1\n" + bridge.ROUTE + "10.0.0.6\n")   # a downloaded file naming a printer
        self.assertEqual(bridge.routed_host(path, "k1"), "")
        write(path, "G1 X1\n" + bridge.ROUTE + "10.0.0.6 #0000000000000000\n")
        self.assertEqual(bridge.routed_host(path, "k1"), "")
        self.assertEqual(bridge.routed_host(path, ""), "")

    def test_plate_gcode_is_capped(self):   # M21
        path = os.path.join(self.dir, "a.gcode.3mf")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Metadata/plate_1.gcode", "G1\n" * 100)
        with mock.patch.object(bridge, "UPLOAD_MAX", 50), tempfile.TemporaryFile() as out, \
                self.assertRaises(agent.JobError):
            agent.plate_gcode(path, 1, out)
        with tempfile.TemporaryFile() as out:
            agent.plate_gcode(path, 1, out)
            self.assertEqual(out.tell(), 300)


class PluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def load(self, **kw):
        orca = fakes.install_orca(**kw)
        ns = fakes.load_wheel(self.artifact)
        return orca, ns

    def test_empty_print_host_never_fills_a_system_preset(self):   # M5; U1-008: says the address to type
        orca, ns = self.load(preset={"name": "Snapmaker U1 (0.4 nozzle)", "printer_model": "Snapmaker U1",
                                     "slicing_pipeline_plugin": '"U1 print setup"'})
        page = ns["U1ControlPage"]()
        page._settings().update({"host": "192.168.1.5", "api_key": "k"})
        bundle = orca.host.preset_bundle()
        current = bundle.current_printer_preset

        def system():
            p = current()
            p.is_system = True
            return p
        bundle.current_printer_preset = system
        self.assertEqual(ns["host_plan"](page._config()),
                         ("Snapmaker U1 (0.4 nozzle)", {}, ns["NO_PRESET_HOST"], "192.168.1.5"))
        self.assertIsNone(ns["apply_host"](("Snapmaker U1 (0.4 nozzle)", {}, ns["NO_PRESET_HOST"], "192.168.1.5")))
        self.assertEqual(orca.printer_calls, [])

    def test_sync_project_keeps_the_heads_type_when_the_tag_has_none(self):   # L14
        _, ns = self.load(filament_names=["Generic PLA @U1"])
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        heads = u1.summarize(fake.status())["heads"]
        seen = []
        real = ns["projectsync"].plan

        def plan(printer, *a, **kw):
            seen.append(printer)
            return real(printer, *a, **kw)
        with mock.patch.object(ns["projectsync"], "plan", plan):
            ns["sync_project"](heads, [{"vendor": "Polymaker", "colour": "#00FF00"}, None, None, None], {})
        self.assertEqual(seen[0][0]["type"], heads[0]["type"])
        self.assertTrue(heads[0]["type"])

    def test_device_page_never_asks_orcaslicer_off_its_thread(self):   # H10
        orca, ns = self.load()
        ns["U1Control"]().register_capabilities()
        threads = []

        def app_language():
            threads.append(threading.current_thread().name)
            return "de_DE"
        orca.host.app_language = app_language
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("html", ns["device_page"]()), name="bridge-req")
        t.start()
        t.join(10)
        self.assertIn("<", box.get("html", ""))
        self.assertNotIn("bridge-req", threads)
        self.assertFalse(ns["in_device"]())

    def test_concurrent_bridge_syncs_bind_once(self):   # M16
        _, ns = self.load()
        ns["U1Control"]().register_capabilities()
        bound, lock = [], threading.Lock()

        class FakeBridge:
            def __init__(self, *a, **kw):
                pass

            def start(self):
                with lock:
                    taken = bool(bound)
                    bound.append(self)
                time.sleep(0.2)
                if taken:   # the port the first one holds: refused once that one is up
                    bound.remove(self)
                    raise OSError(errno.EADDRINUSE, "Address already in use")
                return self

            def stop(self):
                pass
        ns["bridge_wanted"] = lambda cfg: True
        ns["allow_host"] = lambda host: None
        with mock.patch.object(ns["bridge"], "Bridge", FakeBridge):
            threads = [threading.Thread(target=ns["sync_bridge"]) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.addCleanup(ns["stop_bridge"])
        self.assertEqual(len(bound), 1)
        self.assertEqual(ns["_bridge_error"], "")
        self.assertIs(ns["_bridge"], bound[0])

    def test_storage_failure_is_logged_once(self):   # L15a
        orca, ns = self.load()
        logged = []
        ns["log"] = logged.append
        ns["_storage_dir"] = None

        def refuse():
            raise RuntimeError("plugin.storage() must be called from a plugin callback")
        orca.host.plugin.storage = refuse
        for _ in range(3):
            self.assertEqual(ns["_storage"](), "")
        self.assertEqual(len([m for m in logged if "no storage folder" in m]), 1)

    def test_icon_never_writes_through_a_planted_link(self):   # L15b
        storage = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, storage, ignore_errors=True)
        _, ns = self.load(storage=storage)
        victim = os.path.join(storage, "victim.txt")
        write(victim, "keep")
        path = os.path.join(storage, "u1control-icon.png")
        os.symlink(victim, path)
        self.assertEqual(ns["U1ControlPage"]().get_icon(), path)
        with open(victim, "rb") as f:
            self.assertEqual(f.read(), b"keep")
        self.assertFalse(os.path.islink(path))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), ns["_asset"]("icon.png"))
        self.assertEqual(sorted(os.listdir(storage)), ["u1control-icon.png", "victim.txt"])   # no temp file left


class AgentTests(unittest.TestCase):
    setUpClass = PluginTests.__dict__["setUpClass"]

    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.orca = fakes.install_orca()
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["U1Control"]().register_capabilities()
        self.agent = self.ns["U1Agent"]()
        self.addCleanup(self.agent.on_unload)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        write(self.path, SAMPLE)
        self.addCleanup(os.remove, self.path)

    def test_settings_held_elsewhere_never_fail_a_started_print(self):   # M15
        jobs = []
        svc = self.ns["service"]()
        real = svc.remember_job

        def remember_job(*a, **kw):
            jobs.append(a[0])
            return real(*a, **kw)

        def busy(*a, **kw):
            raise self.ns["settings"].Busy("settings.json.lock held by another window")
        self.ns["remember_printer"] = busy
        self.ns["get_store"](self.agent).update({"mode": "expert", "print_dialog": False})
        params = self.orca.printer_agent.PrintParams(filename=self.path, dev_ip=self.fake.host, project_name="part",
                                                     ams_mapping="[0, 1]")
        with mock.patch.object(svc, "remember_job", remember_job):
            self.assertEqual(self.agent.start_local_print(params, None, None), 0)
        self.assertEqual(self.fake.started, ["part.gcode"])
        self.assertEqual(jobs, ["part.gcode"])

    def test_bound_spools_reads_the_connection_under_its_lock(self):   # L11
        self.ns["_service"] = None
        self.agent._links = ([], {})
        done = threading.Event()
        with self.agent._lock:
            threading.Thread(target=lambda: (self.agent._bound_spools(), done.set()), daemon=True).start()
            self.assertFalse(done.wait(0.3))   # waits for a connect or disconnect in progress
        self.assertTrue(done.wait(5))


class ElsewhereTests(unittest.TestCase):
    """Print setup picks a saved U1 other than the preset's (no bridge): U1 Control uploads there itself."""
    setUpClass = classmethod(picker.PipelineTests.setUpClass.__func__)
    setUp, window, run_setup = picker.PipelineTests.setUp, picker.PipelineTests.window, picker.PipelineTests.run_setup

    def test_another_printer_gets_the_file_and_nothing_starts(self):   # M17
        """OrcaSlicer's post-processing step doesn't say whether Print or Send was pressed: a Send must never start."""
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})
        self.window(pick=1)
        result = self.run_setup()
        self.assertEqual(result.status, "failure")   # the only way to stop OrcaSlicer's own upload to the preset's
        self.assertIn("part.gcode", self.b.uploads)
        self.assertEqual(self.b.started, [])
        self.assertIn("Press Print next to it", result.message)
        self.assertEqual((self.a.scripts, self.a.uploads), ([], {}))


if __name__ == "__main__":
    unittest.main()
