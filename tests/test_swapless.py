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
import towerless  # noqa: E402
from test_towerless import FLAVOURS, refusal  # noqa: E402
from towerless_gcode import CLOSE, CORNERS, sliced  # noqa: E402


def rewrite(lines, **options):
    return swapless.rewrite(lines, gcode.settings(lines), {"swapless_" + k: v for k, v in options.items()})


def plastic(lines):
    """Every printed line as the brief of the check has it: (tool, z, x0, y0, x1, y1, E), read apart from swapless.py."""
    out, tool, x, y, z, body, up = [], None, 0.0, 0.0, 0.0, False, False
    for line in lines:
        body = body or line in (";LAYER_CHANGE", "; CHANGE_LAYER")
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

    def test_the_files_own_tags_are_written_back(self):
        lines = sliced("orca26", layers=5)
        new, _ = rewrite(lines)
        self.assertFalse([l for l in new if re.match(r";(TYPE|WIDTH|HEIGHT|Z):", l)])
        self.assertEqual(sum(l.startswith("; CHANGE_LAYER") for l in new), 5)
        self.assertEqual(sum(l.startswith("; Z_HEIGHT") for l in new), 5)
        cfg = gcode.settings(lines)
        self.assertEqual(refusal(self, swapless.rewrite, [l.replace("Sparse infill", "Prime tower") for l in lines], cfg, {}).reason, "tower_on")
        for stop in ("; PAUSE_PRINTING", "; FEATURE: Custom", "; CUSTOM_GCODE"):
            at = lines.index("; CHANGE_LAYER") + 40
            self.assertEqual(refusal(self, swapless.rewrite, lines[:at] + [stop] + lines[at:], cfg, {}).reason, "custom")

    def test_a_layer_a_colour_finishes_faster_than_it_may_cool_is_not_merged(self):
        """Every part here takes a tool 1.4 to 2.4 s a layer. The limit is its own filament's; without one, OrcaSlicer's 5 s."""
        for limit, merged in (("0,0,0,0", True), ("1,1,1,1", True), ("4,4,4,4", False), ("1,1,8,1", False)):
            lines = sliced(layers=7, slow_down_layer_time=limit)
            new, report = rewrite(lines)
            with self.subTest(limit=limit):
                self.assertEqual((report["windows"] > 0, report["short"]), (merged, 0 if merged else 6))
                self.assertEqual(new is lines, not merged)
        lines = [l for l in sliced(layers=7) if "slow_down_layer_time" not in l]
        self.assertEqual(rewrite(lines)[1]["windows"], 0)
        lines = sliced(layers=8, tops=[8, 8, 3, 8], slow_down_layer_time="1,1,8,1")   # T2 is slow to cool, but gone after 3 layers
        report = rewrite(lines)[1]
        self.assertGreater(report["windows"], 0)
        self.assertEqual(report["short"], 2)

    def test_a_heater_switched_off_in_standby_stays_off(self):
        lines = [re.sub(r"^M104 S70 (T\d ;.*cooldown)", r"M104 S0 \1", l) for l in sliced(layers=9, at=CORNERS)]
        cfg = {**gcode.settings(lines), "preheat_time": "0.1"}
        with_long_rest, _ = swapless.rewrite(lines, cfg, {"swapless_batch": 4})
        self.assertTrue(any(l.startswith("M104 S0 T") for l in with_long_rest[len(lines) // 3:]))
        self.assertFalse([l for l in with_long_rest if l.startswith("M104 S70")])

    def test_off_is_kept_in_a_short_rest_and_checked_for_every_rest(self):
        """The slicer's M104 S0 is no standby to save: it is written however soon the tool is back, and one that is
        missing is refused although the same tool is switched off elsewhere."""
        lines = [re.sub(r"^M104 S70 (T\d ;.*cooldown)", r"M104 S0 \1", l) for l in sliced(layers=9)]
        cfg = gcode.settings(lines)                          # preheat_time 30: every rest here is shorter than twice that
        new, report = swapless.rewrite(lines, cfg, {"swapless_batch": 2})
        self.assertGreater(report["windows"], 0)
        first, end = swapless.body_span(new)
        off, tool = set(), 0
        for line in new[first:end]:
            if m := re.match(r"M104 S0 T(\d)", line):
                off.add(int(m[1]))
            elif (m := re.match(r"T(\d)", line)) and int(m[1]) != tool:
                self.assertIn(tool, off)
                tool = int(m[1])
                off.discard(tool)
        opts = swapless.options({"swapless_batch": 2})
        swapless.verify(lines, new, opts, cfg)
        for t in range(4):
            at = [i for i in range(first, end) if new[i].startswith("M104 S0 T%d" % t)]
            self.assertGreater(len(at), 2)
            with self.subTest(tool=t):
                found = refusal(self, swapless.verify, lines, new[:at[1]] + new[at[1] + 1:], opts, cfg)
                self.assertEqual((found.reason, found.detail), ("verify", "temperature"))

    def test_off_wins_over_a_warmer_standby(self):
        """A toolhead the slicer once cooled to 70 and once switched off is not kept at 70."""
        lines, seen = sliced(layers=17), {}
        for i, l in enumerate(lines):
            if m := re.match(r"M104 S70 (T\d)", l):
                seen[m[1]] = seen.get(m[1], 0) + 1
                lines[i] = l.replace("S70", "S0") if seen[m[1]] == 2 else l
        cfg = {**gcode.settings(lines), "preheat_time": "0.1"}
        first, end = swapless.body_span(lines)
        self.assertEqual(swapless.read(lines, first, end)[1]["standby"][1], {0.0, 70.0})
        new, report = swapless.rewrite(lines, cfg, {"swapless_batch": 4})
        self.assertGreater(report["windows"], 0)
        start = next(i for i, (a, b) in enumerate(zip([l for l in new if not l.startswith(swapless.SWAPLESS_MARK)], lines)) if a != b)
        standby = []
        for t in range(4):         # a tool's last one is the slicer's own end
            standby += [l.split()[1] for l in new[start:] if re.match(r"M104 S\d+ T%d .*cooldown" % t, l)][:-1]
        self.assertGreater(len(standby), 3)
        self.assertEqual(set(standby), {"S0"})

    def test_off_after_a_low_standby_is_seen(self):
        lines = sliced(layers=6)
        at = [i for i, l in enumerate(lines) if l.startswith("M104 S70 T1")][0]
        lines[at:at + 1] = [lines[at].replace("S70", "S15"), lines[at].replace("S70", "S0")]
        self.assertIn(0.0, swapless.read(lines, *swapless.body_span(lines))[1]["standby"][1])

    def test_every_tool_ends_retracted_as_the_slicer_left_it(self):
        lines = sliced(layers=6)
        for batch in (2, 3, 4):
            new, _ = rewrite(lines, batch=batch)
            before, after = (swapless.Trace(some, *swapless.body_span(some)) for some in (lines, new))
            self.assertEqual(set(before.end), set(after.end))
            for t, fed in before.end.items():
                self.assertAlmostEqual(after.end[t], fed, places=3)
        self.assertEqual(len({round(v, 1) for v in before.end.values()}), 2)      # the last tool and the parked ones differ

    def test_what_the_slicer_cooled_at_the_end_is_cooled(self):
        """The new last tool is another one than the slicer's: all heaters still end as the slicer left them."""
        lines = sliced(layers=6)
        at = lines.index("M106 S0", len(lines) - 90)
        last = next(int(l[1]) for l in reversed(lines) if re.match(r"T\d", l))
        lines[at:at] = ["M104 S0 T%d" % t for t in range(4) if t != last]
        new, report = rewrite(lines, batch=3)
        self.assertLess(report["swaps_after"], report["swaps_before"])

        def final(some):
            m = swapless.Machine().start(some[:swapless.body_span(some)[0]])
            for line in some[slice(*swapless.body_span(some))]:
                m.step(line)
            return m.tool, m.temp
        self.assertEqual(final(new)[1], final(lines)[1])
        self.assertEqual(sorted(final(new)[1].values()), [0, 0, 0, 220])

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
                ("command", with_line("G92")), ("command", with_line("g1 X5")), ("absolute_e", with_line(" m82 ; x")),
                ("absolute_e", [l for l in good if l != "M83"]), ("structure", [l for l in good if l != "G90"]),
                ("structure", [l if l != "SM_PRINT_PREEXTRUDE_FILAMENT INDEX=1" else "SM_PRINT_PREEXTRUDE_FILAMENT INDEX=2" for l in good]),
                ("structure", [k for l in good for k in ([l, l] if l == "SM_PRINT_PREEXTRUDE_FILAMENT INDEX=1" else [l])]),
                ("structure", [k for l in good for k in ([l, "SM_PRINT_PREEXTRUDE_FILAMENT INDEX=1"] if l == "M106 P2 S178" else [l])]),
                ("structure", with_line("SM_PRINT_PREEXTRUDE_FILAMENT INDEX=0")),
                ("structure", sliced(slow_down_layer_time="1,x,1,1")), ("structure", sliced(slow_down_layer_time="1,1")),
                ("structure", [l.replace("G1 Z1.5 F600", "G1 Z9 F600") for l in good]),
                ("outside", with_line("G1 X280 Z100")),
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

    def test_transient_retraction_state(self):
        i = self.at("G1 E10 F")
        for amount in (2, -12):
            with self.subTest(amount=amount):
                damaged = self.edit(i, self.new[i], f"G1 E{amount} F1800", f"G1 E{-amount} F1800")
                self.assertEqual(self.refused(damaged), "retraction")
        swapless.verify(self.lines, self.new, self.opts, self.cfg)

    def test_the_retraction_every_tool_ends_with(self):
        """Between the extremes of all tools is not enough: a parked tool left at 5 mm where the slicer had 10."""
        ends = swapless.Trace(self.new, self.first, self.end).end
        last = next(int(l[1]) for l in reversed(self.new[:self.end]) if re.match(r"T\d", l))
        parked = next(t for t in ends if t != last)
        tool, at = 0, None
        for i in range(self.first, self.end):
            tool = int(self.new[i][1]) if re.match(r"T\d", self.new[i]) else tool
            at = i if tool == parked and re.match(r"G1 E-[\d.]+ F", self.new[i]) else at
        for by in (-1.0, 1.0):
            e = towerless.words(self.new[at])["E"] + by
            self.assertEqual(self.refused(self.edit(at, "G1 E%s F1800" % swapless._fmt(e))), "retraction")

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

    def test_an_obstacle_stays_one_for_the_whole_print(self):
        """A part 20 mm high, then the print goes on above it: far up there a way down beside it is still refused."""
        head = self.lines[:swapless.body_span(self.lines)[0]]
        pillar = [";LAYER_CHANGE", "G1 X150 Y20 Z20 F18000", ";TYPE:Outer wall", "G1 X160 Y20 E0.4", "G1 Z60",
                  "G1 X220 Y200", "G1 X230 Y200 E0.4", "G1 Z61"]
        for x, y, z, fault in ((150, 45, 1, "travel"), (150, 45, 19, "travel"), (150, 45, 25, None), (150, 120, 1, None)):
            body = [*pillar, "G1 X%d Y%d" % (x, y), "G1 Z%d" % z]
            trace = swapless.Trace(head + body, len(head), len(head) + len(body), 35.0)
            with self.subTest(x=x, y=y, z=z):
                self.assertEqual(trace.fault and trace.fault[0], fault)

    def test_every_extrusion_needs_a_nozzle_that_was_waited_for(self):
        i = next(k for k in range(self.at("T", 2), self.end) if self.new[k].startswith("G1 E10 F"))
        tool = next(int(l[1]) for l in reversed(self.new[:i]) if re.match(r"T\d", l))
        for lines in (["M104 S70 T%d" % tool, self.new[i], "M109 S220 T%d" % tool],                 # cold only while it de-retracts
                      ["M104 S70 T%d" % tool, "M104 S220 T%d" % tool, self.new[i]]):
            self.assertEqual(self.refused(self.edit(i, *lines)), "temperature")

    def test_the_end_state_of_every_heater(self):
        self.assertEqual(self.refused(self.edit(self.end, "M104 S0 T1", self.new[self.end])), "temperature")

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

    def test_blind_travel_cannot_pass_below_the_printed_top(self):
        i = self.at("T", 2)
        z = next(k for k in range(i, self.end) if self.new[k].startswith("G1 X"))
        m = swapless.Machine().start(self.new[:self.first])
        for line in self.new[self.first:z]:
            m.step(line)
        damaged = self.edit(z, "G1 Z0.1 F18000", self.new[z], "G1 Z%s F18000" % m.z)
        self.assertEqual(self.refused(damaged), "travel")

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

    def test_a_missing_height_is_the_u1s_own(self):
        """0 or no printable_height is no licence: 270 mm holds, the lifts of a change and the hops included."""
        low, high = (sliced(layers=5, base=z) for z in (250.0, 268.3))      # the last change lifts to 269.1 + 1.5
        for value in ("0", "", None, "nan", "-1", "9999", "270.05"):
            cfg = gcode.settings(low)
            cfg.pop("printable_height")
            if value is not None:
                cfg["printable_height"] = value
            with self.subTest(value=value):
                self.assertGreater(swapless.rewrite(low, cfg, {})[1]["windows"], 0)
                self.assertEqual(refusal(self, swapless.rewrite, high, cfg, {}).detail, "top")


if __name__ == "__main__":
    unittest.main()
