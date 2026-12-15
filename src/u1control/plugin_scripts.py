"""Scripts, Spooler reads and remembered preset matches (matches.json, filmatch).

Moved out of plugin.py so every module stays well under Orca Cloud's 150 kB review limit. Every plugin name
is read through P, the plugin module itself, so it behaves exactly as when it lived there (tests patch plugin names)."""

import json
import os
import re
import threading

from plugin_globals import current as P   # the plugin's globals: set by plugin.py right before it imports this


def _selected_u1():
    bundle = P.orca.host.preset_bundle()
    preset = bundle.current_printer_preset()
    host = P.clean(preset.config_value("print_host")) or P.clean(bundle.full_config_value("print_host"))
    key = P.clean(preset.config_value("printhost_apikey")) or P.clean(bundle.full_config_value("printhost_apikey"))
    cfg = P.get_store(None).effective()
    if cfg["snapmaker_cloud"]:   # the tab's U1 is the account's, whatever the preset says (a system preset can't be moved)
        cloud = P.cloud_client(cfg)
        if cloud is not None:
            return cloud
        if P.gateway_enabled(cfg):
            return P.snapcloud.Gateway()
        raise ValueError(P.cloud_setup_reason())
    if P.on_bridge(host) or P.host_of(host) == P.snapcloud.HOST:   # as the bridge sends: the account's U1 when chosen
        cloud = P.cloud_client(cfg)
        if cloud is not None:
            return cloud
        if P.cloud_chosen(cfg) or P.host_of(host) == P.snapcloud.HOST:
            raise ValueError(P.tr(P.snapid.SIGNED_OUT))
    host, key = P.direct_address(host, key, preset.name)
    if not host:
        raise ValueError(P.tr("Select your Snapmaker U1 printer and set its IP (Wi-Fi icon next to the printer)."))
    return P.Moonraker(host, key, timeout=5)


def on_ui_thread(fn):
    """fn() run on OrcaSlicer's UI thread through queue_on_main, from a worker thread (a script, a preset job); its
    result, or its exception raised here. Waits at most UI_WAIT seconds; on the main thread fn runs at once. Without queue_on_main (OrcaSlicer hands it only to a
    printer agent it has created) fn runs here: after start-up the presets are loaded, so this is the old behaviour,
    not the load-time race."""
    queue = P._queue_on_main
    if queue is None or threading.current_thread() is threading.main_thread():   # already on it: never wait on itself
        return fn()
    box, done = {}, threading.Event()

    def task():
        try:
            box["value"] = fn()
        except Exception as e:   # handed back to the worker
            box["error"] = e
        finally:
            done.set()
    queue(lambda: P.call_safely("script", task))
    if not done.wait(P.UI_WAIT):
        raise TimeoutError(P.tr("OrcaSlicer did not answer in time; try again"))
    if "error" in box:
        raise box["error"]
    return box["value"]


class CheckConnection(P.orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Check U1 connection"

    def execute(self):
        P.use_language()
        try:
            client = P.on_ui_thread(P._selected_u1)
            info, ext_status = P.run_off_thread(lambda: (client.info(), P.ext.Extended(client).status()))
            heads = P.run_off_thread(lambda: P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))["heads"])
        except Exception as e:
            return P.orca.ExecutionResult.skipped(P.tr("Couldn't reach the U1: %s") % e)
        return P.orca.ExecutionResult.success("%s. %s" % P.u1_lines(client.address, info, ext_status, heads))


def u1_lines(address, info, ext_status, heads):
    """(firmware line, toolheads line): Check U1 connection and the setup guide's Connection step."""
    fw = P.u1.detect_firmware(info, ext_status)   # as the tab does: the version alone misses some Extended builds
    loaded = ", ".join("T%d %s" % (h["index"] + 1, ("%s %s" % (h["type"], h["colour"] or "")).strip()
                                   if h["loaded"] else P.tr("not named") if h.get("unnamed") else P.tr("empty")) for h in heads)
    about = P.tr("U1 at %s (Extended Firmware %s)") if fw["kind"] == "extended" else P.tr("U1 at %s (official firmware %s)")
    return about % (address, fw["version"]), loaded


def u1_report(client):
    """(firmware line, toolheads line, heads) of the U1 `client` reaches, on the caller's thread. Network errors
    propagate."""
    info, ext_status = client.info(), P.ext.Extended(client).status()
    heads = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))["heads"]
    return P.u1_lines(client.address, info, ext_status, heads) + (heads,)


def spooler_dir():
    """Spooler's data folder, from the plugin's storage folder or, before OrcaSlicer gave it (it answers only inside a
    plugin callback), from where this plugin is installed: both are under <data dir>/orca_plugins."""
    try:
        return P.spooler_bridge.data_dir(P._storage() or os.path.dirname(os.path.abspath(P.__file__)))
    except Exception:
        return ""


def spooler_keeping_slots():
    try:
        preset = P.orca.host.preset_bundle().current_printer_preset()
        labels = (P.clean(preset.config_value("printer_model")), P.clean(preset.name))
    except Exception:
        labels = ()
    return P.spooler_bridge.keep_slots_active(P.spooler_bridge.read_json(P.spooler_dir(), P.spooler_bridge.KEEP_SLOTS_FILE),
                                            P.time.time(), labels)


def filament_meta(full=True):
    """Spooler-relevant facts about every filament preset (colour and compatibility only when full)."""
    collection = P.orca.host.preset_bundle().filaments
    out = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        meta = {"name": preset.name, "bundle_id": getattr(preset, "bundle_id", "") or ""}
        if full:
            colours = (P.spooler_bridge.as_list(preset.config_value("default_filament_colour"))
                       or P.spooler_bridge.as_list(preset.config_value("filament_colour")))
            vendor = P.spooler_bridge.as_list(preset.config_value("filament_vendor"))
            meta.update(compatible_printers=P.spooler_bridge.as_list(preset.config_value("compatible_printers")),
                        colour=colours[0] if colours else "", vendor=vendor[0] if vendor else "")
        out.append(meta)
    return out


def filament_catalog():
    """(Spooler presets, printer label) for the Device tab's tray ids; UI thread, no I/O. Presets: the Spooler
    presets OrcaSlicer counts as compatible with the selected printer, the only ones its sync from AMS loads, as
    spooler_bridge.tray_filament_id meta."""
    bundle = P.orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    collection = bundle.filaments
    presets = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        # is_compatible defaults to False here and in user_presets: OrcaSlicer 2.5 binds it, and a host that doesn't
        # can't say a preset suits the printer, which sync from AMS (is_compatible) and a link both need.
        if (getattr(preset, "bundle_id", "") or "") != P.spooler_bridge.BUNDLE_ID or not getattr(preset, "is_compatible", False):
            continue
        first = lambda key: (P.spooler_bridge.as_list(preset.config_value(key)) or [""])[0]   # noqa: E731
        presets.append({"name": preset.name, "bundle_id": P.spooler_bridge.BUNDLE_ID, "vendor": first("filament_vendor"),
                        "colour": first("default_filament_colour") or first("filament_colour")})
    return presets, P.clean(printer.config_value("printer_model")) or printer.name


def preset_index():
    """UI thread, no I/O: the filament presets compatible with the selected printer, {name: {"file", "inherits",
    "user"}}, for trays.preset_filament."""
    collection = P.orca.host.preset_bundle().filaments
    out = {}
    for i in range(collection.size()):
        preset = collection.preset(i)
        if getattr(preset, "is_compatible", False):
            out[preset.name] = {"file": getattr(preset, "file", "") or "", "inherits": P.clean(preset.config_value("inherits")),
                                "user": bool(preset.is_user())}
    return out


def user_presets():
    """UI thread, no I/O: the filament presets a Spoolman preset link may name, the user's own (not system or
    default, not a plugin's `_local/` one) and compatible with the selected printer: [{"name", "file", "inherits"}]."""
    collection = P.orca.host.preset_bundle().filaments
    out = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        if preset.name.startswith("_local/") or not getattr(preset, "is_compatible", False) or not preset.is_user():   # default: filament_catalog
            continue
        out.append({"name": preset.name, "file": getattr(preset, "file", "") or "",
                    "inherits": P.clean(preset.config_value("inherits"))})
    return out


def _user_presets_safe():
    """user_presets(), or [] when OrcaSlicer won't answer (logged once): a link problem never stops the rest."""
    try:
        return P.user_presets()
    except Exception as e:
        if "user_presets" not in P._logged_once:
            P._logged_once.add("user_presets")
            P.log("user filament presets not readable (%r); Spoolman preset links are ignored" % e)
        return []


def linked_preset(name, presets):
    """The user_presets() entry a spool's orca_filament_preset names: the exact name, else the only one equal
    ignoring case; None when there is none."""
    if not name:
        return None
    exact = [p for p in presets if p["name"] == name]
    loose = exact or [p for p in presets if p["name"].casefold() == name.casefold()]
    return loose[0] if len(loose) == 1 else None


def linked_filament_id(spool, presets):
    """filament_id a tray reports for a spool linked to a standalone user preset, or "". OrcaSlicer's sync from AMS
    (PresetBundle::sync_ams_list) loads only a preset that is its own base: one that inherits has its parent's id
    and the sync would load the parent. Reads the preset's file (OrcaSlicer's API doesn't show filament_id)."""
    preset = P.linked_preset((spool or {}).get("orca_preset"), presets)
    if not preset or preset["inherits"] or not preset["file"]:
        return ""
    path = preset["file"]
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        mtime = None
    cached = P._file_ids.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with P.open(path, encoding="utf-8") as f:
            fid = json.load(f).get("filament_id")
        fid = fid.strip() if isinstance(fid, str) else ""
    except (OSError, ValueError, AttributeError) as e:   # not cached: a passing failure (a half-written file) is read again
        if path not in P._file_misses:   # logged once until it reads again
            P.log("agent: %s not readable (%s); the tray keeps its usual id" % (path, e))
        P._file_misses.add(path)
        return ""
    P._file_misses.discard(path)
    P._file_ids[path] = (mtime, fid)
    return fid


def link_notice(slot, name, presets):
    """The notice for a toolhead whose orca_filament_preset names no usable preset, once per name per session
    (Apply and AMS sync share it); "" when it is fine or was said already."""
    if not name:
        return ""
    if P.linked_preset(name, presets):
        P._links_warned.discard(name)   # fixed: if it breaks again, say so again
        return ""
    if name in P._links_warned:
        return ""
    P._links_warned.add(name)
    if sum(p["name"].casefold() == name.casefold() for p in presets) > 1:
        return P.tr("T%d: several user presets match \"%s\" ignoring case; write the exact name. The usual preset is used") % (slot, name)
    return P.tr("T%d: no compatible user preset \"%s\" in OrcaSlicer, so the usual preset is used") % (slot, name)


def notify(text):
    """UI thread: an OrcaSlicer notification."""
    ui = P.orca.host.ui
    ui.push_notification(ui.NotificationLevel.RegularNotificationLevel, text)


def spooler_state():
    """{"installed", "presets", "url"}: is the Spooler plugin around (its bundle, presets or settings file)?"""
    return dict(P.ui_read("spooler", P._spooler_state, lambda: P._spooler_state(host=False)))


def _remember_reads():
    """UI thread: what the page in the Device tab shows from OrcaSlicer, read now (ui_read keeps it)."""
    for read in (P.preset_address, P.spooler_state, P.pipeline_state):
        try:
            read()
        except Exception:   # kept as the answer too
            pass


def _spooler_state(host=True):
    """host=False: from Spooler's settings file only (the Device tab's page before the UI thread read the presets)."""
    ids, meta = [], []
    try:
        ids = list(P.orca.host.preset.bundles.list_ids()) if host else []
    except Exception:
        pass
    try:
        meta = P.filament_meta(full=False) if host else []
    except Exception:
        pass
    try:
        has_file = os.path.exists(os.path.join(P.spooler_dir(), P.spooler_bridge.SETTINGS_FILE))
    except Exception:
        has_file = False
    return {**P.spooler_bridge.detect(ids, meta, has_file), "url": P.spooler_bridge.URL}


def bound_spool_lookup(svc):
    """toolhead index -> the Spoolman spool bound to it (as the service last loaded it), or None."""
    def lookup(index):
        wanted = svc.bindings.get(index) if svc else None
        return next((s for s in (svc.spools if svc else []) if s["id"] == wanted), None)
    return lookup


def spooler_preference(presets, bound, printer_label=""):
    """`preference` hook for pick_filament_preset: the Spooler preset of the head's bound spool."""
    profiles = P.spooler_bridge.read_json(P.spooler_dir(), P.spooler_bridge.PROFILES_FILE)
    problem = P.spooler_bridge.profiles_problem(profiles)
    if problem:
        P.log("Spooler's %s can't be used (%s); matching presets by colour" % (P.spooler_bridge.PROFILES_FILE, problem))

    def prefer(names, head, tag):
        spool = bound(head["index"])
        return P.spooler_bridge.preset_for_spool(presets, spool, profiles, printer_label) if spool else None
    return prefer


def _sync_reads(with_printer=True):
    """UI thread: what sync_project needs from the presets, as plain data (filament_meta, the selected printer's
    name, inherits and model when with_printer, and user_presets)."""
    meta = P.filament_meta()
    if not with_printer:
        return meta, None, P._user_presets_safe()
    printer = P.orca.host.preset_bundle().current_printer_preset()
    return meta, {"name": printer.name, "inherits": P.clean(printer.config_value("inherits")),
                  "model": P.clean(printer.config_value("printer_model"))}, P._user_presets_safe()


def match_paths():
    """(paths to read, Spooler's first; the path to write, "" when there is none)."""
    shared = os.path.join(P.spooler_dir(), P.filmatch.MATCHES_FILE) if P.spooler_dir() else ""
    own = os.path.join(P._storage(), P.filmatch.MATCHES_FILE) if P._storage() else ""
    spooler_on = bool(shared) and os.path.isfile(os.path.join(P.spooler_dir(), P.spooler_bridge.SETTINGS_FILE))
    return [p for p in (shared, own) if p], shared if spooler_on else own


def migrated_overrides(store):
    """profile_overrides (hand-written pins) copied once into matches.json, which takes their place: {} once copied,
    the pins themselves while they couldn't be (pick_filament_preset still honours them then)."""
    cfg = store.effective()
    overrides = cfg.get("profile_overrides") or {}
    if cfg.get("overrides_migrated") or not overrides:
        return {}
    path = P.match_paths()[1]
    try:
        if not path:
            raise OSError("no folder to keep matches.json in")
        P.filmatch.remember(path, P.filmatch.overrides_as_matches(overrides))
    except Exception as e:
        P.log("profile_overrides not copied to matches.json yet (%r); still used as they are" % e)
        return overrides
    store.update({"overrides_migrated": True})
    P.log("profile_overrides copied to %s" % path)
    return {}


def _sub_words(text):
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _scoring_tag(head, tag, spool):
    """tag as the preset scoring reads it: when neither the printer nor the tag reports a sub-type, the sub-type words
    (filmatch.SUB_TYPE_WORDS) of the bound spool's name. Only for scoring: the remembered
    keys and pins keep the printer's own values. "Basic", which the scoring ignores, counts as no sub-type."""
    tag = tag or {}
    reported = P._sub_words(tag.get("sub_type") or head.get("sub_type")) - {"basic"}
    if reported or not spool:
        return tag
    words = [w for w in re.findall(r"[a-z0-9]+", str(spool.get("name") or "").lower()) if w in P.filmatch.SUB_TYPE_WORDS - {"basic"}]
    return {**tag, "sub_type": " ".join(dict.fromkeys(words))} if words else tag


def _fits(name, head, tag):
    """A preset of the toolhead's material (filmatch scores it at all)."""
    return bool(P.filmatch.rank_filament_presets([name], head, tag))


def _match_context(bound, preset_preference=None):
    """What head_match needs, read once for every toolhead (from a plugin thread)."""
    meta, printer, mine = P.on_ui_thread(P._sync_reads)
    if preset_preference is None and bound and printer is not None:
        presets = P.spooler_bridge.spooler_presets(meta, (printer["name"], printer["inherits"]))
        if presets:
            preset_preference = P.spooler_preference(presets, bound, printer["model"] or printer["name"])
    paths = P.match_paths()[0]
    return {"names": [m["name"] for m in meta], "colours": {m["name"]: m["colour"] for m in meta}, "mine": mine,
            "preference": preset_preference, "printer": (printer or {}).get("model") or (printer or {}).get("name") or "",
            "stores": [P.filmatch.load_matches(p) for p in paths]}


def head_match(ctx, head, tag, spool, overrides=None):
    """The preset sync_project applies to a toolhead, and why: {"name", "source", "score", "reasons", "confident",
    "candidates", "keys", "remembered_key"}. source: "linked" (the spool's orca_filament_preset), "remembered" (picked
    by hand; for a bound spool with a Spooler preset only one remembered for that spool or its tag), "spooler" (Spooler's
    preset of the bound spool), "auto" (the best score) or "none"."""
    tag = tag or {}
    names = ctx["names"]
    ranked = P.filmatch.rank_filament_presets(names, head, P._scoring_tag(head, tag, spool), colours=ctx["colours"])
    keys = P.filmatch.toolhead_keys(head, tag, (spool or {}).get("id"))
    linked = P.linked_preset((spool or {}).get("orca_preset"), ctx["mine"])
    name, source, used = (linked["name"], "linked", "") if linked else ("", "", "")
    spooler_first = bool(spool and ctx["preference"] and ctx["preference"](names, head, tag))
    for key in keys if not name else ():
        if spooler_first and key.startswith("mat:"):
            break   # a bound spool's Spooler preset is more specific than a pick remembered for a whole vendor + material
        name = next((n for n in P.filmatch.recall(ctx["stores"], [key], ctx["printer"]) if n in names and P._fits(n, head, tag)), "")
        if name:
            source, used = "remembered", key
            break
    if not name:
        pinned = P.override_name(names, head, tag, overrides)
        chosen = ctx["preference"](names, head, tag) if ctx["preference"] and not pinned else None
        name = pinned or (chosen if chosen in names else "") or (ranked[0]["name"] if ranked else "")   # pick_filament_preset, scored as ranked
        source = "remembered" if pinned else "spooler" if chosen and chosen == name else "auto" if name else "none"
    row = next((r for r in ranked if r["name"] == name), {})
    return {"name": name, "source": source, "score": row.get("score"), "reasons": row.get("reasons") or [],
            "confident": source != "auto" or P.filmatch.confident(ranked, P.filmatch.PRESET_MARGIN),
            "candidates": ranked[:P.MATCH_CHOICES], "keys": keys, "remembered_key": used}


def _loaded_heads(heads, tags):
    for head in heads:
        tag = (tags[head["index"]] if head["index"] < len(tags or []) else None) or None
        if head["loaded"] or tag:
            yield head, tag


def preset_matches(view, bound, overrides=None):
    """[{"head", ...head_match, "shown"}] for each loaded toolhead (a plugin thread): what the toolhead cards show."""
    if not view:
        return []
    ctx = P._match_context(bound)
    out = []
    for head, tag in P._loaded_heads(view["heads"], view["rfid"]):
        spool = bound(head["index"]) if bound else None
        match = {k: v for k, v in P.head_match(ctx, head, tag, spool, overrides).items() if k != "keys"}
        out.append({"head": head["index"], **P._with_shown(match)})
    return out


def _with_shown(match):
    """match with "shown", the name the card shows, on it and on each candidate (Spooler's presets as Spooler/<preset>);
    the page picks by the real name."""
    shown = P.spooler_bridge.shown_names([match["name"]] + [c["name"] for c in match["candidates"]])
    return {**match, "shown": shown[match["name"]],
            "candidates": [{**c, "shown": shown[c["name"]]} for c in match["candidates"]]}


def pick_preset(view, bound, index, name, overrides=None):
    """A toolhead card's Change: remember name for what toolhead `index` holds (its most specific key) on this
    printer; None forgets the choice made by hand. Raises ValueError for a preset that doesn't fit."""
    heads = (view or {}).get("heads") or []
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(heads):
        raise ValueError(P.tr("no such toolhead"))
    ctx = P._match_context(bound)
    head = heads[index]
    tags = view.get("rfid") or []
    tag = (tags[index] if index < len(tags) else None) or None
    match = P.head_match(ctx, head, tag, bound(index) if bound else None, overrides)
    paths, write = P.match_paths()
    if name is None:
        for path in [p for p in paths if os.path.isfile(p)] if match["remembered_key"] else ():   # never makes Spooler's folder
            P.filmatch.remember(path, {match["remembered_key"]: ""}, ctx["printer"])
            P.filmatch.remember(path, {match["remembered_key"]: ""})
        return
    if not isinstance(name, str) or name not in ctx["names"] or not P._fits(name, head, tag or {}) or not match["keys"] or not write:
        raise ValueError(P.tr("that preset doesn't fit what T%d holds") % (index + 1))
    P.filmatch.remember(write, {match["keys"][0]: name}, ctx["printer"])


def ace_arg(view):
    """sync_project's ace keyword, only with multiACE: a sync_project without it still takes the call."""
    return {"ace": view["ace"]} if view.get("ace") else {}


def sync_project(heads, tags, overrides=None, preset_preference=None, bound=None, ace=None):
    """Each loaded toolhead's preset (head_match: the bound spool's linked user preset, the one picked by hand, Spooler's,
    then the best match) and colour into project slot n+1, through the shared projectsync (the U1 prints by tool
    number, so an empty head leaves its slot alone). With multiACE (ace: u1.ace_view) the slots are its tool numbers
    instead, unit * 4 + slot, then in head mode the side-feeder toolheads. Returns (done, problems): projectsync's
    [slot, preset] and [code, value] pairs, with ["note", text] for a toolhead's linked preset that can't be used.
    Plugin thread."""
    ctx = P._match_context(bound, preset_preference)
    notes = []

    def from_head(head, tag):
        spool = bound(head["index"]) if bound else None
        notice = P.link_notice(head["index"] + 1, (spool or {}).get("orca_preset"), ctx["mine"])
        if notice:
            notes.append(["note", notice])
        # the bound spool's colour first: it is the one the preset was picked for (a Spooler preset is per spool),
        # while a head whose colour was never set on the printer reports a default white
        return {"loaded": True, "type": (tag or {}).get("type") or head.get("type") or "",
                "preset": P.head_match(ctx, head, tag, spool, overrides)["name"],
                "colour": (spool or {}).get("colour") or (tag or {}).get("colour") or head["colour"]}

    if ace and ace.get("units"):
        printer = [{"loaded": False} for _ in range(4 * (max(u["index"] for u in ace["units"]) + 1))]
        for u in ace["units"]:
            for n, sl in enumerate((u.get("slots") or [])[:4]):
                if P.agent.ace_slot_loaded(sl):
                    slot = {"index": u["index"] * 4 + n, "loaded": True, "vendor": sl.get("brand") or "",
                            "type": sl.get("material") or "PLA", "sub_type": "", "colour": sl.get("colour")}
                    printer[slot["index"]] = {"loaded": True, "type": slot["type"], "colour": sl.get("colour") or "",
                                              "preset": P.head_match(ctx, slot, None, None, overrides)["name"]}
        direct = {h["index"] for h in P.agent.ace_direct_heads(ace, heads)}
        printer += [from_head(head, tag) for head, tag in P._loaded_heads(heads, tags) if head["index"] in direct]
    else:
        printer = [{"loaded": False} for _ in range(max((h["index"] + 1 for h in heads), default=0))]
        for head, tag in P._loaded_heads(heads, tags):
            printer[head["index"]] = from_head(head, tag)
    project = P.on_ui_thread(P._project_filaments) or [{} for _ in printer]
    # A mixed colour's virtual slots sit after the physical ones and have no preset or colour of their own to set: only
    # the physical prefix is planned (a toolhead past it is a missing slot, projectsync's "add slots" note), none moved.
    project = project[:next((i for i, p in enumerate(project) if p.get("mixed")), len(project))]
    done, problems = P.projectsync.apply(P.projectsync.plan(printer, project, keep_positions=True), P.orca, log=P.log)
    return done, notes + problems


def _project_filaments():
    """UI thread: the project's filaments [{"preset", "colour"}], slot 1 first, with "mixed": True on a mixed colour's
    virtual slot (filament_is_mixed; no flag, an older OrcaSlicer or an unreadable one: all physical); None when this
    OrcaSlicer can't say (then every loaded toolhead's slot is set)."""
    try:
        bundle = P.orca.host.preset_bundle()
        names = list(bundle.current_filament_preset_names())
        colours = P.spooler_bridge.as_list(bundle.full_config_value("filament_colour"))
    except Exception as e:
        P.log("project sync: project filaments not read (%r)" % e)
        return None
    try:
        mixed = P.gcode.mixed_slots({"filament_is_mixed": bundle.full_config_value("filament_is_mixed")})
    except Exception as e:
        P.log("project sync: mixed filaments not read (%r)" % e)
        mixed = set()
    return [{"preset": n, "colour": colours[i] if i < len(colours) else "", **({"mixed": True} if i in mixed else {})}
            for i, n in enumerate(names)]


def sync_result(done, problems):
    """(one short line for the toast or Plugins > Run, its tone): projectsync's summary (no preset names, no raw errors),
    then a toolhead's unusable linked preset. success when it all went in, warn when something is left to do by hand,
    error only when a filament couldn't be set, info when nothing needed changing."""
    said = P.projectsync.summary(done, [p for p in problems if p[0] != "note"], P.i18n.language())
    notes = [p[1] for p in problems if p[0] == "note"]
    tone = {"ok": "success" if done else "info", "warn": "warn", "error": "error"}[said["severity"]]
    if notes and tone in ("success", "info"):
        tone = "warn"
    return " ".join([said["text"]] + notes), tone


class SyncHeadsToProject(P.orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Sync U1 toolheads to project filaments"

    def execute(self):
        P.use_language(self)
        try:
            client = P.on_ui_thread(P._selected_u1)
            view = P.run_off_thread(lambda: P.u1.with_ace_labels(P.u1.summarize(client.query(P.u1.STATUS_OBJECTS)), client))
        except Exception as e:
            return P.orca.ExecutionResult.skipped(P.tr("Couldn't reach the U1: %s") % e)
        try:   # settings another window holds, OrcaSlicer not answering in time, a preset read: said, not raised
            overrides = P.migrated_overrides(P.get_store(self))
            done, problems = P.sync_project(view["heads"], view["rfid"], overrides, bound=P.bound_spool_lookup(P._service),
                                           **P.ace_arg(view))
        except Exception as e:
            P.log("sync toolheads to project failed: %r" % (e,))
            return P.orca.ExecutionResult.skipped(P.tr("Couldn't update the project filaments"))
        return P.orca.ExecutionResult.success(P.sync_result(done, problems)[0])


def tuning_changes(preset_name, current):
    """[(key, old, new)] to bring the active U1 process preset to Snapmaker Orca's values.
    current: key -> value as the preset has it."""
    changes = [(k, current.get(k), v) for k, v in P.FORK_PROCESS_TUNING if str(current.get(k)) != v]
    # Upstream 2.5 bug: "0.18 Standard @Snapmaker U1 (0.6 nozzle)" ships layer_height 0.25.
    if preset_name.startswith("0.18 ") and str(current.get("layer_height")) == "0.25":
        changes.append(("layer_height", "0.25", "0.18"))
    return changes


def _tuning_reads():
    """UI thread: (process preset name, tuning_changes) for the selected U1, or (None, []) when it is not a U1."""
    bundle = P.orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    if not P.is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
        return None, []
    process = bundle.current_process_preset()
    keys = [k for k, _ in P.FORK_PROCESS_TUNING] + ["layer_height"]
    return process.name, P.tuning_changes(process.name, {k: bundle.full_config_value(k) for k in keys})


class ApplyForkTuning(P.orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Apply Snapmaker Orca U1 process tuning"

    def execute(self):
        P.use_language()
        try:
            name, changes = P.on_ui_thread(P._tuning_reads)   # the presets are read on the UI thread; the write below not
        except TimeoutError as e:
            return P.orca.ExecutionResult.skipped(str(e))
        if name is None:
            return P.orca.ExecutionResult.skipped(P.tr("Select a Snapmaker U1 printer first."))
        if not changes:
            return P.orca.ExecutionResult.success(P.tr("\"%s\" already matches Snapmaker Orca.") % name)
        listing = "\n".join("  %s: %s -> %s" % c for c in changes)
        if P.orca.host.ui.message(P.tr("Change the process preset \"%s\" to Snapmaker Orca's U1 values?\n\n%s\n\n"
                                "The preset stays unsaved until you save it.") % (name, listing),
                                title="U1 Control", buttons="yes_no", icon="question") != "yes":
            return P.orca.ExecutionResult.skipped(P.tr("No changes made."))
        tx = P.orca.host.preset.process.begin_update("")
        for key, _, value in changes:
            tx.set(key, value)
        tx.commit()
        return P.orca.ExecutionResult.success(P.tr("Updated %d setting(s); save the preset to keep them.") % len(changes))
