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
