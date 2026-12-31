"""Snapmaker U1 domain logic: toolheads, print options, filament mapping, firmware.

Command names and fields come from Snapmaker's open U1 Klipper source
(klippy/extras/print_task_config.py, purifier.py, filament_detect.py).
"""

import json
import math
import re
import threading
import time

from filmatch import DELTA_E_NEAR, colour_distance, delta_e, norm_colour  # noqa: F401  (shared with Spooler and Kobra Control)
from filmatch import material_base as material_family  # noqa: F401
from i18n import tr

TOOLHEADS = 4         # PHYSICAL_EXTRUDER_NUM
MAX_FILAMENTS = 32    # LOGICAL_EXTRUDER_NUM
EXTRUDERS = ("extruder", "extruder1", "extruder2", "extruder3")
HOTEND_MAX = 320      # °C: highest heater target u1control sends (the page, the Device tab)
BED_MAX = 110

# (key, SET_PRINT_PREFERENCES param, label, print_task_config field, basic)
# Basic = the three Snapmaker Orca always sends; the others only when the printer reports them.
PREFERENCES = (
    ("bed_level", "BED_LEVEL", "Auto bed leveling", "auto_bed_leveling", True),
    ("flow_calibrate", "FLOW_CALIBRATE", "Flow calibration", "flow_calibrate", True),
    ("time_lapse_camera", "TIME_LAPSE_CAMERA", "Time-lapse", "time_lapse_camera", True),
    ("auto_refill", "AUTO_REPLENISH_FILAMENT", "Auto-refill on run-out", "auto_replenish_filament", False),
    ("refill_any_colour", "REPLENISH_IGNORE_COLOR", "Refill from any colour", "replenish_ignore_color", False),
    ("tangle_detect", "FILAMENT_ENTANGLE_DETECT", "Tangle detection", "filament_entangle_detect", False),
    ("unload_when_done", "END_UNLOAD_FILAMENT", "Unload filament when done", "end_unload_filament", False),
    ("light_off_when_done", "END_LED_TURN_OFF", "Light off when done", "end_led_turn_off", False),
)
PREF_KEYS = tuple(p[0] for p in PREFERENCES)

# Camera checks: DEFECT_DETECTION_CONFIG (klippy/extras/defect_detection.py). The "defect_detection" status
# object is the module's stored config: {"main_enable", section: {"enable", "sensitivity"}}. The firmware only
# knows two levels here. (key, command prefix, label, status section, sensitivity pref key)
DETECTION = (
    ("spaghetti_detect", "NOODLE", "Spaghetti detection", "noodle", "spaghetti_level"),
    ("bed_check", "CLEAN_BED", "Foreign object check", "clean_bed", "bed_check_level"),
)
DETECTION_KEYS = tuple(d[0] for d in DETECTION)
DETECTION_LEVELS = ("low", "high")
TANGLE_LEVELS = ("low", "medium", "high")   # FILAMENT_ENTANGLE_SEN (print_task_config.py ENTANGLE_SENSITIVITY_*)
# Sensitivity pref key -> the levels the firmware accepts for it.
LEVELS = {"spaghetti_level": DETECTION_LEVELS, "bed_check_level": DETECTION_LEVELS, "tangle_level": TANGLE_LEVELS}
# Top-cover fan speed prefs, in percent. SET_PURIFIER_MODE's FAN_SPEED drives the exhaust fan in the cooling
# modes and the inner (recirculation) fan in keep-warm (purifier.py _setup_cool/_hot_chamber_mode).
COVER_FANS = ("exhaust_fan", "inner_fan")
PURIFIER_FAN = {"keep-warm": "inner_fan", "weak": "exhaust_fan", "strong": "exhaust_fan"}
COVER_FAN_DEFAULT = 60   # FAN_SPEED=0.6 in Snapmaker's U1 start G-code
COVER_FAN_LIVE = {"exhaust": "exhaust_fan", "inner": "inner_fan"}   # SET_PURIFIER FAN=<name> SPEED=0..1
# Recirculation (keep-warm) holds the chamber heat with the inner fan and the exhaust off (purifier.py modes 2
# MODE_PREHEAT_CHAMBER and 3 MODE_HOT_CHAMBER); Snapmaker's app refuses the exhaust fan then. So do we.
RECIRCULATION_MODES = (2, 3, "keep-warm")
EXHAUST_BLOCKED = "The exhaust fan stays off while the top cover recirculates (keep warm)"
# The command each extra pref needs. It is offered and sent only when the printer's own command list
# (Moonraker GET /printer/gcode/help) has that command: an older firmware just hides the control.
FEATURE_COMMANDS = {
    "spaghetti_detect": "DEFECT_DETECTION_CONFIG", "spaghetti_level": "DEFECT_DETECTION_CONFIG",
    "bed_check": "DEFECT_DETECTION_CONFIG", "bed_check_level": "DEFECT_DETECTION_CONFIG",
    "tangle_level": "SET_PRINT_PREFERENCES", "flow_calibrate_heads": "SET_PRINT_PREFERENCES",
    "exhaust_fan": "SET_PURIFIER_MODE", "inner_fan": "SET_PURIFIER_MODE",
}

TASK_FIELDS = ("filament_vendor", "filament_type", "filament_sub_type", "filament_color_rgba",
               "filament_color_multi", "filament_official", "filament_exist", "filament_soft",
               "extruder_map_table", "extruders_used", "reprint_info", "filament_spool_id",
               "filament_entangle_sen", "flow_calib_extruders") + tuple(p[3] for p in PREFERENCES)

# Stepper drivers as the U1's printer.cfg names them: TMC2240 on X and Y (they also read their own temperature),
# TMC2209 on Z and in each toolhead.
DRIVERS = (("X", "tmc2240 stepper_x"), ("Y", "tmc2240 stepper_y"), ("Z", "tmc2209 stepper_z"),
           *(("T%d" % (i + 1), "tmc2209 " + name) for i, name in enumerate(EXTRUDERS)))

# multiACE's `ace` status object, the fields its ENGINE_API (api_version 1) calls stable. Not the spool tables.
ACE_FIELDS = ("api_version", "mode", "head_source", "head_feeder", "head_ace", "ace_heads", "swap_in_progress", "aces")
ACE_API = 1
ACE_UNITS_MAX = 16   # unit indexes accepted from multiACE: more would be a bad answer, not a farm of ACEs
ACE_DRY_PROBE = "ACE_DRY"   # the printer's command list has it with multiACE installed

STATUS_OBJECTS = {
    "webhooks": None,
    "print_stats": None,
    "display_status": None,
    "virtual_sdcard": ["progress", "file_position", "file_size", "is_active", "pl_env_valid"],
    "machine_state_manager": ["main_state", "action_code", "maintenance_mode"],
    "pause_resume": ["is_paused"],
    "idle_timeout": ["state"],
    "stepper_enable": ["steppers"],
    "exception_manager": ["exceptions"],
    "gcode_move": ["speed_factor", "extrude_factor"],
    "toolhead": ["extruder", "homed_axes", "position"],
    "heater_bed": ["temperature", "target"],
    "print_task_config": list(TASK_FIELDS),
    "purifier": None,
    "defect_detection": None,
    "led cavity_led": ["color_data"],
    "fan": ["speed"],
    "fan_generic cavity_fan": ["speed"],        # M106 P2: the aux_cool_fan of [fan] (U1 printer.cfg)
    "temperature_sensor cavity": ["temperature"],
    "temperature_sensor Mainboard": ["temperature"],   # bloodf Extended Firmware (Wave 7); absent elsewhere
    **{obj: ["temperature", "drv_status"] for _, obj in DRIVERS},
    "filament_detect": ["info", "state"],   # RFID: Snapmaker, OpenRFID, OpenSpool, external readers
    "filament_feed left": None,   # keyed extruderN: channel_state, filament_detected, ...
    "filament_feed right": None,
    # nozzle_volume_type: standard | high_flow (firmware 1.6.0+, absent before); pressure_advance: Klipper's own
    **{name: ["temperature", "target", "state", "nozzle_volume_type", "pressure_advance"] for name in EXTRUDERS},
    "ace": list(ACE_FIELDS),   # multiACE (decay71/multiACE, docs/ENGINE_API.md); absent without it
}

# Top-cover purifier commands as Snapmaker's U1 start G-code emits them.
PURIFIER = {
    "keep-warm": "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=600",
    "weak": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=45 ALARM_TEMP=51 FAN_SPEED=0.6 DELAY_OFF=0",
    "strong": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=48 FAN_SPEED=0.6 DELAY_OFF=0",
}
STRONG_COOL_MAX, WEAK_COOL_MAX = 50, 70   # Snapmaker Orca's chamber_cooling_mode thresholds
ORCA_DEFAULT_SOFTENING = 100              # Orca's temperature_vitrification default (often unset)
SOFTENING_BY_TYPE = {                     # from Snapmaker's U1 filament profiles
    "PLA": 45, "PLA+": 45, "PLA-CF": 45, "PLA-GF": 45, "PVA": 45, "BVOH": 45,
    "TPU": 30, "TPE": 30, "PETG": 70, "PETG-CF": 70, "PET": 70, "PCTG": 90,
    "ABS": 100, "ASA": 100, "HIPS": 100, "PC": 120, "PA": 108, "PA-CF": 108, "PAHT-CF": 108,
}


def _at(values, i, default=None):
    return values[i] if isinstance(values, (list, tuple)) and 0 <= i < len(values) else default


def _not_none(value):
    """The firmware's text, "" for its NONE (an empty slot)."""
    text = str(value or "")
    return "" if text.strip().upper() == "NONE" else text


def head_change(before, after):
    """What changed on a toolhead, for the user: "PLA → PETG", "#FF0000 → #00FF00", "Elegoo → Sunlu", "PLA → empty",
    "the spool" (another spool of the same kind); "" when nothing did."""
    def shown(head):
        return (head.get("type") or "?") if head.get("loaded") else tr("empty")
    if bool(before.get("loaded")) != bool(after.get("loaded")) or before.get("type") != after.get("type"):
        return "%s → %s" % (shown(before), shown(after))
    for key in ("colour", "vendor"):
        if before.get(key) != after.get(key):
            return "%s → %s" % (before.get(key) or "?", after.get(key) or "?")
    return tr("the spool") if before.get("official") != after.get("official") else ""


def describe_toolheads(task):
    heads = []
    for t in range(TOOLHEADS):
        ftype = str(_at(task.get("filament_type"), t, "") or "")
        none = ftype.upper() in ("", "NONE")
        exist = _at(task.get("filament_exist"), t)
        multi = _at(task.get("filament_color_multi"), t)
        heads.append({
            "index": t,
            "type": "" if none else ftype,
            "vendor": _not_none(_at(task.get("filament_vendor"), t, "")),
            "sub_type": _not_none(_at(task.get("filament_sub_type"), t, "")),
            "colour": norm_colour(_at(task.get("filament_color_rgba"), t)),
            "colours": multi_colours(multi),
            "gradient": isinstance(multi, dict) and type(multi.get("mode")) is int and multi["mode"] == 1,
            "official": bool(_at(task.get("filament_official"), t, False)),
            # loaded: a named filament, the only kind a preset or a mapping can be matched to. unnamed: filament in the
            # head that nobody has named (no tag, never set up on the screen): its record says NONE, but it is not empty.
            "loaded": (bool(exist) if exist is not None else True) and not none,
            "unnamed": bool(exist) and none,
        })
    return heads


def multi_colours(multi):
    """Every colour of a spool from its filament_color_multi record {nums, alpha, mode, colors: [RRGGBB, ...]}: the
    first `nums` listed colours (the firmware's own count, never more than it lists). `mode` (0 segment, 1 gradient,
    docs/design/filament_detect.md of the Extended Firmware) is the head's "gradient"; segments otherwise."""
    if not isinstance(multi, dict) or not isinstance(multi.get("colors"), list):
        return []
    colours = [c for c in (norm_colour(x) for x in multi["colors"]) if c]
    nums = multi.get("nums")
    return colours[:nums] if isinstance(nums, int) and not isinstance(nums, bool) and nums > 0 else colours


def _hex_rgb(value):
    try:
        return "#%06X" % (int(value) & 0xFFFFFF)
    except (TypeError, ValueError):
        return norm_colour(value)


def _none(value):
    text = str(value if value is not None else "").strip()
    return "" if text.upper() in ("", "NONE", "0") else text


def rfid_tags(detect):
    """Parsed tag per toolhead from filament_detect.info (any reader: Snapmaker, OpenRFID,
    OpenSpool, external NFC). None when no tag was read for that head."""
    infos = (detect or {}).get("info") or []
    tags = []
    for t in range(TOOLHEADS):
        info = _at(infos, t)
        info = info if isinstance(info, dict) else {}
        ftype = _none(info.get("MAIN_TYPE"))
        uid = info.get("CARD_UID")
        uid = "".join("%02X" % (b & 0xFF) for b in uid if isinstance(b, int)) if isinstance(uid, list) else _none(uid)
        uid = "" if uid and not uid.strip("0") else uid  # all-zero = empty reader slot
        if not ftype and not uid:
            tags.append(None)
            continue
        try:
            n = max(1, min(int(info.get("COLOR_NUMS") or 1), 5))
        except (TypeError, ValueError):   # a reader that wrote garbage must not break the whole status
            n = 1
        tags.append({
            "vendor": _none(info.get("VENDOR")), "manufacturer": _none(info.get("MANUFACTURER")),
            "type": ftype, "sub_type": _none(info.get("SUB_TYPE")),
            "colour": _hex_rgb(info.get("RGB_1")),
            "colours": [c for c in (_hex_rgb(info.get("RGB_%d" % i)) for i in range(1, n + 1)) if c],
            "hotend_min": info.get("HOTEND_MIN_TEMP") or None, "hotend_max": info.get("HOTEND_MAX_TEMP") or None,
            "bed_temp": info.get("BED_TEMP") or None, "diameter": info.get("DIAMETER") or None,
            "weight": info.get("WEIGHT") or None, "sku": _none(info.get("SKU")), "uid": uid,
            "official": bool(info.get("OFFICIAL")),
        })
    return tags


def rfid_signature(tag):
    """What identifies a read: changes when a different spool/tag is read."""
    return tag and tuple(tag.get(k) for k in ("uid", "type", "vendor", "sub_type", "colour"))


def _enabled_heads(bits):
    if not isinstance(bits, list) or len(bits) != TOOLHEADS or any(
            type(bit) not in (int, bool) or bit not in (0, 1) for bit in bits):
        return None
    return [i for i, on in enumerate(bits) if on]


def printer_options(task, detection=None):
    """Print options the printer reports, as set now: {key: bool}. detection: the defect_detection object."""
    found = {}
    for key, _, _, field, _ in PREFERENCES:
        if field in task:
            v = task[field]
            if key in ("bed_level", "flow_calibrate") and (type(v) not in (int, bool) or v not in (0, 1)):
                continue
            found[key] = any(v) if isinstance(v, list) else bool(v)
    for key, _, _, section, _ in DETECTION:
        part = (detection or {}).get(section)
        if isinstance(part, dict) and "enable" in part:
            found[key] = bool(detection.get("main_enable", True)) and bool(part["enable"])
    return found


def printer_tuning(task, detection=None):
    """The non-toggle print settings the printer reports: sensitivity levels and the flow-calibration heads."""
    found = {}
    for _, _, _, section, key in DETECTION:
        part = detection.get(section) if isinstance(detection, dict) else None
        level = part.get("sensitivity") if isinstance(part, dict) else None
        if level in DETECTION_LEVELS:
            found[key] = level
    if task.get("filament_entangle_sen") in TANGLE_LEVELS:
        found["tangle_level"] = task["filament_entangle_sen"]
    heads = _enabled_heads(task.get("flow_calib_extruders"))
    if heads is not None:
        found["flow_calibrate_heads"] = heads
    return found


def supports(key, commands):
    """True when the printer has the command pref `key` needs. commands: gcode_commands(), or None = unknown,
    which offers only the original options (no guess is ever sent)."""
    need = FEATURE_COMMANDS.get(key)
    return need is None or (commands is not None and need in commands)


def features(commands):
    """What the page may show for this printer: the extra pref keys it can take, plus "cover_fan" (SET_PURIFIER)."""
    keys = [k for k in FEATURE_COMMANDS if supports(k, commands)]
    return keys + (["cover_fan"] if "SET_PURIFIER" in (commands or ()) else [])


def offered_extras(saved, view, commands):
    """The extra print options to offer for this printer, with their starting values: the saved choice when
    there is one, else what the printer has now (view["options"] / view["tuning"]), else a default."""
    have = {**(view.get("tuning") or {}), **{k: v for k, v in (view.get("options") or {}).items() if k in DETECTION_KEYS}}
    if (view.get("purifier") or {}).get("fitted"):
        have.update({k: COVER_FAN_DEFAULT for k in COVER_FANS})
    if (view.get("options") or {}).get("tangle_detect") is not None:
        have.setdefault("tangle_level", "medium")   # the firmware's default
    offered = {k: (saved or {}).get(k, v) for k, v in have.items() if k in FEATURE_COMMANDS}
    return clean_prefs(offered, commands)


def pick_prefs(offered, picked):
    """The pop-up's answer, limited to what was offered and cleaned: a key that was not offered is not sent."""
    picked = picked or {}
    return clean_prefs({k: picked.get(k, v) for k, v in (offered or {}).items()})


def clean_prefs(prefs, commands=False):
    """Validate print preferences from the page or the pop-up: unknown keys and bad values are dropped.
    Toggles -> bool, *_level -> a level the firmware takes, flow_calibrate_heads -> sorted head indexes,
    exhaust_fan/inner_fan -> 0..100 percent. commands (gcode_commands()) also drops what the printer lacks;
    leave it out to skip that check."""
    out = {}
    for key, value in (prefs or {}).items():
        if value is None or (commands is not False and not supports(key, commands)):
            continue
        if key in PREF_KEYS or key in DETECTION_KEYS:
            if isinstance(value, str):   # "false" is not true
                value = {"true": True, "1": True, "on": True, "yes": True,
                         "false": False, "0": False, "off": False, "no": False}.get(value.strip().lower())
                if value is None:
                    continue
            out[key] = bool(value)
        elif key in LEVELS and str(value).lower() in LEVELS[key]:
            out[key] = str(value).lower()
        elif key == "flow_calibrate_heads" and isinstance(value, (list, tuple)):
            heads = {h for h in value if isinstance(h, int) and not isinstance(h, bool) and 0 <= h < TOOLHEADS}
            out[key] = sorted(heads)
        elif key in COVER_FANS and isinstance(value, (int, float)) and not isinstance(value, bool) \
                and math.isfinite(value):
            out[key] = int(max(0, min(100, round(value))))
    return out


def preference_commands(prefs, used=()):
    """SET_PRINT_PREFERENCES and DEFECT_DETECTION_CONFIG lines for cleaned prefs (clean_prefs). A key that is
    absent leaves the printer's own setting alone. used: the heads the print uses (for END_UNLOAD_FILAMENT)."""
    params = []
    for key, param, _, _, _ in PREFERENCES:
        value = prefs.get(key)
        if value is None:
            continue
        if key == "unload_when_done":
            params.append("%s=[%s]" % (param, ",".join("1" if value and t in used else "0" for t in range(TOOLHEADS))))
        elif key == "flow_calibrate" and value and prefs.get("flow_calibrate_heads") is not None:
            heads = prefs["flow_calibrate_heads"]   # the firmware fails the whole command on an empty list
            params.append("FLOW_CALIBRATE=%d" % (1 if heads else 0))
            if heads:
                params.append("FLOW_CALIBRATE_EXTRUDERS=" + ",".join(map(str, heads)))
        else:
            params.append("%s=%d" % (param, 1 if value else 0))
    if prefs.get("tangle_level"):
        params.append("FILAMENT_ENTANGLE_SEN=" + prefs["tangle_level"])
    lines = ["SET_PRINT_PREFERENCES " + " ".join(params)] if params else []
    detect = []
    for key, prefix, _, _, level_key in DETECTION:
        if prefs.get(key) is not None:
            detect.append("%s_ENABLE=%d" % (prefix, 1 if prefs[key] else 0))
        level = prefs.get(level_key)
        if level:
            detect.append("%s_SENSITIVITY=%s" % (prefix, level))
    if detect:
        # MAIN_ENABLE gates every camera check; switch it on with any of them, never off (the nozzle check uses it).
        on = any(prefs.get(k) for k in DETECTION_KEYS)
        lines.append("DEFECT_DETECTION_CONFIG " + " ".join((["MAIN_ENABLE=1"] if on else []) + detect))
    return lines


def exhaust_blocked(mode):
    """True in recirculation: the purifier status mode 2/3, or the print's "keep-warm" mode."""
    return not isinstance(mode, bool) and mode in RECIRCULATION_MODES


def cover_fan_command(fan, percent, mode=None, lock=False):
    """SET_PURIFIER for one top-cover fan now (purifier.py cmd_SET_PURIFIER: FAN=exhaust|inner, SPEED 0..1;
    0 turns it off after the firmware's delay). mode: the purifier's current mode (exhaust refused in recirculation),
    unless lock: the firmware keeps a speed set by hand in every mode (purifier exhaust_manual_lock, bloodf Extended)."""
    if fan not in COVER_FAN_LIVE:
        raise ValueError(tr("unknown top-cover fan %r") % (fan,))
    pct = clean_prefs({COVER_FAN_LIVE[fan]: percent}).get(COVER_FAN_LIVE[fan])
    if pct is None:
        raise ValueError(tr("nothing to change"))
    if fan == "exhaust" and pct > 0 and exhaust_blocked(mode) and lock is not True:
        raise ValueError(tr(EXHAUST_BLOCKED))
    return "SET_PURIFIER FAN=%s SPEED=%.2f" % (fan, pct / 100)


def fan_command(fan, percent):
    """The part cooling fan (M106, T1's [fan]) or the aux cooling fan (fan_generic cavity_fan) at percent 0..100."""
    if fan not in ("part", "aux"):
        raise ValueError(tr("unknown fan %r") % (fan,))
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 100:
        raise ValueError(tr("%s out of range (0 to %d)") % ("%s %%" % (percent,), 100))
    if fan == "part":
        return "M106 S%d" % round(percent * 255 / 100)
    return "SET_FAN_SPEED FAN=cavity_fan SPEED=%.2f" % (percent / 100)


def driver_states(status):
    """[{"name", "temp" (°C, TMC2240 only), "state": "ot" | "otpw" | "ok" | None}] for DRIVERS. u1-klipper tmc.py
    get_status gives both None while the motor is off, and keeps only the set flags in drv_status."""
    out = []
    for name, obj in DRIVERS:
        st = _dict(status.get(obj))
        drv = st.get("drv_status")
        state = None if not isinstance(drv, dict) else "ot" if drv.get("ot") else "otpw" if drv.get("otpw") else "ok"
        out.append({"name": name, "temp": st.get("temperature"), "state": state})
    return out


def purifier_command(mode, prefs=None):
    """The SET_PURIFIER_MODE line for mode, with the matching top-cover fan's speed from prefs when set."""
    cmd = PURIFIER[mode]
    pct = (prefs or {}).get(PURIFIER_FAN[mode])
    if pct is None:
        return cmd
    return re.sub(r"FAN_SPEED=[\d.]+", "FAN_SPEED=%.2f" % (max(0, min(100, pct)) / 100), cmd)


def _dict(x):
    """x when it is a dict, else {}: one oddly shaped field of the status must not fail the whole view."""
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def summarize(status):
    """Compact state for the UI from a STATUS_OBJECTS query."""
    stats = _dict(status.get("print_stats"))
    sd = _dict(status.get("virtual_sdcard"))
    task = _dict(status.get("print_task_config"))
    active = _dict(status.get("toolhead")).get("extruder", "extruder")
    led = _dict(status.get("led cavity_led")).get("color_data")
    temps = []
    for i, name in enumerate(EXTRUDERS):
        e = _dict(status.get(name))
        # "state" is the park detector: ACTIVATE = on the carriage, PARKED = in its dock (park_detector.py)
        temps.append({"temp": e.get("temperature"), "target": e.get("target"), "active": name == active,
                      "picked": e.get("state") == "ACTIVATE", "pa": _pa_value(e.get("pressure_advance"))})
    purifier = _dict(status.get("purifier"))
    webhooks = _dict(status.get("webhooks"))
    wh_state = str(webhooks.get("state") or "").strip().lower()
    halted = wh_state in ("shutdown", "error")   # Klipper stopped (emergency stop): print_stats keeps its stale state
    return {
        "state": wh_state if halted else stats.get("state") or wh_state or "unknown",
        "message": (webhooks.get("state_message") or stats.get("message") or "") if halted
        else stats.get("message") or webhooks.get("state_message", ""),
        "halted": halted,
        "filename": stats.get("filename") or "",
        "progress": _dict(status.get("display_status")).get("progress", sd.get("progress")),
        "file_progress": sd.get("progress"),   # the file position: what the U1's screen counts time left by
        "print_duration": stats.get("print_duration"),
        "total_duration": stats.get("total_duration"),
        "filament_used": stats.get("filament_used"),
        "layer": _dict(stats.get("info")).get("current_layer"),
        "total_layers": _dict(stats.get("info")).get("total_layer"),
        "speed_factor": _dict(status.get("gcode_move")).get("speed_factor"),
        "bed": {"temp": _dict(status.get("heater_bed")).get("temperature"),
                "target": _dict(status.get("heater_bed")).get("target")},
        "extruders": temps,
        "heads": [{**h, "nozzle": norm_nozzle(_dict(status.get(EXTRUDERS[h["index"]])).get("nozzle_volume_type"))}
                  for h in describe_toolheads(task)],
        # Every field a head's record needs, one entry per head: a partial or malformed answer describes empty heads,
        # which is no filament change (#313). filament_color_multi is left out: it only adds colours.
        "heads_read": all(isinstance(task.get(k), list) and len(task[k]) >= TOOLHEADS
                          for k in TASK_FIELDS[:4] + TASK_FIELDS[5:7]),
        "options": printer_options(task, status.get("defect_detection")),
        "unload_heads": _enabled_heads(task.get("end_unload_filament")),
        "tuning": printer_tuning(task, status.get("defect_detection")),
        "light": bool(led[0][3]) if isinstance(led, list) and led and isinstance(led[0], (list, tuple))
        and len(led[0]) > 3 else None,
        "purifier": {"fitted": purifier.get("power_detected"), "mode": purifier.get("mode"),
                     "recirculating": exhaust_blocked(purifier.get("mode")),
                     "exhaust": _dict(purifier.get("exhaust_fan")).get("speed"),
                     "inner": _dict(purifier.get("inner_fan")).get("speed"),
                     # bloodf Extended Firmware: a hand-set exhaust speed held in every mode until EXHAUST_LOCK=0
                     "exhaust_lock": purifier.get("exhaust_manual_lock") is True,
                     "exhaust_override": purifier.get("exhaust_manual_override") is True,
                     "exhaust_min": purifier.get("exhaust_min_speed")},
        "fan": _dict(status.get("fan")).get("speed"),
        "aux_fan": _dict(status.get("fan_generic cavity_fan")).get("speed"),
        "chamber": _dict(status.get("temperature_sensor cavity")).get("temperature"),
        "mainboard_temp": _dict(status.get("temperature_sensor Mainboard")).get("temperature"),
        "drivers": driver_states(status),
        "feed": feed_states(status),
        "rfid": rfid_tags(status.get("filament_detect")),
        "machine_state": _main_state(_dict(status.get("machine_state_manager")).get("main_state")),
        "power_loss": bool(sd.get("pl_env_valid")) and not is_busy(stats.get("state")) and not halted,
        "reprint": task.get("reprint_info") if sd.get("pl_env_valid") else None,
        "exceptions": _dict(status.get("exception_manager")).get("exceptions") or [],
        "ace": ace_view(status.get("ace")),
        **({"used_heads": _enabled_heads(task["extruders_used"])} if "extruders_used" in task else {}),
        "extruder_map": task.get("extruder_map_table"),   # filament -> toolhead the next print follows
    }


MAIN_STATES = ("IDLE", "PRINTING", "XYZ_OFFSET_CALIBRATE", "BED_LEVELING", "FLOW_CALIBRATION", "SHAPER_CALIBRATE",
               "UPGRADING", "ABNORMAL", "SCREWS_TILT_ADJUST", "AUTO_LOAD", "AUTO_UNLOAD", "MANUAL_LOAD",
               "PARK_POINT_MANUAL_CALIBRATION", "HOMING_ORIGIN_CALIBRATION")


def _main_state(value):
    """machine_state_manager.main_state arrives as an IntEnum value or its name."""
    if isinstance(value, int) and 0 <= value < len(MAIN_STATES):
        return MAIN_STATES[value]
    return str(value).rsplit(".", 1)[-1].upper() if value not in (None, "") else ""


def machine_busy(view):
    """Printing, or the U1 is in the middle of loading / calibrating / upgrading."""
    return is_busy(view.get("state")) or view.get("machine_state") not in ("", "IDLE")


CALIBRATIONS = {   # name -> command; all require an idle U1 (machine_state_manager gate)
    "bed_mesh": "AUTO_BED_MESH_CALIBRATE",
    "input_shaper": "SHAPER_CALIBRATE",
    "flow": "FLOW_CALIBRATE",
}


def feed_states(status):
    """Per toolhead feeder state ('load_finish', 'wait_insert', 'unload_doing', ...)."""
    merged = {}
    for name in ("filament_feed left", "filament_feed right"):
        merged.update(_dict(status.get(name)))
    out = []
    for t in range(TOOLHEADS):
        ch = _dict(merged.get("extruder%d" % t))
        out.append({"state": ch.get("channel_state", ""), "detected": ch.get("filament_detected"),
                    "error": ch.get("channel_error", "")})
    return out


def load_command(head):
    """Screen-equivalent auto load for a toolhead (filament must be inserted in its inlet)."""
    return "AUTO_FEEDING EXTRUDER=%d LOAD=1" % int(head)


def unload_command(head):
    return "AUTO_FEEDING EXTRUDER=%d UNLOAD=1" % int(head)


BATCH_MACRO = "AUTO_FEEDING_BATCH"


def unload_batch(heads):
    """The screen's "unload several" (u1-klipper lava/fluidd.cfg AUTO_FEEDING_BATCH; seen in klippy.log as FEED_AUTO
    ... ACTION=DOING STAGE=prepare|doing): START keeps the nozzle targets, each head is prepared (picked and heated,
    the next head preheating with it: NEXT_EXTRUDER) then unloaded, and the call without ACTION ends the batch
    (nozzles back to their targets while printing or paused, else off). Returns (start, [lines per head], end)."""
    heads = [int(h) for h in heads]
    steps = []
    for k, head in enumerate(heads):
        prepare = "%s ACTION=DOING STAGE=prepare EXTRUDER=%d UNLOAD=1" % (BATCH_MACRO, head)
        if k + 1 < len(heads):
            prepare += " NEXT_EXTRUDER=%d" % heads[k + 1]
        steps.append([prepare, "%s ACTION=DOING STAGE=doing EXTRUDER=%d UNLOAD=1" % (BATCH_MACRO, head)])
    return "%s ACTION=START" % BATCH_MACRO, steps, BATCH_MACRO


def load_batch(heads):
    """The screen's "load several" (klippy.log: FEED_AUTO ... ACTION=DOING EXTRUDER=0 NEXT_EXTRUDER=1 LOAD=1): as
    unload_batch, but one step per head, no prepare/doing stages. Returns (start, [lines per head], end)."""
    heads = [int(h) for h in heads]
    steps = []
    for k, head in enumerate(heads):
        line = "%s ACTION=DOING EXTRUDER=%d LOAD=1" % (BATCH_MACRO, head)
        if k + 1 < len(heads):
            line += " NEXT_EXTRUDER=%d" % heads[k + 1]
        steps.append([line])
    return "%s ACTION=START" % BATCH_MACRO, steps, BATCH_MACRO


def park_command(head):
    """Put a picked-up toolhead back in its dock: PARK_<extruder name> (extruder.py registers PARK_EXTRUDER,
    PARK_EXTRUDER1..3; it homes first if needed)."""
    return "PARK_" + EXTRUDERS[int(head)].upper()


def is_busy(state):
    return state in ("printing", "paused")


# --------------------------------------------------------------------- firmware

def ext_facts(ext_status):
    """{label: text} of a Firmware Config GET /api/status answer: paxx12's flat {"Version": ...}, or the sections newer
    releases send ({"version": {"title", "items": [{"label", "value"}]}}). Only text values; nothing else is trusted."""
    out = {}
    for key, value in (ext_status.items() if isinstance(ext_status, dict) else ()):
        items = value.get("items") if isinstance(value, dict) else None
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("label"), str) and isinstance(item.get("value"), str):
                    out.setdefault(item["label"], item["value"].strip())
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            out.setdefault(str(key), str(value))
    return out


def detect_firmware(printer_info, ext_status=None, capabilities=None):
    """{'kind': 'extended'|'stock', 'version', 'fork': 'paxx12'|'bloodf'|'', 'brand', 'source_url', 'active_layer'}.
    Extended writes '-paxx12' into /etc/FULLVERSION, which Klipper reports as software_version; a Firmware Config API
    answer confirms it. ForgeU1 (the bloodf fork) says so in GET /firmware-config/api/capabilities (fork, brand) or
    its Source, and versions it '-forgeu1-' (older builds '-bloodf-')."""
    version = str((printer_info or {}).get("software_version") or "")
    facts, caps = ext_facts(ext_status), capabilities if isinstance(capabilities, dict) else {}
    low = version.lower()
    brand = str(caps.get("brand") or "").strip()[:64]
    forgeu1 = caps.get("fork") == "bloodf" or brand.lower() == "forgeu1" or "forgeu1" in low or "bloodf" in low
    extended = forgeu1 or "paxx12" in low or isinstance(ext_status, dict)
    version = version or str(facts.get("Version") or caps.get("version") or "")
    source = str(caps.get("source_url") or facts.get("Source") or "").strip()
    source = source if source.startswith("https://") and len(source) < 256 else ""   # a link the page opens
    forgeu1 = forgeu1 or "/bloodf/" in source.lower()
    extended = extended or forgeu1
    layer = str(caps.get("active_layer") or facts.get("Active Layer") or "").strip()[:64]
    return {"kind": "extended" if extended else "stock", "version": version,
            "fork": "bloodf" if forgeu1 else "paxx12" if extended else "",
            "brand": brand or ("ForgeU1" if forgeu1 else ""), "source_url": source, "active_layer": layer}


# --------------------------------------------------------------------- mapping

def match_cost(f, h):
    """Lower is a better filament -> toolhead fit: exact type, then family, then colour (delta_e)."""
    s = delta_e(f.get("colour"), h.get("colour"))
    if (f.get("type") or "").upper() != (h.get("type") or "").upper():
        s += 1e6 if material_family(f.get("type")) == material_family(h.get("type")) else 1e7
    return s


def auto_map(filaments, heads):
    """{filament index: toolhead}. Exact type, then family, then nearest colour; globally best
    pairs first so an early filament can't steal a later one's exact match. Shares heads when
    there are more filaments than loaded heads."""
    loaded = [h["index"] for h in heads if h["loaded"]]
    if not loaded:
        return {f["index"]: f["index"] % TOOLHEADS for f in filaments}

    score = match_cost
    mapping, taken = {}, set()
    pairs = sorted((score(f, heads[t]), f["index"], t) for f in filaments for t in loaded)
    for _, fi, t in pairs:
        if fi not in mapping and t not in taken:
            mapping[fi] = t
            taken.add(t)
    for f in filaments:
        if f["index"] not in mapping:
            mapping[f["index"]] = min(loaded, key=lambda t: (score(f, heads[t]), t))
    return mapping


def mapping_warnings(filaments, heads, mapping):
    """Human-readable problems with a mapping (empty head, other material)."""
    out = []
    by_index = {f["index"]: f for f in filaments}
    for fi, t in sorted(mapping.items()):
        f, h = by_index.get(fi), heads[t] if 0 <= t < len(heads) else None
        if f is None or h is None:
            continue
        if h.get("unnamed"):
            out.append(tr("Filament %d → T%d: the filament there is not named") % (fi + 1, t + 1))
        elif not h["loaded"]:
            out.append(tr("Filament %d → T%d: toolhead is empty") % (fi + 1, t + 1))
        elif material_family(f.get("type")) != material_family(h["type"]):
            out.append(tr("Filament %d (%s) → T%d loaded with %s") % (fi + 1, f.get("type"), t + 1, h["type"]))
        if nozzle_differs(f, h):
            out.append(tr("Filament %d was sliced for a %s nozzle; T%d has a %s nozzle")
                       % (fi + 1, nozzle_name(f["nozzle"]), t + 1, nozzle_name(h["nozzle"])))
    return out


def warning_ids(filaments, heads, mapping):
    """Stable ids of a mapping's warnings, the ones the print setup must have acknowledged before sending:
    "empty:<filament>:<toolhead>", "unnamed:<filament>:<toolhead>", "material:<filament>:<toolhead>" and
    "nozzle:<filament>:<toolhead>" (0-based).
    The page builds the same ids from what it shows; a mismatch (another mapping, toolheads refreshed meanwhile) means nothing is sent."""
    out = []
    by_index = {f["index"]: f for f in filaments}
    for fi, t in sorted(mapping.items()):
        f, h = by_index.get(fi), heads[t] if 0 <= t < len(heads) else None
        if f is None or h is None:
            continue
        if h.get("unnamed"):
            out.append("unnamed:%d:%d" % (fi, t))
        elif not h["loaded"]:
            out.append("empty:%d:%d" % (fi, t))
        elif material_family(f.get("type")) != material_family(h["type"]):
            out.append("material:%d:%d" % (fi, t))
        if nozzle_differs(f, h):
            out.append("nozzle:%d:%d" % (fi, t))
    return out


def preprint_script(mapping, prefs, commands=False):
    """Commands Snapmaker Orca sends before a print starts (refused by firmware mid-print). commands: see
    clean_prefs. An empty mapping (multiACE routes the filaments) sends the print options only."""
    lines = ["SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=%d MAP_EXTRUDER=%d" % (f, t) for f, t in sorted(mapping.items())]
    used = sorted(set(mapping.values()))
    if used:
        lines.append("SET_PRINT_USED_EXTRUDERS EXTRUDERS=" + ",".join(map(str, used)))
    lines += preference_commands(clean_prefs(prefs, commands), used)   # a key not offered: the printer keeps its setting
    return "\n".join(lines)


def _gcode_word(value):
    """Klipper param values can't hold spaces/semicolons; keep it readable."""
    return re.sub(r"[\s;=\"'\\#]+", "_", str(value or "").strip())[:32] or "Generic"


STOCK_COLOURS_MAX = 5   # FILAMENT_COLOR_NUMS_MAX of Snapmaker's print_task_config.py (u1-klipper, GPL-3.0)


def stock_colours(colours):
    """2 to STOCK_COLOURS_MAX colours as '#RRGGBB' for COLOR_NUMS / COLORS, or None."""
    if not isinstance(colours, (list, tuple)) or not 2 <= len(colours) <= STOCK_COLOURS_MAX:
        return None
    if not all(isinstance(c, str) and re.fullmatch(r"#[0-9A-F]{6}", c) for c in colours):
        return None
    return list(colours)


def filament_config_command(head, vendor, ftype, sub_type="", colour="#FFFFFF", force=False, soft=None, colours=None,
                            keep_colours=False):
    """SET_PRINT_FILAMENT_CONFIG for one toolhead. Official RFID spools need FORCE=1. colours: every colour of one
    multi-colour spool (stock_colours, the first the main one), written as COLOR_NUMS / COLORS / MULTI_MODE=0 (side
    by side) instead of FILAMENT_COLOR_RGBA. keep_colours: no colour parameter, so the firmware keeps the head's colour
    record as it is (FILAMENT_COLOR_RGBA alone leaves one colour). The firmware resets the head's pressure advance on
    every write."""
    c = norm_colour(colour) or "#FFFFFF"
    many = stock_colours(colours)
    parts = ["SET_PRINT_FILAMENT_CONFIG", "CONFIG_EXTRUDER=%d" % int(head),
             "VENDOR=%s" % _gcode_word(vendor), "FILAMENT_TYPE=%s" % _gcode_word(ftype).upper(),
             "FILAMENT_SUBTYPE=%s" % _gcode_word(sub_type or "Basic")]
    parts += ([] if keep_colours else
              ["COLOR_NUMS=%d" % len(many), "COLORS=%s" % ",".join(x[1:] for x in many), "MULTI_MODE=0"] if many
              else ["FILAMENT_COLOR_RGBA=%sFF" % c[1:]])
    if soft is not None:
        parts.append("SOFT=%d" % int(soft))
    if force:
        parts.append("FORCE=1")
    return " ".join(parts)


def head_holds(head, vendor, ftype, sub_type, colours):
    """The head's record already holds what filament_config_command would write: not official, same vendor, type,
    subtype and colours (every one, in order). Writing it again would only reset its pressure advance (#313)."""
    if not isinstance(head, dict) or head.get("official") or not head.get("loaded") or head.get("gradient"):
        return False
    return (head.get("vendor") == _gcode_word(vendor) and head.get("type") == _gcode_word(ftype).upper()
            and head.get("sub_type") == _gcode_word(sub_type or "Basic") and list(head.get("colours") or []) == colours)


# --------------------------------------------------------------------- top cover

def softening(ftype, vitrification=None):
    if vitrification not in (None, "", ORCA_DEFAULT_SOFTENING):
        try:
            return float(vitrification)
        except (TypeError, ValueError):
            pass
    t = (ftype or "").upper()
    return SOFTENING_BY_TYPE.get(t, SOFTENING_BY_TYPE.get(material_family(t), ORCA_DEFAULT_SOFTENING))


def purifier_mode(filaments):
    """Snapmaker Orca's chamber_cooling_mode: any used filament softening <= 50 C -> strong,
    else any <= 70 C -> weak, else keep warm. filaments: [{'type', 'softening'?, 'high_temp'?}]"""
    mode = "keep-warm"
    for f in filaments:
        if f.get("high_temp"):
            continue
        s = softening(f.get("type"), f.get("softening"))
        if s <= STRONG_COOL_MAX:
            return "strong"
        if s <= WEAK_COOL_MAX:
            mode = "weak"
    return mode


# --------------------------------------------------------------------- nozzles and pressure advance

NOZZLE_NAMES = {"standard": "Standard", "high_flow": "High Flow"}


def norm_nozzle(value):
    """'High Flow' (OrcaSlicer), 'high_flow' (the U1) -> 'high_flow'; '' when unknown (older firmware says nothing)."""
    return "_".join(str(value or "").strip().lower().split())


def nozzle_name(kind):
    return tr(NOZZLE_NAMES[kind]) if kind in NOZZLE_NAMES else kind


def nozzle_differs(f, h):
    """The filament was sliced for another nozzle type than the head has; unknown on either side never warns."""
    return bool(f.get("nozzle") and h.get("nozzle") and f["nozzle"] != h["nozzle"])


def time_left(view):
    """Seconds left of the print in view, or None, as the U1's own screen shows it: the slicer's estimate (file
    metadata estimated_time) times the share of the file still to print (virtual_sdcard.progress, "file_progress"),
    rounded up to the minute. The printer reports no time left of its own; checked against the screens of two U1s
    printing (2026-12-07). Without the file position: the slicer's M73 progress. Without an estimate: time spent per
    progress, which the start sequence (heating, calibration, purge) inflates early in a print."""
    p, est, spent = view.get("file_progress"), view.get("estimated_time"), view.get("print_duration")
    if not _fraction(p):
        p = view.get("progress")
    if not _fraction(p):
        return None
    if not isinstance(est, bool) and isinstance(est, (int, float)) and 0 < est < math.inf:
        return math.ceil(est * (1 - p) / 60) * 60
    if not isinstance(spent, bool) and isinstance(spent, (int, float)) and 0 < spent < math.inf and p > 0.01:
        return spent * (1 - p) / p
    return None


def _fraction(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and 0 <= value < 1


def _pa_value(value):
    return round(float(value), 4) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def pa_key(diameter, nozzle):
    """Key of a spool's pressure_advance_matrix (the SpoolLink PR #649 / multiACE schema): '0.4_standard'.
    None when the diameter is unknown. A firmware that reports no nozzle type has standard nozzles only."""
    try:
        return "%g_%s" % (float(diameter), nozzle or "standard")
    except (TypeError, ValueError):
        return None


def stored_pa(heads, diameters, spools):
    """{head: pressure advance} stored on each head's bound spool for the nozzle it has now. spools: {head: spool
    view with "pa"}; diameters: [mm per head] from the printer's config."""
    out = {}
    for t, sp in (spools or {}).items():
        t = int(t)
        key = pa_key(_at(diameters, t), (_at(heads, t) or {}).get("nozzle"))
        value = ((sp or {}).get("pa") or {}).get(key) if key else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 2:
            out[t] = round(float(value), 4)
    return out


def nozzle_diameters(settings):
    """[mm per head] from configfile.settings (extruder, extruder1..3 nozzle_diameter); None where missing."""
    settings = settings if isinstance(settings, dict) else {}
    return [(settings.get(name) or {}).get("nozzle_diameter") for name in EXTRUDERS]


def pa_command(head, value):
    return "SET_PRESSURE_ADVANCE EXTRUDER=%s ADVANCE=%.4f" % (EXTRUDERS[int(head)], float(value))


# --------------------------------------------------------------------- multiACE (read-only, dry on a click)

def _rgb(value):
    if isinstance(value, (list, tuple)) and len(value) == 3 and all(isinstance(c, int) for c in value):
        return "#%02X%02X%02X" % tuple(max(0, min(255, c)) for c in value)
    return norm_colour(value)


def _ace_idx(unit, place):
    """The unit's idx as multiACE gives it, or its place in the list when that is no small whole number."""
    idx = unit.get("idx")
    return idx if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < ACE_UNITS_MAX else place


def ace_view(ace):
    """multiACE's ace object for the page and the print setup, or None when it is absent, off (mode "normal") or
    speaks another api_version. units: one per place; heads: {"0".."3": [unit, slot] | None}."""
    if not isinstance(ace, dict) or ace.get("api_version") != ACE_API or ace.get("mode") not in ("multi", "head"):
        return None
    units = []
    for i, a in enumerate(_list(ace.get("aces"))):
        if not isinstance(a, dict) or a.get("unit_present") is False:
            continue
        dryer = a.get("dryer_status") if isinstance(a.get("dryer_status"), dict) else {}
        drying = str(dryer.get("status") or "").lower() not in ("", "stop", "free", "unknown")
        slots = [{"material": str(sl.get("material") or ""), "status": str(sl.get("status") or ""),
                  "brand": str(sl.get("brand") or ""),
                  "colour": _rgb(sl.get("color")) if sl.get("material") or sl.get("color") not in ([0, 0, 0], None) else None}
                 for sl in _list(a.get("slots")) if isinstance(sl, dict)]
        units.append({"index": _ace_idx(a, i), "name": str(a.get("unit_name") or ""), "connected": bool(a.get("connected")),
                      "temp": a.get("temp"), "humidity": a.get("humidity"), "slots": slots,
                      "dryer": bool(_dict(a.get("caps")).get("has_dryer", True)),
                      "drying": {"temp": dryer.get("target_temp"), "left": dryer.get("remain_time")} if drying else None})
    heads, sources = {}, ace.get("head_source") if isinstance(ace.get("head_source"), dict) else {}
    for h in range(TOOLHEADS):
        src = sources.get(str(h))
        heads[str(h)] = [src.get("ace_index", src.get("ace")), src.get("slot")] if isinstance(src, dict) else None
    feeders = ace.get("head_feeder") if isinstance(ace.get("head_feeder"), dict) else {}
    head_ace_raw = ace.get("head_ace") if isinstance(ace.get("head_ace"), dict) else {}
    head_ace = {str(h): int(head_ace_raw[str(h)]) for h in range(TOOLHEADS)
                if isinstance(head_ace_raw.get(str(h)), int) and not isinstance(head_ace_raw.get(str(h)), bool)}
    ace_heads = [int(h) for h in (ace.get("ace_heads") or []) if isinstance(h, int) and not isinstance(h, bool)]
    for u in units:
        uidx = u.get("index")
        linked = []
        for h in range(TOOLHEADS):
            is_ace_head = (not feeders.get(str(h))) if feeders else (h in ace_heads)
            if is_ace_head and head_ace.get(str(h)) == uidx:
                linked.append(h)
        u["toolheads"] = linked
    return {"mode": ace["mode"], "swapping": bool(ace.get("swap_in_progress")), "units": units, "heads": heads,
            "head_feeder": {str(h): bool(feeders.get(str(h))) for h in range(TOOLHEADS)} if feeders else {},
            "head_ace": head_ace, "ace_heads": ace_heads, "advisory_slots": _ace_advisory_slots(ace)}


def _ace_advisory_slots(ace):
    """Validate the Klipper status domain before suggesting a unique match; never a routing map."""
    if ace["mode"] != "head" or ace.get("swap_in_progress"):
        return []
    raw_units, feeders, assignments = (ace.get(k) for k in ("aces", "head_feeder", "head_ace"))
    keys = {str(h) for h in range(TOOLHEADS)}
    if (not isinstance(raw_units, list) or not isinstance(feeders, dict) or not isinstance(assignments, dict)
            or set(feeders) != keys or any(type(v) is not bool for v in feeders.values())):
        return []
    heads_by_unit = {}
    for head in range(TOOLHEADS):
        key = str(head)
        if feeders[key]:
            continue
        unit_id = assignments.get(key)
        if type(unit_id) is not int or not 0 <= unit_id < ACE_UNITS_MAX:
            return []
        heads_by_unit.setdefault(unit_id, []).append(head)
    reported_heads = ace.get("ace_heads")
    if reported_heads is not None and (not isinstance(reported_heads, list)
            or any(type(h) is not int for h in reported_heads)
            or sorted(reported_heads) != sorted(h for group in heads_by_unit.values() for h in group)):
        return []
    seen, candidates = set(), []
    for unit in raw_units:
        if not isinstance(unit, dict):
            return []
        unit_id, slots = unit.get("idx"), unit.get("slots")
        if type(unit_id) is not int or not 0 <= unit_id < ACE_UNITS_MAX or unit_id in seen:
            return []
        seen.add(unit_id)
        if unit.get("unit_present") is False or unit.get("connected") is False:
            continue
        if (unit.get("connected") is not True or unit_id not in heads_by_unit
                or not isinstance(slots, list) or len(slots) != 4):
            return []
        numbered = set()
        for slot in slots:
            slot_id = slot.get("index") if isinstance(slot, dict) else None
            if type(slot_id) is not int or not 0 <= slot_id < 4 or slot_id in numbered:
                return []
            numbered.add(slot_id)
            state = str(slot.get("status") or "").strip().casefold()
            if state in ("empty", "empty1"):   # ACE 2 and Gen 1, respectively
                continue
            material, colour = slot.get("material"), slot.get("color")
            if (state != "ready" or not isinstance(material, str) or not material.strip()
                    or not isinstance(colour, (list, tuple)) or len(colour) != 3
                    or any(type(c) is not int or not 0 <= c <= 255 for c in colour)):
                return []
            candidates.extend((unit_id, slot_id, head, material.strip().casefold(), _rgb(colour))
                              for head in heads_by_unit[unit_id])
    return candidates if heads_by_unit.keys() <= seen else []


def ace_setup_advice(filaments, ace):
    """Unique head-mode hints only. multiACE preflight still owns all routing."""
    candidates = (ace or {}).get("advisory_slots") or []
    names = {unit["index"]: unit["name"].strip() for unit in (ace or {}).get("units", [])}
    matches_by_filament, filaments_by_head = {}, {}
    for filament in filaments:
        material = str(filament.get("type") or "").strip().casefold()
        colour = norm_colour(filament.get("colour"))
        if not material or not colour:
            return []
        index = filament["index"]
        matches = matches_by_filament.setdefault(index, set())
        matches.update((u, s, h) for u, s, h, m, c in candidates if (m, c) == (material, colour))
        for _, _, head in matches:
            filaments_by_head.setdefault(head, set()).add(index)
    hints = []
    for filament, matches in matches_by_filament.items():
        if len(matches) == 1:
            unit, slot, head = next(iter(matches))
            if len(filaments_by_head[head]) == 1:
                hint = {"filament": filament, "unit": unit, "slot": slot, "head": head}
                if names.get(unit):
                    hint["unit_name"] = names[unit]
                hints.append(hint)
    return hints


def multiace(view):
    """True when multiACE routes the filaments: U1 Control then leaves the toolhead mapping and the file to it."""
    return bool((view or {}).get("ace"))


def map_text(view):
    """The toolheads map_left_over found, as the page shows it: "T1→T3, T3→T1" (filament n -> toolhead)."""
    table = list((view or {}).get("extruder_map") or [])[:4]
    return ", ".join("T%d→T%s" % (i + 1, t + 1 if type(t) is int else "?") for i, t in enumerate(table) if t != i)


MAP_NOT_CONFIRMED = "the U1 holds the toolhead map %s from an earlier print setup; print again and confirm it, or restart the U1 to clear it"
MAP_LEFT_OVER = ("the U1 still holds a toolhead map from a print that didn't start; restart the U1 (or start and "
                 "cancel any print on it), then print again")


def map_left_over(view):
    """True when the U1 still holds a filament -> toolhead map for T1-T4 other than its own (each filament on its own
    toolhead). The firmware resets the map when a print ends, is cancelled and at boot, so this is a map sent for a
    print that never started. With multiACE routing U1 Control sends no map, so the job would follow that one and
    print on the wrong toolheads. Unknown (older firmware) = False."""
    table = (view or {}).get("extruder_map")
    return isinstance(table, list) and any(type(t) is not int or t != i for i, t in enumerate(table[:TOOLHEADS]))


def ace_dry_command(unit, start):
    """Start (with multiACE's own temperature and time for that unit) or stop one unit's dryer."""
    return ("ACE_DRY ACE=%d" if start else "ACE_STOP_DRYING ACE=%d") % int(unit)


# multiACE's own page state (docs/LOADOUT_API.md section 5): the only place with the slot labels set by hand (material,
# brand, colour); the ace status object carries what the spool itself reported. Same host, no auth.
MULTIACE_STATE_PATH = "/multiace/api/state"
ACE_LABELS_TTL, ACE_LABELS_BACKOFF = 30.0, 300.0   # seconds: a fresh answer is kept, a 404 or timeout waits
_ace_labels = {}   # {printer address: (good until, state or None)}
_ace_labels_lock = threading.Lock()


def multiace_labels(client, now=None):
    """multiACE's page state, or None. Asked at the printer's configured address (its scheme and port: https when set
    up so), never with the Moonraker API key; cached ACE_LABELS_TTL, ACE_LABELS_BACKOFF after a failed answer."""
    base = re.sub(r":7125(?=/|$)", "", (getattr(client, "candidates", None) or [""])[0], count=1)   # multiACE is on :80
    now = time.monotonic() if now is None else now
    with _ace_labels_lock:
        until, state = _ace_labels.get(base, (None, None))
    if until is not None and now < until:
        return state
    state = None
    try:
        data, headers = client.raw("GET", MULTIACE_STATE_PATH, timeout=2, base=base, key=False)
        if "json" in str((headers or {}).get("Content-Type") or "").lower():
            parsed = json.loads(data.decode("utf-8"))
            state = parsed if isinstance(parsed, dict) and isinstance(parsed.get("aces"), list) else None
    except Exception:   # 404 on a multiACE without the page, a timeout, a broken answer: no labels, ask later
        pass
    with _ace_labels_lock:
        _ace_labels[base] = (now + (ACE_LABELS_TTL if state else ACE_LABELS_BACKOFF), state)
    return state


def _labelled_slot(slot, label):
    """slot with label's material, brand, colour and state where the spool reported none. A "derived" label (left from
    an earlier print, not the spool) is ignored."""
    if not isinstance(label, dict) or label.get("source") == "derived":
        return slot
    found = {"material": str(label.get("material") or "").strip(), "brand": str(label.get("brand") or "").strip(),
             "colour": _rgb(label.get("color")) or _rgb(label.get("color_rgb")),
             "status": str(label.get("status") or label.get("state") or "").strip()}
    return {**slot, **{k: v for k, v in found.items() if v and not slot.get(k)}}


def ace_with_labels(ace, state):
    """A copy of ace_view() with multiACE's hand-set slot labels (multiace_labels) filled in."""
    if not isinstance(ace, dict) or not isinstance(state, dict):
        return ace
    by_idx = {_ace_idx(a, i): a for i, a in enumerate(state.get("aces") or []) if isinstance(a, dict)}
    units = []
    for u in ace.get("units") or []:
        src = by_idx.get(u.get("index"))
        if not src:
            units.append(u)
            continue
        labels = {s.get("idx", s.get("index")): s for s in _list(src.get("slots"))
                  if isinstance(s, dict) and isinstance(s.get("idx", s.get("index")), int)}
        units.append({**u, "name": u.get("name") or str(src.get("unit_name") or ""),
                      "slots": [_labelled_slot(sl, labels.get(n)) for n, sl in enumerate(u.get("slots") or [])]})
    return {**ace, "units": units}


def with_ace_labels(view, client):
    """view with its multiACE slots labelled; the page is asked only once multiACE is known to be there."""
    if not view.get("ace"):
        return view
    return {**view, "ace": ace_with_labels(view["ace"], multiace_labels(client))}
