"""Exported G-code reading and U1 post-processing.

Every transform is idempotent (safe to run twice on the same file) and leaves a
'; u1control:' marker so the result is auditable.
"""

import base64
import contextlib
import math
import os
import re
import stat
import threading

import locks
import u1
from i18n import tr

MARK = "; u1control:"
SETTING_RE = re.compile(r"^;\s*([A-Za-z0-9_\[\]() ]+?)\s*=\s*(.*?)\s*$")
TOOL_RE = re.compile(r"^\s*T(\d+)\s*(;.*)?$")
THUMB_RE = re.compile(r"^;\s*thumbnail(?:_PNG)? begin (\d+)x(\d+) (\d+)")
PRINT_START_RE = re.compile(r"^\s*PRINT_START\b", re.I)
PURIFIER_RE = re.compile(r"^\s*SET_PURIFIER_MODE\b", re.I)
CHAMBER_WAIT_RE = re.compile(r"^\s*WAIT_CHAMBER_TEMP\b", re.I)
BED_WAIT_RE = re.compile(r"^\s*M190\b", re.I)
MESH_RE = re.compile(r"^\s*BED_MESH_CALIBRATE\b(.*)$", re.I)
PROBING_RE = re.compile(r"^\s*(G28\b[^;]*\bZ|G28\s*(;.*)?$|DETECT_BED_PLATE\b|BED_MESH_CALIBRATE\b)", re.I)   # bare G28 homes Z too
WHOLE_MESH = "BED_MESH_CALIBRATE PROBE_COUNT=11,11"   # Snapmaker Orca's U1 line
CHAMBER_WAIT = "WAIT_CHAMBER_TEMP TIMEOUT=180"
MAX_SCHEDULE_S = 72 * 3600
SCHEDULE_CHUNK_MS = 5000   # short dwells: a cancel is taken between two of them
SCHEDULE_BEGIN = MARK + " schedule begin"
SCHEDULE_END = MARK + " schedule end"


def read(path, digest=None):
    """(lines, newline). A line ends where the printer ends it, at every LF, so mixed endings hide no command behind a
    comment; write() gives the whole file one ending. A CR without LF stays in its line (towerless.body_span refuses it)."""
    with open(path, "rb") as f:
        raw = f.read()
    if digest is not None:   # before normalizing mixed line endings
        digest.update(raw)
    text = raw.decode("utf-8", "surrogateescape")
    del raw
    newline = "\r\n" if "\r\n" in text[:65536] else "\n"
    return text.replace("\r\n", "\n").split("\n"), newline


def write(path, lines, newline):
    """Write beside the file, then swap it in: a failure halfway never leaves a cut-off G-code behind. The temp
    name is this process's and thread's own (two windows may work on the same file); the file keeps its mode."""
    tmp = "%s.u1control.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(newline.join(lines))
        with contextlib.suppress(OSError):   # a new file keeps the usual mode
            os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        locks.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def settings(lines):
    """Orca's '; key = value' config block (at the end of the file) as a dict."""
    out = {}
    for line in reversed(lines[-6000:]):
        m = SETTING_RE.match(line)
        if m:
            out.setdefault(m.group(1), m.group(2))
    for line in lines[:400]:  # header block: estimated time, filament totals
        m = SETTING_RE.match(line)
        if m:
            out.setdefault(m.group(1), m.group(2))
    return out


def split_list(value, numeric=False):
    """';'-separated list. Numeric fields (weights, softening) may use ',' instead; names never do."""
    if value is None:
        return []
    value = value.strip().strip('"')
    sep = "," if numeric and ";" not in value else ";"
    return [v.strip().strip('"') for v in value.split(sep)] if value else []


def is_u1(cfg):
    text = " ".join(cfg.get(k, "") for k in ("printer_model", "printer_settings_id", "inherits"))
    return bool(re.search(r"snapmaker\s*u1|\bu1\b", text, re.I))


def used_tools(lines):
    """Filament indices the print uses, in first-use order."""
    seen = []
    for line in lines:
        m = line[:1] in "T \t" and TOOL_RE.match(line)   # the prefix test skips the millions of moves cheaply
        if m:
            t = int(m.group(1))
            if t not in seen and t < u1.MAX_FILAMENTS:
                seen.append(t)
    return seen


def sliced_nozzles(cfg):
    """[nozzle type per filament] the slice was made for ('standard', 'high_flow', '' unknown): each filament's
    extruder (filament_map, 1-based; the filament's own index when absent) and that extruder's nozzle_volume_type."""
    kinds = [u1.norm_nozzle(v) for v in split_list(cfg.get("nozzle_volume_type"), numeric=True)]
    fmap = split_list(cfg.get("filament_map"), numeric=True)
    return [u1._at(kinds, _extruder(fmap, i), "") for i in range(u1.MAX_FILAMENTS)]


def _extruder(fmap, i):
    """Filament i's extruder (0-based) as sliced: filament_map (1-based), else the filament's own index."""
    e = u1._at(fmap, i)
    return int(e) - 1 if str(e or "").isdigit() and 1 <= int(e) <= u1.TOOLHEADS else i


def sliced_diameters(cfg):
    """[nozzle mm per filament] the slice was made for, None unknown. OrcaSlicer lists nozzle_diameter per extruder
    (a filament's: filament_map); a list longer than the U1's extruders is one per filament (FOrcaSlicer)."""
    dia = [_num(v) or None for v in split_list(cfg.get("nozzle_diameter"), numeric=True)]
    # ponytail: a per-filament list of 4 or fewer entries with a filament_map is read per extruder
    fmap = [] if len(dia) > u1.TOOLHEADS else split_list(cfg.get("filament_map"), numeric=True)
    uniform = dia[0] if dia and len(set(dia)) == 1 else None
    return [u1._at(dia, _extruder(fmap, i)) or uniform for i in range(u1.MAX_FILAMENTS)]


HEADER_FILAMENTS_RE = re.compile(r"^;\s*filament:\s*(\d+(?:\s*,\s*\d+)*)\s*$")


class VirtualTool(ValueError):
    """The G-code selects a mixed (virtual) filament: the U1 has no toolhead for it and none is picked for it."""


def mixed_slots(cfg):
    """{0-based filament index} OrcaSlicer flags in filament_is_mixed ('0,0,0,0,1,1'): the virtual slots of a mixed
    colour, resolved at slicing into physical filaments. Empty without the key; a missing flag is physical."""
    flags = split_list(cfg.get("filament_is_mixed"), numeric=True)
    return {i for i, flag in enumerate(flags) if flag.lower() in ("1", "true")}


def header_filaments(lines):
    """[0-based filament index] of '; filament: 1,3,4' (1-based), the physical filaments to load that OrcaSlicer writes in
    the header; [] without it."""
    for line in lines[:8000]:
        if line[:1] == ";":
            m = HEADER_FILAMENTS_RE.match(line)
            if m:
                return [int(n) - 1 for n in m.group(1).split(",") if int(n) >= 1]
            if line.startswith("; HEADER_BLOCK_END"):
                break
    return []


def filaments(lines, cfg):
    """[{index, type, colour, softening, weight, name, nozzle}] for the filaments the print uses. A mixed colour's
    virtual slots are never among them (they come after the physical ones and the file prints their physical
    components); a T command that selects one raises VirtualTool: no head is picked for it. Without T commands the
    header's '; filament:' list, else the first physical filaments, stand in. The weight is by the filament's own
    index, never by position in the used list."""
    types = split_list(cfg.get("filament_type"))
    colours = split_list(cfg.get("filament_colour"))
    soft = split_list(cfg.get("temperature_vitrification"), numeric=True)
    weights = split_list(cfg.get("filament used [g]") or cfg.get("filament_used_g"), numeric=True)
    names = split_list(cfg.get("filament_settings_id"))
    virtual = mixed_slots(cfg)
    used = used_tools(lines)
    if virtual.intersection(used):
        raise VirtualTool(tr("the G-code selects the mixed (virtual) filament %s, which no U1 toolhead holds; slice it "
                             "again so OrcaSlicer resolves it to its physical filaments")
                          % ", ".join(str(t + 1) for t in used if t in virtual))
    if not used:
        header = header_filaments(lines) if virtual else []
        used = header if header and not virtual.intersection(header) else \
            [i for i in range(len(types)) if i not in virtual][:u1.TOOLHEADS] or ([] if virtual else [0])
    nozzles = sliced_nozzles(cfg)
    out = []
    for i in used:
        out.append({
            "index": i,
            "type": u1._at(types, i, "PLA"),
            "colour": u1.norm_colour(u1._at(colours, i)),
            "softening": _num(u1._at(soft, i)),
            "weight": _num(u1._at(weights, i)),
            "name": u1._at(names, i, ""),
            "nozzle": u1._at(nozzles, i, ""),
        })
    return out


def _num(value):
    """A weight or temperature from the slicer's settings: a finite number >= 0, else None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v >= 0 else None


def thumbnail(lines):
    """Largest embedded PNG preview, base64 (None if absent)."""
    best, best_area, cur, area = None, 0, None, 0
    for line in lines[:8000]:
        m = THUMB_RE.match(line)
        if m:
            cur, area = [], int(m.group(1)) * int(m.group(2))
            continue
        if cur is not None:
            if re.match(r"^;\s*thumbnail(?:_PNG)? end", line):
                if area > best_area and _valid_base64("".join(cur)):   # an empty or broken one never hides another
                    best, best_area = "".join(cur), area
                cur = None
            else:
                cur.append(line.lstrip("; ").strip())
    return best


def _valid_base64(text):
    try:
        return bool(text) and bool(base64.b64decode(text, validate=True))
    except ValueError:
        return False


def summary(lines, cfg):
    return {
        "time": cfg.get("estimated printing time (normal mode)") or cfg.get("total estimated time", ""),
        "weight": cfg.get("total filament weight [g]") or cfg.get("total filament used [g]", ""),
        "layers": cfg.get("total layer number") or cfg.get("total_layer_count", ""),
        "printer": cfg.get("printer_settings_id", ""),
        "process": cfg.get("print_settings_id", ""),
        "plate": cfg.get("curr_bed_type", ""),
    }


# --------------------------------------------------------------------- transforms

def _head_end(lines):
    """The index of the first layer line (len(lines) without one): the start G-code is before it."""
    return next((i for i, l in enumerate(lines) if l[:1] != "G" and LAYER_RE.match(l)), len(lines))


def _start_index(lines):
    for i, line in enumerate(lines):
        if PRINT_START_RE.match(line):
            return i
    return None


LAYER_RE = re.compile(r"^\s*;\s*(CHANGE_LAYER|LAYER_CHANGE)\s*$")
WAS_RE = re.compile(r"\(was: (.*)\)$")


def ensure_purifier(lines, mode, fans=None):
    """Make the start G-code's top-cover purifier line match mode ('auto' resolved by caller; 'off' leaves
    the file as sliced). The profile's first SET_PURIFIER_MODE before the first layer (upstream 2.5's U1
    profile has one in its start G-code) is replaced by ours, with a '; u1control: purifier <mode> (was: ...)'
    marker; without one ours goes after PRINT_START. Re-running first restores what the marker recorded.
    fans: {"exhaust_fan"/"inner_fan": percent} sets the mode's fan speed (u1.purifier_command)."""
    marker = MARK + " purifier"
    out, ours_next, was = [], False, None
    for line in (lines if any(l.startswith(marker) for l in lines[:_head_end(lines)]) else ()):
        # undo an earlier run (its marker is in the start G-code) so the result only depends on the file and mode
        if line.startswith(marker):
            m = WAS_RE.search(line)
            ours_next, was = True, m.group(1) if m else None
            continue
        if ours_next:
            ours_next = False
            if PURIFIER_RE.match(line):
                if was:
                    out.append(was)
                continue
        out.append(line)
    out = out or lines
    if mode == "off" or mode not in u1.PURIFIER:
        return out
    cmd = u1.purifier_command(mode, fans)
    limit = next((i for i, l in enumerate(out) if LAYER_RE.match(l)), len(out))
    first = next((i for i in range(limit) if PURIFIER_RE.match(out[i])), None)
    if first is not None:
        return out[:first] + ["%s purifier %s (was: %s)" % (MARK, mode, out[first].strip()), cmd] + out[first + 1:]
    i = _start_index(out)
    if i is None:
        return out
    return out[:i + 1] + [MARK + " purifier " + mode, cmd] + out[i + 1:]


def ensure_chamber_wait(lines):
    if any(CHAMBER_WAIT_RE.match(l) for l in lines):
        return lines
    for i in range(_head_end(lines)):   # the start G-code's bed wait, never one in the print or the end G-code
        if BED_WAIT_RE.match(lines[i]):
            return lines[:i + 1] + [MARK + " chamber wait", CHAMBER_WAIT] + lines[i + 1:]
    return lines


def whole_bed_mesh(lines):
    """Replace adaptive mesh lines with Snapmaker Orca's whole-bed 11x11 probe, keeping Z_OFFSET.
    The U1 saves every probed mesh as 'default', so a small adaptive patch would be reused by
    the next print that skips leveling."""
    out = lines
    for i in reversed([i for i, l in enumerate(lines) if l[:1] in "Bb \t" and MESH_RE.match(l)]):
        m = MESH_RE.match(lines[i])
        if "mesh_min" in m.group(1).lower():
            z = re.search(r"\bZ_OFFSET=(-?[\d.]+)", m.group(1), re.I)
            out = out if out is not lines else list(lines)
            out[i:i + 1] = [MARK + " whole-bed mesh (was: %s)" % lines[i].strip(),
                            WHOLE_MESH + (" Z_OFFSET=%s" % z.group(1) if z else "")]
    return out


SEQUENCE_RE = re.compile(r"^;\s*print_sequence\s*=?\s*(.*?)\s*$")
MAX_HEIGHT_RE = re.compile(r"^;\s*max_print_height\s*=?\s*(\d*\.?\d+)")
TOOL_CHANGE_RE = re.compile(r"^;\s*Change Tool\d+\s*->")
LIFT_RE = re.compile(r"^G1 Z(\d*\.?\d+) F600\s*$")


def _print_facts(lines, cfg=None):
    """(print_sequence is 'by object', max_print_height or None) from the '; key = value' comments anywhere in the file.
    A print by layer per cfg (settings(lines): the config block, last in the file) needs no height and no second read
    of a file with millions of lines."""
    if cfg and cfg.get("print_sequence") not in (None, "by object", "by_object"):
        return False, None
    by_object, max_height = False, None
    for line in lines:
        m = SEQUENCE_RE.match(line)
        if m:
            by_object = m.group(1) in ("by object", "by_object")
        m = MAX_HEIGHT_RE.match(line)
        if m:
            max_height = float(m.group(1))
    return by_object, max_height


def by_object_toolchange_lift(lines, cfg=None):
    """Snapmaker Orca fix #958 (head crashes in print-by-object): upstream 2.5's U1 change-filament
    G-code lifts *relatively* by an absolute target. Rewrite those lifts as absolute moves, and use
    max_print_height when the profile fell back to the 1.5 mm hop. Only the G91 / G1 Z.. F600 / G90
    triple that directly follows a tool-change comment block (before the next T command) is touched."""
    by_object, max_height = _print_facts(lines, cfg)
    if not by_object:
        return lines
    out, i, n, in_block = [], 0, len(lines), False
    while i < n:
        line = lines[i]
        text = line.strip()
        if TOOL_CHANGE_RE.match(line):
            in_block = True
        elif TOOL_RE.match(line) or (text and not text.startswith(";") and text != "G91"):
            in_block = False   # next tool change, or any other command: the block is over
        if in_block and text == "G91" and i + 2 < n and lines[i + 2].strip() == "G90" and LIFT_RE.match(lines[i + 1].strip()):
            z = float(LIFT_RE.match(lines[i + 1].strip()).group(1))
            if z <= 1.5:
                if not max_height:   # the 1.5 mm hop with no height to lift to: as absolute Z it would dive into the print
                    out.append(line)
                    i += 1
                    in_block = False
                    continue
                z = max_height
            out += [MARK + " absolute tool-change lift (Snapmaker Orca #958)", "G90", "G1 Z%g F600" % z]
            i += 3
            in_block = False
            continue
        if in_block and text == "G91":
            in_block = False   # a G91 that is not the lift triple
        out.append(line)
        i += 1
    return out


def real_total_layers(lines, cfg=None):
    """Snapmaker Orca writes the real layer count into SET_PRINT_STATS_INFO TOTAL_LAYER=;
    upstream writes a pre-export estimate, so the touchscreen's layer counter can overshoot.
    Print-by-object restarts the layer count per object, so it is left alone there."""
    if _print_facts(lines, cfg)[0]:
        return lines
    count = sum(1 for l in lines if l[:1] != "G" and LAYER_RE.match(l))
    if not count:
        return lines
    rx = re.compile(r"^(\s*SET_PRINT_STATS_INFO\b.*\bTOTAL_LAYER=)(\d+)", re.I)
    return [rx.sub(lambda m: m.group(1) + str(count), l) if "=" in l else l for l in lines]


def fan_off_while_probing(lines):
    """Part fan off before Z homing / plate detect / mesh (as Snapmaker Orca's start G-code)."""
    start = _start_index(lines)
    if start is None:
        return lines
    out = lines
    for i in reversed([i for i, l in enumerate(lines[start + 1:], start + 1)   # the prefix test skips the moves
                       if (l[:1] in "DdBb \t" or l[:3] in ("G28", "g28")) and PROBING_RE.match(l)]):
        if not lines[i - 1].strip().upper().startswith("M107"):
            out = out if out is not lines else list(lines)
            out.insert(i, "M107 " + MARK + " fan off while probing")
    return out


def recolour_metadata(lines, mapping, heads):
    """Rewrite '; filament_colour = ...' so the printer's file list shows the assigned heads' colours."""
    out = list(lines)
    for i in [i for i, l in enumerate(lines) if "filament_colour" in l]:
        m = SETTING_RE.match(lines[i])
        if m and m.group(1) == "filament_colour":
            colours = split_list(m.group(2))
            for fi, t in mapping.items():
                c = heads[t].get("colour") if 0 <= t < len(heads) and heads[t].get("loaded") else None
                if c and fi < len(colours):
                    colours[fi] = c
            out[i] = "; filament_colour = " + ";".join(colours)
    return out


PA_TAG = "  " + MARK + " spool pressure advance"   # ends the start block's lines and, with "(was V)", a moved default
PA_NUM = r"\d+(?:\.\d+)?(?:e[+-]?\d+)?"            # C++'s setprecision(4): 0.02, 0.0305, 1e-05
PA_ORCA = "; Override pressure advance value"
PA_DEFAULT_RE = re.compile(rf"SET_PRESSURE_ADVANCE ADVANCE=({PA_NUM}){PA_ORCA}")   # no EXTRUDER=: the active one
PA_MOVED_RE = re.compile(rf"SET_PRESSURE_ADVANCE ADVANCE={PA_NUM}{PA_ORCA}{PA_TAG} \(was ({PA_NUM})\)")
PA_USER_RE = re.compile(rf"SET_PRESSURE_ADVANCE\s[^\\;]*?\bADVANCE=({PA_NUM})", re.IGNORECASE)
PA_HEATED_RE = re.compile(r"M109 S\d+(?:\.\d+)? T(\d+) ; set nozzle temperature and wait for it to be reached")   # GCodeWriter
PA_OBJECT_RE = re.compile(r"; printing object .* id:\d+ copy \d+")


def _without_pa_edits(lines):
    """The lines as the slicer wrote them: the start block gone, each moved default back (from the number its tag
    keeps: the line is rebuilt from a fixed template, never from the comment's text)."""
    if any(l.endswith(PA_TAG) for l in lines):   # an earlier run's lines go first: the result depends on the choice only
        lines = [l for l in lines if not l.endswith(PA_TAG)]
    out = lines
    for i, l in enumerate(lines):
        m = l.startswith("SET_PRESSURE_ADVANCE ADVANCE=") and PA_MOVED_RE.fullmatch(l)
        if m:
            out = out if out is not lines else list(lines)
            out[i] = f"SET_PRESSURE_ADVANCE ADVANCE={m.group(1)}{PA_ORCA}"
    return out


def _generated_pa_defaults(lines, at, cfg):
    """[(index, tool, value)] the bare override lines after line `at` with positive proof that OrcaSlicer wrote them as the
    fixed per-filament default. The same command (value and comment) is also written by adaptive PA, the PA tower and by hand,
    so the text alone proves nothing. Each line needs all of:
    - the slicer's own placement (observed in 2.5.4 exports): the line right after the writer's `M109 S.. Tn ; set nozzle
      temperature and wait for it to be reached` for the active tool n (a tool change), or a blank line before it and
      the `; printing object .. id:.. copy ..` label right after it (the object's start on a layer);
    - the config: PA on for that tool, adaptive_pressure_advance present and 0 for it, and this very value as its
      pressure_advance (the "adaptive PA absent" and "PA unknown" cases stay);
    - the tool prints this one value in the whole file (a calibration varies it, even where a point equals the default);
    - outside a `; CUSTOM_GCODE` / `; MANUAL_TOOL_CHANGE` section (until the next layer or non-custom `;TYPE:`), and no
      user G-code in the metadata carries a PA command of that value.
    Limit: a hand-written line with the very same text in the very same place (typed right after that M109 comment, or
    between a blank line and an object label) cannot be told from the slicer's by anything in the file; it is moved too."""
    enable, adaptive, default = (split_list(cfg.get(k), numeric=True) for k in
                                 ("enable_pressure_advance", "adaptive_pressure_advance", "pressure_advance"))
    user = {float(v) for k, text in cfg.items() if k.lower().endswith("gcode") for v in PA_USER_RE.findall(text)}
    values, found = {}, []
    tool, manual = None, False
    for i, l in enumerate(lines):
        c = l[:1]
        if c == "G":   # moves: the cheap test first
            continue
        if c == ";":
            text = l[1:].strip()
            if text.startswith(("CUSTOM_GCODE", "MANUAL_TOOL_CHANGE")):
                manual = True
            elif text.startswith(("LAYER_CHANGE", "CHANGE_LAYER")) or (text.startswith(("TYPE:", "FEATURE:")) and "Custom" not in text):
                manual = False
            continue
        m = TOOL_RE.match(l) if c in "T \t" else None
        if m:
            tool = int(m.group(1))   # a T inside a custom section does not end it
        elif c == "S" and tool is not None and (m := PA_DEFAULT_RE.fullmatch(l)):
            values.setdefault(tool, set()).add(float(m.group(1)))
            heated = PA_HEATED_RE.fullmatch(lines[i - 1]) if i else None
            labelled = i and not lines[i - 1] and i + 1 < len(lines) and PA_OBJECT_RE.fullmatch(lines[i + 1])
            if not manual and ((heated and int(heated.group(1)) == tool) or labelled):
                found.append((i, tool, m.group(1)))
    out = []
    for i, t, v in found:
        want = _num(u1._at(default, t))
        if i > at and len(values[t]) == 1 and float(v) not in user and want is not None and u1._at(enable, t) == "1" \
                and u1._at(adaptive, t) == "0" and float(v) == float(f"{want:.4g}"):
            out.append((i, t, v))
    return out


def stored_pressure_advance(lines, values, mapping=None, cfg=None):
    """values {head: PA}: SET_PRESSURE_ADVANCE for those heads right after PRINT_START, so the start sequence
    (flow calibration included) can't overwrite it. Unchanged without a PRINT_START line.
    With mapping {tool: head} the chosen PA also takes the place of the slicer's fixed per-tool default
    (_generated_pa_defaults: only what is proven generated), so the slicer's own lines after every tool change do not
    overwrite it. cfg: settings(lines), when the caller has it. A rewritten line keeps its original value in its tag, and
    each call starts from the lines as sliced: another choice, another map or none gives the same file as a first run."""
    lines = _without_pa_edits(lines)
    at = _start_index(lines)
    if at is None or not values:
        return lines
    pa = {int(t): float(v) for t, v in values.items()}
    heads = {int(k): int(h) for k, h in (mapping or {}).items()}
    moved = {}
    for i, t, was in _generated_pa_defaults(lines, at, settings(lines) if cfg is None else cfg) if heads else ():
        head = heads.get(t)
        if head in pa and float(f"{pa[head]:.4f}") != float(was):
            moved[i] = f"SET_PRESSURE_ADVANCE ADVANCE={pa[head]:.4f}{PA_ORCA}{PA_TAG} (was {was})"
    added = [u1.pa_command(t, v) + PA_TAG
             for t, v in sorted(values.items())]
    lines = [moved.get(i, l) for i, l in enumerate(lines)] if moved else lines
    return lines[:at + 1] + added + lines[at + 1:]


def _first_command(lines):
    return next((i for i, l in enumerate(lines) if l.strip() and not l.lstrip().startswith(";")), len(lines))


def _schedule_span(lines):
    """(begin, end) slice of the scheduled wait, else None. It is only looked for above the first command."""
    for i in range(_first_command(lines)):
        if lines[i].startswith(SCHEDULE_BEGIN):
            end = next((j for j in range(i + 1, len(lines)) if lines[j] == SCHEDULE_END), None)
            return None if end is None else (i, end + 1)
    return None


def has_schedule(lines):
    return _schedule_span(lines) is not None


def apply_schedule(lines, delay_s, label=""):
    """Make the file itself wait delay_s before it does anything, so no computer has to stay on: turn off any
    active heaters first, then dwells and a countdown on the printer's screen before the first command, so nothing
    heats or homes until the wait is over. An earlier wait is removed first; delay_s <= 0 only removes it.
    ValueError above MAX_SCHEDULE_S."""
    span = _schedule_span(lines)
    if span:
        lines = lines[:span[0]] + lines[span[1]:]
    if delay_s <= 0:
        return lines
    if delay_s > MAX_SCHEDULE_S:
        raise ValueError("a scheduled start waits at most %d hours" % (MAX_SCHEDULE_S // 3600))
    total = int(delay_s * 1000)
    wait = [" ".join([SCHEDULE_BEGIN, *label.split()]),
            "M140 S0", *("M104 T%d S0" % t for t in range(u1.TOOLHEADS))]
    for done in range(0, total, SCHEDULE_CHUNK_MS):
        if done % 60000 == 0:
            wait.append("M117 Scheduled: %dh %dm left" % divmod(-((done - total) // 60000), 60))
        wait.append("G4 P%d" % min(SCHEDULE_CHUNK_MS, total - done))
    wait += ["M117", SCHEDULE_END]
    at = _first_command(lines)
    return lines[:at] + wait + lines[at:]


def tag_slicer(lines, version):
    """Header comment identifying the post-processor."""
    if any(l.startswith(MARK + " version") for l in lines[:50]):
        return lines
    return [MARK + " version %s" % version] + lines


def process(lines, cfg, options, mapping=None, heads=None, version="0"):
    """Apply the enabled transforms. options: dict of booleans plus 'purifier' mode and, optionally, the
    top-cover fan speeds ("exhaust_fan", "inner_fan": percent)."""
    used = filaments(lines, cfg)
    mode = options.get("purifier", "auto")
    if mode == "auto":
        mode = u1.purifier_mode(used)
    fans = u1.clean_prefs({k: options.get(k) for k in u1.COVER_FANS})
    lines = ensure_purifier(lines, mode, fans)
    if mode in u1.PURIFIER and u1.purifier_command(mode, fans) not in lines:
        mode = "off"   # nowhere to put it (no PRINT_START): report what actually happened
    if options.get("chamber_wait", True):
        lines = ensure_chamber_wait(lines)
    if options.get("whole_bed_mesh", True):
        lines = whole_bed_mesh(lines)
    if options.get("by_object_lift_fix", True):
        lines = by_object_toolchange_lift(lines, cfg)
    if options.get("real_total_layers", True):
        lines = real_total_layers(lines, cfg)
    if options.get("fan_off_probing", True):
        lines = fan_off_while_probing(lines)
    if mapping and heads and options.get("recolour_metadata", True):
        lines = recolour_metadata(lines, mapping, heads)
    return tag_slicer(lines, version), mode
