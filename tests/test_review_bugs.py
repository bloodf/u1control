"""Bugs found in the 2026-12 full review, each pinned by the input that showed it."""

import io
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

fakes.install_orca()

import agent  # noqa: E402
import extended  # noqa: E402
import files  # noqa: E402
import gcode  # noqa: E402
import moonraker  # noqa: E402
import peers  # noqa: E402
import preview  # noqa: E402
import spooler_bridge  # noqa: E402
import u1  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402

IDLE = {"state": "standby", "machine_state": "IDLE"}


class DeviceTabLines(unittest.TestCase):
    def test_a_nan_or_infinite_number_is_refused_not_raised(self):
        for line in ("M104 S200 Tnan", "M104 S200 Tinf", "M109 S200 T-inf", "M140 Snan", "M106 Sinf"):
            with self.subTest(line=line):
                self.assertIsInstance(agent.line_refusal(line, IDLE), str)


class StockRows(unittest.TestCase):
    def test_colours_that_are_not_a_list_are_no_colours(self):
        for colours in (5, True, 1.5, {"a": 1}):
            with self.subTest(colours=colours):
                row = peers._row({"id": 1, "colours": colours})
                self.assertEqual(row["colours"], [])
        self.assertEqual(peers._row({"id": 1, "colours": "ff0000"})["colours"], [])


class GcodeFixes(unittest.TestCase):
    def test_stored_pressure_advance_run_twice_adds_its_lines_once(self):
        once = gcode.stored_pressure_advance(["a", "PRINT_START", "b"], {0: 0.05, 2: 0.03})
        self.assertEqual(gcode.stored_pressure_advance(once, {0: 0.05, 2: 0.03}), once)
        changed = gcode.stored_pressure_advance(once, {1: 0.04})
        self.assertEqual([l for l in changed if "pressure advance" in l], [u1.pa_command(1, 0.04) + "  " + gcode.MARK + " spool pressure advance"])

    def test_an_empty_or_broken_larger_thumbnail_leaves_the_smaller_valid_one(self):
        empty = ["; thumbnail begin 300x300 0", "; thumbnail end", "; thumbnail begin 48x48 4", "; QUJD", "; thumbnail end"]
        self.assertEqual(gcode.thumbnail(empty), "QUJD")
        broken = ["; thumbnail begin 300x300 5", "; Q*JD!", "; thumbnail end", "; thumbnail begin 48x48 4", "; QUJD", "; thumbnail end"]
        self.assertEqual(gcode.thumbnail(broken), "QUJD")
        self.assertIsNone(gcode.thumbnail(["; thumbnail begin 300x300 0", "; thumbnail end"]))

    def test_chamber_wait_goes_only_after_a_start_gcode_bed_wait(self):
        late = ["PRINT_START", "G1 X1", ";LAYER_CHANGE", "G1 X2", "M190 S0"]
        self.assertEqual(gcode.ensure_chamber_wait(late), late)
        start = ["M190 S60", ";LAYER_CHANGE", "M190 S0"]
        self.assertEqual(gcode.ensure_chamber_wait(start)[1:3], [gcode.MARK + " chamber wait", gcode.CHAMBER_WAIT])


class Thumbnails(unittest.TestCase):
    def test_thumbnail_paths_with_commas_brackets_and_other_name_characters(self):
        for path in (".thumbs/Benchy, 0.2-300x300.png", ".thumbs/a[1]-32x32.png", ".thumbs/R&D #2 @home=!'x'-32x32.jpg",
                     ".thumbs/über-32x32.PNG"):
            with self.subTest(path=path):
                self.assertTrue(files.THUMB_RE.match(path))
        for path in (".thumbs/a\\b.png", ".thumbs/a\x00.png", ".thumbs/a.gcode", "/abs.png", ".thumbs//a.png"):
            with self.subTest(path=path):
                self.assertFalse(files.THUMB_RE.match(path))


class Preview(unittest.TestCase):
    def test_an_infinite_or_absurd_line_width_does_not_break_the_preview(self):
        for width in ("inf", "-inf", "1e300", "-2"):
            with self.subTest(width=width):
                view = preview.top_view(["T0", ";LAYER_CHANGE", ";WIDTH:" + width, "G1 X0 Y0 E1", "G1 X10 Y10 E2"])
                self.assertIsNotNone(view)


class UploadNames(unittest.TestCase):
    def test_a_long_multibyte_name_fits_the_printers_255_byte_limit(self):
        for name in ("打印" * 100, "é" * 300, "a" * 300, "😀" * 100):
            with self.subTest(name=name[:3]):
                out = agent.upload_name(name, "x")
                self.assertLessEqual(len(out.encode("utf-8")), 255)
                self.assertTrue(out.endswith(".gcode"))
                out.encode("utf-8").decode("utf-8")   # never cut inside a character
        self.assertEqual(agent.upload_name("benchy.3mf", "x"), "benchy.gcode")


class Toolheads(unittest.TestCase):
    def test_only_the_whole_word_none_means_no_vendor(self):
        heads = u1.describe_toolheads({"filament_vendor": ["ANONEX", "NONE", "", "Generic"],
                                       "filament_sub_type": ["NONESUCH", "NONE", "", "Silk"]})
        self.assertEqual([h["vendor"] for h in heads], ["ANONEX", "", "", "Generic"])
        self.assertEqual([h["sub_type"] for h in heads], ["NONESUCH", "", "", "Silk"])


class SpoolerPresets(unittest.TestCase):
    def test_a_material_matches_whole_words_of_the_preset_name(self):
        pet = {"vendor": "Esun", "material": "PET", "colour": "#000000"}
        self.assertIsNone(spooler_bridge.preset_for_spool(
            [{"name": "_local/spooler/Esun PETG Black", "vendor": "Esun", "colour": "#000000"}], pet))
        presets = [{"name": "_local/spooler/Esun PLA-CF Black", "vendor": "Esun", "colour": "#000000"},
                   {"name": "_local/spooler/Esun PLA Grey", "vendor": "Esun", "colour": "#202020"}]
        self.assertEqual(spooler_bridge.preset_for_spool(presets, {**pet, "material": "PLA"}), "_local/spooler/Esun PLA Grey")
        self.assertEqual(spooler_bridge.preset_for_spool(presets, {**pet, "material": "PLA-CF"}), "_local/spooler/Esun PLA-CF Black")
        silk = [{"name": "Esun Silk PLA Gold @Snapmaker U1", "vendor": "Esun", "colour": "#000000"}]
        self.assertEqual(spooler_bridge.preset_for_spool(silk, {**pet, "material": "Silk PLA"}), silk[0]["name"])


class FirmwareConfig(unittest.TestCase):
    def test_a_json_boolean_current_value_matches_its_option(self):
        groups = extended.normalize_settings({"g": {"items": [{"id": "ssh", "current": True, "options": {"true": {}, "false": {}}},
                                                              {"id": "cam", "current": False, "options": {"true": {}, "false": {}}}]}})
        self.assertEqual([i["current"] for i in groups[0]["items"]], ["true", "false"])

    def test_a_lowercase_success_ending_is_a_success(self):
        self.assertTrue(extended._outcome(b"applying\nsuccess: done\n")["ok"])
        self.assertTrue(extended._outcome(b"Success")["ok"])


class Downloads(unittest.TestCase):
    class Resp(io.BytesIO):
        headers = {"Content-Length": "3"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    class Opener:
        def __init__(self, resp):
            self.resp = resp

        def open(self, req, timeout=None):
            return self.resp

    def test_a_full_disk_is_not_blamed_on_the_printer_connection(self):
        class Full:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def write(self, data):
                raise OSError(28, "No space left on device")

        def no_folder():
            raise PermissionError(13, "Permission denied")
        for open_out, words in ((Full, "No space left"), (no_folder, "Permission denied")):
            client = Moonraker("10.0.0.9", opener=self.Opener(self.Resp(b"abc")))
            client.base = client.candidates[0]   # the port is known: the one fake answer is the download's
            with self.subTest(words=words), self.assertRaises(PrinterError) as e:
                client.download_to("gcodes/a.gcode", open_out)
            self.assertIn(words, str(e.exception))
            self.assertNotIn(moonraker.tr(moonraker.REACH_REASONS[moonraker.reach_kind(OSError())]), str(e.exception))


WHEEL = pathlib.Path(ROOT, "dist", "u1control_any.whl")


def _wheel_ns():
    orca = fakes.install_orca()
    if not WHEEL.exists():
        import build
        return orca, fakes.load_wheel(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))
    return orca, fakes.load_wheel(WHEEL)


class PluginFixes(unittest.TestCase):
    def test_a_mapping_key_that_is_a_digit_but_not_a_number_is_ignored(self):
        _, ns = _wheel_ns()
        for key in ("²", "٣", "1²"):
            with self.subTest(key=key):
                answer = ns["_clean_answer"]({"map": {key: 1}}, [], {0: 0}, [], {}, "auto", True)
                self.assertEqual(answer["map"], {0: 0})

    def test_the_device_tab_thumbnail_is_read_again_after_a_failed_read(self):
        from test_review_cov_plugin import Client, printer_status
        _, ns = _wheel_ns()
        ns["AGENT_POLL"] = 0.02
        for status, want_calls in ((None, 2), (404, 1)):   # no answer: read again; the printer said no: once
            with self.subTest(status=status):
                dev = ns["U1Agent"]()
                dev.firmware = "1"
                pushed = []
                dev._message = pushed.append
                client = Client(status=printer_status("printing"))
                client.request = lambda *a, **k: []
                calls = []

                def metadata(name, status=status):
                    calls.append(name)
                    if len(calls) == 1:
                        err = PrinterError("no answer")
                        err.status = status
                        raise err
                    return {"estimated_time": 42, "thumbnails": [{"width": 32, "height": 32, "relative_path": ".thumbs/a-32x32.png"}]}
                client.metadata = metadata
                stop = threading.Event()
                worker = threading.Thread(target=dev._poll, args=(stop, client), daemon=True)
                worker.start()
                time.sleep(0.5)   # about 25 polls
                stop.set()
                worker.join(2)
                self.assertEqual(min(len(calls), 2), want_calls)


if __name__ == "__main__":
    unittest.main()
