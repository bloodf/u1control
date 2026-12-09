"""Opt-in multiACE return-only preflight (head & multi mode); local engine first with remote API fallback.

Supports configurable slot selection (auto / on_mismatch / manual modal picker with plan switcher,
colour swatches, loaded-head indicator, and non-blocking warnings) and colour matching tolerance
(exact / near / material).
"""
import copy
import json
import os
import queue
import re
import sys
import threading
import time
import types
import urllib.parse

import filmatch
import gcode
import locks

from i18n import tr
from moonraker import PrinterError, UploadCancelled

MAX_FILE = 110 * 1024 * 1024
MAX_RESULT = 128 * 1024 * 1024
DEADLINE = 240.0
PICKER_TIMEOUT = 15 * 60.0
PICKER_SHOW_WAIT = 60.0   # the picker window must show by then (OrcaSlicer's UI thread can be blocked)
NEAR_DELTA_E = 25.0
API = "/multiace/api"
PROCESSED_MARKER = b"; multiACE processed:"
ENGINE_MODULES = (
    ("swap_cost", "swap_cost"),
    ("post_process_virtual_toolheads", "postprocess"),
    ("preflight_core", "core"),
)
PLAN_LABELS = {
    "loadout": "As loaded",
    "optimize": "Optimize",
    "layer": "Layer",
    "color": "Color",
    "slicer": "Slicer",
}
COMPAT = "multiACE 1.94 or newer with the return-only preflight API is required; nothing was started"
INVALID = "multiACE returned an incomplete or unsafe preflight answer; nothing was started"
CHANGED = "multiACE's slots, wiring or nozzles changed; run print setup again; nothing was started"
MISMATCH = "multiACE has no matching spool for every filament under the current tolerance; use manual selection or multiACE Preflight"
FAILED = "multiACE preflight failed: %s; nothing was started"
NOZZLE = "Filament %d → T%d: sliced for a %s mm nozzle, %s mm fitted"
LAN_ONLY = "Not available through Snapmaker Cloud: connect to the U1 on your network for this."   # as cloudlink's
LOCAL = "multiACE preflight cannot apply U1 Control's stored pressure advance or custom G-code changes"
BRIDGE_TIMEOUT = "timeout (an upload from OrcaSlicer waits at most 4 minutes, spool picking included)"
PICK_CANCELLED = "spool picking was cancelled; nothing was started"
PICK_TIMEOUT = "the spools weren't picked in time; nothing was started"
PICK_NOT_SHOWN = "the multiACE spool picker didn't open (OrcaSlicer was busy); nothing was started"
TEXT = {"title": "multiACE preflight", "enable": "Prepare multiACE jobs automatically (experimental)",
        "help": "Off by default. Supports head and multi modes. Requires multiACE 1.94+ with the return-only API.",
        "note": "Print prepares then starts; Send only stores the prepared file. Runs multiACE's own engine in U1 Control "
                "when the printer offers it, else multiACE prepares it. No U1 Control G-code edits are applied. Spool "
                "selection and colour tolerance are in Expert mode."}


class _LocalUnavailable(Exception):
    """Local preflight engine is not offered or could not run; fall back to remote API."""


class _MismatchError(PrinterError):
    """Raised when automatic matching fails under the active tolerance."""


class PickCancelled(UploadCancelled):
    """The user cancelled or closed the spool picker (not a timeout or a hang-up)."""


SELECT_MODES = ("auto", "on_mismatch", "manual")
TOLERANCES = ("exact", "near", "material")
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def enabled(options, view):
    return options.get("multiace_preflight") is True and (view.get("ace") or {}).get("mode") in ("head", "multi")


def check_options(options, choice=None):
    """The prepared file is multiACE's output: U1 Control's G-code edits (stored pressure advance, top cover mode, fan
    speeds) can't go into it, so a job that asks for them is refused rather than printed without them."""
    if options.get("stored_pa") or (choice or {}).get("pa") or options.get("purifier", "auto") != "auto" \
            or (choice or {}).get("purifier", "auto") != "auto" \
            or any((choice or {}).get("prefs", {}).get(k, 60) != 60 for k in ("exhaust_fan", "inner_fan")):
        raise PrinterError(tr(LOCAL))


def reset_map_script():
    """Reset any stale Klipper extruder remapping to 1:1 so multiACE-rewritten T0..T3 hit the intended heads."""
    return "\n".join("SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=%d MAP_EXTRUDER=%d" % (t, t) for t in range(4))


def refuse_staged_reprint(path):
    if re.search(r"-u1ma-[a-f0-9]{16}\.gcode$", path):
        raise PrinterError(tr(CHANGED))


def _check(cancelled, end):
    if cancelled and cancelled():
        raise UploadCancelled()
    if time.monotonic() >= end:
        raise PrinterError(tr(FAILED) % "timeout")


def _origin(client):
    """The printer web server origin for multiACE (dropping Moonraker's :7125 port if configured)."""
    if not getattr(client, "candidates", None):   # Snapmaker Cloud: no address on the network to reach multiACE at
        raise PrinterError(tr(LAN_ONLY))
    raw = str(client.candidates[0] or "").strip()
    parts = urllib.parse.urlsplit(raw if "://" in raw else "http://" + raw)
    host = parts.hostname or ""
    if not host:
        return raw
    if ":" in host:
        host = "[%s]" % host
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host if port in (None, 80, 7125) else "%s:%d" % (host, port)
    scheme = parts.scheme if parts.scheme in ("http", "https") else "http"
    return "%s://%s%s" % (scheme, netloc, parts.path.rstrip("/"))   # a reverse proxy's path prefix stays


def _json(client, method, path, end, cancelled, body=None, headers=None):
    _check(cancelled, end)
    if body is not None and headers is None:
        body, headers = json.dumps(body).encode(), {"Content-Type": "application/json"}
    try:
        data, _ = client.raw(method, path, body, headers, timeout=min(30, max(0.1, end - time.monotonic())),
                             base=_origin(client), limit=4 * 1024 * 1024, key=False)
        result = json.loads(data)
    except (OSError, ValueError) as e:
        raise PrinterError(tr(FAILED) % type(e).__name__) from e
    if not isinstance(result, dict):
        raise PrinterError(tr(INVALID))
    return result


def _resolve(schema, doc):
    for _ in range(8):
        if not isinstance(schema, dict):
            return {}
        ref = schema.get("$ref")
        if ref is None:
            return schema
        if not isinstance(ref, str) or not re.fullmatch(r"#/components/schemas/[A-Za-z0-9_]+", ref):
            return {}
        schema = doc.get("components", {}).get("schemas", {}).get(ref.rsplit("/", 1)[-1])
    return {}


def _string(schema, doc, value):
    spec = _resolve(schema, doc)
    return spec.get("type") == "string" and not any(k in spec for k in ("allOf", "anyOf", "oneOf", "const")) \
        and ("enum" not in spec or value in spec["enum"])


def _assignment(schema, doc):
    spec = _resolve(schema, doc)
    if "anyOf" in spec:
        parts = [_resolve(p, doc) for p in spec["anyOf"]]
        if len(parts) != 2 or sum(p.get("type") == "null" for p in parts) != 1:
            return False
        spec = next(p for p in parts if p.get("type") != "null")
    return spec.get("type") == "object" and not any(k in spec for k in ("allOf", "anyOf", "oneOf", "const")) \
        and _string(spec.get("additionalProperties"), doc, "slot-0-0")


def _compat(client, end, cancelled, mode="head"):
    version = _json(client, "GET", API + "/version", end, cancelled).get("web")
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?(?:-pre)?(?:\+[0-9a-f]{7,40})?", version or "") if isinstance(version, str) else None
    if not match or (int(match[1]), int(match[2])) < (1, 94):
        raise PrinterError(tr(COMPAT))
    doc = _json(client, "GET", "/multiace/openapi.json", end, cancelled)
    paths = doc.get("paths") or {}
    try:
        post = paths["/api/preflight/print"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        props = _resolve(post, doc).get("properties") or {}
        supported = _string(props.get("deliver"), doc, "return") and _string(props.get("mode"), doc, mode)
        if mode == "head":
            supported = supported and _string(props.get("head_plan"), doc, "loadout")
            supported = supported and _assignment(props.get("head_assignment"), doc)
        else:   # an API that ignores remap would print every filament from the slicer's own slot
            supported = supported and bool(_resolve(props.get("remap"), doc))
        supported = supported and isinstance(paths["/api/preflight/result"]["get"], dict)
        supported = supported and isinstance(paths["/api/preflight/print/status"]["get"], dict)
    except (KeyError, TypeError, AttributeError):
        supported = False
    eject = _resolve(props.get("eject", {}), doc) if supported else {}
    if not supported or eject.get("default") not in (None, []):
        raise PrinterError(tr(COMPAT))
    return "eject" in props


def _snapshot_unchecked(client, end, cancelled):
    live = _json(client, "GET", API + "/preflight/livedata", end, cancelled)
    ctx = live.get("head_ctx")
    slots = live.get("live_slots")
    if isinstance(ctx, dict) and ctx.get("mode") is not None and ctx["mode"] not in ("head", "multi"):   # "normal": multiACE is off
        raise PrinterError(tr(INVALID))
    mode = ctx.get("mode") if isinstance(ctx, dict) and ctx.get("mode") in ("head", "multi") else "multi"
    if not isinstance(slots, list) or not slots:
        raise PrinterError(tr(INVALID))
    if mode == "head":
        if not isinstance(ctx, dict) or not isinstance(ctx.get("head_nozzles"), dict) \
                or not isinstance(ctx.get("head_ace"), dict) \
                or not isinstance(ctx.get("connected_aces"), list) or not ctx["connected_aces"]:
            raise PrinterError(tr(INVALID))
        connected = ctx["connected_aces"]
        if not all(type(i) is int and 0 <= i < 4 for i in connected) or len(connected) != len(set(connected)) \
                or any(type(h) is not int or not 0 <= h < 4 for h in ctx.get("ace_heads", [])) \
                or any(k not in ("0", "1", "2", "3") or type(v) is not int or not 0 <= v < 4
                       for k, v in ctx["head_ace"].items()):
            raise PrinterError(tr(INVALID))
    else:
        connected = (ctx.get("connected_aces") if isinstance(ctx, dict) else None) or [0, 1, 2, 3]
    seen = set()
    for s in slots:
        if not isinstance(s, dict) or type(s.get("ace")) is not int or type(s.get("slot")) is not int \
                or not 0 <= s["ace"] < 4 or not 0 <= s["slot"] < 4 or s["ace"] not in connected \
                or not isinstance(s.get("material"), str) or not s["material"].strip() \
                or not isinstance(s.get("color"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", s["color"]) \
                or (s["ace"], s["slot"]) in seen:
            raise PrinterError(tr(INVALID))
        seen.add((s["ace"], s["slot"]))
    return {"mode": mode, "live_slots": slots, "head_ctx": ctx if isinstance(ctx, dict) else {},
            "cost_params": live.get("cost_params") or {}}


def _snapshot(client, end, cancelled):
    try:
        return _snapshot_unchecked(client, end, cancelled)
    except (TypeError, AttributeError, KeyError, ValueError) as e:
        raise PrinterError(tr(INVALID)) from e


def _colour_ok(target_colour, filament_hex, tolerance):
    if tolerance == "material":
        return True, 0.0
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(filament_hex or "")):
        return False, 999.0
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(target_colour or "")):
        return False, 999.0
    if str(target_colour).lower() == str(filament_hex).lower():
        return True, 0.0
    de = filmatch.delta_e(target_colour, filament_hex)
    if tolerance == "exact":
        return False, de
    return de <= NEAR_DELTA_E, de


def _live_source(target, live):
    """The live slot (ACE target) or feeder (pin target) a report target names, after checking its id and wiring.
    Raises PrinterError(INVALID) when multiACE's report doesn't match its own live data."""
    ctx = live["head_ctx"]
    if target.get("kind") == "ace":
        if target.get("id") != "slot-%s-%s" % (target.get("ace"), target.get("slot")) \
                or ctx["head_ace"].get(str(target["head"])) != target.get("ace"):
            raise PrinterError(tr(INVALID))
        found = [s for s in live["live_slots"] if s["ace"] == target.get("ace") and s["slot"] == target.get("slot")]
    elif target.get("kind") == "pin":
        if target["id"] != "feeder-%d" % target["head"]:
            raise PrinterError(tr(INVALID))
        found = [f for f in ctx.get("feeders") or [] if isinstance(f, dict) and f.get("head") == target["head"]]
    else:
        raise PrinterError(tr(INVALID))
    if len(found) != 1:
        raise PrinterError(tr(INVALID))
    return found[0]


def _nozzle_problem(t_idx, head, report, live, nozzle_kinds):
    """Why filament t_idx can't print on head (0-based): the nozzle fitted there (multiACE's head_nozzles, read from
    the U1) isn't the diameter it was sliced for (report "nozzles" as _resolve_assignment puts it), or a known
    standard/high-flow type differs. Unknown diameter on either side refuses too. "" when it fits."""
    ctx = live["head_ctx"]
    sliced = nozzle_kinds[t_idx] if t_idx < len(nozzle_kinds) else ""
    actual = (ctx.get("head_nozzle_types") or {}).get(str(head), "")
    if sliced in ("standard", "high_flow") and actual in ("standard", "high_flow") and sliced != actual:
        return tr("%s: nozzle type %s ≠ %s on T%d") % ("T%d" % (t_idx + 1), sliced, actual, head + 1)
    nozzle = (report.get("nozzles") or {}).get(str(t_idx))
    fitted = (ctx.get("head_nozzles") or {}).get(str(head))
    if type(nozzle) not in (int, float) or type(fitted) not in (int, float) or abs(nozzle - fitted) > 1e-6:
        return tr(NOZZLE) % (t_idx + 1, head + 1, _mm(nozzle), _mm(fitted))
    return ""


def _mm(value):
    return "%g" % value if type(value) in (int, float) else "?"


def _head_index(report, live):
    """({target id: target}, {t: filament}) from a head-mode report; INVALID on anything malformed."""
    targets, filaments = report.get("targets"), report.get("slicer_colors")
    if not isinstance(targets, list) or not isinstance(filaments, list) or not filaments:
        raise PrinterError(tr(INVALID))
    by_id, by_t = {}, {}
    for target in targets:
        if not isinstance(target, dict) or not isinstance(target.get("id"), str) or target["id"] in by_id \
                or type(target.get("head")) is not int or not 0 <= target["head"] < 4:
            raise PrinterError(tr(INVALID))
        by_id[target["id"]] = target
    for filament in filaments:
        if not isinstance(filament, dict) or type(filament.get("t")) is not int or filament["t"] < 0 \
                or filament["t"] in by_t:
            raise PrinterError(tr(INVALID))
        by_t[filament["t"]] = filament
    if live["head_ctx"].get("max_copies", 1) not in (None, 1):
        raise PrinterError(tr(INVALID))
    return by_id, by_t


def _plan_head(report, live, nozzle_kinds=(), require_token=True, tolerance="exact"):
    if report.get("head_mode") is not True or report.get("topology") != "head" \
            or (require_token and not re.fullmatch(r"[0-9a-f]{32}", report.get("token") or "")):
        raise PrinterError(tr(INVALID))
    by_id, by_t = _head_index(report, live)
    plan = (report.get("plans") or {}).get("loadout") or {}
    rows = plan.get("mapping")
    if plan.get("feasible") is not True or not isinstance(rows, list) or not rows or not by_id:
        raise _MismatchError(tr("multiACE could not build a feasible loadout plan for all filaments"))
    bad_tiers = ("fallback", "duplicate", "no_slot") if tolerance == "exact" else ("duplicate", "no_slot")
    assigned, used, reasons = {}, set(), []
    for row in rows:
        if not isinstance(row, dict) or type(row.get("t")) is not int or row["t"] not in by_t:
            raise _MismatchError(tr(MISMATCH))
        t_idx = row["t"]
        t_label = "T%d" % (t_idx + 1)
        filament = by_t[t_idx]
        tid = row.get("target_id")
        if str(t_idx) in assigned or tid not in by_id or tid in used:
            reasons.append(tr("%s: no unique spool available") % t_label)
            continue
        if row.get("tier") in bad_tiers:
            reasons.append(tr("%s (%s %s): %s match") % (t_label, filament.get("material") or "?",
                                                         filament.get("hex") or "", row.get("tier")))
            continue
        target = by_id[tid]
        f_mat = str(filament.get("material") or "").strip()
        t_mat = str(target.get("material") or "").strip()
        if not f_mat or t_mat.casefold() != f_mat.casefold():
            reasons.append(tr("%s (%s): material mismatch with %s") % (t_label, f_mat or "?", t_mat or "?"))
            continue
        col_ok, de = _colour_ok(target.get("color"), filament.get("hex"), tolerance)
        if not col_ok:
            reasons.append(tr("%s (%s %s): colour mismatch with %s (ΔE %.1f)") % (
                t_label, f_mat, filament.get("hex") or "?", target.get("color") or "?", de))
            continue
        # what the report claims must also hold for multiACE's own live slot or feeder
        source = _live_source(target, live)
        if str(source.get("material") or "").strip().casefold() != f_mat.casefold() \
                or not _colour_ok(source.get("color"), filament.get("hex"), tolerance)[0]:
            raise PrinterError(tr(INVALID))
        problem = _nozzle_problem(t_idx, target["head"], report, live, nozzle_kinds)
        if problem:
            reasons.append(problem)
            continue
        assigned[str(t_idx)] = tid
        used.add(tid)
    if reasons:
        raise _MismatchError("; ".join(reasons))
    if len(assigned) != len(by_t):
        raise _MismatchError(tr("not all filaments could be assigned to loaded spools"))
    if not any(by_id[tid]["kind"] == "ace" for tid in assigned.values()):
        raise _MismatchError(tr("no filament assigned to an ACE slot"))
    return assigned, "loadout"


def _check_picked(assignment, report, live, nozzle_kinds):
    """The checks a picked assignment can't skip: the spool exists and is wired as multiACE says, every filament
    has one, the nozzle fits, at least one ACE slot is used (head mode). Material and colour are the user's call."""
    if live["mode"] == "head":
        by_id, by_t = _head_index(report, live)
        if set(assignment) != {str(t) for t in by_t}:
            raise PrinterError(tr(INVALID))
        for k, tid in assignment.items():
            target = by_id.get(tid)
            if target is None or target.get("ghost"):
                raise PrinterError(tr(INVALID))
            _live_source(target, live)
            problem = _nozzle_problem(int(k), target["head"], report, live, nozzle_kinds)
            if problem:
                raise PrinterError(tr(FAILED) % problem)
        if not any(by_id[tid].get("kind") == "ace" for tid in assignment.values()):
            raise PrinterError(tr(FAILED) % tr("no filament assigned to an ACE slot"))
        return
    slots = {s["ace"] * 4 + s["slot"] for s in live["live_slots"]}
    filaments = report.get("slicer_colors") or []
    if set(assignment) != {str(f["t"]) for f in filaments} \
            or any(type(v) is not int or v not in slots for v in assignment.values()):
        raise PrinterError(tr(INVALID))
    for k, v in assignment.items():   # multi mode: slot n of every unit feeds head n
        problem = _nozzle_problem(int(k), v % 4, report, live, nozzle_kinds)
        if problem:
            raise PrinterError(tr(FAILED) % problem)


def _plan_multi(report, live, nozzle_kinds=(), require_token=True, tolerance="exact"):
    if require_token and not re.fullmatch(r"[0-9a-f]{32}", report.get("token") or ""):
        raise PrinterError(tr(INVALID))
    filaments = report.get("slicer_colors")
    if not isinstance(filaments, list) or not filaments:
        raise PrinterError(tr(INVALID))
    slot_map = {(s["ace"] * 4 + s["slot"]): s for s in live["live_slots"]}
    reasons, remap = [], {}
    for f in filaments:
        if not isinstance(f, dict) or type(f.get("t")) is not int:
            raise PrinterError(tr(INVALID))
        t_idx = f["t"]
        t_label = "T%d" % (t_idx + 1)
        f_mat = str(f.get("material") or "").strip()
        if not f_mat:
            raise PrinterError(tr(INVALID))
        sl = slot_map.get(t_idx)
        if not sl:
            reasons.append(tr("%s (%s): ACE slot %d is empty") % (t_label, f_mat or "?", t_idx + 1))
            continue
        s_mat = str(sl.get("material") or "").strip()
        if s_mat.casefold() != f_mat.casefold():
            reasons.append(tr("%s (%s): material mismatch with slot %d (%s)") % (t_label, f_mat, t_idx + 1, s_mat))
            continue
        col_ok, de = _colour_ok(sl.get("color"), f.get("hex"), tolerance)
        if not col_ok:
            reasons.append(tr("%s (%s %s): colour mismatch with slot %d (%s, ΔE %.1f)") % (
                t_label, f_mat, f.get("hex") or "?", t_idx + 1, sl.get("color") or "?", de))
            continue
        problem = _nozzle_problem(t_idx, sl["slot"], report, live, nozzle_kinds)   # slot n feeds head n
        if problem:
            reasons.append(problem)
            continue
        remap[str(t_idx)] = t_idx
    if reasons:
        raise _MismatchError("; ".join(reasons))
    return remap, "slicer"


def _requirements(path, report):
    """The export's own filaments and nozzles must be what multiACE's report describes: anything else is a broken
    report (INVALID), never a spool mismatch a picker could paper over. Returns (sliced nozzle types per filament,
    {str(t): nozzle mm the filament was sliced for, None unknown}). multiACE's report reads the nozzle_diameter list
    by position, one per extruder in OrcaSlicer: compared as it is, the filament's own nozzle is its extruder's."""
    lines, _ = gcode.read(path)
    cfg = gcode.settings(lines)
    types_ = gcode.split_list(cfg.get("filament_type"))
    colours = gcode.split_list(cfg.get("filament_colour"))
    nozzles = gcode.split_list(cfg.get("nozzle_diameter"), numeric=True)
    rows = report.get("slicer_colors")
    if not isinstance(rows, list) or not rows:
        raise PrinterError(tr(INVALID))
    actual = set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("t")) is not int or row["t"] in actual:
            raise PrinterError(tr(INVALID))
        t = row["t"]
        if not 0 <= t < min(len(types_), len(colours)):
            raise PrinterError(tr(INVALID))
        if str(row.get("material") or "").strip().casefold() != types_[t].strip().casefold():
            raise PrinterError(tr(INVALID))
        if str(row.get("hex") or "").lower() != str(colours[t] or "").lower():
            raise PrinterError(tr(INVALID))
        if t < len(nozzles) and (report.get("nozzles") or {}).get(str(t)) != gcode._num(nozzles[t]):
            raise PrinterError(tr(INVALID))
        actual.add(t)
    used = gcode.used_tools(lines)
    if used and not set(used) <= actual:
        raise PrinterError(tr(INVALID))
    diameters = gcode.sliced_diameters(cfg)
    return gcode.sliced_nozzles(cfg), {str(t): diameters[t] if t < len(diameters) else None for t in actual}


# --------------------------------------------------------------------- manual picker window

_PICKER_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><style>
:root{--bg:#0b0d0e;--card:#121618;--fg:#e4e8e9;--mut:#8a9497;--line:#262d31;--acc:#15bdc6;--accfg:#001619;--warn:#ffbb66}
@media (prefers-color-scheme: light){:root{--bg:#eef1f2;--card:#fff;--fg:#161b1d;--mut:#5d676a;--line:#d2d9db;--acc:#08767d;--accfg:#fff;--warn:#b9770e}}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--fg);font:13px/1.4 "Segoe UI",system-ui,sans-serif;display:flex;flex-direction:column}
header{padding:12px 16px;border-bottom:1px solid var(--line);display:flex;align-items:baseline;gap:10px}
header h1{margin:0;font-size:15px;font-weight:600}
header small{color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.plans{display:flex;gap:6px;flex-wrap:wrap;padding:10px 16px 0}
.plans button{padding:5px 10px;font-size:12px;border-radius:3px}
.plans button.on{background:var(--acc);border-color:var(--acc);color:var(--accfg);font-weight:600}
main{flex:1;overflow:auto;padding:12px 16px}
.note{margin:0 0 12px;padding:8px 10px;border:1px solid var(--warn);color:var(--warn);background:var(--card);font-size:12px}
.row{display:grid;grid-template-columns:1fr 1.55fr;gap:10px;align-items:center;padding:8px 10px;margin-bottom:8px;border:1px solid var(--line);background:var(--card)}
.fil{display:flex;align-items:center;gap:8px;min-width:0}
.dot{width:22px;height:22px;border-radius:50%;border:1px solid var(--line);display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:700;flex:none}
.swatch{width:16px;height:16px;border-radius:50%;border:1px solid var(--line);flex:none}
.ft{min-width:0}
.ft b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ft small{color:var(--mut)}
.sel{display:flex;flex-direction:column;gap:4px;min-width:0}
.selbar{display:flex;align-items:center;gap:8px}
select{width:100%;padding:6px 8px;background:var(--bg);color:var(--fg);border:1px solid var(--line);font:inherit;min-width:0}
.warn{font-size:11px;color:var(--warn)}
footer{padding:10px 16px;border-top:1px solid var(--line);display:flex;justify-content:flex-end;gap:8px}
button{padding:7px 14px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:inherit;cursor:pointer}
button.go{background:var(--acc);border-color:var(--acc);color:var(--accfg);font-weight:600}
button:disabled{opacity:.45;cursor:default}
</style></head><body>
<script>try{window.orca.postMessage({shown:true})}catch(e){}</script>
<header><h1 id="title"></h1><small id="fn"></small></header>
<div id="plans" class="plans" hidden></div>
<main><div id="note" class="note" hidden></div><div id="rows"></div></main>
<footer><button id="cancel" type="button"></button><button id="ok" class="go" type="button"></button></footer>
<script>
const BOOT = __BOOT__;
const TX = BOOT.text;
const $ = id => document.getElementById(id);
$("title").textContent = TX.title; $("cancel").textContent = TX.cancel; $("ok").textContent = TX.apply;
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function ink(c){ const h = String(c||"").replace(/^#/,""); if(h.length<6) return "#fff";
  return (parseInt(h.slice(0,2),16)*299 + parseInt(h.slice(2,4),16)*587 + parseInt(h.slice(4,6),16)*114)/1000 > 150 ? "#000" : "#fff"; }
$("fn").textContent = BOOT.filename || "";
if (BOOT.reason) { $("note").hidden = false; $("note").textContent = BOOT.reason; }
const byId = Object.fromEntries(BOOT.targets.map(t => [String(t.id), t]));
let activePlan = BOOT.default_plan || "loadout";
const picked = Object.assign({}, BOOT.defaults || {});

function labelOf(x){
  let loc;
  if (BOOT.mode === "multi") loc = "ACE " + (x.ace + 1) + " S" + (x.slot + 1);
  else loc = x.kind === "pin" ? (TX.feeder + " T" + (x.head + 1)) : ("ACE " + (x.ace + 1) + " S" + (x.slot + 1) + " (T" + (x.head + 1) + ")");
  const loaded = x.loaded ? " ★" : "";
  return loc + loaded + " — " + (x.material || "?") + (x.color ? " " + x.color : "") + (x.name ? " · " + x.name : "");
}

function warningFor(f, x){
  if (!x) return "";
  const w = [];
  if (f.material && x.material && f.material.trim().toLowerCase() !== x.material.trim().toLowerCase())
    w.push(TX.material + ": " + f.material + " ≠ " + x.material);
  if (f.nozzle && x.nozzle && Number(f.nozzle) !== Number(x.nozzle))
    w.push(TX.nozzle + ": " + f.nozzle + " mm ≠ " + x.nozzle + " mm");
  return w.join(" · ");
}

function renderPlans(){
  const list = BOOT.plans || [];
  if (list.length <= 1) { $("plans").hidden = true; return; }
  $("plans").hidden = false;
  $("plans").innerHTML = list.map(p =>
    '<button type="button" data-plan="' + esc(p.id) + '" class="' + (p.id === activePlan ? "on" : "") + '">' + esc(p.label) + '</button>'
  ).join("");
  document.querySelectorAll("button[data-plan]").forEach(b => b.onclick = () => {
    activePlan = b.dataset.plan;
    const pl = list.find(p => p.id === activePlan);
    if (pl && pl.mapping) Object.assign(picked, pl.mapping);
    renderPlans();
    renderRows();
  });
}

function renderRows(){
  $("rows").innerHTML = BOOT.filaments.map(f => {
    const t = String(f.t), cur = String(picked[t] ?? "");
    const target = byId[cur];
    const opts = ['<option value="">' + esc(TX.select) + '</option>'].concat(BOOT.targets.map(x =>
      '<option value="' + esc(x.id) + '"' + (cur === String(x.id) ? " selected" : "") + '>' + esc(labelOf(x)) + '</option>'
    )).join("");
    const warn = warningFor(f, target);
    const meta = "T" + (f.t + 1) + (f.nozzle ? " · " + f.nozzle + " mm" : "");
    return '<div class="row"><div class="fil"><span class="dot" style="background:' + esc(f.hex || "#444") + ';color:' + ink(f.hex) + '">' + (f.t + 1) + '</span>' +
      '<div class="ft"><b>' + esc(f.material || "?") + ' ' + esc(f.name || f.hex || "") + '</b><small>' + esc(meta) + '</small></div></div>' +
      '<div class="sel"><div class="selbar"><span class="swatch" style="background:' + esc(target && target.color ? target.color : "transparent") + '"></span>' +
      '<select data-t="' + t + '">' + opts + '</select></div>' +
      (warn ? '<div class="warn">⚠ ' + esc(warn) + '</div>' : '') + '</div></div>';
  }).join("");
  document.querySelectorAll("select[data-t]").forEach(s => s.onchange = () => {
    picked[s.dataset.t] = s.value;
    renderRows();
  });
  check();
}

function check(){
  $("ok").disabled = !BOOT.filaments.every(f => picked[String(f.t)] !== undefined && picked[String(f.t)] !== "");
}
$("cancel").onclick = () => window.orca.postMessage({action:"cancel"});
$("ok").onclick = () => window.orca.postMessage({action:"ok", assignment: picked, plan: activePlan});
renderPlans();
renderRows();
</script></body></html>
"""


def _get_ui():
    """OrcaSlicer's window API, or None outside OrcaSlicer. Looked up, not imported: an import inside a function is a
    path-less open OrcaSlicer's audit hook asks about (tests/test_audit_open.py)."""
    try:
        return sys.modules["orca"].host.ui
    except Exception:
        return None


def _loaded_set(live):
    """Set of (ace, slot) tuples currently loaded into any physical head."""
    loaded = set()
    sources = (live.get("head_ctx") or {}).get("head_source") or {}
    if isinstance(sources, dict):
        for src in sources.values():
            if isinstance(src, dict):
                a = src.get("ace_index", src.get("ace"))
                s = src.get("slot")
                if isinstance(a, int) and isinstance(s, int):
                    loaded.add((a, s))
    return loaded


def _hex(colour):
    """A colour the picker may put in a style attribute: #rrggbb, else ""."""
    return colour if isinstance(colour, str) and HEX.fullmatch(colour) else ""


def _picker_data(report, live):
    mode = live.get("mode") or "head"
    ctx = live.get("head_ctx") or {}
    head_nozzles = ctx.get("head_nozzles") or {}
    report_nozzles = report.get("nozzles") or {}
    loaded = _loaded_set(live)

    filaments = []
    for f in report.get("slicer_colors") or []:
        if isinstance(f, dict) and type(f.get("t")) is int:
            filaments.append({**f, "nozzle": report_nozzles.get(str(f["t"])), "hex": _hex(f.get("hex"))})

    targets = []
    if mode == "head":
        for t in report.get("targets") or []:
            if isinstance(t, dict) and t.get("id") and not t.get("ghost"):
                is_loaded = t.get("kind") == "pin" or (t.get("ace"), t.get("slot")) in loaded
                targets.append({**t, "color": _hex(t.get("color")), "loaded": bool(is_loaded),
                                "nozzle": head_nozzles.get(str(t.get("head")))})
    else:
        for s in live.get("live_slots") or []:
            idx = s["ace"] * 4 + s["slot"]
            targets.append({
                "id": str(idx), "kind": "ace", "ace": s["ace"], "slot": s["slot"],
                "head": 0, "material": s.get("material") or "", "color": _hex(s.get("color")),
                "name": s.get("name") or "", "loaded": (s["ace"], s["slot"]) in loaded, "nozzle": None,
            })

    target_ids = {str(t["id"]) for t in targets}
    plans_list = []
    raw_plans = report.get("plans") if isinstance(report.get("plans"), dict) else {}
    if mode == "head":
        for pid in ("loadout", "optimize", "layer", "color"):
            pl = raw_plans.get(pid)
            if isinstance(pl, dict) and pl.get("feasible") is not False and isinstance(pl.get("mapping"), list):
                mp = {}
                for row in pl["mapping"]:
                    if isinstance(row, dict) and type(row.get("t")) is int and str(row.get("target_id")) in target_ids:
                        mp[str(row["t"])] = str(row["target_id"])
                if mp:
                    plans_list.append({"id": pid, "label": tr(PLAN_LABELS[pid]), "mapping": mp})
    default_plan = plans_list[0]["id"] if plans_list else ("loadout" if mode == "head" else "slicer")
    defaults = dict(plans_list[0]["mapping"]) if plans_list else {}
    if mode == "multi":
        for f in filaments:
            if str(f["t"]) in target_ids:
                defaults[str(f["t"])] = str(f["t"])
    return mode, filaments, targets, target_ids, plans_list, default_plan, defaults


def _picker_text():
    return {"title": tr("multiACE preflight: pick the spools"), "cancel": tr("Cancel"), "apply": tr("Apply"),
            "select": tr("-- pick a spool --"), "feeder": tr("Feeder"), "material": tr("material"),
            "nozzle": tr("nozzle")}


def _pick_assignment(report, live, reason="", cancelled=None):
    """Open a modal picker window so the user can assign each slicer filament to a loaded multiACE target.
    Call from a worker thread: OrcaSlicer creates the window on its UI thread, so this waits for it to show."""
    ui = _get_ui()
    if ui is None:
        raise PrinterError(reason or tr(MISMATCH))
    if threading.current_thread() is threading.main_thread():   # waiting here would block the window it opens
        raise PrinterError(tr(PICK_NOT_SHOWN))
    mode, filaments, targets, target_ids, plans_list, default_plan, defaults = _picker_data(report, live)
    if not targets or not filaments:
        raise PrinterError(tr(INVALID))
    boot = {"mode": mode, "filename": report.get("filename") or "", "reason": reason or "",
            "filaments": filaments, "targets": targets, "plans": plans_list,
            "default_plan": default_plan, "defaults": defaults, "text": _picker_text()}
    # \u escapes: no "</script>" or markup from a spool name or file name can end the script early
    boot_json = json.dumps(boot).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = _PICKER_HTML.replace("__BOOT__", boot_json, 1)
    inbox = queue.Queue()
    shown = threading.Event()

    def on_message(msg):
        shown.set()
        inbox.put(msg)
    try:
        win = ui.create_window(
            html=html, title=tr("multiACE preflight: pick the spools"), width=720, height=520,
            on_message=on_message, on_close=lambda: inbox.put({"action": "cancel"}),
            style=ui.WINDOW_MODAL,
        )
    except Exception as e:
        raise PrinterError(tr(FAILED) % type(e).__name__) from e
    started = time.monotonic()
    try:
        while True:
            if cancelled and cancelled():
                raise UploadCancelled()
            waited = time.monotonic() - started
            if waited >= PICKER_TIMEOUT:
                raise PrinterError(tr(PICK_TIMEOUT))
            if not shown.is_set() and waited >= PICKER_SHOW_WAIT:   # OrcaSlicer's UI thread never showed it
                raise PrinterError(tr(PICK_NOT_SHOWN))
            try:
                msg = inbox.get(timeout=0.15)
            except queue.Empty:
                if not win.is_open():
                    raise PickCancelled()
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("action") == "cancel":
                raise PickCancelled()
            if msg.get("action") == "ok":
                raw = msg.get("assignment")
                if not isinstance(raw, dict):
                    raise PrinterError(tr(INVALID))
                chosen_plan = msg.get("plan")
                if chosen_plan not in {p["id"] for p in plans_list}:
                    chosen_plan = default_plan
                assignment = {}
                for f in filaments:
                    k = str(f["t"])
                    tid = str(raw.get(k) if raw.get(k) is not None else "")
                    if tid not in target_ids:
                        raise PrinterError(tr(INVALID))
                    assignment[k] = int(tid) if mode == "multi" else tid
                return assignment, chosen_plan
    finally:
        try:
            win.close()
        except Exception:
            pass


def _resolve_assignment(path, report, live, require_token, options, cancelled):
    """(assignment, plan, picked) from the automatic match, or from the picker as multiace_select says.
    Unknown setting values mean the safe defaults: auto, exact."""
    if require_token and not re.fullmatch(r"[0-9a-f]{32}", str(report.get("token") or "")):
        raise PrinterError(tr(INVALID))
    select_mode = (options or {}).get("multiace_select")
    select_mode = select_mode if select_mode in SELECT_MODES else "auto"
    tolerance = (options or {}).get("multiace_tolerance")
    tolerance = tolerance if tolerance in TOLERANCES else "exact"
    nozzle_kinds, nozzles = _requirements(path, report)   # first, for every mode: a broken report never reaches the picker
    report = {**report, "nozzles": nozzles}   # per filament from here on: its extruder's nozzle, not the list position
    reason = ""
    if select_mode != "manual":
        try:
            if live["mode"] == "head":
                return _plan_head(report, live, nozzle_kinds, require_token=require_token, tolerance=tolerance) + (False,)
            return _plan_multi(report, live, nozzle_kinds, require_token=require_token, tolerance=tolerance) + (False,)
        except _MismatchError as e:
            if select_mode != "on_mismatch":
                raise
            reason = str(e)
    assignment, plan = _pick_assignment(report, live, reason, cancelled)
    _check_picked(assignment, report, live, nozzle_kinds)
    return assignment, plan, True


def _load_local_engine(client, end, cancelled):
    try:
        sources = _json(client, "GET", API + "/preflight/pysrc", end, cancelled)
    except PrinterError as e:
        raise _LocalUnavailable(str(e)) from e
    mods = {}
    try:
        for mod_name, key in ENGINE_MODULES:
            src = sources.get(key)
            if not src:
                if key == "swap_cost":
                    continue
                raise _LocalUnavailable("missing %s" % key)
            mod = types.ModuleType(mod_name)
            mod.__file__ = "<printer>/%s.py" % mod_name
            exec(compile(src, mod.__file__, "exec"), mod.__dict__)
            mods[mod_name] = mod
        core = mods["preflight_core"]
        pp = mods["post_process_virtual_toolheads"]
        if "swap_cost" in mods and getattr(core, "_swap_cost", None) is None:
            core._swap_cost = mods["swap_cost"]
        return core, pp
    except _LocalUnavailable:
        raise
    except BaseException as e:   # printer code: even SystemExit or KeyboardInterrupt must not reach OrcaSlicer
        raise _LocalUnavailable(repr(e)) from e


def _rewrite_local(client, path, live, end, cancelled, options):
    core, pp = _load_local_engine(client, end, cancelled)
    _check(cancelled, end)
    mode = live.get("mode") or "head"
    engine = copy.deepcopy(live)   # printer code gets its own copy: `live` is what revalidation compares against
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            colors, types_, naces, _used, plan_proxy, meta, header = core.parse_meta(pp, fh, with_header=True)
        report = core.build_report(
            pp, slicer_colors=colors, slicer_types=types_, num_aces=naces,
            plan_proxy=plan_proxy, live_slots=engine["live_slots"], head_ctx=engine["head_ctx"],
            token="", filename=os.path.basename(path), size=os.path.getsize(path),
            meta=meta, header_text=header, cost_params=engine["cost_params"], estimate_capture={},
        )
        report = json.loads(json.dumps(report))   # plain data, as the remote API sends it
        if not isinstance(report, dict):
            raise TypeError("report")
    except BaseException as e:   # printer code: even SystemExit or KeyboardInterrupt must not reach OrcaSlicer
        raise _LocalUnavailable(repr(e)) from e
    picking = time.monotonic()
    try:
        assignment, plan_name, picked = _resolve_assignment(path, report, live, False, options, cancelled)
    except (PrinterError, UploadCancelled):
        raise
    except (TypeError, AttributeError, KeyError, ValueError) as e:
        raise PrinterError(tr(INVALID)) from e
    end += time.monotonic() - picking   # time spent in the spool picker isn't the printer's
    if _snapshot(client, end, cancelled) != live:
        raise PrinterError(tr(CHANGED))
    before = _stamp(path)

    def set_stage(st, pc):
        _check(cancelled, end)

    tag = os.urandom(6).hex()
    tmp_a = path + ".ma_a-" + tag
    tmp_b = path + ".ma_b-" + tag
    try:
        journal = core.restore_journal(pp) if hasattr(core, "restore_journal") else None
        run = getattr(core, "run_journaled", None) or (lambda jj, fn, *a, **k: fn(*a, **k))
        final = run(
            journal, core.rewrite_pipeline,
            pp, src_path=path, tmp_a=tmp_a, tmp_b=tmp_b,
            slicer_colors=colors, slicer_types=types_, num_aces=naces,
            live_slots=engine["live_slots"], head_ctx=engine["head_ctx"],
            mode=mode,
            remap_override=assignment if mode == "multi" else None,
            head_assignment=assignment if mode == "head" else None,
            head_plan=plan_name if mode == "head" else "loadout",
            meta=meta, set_stage=set_stage, head_scope="all",
        )
        if journal is not None:
            other = tmp_b if final == tmp_a else tmp_a
            final = core.finish_restore(journal, path, final, other)
        if final not in (tmp_a, tmp_b, path):   # never move some other file over the job
            raise _LocalUnavailable("result %r" % (final,))
        with open(final, "rb") as fh:
            if PROCESSED_MARKER not in fh.read(512 * 1024):
                raise PrinterError(tr(INVALID))
        _check(cancelled, end)
        if _snapshot(client, end, cancelled) != live:
            raise PrinterError(tr(CHANGED))
        locks.replace(final, path)
    except (PrinterError, UploadCancelled):
        raise
    except BaseException as e:   # printer code: even SystemExit or KeyboardInterrupt must not reach OrcaSlicer
        # After a pick (a second picker, a stale deadline) or once the engine touched the job file, stop here.
        if picked or _stamp(path) != before:
            raise PrinterError(tr(FAILED) % type(e).__name__) from e
        if isinstance(e, _LocalUnavailable):
            raise
        raise _LocalUnavailable(repr(e)) from e
    finally:
        for tmp in (tmp_a, tmp_b):
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    return {"origin": _origin(client), "live": live, "assignment": assignment}


def _stamp(path):
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _rewrite_remote(client, path, live, size, end, cancelled, options):
    mode = live.get("mode") or "head"
    eject_supported = _compat(client, end, cancelled, mode=mode)
    boundary = "u1control" + os.urandom(12).hex()
    head = ('--%s\r\nContent-Disposition: form-data; name="file"; filename="job.gcode"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n' % boundary).encode()
    tail = ("\r\n--%s--\r\n" % boundary).encode()

    def body():
        yield head
        with open(path, "rb") as f:
            while chunk := f.read(256 * 1024):
                _check(cancelled, end)
                yield chunk
        yield tail

    report = _json(client, "POST", API + "/preflight", end, cancelled, body(),
                   {"Content-Type": "multipart/form-data; boundary=" + boundary,
                    "Content-Length": str(len(head) + size + len(tail))})
    picking = time.monotonic()
    try:
        assignment, plan_name, _ = _resolve_assignment(path, report, live, True, options, cancelled)
    except (PrinterError, UploadCancelled):
        raise
    except (TypeError, AttributeError, KeyError, ValueError) as e:
        raise PrinterError(tr(INVALID)) from e
    end += time.monotonic() - picking   # time spent in the spool picker isn't the printer's
    if _snapshot(client, end, cancelled) != live:
        raise PrinterError(tr(CHANGED))
    request = {"token": report["token"], "mode": mode, "deliver": "return",
               "bed_mesh": False, "camera": False, "flow_cal": False, "queue": False}
    if mode == "head":
        request["head_plan"] = plan_name
        request["head_assignment"] = assignment
    elif assignment:
        request["remap"] = assignment
    if eject_supported:
        request["eject"] = []
    job = _json(client, "POST", API + "/preflight/print", end, cancelled, request)
    jid = job.get("job_id")
    if not isinstance(jid, str) or not re.fullmatch(r"[0-9a-f]{32}", jid) \
            or job.get("deliver") != "return" or job.get("mode") != mode:
        raise PrinterError(tr(INVALID))
    while True:
        status = _json(client, "GET", API + "/preflight/print/status?job_id=" + jid, end, cancelled)
        if status.get("job_id") != jid or status.get("deliver") != "return" or status.get("mode") != mode:
            raise PrinterError(tr(INVALID))
        if status.get("error"):
            raise PrinterError(tr(FAILED) % str(status["error"])[:500])
        if status.get("done") is True:
            break
        time.sleep(0.25)
    result_size = status.get("size")
    if status.get("result") is not True or type(result_size) is not int or not 0 < result_size <= MAX_RESULT:
        raise PrinterError(tr(INVALID))
    _check(cancelled, end)
    try:
        data, _ = client.raw("GET", API + "/preflight/result?job_id=" + jid,
                             timeout=min(30, max(0.1, end - time.monotonic())),
                             base=_origin(client), limit=MAX_RESULT, key=False)
    except OSError as e:
        raise PrinterError(tr(FAILED) % type(e).__name__) from e
    if len(data) != result_size or PROCESSED_MARKER not in data[:512 * 1024]:
        raise PrinterError(tr(INVALID))
    _check(cancelled, end)
    if _snapshot(client, end, cancelled) != live:
        raise PrinterError(tr(CHANGED))
    stage = path + ".multiace-" + os.urandom(6).hex()
    try:
        with open(stage, "xb") as out:
            out.write(data)
        locks.replace(stage, path)
    except OSError as e:
        raise PrinterError(tr(FAILED) % type(e).__name__) from e
    finally:
        try:
            os.remove(stage)
        except OSError:
            pass   # replaced (gone), or can't be removed: the job's own file is what counts
    return {"origin": _origin(client), "live": live, "assignment": assignment}


def uploaded_as(response, filename):
    try:
        item = (response.get("result") or {}).get("item") if isinstance(response, dict) else None
        if not isinstance(item, dict) and isinstance(response, dict):
            item = response.get("item")
        valid = (isinstance(item, dict)
                 and item.get("root") == "gcodes"
                 and str(item.get("path") or "").lstrip("/") == str(filename).lstrip("/"))
    except (AttributeError, KeyError, TypeError):
        valid = False
    if not valid:
        raise PrinterError(tr(INVALID))


def revalidate(client, receipt, cancelled=None):
    if receipt["origin"] != _origin(client) or _snapshot(client, time.monotonic() + 30, cancelled) != receipt["live"]:
        raise PrinterError(tr(CHANGED))


def rewrite(client, path, cancelled=None, options=None, mode=None):
    """Prepare a private copy atomically (local engine first, remote API fallback); return its start guard.
    mode: the ace mode the U1 reports ("head" | "multi"); multiACE's own answer must agree."""
    end = time.monotonic() + DEADLINE
    _check(cancelled, end)
    live = _snapshot(client, end, cancelled)
    if mode is not None and live["mode"] != mode:   # a head job planned as multi (or back) prints on the wrong toolheads
        raise PrinterError(tr(CHANGED))
    size = os.path.getsize(path)
    if not 0 < size <= MAX_FILE:
        raise PrinterError(tr(INVALID))
    try:
        return _rewrite_local(client, path, live, end, cancelled, options)
    except _LocalUnavailable:
        return _rewrite_remote(client, path, live, size, end, cancelled, options)
