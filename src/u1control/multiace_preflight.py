"""Opt-in multiACE return-only head preflight; see docs/features.md for the pinned contract."""
import json
import os
import re
import time

import gcode

from i18n import tr
from moonraker import PrinterError, UploadCancelled

MAX_FILE = 110 * 1024 * 1024
MAX_RESULT = 128 * 1024 * 1024
DEADLINE = 240.0
API = "/multiace/api"
COMPAT = "multiACE 1.94 or newer with the return-only preflight API is required; nothing was started"
INVALID = "multiACE returned an incomplete or unsafe preflight answer; nothing was started"
CHANGED = "multiACE's slots, wiring or nozzles changed; run print setup again; nothing was started"
MISMATCH = "multiACE has no exact material and colour match for every filament; use multiACE Preflight"
FAILED = "multiACE preflight failed: %s; nothing was started"
LOCAL = "multiACE preflight cannot apply U1 Control's stored pressure advance or custom G-code changes"
TEXT = {"title": "multiACE head-mode preflight", "enable": "Prepare head-mode jobs with multiACE (experimental)",
        "help": "Off by default. Requires multiACE 1.94+ with the return-only API. Matching, initial loads and swaps stay with multiACE.",
        "note": "Print prepares then starts; Send only stores the prepared file. If slots change later, run multiACE Preflight again. Exact material and colour matches only. No U1 Control G-code edits are applied."}


def enabled(options, view):
    return options.get("multiace_preflight") is True and (view.get("ace") or {}).get("mode") == "head"


def check_options(options, choice=None):
    if options.get("stored_pa") or (choice or {}).get("pa") or options.get("purifier", "auto") != "auto" \
            or (choice or {}).get("purifier", "auto") != "auto" \
            or any((choice or {}).get("prefs", {}).get(k, 60) != 60 for k in ("exhaust_fan", "inner_fan")):
        raise PrinterError(tr(LOCAL))


def refuse_staged_reprint(path):
    if re.search(r"-u1ma-[a-f0-9]{16}\.gcode$", path):
        raise PrinterError(tr(CHANGED))


def _check(cancelled, end):
    if cancelled and cancelled():
        raise UploadCancelled()
    if time.monotonic() >= end:
        raise PrinterError(tr(FAILED) % "timeout")


def _origin(client):
    # The configured reverse-proxy origin, not Moonraker's :7125 fallback. No redirects or credentials.
    return client.candidates[0]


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


def _compat(client, end, cancelled):
    version = _json(client, "GET", API + "/version", end, cancelled).get("web")
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?(?:-pre)?(?:\+[0-9a-f]{7,40})?", version or "") if isinstance(version, str) else None
    if not match or (int(match[1]), int(match[2])) < (1, 94):
        raise PrinterError(tr(COMPAT))
    doc = _json(client, "GET", "/multiace/openapi.json", end, cancelled)
    paths = doc.get("paths") or {}
    try:
        post = paths["/api/preflight/print"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        props = _resolve(post, doc).get("properties") or {}
        supported = all(_string(props.get(k), doc, v) for k, v in
                        (("deliver", "return"), ("mode", "head"), ("head_plan", "loadout")))
        supported = supported and _assignment(props.get("head_assignment"), doc)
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
    ctx, slots = live.get("head_ctx"), live.get("live_slots")
    if not isinstance(ctx, dict) or ctx.get("mode") != "head" or not isinstance(slots, list) or not slots \
            or not isinstance(ctx.get("head_nozzles"), dict) or not isinstance(ctx.get("head_ace"), dict) \
            or not isinstance(ctx.get("connected_aces"), list) or not ctx["connected_aces"]:
        raise PrinterError(tr(INVALID))
    connected = ctx["connected_aces"]
    if not all(type(i) is int and 0 <= i < 4 for i in connected) or len(connected) != len(set(connected)) \
            or any(type(h) is not int or not 0 <= h < 4 for h in ctx.get("ace_heads", [])) \
            or any(k not in ("0", "1", "2", "3") or type(v) is not int or not 0 <= v < 4
                   for k, v in ctx["head_ace"].items()):
        raise PrinterError(tr(INVALID))
    seen = set()
    for s in slots:
        if not isinstance(s, dict) or type(s.get("ace")) is not int or type(s.get("slot")) is not int \
                or not 0 <= s["ace"] < 4 or not 0 <= s["slot"] < 4 or s["ace"] not in ctx["connected_aces"] \
                or not isinstance(s.get("material"), str) or not s["material"].strip() \
                or not isinstance(s.get("color"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", s["color"]) \
                or (s["ace"], s["slot"]) in seen:
            raise PrinterError(tr(INVALID))
        seen.add((s["ace"], s["slot"]))
    return {"live_slots": slots, "head_ctx": ctx, "cost_params": live.get("cost_params") or {}}


def _snapshot(client, end, cancelled):
    try:
        return _snapshot_unchecked(client, end, cancelled)
    except (TypeError, AttributeError, KeyError, ValueError) as e:
        raise PrinterError(tr(INVALID)) from e


def _plan(report, live, nozzle_kinds=()):
    if report.get("head_mode") is not True or report.get("topology") != "head" \
            or not re.fullmatch(r"[0-9a-f]{32}", report.get("token") or ""):
        raise PrinterError(tr(INVALID))
    plan = (report.get("plans") or {}).get("loadout") or {}
    rows, targets, filaments = plan.get("mapping"), report.get("targets"), report.get("slicer_colors")
    if plan.get("feasible") is not True or not all(isinstance(x, list) and x for x in (rows, targets, filaments)):
        raise PrinterError(tr(MISMATCH))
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
    assigned, used = {}, set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("t")) is not int or row["t"] not in by_t \
                or str(row["t"]) in assigned or row.get("target_id") not in by_id \
                or row["target_id"] in used or row.get("tier") in ("fallback", "duplicate", "no_slot"):
            raise PrinterError(tr(MISMATCH))
        target, filament = by_id[row["target_id"]], by_t[row["t"]]
        if not isinstance(filament.get("material"), str) or not filament["material"].strip() \
                or str(target.get("material") or "").strip().casefold() != filament["material"].strip().casefold() \
                or not re.fullmatch(r"#[0-9a-fA-F]{6}", filament.get("hex") or "") \
                or str(target.get("color") or "").lower() != filament["hex"].lower():
            raise PrinterError(tr(MISMATCH))
        ctx = live["head_ctx"]
        if target.get("kind") == "ace":
            if target.get("id") != "slot-%s-%s" % (target.get("ace"), target.get("slot")) \
                    or ctx["head_ace"].get(str(target["head"])) != target.get("ace") \
                    or not any(s["ace"] == target.get("ace") and s["slot"] == target.get("slot")
                               and s["material"].strip().casefold() == filament["material"].strip().casefold()
                               and s["color"].lower() == filament["hex"].lower() for s in live["live_slots"]):
                raise PrinterError(tr(INVALID))
        elif target.get("kind") == "pin":
            if target["id"] != "feeder-%d" % target["head"] or not any(
                    isinstance(f, dict) and f.get("head") == target["head"]
                    and str(f.get("material") or "").strip().casefold() == filament["material"].strip().casefold()
                    and str(f.get("color") or "").lower() == filament["hex"].lower() for f in ctx.get("feeders", [])):
                raise PrinterError(tr(INVALID))
        else:
            raise PrinterError(tr(INVALID))
        sliced = nozzle_kinds[row["t"]] if row["t"] < len(nozzle_kinds) else ""
        actual = (ctx.get("head_nozzle_types") or {}).get(str(target["head"]), "")
        if sliced in ("standard", "high_flow") and actual in ("standard", "high_flow") and sliced != actual:
            raise PrinterError(tr(MISMATCH))
        nozzle = (report.get("nozzles") or {}).get(str(row["t"]))
        physical = ctx["head_nozzles"].get(str(target["head"]))
        if type(nozzle) not in (int, float) or type(physical) not in (int, float) or nozzle != physical:
            raise PrinterError(tr(MISMATCH))
        assigned[str(row["t"])] = row["target_id"]
        used.add(row["target_id"])
    if len(assigned) != len(by_t):
        raise PrinterError(tr(MISMATCH))
    if not any(by_id[tid]["kind"] == "ace" for tid in assigned.values()):
        raise PrinterError(tr(INVALID))
    return assigned


def _requirements(path, report):
    lines, _ = gcode.read(path)
    cfg = gcode.settings(lines)
    types = gcode.split_list(cfg.get("filament_type"))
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
        if not 0 <= t < min(len(types), len(colours), len(nozzles)) \
                or str(row.get("material") or "").strip().casefold() != types[t].strip().casefold() \
                or str(row.get("hex") or "").lower() != str(colours[t] or "").lower() \
                or (report.get("nozzles") or {}).get(str(t)) != gcode._num(nozzles[t]):
            raise PrinterError(tr(MISMATCH))
        actual.add(t)
    used = gcode.used_tools(lines)
    if used and not set(used) <= actual:
        raise PrinterError(tr(MISMATCH))
    return gcode.sliced_nozzles(cfg)


def uploaded_as(response, filename):
    try:
        item = response["result"]["item"]
        valid = item["root"] == "gcodes" and item["path"] == filename
    except (KeyError, TypeError):
        valid = False
    if not valid:
        raise PrinterError(tr(INVALID))


def revalidate(client, receipt, cancelled=None):
    if receipt["origin"] != _origin(client) or _snapshot(client, time.monotonic() + 30, cancelled) != receipt["live"]:
        raise PrinterError(tr(CHANGED))


def rewrite(client, path, cancelled=None):
    """Prepare a private copy atomically; return its start guard."""
    end = time.monotonic() + DEADLINE
    _check(cancelled, end)
    eject_supported = _compat(client, end, cancelled)  # BEFORE POST: old APIs may silently ignore an unknown deliver field
    live = _snapshot(client, end, cancelled)
    size = os.path.getsize(path)
    if not 0 < size <= MAX_FILE:
        raise PrinterError(tr(INVALID))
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
    try:
        nozzle_kinds = _requirements(path, report)
        assignment = _plan(report, live, nozzle_kinds)
    except (TypeError, AttributeError, KeyError) as e:
        raise PrinterError(tr(INVALID)) from e
    if _snapshot(client, end, cancelled) != live:
        raise PrinterError(tr(CHANGED))
    request = {"token": report["token"], "mode": "head", "head_plan": "loadout", "deliver": "return",
               "head_assignment": assignment, "bed_mesh": False, "camera": False, "flow_cal": False,
               "queue": False}
    if eject_supported:
        request["eject"] = []
    job = _json(client, "POST", API + "/preflight/print", end, cancelled, request)
    jid = job.get("job_id")
    if not isinstance(jid, str) or not re.fullmatch(r"[0-9a-f]{32}", jid) \
            or job.get("deliver") != "return" or job.get("mode") != "head":
        raise PrinterError(tr(INVALID))
    while True:
        status = _json(client, "GET", API + "/preflight/print/status?job_id=" + jid, end, cancelled)
        if status.get("job_id") != jid or status.get("deliver") != "return" or status.get("mode") != "head":
            raise PrinterError(tr(INVALID))
        if status.get("error"):
            raise PrinterError(tr(FAILED) % str(status["error"])[:500])
        if status.get("done") is True:
            break
        time.sleep(0.25)
    size = status.get("size")
    if status.get("result") is not True or type(size) is not int or not 0 < size <= MAX_RESULT:
        raise PrinterError(tr(INVALID))
    _check(cancelled, end)
    try:
        data, _ = client.raw("GET", API + "/preflight/result?job_id=" + jid, timeout=min(30, max(0.1, end - time.monotonic())),
                             base=_origin(client), limit=MAX_RESULT, key=False)
    except OSError as e:
        raise PrinterError(tr(FAILED) % type(e).__name__) from e
    if len(data) != size or b"; multiACE processed:" not in data[:512 * 1024]:
        raise PrinterError(tr(INVALID))
    _check(cancelled, end)
    if _snapshot(client, end, cancelled) != live:
        raise PrinterError(tr(CHANGED))
    stage = path + ".multiace-" + os.urandom(6).hex()
    try:
        with open(stage, "xb") as out:
            out.write(data)
        os.replace(stage, path)
    finally:
        if os.path.exists(stage):
            os.remove(stage)
    return {"origin": _origin(client), "live": live, "assignment": assignment}
