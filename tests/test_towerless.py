"""towerless.py: what the prime tower costs, which filaments ooze, the in-part prime, and tool change times read from the
status samples. Synthetic files in both slicers' layouts (towerless_gcode); nothing talks to a printer."""

import json
import math
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import gcode  # noqa: E402
import swapless  # noqa: E402
import towerless  # noqa: E402
from towerless_gcode import TOWER, Sliced, sliced  # noqa: E402

FLAVOURS = ("snapmaker", "orca")


def refusal(case, work, *args, **kw):
    with case.assertRaises(towerless.Refused) as caught:
        work(*args, **kw)
    return caught.exception


class AnalyzeTests(unittest.TestCase):
    def analyze(self, job, **kw):
        lines = job.lines if isinstance(job, Sliced) else job
        return towerless.analyze_prime_tower(lines, gcode.settings(lines), **kw)

    def test_both_slicers_relative_and_absolute(self):
        for flavour in FLAVOURS:
            for absolute in (False, True):
                with self.subTest(flavour=flavour, absolute=absolute):
                    job = Sliced(flavour, tower=True, absolute=absolute)
                    found = self.analyze(job)
                    per_mm = math.pi * 1.75 ** 2 / 4 * 1.24 / 1000
                    self.assertEqual(found["toolchanges"], job.changes)
                    self.assertAlmostEqual(found["tower_grams_total"], sum(job.tower_mm.values()) * per_mm, delta=0.011)
                    self.assertAlmostEqual(found["total_grams"], sum(job.used_mm.values()) * per_mm, delta=0.011)
                    for t, mm in job.tower_mm.items():
                        self.assertAlmostEqual(found["tower_grams_per_tool"][t], mm * per_mm, delta=0.006)
                    self.assertAlmostEqual(found["tower_pct"], 100 * found["tower_grams_total"] / found["total_grams"], delta=1)
                    self.assertEqual(found["tower_box"], [TOWER[0], TOWER[1], TOWER[0] + 10, TOWER[1] + 10])
                    self.assertEqual(found["slicer_time_s"], 3723)

    def test_time_is_changes_times_the_average(self):
        job = Sliced(tower=True)
        found = self.analyze(job)
        self.assertEqual((found["swap_s"], found["swap_s_source"]), (13.8, "default"))
        self.assertEqual(found["estimated_time_s"], round(job.changes * 13.8))
        found = self.analyze(job, swap_s=20.0, measured=True)
        self.assertEqual((found["estimated_time_s"], found["swap_s_source"]), (job.changes * 20, "measured"))

    def test_the_slicers_own_total_wins(self):
        lines = sliced(tower=True)
        lines.insert(-30, "; total filament used [g] = 100.0")
        found = self.analyze(lines)
        self.assertEqual(found["total_grams"], 100.0)
        self.assertLess(found["tower_pct"], 1)

    def test_filament_density_and_diameter_of_each_tool(self):
        plain = self.analyze(sliced(tower=True))["tower_grams_per_tool"]
        lines = sliced(tower=True, filament_density="1.24,2.48,1.24,1.24", filament_diameter="1.75,1.75,3.5,1.75")
        found = self.analyze(lines)["tower_grams_per_tool"]
        self.assertAlmostEqual(found[1], 2 * plain[1], delta=0.02)
        self.assertAlmostEqual(found[2], 4 * plain[2], delta=0.03)
        self.assertEqual(found[0], plain[0])

    def test_nothing_without_a_tower_or_with_one_tool(self):
        self.assertIsNone(self.analyze(sliced()))
        self.assertIsNone(self.analyze(sliced(tools=1, tower=True)))
        self.assertIsNone(self.analyze([]))

    def test_a_retraction_and_its_way_back_are_no_filament(self):
        lines = ["M83", ";LAYER_CHANGE", "T0", "G1 X0 Y0", ";TYPE:Prime tower", "G1 X10 E1", "G1 E-5", "G1 E5", "G1 X20 E1",
                 "T1", "G92 E0", "G2 X10 Y0 I-5 J0 E2"]
        found = towerless.analyze_prime_tower(lines, {})
        self.assertEqual(found["tower_grams_per_tool"], {0: round(towerless.grams({}, 0, 2), 2), 1: round(towerless.grams({}, 1, 2), 2)})
        self.assertIsNone(found["slicer_time_s"])

    def test_the_lines_are_not_touched(self):
        lines = sliced(tower=True)
        copy = list(lines)
        self.analyze(lines)
        self.assertEqual(lines, copy)


class MaterialTests(unittest.TestCase):
    def test_kinds(self):
        for kind, names, want in (
                ("PLA", ("Matte Black",), "plain"), ("pla", (), "plain"), ("PLA+", (), "plain"),
                ("PLA", ("Silk Gold",), "stringy"), ("PLA", ("", "Generic PLA_Silk"), "stringy"), ("PLA-SILK", (), "stringy"),
                ("PETG", (), "stringy"), ("PETG-CF", (), "stringy"), ("TPU 95A", (), "stringy"), ("PA-CF", (), "stringy"),
                ("ABS", (), "unknown"), ("ASA", (), "unknown"), ("PLA-CF", (), "unknown"), ("", (), "unknown"), (None, (None,), "unknown")):
            with self.subTest(kind=kind, names=names):
                self.assertEqual(towerless.material_kind(kind, *names), want)


class PrimeTests(unittest.TestCase):
    def prime(self, lines, **kw):
        return towerless.inpart_prime(lines, gcode.settings(lines), **kw)

    @staticmethod
    def primes(lines):
        """[(E, the feature of the next line of plastic)] of every added prime."""
        out = []
        for i, line in enumerate(lines):
            if line.endswith(towerless.PRIME_TAG) and " E" in line:
                kind = next(l for l in lines[i:] if l.startswith(";TYPE:"))
                out.append((towerless.words(line)["E"], kind[6:]))
        return out

    def test_only_in_front_of_hidden_features(self):
        for flavour in FLAVOURS:
            for hidden in towerless.HIDDEN:
                with self.subTest(flavour=flavour, hidden=hidden):
                    lines = sliced(flavour, infill_first=True, hidden=hidden)
                    new, report = self.prime(lines)
                    self.assertEqual(report["primed"], 15)          # 18 changes, 3 of them a tool's first use
                    self.assertEqual(report["skipped"], {"visible": 0, "first": 3, "unknown": 0, "short": 0})
                    self.assertEqual({k for _, k in self.primes(new)}, {hidden})
                    self.assertTrue(report["infill_first"])
                    # each prime stands right behind the change's own de-retraction and the speed is put back
                    for i, line in enumerate(new):
                        if line.endswith(towerless.PRIME_TAG) and " E" in line:
                            self.assertRegex(new[i - 1], r"^G1 E10 F1800$")
                            self.assertEqual(new[i + 1], "G1 F1800" + towerless.PRIME_TAG)

    def test_never_in_front_of_a_wall(self):
        for hidden in ("Outer wall", "Inner wall", "Top surface", "Bottom surface", "Bridge", "Support interface"):
            lines = sliced(infill_first=True, hidden=hidden)
            new, report = self.prime(lines)
            self.assertIs(new, lines)
            self.assertEqual((report["primed"], report["skipped"]["visible"]), (0, 15))
        lines = sliced()                                       # walls first, as the profiles have it
        new, report = self.prime(lines)
        self.assertIs(new, lines)
        self.assertFalse(report["infill_first"])

    def test_the_balance_is_reported_and_only_primes_change_it(self):
        lines = sliced(infill_first=True)
        new, report = self.prime(lines)
        self.assertEqual([l for l in new if not l.endswith(towerless.PRIME_TAG) and not l.startswith(towerless.MARK)], lines)
        for t in range(4):
            self.assertAlmostEqual(report["e_after"][t] - report["e_before"][t], report["added_mm"][t], places=2)
        self.assertAlmostEqual(sum(e for e, _ in self.primes(new)), sum(report["added_mm"].values()), places=2)

    def test_clamped_to_the_setting_and_the_cap(self):
        self.assertEqual(towerless.prime_length(0, 3), 0)
        self.assertEqual(towerless.prime_length(75, 3), 1.0)
        self.assertEqual(towerless.prime_length(1e6, 3), 3.0)
        self.assertEqual(towerless.prime_length(1e6, 1.2), 1.2)
        self.assertEqual(towerless.prime_length(1e6, -4), 0)
        self.assertEqual(towerless.prime_length(1e6, 99, ((0, 0), (10, 50))), towerless.PRIME_CAP)
        lines = sliced(infill_first=True)
        new, report = self.prime(lines, max_mm=0.02)
        self.assertEqual({e for e, _ in self.primes(new)}, {0.02})
        new, report = self.prime(lines, max_mm=0)
        self.assertIs(new, lines)
        self.assertEqual(report["skipped"]["short"], 15)

    def test_a_change_it_does_not_recognise_is_left_alone(self):
        lines = sliced(infill_first=True)
        at = [i for i, l in enumerate(lines) if l == "G1 E10 F1800"]
        for new in ("G1 E9 F1800", "G1 E5 F1800\nG1 E5 F1800"):   # not all of it back, or in two steps
            changed = list(lines)
            changed[at[3]:at[3] + 1] = new.split("\n")
            _, report = self.prime(changed)
            self.assertGreaterEqual(report["skipped"]["unknown"], 1, new)
            self.assertLess(report["primed"], 15, new)

    def test_preconditions(self):
        good = sliced(infill_first=True)
        for reason, lines in (
                ("not_u1", sliced(printer_model="Other", printer_settings_id="Other")),
                ("by_object", sliced(print_sequence="by object")), ("tower_on", sliced(tower=True)),
                ("absolute_e", sliced(absolute=True)), ("absolute_e", good[:60] + ["M82"] + good[60:]),
                ("single_tool", sliced(tools=1)), ("tools", good[:-60] + ["T5"] + good[-60:]),
                ("processed", self.prime(good)[0]),
                ("structure", [l for l in good if l != ";LAYER_CHANGE"])):
            with self.subTest(reason=reason):
                self.assertEqual(refusal(self, self.prime, lines).reason, reason)
        missing = [l for l in good if "enable_prime_tower" not in l]     # a setting that is not there is no yes
        self.assertEqual(refusal(self, self.prime, missing).reason, "tower_on")

    def test_after_swapless(self):
        lines = sliced(infill_first=True, layers=7)
        cfg = gcode.settings(lines)
        merged, swaps = swapless.rewrite(lines, cfg, {"swapless_batch": 3})
        new, report = towerless.inpart_prime(merged, cfg)
        self.assertLess(swaps["swaps_after"], swaps["swaps_before"])
        self.assertEqual(report["primed"], swaps["swaps_after"] - 3)
        self.assertEqual({k for _, k in self.primes(new)}, {"Sparse infill"})
        self.assertEqual(refusal(self, swapless.rewrite, new, cfg, {}).reason, "processed")   # never the other way round


class SwapStatsTests(unittest.TestCase):
    BOX = [130.0, 130.0, 140.0, 140.0]

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "swap_times.json")
        self.logged = []
        self.stats = towerless.SwapStats(self.path, self.logged.append)
        self.now = 1000.0

    def feed(self, tool, x, y, z, step=2.0, **kw):
        self.now += step
        args = {"printer": "p", "printing": True, "filename": "a.gcode", **kw}
        return self.stats.feed(args["printer"], self.now, args["printing"], args["filename"], tool, [x, y, z, 0])

    def swap(self, old, new, tower=False):
        """One change as sampled every 2 s: 6 s off the part, then (tower) 8 s at the tower."""
        self.feed(old, 50, 50, 1.0)
        self.feed(old, 50, 50, 2.5)
        self.feed(None, 50, 300, 2.5)       # between two toolheads
        self.feed(new, 50, 300, 2.5)
        if tower:
            for _ in range(4):
                self.feed(new, 135, 135, 1.0)
        self.feed(new, 60, 60, 1.0)

    def test_a_change_and_the_tower_visit_are_told_apart(self):
        self.stats.remember_box("a.gcode", self.BOX)
        self.swap(0, 1, tower=True)
        s = self.stats.summary("p")
        self.assertEqual((s["count"], s["mean"], s["median"]), (1, 6.0, 6.0))
        self.assertEqual((s["tower_count"], s["tower_mean"], s["tower_median"]), (1, 8.0, 8.0))
        self.assertTrue(s["updated"])

    def test_without_a_known_tower_only_the_change_counts(self):
        self.swap(0, 1, tower=True)
        s = self.stats.summary("p")
        self.assertEqual((s["count"], s["tower_count"], s["tower_mean"]), (1, 0, None))

    def test_what_is_no_change(self):
        self.feed(0, 50, 50, 1.0)
        self.feed(0, 50, 50, 1.6)      # a z hop
        self.feed(0, 50, 50, 1.0)
        self.feed(0, 50, 50, 5.0)      # lifted and back with the same tool: a pause
        self.feed(0, 50, 50, 1.0)
        self.assertEqual(self.stats.summary("p")["count"], 0)
        self.feed(0, 50, 50, 2.5)
        self.feed(1, 50, 50, 1.0, step=30)                       # samples missing in between
        self.feed(1, 50, 50, 2.5)
        self.feed(2, 50, 50, 1.0, printing=False)                # paused or done
        self.feed(2, 50, 50, 1.0)
        self.feed(2, 50, 50, 2.5)
        self.feed(3, 50, 50, 1.0, filename="b.gcode")            # another job
        for position in (None, [1, 2], [None, 1, 2], ["x", 1, 2], [float("nan"), 0, 0]):
            self.assertFalse(self.stats.feed("p", self.now, True, "a.gcode", 0, position))
        self.assertFalse(self.stats.feed("p", self.now, True, "a.gcode", 7, [1, 2, 3]))
        self.assertEqual(self.stats.summary("p")["count"], 0)

    def test_measured_only_from_ten_on(self):
        self.stats.remember_box("a.gcode", self.BOX)
        for i in range(towerless.MIN_SWAPS - 1):
            self.swap(i % 2, 1 - i % 2, tower=True)
        self.assertEqual(self.stats.tower_seconds("p"), (towerless.TOWER_S, False))
        self.assertEqual(self.stats.swap_seconds("p"), (towerless.SWAP_S, False))
        self.swap(1, 0, tower=True)
        self.assertEqual(self.stats.tower_seconds("p"), (8.0, True))
        self.assertEqual(self.stats.swap_seconds("p"), (6.0, True))
        self.assertEqual(self.stats.tower_seconds("other"), (towerless.TOWER_S, False))   # each printer on its own

    def test_kept_on_disk_bounded_and_reset(self):
        self.stats.remember_box("a.gcode", self.BOX)
        self.swap(0, 1, tower=True)
        self.assertEqual(os.listdir(os.path.dirname(self.path)).count("swap_times.json"), 1)
        self.assertFalse([n for n in os.listdir(os.path.dirname(self.path)) if n.endswith(".tmp")])
        again = towerless.SwapStats(self.path)
        self.assertEqual(again.summary("p"), self.stats.summary("p"))
        for _ in range(towerless.SwapStats.KEEP + 20):
            self.stats._add("p", "swaps", 5)
        self.assertEqual(self.stats.summary("p")["count"], towerless.SwapStats.KEEP)
        for i in range(60):
            self.stats.remember_box("%d.gcode" % i, self.BOX)
            self.stats._add("printer %d" % i, "swaps", 5)
        self.assertEqual(len(self.stats._data["boxes"]), towerless.SwapStats.BOXES)
        self.assertEqual(len(self.stats._data["printers"]), towerless.SwapStats.PRINTERS)
        self.stats.reset("printer 59")
        self.assertEqual(self.stats.summary("printer 59")["count"], 0)
        self.assertEqual(towerless.SwapStats(self.path).summary("printer 59")["count"], 0)
        self.assertEqual(self.stats.summary("printer 58")["count"], 1)

    def test_a_damaged_file_starts_empty(self):
        for text in ("{", "[]", '{"printers": {"p": 3}, "boxes": {}}', '{"printers": []}'):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(towerless.SwapStats(self.path, self.logged.append).summary("p")["count"], 0)
        self.assertEqual(len(self.logged), 4)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"printers": {"p": {"swaps": [5, "x", None, True, -1, 7], "updated": 1}}, "boxes": {"a": [1], "b": self.BOX}}, f)
        stats = towerless.SwapStats(self.path)
        self.assertEqual(stats.summary("p")["count"], 2)
        self.assertEqual(stats._data["boxes"], {"b": self.BOX})

    def test_without_a_folder_it_stays_in_memory(self):
        self.stats = towerless.SwapStats(None)
        self.swap(0, 1)
        self.assertEqual(self.stats.summary("p")["count"], 1)


if __name__ == "__main__":
    unittest.main()
