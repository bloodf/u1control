"""striptest.py: what it accepts as a template, what the test holds, and that check() refuses a file with anything out of
place. Nothing here is sent to a printer."""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import gcode  # noqa: E402
import striptest  # noqa: E402
import swapless  # noqa: E402
import towerless  # noqa: E402
from test_towerless import FLAVOURS, refusal  # noqa: E402
from towerless_gcode import sliced  # noqa: E402


def build(lines, mode="quick"):
    return striptest.build(lines, gcode.settings(lines), mode)


class BuildTests(unittest.TestCase):
    def test_every_mode_from_both_slicers(self):
        for flavour in FLAVOURS:
            lines = sliced(flavour)
            for mode, treatments in (("quick", {"none", "part2"}), ("round2", {"none", "r5", "jit", "combo"}),
                                     ("ooze", {"none", "sb60", "sb30", "sb0"})):
                with self.subTest(flavour=flavour, mode=mode):
                    new, legend = build(lines, mode)
                    strips = legend["strips"]
                    self.assertEqual((legend["mode"], legend["bed"], legend["temps"]), (mode, 270, [220] * 4))
                    self.assertEqual({s["treat"] for s in strips if s["measured"]}, treatments)
                    for t in range(4):                    # every toolhead gets every treatment, once after a long rest
                        self.assertEqual({s["treat"] for s in strips if s["measured"] and s["tool"] == t}, treatments)
                        rest = {s["treat"] for s in strips if s["tool"] == t and (s["idle"] or 0) >= striptest.MODES[mode][1]}
                        self.assertEqual(rest, treatments)
                    self.assertEqual(sum(l == ";TYPE:Outer wall" for l in new), len(strips))
                    self.assertEqual(sum(l == ";LAYER_CHANGE" for l in new), 1)
                    self.assertIn("SET_PRINT_STATS_INFO TOTAL_LAYER=1 CURRENT_LAYER=1", new)

    def test_the_slicers_own_start_change_and_end(self):
        lines = sliced()
        new, _ = build(lines)
        for line in ("PRINT_START", "SM_PRINT_AUTO_FEED EXTRUDER=3", "BED_MESH_CALIBRATE PROBE_COUNT=11,11", "M190 S35",
                     "PRINT_END", "TIMELAPSE_STOP", "SM_PRINT_PREEXTRUDE_FILAMENT INDEX=2", "M400"):
            self.assertIn(line, new)
        self.assertFalse([l for l in new if l.startswith("EXCLUDE_OBJECT")])
        first, end = swapless.body_span(new)
        for i in range(first, end):
            if re.match(r"T\d", new[i]):
                block = new[i - 7:i]
                self.assertIn("G91", block)
                self.assertTrue(any(l.startswith("M109 S220") for l in block))

    def test_it_stays_on_the_bed_in_one_layer(self):
        for mode in striptest.MODES:
            new, _ = build(sliced(), mode)
            first, end = swapless.body_span(new)
            up = False
            for line in new[first:end]:
                up = line == "G91" or up and line != "G90"
                if line.startswith("G1 ") and not up:
                    w = towerless.words(line)
                    self.assertTrue(5 <= w.get("X", 5) <= 265 and 5 <= w.get("Y", 5) <= 265, line)
                    self.assertLessEqual(w.get("Z", 0), 6, line)
                    if w.get("E", 0) > 0 and "X" in w:
                        self.assertNotIn("Z", w)

    def test_nothing_the_scope_leaves_out(self):
        for mode in ("dock", "brush", "", None):
            self.assertEqual(refusal(self, build, sliced(), mode).reason, "structure")
        self.assertNotIn("dock", striptest.TREATMENTS)

    def test_templates_refused(self):
        good = sliced()
        for reason, lines in (
                ("not_u1", sliced(printer_model="Other", printer_settings_id="Other")), ("tower_on", sliced(tower=True)),
                ("tower_on", [l.replace("Sparse infill", "Prime tower") for l in good]),
                ("absolute_e", sliced(absolute=True)), ("by_object", sliced(print_sequence="by object")),
                ("single_tool", sliced(tools=1)), ("tools", sliced(tools=2)), ("tools", sliced(tools=3)),
                ("tools", [l for l in good if l != "SM_PRINT_AUTO_FEED EXTRUDER=2"]),
                ("nozzle", sliced(nozzle_diameter="0.4,0.4,0.6,0.4")),
                ("multiace", ["; multiACE processed: 1"] + good),
                ("structure", [l for l in good if l != "PRINT_START"]), ("structure", [l for l in good if l != "PRINT_END"]),
                ("structure", [l for l in good if l != ";LAYER_CHANGE"]),
                ("structure", sliced(nozzle_temperature_initial_layer="60,60,60,60"))):
            with self.subTest(reason=reason):
                self.assertEqual(refusal(self, build, lines).reason, reason)
        self.assertEqual(refusal(self, striptest.build, [], {}).reason, "not_u1")


class CheckTests(unittest.TestCase):
    """check() reads the finished text; every damaged copy is refused."""

    @classmethod
    def setUpClass(cls):
        cls.lines = sliced()
        cls.cfg = gcode.settings(cls.lines)
        seen = []
        real = striptest.check
        striptest.check = lambda *args: (seen.append(args), real(*args))
        try:
            cls.new, _ = striptest.build(cls.lines, cls.cfg, "quick")
        finally:
            striptest.check = real
        cls.args = seen[0][1:]
        cls.first, cls.end = swapless.body_span(cls.new)

    def at(self, start, n=0):
        return [i for i in range(self.first, self.end) if self.new[i].startswith(start)][n]

    def refused(self, i, *instead):
        new = self.new[:i] + list(instead) + self.new[i + 1:]
        return refusal(self, striptest.check, new, *self.args)

    def test_the_good_one_passes(self):
        striptest.check(self.new, *self.args)

    def test_damaged_files(self):
        plastic = self.at("G1 X62 Y", 3)
        line = self.new[plastic]
        over = self.at("G1 X12 Y", 2)
        for detail, args in (
                ("outside", (over, "G1 X268 Y100 F30000", self.new[over])), ("outside", (over, "G1 X12 Y-3 F30000", self.new[over])),
                ("height", (over, "G1 Z40 F30000", self.new[over])), ("height", (plastic, "G1 Z0.4 F3000", line)),
                ("height", (over, "G1 Z-0.1 F30000", self.new[over])),
                ("temperature", (self.at("M109 S220", 1), "M109 S290 T2")), ("temperature", (self.at("M109 S220", 1), "M104 S220 T2")),
                ("retraction", (self.at("G1 E10 F"),)), ("retraction", (self.at("G1 E10 F"), "G1 E14 F1800")),
                ("retraction", (self.at("G1 E-9.7 F"), "G1 E-25 F1800")),
                ("E", (plastic, re.sub(r"E[\d.]+", "E9", line))), ("strips", (self.end - 1, "T3", "G1 X100 Y100 Z0.25 F3000", self.new[self.end - 1])),
                ("command", (over, "M140 S110", self.new[over])), ("command", (over, "M190 S110", self.new[over]))):
            with self.subTest(detail=detail, args=args[1:]):
                found = self.refused(*args)
                self.assertEqual((found.reason, found.detail), ("verify", detail))
        self.assertEqual(self.refused(over, "SDCARD_PRINT_FILE FILENAME=x").reason, "verify")
        self.assertEqual(self.refused(over, "SAVE_CONFIG").reason, "command")
        self.assertEqual(self.refused(self.end + 2, "PRINT_END", "M84").detail, "start_end")


if __name__ == "__main__":
    unittest.main()
