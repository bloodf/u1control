"""U1 Extended Firmware (paxx12 and the bloodf fork): Firmware Config REST API at http://<ip>/firmware-config/api/.

Needs Advanced Mode on the printer and [web] firmware_config: true. Setting changes stream a
text/plain log that ends in 'SUCCESS: ...' or 'ERROR: ...'.

GET /settings answers {group: {"label", "items": [{"id", "label", "description", "help_url", "current",
"hidden", "options": {value: {"label", "confirm"?, "hidden"?, "inputs"?: [{"name", "label",
"placeholder", "regex", "optional"?}]}}}]}} (firmware-config.py, release v2.0.0-paxx12-24, handle_get_settings).
The bloodf fork (Wave 7) adds "block_while_printing" to every setting and option, GET /capabilities, GET /actions and
/quick-actions ({group: {"label", "items": [{"id", "label", "confirm", "background", "download_file", ...}]}}) and
POST /action/<id>/download. Each is optional here: an older release just lacks it.
"""

import json
import re
import urllib.parse

from moonraker import PrinterError
from i18n import tr

API = "/firmware-config/api"
SETTING_ID_RE = re.compile(r"^[a-z0-9_-]{1,64}\Z")
VALUE_RE = re.compile(r"^(?!\.{1,2}\Z)[A-Za-z0-9_.:-]{1,64}\Z")   # "." and ".." would be path segments in the URL
INPUT_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}\Z")
INPUT_MAX = 512
ACTIONS = ("restart-klipper", "restart-moonraker", "reboot-system")
PRINT_ENDING_ACTIONS = ("restart-klipper", "reboot-system")
# Settings whose change leaves Klipper running, so they can change during a print. From the option commands in
# firmware-config/functions/*.yaml (paxx12 Extended Firmware, main of 2026-11-07): these restart only nginx, Moonraker,
# SSH, the cameras, the remote screen, VPN, cloud or metrics services, or the Firmware Config service itself.
# Every other setting restarts Klipper or reboots, and so does any setting a newer release adds: those wait.
# A release that sends block_while_printing (bloodf Wave 7) says it itself; this list is only for one that doesn't.
PRINT_SAFE = ("web-frontend", "firmware-config", "remote-screen", "ssh", "camera-internal-resolution", "camera-usb",
              "camera-usb-resolution", "camera-rtsp", "vpn", "cloud", "object_processing", "spoolman_tag_store", "klipper-metrics")
DOWNLOAD_MAX = 256 * 1024 * 1024   # an action's file (logs, a config backup): more is not one of those


class Extended:
    def __init__(self, moonraker):
        self.mr = moonraker

    def _get(self, path, timeout=None):
        data, headers = self.mr.raw("GET", API + path, timeout=timeout)
        if "json" not in (headers.get("Content-Type") or ""):
            # stock nginx falls through to the web UI's index.html with 200
            raise PrinterError(tr("Firmware Config API not available"))
        try:
            return json.loads(data.decode("utf-8"))
        except ValueError:   # UnicodeDecodeError included: a broken answer, said as such
            raise PrinterError(tr("Firmware Config API not available"))

    def status(self):
        """Version info, or None when this isn't extended firmware / Advanced Mode is off."""
        return self.probe()[0]

    def probe(self):
        """(status, conclusive). status: the API's version info, or None. conclusive: the printer really answered
        (JSON, or the web UI's page / a 4xx that says there is no API here). A timeout, a refused connection, a 5xx
        or a broken answer is not conclusive: the API may just be starting, so ask again later.
        Through Snapmaker Cloud there is no web server to ask: (None, True), the version alone says (detect_firmware)."""
        if getattr(self.mr, "remote", False) is True:
            return None, True
        try:
            data, headers = self.mr.raw("GET", API + "/status", timeout=3)
        except PrinterError as e:
            return None, e.status is not None and e.status < 500
        except OSError:
            return None, False
        if "json" not in (headers.get("Content-Type") or ""):
            return None, True   # stock nginx falls through to the web UI's index.html with 200
        try:
            status = json.loads(data.decode("utf-8"))
        except ValueError:
            return None, False
        return (status, True) if isinstance(status, dict) else (None, False)

    def settings(self):
        """The firmware's settings as groups, see normalize_settings."""
        return normalize_settings(self._get("/settings"))

    def _optional(self, path, timeout=4):
        """The JSON answer of an endpoint a release may not have, or None (a 4xx, the web UI's page, a broken answer)."""
        try:
            return self._get(path, timeout=timeout)
        except PrinterError as e:
            if e.status is not None and e.status >= 500:
                raise
            return None

    def capabilities(self):
        """bloodf Wave 7 discovery (api_version, fork, cameras, features, ...), or None before it."""
        if getattr(self.mr, "remote", False) is True:
            return None
        data = self._optional("/capabilities", timeout=3)
        return data if isinstance(data, dict) else None

    def actions(self):
        """[{"group", "label", "items": [action]}] of GET /quick-actions then /actions (normalize_actions), or None when
        the release has neither: the page then offers the three restarts every release has (ACTIONS)."""
        groups, found = [], False
        for path, quick in (("/quick-actions", True), ("/actions", False)):
            data = self._optional(path)
            if isinstance(data, dict):
                found = True
                groups += normalize_actions(data, quick)
        return groups if found else None

    def download(self, action_id):
        """(bytes, file name) of an action's download_file (POST /action/<id>/download)."""
        if not SETTING_ID_RE.match(action_id or ""):
            raise PrinterError(tr("unsupported action %r") % action_id)
        data, headers = self.mr.raw("POST", "%s/action/%s/download" % (API, action_id), timeout=120, limit=DOWNLOAD_MAX)
        m = re.search(r'filename="?([^";/\\]+)"?', headers.get("Content-Disposition") or "")
        return data, (m[1].strip() if m else "") or action_id

    def set(self, setting_id, value, inputs=None):
        if not SETTING_ID_RE.match(setting_id or "") or not VALUE_RE.match(str(value)):
            raise PrinterError(tr("invalid setting %r=%r") % (setting_id, value))
        if inputs is not None and (not isinstance(inputs, dict) or any(
                not INPUT_NAME_RE.match(str(k)) or not isinstance(v, str) or len(v) > INPUT_MAX
                for k, v in inputs.items())):
            raise PrinterError(tr("invalid inputs for %s") % setting_id)
        body = json.dumps(inputs).encode("utf-8") if inputs else None
        data, _ = self.mr.raw("POST", "%s/settings/%s/%s" % (API, setting_id, urllib.parse.quote(str(value))),
                              body, {"Content-Type": "application/json"} if body else None, timeout=180)
        return _outcome(data)

    def action(self, action_id, allowed=ACTIONS):
        """allowed: ACTIONS, or the ids the release lists itself (actions()); any other is refused before a request."""
        if action_id not in allowed or not SETTING_ID_RE.match(action_id or ""):
            raise PrinterError(tr("unsupported action %r") % action_id)
        data, _ = self.mr.raw("POST", "%s/action/%s" % (API, action_id), timeout=120)
        return _outcome(data)


def _outcome(data):
    """{"ok": True} only when the log ends in SUCCESS; an ERROR (or "Error:") ending raises. A log that
    stops without either is {"ok": None}: the change may or may not have happened, and it is not retried."""
    log = data.decode("utf-8", "replace")
    tail = ([l.strip() for l in log.splitlines() if l.strip()][-1:] or [""])[0]
    if tail.upper().startswith("ERROR"):
        raise PrinterError(tail)
    if tail.upper().startswith("SUCCESS"):
        return {"ok": True, "log": log[-4000:]}
    return {"ok": None, "log": log[-4000:],
            "error": tr("the printer didn't report how this ended; reload the settings to see what applied")}


def _text(value):
    return value if isinstance(value, str) else ""


def _inputs(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("inputs")
    out = []
    for i in raw:
        if not isinstance(i, dict) or not INPUT_NAME_RE.match(_text(i.get("name"))):
            raise ValueError("input")
        out.append({"name": i["name"], "label": _text(i.get("label")) or i["name"],
                    "placeholder": _text(i.get("placeholder")), "regex": _text(i.get("regex")),
                    **({"optional": True} if i.get("optional") is True else {})})   # may be sent empty
    return out


def _confirm(raw):
    confirm = raw.get("confirm")
    return confirm if isinstance(confirm, str) else ("" if not confirm else tr("Apply this change?"))


def _safe(raw, fallback):
    """Not block_while_printing, where the release says (bloodf Wave 7); else fallback."""
    bwp = raw.get("block_while_printing")
    return not bwp if isinstance(bwp, bool) else fallback


def _option(value, raw, safe=False):
    if not isinstance(raw, dict) or not VALUE_RE.match(str(value)):
        raise ValueError("option %r" % value)
    return {"value": str(value), "label": tr(_text(raw.get("label"))) or str(value), "confirm": _confirm(raw),
            "hidden": raw.get("hidden") is True, "inputs": _inputs(raw.get("inputs")), "print_safe": _safe(raw, safe)}


def _item(raw):
    if not isinstance(raw, dict) or not SETTING_ID_RE.match(_text(raw.get("id"))) or not isinstance(raw.get("options"), dict):
        raise ValueError("setting")
    current = raw.get("current")
    safe = _safe(raw, raw["id"] in PRINT_SAFE)
    return {"id": raw["id"], "label": tr(_text(raw.get("label"))) or raw["id"], "description": tr(_text(raw.get("description"))),
            "help_url": _text(raw.get("help_url")), "current": "" if current is None else json.dumps(current) if isinstance(current, bool) else str(current),
            "hidden": raw.get("hidden") is True, "print_safe": safe,
            "options": [_option(k, v, safe) for k, v in raw["options"].items()]}


def normalize_settings(data):
    """[{"id", "label", "items": [{"id", "label", "description", "help_url", "current", "hidden", "print_safe",
    "options": [{"value", "label", "confirm", "hidden", "inputs": [...]}]}]}] from the API answer.
    print_safe: the setting (or that option) can change during a print: block_while_printing, else PRINT_SAFE.
    Raises PrinterError when the answer has another shape."""
    try:
        if not isinstance(data, dict):
            raise ValueError("top level")
        groups = []
        for gid, group in data.items():
            if not isinstance(group, dict) or not isinstance(group.get("items"), list):
                raise ValueError("group %r" % gid)
            groups.append({"id": str(gid), "label": tr(_text(group.get("label"))) or str(gid),
                           "items": [_item(i) for i in group["items"]]})
        return groups
    except ValueError as e:
        raise PrinterError(tr("Firmware Config sent settings u1control can't read (%s)") % e) from e


def print_safe(groups, setting_id, value):
    """Whether setting_id=value may change during a print, from normalize_settings groups; PRINT_SAFE when not listed."""
    for g in groups or ():
        for item in g["items"]:
            if item["id"] == setting_id:
                opt = next((o for o in item["options"] if o["value"] == str(value)), None)
                return (opt or item)["print_safe"]
    return setting_id in PRINT_SAFE


def normalize_actions(data, quick=False):
    """[{"id", "label", "items": [{"id", "label", "description", "help_url", "confirm", "background", "download",
    "print_safe", "quick"}]}] from GET /actions or /quick-actions; hidden actions and unreadable ids left out."""
    groups = []
    for gid, group in (data.items() if isinstance(data, dict) else ()):
        items = group.get("items") if isinstance(group, dict) else None
        out = [{"id": a["id"], "label": tr(_text(a.get("label"))) or a["id"], "description": tr(_text(a.get("description"))),
                "help_url": _text(a.get("help_url")), "confirm": _confirm(a), "background": a.get("background") is True,
                "download": bool(_text(a.get("download_file"))), "print_safe": _safe(a, a["id"] not in PRINT_ENDING_ACTIONS),
                "quick": quick}
               for a in (items if isinstance(items, list) else ())
               if isinstance(a, dict) and SETTING_ID_RE.match(_text(a.get("id"))) and a.get("hidden") is not True]
        if out:
            groups.append({"id": str(gid)[:64], "label": tr(_text(group.get("label"))) or str(gid)[:64], "items": out})
    return groups


def find_action(groups, action_id):
    return next((a for g in groups or () for a in g["items"] if a["id"] == action_id), None)


def normalize_status(data):
    """[{"id", "title", "items": [{"label", "value"}]}] of GET /status: the sections newer releases send (hidden ones and
    empty values left out), or paxx12's flat {label: value} as one untitled section. Values are always text."""
    sections, flat = [], []
    for key, value in (data.items() if isinstance(data, dict) else ()):
        if isinstance(value, dict) and isinstance(value.get("items"), list):
            if value.get("hidden") is True:
                continue
            items = [{"label": _text(i.get("label")), "value": str(i["value"]).strip()} for i in value["items"]
                     if isinstance(i, dict) and _text(i.get("label")) and isinstance(i.get("value"), (str, int, float))
                     and not isinstance(i.get("value"), bool) and str(i["value"]).strip()]
            if items:
                sections.append({"id": str(key)[:64], "title": tr(_text(value.get("title"))) or str(key)[:64], "items": items})
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            flat.append({"label": str(key), "value": str(value)})
        elif isinstance(value, bool):
            flat.append({"label": str(key), "value": json.dumps(value)})
    return ([{"id": "", "title": "", "items": flat}] if flat else []) + sections
