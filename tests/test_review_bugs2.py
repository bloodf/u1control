"""Second round of the 2026-12 review: settings written by two windows, damaged files, work-file sweeps, clocks,
malformed numbers and malformed answers. Each test pins the input that showed the problem."""

import io
import json
import math
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

fakes.install_orca()

import agent  # noqa: E402
import extended  # noqa: E402
import gcode  # noqa: E402
import settings  # noqa: E402
import spoolman  # noqa: E402
import u1  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Service  # noqa: E402

PRINTER = {"name": "Garage", "host": "10.0.0.5", "api_key": "k1"}


def folder():
    path = tempfile.mkdtemp()
    return path


class TwoWindows(unittest.TestCase):
    """Two OrcaSlicer windows each hold a Store on the same settings.json."""

    def test_a_second_window_keeps_the_printers_the_first_one_saved(self):
        path = os.path.join(folder(), "settings.json")
        a, b = settings.Store(path), settings.Store(path)
        a.update({"printers": [PRINTER], "host": "10.0.0.5", "api_key": "k1"})
        b.update({"ui_theme": "dark"})
        saved = settings.Store(path).effective()
        self.assertEqual([p["host"] for p in saved["printers"]], ["10.0.0.5"])
        self.assertEqual((saved["host"], saved["api_key"], saved["ui_theme"]), ("10.0.0.5", "k1", "dark"))
        self.assertEqual(b.effective()["printers"][0]["name"], "Garage")   # b sees it too

    def test_concurrent_writers_never_leave_a_broken_file_or_a_temp_file(self):
        path = os.path.join(folder(), "settings.json")
        stores = [settings.Store(path) for _ in range(4)]
        errors = []

        def write(store, n):
            try:
                for i in range(25):
                    store.update({"spoolman_refresh_s": [30, 60, 120, 300][(n + i) % 4]})
            except Exception as e:   # noqa: BLE001 - the test reports any
                errors.append(e)
        threads = [threading.Thread(target=write, args=(s, n)) for n, s in enumerate(stores)]
        [t.start() for t in threads]
        [t.join(10) for t in threads]
        self.assertEqual(errors, [])
        with open(path, encoding="utf-8") as f:
            self.assertIsInstance(json.load(f), dict)
        self.assertEqual([n for n in os.listdir(os.path.dirname(path)) if n not in ("settings.json", "settings.json.lock", "settings.json.prev")], [])


class DamagedSettings(unittest.TestCase):
    def setUp(self):
        self.dir = folder()
        self.path = os.path.join(self.dir, "settings.json")
        self.logs = []

    def store(self):
        return settings.Store(self.path, log=self.logs.append)

    def test_a_corrupt_file_is_kept_as_bak_and_logged(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"host": "10.0.0.5", "api_key": "k1", "printers": [')
        s = self.store()
        self.assertFalse(os.path.exists(self.path + ".bak"))   # reading writes nothing (before OrcaSlicer's permissions)
        self.assertTrue(any("settings.json" in m for m in self.logs))
        s.update({"ui_theme": "dark"})   # the save keeps the damaged file first
        with open(self.path + ".bak", encoding="utf-8") as f:   # the bad file stays for the user to recover
            self.assertIn('"api_key": "k1"', f.read())

    def test_an_empty_or_non_object_file_is_kept_as_bak(self):
        for text in ("", "[1, 2]", "null"):
            with self.subTest(text=text):
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.store().update({"ui_theme": "dark"})
                with open(self.path + ".bak", encoding="utf-8") as f:
                    self.assertEqual(f.read(), text)

    def test_a_file_damaged_while_running_does_not_wipe_the_host_key_and_printers(self):
        s = self.store()
        s.update({"host": "10.0.0.5", "api_key": "k1", "printers": [PRINTER]})
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{")   # another writer crashed mid-file
        s.update({"ui_theme": "dark"})
        saved = settings.Store(self.path).effective()
        self.assertEqual((saved["host"], saved["api_key"], len(saved["printers"])), ("10.0.0.5", "k1", 1))

    def test_a_file_that_cannot_be_read_right_now_does_not_wipe_it(self):
        s = self.store()
        s.update({"host": "10.0.0.5", "api_key": "k1"})
        real_open = open

        def locked(path, *a, **k):
            if str(path) == self.path and "w" not in (a[0] if a else k.get("mode", "r")):
                raise PermissionError(13, "locked by another program")
            return real_open(path, *a, **k)
        with mock.patch("builtins.open", locked):
            s.update({"ui_theme": "dark"})
        saved = settings.Store(self.path).effective()
        self.assertEqual((saved["host"], saved["api_key"], saved["ui_theme"]), ("10.0.0.5", "k1", "dark"))

    def test_a_missing_file_is_just_empty_settings(self):
        s = self.store()
        self.assertEqual(s.effective()["host"], "")
        self.assertFalse(os.path.exists(self.path + ".bak"))
        self.assertEqual(self.logs, [])


class SettingsWrite(unittest.TestCase):
    def test_the_folder_is_made_when_missing(self):
        path = os.path.join(folder(), "new", "deeper", "settings.json")
        settings.Store(path).update({"ui_theme": "dark"})
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["ui_theme"], "dark")

    def test_a_failed_write_leaves_no_temp_file_and_the_old_settings(self):
        d = folder()
        path = os.path.join(d, "settings.json")
        s = settings.Store(path)
        s.update({"host": "10.0.0.5"})
        real = os.replace

        def held(src, dst, *a, **k):   # only this file: other tests' background threads keep writing theirs
            if dst == path:
                raise PermissionError(13, "held by an antivirus")
            return real(src, dst, *a, **k)
        with mock.patch("os.replace", held):
            with self.assertRaises(OSError):
                s.update({"ui_theme": "dark"})
        # the lock between windows stays, and so does the copy of the last good file (U1-040)
        self.assertEqual(sorted(os.listdir(d)), ["settings.json", "settings.json.lock", "settings.json.prev"])
        self.assertEqual(s.effective()["ui_theme"], settings.EXTRA["ui_theme"])
        self.assertEqual(settings.Store(path).effective()["host"], "10.0.0.5")

    def test_a_replace_refused_for_a_moment_is_tried_again(self):
        """Windows refuses os.replace while another window reads or replaces the file."""
        path = os.path.join(folder(), "settings.json")
        real, calls = os.replace, []

        def busy_twice(src, dst, *a, **k):
            if dst != path:   # other tests' background threads write their own files meanwhile
                return real(src, dst, *a, **k)
            calls.append(src)
            if len(calls) <= 2:
                raise PermissionError(13, "Access is denied")
            return real(src, dst)
        with mock.patch("os.replace", busy_twice):
            settings.Store(path).update({"ui_theme": "dark"})
        self.assertEqual(len(calls), 3)
        self.assertEqual(settings.Store(path).effective()["ui_theme"], "dark")

    def test_load_and_save_callables_still_work(self):
        box = {"text": json.dumps({"host": "10.0.0.5"})}
        s = settings.Store(load=lambda: box["text"], save=lambda t: box.update(text=t))
        s.update({"ui_theme": "dark"})
        self.assertEqual(json.loads(box["text"]), {"host": "10.0.0.5", "ui_theme": "dark"})


class JobSweep(unittest.TestCase):
    def test_only_old_job_files_are_removed(self):
        d = folder()
        old, live, other = (os.path.join(d, n) for n in ("job-0a1b.gcode", "job-ffee.gcode", "notes.gcode"))
        for p in (old, live, other):
            with open(p, "w", encoding="utf-8") as f:
                f.write("G1")
        hours_ago = time.time() - 2 * 3600
        os.utime(old, (hours_ago, hours_ago))
        os.utime(other, (hours_ago, hours_ago))
        self.assertEqual(agent.sweep_jobs(d), 1)
        self.assertEqual(sorted(os.listdir(d)), ["job-ffee.gcode", "notes.gcode"])

    def test_a_missing_folder_or_a_file_gone_meanwhile(self):
        self.assertEqual(agent.sweep_jobs(os.path.join(folder(), "nope")), 0)
        d = folder()
        p = os.path.join(d, "job-01.gcode")
        with open(p, "w", encoding="utf-8") as f:
            f.write("G1")
        real = os.stat

        def gone(path, *a, **k):
            if str(path) == p:
                raise FileNotFoundError(2, "gone")
            return real(path, *a, **k)
        with mock.patch("os.stat", gone):
            self.assertEqual(agent.sweep_jobs(d), 0)


class GcodeNumbers(unittest.TestCase):
    def test_nan_inf_and_negative_numbers_are_no_number(self):
        for text in ("nan", "inf", "-inf", "-1", "-0.5", "1e999"):
            with self.subTest(text=text):
                self.assertIsNone(gcode._num(text))
        self.assertEqual((gcode._num("0"), gcode._num("3.5"), gcode._num(" 2 ")), (0.0, 3.5, 2.0))

    def test_a_bare_g28_gets_the_fan_off(self):
        out = gcode.fan_off_while_probing(["PRINT_START", "G28", "G28 X Y", "BED_MESH_CALIBRATE"])
        self.assertEqual(out, ["PRINT_START", "M107 " + gcode.MARK + " fan off while probing", "G28", "G28 X Y",
                               "M107 " + gcode.MARK + " fan off while probing", "BED_MESH_CALIBRATE"])
        self.assertEqual(gcode.fan_off_while_probing(out), out)   # idempotent
        self.assertEqual(gcode.fan_off_while_probing(["PRINT_START", "G28 ; home all"])[1][:4], "M107")

    def test_comma_weights_are_one_per_filament(self):
        """OrcaSlicer writes G-code numbers with a dot whatever the system locale; a comma only separates
        filaments, so "1,5" is two filaments of 1 g and 5 g, never 1.5 g."""
        self.assertEqual(gcode.split_list("1,5", numeric=True), ["1", "5"])
        self.assertEqual(gcode.split_list("3.50,1.20", numeric=True), ["3.50", "1.20"])
        f = gcode.filaments(["T0", "T1"], {"filament_type": "PLA;PETG", "filament used [g]": "1,5"})
        self.assertEqual([x["weight"] for x in f], [1.0, 5.0])


class PrinterReports(unittest.TestCase):
    def test_a_section_that_is_not_an_object_is_skipped(self):
        for bad in ("on", 1, ["x"], True):
            with self.subTest(bad=bad):
                detection = {section: bad for _, _, _, section, _ in u1.DETECTION}
                self.assertEqual(u1.printer_tuning({}, detection), {})
        self.assertEqual(u1.printer_tuning({}, "broken"), {})

    def test_toggle_strings_and_infinite_fans(self):
        key = next(iter(u1.PREF_KEYS))
        for text, want in (("false", False), ("False", False), ("0", False), ("off", False), ("no", False),
                           ("true", True), ("1", True), ("on", True)):
            with self.subTest(text=text):
                self.assertEqual(u1.clean_prefs({key: text}), {key: want})
        self.assertEqual(u1.clean_prefs({key: "maybe"}), {})
        fan = u1.COVER_FANS[0]
        for v in (math.inf, -math.inf, math.nan):
            with self.subTest(fan=v):
                self.assertEqual(u1.clean_prefs({fan: v}), {})
        self.assertEqual(u1.clean_prefs({fan: 150.4, key: 0}), {fan: 100, key: False})


class ServiceInput(unittest.TestCase):
    def setUp(self):
        self.published = []
        self.svc = Service(self.published.append, log=lambda m: None)
        self.addCleanup(self.svc.close)

    def test_a_camera_rate_of_zero_or_nonsense_keeps_the_current_one(self):
        self.svc.set_camera_fps(5)
        for fps in (0, -1, math.inf, math.nan, None, "5", True):
            with self.subTest(fps=fps):
                self.svc.set_camera_fps(fps)
                self.assertEqual(self.svc.frame_interval, 0.2)

    def test_args_that_are_not_an_object_get_an_error_reply(self):
        for args in (["M112"], "M112", 5):
            with self.subTest(args=args):
                self.published.clear()
                self.svc.submit(7, "gcode", args)
                replies = [m for m in self.published if m.get("type") == "reply"]
                self.assertEqual(len(replies), 1)
                self.assertEqual(replies[0]["id"], 7)
                self.assertIn("error", replies[0])


class UploadHeader(unittest.TestCase):
    def test_line_breaks_in_the_file_name_never_reach_the_multipart_header(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        src = os.path.join(folder(), "a.gcode")
        with open(src, "wb") as f:
            f.write(b"G1 X1\n")
        Moonraker(fake.host).upload(src, 'a\r\nX-Evil: 1\r\n\nb.gcode')
        head = fake.last_body.split(b"G1 X1", 1)[0]
        self.assertNotIn(b"X-Evil: 1\r\n", head)
        self.assertEqual(list(fake.uploads), ["a X-Evil: 1 b.gcode"])


class SpoolmanShapes(unittest.TestCase):
    def test_a_vendor_given_as_text_is_its_name(self):
        self.assertEqual(spoolman.spool_view({"id": 1, "filament": {"vendor": "Elegoo"}})["vendor"], "Elegoo")
        for vendor in (None, "", 5, [], {"name": ""}):
            with self.subTest(vendor=vendor):
                self.assertEqual(spoolman.spool_view({"id": 1, "filament": {"vendor": vendor}})["vendor"], "Generic")
        self.assertEqual(spoolman.spool_view({"id": 1, "filament": "bad"})["vendor"], "Generic")


class ExtendedAnswers(unittest.TestCase):
    class Raw:
        def __init__(self, data, ctype="application/json"):
            self.data, self.ctype = data, ctype

        def raw(self, method, path, timeout=None, **k):
            return self.data, {"Content-Type": self.ctype}

    def test_a_bad_json_body_is_a_printer_error(self):
        for body in (b"{", b"\xff\xfe", b"<html>"):
            with self.subTest(body=body), self.assertRaises(PrinterError):
                extended.Extended(self.Raw(body)).settings()

    def test_a_good_body_still_reads(self):
        self.assertEqual(extended.Extended(self.Raw(b'{"a": 1}'))._get("/x"), {"a": 1})


class Throttles(unittest.TestCase):
    """The printer agent's 30 s re-reads follow a steady clock: a wall clock set back doesn't stop them."""

    def test_catalog_reread_after_the_wall_clock_steps_back(self):
        whl = pathlib.Path(ROOT, "dist", "u1control_any.whl")
        if not whl.exists():
            import build
            whl = build.build(out_dir=pathlib.Path(folder()))
        fakes.install_orca()
        ns = fakes.load_wheel(whl)
        dev = ns["U1Agent"]()
        self.addCleanup(dev.on_unload)
        reads = []
        real_read = ns["spooler_bridge"].read_json
        ns["spooler_bridge"].read_json = lambda d, name: reads.append(name) or None
        self.addCleanup(setattr, ns["spooler_bridge"], "read_json", real_read)
        dev._preferred()
        first = len(reads)
        self.assertGreater(first, 0)
        now_wall, now_steady = time.time(), time.monotonic()
        with mock.patch("time.time", return_value=now_wall - 3600), \
                mock.patch("time.monotonic", return_value=now_steady + ns["CATALOG_EVERY"] + 1):
            dev._preferred()
        self.assertGreater(len(reads), first)


if __name__ == "__main__":
    unittest.main()
