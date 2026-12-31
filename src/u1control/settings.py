"""One settings store for every capability (page, print setup, scripts). Free of the `orca` module.

Automagic mode: effective() answers with the automagic value of every automation; the stored
expert values are kept but ignored. Expert mode: stored values, defaulting to the automagic ones.
Connection keys (printer address, Spoolman URL, ...) are the same in both modes.
"""

import contextlib
import json
import os
import re
import sys
import threading

import locks
import snapcloud
import swapless
import towerless
from i18n import tr

AUTOMAGIC, EXPERT = "automagic", "expert"
PIPELINE_NAME = "U1 print setup"
PURIFIER_CHOICES = ("auto", "keep-warm", "weak", "strong", "off")
MULTIACE_SELECT_CHOICES = ("auto", "on_mismatch", "manual")
MULTIACE_TOLERANCE_CHOICES = ("exact", "near", "material")

# (key, label, help, automagic value, "bool" | tuple of choices)
AUTOMATIONS = [
    ("mode", "Mode", "Automagic does everything it can by itself; Expert lets you change each step.",
     AUTOMAGIC, (AUTOMAGIC, EXPERT)),
    ("auto_add_pipeline", "Add \"U1 print setup\" to U1 process presets",
     "Adds it to the Slicing Pipeline Plugin setting of your U1 process preset, and gives a U1 printer preset with no "
     "address U1 Control's printer address so OrcaSlicer's Print button works (save the presets to keep them).", True, "bool"),
    ("print_dialog", "Show print setup before sending",
     "Review toolheads and options before sending. If you turn this off, a material mismatch or a busy U1 "
     "still blocks a new print.", True, "bool"),
    ("purifier", "Top cover (purifier) mode", "auto follows Snapmaker's softening-temperature rule.", "auto", PURIFIER_CHOICES),
    ("chamber_wait", "Wait for chamber temperature", "Adds WAIT_CHAMBER_TEMP after bed heat-up when missing.", True, "bool"),
    ("whole_bed_mesh", "Whole-bed bed mesh", "11x11 mesh instead of adaptive (the U1 keeps one mesh).", True, "bool"),
    ("fan_off_probing", "Part fan off while probing", "As Snapmaker Orca.", True, "bool"),
    ("by_object_lift_fix", "Print-by-object tool-change lift fix", "Snapmaker Orca fix #958.", True, "bool"),
    ("real_total_layers", "Real total layer count", "For the touchscreen's layer counter.", True, "bool"),
    ("recolour_metadata", "Recolour file metadata", "Shows the assigned heads' colours in the printer's file list.", True, "bool"),
    ("remember_print_options", "Remember print options", "Reuse the options chosen in the pop-up.", True, "bool"),
    ("rfid_auto_sync", "Apply RFID tags to project filaments", "When a toolhead reads a new tag.", True, "bool"),
    ("project_auto_sync", "Apply toolheads to project filaments automatically",
     "When a project opens, when the tab connects and when a toolhead's filament changes; overwrites the project's "
     "filament presets and colours.", False, "bool"),
    ("spoolman_auto", "Bind a spool when a toolhead changes", "Picks the closest Spoolman spool.", True, "bool"),
    ("spoolman_report_usage", "Report filament use to Spoolman", "Deducts each head's grams when a print finishes.", True, "bool"),
    ("spoolman_write_printer", "Write the bound spool to the toolhead",
     "Sends the spool's vendor, material and colour to the head.", True, "bool"),
    ("bed_level", "Print option: auto bed leveling", "Default for the print setup.", True, "bool"),
    ("flow_calibrate", "Print option: flow calibration", "Default for the print setup.", True, "bool"),
    ("time_lapse_camera", "Print option: time-lapse", "Default for the print setup.", False, "bool"),
]
CONNECTION = {"host": "", "api_key": "", "printer_name": "Snapmaker U1", "spoolman_url": "", "profile_overrides": {},
              "printers": []}   # saved U1s [{"name", "host", "api_key"}] offered in the print setup; [] = as before
PRINTERS_MAX = 32
EXTRA = {"spooler_hint_dismissed": False, "prefs": {}, "printed_before": False, "stored_pa": False, "ui_language": "auto", "ui_theme": "auto", "ui_clock": "auto", "camera_fps": 5,
         "network_origins": [],   # scheme://host of printers and Spoolman used: the network grants asked for at load
         "spoolman_refresh_s": 30,
         "overrides_migrated": False,   # profile_overrides copied into matches.json once (filmatch); then read no more
         "show_preset_match": True,   # the toolhead cards show the preset each head gets (off: hidden, still used)
         "external_print_setup": False,   # give another plugin both shared names on the next launch (#266)
         "show_tab_after_print": False,   # a print U1 Control started brings its tab forward (OrcaSlicer with show_page)
         # experimental prime tower work (towerless.py): off, never turned on by Automagic, offered again for each print
         "tower_savings_hint": False, "towerless_diagnostics": False,
         "experimental_swapless": False, "swapless_batch": 2, "swapless_clear_radius_mm": 35.0,
         "swapless_max_dz_mm": 1.2, "swapless_z_hop_mm": 1.0,
         "experimental_inpart_prime": False, "inpart_prime_max_mm": 3.0,
         "bridge_used": False,   # a printer preset was pointed at the print bridge: it runs from then on
         "multiace_preflight": False,   # opt-in return-only remote head preflight; never enabled by Automagic
         # how the preflight picks spools: Settings > Printing beside multiace_preflight, kept in both modes (#259)
         "multiace_select": "auto",   # MULTIACE_SELECT_CHOICES: auto takes multiACE's match; on_mismatch/manual open the picker
         "multiace_tolerance": "exact",   # MULTIACE_TOLERANCE_CHOICES: exact colour, near (ΔE up to 25), material only
         # Extended Firmware's spool ids copied to Spoolman locations: Settings > Connection & Spoolman, both modes;
         # a choice made in Expert before it left AUTOMATIONS is kept (U1-021)
         "spoolman_mirror_location": False,
         # Standby's optional corner move (#311): Settings > Printing, both modes, off unless chosen; each run asks again
         "standby_corner": False,
         "snapmaker_cloud": False,  # direct account connection, independent of Snapmaker Orca
         "snapmaker_gateway": False,  # explicit read-only fallback while signed out
         "cloud_printer": {},   # {"sn", "id", "name", "owner"} of the account's U1 the tab uses (clean_cloud_printer)
         "cloud_links_moved": [],   # serials whose spools left the shared printer name for cloud_label once (only grows)
         "preset_hosts": {},   # printer preset name -> {"host", "api_key"}: the U1 it sent to before Snapmaker Cloud put it on the bridge
         "purifier_last": "",   # the top cover mode last picked with "Remember these options" ("" = none; "auto" stays auto)
         "active_printer": "",   # host of the printer in use (saved printers only): the tab and the print setup start on it
         "ai_control": {},   # printer_key -> "pause" | "full": what an AI assistant may do through OrcaSlicer's MCP
         "dashboard": {}}   # the Dashboard's layouts (clean_dashboard); {} = the page's default   # the page re-reads Spoolman this often while it shows (0 = off; 10-300)
EXTRA_RANGES = {**swapless.LIMITS, "inpart_prime_max_mm": (0.0, towerless.PRIME_CAP, 3.0)}   # (lowest, highest, default)
EXTRA_CHOICES = {"multiace_select": MULTIACE_SELECT_CHOICES, "multiace_tolerance": MULTIACE_TOLERANCE_CHOICES}
UI_LANGUAGES = ("auto", "en", "pt-BR", "es", "de", "zh-CN", "pl", "cs", "ru", "fr")   # "auto": OrcaSlicer's language, then the system's
UI_THEMES = ("auto", "light", "dark")   # "auto": OrcaSlicer's background, then the system's light/dark mode
UI_CLOCKS = ("auto", "24", "12")   # times of day: "auto" = the page language's usual clock
CAMERA_FPS = (2, 5, 10, 15, 30)   # live camera: most pictures a second U1 Control asks the printer for
REFRESH_RANGE = (10, 300)      # spoolman_refresh_s: 0 (off) or seconds in this range


def in_range(key, value, default=None):
    """An EXTRA_RANGES number in its setting's own type, else default: out of range is refused, never moved inside."""
    low, high, usual = EXTRA_RANGES[key]
    if type(value) not in (int, float) or not low <= value <= high or (type(usual) is int and value != int(value)):
        return default
    return type(usual)(value)


def valid_refresh(value):
    return type(value) is int and (value == 0 or REFRESH_RANGE[0] <= value <= REFRESH_RANGE[1])


DASHBOARD_MAX_BYTES = 32_000   # the page's dashboard layouts (settings "dashboard"), serialized


def clean_dashboard(value):
    """The page's dashboard layouts as stored: {"v": 1, "active": n, "layouts": [{"name", "items": [{"id", "x", "y",
    "w", "h", "cfg"}]}]}. The shape and the size only: the page itself drops widgets it does not know and brings sizes
    within each widget's limits. None when the value is not a dashboard (the stored one is kept)."""
    if not isinstance(value, dict) or value.get("v") != 1:
        return None
    layouts = value.get("layouts")
    if not isinstance(layouts, list) or not 1 <= len(layouts) <= 12:
        return None
    out = []
    for layout in layouts:
        if not isinstance(layout, dict) or not isinstance(layout.get("name"), str) or not isinstance(layout.get("items"), list) \
                or len(layout["items"]) > 40:
            return None
        items = []
        for it in layout["items"]:
            if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not 0 < len(it["id"]) <= 40 \
                    or not all(type(it.get(k)) is int and 0 <= it[k] <= 200 for k in ("x", "y", "w", "h")):
                return None
            item = {k: it[k] for k in ("id", "x", "y", "w", "h")}
            cfg = it.get("cfg")
            if cfg is not None:
                if not isinstance(cfg, dict) or not all(isinstance(k, str) and type(v) in (str, int, float, bool) for k, v in cfg.items()):
                    return None
                item["cfg"] = dict(cfg)
            items.append(item)
        out.append({"name": layout["name"][:40], "items": items})
    active = value.get("active")
    clean = {"v": 1, "active": active if type(active) is int and 0 <= active < len(out) else 0, "layouts": out}
    return clean if len(json.dumps(clean)) <= DASHBOARD_MAX_BYTES else None


def clean_printers(value, notes=None, log=None):
    """The saved printers as stored: [{"name", "host", "api_key", "id"?}] with a host each, one entry per address and one
    Spoolman location prefix (printer_label) per name: a later name with a taken prefix gets " 2", " 3"... None when
    the value is not such a list (the stored one is kept). `notes` (a list) gets what was changed, for the user:
    ("renamed", typed name, stored name) and ("dropped", typed name) for an address already in the list. An entry whose
    address is not one (valid_address) is left out, with a line to `log`."""
    if not isinstance(value, list) or len(value) > PRINTERS_MAX:
        return None
    out = []
    for p in value:
        if not isinstance(p, dict) or not all(isinstance(p.get(k, ""), str) for k in ("name", "host", "api_key")):
            return None
        host = p.get("host", "").strip().strip('"')[:200]
        typed = " ".join(p.get("name", "").split())[:40] or host
        if host and not valid_address(host):
            if log:
                log("u1control: printer %r left out of the saved list: %r is not a printer address" % (typed, host))
        elif host and any(same_printer(o["host"], host) for o in out):
            if notes is not None:
                notes.append(("dropped", typed))
        elif host:
            name = typed
            stem, n = re.sub(r"\s*u1$", "", name, flags=re.I) or name, 1
            taken = {printer_label(o["name"]).casefold() for o in out}
            while printer_label(name).casefold() in taken:   # "Garage U1" after "Garage": "Garage 2"
                n += 1
                name = "%s %d" % (stem[:37], n)
            if name != typed and notes is not None:
                notes.append(("renamed", typed, name))
            sid = p.get("id")   # the U1's serial (discover.py): how it is found again at a new address
            out.append({"name": name, "host": host, "api_key": p.get("api_key", "").strip()[:200],
                        **({"id": sid} if isinstance(sid, str) and _SERIAL.fullmatch(sid) else {})})
    return out


_ADDRESS = re.compile(r"(https?://)?(\[[0-9a-f:.]+\]|[a-z0-9]([a-z0-9.-]*[a-z0-9])?)(?::(\d{1,5}))?"
                      r"(/[a-z0-9._~%/-]*)?", re.I)


_SERIAL = re.compile(r"[A-Za-z0-9_-]{1,64}")


def valid_address(host):
    """A printer address as typed: a host name or IP, an optional :port (1-65535) and http(s)://; with the scheme, a
    reverse proxy's path prefix too (https://u1.example.com/u1). No spaces."""
    m = _ADDRESS.fullmatch(str(host or "").strip().strip('"'))
    return bool(m) and (m[4] is None or 1 <= int(m[4]) <= 65535) and bool(m[1] or not (m[5] or "").strip("/"))


def edit_printer(printers, old_host, name, address, api_key=None):
    """`printers` with the one at `old_host` given a new name and address in place (its order kept). `api_key` None
    or the masked "••••" keeps the stored key, so an address edit never loses it; "" clears it. Raises ValueError
    with a code: "unknown" (no printer at old_host), "address" (empty or not an address), "address_taken" (another
    saved printer has it), "name_taken" (another saved printer has the same Spoolman location name)."""
    old = next((p for p in printers if same_printer(p["host"], old_host)), None)
    if old is None:
        raise ValueError("unknown")
    host = str(address or "").strip().strip('"')[:200]
    if not valid_address(host):
        raise ValueError("address")
    others = [p for p in printers if p is not old]
    if any(same_printer(p["host"], host) for p in others):
        raise ValueError("address_taken")
    name = " ".join(str(name or "").split())[:40] or host
    if any(printer_label(p["name"]).casefold() == printer_label(name).casefold() for p in others):
        raise ValueError("name_taken")
    key = old["api_key"] if api_key is None or api_key == "••••" else str(api_key).strip()[:200]
    # A new address may be another U1: its serial (discover.py) is learnt again where it answers.
    keep = {k: v for k, v in old.items() if k != "id" or same_printer(old["host"], host)}
    return [{**keep, "name": name, "host": host, "api_key": key} if p is old else p for p in printers]


def printer_key(host):
    """An address as compared: scheme, case, a trailing / and a default port (:80 for http, :443 for https, Moonraker's
    :7125) aside, so 192.168.1.5 and 192.168.1.5:7125 are one printer."""
    scheme, _, rest = str(host or "").strip().strip('"').lower().rpartition("://")
    name, slash, path = rest.rstrip("/").partition("/")
    if name.startswith("[") or name.count(":") == 1:   # a bare IPv6 address has no port to drop
        name = re.sub(r":(443|7125)\Z" if scheme == "https" else r":(80|7125)\Z", "", name)
    return name + slash + path


def same_printer(a, b):
    """Two addresses name the same printer (scheme, case, a trailing / and a default port aside: printer_key)."""
    return bool(printer_key(a)) and printer_key(a) == printer_key(b)


AI_LEVELS = ("off", "pause", "full")   # AI control of a printer through OrcaSlicer's MCP (mcp_ops.py)


def clean_ai_control(value):
    """{printer_key: "pause" | "full"} as stored; "off" is the default and not kept. None when not a dict."""
    if not isinstance(value, dict):
        return None
    return {printer_key(k): v for k, v in value.items() if isinstance(k, str) and printer_key(k) and v in AI_LEVELS[1:]}


def printer_choices(cfg, default_host="", default_key=""):
    """The printers the print setup offers: none without saved printers (everything as before), else the saved ones
    and, first, the default printer (fixed host or the preset's) unless it is one of them (its name "")."""
    saved = cfg.get("printers") or []
    if not saved:
        return []
    if default_host and not any(same_printer(p["host"], default_host) for p in saved):
        return [{"name": "", "host": default_host, "api_key": default_key}] + saved
    return list(saved)


def printer_locations(cfg, default_host=""):
    """[{"host", "name"}]: every printer U1 Control knows (printer_choices; without saved printers the default one,
    none when its address is unknown) with the Spoolman location prefix its links use (printer_label), and the
    Snapmaker Cloud U1s: the one chosen and every one whose spools moved to their own prefix (cloud_links_moved),
    each by its host snapcloud.host_for and its prefix cloud_label."""
    choices = printer_choices(cfg, default_host) or ([{"name": "", "host": default_host}] if default_host else [])
    sn = (cfg.get("cloud_printer") or {}).get("sn")
    serials = dict.fromkeys(([sn] if sn else []) + list(cfg.get("cloud_links_moved") or []))
    return [{"host": p["host"], "name": printer_label(p["name"] or cfg.get("printer_name"))} for p in choices] \
        + [{"host": snapcloud.host_for(s), "name": cloud_label(s)} for s in serials]


def cloud_label(sn):
    """The Spoolman location prefix of the account's U1 with serial `sn`: its own, never the printer name setting
    another U1 shares, and stable (a rename in Snapmaker's app keeps it). Ends in "U1", as Spooler needs; with " T<n>"
    it fits Spoolman's 64 characters."""
    return "Snapmaker %s U1" % sn[-48:]


def cloud_names(cfg, sn, lan):
    """(the Spoolman location prefix the account's U1 `sn` uses now, the one its spools move to once or ""). Until
    they moved (cloud_links_moved) it keeps the printer name setting all cloud U1s shared, unless a LAN U1 (`lan`:
    their prefixes) has that name: then the spools there are that U1's, none moves, and it starts on its own."""
    own, old = cloud_label(sn), printer_label(cfg.get("printer_name"))
    key = lambda text: " ".join(str(text).split()).lower()  # noqa: E731
    if sn in (cfg.get("cloud_links_moved") or []) or key(old) in {key(n) for n in lan}:
        return own, ""
    return old, own


def clean_moved(value):
    """cloud_links_moved as stored: serials (clean_cloud_printer's), at most PRINTERS_MAX; None when not a list."""
    if not isinstance(value, list):
        return None
    out = [sn for sn in value if isinstance(sn, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sn)]
    return list(dict.fromkeys(out))[-PRINTERS_MAX:]


def other_labels(locations, host):
    """The location prefixes of the known printers (printer_locations) other than the one at `host`."""
    return tuple(p["name"] for p in locations if not same_printer(p["host"], host))


def chosen_printer(cfg, choices):
    """The printer last picked when it is still offered, else the first one; None without choices."""
    return next((p for p in choices if same_printer(p["host"], cfg.get("active_printer"))), choices[0] if choices else None)


def setup_purifier(options):
    """The top cover mode the print setup starts from: the one last picked with "Remember these options" on (in both
    modes), else the setting. "auto" is kept as "auto", so Snapmaker's rule is worked out again for each print."""
    last = options.get("purifier_last")
    return last if options.get("remember_print_options") and last in PURIFIER_CHOICES else options["purifier"]


def preset_key(name):
    """A printer preset's name as preset_hosts keys it ("" for none)."""
    return " ".join(name.split())[:200] if isinstance(name, str) else ""


def clean_preset_hosts(value):
    """{printer preset name: {"host", "api_key"}} with valid addresses, the PRINTERS_MAX latest; None when not a dict."""
    if not isinstance(value, dict):
        return None
    out = {}
    for name, entry in value.items():
        name = preset_key(name)
        if not name or not isinstance(entry, dict) or not valid_address(entry.get("host")):
            continue
        key = entry.get("api_key") if isinstance(entry.get("api_key"), str) else ""
        out.pop(name, None)   # written again: the latest
        out[name] = {"host": str(entry["host"]).strip().strip('"')[:200], "api_key": key.strip()[:200]}
    return dict(list(out.items())[-PRINTERS_MAX:])


def clean_cloud_printer(value):
    """A serial, id, name and optional account digest. Only bound choices can connect."""
    if value == {}:
        return {}
    if not isinstance(value, dict) or not isinstance(value.get("sn"), str) \
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value["sn"]):   # an MQTT topic part: no / + # or spaces
        return None
    result = {k: " ".join(value[k].split())[:64] if isinstance(value.get(k), str) else "" for k in ("sn", "id", "name")}
    if "owner" in value:   # old settings have no owner, never turn a broken one into an unbound selection
        if not isinstance(value["owner"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["owner"]):
            return None
        result["owner"] = value["owner"]
    return result


def cloud_target(data):
    """The connection accepted by this window. A display name change leaves the target alone."""
    if data.get("snapmaker_cloud") is not True:
        return None
    pick = clean_cloud_printer(data.get("cloud_printer")) or {}
    return tuple(pick.get(k) for k in ("sn", "id", "owner"))


def automagic_values():
    return {k: v for k, _, _, v, _ in AUTOMATIONS if k != "mode"}


def _valid(kind, value):
    return isinstance(value, bool) if kind == "bool" else value in kind


def private(path, flags):
    """open()'s opener for files holding API keys: readable by this user only (0600), also when the file was there
    already with a wider mode; never through a symlink."""
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    if hasattr(os, "fchmod"):
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            os.close(fd)
            raise
    return fd


class Busy(OSError):
    """A save refused because the lock between OrcaSlicer windows couldn't be had: nothing was written."""


def preflight_options(store):
    """Read the current policy without adopting another window's connection or using a backup."""
    if not getattr(store, "path", None):
        return store.effective()
    try:
        with open(store.path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None if store.raw() else {}
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("multiace_preflight", False), bool):
        return None
    if data.get("multiace_preflight") and any(data.get(k, EXTRA[k]) not in choices for k, choices in EXTRA_CHOICES.items()):
        return None
    return data


class Store:
    """JSON file at `path`, or load() -> text / save(text) callables when no path is available."""

    def __init__(self, path=None, load=None, save=None, log=None):
        self.path, self._load, self._save = path, load, save
        self.log = log or (lambda text: sys.stderr.write(text + "\n"))
        self.lock = threading.RLock()
        self._bad = None   # the damaged file's text, copied to settings.json.bak by the next save
        self.data = self._read()
        self._known = self.data is not None   # read once: an unreadable file later keeps what this one has
        if self.data is None:
            self.data = {}
        self._window_cloud = cloud_target(self.data)

    def _read(self):
        """The stored settings; {} when there are none yet; None when they can't be used now (unreadable, or
        damaged: a damaged file is copied to settings.json.bak and logged, never silently overwritten)."""
        text = None
        try:
            if self.path:
                with open(self.path, encoding="utf-8") as f:
                    text = f.read()
            elif self._load:
                text = self._load()
            else:
                return {}
            data = json.loads(text)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError) as e:
            data, error = None, e
        else:
            error = "not a JSON object"
        if isinstance(data, dict):
            self._bad = None
            return data
        if self.path and text is not None:   # copied by the next save: reading writes nothing (registration runs
            self._bad = text                 # before OrcaSlicer's permissions, and refuses any write)
            self.log("u1control: %s is damaged (%s); a copy is kept when settings are next saved" % (self.path, error))
            prev = self._read_prev()
            if prev is not None:
                self.log("u1control: using the previous settings saved in %s.prev" % self.path)
                return prev
        else:
            self.log("u1control: settings not read (%s)" % (error,))
        return None

    def _read_prev(self):
        """The copy of the last good settings file (settings.json.prev, kept by _write), or None."""
        try:
            with open(self.path + ".prev", encoding="utf-8") as f:
                data = json.loads(f.read())
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _keep_prev(self):
        """Copy the live file to settings.json.prev before a save replaces it, when it is good: a crash that leaves
        the new file empty then still has the saved printers and keys to read."""
        try:
            with open(self.path, encoding="utf-8") as f:
                text = f.read()
            if not isinstance(json.loads(text), dict):
                return
            with open(self.path + ".prev", "w", encoding="utf-8", opener=private) as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
        except (OSError, ValueError):   # no copy this time (none yet, or damaged): the save goes on
            pass

    def _keep_bad(self):
        """The damaged file read last, kept as settings.json.bak before a save replaces it."""
        text, self._bad = self._bad, None
        if text is None:
            return
        bak = self.path + ".bak"
        try:
            with open(bak, "w", encoding="utf-8", opener=private) as f:
                f.write(text)
            self.log("u1control: the damaged %s was kept as %s" % (self.path, bak))
        except OSError as e:   # no copy: the save must not replace the only one (saved printers and API keys)
            self._bad = text
            self.log("u1control: the damaged %s was not kept (%s); not saved" % (self.path, e))
            raise

    def _write(self, data):
        text = json.dumps(data, indent=1, sort_keys=True)
        if self.path:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            # one name per writer: two windows (or threads) saving at once never share a temp file
            tmp = "%s.%d.%d.tmp" % (self.path, os.getpid(), threading.get_ident())
            try:
                with open(tmp, "w", encoding="utf-8", opener=private) as f:
                    f.write(text)
                    f.flush()
                    os.fsync(f.fileno())   # on disk before the rename: a power cut never leaves an empty file
                self._keep_prev()
                locks.replace(tmp, self.path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
        elif self._save:
            self._save(text)
        self.data = data

    def print_options(self, cfg):
        """Recheck a pending preset edit against disk, preserving this window's accepted connection."""
        if not self.path or (cfg.get("external_print_setup") is True and self.raw().get("external_print_setup") is not True):
            return cfg   # a local request to stop edits takes effect even before it has been saved
        saved = Store(self.path, log=self.log)
        if not saved._known or saved._bad is not None:
            return {**cfg, "auto_add_pipeline": False}   # do not authorize an edit from cache or backup
        saved._window_cloud = cloud_target(cfg)
        return saved.effective()

    def cloud_selected(self, expected):
        """Confirm the active target across windows. Never authorize a send from a cached or backup choice."""
        if self.path:
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                return False
        else:
            data = self.raw()
        if not isinstance(data, dict) or data.get("snapmaker_cloud") is not True:
            return False
        target = cloud_target(data)
        return bool(target and target[2] and target == self._window_cloud
                    and target == tuple(expected.get(k) for k in ("sn", "id", "owner")))

    def effective(self):
        with self.lock:
            d = self.data
            mode = d.get("mode") if d.get("mode") in (AUTOMAGIC, EXPERT) else AUTOMAGIC
            out = {**CONNECTION, **EXTRA, "mode": mode}
            for k in out:
                if k in d and k != "mode" and type(d[k]) is type(out[k]):
                    out[k] = d[k]
            for key, _, _, default, kind in AUTOMATIONS:
                if key != "mode":
                    stored = d.get(key, default)
                    out[key] = stored if mode == EXPERT and _valid(kind, stored) else default
            if mode == EXPERT and d.get("print_dialog") == "never":   # the choice before it became on/off
                out["print_dialog"] = False
            for key in EXTRA_RANGES:
                out[key] = in_range(key, d.get(key), EXTRA[key])
            for key, choices in EXTRA_CHOICES.items():
                if out[key] not in choices:
                    out[key] = EXTRA[key]
            if out["ui_theme"] not in UI_THEMES:
                out["ui_theme"] = EXTRA["ui_theme"]
            if out["ui_clock"] not in UI_CLOCKS:
                out["ui_clock"] = EXTRA["ui_clock"]
            if out["camera_fps"] not in CAMERA_FPS:
                out["camera_fps"] = EXTRA["camera_fps"]
            if not valid_refresh(out["spoolman_refresh_s"]):
                out["spoolman_refresh_s"] = EXTRA["spoolman_refresh_s"]
            out["printers"] = clean_printers(out["printers"], log=self.log) or []
            out["ai_control"] = clean_ai_control(out["ai_control"]) or {}
            out["cloud_printer"] = clean_cloud_printer(out["cloud_printer"]) or {}
            if cloud_target(d) != self._window_cloud:
                # A background save merged a different connection from another window. Until the user
                # chooses here, keep sends blocked, including the fallback to a preset's LAN address.
                out.update(snapmaker_cloud=True, cloud_printer={}, snapmaker_gateway=False)
            out["cloud_links_moved"] = clean_moved(out["cloud_links_moved"]) or []
            out["preset_hosts"] = clean_preset_hosts(out["preset_hosts"]) or {}
            return {k: dict(v) if isinstance(v, dict) else v for k, v in out.items()}

    def raw(self):
        with self.lock:
            return dict(self.data)

    @contextlib.contextmanager
    def _write_lock(self):
        with self.lock, (locks.exclusive(self.path + ".lock") if self.path else contextlib.nullcontext(True)) as got:
            if not got:   # another window holds it (only a live, hung one can: the OS frees a dead one's lock)
                self.log("u1control: settings not saved: %s could not be locked against other OrcaSlicer windows"
                         % self.path)
                raise Busy(tr("Settings not saved: another OrcaSlicer window is saving them. Try again."))
            yield

    def matches_agent_route(self, device, route, *, original=None, on_main=None):
        """A different window can change a route between connection and submission."""
        if not self.path and self._load and threading.current_thread() is not threading.main_thread():
            # Host configuration can follow the current preset. Read it on the UI thread, never
            # while holding the settings lock. Without a dispatcher require an explicit URL.
            return on_main is not None and on_main(lambda: self.matches_agent_route(device, route, original=original))
        with self.lock:
            data = self._read() if self.path or self._load else self.data
            routes = data.get("agent_routes", {}) if data is not None and self._bad is None else None
            return isinstance(routes, dict) and (routes[device] == route if device in routes else original not in routes)

    def confirm_agent_route(self, device, route, *, explicit=False, original=None, plain=False):
        """Compare under the settings lock. Only a complete address may replace an earlier proxy choice.

        Both values are digests. Keep these private to the agent, out of effective settings and page edits.
        A plain LAN connection needs no new entry. When replacing a proxy, keep its new port.
        """
        with self._write_lock():
            data = self._read()
            if data is None or self._bad is not None:
                return False
            routes = data.get("agent_routes", {})
            if not isinstance(routes, dict):
                return False
            if device in routes:
                if routes[device] == route:
                    return True
                if not explicit:
                    return False
            elif not explicit and original in routes:
                return False
            elif plain:
                return True
            elif len(routes) >= 256:   # never evict an existing choice to make room for an ambiguous one
                return False
            self._write({**data, "agent_routes": {**routes, device: route}})
            return True

    def update(self, changes):
        """Validate and persist {key: value}; unknown or invalid keys are ignored. Returns effective()."""
        with self._write_lock():
            # what another window saved meanwhile is kept (it can't save between this read and write: the lock);
            # a file that can't be used now keeps what this one has
            stored = self._read()
            if stored is not None:   # readable again (another window repaired it): no damaged copy to keep
                self.data, self._known, self._bad = stored, True, None
            elif self.path and self._bad is None and not self._known:   # there but unreadable (not damaged): never replaced by a save
                raise Busy(tr("Settings not saved: %s can't be read. Check its permissions and try again.") % self.path)
            data = dict(self.data)
            kinds = {k: kind for k, _, _, _, kind in AUTOMATIONS}
            for key, value in (changes or {}).items():
                if key in kinds:
                    if _valid(kinds[key], value):
                        data[key] = value
                elif key in EXTRA_CHOICES:
                    if value in EXTRA_CHOICES[key]:
                        data[key] = value
                elif key in EXTRA_RANGES:
                    if in_range(key, value) is not None:
                        data[key] = in_range(key, value)
                elif key == "ui_language":
                    if value in UI_LANGUAGES:
                        data[key] = value
                elif key == "ui_theme":
                    if value in UI_THEMES:
                        data[key] = value
                elif key == "ui_clock":
                    if value in UI_CLOCKS:
                        data[key] = value
                elif key == "camera_fps":
                    if type(value) is int and value in CAMERA_FPS:
                        data[key] = value
                elif key == "spoolman_refresh_s":
                    if valid_refresh(value):
                        data[key] = value
                elif key == "printers":
                    clean = clean_printers(value, log=self.log)
                    if clean is not None:
                        old = data.get("printers") or []
                        for i, p in enumerate(clean):   # "••••": the page was shown a masked key, keep the stored one
                            if p["api_key"] == "••••":
                                was = next((o for o in old if same_printer(o.get("host"), p["host"])), None)
                                if was is None and len(old) == len(clean) and all(
                                        same_printer(o.get("host"), q["host"]) for j, (o, q) in enumerate(zip(old, clean)) if j != i):
                                    was = old[i]   # only this row changed: its address edited in place
                                p["api_key"] = (was or {}).get("api_key", "")
                        data[key] = clean
                        gone = {printer_key(o.get("host")) for o in old if isinstance(o, dict)} - \
                            {printer_key(p["host"]) for p in clean}
                        if gone and isinstance(data.get("ai_control"), dict):   # a deleted printer's AI level goes too
                            data["ai_control"] = {k: v for k, v in data["ai_control"].items() if printer_key(k) not in gone}
                elif key == "ai_control":
                    clean = clean_ai_control(value)
                    if clean is not None:
                        data[key] = clean
                elif key == "cloud_printer":
                    clean = clean_cloud_printer(value)
                    if clean is not None:
                        data[key] = clean
                elif key == "cloud_links_moved":   # only grows: another window's serial is never dropped
                    clean = clean_moved(value)
                    if clean is not None:
                        data[key] = clean_moved((clean_moved(data.get(key)) or []) + clean)
                elif key == "preset_hosts":   # merged: another window's presets are never dropped
                    clean = clean_preset_hosts(value)
                    if clean is not None:
                        data[key] = clean_preset_hosts({**(clean_preset_hosts(data.get(key)) or {}), **clean})
                elif key == "dashboard":
                    clean = clean_dashboard(value)
                    if clean is not None:
                        data[key] = clean
                elif key in CONNECTION or key in EXTRA:
                    default = {**CONNECTION, **EXTRA}[key]
                    if type(value) is type(default):
                        data[key] = printer_label(value) if key == "printer_name" else value
            if data != self.data:
                if self.path:
                    self._keep_bad()   # the damaged file, before this save replaces it
                self._write(data)
            if changes and (type(changes.get("snapmaker_cloud")) is bool
                            or ("cloud_printer" in changes and clean_cloud_printer(changes["cloud_printer"]) is not None)):
                self._window_cloud = cloud_target(data)
            return self.effective()


# ---------------------------------------------------------------------- Orca ConfigOptionStrings

def printer_label(name):
    """Spoolman location prefix. Spooler binds a "<name> T<n>" location only when the name is its own
    printer label/model or ends in "U1", so keep that suffix: "Bob" -> "Bob U1"."""
    name = " ".join(str(name or "").split())[:56] or CONNECTION["printer_name"]
    return name if name.upper().endswith("U1") else name + " U1"


def serialize_strings(values):
    """Orca's ";"-separated string list: an entry with a space, ";", quote or backslash is quoted."""
    out = []
    for v in values:
        v = str(v)
        if (len(values) == 1 and not v) or any(c in v for c in ' ;\t\\"\r\n'):
            v = '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'
        out.append(v)
    return ";".join(out)


def parse_strings(value):
    """Inverse of serialize_strings; also accepts a list (what the host may hand back)."""
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    text, out, cur, quoted, i = str(value or ""), [], [], False, 0
    if not text.strip():
        return []
    while i < len(text):
        c = text[i]
        if quoted and c == "\\" and i + 1 < len(text):
            i += 1
            cur.append({"n": "\n", "r": "\r"}.get(text[i], text[i]))
        elif c == '"':
            quoted = not quoted
        elif c == ";" and not quoted:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def with_pipeline(value, name=PIPELINE_NAME):
    """New slicing_pipeline_plugin value with `name` added, or None when it is already there."""
    entries = parse_strings(value)
    if name in entries:
        return None
    return serialize_strings([e for e in entries if e] + [name])
