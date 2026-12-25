"""swapless.py: the new order, and above all that verify() refuses every way a rewrite could go wrong."""

import os
import re
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import gcode  # noqa: E402
import swapless  # noqa: E402
from test_towerless import FLAVOURS, refusal  # noqa: E402
from towerless_gcode import CLOSE, CORNERS, sliced  # noqa: E402


def rewrite(lines, **options):
    return swapless.rewrite(lines, gcode.settings(lines), {"swapless_" + k: v for k, v in options.items()})


def plastic(lines):
    """Every printed line as the brief of the check has it: (tool, z, x0, y0, x1, y1, E), read apart from swapless.py."""
    out, tool, x, y, z, body, up = [], None, 0.0, 0.0, 0.0, False, False
    for line in lines:
        body = body or line == ";LAYER_CHANGE"
        if line.startswith("PRINT_END"):
            break
        if re.match(r"T\d", line):
            tool = int(line[1])
        elif line in ("G90", "G91"):
            up = line == "G91"
        elif re.match(r"G[0-3] ", line):
            w = {k: float(v) for k, v in re.findall(r"([XYZEIJ])(-?[\d.]+)", line.split(";")[0])}
            if up:
                z += w.get("Z", 0)
                continue
            nx, ny, z = w.get("X", x), w.get("Y", y), w.get("Z", z)
            if body and w.get("E", 0) > 0 and (nx, ny) != (x, y):
                out.append((tool, round(z, 4), x, y, nx, ny, w["E"], w.get("I"), w.get("J")))
            x, y = nx, ny
    return out


class RewriteTests(unittest.TestCase):
    def test_fewer_changes_and_the_same_plastic(self):
        for flavour in FLAVOURS:
            for batch, after in ((2, 12), (3, 9), (4, 9)):
                with self.subTest(flavour=flavour, batch=batch):
                    lines = sliced(flavour, layers=7)
                    copy = list(lines)
                    new, report = rewrite(lines, batch=batch)
                    self.assertEqual(lines, copy)
                    self.assertEqual((report["swaps_before"], report["swaps_after"], report["blocked"]), (21, after, 0))
                    self.assertEqual(report["saved_s"], (21 - after) * 6)
                    self.assertGreater(report["windows"], 0)
                    self.assertEqual(sorted(map(str, plastic(new))), sorted(map(str, plastic(lines))))
                    self.assertNotEqual(plastic(new), plastic(lines))
                    self.assertEqual(sum(l.startswith(swapless.SWAPLESS_MARK) for l in new), 1)
                    self.assertEqual([l for l in new if l.startswith("SET_PRINT_STATS_INFO")],
                                     [l for l in lines if l.startswith("SET_PRINT_STATS_INFO")])

    def test_the_first_layer_keeps_its_order(self):
        lines = sliced(layers=5)
        new, _ = rewrite(lines, batch=4)
        first = [p for p in plastic(lines) if p[1] == 0.25]
        self.assertEqual(plastic(new)[:len(first)], first)

    def test_arcs_are_kept(self):
        lines = sliced("orca", layers=5)
        new, _ = rewrite(lines)
        self.assertEqual(sum(l.startswith("G3 ") for l in new), sum(l.startswith("G3 ") for l in lines))
        self.assertTrue(any(l.startswith("G3 ") for l in lines))

    def test_parts_too_close_are_blocked(self):
        lines = sliced(at=CLOSE)
        new, report = rewrite(lines)
        self.assertIs(new, lines)
        self.assertEqual((report["swaps_after"], report["windows"], report["blocked"]), (report["swaps_before"], 0, 5))
        near = ((60.0, 100.0), (60.0 + 14 + 30, 100.0))        # 30 mm between two parts
        lines = sliced(tools=2, at=near, layers=5)
        self.assertGreater(rewrite(lines, clear_radius_mm=25.0)[1]["windows"], 0)
        self.assertEqual(rewrite(lines, clear_radius_mm=35.0)[1]["windows"], 0)

    def test_the_height_limit_keeps_layers_apart(self):
        lines = sliced(layers=7)                                # 0.2 mm layers
        self.assertEqual(rewrite(lines, batch=4, max_dz_mm=0.1)[1]["windows"], 0)
        two, four = rewrite(lines, batch=4, max_dz_mm=0.2)[1], rewrite(lines, batch=4, max_dz_mm=0.6)[1]
        self.assertGreater(two["swaps_after"], four["swaps_after"])

    def test_parts_of_different_heights(self):
        for tops in ([3, 8, 8, 2], [8, 1, 4, 8]):
            lines = sliced(layers=8, tops=tops)
            new, report = rewrite(lines, batch=3)
            self.assertLess(report["swaps_after"], report["swaps_before"])
            self.assertEqual(sorted(map(str, plastic(new))), sorted(map(str, plastic(lines))))

    def test_after_the_plugins_own_gcode_work(self):
        """The rewrite runs on what gcode.process() leaves, with other toolheads and stored pressure advance."""
        for flavour in FLAVOURS:
            lines = sliced(flavour, layers=6)
            cfg = gcode.settings(lines)
            heads = [{"index": t, "loaded": True, "type": "PLA", "nozzle": 0.4} for t in range(4)]
            mapping = {0: 2, 1: 3, 2: 0, 3: 1}
            done, _ = gcode.process(lines, cfg, {"purifier": "auto"}, mapping, heads, "0.0.0")
            done = gcode.stored_pressure_advance(done, {t: 0.021 for t in range(4)}, mapping, cfg)
            new, report = swapless.rewrite(done, cfg, {})
            self.assertLess(report["swaps_after"], report["swaps_before"])
            self.assertEqual(sorted(map(str, plastic(new))), sorted(map(str, plastic(done))))

    def test_preconditions(self):
        good = sliced()
        body = good.index("SET_PRINT_STATS_INFO TOTAL_LAYER=6 CURRENT_LAYER=3")
        with_line = lambda line: good[:body] + [line] + good[body:]   # noqa: E731
        for reason, lines in (
                ("not_u1", sliced(printer_model="Other", printer_settings_id="Other")),
                ("by_object", sliced(print_sequence="by object")), ("tower_on", sliced(tower=True)),
                ("tower_on", [l.replace("Sparse infill", "Prime tower") for l in good]),
                ("absolute_e", sliced(absolute=True)), ("single_tool", sliced(tools=1)),
                ("processed", rewrite(good)[0]), ("processed", ["; TOWERLESS v0"] + good),
                ("multiace", ["; multiACE processed: 1"] + good), ("timelapse", sliced(timelapse_type=1)),
                ("custom", with_line(";PAUSE_PRINT")), ("custom", with_line(";TYPE:Custom")),
                ("command", with_line("M600")), ("command", with_line("G28")), ("command", with_line("G92 X0")),
                ("command", with_line("G1 X1 Q2")), ("command", with_line("SAVE_VARIABLE VARIABLE=a VALUE=1")),
                ("tools", with_line("T4")), ("structure", [l for l in good if l != "PRINT_END"]),
                ("structure", [l for l in good if l != ";LAYER_CHANGE"]),
                ("structure", [l for l in good if l != "G91"]),
                ("z_move", [l + " Z0.3" if l.startswith("G1 X54 Y64 E") else l for l in good]),
                ("outside", sliced(at=(*CORNERS[:3], (-60.0, 220.0))))):
            with self.subTest(reason=reason):
                self.assertEqual(refusal(self, rewrite, lines).reason, reason)

    def test_options_are_held_inside_their_limits(self):
        self.assertEqual(swapless.options({}), {k: v[2] for k, v in swapless.LIMITS.items()})
        self.assertEqual(swapless.options({"swapless_batch": 9, "swapless_clear_radius_mm": 1, "swapless_max_dz_mm": 50,
                                           "swapless_z_hop_mm": 0}),
                         {"swapless_batch": 4, "swapless_clear_radius_mm": 25.0, "swapless_max_dz_mm": 2.0, "swapless_z_hop_mm": 0.5})
        self.assertEqual(swapless.options({"swapless_batch": True, "swapless_max_dz_mm": float("nan"), "swapless_z_hop_mm": "2"}),
                         {k: v[2] for k, v in swapless.LIMITS.items()})

    def test_a_long_file_is_quick(self):
        lines = sliced(layers=900)
        started = time.time()
        rewrite(lines)
        self.assertLess(time.time() - started, 30)


class VerifyTests(unittest.TestCase):
    """Each test damages a good rewrite in one way."""

    @classmethod
    def setUpClass(cls):
        cls.lines = sliced(layers=7)
        cls.cfg = gcode.settings(cls.lines)
        cls.opts = swapless.options({"swapless_batch": 3})
        cls.new, _ = swapless.rewrite(cls.lines, cls.cfg, cls.opts)
        cls.first, cls.end = swapless.body_span(cls.new)

    def refused(self, new, opts=None):
        found = refusal(self, swapless.verify, self.lines, new, opts or self.opts, self.cfg)
        self.assertEqual(found.reason, "verify")
        return found.detail

    def at(self, start, n=0):
        return [i for i in range(self.first, self.end) if self.new[i].startswith(start)][n]

    def edit(self, i, *instead, cut=1):
        return self.new[:i] + list(instead) + self.new[i + cut:]

    def low(self):
        """(line number, tool) inside a chunk printed below another colour's top."""
        top, tool, z = {}, 0, 0.0
        for i in range(self.first, self.end):
            line = self.new[i]
            if re.match(r"T\d", line):
                tool = int(line[1])
            m = re.match(r"G1 Z([\d.]+) F", line)
            z = float(m.group(1)) if m else z
            if line.startswith("G1 X") and re.search(r" E\d*\.\d", line):
                if any(v > z + 0.1 for t, v in top.items() if t != tool):
                    return i, tool
                top[tool] = z
        self.fail("nothing is printed below another colour")

    def test_the_good_one_passes(self):
        before, after = swapless.verify(self.lines, self.new, self.opts, self.cfg)
        self.assertLess(after.changes, before.changes)

    def test_dropped_added_and_changed_plastic(self):
        i = self.at("G1 X54 Y64 E")
        self.assertEqual(self.refused(self.edit(i)), "plastic")
        self.assertEqual(self.refused(self.edit(i, self.new[i], "G1 X50 Y60 E0.1")), "plastic")
        self.assertEqual(self.refused(self.edit(i, self.new[i], self.new[i].replace("Y64", "Y63"))), "plastic")
        self.assertEqual(self.refused(self.edit(i, self.new[i] + "1")), "plastic")
        self.assertEqual(self.refused(self.edit(i, self.new[i].replace("X54", "X54.001"))), "plastic")

    def test_another_order_or_height_within_one_colour(self):
        i = self.at("G1 X54 Y64 E")
        self.assertEqual(self.refused(self.edit(i, self.new[i + 1], self.new[i], cut=2)), "plastic")
        z = self.at("G1 Z0.45 F")
        self.assertEqual(self.refused(self.edit(z, self.new[z].replace("Z0.45", "Z0.47"))), "plastic")

    def test_retraction_state(self):
        i = self.at("G1 E10 F")
        self.assertEqual(self.refused(self.edit(i)), "retraction")                     # printing 10 mm short
        self.assertEqual(self.refused(self.edit(i, "G1 E14 F1800")), "retraction")     # a blob
        i = self.at("G1 E-8.8 F") if any(l.startswith("G1 E-8.8 F") for l in self.new) else self.at("G1 E-")
        self.assertEqual(self.refused(self.edit(i, "G1 E-20 F1800")), "retraction")
        tail = max(k for k in range(self.first, self.end) if self.new[k].startswith("G1 E-"))
        self.assertEqual(self.refused(self.edit(tail, "G1 E-15 F1800")), "retraction")  # what the end G-code starts from

    def test_close_travel_below_another_colour(self):
        i, tool = self.low()
        x, y = CORNERS[tool]
        other = CORNERS[(tool + 1) % 4]
        m = swapless.Machine().start(self.new[:self.first])
        for line in self.new[self.first:i]:
            m.step(line)
        there = "G1 X%s Y%s F18000" % (other[0] + 5, other[1] + 5)
        home = "G1 X%s Y%s F%s" % (m.x, m.y, swapless._fmt(m.feed))
        self.assertEqual(self.refused(self.edit(i, there, home, self.new[i])), "travel")
        up, down = "G1 Z%s F18000" % (m.z + 5), "G1 Z%s F18000" % m.z       # over it, high enough: fine
        swapless.verify(self.lines, self.edit(i, up, there, home, down, "G1 F%s" % swapless._fmt(m.feed), self.new[i]),
                        self.opts, self.cfg)
        near = "G1 X%s Y%s F18000" % (other[0] - 30 if other[0] > x else other[0] + 44, y)   # within 35 mm, not on it
        if other[1] == y:
            self.assertEqual(self.refused(self.edit(i, near, home, self.new[i])), "travel")

    def test_height_between_colours(self):
        self.assertEqual(self.refused(self.new, {**self.opts, "swapless_max_dz_mm": 0.2}), "height")

    def test_radius_is_checked_again(self):
        lines = sliced(tools=2, at=((60.0, 100.0), (120.0, 100.0)), layers=6)      # 46 mm apart
        cfg = gcode.settings(lines)
        new, _ = rewrite(lines)
        swapless.verify(lines, new, swapless.options({}), cfg)
        wide = swapless.options({"swapless_clear_radius_mm": 60.0})
        self.assertIn(refusal(self, swapless.verify, lines, new, wide, cfg).detail, ("travel", "print"))

    def test_a_change_without_its_lift(self):
        for i in range(self.first, self.end):
            if re.match(r"T\d", self.new[i]) and i > self.low()[0]:
                m = swapless.Machine().start(self.new[:self.first])
                for line in self.new[self.first:i]:
                    m.step(line)
                self.assertEqual(self.refused(self.edit(i, "G1 Z%s F18000" % (m.z - 2.4), self.new[i])), "lift")
                return

    def test_a_travel_missing_after_a_change(self):
        i = self.at("T", 2)
        z = next(k for k in range(i, self.end) if self.new[k].startswith("G1 X"))
        self.assertEqual(self.refused(self.edit(z)), "plastic")

    def test_temperatures(self):
        i = self.at("M109 S220", 4)
        self.assertEqual(self.refused(self.edit(i)), "temperature")                     # would print cold
        self.assertEqual(self.refused(self.edit(i, "M109 S260 T1")), "temperature")     # never asked for by the slicer

    def test_state_lines(self):
        i = self.at("SET_VELOCITY_LIMIT ACCEL=500", 5)
        self.assertEqual(self.refused(self.edit(i)), "state")
        i = self.at("M106 S255", 1)
        self.assertIn(self.refused(self.edit(i, "M106 S10")), ("state",))

    def test_layer_lines_and_both_ends(self):
        self.assertEqual(self.refused(self.edit(self.at("SET_PRINT_STATS_INFO", 2))), "layers")
        self.assertEqual(self.refused(self.edit(self.at("TIMELAPSE_TAKE_FRAME", 2))), "layers")
        self.assertEqual(self.refused(["G4 P1"] + self.new), "start_end")
        self.assertEqual(self.refused(self.new[:self.end + 2] + ["M84"] + self.new[self.end + 2:]), "start_end")

    def test_an_unknown_command(self):
        new = self.edit(self.at("T", 2), "SAVE_CONFIG", self.new[self.at("T", 2)])
        self.assertEqual(refusal(self, swapless.verify, self.lines, new, self.opts, self.cfg).reason, "command")

    def test_the_printers_height(self):
        self.assertEqual(refusal(self, swapless.verify, self.lines, self.new, self.opts,
                                 {**self.cfg, "printable_height": "1"}).detail, "top")


if __name__ == "__main__":
    unittest.main()
