"""The U1 as an OrcaSlicer printer agent ("Use printer agents", printer preset Printer Agent = u1control).
Pure functions and the print job, free of the `orca` module; plugin.py holds the agent class itself.

OrcaSlicer's Print dialog and Device tab speak Bambu JSON. This module turns a u1.summarize() view into the
`push_status` message OrcaSlicer's DeviceManager parses, the Device tab's commands into Moonraker calls, and a
Print from the dialog (PrintParams) into the same toolhead map and print options the U1 print setup sends.

Sources (OrcaSlicer v2.5.0): src/slic3r/Utils/MoonrakerPrinterAgent.cpp (MRA) and SnapmakerPrinterAgent.cpp (SPA),
src/slic3r/GUI/DeviceManager.cpp (DM) and SelectMachine.cpp (SM). Firmware: Snapmaker u1-klipper 2.1.0 source.

UNTESTED ON A PRINTER (built from source reading and fakes only, marked "untested" where used):
  - the dialog's tray ids arriving as 0..3 for this one-unit, four-tray push (SM get_ams_mapping_result);
  - support_flow_calibration / support_timelapse making the dialog show Flow calibration and Time-lapse (DM:3246, 3336);
  - SET_PRINT_PREFERENCES TIME_LAPSE_CAMERA / FLOW_CALIBRATE taking effect when the job starts this way.
SDCARD_PRINT_FILE_WITH_PARAMETERS (u1-klipper 2.1.0 virtual_sdcard.py:359) is not used: no read-only way to tell
whether older firmware has it, and the commands below work on every U1 firmware u1control supports.
"""

import hashlib
import json
import math
import os
import re
import time
import urllib.parse
import zipfile

import bridge
import filmatch
import gcode
import multiace_preflight
import towerless_ops
import u1
import wave7_ops
from filmatch import GENERIC_IDS  # noqa: F401
from i18n import tr
from moonraker import UploadCancelled as Cancelled  # noqa: F401  (raised by run_job and send_job)

UNSUPPORTED = -7010            # IPrinterAgent: "command not supported"
HAS_SDCARD_NORMAL = 1          # DevStorage.h SdcardState
# home_flag bit 16 = is_support_pa_calibration (DM parse_home_flag). DM parses home_flag after support_flow_calibration
# in the same push and lets the bit win (DM:1216 over DM:3277), so without it the dialog's Flow calibration box hides.
HAS_PA_CALIBRATION = 1 << 16
# The Snapmaker U1's model_id in OrcaSlicer's profiles (resources/profiles/Snapmaker/machine/Snapmaker U1.json). It must
# be the device's printer_type: the Print and Send dialogs compare it with the preset's model_id
# (DevConfigUtil::is_printer_model_compatible), Sync from AMS and the sync badges need the two equal
# (Plater::is_same_printer_for_connected_and_selected), and the Device tab names the model from it. OrcaSlicer 2.5.1
# creates the device of a print_host preset with printer_type = the preset's printer_model, "Snapmaker U1"
# (GUI_App::select_machine), which matches nothing: "Unknown", and the dialogs refuse it. Every push carries it
# (DeviceManager.cpp parse_json reads print.printer_type), as the stock Moonraker agent sets obj->printer_type at each
# filament fetch; the ssdp dev_type alone isn't enough, as 2.5.1 asks for discovery before the printer is connected.
# The plugin API doesn't show a non-Bambu preset's model_id, so it is read from the Snapmaker profile OrcaSlicer loaded
# (model_id()). OrcaSlicer main (2.6) renamed it "snapmaker-snapmaker-u1" (OrcaSlicer#18146); 2.5.x keeps "797581801".
U1_MODEL_ID = "797581801"
U1_MODEL_ID_26 = "snapmaker-snapmaker-u1"
U1_PROFILE = os.path.join("Snapmaker", "machine", "Snapmaker U1.json")
_MODEL_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def profile_model_id(path):
    """The model_id of a U1 machine profile file; "" when it can't be read or holds no usable id."""
    try:
        with open(path, "rb") as f:
            raw = f.read(256 * 1024 + 1)
        data = json.loads(raw) if len(raw) <= 256 * 1024 else None
    except (OSError, ValueError):
        return ""
    value = data.get("model_id") if isinstance(data, dict) else None
    return value.strip() if isinstance(value, str) and _MODEL_ID.fullmatch(value.strip()) else ""


def version_model_id(version):
    """The U1's model_id by OrcaSlicer version ("2.6.0-dev" and later: the renamed one); "" when unreadable."""
    m = re.match(r"\s*(\d+)\.(\d+)", str(version or ""))
    if not m:
        return ""
    return U1_MODEL_ID_26 if (int(m[1]), int(m[2])) >= (2, 6) else U1_MODEL_ID


def model_id(profile_dirs=(), version=""):
    """The U1's model_id OrcaSlicer uses: from the first U1 machine profile found in profile_dirs (the loaded vendor
    profiles in the data folder's system/, then the bundled ones in resources/profiles/), else by OrcaSlicer version,
    else the 2.5 id."""
    for folder in profile_dirs:
        found = profile_model_id(os.path.join(folder, U1_PROFILE)) if folder else ""
        if found:
            return found
    return version_model_id(version) or U1_MODEL_ID
CHAMBER_LIGHT = "chamber_light"
# The stock firmware's camera picture, renewed until 361 s after the last camera.start_monitor; camera.stop_monitor doesn't
# end it sooner (u1control's own camera does the same keepalive, camera.py CAMERA_KEEPALIVE)
STOCK_CAMERA = "/server/files/camera/monitor.jpg"
MONITOR_EVERY = 50.0    # s between camera.start_monitor requests while the Device tab shows the camera
MONITOR_WATCHED = 10.0  # s since the Device tab last asked for the camera URL that still count as "showing it"
# Device tab speed level (DevDefs.h DevPrintingSpeedLevel: silent, standard, sport, ludicrous) -> M220 percent, as Bambu's
SPEED_PERCENT = {1: 50, 2: 100, 3: 124, 4: 166}
LIGHT_ON, LIGHT_OFF = "SET_LED LED=cavity_led WHITE=1 SYNC=0", "SET_LED LED=cavity_led WHITE=0 SYNC=0"

# Material -> OrcaFilamentLibrary family (MRA map_filament_type_to_generic_id).
FILAMENT_FAMILIES = {
    "PLA": "PLA", "PLA-CF": "PLA-CF", "PLA SILK": "PLA Silk", "PLA HIGH SPEED": "PLA High Speed",
    "PLA MATTE": "PLA Matte", "PLA-HS": "PLA High Speed", "PLA HS": "PLA High Speed", "PLA-SILK": "PLA Silk",
    "ABS": "ABS", "ASA": "ASA", "PETG": "PETG", "PET": "PETG", "PCTG": "PCTG",
    "PA": "PA", "PA-CF": "PA-CF", "PPA-CF": "PPA-CF", "PPA-GF": "PPA-GF", "PC": "PC", "PVA": "PVA",
    "HIPS": "HIPS", "BVOH": "BVOH", "TPU": "TPU",
}
# GENERIC_IDS (filament_id of each "Generic <family> @System" preset) comes from filmatch.
_SUB_TYPES = {"CF": "-CF", "GF": "-GF", "SNAPSPEED": " HIGH SPEED", "HS": " HIGH SPEED", "SILK": " SILK",
              "WOOD": " WOOD", "MATTE": " MATTE", "MARBLE": " MARBLE"}

# print_stats.state -> gcode_state (DM set_print_state); cancelled and error are FAILED, as MRA.
GCODE_STATE = {"standby": "IDLE", "printing": "RUNNING", "paused": "PAUSE", "complete": "FINISH",
               "cancelled": "FAILED", "error": "FAILED",
               "ready": "IDLE", "shutdown": "FAILED"}   # Klippy's own state, when print_stats gave none
PRINT_STAGE = {"printing": 1, "paused": 2, "complete": 3, "error": 4}   # MRA mc_print_stage


class JobError(RuntimeError):
    """A job refused or failed; the message is safe to show the user."""


# ---------------------------------------------------------------- status push

def tray_type(ftype, sub_type=""):
    """SPA combine_filament_type (OrcaSlicer #16300): finishes keep the base type, CF/GF change it."""
    base, sub = " ".join(str(ftype or "").split()).upper(), str(sub_type or "").strip().upper()
    if not base:
        return "PLA"
    if base in ("PLA HIGH SPEED", "PLA-HS", "PLA HS", "PLA MATTE", "PLA SILK", "PLA-SILK", "PLA WOOD"):
        base = "PLA"
    fibre = re.fullmatch(r"(CF|GF)[0-9]*", sub)
    if fibre:
        suffix = "-" + fibre.group(1)
        return base if base.endswith(suffix) else base + suffix
    return base


def material_family(material):
    """OrcaFilamentLibrary family of a material, or None: the table, else the longest family named in it as a
    whole word. A nylon grade (PA6, PA12-CF) is its nylon: Generic PA / PA-CF, never an empty id (Generic PLA)."""
    return filmatch.generic_family(material, FILAMENT_FAMILIES)   # filmatch resolves nylon grades (ui-foundation 5.27)


# filament_id of Snapmaker's own "@U1" presets (OrcaSlicer resources/profiles/Snapmaker/filament), by the type and
# sub-type the U1 reads from a Snapmaker spool's tag: sync from AMS then loads e.g. "Snapmaker PLA SnapSpeed @U1",
# not "Generic PLA High Speed". Unknown pairs keep the Generic preset.
SNAPMAKER_IDS = {
    ("PLA", ""): "OFlufQpZ", ("PLA", "BASIC"): "OFhmxnYw", ("PLA", "SNAPSPEED"): "OFwhLMs4",
    ("PLA", "MATTE"): "OFF9cgY5", ("PLA", "SILK"): "OFWgFOjn", ("PLA", "ECO"): "OFpu74Qe",
    ("PLA", "GLOW"): "OFfD87Gy", ("PLA", "LITE"): "OFEOnBj6", ("PLA", "METAL"): "OFtybfNX",
    ("PLA", "TRANSLUCENT"): "OFLTYJW0", ("PLA", "WOOD"): "OFdd8ZqJ", ("PLA", "CF"): "OFhQf8ou",
    ("PLA-CF", ""): "OFhQf8ou", ("PETG", ""): "OF4WB37S", ("PETG", "HF"): "OFL9aRjN",
    ("PETG", "TRANSLUCENT"): "OFW8lqnb", ("PETG", "CF"): "OFOwQuZM", ("PETG-CF", ""): "OFOwQuZM",
    ("PET", ""): "OFQYaiGg", ("ABS", ""): "OF72YYTd", ("ASA", ""): "OF1d7c3A", ("PA-CF", ""): "OFEmsric",
    ("PVA", ""): "OFyhjiNs", ("TPU", ""): "OF65InrS",
}


def snapmaker_filament_id(head):
    """filament_id of Snapmaker's own U1 preset for a head holding a Snapmaker spool, or ""."""
    if str(head.get("vendor") or "").strip().casefold() != "snapmaker":
        return ""
    key = (str(head.get("type") or "").strip().upper(), str(head.get("sub_type") or "").strip().upper())
    return SNAPMAKER_IDS.get(key, "")


def generic_filament_id(material, sub_type=""):
    """filament_id of the material's "Generic <family> @System" preset, keeping its finish, or ""."""
    material, sub = " ".join(str(material or "").split()).upper(), str(sub_type or "").strip().upper()
    if re.fullmatch(r"(?:CF|GF)[0-9]*", sub):
        material = tray_type(material, sub)
    else:
        suffix = _SUB_TYPES.get(sub, "")
        if suffix and not material.endswith(suffix):
            material += suffix
    return filmatch.generic_filament_id(material, FILAMENT_FAMILIES)


def _rgba(colour):
    c = u1.norm_colour(colour)
    return (c[1:] if c else "FFFFFF") + "FF"


EMPTY_TRAY = {"tray_info_idx": "", "tray_type": "", "tray_color": "00000000", "tray_slot_placeholder": "1"}


def ace_slot_loaded(slot):
    status = str(slot.get("status") or "").strip().lower()
    if status in ("empty", "none"):
        return False
    return bool(slot.get("material")) or status not in ("", "unknown")


def ace_direct_heads(ace, heads):
    """The toolheads no ACE feeds in multiACE's head mode (side feeder; without head_feeder, outside ace_heads or with
    no source): they print as plain U1 heads. None in multi mode."""
    if (ace or {}).get("mode") != "head":
        return []
    feeders, ace_heads, sources = ace.get("head_feeder") or {}, set(ace.get("ace_heads") or []), ace.get("heads") or {}
    if feeders:
        return [h for h in heads[:u1.TOOLHEADS] if feeders.get(str(h["index"]))]
    if ace_heads:
        return [h for h in heads[:u1.TOOLHEADS] if h["index"] not in ace_heads]
    return [h for h in heads[:u1.TOOLHEADS] if sources.get(str(h["index"])) is None]


def _head_tray(tray_id, h, preferred):
    """One toolhead's tray. tray_info_idx is what OrcaSlicer's AMS sync matches presets on (filament_id):
    preferred(head) first (the preset the toolhead card shows: "" or its filament_id, or (filament_id,
    filament_type)), then Snapmaker's own preset for a Snapmaker spool, else the Generic preset of the head's material.
    tray_type is the preferred preset's type when it gives one, else the head's."""
    tray = {"id": tray_id, "tag_uid": "0000000000000000"}
    if not h.get("loaded"):
        return {**tray, **EMPTY_TRAY}
    kind = str(h.get("type") or "").strip() or "PLA"
    pick = (preferred(h) if preferred else "") or ""
    fid, ptype = (pick, "") if isinstance(pick, str) else (pick[0] or "", pick[1] or "")
    colour = _rgba(h.get("colour"))
    return {**tray, "tray_type": ptype.upper() if fid and ptype else tray_type(kind, h.get("sub_type")),
            "tray_color": colour, "cols": [_rgba(c) for c in h.get("colours") or []] or [colour], "ctype": 1,
            "remain": -1, "tray_info_idx": fid or snapmaker_filament_id(h) or generic_filament_id(kind, h.get("sub_type"))}


def _slot_tray(tray_id, slot):
    """One multiACE slot's tray: its material, brand and colour as the spool (or multiACE's label) gives them."""
    tray = {"id": tray_id, "tag_uid": "0000000000000000"}
    if not ace_slot_loaded(slot):
        return {**tray, **EMPTY_TRAY}
    kind = str(slot.get("material") or "").strip() or "PLA"
    colour = _rgba(slot.get("colour"))
    return {**tray, "tray_type": tray_type(kind), "tray_color": colour, "cols": [colour], "ctype": 1, "remain": -1,
            "tray_info_idx": snapmaker_filament_id({"vendor": slot.get("brand") or "", "type": kind, "sub_type": ""})
            or generic_filament_id(kind)}


def _int(value, default=0):
    """value as an int; default for anything that is not a finite number (NaN, infinity, text, None, a bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return int(value)


def _climate(value, as_int=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "0"
    return str(_int(value) if as_int else value)


def _ace_units(ace, heads, preferred, extruders):
    """multiACE: one AMS unit per ACE unit, id = its index so tray id * 4 + slot is multiACE's tool number, with its
    temperature and humidity; in head mode a "U1 Direct" unit after them for the side-feeder heads (tray = head)."""
    units, bits = [], 0
    for u in ace["units"]:
        slots = (u.get("slots") or [])[:4]
        trays = [_slot_tray(str(n), slots[n] if n < len(slots) else {}) for n in range(4)]
        name = u.get("name") or "ACE %d" % (u["index"] + 1)
        if u.get("toolheads"):
            name += " (%s)" % ",".join("T%d" % (t + 1) for t in u["toolheads"])
        units.append({"id": str(u["index"]), "info": "0002", "display_name": name, "tray": trays,
                      "humidity": _climate(u.get("humidity"), True), "temp": _climate(u.get("temp"))})
    direct_id = max(u["index"] for u in ace["units"]) + 1
    direct = {h["index"]: h for h in ace_direct_heads(ace, heads)}
    if direct:
        units.append({"id": str(direct_id), "info": "0002", "display_name": "U1 Direct",
                      "tray": [_head_tray(str(n), direct.get(n, {}), preferred) for n in range(4)]})
    for u in units:
        bits |= sum(1 << (int(u["id"]) * 4 + n) for n, t in enumerate(u["tray"]) if "tray_slot_placeholder" not in t)
    now = "255"   # tray_now: the active toolhead's unit * 4 + slot
    active = next((i for i, e in enumerate(extruders or []) if e.get("active")), None)
    src = (ace.get("heads") or {}).get(str(active))
    if isinstance(src, list) and len(src) == 2 and all(isinstance(x, int) for x in src) \
            and any(u["index"] == src[0] for u in ace["units"]):
        now = str(src[0] * 4 + src[1])
    elif active in direct:
        now = str(direct_id * 4 + active)
    return {"ams": {"ams": units, "ams_exist_bits": "%X" % sum(1 << int(u["id"]) for u in units),
                    "tray_exist_bits": "%X" % bits, "tray_now": now}}


def ams_block(heads, preferred=None, ace=None, extruders=None):
    """The print.ams payload. Without multiACE the four toolheads as one four-tray unit (MRA build_ams_payload: id "0",
    info "0002"), tray id = toolhead; with it, one unit per ACE unit (_ace_units)."""
    if ace and ace.get("units"):
        return _ace_units(ace, heads, preferred, extruders)
    bits = sum(1 << h["index"] for h in heads[:u1.TOOLHEADS] if h.get("loaded"))
    trays = [_head_tray(str(h["index"]), h, preferred) for h in heads[:u1.TOOLHEADS]]
    # Nested as DevFilaSystemParser::ParseV1_0 reads it: print.ams.ams, print.ams.tray_exist_bits (MRA build_ams_payload)
    # display_name: the unit's name in the Device tab and the dialog's slot picker (DevFilaSystem.cpp ParseV1_0), else
    # it is called after a Bambu AMS type
    unit = {"id": "0", "info": "0002", "display_name": "U1", "tray": trays}
    return {"ams": {"ams": [unit], "ams_exist_bits": "1",
                    "tray_exist_bits": "%X" % bits}}


def _remaining_minutes(view):
    left = u1.time_left(view)
    return 0 if left is None else int(left // 60)


def push_status(view, preferred=None, thumbnail="", printer_type=U1_MODEL_ID):
    """{"print": {...}} for on_local_message_fn, from u1.summarize(); preferred as ams_block; thumbnail: the current
    file's picture URL (thumbnail_url), or "" for OrcaSlicer's placeholder."""
    state = view.get("state") or "standby"
    gstate = GCODE_STATE.get(state, "PREPARE")   # startup or unknown: busy for DM (no new job), but no print shown
    if gstate == "IDLE" and view.get("machine_state") not in ("", "IDLE", None):
        gstate = "PREPARE"   # loading, calibrating, updating: DM counts PREPARE as printing, so no new job starts
    active = next((e for e in view.get("extruders") or [] if e.get("active")), {})
    bed = view.get("bed") or {}
    progress = view.get("progress") if isinstance(view.get("progress"), (int, float)) else 0
    fan = view.get("fan") if isinstance(view.get("fan"), (int, float)) else 0
    aux = view.get("aux_fan") if isinstance(view.get("aux_fan"), (int, float)) else 0
    p = {
        "command": "push_status", "msg": 0, "support_mqtt_alive": True, "sequence_id": "0",
        "printer_type": printer_type,
        # The Device tab's job picture (StatusPanel update_sdcard_subtask); empty keeps the placeholder
        "thumbnail_url": thumbnail or "",
        "gcode_state": gstate, "mc_print_stage": PRINT_STAGE.get(state, 0),
        "mc_print_error_code": 0, "print_error": 0,
        # Both storage reports must say present or the dialog refuses LAN printing (MRA:2167-2184)
        "sdcard": True, "home_flag": HAS_SDCARD_NORMAL << 8 | HAS_PA_CALIBRATION,
        "support_send_to_sd": True,
        "support_bed_leveling": 1,          # SM: Auto Bed Leveling on/off -> task_bed_leveling
        "support_flow_calibration": True,   # SM: Flow Dynamics Calibration -> task_flow_cali (untested)
        "support_timelapse": True,          # SM: Timelapse -> task_record_timelapse (untested)
        "nozzle_temp_range": [0, u1.HOTEND_MAX], "bed_temp_range": [0, u1.BED_MAX],
        "nozzle_temper": active.get("temp") or 0, "nozzle_target_temper": active.get("target") or 0,
        "bed_temper": bed.get("temp") or 0, "bed_target_temper": bed.get("target") or 0,
        # DevFan ParseV1_0: part fan in the low byte, aux fan (big_fan1) in the next
        "fan_gear": int(max(0.0, min(1.0, fan)) * 255 + 0.5) | int(max(0.0, min(1.0, aux)) * 255 + 0.5) << 8,
        # DevFan ParseV2_0: the Device tab's fan pop-up offers the aux fan (and, as OrcaSlicer ties the two, a
        # chamber fan the U1 doesn't have: its line is refused, line_refusal)
        "support_aux_fan": True,
        "subtask_name": view.get("filename") or "", "gcode_file": view.get("filename") or "",
        "mc_percent": int(round(max(0.0, min(1.0, progress)) * 100)),
        "mc_remaining_time": _remaining_minutes(view),
        "layer_num": _int(view.get("layer")), "total_layer_num": _int(view.get("total_layers")),
        "spd_lvl": speed_level(view.get("speed_factor")),
        "lights_report": [{"node": CHAMBER_LIGHT, "mode": "on" if view.get("light") else "off"}],
        **ams_block(view.get("heads") or [], preferred, view.get("ace"), view.get("extruders")),
    }
    if isinstance(view.get("chamber"), (int, float)):   # DevConfig: the Device tab shows it only when told to
        p.update(chamber_temper=view["chamber"], support_chamber_temp_display=True)
    return {"print": p}


def speed_level(factor):
    """The Device tab speed level nearest a gcode_move speed_factor (1.0 = 100 %); standard when unknown."""
    if not isinstance(factor, (int, float)) or isinstance(factor, bool):
        return 2
    return min(SPEED_PERCENT, key=lambda lvl: (abs(factor * 100 - SPEED_PERCENT[lvl]), lvl != 2))


def camera_source(webcams, base):
    """(CameraStreamMode name, absolute URL) for the Device tab, from a /server/webcams/list result: the first enabled
    webcam's MJPEG or RTSP stream (OrcaSlicer plays those; next to a WebRTC stream the Extended Firmware serves the
    same camera as MJPEG), else its snapshot; with no webcam (the stock firmware lists
    none) the stock camera picture, which needs camera.start_monitor to stay current (monitor_due)."""
    def absolute(url):   # network streams only: never a local file or a script
        url = urllib.parse.urljoin(base.rstrip("/") + "/", url.strip()) if isinstance(url, str) and url.strip() else ""
        return url if url.lower().startswith(("http://", "https://", "rtsp://")) else ""
    cams = webcams.get("webcams") if isinstance(webcams, dict) else None
    for cam in cams if isinstance(cams, list) else []:
        if not isinstance(cam, dict) or not cam.get("enabled", True):
            continue
        stream, service = absolute(cam.get("stream_url")), str(cam.get("service") or "").lower()
        if stream.lower().startswith("rtsp://"):
            return "RTSP", stream
        if stream and (not service or service.startswith("mjpegstreamer")):
            return ("HTTPS" if stream.lower().startswith("https://") else "HTTP"), stream
        # WebRTC, or the bloodf fork's player page (service iframe, .../player): the same folder serves MJPEG
        folder = stream[:-len("webrtc")] if service == "webrtc-camerastreamer" and stream.endswith("/webrtc") else \
            stream[:-len("player")] if service == "iframe" and stream.endswith("/player") else ""
        if folder and absolute(cam.get("snapshot_url")) == folder + "snapshot.jpg":
            return ("HTTPS" if folder.lower().startswith("https://") else "HTTP"), folder + "stream.mjpg"
        if absolute(cam.get("snapshot_url")):
            return "HTTP_SNAPSHOT", absolute(cam.get("snapshot_url"))
    return "HTTP_SNAPSHOT", absolute(STOCK_CAMERA)


def stored_name(uploaded, filename):
    """The name the printer stored an upload under (Moonraker's upload answer item.path), else filename."""
    item = uploaded.get("item") if isinstance(uploaded, dict) else None
    path = item.get("path") if isinstance(item, dict) else None
    return path if isinstance(path, str) and path else filename


def thumbnail_url(metadata, filename, base):
    """The URL of the largest thumbnail in a /server/files/metadata result for filename (relative to the gcodes root;
    the thumbnail paths are relative to its folder), or ""."""
    thumbs = metadata.get("thumbnails") if isinstance(metadata, dict) else None
    thumbs = [t for t in thumbs if isinstance(t, dict) and isinstance(t.get("relative_path"), str)
              and t["relative_path"] and ".." not in t["relative_path"].split("/")] if isinstance(thumbs, list) else []
    if not thumbs or not filename or not base:   # no web server to fetch it from (Snapmaker Cloud)
        return ""
    best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
    folder = str(filename).lstrip("/").rpartition("/")[0]
    path = (folder + "/" if folder else "") + best["relative_path"]
    return base.rstrip("/") + "/server/files/gcodes/" + urllib.parse.quote(path)


def monitor_due(now, watched_at, requested_at):
    """Whether to send camera.start_monitor now: the Device tab showed the stock camera picture in the last
    MONITOR_WATCHED s, and the last request (None: never) is MONITOR_EVERY s old."""
    return watched_at is not None and now - watched_at <= MONITOR_WATCHED and (
        requested_at is None or now - requested_at >= MONITOR_EVERY)


def version_reply(firmware, product="Snapmaker U1"):
    return {"info": {"command": "get_version", "result": "success",
                     "module": [{"name": "ota", "sw_ver": firmware or "", "product_name": product}]}}


def access_code_reply(code):
    return {"system": {"command": "get_access_code", "access_code": code or ""}}


def gcode_reply(seq, param, ok):
    return {"print": {"command": "gcode_line", "sequence_id": seq, "param": param,
                      "result": "success" if ok else "failed"}}


# ---------------------------------------------------------------- Device tab commands

def parse_command(json_str):
    """A Device tab command -> {"kind", ..., "seq"}. Kinds: get_version, get_access_code, pushall, noop, pause,
    resume, stop, gcode (script; also the speed level, as M220), set_light (on), unsupported, invalid."""
    try:
        msg = json.loads(json_str)
    except (TypeError, ValueError):
        return {"kind": "invalid"}
    if not isinstance(msg, dict):
        return {"kind": "invalid"}
    for section in ("print", "system", "info", "pushing"):
        body = msg.get(section)
        if isinstance(body, dict) and "command" in body:
            break
    else:
        return {"kind": "unsupported", "seq": ""}
    name, seq = body["command"], str(body.get("sequence_id") or "")
    if not isinstance(name, str):
        return {"kind": "invalid"}
    out = None
    if (section, name) in (("info", "get_version"), ("system", "get_access_code"), ("pushing", "pushall")):
        out = {"kind": name}
    elif section == "pushing" and name in ("start", "stop"):
        out = {"kind": "pushall" if name == "start" else "noop"}
    elif section == "system" and name == "ledctrl" and body.get("led_node") == CHAMBER_LIGHT \
            and body.get("led_mode") in ("on", "off"):
        out = {"kind": "set_light", "on": body["led_mode"] == "on"}
    elif section == "print" and name in ("pause", "resume", "stop"):
        out = {"kind": name}
    elif section == "print" and name == "print_speed" and str(body.get("param")) in ("1", "2", "3", "4"):
        out = {"kind": "gcode", "script": "M220 S%d" % SPEED_PERCENT[int(body["param"])]}
    elif section == "print" and name == "gcode_line" and isinstance(body.get("param"), str) \
            and body["param"].strip():
        out = {"kind": "gcode", "script": body["param"]}   # MRA: Klipper runs it as given (guarded_line excepted)
    return {**(out or {"kind": "unsupported"}), "seq": seq}


# What the Device tab sends to home, heat and cool (IPrinterAgent.hpp command_go_home, command_set_bed and
# command_set_nozzle, DevFan.cpp command_control_fan): G-code lines, as this agent reports no MQTT control (DM "fun").
# Their heat-and-wait forms (M109, M190) take the same limits. SET_HEATER_TEMPERATURE is left to Klipper's max_temp.
GUARDED = {"G28": None, "M104": u1.HOTEND_MAX, "M109": u1.HOTEND_MAX, "M140": u1.BED_MAX, "M190": u1.BED_MAX,
           "M106": 255}   # code -> highest S
# Setting a heater target also runs while the U1 prints or is paused, as the dashboard's temperatures do
# (service.cmd_temperature); homing, fans and the heat-and-wait forms only on an idle U1.
WHILE_BUSY = ("M104", "M140")
# Device tab fan (DevFan FanType, M106 P) -> u1.fan_command's fan. The U1's firmware knows only P2 (fan.py
# aux_cool_fan_id), so P1 runs as the dashboard's part fan line; P3 (chamber) has no fan on the U1.
DEVICE_FANS = {1: "part", 2: "aux"}


GCODE_WORDS = re.compile(r"([A-Z_]+|[A-Z*])")   # Klipper's gcode.py args_r


def guarded_line(script):
    """[(line, code, {letter: number or None})] for the Device tab home, heater and fan lines in script (any line of
    it, comments dropped); empty when there are none and the script runs as given. Read as Klipper reads a line:
    "M104S500" and "N10 M104 S500" are M104 S500."""
    out = []
    for line in str(script or "").splitlines():
        parts = GCODE_WORDS.split(line.split(";", 1)[0].upper())
        first = 3 if len(parts) >= 5 and parts[1] == "N" else 1   # a line number first is skipped
        if len(parts) < first + 2 or parts[first] == "N":
            continue
        code = parts[first] + parts[first + 1].strip()
        if code not in GUARDED:
            continue
        args = {}
        for i in range(first + 2, len(parts) - 1, 2):
            word, value = parts[i][0], parts[i][1:] + parts[i + 1].strip()   # "SNAN": S nan, refused (stricter)
            try:
                args[word] = float(value) if value else None
                if args[word] is not None and not math.isfinite(args[word]):
                    args[word] = None   # nan / inf: no number
            except ValueError:
                args[word] = None
        out.append((" ".join(line.split()), code, args))
    return out


def line_refusal(script, view):
    """Why the Device tab may not run the guarded_line lines of script now (translated), or None. Only while the U1
    is idle (heater targets, WHILE_BUSY, at any time); heater targets 0..the U1 limit, fan 0..255 and only the U1's
    fans (DEVICE_FANS), toolhead T0..T3."""
    lines = guarded_line(script)
    if any(code not in WHILE_BUSY for _, code, _ in lines) and u1.machine_busy(view):
        return tr("the U1 is busy (%s)") % (view.get("machine_state") or view.get("state") or "").lower()
    for text, code, args in lines:
        top, s, t = GUARDED[code], args.get("S"), args.get("T", 0)
        if top is not None and (s is None or not 0 <= s <= top):
            return tr("%s out of range (0 to %d)") % (text, top)
        if code in ("M104", "M109") and (t is None or t != int(t) or not 0 <= t < u1.TOOLHEADS):
            return tr("bad toolhead")
        if code == "M106" and "P" in args and args["P"] not in DEVICE_FANS:
            return tr("the U1 has no such fan (%s)") % text
    return None


def device_script(script):
    """script as the U1 runs it: each Device tab fan line (M106 P1 or P2, checked by line_refusal) becomes the
    dashboard's line for that fan (u1.fan_command); every other line is sent as given."""
    lines, out = str(script or "").splitlines(), []
    for line in lines:
        found = guarded_line(line)
        if found and found[0][1] == "M106" and found[0][2].get("P") in DEVICE_FANS:
            args = found[0][2]
            line = u1.fan_command(DEVICE_FANS[int(args["P"])], args["S"] * 100 / 255)
        out.append(line)
    return script if out == lines else "\n".join(out)


# ---------------------------------------------------------------- print job

def parse_list(text):
    if isinstance(text, list):
        return text
    try:
        value = json.loads(text) if text else []
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def job_mapping(ams_mapping, filaments, heads):
    """{filament index: toolhead} from PrintParams.ams_mapping (one tray id per project filament, -1 = none;
    tray id = toolhead here, untested on a printer). Filaments the dialog left unmapped get u1.auto_map's choice."""
    trays = parse_list(ams_mapping)
    auto = u1.auto_map(filaments, heads)
    mapping = {}
    for f in filaments:
        i = f["index"]
        t = trays[i] if i < len(trays) else -1
        ok = isinstance(t, int) and not isinstance(t, bool) and 0 <= t < u1.TOOLHEADS
        mapping[i] = t if ok else auto[i]
    return mapping


def job_prefs(offered, bed_leveling, flow_cali, timelapse):
    """The print options for a job from the dialog. OrcaSlicer's dialog starts every box ticked (SM:3205-3238
    load_option_vals), so a box alone would override U1 Control's settings on every plain print. Each of the three
    is on only when its box is ticked AND U1 Control's own setting (offered) is on: the setting is the default,
    unticking the box turns it off for this print. The extended options come from offered unchanged."""
    boxes = {"bed_level": bed_leveling, "flow_calibrate": flow_cali, "time_lapse_camera": timelapse}
    return {**offered, **{k: bool(v) and bool(offered.get(k)) for k, v in boxes.items()}}


def upload_name(name, source):
    """MRA UploadFile::upload_name: a safe printer file name ending in .gcode."""
    name = os.path.basename(str(name or "")) or os.path.basename(str(source or "")) or "print"
    for ext in (".3mf", ".gcode"):
        if name.lower().endswith(ext):
            name = name[:-len(ext)]
    name = re.sub(r'[\x00-\x1f\x7f"#;*/\\]', "_", name).lstrip(". ")
    # 255 bytes on the printer, not characters: CJK and emoji names are cut whole characters at a time
    return (name or "print").encode("utf-8")[:240].decode("utf-8", "ignore") + ".gcode"


JOB_STALE_S = 3600   # a job file lives for one send (minutes); an hour old, its session is gone


def sweep_jobs(work_dir, now=None):
    """Remove job-*.gcode work files left by an earlier session (OrcaSlicer closed mid-job): only those older
    than JOB_STALE_S, never one another OrcaSlicer window is sending now. Returns the count."""
    try:
        names = os.listdir(work_dir)
    except OSError:
        return 0
    now = time.time() if now is None else now
    stale = []
    for n in names:
        path = os.path.join(work_dir, n)
        try:
            if re.fullmatch(r"job-[0-9a-f]+\.gcode", n) and now - os.stat(path).st_mtime > JOB_STALE_S:
                stale.append(path)
        except OSError:   # gone meanwhile
            continue
    for path in stale:
        _remove(path)
    return len(stale)


def plate_gcode(path, plate_index, out):
    """The plate's G-code from a .gcode.3mf (Metadata/plate_<n>.gcode) into the open binary file `out`."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        wanted = "Metadata/plate_%d.gcode" % max(1, int(plate_index or 1))
        if wanted not in names:
            plates = [n for n in names if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)]
            if len(plates) != 1:
                raise JobError(tr("no G-code for plate %s in %s") % (plate_index, os.path.basename(path)))
            wanted = plates[0]
        with z.open(wanted) as src:
            size = 0
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    return
                size += len(chunk)
                if size > bridge.UPLOAD_MAX:   # a broken or crafted file: never fills the disk
                    raise JobError(tr("plate %s in %s is too large") % (plate_index, os.path.basename(path)))
                out.write(chunk)


def _copy_job(path, plate_index, work_dir):
    """The job's G-code (from a .gcode or a .gcode.3mf) in a work file the caller removes. work_dir: the plugin's
    storage folder; OrcaSlicer denies tempfile.* off the main thread, and the storage folder needs no grant."""
    os.makedirs(work_dir, exist_ok=True)
    tmp = os.path.join(work_dir, "job-%s.gcode" % os.urandom(6).hex())
    try:
        with open(tmp, "wb") as out:
            if path.lower().endswith(".3mf"):
                plate_gcode(path, plate_index, out)
            else:
                with open(path, "rb") as src:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
        return tmp
    except BaseException:
        _remove(tmp)
        raise


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def prepare_gcode(path, plate_index, options, view, ams_mapping, version, work_dir, prefs=None, choose=None,
                  multiace=False, target=None):
    """Read the job, check it against the toolheads and apply u1control's G-code fixes into a temp file.
    Returns (temp path, mapping, filaments, choice, done); done: the G-code already went through print setup (its
    window, warnings and pre-print script). Raises JobError: not a U1 print, or the mapping has warnings.
    view=None (Send, no print starts): fixes only, no toolhead check. multiace: the U1 has multiACE routing the
    filaments (as a view with "ace" says), so the file is left as sliced.
    choose(view, filaments, mapping, prefs, lines, cfg) -> None (no print setup shown) or the print setup's answer
    {"map", "prefs", "purifier", "heads", "commands", "multiace"} (its warnings already acknowledged and checked; the top-cover
    fan speeds in prefs go into the G-code); raises Cancelled."""
    tmp = _copy_job(path, plate_index, work_dir)
    try:
        lines, newline = gcode.read(tmp)
        binding = towerless_ops.take_handoff(lines, work_dir, bound=True)
        cfg = gcode.settings(lines)
        if not gcode.is_u1(cfg):
            raise JobError(tr("this G-code was not sliced for a Snapmaker U1"))
        try:
            filaments = gcode.filaments(lines, cfg)
        except gcode.VirtualTool as e:   # a mixed colour's virtual filament as a T command: no toolhead holds it
            raise JobError(str(e)) from None
        mapping, heads, choice = None, None, None
        if view is not None and stored_only(lines):
            raise JobError(tr(BUSY_SHOWN) % "U1")
        if bridge_marked(lines):   # only the bridge can verify the signed destination, even for Send
            raise JobError(tr(SETUP_CHANGED))
        done = setup_marked(lines)
        changed = towerless_ops.rewritten(lines)
        if view is not None and changed:
            towerless_ops.refuse_multiace(True, view)
            if not done or not binding:
                raise JobError(tr(towerless_ops.ALREADY))
        if view is not None and done:
            sent = verified_setup(tmp, lines, binding, target, view, False)
            if not sent or not applied(view, *sent):
                raise JobError(tr(SETUP_CHANGED))
        ace = multiace or u1.multiace(view)   # multiACE routes the filaments: no mapping, the file left as sliced
        if view is not None:
            heads = view["heads"]
            mapping = {} if ace else job_mapping(ams_mapping, filaments, heads)
            if done:
                mapping = sent[0]
            choice = choose(view, filaments, mapping, prefs, lines, cfg) if choose and not done else None
            if choice:
                mapping, heads, ace = choice["map"], choice.get("heads") or heads, choice.get("multiace", ace)
                fans = {k: choice["prefs"][k] for k in u1.COVER_FANS if k in choice["prefs"]}
                options = {**options, **fans, "purifier": choice["purifier"]}
            elif not done:   # print setup showed (and checked) them already
                problems = u1.mapping_warnings(filaments, heads, mapping)
                if problems:
                    raise JobError(tr("%s. Pick other slots in the print dialog, or load the filament.") % "; ".join(problems))
        if not done and not ace:
            lines, _ = gcode.process(lines, cfg, options, mapping, heads, version)
            lines = gcode.stored_pressure_advance(lines, (choice or {}).get("pa"), mapping, cfg)
            if choice:   # the experimental rewrites ticked for this print (none by default)
                lines, choice["experimental_notes"] = towerless_ops.apply(lines, cfg, options, choice, mapping, version)
            # a start the printer keeps itself (bloodf print_schedule, run_job arms it) needs no wait in the file
            lines = gcode.apply_schedule(lines, 0 if (choice or {}).get("printer_schedule") else (choice or {}).get("delay_s", 0))
            gcode.write(tmp, lines + ([SETUP_DONE] if choice else []), newline)
        return tmp, mapping, filaments, choice, done
    except BaseException:
        _remove(tmp)
        raise


HEAD_FACTS = ("loaded", "type", "colour", "vendor", "official")   # what a toolhead holds (plugin uses these too)
HEAD_CHANGED = "T%d changed during the upload (%s); the file is on the U1, nothing was started. Print again."


def changed_head(before, after, heads):
    """The first of `heads` (0-based) whose HEAD_FACTS differ between two toolhead lists (u1.summarize's "heads"), or
    None."""
    return next((t for t in heads if any(before[t].get(k) != after[t].get(k) for k in HEAD_FACTS)), None)


CHANGED_BEFORE_SEND = "T%d changed after you chose the toolheads (%s); nothing was sent. Send again."   # plugin's CHANGED_HEAD


def nozzle_kind(head):
    """A toolhead's nozzle type as u1.pa_key keys a spool's PA: a firmware that reports none has standard nozzles."""
    return head.get("nozzle") or "standard"


def has_print_start(lines):
    """True when gcode.stored_pressure_advance has a PRINT_START line to put the PA after (without one it adds none)."""
    return gcode._start_index(lines) is not None


def pa_nozzle_changed(before, after, choice, mapping, placed, ace=False):
    """The first head (0-based) that took a stored PA (0 too) from the print setup's choice whose nozzle type differs
    between two toolhead lists (u1.summarize's "heads"), or None: that PA was picked for the other type's key. Only the
    mapped heads count, and only when the PA went into the G-code: placed (has_print_start of its lines) and not
    multiACE."""
    pa = {int(t): v for t, v in ((choice or {}).get("pa") or {}).items()} if placed and not ace else {}
    return next((t for t in sorted(set(mapping.values()) & set(pa)) if nozzle_kind(before[t]) != nozzle_kind(after[t])), None)


def nozzle_change(before, after):
    """"Standard → High Flow": what changed on a head for pa_nozzle_changed's message (names already translated)."""
    return f"{u1.nozzle_name(nozzle_kind(before))} → {u1.nozzle_name(nozzle_kind(after))}"


SETUP_DONE = gcode.MARK + " print setup done"   # last line of G-code that went through print setup


SETUP_SENT = "; u1control: print setup sent "   # after SETUP_DONE: the toolhead map and print options it sent


def setup_sent_line(mapping, prefs, commands):
    return SETUP_SENT + json.dumps({"map": {str(f): t for f, t in mapping.items()},
                                    "prefs": u1.clean_prefs(prefs, commands)}, sort_keys=True, separators=(",", ":"))


def setup_sent(lines):
    """(mapping, prefs) the print setup sent for this G-code (setup_sent_line), else None. The options go through
    clean_prefs again and the map must name toolheads: a G-code comment gets nothing the print setup couldn't send."""
    line = next((x for x in reversed(lines) if x.startswith(SETUP_SENT)), "")
    try:
        data = json.loads(line[len(SETUP_SENT):])
        mapping = {int(f): t for f, t in data["map"].items()}
        prefs = u1.clean_prefs(data["prefs"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    ok = all(f >= 0 and type(t) is int and 0 <= t < u1.TOOLHEADS for f, t in mapping.items())
    return (mapping, prefs) if ok else None


SETUP_CHANGED = "Could not verify this print setup. Slice the file again and check the printer and print options."


def ace_route(view):
    ace = view.get("ace") or {}
    return [ace.get(k) for k in ("mode", "heads", "head_feeder", "head_ace", "ace_heads")]


def setup_state(target, view, bridged):
    """Bind one upload to the printer and heads. Only the bridge has yet to apply the chosen settings."""
    facts = [target, view["heads"], ace_route(view), bridged]
    if bridged:
        facts.extend([view.get("extruder_map"), view["options"], view["tuning"], view["unload_heads"], view.get("used_heads")])
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode())


def bind_setup(folder, lines, newline, target, view, bridged):
    """Only a digest goes into the private, single-use handoff shared by the slicer's windows."""
    def bind(marker):
        digest = setup_state(target, view, bridged)
        for i in range(0, len(lines), 4096):
            digest.update(newline.join(lines[i:i + 4096]).encode("utf-8", "surrogateescape"))
            digest.update(newline.encode())
        digest.update(marker.encode())
        return digest.hexdigest()
    handoff = towerless_ops.hand_off(folder, bind)
    if not handoff:
        raise JobError(tr(SETUP_CHANGED))
    return handoff


def verified_setup(path, lines, binding, target, view, bridged):
    if binding and target and setup_done(lines):
        digest = setup_state(target, view, bridged)
        with open(path, "rb") as f:
            while chunk := f.read(256 * 1024):
                digest.update(chunk)
        if digest.hexdigest() == binding:
            return setup_sent(lines)
    return None


def applied(view, mapping, prefs):
    """The U1 must report the requested map and printer settings. Cover fans are part of the file."""
    table = view.get("extruder_map")
    if any(not isinstance(table, list) or f >= len(table) or type(table[f]) is not int or table[f] != t
           for f, t in mapping.items()):
        return False
    if mapping and "used_heads" in view and view["used_heads"] != sorted(set(mapping.values())):
        return False
    live = {**view["options"], **view["tuning"]}
    for key, value in prefs.items():
        if key in u1.COVER_FANS or key == "flow_calibrate_heads" and (not prefs.get("flow_calibrate") or not value):
            continue
        if key == "unload_when_done":
            if view["unload_heads"] != (sorted(set(mapping.values())) if value else []):
                return False
            continue
        if key == "flow_calibrate" and prefs.get("flow_calibrate_heads") == []:
            value = False
        if live.get(key) != value:
            return False
    return True


def bridge_marked(lines):
    return any(bridge.comment(line).startswith((bridge.ROUTE, bridge.PREFLIGHT)) for line in lines)


def setup_marked(lines):
    """A partial setup must never fall back to a plain job."""
    markers = (SETUP_DONE, SETUP_SENT, towerless_ops.HANDOFF, wave7_ops.SCHEDULE_LINE)
    return any(bridge.comment(line).startswith(markers) for line in lines)


def setup_done(lines):
    """This file passed through setup. A marker alone never authorizes a start."""
    return any(line.strip() == SETUP_DONE for line in lines)


# Last lines of G-code the print setup sent through the print bridge while it showed the U1 busy, or found it busy: the
# bridge stores it and never starts it, multiACE included.
STORED_ONLY = gcode.MARK + " stored only, not started"


def stored_only(lines):
    return any(bridge.comment(line).startswith(STORED_ONLY) for line in lines)


def _busy_reason(view):
    return tr("the U1 is busy (%s); wait for it to finish first") % (view["machine_state"] or view["state"]).lower()


BUSY_STORED = "%s is busy (%s): the file is sent and nothing is started; print it from Files when it is free"
# The print setup was confirmed while it showed the U1 busy (its print options unticked and locked): whatever the U1 is
# doing now, nothing it did not show is sent or started (shown_busy in the window's answer)
BUSY_SHOWN = ("%s was busy when you confirmed the print setup, so nothing was sent; send it again when it is free to "
              "choose its toolheads and print options")
BUSY_SHOWN_STORED = ("%s was busy when you confirmed the print setup: the file is sent without print options or a "
                     "toolhead map, and nothing is started; print it from Files")


def busy_stored(label, view):
    """What a send to a busy U1 did: stored the file for later, started nothing."""
    return tr(BUSY_STORED) % (label, (view["machine_state"] or view["state"]).lower())


def refuse_running_name(view, filename):
    """An upload under the name the U1 is printing now would replace the running print's file."""
    if u1.is_busy(view["state"]) and view["filename"].lstrip("/") == filename:
        raise JobError(tr("the U1 is printing %s now; send it under another name or wait") % filename)


def tail_lines(path):
    return bridge.metadata_lines(path, (bridge.ROUTE, bridge.PREFLIGHT, SETUP_DONE, SETUP_SENT, STORED_ONLY,
                                        towerless_ops.HANDOFF, wave7_ops.SCHEDULE_LINE))


def discard_setup(path, plate_index, work_dir):
    """A busy refusal also consumes this attempt, even before the normal G-code checks."""
    tmp = None
    try:
        if path.lower().endswith(".3mf"):
            tmp = _copy_job(path, plate_index, work_dir)
        towerless_ops.take_handoff(tail_lines(tmp or path), work_dir)
    except (OSError, JobError, zipfile.BadZipFile, bridge.Refused):
        pass   # keep the original refusal
    finally:
        if tmp:
            _remove(tmp)


def send_job(client, path, name, plate_index, options, version, work_dir, progress=None, cancelled=None):
    """Send (upload only, no print starts): the G-code fixes, then the upload. Returns the printer file name.
    With multiACE routing the filaments the file goes up as sliced: no fixes and no multiACE preparation (that is
    Print's). Refuses a name the U1 is printing now: the upload would replace the running print's file."""
    filename = upload_name(name, path)
    view = u1.summarize(client.query(u1.STATUS_OBJECTS))
    try:
        refuse_running_name(view, filename)
    except JobError:
        discard_setup(path, plate_index, work_dir)
        raise
    tmp = prepare_gcode(path, plate_index, options, None, None, version, work_dir, multiace=u1.multiace(view))[0]
    try:
        towerless_ops.refuse_multiace_now(towerless_ops.rewritten_file(tmp), client)
        client.upload(tmp, filename, progress=progress, cancelled=cancelled)
        return filename
    finally:
        _remove(tmp)


def prepared_name(filename):
    """A newly staged multiACE job never overwrites the source or a previously prepared file."""
    stem = os.path.splitext(os.path.basename(filename))[0][:80]
    return "%s-u1ma-%s.gcode" % (stem, os.urandom(8).hex())


def run_job(client, path, name, plate_index, ams_mapping, options, offered_prefs, task, version, work_dir,
            progress=None, cancelled=None, stage=None, choose=None, switchable=False, current_options=None):
    """Print from the dialog: refuse a busy U1, map (and ask, see prepare_gcode's choose) and fix the G-code,
    upload, send the toolhead map and print options (u1.preprint_script), then start the print.
    task: {"bed_leveling", "flow_cali", "timelapse"}. offered_prefs(view) -> the prefs u1control offers for this
    printer. switchable: the print setup can pick another printer (its answer's "printer" has the client), so a
    busy first printer is left to it. Returns {"filename", "mapping", "filaments", "script", "choice"}. Raises
    JobError, Cancelled or moonraker.PrinterError."""
    view = u1.summarize(client.query(u1.STATUS_OBJECTS))
    if u1.machine_busy(view) and not switchable:
        discard_setup(path, plate_index, work_dir)
        raise JobError(_busy_reason(view))
    options = dict(options)
    prefs = job_prefs(offered_prefs(view), task.get("bed_leveling"), task.get("flow_cali"), task.get("timelapse"))
    placed = [False]   # the G-code the print setup was shown: does it have a PRINT_START for the stored PA?

    def choose_noting(*args):
        placed[0] = has_print_start(args[4])
        return choose(*args)
    tmp, mapping, filaments, choice, done = prepare_gcode(path, plate_index, options, view, ams_mapping, version, work_dir,
                                                    prefs, choose_noting if choose else None, target=getattr(client, "address", None))
    pa_map = mapping   # the toolheads the stored PA was written for (mapping is zeroed by a multiACE rewrite)
    pa_ace = choice.get("multiace", u1.multiace(view)) if choice else False

    def refuse_nozzle(seen, message):
        """The stored PA was chosen for the nozzle type its head had. A filament change on a mapped head has its own
        text and goes first."""
        heads = sorted(set(pa_map.values()))
        t = pa_nozzle_changed(view["heads"], seen["heads"], choice, pa_map, placed[0], pa_ace)
        if t is not None:
            f = changed_head(view["heads"], seen["heads"], heads)
            if f is not None:
                raise JobError(tr(message) % (f + 1, u1.head_change(view["heads"][f], seen["heads"][f])))
            raise JobError(tr(message) % (t + 1, nozzle_change(view["heads"][t], seen["heads"][t])))
    try:
        changed = towerless_ops.rewritten_file(tmp)   # by an experimental feature: never where multiACE routes, preflight or not
        towerless_ops.refuse_multiace(changed, view)
        if choice:
            prefs, view = choice["prefs"], {**view, "heads": choice.get("heads") or view["heads"]}
            client = (choice.get("printer") or {}).get("client") or client
            if choice.get("shown_busy"):   # its options were shown locked and off: never started with others
                raise JobError(tr(BUSY_SHOWN) % getattr(client, "address", "U1"))
            if cancelled and cancelled():
                raise Cancelled()
            now = u1.summarize(client.query(u1.STATUS_OBJECTS))   # the print setup may have stayed open a while
            if u1.machine_busy(now):
                raise JobError(_busy_reason(now))
            refuse_nozzle(now, CHANGED_BEFORE_SEND)   # nothing is uploaded yet
            towerless_ops.refuse_multiace(changed, now)
        elif u1.machine_busy(view):   # switchable, but no print setup was shown
            raise JobError(_busy_reason(view))
        # Re-read the chosen endpoint, not the printer used before the setup opened.
        receipt = None
        current = u1.summarize(client.query(u1.STATUS_OBJECTS)) if options.get("multiace_preflight") else (now if choice else view)
        expected_mode = choice.get("ace_mode", (view.get("ace") or {}).get("mode")) if choice else (view.get("ace") or {}).get("mode")
        confirmed = multiace_preflight.policy(options, expected_mode)

        def check_policy():
            if current_options and not multiace_preflight.matches(current_options(), expected_mode, confirmed):
                raise JobError(tr(multiace_preflight.FAILED) % tr(SETUP_CHANGED))

        check_policy()
        if (current.get("ace") or {}).get("mode") != expected_mode:
            raise JobError(tr(multiace_preflight.CHANGED))
        if current is not view:   # the preflight's own read, before anything is uploaded
            if u1.machine_busy(current):
                raise JobError(_busy_reason(current))
            refuse_nozzle(current, CHANGED_BEFORE_SEND)
            towerless_ops.refuse_multiace(changed, current)
        if multiace_preflight.enabled(options, current):
            if done:   # a previous setup never confirmed preflight
                raise JobError(tr(multiace_preflight.CHANGED))
            multiace_preflight.check_options(options, choice)
            receipt = multiace_preflight.rewrite(client, tmp, cancelled, options=options, mode=current["ace"]["mode"])
            check_policy()
            mapping = {}   # no physical-tool map: upstream owns swaps throughout the job
        # done: the print setup sent its pre-print script already; a second one would override what it chose
        script = "" if done else u1.preprint_script(mapping, prefs, choice.get("commands", False) if choice else False)
        if receipt:   # first the U1's own toolhead map (multiACE's T0-T3 are the heads), then the options
            script = multiace_preflight.reset_map_script() + ("\n" + script if script else "")
        filename = upload_name(name, path)
        if receipt:
            filename = prepared_name(filename)
        if stage:
            stage("upload")
        towerless_ops.refuse_multiace_now(changed, client)      # the printer picked last, after all the work on the file
        uploaded = client.upload(tmp, filename, progress=progress, cancelled=cancelled)
        if receipt:
            multiace_preflight.uploaded_as(uploaded, filename)
        if cancelled and cancelled():
            raise Cancelled()
        after = u1.summarize(client.query(u1.STATUS_OBJECTS))   # the upload can take a while: check again
        if u1.machine_busy(after):
            raise JobError(tr("%s; the file is on the U1, nothing was started") % _busy_reason(after))
        if changed and u1.multiace(after):
            raise JobError(tr("%s; the file is on the U1, nothing was started") % tr(towerless_ops.ACE_NOW))
        if ace_route(after) != ace_route(current):
            raise JobError(tr(multiace_preflight.CHANGED))
        if done and setup_state(client.address, view, True).digest() != setup_state(client.address, after, True).digest():
            raise JobError(tr(SETUP_CHANGED))
        if not mapping and not receipt and u1.map_left_over(after):   # multiACE routes: no map of ours replaces a stale one
            raise JobError(tr("%s; the file is on the U1, nothing was started") % tr(u1.MAP_LEFT_OVER))
        t = changed_head(view["heads"], after["heads"], sorted(set(mapping.values())))
        if t is not None:
            raise JobError(tr(HEAD_CHANGED) % (t + 1, u1.head_change(view["heads"][t], after["heads"][t])))
        refuse_nozzle(after, HEAD_CHANGED)   # the file went up with the PA of the other nozzle type
        if receipt:
            multiace_preflight.revalidate(client, receipt, cancelled)
        if stage:
            stage("start")
        if cancelled and cancelled():
            raise Cancelled()
        check_policy()
        if script:
            client.gcode(script)
        if cancelled and cancelled():
            raise Cancelled()
        if receipt:
            multiace_preflight.revalidate(client, receipt, cancelled)
            final = u1.summarize(client.query(u1.STATUS_OBJECTS))
            if u1.machine_busy(final):
                raise JobError(tr("the U1 is busy; wait for it to finish first"))
            if u1.map_left_over(final):   # the reset above didn't take
                raise JobError(tr("%s; the file is on the U1, nothing was started") % tr(u1.MAP_LEFT_OVER))
            if cancelled and cancelled():
                raise Cancelled()
        else:   # a script or status read may race with a change of routing or cancellation
            final = u1.summarize(client.query(u1.STATUS_OBJECTS))
            if cancelled and cancelled():
                raise Cancelled()
            if u1.machine_busy(final):
                raise JobError(tr("%s; the file is on the U1, nothing was started") % _busy_reason(final))
            if changed and u1.multiace(final):
                raise JobError(tr("%s; the file is on the U1, nothing was started") % tr(towerless_ops.ACE_NOW))
            if done and setup_state(client.address, view, True).digest() != setup_state(client.address, final, True).digest():
                raise JobError(tr(SETUP_CHANGED))
            refuse_nozzle(final, HEAD_CHANGED)
            if changed_head(view["heads"], final["heads"], sorted(set(mapping.values()))) is not None:
                raise JobError(tr(SETUP_CHANGED))
            if not mapping and u1.map_left_over(final):
                raise JobError(tr(u1.MAP_LEFT_OVER))
        if ace_route(final) != ace_route(current):
            raise JobError(tr(multiace_preflight.CHANGED))
        if not done and not applied(final, mapping, u1.clean_prefs(prefs, choice.get("commands", False) if choice else False)):
            raise JobError(tr(SETUP_CHANGED))
        check_policy()
        if choice and choice.get("printer_schedule") and choice.get("delay_s"):
            wave7_ops.arm(client, filename, wave7_ops.plan(choice["start_at"], mapping, script, choice.get("preheat")))
        else:
            client.print_start(filename)
        if getattr(client, "remote", False) is True:   # Snapmaker Cloud's storage may rename it: tracked as the U1 prints it
            filename = stored_name(uploaded, filename)
        return {"filename": filename, "mapping": mapping, "filaments": filaments, "script": script, "choice": choice}
    finally:
        _remove(tmp)
