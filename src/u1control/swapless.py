"""SwapLess (experimental, off by default): prints two to four layers of one colour before the next tool change, where
the parts stand far enough apart for the toolhead to pass beside the taller one.

The idea comes from otisz22/u1-towerless (https://github.com/otisz22/u1-towerless, MIT, Copyright (c) 2026 otisz22)
and from Petsiuk et al., Rapid Prototyping Journal (2024), on interlayer tool clustering; see NOTICE.md.

rewrite() either returns G-code that verify() read back from its text and accepted, or raises Refused and leaves the
file as sliced. verify() is not optional and has no switch: it compares the two files line of plastic by line of
plastic and follows the nozzle through the new one. Any command this module does not know is a refusal too, never a
guess.
"""

import hashlib
import math
import re
from array import array
from bisect import insort

import gcode
import u1
from towerless import BED, SWAP_S, SWAPLESS_MARK, TOWER_TYPES, Machine, Refused, _fmt, _per_tool, _words, body_span, check_common, command
from towerless import MARK as TOWERLESS_MARK

LIMITS = {   # setting: (lowest, highest, default); the settings store clamps with these too
    "swapless_batch": (2, 4, 2),
    "swapless_clear_radius_mm": (25.0, 120.0, 35.0),
    "swapless_max_dz_mm": (0.1, 2.0, 1.2),
    "swapless_z_hop_mm": (0.5, 3.0, 1.0),
}
EPS = 1e-4
CELL, WIDE, SHIFT = 2.5, 256, 60       # the bed as a grid of bits: cells of 2.5 mm, 256 to a row, 150 mm of margin
SLACK = 1.0                            # mm added to the radius for what sampling a line can miss
CHANGE_LIFT = 1.0                      # mm a tool change must be above everything printed
LAYER_TIME = 5.0                       # seconds: OrcaSlicer's own slow_down_layer_time, for a file that names none
LAYER_KEEP = ("SET_PRINT_STATS_INFO", "TIMELAPSE_TAKE_FRAME", "DEFECT_DETECTION_DETECT", "M140", "G92")
LAYER_TAG_RE = re.compile(r"^;\s*(?:Z:|Z_HEIGHT:|BEFORE_LAYER|AFTER_LAYER)")
WIPE_RE = re.compile(r"^;\s*WIPE_(?:START|END)\b")
NUM = r"-?\d*\.?\d+"
CHANGE_RE = re.compile(   # a tool change as the U1 profiles of Snapmaker Orca and OrcaSlicer write it, its comments left out
    rf"G91\nG1 Z({NUM}) F\d+\nG90\n(?:G1 F\d+\n)?(?:M10[49] (?:S{NUM} T\d|T\d S{NUM})\n)*M400\nT(\d)\n"
    rf"(?:SET_VELOCITY_LIMIT ACCEL=\d+\n)?(?:SM_PRINT_PREEXTRUDE_FILAMENT INDEX=\d\n)?(?:G90\n|M106 (?:P\d )?S{NUM}\n"
    rf"|M10[49] S{NUM} T\d\n|SET_PRESSURE_ADVANCE ADVANCE={NUM}(?:e-?\d+)?\n)*")


def options(settings):
    """The four numbers of the settings, each inside its limits."""
    out = {}
    for key, (low, high, default) in LIMITS.items():
        value = settings.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            value = default
        out[key] = type(default)(min(max(value, low), high))
    return out


# ------------------------------------------------------------------------------------------------- the bed as bits

class Mask:
    """The cells some lines cross."""

    def __init__(self):
        self.bits = bytearray(WIDE * WIDE // 8)
        self._int = None

    def line(self, x0, y0, x1, y1):
        self._int = None
        for n in cells(x0, y0, x1, y1):
            self.bits[n >> 3] |= 1 << (n & 7)

    def value(self):
        if self._int is None:
            self._int = int.from_bytes(self.bits, "little")
        return self._int


def cell(x, y):
    i, j = int(x / CELL + SHIFT), int(y / CELL + SHIFT)
    if not (SHIFT <= i < WIDE - SHIFT and SHIFT <= j < WIDE - SHIFT):
        raise Refused("outside", "X%s Y%s" % (_fmt(x, 1), _fmt(y, 1)))
    return j * WIDE + i


def cells(x0, y0, x1, y1):
    a, b = cell(x0, y0), cell(x1, y1)
    if a == b:
        return (a,)
    n = int(math.hypot(x1 - x0, y1 - y0) / (CELL / 2)) + 1
    return {a, b, *(cell(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n))}


def grow(value, radius):
    """Every cell that can hold a point within radius of a point in the given cells (never fewer)."""
    if not value:
        return 0
    reach = (radius + SLACK) / CELL
    n = int(reach) + 1
    out, wide, spread = 0, 0, value
    for dy in range(n, -1, -1):
        up = max(dy - 1, 0)
        want = int(math.sqrt(max(reach * reach - up * up, 0.0))) + 1
        while wide < want:
            spread |= spread << 1 | spread >> 1
            wide += 1
        out |= spread << dy * WIDE | spread >> dy * WIDE
    return out


# ------------------------------------------------------------------------------------------------ reading the file

class Chunk:
    """What one tool prints without a break on one layer: the lines from its first to its last line of plastic."""

    __slots__ = ("layer", "tool", "z", "first", "last", "at", "want", "fed", "mask", "wide", "time", "own", "accel", "fans",
                 "tags")

    def __init__(self, m, first):
        self.layer, self.tool, self.z, self.first, self.last = m.layer, m.tool, m.z, first, first
        self.at, self.mask, self.wide = m.old[:2], Mask(), 0
        self.time = self.own = 0.0    # seconds until the next chunk, and only from the first to the last line of plastic
        self.accel, self.fans, self.tags = dict(m.accel), dict(m.fans), dict(m.tags)
        self.want, self.fed = m.state(), m.fed.get(m.tool, 0.0)


def read(lines, first, end):
    """(chunks in printing order, what else the new order needs to know)."""
    m = Machine().start(lines[:first])
    chunks, chunk, swapped = [], None, False
    facts = {"away": {}, "normal": {}, "back": {}, "pull": {}, "travel": 0.0, "standby": {}, "m73": [], "first_tool": m.tool}
    parked = {}                       # tool -> what it was cooled to since it last printed
    for i in range(first, end):
        line = lines[i]
        tool, fed, hot = m.tool, m.fed.get(m.tool, 0.0), dict(m.temp) if line.startswith("M104") else {}
        kind = m.step(line)
        if kind == "X":
            if m.kind in TOWER_TYPES:
                raise Refused("tower_on")
            if chunk is None or (chunk.layer, chunk.tool) != (m.layer, m.tool):
                chunk = Chunk(m, i)
                chunks.append(chunk)
            elif chunk.z != m.z:
                raise Refused("z_move")
            if m.tool in parked:          # it was needed again, so this is a standby and not the end of its work
                facts["standby"].setdefault(m.tool, set()).add(parked.pop(m.tool))
            chunk.last, swapped = i, False
            for piece in m.path():
                chunk.mask.line(*piece)
            chunk.time += m.dt
            chunk.own = chunk.time
        elif kind == "E":
            if m.word["E"] < 0:
                if not {"X", "Y"} & set(m.word):      # a wipe has its own speed
                    facts["pull"][tool] = m.feed
            else:
                facts["back"][tool] = m.feed
                if fed < 0 and not swapped:
                    facts["normal"][tool] = -fed      # the last one seen: they are all alike
            if chunk:
                chunk.time += m.dt
        elif kind == "G":
            facts["travel"] = max(facts["travel"], m.feed)
            if chunk:
                chunk.time += m.dt
        elif kind == "T" and m.tool != tool:
            swapped = True
            if fed < 0:
                facts["away"][tool] = -fed
        if line.startswith("M73"):
            facts["m73"].append(line)
        elif line.startswith("M104"):
            t = int(_words(line).get("T", m.tool))
            if m.temp[t] < hot.get(t, 0.0) - (20 if m.temp[t] else 0):      # switched off is always meant
                parked[t] = m.temp[t]
    if m.relative:
        raise Refused("structure", "G91")
    facts["final"], facts["end"] = dict(m.temp), dict(m.fed)
    return chunks, facts


def layer_lines(gap):
    """{layers further on: its lines} of the layer changes in the lines between two chunks: what the printer and a
    viewer need once per layer, without the moves, fans and temperatures around them."""
    out, now = [], None
    for line in gap:
        if line[:1] == ";" and gcode.LAYER_RE.match(line):
            now = [line]
            out.append(now)
        elif now is not None and (line.startswith(LAYER_KEEP) or line[:1] == ";" and LAYER_TAG_RE.match(line)):
            now.append(line)
    return out


def change_block(gap):
    """The slicer's own tool change of a gap: from its G91 lift to the last command that belongs to the new tool; None
    without one. Comments go, they name tools and layers that no longer hold. Anything but the commands of the U1
    profiles, for one and the same tool, is refused: this block is written again in other places."""
    new = next((l.strip()[1:2] for l in gap if l[:1] == "T" and l[1:2].isdigit()), "")
    # progress and another tool's preheat land anywhere, even inside a lift
    gap = [l for l in gap if l.strip() and not l.startswith("M73")
           and not (l.startswith("M104") and " T" in l and " T" + new not in l.split(";")[0])]
    at = [i for i, l in enumerate(gap) if l[:1] == "T" and l[1:2].isdigit()]
    if not at:
        return None
    lift = next((i for i in range(at[0] - 1, -1, -1) if gap[i].strip() == "G91"), None)
    if len(at) != 1 or lift is None:
        raise Refused("structure", "T")
    out = [l for l in gap[lift:at[0] + 1] if l[:1] != ";"]
    if not any(l.startswith("M109") for l in out):
        raise Refused("structure", "M109")
    for line in gap[at[0] + 1:]:
        if line.startswith(("M106", "M104", "M109", "SM_PRINT_PREEXTRUDE_FILAMENT", "SET_PRESSURE_ADVANCE", "G90")) \
                or line.startswith("SET_VELOCITY_LIMIT") and out[-1][:1] == "T":
            out.append(line)
        elif line[:1] != ";" or line.startswith("; printing object"):
            break
    plain = [command(l) for l in out]
    m = CHANGE_RE.fullmatch("".join(l + "\n" for l in plain))
    tools = {t for l in plain for t in re.findall(r"(?:^T|^M10[49].* T|INDEX=)(\d)", l)}
    purges = [sum(l.startswith("SM_PRINT_PREEXTRUDE_FILAMENT") for l in some) for some in (gap, out)]
    if not m or not 0 < float(m.group(1)) <= 5 or tools != {new} or purges[0] != purges[1]:      # none left out of the block
        raise Refused("structure", "T")
    return out


def pulled(gap):
    """The retraction and wipe a chunk ends with: the leading lines of the gap behind it."""
    out = []
    for line in gap:
        if line[:3] in ("G0 ", "G1 "):
            w = _words(line)
            if w.get("E", 0.0) >= 0 and set(w) != {"F"}:
                break
            out.append(line)
        elif line[:1] == ";" and WIPE_RE.match(line):
            out.append(line)
        elif line.strip() and line[:1] != ";" and not line.startswith("M73"):
            break
    return out


# ------------------------------------------------------------------------------------------------ the new order

def count_changes(tools, start):
    n = 0
    for t in tools:
        n += t != start
        start = t
    return n


class Plan:
    """The order with the fewest tool changes: every layer is printed as sliced or, together with one to three
    neighbours, colour by colour. The first layer always keeps its order: it is what holds the print down.

    Printed colour by colour, a part's next layer starts as soon as its own tool is done with this one. The slicer gave
    each layer at least slow_down_layer_time to cool, so layers where a tool takes less than that on its own (from its
    first to its last line, tool changes left out) are never put together. That holds with the slicer's own slowing down
    switched off too."""

    def __init__(self, chunks, facts, opts, cfg):
        self.opts = opts
        least = {t: _per_tool(cfg, "slow_down_layer_time", t, LAYER_TIME) for t in {c.tool for c in chunks}}
        self.layers = {}
        for c in chunks:
            self.layers.setdefault(c.layer, []).append(c)
        names, start = sorted(self.layers), facts["first_tool"]
        quick = {c.layer for c in chunks if c.own < least[c.tool]}
        free, close, short = set(), set(), set()   # layers some neighbour can join; whose parts stand too close; too quick
        best = {(0, start): (0, 0, None)}   # (layers printed, tool) -> (changes, windows, how: from, size, tool order)
        for i in range(len(names)):
            here = [(t, best[i, t]) for t in range(u1.TOOLHEADS) if (i, t) in best]
            for size in range(1, (opts["swapless_batch"] if i else 1) + 1):
                if i + size > len(names):
                    break
                part = [c for n in names[i:i + size] for c in self.layers[n]]
                tools = list(dict.fromkeys(c.tool for c in part))
                if size > 1:
                    if max(c.z for c in part) - min(c.z for c in part) > opts["swapless_max_dz_mm"] + EPS:
                        break
                    if len(tools) > 1 and quick & set(names[i:i + size]):
                        short.update(range(i, i + size))
                        break
                    if not self.apart(part, tools):
                        close.update(range(i, i + size))
                        break
                    free.update(range(i, i + size))
                for t, (changes, windows, _) in here:
                    if size == 1:
                        ways = [None]
                    elif len(tools) == 1:
                        ways = [tools]
                    else:
                        ways = [self.tools_from(t, tools, last) for last in tools]
                    for way in ways:
                        order = [c.tool for c in part] if way is None else way
                        cost = (changes + count_changes(order, t), windows + (size > 1))
                        key = (i + size, order[-1])
                        if key not in best or cost < best[key][:2]:
                            best[key] = (*cost, ((i, t), size, way))
        key = min((k for k in best if k[0] == len(names)), key=lambda k: best[k][:2])
        steps = []
        while best[key][2]:
            steps.append((key[0], *best[key][2]))
            key = best[key][2][0]
        self.order, self.windows = [], []
        for _, (i, _t), size, way in reversed(steps):
            part = [c for n in names[i:i + size] for c in self.layers[n]]
            if way is None:
                self.order += part
            else:
                self.windows.append((names[i], names[i + size - 1]))
                self.order += [c for t in way for c in part if c.tool == t]
        self.blocked, self.short = close - free, short - free - close

    @staticmethod
    def tools_from(tool, tools, last):
        """The tools with `last` at the end, and the one already picked first when it can be."""
        rest = [t for t in tools if t != last]
        return sorted(rest, key=lambda t: t != tool) + [last]

    def apart(self, part, tools):
        """No colour's lines come within the clear radius of another's, whatever the layer."""
        radius = self.opts["swapless_clear_radius_mm"]
        near, on = dict.fromkeys(tools, 0), dict.fromkeys(tools, 0)
        for c in part:
            c.wide = c.wide or grow(c.mask.value(), radius)
            near[c.tool] |= c.wide
            on[c.tool] |= c.mask.value()
        return not any(near[a] & on[b] for a in tools for b in tools if a != b)


# ------------------------------------------------------------------------------------------- writing the new order

class Writer:
    """Writes chunks in a new order. The plastic lines are copied as they are; what is between them is written from
    the state the printer really is in (self.m follows every line written)."""

    def __init__(self, lines, first, end, chunks, facts, plan, cfg):
        self.lines, self.end, self.chunks, self.facts, self.cfg = lines, end, chunks, facts, cfg
        self.hop, self.radius = plan.opts["swapless_z_hop_mm"], plan.opts["swapless_clear_radius_mm"]
        self.order = plan.order
        self.last = {c.tool: c for c in self.order}      # each tool's last chunk: it ends as the slicer left that tool
        self.m = Machine().start(lines[:first])
        self.out = []
        self.clock, self.top = 0.0, 0.0
        self.m73 = iter(facts["m73"])
        self.gaps = {id(c): lines[(chunks[k - 1].last + 1 if k else first):c.first] for k, c in enumerate(chunks)}
        self.behind = {id(c): lines[c.last + 1:(chunks[k + 1].first if k + 1 < len(chunks) else end)]
                       for k, c in enumerate(chunks)}
        self.new_layers, layer = {}, -1
        for c in chunks:
            for block in layer_lines(self.gaps[id(c)]):
                layer += 1
                self.new_layers[layer] = block
        self.changes = {id(c): change_block(self.gaps[id(c)]) for c in chunks}
        self.reached = -1
        self.next_use, self.starts = [], []
        self.lead = (gcode._num(cfg.get("preheat_time")) or 30.0) + 5.0
        now, tool = 0.0, None
        for c in self.order:
            now += SWAP_S if c.tool != tool else 1.0
            tool = c.tool
            self.starts.append(now)
            now += c.time
        self.printed = []             # (z, tool, grown cells) of the window being printed, for the lower chunks

    def write(self, first):
        same = 0
        while same < len(self.order) and self.order[same] is self.chunks[same]:
            same += 1
        for line in self.lines[first:self.chunks[same - 1].last + 1] if same else ():
            self.put(line)
        for c in self.chunks[:same]:
            self.note(c)
        self.reached = self.order[same - 1].layer if same else -1
        for k in range(same, len(self.order)):
            self.gap(k)
            self.body(self.order[k])
        self.finish()
        return self.out

    def put(self, line):
        if line.startswith("M73"):    # progress only goes up: the n-th line written is the n-th of the file
            line = next(self.m73, line)
        self.m.step(line)
        self.out.append(line)

    def note(self, c):
        self.top = max(self.top, c.z)
        self.printed = [p for p in self.printed if p[0] > self.top - 2.1] + [(c.z, c.tool, c)]

    def move(self, **to):
        """A travel, only of the axes that change; all of them after a tool change, whose macro moved the toolhead."""
        now = {"X": self.m.x, "Y": self.m.y, "Z": self.m.z}
        parts = ["%s%s" % (k, _fmt(v)) for k, v in to.items() if k in self.m.lost or abs(now[k] - v) > 1e-6]
        if parts:
            self.put("G1 %s F%s" % (" ".join(parts), _fmt(self.facts["travel"] or 18000.0)))

    def amount(self, tool, change):
        seen = self.facts["away" if change else "normal"].get(tool)
        if seen is None:
            seen = _per_tool(self.cfg, "retract_length_toolchange" if change else "retraction_length", tool, None)
        if not seen or seen > 25:
            raise Refused("structure", "retraction")
        return seen

    def pull(self, c, change):
        """End a chunk: its own wipe, with the retraction brought to what comes next, or for good to the slicer's own."""
        goal = -self.facts["end"].get(c.tool, 0.0) if self.last[c.tool] is c else self.amount(c.tool, change)
        need = goal + self.m.fed.get(c.tool, 0.0)
        own = pulled(self.behind[id(c)])
        wipe = -sum(_words(l).get("E", 0.0) for l in own if set(_words(l)) & {"X", "Y"})
        plain = [l for l in own if "E" in _words(l) and not set(_words(l)) & {"X", "Y"}]
        speed = _fmt(self.facts["pull"].get(c.tool, 1800.0))
        single = "G1 E-%s F%s" % (_fmt(max(need - wipe, 0.0)), speed)
        if wipe > need:
            own, single = [], "G1 E-%s F%s" % (_fmt(need), speed)
        done = need - (wipe if own else 0.0) < 1e-5
        for line in own:
            if line in plain:
                if not done:
                    self.put(single)
                    done = True
                continue
            self.put(line)
        if not done:
            self.put(single)

    def heat(self, k):
        """Standby and preheat for the new order, only in a file whose slicer did the same."""
        now = self.order[k - 1].tool if k else None
        c = self.order[k]
        if now is None or now == c.tool:
            return
        later = next((j for j in range(k, len(self.order)) if self.order[j].tool == now), None)
        hot = self.m.temp.get(now, 0.0)
        if later is None:
            final = self.facts["final"].get(now, hot)
            if final < hot:
                self.put("M104 S%s T%d ; set nozzle temperature ;cooldown" % (_fmt(final), now))
            return
        low = [t for t in self.facts["standby"].get(now, ()) if t < hot - 20]
        off = 0 in low                # off stays off, however short the rest; a standby is only worth it in a long one
        if off or low and self.starts[later] - self.starts[k] > 2 * self.lead:
            self.put("M104 S%s T%d ; set nozzle temperature ;cooldown" % (_fmt(0 if off else max(low)), now))

    def preheat(self, k, clock):
        """Warm the tools whose next chunk is less than the lead away."""
        seen = {self.order[k].tool}
        for j in range(k + 1, len(self.order)):
            if self.starts[j] - clock > self.lead:
                break
            c = self.order[j]
            if c.tool not in seen:
                seen.add(c.tool)
                want = c.want[3]
                if want is not None and self.m.temp.get(c.tool, 0.0) < want:
                    self.put("M104 S%s T%d ; preheat T%d" % (_fmt(want), c.tool, c.tool))

    def gap(self, k):
        c, before = self.order[k], self.order[k - 1] if k else None
        m = self.m
        change = c.tool != m.tool
        if before:
            self.pull(before, change)
        if m.obj:
            self.put("EXCLUDE_OBJECT_END NAME=%s" % m.obj)
        safe = max(self.top, c.z) + self.hop
        self.move(Z=safe)
        while self.reached < c.layer:
            self.reached += 1
            for line in self.new_layers.get(self.reached, ()):
                self.put(line)
        if change:
            self.heat(k)
            self.change(c)
        obj = c.want[6]
        if obj:
            self.put("EXCLUDE_OBJECT_START NAME=%s" % obj)
        for fan, speed in c.fans.items():
            if m.fans.get(fan) != speed:
                self.put("M106 %sS%s" % ("P%d " % fan if fan else "", _fmt(speed)))
        if any(m.accel.get(key) != value for key, value in c.accel.items()):
            self.put("SET_VELOCITY_LIMIT " + " ".join("%s=%s" % p for p in c.accel.items()))
        if c.want[3] is not None and m.temp.get(c.tool) != c.want[3]:
            self.put("M104 S%s T%d ; set nozzle temperature" % (_fmt(c.want[3]), c.tool))
        if not m.warm(c.tool):        # never on a nozzle that was not waited for
            self.put("M109 S%s T%d ; set nozzle temperature and wait for it to be reached" % (_fmt(m.temp.get(c.tool, 0.0)), c.tool))
        if c.want[4] is not None and m.pa.get(c.tool) != c.want[4]:
            self.put("SET_PRESSURE_ADVANCE " + " ".join("%s=%s" % p for p in c.want[4]))
        for line in self.gaps[id(c)]:
            if line.startswith("M73"):
                self.put(line)
        speed = _fmt(self.facts["back"].get(c.tool, 1800.0))
        if m.fed.get(c.tool, 0.0) > c.fed - 0.1:       # a tool's first use: nothing is retracted yet, so do it now
            self.put("G1 E-%s F%s" % (_fmt(self.amount(c.tool, False)), _fmt(self.facts["pull"].get(c.tool, 1800.0))))
        self.move(Z=safe)
        self.move(X=c.at[0], Y=c.at[1])
        self.move(Z=c.z)
        back = c.fed - m.fed.get(c.tool, 0.0)
        if abs(back) > 1e-5:
            self.put("G1 E%s F%s" % (_fmt(back), speed))
        for line in c.tags.values() if "kind" in c.tags else (";TYPE:", *c.tags.values()):
            self.put(line)
        self.put("G1 F%s" % _fmt(c.want[0]))
        self.clock = self.starts[k]
        self.at = k

    def change(self, c):
        block = self.changes[id(c)] or next((b for o in self.chunks if o.tool == c.tool and (b := self.changes[id(o)])), None)
        if not block:
            raise Refused("structure", "T%d" % c.tool)
        want = c.want[3]
        for line in block:
            if line.startswith(("M104", "M109")) and want is not None:
                head, _, note = line.partition(";")
                line = "%s S%s T%d%s" % (head.split()[0], _fmt(want), c.tool, " ;" + note if note else "")
            self.put(line)

    def body(self, c):
        """A chunk's own lines. Below other colours' tops its travels go up and over where they would pass them."""
        high = 0
        for z, tool, o in self.printed:
            if tool != c.tool and z > c.z + EPS:
                o.wide = o.wide or grow(o.mask.value(), self.radius)
                high |= o.wide
        run, moved = [], False
        probe = Machine()             # reads ahead: where a run of travels would go
        clock = self.clock
        for i in range(c.first, c.last + 1):
            line = self.lines[i]
            if line.startswith("M104") and int(_words(line).get("T", c.tool)) != c.tool:
                continue              # another tool's standby or preheat: written anew for the new order
            if high:
                probe.x, probe.y, probe.z = (self.m.x, self.m.y, self.m.z) if not run else (probe.x, probe.y, probe.z)
                probe.relative = False
                kind = probe.step(line)
                if kind not in "XE":
                    run.append(line)
                    moved = moved or kind == "G"
                    continue
                self.travel(run, moved, high, c)
                run, moved = [], False
            self.put(line)
            if self.m.dt and line[:1] == "G":
                clock += self.m.dt
                self.m.dt = 0.0
                if i % 8 == 0:
                    self.preheat(self.at, clock)
        for line in run:
            self.put(line)
        self.note(c)

    def travel(self, run, moved, high, c):
        """Write a run of lines without plastic between two that have some."""
        if not moved:
            for line in run:
                self.put(line)
            return
        p = Machine()
        p.x, p.y, p.z, p.feed = self.m.x, self.m.y, self.m.z, self.m.feed
        near = False
        for line in run:
            if p.step(line) == "G":
                near = near or any(high >> n & 1 for piece in p.path() for n in cells(*piece))
        if not near and not any(l.startswith("EXCLUDE_OBJECT") for l in run):
            for line in run:
                self.put(line)
            return
        for line in run:
            if line.startswith("EXCLUDE_OBJECT_END"):
                self.put(line)
        self.move(Z=self.top + self.hop)
        for line in run:
            if line[:1] != "G" and not line.startswith("EXCLUDE_OBJECT_END"):
                self.put(line)
        self.move(X=p.x, Y=p.y)
        self.move(Z=p.z)
        if self.m.feed != p.feed:
            self.put("G1 F%s" % _fmt(p.feed))

    def finish(self):
        """After the last chunk: retract, step up, and the slicer's own fan lines before the end G-code."""
        last = self.order[-1]
        tail = self.behind[id(self.chunks[-1])]
        if last is self.chunks[-1]:
            for line in tail:
                self.put(line)
            return
        self.pull(last, False)
        if self.m.obj:
            self.put("EXCLUDE_OBJECT_END NAME=%s" % self.m.obj)
        self.move(Z=self.top + self.hop)
        for line in tail:
            if line.startswith(("M106", "M107", "M140", "M73")):
                self.put(line)
        for t, final in sorted(self.facts["final"].items()):      # every heater as the slicer left it for the end G-code
            if self.m.temp.get(t) != final:
                self.put("M104 S%s T%d ; set nozzle temperature" % (_fmt(final), t))


# ------------------------------------------------------------------------------------------------- the simulator

class Trace:
    """One run through a file's body: a digest per tool of every printed line in its order (and one of the state each
    was printed in), and what goes wrong on the way."""

    def __init__(self, lines, first, end, radius=None):
        self.moves, self.states, self.fed = {}, {}, {}
        self.feed_range = {}
        self.changes = 0
        self.max_dz = self.top = self.high = 0.0
        self.logs = {"M73": [], "M140": [], "SET_PRINT_STATS_INFO": [], "TIMELAPSE_TAKE_FRAME": [], "DEFECT_DETECTION_DETECT": []}
        self.temps = {}
        self.off, self.on = {}, {}      # tool -> its rests between two uses with the heater switched off, and the others
        rest = {}                # parked tool -> the lowest target of this rest
        self.fault = None
        self.radius = radius
        m = Machine().start(lines[:first])
        done, heights = {}, []   # z -> Mask: everything on the bed, to the end of the print; its heights in order
        tops = {}                # tool -> its highest printed z
        wide, seen = 0, None     # what stands higher than `seen`, grown by the radius
        for i in range(first, end):
            line = lines[i]
            tool = m.tool
            kind = m.step(line)
            if kind in "XEG":
                self.high = max(self.high, m.z)
                if kind == "X":
                    t = m.tool
                    if t not in self.moves:
                        self.moves[t], self.states[t], self.fed[t] = hashlib.sha256(), hashlib.sha256(), array("d")
                    w = m.word
                    self.moves[t].update(repr((line[1:2] if "I" in w or "J" in w else "1", *(round(v, 4) + 0.0 for v in (
                        m.z, m.old[0], m.old[1], m.x, m.y)), w["E"], w.get("I"), w.get("J"))).encode())
                    self.states[t].update(repr(m.state()).encode())
                    self.fed[t].append(m.fed.get(t, 0.0))
                    if m.lost:
                        self.fail("position", i)
                if kind == "E":
                    fed = m.fed[m.tool]
                    low, high = self.feed_range.get(m.tool, (0.0, 0.0))
                    self.feed_range[m.tool] = min(low, fed), max(high, fed)
                if kind != "G" and m.word["E"] > 0 and not m.warm(m.tool):
                    self.fail("temperature", i)
                if radius is not None:
                    low = min(m.old[2], m.z)
                    if m.blind and m.word.keys() & {"X", "Y"} and low < self.top - EPS:
                        self.fail("travel", i)
                    if low < self.top - EPS:
                        if seen != low:
                            seen, wide = low, 0
                            for z in reversed(heights):
                                if z <= low + EPS:
                                    break
                                wide |= done[z].value()
                            wide = grow(wide, radius)
                        if wide and any(wide >> n & 1 for piece in m.path() for n in cells(*piece)):
                            self.fail("print" if kind == "X" else "travel", i)
                    if kind == "X":
                        if m.z < tops.get(m.tool, 0.0) - EPS:
                            self.fail("order", i)
                        others = max((z for t, z in tops.items() if t != m.tool), default=0.0)
                        self.max_dz = max(self.max_dz, others - m.z)
                        if m.z not in done:
                            done[m.z] = Mask()
                            insort(heights, m.z)
                        for piece in m.path():
                            done[m.z].line(*piece)
                        if seen is not None and m.z > seen + EPS:
                            seen = None
                if kind == "X":
                    tops[m.tool] = max(tops.get(m.tool, 0.0), m.z)
                    self.top = max(self.top, m.z)
            elif kind == "T":
                self.changes += m.tool != tool
                if m.tool != tool:
                    rest[tool] = m.temp.get(tool, 0.0)
                    if m.tool in rest:
                        rests = self.on if rest.pop(m.tool) else self.off
                        rests[m.tool] = rests.get(m.tool, 0) + 1
                if radius is not None and m.tool != tool and m.z < self.top + CHANGE_LIFT - EPS:
                    self.fail("lift", i)
            elif kind == "C":
                name = line.split(None, 1)[0]
                if name in self.logs:
                    self.logs[name].append(line)
                elif name in ("M104", "M109"):
                    t = int(_words(line).get("T", m.tool))
                    self.temps.setdefault(t, set()).add(m.temp[t])
                    if t in rest:
                        rest[t] = min(rest[t], m.temp[t])
        self.moves = {t: (len(self.fed[t]), d.hexdigest()) for t, d in self.moves.items()}
        self.states = {t: d.hexdigest() for t, d in self.states.items()}
        self.end, self.final = dict(m.fed), dict(m.temp)
        self.layers = m.layer

    def fail(self, what, line):
        self.fault = self.fault or (what, line + 1)


def verify(lines, new, opts, cfg):
    """Read both files from their text and compare them; raises Refused("verify", what) on any difference that is more
    than the order of tools. Returns (trace before, trace after)."""
    first, end = body_span(lines)
    new_first, new_end = body_span(new)
    head = [l for l in new[:new_first] if not l.startswith(SWAPLESS_MARK)]
    if head != lines[:first] or new[new_end:] != lines[end:]:
        raise Refused("verify", "start_end")
    a = Trace(lines, first, end)
    b = Trace(new, new_first, new_end, opts["swapless_clear_radius_mm"])
    if a.moves != b.moves:            # per tool, in order: nothing dropped, added, changed or swapped
        raise Refused("verify", "plastic")
    if a.states != b.states:
        raise Refused("verify", "state")
    for t, fed in a.fed.items():
        if any(abs(y - x) > 1e-3 for x, y in zip(fed, b.fed[t], strict=True)):      # neither short nor a blob
            raise Refused("verify", "retraction")
    # The rewrite can reorder retracts. It must keep transient feed within the slicer's per-tool envelope.
    for tool, (low, high) in b.feed_range.items():
        original_low, original_high = a.feed_range.get(tool, (0.0, 0.0))
        if low < original_low - 1e-3 or high > original_high + 1e-3:
            raise Refused("verify", "retraction")
    if any(abs(b.end.get(t, 0.0) - a.end.get(t, 0.0)) > 1e-2 for t in {*a.end, *b.end}):      # each tool as the slicer left it
        raise Refused("verify", "retraction")
    if a.final != b.final:            # what the slicer cooled for the end stays cooled, 0 included
        raise Refused("verify", "temperature")
    for t in {*a.temps, *b.temps}:
        if b.temps.get(t, set()) - a.temps.get(t, set()):       # one the slicer never asked of this tool
            raise Refused("verify", "temperature")
        if a.off.get(t) and b.on.get(t, 0) > a.on.get(t, 0):    # switched off by the slicer, left warm in one rest or more
            raise Refused("verify", "temperature")
    if a.logs != b.logs or a.layers != b.layers:
        raise Refused("verify", "layers")
    if b.fault:
        raise Refused("verify", b.fault[0])
    if b.max_dz > opts["swapless_max_dz_mm"] + EPS:
        raise Refused("verify", "height")
    if b.high > min(gcode._num(cfg.get("printable_height")) or BED, BED) + EPS:
        raise Refused("verify", "top")
    return a, b


def rewrite(lines, cfg, settings, version="0", swap_s=SWAP_S):
    """(new lines, report) or Refused; the lines given are never changed."""
    if any(l.startswith((SWAPLESS_MARK, TOWERLESS_MARK)) for l in lines if l[:1] == ";"):
        raise Refused("processed")
    if any(l.startswith("; multiACE processed:") for l in lines if l[:1] == ";"):
        raise Refused("multiace")
    check_common(lines, cfg)
    if (gcode.split_list(cfg.get("timelapse_type"), numeric=True) or ["0"])[0] not in ("0", ""):
        raise Refused("timelapse")
    opts = options(settings)
    first, end = body_span(lines)
    chunks, facts = read(lines, first, end)
    if not chunks:
        raise Refused("structure", "E")
    plan = Plan(chunks, facts, opts, cfg)
    before = count_changes([c.tool for c in chunks], facts["first_tool"])
    report = {"swaps_before": before, "swaps_after": before, "windows": len(plan.windows), "blocked": len(plan.blocked),
              "short": len(plan.short), "layers": len(plan.layers), "saved_s": 0}
    if not plan.windows:
        return lines, report
    body = Writer(lines, first, end, chunks, facts, plan, cfg).write(first)
    after = count_changes([c.tool for c in plan.order], facts["first_tool"])
    mark = "%s v%s batch=%d radius=%s max_dz=%s hop=%s changes %d -> %d" % (
        SWAPLESS_MARK, version, opts["swapless_batch"], *(_fmt(opts[k]) for k in list(LIMITS)[1:]), before, after)
    new = [*lines[:first], mark, *body, *lines[end:]]
    a, b = verify(lines, new, opts, cfg)
    if b.changes >= a.changes:
        return lines, report
    report.update(swaps_before=a.changes, swaps_after=b.changes, saved_s=round((a.changes - b.changes) * swap_s))
    return new, report
