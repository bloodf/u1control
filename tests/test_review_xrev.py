"""Outside review (2026-12): Codex and agy findings on u1control, one test each, against the current code."""

import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "u1control")
sys.path[:0] = [SRC, os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

fakes.install_orca()

import bridge  # noqa: E402
import files  # noqa: E402
import locks  # noqa: E402
import settings  # noqa: E402
import test_printer_picker as picker  # noqa: E402
from test_multi_window import OtherWindow  # noqa: E402


class SettingsNeverWriteUnlocked(unittest.TestCase):
    """Codex finding 3 and the no-unlocked-write policy: a save that can't have the lock between windows fails, it
    never writes from what it read without the lock."""

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "settings.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"camera_fps": 2, "ui_theme": "auto"}, f)
        self.logs = []

    def test_codex_schedule_loses_nothing(self):
        """Codex's repro: both stores read, one saves camera_fps, the other saves ui_theme from its old read."""
        first, second = settings.Store(self.path), settings.Store(self.path)
        read, first_done = settings.Store._read, threading.Event()
        started = threading.Event()

        def slow_read(store):
            value = read(store)
            if store is first:
                started.set()
                time.sleep(0.3)   # the other window tries to save meanwhile
            return value
        with mock.patch.object(settings.Store, "_read", slow_read):
            a = threading.Thread(target=lambda: (first.update({"camera_fps": 10}), first_done.set()))
            a.start()
            started.wait(5)
            second.update({"ui_theme": "dark"})
            a.join(5)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"camera_fps": 10, "ui_theme": "dark"})

    def test_a_window_holding_the_lock_too_long_fails_the_save_and_writes_nothing(self):
        OtherWindow(self, self.path + ".lock")
        store = settings.Store(self.path, log=self.logs.append)
        with mock.patch.object(locks, "WAIT", 0.2), self.assertRaises(settings.Busy) as e:
            store.update({"ui_theme": "dark"})
        self.assertIn("another OrcaSlicer window", str(e.exception))
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"camera_fps": 2, "ui_theme": "auto"})
        self.assertEqual(store.effective()["ui_theme"], "auto")
        self.assertTrue(any("not saved" in m for m in self.logs))

    def test_a_folder_that_cannot_hold_the_lock_file_fails_the_save(self):
        store = settings.Store(self.path, log=self.logs.append)
        with mock.patch("locks._open", side_effect=PermissionError(13, "read-only")), self.assertRaises(settings.Busy):
            store.update({"ui_theme": "dark"})
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["ui_theme"], "auto")

    def test_settings_without_a_file_need_no_lock(self):
        box = {"text": "{}"}
        store = settings.Store(load=lambda: box["text"], save=lambda t: box.update(text=t))
        with mock.patch("locks._open", side_effect=PermissionError(13, "no folder")):
            store.update({"ui_theme": "dark"})
        self.assertEqual(json.loads(box["text"])["ui_theme"], "dark")


class LongDownloadNames(unittest.TestCase):
    """Codex finding 4: a printer file name of 255 bytes plus ".part" went past the file-name limit."""

    class Client:
        def __init__(self, data=b"G90\n"):
            self.data = data

        def download_to(self, path, open_out):
            with open_out() as out:
                out.write(self.data)

    def service(self, client=None):
        svc = files.FilesMixin()
        svc._client = lambda: client or self.Client()
        return svc

    def test_a_255_byte_name_downloads_under_a_name_that_fits(self):
        folder = tempfile.mkdtemp()
        for name in ("x" * 249 + ".gcode", "é" * 124 + ".gcode", "打" * 80 + ".mp4"):
            with self.subTest(name=name[:3]), mock.patch.object(files, "download_folder", return_value=folder):
                saved = self.service().cmd_download("gcodes/" + name)
                base = os.path.basename(saved)
                self.assertLessEqual(len(base.encode("utf-8")), 255)
                self.assertEqual(os.path.splitext(base)[1], os.path.splitext(name)[1])
                with open(saved, "rb") as f:
                    self.assertEqual(f.read(), b"G90\n")
        self.assertEqual([n for n in os.listdir(folder) if n.endswith(".part")], [])

    def test_a_second_copy_of_a_long_name_still_fits(self):
        folder = tempfile.mkdtemp()
        name = "y" * 249 + ".gcode"
        with mock.patch.object(files, "download_folder", return_value=folder):
            a = self.service().cmd_download("gcodes/" + name)
            b = self.service().cmd_download("gcodes/" + name)
        self.assertNotEqual(a, b)
        self.assertTrue(all(len(os.path.basename(p).encode()) <= 255 for p in (a, b)))

    def test_an_interrupted_download_keeps_a_short_part_file(self):
        folder = tempfile.mkdtemp()

        class Broken:
            def download_to(self, path, open_out):
                with open_out() as out:
                    out.write(b"G9")
                raise OSError("connection reset")
        with mock.patch.object(files, "download_folder", return_value=folder), \
                self.assertRaises(files.PrinterError) as e:
            self.service(Broken()).cmd_download("gcodes/" + "z" * 249 + ".gcode")
        parts = [n for n in os.listdir(folder) if n.endswith(".part")]
        self.assertEqual(len(parts), 1)
        self.assertIn(parts[0], str(e.exception))


class IconWithoutTempProbe(unittest.TestCase):
    """agy finding 1: the tab icon looked up tempfile.gettempdir(), whose first call writes probe files outside the
    plugin's storage, which OrcaSlicer's audit hook refuses before permissions are granted."""

    def test_the_icon_never_asks_tempfile_for_its_folder(self):
        orca = fakes.install_orca()
        whl = pathlib.Path(ROOT, "dist", "u1control_any.whl")
        if not whl.exists():
            import build
            whl = build.build(out_dir=pathlib.Path(tempfile.mkdtemp()))
        ns = fakes.load_wheel(whl)
        with mock.patch("tempfile.gettempdir", side_effect=AssertionError("tempfile.gettempdir() called")):
            path = ns["U1ControlPage"]().get_icon()
            self.assertTrue(path.startswith(orca.host.plugin.storage()))
            orca.host.plugin.storage = lambda: (_ for _ in ()).throw(RuntimeError("no storage"))
            fallback = ns["U1ControlPage"]().get_icon()
        self.assertTrue(fallback.endswith("u1control-icon.png"))


class EditPrinterReadsPresetsOnTheUiThread(unittest.TestCase):
    """agy finding 2: Edit printer's worker thread built the config message, which reads OrcaSlicer's presets."""
    setUpClass = classmethod(picker.PipelineTests.setUpClass.__func__)

    def setUp(self):
        picker.PipelineTests.setUp(self)
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append

    def test_no_preset_read_off_the_calling_thread(self):
        main, off = threading.current_thread(), []
        real = self.orca.host.preset_bundle

        def bundle():
            if threading.current_thread() is not main:
                off.append(threading.current_thread().name)
            return real()
        self.orca.host.preset_bundle = bundle
        self.page.on_message({"id": 7, "type": "printers", "value": [{"name": "Garage", "host": self.a.host, "api_key": ""}]})
        self.page.on_message({"id": 8, "type": "printer_edit", "host": self.a.host, "name": "Shed", "address": self.a.host})
        deadline = time.time() + 10
        while time.time() < deadline and not any(m.get("type") == "reply" and m.get("id") == 8 for m in self.posted):
            time.sleep(0.02)
        self.assertTrue(any(m.get("type") == "reply" and m.get("id") == 8 and "result" in m for m in self.posted))
        self.assertTrue(any(m.get("type") == "config" for m in self.posted))
        self.assertEqual(off, [])


class BridgeKeyFile(unittest.TestCase):
    """agy finding 3: a key file that isn't ASCII (a BOM an editor added) was read as "can't read it right now",
    so no new key was ever made and the bridge stayed locked."""

    def test_a_key_file_with_a_bom_or_other_bytes_counts_as_no_key(self):
        folder = tempfile.mkdtemp()
        for data in (b"\xef\xbb\xbf" + bridge.new_key().encode("ascii"), b"\xff\xfe\x00k", "clé".encode("utf-8")):
            with self.subTest(data=data[:4]):
                with open(os.path.join(folder, bridge.KEY_FILE), "wb") as f:
                    f.write(data)
                self.assertIsNone(bridge.read_key(folder, missing=None))

    def test_a_key_file_that_cannot_be_opened_now_is_still_kept(self):
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, bridge.KEY_FILE), "w", encoding="ascii") as f:
            f.write(bridge.new_key())
        with mock.patch("builtins.open", side_effect=PermissionError(13, "locked")):
            self.assertEqual(bridge.read_key(folder, missing=None), "")


if __name__ == "__main__":
    unittest.main()
