"""Strip test (experimental): one layer of short strips that shows how much of a line is missing after a tool change
without a prime tower, for each toolhead and rest time.

After u1_prime_experiment.py of otisz22/u1-towerless (https://github.com/otisz22/u1-towerless, MIT, Copyright (c)
2026 otisz22; see NOTICE.md). The start, the end and the tool changes are the slicer's own, copied from a real U1 file of
the user; only the strips are new. build() returns G-code that check() accepted, or raises Refused. Nothing here
starts a print.
"""

import math
import re

import gcode
import swapless
import u1
from towerless import BED, MARK, PRIME_FEED, START, SWAP_S, SWAPLESS_MARK, TOWER_TYPES, WARM, Machine, Refused, _fmt, _per_tool, \
    _start_words, _words, body_span, check_common, command, feature

LENGTH, LINES, PITCH, WIDTH = 50.0, 6, 0.45, 0.5     # one strip, mm
X0, Y0, COLUMN, ROW, COLUMNS, ROWS = 12.0, 22.0, 62.0, 5.2, 4, 44
SAFE = (5.0, 5.0, 265.0, 265.0)                      # where the strips' part of the file may move, on a 270 x 270 bed
FEED, SLOW_FEED = 3000, 1500                         # mm/min
PREHEAT_S = 30.0
HEAD_MM = 25.0                                       # filament one line of the start G-code may feed (its own line: 15 mm)
HEAD_Z = 50.0
END = ("PRINT_END", "TIMELAPSE_STOP", "M73")         # what the U1 profiles write behind the last layer
PHYSICAL = {   # settings a wrong number of which would feed or heat wrongly: (lowest, highest)
    "filament_diameter": (1.65, 1.85), "filament_flow_ratio": (0.7, 1.3), "retraction_length": (0.1, 5.0),
    "retract_length_toolchange": (0.5, 20.0),
}
TREATMENTS = {   # what is different about the tool change before a strip
    "first": {},                          # a tool's first use: not measured
    "none": {},                           # as the slicer does it
    "part2": {"extra": 2.0},              # 2 mm more filament where the strip starts
    "r5": {"retract": 5.0},               # 5 mm retraction in the dock
    "jit": {"lead": 16.0},                # preheated 16 s before instead of 30 s
    "combo": {"retract": 5.0, "lead": 16.0},
    "sb60": {"standby": -60.0},           # parked 60, 30 or 0 degrees below the printing temperature
    "sb30": {"standby": -30.0},
    "sb0": {"standby": 0.0},
}
MODES = {   # mode: (treatments, seconds of rest for the long strips, feed of the strips that pass the time)
    "quick": (("none", "part2"), 120, FEED),
    "round2": (("none", "r5", "jit", "combo"), 150, FEED),
    "ooze": (("none", "sb60", "sb30", "sb0"), 300, SLOW_FEED),
}


def plan(tools, mode):
    """The strips in printing order: [{n, tool, treat, measured, feed, column, row, x, y, start, end, idle}]."""
    treatments, rest, filler = MODES[mode]
    slow = filler != FEED
    uses = []

    def add(tool, treat, measured, feed=FEED):
        uses.append({"tool": tool, "treat": treat, "measured": measured, "feed": feed})

    for t in tools:
        add(t, "first", False)
    for treat in treatments:
        for t in tools:
            add(t, treat, True)
    steps = max(3, math.ceil(rest / (SWAP_S + _seconds(filler))))
    pairs = (tools[:2], tools[2:])
    for treat in treatments:
        for busy, resting in (pairs, pairs[::-1]):
            for s in range(steps):       # two tools take turns while the other two rest
                if slow or s < 2:
                    add(busy[s % 2], "none", False, filler)
                else:
                    add(busy[s % 2], treatments[(s - 2) % len(treatments)], True)
            for t in resting:
                add(t, treat, True)
    if len(uses) > ROWS * COLUMNS:
        raise Refused("structure", "strips")
    now, ended = 0.0, {}
    for i, u in enumerate(uses):
        now += SWAP_S if i else 0.0
        u.update(n=i + 1, column=i // ROWS, row=i % ROWS, x=X0 + i // ROWS * COLUMN, y=round(Y0 + i % ROWS * ROW, 3),
                 start=now, idle=round(now - ended[u["tool"]]) if u["tool"] in ended else None)
        now += _seconds(u["feed"])
        u["end"] = ended[u["tool"]] = now
    return uses


def _seconds(feed):
    return LINES * LENGTH / (feed / 60.0) + 1.5


def physical(cfg, key, tool):
    """A tool's number of PHYSICAL; a missing or impossible one is refused, never guessed."""
    value = _per_tool(cfg, key, tool, None)
    if value is None or not PHYSICAL[key][0] <= value <= PHYSICAL[key][1]:
        raise Refused("structure", key)
    return value


def printing_temperature(cfg, tool):
    """The first layer's temperature of a filament, its general one when the profile leaves that at 0."""
    value = _per_tool(cfg, "nozzle_temperature_initial_layer", tool, None) or _per_tool(cfg, "nozzle_temperature", tool, None)
    if value is None or not 150 <= value <= u1.HOTEND_MAX:
        raise Refused("structure", "temperature")
    return round(value)


def ceilings(lines, cfg):
    """{tool: the highest temperature its own filament's settings name and the file really asks of that tool}: neither
    the start nor a strip goes above its own, whatever another tool prints at."""
    out, tool = {}, 0
    for line in lines:
        text = command(line) if line.lstrip()[:1] in "TMtm" else ""
        if m := gcode.TOOL_RE.match(text):
            tool = int(m.group(1))
        elif text.startswith(("M104 ", "M109 ")):
            w = _words(text)
            t = int(w.get("T", tool))
            out[t] = max(out.get(t, 0.0), w.get("S", 0.0))
    named = {t: max(printing_temperature(cfg, t), _per_tool(cfg, "nozzle_temperature", t, 0.0)) for t in out}
    return {t: min(v, named[t], u1.HOTEND_MAX) for t, v in out.items()}


def boundary(head, tail, highest, temp):
    """The start and end copied from the user's file hold only what the U1 profiles write, inside the bed and below each
    tool's own highest temperature, and feed filament only through a nozzle that was waited for at its printing
    temperature (temp) since the last macro that may have cooled it. The purge macro feeds too: once a tool, where the
    U1 profiles have it, for the tool that is mounted and loaded and before Z is homed on the bed."""
    x = y = z = 0.0
    relative, tool, nozzles = None, 0, Machine()
    picked, homed, loaded, purged = False, False, set(), set()
    for line in head:
        text = command(line)
        name = text.split(" ", 1)[0]
        if not name:
            continue
        if name not in START:
            raise Refused("command", name[:40])
        if name in ("G90", "G91"):
            relative = name == "G91"
        elif gcode.TOOL_RE.match(text):
            tool, picked = int(name[1:]), True
            nozzles.step(text)
        elif name in ("G0", "G1"):
            w = _start_words(line)
            if set(w) - set("XYZEF") or relative is None and set(w) & set("XYZ") or relative and set(w) & set("XYE"):
                raise Refused("command", line.strip()[:40])
            if relative:
                z += w.get("Z", 0.0)
            else:
                x, y, z = w.get("X", x), w.get("Y", y), w.get("Z", z)
            if not (0 <= x <= BED and 0 <= y <= BED and 0 <= z <= HEAD_Z):
                raise Refused("outside", line.strip()[:40])
            if abs(w.get("E", 0.0)) > HEAD_MM:
                raise Refused("command", line.strip()[:40])
            if w.get("E") and nozzles.hot.get(tool, 0.0) < temp[tool] - WARM:
                raise Refused("structure", "temperature")
        elif name in ("M104", "M109", "M140", "M190"):
            w = _start_words(line)
            most = u1.BED_MAX if name in ("M140", "M190") else highest.get(int(w.get("T", tool)), 0.0)
            if not 0 <= w.get("S", 0.0) <= most:
                raise Refused("command", line.strip()[:40])
            if name in ("M104", "M109"):
                nozzles.step(text)
        elif name == "SM_PRINT_PREEXTRUDE_FILAMENT":
            if text != "%s INDEX=%d" % (name, tool) or not picked or homed or tool not in loaded or tool in purged:
                raise Refused("structure", name)
            if nozzles.hot.get(tool, 0.0) < temp[tool] - WARM:
                raise Refused("structure", "temperature")
            purged.add(tool)
        elif name == "G28":
            homed = homed or " " not in text or " Z" in text
        elif "_" in name and not name.startswith(("SET_", "EXCLUDE_", "TIMELAPSE_", "DEFECT_")):
            nozzles.hot.clear()
            homed = homed or name == "BED_MESH_CALIBRATE"
            if m := re.fullmatch(r"SM_PRINT_AUTO_FEED EXTRUDER=(\d)", text):
                loaded.add(int(m[1]))
    for line in tail:
        name = command(line).split(" ", 1)[0]
        if name and name not in END:
            raise Refused("command", name[:40])


def _without_last_pick(head):
    """The slicer repeats T<first tool> behind the start G-code. That tool is mounted, but a T may move the toolhead for
    all a reader knows: left out, so the first travel begins where the start G-code's last move ended."""
    last = max((i for i, l in enumerate(head) if command(l).startswith(("G0 ", "G1 "))), default=0)
    mounted = next((t for l in reversed(head[:last]) if gcode.TOOL_RE.match(t := command(l))), "")
    return [l for i, l in enumerate(head) if i < last or not mounted or command(l) != mounted]


def template(lines, cfg):
    """What a real file gives the test: (start, first layer's opening lines, end, facts); raises Refused."""
    check_common(lines, cfg)
    if any(l.startswith((MARK, SWAPLESS_MARK)) for l in lines if l[:1] == ";"):
        raise Refused("processed")
    if any(l.startswith("; multiACE processed:") for l in lines if l[:1] == ";"):
        raise Refused("multiace")
    if any(feature(l) in TOWER_TYPES for l in lines if l[:1] == ";"):
        raise Refused("tower_on")
    first, end = body_span(lines)
    head = gcode.apply_schedule(lines[:first], 0)
    if not any(l.startswith("PRINT_START") for l in head):
        raise Refused("structure", "PRINT_START")
    fed = {int(n) for l in head for n in re.findall(r"^SM_PRINT_AUTO_FEED EXTRUDER=(\d+)", l)}
    if fed != {0, 1, 2, 3} or set(gcode.used_tools(lines)) != fed:
        raise Refused("tools")
    if gcode.split_list(cfg.get("nozzle_diameter"), numeric=True) != ["0.4"] * u1.TOOLHEADS:     # each one named
        raise Refused("nozzle")
    highest = ceilings(lines, cfg)
    boundary(head, lines[end:], highest, {t: printing_temperature(cfg, t) for t in fed})
    chunks, facts = swapless.read(lines, first, end)
    blocks = {}
    for k, c in enumerate(chunks):
        if k and c.tool not in blocks and (block := swapless.change_block(lines[chunks[k - 1].last + 1:c.first])):
            blocks[c.tool] = block
    if set(blocks) != fed:
        raise Refused("structure", "T")
    opening = swapless.layer_lines(lines[first:chunks[0].first])[0]
    z = chunks[0].z
    if not 0.1 <= z <= 0.4:
        raise Refused("structure", "Z")
    return head, opening, lines[end:], {"tool": facts["first_tool"], "blocks": blocks, "z": z, "highest": highest}


def build(lines, cfg, mode="quick", version="0"):
    """(G-code lines, legend) of the strip test for this template and mode."""
    if mode not in MODES:
        raise Refused("structure", "mode")
    head, opening, tail, facts = template(lines, cfg)
    initial = facts["tool"]
    tools = [initial] + [t for t in range(4) if t != initial]
    uses, z = plan(tools, mode), facts["z"]

    temp = {t: printing_temperature(cfg, t) for t in tools}
    if any(temp[t] > facts["highest"].get(t, 0.0) for t in tools):
        raise Refused("structure", "temperature")
    away = {t: min(physical(cfg, "retract_length_toolchange", t), 12.0) for t in tools}
    normal = {t: physical(cfg, "retraction_length", t) for t in tools}
    cool = _standby_delta(cfg)
    area = (WIDTH - z) * z + math.pi * z * z / 4
    per_mm = {t: area / (math.pi * physical(cfg, "filament_diameter", t) ** 2 / 4) * physical(cfg, "filament_flow_ratio", t)
              for t in tools}
    parked_treatments = _parked_treatments(uses)
    heat = _preheats(uses)
    minutes = math.ceil(uses[-1]["end"] / 60) + 10

    out = [_one_layer(l, minutes) for l in _start_block(head)]
    out.append("%s v%s strip test, mode %s: %d strips; supervise it, on an empty bed" % (MARK, version, mode, len(uses)))
    out += [_one_layer(l, minutes) for l in opening]
    put = out.append
    put("G1 E-%s F1800" % _fmt(normal[initial]))
    put("M106 S0")
    put("M106 P2 S0")
    parked = {}
    for i, u in enumerate(uses):
        t, treat = u["tool"], TREATMENTS[u["treat"]]
        back = parked.get(t)
        if i:
            before = uses[i - 1]
            p = before["tool"]
            pull = parked_treatments[i - 1].get("retract", away[p])
            put(";WIPE_START")
            put("G1 X%s Y%s E-0.3 F%d" % (_fmt(before["x"] + 2), _fmt(before["y"] + (LINES - 1) * PITCH), FEED))
            put(";WIPE_END")
            put("G1 E-%s F1800" % _fmt(pull - 0.3))
            parked[p] = pull
            standby = parked_treatments[i - 1].get("standby", cool)
            if standby:
                put("M104 S%d T%d ; set nozzle temperature ;cooldown" % (max(temp[p] + standby, 0), p))
            put("G1 Z%s F30000" % _fmt(z + 1))
            out.extend(_change_lines(facts["blocks"][t], t, temp[t]))
        if i and not back:
            put("G1 E-%s F1800" % _fmt(normal[t]))
        put("G1 Z%s F30000" % _fmt(z + 1.5))
        put("G1 X%s Y%s F30000" % (_fmt(u["x"]), _fmt(u["y"])))
        put("G1 Z%s F30000" % _fmt(z))
        put("G1 E%s F1800" % _fmt(back or normal[t]))
        if treat.get("extra"):
            put("G1 E%s F%d" % (_fmt(treat["extra"]), PRIME_FEED))
        put("SET_VELOCITY_LIMIT ACCEL=500 ACCEL_TO_DECEL=250")
        put(";TYPE:Outer wall")
        put(";WIDTH:%s" % _fmt(WIDTH))
        put("G1 F%d" % u["feed"])
        for k in range(LINES):
            for h in heat.get((i, k), ()):
                put("M104 S%d T%d ; preheat T%d" % (temp[h], h, h))
            x, y = u["x"] + (LENGTH if k % 2 == 0 else 0), u["y"] + k * PITCH
            put("G1 X%s Y%s E%s" % (_fmt(x), _fmt(y), _fmt(LENGTH * per_mm[t])))
            if k < LINES - 1:
                put("G1 X%s Y%s E%s" % (_fmt(x), _fmt(y + PITCH), _fmt(PITCH * per_mm[t])))
    put("G1 E-%s F1800" % _fmt(normal[uses[-1]["tool"]]))
    put("G1 Z%s F30000" % _fmt(z + 5))
    out += [l for l in tail if not l.startswith(("; filament used", "; total filament", "; filament cost", gcode.MARK))]
    legend = {"mode": mode, "minutes": minutes - 10, "bed": 270, "length": LENGTH, "height": round((LINES - 1) * PITCH + WIDTH, 2),
              "temps": [temp[t] for t in range(4)],
              "strips": [{k: u[k] for k in ("n", "tool", "treat", "measured", "column", "row", "x", "y", "idle")} for u in uses]}
    check(out, lines, cfg, uses, z)
    return out, legend


def _change_lines(block, tool, temp):
    for line in block:
        if line.startswith(("M104", "M109")):
            yield "%s S%d T%d" % (line.split()[0], temp, tool)
        elif not line.startswith("M106"):
            yield line


def _standby_delta(cfg):
    delta = gcode.split_list(cfg.get("standby_temperature_delta"), numeric=True)
    cool = min(float(delta[0]), 0.0) if delta and re.fullmatch(r"-?\d+(\.\d+)?", delta[0]) else -150.0
    if gcode.split_list(cfg.get("ooze_prevention"), numeric=True)[:1] == ["0"]:
        return 0.0
    return cool


def _parked_treatments(uses):
    """A parked tool gets the treatment selected for its next strip."""
    later, treatments = {}, []
    for u in reversed(uses):
        t = u["tool"]
        treatments.append(later.get(t, {}))
        later[t] = TREATMENTS[u["treat"]]
    return treatments[::-1]


def _preheats(uses):
    """{(strip, line): [tools to warm there]}, each its lead before the change, at the earliest right after its parking."""
    out, last = {}, {}
    for i, u in enumerate(uses):
        t = u["tool"]
        if i:
            at = uses[i - 1]["end"] - TREATMENTS[u["treat"]].get("lead", PREHEAT_S)
            j = i - 1
            while j > last.get(t, -1) + 1 and uses[j]["start"] > at:
                j -= 1
            line = int(max(at - uses[j]["start"], 0) / (LENGTH / (uses[j]["feed"] / 60.0) + 0.1))
            out.setdefault((j, min(line, LINES - 1)), []).append(t)
        last[t] = i
    return out


def _start_block(head):
    skip = ("EXCLUDE_OBJECT_DEFINE", MARK, SWAPLESS_MARK)
    return [l for l in _without_thumbnails(gcode.whole_bed_mesh(_without_last_pick(head))) if not l.startswith(skip)]


def _start_commands(head):
    """Ignore comments and values the strip test recalculates for its single layer."""
    return [_one_layer(text, 0) for line in head if (text := command(line))]


def _one_layer(line, minutes):
    line = re.sub(r"\bTOTAL_LAYER=\d+", "TOTAL_LAYER=1", line)
    line = re.sub(r"^; total layer number: \d+", "; total layer number: 1", line)
    return re.sub(r"^M73 P0 R\d+", "M73 P0 R%d" % minutes, line)


def _without_thumbnails(lines):
    """The template's picture would show another model in the printer's file list."""
    out, inside = [], False
    for line in lines:
        if re.match(r"^;\s*thumbnail\S* begin", line):
            inside = True
        if not inside:
            out.append(line)
        if re.match(r"^;\s*thumbnail\S* end", line):
            inside = False
    return out


def check(new, source, cfg, uses, z):
    """Read the test back from its text and refuse it when anything is out of place. Temperatures and amounts are worked
    out again from the settings and from the moves themselves, not taken from build()."""
    first, end = body_span(new)
    if any(l.startswith(("M140", "M190", "SDCARD", "M24")) for l in new[first:end]):
        raise Refused("verify", "command")
    if [l for l in new[end:] if l.strip() and l[:1] != ";"] != \
            [l for l in source[body_span(source)[1]:] if l.strip() and l[:1] != ";"]:
        raise Refused("verify", "start_end")
    highest = ceilings(source, cfg)
    tools = range(u1.TOOLHEADS)
    temp = {t: printing_temperature(cfg, t) for t in tools}
    boundary(new[:first], new[end:], highest, temp)
    # mm of filament for 1 mm of a line that fills its whole width and height; a real one, rounded, needs 80 to 100 % of it
    full = {t: WIDTH * z * physical(cfg, "filament_flow_ratio", t) / (math.pi * physical(cfg, "filament_diameter", t) ** 2 / 4)
            for t in tools}
    m, fresh = Machine().start(new[:first]), True
    top, strips, there = z + 8, 0, False
    drawn, fed = [0.0] * len(uses), [0.0] * len(uses)
    extra = dict.fromkeys(tools, 0.0)
    segments = [[] for _ in uses]
    changes = []
    heaters = {}
    in_change = False
    for line in new[first:end]:
        text = command(line)
        if text == "G91":
            changes.append([])
            in_change = True
        elif in_change and changes[-1][-1] != "G91" and text.startswith("G1 ") and _words(text).keys() & set("XYZE"):
            # The first moving G1 is the factory lift. The next starts strip preparation.
            in_change = False
        tool = m.tool
        kind = m.step(line)       # an unknown command, or a move off the bed, raises here
        if in_change and text:
            changes[-1].append(text)
        elif text.startswith("M104 "):
            words = _words(text)
            heaters.setdefault((strips, len(segments[strips])), []).append((words.get("T", tool), words["S"]))
        if kind in "XEG":
            box = m.box()
            if {"X", "Y"} & set(m.word) and (m.blind or not there):
                # The way in begins at the start G-code's own line, which is outside SAFE: a straight travel from a known
                # to a stated place, all of it over the bed, and its end is held to SAFE like every move after it. Behind
                # a tool change the way begins at the dock, not where the last strip ended: only its end can be held.
                if kind != "G" or m.lost or m.curve or not there and (m.blind or min(box) < 0 or max(box) > BED):
                    raise Refused("verify", "outside")
                there, box = True, (m.x, m.y, m.x, m.y)
            if there and not (SAFE[0] <= box[0] and SAFE[1] <= box[1] and box[2] <= SAFE[2] and box[3] <= SAFE[3]):
                raise Refused("verify", "outside")
            if not 0 < m.z <= top or kind == "X" and abs(m.z - z) > 1e-6:
                raise Refused("verify", "height")
            if not -12.5 <= m.fed.get(m.tool, 0.0) - extra[m.tool] <= 2.05:
                raise Refused("verify", "retraction")
            if m.word.get("E", 0.0) > 0 and (not m.warm(m.tool) or abs(m.temp.get(m.tool, 0.0) - temp[m.tool]) > 0.5):
                raise Refused("verify", "temperature")
        if kind == "X":
            if not there or m.lost:
                raise Refused("verify", "outside")
            if fresh:                 # every strip starts with the filament just where its treatment says
                extra[m.tool] += TREATMENTS[uses[strips]["treat"]].get("extra", 0.0)
                fresh = False
            if m.tool != uses[strips]["tool"] or abs(m.fed.get(m.tool, 0.0) - extra[m.tool]) > 0.01:
                raise Refused("verify", "retraction")
            long, e = m.length(), m.word["E"]
            if m.curve or long > LENGTH + 0.01 or not 0.8 * full[m.tool] * long - 1e-4 <= e <= full[m.tool] * long + 1e-4:
                raise Refused("verify", "E")
            if m.feed != uses[strips]["feed"]:
                raise Refused("verify", "strips")
            drawn[strips] += long
            fed[strips] += e
            segments[strips].append((m.old[:2], (m.x, m.y)))
        elif kind == "T" and m.tool != tool:
            strips, fresh = strips + 1, True
            if strips >= len(uses):
                raise Refused("verify", "strips")
        elif kind == "C" and any(v > highest.get(t, 0.0) for t, v in m.temp.items()):      # each tool against its own
            raise Refused("verify", "temperature")
    if strips != len(uses) - 1:
        raise Refused("verify", "strips")
    if any(abs(v - LINES * LENGTH - (LINES - 1) * PITCH) > 0.1 for v in drawn):
        raise Refused("verify", "strips")
    if any(max(mine) - min(mine) > 0.05 for t in tools if (mine := [e for e, u in zip(fed, uses, strict=True) if u["tool"] == t])):
        raise Refused("verify", "E")
    for strip, actual in zip(uses, segments, strict=True):
        x, y = strip["x"], strip["y"]
        points = [(x + side * LENGTH, y + row * PITCH) for row in range(LINES)
                  for side in (row % 2, 1 - row % 2)]
        expected = list(zip(points, points[1:]))
        if len(actual) != len(expected) or any(math.dist(a, c) > 1e-4 or math.dist(b, d) > 1e-4
                                               for (a, b), (c, d) in zip(actual, expected)):
            raise Refused("verify", "strips")
    original_head, _, _, facts = template(source, cfg)
    expected_changes = [[command(line) for line in _change_lines(facts["blocks"][u["tool"]], u["tool"], temp[u["tool"]])]
                        for u in uses[1:]]
    if changes != expected_changes:
        raise Refused("verify", "command")
    expected_heat = {(i, 2 * row): [(t, temp[t]) for t in warm] for (i, row), warm in _preheats(uses).items()}
    cool = _standby_delta(cfg)
    for i, treatment in enumerate(_parked_treatments(uses)[:-1]):
        standby = treatment.get("standby", cool)
        if standby:
            t = uses[i]["tool"]
            expected_heat[i, 2 * LINES - 1] = [(t, max(int(temp[t] + standby), 0))]
    if heaters != expected_heat:
        raise Refused("verify", "temperature")
    if _start_commands(new[:first]) != _start_commands(_start_block(original_head)):
        raise Refused("verify", "start_end")
