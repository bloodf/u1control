"""Outside review round 2b (2026-12): agy 1-4 and Codex 1-2 on u1control 0.31.0, one test each."""

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

fakes.install_orca()

import bridge  # noqa: E402
import files  # noqa: E402
import settings  # noqa: E402
import usage  # noqa: E402
from test_multi_window import OtherWindow  # noqa: E402
import test_u1control  # noqa: E402  (as a module: its own tests don't run twice here)


class BusyPrintSetup(unittest.TestCase):
    """agy 1 and 2: print setup straight to the U1 (the preset's own Moonraker, no bridge) while it prints."""
    setUpClass = classmethod(test_u1control.PluginTests.setUpClass.__func__)
    setUp = test_u1control.PluginTests.setUp
    load = test_u1control.PluginTests.load

    def ctx(self, host, name="part.gcode"):
        return types.SimpleNamespace(step="post", gcode_path=self.path, host=host, output_name=name,
                                     config_value=lambda k: {"print_host": self.fake.host}.get(k, ""))

    def test_the_name_the_u1_is_printing_is_refused_before_anything_is_written(self):
        self.fake.state = "printing"   # FakePrinter prints a.gcode
        _, ns = self.load()
        before = Path(self.path).read_text(encoding="utf-8")
        result = ns["U1PrintSetup"]().execute(self.ctx("OctoPrint", "a.gcode"))
        self.assertEqual(result.status, "failure")
        self.assertIn("a.gcode", result.message)
        self.assertEqual(Path(self.path).read_text(encoding="utf-8"), before)   # no overwrite before upload
        self.assertEqual(self.fake.scripts, [])

    def test_another_name_on_a_busy_u1_says_the_printer_decides_about_starting(self):
        """OrcaSlicer uploads it itself, and with Print it asks the U1 to print: what happens then is the printer's
        call, so the message never says nothing is started."""
        self.fake.state = "printing"
        _, ns = self.load()
        result = ns["U1PrintSetup"]().execute(self.ctx("OctoPrint"))
        self.assertEqual(result.status, "success", result.message)
        self.assertNotIn("nothing is started", result.message)
        self.assertIn("busy", result.message)
        self.assertEqual(self.fake.scripts, [])

    def test_settings_another_window_holds_never_fail_a_print_already_set_up(self):
        _, ns = self.load(answer={"map": {}, "prefs": {"bed_level": True}, "purifier": "auto", "remember": True})
        remembered = []
        real = ns["service"]

        def svc(*a, **k):
            s = real(*a, **k)
            s.remember_job = lambda *a, **k: remembered.append(a)
            return s
        ns["service"] = svc
        store = ns["get_store"](None)
        with mock.patch.object(type(store), "update", side_effect=ns["settings"].Busy("another window")):
            result = ns["U1PrintSetup"]().execute(self.ctx("OctoPrint"))
        self.assertEqual(result.status, "success", result.message)
        self.assertTrue(self.fake.scripts)   # the pre-print script went
        self.assertEqual(len(remembered), 1)   # and the job is still followed for Spoolman


class BridgeKeyFolder(unittest.TestCase):
    """agy 3: a fresh install's storage folder may not exist yet when the bridge makes its key."""

    def test_the_key_is_made_in_a_folder_that_does_not_exist_yet(self):
        folder = os.path.join(tempfile.mkdtemp(), "not", "yet")
        key = bridge.key_for(folder)
        self.assertTrue(key)
        self.assertEqual(bridge.read_key(folder), key)
        other = os.path.join(tempfile.mkdtemp(), "also", "new")
        self.assertEqual(bridge.write_key(other, key), key)
        self.assertEqual(bridge.read_key(other), key)


class DownloadNameDots(unittest.TestCase):
    """agy 4: a name of dots after the cut to the byte budget is no name."""

    def test_a_name_that_is_only_dots_after_fitting_becomes_download(self):
        self.assertEqual(files._local_name("gcodes/" + "." * 245 + "x"), "download")
        self.assertEqual(files._local_name("gcodes/..."), "download")
        self.assertEqual(files._local_name("gcodes/.hidden.gcode"), ".hidden.gcode")


class SecondWindowLedger(unittest.TestCase):
    """Codex 1: a window that doesn't own the print ledger must not book Spoolman use it can't record; once the
    owner window closes, it takes the ledger over without losing the owner's jobs."""

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "usage_ledger.json")

    def job(self, name):
        return usage.Job("printer-a", "", name, {0: 2.0}, None, "U1", "http://box:7912", True)

    def disk(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_booking_waits_while_another_window_owns_the_ledger_then_takes_it_over(self):
        theirs = self.job("theirs.gcode")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"version": usage.LEDGER_VERSION, "jobs": [theirs.to_dict()], "unconfirmed": []}, f)
        owner = OtherWindow(self, self.path + ".lock")
        ledger = usage.Ledger(usage.LedgerStore(self.path, log=lambda m: None))
        self.addCleanup(ledger.store.close)
        mine = self.job("mine.gcode")
        ledger.add(mine)
        self.assertFalse(ledger.begin_use(mine, 0, 2.0))   # no durable record: nothing may be sent to Spoolman
        self.assertIn("another OrcaSlicer window", ledger.save_error)
        self.assertEqual([j["path"] for j in self.disk()["jobs"]], ["theirs.gcode"])   # the owner's file untouched
        owner.close()
        self.assertTrue(ledger.begin_use(mine, 0, 2.0))   # the owner is gone: this window keeps the ledger now
        self.assertEqual(ledger.save_error, "")
        saved = self.disk()
        self.assertEqual(sorted(j["path"] for j in saved["jobs"]), ["mine.gcode", "theirs.gcode"])
        self.assertEqual(next(j for j in saved["jobs"] if j["path"] == "mine.gcode")["sending"], {"0": 2.0})


class SettingsBeforePermissions(unittest.TestCase):
    """Codex 2: reading damaged settings at registration (before OrcaSlicer's permissions) writes nothing; the copy
    of the damaged file is kept by the first save."""

    def test_a_damaged_file_is_copied_only_when_settings_are_saved(self):
        path = os.path.join(tempfile.mkdtemp(), "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"host": "10.0.0.5", "api_key": "k1"')
        writes = []
        real_open = open

        def spy(file, mode="r", *a, **k):
            if any(c in mode for c in "wax+"):
                writes.append(os.path.basename(str(file)))
            return real_open(file, mode, *a, **k)
        logs = []
        with mock.patch("builtins.open", spy):
            store = settings.Store(path, log=logs.append)
            store.effective()
        self.assertEqual(writes, [])
        self.assertFalse(os.path.exists(path + ".bak"))
        self.assertTrue(any("settings.json" in m for m in logs))
        store.update({"ui_theme": "dark"})
        with open(path + ".bak", encoding="utf-8") as f:
            self.assertIn('"api_key": "k1"', f.read())


if __name__ == "__main__":
    unittest.main()
