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
from array import array

import gcode
import u1
from towerless import MARK as TOWERLESS_MARK
from towerless import SWAP_S, SWAPLESS_MARK, TOWER_TYPES, Refused, _fmt, _per_tool, check_common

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
IGNORED = ("SET_PRINT_STATS_INFO", "TIMELAPSE_TAKE_FRAME", "DEFECT_DETECTION_DETECT", "M400", "M73", "G17", "M140",
           "SM_PRINT_PREEXTRUDE_FILAMENT")          # commands that move nothing and that the order does not change
LAYER_KEEP = ("SET_PRINT_STATS_INFO", "TIMELAPSE_TAKE_FRAME", "DEFECT_DETECTION_DETECT", "M140", "G92")
STOP = (";TYPE:Custom", "; CUSTOM_GCODE", ";CUSTOM_GCODE", "; MANUAL_TOOL_CHANGE", ";MANUAL_TOOL_CHANGE", ";PAUSE_PRINT",
        "; PAUSE_PRINT", ";COLOR_CHANGE", "; COLOR_CHANGE")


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
    if not (SHIFT - 10 <= i < WIDE - SHIFT and SHIFT - 10 <= j < WIDE - SHIFT):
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


# --------------------------------------------------------------------------------------- one printer, line by line

def _words(line):
    out = {}
    try:
        for word in (line.split(";", 1)[0] if ";" in line else line).split()[1:]:
            out[word[0]] = float(word[1:])
    except ValueError:
        raise Refused("command", line.strip()[:40]) from None
    return out


def _params(line):
    """KEY=value words of a Klipper command, in the order written."""
    return dict(p.split("=", 1) for p in line.split(";", 1)[0].split()[1:] if "=" in p)


class Machine:
    """What the U1 would be doing after each line. step() returns the kind of line: 'X' plastic laid down, 'E' the
    filament alone (retraction, its way back, a wipe), 'G' a travel, 'T' a tool change, ';' a comment, 'L' a new
    layer, 'C' anything else. A command it does not know raises Refused."""

    def __init__(self, tool=0):
        self.x = self.y = self.z = 0.0
        self.feed, self.tool = 1800.0, tool
        self.relative = False
        self.fans, self.accel, self.pa, self.temp, self.ready = {}, {}, {}, {}, {}
        self.fed = {}                 # tool -> net filament that is not in a printed line: below 0 is retracted
        self.kind = self.width = self.height = self.obj = ""
        self.layer = -1
        self.old = (0.0, 0.0, 0.0)
        self.dt = 0.0
        self.word = {}
        self.lost = set()             # axes no line has named since the last tool change

    def start(self, lines):
        """The start G-code: only what it leaves behind matters, its macros are the printer's."""
        for line in lines:
            if line[:3] in ("G0 ", "G1 "):
                w = _words(line)
                self.x, self.y, self.z = w.get("X", self.x), w.get("Y", self.y), w.get("Z", self.z)
                self.feed = w.get("F", self.feed)
            elif line[:4] in ("M104", "M109", "M106", "M107") or line.startswith("SET_VELOCITY_LIMIT") \
                    or line[:1] == "T" and gcode.TOOL_RE.match(line):
                self.step(line)
        return self

    def step(self, line):
        c = line[:1]
        if c == "G":
            return self._move(line)
        if c == ";" or not line.strip():
            if line.startswith(";TYPE:"):
                self.kind = line[6:].strip()
            elif line.startswith(";WIDTH:"):
                self.width = line[7:].strip()
            elif line.startswith(";HEIGHT:"):
                self.height = line[8:].strip()
            elif gcode.LAYER_RE.match(line):
                self.layer += 1
                return "L"
            if line.startswith(STOP):
                raise Refused("custom", line.strip()[:40])
            return ";"
        name = line.split(None, 1)[0]
        if c == "T" and line[1:2].isdigit():
            m = gcode.TOOL_RE.match(line)
            if not m or int(m.group(1)) >= u1.TOOLHEADS:
                raise Refused("tools", name[:40])
            self.tool = int(m.group(1))
            self.lost = {"X", "Y", "Z"}
            return "T"
        if name in ("M104", "M109"):
            w = _words(line)
            if "S" not in w:
                raise Refused("command", line.strip()[:40])
            t = int(w.get("T", self.tool))
            if name == "M109":
                self.ready[t] = True
            elif w["S"] > self.temp.get(t, 0.0):
                self.ready[t] = False
            self.temp[t] = w["S"]
        elif name in ("M106", "M107"):
            w = _words(line)
            self.fans[int(w.get("P", 0))] = 0.0 if name == "M107" else w.get("S", 255.0)
        elif name == "SET_VELOCITY_LIMIT":
            self.accel = {**self.accel, **_params(line)}
        elif name == "SET_PRESSURE_ADVANCE":
            p = _params(line)
            if "EXTRUDER" in p:
                raise Refused("command", line.strip()[:40])
            self.pa[self.tool] = tuple(sorted(p.items()))
        elif name == "EXCLUDE_OBJECT_START":
            self.obj = _params(line).get("NAME", "")
        elif name == "EXCLUDE_OBJECT_END":
            self.obj = ""
        elif name not in IGNORED:
            raise Refused("command", name[:40])
        return "C"

    def _move(self, line):
        name = line.split(None, 1)[0]
        if name in ("G90", "G91"):
            self.relative = name == "G91"
            return "C"
        if name == "G17":
            return "C"
        w = self.word = _words(line)
        if name == "G92":
            if set(w) - {"E"}:
                raise Refused("command", line.strip()[:40])
            return "C"
        arc = name in ("G2", "G3")
        if name not in ("G0", "G1") and not arc or set(w) - set("XYZEFIJP" if arc else "XYZEF"):
            raise Refused("command", line.strip()[:40])
        self.feed = w.get("F", self.feed)
        e = w.get("E", 0.0)
        x, y, z = self.old = (self.x, self.y, self.z)
        if self.relative:
            if e or arc:
                raise Refused("command", line.strip()[:40])
            nx, ny, nz = x + w.get("X", 0.0), y + w.get("Y", 0.0), z + w.get("Z", 0.0)
        else:
            nx, ny, nz = w.get("X", x), w.get("Y", y), w.get("Z", z)
            if self.lost:
                self.lost = self.lost - set(w)
        self.x, self.y, self.z = nx, ny, nz
        self.dt = max(math.dist(self.old, (nx, ny, nz)), abs(e)) * 60 / max(self.feed, 1.0)
        if e > 0 and (nx != x or ny != y or arc):
            if nz != z:
                raise Refused("z_move")
            return "X"
        if e:
            self.fed[self.tool] = self.fed.get(self.tool, 0.0) + e
            return "E"
        return "G" if nx != x or ny != y or nz != z or arc else "C"

    def path(self):
        """The last move as straight pieces [(x0, y0, x1, y1)], an arc along its own curve."""
        (x0, y0, _), w = self.old, self.word
        if "I" not in w and "J" not in w:
            return [(x0, y0, self.x, self.y)]
        cx, cy = x0 + w.get("I", 0.0), y0 + w.get("J", 0.0)
        r = math.hypot(x0 - cx, y0 - cy)
        n = max(8, int(2 * math.pi * r / CELL) + 1)     # the whole circle: never less than the arc
        ring = [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]
        return [(*ring[i], *ring[i + 1]) for i in range(n)] + [(x0, y0, x0, y0), (self.x, self.y, self.x, self.y)]

    def state(self):
        """What a printed line must not lose by being moved elsewhere in the file."""
        return (self.feed, tuple(sorted(self.accel.items())), tuple(sorted(self.fans.items())), self.temp.get(self.tool),
                self.pa.get(self.tool), self.kind, self.obj)


# ------------------------------------------------------------------------------------------------ reading the file

class Chunk:
    """What one tool prints without a break on one layer: the lines from its first to its last line of plastic."""

    __slots__ = ("layer", "tool", "z", "first", "last", "at", "want", "fed", "mask", "wide", "time", "accel", "fans",
                 "width", "height")

    def __init__(self, m, first):
        self.layer, self.tool, self.z, self.first, self.last = m.layer, m.tool, m.z, first, first
        self.at, self.mask, self.wide, self.time = m.old[:2], Mask(), 0, 0.0
        self.accel, self.fans, self.width, self.height = dict(m.accel), dict(m.fans), m.width, m.height
        self.want, self.fed = m.state(), m.fed.get(m.tool, 0.0)


def body_span(lines):
    """(first line of the first layer, the end G-code's first line); raises Refused."""
    first = next((i for i, l in enumerate(lines) if l[:1] == ";" and gcode.LAYER_RE.match(l)), None)
    end = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("PRINT_END")), None)
    if first is None or end is None or end < first:
        raise Refused("structure", "LAYER_CHANGE" if first is None else "PRINT_END")
    while end > first and not lines[end].startswith(";TYPE:Custom"):
        if lines[end][:3] in ("G0 ", "G1 ") and "E" in lines[end]:
            raise Refused("structure", "PRINT_END")
        end -= 1
    if end <= first:
        raise Refused("structure", "PRINT_END")
    return first, end


def read(lines, first, end):
    """(chunks in printing order, what else the new order needs to know)."""
    m = Machine().start(lines[:first])
    chunks, chunk, swapped = [], None, False
    facts = {"away": {}, "normal": {}, "back": {}, "pull": {}, "travel": 0.0, "temps": {}, "m73": [], "first_tool": m.tool}
    for i in range(first, end):
        line = lines[i]
        tool, fed = m.tool, m.fed.get(m.tool, 0.0)
        kind = m.step(line)
        if kind == "X":
            if m.kind in TOWER_TYPES:
                raise Refused("tower_on")
            if chunk is None or (chunk.layer, chunk.tool) != (m.layer, m.tool):
                chunk = Chunk(m, i)
                chunks.append(chunk)
            elif chunk.z != m.z:
                raise Refused("z_move")
            chunk.last, swapped = i, False
            for piece in m.path():
                chunk.mask.line(*piece)
            chunk.time += m.dt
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
        elif line.startswith(("M104", "M109")):
            facts["temps"].setdefault(int(_words(line).get("T", m.tool)), set()).add(m.temp[int(_words(line).get("T", m.tool))])
    if m.relative:
        raise Refused("structure", "G91")
    facts["final"] = dict(m.temp)
    return chunks, facts


def layer_lines(gap):
    """{layers further on: its lines} of the layer changes in the lines between two chunks: what the printer and a
    viewer need once per layer, without the moves, fans and temperatures around them."""
    out, now = [], None
    for line in gap:
        if line[:1] == ";" and gcode.LAYER_RE.match(line):
            now = [line]
            out.append(now)
        elif now is not None and (line.startswith(LAYER_KEEP) or line.startswith((";Z:", ";BEFORE_LAYER", ";AFTER_LAYER"))):
            now.append(line)
    return out


def change_block(gap):
    """The slicer's own tool change of a gap: from its G91 lift to the last command that belongs to the new tool; None
    without one. Comments go, they name tools and layers that no longer hold."""
    new = next((l.strip()[1:2] for l in gap if l[:1] == "T" and l[1:2].isdigit()), "")
    # progress and another tool's preheat land anywhere, even inside a lift
    gap = [l for l in gap if l.strip() and not l.startswith("M73")
           and not (l.startswith("M104") and " T" in l and " T" + new not in l.split(";")[0])]
    at = [i for i, l in enumerate(gap) if l[:1] == "T" and l[1:2].isdigit()]
    if not at:
        return None
    lift = next((i for i in range(at[0] - 1, -1, -1) if gap[i].strip() == "G91"), None)
    if len(at) != 1 or lift is None or gap[lift + 1:lift + 3][-1:] != ["G90"]:
        raise Refused("structure", "T")
    out = [l for l in gap[lift:at[0] + 1] if l[:1] != ";"]
    if not any(l.startswith("M109") for l in out):
        raise Refused("structure", "M109")
    for line in gap[at[0] + 1:]:
        if line.startswith(("M106", "M104", "M109", "SM_PRINT_PREEXTRUDE_FILAMENT", "SET_PRESSURE_ADVANCE", "G90")):
            out.append(line)
        elif line[:1] != ";" or line.startswith("; printing object"):
            break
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
        elif line.startswith((";WIPE_START", ";WIPE_END")):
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
    neighbours, colour by colour. The first layer always keeps its order: it is what holds the print down."""

    def __init__(self, chunks, facts, opts):
        self.opts = opts
        self.layers = {}
        for c in chunks:
            self.layers.setdefault(c.layer, []).append(c)
        names, start = sorted(self.layers), facts["first_tool"]
        free, close = set(), set()          # layers some neighbour can join; layers whose parts stand too close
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
        self.blocked = close - free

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
        """End a chunk: its own wipe, with the retraction brought to what comes next."""
        need = self.amount(c.tool, change) + self.m.fed.get(c.tool, 0.0)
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
        temps = self.facts["temps"].get(now, set())
        later = next((j for j in range(k, len(self.order)) if self.order[j].tool == now), None)
        hot = self.m.temp.get(now, 0.0)
        if later is None:
            final = self.facts["final"].get(now, hot)
            if final < hot:
                self.put("M104 S%s T%d ; set nozzle temperature ;cooldown" % (_fmt(final), now))
            return
        low = [t for t in temps if 0 < t < hot - 20]
        if low and self.starts[later] - self.starts[k] > 2 * self.lead:
            self.put("M104 S%s T%d ; set nozzle temperature ;cooldown" % (_fmt(max(low)), now))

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
        if back > 1e-5:
            self.put("G1 E%s F%s" % (_fmt(back), speed))
        self.put(";TYPE:" + c.want[5])
        for name, value in (("WIDTH", c.width), ("HEIGHT", c.height)):
            if value:
                self.put(";%s:%s" % (name, value))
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


# ------------------------------------------------------------------------------------------------- the simulator

class Trace:
    """One run through a file's body: a digest per tool of every printed line in its order (and one of the state each
    was printed in), and what goes wrong on the way."""

    def __init__(self, lines, first, end, radius=None):
        self.moves, self.states, self.fed = {}, {}, {}
        self.cold = self.changes = 0
        self.max_dz = self.top = self.high = 0.0
        self.logs = {"M73": [], "M140": [], "SET_PRINT_STATS_INFO": [], "TIMELAPSE_TAKE_FRAME": [], "DEFECT_DETECTION_DETECT": []}
        self.temps = {}
        self.fault = None
        self.radius = radius
        m = Machine().start(lines[:first])
        done = {}            # (z, tool) -> Mask: what is on the bed
        tops = {}            # tool -> its highest printed z
        wide, seen = {}, None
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
                    self.cold += not m.ready.get(t, True)
                if radius is not None:
                    low = min(m.old[2], m.z)
                    if low < self.top - EPS:
                        if seen != (m.tool, low):       # what is higher does not change while one tool prints on
                            seen = (m.tool, low)
                            wide = 0
                            for (z, t), mask in done.items():
                                if t != m.tool and z > low + EPS:
                                    wide |= mask.value()
                            wide = grow(wide, radius)
                        if wide and any(wide >> n & 1 for piece in m.path() for n in cells(*piece)):
                            self.fail("print" if kind == "X" else "travel", i)
                    if kind == "X":
                        if m.z < tops.get(m.tool, 0.0) - EPS:
                            self.fail("order", i)
                        others = max((z for t, z in tops.items() if t != m.tool), default=0.0)
                        self.max_dz = max(self.max_dz, others - m.z)
                        mask = done.get((m.z, m.tool))
                        if mask is None:
                            mask = done[m.z, m.tool] = Mask()
                            for key in [k for k in done if k[0] < self.top - 4]:
                                del done[key]
                        for piece in m.path():
                            mask.line(*piece)
                if kind == "X":
                    tops[m.tool] = max(tops.get(m.tool, 0.0), m.z)
                    self.top = max(self.top, m.z)
            elif kind == "T":
                self.changes += m.tool != tool
                if radius is not None and m.tool != tool and m.z < self.top + CHANGE_LIFT - EPS:
                    self.fail("lift", i)
                seen = None
            elif kind == "C":
                name = line.split(None, 1)[0]
                if name in self.logs:
                    self.logs[name].append(line)
                elif name in ("M104", "M109"):
                    t = int(_words(line).get("T", m.tool))
                    self.temps.setdefault(t, set()).add(m.temp[t])
        self.moves = {t: (len(self.fed[t]), d.hexdigest()) for t, d in self.moves.items()}
        self.states = {t: d.hexdigest() for t, d in self.states.items()}
        self.end = dict(m.fed)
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
        if any(abs(y) > abs(x) + 1e-3 for x, y in zip(fed, b.fed[t], strict=True)):
            raise Refused("verify", "retraction")
    deepest = min(a.end.values(), default=0.0) - 1e-2
    if any(not deepest <= fed <= max(a.end.get(t, 0.0), 0.0) + 1e-2 for t, fed in b.end.items()):
        raise Refused("verify", "retraction")
    if b.cold > a.cold:
        raise Refused("verify", "temperature")
    if any(not values <= a.temps.get(t, set()) for t, values in b.temps.items()):
        raise Refused("verify", "temperature")
    if a.logs != b.logs or a.layers != b.layers:
        raise Refused("verify", "layers")
    if b.fault:
        raise Refused("verify", b.fault[0])
    if b.max_dz > opts["swapless_max_dz_mm"] + EPS:
        raise Refused("verify", "height")
    limit = gcode._num(cfg.get("printable_height"))
    if limit and b.high > limit + EPS:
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
    plan = Plan(chunks, facts, opts)
    before = count_changes([c.tool for c in chunks], facts["first_tool"])
    report = {"swaps_before": before, "swaps_after": before, "windows": len(plan.windows), "blocked": len(plan.blocked),
              "layers": len(plan.layers), "saved_s": 0}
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
