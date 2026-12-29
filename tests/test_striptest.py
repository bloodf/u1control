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
                    self.assertEqual(sum(bool(gcode.LAYER_RE.match(l)) for l in new), 1)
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
                ("nozzle", sliced(nozzle_diameter="0.4,0.4,0.6,0.4")), ("nozzle", sliced(nozzle_diameter="0.4")),
                ("nozzle", sliced(nozzle_diameter="0.4,0.4,0.4")),
                ("processed", ["; SWAPLESS v0"] + good), ("processed", ["; TOWERLESS v0"] + good),
                ("multiace", ["; multiACE processed: 1"] + good),
                ("structure", [l for l in good if l != "PRINT_START"]), ("structure", [l for l in good if l != "PRINT_END"]),
                ("structure", [l for l in good if l != ";LAYER_CHANGE"]),
                ("structure", sliced(nozzle_temperature_initial_layer="60,60,60,60")),
                ("structure", sliced(nozzle_temperature_initial_layer="220,220,230,220")),     # more than the file ever heats T2 to
                ("structure", sliced(filament_diameter="1.75,1.75,2.85,1.75")), ("structure", sliced(filament_diameter="0")),
                ("structure", sliced(filament_flow_ratio="0.98,3,0.98,0.98")), ("structure", sliced(retraction_length="0")),
                ("structure", [l for l in good if "filament_flow_ratio" not in l]),
                ("structure", sliced(filament_diameter="1.75,x,1.75,1.75")), ("structure", sliced(filament_flow_ratio="0.98,0.98,,0.98")),
                ("structure", sliced(retraction_length="1.5,1.5")), ("structure", sliced(nozzle_temperature_initial_layer="220,220,nil,220"))):
            with self.subTest(reason=reason):
                self.assertEqual(refusal(self, build, lines).reason, reason)
        self.assertEqual(refusal(self, striptest.build, [], {}).reason, "not_u1")

    def test_the_start_and_the_end_hold_only_what_the_profiles_write(self):
        good = sliced()
        start, end = good.index("BED_MESH_CALIBRATE PROBE_COUNT=11,11") + 1, good.index("PRINT_END") + 1
        for reason, at, line in (
                ("command", start, "SAVE_CONFIG"), ("command", start, "MY_PURGE"), ("command", start, "M42 P1"),
                ("command", start, "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=300"), ("command", start, "M104 S221 T1"),
                ("command", start, "m109 t2 s260"), ("command", start, "M190 S111"), ("command", start, "G1 E40 F300"),
                ("outside", start, "G1 X100 Y280"), ("outside", start, "g01 x-4"), ("outside", start, "G1 Z60"),
                ("command", start, "G2 X100 Y100 I5 J5"),
                ("command", end, "G1 X0 Y0"), ("command", end, "M84"), ("command", end, "G28"), ("command", end, "RUN_SHELL_COMMAND CMD=x")):
            with self.subTest(line=line):
                self.assertEqual(refusal(self, build, good[:at] + [line] + good[at:]).reason, reason)

    def test_the_start_feeds_only_through_a_nozzle_it_waited_for(self):
        good = sliced()
        wait, line = good.index("M109 S220"), good.index("G1 X185 E15 F360")
        self.assertLess(wait, line)
        purge = good.index("SM_PRINT_PREEXTRUDE_FILAMENT INDEX=0") + 1
        build(good[:purge] + ["G1 E-2 F1200", "M104 T0 S160"] + good[purge:])            # the U1 profile's own lines
        for name, lines in (
                ("no wait since the macros", good[:wait] + good[wait + 1:]), ("only a target", good[:wait] + ["M104 S220"] + good[wait + 1:]),
                ("waited for less", good[:wait] + ["M109 S160"] + good[wait + 1:]), ("cooled again", good[:line] + ["M104 S0"] + good[line:]),
                ("another tool", good[:wait] + ["M109 S220 T1"] + good[wait + 1:]),
                ("a macro in between", good[:line] + ["ROUGHLY_CLEAN_NOZZLE"] + good[line:]),
                ("before any wait", good[:good.index("PRINT_START") + 1] + ["G1 E5 F300"] + good[good.index("PRINT_START") + 1:])):
            with self.subTest(name=name):
                found = refusal(self, build, lines)
                self.assertEqual((found.reason, found.detail), ("structure", "temperature"))

    def test_the_start_purges_as_the_factory_does(self):
        """Once a tool, the mounted one, loaded, behind its own wait, and before Z is homed on the bed."""
        good = sliced()
        purge, wait, home = (good.index(l) for l in ("SM_PRINT_PREEXTRUDE_FILAMENT INDEX=0", "M109 T0 S220", "G28 Z"))
        self.assertLess(wait, purge)
        self.assertLess(purge, home)
        for name, lines in (
                ("another tool", good[:purge] + ["SM_PRINT_PREEXTRUDE_FILAMENT INDEX=1"] + good[purge + 1:]),
                ("no such tool", good[:purge] + ["SM_PRINT_PREEXTRUDE_FILAMENT INDEX=7"] + good[purge + 1:]),
                ("no tool named", good[:purge] + ["SM_PRINT_PREEXTRUDE_FILAMENT"] + good[purge + 1:]),
                ("more than the tool", good[:purge] + ["SM_PRINT_PREEXTRUDE_FILAMENT INDEX=0 LENGTH=500"] + good[purge + 1:]),
                ("no wait", good[:wait] + good[wait + 1:]), ("only a target", good[:wait] + ["M104 T0 S220"] + good[wait + 1:]),
                ("waited for less", good[:wait] + ["M109 T0 S160"] + good[wait + 1:]),
                ("another tool's wait", good[:wait] + ["M109 T1 S220"] + good[wait + 1:]),
                ("cooled again", good[:purge] + ["M104 T0 S0"] + good[purge:]),
                ("a macro in between", good[:purge] + ["ROUGHLY_CLEAN_NOZZLE"] + good[purge:]),
                ("twice", good[:purge] + [good[purge]] + good[purge:]),
                ("behind the homing", good[:purge] + good[purge + 1:home + 1] + ["M109 T0 S220", good[purge]] + good[home + 1:]),
                ("before the filament is loaded", [*(l for l in good[:purge + 1] if l != "SM_PRINT_AUTO_FEED EXTRUDER=0"),
                                                   "SM_PRINT_AUTO_FEED EXTRUDER=0", *good[purge + 1:]])):
            with self.subTest(name=name):
                self.assertEqual(refusal(self, build, lines).reason, "structure")
        build(good[:purge] + good[purge + 1:])

    def test_only_the_factory_tool_change_is_copied(self):
        good = sliced()
        at = next(i for i, l in enumerate(good) if l == "T2")
        for name, lines in (
                ("a move", good[:at] + ["G1 X10 Y200 F9000"] + good[at:]), ("a macro", good[:at] + ["MY_WIPE"] + good[at:]),
                ("a lift of 40 mm", good[:at - 6] + [l.replace("Z1.5", "Z40") for l in good[at - 6:at]] + good[at:]),
                ("a lift down", good[:at - 6] + [l.replace("Z1.5", "Z-1.5") for l in good[at - 6:at]] + good[at:]),
                ("the purge twice", good[:at + 1] + [good[at + 1]] + good[at + 1:]),
                ("a purge further on", good[:at + 3] + [good[at + 1]] + good[at + 3:]),
                ("the purge out of its place", good[:at + 1] + [good[at + 2], good[at + 1]] + good[at + 3:]),
                ("another tool's purge", good[:at + 1] + ["SM_PRINT_PREEXTRUDE_FILAMENT INDEX=1"] + good[at + 2:])):
            with self.subTest(name=name):
                self.assertIn(refusal(self, build, lines).reason, ("structure", "command", "outside"))

    def test_each_tool_has_its_own_ceiling(self):
        """T3 prints at 250 and T1 at 220: 250 on T1 is refused although the file has it."""
        lines, tool = [], 0
        for l in sliced(nozzle_temperature_initial_layer="220,220,220,250"):
            tool = int(l[1]) if re.match(r"T\d", l) else tool
            m = re.match(r"(M10[49]) (.*)S220(.*)", l)
            named = re.search(r"T(\d)", l) if m else None
            lines.append("%s %sS%d%s" % (m[1], m[2], 250 if (int(named[1]) if named else tool) == 3 else 220, m[3]) if m else l)
        self.assertEqual(striptest.ceilings(lines, gcode.settings(lines)), {0: 220, 1: 220, 2: 220, 3: 250})
        new, legend = build(lines)
        self.assertEqual(legend["temps"], [220, 220, 220, 250])
        cfg, z = gcode.settings(lines), 0.25
        at = next(i for i, l in enumerate(new) if l.startswith("M109 S220 T1"))
        uses = striptest.plan([0, 1, 2, 3], "quick")
        striptest.check(new, lines, cfg, uses, z)
        bad = new[:at] + ["M109 S250 T1", "M109 S220 T1"] + new[at + 1:]
        self.assertEqual(refusal(self, striptest.check, bad, lines, cfg, uses, z).detail, "temperature")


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

    def tool(self, i):
        return next(int(l[1]) for l in reversed(self.new[:i]) if re.match(r"T\d", l))

    def test_amounts_are_worked_out_apart_from_the_generator(self):
        """Every line 15 % too thick or 25 % too thin, all alike: build()'s own numbers would agree with themselves."""
        for by in (1.15, 0.75):
            new = [re.sub(r"E([\d.]+)$", lambda m: "E%.5f" % (float(m[1]) * by), l) if re.match(r"G1 X\S+ Y\S+ E[\d.]+$", l) else l
                   for l in self.new]
            self.assertEqual(refusal(self, striptest.check, new, *self.args).detail, "E")

    def test_the_good_one_passes(self):
        striptest.check(self.new, *self.args)

    def test_start_bed_target_matches_source(self):
        at = next(i for i, line in enumerate(self.new[:self.first]) if line.startswith(("M140 ", "M190 ")))
        altered = re.sub(r"S[\d.]+", "S95", self.new[at])
        self.assertEqual(self.refused(at, altered).detail, "start_end")

    def test_strips_match_legend_positions(self):
        # Translate every generated strip and connecting travel 1 mm right.
        moved = self.new[:self.first] + [
            re.sub(r"(?<= X)[\d.]+", lambda m: str(float(m[0]) + 1), line)
            if line.startswith("G1 X") else line
            for line in self.new[self.first:self.end]
        ] + self.new[self.end:]
        self.assertEqual(refusal(self, striptest.check, moved, *self.args).detail, "strips")

    def test_factory_purge_is_preserved(self):
        at = self.at("SM_PRINT_PREEXTRUDE_FILAMENT")
        self.assertEqual(self.refused(at).detail, "command")

    def test_strip_feed_matches_plan(self):
        at = self.at("G1 F3000")
        self.assertEqual(self.refused(at, "G1 F1500").detail, "strips")

    def test_heater_schedule_matches_plan(self):
        for comment in ("; preheat T", ";cooldown"):
            at = next(i for i in range(self.first, self.end) if comment in self.new[i])
            with self.subTest(comment=comment):
                self.assertEqual(self.refused(at).detail, "temperature")

    def test_the_whole_way_in_is_checked(self):
        """From the start G-code's own line at X185 Y1 to the first strip at X12 Y22."""
        at, known = self.at("G1 X12 Y22 F"), self.new
        for name, way in (("a curve that leaves the strips' area", "G2 X12 Y22 I-86.5 J10.5"), ("one axis only", "G1 X12 F30000"),
                          ("it ends outside", "G1 X12 Y2 F30000"), ("it feeds", "G1 X12 Y22 E0.1 F3000")):
            with self.subTest(name=name):
                found = refusal(self, striptest.check, known[:at] + [way] + known[at:], *self.args)
                self.assertIn((found.reason, found.detail if found.reason == "verify" else ""), (("verify", "outside"), ("outside", "")))
        self.assertEqual(self.refused(at, "G1 X12 F30000", "G1 Y22 F30000").detail, "outside")      # half of it unknown

    def test_no_way_in_from_an_unknown_place(self):
        """The slicer's own T0 behind the start G-code would leave the place open: build() leaves the repeated one out, and
        check() refuses a file that has it, or whose first travel starts anywhere no line named."""
        self.assertIn("T0", self.lines[self.lines.index("G1 X185 E15 F360"):swapless.body_span(self.lines)[0]])
        m = towerless.Machine().start(self.new[:self.first])
        self.assertEqual((m.x, m.y, m.lost & {"X", "Y"}), (185, 1, set()))
        for line in ("T0", "MOVE_TO_XY_IDLE_POSITION_EXTRUDER", "G28 X Y"):
            new = self.new[:self.first] + [line] + self.new[self.first:]
            with self.subTest(line=line):
                found = refusal(self, striptest.check, new, *self.args)
                self.assertEqual((found.reason, found.detail), ("verify", "outside"))
        out = next(i for i in range(self.at("T1"), self.end) if self.new[i].startswith("G1 X"))      # from the dock: straight, no plastic
        self.assertEqual(self.refused(out, self.new[out] + " E0.1").detail, "outside")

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
                if found.reason != "outside":              # the simulator itself refuses to leave the bed
                    self.assertEqual((found.reason, found.detail), ("verify", detail))
        arc = ("G1 X16 Y28 F3000", "G3 X66 Y28 I25 J0")      # both ends are inside, the curve goes down to Y3
        self.assertEqual(self.refused(over, *arc, self.new[over]).detail, "outside")
        prime = self.at("G1 E2 F360")                          # a cold nozzle feeds nothing, not even without a move
        self.assertEqual(self.refused(prime, "M104 S100 T%d" % self.tool(prime), self.new[prime]).detail, "temperature")
        self.assertEqual(self.refused(over, "SDCARD_PRINT_FILE FILENAME=x").reason, "verify")
        self.assertEqual(self.refused(over, "SAVE_CONFIG").reason, "command")
        self.assertEqual(self.refused(self.end + 2, "PRINT_END", "M84").detail, "start_end")


if __name__ == "__main__":
    unittest.main()
