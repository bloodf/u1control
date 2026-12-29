"""Prime tower cost, swap timing and in-part prime for the U1 (experimental, all off by default).

The method and the default numbers come from otisz22/u1-towerless (https://github.com/otisz22/u1-towerless,
MIT, Copyright (c) 2026 otisz22; see NOTICE.md): the tower's filament is read from the file, its time is tool changes
times a measured average, and a short prime inside the part replaces the tower's.

Nothing here talks to the printer, and only inpart_prime() returns changed G-code.
"""

import contextlib
import hashlib
import json
import math
import os
import re
import threading
import time

import gcode
import locks
import u1

TOWER_S = 13.8       # seconds spent at the tower per tool change (u1-towerless, measured on a U1)
SWAP_S = 6.0         # seconds of one tool change without a tower (same source: median 5.6 s)
MIN_SWAPS = 10       # measured changes needed before their mean replaces TOWER_S or SWAP_S
MARK = "; TOWERLESS"
SWAPLESS_MARK = "; SWAPLESS"
PRIME_TAG = " ; u1control in-part prime"
PRIME_FEED = 360     # mm/min: slow enough for the melt to follow
PRIME_CURVE = ((0.0, 0.0), (30.0, 0.5), (120.0, 1.5), (300.0, 3.0))   # (idle seconds, mm)
PRIME_CAP = PRIME_CURVE[-1][1]   # mm: never more in one place, whatever the setting says
HIDDEN = ("Sparse infill", "Internal solid infill", "Support")   # features no wall or skin shows
TOWER_TYPES = ("Prime tower", "Wipe tower")
WORD_RE = re.compile(r"([A-Z])([-+]?(?:\d+\.?\d*|\.\d+))", re.ASCII)
# Both families of tags the slicers write: ";TYPE:", ";WIDTH:" ... and "; FEATURE: ", "; LINE_WIDTH: " ... (OrcaSlicer 2.6)
TAG_RE = re.compile(r"^;\s*(TYPE|FEATURE|WIDTH|LINE_WIDTH|HEIGHT|LAYER_HEIGHT):\s*(.*?)\s*$")
TAGS = {"TYPE": "kind", "FEATURE": "kind", "WIDTH": "width", "LINE_WIDTH": "width", "HEIGHT": "height", "LAYER_HEIGHT": "height"}
STOP_RE = re.compile(r"^;\s*(?:CUSTOM_GCODE|MANUAL_TOOL_CHANGE|PAUSE_PRINT(?:ING)?|COLOR_CHANGE)\b")
TIME_RE = re.compile(r"(\d+)\s*([dhms])")
MOVES = ("G0 ", "G1 ", "G2 ", "G3 ")
BED = 270.0          # mm: the U1's bed and height, whatever the file's settings say
WARM = 15.0          # degrees a nozzle may be below its target and still print
COLDEST = 150.0      # below this nothing is ever fed
IGNORED = ("SET_PRINT_STATS_INFO", "TIMELAPSE_TAKE_FRAME", "DEFECT_DETECTION_DETECT", "M400", "M73", "M140")
#                      commands in the print's body that move nothing and that the order does not change
START = frozenset("""PRINT_START SET_PRINT_AUTO_BED_LEVELING SET_TIME_LAPSE_CAMERA DEFECT_DETECTION_START SET_PRINT_STATS_INFO
    TIMELAPSE_START DEFECT_DETECT_NOODLE_FIRST DEFECT_DETECTION_DETECT_BED DETECT_BED_PLATE BED_MESH_CALIBRATE
    SET_PURIFIER_MODE WAIT_CHAMBER_TEMP SM_PRINT_CHECK_SWITCH_EXTRUDER SM_PRINT_EXTRUDER_PREHEAT SM_PRINT_AUTO_FEED
    SM_PRINT_FLOW_CALIBRATE SM_PRINT_PREEXTRUDE_FILAMENT MOVE_TO_DISCARD_FILAMENT_POSITION ROUGHLY_CLEAN_NOZZLE
    ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD MOVE_TO_XY_IDLE_POSITION_EXTRUDER FINELY_CLEAN_NOZZLE_STAGE_1
    FINELY_CLEAN_NOZZLE_STAGE_2 EXCLUDE_OBJECT_DEFINE SET_PRESSURE_ADVANCE SET_VELOCITY_LIMIT G0 G1 G21 G28 G90 G91 G92
    M73 M83 M104 M106 M107 M109 M140 M190 M204 M400 T0 T1 T2 T3""".split())   # the U1 profiles' start G-code


class Refused(ValueError):
    """The G-code is left as sliced; `reason` is the code the page has a text for, `detail` a number or name."""

    def __init__(self, reason, detail=""):
        super().__init__("%s %s" % (reason, detail) if detail != "" else reason)
        self.reason, self.detail = reason, detail


def words(line):
    """{letter: number} of a move's words, the comment left out."""
    return {k: float(v) for k, v in WORD_RE.findall(line.split(";", 1)[0][2:])}


def flag(cfg, key):
    """A boolean of the slicer's settings; None when it is not there."""
    value = cfg.get(key)
    values = gcode.split_list(value, numeric=True) if value is not None else []
    if values in (["1"], ["true"]):
        return True
    if values in (["0"], ["false"]):
        return False
    return None


def seconds(text):
    """'1h 2m 3s' as seconds, None when it says nothing."""
    parts = TIME_RE.findall(text or "")
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in parts) if parts else None


def feature(line):
    """The feature a comment starts ("Outer wall"), in either slicer's words; "" for any other line."""
    m = line[:1] == ";" and TAG_RE.match(line)
    return m.group(2) if m and TAGS[m.group(1)] == "kind" else ""


def command(line):
    """A line's command as Klipper reads it: no comment, one space between words, G01 as G1, g1x5 as G1 X5."""
    text = line.split(";", 1)[0].strip()
    if re.match(r"[GMTgmt]\d", text):
        text = " ".join("".join(w.split()) for w in re.findall(r"[A-Z][^A-Z]*", text.upper()))
        return re.sub(r"^([GMT])0+(?=\d)", r"\1", text)
    return " ".join(text.split())


def _per_tool(cfg, key, tool, default):
    """A tool's number of a setting (0 is one), the only one when there is one for all, or the default when the setting is
    not there. A list without this tool, or no number at its place, is refused: another tool's is never taken for it."""
    values = gcode.split_list(cfg.get(key), numeric=True)
    if not values:
        return default
    value = gcode._num(u1._at(values, tool if len(values) > 1 else 0))
    if value is None:
        raise Refused("structure", key)
    return value


def grams(cfg, tool, mm):
    d = _per_tool(cfg, "filament_diameter", tool, 1.75) or 1.75
    return mm * math.pi * d * d / 4 * (_per_tool(cfg, "filament_density", tool, 1.24) or 1.24) / 1000


# ---------------------------------------------------------------------------------------------------------- arcs

def arc(x0, y0, x1, y1, i, j, clockwise):
    """(centre x, centre y, radius, first angle, signed sweep) of a G2 or G3 as Klipper's gcode_arcs walks it; an end
    where it began, or too near to tell, is the whole circle. None when its ends are not on one circle."""
    r, r1 = math.hypot(i, j), math.hypot(x1 - x0 - i, y1 - y0 - j)
    if r < 1e-6 or abs(r - r1) > 0.1:
        return None
    dx, dy = x1 - x0 - i, y1 - y0 - j
    sweep = math.atan2(-i * dy + j * dx, -i * dx - j * dy)
    if abs(sweep) < 1e-6:
        sweep = -2 * math.pi if clockwise else 2 * math.pi
    elif clockwise and sweep > 0:
        sweep -= 2 * math.pi
    elif not clockwise and sweep < 0:
        sweep += 2 * math.pi
    return x0 + i, y0 + j, r, math.atan2(-j, -i), sweep


def arc_box(curve, x1, y1):
    """The box an arc() to (x1, y1) really sweeps: both ends and every side of the circle it passes."""
    cx, cy, r, a, sweep = curve
    low, high = min(a, a + sweep), max(a, a + sweep)
    turns = range(math.ceil(low / (math.pi / 2)), math.floor(high / (math.pi / 2)) + 1)
    xs = [x1, cx + r * math.cos(a), *(cx + r * (1, 0, -1, 0)[n % 4] for n in turns)]
    ys = [y1, cy + r * math.sin(a), *(cy + r * (0, 1, 0, -1)[n % 4] for n in turns)]
    return min(xs), min(ys), max(xs), max(ys)


# ------------------------------------------------------------------------------------------------ the tower's cost

def analyze_prime_tower(lines, cfg, swap_s=TOWER_S, measured=False):
    """What the prime tower of a sliced file costs, or None without one (or with a single tool). Read only.

    Filament is counted as Klipper pulls it: a tool's E above its own highest point so far, so retractions and their
    way back are no use, in relative (M83) and absolute (M82) E alike."""
    relative = flag(cfg, "use_relative_e_distances") is not False
    at = 0.0                      # the E axis, for absolute E
    net, top = {}, {}             # per tool: E so far and its highest point
    tool, kind, body = 0, "", False
    changes, used = 0, set()
    tower_mm, total_mm = {}, {}
    x = y = None
    box = None
    for line in lines:
        c = line[:1]
        if c == "G":
            if line.startswith("G92"):
                w = words(line)
                if "E" in w or not w:        # a bare G92 zeroes every axis
                    at = w.get("E", 0.0)
                continue
            if not line.startswith(MOVES):
                continue
            w = words(line)
            x0, y0 = x, y
            x, y = w.get("X", x), w.get("Y", y)
            if "E" not in w:
                continue
            e = w["E"] if relative else w["E"] - at
            at = w["E"]
            net[tool] = net.get(tool, 0.0) + e
            fed = net[tool] - top.get(tool, 0.0)
            if fed <= 0:
                continue
            top[tool] = net[tool]
            if not body:
                continue
            total_mm[tool] = total_mm.get(tool, 0.0) + fed
            used.add(tool)
            if kind in TOWER_TYPES:
                tower_mm[tool] = tower_mm.get(tool, 0.0) + fed
                if x is not None and y is not None and ("X" in w or "Y" in w):
                    xs, ys = [v for v in (x0, x) if v is not None], [v for v in (y0, y) if v is not None]
                    if c + line[1:2] in ("G2", "G3") and len(xs) + len(ys) == 4:
                        curve = arc(x0, y0, x, y, w.get("I", 0.0), w.get("J", 0.0), line[1:2] == "2")
                        if curve:
                            swept = arc_box(curve, x, y)
                            xs, ys = [*xs, *swept[::2]], [*ys, *swept[1::2]]
                    b = box or (x, y, x, y)
                    box = (min(b[0], *xs), min(b[1], *ys), max(b[2], *xs), max(b[3], *ys))
        elif c == ";":
            if feature(line):
                kind = feature(line)
            elif not body and gcode.LAYER_RE.match(line):
                body = True
        elif c == "M":
            if line.startswith("M82"):
                relative = False
            elif line.startswith("M83"):
                relative = True
        elif c == "T":
            m = gcode.TOOL_RE.match(line)
            if m and int(m.group(1)) != tool:
                tool = int(m.group(1))
                changes += body
    if not changes or len(used) < 2 or not tower_mm or box is None:
        return None
    per_tool = {t: grams(cfg, t, mm) for t, mm in sorted(tower_mm.items())}
    tower = sum(per_tool.values())
    counted = sum(grams(cfg, t, mm) for t, mm in total_mm.items())
    total = gcode._num(cfg.get("total filament used [g]")) or counted
    total = max(total, tower)
    return {
        "toolchanges": changes,
        "tower_grams_total": round(tower, 2),
        "tower_pct": round(100 * tower / total, 1) if total else 0.0,
        "tower_grams_per_tool": {t: round(g, 2) for t, g in per_tool.items()},
        "total_grams": round(total, 2),
        "slicer_time_s": seconds(cfg.get("estimated printing time (normal mode)") or cfg.get("total estimated time")),
        "tower_box": [round(v, 2) for v in box],
        "estimated_time_s": round(changes * swap_s),
        "swap_s": round(swap_s, 1),
        "swap_s_source": "measured" if measured else "default",
    }


STRINGY_TYPES = ("PETG", "PCTG", "PET", "TPU", "TPE", "PEBA", "PVA", "BVOH", "PA", "NYLON", "PP")
STRINGY_WORDS = re.compile(r"\bsilk\b|\bpetg\b|\btpu\b|\bmarble\b|\bglow\b|\bwood\b", re.I)


def material_kind(kind, *names):
    """'plain' (PLA), 'stringy' (Silk PLA, PETG, TPU and others that ooze) or 'unknown'. names: sub type, preset,
    vendor's name; a word there can make a PLA stringy, never the other way round."""
    kind = str(kind or "").strip().upper()
    base = re.split(r"[-\s_+/]", kind)[0] if kind else ""
    if any(STRINGY_WORDS.search(str(n or "").replace("_", " ")) for n in (kind, *names)) or base in STRINGY_TYPES:
        return "stringy"
    return "plain" if kind in ("PLA", "PLA+") else "unknown"


# ------------------------------------------------------------------------------------------------ one printer, line by line

def check_common(lines, cfg):
    """What both rewrites need of a file; raises Refused."""
    if not gcode.is_u1(cfg):
        raise Refused("not_u1")
    if cfg.get("print_sequence") != "by layer":
        raise Refused("by_object")
    if flag(cfg, "enable_prime_tower") is not False:
        raise Refused("tower_on")
    if flag(cfg, "use_relative_e_distances") is not True:
        raise Refused("absolute_e")
    if any(command(l).split(" ")[0] == "M82" for l in lines if "82" in l and l.lstrip()[:1] in "Mm"):
        raise Refused("absolute_e")
    tools = gcode.used_tools(lines)
    if any(t >= u1.TOOLHEADS for t in tools):
        raise Refused("tools")
    if len(tools) < 2:
        raise Refused("single_tool")


def _words(line):
    """{letter: number} of a command; anything else in it is refused. Klipper has no exponents: X300E-1 is X300 and E-1
    to it, 30 to float()."""
    out = {}
    for word in (line.split(";", 1)[0] if ";" in line else line).split()[1:]:
        m = WORD_RE.fullmatch(word)
        if not m or m[1] in out:
            raise Refused("command", line.strip()[:40])
        out[m[1]] = float(m[2])
    if not math.isfinite(sum(out.values())):
        raise Refused("command", line.strip()[:40])
    return out


def _start_words(line):
    """_words() of a start G-code's line, in either case, as it is written: command() takes X300E-1 apart first."""
    text = line.split(";", 1)[0].strip().upper()
    if not re.fullmatch(r"[GMT]\d+", text.split(None, 1)[0]):       # G1X5: the word would be lost with the name
        raise Refused("command", line.strip()[:40])
    return _words(text)


def _on_bed(box, x, y, z):
    """What a move to (x, y, z) sweeps is over the U1's bed."""
    if min(box) < -1e-6 or max(box) > BED + 1e-6 or z < 0:
        raise Refused("outside", "X%s Y%s Z%s" % (_fmt(x, 1), _fmt(y, 1), _fmt(z, 1)))


def _params(line):
    """KEY=value words of a Klipper command, in the order written."""
    return dict(p.split("=", 1) for p in line.split(";", 1)[0].split()[1:] if "=" in p)


class Machine:
    """What the U1 would be doing after each line. step() returns the kind of line: 'X' plastic laid down, 'E' the
    filament alone (retraction, its way back, a wipe), 'G' a travel, 'T' a tool change, ';' a comment, 'L' a new
    layer, 'C' anything else. A command it does not know, or a move off the bed, raises Refused."""

    def __init__(self, tool=0):
        self.x = self.y = self.z = 0.0
        self.feed, self.tool = 1800.0, tool
        self.relative = False         # XYZ: G91; None in the start G-code until it says so
        self.fans, self.accel, self.pa, self.temp = {}, {}, {}, {}
        self.hot = {}                 # tool -> degrees its nozzle is known to have (a wait), not only the target
        self.fed = {}                 # tool -> net filament that is not in a printed line: below 0 is retracted
        self.kind = self.width = self.height = self.obj = ""
        self.tags = {}                # "kind", "width", "height" -> the comment that set it, as the slicer wrote it
        self.layer = -1
        self.old = (0.0, 0.0, 0.0)
        self.dt = 0.0
        self.word = {}
        self.curve = None             # arc() of the last move, None for a straight one
        self.lost = set()             # axes no line has named since the last tool change
        self.blind = set()            # those of X and Y that were lost where the last move began: `old` is not that place
        self.purge = False            # the change's own purge macro may still come: once, before the tool prints

    def start(self, lines):
        """The start G-code: only what it leaves behind matters, its macros are the printer's. It must end with stated
        absolute positions (G90) and relative extrusion (M83); a macro no U1 profile has may have changed both. Its own
        moves stay on the bed like all others."""
        extrusion, self.relative, self.lost = None, None, {"X", "Y", "Z"}
        for line in lines:
            text = command(line)
            name = text.split(" ", 1)[0]
            if not name:
                continue
            if name in ("G90", "G91"):
                self.relative = name == "G91"
            elif name in ("M82", "M83"):
                extrusion = name
            elif name == "G92":
                if set(_start_words(line)) != {"E"}:
                    raise Refused("command", line.strip()[:40])
            elif name in ("G0", "G1", "G2", "G3"):
                w = _start_words(line)
                self.feed = w.get("F", self.feed)
                if self.relative:
                    x, y, z = self.x + w.get("X", 0.0), self.y + w.get("Y", 0.0), self.z + w.get("Z", 0.0)
                else:
                    x, y, z = w.get("X", self.x), w.get("Y", self.y), w.get("Z", self.z)
                box = (x, y, x, y)
                if name in ("G2", "G3"):
                    curve = None
                    if self.relative is False and not self.lost & {"X", "Y"} and w.get("P", 1.0) == 1.0:
                        curve = arc(self.x, self.y, x, y, w.get("I", 0.0), w.get("J", 0.0), name == "G2")
                    if not curve:
                        raise Refused("command", line.strip()[:40])
                    box = arc_box(curve, x, y)
                _on_bed((*box, z), x, y, z)       # its height is the bed's size too
                if self.relative is None:         # Klipper starts absolute, but no line has said so
                    self.lost |= set("XYZ") & set(w)
                    continue
                self.x, self.y, self.z = x, y, z
                if not self.relative:
                    self.lost -= set(w)
            elif name in ("M104", "M109", "M106", "M107"):
                _start_words(line)
                self.step(text)
            elif name == "SET_VELOCITY_LIMIT" or gcode.TOOL_RE.match(text):
                self.step(text)
            elif name not in START:
                extrusion, self.relative, self.lost = None, None, {"X", "Y", "Z"}
            elif name[:1] not in "GM" or name == "G28" or name.startswith("MOVE_"):
                self.lost = {"X", "Y", "Z"}
        if self.relative is not False:
            raise Refused("structure", "G90")
        if extrusion != "M83":
            raise Refused("absolute_e", "M83")
        return self

    def warm(self, tool):
        """Its nozzle is known to be hot enough to feed filament: waited for, and not cooled since."""
        return self.hot.get(tool, 0.0) >= max(self.temp.get(tool, 0.0) - WARM, COLDEST)

    def step(self, line):
        c = line[:1]
        self.dt = 0.0
        if c == "G":
            return self._move(line)
        if c == ";" or not line.strip():
            m = c and TAG_RE.match(line)
            if m:
                setattr(self, TAGS[m.group(1)], m.group(2))
                self.tags[TAGS[m.group(1)]] = line
            elif gcode.LAYER_RE.match(line):
                self.layer += 1
                return "L"
            if STOP_RE.match(line) or feature(line) == "Custom":
                raise Refused("custom", line.strip()[:40])
            return ";"
        name = line.split(None, 1)[0]
        if c == "T" and line[1:2].isdigit():
            m = gcode.TOOL_RE.match(line)
            if not m or name != "T" + m.group(1) or command(line) != name or int(m.group(1)) >= u1.TOOLHEADS:
                raise Refused("tools", name[:40])
            self.tool = int(m.group(1))
            self.lost, self.purge = {"X", "Y", "Z"}, True
            self.kind = self.width = self.height = ""      # what the last tool drew says nothing about this one
            self.tags = {}
            return "T"
        if name in ("M104", "M109"):
            w = _words(line)
            t = w.get("T", self.tool)
            if t not in range(u1.TOOLHEADS) or not 0 <= w.get("S", -1.0) <= u1.HOTEND_MAX:
                raise Refused("command", line.strip()[:40])
            t = int(t)
            self.temp[t] = w["S"]
            self.hot[t] = w["S"] if name == "M109" else min(self.hot.get(t, 0.0), w["S"])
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
        elif name == "SM_PRINT_PREEXTRUDE_FILAMENT":
            if not self.purge or command(line) != f"{name} INDEX={self.tool}":
                raise Refused("structure", name)
            self.lost, self.purge = {"X", "Y", "Z"}, False
        elif name == "M82":
            raise Refused("absolute_e")
        elif name not in IGNORED and name != "M83":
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
        if name == "G92":                 # G92 E0 only: a bare one, or one with an axis, moves the printer's zero
            if set(w) != {"E"}:
                raise Refused("command", line.strip()[:40])
            return "C"
        bent = name in ("G2", "G3")
        if name not in ("G0", "G1") and not bent or set(w) - set("XYZEFIJP" if bent else "XYZEF"):
            raise Refused("command", line.strip()[:40])
        self.feed = w.get("F", self.feed)
        e = w.get("E", 0.0)
        x, y, z = self.old = (self.x, self.y, self.z)
        self.curve = None
        if self.relative:
            if e or bent or self.lost & set(w):
                raise Refused("command", line.strip()[:40])
            nx, ny, nz = x + w.get("X", 0.0), y + w.get("Y", 0.0), z + w.get("Z", 0.0)
        else:
            nx, ny, nz = w.get("X", x), w.get("Y", y), w.get("Z", z)
        far = math.dist(self.old, (nx, ny, nz))
        box = (nx, ny, nx, ny)            # a straight move between two points on the bed stays on it
        if bent:
            if not self.lost & {"X", "Y"} and w.get("P", 1.0) == 1.0:
                self.curve = arc(x, y, nx, ny, w.get("I", 0.0), w.get("J", 0.0), name == "G2")
            if not self.curve:
                raise Refused("command", line.strip()[:40])
            box = arc_box(self.curve, nx, ny)
            far = math.hypot(self.curve[2] * self.curve[4], nz - z)
        self.blind = self.lost & {"X", "Y"}
        if self.lost and not self.relative:
            self.lost = self.lost - set(w)
        _on_bed(box, nx, ny, nz)
        self.x, self.y, self.z = nx, ny, nz
        self.dt = max(far, abs(e)) * 60 / max(self.feed, 1.0)
        if e > 0 and (nx != x or ny != y or bent):
            if nz != z:
                raise Refused("z_move")
            self.purge = False
            return "X"
        if e:
            self.fed[self.tool] = self.fed.get(self.tool, 0.0) + e
            return "E"
        return "G" if nx != x or ny != y or nz != z or bent else "C"

    def box(self):
        """What the last move sweeps: (x0, y0, x1, y1)."""
        if self.curve:
            return arc_box(self.curve, self.x, self.y)
        return (min(self.old[0], self.x), min(self.old[1], self.y), max(self.old[0], self.x), max(self.old[1], self.y))

    def length(self):
        """Millimetres of the last move over the bed."""
        return abs(self.curve[2] * self.curve[4]) if self.curve else math.dist(self.old[:2], (self.x, self.y))

    def path(self, step=2.5):
        """The last move as straight pieces [(x0, y0, x1, y1)], an arc along its own curve."""
        x0, y0, _ = self.old
        if not self.curve:
            return [(x0, y0, self.x, self.y)]
        cx, cy, r, a, sweep = self.curve
        n = max(8, int(abs(sweep) * r / step) + 1)
        ring = [(x0, y0), *((cx + r * math.cos(a + sweep * i / n), cy + r * math.sin(a + sweep * i / n)) for i in range(1, n)),
                (self.x, self.y)]
        return [(*ring[i], *ring[i + 1]) for i in range(n)]

    def state(self):
        """What a printed line must not lose by being moved elsewhere in the file."""
        return (self.feed, tuple(sorted(self.accel.items())), tuple(sorted(self.fans.items())), self.temp.get(self.tool),
                self.pa.get(self.tool), self.kind, self.obj)


def body_span(lines):
    """(first line of the first layer, the end G-code's first line); raises Refused, also for a line break inside a line:
    what is behind it would be read as part of a comment or of another command."""
    if any("\r" in l or "\n" in l for l in lines):
        raise Refused("structure", "CR")
    first = next((i for i, l in enumerate(lines) if l[:1] == ";" and gcode.LAYER_RE.match(l)), None)
    end = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("PRINT_END")), None)
    if first is None or end is None or end < first:
        raise Refused("structure", "LAYER_CHANGE" if first is None else "PRINT_END")
    while end > first and feature(lines[end]) != "Custom":
        if command(lines[end])[:3] in ("G0 ", "G1 ", "G2 ", "G3 ") and "E" in command(lines[end]):
            raise Refused("structure", "PRINT_END")
        end -= 1
    if end <= first:
        raise Refused("structure", "PRINT_END")
    return first, end


# ------------------------------------------------------------------------------------------------- in-part prime

def prime_length(idle_s, limit, curve=PRIME_CURVE):
    """Millimetres to prime after idle_s in the dock: the curve, never above the limit or PRIME_CAP."""
    limit = min(max(limit, 0.0), PRIME_CAP)
    x0, y0 = curve[0]
    out = curve[-1][1]
    for x1, y1 in curve:
        if idle_s <= x1:
            out = y1 if x1 == x0 else y0 + (y1 - y0) * (idle_s - x0) / (x1 - x0)
            break
        x0, y0 = x1, y1
    return min(max(out, 0.0), limit)


def e_balance(lines):
    """{tool: net millimetres fed in the print's body}."""
    out, tool, body = {}, 0, False
    for line in lines:
        c = line[:1]
        if c == "G" and "E" in line and line.startswith(MOVES):
            if body:
                out[tool] = out.get(tool, 0.0) + words(line).get("E", 0.0)
        elif c == "T":
            m = gcode.TOOL_RE.match(line)
            tool = int(m.group(1)) if m else tool
        elif c == ";" and not body and gcode.LAYER_RE.match(line):
            body = True
    return {t: round(v, 4) for t, v in sorted(out.items())}


def _deretraction(m, before):
    return (m.word["E"] > 0 and m.old == (m.x, m.y, m.z) and before < 0
            and abs(before + m.word["E"]) <= 0.25 and not m.lost and m.warm(m.tool))


def inpart_prime(lines, cfg, max_mm=3.0, version="0", swap_s=SWAP_S):
    """Feed a little extra filament after a tool change, inside the part, where infill or support hides it.
    Returns (lines, report); raises Refused and changes nothing when the file does not qualify.

    A prime goes only behind the change's own de-retraction, only when a comment since the change names one of HIDDEN
    and the nozzle does not move at all before the first line drawn there, and never on a tool's first use (the start
    G-code primed it). A change that is anything else is left alone; a command or move Machine does not know refuses
    the whole file."""
    marks = [l for l in lines if l[:1] == ";"]
    if any(l.startswith(MARK) for l in marks):
        raise Refused("processed")
    if any(l.startswith("; multiACE processed:") for l in marks):
        raise Refused("multiace")
    check_common(lines, cfg)
    first, end = body_span(lines)
    m = Machine().start(lines[:first])
    out, clock = list(lines[:first]), 0.0
    last_use = {}
    pending = None        # after a change: {"at": index in out behind the de-retraction, "ok": it matched}
    added, primed = {}, 0
    skipped = {"visible": 0, "first": 0, "unknown": 0, "short": 0}
    for line in lines[first:end]:
        out.append(line)
        tool, before = m.tool, m.fed.get(m.tool, 0.0)
        what = m.step(line)
        clock += m.dt
        if pending and pending["at"] is not None and m.lost:        # a macro behind the de-retraction moved the toolhead
            pending["ok"] = False
        if what == "T" and m.tool != tool:
            clock += swap_s
            pending = {"at": None, "ok": False}
        elif what == "X":
            if pending:
                primed_mm = 0.0
                if m.tool not in last_use:
                    skipped["first"] += 1
                elif m.kind not in HIDDEN:       # "": no comment since the change names a feature
                    skipped["visible" if m.kind else "unknown"] += 1
                elif not pending["ok"]:
                    skipped["unknown"] += 1
                else:
                    primed_mm = round(prime_length(clock - m.dt - last_use[m.tool], max_mm), 3)
                    if primed_mm < 0.01:
                        skipped["short"] += 1
                if primed_mm >= 0.01:
                    out.insert(pending["at"], "G1 E%s F%d%s" % (_fmt(primed_mm), PRIME_FEED, PRIME_TAG))
                    out.insert(pending["at"] + 1, "G1 F%s%s" % (_fmt(pending["feed"]), PRIME_TAG))
                    clock += primed_mm * 60 / PRIME_FEED
                    added[m.tool] = round(added.get(m.tool, 0.0) + primed_mm, 3)
                    primed += 1
                pending = None
            last_use[m.tool] = clock
        elif what in ("E", "G") and pending:
            back = what == "E" and m.word["E"] > 0 and m.old == (m.x, m.y, m.z)
            if back or pending["at"] is not None:       # any move behind the de-retraction makes the place unknown
                pending = {"at": len(out), "feed": m.feed,
                           "ok": back and pending["at"] is None and _deretraction(m, before)}
    out += lines[end:]
    limit = min(max_mm, PRIME_CAP)
    before, after = e_balance(lines), e_balance(out)
    if [l for l in out if not l.endswith(PRIME_TAG)] != list(lines):
        raise Refused("verify", "lines")
    for t in set(before) | set(after):
        if abs(after.get(t, 0.0) - before.get(t, 0.0) - added.get(t, 0.0)) > 0.01:
            raise Refused("verify", "E")
    check_primes(out, limit)
    report = {"primed": primed, "skipped": skipped, "added_mm": added, "e_before": before, "e_after": after,
              "infill_first": flag(cfg, "is_infill_first") is True}
    if not primed:
        return lines, report
    out.insert(first, "%s v%s in-part prime: %d of %d changes, at most %s mm" % (
        MARK, version, primed, primed + sum(skipped.values()), _fmt(limit)))
    return out, report


def check_primes(lines, limit):
    """Verify that a prime follows a completed de-retraction on a returning tool and feeds its first hidden line."""
    first, end = body_span(lines)
    m = Machine().start(lines[:first])
    used = set()
    returning = ready = fed = False
    restore = None
    for line in lines[first:end]:
        tool = m.tool
        before, feed = m.fed.get(tool, 0.0), m.feed
        what = m.step(line)
        if line.endswith(PRIME_TAG):
            if restore is not None:
                if line != "G1 F%s%s" % (_fmt(restore), PRIME_TAG):
                    raise Refused("verify", "limit" if what == "E" else "prime")
                restore = None
            else:
                if (what != "E" or fed or not 0 < m.word["E"] <= limit + 1e-6
                        or m.old != (m.x, m.y, m.z) or m.feed != PRIME_FEED or not m.warm(m.tool)):
                    raise Refused("verify", "limit")
                if not returning or not ready or m.lost:
                    raise Refused("verify", "prime")
                m.fed[tool] = before
                fed, restore = True, feed
            continue
        if restore is not None or (fed and (m.lost or what in ("E", "G", "T"))):
            raise Refused("verify", "prime")
        if what == "X":
            if fed and (m.kind not in HIDDEN or not m.warm(m.tool)):
                raise Refused("verify", "prime")
            used.add(m.tool)
            returning = ready = fed = False
        elif what == "T":
            returning, ready = m.tool != tool and m.tool in used, False
        elif what == "E":
            ready = _deretraction(m, before)
        elif what == "G" or m.lost:
            ready = False
    if fed or any(l.endswith(PRIME_TAG) for l in (*lines[:first], *lines[end:])):
        raise Refused("verify", "prime")


def _fmt(value, places=5):
    text = ("%.*f" % (places, value)).rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


# ---------------------------------------------------------------------------------------- swap times, as polled

class SwapStats:
    """Tool change times per printer, taken from the status samples the page's monitor already reads: this class never
    asks the printer for anything. A change is timed from the first sample with the nozzle lifted to the first one with
    it back down, a tower visit from there to the first sample outside the tower. With a sample every 2 s one value can
    be 2 s off either way; the mean over many changes is what counts.

    Every OrcaSlicer window writes the same file: a save reads it again under its lock and adds only its own change, and
    a sample older than a Reset made in any window is dropped. One window at a time times tool changes on each U1.
    The file is not even read before the first use."""

    KEEP, BOXES, PRINTERS = 200, 40, 20
    LIFT, GAP_S, LONGEST_S, MARGIN = 0.75, 5.0, 120.0, 1.0

    def __init__(self, path=None, log=lambda message: None):
        self.path, self.log = path, log
        self._lock = threading.RLock()
        self._live = {}      # printer -> the change being watched
        self._monitor = None
        self._monitor_printer = None
        self._data = self._stamp = None
        self._late = []      # changes another window's lock kept from the file, for the next save

    def _read(self):
        """The file as it is now; empty when there is none or it is damaged. OSError: it could not be read."""
        out = {"printers": {}, "boxes": {}}
        if not self.path:
            return out
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            for key, p in list(raw["printers"].items())[-self.PRINTERS:]:
                out["printers"][str(key)] = {
                    **_entry(), "swaps": self._numbers(p.get("swaps")),
                    # without the mark the visits were kept without a timed change before each: they count for nothing
                    "tower": self._numbers(p.get("tower")) if p.get("paired") is True else [],
                    "updated": float(p.get("updated") or 0), "reset": float(p.get("reset") or 0)}
            for key, boxes in list(raw["boxes"].items())[-self.PRINTERS:]:
                if isinstance(boxes, dict):
                    out["boxes"][str(key)] = {str(name): self._numbers(box, -1000) for name, box in list(boxes.items())[-self.BOXES:]
                                              if isinstance(box, list) and len(self._numbers(box, -1000)) == 4}
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            self.log("swap times not read: %s" % e)
        return out

    def _numbers(self, values, low=0):
        return [float(v) for v in values or () if isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) and v >= low][-self.KEEP:]

    def _mark(self):
        try:
            found = os.stat(self.path)
            return found.st_mtime_ns, found.st_size
        except OSError:
            return None

    def _now(self):
        """What the file holds, read again when another window changed it, and what this one could not save yet."""
        mark = self._mark() if self.path else None
        if self._data is None or mark != self._stamp:
            try:
                self._data, self._stamp = self._read(), mark
                for change in self._late:
                    change(self._data)
            except OSError as e:
                self.log("swap times not read: %s" % e)
                self._data = self._data or {"printers": {}, "boxes": {}}
        return self._data

    def _change(self, change, keep=True):
        """change(data) on what the file holds now, saved under its lock. False: not saved (another window holds it, or
        the disk refused); then kept for the next save, unless `keep` is off: nothing happened at all."""
        if not self.path:
            change(self._now())
            return True
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        try:
            with locks.exclusive(self.path + ".lock", None if not keep else 0.2) as held:
                if held:
                    data = self._read()
                    for one in (*self._late, change):
                        one(data)
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(data, f)
                    locks.replace(tmp, self.path)
                    self._data, self._late, self._stamp = data, [], self._mark()
                    return True
        except OSError as e:
            self.log("swap times not saved: %s" % e)
            with contextlib.suppress(OSError):
                os.remove(tmp)
        if keep:
            change(self._now())
            self._late = [*self._late, change][-self.KEEP:]
        return False

    def remember_box(self, printer, filename, box):
        """The tower of a file sent to this printer from Print Setup, so its visits can be told from the change itself."""
        box = [float(v) for v in box] if box else None
        with self._lock:
            if (self._now()["boxes"].get(printer) or {}).get(filename) == box:
                return

            def change(data):
                boxes = data["boxes"].setdefault(printer, {})
                boxes.pop(filename, None)
                if box:
                    boxes[filename] = box
                _trim(boxes, self.BOXES)
                _trim(data["boxes"], self.PRINTERS)
            self._change(change)

    def stop_monitor(self):
        """Drop in-progress timings when this window stops watching its printer."""
        with self._lock:
            self._live.clear()
            if self._monitor is not None:
                self._monitor.close()
                self._monitor = self._monitor_printer = None

    def _monitoring(self, printer):
        if not self.path or self._monitor_printer == printer:
            return True
        self.stop_monitor()
        key = hashlib.sha256(printer.encode()).hexdigest()
        with contextlib.ExitStack() as lease:
            if not lease.enter_context(locks.exclusive(f"{self.path}.{key}.monitor.lock", wait=0)):
                return False
            self._monitor, self._monitor_printer = lease.pop_all(), printer
        return True

    def feed(self, printer, now, printing, filename, tool, position):
        """One status sample. now: a monotonic clock. Returns True when a change was timed."""
        with self._lock:
            live = self._live.get(printer)
            if tool is None and live:
                tool = live["tool"]      # no toolhead named in the middle of a change: the next sample tells
            ok = printing and tool in range(u1.TOOLHEADS) and isinstance(position, (list, tuple)) and len(position) >= 3 \
                and all(isinstance(v, (int, float)) and math.isfinite(v) for v in position[:3])
            if not ok:
                self.stop_monitor()
                return False
            if not self._monitoring(printer):
                return False
            data = self._now()
            reset = (data["printers"].get(printer) or {}).get("reset", 0)
            x, y, z = position[:3]
            if (not live or now - live["at"] > self.GAP_S or now < live["at"] or live["file"] != filename
                    or live["reset"] != reset):
                self._live[printer] = {"at": now, "file": filename, "z": z, "tool": tool,
                                       "lift": None, "tower": None, "reset": reset}
                return False
            live["at"] = now
            box = (data["boxes"].get(printer) or {}).get(filename)
            lifted = z > live["z"] + self.LIFT
            inside = bool(box) and box[0] - self.MARGIN <= x <= box[2] + self.MARGIN \
                and box[1] - self.MARGIN <= y <= box[3] + self.MARGIN
            timed = False
            if live["tower"] is not None and (lifted or not inside):
                visit = now - live["tower"]
                live["tower"] = None
                if visit <= self.LONGEST_S:
                    self._add(printer, "tower", visit, reset)
            if lifted:
                if live["lift"] is None:
                    live["lift"] = now
                return False
            if live["lift"] is not None:
                took = now - live["lift"]
                if tool != live["tool"] and took <= self.LONGEST_S:
                    self._add(printer, "swaps", took, reset)
                    timed = True
                    live["tower"] = now if inside else None      # only a timed change starts a tower visit
                live["lift"] = None
            elif tool != live["tool"]:
                live["tower"] = None      # a change between two samples: too quick to time, so its tower visit has no pair
            live["z"], live["tool"] = z, tool
            return timed

    def _add(self, printer, kind, value, reset=None):
        at = time.time()

        def change(data):
            entry = data["printers"].setdefault(printer, _entry())
            if at >= entry["reset"] and (reset is None or reset == entry["reset"]):
                entry[kind] = (entry[kind] + [round(value, 1)])[-self.KEEP:]
                entry["updated"] = int(at)
            _trim(data["printers"], self.PRINTERS)
        self._change(change)

    def summary(self, printer):
        """{count, median, mean, tower_count, tower_median, tower_mean, updated} for one printer."""
        with self._lock:
            entry = self._now()["printers"].get(printer) or _entry()
            swaps, tower = list(entry["swaps"]), list(entry["tower"])
            return {"count": len(swaps), "median": _median(swaps), "mean": _mean(swaps), "tower_count": len(tower),
                    "tower_median": _median(tower), "tower_mean": _mean(tower), "updated": entry["updated"] or None}

    def tower_seconds(self, printer):
        """(seconds at the tower per change, measured): the mean of at least MIN_SWAPS tower visits, each of which
        followed a timed change, else the default."""
        s = self.summary(printer)
        return (s["tower_mean"], True) if s["tower_count"] >= MIN_SWAPS else (TOWER_S, False)

    def swap_seconds(self, printer):
        s = self.summary(printer)
        return (s["mean"], True) if s["count"] >= MIN_SWAPS else (SWAP_S, False)

    def reset(self, printer):
        """Forget this printer's times and towers, in every window. False: not done, another window holds the file."""
        at = time.time()

        def change(data):
            data["printers"][printer] = {**_entry(), "reset": at}
            data["boxes"].pop(printer, None)
        with self._lock:
            if not self._change(change, keep=False):
                return False
            self._live.pop(printer, None)
            return True


def _entry():
    return {"swaps": [], "tower": [], "paired": True, "updated": 0, "reset": 0}


def _trim(kept, most):
    while len(kept) > most:
        kept.pop(next(iter(kept)))


def _mean(values):
    return round(sum(values) / len(values), 1) if values else None


def _median(values):
    s = sorted(values)
    n = len(s)
    return round((s[(n - 1) // 2] + s[n // 2]) / 2, 1) if n else None
