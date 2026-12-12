"""OrcaSlicer glue: U1 Control tab, U1 print setup (slicing pipeline), the u1control printer agent and helper scripts."""

import base64
import hashlib
import json
import os
import pkgutil
import queue
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import weakref

import orca

import agent
import discover
import bridge
import pagehost
import extended as ext
import gcode
import guide
import i18n
import locks
import mesh
import moonraker
import multiace_preflight
import peers
import requirements
import copies
import settings
import cloudlink
import snapcloud
import snapid
import spoolman as sm
import spooler_bridge
import preview
import u1
import usage
import filmatch
import fleet
import mcp_ops
import projectsync
import trays
import wizard
from filmatch import override_name, pick_filament_preset  # noqa: F401  (shared with Spooler and Kobra Control)
from i18n import tr
from moonraker import Moonraker, PrinterError, UploadCancelled, permission_origin
from service import Service, Target

VERSION = "0.0.0-dev"

_service = None
_service_lock = threading.Lock()
_mcp = None   # mcp_ops.Ops once OrcaSlicer 2.6+ took U1 Control's operations for its MCP server
_link = None             # peers.SpoolerLink while the plugin is loaded (U1ControlPage.on_load .. on_unload)
LEDGER_FILE = "usage_ledger.json"
SPOOL_CACHE_FILE = "spool_cache.json"
MAX_ORIGINS = 16   # printers and Spoolman addresses remembered for the load-time network permission
_store = None
_store_lock = threading.Lock()
_page_ref = lambda: None   # the U1 Control tab once loaded (weakref)
_pipeline_done = set()   # process presets U1 print setup was already offered for this session
_host_done = set()       # printer presets given U1 Control's address (or told how) this session
_presets_lock = threading.Lock()   # preset edits (begin_update/commit) run one at a time, off the UI thread
_queue_on_main = None    # OrcaSlicer's queue_on_main, once it hands it to the printer agent
UI_WAIT = 5.0            # seconds a script's worker thread waits for the UI thread to read the presets
SETUP_TIMEOUT = 15 * 60  # seconds the print setup window may stay open before the send is abandoned


if __package__:   # the built wheel
    # Imported with the package, not on first use: OrcaSlicer imports the package outside the plugin's audit scope,
    # but a module first imported later (from get_icon) writes its bytecode cache inside it, and that write is an
    # audited "open" on a descriptor, with no path, shown to the user as a permission prompt without a target.
    from . import _assets  # noqa: E402


def _asset(name):
    """Packaged: the icon from _assets, the page and the wizard's toolhead art (.webp, bytes) next to the modules
    (pkgutil reads them from a folder or a zip alike). During development: from src/u1control/ui."""
    if __package__:
        if name == "icon.png":
            return _assets.ICON_PNG
        data = pkgutil.get_data(__package__, name)
        if data is None:
            raise FileNotFoundError("%s is missing from the u1control package" % name)
        return data if name.endswith(".webp") else data.decode("utf-8")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", name)
    if name.endswith((".png", ".webp")):
        with open(path, "rb") as f:
            return f.read()
    with open(path, encoding="utf-8", newline="") as f:   # as stored: a CRLF checkout keeps the hash the shell expects
        return f.read()


# The page is a small shell (app.html): its loader asks for the app's script and styles in parts ({"type": "__asset",
# id, name, part}), since OrcaSlicer shows a page with SetPage and WebView2 caps that at about 2 MB. Only these names.
ASSETS = ("app.js", "app.css")
ASSET_PART = 256 * 1024   # characters of text per reply
_asset_parts = {}         # name -> (text, sha256 of its UTF-8 bytes)


def asset_reply(data):
    """The reply to the shell's {"type": "__asset", id, name, part}, or None for any other message. Never a path from
    the page: only the names in ASSETS, read from the package once. Needs no UI thread (the Device tab's page asks on a
    bridge thread)."""
    if not isinstance(data, dict) or data.get("type") != "__asset":
        return None
    name, part = data.get("name"), data.get("part")
    try:
        if not isinstance(name, str) or name not in ASSETS:
            raise ValueError("unknown page asset")
        kept = _asset_parts.get(name)
        if kept is None:
            text = _asset(name)
            kept = _asset_parts[name] = (text, hashlib.sha256(text.encode("utf-8")).hexdigest())
        text, digest = kept
        parts = max(1, -(-len(text) // ASSET_PART))
        if type(part) is not int or not 0 <= part < parts:
            raise ValueError("no such part of %s" % name)
        return {"type": "reply", "id": data.get("id"),
                "result": {"text": text[part * ASSET_PART:(part + 1) * ASSET_PART], "parts": parts, "sha256": digest}}
    except Exception as e:   # the shell shows its error with this reason
        return {"type": "reply", "id": data.get("id"), "error": str(e)}


_host_lang = None   # OrcaSlicer's UI language as last read


# ---------------------------------------------------------------------- the page in OrcaSlicer's Device tab
# With printer agents off the Device tab shows the printer preset's host URL. With several U1s Automagic points the
# preset at the print bridge, which then serves this page there too (bridge.py, pagehost.py). Its messages run on a
# bridge thread, never OrcaSlicer's UI thread, so no host call is made for them: what OrcaSlicer was last asked on the
# UI thread is used (ui_read), and what can only be done there says it works in the U1 Control tab (TabOnly).

_device = threading.local()   # .page: this thread handles a message of the page in the Device tab
_ui_reads = {}                # name -> (value,) or the exception, as last read on the UI thread
_device_html = {}             # the Device tab's page, built once per language, theme and clock


class TabOnly(Exception):
    """Needs OrcaSlicer's UI thread, asked by the page in the Device tab."""

    def __init__(self):
        super().__init__(tr("Works only in the U1 Control tab."))


def in_device():
    return getattr(_device, "page", False)


def ui_read(name, fn, fallback):
    """fn(), remembered; on a Device tab message's thread the value last read instead (fallback() before any)."""
    if not in_device():
        try:
            value = fn()
        except Exception as e:
            _ui_reads[name] = e
            raise
        _ui_reads[name] = (value,)
        return value
    kept = _ui_reads.get(name)
    if kept is None:
        return fallback()
    if isinstance(kept, Exception):
        raise type(kept)(*kept.args)
    return kept[0]


def device_page():
    """Bridge thread: the U1 Control page for OrcaSlicer's Device tab (GET / on the bridge)."""
    cfg = get_store(None).effective()
    key = (cfg["ui_language"], cfg["ui_theme"], cfg["ui_clock"], _host_lang)
    html = _device_html.get(key)
    if html is None:
        was, _device.page = in_device(), True   # off OrcaSlicer's UI thread: its language as last read there
        try:
            html = page_html("app", language=key[0], theme=key[1], clock=key[2])
        finally:
            _device.page = was
        _device_html.clear()   # two requests at once build it twice at worst; each returns its own
        _device_html[key] = html
    return html


def device_message(data):
    """Bridge thread: a message of the page in the Device tab, handled as the tab's own (U1ControlPage.handle)."""
    reply = asset_reply(data)
    if reply is not None:   # the page shell's parts need no tab
        to_pages(reply)
        return
    page = _page_ref()
    if page is not None:
        page.handle(data, browser=True)
    elif isinstance(data, dict) and data.get("id") is not None:   # unloading: the page is not left waiting
        to_pages({"type": "reply", "id": data["id"], "error": str(TabOnly())})


def to_pages(message, tab=None):
    """A reply to the page in the Device tab reaches only that page; anything else goes to it and to the tab (tab: its
    post_message)."""
    running = _bridge
    pages = running.pages if running is not None else None
    if pages is not None and pages.channel.push(message):
        return
    rid = message.get("id") if message.get("type") == "reply" else None
    if isinstance(rid, str) and rid.startswith(pagehost.REPLY_PREFIX):   # the bridge stopped: that page is gone
        return
    if tab is not None:
        tab(message)


def _host_language():
    """OrcaSlicer's UI language (`orca.host.app_language()`, e.g. "pt_BR"), or None when the host doesn't offer it.
    The page maps it to a language it has and falls back to the browser's; an explicit choice on the page wins.
    The last answer is kept for the threads where OrcaSlicer doesn't give one (it only changes with a restart)."""
    global _host_lang
    if in_device():
        return _host_lang
    try:
        attr = orca.host.app_language
        lang = attr() if callable(attr) else attr
    except Exception:
        return _host_lang
    if isinstance(lang, str) and lang:
        _host_lang = lang
    return _host_lang


def use_language(cap=None):
    """Python's own texts (errors, notices, the agent's progress in OrcaSlicer's Print dialog) follow the page: the
    language chosen in Settings, else OrcaSlicer's, else English. Never raises.
    cap: the capability asking, when it reads the settings anyway; without one only settings already loaded count,
    so asking for the language never decides where the settings are kept (get_store)."""
    choice = "auto"
    try:
        store = get_store(cap) if cap is not None else _store
        if store is not None:
            choice = store.effective()["ui_language"]
    except Exception as e:
        log("language: settings not readable (%s)" % e)
    i18n.use(i18n.resolve(choice, _host_language()))


def page_html(mode, data=None, language="auto", theme="auto", clock="auto"):
    """The one compiled Vue page (ui/ -> src/u1control/ui/app.html) with its boot payload: the tab ("app") or the
    U1 print setup window ("setup", with the job data). `language`/`theme`: the user's explicit choice, "auto" otherwise."""
    boot = {"mode": mode, "version": VERSION, "lang": _host_language(),
            "pref": language if language in settings.UI_LANGUAGES else "auto",
            "theme": theme if theme in settings.UI_THEMES else "auto",
            "clock": clock if clock in settings.UI_CLOCKS else "auto"}
    if data is not None:
        boot["data"] = data
    return _asset("app.html").replace("__BOOT__", json_for_html(boot), 1)


def printer_note(note):
    """What clean_printers changed in the typed printer list, in words."""
    if note[0] == "renamed":
        return tr("Saved as %s: another printer already uses the name %s") % (note[2], note[1])
    return tr("%s wasn't added: that address is already in the list") % note[1]


PRINTER_EDIT_ERRORS = {   # settings.edit_printer's codes (and a bad address on Add), in words
    "unknown": lambda: tr("That printer is no longer in the list. Reopen Settings and try again"),
    "address": lambda: tr("Type the printer's IP address or network name"),
    "address_taken": lambda: tr("Another saved printer already has that address"),
    "name_taken": lambda: tr("Another saved printer already has that name"),
}


def log(msg):
    # stderr: OrcaSlicer tees sys.stderr (not stdout) into <data dir>/log/python_*.log (PythonInterpreter.cpp,
    # install_python_stderr_redirect). Logging must never raise: a Windows console (cp1252) cannot encode "\u2192".
    line = "[u1control] " + str(msg)
    try:
        print(line, file=sys.stderr, flush=True)
    except UnicodeEncodeError:
        enc = getattr(sys.stderr, "encoding", None) or "ascii"
        print(line.encode(enc, "replace").decode(enc), file=sys.stderr, flush=True)


_storage_dir = None


def _storage():
    """The plugin's storage folder ("" when unknown).

    OrcaSlicer 2.5 only answers plugin.storage() inside a plugin callback (load, tab hooks); from a page message
    or a worker thread it raises "plugin.storage() must be called from a plugin callback". The first answer is
    kept, so later calls from anywhere get the same folder.
    """
    global _storage_dir
    if _storage_dir:
        return _storage_dir
    try:
        _storage_dir = orca.host.plugin.storage() or None
    except Exception as e:   # register_capabilities asks before 2.5.3 answers: said once
        if str(e) not in _logged_once:
            _logged_once.add(str(e))
            log("no storage folder (%s)" % e)
    return _storage_dir or ""


def _package_storage():
    """The storage folder worked out from this package's path, for register_capabilities: OrcaSlicer 2.5.3 answers
    plugin.storage() only once the plugin callbacks run. <data>/orca_plugins/<root> keeps its data in
    <data>/orca_plugins/plugin_data/<root> (PluginManager::get_storage_dir), <root> being the folder with
    .install_state.json. "" when not found. A new install's folder may not be made yet: it still counts, so the guide
    and the mesh start (nothing is written before request_permissions)."""
    here = os.path.dirname(os.path.abspath(__file__))
    while not os.path.isfile(os.path.join(here, ".install_state.json")):
        here, below = os.path.dirname(here), here
        if here == below:
            return ""
    data = peers.data_root(here)
    plugins = os.path.join(data, "orca_plugins")
    return os.path.join(plugins, "plugin_data", os.path.relpath(here, plugins)) if data else ""


def load_settings(cap):
    """The saved settings at load, read only and kept nowhere: nothing is written before request_permissions."""
    folder = _storage() or _package_storage()
    if folder:
        return settings.Store(os.path.join(folder, "settings.json"), log=log).effective()
    return settings.Store(load=lambda: json.dumps(_cap_config(cap).get("u1_settings") or {}), log=log).effective()


def _storage_or_raise():
    folder = _storage()
    if not folder:
        raise RuntimeError(tr("no storage folder"))
    return folder


def offer_mcp():
    """OrcaSlicer 2.6+: offer U1 Control's operations to its MCP server (mcp_ops.py). Earlier versions have no
    register_operation, and nothing changes there."""
    global _mcp
    if not hasattr(orca, "register_operation"):
        return
    ops = mcp_ops.Ops(mcp_printers, lambda: get_store(None).effective(), log, _mcp_notify,
                      lambda: [mcp_ops.download_folder(), slicer_temp_root()], mcp_mapping)
    if mcp_ops.register(orca.register_operation, ops, log):
        _mcp = ops


def _mcp_notify(message):
    svc = _service
    if svc is not None:
        svc.publish(message)


def mcp_printers():
    """The U1s an AI assistant may name: the saved ones and, first, the default one (the fixed address, else the
    preset's as the UI thread last read it: an MCP call's thread never reads the presets)."""
    cfg = get_store(None).effective()
    host, key = clean(cfg.get("host")), clean(cfg.get("api_key"))
    kept = _ui_reads.get("address")
    if not host and isinstance(kept, tuple):
        host, key = kept[0]
    choices = settings.printer_choices(cfg, host, key) or ([{"name": "", "host": host, "api_key": key}] if host else [])
    active = settings.chosen_printer(cfg, choices)
    label = settings.printer_label(clean(cfg.get("printer_name")))
    return [{"name": p["name"] or label, "host": p["host"], "api_key": p["api_key"], "in_use": p is active}
            for p in choices]


def mcp_mapping(view, host):
    """Each loaded toolhead's filament preset (the toolhead cards' match), with the tab's spool links when the tab
    shows this printer."""
    svc = _service
    same = svc is not None and svc.target is not None and settings.same_printer(svc.target.host, host)
    return preset_matches(view, bound_spool_lookup(svc) if same else None, migrated_overrides(get_store(None)))


def ai_state(cfg):
    """Settings > AI assistants: whether OrcaSlicer offers its MCP server, and each printer's AI control."""
    try:
        printers = mcp_printers()
    except Exception as e:
        log("AI control: printers not read (%r)" % e)
        printers = []
    return {"available": _mcp is not None,
            "printers": [{"name": p["name"], "address": p["host"], "level": mcp_ops.level_of(cfg, p["host"])}
                         for p in printers]}


def service(publish=None):
    global _service
    with _service_lock:
        if _service is None:
            folder = _storage()
            _service = Service(publish or (lambda m: None), log,
                               ledger_path=os.path.join(folder, LEDGER_FILE) if folder else None,
                               spool_cache_path=os.path.join(folder, SPOOL_CACHE_FILE) if folder else None)
            if not folder:
                log("the print ledger stays in memory: pending prints won't survive a restart")
            _service.on_moved = _cloud_links_moved
        elif publish is not None:
            _service.publish = publish
        _service.peers = _link
        return _service


def _cloud_links_moved(sn):
    """Service.on_moved: that cloud U1's spools left the shared printer name; never again (settings only add it)."""
    try:
        get_store(None).update({"cloud_links_moved": [sn]})
    except Exception as e:   # another window holds the settings, or they can't be saved: tried again next time
        log("Spoolman locations moved, not remembered (%s)" % e)


def start_link():
    """Say that U1 Control runs, and look for Spooler, through files in Orca's data folder (peers.py)."""
    global _link
    with _service_lock:
        if _link is not None:
            return _link
        root = peers.data_root(_storage())
        if not root:
            log("no OrcaSlicer data folder found; Spooler's stock can't be shown here")
            return None
        _link = peers.SpoolerLink(root, VERSION, log)
        _link.presence.mesh = _mesh   # the presence file through the mesh (one window writes it), and its beat
        _link.presence.on_beat = _mesh_beat
        _link.presence.start()
        if _service is not None:
            _service.peers = _link
        return _link


def stop_link():
    global _link
    with _service_lock:
        link, _link = _link, None
        if _service is not None:
            _service.peers = None
    if link is not None:
        link.presence.stop()


def publish_locations(cfg, link=None):
    """Spooler's map from printer address to Spoolman location prefix (presence "locations", docs/spooler-contract.md):
    every printer U1 Control knows, from the settings and the selected preset only. Call when either changes."""
    link = link or _link
    if link is None:
        return
    was = in_device()
    _device.page = was or threading.current_thread() is not threading.main_thread()   # a worker: the preset as
    try:                                                                                # the UI thread last read it
        default = clean(cfg.get("host")) or preset_address()[0]
    except Exception:   # no U1 preset or no address: only the saved printers
        default = ""
    finally:
        _device.page = was
    link.presence.locations = settings.printer_locations(cfg, default)


def get_store(cap):
    """The shared settings store. The file lives in the plugin's storage folder; without one
    (cloud plugin, nobody signed in) it falls back to `cap`'s config."""
    global _store
    with _store_lock:
        if _store is None:
            try:
                _store = settings.Store(os.path.join(_storage_or_raise(), "settings.json"), log=log)
            except Exception as e:
                log("settings: no storage folder (%s); using the plugin config" % e)
                _store = settings.Store(load=lambda: json.dumps(_cap_config(cap).get("u1_settings") or {}),
                                        save=lambda text: cap.save_config(
                                            json.dumps({**_cap_config(cap), "u1_settings": json.loads(text)})), log=log)
        return _store


def _cap_config(cap):
    try:
        data = json.loads(cap.get_config())
    except (ValueError, TypeError, AttributeError):   # orca.base (register_capabilities) has no get_config
        return {}
    return data if isinstance(data, dict) else {}


def clean(value):
    return value.strip().strip('"') if isinstance(value, str) else ""


def is_u1_name(*values):
    return any(re.search(r"snapmaker[ _-]*u1|\bu1\b", clean(v), re.I) for v in values if v)


def selected_u1_preset(bundle):
    """The selected printer preset when it is a Snapmaker U1, else None."""
    preset = bundle.current_printer_preset()
    return preset if is_u1_name(preset.config_value("printer_model"), preset.name, preset.config_value("inherits")) else None


def preset_value(bundle, preset, key):
    """A printer preset's own value, else the bundle's full config value."""
    return clean(preset.config_value(key)) or clean(bundle.full_config_value(key))


def preset_address():
    """(print_host, printhost_apikey) of the selected U1 printer preset. Raises ValueError (shown to the user)."""
    return ui_read("address", _preset_address, _no_u1)


def _no_u1():
    raise ValueError(tr("Select a Snapmaker U1 printer, or set \"host\" in U1 Control's plugin config."))


def _preset_address():
    bundle = orca.host.preset_bundle()
    preset = selected_u1_preset(bundle)
    if preset is None:
        raise ValueError(tr("Select a Snapmaker U1 printer, or set \"host\" in U1 Control's plugin config."))
    host, key = direct_address(preset_value(bundle, preset, "print_host"), preset_value(bundle, preset, "printhost_apikey"),
                               preset.name)
    if not host:
        raise ValueError(tr("The selected U1 has no address: click the Wi-Fi icon next to the printer and enter its IP."))
    return host, key


def run_off_thread(fn, timeout=20):
    """Run fn on a plugin worker thread and wait, so network I/O never blocks OrcaSlicer's UI or slicing threads."""
    box = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as e:  # handed back to the caller
            box["error"] = e

    t = threading.Thread(target=target, name="u1control-io", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise PrinterError(tr("the U1 did not answer in %d s") % timeout)
    if "error" in box:
        raise box["error"]
    return box.get("value")


class Later:
    """fn() started now on a plugin worker thread; result() waits for it and returns its value or raises its
    error. Lets the print setup ask the U1 several things at once while it reads the G-code."""

    def __init__(self, fn, name="u1control-io"):
        self._box, self._done = {}, threading.Event()

        def run():
            try:
                self._box["value"] = fn()
            except BaseException as e:   # handed back to whoever waits
                self._box["error"] = e
            finally:
                self._done.set()
        threading.Thread(target=run, name=name, daemon=True).start()

    def result(self, timeout=20):
        if not self._done.wait(timeout):
            raise PrinterError(tr("the U1 did not answer in %d s") % timeout)
        if "error" in self._box:
            raise self._box["error"]
        return self._box.get("value")


def json_for_html(data):
    """JSON safe inside a <script> block: no literal <, > or & can end it or open a tag."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# ====================================================================== U1 Control tab

# What the page in the Device tab can't do: write the project's presets, and change the saved printers (Automagic
# points the presets at them, and with fewer than two the bridge serving that page stops).
BROWSER_REFUSED = ("sync_project", "printers", "printer_edit", "discover_add", "open_wizard", "ai_control",
                   "cloud_sign_in", "cloud_send_code")   # the password only from OrcaSlicer's own tab   # discover_add: OrcaSlicer's dialog


class U1ControlPage(orca.pages.PagesPluginCapabilityBase):
    def get_name(self):
        return "U1 Control"

    def get_icon(self):
        png = _asset("icon.png")
        try:   # never tempfile.gettempdir(): its probe writes are refused before permissions (see _temp_base)
            folders = [_storage_or_raise(), _temp_base()]
        except Exception as e:
            log("icon: no storage folder (%s); using the temp folder" % e)
            folders = [_temp_base()]
        for folder in folders:
            # A different base name from the old u1control.svg: OrcaSlicer strips the extension and tries <name>.svg
            # before <name>.png, so a leftover SVG of the same name would win.
            path = os.path.join(folder, "u1control-icon.png")
            try:
                try:
                    with open(path, "rb") as f:
                        same = f.read() == png
                except OSError:
                    same = False
                if not same:   # a new file put in place: never written through a link planted at that name
                    tmp = "%s.%s.tmp" % (path, os.urandom(6).hex())
                    try:
                        with open(tmp, "xb") as f:
                            f.write(png)
                        locks.replace(tmp, path)
                    finally:
                        if os.path.lexists(tmp):
                            os.remove(tmp)
                return path
            except OSError as e:
                log("icon: can't write %s (%s)" % (path, e))
        return ""

    def get_default_config(self):
        return {}

    def get_ui(self):
        use_language(self)
        _remember_reads()   # UI thread: for the page in the Device tab, which can't read them
        cfg = self._config()
        return page_html("app", language=cfg["ui_language"], theme=cfg["ui_theme"], clock=cfg["ui_clock"])

    def _settings(self):
        return get_store(self)

    def _config(self):
        return self._settings().effective()

    @staticmethod
    def _choices(cfg):
        """(the default printer's host and key, the printers to choose from: [] without saved printers)."""
        host, key = clean(cfg.get("host")), clean(cfg.get("api_key"))
        if not host:
            try:
                host, key = preset_address()
            except ValueError:
                if not cfg["printers"]:   # saved printers: the active one is used without a U1 preset
                    raise
        return host, key, settings.printer_choices(cfg, host, key)

    def _target(self):
        cfg = self._config()
        name, serial, moved_to = cfg.get("printer_name"), "", ""
        if cfg["snapmaker_cloud"]:   # the account's U1 (cloudlink), else Snapmaker Orca's, read-only; never the LAN
            host, key, known, host_known = snapcloud.HOST, cloud_use(cfg), [], snapcloud.HOST
            serial = cfg["cloud_printer"].get("sn", "") if key else ""   # its jobs and spool links are its own
            if serial:   # its own Spoolman location (moved to once); the LAN U1s' spools are never its own
                known, host_known = lan_locations(cfg), snapcloud.host_for(serial)
                name, moved_to = settings.cloud_names(cfg, serial, [p["name"] for p in known])
                if not moved_to and serial not in cfg["cloud_links_moved"]:   # a LAN U1 has the shared name: kept
                    _cloud_links_moved(serial)   # so prints and later starts use its own name too, whatever preset
                known = known + settings.printer_locations({**cfg, "printers": []})   # other cloud U1s
        else:
            host, key, choices = self._choices(cfg)
            known = settings.printer_locations(cfg, host)
            picked = settings.chosen_printer(cfg, choices)
            if picked:
                host, key, name = picked["host"], picked["api_key"], picked["name"] or name
            host_known = host
        return Target(host, key, settings.printer_label(clean(name)), clean(cfg.get("spoolman_url")),
                      bool(cfg["spoolman_auto"]), bool(cfg["spoolman_report_usage"]), bool(cfg["spoolman_write_printer"]),
                      settings.other_labels(known, host_known), serial, moved_to,
                      spoolman_mirror_location=bool(cfg["spoolman_mirror_location"]))

    def _post(self, message):
        to_pages(message, self.post_message)

    def on_message(self, data):
        self.handle(data)

    def handle(self, data, browser=False):
        """A page message: the tab's (UI thread), or with browser=True the Device tab page's (a bridge thread: host
        reads give what the UI thread last read, ui_read; what needs OrcaSlicer itself raises TabOnly)."""
        if not isinstance(data, dict):
            return
        reply = asset_reply(data)
        if reply is not None:
            self._post(reply)
            return
        _device.page = browser
        try:
            self._handle(data, browser)
        finally:
            _device.page = False

    def _handle(self, data, browser):
        kind = data.get("type")
        svc = service(self._post)
        try:
            if browser and kind in BROWSER_REFUSED:
                if kind == "sync_project" and data.get("auto"):   # RFID auto-sync: the tab does it
                    return
                raise TabOnly()
            if kind == "hello":
                use_language(self)
                self._post_held()   # the banner after the tab opens, a background search's held moves too
                problem = bridge_problem() if bridge_wanted(self._config()) else ""
                if problem:   # said here, not later as OrcaSlicer's curl error on port 8766
                    self._post({"type": "notice", "text": problem})
                try:
                    self._select(svc)
                except Exception as e:   # no U1 selected (or no address): the page disables every printer control
                    # Settings still needs the config: its form (and Save) stays off without it, and that is where
                    # the empty state sends the user to enter the printer address.
                    self._post(self._config_message())
                    self._post({"type": "reply", "id": data.get("id"), "error": str(e), "no_target": True})
                    return
                self._post({"type": "spools_cached", **svc.cached_spools()})   # before the printer answers
                svc.touch(camera=False)
                svc.set_camera_fps(self._config()["camera_fps"])
                svc.submit(data.get("id"), "connect", {})
                self._post(self._config_message())
                if _mcp is not None:   # Settings > AI assistants: the calls so far this session
                    self._post({"type": "ai_activity", "items": _mcp.items()})
                if not browser:
                    self._auto_pipeline()
            elif kind == "open_url":   # a link of the page, in the system browser (OrcaSlicer would load it in the tab)
                self._post({"type": "reply", "id": data.get("id"), "result": {"opened": open_url(data.get("url"))}})
            elif kind in CLOUD_MESSAGES:   # Settings > Snapmaker Cloud: account, printers, the chip's state
                self._cloud(kind, data)
            elif kind == "lease":
                svc.touch(camera=data.get("camera"), screen=data.get("screen"), stock=data.get("stock") is True)
            elif kind == "frame_ack":
                svc.ack_frame()
            elif kind == "cmd":
                svc.touch()
                gen = data.get("gen")
                svc.submit(data.get("id"), data.get("cmd"), data.get("args") or {},
                           gen if isinstance(gen, int) and not isinstance(gen, bool) else None)
            elif kind == "sync_project":
                rid = data.get("id")

                def say(text, done=0, problems=0, tone="error"):
                    # The header button asks with an id and waits for this answer (busy state, tone); the RFID
                    # auto-sync posts without one and gets a notice.
                    if rid is None:
                        self._post({"type": "notice", "text": text})
                    else:
                        self._post({"type": "reply", "id": rid,
                                           "result": {"text": text, "done": done, "problems": problems, "tone": tone}})
                view = svc.last_view
                if data.get("auto") and spooler_keeping_slots():
                    say(tr("Spooler is keeping slots synced"), tone="info")
                elif not view:
                    say(tr("No printer status yet; try again in a moment."), problems=1)
                else:
                    overrides = migrated_overrides(self._settings())

                    def job():
                        try:
                            done, problems = sync_project(view["heads"], view["rfid"], overrides, bound=bound_spool_lookup(svc),
                                                           **ace_arg(view))
                            text, tone = sync_result(done, problems)
                            say(text, len(done), len(problems), tone)
                        except Exception as e:
                            log("project sync failed: %r" % e)
                            say(tr("Couldn't update the project filaments"), problems=1)
                    if not self._background(job):
                        say(tr("Another preset update is running; try again in a moment."), problems=1)
            elif kind in ("preset_matches", "preset_pick"):   # toolhead cards: each head's preset, why, and Change
                if browser and _queue_on_main is None:   # the presets are read on the UI thread: no way there
                    raise TabOnly()
                rid, view, store = data.get("id"), svc.last_view, self._settings()

                def matches_job():
                    try:
                        overrides = migrated_overrides(store)
                        if kind == "preset_pick":
                            name = data.get("name")
                            pick_preset(view, bound_spool_lookup(svc), data.get("head"), name if name is None else str(name), overrides)
                        result = {"matches": preset_matches(view, bound_spool_lookup(svc), overrides)}
                        self._post({"type": "reply", "id": rid, "result": result})
                    except Exception as e:
                        self._post({"type": "reply", "id": rid, "error": str(e)})
                threading.Thread(target=matches_job, name="u1control-matches", daemon=True).start()
            elif kind == "requirements":   # Settings > Requirements; recheck: its "Check again" (also looks for Spooler again)
                recheck = bool(data.get("recheck"))
                self._post({"type": "requirements", "items": requirements_state(svc, self._config(), recheck),
                            "copies": [tr(COPY_TEXT) % c for c in other_copies()]})
                if recheck:   # the Spooler hints elsewhere on the page read the config message
                    self._post(self._config_message())
            elif kind == "open_wizard":   # Settings > General: the setup guide again (a window of OrcaSlicer's)
                self._post({"type": "reply", "id": data.get("id"), "result": {"opened": open_guide()}})
            elif kind == "ui_language":   # the page's language choice; nothing else is touched
                self._settings().update({"ui_language": data.get("value")})
                use_language(self)
                self._post(self._config_message())   # its texts from here (Snapmaker Cloud, multiACE) in the new language
            elif kind == "ui_theme":      # the page's light/dark choice; nothing else is touched
                self._settings().update({"ui_theme": data.get("value")})
            elif kind == "ui_clock":      # the page's 24-hour or 12-hour clock; nothing else is touched
                self._settings().update({"ui_clock": data.get("value")})
            elif kind == "camera_fps":    # the camera card's frame rate; an invalid value keeps the stored one
                svc.set_camera_fps(self._settings().update({"camera_fps": data.get("value")})["camera_fps"])
            elif kind == "dashboard":   # the Dashboard's layouts, saved by the page; an invalid value keeps the stored one
                self._settings().update({"dashboard": data.get("value")})
            elif kind == "spoolman_refresh":   # Settings: how often the page re-reads Spoolman; invalid keeps the stored one
                self._settings().update({"spoolman_refresh_s": data.get("value")})
                self._post(self._config_message())
            elif kind == "ai_control":   # Settings > AI assistants: what an AI assistant may do with one printer
                store = self._settings()
                levels = store.effective()["ai_control"]
                if data.get("value") not in settings.AI_LEVELS or not settings.printer_key(data.get("host")):
                    raise ValueError(tr("AI control was not changed"))
                store.update({"ai_control": {**levels, settings.printer_key(data["host"]): data["value"]}})
                log("AI control of %s set to %s" % (data["host"], data["value"]))
                self._post(self._config_message())
                self._post({"type": "reply", "id": data.get("id"), "result": {"saved": True}})
            elif kind == "fleet":   # the Printers tab: every printer of the header's select at once (no new host)
                self._fleet(data.get("id"), data.get("camera") is True)
            elif kind == "fleet_action":   # the Printers tab's Pause / Resume / Cancel on one of those printers
                self._fleet(data.get("id"), False, (str(data.get("host") or ""), data.get("action")))
            elif kind == "fleet_allow":   # a card's Allow: OrcaSlicer's network permission for that printer
                self._fleet_allow(data.get("id"), str(data.get("host") or ""), browser)
            elif kind == "printer_edit":   # Settings > Printers > Edit: name, address and API key of one printer
                self._edit_printer(svc, data)
            elif kind == "discover":   # the U1s on the network; saved ones follow their serial to a new address
                force = data.get("force") is True
                if allow_search(self._settings(), force, browser):
                    self._discover(data.get("id"), force)
                else:
                    self._post({"type": "reply", "id": data.get("id"), "result": {"printers": [], "moved": []}})
            elif kind == "discover_add":   # the user picked a found U1: OrcaSlicer's dialog here, then saved
                ip = str(data.get("ip") or "")
                allow_found(ip)
                ask_bridge(extra=1)   # a second saved U1 starts the print bridge: its permission asked here
                use = data.get("use") is True   # a LAN U1 picked with Cloud on: the preset follows, as active_printer
                follow = use and not browser and self._settings().effective()["snapmaker_cloud"]
                self._add_found(data.get("id"), ip, use, str(data.get("api_key") or ""), follow)
            elif kind == "held":   # the banner's Accept / Ignore: a saved U1 with an API key found elsewhere
                ip = str(data.get("ip") or "")
                if data.get("accept") is not True:
                    ignore_move(ip)
                    self._post_held()
                    self._post({"type": "reply", "id": data.get("id"), "result": {"ignored": True}})
                else:
                    if browser and not reachable(ip):   # OrcaSlicer's dialog for the new address: the tab's UI thread
                        raise TabOnly()
                    allow_found(ip)
                    self._accept_move(data.get("id"), ip)
            elif kind in ("printers", "active_printer"):   # Settings > Printers and the header's printer select
                store = self._settings()
                if kind == "printers":
                    notes = []
                    if settings.clean_printers(data.get("value"), notes) is None:
                        raise ValueError(tr("the printer list was not saved: it is not a valid list of printers"))
                    stored = store.effective()["printers"]
                    if any(not settings.valid_address(p.get("host")) for p in data["value"]
                           if not any(settings.same_printer(o["host"], p.get("host")) for o in stored)):
                        raise ValueError(PRINTER_EDIT_ERRORS["address"]())
                    for note in notes:   # the list differs from what was typed: say how
                        self._post({"type": "notice", "text": printer_note(note)})
                    for p in store.update({"printers": data.get("value")})["printers"]:   # restored jobs need their keys
                        svc.ledger.fill_api_key(usage.printer_ident(p["host"]), p["api_key"])
                    publish_locations(store.effective())
                    sync_bridge()
                    problem = bridge_problem() if bridge_wanted(store.effective()) else ""
                    if problem:   # the second U1 needs the bridge: say now why it can't run
                        self._post({"type": "notice", "text": problem})
                    self._auto_pipeline()   # several U1s: the preset sends through the bridge (Automagic)
                else:
                    address = data.get("value")
                    if isinstance(address, str) and address.strip():
                        was_cloud = store.effective()["snapmaker_cloud"]   # a LAN U1 picked: the tab leaves the cloud
                        store.update({"active_printer": address.strip(), "snapmaker_cloud": False})
                        if was_cloud and not browser:   # the preset goes back to the bridge, as Cloud switched off
                            sync_bridge()
                            self._auto_pipeline()
                self._post(self._config_message())
                self._post({"type": "selection_changed"})   # the page says hello again: the new printer
            elif kind == "save_settings":
                changes = dict(data.get("settings") or {})
                if changes.get("api_key") == "••••":
                    del changes["api_key"]  # the masked value the page was shown
                changes.pop("ai_control", None)   # only its own message changes it (Settings > AI assistants)
                changes.pop("preset_hosts", None)   # only host_plan keeps them, never the page
                if browser and set(changes) & {"printers", "bridge_used"}:
                    raise TabOnly()
                self._settings().update(changes)
                result = {"saved": True}
                try:
                    self._select(svc)
                except Exception as e:   # saved, but the new settings name no usable U1
                    result["connect_error"] = str(e)
                self._post(self._config_message())
                self._post({"type": "reply", "id": data.get("id"), "result": result})
                if not browser:   # Snapmaker Cloud on or off, a cloud U1 chosen: the bridge first, as for "printers"
                    sync_bridge()
                    problem = bridge_problem() if bridge_wanted(self._config()) else ""
                    if problem:
                        self._post({"type": "notice", "text": problem})
                    self._auto_pipeline()
        except Exception as e:
            self._post({"type": "reply", "id": data.get("id"), "error": str(e)})

    def _cloud(self, kind, data):
        """Settings > Snapmaker Cloud. Network calls run on a plugin thread (seconds of timeouts); OrcaSlicer is asked
        for Snapmaker's address first, here on the UI thread, where a click may open its permission prompt."""
        rid, account = data.get("id"), cloud_account()
        if account is None:
            raise RuntimeError(tr("no storage folder"))
        signed_in = account.signed_in   # takes up another window's sign-in first: its region, not this window's old one
        region = data.get("region") if data.get("region") in snapid.REGIONS else account.region
        if kind == "cloud_sign_out":
            # The session ends now; the sign-out itself waits on a plugin thread for a token refresh that may be
            # running (it holds the account), never here on the UI thread.
            cloudlink.configure(None, None, "")

            def out():
                try:
                    account.sign_out()
                    cloudlink.configure(None, None, "")   # one a poll made meanwhile (still signed in then) too
                    self._post({"type": "reply", "id": rid, "result": cloud_account_view(account)})
                except Exception as e:
                    self._post({"type": "reply", "id": rid, "error": str(e)})
                self._post({"type": "selection_changed"})   # the page says hello: the tab leaves the account's U1
            threading.Thread(target=out, name="u1control-cloud", daemon=True).start()
            return
        if kind != "cloud_state" or signed_in:
            moonraker.ask_host_wide(account.api_origin(region), force=kind != "cloud_state")

        def job():
            try:
                if kind == "cloud_sign_in":
                    if data.get("code"):
                        account.sign_in_code(data.get("email"), data.get("code"), region)
                    else:
                        account.sign_in(data.get("email"), data.get("password"), region)
                    try:   # the chosen U1's session now: a cloud_state right after finds it
                        cloud_use(self._config())
                    except Exception as e:   # signed in all the same: the next hello makes it
                        log("Snapmaker Cloud session not prepared after sign-in: %r" % e)
                    result = cloud_account_view(account)
                    self._post({"type": "selection_changed"})   # hello: the chosen U1 through the account again
                elif kind == "cloud_send_code":
                    account.send_code(data.get("email"), region)
                    result = {"sent": True}
                elif kind == "cloud_printers":
                    result = {"printers": account.devices()}
                else:
                    result = {**cloud_state(account), **cloud_account_view(account)}
                    remember_origins(self._settings(), *account.origins)
                self._post({"type": "reply", "id": rid, "result": result})
            except Exception as e:   # never the request itself: it carries the password or the tokens
                self._post({"type": "reply", "id": rid, "error": str(e)})
        threading.Thread(target=job, name="u1control-cloud", daemon=True).start()

    def _fleet_printers(self):
        """(the printers the header's select offers, named as it names them, the one in use); none with Snapmaker Orca's
        connection."""
        cfg = self._config()
        try:
            choices = self._choices(cfg)[2] if cfg["printers"] and not cfg["snapmaker_cloud"] else []
        except Exception as e:   # no preset printer and nothing saved: no cards
            log("fleet: printer choices not read: %r" % e)
            choices = []
        active = settings.chosen_printer(cfg, choices)
        return [{**p, "name": p["name"] or settings.printer_label(cfg["printer_name"])} for p in choices], active

    def _fleet(self, rid, camera, action=None):
        """Reply with fleet.summary of the printers the header's select offers, or with action=(host, name): run
        fleet.act on that one of them. One summary at a time: while one runs (a slow printer, a page that gave up and
        asked again) the last answer is the reply, so pool threads never pile up. A printer OrcaSlicer doesn't let the
        plugin reach (added this session) is not asked: its card says so and the page offers Allow (fleet_allow)."""
        named, active = self._fleet_printers()

        def act():
            try:
                log("fleet: %s on %s" % (action[1], action[0]))
                self._post({"type": "reply", "id": rid, "result": fleet.act(named, action[0], action[1], same=settings.same_printer)})
            except Exception as e:
                log("fleet action failed: %r" % e)
                self._post({"type": "reply", "id": rid, "error": str(e)})

        def poll():
            global _fleet_last
            try:
                cards = fleet.summary(named, active["host"] if active else "", camera, same=settings.same_printer, allowed=reachable)
                _fleet_last = {"printers": cards}
                self._post({"type": "reply", "id": rid, "result": _fleet_last})
                answered = [c["host"] for c in cards if c["online"]]
                if answered:   # asked for at the next load (network_grants), so no runtime dialog then
                    remember_origins(self._settings(), *answered)
            except Exception as e:
                log("fleet failed: %r" % e)
                self._post({"type": "reply", "id": rid, "error": str(e)})
            finally:
                _fleet_lock.release()

        if action:
            threading.Thread(target=act, name="u1control-fleet-act", daemon=True).start()
        elif not _fleet_lock.acquire(blocking=False):
            self._post({"type": "reply", "id": rid, "result": {**_fleet_last, "busy": True}})
        else:
            threading.Thread(target=poll, name="u1control-fleet", daemon=True).start()

    def _fleet_allow(self, rid, host, browser):
        """The card's Allow: OrcaSlicer's dialog for a listed printer it doesn't let the plugin reach yet (UI thread)."""
        named, _ = self._fleet_printers()
        if not any(settings.same_printer(p["host"], host) for p in named):
            raise ValueError(tr("that printer is not in the list"))
        if browser and not reachable(host):   # OrcaSlicer's dialog: the tab's UI thread only
            raise TabOnly()
        try:
            allow_host(host, force=True)
        except PermissionError:
            raise ValueError(tr(NOT_ALLOWED) % host) from None
        remember_origins(self._settings(), host)
        self._post({"type": "reply", "id": rid, "result": {"allowed": True}})

    def _edit_printer(self, svc, data):
        """One saved printer edited in place. Its API key stays unless a new one is typed; the printer in use stays in
        use at its new address (the page says hello again and connects there); a new name moves its Spoolman links
        ("<old> T<n>" -> "<new> T<n>") before the page reloads, so its toolheads keep their spools."""
        store = self._settings()
        printers = store.effective()["printers"]
        try:
            new = settings.edit_printer(printers, data.get("host"), data.get("name"), data.get("address"), data.get("api_key"))
        except ValueError as e:
            raise ValueError(PRINTER_EDIT_ERRORS.get(str(e), PRINTER_EDIT_ERRORS["unknown"])()) from None
        was = next(p for p in printers if settings.same_printer(p["host"], data.get("host")))
        now = new[printers.index(was)]
        changes = {"printers": new}
        if settings.same_printer(store.raw().get("active_printer"), was["host"]):
            changes["active_printer"] = now["host"]
        cfg = store.update(changes)
        svc.ledger.fill_api_key(usage.printer_ident(now["host"]), now["api_key"])
        publish_locations(cfg)
        old_label, new_label = settings.printer_label(was["name"]), settings.printer_label(now["name"])
        config = self._config_message()   # here: it reads OrcaSlicer's presets, which only the UI thread may

        def finish():
            if old_label.casefold() != new_label.casefold():
                try:
                    log("printer renamed: %d spool links moved" % sm.relabel(svc._spoolman(), old_label, new_label))
                except Exception as e:   # Spoolman away: the links keep the old name until linked again
                    log("printer renamed: spool links not moved (%r)" % e)
            self._post(config)
            self._post({"type": "reply", "id": data.get("id"), "result": {"saved": True}})
            self._post({"type": "selection_changed"})
        threading.Thread(target=finish, name="u1control-printer-edit", daemon=True).start()

    def _discover(self, rid, force):
        store = self._settings()

        def job():
            try:
                offers, moved = scan_network(store, force)
            except Exception as e:   # no network: the page says so and keeps its address form
                log("discovery failed: %r" % e)
                self._post({"type": "reply", "id": rid, "error": str(e)})
                return
            self._post_held()
            self._post({"type": "reply", "id": rid, "result": {"printers": offers, "moved": moved}})
            if moved:
                sync_bridge()
                self._post({"type": "selection_changed"})   # the page says hello again: the new address
        threading.Thread(target=job, name="u1control-discover", daemon=True).start()

    def _add_found(self, rid, ip, use, api_key="", follow=False):
        """`follow`: Snapmaker Cloud was on (add_found turns it off): the preset goes back too (_auto_pipeline)."""
        store = self._settings()

        def job():
            try:
                host = add_found(store, ip, use, api_key=api_key)
            except Exception as e:
                self._post({"type": "reply", "id": rid, "error": str(e)})
                return
            sync_bridge()
            self._post({"type": "reply", "id": rid, "result": {"host": host}})   # never held for the UI thread
            self._post({"type": "selection_changed"})
            if follow:
                try:
                    on_ui_thread(self._auto_pipeline)   # it reads the presets: OrcaSlicer's UI thread
                except Exception as e:   # the preset follows at the tab's next sync
                    log("auto-add U1 print setup after a found U1 failed: %r" % e)
        threading.Thread(target=job, name="u1control-add-found", daemon=True).start()

    def _post_held(self):
        """The banner's held moves (pending_moves) to the tab and the Device tab's page."""
        self._post({"type": "held", "items": pending_moves()})

    def _accept_move(self, rid, ip):
        store = self._settings()

        def job():
            try:
                host = accept_move(store, ip)
            except Exception as e:
                self._post({"type": "reply", "id": rid, "error": str(e)})
                return
            sync_bridge()
            self._post({"type": "reply", "id": rid, "result": {"host": host}})
            self._post({"type": "selection_changed"})   # the page says hello again (the new address) and gets the rest
        threading.Thread(target=job, name="u1control-accept-move", daemon=True).start()

    def _select(self, svc):
        """Point the service at the selected U1; when there is none, stop controlling the previous one."""
        try:
            target = self._target()
        except Exception:
            svc.clear_target()
            raise
        svc.set_target(target)
        cfg = self._config()
        for p in cfg["printers"]:   # jobs restored from disk for every saved printer get its key
            svc.ledger.fill_api_key(usage.printer_ident(p["host"]), p["api_key"])
        publish_locations(cfg)
        try:
            remember_origins(self._settings(), target.host, target.spoolman_url)
        except Exception as e:   # only the next load's permission request misses it
            log("network permission: can't remember %s (%s)" % (target.host, e))

    def _config_message(self):
        cfg = self._config()
        cfg["api_key"] = "••••" if cfg.get("api_key") else ""
        cfg.pop("preset_hosts", None)   # addresses and API keys kept for printer presets: never the page's
        try:   # the header's printer select: the saved printers and, first, the preset's when it isn't one of them
            choices = self._choices(cfg)[2] if cfg["printers"] and not cfg["snapmaker_cloud"] else []
        except Exception as e:
            log("printer choices not read: %r" % e)
            choices = []
        active = settings.chosen_printer(cfg, choices)
        cfg["printer_choices"] = [{"name": p["name"] or settings.printer_label(cfg["printer_name"]), "address": p["host"],
                                   "active": p is active} for p in choices]
        cfg["printers"] = [{**p, "api_key": "••••" if p["api_key"] else ""} for p in cfg["printers"]]
        spooler = spooler_state()
        spooler["dismissed"] = bool(cfg["spooler_hint_dismissed"])
        automations = [{"key": k, "label": label, "help": hint, "automagic": value,
                        "choices": None if kind == "bool" else list(kind)}
                       for k, label, hint, value, kind in settings.AUTOMATIONS if k != "mode"]
        cfg["ai"] = ai_state(cfg)
        account = cloud_account()
        own = account is not None and account.signed_in and bool(cfg["cloud_printer"].get("sn"))
        cfg["cloud_text"] = {**{k: tr(v) for k, v in snapcloud.TEXT.items()},   # the page's reason before the first status:
                             "read_only": "" if own else tr(snapcloud.READ_ONLY)}   # Snapmaker Orca's connection only
        cfg["multiace_text"] = {k: tr(v) for k, v in multiace_preflight.TEXT.items()}
        return {"type": "config", "settings": cfg, "automations": automations, "mode": cfg["mode"],
                "stored": {k: v for k, v in self._settings().raw().items() if k in settings.automagic_values()},
                "spooler": spooler, "version": VERSION, "pipeline": pipeline_state(),
                "can_show_page": callable(getattr(self, "show_page", None))}   # Settings offers show_tab_after_print

    @staticmethod
    def _background(job):
        """Run `job` on a plugin thread, one preset edit at a time: begin_update() must never run on the
        UI thread (OrcaSlicer blocks the caller until the UI thread has applied the selection).
        False when another edit is still running."""
        if not _presets_lock.acquire(blocking=False):
            return False

        def run():
            try:
                job()
            except Exception as e:
                log("preset update failed: %r" % e)
            finally:
                _presets_lock.release()
        threading.Thread(target=run, name="u1control-presets", daemon=True).start()
        return True

    def _auto_pipeline(self):
        """UI thread (page messages, lifecycle events): presets are read here, only the writes run on a plugin
        thread."""
        cfg = self._config()
        try:
            plan = pipeline_plan(cfg)
        except Exception as e:
            log("auto-add U1 print setup failed: %r" % e)
            plan = None
        try:
            hplan = host_plan(cfg)
        except Exception as e:
            log("printer preset address not checked: %r" % e)
            hplan = None
        if hplan is not None and hplan[2] == HOST_ADDED and not cfg.get("auto_add_pipeline"):   # Expert: say how, write nothing
            self._post({"type": "notice", "text": tr(NO_PRESET_HOST) % hplan[1]["print_host"]})
            hplan = None
        elif hplan is not None and not hplan[1]:   # a system preset: say how, never change it
            self._post({"type": "notice", "text": tr(hplan[2])})
            hplan = None
        message = self._config_message()   # the Settings page says whether this preset runs it

        def job():
            try:
                name = apply_pipeline(plan)
                if name:
                    message["pipeline"] = {"preset": name, "on": True}
                    self._post({"type": "notice", "text": tr("U1 print setup added to %s; save the preset to keep it") % name})
            except Exception as e:
                log("auto-add U1 print setup failed: %r" % e)
            try:
                name = apply_host(hplan)
                if name:
                    self._post({"type": "notice", "text": tr(hplan[2]) % name})
            except Exception as e:
                log("printer preset address not set: %r" % e)
                if hplan[2] == HOST_ADDED:
                    self._post({"type": "notice", "text": tr(NO_PRESET_HOST) % hplan[1]["print_host"]})
            self._post(message)
        if not self._background(job):   # another preset edit is running: still say which preset is selected now
            if plan is not None:
                _pipeline_done.discard(plan[0])   # not written: offered again on the next event
            if hplan is not None:
                _host_done.discard((hplan[0], hplan[1].get("print_host", ""), hplan[2]))
            self._post(message)

    def on_lifecycle_event(self, event, ctx):
        kind = getattr(ctx, "msg", "")
        if event == orca.LifecycleEvent.DeviceSelected or (
                event == orca.LifecycleEvent.PresetSelected and kind == "printer"):
            _remember_reads()
            publish_locations(self._config())
            self._post({"type": "selection_changed"})
        if (event == orca.LifecycleEvent.PresetSelected and kind in ("print", "process", "printer")) or (
                event == getattr(orca.LifecycleEvent, "ProjectOpened", None)):
            self._auto_pipeline()

    def on_load(self):
        # OrcaSlicer calls this when the plugin loads, whether or not the tab is enabled or shown.
        global _page_ref
        try:
            _page_ref = weakref.ref(self)   # the print setup's "Plugin settings" opens this tab's Settings
        except TypeError as e:   # a host base class without weak references: no "Plugin settings" switch
            log("Plugin settings link off: %r" % e)
        _storage()  # a plugin callback: the one place storage() is sure to answer
        use_language()
        try:
            start_link()
            publish_locations(self._config())
        except Exception as e:   # never fail the plugin load over discovery
            log("Spooler discovery not started: %r" % e)
        try:
            sync_bridge()
        except Exception as e:   # never fail the plugin load over the bridge
            log("print bridge not started: %r" % e)

    def on_unload(self):
        global _service, _page_ref
        _granted.clear()   # asked for at this load only
        if _page_ref() is self:   # a print still finishing on the bridge must not reach a page OrcaSlicer is closing
            _page_ref = lambda: None
        stop_link()
        leave_mesh()
        stop_bridge()
        with _service_lock:
            if _service is not None:
                _service.close()
                _service = None
        close_cloud()


# ====================================================================== requirements

_agent_used = False      # OrcaSlicer connected a printer through U1Agent this session
_agent_selected = None   # cached answer of orca.host.selected_printer(); None = not asked yet


def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _selected_agent_is_ours():
    """Whether OrcaSlicer's selected printer runs through our agent. Host call: UI thread (page message) only.
    OrcaSlicer.conf can't be read from a plugin, so this and _agent_used are the only signs of the preference."""
    try:
        printer = orca.host.selected_printer()
    except Exception as e:   # older OrcaSlicer without the call, or not allowed here
        log("selected printer not readable (%r)" % e)
        return False
    agent_id = _field(printer, "agent") if printer is not None else None
    if agent_id is not None and not isinstance(agent_id, str):
        agent_id = _field(agent_id, "id")
    return clean(agent_id) in (AGENT_ID, AGENT_NAME)


def _agent_seen():
    global _agent_used
    _agent_used = True


def printer_agents_on(recheck=False):
    global _agent_selected
    if _agent_used:
        return True
    if in_device():   # no host call off the UI thread: as the tab last saw it
        return bool(_agent_selected)
    if recheck or _agent_selected is None:
        _agent_selected = _selected_agent_is_ours()
    return _agent_selected


def requirements_state(svc, cfg, recheck=False):
    """[{id, status, details}] for Settings > Requirements, from what the plugin already knows (no printer I/O).
    Only asked from a page message, never at import or while OrcaSlicer registers the plugin."""
    with svc.lock:
        firmware, link = dict(svc.firmware), svc.spoolman_link
    return requirements.check(printer_agents_on(recheck), firmware, clean(cfg.get("spoolman_url")), link, spooler_state())


COPY_TEXT = ("Another copy of U1 Control is installed at %s. OrcaSlicer runs only one copy (the other fails with "
             "\"Capability collision\"): remove one in OrcaSlicer's Plugins window, then restart OrcaSlicer.")


def other_copies():
    """Folders of other installed U1 Control copies (OrcaSlicer refuses all but one: "Capability collision")."""
    try:
        found = copies.other_copies(__file__)
    except Exception as e:
        log("looking for other copies failed: %s" % e)
        return []
    for folder in found:
        log("another copy of U1 Control is installed at %s; remove one" % folder)
    return found


# ====================================================================== print setup

def ensure_pipeline(cfg):
    """pipeline_plan then apply_pipeline, on one thread (tests and callers that are already off the UI thread)."""
    return apply_pipeline(pipeline_plan(cfg))


def pipeline_plan(cfg):
    """UI thread: (process preset name, new slicing_pipeline_plugin value) when "U1 print setup" should be added to
    the selected U1 process preset (once per preset name per session), else None. Only reads presets: OrcaSlicer's
    preset bundle is read on the UI thread, never on a plugin thread."""
    if not cfg.get("auto_add_pipeline"):
        return None
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    if not is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
        return None
    name = bundle.current_process_preset().name
    if name in _pipeline_done:
        return None
    _pipeline_done.add(name)  # before trying: a failure must not retry on every event
    value = settings.with_pipeline(bundle.full_config_value("slicing_pipeline_plugin"))
    if value is None:
        return None
    return name, value


def apply_pipeline(plan):
    """Plugin thread, never the UI thread (begin_update blocks until the UI thread has applied the change): write a
    pipeline_plan. Returns the preset name when it was added."""
    if plan is None:
        return None
    name, value = plan
    tx = orca.host.preset.process.begin_update("")
    tx.set("slicing_pipeline_plugin", value)
    tx.commit()
    try:
        ui = orca.host.ui
        ui.push_notification(ui.NotificationLevel.RegularNotificationLevel,
                             tr("U1 print setup added to %s; save the preset to keep it") % name)
    except Exception as e:
        log("notification failed: %r" % e)
    return name


HOST_ADDED = "U1 Control's printer address added to %s, so OrcaSlicer's Print button can send to the U1; save the preset to keep it"
NO_PRESET_HOST = ("OrcaSlicer's Print button stays greyed out (only Export G-code) until the U1 printer preset has an "
                  "address: click the Wi-Fi icon next to the printer and enter %s")
BRIDGE_ADDED = ("%s now sends through U1 Control, so Print and Send go to the U1 you pick in the print setup; save the "
                "preset to keep it")
BRIDGE_REMOVED = "%s sends straight to your U1 again; save the preset to keep it"
HOST_MOVED = "%s now sends to the U1's new network address; save the preset to keep it"
BRIDGE_SYSTEM = ("To send to any of your U1s from OrcaSlicer, save a copy of the U1 printer preset and select it: "
                 "U1 Control leaves OrcaSlicer's own presets as they are")


def host_plan(cfg):
    """UI thread: (printer preset name, {setting: value}, notice) for the selected U1 printer preset, else None.
    - Several saved U1s (Automagic): the preset sends through the print bridge, so OrcaSlicer's own upload reaches
      the U1 picked in the print setup, and its Printer Agent becomes u1control (OrcaSlicer's Moonraker agent would
      poll the bridge; no agent at all hides the filament sync button). Never a system preset: those get a notice instead (values {}).
    - The preset on the bridge but at most one saved U1: back to that U1's own address.
    - No address at all: Settings > Printer address, else the saved U1 in use (one found on the network). Without print_host OrcaSlicer greys out Print and
      offers only Export G-code (MainFrame::can_send_gcode), so U1 print setup never runs.
    Once per preset and wanted address per session; None when there is nothing to do."""
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    if not is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
        return None
    current = preset_value(bundle, printer, "print_host")
    plan = None
    running = _bridge   # read once: sync_bridge may stop it on another thread
    key = bridge_key() if running is not None else ""
    if cfg.get("auto_add_pipeline") and (len(cfg.get("printers") or []) >= 2 or cloud_chosen(cfg)) \
            and running is not None and key:
        values = {"print_host": bridge.address(running.port), "printhost_apikey": key}
        if clean(preset_value(bundle, printer, "host_type")) != "octoprint":
            values["host_type"] = "octoprint"
        if clean(preset_value(bundle, printer, "printer_agent")) != AGENT_ID:
            # OrcaSlicer's Moonraker printer agent (the U1 presets' "snapmaker" or "moonraker") polls the preset's host
            # even with printer agents off, and the bridge is no Moonraker. Without an agent OrcaSlicer connects no
            # printer and hides the sidebar's filament sync button, so the preset gets ours: U1Agent.connect_printer
            # reads the bridge address as the U1 it sends to by default.
            values["printer_agent"] = AGENT_ID
        if len(values) > 2 or not (current == values["print_host"] and preset_value(bundle, printer, "printhost_apikey") == key):
            plan = (printer.name, {} if getattr(printer, "is_system", False) else values,
                    BRIDGE_SYSTEM if getattr(printer, "is_system", False) else BRIDGE_ADDED)
            if plan[1] and current and not on_bridge(current) and not clean(cfg.get("host")) and not cfg.get("printers"):
                # its U1 is known from this preset alone: kept for this preset (never as Settings > Printer address,
                # which every preset would then use), so switching Snapmaker Cloud off gives it back (BRIDGE_REMOVED)
                plan += ({settings.preset_key(printer.name): {"host": current,
                                         "api_key": clean(preset_value(bundle, printer, "printhost_apikey"))}},)
    elif cfg.get("auto_add_pipeline") and on_bridge(current) and len(cfg.get("printers") or []) <= 1 \
            and not cloud_chosen(cfg):
        own = kept_host(cfg, printer.name)
        direct = own or bridge_target(cfg)   # its own U1 first
        if direct and not getattr(printer, "is_system", False):
            plan = (printer.name, {"print_host": direct["host"], "printhost_apikey": direct["api_key"]}, BRIDGE_REMOVED)
    elif current and not on_bridge(current) and moved_to(current):
        if not getattr(printer, "is_system", False):
            plan = (printer.name, {"print_host": discover.with_host(current, moved_to(current))}, HOST_MOVED)
    elif not current and bridge_target(cfg) and not getattr(printer, "is_system", False):   # Settings > Printer address, else the saved U1 in use (found ones)
        direct = bridge_target(cfg)
        values = {"print_host": direct["host"]}
        key = direct["api_key"]
        if key and not clean(printer.config_value("printhost_apikey")):
            values["printhost_apikey"] = key
        plan = (printer.name, values, HOST_ADDED)
    if plan is None:
        return None
    done = (plan[0], plan[1].get("print_host", ""), plan[2])
    if done in _host_done:
        return None
    _host_done.add(done)  # before trying: a failure must not retry on every event
    return plan


def apply_host(plan):
    """Plugin thread (begin_update blocks until the UI thread applied it): write a host_plan into the selected
    printer preset, unsaved like a hand edit. Returns the preset name when written."""
    if plan is None or not plan[1]:
        return None
    name, values, notice = plan[:3]
    tx = orca.host.preset.printer.begin_update("")
    if tx.target_name != name:   # the user switched printer meanwhile: leave the other preset alone
        _host_done.discard((name, values.get("print_host", ""), notice))
        return None
    if len(plan) > 3:   # the preset's own U1, kept before the preset loses it (host_plan)
        try:   # an address clean_preset_hosts refuses isn't kept: the preset then keeps it too
            kept = all(k in get_store(None).update({"preset_hosts": plan[3]})["preset_hosts"] for k in plan[3])
        except Exception as e:   # another window holds the settings: the preset stays as it is, tried again later
            kept = False
            log("printer preset %s: its address could not be kept (%s)" % (name, e))
        if not kept:
            log("printer preset %s left on its own U1: its address could not be kept" % name)
            _host_done.discard((name, values.get("print_host", ""), notice))
            return None
    for k, v in values.items():
        tx.set(k, v)
    tx.commit()
    for other in [d for d in _host_done if d[0] == name and d != (name, values.get("print_host", ""), notice)]:
        _host_done.discard(other)   # the preset changed: going back to an earlier address is planned again
    if notice == BRIDGE_ADDED:
        get_store(None).update({"bridge_used": True})   # the bridge runs from now on, even with one U1 left
    try:
        ui = orca.host.ui
        ui.push_notification(ui.NotificationLevel.RegularNotificationLevel, tr(notice) % name)
    except Exception as e:
        log("notification failed: %r" % e)
    return name


# ====================================================================== print bridge (several U1s, print-host mode)

_bridge = None        # bridge.Bridge while it runs
_bridge_error = ""    # why it isn't running, for the log, the tab and the print setup (bridge_problem)
_bridge_lock = threading.RLock()   # sync_bridge/stop_bridge; reentrant: OrcaSlicer's permission dialog may run events
BRIDGE_DOWN = "U1 Control's print bridge is not running (%s), so Print and Send can't reach the U1; restart OrcaSlicer " \
              "and allow its network access"


def bridge_wanted(cfg):
    """Several saved U1s, or a preset already sent through the bridge (bridge_used): uploads must find it."""
    return len(cfg.get("printers") or []) >= 2 or bool(cfg.get("bridge_used")) or cloud_chosen(cfg)


def on_bridge(print_host):
    """A preset address that points at the print bridge (its running port, else the default one)."""
    running = _bridge   # read once: sync_bridge may stop it on another thread
    return bridge.is_bridge(print_host, running.port if running is not None else None)


def bridge_key():
    folder = _storage()
    return bridge.key_for(folder) if folder else ""


def bridge_target(cfg, routed=""):
    """{"name", "host", "api_key"} of the U1 an upload goes to: the one the print setup named (routed), else the one
    picked last, else Settings > Printer address. None when routed names a U1 U1 Control doesn't know (never sent to
    an address taken from a file alone) or none is known."""
    host, key = clean(cfg.get("host")), clean(cfg.get("api_key"))
    choices = settings.printer_choices(cfg, host, key) or ([{"name": "", "host": host, "api_key": key}] if host else [])
    if routed:
        return next((p for p in choices if settings.same_printer(p["host"], routed)), None)
    return settings.chosen_printer(cfg, choices)


def bridge_default(cfg, routed="", preset_name=None):
    """bridge_target, else (none known) a preset-only U1 the bridge sends to: the address a printer preset had before
    Snapmaker Cloud put it on the bridge (kept_host): the one `routed` names, else `preset_name`'s, else (None: no
    preset known on this thread) the only one kept. Never a guess between several (entries are never pruned)."""
    picked = bridge_target(cfg, routed)
    if picked is not None or kept_host(cfg) is None:
        return picked
    every = list(reversed((cfg.get("preset_hosts") or {}).values()))   # latest first
    if routed:
        kept = [k for k in every if settings.same_printer(k["host"], routed)]
    else:
        kept = [kept_host(cfg, preset_name)] if preset_name is not None else every[:1] if len(every) == 1 else []
    return next(({"name": "", "host": k["host"], "api_key": k.get("api_key", "")} for k in kept if k), None)


def direct_address(host, key, preset_name=None):
    """A preset's (print_host, key), with the bridge's address standing for the U1 it sends to by default, else
    (none known) for the U1 the preset `preset_name` sent to before Snapmaker Cloud put it on the bridge."""
    if not on_bridge(host):
        return host, key
    try:
        cfg = get_store(None).effective()
        picked = bridge_target(cfg) or (kept_host(cfg, preset_name) if preset_name is not None else None)
    except Exception as e:
        log("print bridge: no default U1 (%r)" % e)
        picked = None
    return (picked["host"], picked["api_key"]) if picked else ("", "")


CLOUD_ROUTE = snapcloud.HOST + "/"   # bridge.route_line of a print set up for the account's U1: + its serial
CLOUD_MOVED = "the U1 picked in the print setup is no longer the one chosen in Settings > Snapmaker Cloud; send again"


def cloud_route(cloud):
    return CLOUD_ROUTE + cloud.link.sn


def _cloud_stored(cloud, name, uploaded):
    """Snapmaker Cloud's storage may store an upload under another name: its filament use waits for that one."""
    saved = agent.stored_name(uploaded, name)
    if saved != name:
        try:
            service().rename_job(snapcloud.host_for(cloud.link.sn), name, saved)
        except Exception as e:   # the print runs; only the filament booking is lost
            log("print bridge: filament use of %s not tracked as %s (%r)" % (name, saved, e))


MAP_CHANGED = ("the U1's toolhead map changed during the upload; the file is on the U1, nothing was started. Check the "
               "toolheads, then print again")


def _recheck_after_upload(client, before, name, label):
    """Right before a bridge print starts: the U1 read again. Busy now, a toolhead that changed (filament, colour,
    brand, spool, loaded) or a toolhead map that changed since `before`: Refused (409), the file stays on the U1 and
    nothing is started; OrcaSlicer shows what changed and the user prints again once it is right. Every toolhead is
    compared, not only the file's: the bridge has no toolhead map for the file. Returns the U1 now."""
    try:
        after = u1.summarize(client.query(u1.STATUS_OBJECTS))
    except PrinterError as e:   # the file is there; only the check (so the start) failed
        log("print bridge: %s stored on %s, not started: the check after the upload failed (%s)" % (name, client.address, e))
        raise bridge.Refused(409, tr("%s; the file is on the U1, nothing was started") % e) from None
    busy = after if u1.machine_busy(after) else before if u1.machine_busy(before) else None
    if busy:   # busy before (its part may still be on the bed) or now: stored, not started; OrcaSlicer shows why
        log("print bridge: %s stored on busy %s, not started" % (name, client.address))
        raise bridge.Refused(409, agent.busy_stored(label, busy))
    t = agent.changed_head(before["heads"], after["heads"], range(u1.TOOLHEADS))
    if t is not None:
        raise bridge.Refused(409, tr(agent.HEAD_CHANGED) % (t + 1, u1.head_change(before["heads"][t], after["heads"][t])))
    if before.get("extruder_map") != after.get("extruder_map") or \
            (before.get("ace") or {}).get("heads") != (after.get("ace") or {}).get("heads"):
        raise bridge.Refused(409, tr(MAP_CHANGED))
    if u1.multiace(after) and u1.map_left_over(after):   # multiACE routes: U1 Control sent no map
        raise bridge.Refused(409, tr("%s; the file is on the U1, nothing was started") % tr(u1.MAP_LEFT_OVER))
    return after


def _bridge_upload(path, filename, plate_index, start, cancelled=None):
    """The bridge's thread: OrcaSlicer's upload to the U1 the print setup picked (bridge.route_line), else the default."""
    cfg = get_store(None).effective()
    routed = bridge.routed_host(path, bridge_key())
    routed_sn = routed[len(CLOUD_ROUTE):] if routed.startswith(CLOUD_ROUTE) else ""
    if routed_sn:   # set up for the account's U1: only that one takes it (another choice since: send again)
        routed = ""
        if routed_sn != ((cfg.get("cloud_printer") or {}).get("sn") if cloud_chosen(cfg) else None):
            raise bridge.Refused(409, tr(CLOUD_MOVED))
    # Snapmaker Cloud on with the account's U1 chosen: Print and Send go there, unless the print setup named a U1
    cloud = cloud_client(cfg) if not routed else None
    if cloud is None and cloud_chosen(cfg) and not routed:
        raise bridge.Refused(409, tr(snapid.SIGNED_OUT))
    picked = {"name": cloud.hostname, "host": snapcloud.HOST, "api_key": ""} if cloud is not None \
        else bridge_default(cfg, routed)
    if picked is None:
        raise bridge.Refused(409, tr("the U1 picked in the print setup is no longer in Settings > Printers; send again"))
    client = cloud or Moonraker(picked["host"], picked["api_key"], timeout=10)
    name = agent.upload_name(filename, path)
    label = picked["name"] or client.address
    preparing = False
    try:
        try:
            view = u1.summarize(client.query(u1.STATUS_OBJECTS))
        except PrinterError:   # a new DHCP address: found again by its serial, else the error stands
            moved = relocated(picked) if cloud is None else None
            if moved is None:
                raise
            client = Moonraker(moved["host"], moved["api_key"], timeout=10)
            view = u1.summarize(client.query(u1.STATUS_OBJECTS))
        try:
            agent.refuse_running_name(view, name)
        except agent.JobError as e:
            raise bridge.Refused(409, str(e)) from None
        options = get_store(None).effective()
        # Send stores the file as sliced: the multiACE preparation is Print's
        head_preflight = start and multiace_preflight.enabled(options, view)
        if start and bridge.has_preflight(path) and not head_preflight:
            raise bridge.Refused(409, tr(multiace_preflight.CHANGED))
        if head_preflight and cloud is not None:   # it reads the U1's own web server
            raise bridge.Refused(409, tr(cloudlink.LAN_ONLY))
        if head_preflight:
            preparing = True
            if cancelled is None or cancelled():
                raise bridge.Refused(409, tr(multiace_preflight.INVALID))
            if u1.machine_busy(view):
                raise bridge.Refused(409, tr("the U1 is busy; wait for it to finish first"))
            multiace_preflight.check_options(options)
            tmp = agent._copy_job(path, plate_index, _storage())
            try:
                envelope = bridge.preflight_copy(path, tmp, bridge_key(), picked["host"])
                prefs, commands = {}, False
                if envelope:
                    prefs, commands = envelope["prefs"], envelope["commands"]
                    allowed = {"SET_PRINT_PREFERENCES", "DEFECT_DETECTION_CONFIG", "SET_PURIFIER_MODE"}
                    if not isinstance(prefs, dict) or not isinstance(commands, list) \
                            or not all(isinstance(c, str) and c in allowed for c in commands) \
                            or u1.clean_prefs(prefs, frozenset(commands)) != prefs:
                        raise bridge.Refused(409, tr(multiace_preflight.INVALID))
                receipt = multiace_preflight.rewrite(client, tmp, cancelled, options=options, mode=view["ace"]["mode"])
                name = agent.prepared_name(name)
                uploaded = client.upload(tmp, name, cancelled=cancelled, timeout=UPLOAD_TIMEOUT)
                multiace_preflight.uploaded_as(uploaded, name)
                multiace_preflight.revalidate(client, receipt, cancelled)
                before = u1.summarize(client.query(u1.STATUS_OBJECTS))
                if u1.machine_busy(before):
                    raise bridge.Refused(409, tr("the U1 is busy; wait for it to finish first"))
                if cancelled():
                    raise bridge.Refused(409, tr(multiace_preflight.INVALID))
                # first the U1's own toolhead map (a left-over one included), then the options
                script = u1.preprint_script({}, prefs, frozenset(commands) if commands else False)
                client.gcode(multiace_preflight.reset_map_script() + ("\n" + script if script else ""))
                multiace_preflight.revalidate(client, receipt, cancelled)
                final = u1.summarize(client.query(u1.STATUS_OBJECTS))
                if cancelled() or u1.machine_busy(final):
                    raise bridge.Refused(409, tr(multiace_preflight.CHANGED))
                if u1.map_left_over(final):   # the reset above didn't take
                    raise bridge.Refused(409, tr("%s; the file is on the U1, nothing was started")
                                         % tr(u1.MAP_LEFT_OVER))
                client.print_start(name)
                show_tab_after_print()
                return {"name": name}
            finally:
                agent._remove(tmp)
        hung_up = getattr(cancelled, "hung_up", cancelled)   # no 240 s clock here: only OrcaSlicer's cancel
        uploaded = client.upload(path, name, cancelled=hung_up, timeout=UPLOAD_TIMEOUT)   # while printing too: Send now, print later
        if cloud is not None:
            _cloud_stored(cloud, name, uploaded)
        gone = (lambda: hung_up is not None and hung_up())   # OrcaSlicer cancelled (or hung up) meanwhile
        if start and gone():
            raise UploadCancelled()
        if start:   # the upload can take minutes: the U1 now, not as it was before it
            view = _recheck_after_upload(client, view, name, label)
        if start and gone():
            raise UploadCancelled()
        if start:
            client.print_start(name)
            show_tab_after_print()
    except PermissionError as e:   # OrcaSlicer's network permission (the cloud's file storage) is still being asked
        raise bridge.Refused(403, str(e)) from None
    except UploadCancelled as e:   # the bridge's clock ran out (or OrcaSlicer hung up) during the multiACE preparation
        if preparing and isinstance(e, multiace_preflight.PickCancelled):   # the user cancelled or closed the picker
            raise bridge.Refused(409, tr(multiace_preflight.PICK_CANCELLED)) from None
        if preparing:   # the 240 s include the spool picker: a slower pick ends here, said as such
            raise bridge.Refused(409, tr(multiace_preflight.FAILED) % tr(multiace_preflight.BRIDGE_TIMEOUT)) from None
        raise
    except PrinterError as e:
        if preparing:
            raise bridge.Refused(409, str(e)) from None
        log("print bridge: %s did not take %s: %s" % (client.address, name, e))
        if cloud is not None:   # Snapmaker Cloud says what went wrong (signed out, the broker, the U1 offline)
            raise bridge.Refused(502, str(e)) from None
        raise bridge.Refused(502, tr("%s did not answer; check that it is on, then send again") % label) from None
    finally:
        if cloud is not None:   # the file storage and broker hosts: asked for at the next load
            try:
                remember_origins(get_store(None), *cloud.link.account.origins)
            except Exception as e:
                log("network permission: Snapmaker Cloud hosts not remembered (%s)" % e)
    log("print bridge: %s %s on %s" % (name, "printing" if start else "uploaded", client.address))
    return {"name": name}


def sync_bridge():
    """Start or stop the bridge as the settings want. Binds on the caller's thread (a plugin callback or a page
    message): OrcaSlicer asks for the 127.0.0.1 network permission there when it was not granted at load."""
    with _bridge_lock:   # one at a time: two binds at once leave a false "port not opened"
        _sync_bridge()


def _sync_bridge():
    global _bridge, _bridge_error
    want, folder = bridge_wanted(get_store(None).effective()), _storage()
    if _bridge is not None and not want:
        running, _bridge = _bridge, None
        threading.Thread(target=running.stop, name="u1control-bridge-stop", daemon=True).start()   # waits for a request
    elif want and _bridge is None and not folder:
        _bridge_error = "no storage folder"
    elif want and _bridge is None:
        try:   # not asked for at load with one U1 (GitHub #198): OrcaSlicer's dialog now, host-wide (a bare socket gets none)
            allow_host(bridge.HOST)
        except PermissionError as e:
            _bridge_error = "OrcaSlicer did not allow %s (%s)" % (bridge.HOST, e)
            log("print bridge not started: " + _bridge_error)
            return
        try:
            if not bridge_key():   # the key file is there but can't be read: the next sync tries again
                raise KeyError("its key file can't be read")
        except (OSError, KeyError) as e:   # the key, not the port: say which
            _bridge_error = "key not saved in %s (%s)" % (folder, getattr(e, "strerror", None) or e)
            log("print bridge not started: " + _bridge_error)
            return
        try:
            _bridge, _bridge_error = bridge.Bridge(bridge.DEFAULT_PORT, bridge_key, _bridge_upload, folder, log,
                                                   page=device_page, on_message=device_message, guarded_upload=True).start(), ""
        except OSError as e:
            _bridge_error = "port %d not opened (%s)" % (bridge.DEFAULT_PORT, e.strerror or e)
            log("print bridge not started: " + _bridge_error)


def bridge_problem():
    """Why Print and Send can't reach the print bridge, "" when it runs. Starts it first if the settings want it: on the
    tab's UI thread OrcaSlicer can ask for the network permission there."""
    if _bridge is None:
        sync_bridge()
    return "" if _bridge is not None else tr(BRIDGE_DOWN) % (_bridge_error or "not turned on")


def stop_bridge():
    global _bridge
    with _bridge_lock:
        running, _bridge = _bridge, None
    if running is not None:   # outside the lock: stopping waits for a request in progress
        running.stop()


def pipeline_state():
    """{"preset", "on"}: whether the selected U1 process preset runs "U1 print setup" (the toolhead choice);
    None when no U1 printer preset is selected or OrcaSlicer can't tell."""
    return ui_read("pipeline", _pipeline_state, lambda: None)


def _pipeline_state():
    try:
        bundle = orca.host.preset_bundle()
        printer = bundle.current_printer_preset()
        if not is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
            return None
        return {"preset": bundle.current_process_preset().name,
                "on": settings.PIPELINE_NAME in settings.parse_strings(bundle.full_config_value("slicing_pipeline_plugin"))}
    except Exception as e:
        log("reading the slicing pipeline failed: %r" % e)
        return None


Cancelled = agent.Cancelled   # one "the user said no" for the pipeline and the agent (nothing is sent)


COVER_TEXT = {"off": "left as sliced", "keep-warm": "keep warm", "weak": "weak cooling", "strong": "strong cooling"}


def _cover_text(mode):
    return tr(COVER_TEXT[mode]) if mode in COVER_TEXT else mode


class U1PrintSetup(orca.slicing.SlicingPipelineCapabilityBase):
    """Process > Others > Slicing Pipeline Plugin > "U1 print setup"."""

    def get_name(self):
        return "U1 print setup"

    def get_default_config(self):
        return {}

    def _settings(self):
        return get_store(self)

    def execute(self, ctx):
        if ctx.step != orca.slicing.Step.psGCodePostProcess:
            return orca.ExecutionResult.skipped()
        use_language(self)
        try:
            return orca.ExecutionResult.success(self._postprocess(ctx))
        except Cancelled:
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError,
                                                tr("U1 print setup: cancelled, nothing was sent."))
        except SentElsewhere as e:
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError, tr("U1 print setup: %s") % e)
        except Exception as e:
            log("print setup failed: %r" % e)
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError, tr("U1 print setup: %s") % e)

    def _postprocess(self, ctx):
        started = time.monotonic()
        sending = clean(ctx.host) not in ("", "File")
        preset_host = host = clean(ctx.config_value("print_host")) if sending else ""
        preset_key = key = clean(ctx.config_value("printhost_apikey")) if host else ""
        store = self._settings()
        options = store.effective()
        bridged = on_bridge(preset_host)   # OrcaSlicer uploads to U1 Control, which sends to the U1 picked here
        problem = bridge_problem() if bridged else ""
        if problem:   # stop before OrcaSlicer's upload fails with "Connection refused" on port 8766
            raise PrinterError(problem)
        # Snapmaker Cloud with the account's U1 chosen: the bridge sends it there (_bridge_upload), so it is set up here
        cloud = cloud_client(options) if bridged and sending and cloud_chosen(options) else None
        if bridged and sending and cloud_chosen(options) and cloud is None:
            raise PrinterError(tr(snapid.SIGNED_OUT))
        if cloud is not None:
            host, key = snapcloud.HOST, ""
        elif bridged:
            default = bridge_default(options, preset_name=clean(ctx.config_value("printer_settings_id")))
            host, key = (default["host"], default["api_key"]) if default else ("", "")
        printers = settings.printer_choices(options, host, key) if host and cloud is None else []
        index = printers.index(settings.chosen_printer(options, printers)) if printers else 0
        if printers:
            host, key = printers[index]["host"], printers[index]["api_key"]
        client = cloud or (Moonraker(host, key, timeout=5) if host else None)
        asking = Later(lambda: client.query(u1.STATUS_OBJECTS)) if client else None   # while the G-code is read
        lines, newline = gcode.read(ctx.gcode_path)
        cfg = gcode.settings(lines)
        if not gcode.is_u1(cfg):
            return tr("not a Snapmaker U1 print; skipped")
        if not sending:
            lines, mode = gcode.process(lines, cfg, options, version=VERSION)
            gcode.write(ctx.gcode_path, lines, newline)
            return tr("U1 G-code prepared (top cover: %s)") % _cover_text(mode)

        if not host:
            raise PrinterError(tr("no U1 address set: click the Wi-Fi icon next to the printer and enter its IP"))
        status = asking.result()
        view = u1.summarize(status)
        log("print setup: G-code read and U1 status in %.2f s" % (time.monotonic() - started))
        # A busy U1 is no refusal: Send stores the file for later (Moonraker takes uploads while printing, and the U1
        # starts no second print). The G-code is still fixed, so the stored file is ready; nothing is run on the U1.
        if agent.setup_done(lines):   # this G-code went through print setup already: no second window or script
            return tr("U1 print setup already done for this G-code; nothing sent again")
        filaments = gcode.filaments(lines, cfg)
        heads = view["heads"]
        ace = u1.multiace(view)   # multiACE routes the filaments: no mapping, the file left as sliced
        mapping = {} if ace else u1.auto_map(filaments, heads)
        prefs = self._offered_prefs(options, view["options"])
        purifier, commands, choice = settings.setup_purifier(options), False, None
        if options["print_dialog"]:
            cancel = getattr(ctx, "cancelled", None) or getattr(ctx, "canceled", None)

            def slicing_cancelled():
                try:
                    return bool(cancel() if callable(cancel) else cancel)
                except Exception:
                    return False
            choice = open_setup(store, options, view, host, client, lines, cfg, filaments, mapping, prefs,
                                clean(getattr(ctx, "output_name", "")), slicing_cancelled, printers=printers,
                                printer_index=index)
            mapping, prefs, purifier, commands = choice["map"], choice["prefs"], choice["purifier"], choice["commands"]
            heads, ace = choice.get("heads") or heads, choice.get("multiace", ace)
            if choice.get("printer"):
                host, key, client = choice["printer"]["host"], choice["printer"]["api_key"], choice["printer"]["client"]
        else:
            problems = u1.mapping_warnings(filaments, heads, mapping)
            if problems:
                raise PrinterError(tr("%s. Turn on \"Show print setup before sending\" to choose toolheads.") % "; ".join(problems))
        selected_mode = (choice or {}).get("ace_mode", (view.get("ace") or {}).get("mode"))
        if options.get("multiace_preflight"):   # printer I/O off OrcaSlicer's slicing thread
            actual_mode = (run_off_thread(lambda: u1.summarize(client.query(u1.STATUS_OBJECTS))).get("ace") or {}).get("mode")
            if actual_mode != selected_mode:
                raise PrinterError(tr(multiace_preflight.CHANGED))
        if ace and options.get("multiace_preflight") and selected_mode in ("head", "multi"):
            if cloud is not None:   # the preflight reads the U1's own web server
                raise PrinterError(tr(cloudlink.LAN_ONLY))
            # the top cover mode this job gets (a remembered one too, without print setup)
            multiace_preflight.check_options({**options, "purifier": purifier}, choice)
            if not bridged:
                raise PrinterError(tr(MULTIACE_BRIDGE_REQUIRED))
            # No live commands at slice time: the bridge knows whether this is Print or Send.
            commands = frozenset(commands) & {"SET_PRINT_PREFERENCES", "DEFECT_DETECTION_CONFIG", "SET_PURIFIER_MODE"} if commands else frozenset()
            clean_prefs = u1.clean_prefs(prefs, commands)
            metadata = bridge.preflight_line(host, bridge_key(), clean_prefs, commands, ctx.gcode_path)
            with open(ctx.gcode_path, "ab") as out:
                out.write((newline + bridge.route_line(host, bridge_key()) + newline + metadata + newline).encode("utf-8"))
            if choice:
                remember_choice(store, options, choice)
            return tr(MULTIACE_DEFERRED)
        if not ace:
            lines, mode = gcode.process(lines, cfg, {**options, **cover_fans(prefs), "purifier": purifier}, mapping,
                                        heads, VERSION)
            lines = gcode.stored_pressure_advance(lines, (choice or {}).get("pa"))
        now = _still_valid(ctx, preset_host, client, heads, mapping)   # after the G-code work: right before the send
        busy = u1.machine_busy(now)
        elsewhere = not bridged and not settings.same_printer(host, preset_host)
        filename = clean(getattr(ctx, "output_name", "")) or os.path.basename(ctx.gcode_path)
        if bridged or elsewhere:
            filename = agent.upload_name(filename, ctx.gcode_path)   # the name U1 Control or the bridge stores it under
        try:   # before anything is written or sent: an upload under that name would replace the running print's file
            agent.refuse_running_name(now, filename)
        except agent.JobError as e:
            raise PrinterError(str(e)) from None
        script = "" if busy else u1.preprint_script(mapping, prefs, commands)   # never into a running print
        if script:
            run_off_thread(lambda: client.gcode(script))
        # marked done only once the script went; not for another printer, so a resend asks again. Through the bridge
        # the last line names the U1 picked, and the bridge sends it there.
        if not ace or bridged:
            gcode.write(ctx.gcode_path, lines + ([] if elsewhere or ace or busy else [agent.SETUP_DONE])
                        + ([bridge.route_line(host if cloud is None else cloud_route(cloud), bridge_key())]
                           if bridged else []), newline)
        if elsewhere:   # OrcaSlicer only uploads to the preset's printer: U1 Control sends to the picked one itself.
            # Stored, never started: this step isn't told whether Print or Send was pressed (the bridge is).
            run_off_thread(lambda: client.upload(ctx.gcode_path, filename), timeout=UPLOAD_TIMEOUT)
        try:   # the print is set up (the script ran, or it was sent): settings another window holds never fail it
            if choice:
                remember_choice(store, options, choice)
            store.update({"printed_before": True})
            name = remember_printer(store, options, printers, host)
        except settings.Busy as e:
            log("print setup: options and printer not remembered (%s)" % e)
            name = next((p["name"] for p in printers if settings.same_printer(p["host"], host)), "") \
                or options.get("printer_name")
        tracked = job_host(host, client)
        known = settings.printer_locations(options, lan_default(options, "" if bridged else preset_host))
        service().remember_job(filename, mapping, filaments, host=tracked, api_key=key, options={
            "printer_name": job_label(tracked, name, options, known),
            "others": settings.other_labels(known, tracked),
            "spoolman_url": clean(options.get("spoolman_url")),
            "spoolman_report_usage": bool(options.get("spoolman_report_usage", True))})
        if elsewhere and busy:
            raise SentElsewhere(agent.busy_stored(name or client.address, now))
        if elsewhere:
            raise SentElsewhere(tr("sent to %s, not started: OrcaSlicer doesn't say whether you chose Print or Send. "
                                   "Press Print next to it in U1 Control's Files. OrcaSlicer's own upload was stopped, so it "
                                   "reports this as an error.")
                                % (name or client.address))
        if busy and not bridged:   # OrcaSlicer uploads it itself, and with Print asks the U1 to start it: its call
            return tr(BUSY_DIRECT) % (name or client.address, (now["machine_state"] or now["state"]).lower())
        if busy:
            return agent.busy_stored(name or client.address, now)
        return tr("sent to %s: %s") % (client.address, script.replace("\n", " | "))

    @staticmethod
    def _offered_prefs(options, printer_opts):
        saved = options["prefs"] if options["remember_print_options"] else {}
        prefs = {}
        for key, _, _, _, basic in u1.PREFERENCES:
            if basic:
                prefs[key] = bool(saved.get(key, options[key]))
            elif key in printer_opts:
                prefs[key] = bool(saved[key]) if key in saved else printer_opts[key]
        return prefs





MULTIACE_BRIDGE_REQUIRED = "For multiACE head preflight use the U1 Control print bridge or printer agent, then send again"
MULTIACE_DEFERRED = "multiACE preflight is deferred to the upload; no filament was loaded and nothing started"


BUSY_DIRECT = ("%s is busy (%s): OrcaSlicer sends the file now. If you chose Print, the printer decides whether it "
               "starts it; check Files when it is free")


class SentElsewhere(Exception):
    """The print went to a picked printer other than the preset's: OrcaSlicer must not upload it as well."""


UPLOAD_TIMEOUT = 15 * 60   # seconds U1 Control's own upload to a picked printer may take


def remember_printer(store, options, printers, host):
    """Keep the printer a print went to as the next default, and point the U1 Control tab at it. Returns its name
    for the Spoolman location ("" = the printer name setting). Nothing changes without saved printers."""
    picked = next((p for p in printers if settings.same_printer(p["host"], host)), None)
    if picked is None:   # not offered (a Multi-device job to a saved printer): still its own name when it is saved
        return next((p["name"] for p in options.get("printers") or [] if settings.same_printer(p["host"], host) and p["name"]),
                    options.get("printer_name"))
    if not settings.same_printer(options.get("active_printer"), host):
        store.update({"active_printer": picked["host"]})
        page = _page_ref()   # the tab and the Device tab's page follow the printer picked last ("hello" selects it again)
        to_pages({"type": "selection_changed"}, page.post_message if page is not None else None)
    return picked["name"] or options.get("printer_name")


SETUP_COMMANDS = ("spools", "set_filament", "bind_spool", "unbind_spool")   # Heads settings in the print setup


def cover_fans(prefs):
    """The top-cover fan speeds chosen in the print setup, for gcode.process."""
    return {k: prefs[k] for k in u1.COVER_FANS if k in prefs}


def known_commands(host):
    """The command list the U1 Control tab read when it connected to this printer (no network); None when the tab
    isn't running, follows another printer or has no list yet."""
    with _service_lock:
        svc = _service
    try:
        if svc is not None and svc.target is not None and svc.target.ident == usage.printer_ident(host) \
                and svc.gcode_cmds:
            return frozenset(svc.gcode_cmds)
    except Exception as e:
        log("command list of the tab not read: %r" % e)
    return None


def printer_commands(client, pending=None):
    """The printer's command list (GET /printer/gcode/help), read once per print setup; empty when unreadable,
    which offers only the original options. pending: a Later already asking for it."""
    try:
        if pending is not None:
            return pending.result(timeout=10)
        return run_off_thread(client.gcode_commands, timeout=10)   # never on the slicing or UI thread
    except Exception as e:
        log("command list not read (%s); only the basic print options are offered" % e)
        return frozenset()


def setup_pa(heads, spools, client):
    """{head: PA} stored on the bound spools for the nozzles the heads have; the printer's nozzle diameters are read
    only when a bound spool has stored values. {} when none or unreadable."""
    if not any((sp or {}).get("pa") for sp in (spools or {}).values()):
        return {}
    try:
        status = run_off_thread(lambda: client.query({"configfile": ["settings"]}), timeout=10)
        diameters = u1.nozzle_diameters((status.get("configfile") or {}).get("settings"))
    except Exception as e:
        log("nozzle diameters not read (%s); stored pressure advance not offered" % e)
        return {}
    return u1.stored_pa(heads, diameters, spools)


def setup_job(lines, cfg, name, client, top_view=True):
    """The print shown at the top of the print setup, from the sliced G-code only: name, time, weight, layers,
    tool changes, plate preview and the top-down path preview. top_view=False: the top view comes later (the window
    shows a placeholder until open_setup posts it)."""
    return {**gcode.summary(lines, cfg), "name": name, "address": client.address, "thumbnail": gcode.thumbnail(lines),
            "tool_changes": preview.tool_changes(lines),
            "preview": preview.top_view(lines) if top_view else None, "preview_pending": not top_view}


def rfid_flags(view):
    """[bool] per toolhead: it read an RFID tag. With "official", what the Dashboard calls a tagged head."""
    return [bool(tag) for tag in (view.get("rfid") or [])]


def setup_spools(host):
    """{"<toolhead>": {"name", "colour"}} for the heads linked to a Spoolman spool, from what the U1 Control tab
    already read (no network); {} while it isn't running or follows another printer."""
    with _service_lock:
        svc = _service
    try:
        return svc.spool_names(host) if svc is not None else {}
    except Exception as e:
        log("spool names not read: %r" % e)
        return {}


def doing(view):
    """[machine state, print state] of a U1, for the setup window to say what a busy one is doing."""
    return [view.get("machine_state") or "", view.get("state") or ""]


def remember_choice(store, options, choice):
    """"Remember these options" ticked: the next print setup starts from these options."""
    if choice.get("remember"):
        store.update({"prefs": choice["prefs"], "stored_pa": bool(choice.get("stored_pa")), "purifier_last": choice["purifier"],
                      **({"purifier": choice["purifier"]} if options["mode"] == settings.EXPERT else {})})


def open_setup(store, options, view, host, client, lines, cfg, filaments, mapping, prefs, name, cancelled,
               keep_map=False, printers=(), printer_index=0):
    """Everything the print setup needs, then the window (job thread). prefs: the basic options as offered so far;
    the extra ones are offered only when the printer has their command. Returns ask_setup's answer plus
    "commands" (and "printer" with printers: the one picked, see settings.printer_choices; host is
    printers[printer_index]). keep_map: the slots came from OrcaSlicer's Print dialog, so a refresh of the toolheads keeps them.
    The caller remembers the options (remember_choice) only after the send went through."""
    # The window comes first: the U1's answers are asked for at once, side by side, and the top view (the slowest
    # part on a long print) is drawn after the window shows.
    started = time.monotonic()
    known = known_commands(host)
    asking = None if known is not None else Later(client.gcode_commands)
    spools = setup_spools(host)
    multiace = u1.multiace(view)
    pa_later = None if multiace else Later(lambda: setup_pa(view["heads"], spools, client))
    top = Later(lambda: preview.top_view(lines), name="u1control-preview")
    job = setup_job(lines, cfg, name, client, top_view=False)
    commands = known if known is not None else printer_commands(client, asking)
    saved = options["prefs"] if options["remember_print_options"] else {}
    offered = {**prefs, **u1.offered_extras(saved, view, commands)}
    extras = {"printer": {"name": settings.printer_label(clean(options.get("printer_name"))),
                          "busy": u1.machine_busy(view), "doing": doing(view), "address": host},
              "spools": spools, "remember": bool(options["remember_print_options"]),
              "features": u1.features(commands), "tags": rfid_flags(view), "keep_map": keep_map,
              "multiace": multiace, "ace_mode": (view.get("ace") or {}).get("mode"), "ace_advice": u1.ace_setup_advice(filaments, view.get("ace")), "stored_pa": bool(options.get("stored_pa")),
              "ui_theme": options["ui_theme"], "top_view": top, "commands": commands,
              "printers": list(printers), "printer_index": printer_index}
    basic = {p[0] for p in u1.PREFERENCES if p[4]}

    def reread(picked_client, picked_host, picked_view):
        """A printer picked in the window: its own command list, options, multiACE mode and stored pressure advance."""
        cmds = known_commands(picked_host)
        cmds = printer_commands(picked_client) if cmds is None else cmds
        ace = u1.multiace(picked_view)
        own = {**U1PrintSetup._offered_prefs(options, picked_view["options"]), **{k: v for k, v in prefs.items() if k in basic}}
        return {"commands": cmds, "multiace": ace, "ace_mode": (picked_view.get("ace") or {}).get("mode"), "prefs": {**own, **u1.offered_extras(saved, picked_view, cmds)},
                "pa": {} if ace else setup_pa(picked_view["heads"], setup_spools(picked_host), picked_client)}
    extras["reread"] = reread
    if pa_later is not None:
        try:
            extras["pa"] = pa_later.result(timeout=15)
        except Exception as e:
            log("stored pressure advance not offered (%s)" % e)
            extras["pa"] = {}
    log("print setup: window data ready in %.2f s (commands %s)"
        % (time.monotonic() - started, "from the tab" if known is not None else "asked"))
    choice = ask_setup(job, cancelled, filaments, view["heads"], mapping, offered,
                       settings.setup_purifier(options), client, extras, options["ui_language"], host)
    return {"commands": commands, **choice}   # remembered by the caller once the print was accepted


def _run_setup_command(window, host, msg, refresh, stop):
    """Heads settings in the print setup: the Dashboard's own commands, run by the U1 Control service when it
    follows this printer. Replies {"type": "reply", "id", "result" | "error"} to the window. Nothing runs once the
    window was answered or closed (stop set)."""
    cmd, rid, args = msg.get("cmd"), msg.get("id"), msg.get("args") or {}
    if stop.is_set():
        return
    try:
        with _service_lock:
            svc = _service
        if cmd not in SETUP_COMMANDS or not isinstance(args, dict):
            raise ValueError(tr("unknown command"))
        gen, client, target = svc._snapshot() if svc is not None else (None, None, None)
        if target is None or target.ident != usage.printer_ident(host):
            raise PrinterError(tr("open the U1 Control tab for this printer to change its toolheads"))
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
        log("print setup reply not shown: %r" % e)
    refresh()


def show_settings_tab():
    """The print setup's "Plugin settings": the U1 Control tab opens its Settings (no host call can bring a tab
    forward; it shows there once this window is closed). Runs in a host UI callback: never raises."""
    try:
        page = _page_ref()
        if page is not None:
            page.post_message({"type": "show_tab", "tab": "settings"})
    except Exception as e:
        log("Plugin settings not opened: %r" % e)


_show_tab_failed = False   # show_page failed once: logged then, not on every print


def show_tab_after_print():
    """A print U1 Control started on a U1 (OrcaSlicer's Print through the bridge or the printer agent): the U1 Control
    tab comes to the front when Settings asks for it and OrcaSlicer has show_page (OrcaSlicer#18131; older versions
    have no such call, and nothing happens). Any thread; never raises: the print already runs."""
    global _show_tab_failed
    try:
        if not get_store(None).effective()["show_tab_after_print"]:
            return
        show = getattr(_page_ref(), "show_page", None)
        if callable(show):
            show()   # returns at once; OrcaSlicer switches tabs on its UI thread afterwards
    except Exception as e:
        if not _show_tab_failed:
            _show_tab_failed = True
            log("U1 Control tab not shown after the print: %r" % e)


def _clean_answer(answer, filaments, mapping, shown, prefs, purifier, remember_default, ace=False):
    """The window's answer, checked: toolheads in range, warnings acknowledged for the toolheads shown last,
    only offered options (u1.pick_prefs), the exhaust fan left out while the cover recirculates. ace: multiACE
    routes the filaments, so there is no mapping to take or check."""
    if not isinstance(answer, dict) or answer.get("cancelled"):
        raise Cancelled()
    chosen = {}
    for f, t in ({} if ace else answer.get("map") or {}).items():
        if str(f).isascii() and str(f).isdigit() and isinstance(t, int) and not isinstance(t, bool) and 0 <= t < u1.TOOLHEADS \
                and int(f) in mapping:
            chosen[int(f)] = t
    final = {**mapping, **chosen}
    warned = u1.warning_ids(filaments, shown, final)
    acked = answer.get("acknowledged")
    if warned and (not isinstance(acked, list) or sorted(str(x) for x in acked) != sorted(warned)):
        raise PrinterError(tr("the print setup has warnings (%s) that weren't confirmed for these toolheads; "
                              "nothing was sent") % "; ".join(u1.mapping_warnings(filaments, shown, final)))
    purifier = answer.get("purifier") if answer.get("purifier") in ("auto", "off", *u1.PURIFIER) else purifier
    picked = u1.pick_prefs(prefs, answer.get("prefs") if isinstance(answer.get("prefs"), dict) else {})
    mode = u1.purifier_mode(filaments) if purifier == "auto" else purifier
    if u1.exhaust_blocked(mode):
        picked.pop("exhaust_fan", None)
    remember = answer.get("remember")
    return {"map": final, "prefs": picked, "purifier": purifier, "heads": shown,
            "remember": remember if isinstance(remember, bool) else remember_default}


# The print setup page, boot data included. OrcaSlicer 2.5.1 on Windows (WebView2) showed a blank window for a
# 1.78 MB page (1.2 MB app + a 540 KB path preview) and the page as expected at 1.24 MB.
SETUP_PAGE_LIMIT = 1_450_000
# WebView2 takes a page as at most 2 MiB of base64, so 1,572,864 bytes of HTML; a bigger page renders blank.
WEBVIEW_PAGE_LIMIT = 1_572_864
# OrcaSlicer creates the window later, on its UI thread (orca.host.ui.create_window queues it with CallAfter), and
# runs this post-process on the slicing thread. Its UI thread can be busy for a while (loading the G-code preview of
# a long print) or blocked waiting for the slicing thread; ctx.cancelled() stays False at this step, so the plugin
# can't tell the two apart. It waits this long for the window, then gives up so a blocked OrcaSlicer recovers.
SETUP_SHOW_WAIT = 60
# First thing in the page, before its 1.4 MB of script: says the window exists. From then on the user sees it and
# can close it, so a page that loads slowly is waited for.
SHOWN_PING = "<script>try{window.orca.postMessage({shown:true})}catch(e){}</script>"


def ask_setup(job, cancelled, filaments, heads, mapping, prefs, purifier, client, extras=None, language="auto",
              host=""):
    """Show the U1 print setup window and wait for the answer (call from a worker thread, never the UI thread:
    the window itself is created on the UI thread by OrcaSlicer). cancelled() -> True closes it.
    Returns {"map", "prefs", "purifier", "heads", "remember"}; raises Cancelled, or PrinterError (timeout, window
    never shown, warnings not acknowledged for the toolheads shown last)."""
    extras = extras or {}
    ui = orca.host.ui
    printers = extras.get("printers") or []
    # The printer the window shows now: a pick in the window ({"printer": index}) points every later read at it.
    cur = {"i": extras.get("printer_index", 0), "host": host, "client": client}
    data = {
        "job": job, "filaments": filaments, "heads": heads, "map": {str(k): v for k, v in mapping.items()},
        "prefs": prefs, "labels": {p[0]: p[2] for p in u1.PREFERENCES},
        "levels": {k: list(v) for k, v in u1.LEVELS.items()}, "features": extras.get("features") or [],
        "purifier": purifier, "auto_purifier": u1.purifier_mode(filaments),
        "printer": extras.get("printer"), "spools": extras.get("spools") or {},
        "remember": bool(extras.get("remember", True)), "tags": extras.get("tags") or [],
        "keep_map": bool(extras.get("keep_map")), "multiace": bool(extras.get("multiace")),
        "ace_advice": extras.get("ace_advice") or [],
        "pa": {str(t): v for t, v in (extras.get("pa") or {}).items()}, "stored_pa": bool(extras.get("stored_pa")),
        "printers": [{"name": p["name"], "address": p["host"]} for p in printers], "printer_index": extras.get("printer_index", 0),
    }
    html = page_html("setup", data, language=language, theme=extras.get("ui_theme", "auto"))
    if len(html.encode("utf-8")) > SETUP_PAGE_LIMIT and (data["job"] or {}).get("preview"):
        # A page this big stays blank in OrcaSlicer's WebView2 on Windows (never "ready": the window times out).
        log("print setup: the plate preview makes the page %d bytes; shown without it" % len(html.encode("utf-8")))
        data["job"] = {**data["job"], "preview": None}
        html = page_html("setup", data, language=language, theme=extras.get("ui_theme", "auto"))
    if len(html.encode("utf-8")) > WEBVIEW_PAGE_LIMIT and (data["job"] or {}).get("thumbnail"):
        log("print setup: the G-code thumbnail makes the page %d bytes; shown without it" % len(html.encode("utf-8")))
        data["job"] = {**data["job"], "thumbnail": None}
        html = page_html("setup", data, language=language, theme=extras.get("ui_theme", "auto"))
    html = html.replace("<head>", "<head>" + SHOWN_PING, 1)
    done, alive, wanted, stop, page_ready = (threading.Event() for _ in range(5))
    result = {}
    window_box = []
    early, early_lock = [], threading.Lock()   # the page shell's asset replies asked for before window_box is filled
    shown = [heads]   # the toolheads the window shows now; the choice is checked against them
    shown_on = [cur["i"]]   # the printer each of them came from
    # Per printer: its command list, multiACE mode, offered options and stored PA; a picked one's are read with its heads.
    first = data["printer_index"]
    info = {first: {"commands": extras.get("commands"), "multiace": data["multiace"], "ace_mode": extras.get("ace_mode"), "prefs": prefs, "pa": extras.get("pa") or {}}}

    def refresher():   # one long-lived thread; refresh requests that arrive while it is busy coalesce
        while not stop.is_set():
            if not wanted.wait(0.5):
                continue
            wanted.clear()
            asked = dict(cur)
            try:
                view = u1.summarize(asked["client"].query(u1.STATUS_OBJECTS))
                if asked["i"] not in info:
                    try:
                        info[asked["i"]] = extras["reread"](asked["client"], asked["host"], view)
                    except Exception as e:   # status works; use only basic prefs
                        log("print setup: %s's commands and options not read (%r)" % (asked["host"], e))
                        info[asked["i"]] = {"commands": None, "prefs": {k: prefs[k] for k, *_, basic in u1.PREFERENCES
                                                                       if basic and k in prefs}, "pa": {}}
                if asked["i"] != cur["i"]:   # picked another printer meanwhile: its own read follows
                    continue
                fresh, own = view["heads"], info[asked["i"]]
                own.update(multiace=u1.multiace(view), ace_mode=(view.get("ace") or {}).get("mode"))
                shown.append(fresh)
                shown_on.append(asked["i"])
                window_box[0].post({"printer": asked["i"], "heads": fresh, "busy": u1.machine_busy(view), "doing": doing(view), "spools": setup_spools(asked["host"]),
                                    "tags": rfid_flags(view),
                                    "ace_advice": u1.ace_setup_advice(filaments, view.get("ace")),
                                    "map": {str(k): v for k, v in u1.auto_map(filaments, fresh).items()},
                                    **({"multiace": own["multiace"], "prefs": own["prefs"],
                                        "pa": {str(t): v for t, v in own["pa"].items()}} if printers else {})})
            except Exception as e:
                log("refresh failed: %s" % e)
                if printers:   # a picked printer that doesn't answer: the window says so, Send stays off
                    window_box[0].post({"printer_offline": asked["i"]})

    def on_message(msg):
        if not isinstance(msg, dict):
            return
        reply = asset_reply(msg)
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
                cur.update(i=pick, host=p["host"], client=Moonraker(p["host"], p["api_key"], timeout=5))
            except Exception as e:   # an address it can't read: the window goes back to the previous printer
                log("print setup: printer %s not picked (%s)" % (p["host"], e))
                window_box[0].post({"printer_index": cur["i"]})
            wanted.set()
        if msg.get("refresh") and window_box:
            wanted.set()
        if msg.get("type") == "cmd" and window_box:
            threading.Thread(target=_run_setup_command, args=(window_box[0], cur["host"], msg, wanted.set, stop),
                             name="u1control-setup-cmd", daemon=True).start()
        if msg.get("open_settings"):
            show_settings_tab()

    def on_submit(msg):
        result["data"] = msg
        done.set()

    def asked_to_stop():
        try:
            return bool(cancelled and cancelled())
        except Exception:
            return False

    window = ui.create_window(html, title=tr("U1 Control — print setup"), width=900, height=820,
                              on_message=on_message, on_close=done.set, on_submit=on_submit, style=ui.WINDOW_MODAL)
    with early_lock:
        window_box.append(window)
        waiting, early[:] = list(early), []
    for reply in waiting:
        window.post(reply)
    threading.Thread(target=refresher, name="u1control-refresh", daemon=True).start()
    if extras.get("top_view") is not None:
        threading.Thread(target=_post_top_view, args=(window, extras["top_view"], page_ready, stop),
                         name="u1control-preview-post", daemon=True).start()
    started = time.monotonic()
    try:
        while not done.wait(0.25):  # never wait forever on a window the UI thread never shows
            waited = time.monotonic() - started
            if asked_to_stop():
                window.close()
                raise Cancelled()
            if waited > SETUP_TIMEOUT:
                window.close()
                raise PrinterError(tr("print setup timed out; nothing was sent"))
            if not window.is_open():
                break
            if not alive.is_set() and waited > SETUP_SHOW_WAIT:
                window.close()
                raise PrinterError(tr("the print setup window didn't open (OrcaSlicer was busy); nothing was sent"))
    finally:
        stop.set()
    reply = result.get("data")
    if not isinstance(reply, dict) or reply.get("cancelled"):
        raise Cancelled()
    if (printers and reply.get("printer", cur["i"]) != cur["i"]) or shown_on[-1] != cur["i"]:
        raise PrinterError(tr("the picked printer's toolheads weren't read yet; nothing was sent"))
    moved, own = cur["i"] != first, info[cur["i"]]   # read with the heads shown last (shown_on)
    if moved:   # the picked printer's own toolheads (or multiACE) and options
        mapping = {} if own["multiace"] else u1.auto_map(filaments, shown[-1])
    answer = _clean_answer(reply, filaments, mapping, shown[-1], own["prefs"], purifier, data["remember"], own["multiace"])
    if printers:   # where to send: the printer picked last
        answer["printer"] = {**printers[cur["i"]], "client": cur["client"]}
    use_pa = reply.get("stored_pa") is True
    stored = {int(t): v for t, v in own["pa"].items()} if use_pa else {}
    return {**answer, "stored_pa": use_pa, "pa": {t: stored[t] for t in set(answer["map"].values()) if t in stored},
            "multiace": own["multiace"], "ace_mode": own.get("ace_mode"), **({"commands": own["commands"]} if moved else {})}


def _post_top_view(window, later, page_ready, stop):
    """The top view, computed while the window opened, into the page once it listens ({"preview": view | None})."""
    started = time.monotonic()
    try:
        view = later.result(timeout=120)
    except Exception as e:
        log("print setup: top view not drawn (%r)" % e)
        view = None
    while not page_ready.wait(0.25):
        if stop.is_set():
            return
    if stop.is_set():
        return
    try:
        window.post({"preview": view})
        log("print setup: top view shown %.2f s after the window was asked for" % (time.monotonic() - started))
    except Exception as e:   # the window closed meanwhile
        log("print setup: top view not shown: %r" % e)


CHANGED_HEAD = "T%d changed after you chose the toolheads (%s); nothing was sent. Send again."


def _still_valid(ctx, host, client, heads, mapping):
    """Right before anything is written or sent: same printer address, and the toolheads the print uses still hold
    what the user saw; otherwise nothing is sent. Returns the U1's status now (busy: nothing is run on it)."""
    if clean(ctx.config_value("print_host")) != host:
        raise PrinterError(tr("the printer address changed while the print setup was open; nothing was sent"))
    view = u1.summarize(run_off_thread(lambda: client.query(u1.STATUS_OBJECTS)))
    t = agent.changed_head(heads, view["heads"], sorted(set(mapping.values())))
    if t is not None:
        raise PrinterError(tr(CHANGED_HEAD) % (t + 1, u1.head_change(heads[t], view["heads"][t])))
    return view


# ====================================================================== printer agent

pa = orca.printer_agent
AGENT_ID = "u1control"
AGENT_NAME = "Snapmaker U1 (u1control)"
JOBS_DIR = "jobs"        # under the plugin storage: OrcaSlicer denies tempfile.* off the main thread
# OrcaSlicer status codes (src/slic3r/Utils/bambu_networking.hpp, v2.5.0)
OK, ERR_INVALID_HANDLE, ERR_CANCELED, ERR_INVALID_RESULT = 0, -1, -18, -19
ERR_LP_UPLOAD, ERR_LP_PUBLISH, ERR_SG_UPLOAD, ERR_CONNECT = -4020, -4030, -5010, -6010
STAGE_CREATE, STAGE_UPLOAD, STAGE_SENDING, STAGE_FINISHED, STAGE_ERROR = 0, 1, 3, 6, 7
AGENT_POLL = 2.0         # s between status queries while OrcaSlicer is connected to the U1
CATALOG_EVERY = 30.0     # s between re-reads of Spooler's presets, profiles.json and the Spoolman links for tray ids


URGENT_KINDS = ("pause", "resume", "stop")   # Device tab commands sent at once, on their own thread
DEVICE_GCODE_TIMEOUT = 600   # s: a Device tab G-code line may run long (homing, heating), as the console's cmd_gcode


def host_of(address):
    """'http://192.168.1.5:7125/x' -> '192.168.1.5:7125' (scheme and path stripped; Moonraker keeps the port)."""
    return clean(address).split("://", 1)[-1].split("/", 1)[0]


def _hostname(address):
    """The host name alone: 'http://192.168.1.5:7125/x' and '192.168.1.5' are the same U1."""
    address = clean(address)
    return urllib.parse.urlsplit(address if "://" in address else "http://" + address).hostname or ""


def base_url(host, port="", use_ssl=False):
    """MRA normalize_base_url: http(s)://host[:port][/prefix]. A port already in the host wins; so does an https
    scheme, and a path prefix (a reverse proxy) is kept."""
    address = clean(host)
    scheme, _, rest = address.rpartition("://")
    host, _, prefix = rest.partition("/")
    has_port = host.rsplit("]", 1)[-1].count(":") == 1
    port = clean(str(port or ""))
    scheme = "https" if use_ssl or scheme.lower() == "https" else "http"
    prefix = prefix.split("?", 1)[0].split("#", 1)[0].strip("/")
    return "%s://%s%s%s" % (scheme, host, ":" + port if port and not has_port else "", "/" + prefix if prefix else "")


def network_grants(cap):
    """scheme://host of the printer and Spoolman set in the settings or used before (remember_origins), for the
    load-time permission request. A new address is left to the runtime prompt until the next load."""
    addresses = []
    try:   # never presets here: reading them while OrcaSlicer loads them crashed 2.5.1
        cfg = load_settings(cap)
        addresses += [clean(cfg.get("host")), clean(cfg.get("spoolman_url"))] + cfg["network_origins"] \
            + [p["host"] for p in cfg["printers"]] + (["http://" + bridge.HOST] if bridge_wanted(cfg) else []) \
            + (["http://127.0.0.1"] if cfg["snapmaker_cloud"] else []) + cloud_grants(cfg)
    except Exception as e:
        log("network permission: settings not readable at load (%s)" % e)
    return _origins(addresses)


OPEN_URLS = ("https://github.com/", "https://cloud.orcaslicer.com/")   # the page's links: docs, Spooler, firmware
_open_in_browser = wizard.open_in_browser


def open_url(url):
    """One of the page's links in the system browser: OrcaSlicer loads a link (new window or not) in the plugin's tab,
    which navigates U1 Control away. Only GitHub and Orca Cloud addresses, plain ASCII; False when not opened."""
    if not isinstance(url, str) or len(url) > 2000 or not url.startswith(OPEN_URLS) \
            or not re.fullmatch(r"[!-~]+", url) or any(c in url for c in "\"'<>\\`"):
        log("link not opened: not one of U1 Control's addresses")
        return False
    try:
        _open_in_browser(url)
        return True
    except Exception as e:   # OrcaSlicer may refuse starting a process: the page shows the address instead
        log("link not opened (%r)" % e)
        return False


ACCOUNT_FILE = "snapmaker_account.json"   # in the storage folder; holds the Snapmaker sign-in (snapid.py, 0600)
CLOUD_MESSAGES = ("cloud_state", "cloud_sign_in", "cloud_send_code", "cloud_sign_out", "cloud_printers")
_cloud_account = None


def cloud_account():
    """The Snapmaker account U1 Control signs in to (snapid.Account), or None without a storage folder."""
    global _cloud_account
    if _cloud_account is None:
        folder = _storage() or _package_storage()
        if folder:
            _cloud_account = snapid.Account(os.path.join(folder, ACCOUNT_FILE))
    return _cloud_account


def cloud_use(cfg):
    """Point cloudlink at the signed-in account's chosen U1. The target's key names that printer and account, so a
    sign-in, sign-out or another choice makes a new client; "" = Snapmaker Orca's read-only connection instead."""
    account, pick = cloud_account(), cfg["cloud_printer"]
    sn = pick.get("sn") if account is not None and account.signed_in else ""
    folder = os.path.join(os.path.dirname(account.path), "snapmaker_cloud") if sn else ""
    link = cloudlink.configure(account, sn or None, folder, pick.get("id", ""), pick.get("name", ""))
    # + the session: signed out and in again (same printer, same email) is a new Link the client must follow
    return "%s@%s#%d" % (sn, account.email, link.session) if link is not None else ""


def job_host(host, client):
    """Where a print's filament use is tracked: the account's U1 by its serial (snapcloud.host_for), else `host`."""
    sn = getattr(getattr(client, "link", None), "sn", "") if host_of(host) == snapcloud.HOST else ""
    return snapcloud.host_for(sn) if sn else host


def job_label(tracked, name, cfg, known=()):
    """The Spoolman location prefix a print's filament use is booked by: a cloud U1's (job_host) as its tab uses it
    (settings.cloud_names: its own once moved or when a LAN U1 of `known`, printer_locations, has the shared name;
    else the shared printer name), else `name`'s."""
    sn = snapcloud.serial_of(tracked)
    if not sn:
        return settings.printer_label(clean(name))
    return settings.cloud_names(cfg, sn, [p["name"] for p in known if not snapcloud.serial_of(p["host"])])[0]


def kept_host(cfg, preset_name=None):
    """{"host", "api_key"} a printer preset (`preset_name`, else any) sent to before Snapmaker Cloud put it on the
    bridge (host_plan keeps it only while neither Settings > Printer address nor saved printers name a U1), or None."""
    if clean(cfg.get("host")) or cfg.get("printers"):
        return None
    kept = cfg.get("preset_hosts") or {}
    if preset_name is not None:
        return kept.get(settings.preset_key(preset_name))
    return next(reversed(kept.values()), None)


def lan_default(cfg, host="", kept=True):
    """The default LAN U1's address for settings.printer_locations: Settings > Printer address, else `host` (the
    preset's or the connected U1's; "" for the bridge or Snapmaker Cloud), else (`kept`) one a preset kept."""
    if host_of(host) == snapcloud.HOST:
        host = ""
    # ponytail: any preset's kept U1 (no preset name off the UI thread); entries are never pruned, so a stale one
    # can name a U1 no preset sends to any more. Only a print's labels use it, never the one-time spool move.
    return clean(cfg.get("host")) or host or ((kept_host(cfg) or {}).get("host", "") if kept else "")


def lan_locations(cfg):
    """settings.printer_locations of the LAN U1s alone: the saved ones and the default (fixed address, else the
    preset's, its kept U1 included), as publish_locations. UI thread (it may read the presets)."""
    try:
        default = clean(cfg.get("host")) or preset_address()[0]
    except Exception:   # no U1 preset or no address: only the saved printers
        default = ""
    return settings.printer_locations({**cfg, "cloud_printer": {}, "cloud_links_moved": []},
                                      lan_default(cfg, default, kept=False))   # the selected preset's own (direct_address)


def close_cloud():
    """End the Snapmaker Cloud session (its broker socket and reader thread) with the plugin."""
    try:
        cloudlink.configure(None, None, "")   # a Link a late status thread makes is never connected: nothing calls it
    except Exception as e:
        log("Snapmaker Cloud session not closed: %r" % e)


def cloud_chosen(cfg):
    """Snapmaker Cloud on and one of the account's printers chosen (signed in or not: the bridge stays put)."""
    return bool(cfg.get("snapmaker_cloud")) and bool((cfg.get("cloud_printer") or {}).get("sn"))


def cloud_client(cfg):
    """The cloudlink client of the chosen printer when cloud_chosen and signed in, else None."""
    if not cloud_chosen(cfg):
        return None
    cloud_use(cfg)
    return cloudlink.current()


def cloud_account_view(account):
    """What the page may know of the account: never a token."""
    return {"signed_in": account.signed_in, "email": account.email, "region": account.region}


def cloud_state(account):
    """Settings' chip: {"state", "text"}. Signed in: the chosen U1 through the account; else Snapmaker Orca's."""
    if not account.signed_in:
        state = snapcloud.Gateway().state()
        return {**state, "text": tr(snapcloud.CONNECTED) % state["name"] if state["state"] == "connected"
                else tr(snapcloud.REASONS[state["state"]])}
    client = cloudlink.current()
    if client is None:
        return {"state": "no_printer", "text": tr(snapcloud.CHOOSE)}
    try:
        state = client.state()
    except cloudlink.CloudOffline as e:   # off, or the broker can't be reached now: a state, said calmly
        if client.link.presence() == "offline" and str(e) in (tr(cloudlink.OFFLINE), tr(cloudlink.NOT_ANSWERING)):
            # the U1 itself left unanswered (not the broker): the same words as between probes
            return {"state": "offline", "text": tr(cloudlink.OFFLINE_CHIP) % (client.name or client.link.sn)}
        return {"state": "offline", "text": str(e)}
    except Exception as e:
        return {"state": "no_answer", "text": str(e)}
    if state["state"] == "offline":
        return {**state, "text": tr(cloudlink.OFFLINE_CHIP) % state["name"]}
    return {**state, "text": tr(snapcloud.CONNECTED) % state["name"]}


def cloud_grants(cfg):
    """Snapmaker's sign-in and account address when signed in, for the load-time request (the broker and the file
    storage host are remembered in network_origins once used)."""
    try:
        account = cloud_account()
        return [account.api_origin()] if cfg["snapmaker_cloud"] and account is not None and account.signed_in else []
    except Exception as e:
        log("network permission: Snapmaker account not readable at load (%s)" % e)
        return []


def cloud_reads(cap):
    """Snapmaker Orca's lock file (its local connection's port), for the load-time request when the setting is on."""
    try:
        wanted = load_settings(cap)["snapmaker_cloud"]
    except Exception:
        return []
    return [os.path.join(d, snapcloud.LOCK) for d in snapcloud.data_dirs()] if wanted else []


def _origins(addresses):
    out = []
    for origin in map(permission_origin, filter(None, addresses)):
        if origin and origin not in out and origin != "http://" + snapcloud.HOST:   # not a network address
            out.append(origin)
    return out


def remember_origins(store, *addresses):
    """Keep the scheme://host of a printer or Spoolman in use, so the next load asks for it once (network_grants)."""
    known = store.effective()["network_origins"]
    merged = _origins(known + list(addresses))
    if merged != known:
        store.update({"network_origins": merged[-MAX_ORIGINS:]})


# ====================================================================== finding U1s on the network (discover.py)

SCAN_EVERY = 60.0     # s: at most one search a minute unless the user asks
_scan_lock = threading.Lock()
_scan = {"at": float("-inf"), "offers": {}, "refused": False}   # the last search: {ip: offer} for the page's Add
_granted = set()      # scheme://host asked for at load (register_capabilities)
_fleet_lock = threading.Lock()   # one Printers tab summary at a time (U1ControlPage._fleet)
_fleet_last = {"printers": []}   # its last answer, the reply while one runs
_moved = {}           # old host name -> new address, for presets still sending to the old one (host_plan)
_pending = {}         # new address -> {"name", "old", "ip", "serial"}: a saved U1 with an API key found there, held
_ignored = set()      # (serial, new address) the owner ignored in the banner: not raised again this session
NOT_OFFERED = "that U1 was not among the ones found; search again"
NOT_ALLOWED = "OrcaSlicer did not allow U1 Control to reach %s"
SEARCH_NOT_ALLOWED = "OrcaSlicer did not allow U1 Control to search the network; search again to be asked again, or " \
                     "type the U1's address"
NOT_U1 = "the device at %s is not a Snapmaker U1"
HELD_TEXT = "%s answers at %s, not at its saved address %s. Move it there? It has an API key, so U1 Control sends the key " \
            "to the new address only after you accept."


def moved_to(address):
    """The address a U1 last seen at `address` moved to this session (A -> B -> C gives C); "" when it didn't."""
    name, seen = discover.host_name(address), set()
    while name in _moved and name not in seen:
        seen.add(name)
        name = discover.host_name(_moved[name])
    return name if seen else ""


def reachable(ip):
    """OrcaSlicer lets the plugin reach ip already (asked for at load, or allowed since): probed without a prompt.
    Any other found address is only offered; OrcaSlicer is asked about it on the user's click (allow_found)."""
    origin = permission_origin(ip)
    return origin in _granted or origin in moonraker._host_wide


def allow_host(host, force=False):
    """Raise PermissionError until OrcaSlicer lets the plugin reach host (asked for at load, or allowed since). On the
    UI thread OrcaSlicer asks there; elsewhere it asks later and this raises meanwhile (moonraker.ask_host_wide).
    force: the user's own click, asked again at once (no back-off)."""
    if not reachable(host):
        moonraker.ask_host_wide("http://" + host, force)


def ask_bridge(extra=0):
    """UI thread: OrcaSlicer's dialog for the print bridge's address when the bridge is (or, with `extra` more saved
    U1s, will be) wanted. sync_bridge often runs on a worker thread, where OrcaSlicer refuses and asks later."""
    cfg = get_store(None).effective()
    if bridge_wanted({**cfg, "printers": list(cfg.get("printers") or []) + [None] * extra}):
        try:
            allow_host(bridge.HOST)
        except PermissionError as e:   # sync_bridge says why the bridge didn't start
            log("print bridge: %s not allowed yet (%s)" % (bridge.HOST, e))


def allow_search(store, force, browser=False):
    """Before a network search: the mDNS group is asked for the first time a search runs, never at load (GitHub #198).
    False: an automatic search (a saved U1 there, or the user said no this session) skipped without a dialog.
    ValueError (shown) when the user says no; the next load asks for the group once a search was allowed."""
    if reachable(discover.MDNS_GROUP):
        return True
    if not force and (_scan["refused"] or store.effective()["printers"]):
        return False
    if browser:   # OrcaSlicer asks on its UI thread only
        raise TabOnly()
    try:
        allow_host(discover.MDNS_GROUP, force)
    except PermissionError:
        _scan["refused"] = True
        raise ValueError(tr(SEARCH_NOT_ALLOWED)) from None
    remember_origins(store, "http://" + discover.MDNS_GROUP)
    return True


AUTH_STATUS = (401, 403)
NEEDS_KEY = "the U1 at %s asks for a login: type its API key (Moonraker's API key) and try again"


def _saved_key(store, ip):
    """The API key of the saved printer at that address ("" for none): sent as X-Api-Key. Never by an mDNS serial:
    anything on the network can claim one, so a saved U1 at a new address is probed without its key."""
    return next((p["api_key"] for p in store.effective()["printers"] if discover.host_name(p["host"]) == ip), "")


def scan_network(store, force=False, search=None, probe=None):
    """Search the network for U1s; probe the reachable ones; saved printers follow their serial to a new address.
    Returns (offers, moved): the page's list ({ip, name, state, needs_allow}) and [(old, new)] saved printers that
    moved. At most one search per SCAN_EVERY seconds unless forced; meanwhile the last offers."""
    search = search or discover.search
    probe = probe or (lambda ip, key="": discover.probe(Moonraker(ip, key, timeout=3)))
    if not reachable(discover.MDNS_GROUP):   # never a dialog from here (Print and Send, a worker): allow_search first
        raise PermissionError(tr(SEARCH_NOT_ALLOWED))
    if not _scan_lock.acquire(blocking=False):   # a search is running: its answer, not a second search
        with _scan_lock:
            return list(_scan["offers"].values()), []
    try:
        if not force and time.monotonic() - _scan["at"] < SCAN_EVERY:
            return list(_scan["offers"].values()), []
        replies = search()   # OSError (no network) goes to the caller; the next search is not held back
        _scan["at"] = time.monotonic()
        found = []
        for f in replies:
            if reachable(f["ip"]):
                try:
                    info = probe(f["ip"], _saved_key(store, f["ip"]))
                    f = {**f, **{k: v for k, v in info.items() if v}, "confirmed": True}
                except PrinterError as e:
                    if getattr(e, "status", None) not in AUTH_STATUS:
                        log("discovery: %s skipped (%s)" % (f["ip"], e))
                        continue
                    log("discovery: %s asks for an API key" % f["ip"])   # a U1 with a login: offered, its key asked for
                    f = {**f, "needs_key": True}
                except (OSError, ValueError) as e:   # not a U1, or not answering now
                    log("discovery: %s skipped (%s)" % (f["ip"], e))
                    continue
            found.append(f)
        return _apply_scan(store, found)
    finally:
        _scan_lock.release()


def _apply_scan(store, found, merge=False, held=True):
    """reconcile's changes saved; returns (offers, moved: [{"name", "ip"}] for the page's note). held: a move that takes
    a saved API key to a new address waits in _pending for the page's banner (accept_move) instead."""
    global _pending
    ask = [] if held else None
    new, offers, moves = discover.reconcile(store.effective()["printers"], found, ask)
    before = _pending
    _pending = {**(_pending if merge else {}),
                **{m["ip"]: m for m in ask or [] if (m["serial"], m["ip"]) not in _ignored}}
    if any(before.get(ip) != m for ip, m in _pending.items()):   # a new or changed held move: shown now, not at the next hello
        page = _page_ref()
        to_pages({"type": "held", "items": pending_moves()}, page.post_message if page is not None else None)
    if new is not None:
        changes = {"printers": new}
        active = store.raw().get("active_printer")
        for old, now, name in moves:
            _moved.pop(discover.host_name(now), None)   # an address reused: no longer an old one
            if discover.host_name(old) != discover.host_name(now):
                _moved[discover.host_name(old)] = now
            if settings.same_printer(active, old):
                changes["active_printer"] = now
            log("discovery: %s moved from %s to %s" % (name, old, now))
        store.update(changes)
        remember_origins(store, *[now for _, now, _ in moves])
        publish_locations(store.effective())
    _scan["offers"] = {**(_scan["offers"] if merge else {}), **{o["ip"]: o for o in offers}}
    moved = {discover.host_name(now): name for old, now, name in moves if discover.host_name(old) != discover.host_name(now)}
    return offers, [{"name": name, "ip": ip} for ip, name in moved.items()] if new is not None else []


def add_found(store, ip, use=False, probe=None, api_key=""):
    """Worker thread, after allow_found: the U1 the user picked from the offers, saved (or a saved one followed to
    this address). Returns the saved printer's host. ValueError (shown) when it was not offered or is no U1."""
    probe = probe or (lambda ip, key="": discover.probe(Moonraker(ip, key, timeout=5)))
    with _scan_lock:
        offer = _scan["offers"].get(ip)
    if offer is None:
        raise ValueError(tr(NOT_OFFERED))
    key = clean(api_key) or _saved_key(store, ip)
    try:
        info = probe(ip, key)
    except ValueError:
        raise ValueError(tr(NOT_U1) % ip) from None
    except PrinterError as e:
        if getattr(e, "status", None) in AUTH_STATUS:
            raise ValueError(tr(NEEDS_KEY) % ip) from None
        raise
    with _scan_lock:
        _apply_scan(store, [{"ip": ip, "name": info["name"] or offer["name"], "serial": info["serial"], "confirmed": True}], merge=True)
        held = _pending.get(ip)
    if held is not None:   # a saved U1 with an API key: its move waits for the page's banner, never a keyless copy
        return held["old"]
    printers = store.effective()["printers"]
    here = next((p for p in printers if discover.host_name(p["host"]) == ip), None)
    if here is None:
        entry = {"name": info["name"] or offer["name"] or "U1", "host": ip, "api_key": key}
        if info["serial"]:
            entry["id"] = info["serial"]
        printers = store.update({"printers": printers + [entry]})["printers"]
        here = next((p for p in printers if discover.host_name(p["host"]) == ip), None)
        if here is None:   # refused by clean_printers (the list is full)
            raise ValueError(tr("the printer list was not saved: it is not a valid list of printers"))
    elif clean(api_key) and here["api_key"] != key:   # a new key typed for a saved U1
        store.update({"printers": [{**p, "api_key": key} if p is here else p for p in printers]})
    if use:   # a LAN U1 picked to use: off Snapmaker Cloud too, or the tab would stay on the cloud U1
        store.update({"active_printer": here["host"], "snapmaker_cloud": False})
    remember_origins(store, ip)
    publish_locations(store.effective())
    return here["host"]


def pending_moves():
    """The held moves for the page's banner, its words in the language in use (they cost the page nothing)."""
    return [{"name": m["name"], "old": m["old"], "ip": m["ip"], "text": tr(HELD_TEXT) % (m["name"] or "U1", m["ip"], m["old"]),
             "yes": tr("Accept"), "no": tr("Ignore")}
            for m in _pending.values()]


def accept_move(store, ip):
    """Worker thread, after allow_found: the owner accepted the held move to ip, applied as a search applies one.
    Returns the printer's new host. ValueError (shown) when no move to ip is waiting."""
    global _pending
    with _scan_lock:
        held = _pending.get(ip)
        if held is None:
            raise ValueError(tr(NOT_OFFERED))
        _pending = {k: v for k, v in _pending.items() if k != ip}
        _apply_scan(store, [{"ip": ip, "name": held["name"], "serial": held["serial"], "confirmed": True}], merge=True, held=False)
    return next((p["host"] for p in store.effective()["printers"] if discover.host_name(p["host"]) == ip), held["old"])


def ignore_move(ip):
    """The owner ignored the held move to ip: dropped, and not raised again this session."""
    global _pending
    held = _pending.get(ip)
    if held is not None:
        _ignored.add((held["serial"], ip))
        _pending = {k: v for k, v in _pending.items() if k != ip}


def allow_found(ip):
    """UI thread: OrcaSlicer's dialog for a found U1 it does not let the plugin reach yet, for its scheme://host (every
    port and path). Raises ValueError (shown) when it was not offered or the user said no."""
    offered = ip in _scan["offers"]   # UI thread: never waits for a running search (a dict read is atomic)
    if not offered or not discover.lan_address(ip):
        raise ValueError(tr(NOT_OFFERED))
    if reachable(ip):
        return
    try:
        moonraker.ask_host_wide("http://" + ip, force=True)
    except PermissionError:
        raise ValueError(tr(NOT_ALLOWED) % ip) from None


def relocated(picked):
    """A saved printer that stopped answering, at the address a forced search now finds its serial at; None when it
    has no serial or was not found elsewhere."""
    if not picked or not picked.get("id"):
        return None
    store = get_store(None)
    try:
        scan_network(store, force=True)
    except Exception as e:   # no network: the upload's own error stands
        log("discovery failed: %r" % e)
        return None
    return next((p for p in store.effective()["printers"] if p.get("id") == picked["id"] and p["host"] != picked["host"]), None)


_model_id = ""


def data_dir():
    """OrcaSlicer's data folder, from where it installed this package (<data>/orca_plugins/...); "" when unknown."""
    return peers.data_root(os.path.abspath(__file__)) or peers.data_root(_storage_dir or "")


def resources_dir():
    """OrcaSlicer's bundled resources, as it finds them from its own binary (OrcaSlicer.cpp main): <app>/Contents/
    Resources on macOS, <exe folder>/resources on Windows, <bin>/../resources elsewhere; "" when not found."""
    exe = os.path.realpath(sys.executable or "")
    here = os.path.dirname(exe)
    for folder in (os.path.join(os.path.dirname(here), "Resources"), os.path.join(here, "resources"),
                   os.path.join(os.path.dirname(here), "resources")):
        if os.path.isdir(os.path.join(folder, "profiles")):
            return folder
    return ""


def model_profile_dirs():
    """Where the U1 machine profile is: the vendor profiles OrcaSlicer loaded (<data>/system), then its bundled ones."""
    data, res = data_dir(), resources_dir()
    return [d for d in (os.path.join(data, "system") if data else "", os.path.join(res, "profiles") if res else "")
            if d and os.path.isdir(d)]


def u1_model_id():
    """The U1's OrcaSlicer model_id (agent.model_id), worked out once: the loaded Snapmaker profile's, else the bundled
    one's, else by OrcaSlicer's version (app_info: UI thread only), else the 2.5 id. A worker thread without a profile
    gets the 2.5 id for now, and the UI thread works it out again."""
    global _model_id
    if _model_id:
        return _model_id
    dirs, ui = model_profile_dirs(), threading.current_thread() is threading.main_thread()
    from_profile = agent.model_id(dirs, "") if any(agent.profile_model_id(os.path.join(d, agent.U1_PROFILE)) for d in dirs) else ""
    version = ""
    if not from_profile and ui:
        try:
            version = (orca.host.app_info() or {}).get("version", "")
        except Exception as e:   # no app_info on this OrcaSlicer
            log("OrcaSlicer version not read (%r)" % (e,))
    found = from_profile or agent.model_id((), version)
    if from_profile or ui:
        _model_id = found
        log("U1 model id: %s (%s)" % (found, "profile" if from_profile else "version %s" % (version or "unknown")))
    return found


def slicer_temp_root():
    """OrcaSlicer's per-user temp folder, where Print and Send write the sliced job (OrcaSlicer.cpp per_user_temp_dir):
    "<temp>/orcaslicer_<uid>" on macOS and Linux, "<temp>" on Windows."""
    base = _temp_base().rstrip("/\\") or os.sep
    return base if os.name == "nt" else os.path.join(base, "orcaslicer_%d" % os.getuid())


def _temp_base():
    """The temp folder from the environment, as boost's temp_directory_path (OrcaSlicer's) reads it. Never
    tempfile.gettempdir(): its first call writes a probe file in each candidate folder, and at registration, before
    request_permissions, OrcaSlicer's audit hook refuses that write, so activation failed on a new install."""
    names = ("TMP", "TEMP", "USERPROFILE") if os.name == "nt" else ("TMPDIR", "TMP", "TEMP", "TEMPDIR")
    if tempfile.tempdir:   # already worked out (by OrcaSlicer or a later call): no probe
        return tempfile.tempdir
    return next((os.environ[n] for n in names if os.environ.get(n)), "C:\\Windows\\Temp" if os.name == "nt" else "/tmp")


def job_read_grants():
    """Read grants for the sliced job: the realpath form first (/private/var/... on macOS), then as given."""
    out = []
    for form in (os.path.realpath(slicer_temp_root()), slicer_temp_root()):
        target = form.rstrip("/\\") + "/*"
        if target not in out:
            out.append(target)
    return out


def call_safely(key, fn, *args):
    """Run a host callback queued to OrcaSlicer's UI thread. Nothing may escape: an exception leaving a queued call
    ends OrcaSlicer (GUI_App::OnExceptionInMainLoop returns false)."""
    try:
        fn(*args)
    except Exception as e:   # pybind's error_already_set arrives as an Exception too; never re-raised
        try:
            log("host callback %s failed: %r" % (key, e))
        except Exception:
            pass


class U1Agent(pa.PrinterAgentBase):
    """Printer agent `u1control`: OrcaSlicer's Print / Send dialog and Device tab for the U1, with the same toolhead
    map, print options and G-code fixes as U1 print setup. Printer I/O runs on the agent's own threads."""

    def __init__(self):
        super().__init__()
        self._cb = {}
        self._lock = threading.Lock()
        self.selected = ""
        self.dev_id, self.host, self.api_key = "", "", ""
        self.client = None
        self.view = None
        self.firmware = ""
        self._bridged_preset = ""            # a bridged connection's printer preset (UI thread, connect_printer)
        self._catalog = ([], "")             # (Spooler presets, printer label) for tray ids: written on the UI thread only
        self._profiles = None                # Spooler's profiles.json: written by the poll thread only
        self._catalog_at = float("-inf")
        self._mine = []                      # user_presets(), for spools linked to one of them (orca_filament_preset)
        self._links = ([], {})               # (spools, {toolhead: spool id}) the agent read from Spoolman itself
        self._links_busy = threading.Lock()
        self._tray_log = {}                  # {toolhead: what the log last said about its tray preset}
        self._index = {}                     # preset_index(): compatible filament presets by name, written on the UI thread
        self._cards = (None, {}, float("-inf"))        # (what the heads hold, {toolhead: preset its card shows}, when read)
        self.base = ""
        self.camera_url = ""                 # the Device tab's camera (agent.camera_source), read at each connect
        self.camera_mode = "None_"
        self._camera_watched = None          # time.monotonic() the Device tab last asked for the camera URL
        self._monitor_at = None              # time.monotonic() of the last camera.start_monitor
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._commands = queue.Queue()   # Device tab commands, run in order by one worker (_command_worker)
        self._worker = None
        self._polls = []   # status threads started (_start_poll): joined at unload before the cloud session closes
        self._unloaded = False

    def get_name(self):
        return AGENT_NAME

    def get_agent_info(self):
        use_language()
        return pa.AgentInfo(AGENT_ID, AGENT_NAME, VERSION, tr("Snapmaker U1 over Moonraker, by u1control"))

    def _settings(self):
        return get_store(self)

    # host callbacks: stored, may be None -------------------------------------------------------------
    def _store_cb(self, key, fn):
        with self._lock:
            if self._unloaded:   # nothing of OrcaSlicer's is kept (or called) after unload
                return OK
            self._cb[key] = fn
        return OK

    def set_on_ssdp_msg_fn(self, fn): return self._store_cb("ssdp", fn)
    def set_on_local_connect_fn(self, fn): return self._store_cb("local_connect", fn)
    def set_on_local_message_fn(self, fn): return self._store_cb("local_message", fn)
    def set_on_message_fn(self, fn): return self._store_cb("message", fn)
    def set_on_user_message_fn(self, fn): return self._store_cb("user_message", fn)
    def set_on_printer_connected_fn(self, fn): return self._store_cb("printer_connected", fn)
    def set_on_subscribe_failure_fn(self, fn): return self._store_cb("subscribe_failure", fn)
    def set_server_callback(self, fn): return self._store_cb("server_error", fn)
    def set_queue_on_main_fn(self, fn):
        global _queue_on_main
        _queue_on_main = fn   # also for the scripts' preset reads (on_ui_thread)
        return self._store_cb("queue_on_main", fn)

    def _emit(self, key, *args):
        """Call a host callback the way MoonrakerPrinterAgent dispatches: through queue_on_main when set."""
        with self._lock:
            fn, queue = self._cb.get(key), self._cb.get("queue_on_main")
        if fn is None:
            return
        try:
            if queue is not None:
                queue(lambda: call_safely(key, fn, *args))
            else:
                fn(*args)
        except Exception as e:
            log("host callback %s failed: %r" % (key, e))

    def _dev_id(self):
        with self._lock:
            return self.dev_id

    def _message(self, payload):
        self._emit("local_message", self._dev_id(), json.dumps(payload))

    # discovery and selection ---------------------------------------------------------------------------
    def _announce_host(self):
        """The U1 to list in the Device tab: the connected one, else U1 Control's own "host", else the selected U1
        printer preset's address; "" when there is none. OrcaSlicer lists printers before it connects."""
        with self._lock:
            host = self.host
        cfg = self._settings().effective()
        if not host and cloud_chosen(cfg) and self._preset_on_bridge():   # Snapmaker Cloud: the account's U1
            return snapcloud.HOST   # (connect_printer reaches it that way; a preset with a LAN address keeps that one)
        return host or host_of(clean(cfg.get("host"))) or self._preset_host()

    @staticmethod
    def _preset_on_bridge():
        """The selected U1 preset sends through the print bridge (as Automagic sets it up for Snapmaker Cloud)."""
        def read():
            bundle = orca.host.preset_bundle()
            preset = selected_u1_preset(bundle)
            return preset is not None and on_bridge(preset_value(bundle, preset, "print_host"))
        try:
            return bool(on_ui_thread(read))
        except Exception as e:
            log("agent: the selected printer's address is not readable (%s)" % e)
            return False

    @staticmethod
    def _preset_name():
        """UI thread: the selected U1 printer preset's name (its kept U1, direct_address), None if none."""
        try:
            preset = selected_u1_preset(orca.host.preset_bundle())
        except Exception as e:
            log("agent: the selected printer preset is not readable (%s)" % e)
            return None
        return None if preset is None else preset.name

    @staticmethod
    def _preset_host():
        """The selected U1 printer preset's address, read on OrcaSlicer's UI thread; "" (and why, in the log) if none."""
        def read():
            bundle = orca.host.preset_bundle()
            preset = selected_u1_preset(bundle)
            return None if preset is None else \
                host_of(direct_address(preset_value(bundle, preset, "print_host"), "", preset.name)[0])
        try:
            host = on_ui_thread(read)
        except Exception as e:
            log("agent: discovery lists nothing: the selected printer's address is not readable (%s)" % e)
            return ""
        if host is None:
            log("agent: discovery lists nothing: the selected printer is not a Snapmaker U1")
        elif not host:
            log("agent: discovery lists nothing: no U1 address set (set the printer preset's host to the U1's IP)")
        return host or ""

    def start_discovery(self, start, sending):
        host = self._announce_host() if start else ""   # never a network scan (MRA announce_printhost_device)
        if host:
            self._emit("ssdp", json.dumps({
                "dev_name": "Snapmaker U1", "dev_id": self.dev_id or host, "dev_ip": host,
                "dev_type": u1_model_id(), "dev_signal": "0", "connect_type": "lan", "bind_state": "free",
                "sec_link": "secure", "ssdp_version": "v1"}))
        return True

    def get_user_selected_machine(self):
        return self.selected

    def set_user_selected_machine(self, dev_id):
        self.selected = dev_id or ""
        return OK

    def bind_detect(self, dev_ip, sec_link, detect):
        detect.dev_id = self.dev_id if self.host and self.host == host_of(dev_ip) else dev_ip
        detect.dev_name, detect.model_id = "Snapmaker U1", u1_model_id()
        detect.version = self.firmware
        detect.connect_type, detect.bind_state = "lan", "free"
        return OK

    # connection -------------------------------------------------------------------------------------------
    def connect_printer(self, params):
        """UI thread: remember the printer and start the status thread (which does all the I/O)."""
        if self._unloaded:
            return ERR_INVALID_HANDLE
        given, key, port = clean(getattr(params, "host", "")), clean(getattr(params, "password", "")), getattr(params, "port", "")
        cloud = None
        bridged = on_bridge(given) or host_of(given) == snapcloud.HOST
        preset = (self._preset_name() or "") if bridged else ""   # its kept U1 (direct_address), for _bridge_target too
        if bridged:   # through the print bridge: the U1 it sends to by default (followed by _poll: _bridge_target)
            cfg = self._settings().effective()
            cloud = cloud_client(cfg)   # Snapmaker Cloud with the account's U1 chosen: that one, through the account
            signed_out = cloud is None and (cloud_chosen(cfg) or host_of(given) == snapcloud.HOST)
            # signed out: no client until a sign-in (never the LAN U1 instead)
            (given, key), port = ((snapcloud.HOST, ""), "") if cloud is not None or signed_out \
                else (direct_address(given, key, preset), "")
        host = host_of(given)
        if not host or not getattr(params, "dev_id", ""):
            return ERR_INVALID_HANDLE
        self.disconnect_printer()
        _agent_seen()   # OrcaSlicer uses us as the printer agent: its "Use printer agents" preference is on
        # the address as given: an https scheme or a reverse-proxy path prefix is part of how the U1 is reached
        base = base_url(given, port, bool(getattr(params, "use_ssl", False)))
        client = cloud or (Moonraker(base, key, timeout=5) if host != snapcloud.HOST else None)
        try:
            if client is not None and cloud is None:
                remember_origins(self._settings(), base)
        except Exception as e:   # only the next load's permission request misses it
            log("network permission: can't remember %s (%s)" % (base, e))
        self._catalog_at = float("-inf")   # the first push re-reads Spooler's profiles.json
        with self._lock:   # one step: a reader under the lock never sees the new printer with the old one's id
            self.dev_id, self.host, self.api_key, self.base = params.dev_id, host, key, base
            self._bridged_preset = preset
            self.firmware = ""   # another printer, or the same one updated meanwhile
            self.client = client
            self._stop = threading.Event()
            stop = self._stop
        self._links = ([], {})   # another printer's links never reach this one's trays
        self._refresh_catalog()
        self._start_poll(stop, client, bridged)
        return OK

    def _start_poll(self, stop, client, bridged):
        t = threading.Thread(target=self._poll, args=(stop, client, bridged), name="u1control-agent", daemon=True)
        with self._lock:
            if self._unloaded:   # never a status thread (nor a cloud session) after unload
                return
            self._polls = [p for p in self._polls if p.is_alive()] + [t]
        t.start()

    def _bridge_target(self, client):
        """A bridged connection's U1 now, as (client, host, key, base), when it is no longer `client`: the account's
        printer chosen again, signed out (client None) or in again, Snapmaker Cloud turned on or off. None while
        unchanged; a LAN U1 stays (another one picked for a print meanwhile doesn't move the Device tab)."""
        if self._unloaded:   # unloading: never a new cloud session (cloud_client opens one)
            return None
        cfg = self._settings().effective()
        cloud = cloud_client(cfg)
        if cloud is not None or cloud_chosen(cfg):
            if (cloud is None and client is None) or (cloud is not None and getattr(client, "link", None) is cloud.link):
                return None
            return cloud, snapcloud.HOST, "", base_url(snapcloud.HOST)
        if client is not None and getattr(client, "remote", False) is not True:
            return None
        picked = bridge_default(cfg, preset_name=self._bridged_preset)
        if picked is None:
            return None if client is None else (None, "", "", "")
        return (Moonraker(base_url(picked["host"]), picked["api_key"], timeout=5), host_of(picked["host"]),
                picked["api_key"], base_url(picked["host"]))

    def _retarget(self, stop, target):
        """Hand a bridged connection over to its new U1 (_bridge_target): a new status thread, as connect_printer."""
        client, host, key, base = target
        with self._lock:
            if stop.is_set():
                return
            stop.set()   # this status thread and its camera reader end
            self.host, self.api_key, self.base, self.client = host, key, base, client
            self.firmware, self.view, self.camera_url, self.camera_mode = "", None, "", "None_"
            self._stop = threading.Event()
            new = self._stop
        self._links = ([], {})   # the old printer's links never reach the new one's trays
        if client is not None and getattr(client, "remote", False) is not True:
            try:
                remember_origins(self._settings(), base)
            except Exception as e:   # only the next load's permission request misses it
                log("network permission: can't remember %s (%s)" % (base, e))
        log("agent: now %s (print bridge's U1 changed)" % (getattr(client, "address", "") or "waiting for a sign-in"))
        self._start_poll(new, client, True)

    def disconnect_printer(self):
        with self._lock:
            self._stop.set()
            self.view, self.client, self.camera_url, self.camera_mode = None, None, "", "None_"
            self._monitor_at = None
            while True:   # queued commands were for this printer: drop them (the worker also checks the client)
                try:
                    if self._commands.get_nowait() is None:
                        self._commands.put(None)   # keep a pending worker stop
                        break
                except queue.Empty:
                    break
        self._wake.set()
        return OK

    def on_load(self):
        u1_model_id()   # a plugin callback: OrcaSlicer's version can be read here (app_info, UI thread only)
        try:
            removed = agent.sweep_jobs(self._work_dir())
        except Exception as e:   # no storage folder yet: nothing of ours to sweep
            log("agent: work files not checked (%s)" % e)
            return
        if removed:
            log("agent: removed %d work file(s) left by an earlier session" % removed)

    def on_unload(self):
        global _queue_on_main
        with self._lock:
            self._unloaded = True
            polls, self._polls = self._polls, []
        self.disconnect_printer()
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                self._commands.put(None)
            self._worker = None
            queue_fn = self._cb.get("queue_on_main")
            self._cb = {}   # OrcaSlicer's callbacks end with the plugin: no thread calls them after this
        if queue_fn is not None and _queue_on_main is queue_fn:
            _queue_on_main = None
        end = time.monotonic() + 2.0   # one deadline for them all: never 2 s each on the UI thread
        for t in polls:   # a status thread mid-round may be opening a cloud session: it ends first (_bridge_target)
            if t is not threading.current_thread():
                t.join(max(0.0, end - time.monotonic()))
        close_cloud()

    def _refresh_catalog(self):
        """UI thread, no I/O: re-read Spooler's presets (it adds its own at any time), then the toolheads' links
        from Spoolman on a thread of their own, so sync from AMS knows them without the tab ever opening."""
        try:
            presets, label = filament_catalog()
            mine = _user_presets_safe()
            cfg = self._settings().effective()
        except Exception as e:
            log("agent: filament presets not readable (%s); trays show generic presets" % e)
            return
        self._mine = mine
        self._catalog = (presets, label)
        try:
            self._index = preset_index()
        except Exception as e:   # the trays keep the Spooler, Snapmaker and Generic ids
            log("agent: filament presets not indexed (%s)" % e)
        with self._lock:
            host, client = self.host, self.client
        tracked = job_host(host, client)   # a Snapmaker Cloud U1 by its serial: its own Spoolman location
        known = settings.printer_locations(cfg, lan_default(cfg, host))
        name = job_label(tracked, "", cfg, known) if snapcloud.serial_of(tracked) else \
            next((p["name"] for p in known if settings.same_printer(p["host"], host)),
                 settings.printer_label(clean(cfg.get("printer_name"))))
        args = (clean(cfg.get("spoolman_url")), name, settings.other_labels(known, tracked))
        threading.Thread(target=self._load_links, args=args, name="u1control-links", daemon=True).start()

    def _load_links(self, url, printer_name, others=()):
        """Spools and links by Spoolman location ("<printer name> T<n>"), through the U1's own Spoolman link
        when it has one, else url."""
        with self._lock:
            client = self.client
        if client is None or not self._links_busy.acquire(blocking=False):
            return   # not connected, or the last read is still running
        try:
            smc = sm.Spoolman(url, client)
            smc.connect()
            spools = [sm.spool_view(s) for s in smc.spools()]
            links = (spools, sm.bindings_from_locations(spools, printer_name, others))
            with self._lock:
                if self.client is client:   # not another printer's since (connect_printer, _retarget)
                    self._links = links
        except Exception as e:   # no Spoolman, or it is down: keep the last links
            log("agent: Spoolman links for the Device tab not read (%s)" % e)
        finally:
            self._links_busy.release()

    def _bound_spools(self):
        """{toolhead index: Spoolman spool} for this U1's toolheads linked to spools: the tab's (up to date with
        every link made there, Extended Firmware's too) when it shows this U1, else the agent's own read: the links
        Extended Firmware keeps on the U1, or else Spoolman locations."""
        svc = _service
        spools, bindings = self._links
        tab = False
        with self._lock:   # one connection's address and view, never a reconnect's mix
            host, view = self.host, self.view
        if svc is not None:
            with svc.lock:
                if svc.target and _hostname(svc.target.host) == _hostname(host) and svc.spools:
                    spools, bindings, tab = list(svc.spools), dict(svc.bindings), True
        if not tab:
            ids = (view or {}).get("spool_ids")
            if isinstance(ids, list) and any(ids):   # Extended Firmware's own links, over Spoolman locations
                bindings = {t: sid for t, sid in enumerate(ids) if isinstance(sid, int) and sid > 0}
        by_id = {s["id"]: s for s in spools}
        return {h: by_id[sid] for h, sid in bindings.items() if sid in by_id}

    def _preferred(self):
        """preferred(head) for agent.push_status: the filament_id of the head's spool's preset, or ""."""
        with self._lock:
            on_main = self._cb.get("queue_on_main")
        if time.monotonic() - self._catalog_at >= CATALOG_EVERY:   # this thread may read files, not presets
            self._catalog_at = time.monotonic()   # a steady clock: setting the wall clock back never stops it
            folder = spooler_dir()
            profiles = spooler_bridge.read_json(folder, spooler_bridge.PROFILES_FILE)
            if not profiles and "profiles" not in _logged_once:
                _logged_once.add("profiles")
                log("agent: Spooler's profiles.json not read from %r" % (folder,))
            self._profiles = profiles or {}   # now: plain data; the queued refresh no longer carries (older) profiles
            if on_main is not None:
                on_main(lambda: call_safely("catalog", self._refresh_catalog))
        bound = self._bound_spools()
        (presets, label), profiles = self._catalog, self._profiles
        mine = self._mine

        if mine and on_main is not None:   # ponytail: no readable user preset at all -> no notice; Apply gives one
            for index, spool in bound.items():
                text = link_notice(index + 1, spool.get("orca_preset"), mine)
                if text:
                    on_main(lambda text=text: call_safely("notice", notify, text))

        cards, index = self._card_presets(bound), self._index

        def preferred(head):   # a linked standalone user preset, the Spooler preset, else the preset the card shows
            spool = bound.get(head["index"])
            fid = linked_filament_id(spool, mine) or spooler_bridge.tray_filament_id(spool, presets, profiles, label)
            card = trays.preset_filament(cards.get(head["index"]), index) if not fid else ("", "")
            seen = (spool and spool.get("id"), fid, bool(profiles), len(presets))
            if spool and self._tray_log.get(head["index"]) != seen:   # once per change: why a tray got its preset
                self._tray_log[head["index"]] = seen
                log("agent: T%d spool %s -> %s" % (head["index"] + 1, spool.get("id"), fid or
                    "no preset id (Spooler profiles %s, %d Spooler presets for %s)"
                    % ("read" if profiles else "not found", len(presets), label or "?")))
            return fid or card
        return preferred

    def _card_presets(self, bound):
        """{toolhead: the preset its card shows} (preset_matches, a plugin thread), read again when what the heads
        hold changes and every CATALOG_EVERY seconds (a remembered pick or a new preset)."""
        view, (held, names, at) = self.view, self._cards
        if not view:
            return {}
        now = (tuple((h["index"], h.get("loaded"), h.get("type"), h.get("sub_type"), h.get("vendor"), h.get("colour"),
                      (bound.get(h["index"]) or {}).get("id")) for h in view.get("heads") or []),
               json.dumps(view.get("rfid"), sort_keys=True, default=str))
        if now == held and time.monotonic() - at < CATALOG_EVERY:
            return names
        try:
            names = {m["head"]: m["name"] for m in preset_matches(view, bound.get, migrated_overrides(self._settings()))}
        except Exception as e:   # the trays keep the Spooler, Snapmaker and Generic ids
            if "cards" not in _logged_once:
                _logged_once.add("cards")
                log("agent: toolhead presets not matched (%r); trays show generic presets" % e)
            names = {}
        self._cards = (now, names, time.monotonic())
        return names

    def _poll(self, stop, client, bridged=False):
        connected, thumb = False, (None, "", None)   # thumb: (file name, thumbnail URL, estimated_time), once per file
        logged_unreachable = False   # the current run of failed reads is in the log
        while not stop.is_set():
            try:
                target = self._bridge_target(client) if bridged else None
                if target is not None:
                    self._retarget(stop, target)
                    return
                if client is None:   # through the bridge: signed out of Snapmaker Cloud, or no default U1
                    raise PrinterError(tr(snapid.SIGNED_OUT if cloud_chosen(self._settings().effective())
                                          else NO_ADDRESS))
                if not self.firmware:
                    firmware = str((client.info() or {}).get("software_version") or "")
                    with self._lock:   # as the view below: never about the printer of an earlier connection
                        if stop.is_set():
                            return
                        self.firmware = firmware
                status = client.query(u1.STATUS_OBJECTS)
                view = u1.with_ace_labels(u1.summarize(status), client)
                # Extended Firmware keeps each head's Spoolman spool on the U1 itself: the trays know it with the tab shut
                view["spool_ids"] = (status.get("print_task_config") or {}).get("filament_spool_id")
                with self._lock:   # a disconnect or reconnect meanwhile: this answer is about the old printer
                    if stop.is_set():
                        return
                    self.view = view
                logged_unreachable = False
                remote = getattr(client, "remote", False) is True   # Snapmaker Cloud: no camera (the U1's web server)
                if not connected:
                    connected = True   # MRA perform_connection_async: ConnectStatusOk, then printer_connected
                    if not remote:
                        threading.Thread(target=self._read_camera, args=(stop, client), name="u1control-camera",
                                         daemon=True).start()   # never holds up the status push
                    dev_id = self._dev_id()
                    self._emit("local_connect", 0, dev_id, "0")
                    self._emit("printer_connected", dev_id)
                if view.get("filename") != thumb[0]:
                    got = self._thumbnail(client, view.get("filename"))
                    # no answer (a blip): asked again with the next status, never kept for the whole print
                    thumb = (view.get("filename") if got else None,) + (got or ("", None))
                view["estimated_time"] = thumb[2]
                self._message(agent.push_status(view, self._preferred(), thumb[1], u1_model_id()))
                if not remote:
                    self._keep_camera(stop, client)
            except Exception as e:
                if connected:
                    log("agent: the U1 stopped answering (%s)" % e)
                elif not logged_unreachable:
                    log("agent: the U1 did not answer the first status read (%s)" % e)
                logged_unreachable = True
                connected = False
                with self._lock:
                    if not stop.is_set():
                        self.view = None   # Device tab commands answer "not connected" instead of queueing
            self._wake.wait(AGENT_POLL)
            self._wake.clear()

    @staticmethod
    def _thumbnail(client, filename):
        """(The Device tab's picture of the file the U1 prints or printed last, or "" (no file, no thumbnail); the
        slicer's estimated_time of that file, or None); None when the printer gave no answer (read again later)."""
        if not filename:
            return "", None
        try:
            meta = client.metadata(filename.lstrip("/"))
            return agent.thumbnail_url(meta, filename, client.base or ""), meta.get("estimated_time")
        except Exception as e:   # no metadata (file gone, or not a print file): OrcaSlicer's placeholder
            log("agent: thumbnail of %s not read (%s)" % (filename, e))
            return ("", None) if getattr(e, "status", None) else None

    def _read_camera(self, stop, client):
        try:
            webcams = client.request("GET", "/server/webcams/list")
        except Exception as e:   # no webcam API (stock firmware): its own camera picture
            log("agent: webcam list not read (%s); the stock camera picture" % e)
            webcams = None
        mode, url = agent.camera_source(webcams, client.base or "")
        with self._lock:   # as the poll: never about an earlier connection's printer
            if not stop.is_set():
                self.camera_mode, self.camera_url = mode, url
        self._wake.set()

    def _keep_camera(self, stop, client):
        """Poll thread: while the Device tab shows the stock camera picture, ask the U1 to keep renewing it."""
        now = time.monotonic()
        with self._lock:
            stock = self.camera_url.endswith(agent.STOCK_CAMERA)
            if not stock or stop.is_set() or not agent.monitor_due(now, self._camera_watched, self._monitor_at):
                return
            self._monitor_at = now

        def start():
            try:   # registered for websocket clients only (as service._push_frame)
                client.ws_call("camera.start_monitor", {"domain": "lan", "interval": 0}, timeout=4)
            except Exception as e:
                log("agent: camera.start_monitor: %s" % e)
        threading.Thread(target=start, name="u1control-camera-monitor", daemon=True).start()

    def get_camera_stream_mode(self):
        return getattr(pa.CameraStreamMode, self.camera_mode, pa.CameraStreamMode.None_) if self.camera_url \
            else pa.CameraStreamMode.None_

    def get_camera_url(self):
        self._camera_watched = time.monotonic()   # OrcaSlicer asks on every Device tab update while it shows the U1
        return self.camera_url

    def command_start_camera(self, dev_id):
        """The Device tab's Play: renew the stock camera picture now rather than at the next keepalive."""
        with self._lock:
            self._camera_watched, self._monitor_at = time.monotonic(), None
        self._wake.set()
        return OK

    # Device tab commands ------------------------------------------------------------------------------------
    def send_message(self, dev_id, json_str, qos, flag):
        return self.send_message_to_printer(dev_id, json_str, qos, flag)

    def send_message_to_printer(self, dev_id, json_str, qos, flag):
        command = agent.parse_command(json_str)
        kind = command["kind"]
        if kind == "invalid":
            return ERR_INVALID_RESULT
        if kind == "unsupported":
            return agent.UNSUPPORTED
        if kind == "get_version":
            self._message(agent.version_reply(self.firmware))
            return OK
        if kind == "get_access_code":
            self._message(agent.access_code_reply(self.api_key))
            return OK
        if kind == "pushall":
            self._wake.set()
            return OK
        if kind == "noop":
            return OK
        with self._lock:
            client, view = self.client, self.view
        if client is None or view is None:
            return ERR_CONNECT
        if kind in URGENT_KINDS:   # never behind a long G-code line in the queue (as the tab's URGENT/DEDICATED)
            threading.Thread(target=self._run_command, args=(client, command), name="u1control-device-urgent",
                             daemon=True).start()
            return OK
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._command_worker, name="u1control-device", daemon=True)
                self._worker.start()
        self._commands.put((client, command))
        return OK

    def _command_worker(self):
        """One thread runs the Device tab's G-code lines and light switch in the order they came. A command queued
        for a printer that is no longer the connected one is dropped, never sent."""
        while True:
            item = self._commands.get()
            if item is None:
                return
            client, command = item
            with self._lock:
                current = self.client
            if client is not current:
                log("agent: Device tab %s dropped: the printer was disconnected" % command["kind"])
                continue
            self._run_command(client, command)

    def _run_command(self, client, command):
        kind, ok = command["kind"], False
        try:
            if kind == "pause":
                client.pause()
            elif kind == "resume":
                client.resume()
            elif kind == "stop":
                client.cancel()
            elif kind == "set_light":
                client.gcode(agent.LIGHT_ON if command["on"] else agent.LIGHT_OFF)
            elif kind == "gcode":
                if agent.guarded_line(command["script"]):   # home, heaters, fans: limits, and the U1's state
                    why = agent.line_refusal(command["script"], u1.summarize(client.query(u1.STATUS_OBJECTS)))
                    if why:
                        raise PrinterError(why)
                client.gcode(agent.device_script(command["script"]), timeout=DEVICE_GCODE_TIMEOUT)
            ok = True
        except Exception as e:
            log("agent: Device tab %s failed: %s" % (kind, e))
        if kind == "gcode":
            self._message(agent.gcode_reply(command["seq"], command["script"], ok))
        self._wake.set()

    # jobs (OrcaSlicer's job threads: blocking is fine) ---------------------------------------------------------
    def _job_client(self, params):
        """The printer the job names (PrintParams.dev_ip, as OrcaSlicer's Multi-device tab sends it), else the
        connected one. Never the connected U1 for a job that names another."""
        address = clean(getattr(params, "dev_ip", ""))
        address = "" if on_bridge(address) else address   # the bridge stands for the connected U1
        asked = host_of(address)
        with self._lock:
            connected, key, base, current = self.host, self.api_key, self.base, self.client
        host = asked or connected
        if not host:
            raise PrinterError(tr(NO_ADDRESS))
        if host == connected and getattr(current, "remote", False) is True:   # Snapmaker Cloud: the account's U1
            return host, "", current
        if host == snapcloud.HOST:   # the cloud printer, but this agent isn't connected through the account (any more)
            raise PrinterError(tr(snapid.SIGNED_OUT))
        if host != connected:   # another U1: its own address and key from the job
            key, base = clean(getattr(params, "password", "")), base_url(address)
        return host, key, Moonraker(base, key, timeout=10)

    def _remember_cloud(self, client):
        """Snapmaker Cloud's file storage and broker hosts a job reached: asked for at the next load (as the bridge)."""
        if getattr(client, "remote", False) is not True or not hasattr(client, "link"):
            return
        try:
            remember_origins(self._settings(), *client.link.account.origins)
        except Exception as e:
            log("network permission: Snapmaker Cloud hosts not remembered (%s)" % e)

    @staticmethod
    def _job_path(params):
        dst = clean(getattr(params, "dst_file", ""))
        return dst if dst and os.path.exists(dst) else clean(params.filename)

    @staticmethod
    def _progress(update_fn):
        last = [-1]

        def progress(sent, total):
            pct = int(sent * 100 / total) if total else 100
            if update_fn and pct != last[0]:
                last[0] = pct
                update_fn(STAGE_UPLOAD, pct, tr("Uploading G-code..."))
        return progress

    @staticmethod
    def _fail(update_fn, code, error):
        log("agent: job failed (%d): %s" % (code, error))
        if update_fn:
            update_fn(STAGE_ERROR, code, "U1: %s" % error)
        return code

    @staticmethod
    def _work_dir():
        return os.path.join(_storage_or_raise(), JOBS_DIR)

    def start_send_gcode_to_sdcard(self, params, update_fn, cancel_fn, wait_fn):
        use_language(self)
        client = None
        try:
            host, key, client = self._job_client(params)
            if getattr(params, "project_name", "") == "verify_job":   # PrintJob.cpp: a connectivity check only
                client.info()
                return OK
            if update_fn:
                update_fn(STAGE_CREATE, 0, tr("Preparing..."))
            options = self._settings().effective()
            agent.send_job(client, self._job_path(params), clean(params.project_name) or clean(params.task_name),
                           getattr(params, "plate_index", 1), options, VERSION, self._work_dir(),
                           self._progress(update_fn), cancel_fn)
        except agent.Cancelled:
            return ERR_CANCELED
        except Exception as e:
            return self._fail(update_fn, ERR_SG_UPLOAD, e)
        finally:
            self._remember_cloud(client)
        if update_fn:
            update_fn(STAGE_FINISHED, 100, tr("File uploaded"))
        return OK

    def start_local_print(self, params, update_fn, cancel_fn):
        use_language(self)
        if update_fn:
            update_fn(STAGE_CREATE, 0, tr("Preparing..."))
        if cancel_fn and cancel_fn():
            return ERR_CANCELED
        stage = ["prepare"]

        def on_stage(name):
            stage[0] = name
            if update_fn and name == "start":
                update_fn(STAGE_SENDING, 0, tr("Starting print..."))
        client = None
        try:
            host, key, client = self._job_client(params)
            options = self._settings().effective()
            with self._lock:   # a job OrcaSlicer's Multi-device tab names for another U1 goes there, no pick
                connected = self.host
            printers = settings.printer_choices(options, host, key) \
                if settings.same_printer(host, connected) and not getattr(client, "remote", False) else []
            index = printers.index(settings.chosen_printer(options, printers)) if printers else 0
            if printers and not settings.same_printer(printers[index]["host"], host):   # starts on the one picked last
                host, key = printers[index]["host"], printers[index]["api_key"]
                client = Moonraker(host, key, timeout=10)
            task = {"bed_leveling": getattr(params, "task_bed_leveling", False),
                    "flow_cali": getattr(params, "task_flow_cali", False),
                    "timelapse": getattr(params, "task_record_timelapse", False)}
            name = clean(params.project_name) or clean(params.task_name)
            job = agent.run_job(client, self._job_path(params), name,
                                getattr(params, "plate_index", 1), getattr(params, "ams_mapping", ""), options,
                                lambda view: U1PrintSetup._offered_prefs(options, view["options"]), task, VERSION,
                                self._work_dir(), self._progress(update_fn), cancel_fn, on_stage,
                                self._chooser(options, host, name, client, cancel_fn, printers, index),
                                switchable=bool(printers))
        except agent.Cancelled:
            return ERR_CANCELED
        except Exception as e:
            return self._fail(update_fn, ERR_LP_UPLOAD if stage[0] == "upload" else ERR_LP_PUBLISH, e)
        finally:
            self._remember_cloud(client)
        picked = (job.get("choice") or {}).get("printer")
        if picked:
            host, key = picked["host"], picked["api_key"]
        log("agent: sent %s to %s: %s" % (job["filename"], host, job["script"].replace("\n", " | ")))
        try:   # the print started: settings another window holds never fail it (as U1PrintSetup._postprocess)
            if job.get("choice"):
                remember_choice(self._settings(), options, job["choice"])
            self._settings().update({"printed_before": True})
            printer_name = remember_printer(self._settings(), options, printers, host)
        except settings.Busy as e:
            log("agent: options and printer not remembered (%s)" % e)
            printer_name = next((p["name"] for p in printers if settings.same_printer(p["host"], host)), "") \
                or options.get("printer_name")
        tracked = job_host(host, client)
        known = settings.printer_locations(options, lan_default(options, connected))
        others = settings.other_labels(known, tracked)
        try:
            service().remember_job(job["filename"], job["mapping"], job["filaments"], host=tracked,
                                   api_key=key, options={
                "printer_name": job_label(tracked, printer_name, options, known), "others": others,
                "spoolman_url": clean(options.get("spoolman_url")),
                "spoolman_report_usage": bool(options.get("spoolman_report_usage", True))})
        except Exception as e:   # the print runs; only the filament booking is lost
            log("agent: filament use not recorded: %r" % e)
        self._wake.set()
        show_tab_after_print()
        if update_fn:
            update_fn(STAGE_FINISHED, 100, tr("Print started"))
        return OK

    def _chooser(self, options, host, name, client, cancel_fn, printers=(), index=0):
        """prepare_gcode's choose: U1 print setup after OrcaSlicer's Print dialog, on this job thread, starting
        from the dialog's slots and options. None (OrcaSlicer's choice as is) when the setting is off."""
        def choose(view, filaments, mapping, prefs, lines, cfg):
            if not options["print_dialog"]:
                return None
            return open_setup(self._settings(), options, view, host, client, lines, cfg, filaments, mapping, prefs,
                              name, cancel_fn, keep_map=True, printers=printers, printer_index=index)
        return choose

    def start_local_print_with_record(self, params, update_fn, cancel_fn, wait_fn):
        return self.start_local_print(params, update_fn, cancel_fn)

    def start_print(self, params, update_fn, cancel_fn, wait_fn):
        return agent.UNSUPPORTED   # cloud printing: the U1 is driven over the LAN only

    def start_sdcard_print(self, params, update_fn, cancel_fn):
        """Print a file already on the U1 with the printer's own toolhead map and options."""
        name = os.path.basename(clean(getattr(params, "dst_file", "")) or clean(params.filename))
        use_language()
        try:
            multiace_preflight.refuse_staged_reprint(name)
            _, _, client = self._job_client(params)
            view = u1.summarize(client.query(u1.STATUS_OBJECTS))
            if u1.machine_busy(view):
                raise PrinterError(tr("the U1 is busy; wait for it to finish first"))
            if u1.multiace(view) and u1.map_left_over(view):
                raise PrinterError(tr(u1.MAP_LEFT_OVER))
            client.print_start(name)
        except Exception as e:
            return self._fail(update_fn, ERR_LP_PUBLISH, e)
        show_tab_after_print()
        if update_fn:
            update_fn(STAGE_FINISHED, 100, tr("Print started"))
        return OK

    # no binding or certificates on this printer -------------------------------------------------------------
    def check_cert(self): return OK
    def install_device_cert(self, dev_id, lan_only): return None
    def ping_bind(self, ping_code): return OK
    def bind(self, dev_ip, dev_id, dev_model, sec_link, timezone, improved, update_fn): return OK
    def unbind(self, dev_id): return OK
    def request_bind_ticket(self): return (OK, "")

    # filaments ----------------------------------------------------------------------------------------------
    def get_filament_sync_mode(self):
        return pa.FilamentSyncMode.Subscription

    def fetch_filament_info(self, dev_id, sync_mode=None):
        self._wake.set()   # the next push carries the toolheads
        return True


NO_ADDRESS = "no U1 address set: set the printer preset's host to the U1's IP"


# ====================================================================== plugin mesh and start wizard

FOUNDATION = "5.25.0"   # the ui-foundation tag mesh.py and wizard.py come from
MESH_FAMILY = "u1"      # the printers U1 Control publishes in the mesh
_mesh = None
_guide = None
_guide_lock = threading.Lock()
_fresh = False   # nothing of U1 Control's in its storage folder when it was activated: a new install
GUIDE_AFTER_INSTALL = True   # open the guide by itself after a new install (needs_setup)
GUIDE_THEME = "auto"   # the system's light or dark (Python has no host call for OrcaSlicer's own)
GUIDE_FILE = "wizard.json"
ART = {"light": "toolhead-light-256.webp", "dark": "toolhead-dark-256.webp", "mask": "toolhead-filament-mask-256.webp"}
OWN_FILES = ("settings.json", LEDGER_FILE, SPOOL_CACHE_FILE, bridge.KEY_FILE, filmatch.MATCHES_FILE, JOBS_DIR,
             "u1control-icon.png", GUIDE_FILE)


def _fresh_install(folder):
    """No file U1 Control writes in its storage folder yet (settings, ledger, spool cache, bridge key, matches, the tab
    icon, the guide's state): a new install, read before anything is written. People who already used U1 Control
    never see the guide by itself."""
    return bool(folder) and not any(os.path.exists(os.path.join(folder, name)) for name in OWN_FILES)


def needs_setup():
    """The guide opens by itself after install only on a new install with no printer set up yet. Settings only,
    read without keeping a store: never the presets (they may still be loading)."""
    if not _fresh:
        return False
    cfg = load_settings(None)
    return not (clean(cfg.get("host")) or cfg.get("printers"))


def _check_rows(host):
    """(rows, heads) for the guide's Connection step: the U1 answers, its toolheads (their colours for the art)."""
    try:
        about, loaded, heads = u1_report(Moonraker(host, clean(get_store(None).effective().get("api_key")), timeout=5))
    except Exception as e:
        return [(tr("U1 at %s") % host, False, str(e))], []
    return [(about, True, ""), (tr("Toolheads"), True, loaded)], [
        {"colour": h["colour"] if h["loaded"] else None, "label": "T%d" % (h["index"] + 1)} for h in heads]


def _send_rows():
    """The guide's Print and Send step: who fills in the U1 printer preset's address, and the print bridge."""
    cfg = get_store(None).effective()
    auto = bool(cfg.get("auto_add_pipeline"))
    rows = [(tr("U1 printer preset"), auto, tr("U1 Control fills in its address when you select it.") if auto
             else tr("Expert mode: set the preset's address yourself, or turn on its automation in Settings."))]
    if bridge_wanted(cfg):
        problem = bridge_problem()
        rows.append((tr("Print bridge"), not problem, problem or tr("Running: you pick the U1 in the print setup.")))
    else:
        rows.append((tr("Print bridge"), True, tr("Not needed with one U1: Print and Send go straight to it.")))
    return rows


def _printer_saved(host):
    """The guide set Settings > Printer address: Spooler's map, the next load's permission, and the tab follow it."""
    store = get_store(None)
    publish_locations(store.effective())
    remember_origins(store, host)
    page = _page_ref()
    if page is not None:
        page._post({"type": "selection_changed"})


def _guide_scan():
    """The guide's search, on its worker: the mDNS group was asked for first on the UI thread (_guide_ask)."""
    return scan_network(get_store(None), force=True)


def _guide_ask(args):
    """The guide window's thread (OrcaSlicer's UI thread), before its search: the mDNS group asked for there, as the
    tab's search does (GitHub #198). Off that thread OrcaSlicer refuses and asks later. ValueError (shown) on a no."""
    allow_search(get_store(None), True)


def _guide_ask_printer(args):
    """The guide window's UI thread, before its printer check (a worker): the printer's address asked for there."""
    host = clean(get_store(None).effective().get("host"))
    if host:
        try:
            allow_host(host)
        except PermissionError:
            raise ValueError(tr(NOT_ALLOWED) % host) from None


def _guide_ask_send(args):
    """The guide window's UI thread, before its Print and Send check: the print bridge's address."""
    ask_bridge()


GUIDE_BEFORE = {"find_printers": _guide_ask, "check_printer": _guide_ask_printer, "check_send": _guide_ask_send}


def guide_actions():
    return guide.actions(lambda: get_store(None), _guide_scan, _check_rows,
                         _send_rows, on_saved=_printer_saved)


def guide_art():
    """The toolhead art (light, dark, filament mask) as data: URLs, for the wizard window only; None when missing."""
    try:
        return {k: "data:image/webp;base64," + base64.b64encode(_asset(name)).decode("ascii") for k, name in ART.items()}
    except (OSError, TypeError) as e:
        log("setup guide: no toolhead art (%s)" % e)
        return None


class _HostUi:
    """orca.host.ui read when the guide opens, not at activation (the host is not touched while plugins load)."""

    def __getattr__(self, name):
        return getattr(orca.host.ui, name)


def make_guide(folder):
    return wizard.Wizard(guide.spec(), _HostUi(), os.path.join(folder, GUIDE_FILE), actions=guide_actions(), mesh=_mesh,
                         before=GUIDE_BEFORE,
                         lang=i18n.language(), theme=GUIDE_THEME, log=log, art=guide_art())


def open_guide():
    """Plugins > Run, Settings, another plugin's mesh request: the guide in the plugin's language now. False when it
    is already open, or with no storage folder for its state. (create_window queues the window on OrcaSlicer's UI
    thread, from any thread.)"""
    global _guide
    folder = _storage()
    if not folder:
        return False
    use_language()
    with _guide_lock:
        if _guide is not None and _guide.window is not None and wizard._is_open(_guide.window):
            return False
        _guide = make_guide(folder)
        _guide.ready()
        return _guide.open()


def on_mesh_request(request):
    """Another plugin asked (mesh mailbox): "wizard" opens the guide; the tab can't be brought forward from here."""
    if request.get("action") == "wizard":
        open_guide()


def _mesh_beat():
    """The presence thread, every few seconds: the other plugins' requests, and the U1s U1 Control knows."""
    m = _mesh
    if m is None:
        return
    for request in m.drain_inbox():
        on_mesh_request(request)
    link, svc = _link, _service
    target = getattr(svc, "target", None)
    live = target is not None and bool(getattr(svc, "last_view", None))
    printers = [{"host": p["host"], "name": p["name"], "family": MESH_FAMILY,
                 "connected": live and settings.same_printer(p["host"], target.host)}
                for p in (link.presence.locations if link is not None else [])]
    try:
        m.update(printers=printers)
    except (RuntimeError, TypeError, ValueError) as e:
        log("mesh: printers not published (%s)" % e)


def join_mesh(folder):
    """register_capabilities, before request_permissions: the mesh and the guide, writing nothing yet."""
    global _mesh, _guide, _fresh
    _fresh = _fresh_install(folder)
    _mesh = mesh.Mesh("u1control", "U1 Control", VERSION, peers.data_root(folder), foundation=FOUNDATION, log=log)
    try:   # the guide is a help: never in the way of the plugin itself
        _guide = make_guide(folder) if folder else None
    except Exception as e:
        log("setup guide not available (%r)" % (e,))
        _guide = None


def mesh_ready():
    """register_capabilities, after request_permissions: joined, and the guide opened once after a new install."""
    _mesh.ready()
    _mesh.join(caps={"printers": {"v": 1, "family": MESH_FAMILY}}, page={"kind": "tab"},
               wizard={"done": bool(_guide and _guide.state().get("done")), "version": guide.VERSION})
    if _guide is not None:
        if _fresh and GUIDE_AFTER_INSTALL:   # only a new install can need it: no waiting thread for anyone else
            _guide.activate(needs_setup)
        _guide.ready()


def leave_mesh():
    global _mesh
    m, _mesh = _mesh, None
    if m is not None:
        m.leave()
    if _guide is not None:   # unloaded: no guide window left behind
        _guide.close()


class SetUpU1Control(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Set up U1 Control"

    def execute(self):
        opened = open_guide()
        return orca.ExecutionResult.success(tr("The setup guide is open.") if opened else tr("The setup guide is already open."))


# ====================================================================== scripts

def _selected_u1():
    bundle = orca.host.preset_bundle()
    preset = bundle.current_printer_preset()
    host = clean(preset.config_value("print_host")) or clean(bundle.full_config_value("print_host"))
    key = clean(preset.config_value("printhost_apikey")) or clean(bundle.full_config_value("printhost_apikey"))
    cfg = get_store(None).effective()
    if cfg["snapmaker_cloud"]:   # the tab's U1 is the account's, whatever the preset says (a system preset can't be moved)
        cloud = cloud_client(cfg)
        if cloud is not None:
            return cloud
        if cloud_chosen(cfg):
            raise ValueError(tr(snapid.SIGNED_OUT))
        return snapcloud.Gateway()   # as the tab: Snapmaker Orca's read-only connection until a U1 is chosen
    if on_bridge(host) or host_of(host) == snapcloud.HOST:   # as the bridge sends: the account's U1 when chosen
        cloud = cloud_client(cfg)
        if cloud is not None:
            return cloud
        if cloud_chosen(cfg) or host_of(host) == snapcloud.HOST:
            raise ValueError(tr(snapid.SIGNED_OUT))
    host, key = direct_address(host, key, preset.name)
    if not host:
        raise ValueError(tr("Select your Snapmaker U1 printer and set its IP (Wi-Fi icon next to the printer)."))
    return Moonraker(host, key, timeout=5)


def on_ui_thread(fn):
    """fn() run on OrcaSlicer's UI thread through queue_on_main, from a worker thread (a script, a preset job); its
    result, or its exception raised here. Waits at most UI_WAIT seconds; on the main thread fn runs at once. Without queue_on_main (OrcaSlicer hands it only to a
    printer agent it has created) fn runs here: after start-up the presets are loaded, so this is the old behaviour,
    not the load-time race."""
    queue = _queue_on_main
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
    queue(lambda: call_safely("script", task))
    if not done.wait(UI_WAIT):
        raise TimeoutError(tr("OrcaSlicer did not answer in time; try again"))
    if "error" in box:
        raise box["error"]
    return box["value"]


class CheckConnection(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Check U1 connection"

    def execute(self):
        use_language()
        try:
            client = on_ui_thread(_selected_u1)
            info, ext_status = run_off_thread(lambda: (client.info(), ext.Extended(client).status()))
            heads = run_off_thread(lambda: u1.summarize(client.query(u1.STATUS_OBJECTS))["heads"])
        except Exception as e:
            return orca.ExecutionResult.skipped(tr("Couldn't reach the U1: %s") % e)
        return orca.ExecutionResult.success("%s. %s" % u1_lines(client.address, info, ext_status, heads))


def u1_lines(address, info, ext_status, heads):
    """(firmware line, toolheads line): Check U1 connection and the setup guide's Connection step."""
    fw = u1.detect_firmware(info, ext_status)   # as the tab does: the version alone misses some Extended builds
    loaded = ", ".join("T%d %s" % (h["index"] + 1, ("%s %s" % (h["type"], h["colour"] or "")).strip()
                                   if h["loaded"] else tr("not named") if h.get("unnamed") else tr("empty")) for h in heads)
    about = tr("U1 at %s (Extended Firmware %s)") if fw["kind"] == "extended" else tr("U1 at %s (official firmware %s)")
    return about % (address, fw["version"]), loaded


def u1_report(client):
    """(firmware line, toolheads line, heads) of the U1 `client` reaches, on the caller's thread. Network errors
    propagate."""
    info, ext_status = client.info(), ext.Extended(client).status()
    heads = u1.summarize(client.query(u1.STATUS_OBJECTS))["heads"]
    return u1_lines(client.address, info, ext_status, heads) + (heads,)


def spooler_dir():
    """Spooler's data folder, from the plugin's storage folder or, before OrcaSlicer gave it (it answers only inside a
    plugin callback), from where this plugin is installed: both are under <data dir>/orca_plugins."""
    try:
        return spooler_bridge.data_dir(_storage() or os.path.dirname(os.path.abspath(__file__)))
    except Exception:
        return ""


def spooler_keeping_slots():
    try:
        preset = orca.host.preset_bundle().current_printer_preset()
        labels = (clean(preset.config_value("printer_model")), clean(preset.name))
    except Exception:
        labels = ()
    return spooler_bridge.keep_slots_active(spooler_bridge.read_json(spooler_dir(), spooler_bridge.KEEP_SLOTS_FILE),
                                            time.time(), labels)


def filament_meta(full=True):
    """Spooler-relevant facts about every filament preset (colour and compatibility only when full)."""
    collection = orca.host.preset_bundle().filaments
    out = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        meta = {"name": preset.name, "bundle_id": getattr(preset, "bundle_id", "") or ""}
        if full:
            colours = (spooler_bridge.as_list(preset.config_value("default_filament_colour"))
                       or spooler_bridge.as_list(preset.config_value("filament_colour")))
            vendor = spooler_bridge.as_list(preset.config_value("filament_vendor"))
            meta.update(compatible_printers=spooler_bridge.as_list(preset.config_value("compatible_printers")),
                        colour=colours[0] if colours else "", vendor=vendor[0] if vendor else "")
        out.append(meta)
    return out


def filament_catalog():
    """(Spooler presets, printer label) for the Device tab's tray ids; UI thread, no I/O. Presets: the Spooler
    presets OrcaSlicer counts as compatible with the selected printer, the only ones its sync from AMS loads, as
    spooler_bridge.tray_filament_id meta."""
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    collection = bundle.filaments
    presets = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        # is_compatible defaults to False here and in user_presets: OrcaSlicer 2.5 binds it, and a host that doesn't
        # can't say a preset suits the printer, which sync from AMS (is_compatible) and a link both need.
        if (getattr(preset, "bundle_id", "") or "") != spooler_bridge.BUNDLE_ID or not getattr(preset, "is_compatible", False):
            continue
        first = lambda key: (spooler_bridge.as_list(preset.config_value(key)) or [""])[0]   # noqa: E731
        presets.append({"name": preset.name, "bundle_id": spooler_bridge.BUNDLE_ID, "vendor": first("filament_vendor"),
                        "colour": first("default_filament_colour") or first("filament_colour")})
    return presets, clean(printer.config_value("printer_model")) or printer.name


def preset_index():
    """UI thread, no I/O: the filament presets compatible with the selected printer, {name: {"file", "inherits",
    "user"}}, for trays.preset_filament."""
    collection = orca.host.preset_bundle().filaments
    out = {}
    for i in range(collection.size()):
        preset = collection.preset(i)
        if getattr(preset, "is_compatible", False):
            out[preset.name] = {"file": getattr(preset, "file", "") or "", "inherits": clean(preset.config_value("inherits")),
                                "user": bool(preset.is_user())}
    return out


def user_presets():
    """UI thread, no I/O: the filament presets a Spoolman preset link may name, the user's own (not system or
    default, not a plugin's `_local/` one) and compatible with the selected printer: [{"name", "file", "inherits"}]."""
    collection = orca.host.preset_bundle().filaments
    out = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        if preset.name.startswith("_local/") or not getattr(preset, "is_compatible", False) or not preset.is_user():   # default: filament_catalog
            continue
        out.append({"name": preset.name, "file": getattr(preset, "file", "") or "",
                    "inherits": clean(preset.config_value("inherits"))})
    return out


def _user_presets_safe():
    """user_presets(), or [] when OrcaSlicer won't answer (logged once): a link problem never stops the rest."""
    try:
        return user_presets()
    except Exception as e:
        if "user_presets" not in _logged_once:
            _logged_once.add("user_presets")
            log("user filament presets not readable (%r); Spoolman preset links are ignored" % e)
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
    preset = linked_preset((spool or {}).get("orca_preset"), presets)
    if not preset or preset["inherits"] or not preset["file"]:
        return ""
    path = preset["file"]
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        mtime = None
    cached = _file_ids.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, encoding="utf-8") as f:
            fid = json.load(f).get("filament_id")
        fid = fid.strip() if isinstance(fid, str) else ""
    except (OSError, ValueError, AttributeError) as e:
        log("agent: %s not readable (%s); the tray keeps its usual id" % (path, e))   # once per file version
        fid = ""
    _file_ids[path] = (mtime, fid)
    return fid


def link_notice(slot, name, presets):
    """The notice for a toolhead whose orca_filament_preset names no usable preset, once per name per session
    (Apply and AMS sync share it); "" when it is fine or was said already."""
    if not name:
        return ""
    if linked_preset(name, presets):
        _links_warned.discard(name)   # fixed: if it breaks again, say so again
        return ""
    if name in _links_warned:
        return ""
    _links_warned.add(name)
    if sum(p["name"].casefold() == name.casefold() for p in presets) > 1:
        return tr("T%d: several user presets match \"%s\" ignoring case; write the exact name. The usual preset is used") % (slot, name)
    return tr("T%d: no compatible user preset \"%s\" in OrcaSlicer, so the usual preset is used") % (slot, name)


def notify(text):
    """UI thread: an OrcaSlicer notification."""
    ui = orca.host.ui
    ui.push_notification(ui.NotificationLevel.RegularNotificationLevel, text)


_links_warned = set()   # orca_filament_preset names already given a notice, this session
_file_ids = {}          # preset file -> (mtime, filament_id) for linked_filament_id
_logged_once = set()


def spooler_state():
    """{"installed", "presets", "url"}: is the Spooler plugin around (its bundle, presets or settings file)?"""
    return dict(ui_read("spooler", _spooler_state, lambda: _spooler_state(host=False)))


def _remember_reads():
    """UI thread: what the page in the Device tab shows from OrcaSlicer, read now (ui_read keeps it)."""
    for read in (preset_address, spooler_state, pipeline_state):
        try:
            read()
        except Exception:   # kept as the answer too
            pass


def _spooler_state(host=True):
    """host=False: from Spooler's settings file only (the Device tab's page before the UI thread read the presets)."""
    ids, meta = [], []
    try:
        ids = list(orca.host.preset.bundles.list_ids()) if host else []
    except Exception:
        pass
    try:
        meta = filament_meta(full=False) if host else []
    except Exception:
        pass
    try:
        has_file = os.path.exists(os.path.join(spooler_dir(), spooler_bridge.SETTINGS_FILE))
    except Exception:
        has_file = False
    return {**spooler_bridge.detect(ids, meta, has_file), "url": spooler_bridge.URL}


def bound_spool_lookup(svc):
    """toolhead index -> the Spoolman spool bound to it (as the service last loaded it), or None."""
    def lookup(index):
        wanted = svc.bindings.get(index) if svc else None
        return next((s for s in (svc.spools if svc else []) if s["id"] == wanted), None)
    return lookup


def spooler_preference(presets, bound, printer_label=""):
    """`preference` hook for pick_filament_preset: the Spooler preset of the head's bound spool."""
    profiles = spooler_bridge.read_json(spooler_dir(), spooler_bridge.PROFILES_FILE)
    problem = spooler_bridge.profiles_problem(profiles)
    if problem:
        log("Spooler's %s can't be used (%s); matching presets by colour" % (spooler_bridge.PROFILES_FILE, problem))

    def prefer(names, head, tag):
        spool = bound(head["index"])
        return spooler_bridge.preset_for_spool(presets, spool, profiles, printer_label) if spool else None
    return prefer


def _sync_reads(with_printer=True):
    """UI thread: what sync_project needs from the presets, as plain data (filament_meta, the selected printer's
    name, inherits and model when with_printer, and user_presets)."""
    meta = filament_meta()
    if not with_printer:
        return meta, None, _user_presets_safe()
    printer = orca.host.preset_bundle().current_printer_preset()
    return meta, {"name": printer.name, "inherits": clean(printer.config_value("inherits")),
                  "model": clean(printer.config_value("printer_model"))}, _user_presets_safe()


# --- Remembered matches (matches.json, filmatch) ---------------------------------------------------------------------
# The preset picked by hand for what a toolhead holds (its Spoolman spool, RFID tag, SKU, or vendor + material +
# subtype) is kept in matches.json: Spooler's, shared with Spooler and Kobra Control, read first; U1 Control's own in
# its storage folder. Written to Spooler's while Spooler is installed, else to U1 Control's own.

def match_paths():
    """(paths to read, Spooler's first; the path to write, "" when there is none)."""
    shared = os.path.join(spooler_dir(), filmatch.MATCHES_FILE) if spooler_dir() else ""
    own = os.path.join(_storage(), filmatch.MATCHES_FILE) if _storage() else ""
    spooler_on = bool(shared) and os.path.isfile(os.path.join(spooler_dir(), spooler_bridge.SETTINGS_FILE))
    return [p for p in (shared, own) if p], shared if spooler_on else own


def migrated_overrides(store):
    """profile_overrides (hand-written pins) copied once into matches.json, which takes their place: {} once copied,
    the pins themselves while they couldn't be (pick_filament_preset still honours them then)."""
    cfg = store.effective()
    overrides = cfg.get("profile_overrides") or {}
    if cfg.get("overrides_migrated") or not overrides:
        return {}
    path = match_paths()[1]
    try:
        if not path:
            raise OSError("no folder to keep matches.json in")
        filmatch.remember(path, filmatch.overrides_as_matches(overrides))
    except Exception as e:
        log("profile_overrides not copied to matches.json yet (%r); still used as they are" % e)
        return overrides
    store.update({"overrides_migrated": True})
    log("profile_overrides copied to %s" % path)
    return {}


def _sub_words(text):
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _scoring_tag(head, tag, spool):
    """tag as the preset scoring reads it: when neither the printer nor the tag reports a sub-type, the sub-type words
    (filmatch.SUB_TYPE_WORDS) of the bound spool's name. Only for scoring: the remembered
    keys and pins keep the printer's own values. "Basic", which the scoring ignores, counts as no sub-type."""
    tag = tag or {}
    reported = _sub_words(tag.get("sub_type") or head.get("sub_type")) - {"basic"}
    if reported or not spool:
        return tag
    words = [w for w in re.findall(r"[a-z0-9]+", str(spool.get("name") or "").lower()) if w in filmatch.SUB_TYPE_WORDS - {"basic"}]
    return {**tag, "sub_type": " ".join(dict.fromkeys(words))} if words else tag


def _fits(name, head, tag):
    """A preset of the toolhead's material (filmatch scores it at all)."""
    return bool(filmatch.rank_filament_presets([name], head, tag))


def _match_context(bound, preset_preference=None):
    """What head_match needs, read once for every toolhead (from a plugin thread)."""
    meta, printer, mine = on_ui_thread(_sync_reads)
    if preset_preference is None and bound and printer is not None:
        presets = spooler_bridge.spooler_presets(meta, (printer["name"], printer["inherits"]))
        if presets:
            preset_preference = spooler_preference(presets, bound, printer["model"] or printer["name"])
    paths = match_paths()[0]
    return {"names": [m["name"] for m in meta], "colours": {m["name"]: m["colour"] for m in meta}, "mine": mine,
            "preference": preset_preference, "printer": (printer or {}).get("model") or (printer or {}).get("name") or "",
            "stores": [filmatch.load_matches(p) for p in paths]}


def head_match(ctx, head, tag, spool, overrides=None):
    """The preset sync_project applies to a toolhead, and why: {"name", "source", "score", "reasons", "confident",
    "candidates", "keys", "remembered_key"}. source: "linked" (the spool's orca_filament_preset), "remembered" (picked
    by hand; for a bound spool with a Spooler preset only one remembered for that spool or its tag), "spooler" (Spooler's
    preset of the bound spool), "auto" (the best score) or "none"."""
    tag = tag or {}
    names = ctx["names"]
    ranked = filmatch.rank_filament_presets(names, head, _scoring_tag(head, tag, spool), colours=ctx["colours"])
    keys = filmatch.toolhead_keys(head, tag, (spool or {}).get("id"))
    linked = linked_preset((spool or {}).get("orca_preset"), ctx["mine"])
    name, source, used = (linked["name"], "linked", "") if linked else ("", "", "")
    spooler_first = bool(spool and ctx["preference"] and ctx["preference"](names, head, tag))
    for key in keys if not name else ():
        if spooler_first and key.startswith("mat:"):
            break   # a bound spool's Spooler preset is more specific than a pick remembered for a whole vendor + material
        name = next((n for n in filmatch.recall(ctx["stores"], [key], ctx["printer"]) if n in names and _fits(n, head, tag)), "")
        if name:
            source, used = "remembered", key
            break
    if not name:
        pinned = override_name(names, head, tag, overrides)
        chosen = ctx["preference"](names, head, tag) if ctx["preference"] and not pinned else None
        name = pinned or (chosen if chosen in names else "") or (ranked[0]["name"] if ranked else "")   # pick_filament_preset, scored as ranked
        source = "remembered" if pinned else "spooler" if chosen and chosen == name else "auto" if name else "none"
    row = next((r for r in ranked if r["name"] == name), {})
    return {"name": name, "source": source, "score": row.get("score"), "reasons": row.get("reasons") or [],
            "confident": source != "auto" or filmatch.confident(ranked, filmatch.PRESET_MARGIN),
            "candidates": ranked[:MATCH_CHOICES], "keys": keys, "remembered_key": used}


MATCH_CHOICES = 5   # candidates the toolhead card offers


def _loaded_heads(heads, tags):
    for head in heads:
        tag = (tags[head["index"]] if head["index"] < len(tags or []) else None) or None
        if head["loaded"] or tag:
            yield head, tag


def preset_matches(view, bound, overrides=None):
    """[{"head", ...head_match, "shown"}] for each loaded toolhead (a plugin thread): what the toolhead cards show."""
    if not view:
        return []
    ctx = _match_context(bound)
    out = []
    for head, tag in _loaded_heads(view["heads"], view["rfid"]):
        spool = bound(head["index"]) if bound else None
        match = {k: v for k, v in head_match(ctx, head, tag, spool, overrides).items() if k != "keys"}
        out.append({"head": head["index"], **_with_shown(match)})
    return out


def _with_shown(match):
    """match with "shown", the name the card shows, on it and on each candidate (Spooler's presets as Spooler/<preset>);
    the page picks by the real name."""
    shown = spooler_bridge.shown_names([match["name"]] + [c["name"] for c in match["candidates"]])
    return {**match, "shown": shown[match["name"]],
            "candidates": [{**c, "shown": shown[c["name"]]} for c in match["candidates"]]}


def pick_preset(view, bound, index, name, overrides=None):
    """A toolhead card's Change: remember name for what toolhead `index` holds (its most specific key) on this
    printer; None forgets the choice made by hand. Raises ValueError for a preset that doesn't fit."""
    heads = (view or {}).get("heads") or []
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(heads):
        raise ValueError(tr("no such toolhead"))
    ctx = _match_context(bound)
    head = heads[index]
    tags = view.get("rfid") or []
    tag = (tags[index] if index < len(tags) else None) or None
    match = head_match(ctx, head, tag, bound(index) if bound else None, overrides)
    paths, write = match_paths()
    if name is None:
        for path in paths if match["remembered_key"] else ():
            filmatch.remember(path, {match["remembered_key"]: ""}, ctx["printer"])
            filmatch.remember(path, {match["remembered_key"]: ""})
        return
    if not isinstance(name, str) or name not in ctx["names"] or not _fits(name, head, tag or {}) or not match["keys"] or not write:
        raise ValueError(tr("that preset doesn't fit what T%d holds") % (index + 1))
    filmatch.remember(write, {match["keys"][0]: name}, ctx["printer"])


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
    ctx = _match_context(bound, preset_preference)
    notes = []

    def from_head(head, tag):
        spool = bound(head["index"]) if bound else None
        notice = link_notice(head["index"] + 1, (spool or {}).get("orca_preset"), ctx["mine"])
        if notice:
            notes.append(["note", notice])
        # the bound spool's colour first: it is the one the preset was picked for (a Spooler preset is per spool),
        # while a head whose colour was never set on the printer reports a default white
        return {"loaded": True, "type": (tag or {}).get("type") or head.get("type") or "",
                "preset": head_match(ctx, head, tag, spool, overrides)["name"],
                "colour": (spool or {}).get("colour") or (tag or {}).get("colour") or head["colour"]}

    if ace and ace.get("units"):
        printer = [{"loaded": False} for _ in range(4 * (max(u["index"] for u in ace["units"]) + 1))]
        for u in ace["units"]:
            for n, sl in enumerate((u.get("slots") or [])[:4]):
                if agent.ace_slot_loaded(sl):
                    slot = {"index": u["index"] * 4 + n, "loaded": True, "vendor": sl.get("brand") or "",
                            "type": sl.get("material") or "PLA", "sub_type": "", "colour": sl.get("colour")}
                    printer[slot["index"]] = {"loaded": True, "type": slot["type"], "colour": sl.get("colour") or "",
                                              "preset": head_match(ctx, slot, None, None, overrides)["name"]}
        direct = {h["index"] for h in agent.ace_direct_heads(ace, heads)}
        printer += [from_head(head, tag) for head, tag in _loaded_heads(heads, tags) if head["index"] in direct]
    else:
        printer = [{"loaded": False} for _ in range(max((h["index"] + 1 for h in heads), default=0))]
        for head, tag in _loaded_heads(heads, tags):
            printer[head["index"]] = from_head(head, tag)
    project = on_ui_thread(_project_filaments) or [{} for _ in printer]
    done, problems = projectsync.apply(projectsync.plan(printer, project, keep_positions=True), orca, log=log)
    return done, notes + problems


def _project_filaments():
    """UI thread: the project's filaments [{"preset", "colour"}], slot 1 first; None when this OrcaSlicer can't say
    (then every loaded toolhead's slot is set)."""
    try:
        bundle = orca.host.preset_bundle()
        names = list(bundle.current_filament_preset_names())
        colours = spooler_bridge.as_list(bundle.full_config_value("filament_colour"))
    except Exception as e:
        log("project sync: project filaments not read (%r)" % e)
        return None
    return [{"preset": n, "colour": colours[i] if i < len(colours) else ""} for i, n in enumerate(names)]


def sync_result(done, problems):
    """(one short line for the toast or Plugins > Run, its tone): projectsync's summary (no preset names, no raw errors),
    then a toolhead's unusable linked preset. success when it all went in, warn when something is left to do by hand,
    error only when a filament couldn't be set, info when nothing needed changing."""
    said = projectsync.summary(done, [p for p in problems if p[0] != "note"], i18n.language())
    notes = [p[1] for p in problems if p[0] == "note"]
    tone = {"ok": "success" if done else "info", "warn": "warn", "error": "error"}[said["severity"]]
    if notes and tone in ("success", "info"):
        tone = "warn"
    return " ".join([said["text"]] + notes), tone


class SyncHeadsToProject(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Sync U1 toolheads to project filaments"

    def execute(self):
        use_language(self)
        try:
            client = on_ui_thread(_selected_u1)
            view = run_off_thread(lambda: u1.with_ace_labels(u1.summarize(client.query(u1.STATUS_OBJECTS)), client))
        except Exception as e:
            return orca.ExecutionResult.skipped(tr("Couldn't reach the U1: %s") % e)
        overrides = migrated_overrides(get_store(self))
        done, problems = sync_project(view["heads"], view["rfid"], overrides, bound=bound_spool_lookup(_service),
                                       **ace_arg(view))
        return orca.ExecutionResult.success(sync_result(done, problems)[0])


# Snapmaker Orca's U1 process values that upstream 2.5 sets differently (fork profiles, 2026-10).
FORK_PROCESS_TUNING = (
    ("wall_generator", "classic"),
    ("precise_outer_wall", "0"),
    ("tree_support_branch_angle_organic", "45"),
)


def tuning_changes(preset_name, current):
    """[(key, old, new)] to bring the active U1 process preset to Snapmaker Orca's values.
    current: key -> value as the preset has it."""
    changes = [(k, current.get(k), v) for k, v in FORK_PROCESS_TUNING if str(current.get(k)) != v]
    # Upstream 2.5 bug: "0.18 Standard @Snapmaker U1 (0.6 nozzle)" ships layer_height 0.25.
    if preset_name.startswith("0.18 ") and str(current.get("layer_height")) == "0.25":
        changes.append(("layer_height", "0.25", "0.18"))
    return changes


def _tuning_reads():
    """UI thread: (process preset name, tuning_changes) for the selected U1, or (None, []) when it is not a U1."""
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    if not is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
        return None, []
    process = bundle.current_process_preset()
    keys = [k for k, _ in FORK_PROCESS_TUNING] + ["layer_height"]
    return process.name, tuning_changes(process.name, {k: bundle.full_config_value(k) for k in keys})


class ApplyForkTuning(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Apply Snapmaker Orca U1 process tuning"

    def execute(self):
        use_language()
        try:
            name, changes = on_ui_thread(_tuning_reads)   # the presets are read on the UI thread; the write below not
        except TimeoutError as e:
            return orca.ExecutionResult.skipped(str(e))
        if name is None:
            return orca.ExecutionResult.skipped(tr("Select a Snapmaker U1 printer first."))
        if not changes:
            return orca.ExecutionResult.success(tr("\"%s\" already matches Snapmaker Orca.") % name)
        listing = "\n".join("  %s: %s -> %s" % c for c in changes)
        if orca.host.ui.message(tr("Change the process preset \"%s\" to Snapmaker Orca's U1 values?\n\n%s\n\n"
                                "The preset stays unsaved until you save it.") % (name, listing),
                                title="U1 Control", buttons="yes_no", icon="question") != "yes":
            return orca.ExecutionResult.skipped(tr("No changes made."))
        tx = orca.host.preset.process.begin_update("")
        for key, _, value in changes:
            tx.set(key, value)
        tx.commit()
        return orca.ExecutionResult.success(tr("Updated %d setting(s); save the preset to keep them.") % len(changes))


@orca.plugin
class U1Control(orca.base):
    def register_capabilities(self):
        # Network I/O runs on the plugin's own worker threads; downloads are saved under ~/Downloads/u1control.
        # "<folder>/*" covers the folder and every file in it (a bare folder only itself: each new .part and final
        # name was its own audited open, refused off the UI thread, GitHub #248). Nothing outside that folder.
        # The printer agent reads the sliced job from OrcaSlicer's temp folder (job_read_grants).
        # The printer and Spoolman are asked for once each, as scheme://host (every port and path on it): a runtime
        # approval only covers the exact URL it saw (GitHub #48).
        grants = {"threading": True, "fs_read": job_read_grants() + [os.path.join(d, agent.U1_PROFILE) for d in model_profile_dirs()]
                  + cloud_reads(self),
                  "fs_readwrite": [os.path.join(os.path.expanduser("~"), "Downloads", "u1control") + "/*"]}
        folder = _storage() or _package_storage()   # 2.5.3 answers storage() only once the callbacks run
        try:   # the guide's language: Settings', else OrcaSlicer's (read only: no store is kept before permissions)
            i18n.use(i18n.resolve(load_settings(self)["ui_language"], _host_language()))
        except Exception as e:
            log("language not read (%s)" % e)
        join_mesh(folder)
        # Only what the saved settings use (GitHub #198): a "no" to this one dialog stops the whole plugin. The rest is
        # asked for when its feature is first used, and a "no" there turns off that feature alone: OrcaSlicer's tools
        # at the first project sync (OrcaSlicer asks at that call), the mDNS group at the first search (allow_search),
        # 127.0.0.1 when a second U1 is saved (sync_bridge).
        network = network_grants(self)
        try:
            orca.request_permissions(**grants, network_http=network)
            _granted.update(network)
        except TypeError:   # without network targets: each URL is asked for when first used
            orca.request_permissions(**grants)
        # From here on the mesh and the guide may write (the presence file, the guide's state).
        mesh_ready()
        offer_mcp()
        orca.register_capability(U1ControlPage)
        orca.register_capability(U1PrintSetup)
        orca.register_capability(CheckConnection)
        orca.register_capability(SyncHeadsToProject)
        orca.register_capability(ApplyForkTuning)
        orca.register_capability(U1Agent)
        orca.register_capability(SetUpU1Control)
