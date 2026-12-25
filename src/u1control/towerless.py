"""Prime tower cost, swap timing and in-part prime for the U1 (experimental, all off by default).

The method and the default numbers come from otisz22/u1-towerless (https://github.com/otisz22/u1-towerless,
MIT, Copyright (c) 2026 otisz22; see NOTICE.md): the tower's filament is read from the file, its time is tool changes
times a measured average, and a short prime inside the part replaces the tower's.

Nothing here talks to the printer, and only inpart_prime() returns changed G-code.
"""

import contextlib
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
PRIME_CAP = 8.0      # mm: never more in one place, whatever the setting says
PRIME_CURVE = ((0.0, 0.0), (30.0, 0.5), (120.0, 1.5), (300.0, 3.0))   # (idle seconds, mm)
HIDDEN = ("Sparse infill", "Internal solid infill", "Support")   # features no wall or skin shows
TOWER_TYPES = ("Prime tower", "Wipe tower")
WORD_RE = re.compile(r"([A-Z])([-+]?(?:\d+\.?\d*|\.\d+))")
TYPE_RE = re.compile(r"^;\s*(?:TYPE|FEATURE):\s*(.+?)\s*$")
TIME_RE = re.compile(r"(\d+)\s*([dhms])")
MOVES = ("G0 ", "G1 ", "G2 ", "G3 ")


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
    return None if value is None else gcode.split_list(value, numeric=True)[:1] in (["1"], ["true"])


def seconds(text):
    """'1h 2m 3s' as seconds, None when it says nothing."""
    parts = TIME_RE.findall(text or "")
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in parts) if parts else None


def _per_tool(cfg, key, tool, default):
    values = gcode.split_list(cfg.get(key), numeric=True)
    value = gcode._num(u1._at(values, tool)) or (gcode._num(values[0]) if values else None)
    return value or default


def grams(cfg, tool, mm):
    d = _per_tool(cfg, "filament_diameter", tool, 1.75)
    return mm * math.pi * d * d / 4 * _per_tool(cfg, "filament_density", tool, 1.24) / 1000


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
                if "E" in w:
                    at = w["E"]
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
                    b = box or (x, y, x, y)
                    box = (min(b[0], *xs), min(b[1], *ys), max(b[2], *xs), max(b[3], *ys))
        elif c == ";":
            m = TYPE_RE.match(line)
            if m:
                kind = m.group(1)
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


# ------------------------------------------------------------------------------------------------- in-part prime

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
    if any(l.startswith("M82") for l in lines if l[:1] == "M"):
        raise Refused("absolute_e")
    tools = gcode.used_tools(lines)
    if any(t >= u1.TOOLHEADS for t in tools):
        raise Refused("tools")
    if len(tools) < 2:
        raise Refused("single_tool")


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


def inpart_prime(lines, cfg, max_mm=3.0, version="0", swap_s=SWAP_S):
    """Feed a little extra filament after a tool change, inside the part, where infill or support hides it.
    Returns (lines, report); raises Refused and changes nothing when the file does not qualify.

    A prime goes only behind the change's own de-retraction, only when the first line drawn after it is one of HIDDEN,
    and never on a tool's first use (the start G-code primed it). Anything it does not recognise is left alone."""
    if any(l.startswith(MARK) for l in lines if l[:1] == ";"):
        raise Refused("processed")
    check_common(lines, cfg)
    out, start = [], None
    tool, kind, body = 0, "", False
    retracted, last_use, seen = {}, {}, set()
    clock, feed = 0.0, 1800.0
    x = y = z = 0.0
    pending = None        # after a change: {"at": index in out behind the de-retraction, "ok": it matched}
    added, primed = {}, 0
    skipped = {"visible": 0, "first": 0, "unknown": 0, "short": 0}
    for line in lines:
        out.append(line)
        c = line[:1]
        if c == "G":
            if not line.startswith(MOVES):
                continue
            w = words(line)
            feed = w.get("F", feed)
            nx, ny, nz, e = w.get("X", x), w.get("Y", y), w.get("Z", z), w.get("E", 0.0)
            moved = nx != x or ny != y
            clock += max(math.dist((x, y, z), (nx, ny, nz)), abs(e)) * 60 / max(feed, 1.0)
            x, y, z = nx, ny, nz
            if not e:
                continue
            if e < 0 or not moved:
                before = retracted.get(tool, 0.0)
                retracted[tool] = max(before - e, 0.0)
                if pending and e > 0:
                    pending = {"at": len(out), "feed": feed,
                               "ok": pending["at"] is None and abs(before - e) <= 0.25 and before > 0}
                continue
            if pending:
                primed_mm = 0.0
                if tool not in seen:
                    skipped["first"] += 1
                elif kind not in HIDDEN:
                    skipped["visible" if kind else "unknown"] += 1
                elif not pending["ok"]:
                    skipped["unknown"] += 1
                else:
                    primed_mm = round(prime_length(clock - last_use[tool], max_mm), 3)
                    if primed_mm < 0.01:
                        skipped["short"] += 1
                if primed_mm >= 0.01:
                    out.insert(pending["at"], "G1 E%s F%d%s" % (_fmt(primed_mm), PRIME_FEED, PRIME_TAG))
                    out.insert(pending["at"] + 1, "G1 F%s%s" % (_fmt(pending["feed"]), PRIME_TAG))
                    clock += primed_mm * 60 / PRIME_FEED
                    added[tool] = round(added.get(tool, 0.0) + primed_mm, 3)
                    primed += 1
                pending = None
            seen.add(tool)
            last_use[tool] = clock
        elif c == ";":
            m = TYPE_RE.match(line)
            if m:
                kind = m.group(1)
            elif not body and gcode.LAYER_RE.match(line):
                body, start = True, len(out) - 1
                retracted.clear()   # the start G-code purges in its own way; the first change is never primed
        elif c == "T":
            m = gcode.TOOL_RE.match(line)
            if m and int(m.group(1)) != tool:
                tool = int(m.group(1))
                if body:
                    clock += swap_s
                    pending = {"at": None, "ok": False}
    if start is None:
        raise Refused("structure", "LAYER_CHANGE")
    before, after = e_balance(lines), e_balance(out)
    plain = [l for l in out if not l.endswith(PRIME_TAG)]
    if plain != list(lines):
        raise Refused("verify", "lines")
    for t in set(before) | set(after):
        if abs(after.get(t, 0.0) - before.get(t, 0.0) - added.get(t, 0.0)) > 0.01:
            raise Refused("verify", "E")
    limit = min(max_mm, PRIME_CAP)
    if any(words(l).get("E", 0.0) > limit + 1e-6 for l in out if l.endswith(PRIME_TAG)):
        raise Refused("verify", "limit")
    report = {"primed": primed, "skipped": skipped, "added_mm": added, "e_before": before, "e_after": after,
              "infill_first": flag(cfg, "is_infill_first") is True}
    if not primed:
        return lines, report
    out.insert(start, "%s v%s in-part prime: %d of %d changes, at most %s mm" % (
        MARK, version, primed, primed + sum(skipped.values()), _fmt(limit)))
    return out, report


def _fmt(value, places=5):
    text = ("%.*f" % (places, value)).rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


# ---------------------------------------------------------------------------------------- swap times, as polled

class SwapStats:
    """Tool change times per printer, taken from the status samples the page's monitor already reads: this class never
    asks the printer for anything. A change is timed from the first sample with the nozzle lifted to the first one with
    it back down, a tower visit from there to the first sample outside the tower. With a sample every 2 s one value can
    be 2 s off either way; the mean over many changes is what counts."""

    KEEP, BOXES, PRINTERS = 200, 40, 20
    LIFT, GAP_S, LONGEST_S, MARGIN = 0.75, 5.0, 120.0, 1.0

    def __init__(self, path=None, log=lambda message: None):
        self.path, self.log = path, log
        self._lock = threading.RLock()
        self._live = {}      # printer -> the change being watched
        self._data = self._read()

    def _read(self):
        empty = {"printers": {}, "boxes": {}}
        if not self.path:
            return empty
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            for key, p in list(raw["printers"].items())[-self.PRINTERS:]:
                empty["printers"][str(key)] = {
                    "swaps": self._numbers(p.get("swaps")), "tower": self._numbers(p.get("tower")),
                    "updated": float(p.get("updated") or 0)}
            for name, box in list(raw["boxes"].items())[-self.BOXES:]:
                if isinstance(box, list) and len(self._numbers(box, -1000)) == 4:
                    empty["boxes"][str(name)] = self._numbers(box, -1000)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            self.log("swap times not read: %s" % e)
        return empty

    def _numbers(self, values, low=0):
        return [float(v) for v in values or () if isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) and v >= low][-self.KEEP:]

    def _save(self):
        if not self.path:
            return
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        try:
            with locks.exclusive(self.path + ".lock") as held:
                if not held:
                    return
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._data, f)
                locks.replace(tmp, self.path)
        except OSError as e:
            self.log("swap times not saved: %s" % e)
            with contextlib.suppress(OSError):
                os.remove(tmp)

    def remember_box(self, filename, box):
        """The tower of a file sent from Print Setup, so its visits can be told from the change itself."""
        with self._lock:
            boxes = self._data["boxes"]
            if boxes.get(filename) == box:
                return
            boxes.pop(filename, None)
            if box:
                boxes[filename] = [float(v) for v in box]
            while len(boxes) > self.BOXES:
                boxes.pop(next(iter(boxes)))
            self._save()

    def feed(self, printer, now, printing, filename, tool, position):
        """One status sample. now: a monotonic clock. Returns True when a change was timed."""
        with self._lock:
            live = self._live.get(printer)
            if tool is None and live:
                tool = live["tool"]      # no toolhead named in the middle of a change: the next sample tells
            ok = printing and tool in range(u1.TOOLHEADS) and isinstance(position, (list, tuple)) and len(position) >= 3 \
                and all(isinstance(v, (int, float)) and math.isfinite(v) for v in position[:3])
            if not ok:
                self._live.pop(printer, None)
                return False
            x, y, z = position[:3]
            if not live or now - live["at"] > self.GAP_S or now < live["at"] or live["file"] != filename:
                self._live[printer] = {"at": now, "file": filename, "z": z, "tool": tool, "lift": None, "tower": None}
                return False
            live["at"] = now
            box = self._data["boxes"].get(filename)
            lifted = z > live["z"] + self.LIFT
            inside = bool(box) and box[0] - self.MARGIN <= x <= box[2] + self.MARGIN \
                and box[1] - self.MARGIN <= y <= box[3] + self.MARGIN
            timed = False
            if live["tower"] is not None and (lifted or not inside):
                visit = now - live["tower"]
                live["tower"] = None
                if visit <= self.LONGEST_S:
                    self._add(printer, "tower", visit)
            if lifted:
                if live["lift"] is None:
                    live["lift"] = now
                return False
            if live["lift"] is not None:
                took = now - live["lift"]
                if tool != live["tool"] and took <= self.LONGEST_S:
                    self._add(printer, "swaps", took)
                    timed = True
                    live["tower"] = now if inside else None
                live["lift"] = None
            elif tool != live["tool"]:
                live["tower"] = now if inside else None   # a change between two samples: too quick to time
            live["z"], live["tool"] = z, tool
            return timed

    def _add(self, printer, kind, value):
        printers = self._data["printers"]
        entry = printers.setdefault(printer, {"swaps": [], "tower": [], "updated": 0})
        entry[kind] = (entry[kind] + [round(value, 1)])[-self.KEEP:]
        entry["updated"] = int(time.time())
        while len(printers) > self.PRINTERS:
            printers.pop(next(iter(printers)))
        self._save()

    def summary(self, printer):
        """{count, median, mean, tower_count, tower_median, tower_mean, updated} for one printer."""
        with self._lock:
            entry = self._data["printers"].get(printer) or {"swaps": [], "tower": [], "updated": 0}
            swaps, tower = list(entry["swaps"]), list(entry["tower"])
            return {"count": len(swaps), "median": _median(swaps), "mean": _mean(swaps), "tower_count": len(tower),
                    "tower_median": _median(tower), "tower_mean": _mean(tower), "updated": entry["updated"] or None}

    def tower_seconds(self, printer):
        """(seconds at the tower per change, measured): the mean of at least MIN_SWAPS timed changes with a tower
        visit, else the default."""
        s = self.summary(printer)
        enough = min(s["count"], s["tower_count"]) >= MIN_SWAPS
        return (s["tower_mean"], True) if enough else (TOWER_S, False)

    def swap_seconds(self, printer):
        s = self.summary(printer)
        return (s["mean"], True) if s["count"] >= MIN_SWAPS else (SWAP_S, False)

    def reset(self, printer):
        with self._lock:
            self._live.pop(printer, None)
            if self._data["printers"].pop(printer, None) is not None:
                self._save()


def _mean(values):
    return round(sum(values) / len(values), 1) if values else None


def _median(values):
    s = sorted(values)
    n = len(s)
    return round((s[(n - 1) // 2] + s[n // 2]) / 2, 1) if n else None
