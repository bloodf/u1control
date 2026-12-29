"""towerless.py: what the prime tower costs, which filaments ooze, the in-part prime, and tool change times read from the
status samples. Synthetic files in both slicers' layouts (towerless_gcode); nothing talks to a printer."""

import json
import math
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import gcode  # noqa: E402
import swapless  # noqa: E402
import towerless  # noqa: E402
from towerless_gcode import TOWER, Sliced, sliced  # noqa: E402

FLAVOURS = ("snapmaker", "orca", "orca26")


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

    def test_the_box_holds_the_whole_arc(self):
        lines = ["M83", ";LAYER_CHANGE", "T0", "G1 X100 Y100", "; FEATURE: Prime tower", "G3 X110 Y110 I10 J0 E1", "T1", "G1 X105 E1"]
        self.assertEqual(towerless.analyze_prime_tower(lines, {})["tower_box"], [100, 90, 120, 110])

    def test_a_zero_is_a_number(self):
        self.assertEqual(towerless._per_tool({"a": "5,0"}, "a", 1, 9), 0)
        self.assertEqual([towerless._per_tool(cfg, "a", 1, 9) for cfg in ({"a": "5"}, {"a": "5,6"}, {"a": ""}, {})], [5, 6, 9, 9])

    def test_a_malformed_number_is_never_another_tools(self):
        for value in ("5,x", "5,", "5,-1,5", "5,nan", "x", "5,5e999"):
            with self.subTest(value=value):
                self.assertEqual(refusal(self, towerless._per_tool, {"a": value}, "a", 1, 9).detail, "a")
        self.assertEqual(refusal(self, towerless._per_tool, {"a": "5,6"}, "a", 3, 9).detail, "a")      # two for four tools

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


class MachineTests(unittest.TestCase):
    """What the start G-code leaves behind, the arcs and the bed."""
    HEAD = ["G28", "G90", "M83", "G1 X100 Y100 Z5"]

    def machine(self, *lines):
        return towerless.Machine().start([*self.HEAD, *lines])

    def test_the_start_must_state_both_modes(self):
        for lines in (["G90", "M83"], ["g90 ; absolute", "  m83"], ["G91", "G1 Z5", "G090", "M82", "M083"], ["G92 E0", "M83", "G90"]):
            m = towerless.Machine().start(lines)
            self.assertIs(m.relative, False)
        for reason, lines in (("structure", []), ("structure", ["M83"]), ("structure", ["G90", "M83", "G91"]),
                              ("absolute_e", ["G90"]), ("absolute_e", ["G90", "M83", "m82"]),
                              ("structure", ["G90", "M83", "MY_OWN_MACRO"]),          # may have changed them
                              ("command", ["G90", "M83", "G92"]), ("command", ["G90", "M83", "G92 E0 X0"]),
                              ("command", ["G90", "M83", "g92"])):
            with self.subTest(lines=lines):
                self.assertEqual(refusal(self, towerless.Machine().start, lines).reason, reason)

    def test_positions_in_the_start(self):
        m = towerless.Machine().start(["G90", "M83", "G01 x10 Y20 z3", "G91", "G1 Z1.5", "G90"])
        self.assertEqual((m.x, m.y, m.z, m.lost), (10, 20, 4.5, set()))
        self.assertEqual(towerless.Machine().start(["G1 X10", "G90", "M83"]).lost, {"X", "Y", "Z"})

    def test_the_start_reads_its_words_as_written_and_stays_on_the_bed(self):
        """command() takes glued words apart (X300E-1 became X300 E-1), so the line itself is read first."""
        for reason, line in (("command", "G1 X30E-1"), ("command", "G1X5 Y5"), ("command", "G1 X5Y5"), ("command", "g1 x5 y1e1"),
                             ("command", "M109 S2E2 T1"), ("command", "G92E0"), ("command", "G2 X110 Y100 R5"),
                             ("outside", "G1 X300"), ("outside", "G0 X-0.1"), ("outside", "g01 y271"), ("outside", "G1 Z-1"),
                             ("outside", "G1 Z271"), ("outside", "G3 X100 Y100 I-120 J0")):
            with self.subTest(line=line):
                self.assertEqual(refusal(self, self.machine, line).reason, reason)
        self.assertEqual(refusal(self, self.machine, "G91", "G1 X171", "G90").reason, "outside")
        self.assertEqual(refusal(self, towerless.Machine().start, ["G1 X300", "G90", "M83"]).reason, "outside")
        m = self.machine("g01 x270 y0 z270 f600", "M104 S0 T1 A0", "G2 X250 Y20 I0 J20", "G91", "G1 Z-5", "G90")
        self.assertEqual((m.x, m.y, m.z), (250, 20, 265))

    def test_the_body_takes_only_plain_commands(self):
        for line in ("G92", "G92 X0", "g1 X5", " G1 X5", "G01 X5", "G1X5", "M82", "G1 Xnan", "G1 X1 E1e999", "M104 S220 T7", "M109 S900",
                     "G2 X110 Y100 R5", "G2 X110 Y100", "G3 X110 Y100 I2 J0", "G3 I5 J0 P2"):
            with self.subTest(line=line):
                self.assertRaises(towerless.Refused, self.machine().step, line)
        m = self.machine("T1")                                            # where the macro left the toolhead is not known
        for line in ("G3 I5 J0", "G2 X110 Y100 I5 J0"):
            self.assertEqual(refusal(self, m.step, line).reason, "command")
        m.step("G91")
        self.assertEqual(refusal(self, m.step, "G1 Z1.5").reason, "command")

    def test_numbers_as_klipper_reads_them(self):
        """X300E-1 is X300 and E-1 to the printer, and 30 to float()."""
        for line in ("G1 X300E-1", "G1 X30E1", "G1 X1e1", "G1 X5Y5", "G1 X", "G1 X5 7", "G1 X5 (note)", "G1 X1_0", "G1 X+-5", "G1 X5.5.5",
                     "G1 Xinf", "G1 X\u0665", "M104 S2E2 T1", "M106 S1e2", "M106 s255", "G92 E0e0"):
            with self.subTest(line=line):
                self.assertEqual(refusal(self, self.machine().step, line).reason, "command")
        m = self.machine()
        m.step("G1 X+5. Y.5 F1800 ; X300E-1")
        self.assertEqual((m.x, m.y), (5, 0.5))
        self.assertEqual(refusal(self, towerless.Machine().start, ["G90", "M83", "G1 X300E-1 Y1.2.3"]).reason, "command")
        good = sliced(infill_first=True)
        at = next(i for i, l in enumerate(good) if l.startswith("G1 X54 Y64 E"))
        for work in (swapless.rewrite, towerless.inpart_prime):
            args = ({},) if work is swapless.rewrite else ()
            bad = good[:at] + ["G1 X300E-1"] + good[at:]
            self.assertEqual(refusal(self, work, bad, gcode.settings(good), *args).reason, "command")

    def test_a_line_break_hides_no_command(self):
        """"; note<LF>G1 X500" in a CRLF file was one comment to the check and a move to the printer."""
        good = sliced(infill_first=True)
        cfg, at = gcode.settings(good), good.index("SET_PRINT_STATS_INFO TOTAL_LAYER=6 CURRENT_LAYER=3")
        path = os.path.join(tempfile.mkdtemp(), "x.gcode")

        def read(text):
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            return gcode.read(path)
        for main, other in (("\r\n", "\n"), ("\n", "\r\n")):
            text = main.join(good[:at]) + main + "; note" + other + "G1 X500" + main + main.join(good[at:])
            lines, newline = read(text)
            self.assertEqual((lines, newline), ([*good[:at], "; note", "G1 X500", *good[at:]], "\r\n"))
            self.assertEqual(refusal(self, swapless.rewrite, lines, cfg, {}).reason, "outside")
            self.assertEqual(refusal(self, towerless.inpart_prime, lines, cfg).reason, "outside")
        self.assertEqual(read("a\r\n" * 20000 + "b\nc")[0][-2:], ["b", "c"])
        self.assertEqual(read("a\n" * 40000 + "b\r\nc")[0][-2:], ["b", "c"])
        for hidden in ("; note\rG1 X500", "M400\rG1 X500", "; note\nG1 X500"):
            lines = good[:at] + [hidden] + good[at:]
            for found in (refusal(self, swapless.rewrite, lines, cfg, {}), refusal(self, towerless.inpart_prime, lines, cfg)):
                self.assertEqual((found.reason, found.detail), ("structure", "CR"))
        lines, newline = read("; note\rG1 X500\r\nG1 X1\r\n")
        gcode.write(path, lines, newline)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"; note\rG1 X500\r\nG1 X1\r\n")      # an ordinary print keeps its bytes

    def test_a_change_forgets_the_feature_before_it(self):
        m = self.machine()
        for line in ("; FEATURE: Sparse infill", ";WIDTH:0.42", "T1"):
            m.step(line)
        self.assertEqual((m.kind, m.width, m.tags), ("", "", {}))

    def test_one_purge_macro_a_change(self):
        purge = "SM_PRINT_PREEXTRUDE_FILAMENT INDEX=1"
        m = self.machine()
        self.assertEqual(refusal(self, m.step, purge).reason, "structure")
        for line in ("T1", "G90", purge):
            m.step(line)
        self.assertEqual(refusal(self, m.step, purge).reason, "structure")
        m = self.machine("T1", "M109 S220 T1")
        for line in ("G1 X10 Y10 Z1", "G1 X20 E1"):
            m.step(line)
        self.assertEqual(refusal(self, m.step, purge).reason, "structure")

    def test_every_move_stays_on_the_bed(self):
        for line in ("G1 X270.1", "G1 X-0.1 Z250", "G1 Y271 E1", "G0 Y-5", "G1 Z-0.1",
                     "G3 X100 Y100 I-120 J0", "G3 X10 Y190 I0 J90 E1"):    # an arc between two good points can leave it
            with self.subTest(line=line):
                self.assertEqual(refusal(self, self.machine().step, line).reason, "outside")
        m = self.machine()
        self.assertEqual([m.step(l) for l in ("G1 X0 Y270", "G91", "G1 X270 Y-270")], ["G", "C", "G"])
        self.assertEqual(refusal(self, m.step, "G1 X1").reason, "outside")

    def test_what_an_arc_sweeps(self):
        for line, box, long in (
                ("G3 X110 Y110 I0 J10", (100, 100, 110, 110), math.pi * 5), ("G2 X110 Y110 I0 J10", (90, 100, 110, 120), math.pi * 15),
                ("G3 I10 J0 P1", (100, 90, 120, 110), math.pi * 20), ("G2 X100 Y100 I0 J10 E1", (90, 100, 110, 120), math.pi * 20)):
            m = self.machine()
            m.step(line)
            with self.subTest(line=line):
                for a, b in zip(m.box(), box, strict=True):
                    self.assertAlmostEqual(a, b, places=6)
                self.assertAlmostEqual(m.length(), long, places=6)
                self.assertAlmostEqual(sum(math.dist(p[:2], p[2:]) for p in m.path()), long, delta=long * 0.03)
                self.assertEqual(m.path()[-1][2:], (m.x, m.y))

    def test_a_nozzle_is_warm_only_after_a_wait(self):
        m = self.machine("M104 S220 T1")
        self.assertFalse(m.warm(1))
        for line, warm in (("M109 S220 T1", True), ("M104 S210 T1", True), ("M104 S0 T1", False), ("M104 S220 T1", False),
                           ("M109 S220 T1", True), ("M104 S240 T1", False), ("M109 S100 T1", False)):
            m.step(line)
            self.assertIs(m.warm(1), warm, line)

    def test_both_families_of_tags(self):
        m = self.machine()
        for line in ("; FEATURE: Inner wall", "; LINE_WIDTH: 0.5", "; LAYER_HEIGHT: 0.2"):
            m.step(line)
        self.assertEqual((m.kind, m.width, m.height), ("Inner wall", "0.5", "0.2"))
        for line in ("; FEATURE: Custom", ";TYPE:Custom", "; PAUSE_PRINTING", ";PAUSE_PRINT", "; COLOR_CHANGE,T1", "; CUSTOM_GCODE"):
            self.assertEqual(refusal(self, self.machine().step, line).reason, "custom")


class PrimeTests(unittest.TestCase):
    def prime(self, lines, **kw):
        return towerless.inpart_prime(lines, gcode.settings(lines), **kw)

    @staticmethod
    def primes(lines):
        """[(E, the feature of the next line of plastic)] of every added prime."""
        out = []
        for i, line in enumerate(lines):
            if line.endswith(towerless.PRIME_TAG) and " E" in line:
                kind = next(filter(None, map(towerless.feature, lines[i:])))
                out.append((towerless.words(line)["E"], kind))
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
        self.assertEqual(towerless.PRIME_CAP, towerless.PRIME_CURVE[-1][1])      # no part of the setting that does nothing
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

    def test_the_dose_does_not_depend_on_the_height(self):
        """The change's lift is relative (G91 / G1 Z1.5 / G90): read as Z 1.5 it was a move of 200 mm in a tall print."""
        low, high = (self.prime(sliced(infill_first=True, base=z)) for z in (0.85, 199.85))
        self.assertEqual(self.primes(low[0]), self.primes(high[0]))
        self.assertEqual(low[1]["added_mm"], high[1]["added_mm"])
        self.assertEqual(low[1]["primed"], 15)

    def test_only_at_the_place_of_the_deretraction(self):
        """Between the de-retraction and the first line nothing may move, and the feature is named after the change."""
        lines = sliced(infill_first=True)
        at = [i for i, l in enumerate(lines) if l == "G1 E10 F1800"][3]
        kind = next(i for i in range(at, len(lines)) if lines[i] == ";TYPE:Sparse infill")
        x, y = towerless.words(next(l for l in reversed(lines[:at]) if l.startswith("G1 X"))).values()
        z = towerless.words(lines[at - 1])["Z"]
        near = "G1 X%s Y%s" % (x + 1, y)
        for name, changed in (
                ("xy", lines[:at + 1] + [near, "G1 X%s Y%s" % (x, y)] + lines[at + 1:]),
                ("z", lines[:at + 1] + ["G1 Z%s" % (z + 1), "G1 Z%s" % z] + lines[at + 1:]),
                ("relative z", lines[:at + 1] + ["G91", "G1 Z1", "G1 Z-1", "G90"] + lines[at + 1:]),
                ("arc", lines[:at + 1] + ["G2 I1 J0"] + lines[at + 1:]),
                ("a feature from before the change", lines[:kind] + lines[kind + 1:]),
                ("cold", [l for i, l in enumerate(lines) if not (at - 40 < i < at and l.startswith("M109"))])):
            with self.subTest(name=name):
                _, report = self.prime(changed)
                self.assertEqual((report["primed"], report["skipped"]["unknown"]), (14, 1))

    def test_a_macro_behind_the_deretraction_makes_the_place_unknown(self):
        """The macro moved the toolhead: a prime there would land wherever it is now."""
        lines = sliced(infill_first=True)
        at = [i for i, l in enumerate(lines) if l == "G1 E10 F1800"][3]
        own = max(i for i in range(at) if lines[i].startswith("SM_PRINT_PREEXTRUDE_FILAMENT"))
        macro, tool = lines[own], next(l for l in reversed(lines[:at]) if l[:1] == "T")
        without = lines[:own] + lines[own + 1:at + 1]
        self.assertEqual(self.prime(without + lines[at + 1:])[1]["primed"], 15)
        for name, moved in (("purge", [macro]), ("same tool", [tool]), ("both", [tool, macro])):
            with self.subTest(name=name):
                new, report = self.prime(without + moved + lines[at + 1:])
                self.assertEqual((report["primed"], report["skipped"]["unknown"]), (14, 1))
                towerless.check_primes(new, 3.0)
        new, _ = self.prime(without + lines[at + 1:])
        one = next(i for i, l in enumerate(new) if i > own and l.endswith(towerless.PRIME_TAG))
        for bad in (new[:one] + [macro] + new[one:], new[:one + 1] + [macro] + new[one + 1:], new[:one] + [tool] + new[one:]):
            self.assertEqual(refusal(self, towerless.check_primes, bad, 3.0).detail, "prime")      # the check finds it by itself

    def test_no_prime_by_the_name_another_tools_line_had(self):
        """A change without a feature comment behind infill of another tool, alone and after SwapLess wrote the file anew."""
        lines, cut = sliced(infill_first=True, layers=7), []
        at = [i for i, l in enumerate(lines) if re.match(r"T\d", l) and l != "T0"]
        for i in at:                                       # what T1 draws first is not named any more
            if lines[i] == "T1":
                cut.append(next(k for k in range(i, len(lines)) if lines[k].startswith(";TYPE:")))
        lines = [l for i, l in enumerate(lines) if i not in cut]
        cfg = gcode.settings(lines)
        merged, swaps = swapless.rewrite(lines, cfg, {"swapless_batch": 3})
        self.assertLess(swaps["swaps_after"], swaps["swaps_before"])
        for source in (lines, merged):
            new, report = towerless.inpart_prime(source, cfg)
            self.assertGreater(report["primed"], 0)
            self.assertGreater(report["skipped"]["unknown"], 0)
            tool, named = 0, False
            for line in new[swapless.body_span(new)[0]:]:
                if re.match(r"T\d", line):
                    tool, named = int(line[1]), False
                named = named or bool(towerless.feature(line))
                self.assertFalse(tool == 1 and line.endswith(towerless.PRIME_TAG), line)
                if tool == 1 and not named:
                    self.assertNotRegex(line, "infill")

    def test_the_result_is_read_back(self):
        lines = sliced(infill_first=True)
        new, _ = self.prime(lines)
        towerless.check_primes(new, 3.0)
        at = next(i for i, l in enumerate(new) if l.endswith(towerless.PRIME_TAG))
        for detail, bad in (("limit", new[:at] + ["G1 E4 F360" + towerless.PRIME_TAG] + new[at + 1:]),
                            ("prime", new[:at + 1] + ["G1 X50 Y50"] + new[at + 1:]),
                            ("prime", new[:at + 1] + [";TYPE:Outer wall"] + [l for i, l in enumerate(new[at + 1:]) if i > 6 or "TYPE" not in l])):
            self.assertEqual(refusal(self, towerless.check_primes, bad, 3.0).detail, detail)

    def test_prime_requires_a_completed_return(self):
        new, _ = self.prime(sliced(infill_first=True))
        at = next(i for i, line in enumerate(new) if line.endswith(towerless.PRIME_TAG))
        orphan = [new[at], *new]
        early = new[:at - 1] + [new[at], new[at - 1]] + new[at + 1:]
        for damaged in (orphan, early):
            self.assertEqual(refusal(self, towerless.check_primes, damaged, 3.0).detail, "prime")

    def test_preconditions(self):
        good = sliced(infill_first=True)
        for reason, lines in (
                ("not_u1", sliced(printer_model="Other", printer_settings_id="Other")),
                ("by_object", sliced(print_sequence="by object")), ("tower_on", sliced(tower=True)),
                ("absolute_e", sliced(absolute=True)), ("absolute_e", good[:60] + ["M82"] + good[60:]),
                ("single_tool", sliced(tools=1)), ("tools", good[:-60] + ["T5"] + good[-60:]),
                ("processed", self.prime(good)[0]), ("multiace", ["; multiACE processed: 1"] + good),
                ("command", good[:-60] + ["M600"] + good[-60:]), ("command", good[:-60] + ["G92 Z0"] + good[-60:]),
                ("custom", good[:-60] + [";PAUSE_PRINT"] + good[-60:]),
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
        self.stats.remember_box("p", "a.gcode", self.BOX)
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
        self.stats.remember_box("p", "a.gcode", self.BOX)
        for i in range(towerless.MIN_SWAPS - 1):
            self.swap(i % 2, 1 - i % 2, tower=True)
        self.assertEqual(self.stats.tower_seconds("p"), (towerless.TOWER_S, False))
        self.assertEqual(self.stats.swap_seconds("p"), (towerless.SWAP_S, False))
        self.swap(1, 0, tower=True)
        self.assertEqual(self.stats.tower_seconds("p"), (8.0, True))
        self.assertEqual(self.stats.swap_seconds("p"), (6.0, True))
        self.assertEqual(self.stats.tower_seconds("other"), (towerless.TOWER_S, False))   # each printer on its own

    def test_kept_on_disk_bounded_and_reset(self):
        self.stats.remember_box("p", "a.gcode", self.BOX)
        self.swap(0, 1, tower=True)
        self.assertEqual(os.listdir(os.path.dirname(self.path)).count("swap_times.json"), 1)
        self.assertFalse([n for n in os.listdir(os.path.dirname(self.path)) if n.endswith(".tmp")])
        again = towerless.SwapStats(self.path)
        self.assertEqual(again.summary("p"), self.stats.summary("p"))
        for _ in range(towerless.SwapStats.KEEP + 20):
            self.stats._add("p", "swaps", 5)
        self.assertEqual(self.stats.summary("p")["count"], towerless.SwapStats.KEEP)
        for i in range(60):
            self.stats.remember_box("p", "%d.gcode" % i, self.BOX)
            self.stats._add("printer %d" % i, "swaps", 5)
        self.assertEqual(len(self.stats._data["boxes"]["p"]), towerless.SwapStats.BOXES)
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
            json.dump({"printers": {"p": {"swaps": [5, "x", None, True, -1, 7], "updated": 1}}, "boxes": {"a": [1], "p": {"a": [1], "b": self.BOX}}}, f)
        stats = towerless.SwapStats(self.path)
        self.assertEqual(stats.summary("p")["count"], 2)
        self.assertEqual(stats._data["boxes"], {"p": {"b": self.BOX}})

    def test_nothing_is_read_before_the_first_use(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{")
        stats = towerless.SwapStats(self.path, self.logged.append)
        self.assertEqual(self.logged, [])
        stats.summary("p")
        self.assertEqual(len(self.logged), 1)

    def test_only_one_window_times_a_swap(self):
        first = self.stats
        second = towerless.SwapStats(self.path)
        self.addCleanup(first.stop_monitor)
        self.addCleanup(second.stop_monitor)
        for now, tool, z in ((1, 0, 1.0), (3, 0, 2.5), (5, 1, 2.5), (7, 1, 1.0)):
            for stats in (first, second):
                stats.feed("p", now, True, "a.gcode", tool, [50, 50, z])
        self.assertEqual(second.summary("p")["count"], 1)
        first.stop_monitor()
        self.stats = second
        self.swap(1, 0)
        self.assertEqual(first.summary("p")["count"], 2)

    def test_reset_drops_a_swap_in_progress(self):
        self.addCleanup(self.stats.stop_monitor)
        self.feed(0, 50, 50, 1.0)
        self.feed(0, 50, 50, 2.5)
        second = towerless.SwapStats(self.path)
        self.assertTrue(second.reset("p"))
        self.feed(1, 50, 50, 2.5)
        self.feed(1, 50, 50, 1.0)
        self.assertEqual(self.stats.summary("p")["count"], 0)
        self.swap(1, 0)
        self.assertEqual(self.stats.summary("p")["count"], 1)

    def test_two_windows_add_to_the_same_file(self):
        other = towerless.SwapStats(self.path)
        other.summary("p")
        self.stats._add("p", "swaps", 5)
        other._add("p", "swaps", 7)
        self.stats._add("q", "swaps", 9)
        for stats in (self.stats, other, towerless.SwapStats(self.path)):
            self.assertEqual((stats.summary("p")["count"], stats.summary("p")["mean"], stats.summary("q")["count"]), (2, 6.0, 1))

    def test_a_reset_holds_in_every_window(self):
        other = towerless.SwapStats(self.path)
        for stats in (self.stats, other):
            stats._add("p", "swaps", 5)
        self.stats.remember_box("p", "a.gcode", self.BOX)
        with towerless.locks.exclusive(self.path + ".lock"):         # a sample from before the Reset that could not be saved yet
            other._add("p", "swaps", 8)
        self.assertEqual(other.summary("p")["count"], 3)
        self.assertTrue(self.stats.reset("p"))
        other._add("p", "tower", 9)
        for stats in (self.stats, other, towerless.SwapStats(self.path)):
            self.assertEqual((stats.summary("p")["count"], stats.summary("p")["tower_count"]), (0, 1))
            self.assertEqual(stats._data["boxes"], {})

    def test_a_reset_another_window_blocks_is_not_done(self):
        self.stats._add("p", "swaps", 5)
        with mock.patch.object(towerless.locks, "WAIT", 0.05), towerless.locks.exclusive(self.path + ".lock"):
            self.assertFalse(self.stats.reset("p"))
        self.assertEqual(self.stats.summary("p")["count"], 1)
        with mock.patch.object(towerless.locks, "replace", side_effect=OSError("full")):
            self.assertFalse(self.stats.reset("p"))
        self.assertEqual(towerless.SwapStats(self.path).summary("p")["count"], 1)
        self.assertTrue(self.stats.reset("p"))

    def test_a_sample_the_lock_kept_out_is_saved_with_the_next(self):
        with towerless.locks.exclusive(self.path + ".lock"):
            self.stats._add("p", "swaps", 5)
        self.assertEqual((self.stats.summary("p")["count"], towerless.SwapStats(self.path).summary("p")["count"]), (1, 0))
        self.stats._add("p", "swaps", 7)
        self.assertEqual(towerless.SwapStats(self.path).summary("p")["count"], 2)

    def test_a_file_that_cannot_be_read_is_never_overwritten(self):
        self.stats._add("p", "swaps", 5)
        with mock.patch.object(towerless.SwapStats, "_read", side_effect=PermissionError("locked")):
            self.stats._add("p", "swaps", 7)
        self.assertEqual(towerless.SwapStats(self.path).summary("p")["count"], 1)
        self.stats._add("p", "swaps", 9)
        self.assertEqual(towerless.SwapStats(self.path).summary("p")["count"], 3)

    def test_the_tower_belongs_to_one_printer_and_job(self):
        self.stats.remember_box("other", "a.gcode", self.BOX)
        self.stats.remember_box("p", "b.gcode", self.BOX)
        self.swap(0, 1, tower=True)
        self.assertEqual(self.stats.summary("p")["tower_count"], 0)

    def test_only_a_visit_behind_a_timed_change_counts(self):
        self.stats.remember_box("p", "a.gcode", self.BOX)
        for i in range(12):                                          # too quick to be sampled lifted: no change is timed
            self.feed(i % 2, 50, 50, 1.0)
            self.feed(1 - i % 2, 135, 135, 1.0)
            self.feed(1 - i % 2, 60, 60, 1.0)
        s = self.stats.summary("p")
        self.assertEqual((s["count"], s["tower_count"]), (0, 0))
        for _ in range(towerless.MIN_SWAPS):
            self.stats._add("p", "swaps", 5)
        self.assertEqual(self.stats.tower_seconds("p"), (towerless.TOWER_S, False))

    def test_visits_kept_before_they_were_paired_count_for_nothing(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"printers": {"p": {"swaps": [5] * 12, "tower": [40] * 12, "updated": 1}}, "boxes": {}}, f)
        stats = towerless.SwapStats(self.path)
        self.assertEqual((stats.summary("p")["count"], stats.summary("p")["tower_count"]), (12, 0))
        self.assertEqual(stats.tower_seconds("p"), (towerless.TOWER_S, False))
        for n in range(1, towerless.MIN_SWAPS + 1):
            stats._add("p", "tower", 9)
            self.assertEqual(towerless.SwapStats(self.path).tower_seconds("p"), (9.0, True) if n == towerless.MIN_SWAPS else (towerless.TOWER_S, False))

    def test_without_a_folder_it_stays_in_memory(self):
        self.stats = towerless.SwapStats(None)
        self.swap(0, 1)
        self.assertEqual(self.stats.summary("p")["count"], 1)


if __name__ == "__main__":
    unittest.main()
