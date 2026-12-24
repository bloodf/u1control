"""What the bloodf U1 Extended Firmware adds over paxx12's (Wave 7, docs/u1_apis.md of that firmware), read so that each
part is optional: on the stock firmware or paxx12's, every probe answers None (a 404, the web UI's page) and nothing
changes. Standard library only, free of the `orca` module.

- SpoolLink: GET /server/spoollink/status, POST /server/spoollink/assign {channel, spool_id} (0 clears).
- Cameras: GET /firmware-config/api/capabilities "cameras" ([{id, path, enabled}]: internal /webcam/, usb /webcam2/), else
  Moonraker's /server/webcams/list.
- Camera controls: GET/POST /server/camera_controls/<internal|usb>.
- Remote screen: GET /screen/mode {"view_only": bool}; POST /screen/touch then answers 403.
"""

import json
import re

from moonraker import PrinterError

CAMERAS = {"internal": "/webcam/", "usb": "/webcam2/"}
CONTROL_KEYS = ("exposure", "gain", "brightness", "contrast", "white_balance")
PRESETS = ("light_on", "light_off", "default")
SCREEN_MODE = "/screen/mode"


def _remote(client):
    return getattr(client, "remote", False) is True   # Snapmaker Cloud: no Moonraker endpoints of the fork's, no web server


def _missing(e):
    """A 4xx: the endpoint is not there (an older firmware). A 5xx or no answer is a failure, said as one."""
    return isinstance(e, PrinterError) and e.status is not None and 400 <= e.status < 500


def spoollink_status(client):
    """{"enabled", "spoolman_connected", "mirror_location", "printer_name", "tag_store", "assign_supported"}, or None
    where the firmware has no SpoolLink status (stock, paxx12) or it can't be read now."""
    if _remote(client):
        return None
    try:
        data = client.request("GET", "/server/spoollink/status", timeout=4)
    except (PrinterError, OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {"enabled": data.get("enabled") is True, "spoolman_connected": data.get("spoolman_connected") is True,
            "mirror_location": data.get("mirror_location") is True, "assign_supported": data.get("assign_supported") is True,
            "printer_name": str(data.get("printer_name") or "")[:64], "tag_store": str(data.get("tag_store") or "")[:32]}


def spoollink_assign(client, head, spool_id):
    """Link spool_id (0: none) to toolhead `head` through SpoolLink. False where the endpoint is missing (the caller then
    sends SET_SPOOL_ID); any other refusal raises, with SpoolLink's own reason."""
    try:
        client.request("POST", "/server/spoollink/assign", json_body={"channel": int(head), "spool_id": int(spool_id)},
                       timeout=30)
    except PrinterError as e:
        if e.status == 404:
            return False
        raise
    return True


def cameras(capabilities, webcams):
    """The camera ids ("internal", "usb") the printer serves, internal first: from capabilities "cameras" when there,
    else the webcams Moonraker lists under /webcam/ and /webcam2/. ["internal"] when neither says anything."""
    found = []
    caps = capabilities.get("cameras") if isinstance(capabilities, dict) else None
    if isinstance(caps, list):
        found = [c["id"] for c in caps if isinstance(c, dict) and c.get("id") in CAMERAS and c.get("enabled") is True]
    else:
        listed = webcams.get("webcams") if isinstance(webcams, dict) else None
        for cam in listed if isinstance(listed, list) else ():
            if not isinstance(cam, dict) or cam.get("enabled") is False:
                continue
            urls = " ".join(str(cam.get(k) or "") for k in ("stream_url", "snapshot_url"))
            found += [cid for cid, path in CAMERAS.items() if path in urls]
    ids = [cid for cid in CAMERAS if cid in found]
    return ids or ["internal"]


def has_feature(capabilities, name):
    feats = capabilities.get("features") if isinstance(capabilities, dict) else None
    return isinstance(feats, list) and name in feats


def _controls_path(camera):
    if camera not in CAMERAS:
        raise ValueError("camera %r" % (camera,))
    return "/server/camera_controls/" + camera


def control_state(raw):
    """{"available", "exposure", "gain", "brightness", "contrast", "white_balance", "flip": {horizontal, vertical},
    "ranges": {key: [min, max, step]}, "presets": [...]} of a camera_controls answer; numbers only."""
    raw = raw if isinstance(raw, dict) else {}
    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None   # noqa: E731
    flip = raw.get("flip") if isinstance(raw.get("flip"), dict) else {}
    ranges = {}
    names = {"exposure": ("exposure_absolute", "exposure_time_absolute", "exposure"), "gain": ("gain", "analogue_gain"),
             "brightness": ("brightness",), "contrast": ("contrast",), "white_balance": ("white_balance_temperature",)}
    for c in raw.get("controls") if isinstance(raw.get("controls"), list) else ():
        if not isinstance(c, dict):
            continue
        for key, aliases in names.items():
            if c.get("name") in aliases and key not in ranges and num(c.get("min")) is not None and num(c.get("max")) is not None:
                ranges[key] = [c["min"], c["max"], num(c.get("step")) or 1]
    return {"available": raw.get("available") is True, **{k: num(raw.get(k)) for k in CONTROL_KEYS},
            "flip": {side: flip.get(side) if isinstance(flip.get(side), bool) else None for side in ("horizontal", "vertical")},
            "ranges": ranges, "presets": [p for p in raw.get("presets") or () if p in PRESETS]}


def camera_controls(client, camera, values=None):
    """GET (values None) or POST the controls of one camera, as control_state. values: {exposure.., flip: {..},
    preset: light_on|light_off|default, save_preset: light_on|light_off}, checked here before they go out."""
    path = _controls_path(camera)
    if values is None:
        return control_state(client.request("GET", path, timeout=6))
    if not isinstance(values, dict):
        raise ValueError("camera controls")
    body = {}
    for key, value in values.items():
        if key in CONTROL_KEYS and isinstance(value, int) and not isinstance(value, bool):
            body[key] = value
        elif key == "flip" and isinstance(value, dict):
            body["flip"] = {s: value[s] for s in ("horizontal", "vertical") if isinstance(value.get(s), bool)}
        elif key == "preset" and value in PRESETS or key == "save_preset" and value in PRESETS[:2]:
            body[key] = value
        else:
            raise ValueError("camera control %r" % (key,))
    return control_state(client.request("POST", path, json_body=body, timeout=10))


def screen_view_only(client, capabilities=None):
    """True when the remote screen takes no touches (GET /screen/mode, else capabilities remote_screen_view_only);
    False on any firmware without the mode."""
    if _remote(client):
        return False
    try:
        data, headers = client.raw("GET", SCREEN_MODE, timeout=3)
        if "json" in (headers.get("Content-Type") or ""):
            mode = json.loads(data.decode("utf-8"))
            if isinstance(mode, dict) and isinstance(mode.get("view_only"), bool):
                return mode["view_only"]
    except (PrinterError, OSError, ValueError):
        pass
    return isinstance(capabilities, dict) and capabilities.get("remote_screen_view_only") is True


# ------------------------------------------------------------------ Slice 2: scheduler, RFID, runtime, AI, health
# capabilities "features" (firmware-config.py handle_capabilities) -> what u1control reads with it. Every one of these
# is asked only where the printer lists it: the stock firmware and paxx12's list none (no /capabilities at all).
KLIPPER_OBJECTS = {"chamber_soak": "u1_chamber_soak", "pause_at_layer": "u1_pause_at_layer", "quiet_mode": "u1_quiet_mode"}
RFID_CHANNELS = 4
HEX = "0123456789ABCDEF"
ARTIFACT_PREFIXES = ("calibration_data_", "resonances_", "shaper_type_", "shaper_calibrate_")
ARTIFACT_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}\.(png|csv)$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
SCHEDULE_MAX_S = 7 * 24 * 3600   # the firmware takes any future time; a week ahead is plenty for a print
SOAK = (("TARGET", "target", 25, 65), ("HOLD", "hold", 0, 7200), ("BED_TEMP", "bed_temp", 0, 120),
        ("HEATER_TEMP", "heater_temp", 0, 70), ("INNER_FAN", "inner_fan", 0, 1))   # u1_chamber_soak.cmd_CHAMBER_SOAK
NIGHT_BOOLS, NIGHT_TIMES = ("schedule_enabled", "dim_backlight"), ("start_time", "end_time")
NIGHT_NUMBERS = {"velocity": (1, 1000), "accel": (1, 50000), "z_accel": (1, 5000), "cavity_fan_cap": (0, 1), "led": (0, 1),
                 "backlight_pct": (0, 100)}   # night_mode._handle_config; u1control's own upper bounds on the speeds
AI_TOGGLES = ("main_enable", "clean_bed_enable", "noodle_enable", "wraphead_enable")
AI_LEVELS = {"sensitivity": ("low", "high"), "clean_bed_sensitivity": ("low", "high"), "noodle_sensitivity": ("low", "high"),
             "wraphead_sensitivity": ("low", "medium", "high")}   # ai_detection._handle_config


def features(capabilities, client=None):
    """The Wave 7 feature names this printer lists, [] for the stock firmware, paxx12 and Snapmaker Cloud."""
    if client is not None and _remote(client):
        return []
    feats = capabilities.get("features") if isinstance(capabilities, dict) else None
    return [f for f in feats if isinstance(f, str)][:64] if isinstance(feats, list) else []


def klipper_objects(capabilities):
    """{object: None} of the runtime objects to add to the status read: empty without those features."""
    return {obj: None for feat, obj in KLIPPER_OBJECTS.items() if has_feature(capabilities, feat)}


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def runtime(status, capabilities):
    """{"chamber_soak", "pause_at_layer", "quiet_mode"}: each the Klipper object's numbers and flags, or None where the
    printer lacks the feature or the object (a module not loaded)."""
    out = {}
    for feat, obj in KLIPPER_OBJECTS.items():
        raw = status.get(obj) if isinstance(status, dict) and has_feature(capabilities, feat) else None
        if not isinstance(raw, dict) or not raw:
            out[feat] = None
            continue
        out[feat] = {k: (v if isinstance(v, bool) else _num(v) if not isinstance(v, str) else v[:32])
                     for k, v in raw.items() if isinstance(v, (bool, int, float, str)) and k != "saved"}
    return out


def optional(client, method, path, body=None, params=None, timeout=6):
    """Moonraker's answer, or None where the endpoint is not there (a 404: the layer predates it)."""
    try:
        return client.request(method, path, params=params, json_body=body, timeout=timeout)
    except PrinterError as e:
        if e.status == 404:
            return None
        raise


def _text(v, n=200):
    return str(v)[:n] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def _int_in(v, lo, hi, what):
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        v = int(v)
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ValueError("%s must be %d to %d" % (what, lo, hi))
    return v


def _float_in(v, lo, hi, what):
    if isinstance(v, str):
        try:
            v = float(v)
        except ValueError:
            pass
    if _num(v) is None or v != v or not lo <= v <= hi:
        raise ValueError("%s must be %g to %g" % (what, lo, hi))
    return float(v)


def _bool(v, what):
    if isinstance(v, bool):
        return v
    raise ValueError("%s must be true or false" % what)


def valid_filename(name):
    """A G-code path in the gcodes root, as the firmware takes it (print_schedule, print_preflight)."""
    if not isinstance(name, str) or not name.strip() or len(name) > 255 or name.startswith("/") \
            or ".." in name.split("/") or any(ord(c) < 32 for c in name):
        raise ValueError("invalid file name")
    return name.strip()


# ---- print schedule (F3)

def schedule_view(raw):
    """GET /server/print_schedule/status as the page shows it; None for no answer."""
    if not isinstance(raw, dict):
        return None
    return {"scheduled": raw.get("scheduled") is True, "state": _text(raw.get("state"), 32),
            "filename": _text(raw.get("filename"), 255), "start_at": _num(raw.get("start_at")),
            "remaining_s": _num(raw.get("remaining_s")), "preheat_lead_s": _num(raw.get("preheat_lead_s")),
            "preheat_bed_temp": _num(raw.get("preheat_bed_temp")), "preheat_chamber_temp": _num(raw.get("preheat_chamber_temp")),
            "preheat_started": raw.get("preheat_started") is True, "error": _text(raw.get("error"))}


def schedule_body(filename, start_at, now, extruder_map=None, preferences=None, preheat_lead_s=None,
                  preheat_bed_temp=None, preheat_chamber_temp=None):
    """POST /server/print_schedule/set body, checked here as the firmware checks it (ValueError otherwise)."""
    body = {"filename": valid_filename(filename),
            "start_at": _float_in(start_at, now + 1, now + SCHEDULE_MAX_S, "start_at")}
    if preheat_lead_s is not None:
        body["preheat_lead_s"] = _float_in(preheat_lead_s, 0, 7200, "preheat_lead_s")
    if preheat_bed_temp is not None:
        body["preheat_bed_temp"] = _float_in(preheat_bed_temp, 0, 120, "preheat_bed_temp")
    if preheat_chamber_temp is not None:
        body["preheat_chamber_temp"] = _float_in(preheat_chamber_temp, 0, 75, "preheat_chamber_temp")
    if extruder_map is not None:
        if not isinstance(extruder_map, list) or len(extruder_map) != RFID_CHANNELS:
            raise ValueError("extruder_map must list 4 toolheads")
        body["extruder_map"] = [_int_in(t, 0, RFID_CHANNELS - 1, "extruder_map") for t in extruder_map]
    if preferences is not None:
        if not isinstance(preferences, dict) or len(preferences) > 32:
            raise ValueError("preferences")
        prefs = {}
        for k, v in preferences.items():
            if not re.fullmatch(r"[A-Za-z_]{1,40}", str(k)) or not (isinstance(v, (bool, int)) or
                                                               isinstance(v, str) and re.fullmatch(r"[\w,\[\]]{0,40}", v)):
                raise ValueError("preference %r" % (k,))
            prefs[k] = v
        body["preferences"] = prefs
    return body


def schedule_map(mapping):
    """[toolhead for config extruder 0..3] of a print setup map {filament: toolhead}; a filament it doesn't use keeps
    its own toolhead (the U1's default)."""
    return [mapping.get(f, f) if isinstance(mapping.get(f, f), int) else f for f in range(RFID_CHANNELS)]


def schedule_prefs(script):
    """{PARAM: value} of the SET_PRINT_PREFERENCES line of a pre-print script (u1.preprint_script): the firmware
    applies them again right before the scheduled start."""
    line = next((l for l in (script or "").splitlines() if l.startswith("SET_PRINT_PREFERENCES ")), "")
    return dict(p.split("=", 1) for p in line.split()[1:] if "=" in p)


# ---- RFID (F2)

def _channel(head):
    return _int_in(head, 0, RFID_CHANNELS - 1, "channel")


def rfid_view(raw):
    """The writer's answer (peek, write, cancel, status), with only text and numbers."""
    if not isinstance(raw, dict):
        return None
    spool = raw.get("current_openspool")
    out = {"writer_enabled": raw.get("writer_enabled") is True, "channel": _num(raw.get("channel")),
           "state": _text(raw.get("state"), 32), "uid": _text(raw.get("uid"), 32), "chip": _text(raw.get("chip"), 32),
           "writable": raw.get("writable") is True, "free_bytes": _num(raw.get("free_bytes")),
           "progress": _num(raw.get("progress")), "total": _num(raw.get("total")),
           "error_code": _text(raw.get("error_code"), 40), "message": _text(raw.get("message"), 300),
           "openspool": {str(k)[:32]: v if isinstance(v, (bool, int, float)) else _text(v, 64)
                         for k, v in spool.items() if isinstance(v, (str, int, float, bool))} if isinstance(spool, dict) else None}
    if isinstance(raw.get("channels"), list):
        out["channels"] = [{k: _text(c.get(k), 40) for k in ("uid", "card_type", "vendor", "type", "subtype", "color")}
                           for c in raw["channels"][:RFID_CHANNELS] if isinstance(c, dict)]
    return out


def _hex(v, sizes, what):
    text = (v or "").replace(":", "").strip().lstrip("#").upper() if isinstance(v, str) else ""
    if len(text) not in sizes or any(c not in HEX for c in text):
        raise ValueError("%s must be %s hex digits" % (what, " or ".join(map(str, sizes))))
    return text


def _word(v, what):
    if not isinstance(v, str) or not 0 < len(v.strip()) <= 32 or any(ord(c) < 32 for c in v):
        raise ValueError("%s must be 1 to 32 characters" % what)
    return v.strip()


RFID_FIELDS = {"head", "uid", "type", "color_hex", "brand", "subtype", "min_temp", "max_temp", "bed_min_temp",
               "bed_max_temp", "alpha", "weight", "diameter", "additional_color_hexes", "overwrite"}


def rfid_write_body(head, payload):
    """POST /server/rfid/write body: channel, the tag's uid (from a peek), type, color_hex, then the OpenSpool fields
    given (filament_tag_writer._wh_write's ranges) and overwrite. ValueError for anything else."""
    if not isinstance(payload, dict):
        raise ValueError("tag")
    body = {"channel": _channel(head), "uid": _hex(payload.get("uid"), (8, 14, 20), "uid"),
            "type": _word(payload.get("type"), "type"), "color_hex": _hex(payload.get("color_hex"), (6,), "color_hex")}
    for key in ("brand", "subtype"):
        if payload.get(key) not in (None, ""):
            body[key] = _word(payload[key], key)
    for key, hi in (("min_temp", 500), ("max_temp", 500), ("bed_min_temp", 150), ("bed_max_temp", 150), ("alpha", 255),
                    ("weight", 100000)):
        if payload.get(key) is not None:
            body[key] = _int_in(payload[key], 0, hi, key)
    if payload.get("diameter") is not None:
        body["diameter"] = _float_in(payload["diameter"], 0.01, 10, "diameter")
    extra = payload.get("additional_color_hexes")
    if extra:
        if not isinstance(extra, list) or len(extra) > 4:
            raise ValueError("at most 4 additional_color_hexes")
        body["additional_color_hexes"] = [_hex(c, (6,), "additional_color_hexes") for c in extra]
    if payload.get("overwrite") is not None:
        body["overwrite"] = _bool(payload["overwrite"], "overwrite")
    unknown = set(payload) - RFID_FIELDS
    if unknown:
        raise ValueError("unknown tag field %s" % sorted(unknown)[0])
    return body


# ---- runtime controls (F7, F8)

def soak_command(target, hold=None, bed_temp=None, heater_temp=None, inner_fan=None):
    """CHAMBER_SOAK TARGET=.. with the given parts, each in u1_chamber_soak's range."""
    given = {"target": target, "hold": hold, "bed_temp": bed_temp, "heater_temp": heater_temp, "inner_fan": inner_fan}
    parts = ["CHAMBER_SOAK"]
    for param, key, lo, hi in SOAK:
        if given[key] is not None:
            v = _float_in(given[key], lo, hi, key)
            parts.append("%s=%s" % (param, ("%.2f" % v) if key == "inner_fan" else ("%d" % round(v))))
    if len(parts) < 2 or not parts[1].startswith("TARGET="):
        raise ValueError("target must be 25 to 65")
    return " ".join(parts)


def pause_command(enable, layer=None):
    if not _bool(enable, "enable"):
        return "SET_PAUSE_AT_LAYER ENABLE=0"
    return "SET_PAUSE_AT_LAYER ENABLE=1 LAYER=%d" % _int_in(layer, 1, 100000, "layer")


def night_view(raw):
    if not isinstance(raw, dict):
        return None
    out = {k: raw.get(k) is True for k in ("active", "in_schedule_window", "schedule_enabled", "dim_backlight",
                                           "backlight_available")}
    out.update({k: _text(raw.get(k), 5) for k in NIGHT_TIMES})
    out.update({k: _num(raw.get(k)) for k in NIGHT_NUMBERS})
    out["manual_override"] = raw.get("manual_override") if isinstance(raw.get("manual_override"), bool) else None
    out["error"] = _text(raw.get("error"))
    return out


def night_config(cfg):
    """POST /server/night_mode/config body: only keys the firmware knows, each checked."""
    if not isinstance(cfg, dict) or not cfg:
        raise ValueError("nothing to change")
    body = {}
    for key, value in cfg.items():
        if key in NIGHT_BOOLS:
            body[key] = _bool(value, key)
        elif key in NIGHT_TIMES:
            if not isinstance(value, str) or not HHMM_RE.match(value.strip()):
                raise ValueError("%s must be HH:MM" % key)
            body[key] = value.strip()
        elif key in NIGHT_NUMBERS:
            lo, hi = NIGHT_NUMBERS[key]
            body[key] = _int_in(value, lo, hi, key) if key == "backlight_pct" else _float_in(value, lo, hi, key)
        else:
            raise ValueError("unknown setting %s" % key)
    return body


# ---- AI defect detection (F9)

def ai_view(raw):
    if not isinstance(raw, dict):
        return None
    cfg = raw.get("config") if isinstance(raw.get("config"), dict) else {}

    def section(name):
        sec = cfg.get(name) if isinstance(cfg.get(name), dict) else {}
        return {"enable": bool(sec.get("enable")) if "enable" in sec else None, "sensitivity": _text(sec.get("sensitivity"), 16)}
    return {"available": raw.get("available") is True, "lmd_running": raw.get("lmd_running") is True,
            "screen_gui": _text(raw.get("screen_gui"), 32), "camera_internal": _text(raw.get("camera_internal"), 32),
            "mqtt_ready": raw.get("mqtt_ready") is True, "is_detected": raw.get("is_detected") is True,
            "main_enable": bool(cfg.get("main_enable")) if "main_enable" in cfg else None,
            "sensitivity": _text(cfg.get("sensitivity"), 16),
            "noodle": section("noodle"), "clean_bed": section("clean_bed"), "wraphead": section("wraphead")}


def ai_config(cfg):
    if not isinstance(cfg, dict) or not cfg:
        raise ValueError("nothing to change")
    body = {}
    for key, value in cfg.items():
        if key in AI_TOGGLES:
            body[key] = 1 if _bool(value, key) else 0
        elif key in AI_LEVELS and value in AI_LEVELS[key]:
            body[key] = value
        else:
            raise ValueError("unknown setting %s" % key)
    return body


# ---- preflight and quick reprint (F10)

def preflight_view(raw):
    if not isinstance(raw, dict):
        return None
    issues = lambda key: [{"tool": _num(m.get("tool")), "field": _text(m.get("field"), 32),   # noqa: E731
                           "expected": _text(m.get("expected"), 40), "actual": _text(m.get("actual"), 40),
                           "message": _text(m.get("message"))}
                          for m in (raw.get(key) or [])[:16] if isinstance(m, dict)]
    bed = raw.get("clean_bed_check") if isinstance(raw.get("clean_bed_check"), dict) else {}
    pre = raw.get("preflight") if isinstance(raw.get("preflight"), dict) else raw
    if pre is not raw:
        return {**preflight_view(pre), "started": raw.get("started") is True}
    return {"ok": raw.get("ok") is True, "filename": _text(raw.get("filename"), 255), "mismatches": issues("mismatches"),
            "warnings": issues("warnings"),
            "clean_bed": bed.get("ai_master_enabled") is not False and bed.get("enabled") is not False}


# ---- health and calibration (F4, F5)

def _plain(v, depth=0):
    """JSON of numbers, text and flags only, as deep as the health answer goes (4 levels), lists cut at 32."""
    if isinstance(v, bool) or v is None or _num(v) is not None:
        return v
    if isinstance(v, str):
        return v[:200]
    if depth < 4 and isinstance(v, dict):
        return {str(k)[:64]: _plain(x, depth + 1) for k, x in list(v.items())[:64]}
    if depth < 4 and isinstance(v, list):
        return [_plain(x, depth + 1) for x in v[:32]]
    return None


def health_view(raw):
    if not isinstance(raw, dict):
        return None
    out = {k: _plain(raw.get(k)) if isinstance(raw.get(k), dict) else {} for k in
           ("emmc", "memory", "thermal", "modular_layer", "toolchanger")}
    out["alerts"] = [{"code": _text(a.get("code"), 64), "severity": _text(a.get("severity"), 16),
                      "message": _text(a.get("message"))} for a in (raw.get("alerts") or [])[:20] if isinstance(a, dict)]
    return out


def calibration_view(raw):
    if not isinstance(raw, dict):
        return None
    out = {k: _plain(raw.get(k)) if isinstance(raw.get(k), dict) else {} for k in
           ("smart_flow", "input_shaper", "phase_stepping", "wave7_flows")}
    shaper = out["input_shaper"]
    shaper["artifacts"] = [a for a in shaper.get("artifacts") or [] if isinstance(a, dict) and artifact_name(a.get("name"), False)]
    return out


def artifact_name(name, strict=True):
    """A calibration artifact the firmware serves (calibration_api ARTIFACT_NAME_RE and its prefixes)."""
    ok = isinstance(name, str) and bool(ARTIFACT_RE.match(name)) and name.startswith(ARTIFACT_PREFIXES)
    if strict and not ok:
        raise ValueError("not a calibration artifact")
    return ok
