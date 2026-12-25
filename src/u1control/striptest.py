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
from towerless import MARK, PRIME_FEED, SWAP_S, SWAPLESS_MARK, TOWER_TYPES, Refused, _fmt, _per_tool, check_common

LENGTH, LINES, PITCH, WIDTH = 50.0, 6, 0.45, 0.5     # one strip, mm
X0, Y0, COLUMN, ROW, COLUMNS, ROWS = 12.0, 22.0, 62.0, 5.2, 4, 44
SAFE = (5.0, 5.0, 265.0, 265.0)                      # where the strips' part of the file may move, on a 270 x 270 bed
FEED, SLOW_FEED = 3000, 1500                         # mm/min
PREHEAT_S = 30.0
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


def template(lines, cfg):
    """What a real file gives the test: (start, first layer's opening lines, end, facts); raises Refused."""
    check_common(lines, cfg)
    if any(l.startswith("; multiACE processed:") for l in lines if l[:1] == ";"):
        raise Refused("multiace")
    if any((m := re.match(r";\s*TYPE:\s*(.+?)\s*$", l)) and m.group(1) in TOWER_TYPES for l in lines if l[:1] == ";"):
        raise Refused("tower_on")
    first, end = swapless.body_span(lines)
    head = gcode.apply_schedule(lines[:first], 0)
    if not any(l.startswith("PRINT_START") for l in head):
        raise Refused("structure", "PRINT_START")
    fed = {int(n) for l in head for n in re.findall(r"^SM_PRINT_AUTO_FEED EXTRUDER=(\d+)", l)}
    if fed != {0, 1, 2, 3} or set(gcode.used_tools(lines)) != fed:
        raise Refused("tools")
    if set(gcode.split_list(cfg.get("nozzle_diameter"), numeric=True)) != {"0.4"}:
        raise Refused("nozzle")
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
    return head, opening, lines[end:], {"tool": facts["first_tool"], "blocks": blocks, "z": z}


def build(lines, cfg, mode="quick", version="0"):
    """(G-code lines, legend) of the strip test for this template and mode."""
    if mode not in MODES:
        raise Refused("structure", "mode")
    head, opening, tail, facts = template(lines, cfg)
    initial = facts["tool"]
    tools = [initial] + [t for t in range(4) if t != initial]
    uses, z = plan(tools, mode), facts["z"]

    def number(key, tool, default):
        return _per_tool(cfg, key, tool, default)

    temp = {t: round(number("nozzle_temperature_initial_layer", t, None) or number("nozzle_temperature", t, None) or 0)
            for t in tools}
    if any(not 150 <= v <= 320 for v in temp.values()):
        raise Refused("structure", "temperature")
    away = {t: min(number("retract_length_toolchange", t, 10.0), 12.0) for t in tools}
    normal = {t: min(number("retraction_length", t, 1.5), 5.0) for t in tools}
    delta = gcode.split_list(cfg.get("standby_temperature_delta"), numeric=True)
    cool = float(delta[0]) if delta and re.fullmatch(r"-?\d+(\.\d+)?", delta[0]) else -150.0
    if gcode.split_list(cfg.get("ooze_prevention"), numeric=True)[:1] == ["0"]:
        cool = 0.0
    area = (WIDTH - z) * z + math.pi * z * z / 4
    per_mm = {t: area / (math.pi * number("filament_diameter", t, 1.75) ** 2 / 4) * number("filament_flow_ratio", t, 0.98)
              for t in tools}
    later = {}
    for u in reversed(uses):       # how a tool is parked depends on its next strip
        u["parked"] = TREATMENTS[later[u["tool"]]["treat"]] if u["tool"] in later else {}
        later[u["tool"]] = u
    heat = _preheats(uses)
    minutes = math.ceil(uses[-1]["end"] / 60) + 10

    skip = ("EXCLUDE_OBJECT_DEFINE", MARK, SWAPLESS_MARK)
    out = [_one_layer(l, minutes) for l in _without_thumbnails(gcode.whole_bed_mesh(head)) if not l.startswith(skip)]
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
            pull = before["parked"].get("retract", away[p])
            put(";WIPE_START")
            put("G1 X%s Y%s E-0.3 F%d" % (_fmt(before["x"] + 2), _fmt(before["y"] + (LINES - 1) * PITCH), FEED))
            put(";WIPE_END")
            put("G1 E-%s F1800" % _fmt(pull - 0.3))
            parked[p] = pull
            standby = before["parked"].get("standby", cool)
            if standby:
                put("M104 S%d T%d ; set nozzle temperature ;cooldown" % (max(temp[p] + standby, 0), p))
            put("G1 Z%s F30000" % _fmt(z + 1))
            for line in facts["blocks"][t]:
                if line.startswith(("M104", "M109")):
                    line = "%s S%d T%d" % (line.split()[0], temp[t], t)
                if not line.startswith("M106"):
                    put(line)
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
    check(out, lines, cfg, uses, facts, temp, per_mm)
    return out, legend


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


def check(new, source, cfg, uses, facts, temp, per_mm):
    """Read the test back from its text and refuse it when anything is out of place."""
    first, end = swapless.body_span(new)
    if any(l.startswith(("M140", "M190", "SDCARD", "M24")) for l in new[first:end]):
        raise Refused("verify", "command")
    if [l for l in new[end:] if l.strip() and l[:1] != ";"] != \
            [l for l in source[swapless.body_span(source)[1]:] if l.strip() and l[:1] != ";"]:
        raise Refused("verify", "start_end")
    limit = max(swapless._words(l).get("S", 0.0) for l in source if l.startswith(("M104", "M109")))
    m, fresh = swapless.Machine().start(new[:first]), True
    top, plastic, strips = facts["z"] + 8, {}, 0
    extra = dict.fromkeys(temp, 0.0)
    for line in new[first:end]:
        tool = m.tool
        kind = m.step(line)       # an unknown command raises here
        if kind in "XEG":
            if {"X", "Y"} & set(m.word) and not (SAFE[0] <= m.x <= SAFE[2] and SAFE[1] <= m.y <= SAFE[3]):
                raise Refused("verify", "outside")
            if not 0 < m.z <= top or kind == "X" and abs(m.z - facts["z"]) > 1e-6:
                raise Refused("verify", "height")
            if not -12.5 <= m.fed.get(m.tool, 0.0) - extra[m.tool] <= 2.05:
                raise Refused("verify", "retraction")
        if kind == "X":
            if m.lost or not m.ready.get(m.tool, True) or abs(m.temp.get(m.tool, 0.0) - temp[m.tool]) > 0.5:
                raise Refused("verify", "temperature")
            if fresh:                 # every strip starts with the filament just where its treatment says
                extra[m.tool] += TREATMENTS[uses[strips]["treat"]].get("extra", 0.0)
                fresh = False
            if m.tool != uses[strips]["tool"] or abs(m.fed.get(m.tool, 0.0) - extra[m.tool]) > 0.01:
                raise Refused("verify", "retraction")
            plastic[m.tool] = plastic.get(m.tool, 0.0) + m.word["E"]
        elif kind == "T" and m.tool != tool:
            strips, fresh = strips + 1, True
            if strips >= len(uses):
                raise Refused("verify", "strips")
        elif kind == "C" and any(v > limit for v in m.temp.values()):
            raise Refused("verify", "temperature")
    if strips != len(uses) - 1 or set(plastic) != set(temp):
        raise Refused("verify", "strips")
    for t in plastic:
        mine = sum(u["tool"] == t for u in uses)
        if abs(plastic[t] - mine * (LINES * LENGTH + (LINES - 1) * PITCH) * per_mm[t]) > 0.05 * mine:
            raise Refused("verify", "E")
