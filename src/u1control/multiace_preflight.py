"""Opt-in multiACE return-only head preflight; local engine first with remote API fallback.

Supports configurable slot selection (auto / on_mismatch / manual modal picker) and colour matching
tolerance (exact / near / material).
"""
import json
import os
import queue
import re
import time
import types
import urllib.parse

import filmatch
import gcode

from i18n import tr
from moonraker import PrinterError, UploadCancelled

MAX_FILE = 110 * 1024 * 1024
MAX_RESULT = 128 * 1024 * 1024
DEADLINE = 240.0
PICKER_TIMEOUT = 15 * 60.0
NEAR_DELTA_E = 25.0
API = "/multiace/api"
PROCESSED_MARKER = b"; multiACE processed:"
ENGINE_MODULES = (
    ("swap_cost", "swap_cost"),
    ("post_process_virtual_toolheads", "postprocess"),
    ("preflight_core", "core"),
)
COMPAT = "multiACE 1.94 or newer with the return-only preflight API is required; nothing was started"
INVALID = "multiACE returned an incomplete or unsafe preflight answer; nothing was started"
CHANGED = "multiACE's slots, wiring or nozzles changed; run print setup again; nothing was started"
MISMATCH = "multiACE has no matching spool for every filament under the current tolerance; use manual selection or multiACE Preflight"
FAILED = "multiACE preflight failed: %s; nothing was started"
LOCAL = "multiACE preflight cannot apply U1 Control's stored pressure advance or custom G-code changes"
TEXT = {"title": "multiACE head-mode preflight", "enable": "Prepare head-mode jobs with multiACE (experimental)",
        "help": "Off by default. Requires multiACE 1.94+ with the return-only API. Matching, initial loads and swaps stay with multiACE.",
        "note": "Print prepares then starts; Send only stores the prepared file. Uses the local multiACE engine when available, with remote fallback. Selection mode and colour tolerance can be configured in Expert mode."}


class _LocalUnavailable(Exception):
    """Local preflight engine is not offered or could not run; fall back to remote API."""


class _MismatchError(PrinterError):
    """Raised when automatic matching fails under the active tolerance."""


def enabled(options, view):
    return options.get("multiace_preflight") is True and (view.get("ace") or {}).get("mode") == "head"


def check_options(options, choice=None):
    return None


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
    return "%s://%s" % (scheme, netloc)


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


def _colour_ok(target_colour, filament_hex, tolerance):
    if tolerance == "material":
        return True
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(filament_hex or "")):
        return False
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(target_colour or "")):
        return False
    if tolerance == "exact":
        return str(target_colour).lower() == str(filament_hex).lower()
    return filmatch.delta_e(target_colour, filament_hex) <= NEAR_DELTA_E


def _plan(report, live, nozzle_kinds=(), require_token=True, tolerance="exact"):
    if report.get("head_mode") is not True or report.get("topology") != "head" \
            or (require_token and not re.fullmatch(r"[0-9a-f]{32}", report.get("token") or "")):
        raise PrinterError(tr(INVALID))
    plan = (report.get("plans") or {}).get("loadout") or {}
    rows, targets, filaments = plan.get("mapping"), report.get("targets"), report.get("slicer_colors")
    if plan.get("feasible") is not True or not all(isinstance(x, list) and x for x in (rows, targets, filaments)):
        raise _MismatchError(tr(MISMATCH))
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
    bad_tiers = ("fallback", "duplicate", "no_slot") if tolerance == "exact" else ("duplicate", "no_slot")
    assigned, used = {}, set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("t")) is not int or row["t"] not in by_t \
                or str(row["t"]) in assigned or row.get("target_id") not in by_id \
                or row["target_id"] in used or row.get("tier") in bad_tiers:
            raise _MismatchError(tr(MISMATCH))
        target, filament = by_id[row["target_id"]], by_t[row["t"]]
        if not isinstance(filament.get("material"), str) or not filament["material"].strip() \
                or str(target.get("material") or "").strip().casefold() != filament["material"].strip().casefold() \
                or not _colour_ok(target.get("color"), filament.get("hex"), tolerance):
            raise _MismatchError(tr(MISMATCH))
        ctx = live["head_ctx"]
        if target.get("kind") == "ace":
            if target.get("id") != "slot-%s-%s" % (target.get("ace"), target.get("slot")) \
                    or ctx["head_ace"].get(str(target["head"])) != target.get("ace") \
                    or not any(s["ace"] == target.get("ace") and s["slot"] == target.get("slot")
                               and s["material"].strip().casefold() == filament["material"].strip().casefold()
                               for s in live["live_slots"]):
                raise PrinterError(tr(INVALID))
        elif target.get("kind") == "pin":
            if target["id"] != "feeder-%d" % target["head"] or not any(
                    isinstance(f, dict) and f.get("head") == target["head"]
                    and str(f.get("material") or "").strip().casefold() == filament["material"].strip().casefold()
                    for f in ctx.get("feeders", [])):
                raise PrinterError(tr(INVALID))
        else:
            raise PrinterError(tr(INVALID))
        sliced = nozzle_kinds[row["t"]] if row["t"] < len(nozzle_kinds) else ""
        actual = (ctx.get("head_nozzle_types") or {}).get(str(target["head"]), "")
        if sliced in ("standard", "high_flow") and actual in ("standard", "high_flow") and sliced != actual:
            raise _MismatchError(tr(MISMATCH))
        nozzle = (report.get("nozzles") or {}).get(str(row["t"]))
        physical = ctx["head_nozzles"].get(str(target["head"]))
        if type(nozzle) not in (int, float) or type(physical) not in (int, float) or nozzle != physical:
            raise _MismatchError(tr(MISMATCH))
        assigned[str(row["t"])] = row["target_id"]
        used.add(row["target_id"])
    if len(assigned) != len(by_t):
        raise _MismatchError(tr(MISMATCH))
    if not any(by_id[tid]["kind"] == "ace" for tid in assigned.values()):
        raise _MismatchError(tr(MISMATCH))
    return assigned


def _requirements(path, report):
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
        if not 0 <= t < min(len(types_), len(colours), len(nozzles)) \
                or str(row.get("material") or "").strip().casefold() != types_[t].strip().casefold() \
                or str(row.get("hex") or "").lower() != str(colours[t] or "").lower() \
                or (report.get("nozzles") or {}).get(str(t)) != gcode._num(nozzles[t]):
            raise _MismatchError(tr(MISMATCH))
        actual.add(t)
    used = gcode.used_tools(lines)
    if used and not set(used) <= actual:
        raise _MismatchError(tr(MISMATCH))
    return gcode.sliced_nozzles(cfg)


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
main{flex:1;overflow:auto;padding:14px 16px}
.note{margin:0 0 12px;padding:8px 10px;border:1px solid var(--warn);color:var(--warn);background:var(--card);font-size:12px}
.row{display:grid;grid-template-columns:1fr 1.4fr;gap:10px;align-items:center;padding:8px 10px;margin-bottom:8px;border:1px solid var(--line);background:var(--card)}
.fil{display:flex;align-items:center;gap:8px;min-width:0}
.dot{width:22px;height:22px;border-radius:50%;border:1px solid var(--line);display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:700;flex:none}
.ft{min-width:0}
.ft b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ft small{color:var(--mut)}
select{width:100%;padding:6px 8px;background:var(--bg);color:var(--fg);border:1px solid var(--line);font:inherit}
footer{padding:10px 16px;border-top:1px solid var(--line);display:flex;justify-content:flex-end;gap:8px}
button{padding:7px 14px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:inherit;cursor:pointer}
button.go{background:var(--acc);border-color:var(--acc);color:var(--accfg);font-weight:600}
button:disabled{opacity:.45;cursor:default}
</style></head><body>
<header><h1>multiACE+ preflight</h1><small id="fn"></small></header>
<main><div id="note" class="note" hidden></div><div id="rows"></div></main>
<footer><button id="cancel" type="button">Cancel</button><button id="ok" class="go" type="button">Apply &amp; print</button></footer>
<script>
const BOOT = __BOOT__;
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function ink(c){ const h = String(c||"").replace(/^#/,""); if(h.length<6) return "#fff";
  return (parseInt(h.slice(0,2),16)*299 + parseInt(h.slice(2,4),16)*587 + parseInt(h.slice(4,6),16)*114)/1000 > 150 ? "#000" : "#fff"; }
$("fn").textContent = BOOT.filename || "";
if (BOOT.reason) { $("note").hidden = false; $("note").textContent = BOOT.reason; }
const picked = Object.assign({}, BOOT.defaults || {});
function labelOf(x){
  const loc = x.kind === "pin" ? ("Feeder T" + (x.head + 1)) : ("MMU " + (x.ace + 1) + " S" + (x.slot + 1) + " (T" + (x.head + 1) + ")");
  return loc + " — " + (x.material || "?") + (x.color ? " " + x.color : "") + (x.name ? " · " + x.name : "");
}
function render(){
  $("rows").innerHTML = BOOT.filaments.map(f => {
    const t = String(f.t), cur = picked[t] || "";
    const opts = ['<option value="">-- select spool --</option>'].concat(BOOT.targets.map(x =>
      '<option value="' + esc(x.id) + '"' + (cur === x.id ? " selected" : "") + '>' + esc(labelOf(x)) + '</option>'
    )).join("");
    return '<div class="row"><div class="fil"><span class="dot" style="background:' + esc(f.hex || "#444") + ';color:' + ink(f.hex) + '">' + (f.t + 1) + '</span>' +
      '<div class="ft"><b>' + esc(f.material || "?") + ' ' + esc(f.name || f.hex || "") + '</b><small>T' + (f.t + 1) + '</small></div></div>' +
      '<select data-t="' + t + '">' + opts + '</select></div>';
  }).join("");
  document.querySelectorAll("select[data-t]").forEach(s => s.onchange = () => { picked[s.dataset.t] = s.value; check(); });
  check();
}
function check(){
  $("ok").disabled = !BOOT.filaments.every(f => !!picked[String(f.t)]);
}
$("cancel").onclick = () => window.orca.postMessage({action:"cancel"});
$("ok").onclick = () => window.orca.postMessage({action:"ok", assignment: picked});
render();
</script></body></html>
"""


def _get_ui():
    try:
        import orca
        return orca.host.ui
    except Exception:
        return None


def _pick_assignment(report, reason="", cancelled=None):
    """Open a modal picker window so the user can assign each slicer filament to a loaded multiACE target."""
    ui = _get_ui()
    if ui is None:
        raise PrinterError(reason or tr(MISMATCH))
    targets = [t for t in (report.get("targets") or []) if isinstance(t, dict) and t.get("id") and not t.get("ghost")]
    filaments = [f for f in (report.get("slicer_colors") or []) if isinstance(f, dict) and type(f.get("t")) is int]
    if not targets or not filaments:
        raise PrinterError(tr(INVALID))
    plan = (report.get("plans") or {}).get("loadout") or {}
    defaults = {}
    target_ids = {t["id"] for t in targets}
    for row in plan.get("mapping") or []:
        if isinstance(row, dict) and type(row.get("t")) is int and row.get("target_id") in target_ids:
            defaults[str(row["t"])] = row["target_id"]
    boot = {"filename": report.get("filename") or "", "reason": reason or "",
            "filaments": filaments, "targets": targets, "defaults": defaults}
    boot_json = json.dumps(boot).replace("<", "\u003c").replace(">", "\u003e").replace("&", "\u0026")
    html = _PICKER_HTML.replace("__BOOT__", boot_json, 1)
    inbox = queue.Queue()
    win = ui.create_window(
        html=html, title="multiACE+ — select spools", width=680, height=480,
        on_message=lambda msg: inbox.put(msg),
        on_close=lambda: inbox.put({"action": "cancel"}),
        style=ui.WINDOW_MODAL,
    )
    deadline = time.monotonic() + PICKER_TIMEOUT
    try:
        while True:
            if cancelled and cancelled():
                raise UploadCancelled()
            if time.monotonic() >= deadline:
                raise PrinterError(tr(FAILED) % "selection timeout")
            try:
                msg = inbox.get(timeout=0.15)
            except queue.Empty:
                if not win.is_open():
                    raise UploadCancelled()
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("action") == "cancel":
                raise UploadCancelled()
            if msg.get("action") == "ok":
                raw = msg.get("assignment") or {}
                assignment = {}
                for f in filaments:
                    k = str(f["t"])
                    tid = raw.get(k)
                    if not isinstance(tid, str) or tid not in target_ids:
                        raise PrinterError(tr(INVALID))
                    assignment[k] = tid
                return assignment
    finally:
        try:
            win.close()
        except Exception:
            pass


def _resolve_assignment(path, report, live, require_token, options, cancelled):
    select_mode = (options or {}).get("multiace_select") or "auto"
    tolerance = (options or {}).get("multiace_tolerance") or "exact"
    if select_mode == "manual":
        return _pick_assignment(report, "", cancelled)
    try:
        nozzle_kinds = _requirements(path, report)
        return _plan(report, live, nozzle_kinds, require_token=require_token, tolerance=tolerance)
    except _MismatchError as e:
        if select_mode == "on_mismatch":
            return _pick_assignment(report, str(e), cancelled)
        raise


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
    except Exception as e:
        raise _LocalUnavailable(str(e)) from e


def _rewrite_local(client, path, live, end, cancelled, options):
    core, pp = _load_local_engine(client, end, cancelled)
    _check(cancelled, end)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            colors, types_, naces, _used, plan_proxy, meta, header = core.parse_meta(pp, fh, with_header=True)
        report = core.build_report(
            pp, slicer_colors=colors, slicer_types=types_, num_aces=naces,
            plan_proxy=plan_proxy, live_slots=live["live_slots"], head_ctx=live["head_ctx"],
            token="", filename=os.path.basename(path), size=os.path.getsize(path),
            meta=meta, header_text=header, cost_params=live["cost_params"], estimate_capture={},
        )
    except Exception as e:
        raise _LocalUnavailable(str(e)) from e
    try:
        assignment = _resolve_assignment(path, report, live, False, options, cancelled)
    except (PrinterError, UploadCancelled):
        raise
    except (TypeError, AttributeError, KeyError) as e:
        raise PrinterError(tr(INVALID)) from e
    if _snapshot(client, end, cancelled) != live:
        raise PrinterError(tr(CHANGED))

    def set_stage(st, pc):
        _check(cancelled, end)

    tag = os.urandom(6).hex()
    tmp_a = path + ".ma_a-" + tag
    tmp_b = path + ".ma_b-" + tag
    journal = core.restore_journal(pp) if hasattr(core, "restore_journal") else None
    run = getattr(core, "run_journaled", None) or (lambda jj, fn, *a, **k: fn(*a, **k))
    try:
        final = run(
            journal, core.rewrite_pipeline,
            pp, src_path=path, tmp_a=tmp_a, tmp_b=tmp_b,
            slicer_colors=colors, slicer_types=types_, num_aces=naces,
            live_slots=live["live_slots"], head_ctx=live["head_ctx"],
            mode="head", remap_override=None,
            head_assignment=assignment, head_plan="loadout", meta=meta,
            set_stage=set_stage, head_scope="all",
        )
        if journal is not None:
            other = tmp_b if final == tmp_a else tmp_a
            final = core.finish_restore(journal, path, final, other)
        with open(final, "rb") as fh:
            if PROCESSED_MARKER not in fh.read(512 * 1024):
                raise PrinterError(tr(INVALID))
        _check(cancelled, end)
        if _snapshot(client, end, cancelled) != live:
            raise PrinterError(tr(CHANGED))
        os.replace(final, path)
    except (PrinterError, UploadCancelled):
        raise
    except Exception as e:
        raise _LocalUnavailable(str(e)) from e
    finally:
        for tmp in (tmp_a, tmp_b):
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    return {"origin": _origin(client), "live": live, "assignment": assignment}


def _rewrite_remote(client, path, live, size, end, cancelled, options):
    eject_supported = _compat(client, end, cancelled)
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
        assignment = _resolve_assignment(path, report, live, True, options, cancelled)
    except (PrinterError, UploadCancelled):
        raise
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
        os.replace(stage, path)
    finally:
        if os.path.exists(stage):
            os.remove(stage)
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


def rewrite(client, path, cancelled=None, options=None):
    """Prepare a private copy atomically (local engine first, remote API fallback); return its start guard."""
    end = time.monotonic() + DEADLINE
    _check(cancelled, end)
    live = _snapshot(client, end, cancelled)
    size = os.path.getsize(path)
    if not 0 < size <= MAX_FILE:
        raise PrinterError(tr(INVALID))
    try:
        return _rewrite_local(client, path, live, end, cancelled, options)
    except _LocalUnavailable:
        return _rewrite_remote(client, path, live, size, end, cancelled, options)
