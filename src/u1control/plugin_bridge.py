"""The print bridge and the U1 print setup (several U1s, print-host mode).

Moved out of plugin.py so every module stays well under Orca Cloud's 150 kB review limit. Every plugin name
is read through P, the plugin module itself, so it behaves exactly as when it lived there (tests patch plugin names)."""

import contextlib
import errno
import hashlib
import json
import os
import re
import threading

import towerless_ops
import wave7_ops
from plugin_globals import current as P   # the plugin's globals: set by plugin.py right before it imports this


def bridge_wanted(cfg):
    """Several saved U1s, or a preset already sent through the bridge (bridge_used): uploads must find it."""
    if P.external_setup(cfg):
        return False
    return len(cfg.get("printers") or []) >= 2 or bool(cfg.get("bridge_used")) or P.cloud_chosen(cfg)


def on_bridge(print_host):
    """A preset address that points at the print bridge (its running port, else the default one)."""
    running = P._bridge   # read once: sync_bridge may stop it on another thread
    return P.bridge.is_bridge(print_host, running.port if running is not None else None)


def bridge_key():
    folder = P._storage()
    return P.bridge.key_for(folder) if folder else ""


def bridge_target(cfg, routed=""):
    """{"name", "host", "api_key"} of the U1 an upload goes to: the one the print setup named (routed), else the one
    picked last, else Settings > Printer address. None when routed names a U1 U1 Control doesn't know (never sent to
    an address taken from a file alone) or none is known."""
    host, key = P.clean(cfg.get("host")), P.clean(cfg.get("api_key"))
    choices = P.settings.printer_choices(cfg, host, key) or ([{"name": "", "host": host, "api_key": key}] if host else [])
    if routed:
        return next((p for p in choices if P.settings.same_printer(p["host"], routed)), None)
    return P.settings.chosen_printer(cfg, choices)


def bridge_default(cfg, routed="", preset_name=None):
    """bridge_target, else (none known) a preset-only U1 the bridge sends to: the address a printer preset had before
    Snapmaker Cloud put it on the bridge (kept_host): the one `routed` names, else `preset_name`'s, else (None: no
    preset known on this thread) the only one kept. Never a guess between several (entries are never pruned)."""
    picked = P.bridge_target(cfg, routed)
    if picked is not None or P.kept_host(cfg) is None:
        return picked
    every = list(reversed((cfg.get("preset_hosts") or {}).values()))   # latest first
    if routed:
        kept = [k for k in every if P.settings.same_printer(k["host"], routed)]
    else:
        kept = [P.kept_host(cfg, preset_name)] if preset_name is not None else every[:1] if len(every) == 1 else []
    return next(({"name": "", "host": k["host"], "api_key": k.get("api_key", "")} for k in kept if k), None)


def direct_address(host, key, preset_name=None):
    """A preset's (print_host, key), with the bridge's address standing for the U1 it sends to by default, else
    (none known) for the U1 the preset `preset_name` sent to before Snapmaker Cloud put it on the bridge."""
    if not P.on_bridge(host):
        return host, key
    try:
        cfg = P.get_store(None).effective()
        picked = P.bridge_target(cfg) or (P.kept_host(cfg, preset_name) if preset_name is not None else None)
    except Exception as e:
        P.log("print bridge: no default U1 (%r)" % e)
        picked = None
    return (picked["host"], picked["api_key"]) if picked else ("", "")


def cloud_route(cloud):
    """Only route_id is written to the file. A new sign-in, even to the same U1, needs a fresh setup."""
    link = cloud.link
    return P.CLOUD_ROUTE + json.dumps([link.sn, cloud.device_id, P._cloud_owner(link.identity), link.since])


def _cloud_stored(cloud, name, uploaded):
    """Snapmaker Cloud's storage may store an upload under another name: its filament use waits for that one."""
    saved = P.agent.stored_name(uploaded, name)
    if saved != name:
        try:
            P.service().rename_job(P.snapcloud.host_for(cloud.link.sn), name, saved)
        except Exception as e:   # the print runs; only the filament booking is lost
            P.log("print bridge: filament use of %s not tracked as %s (%r)" % (name, saved, e))


def _recheck_after_upload(client, before, name, label, sent=None):
    """Right before a bridge print starts: the U1 read again. Busy now, a toolhead that changed (filament, colour,
    brand, spool, loaded) or a toolhead map that changed since `before`: Refused (409), the file stays on the U1 and
    nothing is started; OrcaSlicer shows what changed and the user prints again once it is right. Every toolhead is
    compared, not only the file's: the bridge has no toolhead map for the file. Returns the U1 now."""
    try:
        after = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))
    except P.PrinterError as e:   # the file is there; only the check (so the start) failed
        P.log("print bridge: %s stored on %s, not started: the check after the upload failed (%s)" % (name, client.address, e))
        raise P.bridge.Refused(409, P.tr("%s; the file is on the U1, nothing was started") % e) from None
    busy = after if P.u1.machine_busy(after) else before if P.u1.machine_busy(before) else None
    if busy:   # busy before (its part may still be on the bed) or now: stored, not started; OrcaSlicer shows why
        P.log("print bridge: %s stored on busy %s, not started" % (name, client.address))
        raise P.bridge.Refused(409, P.agent.busy_stored(label, busy))
    t = P.agent.changed_head(before["heads"], after["heads"], range(P.u1.TOOLHEADS))
    if t is not None:
        raise P.bridge.Refused(409, P.tr(P.agent.HEAD_CHANGED) % (t + 1, P.u1.head_change(before["heads"][t], after["heads"][t])))
    if before.get("ace") and after.get("ace") and before["ace"]["mode"] != after["ace"]["mode"]:
        raise P.bridge.Refused(409, P.tr(P.multiace_preflight.CHANGED))
    if P.agent.ace_route(before) != P.agent.ace_route(after) or (
            not sent and before.get("extruder_map") != after.get("extruder_map")):
        raise P.bridge.Refused(409, P.tr(P.MAP_CHANGED))
    if sent:
        if not P.agent.applied(after, *sent):
            raise P.bridge.Refused(409, P.tr(P.agent.SETUP_CHANGED))
    elif any(before.get(k) != after.get(k) for k in ("options", "tuning", "unload_heads", "used_heads")):
        raise P.bridge.Refused(409, P.tr(P.agent.SETUP_CHANGED))
    if P.u1.multiace(after) and P.u1.map_left_over(after):   # multiACE routes: U1 Control sent no map
        raise P.bridge.Refused(409, P.tr("%s; the file is on the U1, nothing was started") % P.tr(P.u1.MAP_LEFT_OVER))
    return after


PA_LINE_CHUNK = 64 * 1024   # the most of one line the PA scan holds: a longer line is skipped, never loaded whole


def _stored_pa_heads(path, gone):
    """The heads (0-based) whose PA gcode.stored_pressure_advance put into this file: its lines right after the first
    PRINT_START, with the plugin's own comment. Read as a stream, up to the end of that block (or the file's: without
    a PRINT_START there is none); UploadCancelled the moment gone() says OrcaSlicer cancelled, never an empty set."""
    heads = {name: t for t, name in enumerate(P.u1.EXTRUDERS)}
    line_re = re.compile(r"SET_PRESSURE_ADVANCE EXTRUDER=(\w+) ADVANCE=-?\d+\.\d{4}  "
                         + re.escape(P.gcode.MARK) + " spool pressure advance")
    found, started, mid = set(), False, False
    with open(path, "rb") as f:
        for n, raw in enumerate(iter(lambda: f.readline(PA_LINE_CHUNK), b"")):
            if n % 512 == 0 and gone():
                raise P.UploadCancelled()
            whole, mid = not mid, not raw.endswith(b"\n")   # `raw` is the start of a line, a long line's rest if not whole
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not started:
                started = whole and bool(P.gcode.PRINT_START_RE.match(text))
                continue
            m = line_re.fullmatch(text) if whole and not mid else None
            if not m or m.group(1) not in heads:
                break
            found.add(heads[m.group(1)])
    return found


def _stale_pa_head(path, before, after, gone):
    """The first head (0-based) whose nozzle type differs between the two reads of one send (`before` the upload,
    `after` it) and that has a PA line of the print setup in the file: that PA was picked for the other type's key.
    The file is read only then. None: nothing differs or applies; multiACE (the file stays as sliced) never refuses.
    A cancel seen at any point, the end of the read included, raises UploadCancelled before any answer: it is never
    "no PA found", and it comes before the nozzle message."""
    moved = [t for t in range(P.u1.TOOLHEADS)
             if P.agent.nozzle_kind(before["heads"][t]) != P.agent.nozzle_kind(after["heads"][t])]
    if not moved or P.u1.multiace(before) or P.u1.multiace(after):
        return None
    if gone():
        raise P.UploadCancelled()
    stored = _stored_pa_heads(path, gone)
    if gone():
        raise P.UploadCancelled()
    return next((t for t in moved if t in stored), None)


def _route_hosts(cfg):
    """Every address a route line's id may name (bridge.resolve_route): Settings > Printer address, the saved U1s,
    the U1s printer presets sent to before the bridge, and the Snapmaker Cloud U1s (CLOUD_ROUTE + serial)."""
    sn = (cfg.get("cloud_printer") or {}).get("sn")
    return ([P.clean(cfg.get("host"))] + [p["host"] for p in cfg.get("printers") or []]
            + [k.get("host", "") for k in (cfg.get("preset_hosts") or {}).values()]
            + [P.CLOUD_ROUTE + s for s in ([sn] if sn else []) + list(cfg.get("cloud_links_moved") or [])])


def _lan_upload_advice(step, status, uploaded, name):
    """Describe this attempt only. A timeout (including HTTP 408) or gateway error doesn't rule out acceptance."""
    if step == "query":
        return P.tr("The file was not sent.")
    refused = status is not None and 400 <= status < 500 and status != 408
    if step == "upload":
        if refused:
            return P.tr("The upload was refused. No print start was requested.")
        return P.moonraker.unconfirmed_upload_advice()

    confirmed = P.moonraker.upload_matches(uploaded, name)
    delivery = P.tr("The U1 confirmed receipt of the file.") if confirmed else P.tr("File delivery was not confirmed.")
    if refused:
        return P.tr("%s The start request was refused. Check this U1's status.") % delivery
    return P.tr("%s The print start was not confirmed. Printing may already be in progress. "
                "Check this U1's status. If in doubt, do not repeat the request.") % delivery


def _lan_upload_detail(picked, client, key, error):
    """Use this attempt's saved name. A printer can echo a URL or a key in its HTTP error message."""
    def clean(text):
        text = " ".join("…" if "://" in word or word.startswith("//") else word for word in text.split())
        for value in (key, picked["api_key"], getattr(client, "api_key", ""), picked.get("id")):
            if isinstance(value, str) and value:
                text = text.replace(value, "…")
        return text

    label = picked["name"]
    if not label or P.settings.same_printer(label, picked["host"]) or clean(label) != label:
        label = P.tr("U1 chosen for this upload")
    detail = clean(str(error))
    if error.status is not None and "HTTP %d" % error.status not in detail:
        detail = "HTTP %d — %s" % (error.status, detail)
    return label, detail


ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")   # a ZIP's first bytes: local entry, empty, split/spanned


def _is_zip(path):
    """The upload's own first bytes, whatever its name or plate: OrcaSlicer's 3MF export (Orca's "Use 3MF instead of
    G-code") is a ZIP. The bridge sends one plain G-code, so it never reads, extracts or picks a plate from it."""
    with open(path, "rb") as f:
        return f.read(4) in ZIP_SIGNATURES


def _bridge_upload(path, filename, plate_index, start, cancelled=None):
    """The bridge's thread: OrcaSlicer's upload to the U1 the print setup picked (bridge.route_line), else the default."""
    changed = towerless_ops.rewritten_file(path)
    # one upload, a Send or a refused one included: taken before anything below can refuse it
    tail = P._tail_lines(path)
    binding = towerless_ops.take_handoff(tail, _handoffs(), bound=True)
    cfg = P.get_store(None).effective()
    if P.external_setup(cfg):
        raise P.bridge.Refused(409, P.tr(P.EXTERNAL_SETUP))
    if _is_zip(path):   # before any route, destination or client: nothing is chosen or contacted
        raise P.bridge.Refused(415, P.tr("The U1 print bridge needs plain G-code. Turn off “Use 3MF instead of G-code” "
                                         "in the printer preset and send again."))
    key = P.bridge_key()
    route = P.bridge.routed_host(path, key, tail)
    preflight = any(line.startswith(P.bridge.PREFLIGHT) for line in tail)
    if not route and tail:   # partial, unsigned or ambiguous metadata must never select the default
        raise P.bridge.Refused(409, P.tr(P.agent.SETUP_CHANGED))
    set_up = bool(route)
    if route.startswith(P.CLOUD_ROUTE):
        cloud = P.cloud_client(cfg) if P.cloud_chosen(cfg) else None
        target = P.cloud_route(cloud) if cloud is not None else ""
        if not target or P.bridge.resolve_route(route, key, [target]) != target:
            raise P.bridge.Refused(409, P.tr(P.CLOUD_MOVED))
        routed = ""
    else:
        routed = P.bridge.resolve_route(route, key, P._route_hosts(cfg))
        cloud = P.cloud_client(cfg) if not routed else None
    if cloud is None and cfg.get("snapmaker_cloud") and not routed:
        raise P.bridge.Refused(409, P.cloud_setup_reason())
    picked = {"name": cloud.hostname, "host": P.snapcloud.HOST, "api_key": ""} if cloud is not None \
        else P.bridge_default(cfg, routed)
    if picked is None:
        raise P.bridge.Refused(409, P.tr("the U1 picked in the print setup is no longer in Settings > Printers; send again"))
    client = cloud or P.Moonraker(picked["host"], picked["api_key"], timeout=10)
    name = P.agent.upload_name(filename, path)
    label = picked["name"] or client.address
    preparing = False
    step, uploaded = "query", None
    try:
        try:
            view = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))
        except P.PrinterError:   # a new DHCP address: found again by its serial, else the error stands
            moved = P.relocated(picked) if cloud is None else None
            if moved is None:
                raise
            client = P.Moonraker(moved["host"], moved["api_key"], timeout=10)
            view = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))
        try:
            P.agent.refuse_running_name(view, name)
        except P.agent.JobError as e:
            raise P.bridge.Refused(409, str(e)) from None
        options = P.get_store(None).effective()
        mode = (view.get("ace") or {}).get("mode")
        confirmed = P.multiace_preflight.policy(options, mode)

        def check_policy():
            current = P.settings.preflight_options(P.get_store(None))
            if not P.multiace_preflight.matches(current, mode, confirmed):
                raise P.bridge.Refused(409, P.tr(P.multiace_preflight.FAILED) % P.tr(P.agent.SETUP_CHANGED))

        # Changed by an experimental feature: never where multiACE routes, its preflight on or off. multiACE switched on
        # during the upload is a changed toolhead map (_recheck_after_upload): nothing is started then either.
        if changed and P.u1.multiace(view):
            raise P.bridge.Refused(409, P.tr(towerless_ops.ACE_NOW))
        if changed and start and not binding:      # printed again later
            raise P.bridge.Refused(409, P.tr(towerless_ops.ALREADY))
        # the print setup showed the U1 busy, or found it so: stored, never started, the multiACE preparation neither
        stored = P.agent.stored_only(tail)
        prepared = P.agent.setup_marked(tail)
        sent = None
        if start and not stored and prepared:
            target = P.cloud_route(cloud) if cloud is not None else client.address
            sent = P.agent.verified_setup(path, tail, binding, target, view, True)
        # Send stores the file as sliced: the multiACE preparation is Print's
        if start and not stored:
            check_policy()
        head_preflight = start and not stored and P.multiace_preflight.enabled(options, view)
        if head_preflight and prepared:
            raise P.bridge.Refused(409, P.tr(P.multiace_preflight.CHANGED))
        if head_preflight and set_up and not preflight:
            raise P.bridge.Refused(409, P.tr(P.multiace_preflight.INVALID))
        if start and preflight and not head_preflight:
            raise P.bridge.Refused(409, P.tr(P.multiace_preflight.CHANGED))
        if head_preflight and cloud is not None:   # it reads the U1's own web server
            raise P.bridge.Refused(409, P.tr(P.cloudlink.LAN_ONLY))
        if head_preflight:
            preparing = True
            if cancelled is None or cancelled():
                raise P.bridge.Refused(409, P.tr(P.multiace_preflight.INVALID))
            if P.u1.machine_busy(view):
                raise P.bridge.Refused(409, P.tr("the U1 is busy; wait for it to finish first"))
            P.multiace_preflight.check_options(options)
            tmp = P.agent._copy_job(path, plate_index, os.path.join(P._storage(), P.JOBS_DIR))   # swept at load
            try:
                envelope = P.bridge.preflight_copy(path, tmp, P.bridge_key(), picked["host"])
                prefs, commands = {}, False
                if preflight and not envelope:
                    raise P.bridge.Refused(409, P.tr(P.multiace_preflight.INVALID))
                if envelope:
                    if envelope["selection"] != confirmed:
                        raise P.bridge.Refused(409, P.tr(P.multiace_preflight.FAILED) % P.tr(P.agent.SETUP_CHANGED))
                    if envelope["mode"] != view["ace"]["mode"]:
                        raise P.bridge.Refused(409, P.tr(P.multiace_preflight.CHANGED))
                    prefs, commands = envelope["prefs"], envelope["commands"]
                    allowed = {"SET_PRINT_PREFERENCES", "DEFECT_DETECTION_CONFIG", "SET_PURIFIER_MODE"}
                    if not isinstance(prefs, dict) or not isinstance(commands, list) \
                            or not all(isinstance(c, str) and c in allowed for c in commands) \
                            or P.u1.clean_prefs(prefs, frozenset(commands)) != prefs:
                        raise P.bridge.Refused(409, P.tr(P.multiace_preflight.INVALID))
                receipt = P.multiace_preflight.rewrite(client, tmp, cancelled, options=options, mode=view["ace"]["mode"])
                check_policy()
                name = P.agent.prepared_name(name)
                uploaded = client.upload(tmp, name, cancelled=cancelled, timeout=P.UPLOAD_TIMEOUT)
                P.multiace_preflight.uploaded_as(uploaded, name)
                P.multiace_preflight.revalidate(client, receipt, cancelled)
                before = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))
                if P.agent.ace_route(before) != P.agent.ace_route(view):
                    raise P.bridge.Refused(409, P.tr(P.multiace_preflight.CHANGED))
                if P.u1.machine_busy(before):
                    raise P.bridge.Refused(409, P.tr("the U1 is busy; wait for it to finish first"))
                if cancelled():
                    raise P.bridge.Refused(409, P.tr(P.multiace_preflight.INVALID))
                # first the U1's own toolhead map (a left-over one included), then the options
                script = P.u1.preprint_script({}, prefs, frozenset(commands) if commands else False)
                check_policy()
                client.gcode(P.multiace_preflight.reset_map_script() + ("\n" + script if script else ""))
                P.multiace_preflight.revalidate(client, receipt, cancelled)
                final = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))
                if cancelled() or P.u1.machine_busy(final) or P.agent.ace_route(final) != P.agent.ace_route(view):
                    raise P.bridge.Refused(409, P.tr(P.multiace_preflight.CHANGED))
                if P.u1.map_left_over(final):   # the reset above didn't take
                    raise P.bridge.Refused(409, P.tr("%s; the file is on the U1, nothing was started")
                                         % P.tr(P.u1.MAP_LEFT_OVER))
                if not P.agent.applied(final, {}, prefs):
                    raise P.bridge.Refused(409, P.tr(P.agent.SETUP_CHANGED))
                check_policy()
                client.print_start(name)
                P.show_tab_after_print()
                return {"name": name}
            finally:
                P.agent._remove(tmp)
        hung_up = getattr(cancelled, "hung_up", cancelled)   # no 240 s clock here: only OrcaSlicer's cancel
        step = "upload"
        uploaded = client.upload(path, name, cancelled=hung_up, timeout=P.UPLOAD_TIMEOUT)   # while printing too: Send now, print later
        if cloud is not None:
            P._cloud_stored(cloud, name, uploaded)
        gone = (lambda: hung_up is not None and hung_up())   # OrcaSlicer cancelled (or hung up) meanwhile
        if start and gone():
            raise P.UploadCancelled()
        if start and prepared and not stored and not sent:
            raise P.bridge.Refused(409, P.tr(P.agent.SETUP_CHANGED))
        if start and (stored or set_up and not sent):
            # the U1 was busy at the print setup, so its toolhead map and options were never sent: stored, not started
            P.log("print bridge: %s stored on %s, not started: print setup sent no options or toolhead map" % (name, client.address))
            raise P.bridge.Refused(409, P.tr(P.SETUP_SKIPPED) % label)
        if start:   # the upload can take minutes: the U1 now, not as it was before it
            after = P._recheck_after_upload(client, view, name, label)
            t = _stale_pa_head(path, view, after, gone)
            if t is not None:   # the file went up with the PA of the other nozzle type
                raise P.bridge.Refused(409, P.tr(P.agent.HEAD_CHANGED) % (t + 1, P.agent.nozzle_change(view["heads"][t], after["heads"][t])))
            view = after
        if start and gone():
            raise P.UploadCancelled()
        if start:
            check_policy()
            step = "start"
            planned = wave7_ops.read_schedule_line(tail) if cloud is None else None
            if planned:   # bloodf print_schedule: the printer starts it at the time picked in the print setup
                wave7_ops.arm(client, name, planned)
            else:
                if sent:
                    script = P.u1.preprint_script(*sent)
                    if script:
                        client.gcode(script)
                        final = P._recheck_after_upload(client, view, name, label, sent)
                        if final["heads"] != view["heads"]:
                            raise P.bridge.Refused(409, P.tr(P.agent.SETUP_CHANGED))
                    if gone():
                        raise P.UploadCancelled()
                check_policy()
                client.print_start(name)
            P.show_tab_after_print()
    except PermissionError as e:   # OrcaSlicer's network permission (the cloud's file storage) is still being asked
        # its dialog opens only after this upload failed (U1-052): say plainly what to do; a file's errno stays as is
        raise P.bridge.Refused(403, str(e) if e.errno is not None else P.tr(P.ALLOW_THEN_SEND)) from None
    except P.UploadCancelled as e:   # the bridge's clock ran out (or OrcaSlicer hung up) during the multiACE preparation
        if preparing and isinstance(e, P.multiace_preflight.PickCancelled):   # the user cancelled or closed the picker
            raise P.bridge.Refused(409, P.tr(P.multiace_preflight.PICK_CANCELLED)) from None
        if preparing:   # the 240 s include the spool picker: a slower pick ends here, said as such
            raise P.bridge.Refused(409, P.tr(P.multiace_preflight.FAILED) % P.tr(P.multiace_preflight.BRIDGE_TIMEOUT)) from None
        raise
    except P.PrinterError as e:
        if isinstance(e, P.moonraker.UploadUnconfirmed):
            label, detail = _lan_upload_detail(picked, client, key, e)
            raise P.bridge.Refused(502, "%s — %s" % (label, detail)) from None
        if preparing:
            raise P.bridge.Refused(409, str(e)) from None
        if cloud is not None:   # Snapmaker Cloud says what went wrong (signed out, the broker, the U1 offline)
            P.log("print bridge: %s did not take %s: %s" % (client.address, name, e))
            raise P.bridge.Refused(502, str(e)) from None
        label, detail = _lan_upload_detail(picked, client, key, e)
        P.log("print bridge: %s on %s: %s" % (step, label, detail))
        advice = _lan_upload_advice(step, e.status, uploaded, name)
        raise P.bridge.Refused(502, "%s — %s\n%s" % (label, advice, detail)) from None
    finally:
        if cloud is not None:   # the file storage and broker hosts: asked for at the next load
            try:
                P.remember_origins(P.get_store(None), *cloud.link.account.origins)
            except Exception as e:
                P.log("network permission: Snapmaker Cloud hosts not remembered (%s)" % e)
    P.log("print bridge: %s %s on %s" % (name, "printing" if start else "uploaded", client.address))
    return {"name": name}


def _handoffs():
    """Where a changed G-code's one upload is noted: the folder of the printer agent's work files, for every window."""
    return P._storage() and os.path.join(P._storage(), P.JOBS_DIR)


_tail_lines = P.agent.tail_lines


def sync_bridge():
    """Start or stop the bridge as the settings want. Binds on the caller's thread (a plugin callback or a page
    message): OrcaSlicer asks for the 127.0.0.1 network permission there when it was not granted at load."""
    with P._bridge_lock:   # one at a time: two binds at once leave a false "port not opened"
        P._sync_bridge()


def _sync_bridge():
    want, folder = P.bridge_wanted(P.get_store(None).effective()), P._storage()
    P._bridge_elsewhere = ""
    if P._bridge is not None and not want:
        running, P._bridge = P._bridge, None
        threading.Thread(target=running.stop, name="u1control-bridge-stop", daemon=True).start()   # waits for a request
    elif want and P._bridge is None and not folder:
        P._bridge_error = "no storage folder"
    elif want and P._bridge is None:
        try:   # not asked for at load with one U1 (GitHub #198): OrcaSlicer's dialog now, host-wide (a bare socket gets none)
            P.allow_host(P.bridge.HOST)
        except PermissionError as e:
            P._bridge_error = "OrcaSlicer did not allow %s (%s)" % (P.bridge.HOST, e)
            P.log("print bridge not started: " + P._bridge_error)
            return
        try:
            if not P.bridge_key():   # the key file is there but can't be read: the next sync tries again
                raise KeyError("its key file can't be read")
        except (OSError, KeyError) as e:   # the key, not the port: say which
            P._bridge_error = "key not saved in %s (%s)" % (folder, getattr(e, "strerror", None) or e)
            P.log("print bridge not started: " + P._bridge_error)
            return
        try:
            P._bridge, P._bridge_error = P.bridge.Bridge(P.bridge.DEFAULT_PORT, P.bridge_key, P._bridge_upload, folder, P.log,
                                                   page=P.device_page, on_message=P.device_message, guarded_upload=True).start(), ""
        except OSError as e:
            P._bridge_error = "port %d not opened (%s)" % (P.bridge.DEFAULT_PORT, e.strerror or e)
            if e.errno == errno.EADDRINUSE:   # another OrcaSlicer window's bridge serves this one too, else another program
                P._bridge_elsewhere = "window" if P.bridge.serves(P.bridge_key(), P.bridge.DEFAULT_PORT) else "program"
            if P._bridge_elsewhere == "window":
                P._bridge_error = ""
                P.log("print bridge: another OrcaSlicer window runs it on port %d" % P.bridge.DEFAULT_PORT)
            else:
                P.log("print bridge not started: " + P._bridge_error)


def bridge_problem():
    """Why Print and Send can't reach the print bridge, "" when it runs. Starts it first if the settings want it: on the
    tab's UI thread OrcaSlicer can ask for the network permission there."""
    if P._bridge is None:
        P.sync_bridge()
    if P._bridge is not None or P._bridge_elsewhere == "window":
        return ""
    if P._bridge_elsewhere == "program":
        return P.tr(P.PORT_TAKEN) % P.bridge.DEFAULT_PORT
    return P.tr(P.BRIDGE_DOWN) % (P._bridge_error or "not turned on")


def stop_bridge():
    with P._bridge_lock:
        running, P._bridge = P._bridge, None
    if running is not None:   # outside the lock: stopping waits for a request in progress
        running.stop()


def pipeline_state():
    """{"preset", "on"}: whether the selected U1 process preset runs "U1 print setup" (the toolhead choice);
    None when no U1 printer preset is selected or OrcaSlicer can't tell."""
    if P._external_setup:
        return None
    return P.ui_read("pipeline", P._pipeline_state, lambda: None)


def _pipeline_state():
    try:
        bundle = P.orca.host.preset_bundle()
        printer = bundle.current_printer_preset()
        if not P.is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
            return None
        return {"preset": bundle.current_process_preset().name,
                "on": P.settings.PIPELINE_NAME in P.settings.parse_strings(bundle.full_config_value("slicing_pipeline_plugin"))}
    except Exception as e:
        P.log("reading the slicing pipeline failed: %r" % e)
        return None


def _cover_text(mode):
    return P.tr(P.COVER_TEXT[mode]) if mode in P.COVER_TEXT else mode


class U1PrintSetup(P.orca.slicing.SlicingPipelineCapabilityBase):
    """Process > Others > Slicing Pipeline Plugin > "U1 print setup"."""

    def get_name(self):
        return "U1 print setup"

    def get_default_config(self):
        return {}

    def _settings(self):
        return P.get_store(self)

    def execute(self, ctx):
        if ctx.step != P.orca.slicing.Step.psGCodePostProcess:
            return P.orca.ExecutionResult.skipped()
        P.use_language(self)
        try:
            return P.orca.ExecutionResult.success(self._postprocess(ctx))
        except P.Cancelled:
            return P.orca.ExecutionResult.failure(P.orca.PluginResult.FatalError,
                                                P.tr("U1 print setup: cancelled, nothing was sent."))
        except P.SentElsewhere as e:
            return P.orca.ExecutionResult.failure(P.orca.PluginResult.FatalError, P.tr("U1 print setup: %s") % e)
        except Exception as e:
            P.log("print setup failed: %r" % e)
            return P.orca.ExecutionResult.failure(P.orca.PluginResult.FatalError, P.tr("U1 print setup: %s") % e)

    def _postprocess(self, ctx):
        started = P.time.monotonic()
        sending = P.clean(ctx.host) not in ("", "File")
        preset_host = host = P.clean(ctx.config_value("print_host")) if sending else ""
        key = P.clean(ctx.config_value("printhost_apikey")) if host else ""
        path = getattr(ctx, "gcode_path", None)
        bridged = sending and P.on_bridge(preset_host)
        u1_print = None
        if path:   # an incomplete context must still reach the upload guards below
            source = hashlib.sha256() if bridged else None
            lines, newline = P.gcode.read(path, digest=source)
            if sending:
                towerless_ops.take_handoff(lines, _handoffs())   # a second pass cancels the previous upload
            cfg = P.gcode.settings(lines)
            u1_print = P.gcode.is_u1(cfg)
        store = self._settings()
        options = dict(store.effective())
        external = sending and P.external_setup(options)
        if u1_print is False and not bridged:
            # Success lets OrcaSlicer upload. Never skip a U1 destination, or bypass an upload guard
            # on the strength of missing model information alone.
            fields = ("printer_model", "printer_settings_id", "inherits")
            model = P.clean(cfg.get("printer_model")).strip()
            guarded = external or options.get("snapmaker_cloud")
            if not sending or (
                P.settings.valid_address(host) and P.host_of(P.permission_origin(host)) not in ("", P.snapcloud.HOST)
                and (model or (not guarded and any(line.strip() for line in lines)))
                and not any(P.is_u1_name(cfg.get(k), ctx.config_value(k)) for k in fields)
                and not P.agent.setup_marked(lines) and not P.agent.stored_only(lines) and not P.agent.bridge_marked(lines)
                and not any(P.settings.same_printer(host, addr) for addr in P._route_hosts(options))
                and P.clean(ctx.config_value("print_host")) == preset_host
            ):
                return P.tr("not a Snapmaker U1 print; skipped")
        if external:
            raise P.PrinterError(P.tr(P.EXTERNAL_SETUP))
        cloud = P.cloud_client(options) if sending and P.cloud_chosen(options) else None
        if sending and options.get("snapmaker_cloud") and cloud is None:
            raise P.PrinterError(P.cloud_setup_reason())
        if cloud is not None and not bridged:   # the host would upload to the preset's LAN printer
            raise P.PrinterError(P.tr(P.snapcloud.CLOUD_BRIDGE))
        problem = P.bridge_problem() if bridged else ""
        if problem:   # stop before OrcaSlicer's upload fails with "Connection refused" on port 8766
            raise P.PrinterError(problem)
        if not path:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), path)
        if cloud is not None:
            host, key = P.snapcloud.HOST, ""
        elif bridged:
            default = P.bridge_default(options, preset_name=P.clean(ctx.config_value("printer_settings_id")))
            host, key = (default["host"], default["api_key"]) if default else ("", "")
        printers = P.settings.printer_choices(options, host, key) if host and cloud is None else []
        index = printers.index(P.settings.chosen_printer(options, printers)) if printers else 0
        if printers:
            host, key = printers[index]["host"], printers[index]["api_key"]
        client = cloud or (P.Moonraker(host, key, timeout=5) if host else None)
        if not u1_print:
            raise P.PrinterError(P.tr("this G-code was not sliced for a Snapmaker U1"))
        if not sending:
            lines, mode = P.gcode.process(lines, cfg, options, version=P.VERSION)
            P.gcode.write(ctx.gcode_path, lines, newline)
            return P.tr("U1 G-code prepared (top cover: %s)") % P._cover_text(mode)

        if not host:
            raise P.PrinterError(P.tr("no U1 address set: click the Wi-Fi icon next to the printer and enter its IP"))
        status = P.Later(lambda: client.query(P.u1.STATUS_OBJECTS)).result()
        view = P.u1.summarize(status)
        P.log("print setup: G-code read and U1 status in %.2f s" % (P.time.monotonic() - started))
        # On the bridge a busy U1 is no refusal: Send stores the file for later (Moonraker takes uploads while printing, and the U1
        # starts no second print). The G-code is still fixed, so the stored file is ready; nothing is run on the U1.
        if towerless_ops.rewritten(lines):   # an earlier print setup's choices, finished or not: this one can't undo them
            towerless_ops.refuse_multiace(True, view)
            raise P.PrinterError(P.tr(towerless_ops.ALREADY))
        stored = P.agent.stored_only(lines)
        if stored or P.agent.setup_marked(lines) or P.agent.bridge_marked(lines):   # this G-code went through print setup already: no second window
            if P.gcode.has_schedule(lines) or wave7_ops.read_schedule_line(lines):   # one-shot: an earlier wait is never sent again without asking
                raise P.PrinterError(P.tr(SCHEDULE_USED))
            # Even storage must stay on the same destination.
            if bridged:
                secret = P.bridge_key()
                target = P.cloud_route(cloud) if cloud is not None else host
                same = P.bridge.resolve_route(P.bridge.routed_host(path, secret), secret, [target]) == target
            else:
                same = P.settings.same_printer(host, preset_host)
            _check_destination(ctx, preset_host, same)
            if stored:
                if not bridged:
                    raise P.PrinterError(P.tr(P.agent.BUSY_SHOWN) % client.address)
                return P.tr(P.agent.BUSY_SHOWN_STORED) % client.address
            if P.u1.machine_busy(view):
                if not bridged:
                    raise P.PrinterError(P.tr(P.BUSY_DIRECT) % (client.address, (view["machine_state"] or view["state"]).lower()))
                P.gcode.write(path, lines + [P.agent.STORED_ONLY], newline)
                return P.agent.busy_stored(client.address, view)
            raise P.PrinterError(P.tr(P.agent.SETUP_CHANGED))
        filaments = P.gcode.filaments(lines, cfg)
        heads = view["heads"]
        ace = P.u1.multiace(view)   # multiACE routes the filaments: no mapping, the file left as sliced
        mapping = {} if ace else P.u1.auto_map(filaments, heads)
        prefs = self._offered_prefs(options, view["options"])
        purifier, commands, choice = P.settings.setup_purifier(options), False, None
        if options["print_dialog"]:
            cancel = getattr(ctx, "cancelled", None) or getattr(ctx, "canceled", None)

            def slicing_cancelled():
                try:
                    return bool(cancel() if callable(cancel) else cancel)
                except Exception:
                    return False
            # the printer OrcaSlicer uploads to itself: busy, it gets nothing (below). Through the bridge, or to a
            # printer U1 Control uploads to itself, a busy U1 gets the file stored, never started.
            busy_refused = None if bridged else next((i for i, p in enumerate(printers)
                                                      if P.settings.same_printer(p["host"], preset_host)), 0)
            choice = P.open_setup(store, options, view, host, client, lines, cfg, filaments, mapping, prefs,
                                P.clean(getattr(ctx, "output_name", "")), slicing_cancelled, printers=printers,
                                printer_index=index, busy_refused=busy_refused)
            mapping, prefs, purifier, commands = choice["map"], choice["prefs"], choice["purifier"], choice["commands"]
            heads, ace = choice.get("heads") or heads, choice.get("multiace", ace)
            if choice.get("printer"):
                host, key, client = choice["printer"]["host"], choice["printer"]["api_key"], choice["printer"]["client"]
        else:
            problems = P.u1.mapping_warnings(filaments, heads, mapping)
            if problems:
                raise P.PrinterError(P.tr("%s. Turn on \"Show print setup before sending\" to choose toolheads.") % "; ".join(problems))
        selected_mode = (choice or {}).get("ace_mode", (view.get("ace") or {}).get("mode"))
        confirmed = P.multiace_preflight.policy(options, selected_mode)

        def check_policy():
            if not P.multiace_preflight.matches(P.settings.preflight_options(store), selected_mode, confirmed):
                raise P.PrinterError(P.tr(P.multiace_preflight.FAILED) % P.tr(P.agent.SETUP_CHANGED))

        check_policy()
        shown_busy = bool((choice or {}).get("shown_busy"))   # confirmed while the window showed the U1 busy
        if options.get("multiace_preflight"):   # printer I/O off OrcaSlicer's slicing thread
            checked = P.run_off_thread(lambda: P.u1.summarize(client.query(P.u1.STATUS_OBJECTS)))
            _check_destination(ctx, preset_host)
            if (checked.get("ace") or {}).get("mode") != selected_mode:
                raise P.PrinterError(P.tr(P.multiace_preflight.CHANGED))
            shown_busy = shown_busy or P.u1.machine_busy(checked)   # a later idle read cannot authorize a start
        if ace and options.get("multiace_preflight") and selected_mode in ("head", "multi") and shown_busy:
            # Shown busy: no preparation; stored below without it (STORED_ONLY), never started. Only the bridge can
            # keep OrcaSlicer from starting it unprepared once the U1 is free.
            if not bridged:
                raise P.PrinterError(P.tr(P.MULTIACE_BRIDGE_REQUIRED))
        elif ace and options.get("multiace_preflight") and selected_mode in ("head", "multi"):
            if cloud is not None:   # the preflight reads the U1's own web server
                raise P.PrinterError(P.tr(P.cloudlink.LAN_ONLY))
            # the top cover mode this job gets (a remembered one too, without print setup)
            P.multiace_preflight.check_options({**options, "purifier": purifier}, choice)
            if not bridged:
                raise P.PrinterError(P.tr(P.MULTIACE_BRIDGE_REQUIRED))
            # No live commands at slice time: the bridge knows whether this is Print or Send.
            commands = frozenset(commands) & {"SET_PRINT_PREFERENCES", "DEFECT_DETECTION_CONFIG", "SET_PURIFIER_MODE"} if commands else frozenset()
            clean_prefs = P.u1.clean_prefs(prefs, commands)
            metadata = P.bridge.preflight_line(host, P.bridge_key(), clean_prefs, commands, ctx.gcode_path,
                                               selected_mode, expected=source.digest(), selection=confirmed)
            if metadata is None:
                raise P.PrinterError(P.tr(P.agent.SETUP_CHANGED))
            with P.open(ctx.gcode_path, "ab") as out:
                out.write((newline + P.bridge.route_line(host, P.bridge_key()) + newline + metadata + newline).encode("utf-8"))
            try:   # the G-code is changed already: settings another window holds never fail it
                if choice:
                    P.remember_choice(store, options, choice)
            except P.settings.Busy as e:
                P.log("print setup: options not remembered (%s)" % e)
            return P.tr(P.MULTIACE_DEFERRED)
        if not ace:
            lines, mode = P.gcode.process(lines, cfg, {**options, **P.cover_fans(prefs), "purifier": purifier}, mapping,
                                        heads, P.VERSION)
            lines = P.gcode.stored_pressure_advance(lines, (choice or {}).get("pa"), mapping, cfg)
            lines, notes = towerless_ops.apply(lines, cfg, options, choice, mapping, P.VERSION, P.log)
            tell_experiments(notes)
        now = P._still_valid(ctx, preset_host, client, heads, mapping)   # after the G-code work: right before the send
        changed = towerless_ops.rewritten(lines)
        towerless_ops.refuse_multiace(changed, now)
        if (now.get("ace") or {}).get("mode") != selected_mode:
            raise P.PrinterError(P.tr(P.multiace_preflight.CHANGED))
        busy = P.u1.machine_busy(now)
        elsewhere = not bridged and not P.settings.same_printer(host, preset_host)
        freed = shown_busy and not busy   # stored only: the bridge never starts a STORED_ONLY file
        busy = busy or shown_busy
        filename = P.clean(getattr(ctx, "output_name", "")) or os.path.basename(ctx.gcode_path)
        if bridged or elsewhere:
            filename = P.agent.upload_name(filename, ctx.gcode_path)   # the name U1 Control or the bridge stores it under
        try:   # before anything is written or sent: an upload under that name would replace the running print's file
            P.agent.refuse_running_name(now, filename)
        except P.agent.JobError as e:
            raise P.PrinterError(str(e)) from None
        t = P.agent.pa_nozzle_changed(heads, now["heads"], choice, mapping, P.agent.has_print_start(lines), ace)
        if t is not None:   # the stored PA was picked for the nozzle type this head had: before the script and the write
            raise P.PrinterError(P.tr(P.CHANGED_HEAD) % (t + 1, P.agent.nozzle_change(heads[t], now["heads"][t])))
        if busy and not bridged and not elsewhere:   # busy now, or shown busy (freed)
            # OrcaSlicer's own upload to the preset's U1, whose Upload and Upload and Print look alike here: it may start
            # the file once the U1 is free, during the upload too, with none of the options or the map. Only a failure
            # stops it before anything is uploaded (local export never gets this far). The running print's own name
            # and a changed head are said first, above.
            if freed:
                raise P.PrinterError(P.tr(P.agent.BUSY_SHOWN) % client.address)
            raise P.PrinterError(P.tr(P.BUSY_DIRECT) % (client.address, (now["machine_state"] or now["state"]).lower()))
        script = "" if busy else P.u1.preprint_script(mapping, prefs, commands)   # never into a running print
        check_policy()
        if script and not bridged and not elsewhere:   # only Orca's direct upload lacks an action
            P.run_off_thread(lambda: client.gcode(script))
        delay, planned = (choice or {}).get("delay_s", 0), None
        if delay and (busy or elsewhere):   # nothing is started: a stored file gets no stale wait
            P.log("print setup: scheduled start left out of %s: it is stored, not started" % filename)
        elif delay and bridged and choice.get("printer_schedule"):   # the bridge arms it on the printer once uploaded
            planned = wave7_ops.plan(choice["start_at"], mapping, script, choice.get("preheat"))
            P.log("print setup: %s is scheduled on the printer itself, %dh %02dm from now" % (filename, delay // 3600, delay % 3600 // 60))
        elif delay:
            lines = P.gcode.apply_schedule(lines, delay)
            P.log("print setup: %s is scheduled: it waits %dh %02dm once started" % (filename, delay // 3600, delay % 3600 // 60))
        if not ace or bridged:
            ready = not elsewhere and not busy
            if ready:
                lines += [P.agent.SETUP_DONE, P.setup_sent_line(mapping, prefs, commands)]
            if planned:
                lines.append(wave7_ops.schedule_line(planned))
            if bridged:
                if busy:
                    lines.append(P.agent.STORED_ONLY)
                lines.append(P.bridge.route_line(host, P.bridge_key()) if cloud is None else
                             P.bridge.route_line(P.cloud_route(cloud), P.bridge_key(), P.CLOUD_ROUTE))
            if ready:
                target = P.cloud_route(cloud) if cloud is not None else client.address
                try:
                    lines += P.agent.bind_setup(_handoffs(), lines, newline, target, now, bridged)
                except P.agent.JobError as e:
                    raise P.PrinterError(str(e)) from None
            P.gcode.write(ctx.gcode_path, lines, newline)
        if elsewhere:   # OrcaSlicer only uploads to the preset's printer: U1 Control sends to the picked one itself.
            # Stored, never started: this step isn't told whether Print or Send was pressed (the bridge is).
            P.run_off_thread(lambda: towerless_ops.refuse_multiace_now(changed, client))      # writing the file took a while
            P.run_off_thread(lambda: client.upload(ctx.gcode_path, filename), timeout=P.UPLOAD_TIMEOUT)
        try:   # the print is set up (the script ran, or it was sent): settings another window holds never fail it
            if choice:
                P.remember_choice(store, options, choice)
            store.update({"printed_before": True})
            name = P.remember_printer(store, options, printers, host)
        except P.settings.Busy as e:
            P.log("print setup: options and printer not remembered (%s)" % e)
            name = next((p["name"] for p in printers if P.settings.same_printer(p["host"], host)), "") \
                or options.get("printer_name")
        tracked = P.job_host(host, client)
        known = P.settings.printer_locations(options, P.lan_default(options, "" if bridged else preset_host))
        P.service().remember_job(filename, mapping, filaments, host=tracked, api_key=key, options={
            "printer_name": P.job_label(tracked, name, options, known),
            "others": P.settings.other_labels(known, tracked),
            "spoolman_url": P.clean(options.get("spoolman_url")),
            "spoolman_report_usage": bool(options.get("spoolman_report_usage", True))})
        towerless_ops.remember_tower(P.service(), options, choice, P.usage.printer_ident(tracked), filename)
        if elsewhere and freed:
            raise P.SentElsewhere(P.tr(P.agent.BUSY_SHOWN_STORED) % (name or client.address))
        if elsewhere and busy:
            raise P.SentElsewhere(P.agent.busy_stored(name or client.address, now))
        if elsewhere:
            raise P.SentElsewhere(P.tr("sent to %s, not started: OrcaSlicer doesn't say whether you chose Print or Send. "
                                   "Press Print next to it in U1 Control's Files. OrcaSlicer's own upload was stopped, so it "
                                   "reports this as an error.")
                                % (name or client.address))
        if freed:
            return P.tr(P.agent.BUSY_SHOWN_STORED) % (name or client.address)
        if busy:
            return P.agent.busy_stored(name or client.address, now)
        if bridged:
            return P.tr("U1 print setup")
        check_policy()
        return P.tr("sent to %s: %s") % (client.address, script.replace("\n", " | "))

    @staticmethod
    def _offered_prefs(options, printer_opts):
        saved = options["prefs"] if options["remember_print_options"] else {}
        prefs = {}
        for key, _, _, _, basic in P.u1.PREFERENCES:
            if basic:
                prefs[key] = bool(saved.get(key, options[key]))
            elif key in printer_opts:
                prefs[key] = bool(saved[key]) if key in saved else printer_opts[key]
        return prefs


setup_sent_line = P.agent.setup_sent_line
setup_sent = P.agent.setup_sent


class SentElsewhere(Exception):
    """The print went to a picked printer other than the preset's: OrcaSlicer must not upload it as well."""


def remember_printer(store, options, printers, host):
    """Keep the printer a print went to as the next default, and point the U1 Control tab at it. Returns its name
    for the Spoolman location ("" = the printer name setting). Nothing changes without saved printers."""
    picked = next((p for p in printers if P.settings.same_printer(p["host"], host)), None)
    if picked is None:   # not offered (a Multi-device job to a saved printer): still its own name when it is saved
        return next((p["name"] for p in options.get("printers") or [] if P.settings.same_printer(p["host"], host) and p["name"]),
                    options.get("printer_name"))
    if not P.settings.same_printer(options.get("active_printer"), host):
        store.update({"active_printer": picked["host"]})
        page = P._page_ref()   # the tab and the Device tab's page follow the printer picked last ("hello" selects it again)
        P.to_pages({"type": "selection_changed"}, page.post_message if page is not None else None)
    return picked["name"] or options.get("printer_name")


def cover_fans(prefs):
    """The top-cover fan speeds chosen in the print setup, for gcode.process."""
    return {k: prefs[k] for k in P.u1.COVER_FANS if k in prefs}


def known_commands(host):
    """The command list the U1 Control tab read when it connected to this printer (no network); None when the tab
    isn't running, follows another printer or has no list yet."""
    with P._service_lock:
        svc = P._service
    try:
        if svc is not None and svc.target is not None and svc.target.ident == P.usage.printer_ident(host) \
                and svc.gcode_cmds:
            return frozenset(svc.gcode_cmds)
    except Exception as e:
        P.log("command list of the tab not read: %r" % e)
    return None


def printer_commands(client, pending=None):
    """The printer's command list (GET /printer/gcode/help), read once per print setup; empty when unreadable,
    which offers only the original options. pending: a Later already asking for it."""
    try:
        if pending is not None:
            return pending.result(timeout=10)
        return P.run_off_thread(client.gcode_commands, timeout=10)   # never on the slicing or UI thread
    except Exception as e:
        P.log("command list not read (%s); only the basic print options are offered" % e)
        return frozenset()


class _SetupPA(dict):
    """setup_pa's result: a plain {head: PA} to everything that reads it; .diameters = the nozzle diameters (mm per head)
    of the one configfile read it came from, which is what the exact PA key of each head is made of."""
    diameters = None


def setup_pa(heads, spools, client):
    """{head: PA} stored on the bound spools for the nozzles the heads have; the printer's nozzle diameters are read
    only when a bound spool has stored values. {} when none or unreadable."""
    if not any((sp or {}).get("pa") for sp in (spools or {}).values()):
        return {}
    try:
        status = P.run_off_thread(lambda: client.query({"configfile": ["settings"]}), timeout=10)
        diameters = P.u1.nozzle_diameters((status.get("configfile") or {}).get("settings"))
    except Exception as e:
        P.log("nozzle diameters not read (%s); stored pressure advance not offered" % e)
        return {}
    out = _SetupPA(P.u1.stored_pa(heads, diameters, spools))
    out.diameters = diameters
    return out


def _pa_seen(spools):
    """The spools' pressure advance matrices as one read of them saw them, as copies: a later change of the tab's
    cache can't reach what setup_pa is computed from (the matrix is a mutable dict)."""
    return {str(h): {"pa": dict(sp["pa"])} for h, sp in (spools or {}).items() if isinstance(sp, dict) and isinstance(sp.get("pa"), dict)}


def _pa_still(pa, diameters, heads, spools):
    """The entries of pa that u1.stored_pa would still offer now: the same head, the same diameter (the one setup_pa
    read, so the exact matrix key "<diameter>_<nozzle type>" and no other entry counts) and the same value on the spool
    the tab holds for it (spools: setup_spools, no network; heads: the toolheads last read). Only ever removes: a value
    that was dropped is not offered again and a new spool's value is not applied under an earlier tick. diameters None:
    a caller that gave none (the entries are taken as given)."""
    if diameters is None:
        return dict(pa or {})
    now = P.u1.stored_pa(heads, diameters, spools)
    return {t: v for t, v in (pa or {}).items() if t in now and now[t] == v}


def setup_job(lines, cfg, name, client, top_view=True):
    """The print shown at the top of the print setup, from the sliced G-code only: name, time, weight, layers,
    tool changes, plate preview and the top-down path preview. top_view=False: the top view comes later (the window
    shows a placeholder until open_setup posts it)."""
    return {**P.gcode.summary(lines, cfg), "name": name, "address": client.address, "thumbnail": P.gcode.thumbnail(lines),
            "tool_changes": P.preview.tool_changes(lines),
            "preview": P.preview.top_view(lines) if top_view else None, "preview_pending": not top_view}


def rfid_flags(view):
    """[bool] per toolhead: it read an RFID tag. With "official", what the Dashboard calls a tagged head."""
    return [bool(tag) for tag in (view.get("rfid") or [])]


def setup_spools(host):
    """{"<toolhead>": {"name", "colour"}} for the heads linked to a Spoolman spool, from what the U1 Control tab
    already read (no network); {} while it isn't running or follows another printer."""
    with P._service_lock:
        svc = P._service
    try:
        return svc.spool_names(host) if svc is not None else {}
    except Exception as e:
        P.log("spool names not read: %r" % e)
        return {}


def doing(view):
    """[machine state, print state] of a U1, for the setup window to say what a busy one is doing."""
    return [view.get("machine_state") or "", view.get("state") or ""]


def tell_experiments(notes):
    """An experimental rewrite ticked in the print setup that was left out: said in the log and on the U1 Control tab."""
    for note in notes or ():
        P.log("print setup: " + note)
        try:
            page = P._page_ref()
            if page is not None:
                page.post_message({"type": "notice", "text": note})
        except Exception as e:
            P.log("notice not shown: %r" % e)


def remember_choice(store, options, choice):
    """"Remember these options" ticked: the next print setup starts from these options."""
    if choice.get("remember"):
        store.update({"prefs": choice["prefs"], "stored_pa": bool(choice.get("stored_pa")), "purifier_last": choice["purifier"],
                      **({"purifier": choice["purifier"]} if options["mode"] == P.settings.EXPERT else {})})


def open_setup(store, options, view, host, client, lines, cfg, filaments, mapping, prefs, name, cancelled,
               keep_map=False, printers=(), printer_index=0, busy_refused=None):
    """Everything the print setup needs, then the window (job thread). prefs: the basic options as offered so far;
    the extra ones are offered only when the printer has their command. Returns ask_setup's answer plus
    "commands" (and "printer" with printers: the one picked, see settings.printer_choices; host is
    printers[printer_index]). keep_map: the slots came from OrcaSlicer's Print dialog, so a refresh of the toolheads keeps them.
    busy_refused: where a busy U1 gets nothing, so the window says so: True everywhere (the printer agent), else the
    index in printers (0 without) of the U1 OrcaSlicer uploads to itself; None: a busy U1 stores the file.
    The caller remembers the options (remember_choice) only after the send went through."""
    # The window comes first: the U1's answers are asked for at once, side by side, and the top view (the slowest
    # part on a long print) is drawn after the window shows.
    started = P.time.monotonic()
    known = P.known_commands(host)
    asking = None if known is not None else P.Later(client.gcode_commands)
    spools = P.setup_spools(host)
    multiace = P.u1.multiace(view)
    seen = _pa_seen(spools)   # the matrices this read gives setup_pa, as they are now
    pa_later = None if multiace else P.Later(lambda: P.setup_pa(view["heads"], seen, client))
    top = P.Later(lambda: P.preview.top_view(lines), name="u1control-preview")
    # Settings > Printing > Experimental: read beside the top view, only when one of its features is on
    dry = towerless_ops.DryRuns(lines, cfg, options, lambda at: towerless_ops.seconds(P._service, at, P.settings.same_printer),
                                P.log) if towerless_ops.wanted(options) else None
    trial = P.Later(lambda: dry.preview(host, mapping, multiace), name="u1control-towerless") if dry is not None else None
    job = P.setup_job(lines, cfg, name, client, top_view=False)
    commands = known if known is not None else P.printer_commands(client, asking)
    saved = options["prefs"] if options["remember_print_options"] else {}
    offered = {**prefs, **P.u1.offered_extras(saved, view, commands)}
    extras = {"printer": {"name": P.settings.printer_label(P.clean(options.get("printer_name"))),
                          "busy": P.u1.machine_busy(view), "doing": P.doing(view), "address": host},
              "spools": spools, "remember": bool(options["remember_print_options"]), "busy_refused": busy_refused,
              "features": P.u1.features(commands), "tags": P.rfid_flags(view), "keep_map": keep_map,
              "multiace": multiace, "ace_mode": (view.get("ace") or {}).get("mode"), "ace_advice": P.u1.ace_setup_advice(filaments, view.get("ace")), "stored_pa": bool(options.get("stored_pa")),
              "ui_theme": options["ui_theme"], "top_view": top, "trial": trial, "dry": dry, "options": options, "commands": commands,
              "printers": list(printers), "printer_index": printer_index,
              "printer_schedule": wave7_ops.schedules_itself(P._service, host, P.settings.same_printer)}
    basic = {p[0] for p in P.u1.PREFERENCES if p[4]}

    def reread(picked_client, picked_host, picked_view):
        """A printer picked in the window: its own command list, options, multiACE mode and stored pressure advance."""
        cmds = P.known_commands(picked_host)
        cmds = P.printer_commands(picked_client) if cmds is None else cmds
        ace = P.u1.multiace(picked_view)
        own = {**P.U1PrintSetup._offered_prefs(options, picked_view["options"]), **{k: v for k, v in prefs.items() if k in basic}}
        pa = {} if ace else P.setup_pa(picked_view["heads"], _pa_seen(P.setup_spools(picked_host)), picked_client)
        return {"commands": cmds, "multiace": ace, "ace_mode": (picked_view.get("ace") or {}).get("mode"), "prefs": {**own, **P.u1.offered_extras(saved, picked_view, cmds)},
                "pa": dict(pa), "pa_basis": getattr(pa, "diameters", None)}
    extras["reread"] = reread
    if pa_later is not None:
        try:
            pa = pa_later.result(timeout=15)
            extras["pa"], extras["pa_basis"] = dict(pa), getattr(pa, "diameters", None)
        except Exception as e:
            P.log("stored pressure advance not offered (%s)" % e)
            extras["pa"] = {}
    P.log("print setup: window data ready in %.2f s (commands %s)"
        % (P.time.monotonic() - started, "from the tab" if known is not None else "asked"))
    choice = P.ask_setup(job, cancelled, filaments, view["heads"], mapping, offered,
                       P.settings.setup_purifier(options), client, extras, options["ui_language"], host)
    picked = (choice.get("printer") or {}).get("host") or host
    if choice.get("delay_s") and wave7_ops.schedules_itself(P._service, picked, P.settings.same_printer):
        # bloodf print_schedule: the printer keeps the start (it survives a restart); no wait in the G-code
        choice = {**choice, "printer_schedule": True, "start_at": round(P.time.time() + choice["delay_s"], 1)}
    if trial is not None:
        choice["swap_s"] = dry.seconds(picked)[1][0]      # the send works with the times the window showed
        with contextlib.suppress(Exception):   # a file still being read when the user sent it: its tower stays unknown
            choice["tower_box"] = trial.result(timeout=0.1).get("tower_box")
    return {"commands": commands, **choice}   # remembered by the caller once the print was accepted


def _run_setup_command(window, host, msg, refresh, stop):
    """Heads settings in the print setup: the Dashboard's own commands, run by the U1 Control service when it
    follows this printer. Replies {"type": "reply", "id", "result" | "error"} to the window. Nothing runs once the
    window was answered or closed (stop set)."""
    cmd, rid, args = msg.get("cmd"), msg.get("id"), msg.get("args") or {}
    if stop.is_set():
        return
    try:
        with P._service_lock:
            svc = P._service
        if cmd not in P.SETUP_COMMANDS or not isinstance(args, dict):
            raise ValueError(P.tr("unknown command"))
        gen, client, target = svc._snapshot() if svc is not None else (None, None, None)
        if target is None or target.ident != P.usage.printer_ident(host):
            raise P.PrinterError(P.tr("open the U1 Control tab for this printer to change its toolheads"))
        with svc._bound(gen, client, target):   # refused, as the tab's own commands are, once the tab switched printer
            result = getattr(svc, "cmd_" + cmd)(**args)
        reply = {"type": "reply", "id": rid, "result": result}
    except Exception as e:
        reply = {"type": "reply", "id": rid, "error": str(e)}
    if stop.is_set():
        return
    try:
        window.post(reply)
    except Exception as e:   # the window closed meanwhile
        P.log("print setup reply not shown: %r" % e)
    refresh()


def show_settings_tab():
    """The print setup's "Plugin settings": the U1 Control tab opens its Settings (no host call can bring a tab
    forward; it shows there once this window is closed). Runs in a host UI callback: never raises."""
    try:
        page = P._page_ref()
        if page is not None:
            page.post_message({"type": "show_tab", "tab": "settings"})
    except Exception as e:
        P.log("Plugin settings not opened: %r" % e)


def show_tab_after_print():
    """A print U1 Control started on a U1 (OrcaSlicer's Print through the bridge or the printer agent): the U1 Control
    tab comes to the front when Settings asks for it and OrcaSlicer has show_page (OrcaSlicer#18131; older versions
    have no such call, and nothing happens). Any thread; never raises: the print already runs."""
    try:
        if not P.get_store(None).effective()["show_tab_after_print"]:
            return
        show = getattr(P._page_ref(), "show_page", None)
        if callable(show):
            show()   # returns at once; OrcaSlicer switches tabs on its UI thread afterwards
    except Exception as e:
        if not P._show_tab_failed:
            P._show_tab_failed = True
            P.log("U1 Control tab not shown after the print: %r" % e)


SCHEDULE_BAD = "the scheduled start isn't valid; nothing was sent"
SCHEDULE_ACE = "a scheduled start doesn't work with multiACE; choose Print now. Nothing was sent"
SCHEDULE_USED = "this G-code already holds a scheduled start; slice it again to choose when it starts. Nothing was sent"


def _schedule_delay(schedule):
    """The window's {"mode": "now" | "at" | "delay", "delay_s": int} as seconds to wait (0: now). Anything else
    is refused: a print meant for later never starts at once."""
    if schedule is None or (isinstance(schedule, dict) and schedule.get("mode") == "now"):
        return 0
    delay = schedule.get("delay_s") if isinstance(schedule, dict) else None
    if type(delay) is not int or not 0 <= delay <= P.gcode.MAX_SCHEDULE_S or schedule.get("mode") not in ("at", "delay"):
        raise P.PrinterError(P.tr(SCHEDULE_BAD))
    return delay


def _preheat(schedule):
    """The window's optional preheat for a start the printer keeps itself: {"bed": deg C, "lead_min": minutes before}
    as print_schedule's preheat_bed_temp and preheat_lead_s; None when not asked for."""
    pre = schedule.get("preheat") if isinstance(schedule, dict) else None
    if pre is None:
        return None
    bed, lead = (pre.get("bed"), pre.get("lead_min")) if isinstance(pre, dict) else (None, None)
    if type(bed) is not int or not 30 <= bed <= P.u1.BED_MAX or type(lead) is not int or not 1 <= lead <= 120:
        raise P.PrinterError(P.tr(SCHEDULE_BAD))
    return {"preheat_bed_temp": bed, "preheat_lead_s": lead * 60}


def _clean_answer(answer, filaments, mapping, shown, prefs, purifier, remember_default, ace=False):
    """The window's answer, checked: toolheads in range, warnings acknowledged for the toolheads shown last,
    only offered options (u1.pick_prefs), the exhaust fan left out while the cover recirculates. ace: multiACE
    routes the filaments, so there is no mapping to take or check."""
    if not isinstance(answer, dict) or answer.get("cancelled"):
        raise P.Cancelled()
    chosen = {}
    for f, t in ({} if ace else answer.get("map") or {}).items():
        if str(f).isascii() and str(f).isdigit() and isinstance(t, int) and not isinstance(t, bool) and 0 <= t < P.u1.TOOLHEADS \
                and int(f) in mapping:
            chosen[int(f)] = t
    final = {**mapping, **chosen}
    warned = P.u1.warning_ids(filaments, shown, final)
    acked = answer.get("acknowledged")
    if warned and (not isinstance(acked, list) or sorted(str(x) for x in acked) != sorted(warned)):
        raise P.PrinterError(P.tr("the print setup has warnings (%s) that weren't confirmed for these toolheads; "
                              "nothing was sent") % "; ".join(P.u1.mapping_warnings(filaments, shown, final)))
    purifier = answer.get("purifier") if answer.get("purifier") in ("auto", "off", *P.u1.PURIFIER) else purifier
    picked = P.u1.pick_prefs(prefs, answer.get("prefs") if isinstance(answer.get("prefs"), dict) else {})
    mode = P.u1.purifier_mode(filaments) if purifier == "auto" else purifier
    if P.u1.exhaust_blocked(mode):
        picked.pop("exhaust_fan", None)
    remember = answer.get("remember")
    delay = _schedule_delay(answer.get("schedule"))
    if delay and ace:   # multiACE's files stay as sliced
        raise P.PrinterError(P.tr(SCHEDULE_ACE))
    return {"map": final, "prefs": picked, "purifier": purifier, "heads": shown, "delay_s": delay,
            "preheat": _preheat(answer.get("schedule")) if delay else None,
            "remember": remember if isinstance(remember, bool) else remember_default,
            # the window showed the U1 busy (print options off and locked) when Apply was pressed
            "shown_busy": answer.get("shown_busy") is True}


def ask_setup(job, cancelled, filaments, heads, mapping, prefs, purifier, client, extras=None, language="auto",
              host=""):
    """Show the U1 print setup window and wait for the answer (call from a worker thread, never the UI thread:
    the window itself is created on the UI thread by OrcaSlicer). cancelled() -> True closes it.
    Returns {"map", "prefs", "purifier", "heads", "remember"}; raises Cancelled, or PrinterError (timeout, window
    never shown, warnings not acknowledged for the toolheads shown last)."""
    extras = extras or {}
    ui = P.orca.host.ui
    printers = extras.get("printers") or []
    # The printer the window shows now: a pick in the window ({"printer": index}) points every later read at it.
    cur = {"i": extras.get("printer_index", 0), "host": host, "client": client}
    data = {
        "job": job, "filaments": filaments, "heads": heads, "map": {str(k): v for k, v in mapping.items()},
        "prefs": prefs, "labels": {p[0]: p[2] for p in P.u1.PREFERENCES},
        "levels": {k: list(v) for k, v in P.u1.LEVELS.items()}, "features": extras.get("features") or [],
        "purifier": purifier, "auto_purifier": P.u1.purifier_mode(filaments),
        "printer": extras.get("printer"), "spools": extras.get("spools") or {},
        "busy_refused": extras.get("busy_refused"),
        "remember": bool(extras.get("remember", True)), "tags": extras.get("tags") or [],
        "keep_map": bool(extras.get("keep_map")), "multiace": bool(extras.get("multiace")),
        "ace_advice": extras.get("ace_advice") or [],
        "pa": {str(t): v for t, v in (extras.get("pa") or {}).items()}, "stored_pa": bool(extras.get("stored_pa")),
        "printers": [{"name": p["name"], "address": p["host"]} for p in printers], "printer_index": extras.get("printer_index", 0),
        "printer_schedule": bool(extras.get("printer_schedule")),
    }
    trial = extras.get("trial")
    if trial is not None:
        data["experimental"] = {"kinds": towerless_ops.material_kinds(filaments, heads, data["spools"])}
    html = P.page_html("setup", data, language=language, theme=extras.get("ui_theme", "auto"))
    if len(html.encode("utf-8")) > P.SETUP_PAGE_LIMIT and (data["job"] or {}).get("preview"):
        # A page this big stays blank in OrcaSlicer's WebView2 on Windows (never "ready": the window times out).
        P.log("print setup: the plate preview makes the page %d bytes; shown without it" % len(html.encode("utf-8")))
        data["job"] = {**data["job"], "preview": None}
        html = P.page_html("setup", data, language=language, theme=extras.get("ui_theme", "auto"))
    if len(html.encode("utf-8")) > P.WEBVIEW_PAGE_LIMIT and (data["job"] or {}).get("thumbnail"):
        P.log("print setup: the G-code thumbnail makes the page %d bytes; shown without it" % len(html.encode("utf-8")))
        data["job"] = {**data["job"], "thumbnail": None}
        html = P.page_html("setup", data, language=language, theme=extras.get("ui_theme", "auto"))
    html = html.replace("<head>", "<head>" + P.SHOWN_PING, 1)
    done, alive, wanted, stop, page_ready = (threading.Event() for _ in range(5))
    result = {}
    window_box = []
    early, early_lock = [], threading.Lock()   # the page shell's asset replies asked for before window_box is filled
    shown = [heads]   # the toolheads the window shows now; the choice is checked against them
    shown_on = [cur["i"]]   # the printer each of them came from
    # Per printer: its command list, multiACE mode, offered options and stored PA; a picked one's are read with its heads.
    first = data["printer_index"]
    info = {first: {"commands": extras.get("commands"), "multiace": data["multiace"], "ace_mode": extras.get("ace_mode"), "prefs": prefs, "pa": extras.get("pa") or {}, "map": mapping,
                  "pa_basis": extras.get("pa_basis")}}

    def refresher():   # one long-lived thread; refresh requests that arrive while it is busy coalesce
        while not stop.is_set():
            if not wanted.wait(0.5):
                continue
            wanted.clear()
            asked = dict(cur)
            try:
                view = P.u1.summarize(asked["client"].query(P.u1.STATUS_OBJECTS))
                if asked["i"] not in info:
                    try:
                        info[asked["i"]] = extras["reread"](asked["client"], asked["host"], view)
                    except Exception as e:   # status works; use only basic prefs
                        P.log("print setup: %s's commands and options not read (%r)" % (asked["host"], e))
                        info[asked["i"]] = {"commands": None, "prefs": {k: prefs[k] for k, *_, basic in P.u1.PREFERENCES
                                                                       if basic and k in prefs}, "pa": {}}
                if asked["i"] != cur["i"]:   # picked another printer meanwhile: its own read follows
                    continue
                fresh, own = view["heads"], info[asked["i"]]
                own.update(multiace=P.u1.multiace(view), ace_mode=(view.get("ace") or {}).get("mode"))
                own["map"] = {} if own["multiace"] else P.u1.auto_map(filaments, fresh)
                spools_now = P.setup_spools(asked["host"])   # the cards and the stored PA come from this one read of the tab
                own["pa"] = _pa_still(own["pa"], own.get("pa_basis"), fresh, spools_now)   # only what still holds
                shown.append(fresh)
                shown_on.append(asked["i"])
                window_box[0].post({"printer": asked["i"], "heads": fresh, "busy": P.u1.machine_busy(view), "doing": P.doing(view), "spools": spools_now,
                                    "tags": P.rfid_flags(view),
                                    "ace_advice": P.u1.ace_setup_advice(filaments, view.get("ace")),
                                    "map": {str(k): v for k, v in (own["map"] or P.u1.auto_map(filaments, fresh)).items()},
                                    "multiace": own["multiace"],   # switched on or off on the U1 meanwhile too
                                    **({"kinds": towerless_ops.material_kinds(filaments, fresh, spools_now)} if trial is not None else {}),
                                    "pa": {str(t): v for t, v in own["pa"].items()},   # always: a missing key leaves the page's old list
                                    **({"prefs": own["prefs"]} if printers else {})})
            except Exception as e:
                P.log("refresh failed: %s" % e)
                if printers:   # a picked printer that doesn't answer: the window says so, Send stays off
                    window_box[0].post({"printer_offline": asked["i"]})

    again, retry = {}, threading.Event()   # the dry run the page asked for last: another printer or toolhead picked

    def trier():
        while not stop.is_set():
            if not retry.wait(0.5):
                continue
            retry.clear()
            asked = dict(again)
            own = info.get(asked["i"])
            if own is None:      # its toolheads were never read; the page asks again once they are
                continue
            try:
                # the filaments of this file on the toolheads of the printer shown, the first one's map left out of it
                view = extras["dry"].preview(asked["host"], {} if own["multiace"] else {**(own.get("map") or {}), **asked["map"]},
                                             own["multiace"])
            except Exception as e:
                P.log("print setup: experimental features not read (%r)" % e)
                view = {}
            if not retry.is_set() and not stop.is_set():
                with contextlib.suppress(Exception):      # the window closed meanwhile
                    window_box[0].post({"experimental": view, "trial": asked["id"]})

    def ask_trial(msg):
        """{"trial": id, "map": {filament: toolhead}}: the page's preview no longer fits what it shows."""
        chosen = msg.get("map") if isinstance(msg.get("map"), dict) else {}
        used = {f["index"] for f in filaments}
        picks = {int(f): t for f, t in chosen.items() if str(f).isascii() and str(f).isdigit() and int(f) in used
                 and type(t) is int and 0 <= t < P.u1.TOOLHEADS}
        again.update(id=msg["trial"], i=cur["i"], host=cur["host"], map=picks)
        retry.set()

    def on_message(msg):
        if not isinstance(msg, dict):
            return
        reply = P.asset_reply(msg)
        if reply is not None:   # the page shell's parts; asked before create_window returned: sent once it has
            with early_lock:
                if not window_box:
                    early.append(reply)
                    return
            window_box[0].post(reply)
            return
        if msg.get("shown") or msg.get("ready"):
            alive.set()
        if msg.get("ready"):
            page_ready.set()
        pick = msg.get("printer")
        if type(pick) is int and 0 <= pick < len(printers) and pick != cur["i"]:
            p = printers[pick]
            try:
                cur.update(i=pick, host=p["host"], client=P.Moonraker(p["host"], p["api_key"], timeout=5))
            except Exception as e:   # an address it can't read: the window goes back to the previous printer
                P.log("print setup: printer %s not picked (%s)" % (p["host"], e))
                window_box[0].post({"printer_index": cur["i"]})
            wanted.set()
        if type(msg.get("trial")) is int and window_box and extras.get("dry") is not None:
            ask_trial(msg)
        if msg.get("refresh") and window_box:
            wanted.set()
        if msg.get("type") == "cmd" and window_box:
            threading.Thread(target=P._run_setup_command, args=(window_box[0], cur["host"], msg, wanted.set, stop),
                             name="u1control-setup-cmd", daemon=True).start()
        if msg.get("open_settings"):
            P.show_settings_tab()

    def on_submit(msg):
        result["data"] = msg
        done.set()

    def asked_to_stop():
        try:
            return bool(cancelled and cancelled())
        except Exception:
            return False

    window = ui.create_window(html, title=P.tr("U1 Control — print setup"), width=900, height=820,
                              on_message=on_message, on_close=done.set, on_submit=on_submit, style=ui.WINDOW_MODAL)
    with early_lock:
        window_box.append(window)
        waiting, early[:] = list(early), []
    for reply in waiting:
        window.post(reply)
    threading.Thread(target=refresher, name="u1control-refresh", daemon=True).start()
    if extras.get("top_view") is not None:
        threading.Thread(target=P._post_top_view, args=(window, extras["top_view"], page_ready, stop),
                         name="u1control-preview-post", daemon=True).start()
    if trial is not None:
        threading.Thread(target=P._post_top_view, args=(window, trial, page_ready, stop, "experimental"),
                         name="u1control-towerless-post", daemon=True).start()
        threading.Thread(target=trier, name="u1control-towerless-again", daemon=True).start()
    started = P.time.monotonic()
    try:
        while not done.wait(0.25):  # never wait forever on a window the UI thread never shows
            waited = P.time.monotonic() - started
            if asked_to_stop():
                window.close()
                raise P.Cancelled()
            if waited > P.SETUP_TIMEOUT:
                window.close()
                raise P.PrinterError(P.tr("print setup timed out; nothing was sent"))
            if not window.is_open():
                break
            if not alive.is_set() and waited > P.SETUP_SHOW_WAIT:
                window.close()
                raise P.PrinterError(P.tr("the print setup window didn't open (OrcaSlicer was busy); nothing was sent"))
    finally:
        stop.set()
    reply = result.get("data")
    if not isinstance(reply, dict) or reply.get("cancelled"):
        raise P.Cancelled()
    if (printers and reply.get("printer", cur["i"]) != cur["i"]) or shown_on[-1] != cur["i"]:
        raise P.PrinterError(P.tr("the picked printer's toolheads weren't read yet; nothing was sent"))
    moved, own = cur["i"] != first, info[cur["i"]]   # read with the heads shown last (shown_on)
    # the picked printer's own toolheads (or multiACE) and options; the same printer when multiACE was switched on or
    # off meanwhile: no map for multiACE to route, else its own (its warnings then need the window's confirmation)
    if moved or own["multiace"] != data["multiace"]:
        mapping = {} if own["multiace"] else P.u1.auto_map(filaments, shown[-1])
    answer = P._clean_answer(reply, filaments, mapping, shown[-1], own["prefs"], purifier, data["remember"], own["multiace"])
    if printers:   # where to send: the printer picked last
        answer["printer"] = {**printers[cur["i"]], "client": cur["client"]}
    use_pa = reply.get("stored_pa") is True
    # once more against the tab's cache now (no network): the spools may have changed since the last refresh
    own["pa"] = _pa_still(own["pa"], own.get("pa_basis"), shown[-1], P.setup_spools(cur["host"]))
    stored = {int(t): v for t, v in own["pa"].items()} if use_pa else {}
    return {**answer, "experimental": towerless_ops.chosen(reply, extras.get("options") or {}), "stored_pa": use_pa, "pa": {t: stored[t] for t in set(answer["map"].values()) if t in stored},
            "multiace": own["multiace"], "ace_mode": own.get("ace_mode"), **({"commands": own["commands"]} if moved else {})}


def _post_top_view(window, later, page_ready, stop, key="preview"):
    """The top view, computed while the window opened, into the page once it listens ({"preview": view | None});
    key "experimental": the dry run of Settings > Printing > Experimental, the same way."""
    started, what = P.time.monotonic(), "top view" if key == "preview" else "experimental features"
    try:
        view = later.result(timeout=120)
    except Exception as e:
        P.log("print setup: %s not drawn (%r)" % (what, e))
        view = None
    while not page_ready.wait(0.25):
        if stop.is_set():
            return
    if stop.is_set():
        return
    try:
        window.post({key: view})
        P.log("print setup: %s shown %.2f s after the window was asked for" % (what, P.time.monotonic() - started))
    except Exception as e:   # the window closed meanwhile
        P.log("print setup: %s not shown: %r" % (what, e))


def _check_destination(ctx, host, same=True):
    if not same or P.clean(ctx.config_value("print_host")) != host:
        raise P.PrinterError(P.tr("the printer address changed while the print setup was open; nothing was sent"))


def _still_valid(ctx, host, client, heads, mapping):
    """Right before anything is written or sent: same printer address, and the toolheads the print uses still hold
    what the user saw; otherwise nothing is sent. Returns the U1's status now (busy: nothing is run on it)."""
    _check_destination(ctx, host)
    view = P.u1.summarize(P.run_off_thread(lambda: client.query(P.u1.STATUS_OBJECTS)))
    _check_destination(ctx, host)
    t = P.agent.changed_head(heads, view["heads"], sorted(set(mapping.values())))
    if t is not None:
        raise P.PrinterError(P.tr(P.CHANGED_HEAD) % (t + 1, P.u1.head_change(heads[t], view["heads"][t])))
    return view
