"""OrcaSlicer glue: U1 Control tab, U1 print setup (slicing pipeline), the u1control printer agent and helper scripts."""

import base64
import hashlib
import json
import os
import pathlib
import pkgutil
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
import plugin_globals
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
PROJECT_SYNC_WAIT = 20   # seconds project_auto_sync waits for a fresh status of the U1, then for another preset edit
_project_seq = 0   # ProjectOpened, ProjectClosed and NewProject so far (project_changed): a sync stops on a change
_service_lock = threading.Lock()
_mcp = None   # mcp_ops.Ops once OrcaSlicer 2.6+ took U1 Control's operations for its MCP server
_link = None             # peers.SpoolerLink while the plugin is loaded (U1ControlPage.on_load .. on_unload)
LEDGER_FILE = "usage_ledger.json"
SPOOL_CACHE_FILE = "spool_cache.json"
SWAPS_FILE = "swap_times.json"
MAX_ORIGINS = 16   # printers and Spoolman addresses remembered for the load-time network permission
_store = None
_mem_store = None   # settings kept in memory while nothing can save them yet (get_store)
_store_lock = threading.Lock()
_page_ref = lambda: None   # the U1 Control tab once loaded (weakref)
_external_setup = None   # fixed at first registration until the plugin reloads
_pipeline_done = set()   # process presets whose U1 print setup write is running or failed this session (U1-029)
_host_done = set()       # printer preset plans running, failed or only told (a notice) this session: a written one
                         # is planned again on the next selection, so after OrcaSlicer's Discard it is offered again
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
    if message.get("type") == "video" and _service is not None:   # much data, only for the pages that show the camera:
        watching = _service.camera_pages()                        # it would push the replies out of another page's queue
        pages = pages if "device" in watching else None
        tab = tab if "tab" in watching else None
    if pages is not None and pages.channel.push(message):
        return
    rid = message.get("id") if message.get("type") == "reply" else None
    if isinstance(rid, str) and rid.startswith(pagehost.REPLY_PREFIX):   # the bridge stopped: that page is gone
        return
    if tab is not None:
        tab(message)


def _host_language():
    """OrcaSlicer's UI language (e.g. "pt_BR"): `orca.host.app_info()["language"]` on OrcaSlicer 2.5+ (UI thread only),
    else `orca.host.app_language` of the pre-release builds that had it, else None. The page maps it to a language it
    has and falls back to the browser's; an explicit choice on the page wins. The last answer is kept for the threads
    where OrcaSlicer doesn't give one (it only changes with a restart)."""
    global _host_lang
    if in_device():
        return _host_lang
    try:
        lang = orca.host.app_info().get("language")
    except Exception:   # no app_info, not a dict, or not the UI thread
        lang = None
    if not (isinstance(lang, str) and lang):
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
    kept, so later calls from anywhere get the same folder. Until then (registration, the setup guide it opens) the
    folder is worked out from the package's path, and not kept.
    """
    global _storage_dir
    if _storage_dir:
        return _storage_dir
    error = None
    try:
        _storage_dir = orca.host.plugin.storage() or None
    except Exception as e:
        error = str(e)
    folder = _storage_dir or _package_storage()
    if not folder and error is not None and error not in _logged_once:   # said once
        _logged_once.add(error)
        log("no storage folder (%s)" % error)
    return folder


def _package_storage(path=None):
    """The storage folder worked out from this package's path, as PluginManager::get_storage_dir names it: OrcaSlicer
    2.5.3 and later answer plugin.storage() only inside the plugin callbacks. The wheel runs from
    <data>/orca_plugins/<root>/__whl_extracted__, <root> being _subscribed/<user>/<key> for Orca Cloud's (data in
    plugin_data/<root>) and the wheel's file name for a local one (plugin_data/<name without .whl>). "" when not found.
    OrcaSlicer refuses plugins its .install_state.json, so that is never looked at. A new install's folder may not be
    made yet: it still counts (nothing is written before request_permissions)."""
    parts = pathlib.Path(os.path.abspath(path or __file__)).parts
    if "__whl_extracted__" not in parts:
        return ""
    root = os.path.join(*parts[:parts.index("__whl_extracted__")])
    data = peers.data_root(root)
    if not data:
        return ""
    plugins = os.path.join(data, "orca_plugins")
    rel = pathlib.Path(os.path.relpath(root, plugins)).parts
    if len(rel) == 3 and rel[0] == "_subscribed":
        key = rel
    elif len(rel) == 1 and rel[0] != os.pardir:
        key = (os.path.splitext(rel[0])[0],)
    else:
        return ""
    return os.path.join(plugins, "plugin_data", *key)


def load_settings(cap):
    """The saved settings at load, read only and kept nowhere: nothing is written before request_permissions."""
    folder = _storage()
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
                               spool_cache_path=os.path.join(folder, SPOOL_CACHE_FILE) if folder else None,
                               swaps_path=os.path.join(folder, SWAPS_FILE) if folder else None)
            _service.experimental = lambda: get_store(None).effective()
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


def _can_store_config(cap):
    return cap is not None and callable(getattr(cap, "get_config", None)) and callable(getattr(cap, "save_config", None))


def get_store(cap=None):
    """The shared settings store. The file lives in the plugin's storage folder; without one (cloud plugin, nobody
    signed in) it falls back to the config of `cap`, else of the loaded tab. With neither (the setup guide before the
    tab loads, orca.base) the settings stay in memory, and move to the first store that can save them."""
    global _store, _mem_store
    with _store_lock:
        if _store is not None:
            return _store
        try:
            store = settings.Store(os.path.join(_storage_or_raise(), "settings.json"), log=log)
        except Exception as e:
            if _mem_store is None:   # said once, not at every read while in memory
                log("settings: no storage folder (%s); using the plugin config" % e)
            target = cap if _can_store_config(cap) else _page_ref()
            if not _can_store_config(target):
                _mem_store = _mem_store or settings.Store(log=log)
                return _mem_store
            store = settings.Store(load=lambda: json.dumps(_cap_config(target).get("u1_settings") or {}),
                                   save=lambda text: target.save_config(
                                       json.dumps({**_cap_config(target), "u1_settings": json.loads(text)})), log=log)
        _store = store
        pending, _mem_store = _mem_store.raw() if _mem_store is not None else None, None
        if pending:
            try:
                _store.update(pending)
            except Exception as e:
                log("settings: what was set before they could be saved is lost (%s)" % e)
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
        if cfg["snapmaker_cloud"]:
            host, key, known, host_known = snapcloud.HOST, cloud_use(cfg), [], snapcloud.HOST
            if not key:
                if not gateway_enabled(cfg):
                    raise snapcloud.SetupRequired(cloud_setup_reason())
                key = snapcloud.GATEWAY_KEY
            else:
                serial = cfg["cloud_printer"]["sn"]   # its jobs and spool links are its own
            if serial:   # its own Spoolman location (moved to once); the LAN U1s' spools are never its own
                known, host_known = lan_locations(cfg), snapcloud.host_for(serial)
                name, moved_to = settings.cloud_names(cfg, serial, [p["name"] for p in known])
                if not moved_to and serial not in cfg["cloud_links_moved"]:   # a LAN U1 has the shared name: kept
                    _cloud_links_moved(serial)   # so prints and later starts use its own name too, whatever preset
                known = known + settings.printer_locations({**cfg, "printers": []})   # other cloud U1s
        else:
            cloudlink.configure(None, None, "")   # switching to LAN releases the account's broker for other windows
            host, key, choices = self._choices(cfg)
            known = settings.printer_locations(cfg, host)
            picked = settings.chosen_printer(cfg, choices)
            if picked:
                host, key, name = picked["host"], picked["api_key"], picked["name"] or name
            host_known = host
        return Target(host, key, settings.printer_label(clean(name)), clean(cfg.get("spoolman_url")),
                      bool(cfg["spoolman_auto"]), bool(cfg["spoolman_report_usage"]), bool(cfg["spoolman_write_printer"]),
                      settings.other_labels(known, host_known), serial, moved_to,
                      spoolman_mirror_location=bool(cfg["spoolman_mirror_location"]),
                      standby_corner=bool(cfg["standby_corner"]))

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
        page = "device" if browser else "tab"   # whose lease it is
        svc = service(self._post)
        try:
            if browser and kind in BROWSER_REFUSED:
                if kind == "sync_project" and data.get("auto"):   # RFID auto-sync: the tab does it
                    return
                raise TabOnly()
            if kind == "hello":
                use_language(self)
                self._post_held()   # the banner after the tab opens, a background search's held moves too
                problem = _preset_bridge_problem(self._config())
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
                svc.touch(camera=False, page=page)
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
                svc.touch(camera=data.get("camera"), screen=data.get("screen"), stock=data.get("stock") is True,
                          mse=data.get("mse") is True, page=page)
            elif kind == "frame_ack":
                svc.ack_frame()
            elif kind == "video_ack":     # the page took one payload of the camera's video
                svc.camera.video_ack()
            elif kind == "video_reset":   # its player needs the start of the stream again
                svc.camera.video_reset()
            elif kind == "video_error":   # its player can't play the stream: single pictures instead
                svc.camera.video_error()
            elif kind == "cmd":
                svc.touch()
                gen = data.get("gen")
                svc.submit(data.get("id"), data.get("cmd"), data.get("args") or {},
                           gen if isinstance(gen, int) and not isinstance(gen, bool) else None)
            elif kind == "sync_project":
                self._sync_project(svc, data.get("id"), data.get("auto"))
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
                job = data.get("job")
                self._fleet(data.get("id"), False, (str(data.get("host") or ""), data.get("action")),
                            job=job.copy() if isinstance(job, dict) else None)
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
                self._add_found(data.get("id"), ip, use, str(data.get("api_key") or ""), follow, data.get("offer"))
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
                update_preset = kind == "printers"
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
                    problem = _preset_bridge_problem(store.effective())
                    if problem:   # the second U1 needs the bridge: say now why it can't run
                        self._post({"type": "notice", "text": problem})
                else:
                    address = data.get("value")
                    if isinstance(address, str) and address.strip():
                        was_cloud = store.effective()["snapmaker_cloud"]   # a LAN U1 picked: the tab leaves the cloud
                        store.update({"active_printer": address.strip(), "snapmaker_cloud": False})
                        if was_cloud and not browser:   # the preset goes back to the bridge, as Cloud switched off
                            sync_bridge()
                            update_preset = True
                # Publish this snapshot before a quick preset write can deliver a newer list of printers.
                self._post(self._config_message())
                if update_preset:
                    self._auto_pipeline()
                self._post({"type": "selection_changed"})   # the page says hello again: the new printer
            elif kind == "save_settings":
                changes = dict(data.get("settings") or {})
                if changes.get("api_key") == "••••":
                    del changes["api_key"]  # the masked value the page was shown
                changes.pop("ai_control", None)   # only its own message changes it (Settings > AI assistants)
                changes.pop("preset_hosts", None)   # only host_plan keeps them, never the page
                if browser and set(changes) & {"printers", "bridge_used", "external_print_setup", "snapmaker_gateway"}:
                    raise TabOnly()
                if changes.get("external_print_setup") is True and not self._settings().path:
                    raise RuntimeError(tr("no storage folder"))   # registration can't read a page's private config
                if changes.get("cloud_printer"):
                    owner = cloud_owner(cloud_account())
                    pick = settings.clean_cloud_printer(changes["cloud_printer"])
                    if not owner or not pick or pick.get("owner") != owner:
                        raise snapcloud.SetupRequired(cloud_setup_reason())
                    changes["cloud_printer"] = {**pick, "owner": owner}
                before = self._settings().effective()
                if changes.get("cloud_printer") and before["snapmaker_cloud"]:
                    changes.setdefault("snapmaker_cloud", True)   # an explicit choice here after a peer changed mode
                after = self._settings().update(changes)
                old_label, new_label = (settings.printer_label(c.get("printer_name")) for c in (before, after))
                result = {"saved": True}
                try:
                    self._select(svc)
                except snapcloud.SetupRequired:
                    pass   # enabling account mode before signing in is the normal first step
                except Exception as e:   # saved, but the new settings name no usable U1
                    result["connect_error"] = str(e)
                if old_label.casefold() != new_label.casefold() and not any(   # U1-028: its links follow the name
                        p["name"] and settings.printer_label(p["name"]).casefold() == old_label.casefold()
                        for p in after["printers"]):   # a saved printer named so keeps its links
                    threading.Thread(target=self._move_links, args=(svc, old_label, new_label),
                                     name="u1control-printer-rename", daemon=True).start()
                self._post(self._config_message())
                self._post({"type": "reply", "id": data.get("id"), "result": result})
                if not browser:   # Snapmaker Cloud on or off, a cloud U1 chosen: the bridge first, as for "printers"
                    sync_bridge()
                    problem = _preset_bridge_problem(self._config())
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
                    identity = account.identity
                    owner = _cloud_owner(identity)
                    if not owner:
                        raise snapid.SignedOut(tr(snapid.SIGNED_OUT))
                    printers = account.devices(session=identity)
                    if identity != account.identity:
                        raise snapcloud.SetupRequired(cloud_setup_reason())
                    result = {"printers": [{**p, "owner": owner} for p in printers]}
                else:
                    cfg = self._config()
                    identity = account.identity
                    if cfg["snapmaker_cloud"]:
                        previous = cloudlink.configured_key()
                        if cloud_use(cfg) != previous:   # another window signed in, signed out or changed printers
                            self._post({"type": "selection_changed"})
                    result = {**cloud_state(account, gateway_enabled(cfg)), **cloud_account_view(account)}
                    if identity != account.identity:
                        raise snapcloud.SetupRequired(cloud_setup_reason())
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

    def _fleet(self, rid, camera, action=None, job=None):
        """Reply with fleet.summary of the printers the header's select offers, or with action=(host, name): run
        fleet.act on that one of them. One summary at a time: while one runs (a slow printer, a page that gave up and
        asked again) the last answer is the reply, so pool threads never pile up. A printer OrcaSlicer doesn't let the
        plugin reach (added this session) is not asked: its card says so and the page offers Allow (fleet_allow)."""
        named, active = self._fleet_printers()
        runs = service(self._post).print_runs

        def act():
            try:
                log("fleet: %s on %s" % (action[1], action[0]))
                result = fleet.act(named, action[0], action[1], same=settings.same_printer, job=job, runs=runs)
                self._post({"type": "reply", "id": rid, "result": result})
            except Exception as e:
                log("fleet action failed: %r" % e)
                self._post({"type": "reply", "id": rid, "error": str(e)})

        def poll():
            global _fleet_last
            try:
                cards = fleet.summary(named, active["host"] if active else "", camera,
                                      same=settings.same_printer, allowed=reachable, runs=runs)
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
        if discover.host_name(was["host"]) != discover.host_name(now["host"]):   # its printer preset follows (HOST_MOVED)
            _moved.pop(discover.host_name(now["host"]), None)   # an address reused: no longer an old one
            _moved[discover.host_name(was["host"])] = now["host"]
            self._auto_pipeline()
        svc.ledger.fill_api_key(usage.printer_ident(now["host"]), now["api_key"])
        publish_locations(cfg)
        old_label, new_label = settings.printer_label(was["name"]), settings.printer_label(now["name"])
        config = self._config_message()   # here: it reads OrcaSlicer's presets, which only the UI thread may

        def finish():
            self._move_links(svc, old_label, new_label)
            self._post(config)
            self._post({"type": "reply", "id": data.get("id"), "result": {"saved": True}})
            self._post({"type": "selection_changed"})
        threading.Thread(target=finish, name="u1control-printer-edit", daemon=True).start()

    def _move_links(self, svc, old_label, new_label):
        """A printer renamed: its Spoolman links ("<old> T<n>") follow. Any thread but the UI thread (Spoolman I/O).
        A move that fails is said on the page (U1-028), not only logged: the toolheads show no spools until then."""
        if old_label.casefold() == new_label.casefold():
            return
        try:
            log("printer renamed: %d spool links moved" % sm.relabel(svc._spoolman(), old_label, new_label))
        except Exception as e:   # Spoolman away: the links keep the old name until linked again
            log("printer renamed: spool links not moved (%r)" % e)
            self._post({"type": "notice", "text": tr(LINKS_NOT_MOVED) % (old_label, new_label, e)})

    def _discover(self, rid, force):
        store = self._settings()

        def job():
            try:
                offers, moved = scan_network(store, force, say=False)   # the reply's "moved" says them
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

    def _add_found(self, rid, ip, use, api_key="", follow=False, offer=None):
        """`follow`: Snapmaker Cloud was on (add_found turns it off): the preset goes back too (_auto_pipeline)."""
        store = self._settings()

        def job():
            try:
                host = add_found(store, ip, use, api_key=api_key, expected=offer)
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

    def _sync_project(self, svc, rid=None, auto=False):
        """Apply to project filaments: each loaded toolhead's preset and colour into the project (sync_project), on a
        plugin thread. rid: the header button's request, answered with a reply; None (the automatic ones) gets a
        notice. auto: the tab's automatic sync, "project" for project_auto_sync's, any other true value the RFID one's;
        it runs only while that setting is on, asked here and again around each write (the tab can post it with a
        config it had before), only for the U1 selected now. Any sync stops once the project changes (apply_heads)."""
        say, view, gen, seq = self._sync_reply(rid), svc.last_view, svc.generation, _project_seq
        key = auto and ("project_auto_sync" if auto == "project" else "rfid_auto_sync")

        def still():
            return seq == _project_seq and not svc.closed and (not key or svc.generation == gen and bool(
                self._settings().effective().get(key)))
        if key and not still():
            log("automatic project sync dropped: %s is off" % key)
            return
        if auto and spooler_keeping_slots():
            say(tr("Spooler is keeping slots synced"), tone="info")
        elif not view or (auto and view.get("heads_read") is not True):   # an automatic one never applies a partial read
            say(tr("No printer status yet; try again in a moment."), problems=1)
        else:
            overrides = migrated_overrides(self._settings())
            if not self._background(lambda: apply_heads(svc, view, overrides, say, still, seq, bool(key))):
                say(tr("Another preset update is running; try again in a moment."), problems=1)

    def _sync_reply(self, rid):
        def say(text, done=0, problems=0, tone="error"):
            if rid is None:
                self._post({"type": "notice", "text": text})
            else:
                self._post({"type": "reply", "id": rid,
                            "result": {"text": text, "done": done, "problems": problems, "tone": tone}})
        return say

    def _project_opened(self):
        """project_auto_sync, UI thread: a project was opened. The toolheads go to its filaments even when the tab was
        never opened. The selected U1 is chosen here (it reads the printer presets), then a plugin thread waits for a
        status of that U1 read after this opening and runs the header button's sync with it. A status from before
        (a spool changed since, another U1 selected) is never applied, and the result is dropped when another project
        opens or another U1 is selected during the wait."""
        global _project_seq
        _project_seq += 1
        seq = _project_seq
        if not self._settings().effective().get("project_auto_sync"):
            return
        say = self._sync_reply(None)
        if spooler_keeping_slots():
            say(tr("Spooler is keeping slots synced"), tone="info")
            return
        svc = service(self._post)
        try:
            self._select(svc)
        except Exception as e:   # no U1 selected, no address: nothing to apply
            log("project sync on opening skipped: %s" % e)
            return
        with svc.lock:
            gen, before = svc.generation, svc.last_view
        overrides = migrated_overrides(self._settings())
        svc.touch(page="tab")
        svc.submit(None, "connect", {})

        def current():   # still this opening, this U1 and this plugin load
            return seq == _project_seq and svc.generation == gen and not svc.closed

        def on():
            return bool(self._settings().effective().get("project_auto_sync"))

        def fresh():   # the latest status if it was read after the opening with every head's record (heads_read)
            view = svc.last_view
            return view if view is not before and (view or {}).get("heads_read") is True else None

        def run():
            deadline = time.monotonic() + PROJECT_SYNC_WAIT
            while current() and not fresh() and time.monotonic() < deadline:
                svc.touch(page="tab")   # keeps the service reading until a complete status read after the opening
                time.sleep(0.25)
            if not current():
                log("project sync on opening dropped: another project or U1 since")
                return
            if not fresh():
                log("project sync on opening: no complete status from the U1 in %d s" % PROJECT_SYNC_WAIT)
                return
            spools_by = time.monotonic() + 5   # the bound spools (Spoolman) come just after the first status
            while current() and not svc.spools and svc.bindings and time.monotonic() < spools_by:
                time.sleep(0.25)
            # The project's own event can be holding the lock (_auto_pipeline's preset edit): wait for it, never drop
            if not _presets_lock.acquire(timeout=PROJECT_SYNC_WAIT):
                log("project sync on opening: another preset update kept running")
                say(tr("Another preset update is running; try again in a moment."), problems=1)
                return
            try:
                # The waits may have taken long: ask again for Spooler (it waits on the UI thread too), then the
                # opening, the U1, the setting and the latest complete status, never the one seen before a wait
                try:
                    paused = on_ui_thread(spooler_keeping_slots)
                except Exception as e:   # not known: never risk two automations writing the same slots
                    log("project sync on opening: Spooler not checked (%r)" % e)
                    paused = True
                if paused:
                    say(tr("Spooler is keeping slots synced"), tone="info")
                    return
                view = fresh()
                if not current() or not view:
                    log("project sync on opening dropped: another project or U1, or no complete status, since")
                    return
                if not on():
                    log("project sync on opening dropped: turned off since")
                    return
                log("project sync on opening")
                # sync_project's preset reads wait on the UI thread too: checked again before it writes
                apply_heads(svc, view, overrides, say, lambda: current() and on(), seq)
            finally:
                _presets_lock.release()
        threading.Thread(target=run, name="u1control-project-sync", daemon=True).start()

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
        cfg["external_print_setup"] = _saved_print_options(cfg)["external_print_setup"]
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
        owner = cloud_owner(account)
        if (not owner or cfg["cloud_printer"].get("owner") != owner
                or (cfg["snapmaker_cloud"] and not self._settings().cloud_selected(cfg["cloud_printer"]))):
            cfg["cloud_printer"] = {}   # never show a stale choice as the active printer
        reason = tr(snapcloud.READ_ONLY) if gateway_enabled(cfg) else cloud_setup_reason()
        cfg["cloud_text"] = {**{k: tr(v) for k, v in snapcloud.TEXT.items()},
                             "read_only": "" if owner and cfg["cloud_printer"] else reason}
        cfg["multiace_text"] = {k: tr(v) for k, v in multiace_preflight.TEXT.items()}
        return {"type": "config", "settings": cfg, "automations": automations, "mode": cfg["mode"],
                "stored": {k: v for k, v in self._settings().raw().items() if k in settings.automagic_values()},
                "spooler": spooler, "version": VERSION, "pipeline": None if cfg["external_print_setup"] else pipeline_state(),
                "external_setup_active": bool(_external_setup) if self._settings().path else None,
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

    def _post_config_after_write(self, applied=None):
        """A worker finished a preset edit. Build the reply now, after any intervening Settings saves."""
        def send(cached=False):
            message = self._config_message()
            if cached and applied and (message["pipeline"] or {}).get("preset") == applied:
                message["pipeline"] = {"preset": applied, "on": True}
            self._post(message)

        queue = _queue_on_main
        if queue is not None:
            try:
                queue(lambda: call_safely("preset refresh", send))
                return
            except Exception as e:
                log("preset refresh could not be queued: %r" % e)
        # Without a printer agent there is no UI queue. Use the same cached host reads as the Device tab.
        was, _device.page = in_device(), True
        try:
            send(cached=True)
        finally:
            _device.page = was

    def _auto_pipeline(self):
        """UI thread (page messages, lifecycle events): presets are read here, only the writes run on a plugin
        thread."""
        cfg = self._config()
        if cfg["snapmaker_cloud"] and not _cloud_preset_ready(cfg):
            self._post(self._config_message())   # wait for a choice bound to this account in this window
            return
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
        if hplan is not None and hplan[2] in (HOST_ADDED, HOST_MOVED) and not cfg.get("auto_add_pipeline"):
            # Expert: say how, write nothing (U1-030: a U1 that moved too)
            self._post({"type": "notice", "text": tr(NO_PRESET_HOST) % hplan[1]["print_host"] if hplan[2] == HOST_ADDED
                        else tr(MOVED_BY_HAND) % (hplan[0], hplan[1]["print_host"])})
            hplan = None
        elif hplan is not None and not hplan[1]:   # a system preset: say how, never change it
            self._post({"type": "notice", "text": tr(hplan[2]) % hplan[3] if len(hplan) > 3 else tr(hplan[2])})
            hplan = None
        if plan is None and hplan is None:
            self._post(self._config_message())
            return
        _remember_reads()

        def job():
            applied = None
            try:
                applied = apply_pipeline(plan)
                if applied:
                    self._post({"type": "notice", "text": tr("U1 print setup added to %s; save the preset to keep it") % applied})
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
            self._post_config_after_write(applied)
        if not self._background(job):   # another preset edit is running: still say which preset is selected now
            if plan is not None:
                _pipeline_done.discard(plan[0])   # not written: offered again on the next event
            if hplan is not None:
                _host_done.discard((hplan[0], hplan[1].get("print_host", ""), hplan[2]))
            self._post(self._config_message())

    def on_lifecycle_event(self, event, ctx):
        kind = getattr(ctx, "msg", "")
        if event == orca.LifecycleEvent.DeviceSelected or (
                event == orca.LifecycleEvent.PresetSelected and kind == "printer"):
            _remember_reads()
            publish_locations(self._config())
            self._post({"type": "selection_changed"})
        opened = project_changed(event)
        if (event == orca.LifecycleEvent.PresetSelected and kind in ("print", "process", "printer")) or opened:
            self._auto_pipeline()
        if opened:
            self._project_opened()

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

EXTERNAL_SETUP = "U1 Control uploads are off for external print setup. Use a direct LAN preset with printer agents off."


def _saved_print_options(cfg):
    """A peer can save while this window waits for the UI. Never adopt its cloud selection."""
    return _store.print_options(cfg) if _store is not None else cfg


def external_setup(cfg):
    """Don't claim a second upload path during a change of owner, in either direction."""
    return _external_setup or _saved_print_options(cfg).get("external_print_setup") is True


def _preset_options():
    saved = _saved_print_options(get_store(None).effective())
    if _external_setup or saved["external_print_setup"] or not saved["auto_add_pipeline"]:
        return None
    if saved["snapmaker_cloud"] and (not cloud_chosen(saved)
            or (saved["cloud_printer"].get("owner") and not _cloud_preset_ready(saved))):
        return None
    return saved


def _cloud_preset_ready(cfg):
    pick = cfg["cloud_printer"]
    owner = cloud_owner(cloud_account())
    return bool(owner and pick.get("owner") == owner and get_store(None).cloud_selected(pick))


def ensure_pipeline(cfg):
    """pipeline_plan then apply_pipeline, on one thread (tests and callers that are already off the UI thread)."""
    return apply_pipeline(pipeline_plan(cfg))


def pipeline_plan(cfg):
    """UI thread: (process preset name, new slicing_pipeline_plugin value) when "U1 print setup" should be added to
    the selected U1 process preset (again on each selection when a Discard dropped it; a failed write is not
    retried this session), else None. Only reads presets: OrcaSlicer's
    preset bundle is read on the UI thread, never on a plugin thread."""
    if external_setup(cfg) or not cfg.get("auto_add_pipeline"):
        return None
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    if not is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
        return None
    name = bundle.current_process_preset().name
    value = settings.with_pipeline(bundle.full_config_value("slicing_pipeline_plugin"))
    if value is None or name in _pipeline_done:
        return None
    _pipeline_done.add(name)  # before trying: a failure must not retry on every event (apply_pipeline clears it)
    return name, value


def apply_pipeline(plan):
    """Plugin thread, never the UI thread (begin_update blocks until the UI thread has applied the change): write a
    pipeline_plan. Returns the preset name when it was added."""
    if plan is None:
        return None
    name, value = plan
    tx = orca.host.preset.process.begin_update("")
    # begin_update can wait on the UI. Both the selection and who manages it may have changed.
    if getattr(tx, "target_name", name) != name or _preset_options() is None:
        _pipeline_done.discard(name)
        return None
    tx.set("slicing_pipeline_plugin", value)
    if _preset_options() is None:
        _pipeline_done.discard(name)
        return None
    tx.commit()
    _pipeline_done.discard(name)   # written: a Discard that drops it again is planned again (U1-029)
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
MOVED_BY_HAND = "The U1 of %s moved: click the Wi-Fi icon next to the printer and enter %s"
BRIDGE_SYSTEM = ("To send to any of your U1s from OrcaSlicer, save a copy of the U1 printer preset and select it: "
                 "U1 Control leaves OrcaSlicer's own presets as they are")


def _preset_bridge(cfg):
    """A peer's version and key identify its bridge, not its cloud selection."""
    running = _bridge
    if running is None and (cfg.get("snapmaker_cloud") or _bridge_elsewhere != "window"):
        return None
    port = running.port if running is not None else bridge.DEFAULT_PORT
    try:
        key = bridge_key() if port else ""
    except OSError:
        return None
    return (bridge.address(port), key) if key else None


def _preset_bridge_problem(cfg):
    """Same explanation on opening the tab, saving settings and checking the guide. None if no bridge is needed."""
    if not bridge_wanted(cfg):
        return None
    problem = bridge_problem()
    if problem or not cfg.get("snapmaker_cloud") or _preset_bridge(cfg):
        return problem
    if _bridge is None:
        return tr("Print bridge") + " - " + tr("another OrcaSlicer window keeps it")
    return tr(bridge.KEY_UNREADABLE)


def host_plan(cfg):
    """UI thread: (printer preset name, {setting: value}, notice) for the selected U1 printer preset, else None.
    - Several saved U1s (Automagic): the preset sends through the print bridge, so OrcaSlicer's own upload reaches
      the U1 picked in the print setup, and its Printer Agent becomes u1control (OrcaSlicer's Moonraker agent would
      poll the bridge; no agent at all hides the filament sync button). Never a system preset: those get a notice instead (values {}).
    - The preset on the bridge but at most one saved U1: back to that U1's own address.
    - No address at all: Settings > Printer address, else the saved U1 in use (one found on the network). Without print_host OrcaSlicer greys out Print and
      offers only Export G-code (MainFrame::can_send_gcode), so U1 print setup never runs.
    A system preset is never changed: its plan has values {} and a notice (+ the notice's argument). Planned again
    on each selection once written (a Discard drops it); a notice or a failed write once per session. None when
    there is nothing to do."""
    cfg = _saved_print_options(cfg)
    if _external_setup or cfg.get("external_print_setup") is True or (cfg.get("snapmaker_cloud") and not cloud_chosen(cfg)):
        return None
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    if not is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits")):
        return None
    current = preset_value(bundle, printer, "print_host")
    plan = None
    endpoint = _preset_bridge(cfg)
    if cfg.get("auto_add_pipeline") and (len(cfg.get("printers") or []) >= 2 or cloud_chosen(cfg)) and endpoint:
        address, key = endpoint
        values = {"print_host": address, "printhost_apikey": key}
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
            own = {"host": current, "api_key": clean(preset_value(bundle, printer, "printhost_apikey"))}
            if plan[1] and current and not on_bridge(current) and not clean(cfg.get("host")) and not cfg.get("printers"):
                # its U1 is known from this preset alone: kept for this preset (never as Settings > Printer address,
                # which every preset would then use), so switching Snapmaker Cloud off gives it back (BRIDGE_REMOVED)
                plan += ({"preset_hosts": {settings.preset_key(printer.name): own}},)
            elif plan[1] and current and not on_bridge(current) and cfg.get("printers") \
                    and not any(settings.same_printer(p["host"], current) for p in cfg["printers"]) \
                    and not settings.same_printer(clean(cfg.get("host")), current):
                # U1-032: a U1 only this preset knew joins the saved printers (named after the preset), so the
                # print setup still offers it once the preset sends through the bridge
                plan += ({"printer": {"name": printer.name, **own}},)
    elif cfg.get("snapmaker_cloud"):
        return None   # a missing bridge must never offer or write a LAN address
    elif cfg.get("auto_add_pipeline") and on_bridge(current) and len(cfg.get("printers") or []) <= 1:
        own = kept_host(cfg, printer.name)
        direct = own or bridge_target(cfg)   # its own U1 first
        if direct and not getattr(printer, "is_system", False):
            plan = (printer.name, {"print_host": direct["host"], "printhost_apikey": direct["api_key"]}, BRIDGE_REMOVED)
    elif current and not on_bridge(current) and moved_to(current):
        if not getattr(printer, "is_system", False):
            plan = (printer.name, {"print_host": discover.with_host(current, moved_to(current))}, HOST_MOVED)
    elif not current and bridge_target(cfg) and getattr(printer, "is_system", False):
        plan = (printer.name, {}, NO_PRESET_HOST, bridge_target(cfg)["host"])   # U1-008: the address to type
    elif not current and bridge_target(cfg):   # Settings > Printer address, else the saved U1 in use (found ones)
        direct = bridge_target(cfg)
        values = {"print_host": direct["host"]}
        key = direct["api_key"]
        if key and not clean(printer.config_value("printhost_apikey")):
            values["printhost_apikey"] = key
        plan = (printer.name, values, HOST_ADDED)
    if plan is None:
        return None
    if plan[2] == BRIDGE_ADDED and cfg.get("snapmaker_cloud"):
        # The optional fourth item keeps the preset's own U1. Only the fifth identifies the planned cloud route.
        plan = (*plan[:3], plan[3] if len(plan) > 3 else None, settings.cloud_target(cfg))
    done = (plan[0], plan[1].get("print_host", ""), plan[2])
    if done in _host_done:
        return None
    _host_done.add(done)  # before trying: a failure must not retry on every event
    return plan


def _keep_own_u1(store, keep):
    """host_plan's 4th item kept: {"preset_hosts": {...}} for this preset, or {"printer": {...}} added to the saved
    printers. True when the store holds it afterwards."""
    if "printer" not in keep:
        return all(k in store.update(keep)["preset_hosts"] for k in keep["preset_hosts"])
    host = keep["printer"]["host"]
    saved = store.effective()["printers"]
    if not any(settings.same_printer(p["host"], host) for p in saved):
        saved = store.update({"printers": saved + [keep["printer"]]})["printers"]
    return any(settings.same_printer(p["host"], host) for p in saved)


def apply_host(plan):
    """Plugin thread (begin_update blocks until the UI thread applied it): write a host_plan into the selected
    printer preset, unsaved like a hand edit. Returns the preset name when written."""
    if plan is None or not plan[1]:
        return None
    name, values, notice = plan[:3]
    target = plan[4] if len(plan) > 4 else None

    def current():
        cfg = _preset_options()
        if cfg is None or settings.cloud_target(cfg) != target:
            return False
        if notice in (HOST_ADDED, BRIDGE_REMOVED):
            direct = (kept_host(cfg, name) if notice == BRIDGE_REMOVED else None) or bridge_target(cfg)
            return bool(direct and direct["host"] == values["print_host"]
                        and ("printhost_apikey" not in values or direct["api_key"] == values["printhost_apikey"]))
        if notice != BRIDGE_ADDED:
            return True
        return ((target is not None or len(cfg["printers"]) >= 2)
                and _preset_bridge(cfg) == (values["print_host"], values["printhost_apikey"]))

    tx = orca.host.preset.printer.begin_update("")
    if tx.target_name != name or not current():
        _host_done.discard((name, values.get("print_host", ""), notice))
        return None
    if len(plan) > 3 and plan[3]:   # the preset's own U1, kept before the preset loses it (host_plan)
        try:   # an address clean_preset_hosts/clean_printers refuses isn't kept: the preset then keeps it too
            kept = _keep_own_u1(get_store(None), plan[3])
        except Exception as e:   # another window holds the settings: the preset stays as it is, tried again later
            kept = False
            log("printer preset %s: its address could not be kept (%s)" % (name, e))
        if not kept:
            log("printer preset %s left on its own U1: its address could not be kept" % name)
            _host_done.discard((name, values.get("print_host", ""), notice))
            return None
    for k, v in values.items():
        tx.set(k, v)
    if not current():   # keeping the address or staging the edit may have waited for a peer
        _host_done.discard((name, values.get("print_host", ""), notice))
        return None
    tx.commit()
    for other in [d for d in _host_done if d[0] == name]:
        _host_done.discard(other)   # written (U1-029): planned again after a Discard, as is an earlier address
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
_bridge_elsewhere = ""   # its port is taken: "window" (another OrcaSlicer window's bridge serves this one) or "program"
_bridge_lock = threading.RLock()   # sync_bridge/stop_bridge; reentrant: OrcaSlicer's permission dialog may run events
BRIDGE_DOWN = "U1 Control's print bridge is not running (%s), so Print and Send can't reach the U1; restart OrcaSlicer " \
              "and allow its network access"


SETUP_SKIPPED = ("%s was busy during the print setup, so its print options and toolhead map were not sent: the file is "
                 "on the U1 and nothing was started; print it from Files")
PORT_TAKEN = ("another program uses port %d, so U1 Control's print bridge can't start and Print and Send can't reach "
              "the U1; close that program, then restart OrcaSlicer")
CLOUD_ROUTE = snapcloud.HOST + "/"   # bridge.route_line scope for the account's U1
CLOUD_MOVED = "the U1 picked in the print setup is no longer the one chosen in Settings > Snapmaker Cloud; send again"
ALLOW_THEN_SEND = "Allow the request OrcaSlicer shows, then send again"
LINKS_NOT_MOVED = "The spools linked to %s were not moved to %s (%s): link them again on the toolhead cards"


MAP_CHANGED = ("the U1's toolhead map changed during the upload; the file is on the U1, nothing was started. Check the "
               "toolheads, then print again")


Cancelled = agent.Cancelled   # one "the user said no" for the pipeline and the agent (nothing is sent)


COVER_TEXT = {"off": "left as sliced", "keep-warm": "keep warm", "weak": "weak cooling", "strong": "strong cooling"}


MULTIACE_BRIDGE_REQUIRED = "For multiACE head preflight use the U1 Control print bridge or printer agent, then send again"
MULTIACE_DEFERRED = "multiACE preflight is deferred to the upload; no filament was loaded and nothing started"


# OrcaSlicer's own upload to the preset's U1: Upload and Upload and Print look alike to the print setup, and the
# printer may start it once free during the upload, so a busy U1 gets nothing on that route.
BUSY_DIRECT = ("%s is busy (%s), so nothing was sent: OrcaSlicer sends straight to it here and could start the file as "
               "soon as it is free, without this print setup. Send it again when the U1 is free. With two or more "
               "printers in Settings > Printers, Print and Send go through U1 Control's print bridge, which stores a "
               "file for a busy U1 and never starts it")


UPLOAD_TIMEOUT = 15 * 60   # seconds U1 Control's own upload to a picked printer may take


SETUP_COMMANDS = ("spools", "set_filament", "bind_spool", "unbind_spool")   # Heads settings in the print setup


_show_tab_failed = False   # show_page failed once: logged then, not on every print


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


CHANGED_HEAD = "T%d changed after you chose the toolheads (%s); nothing was sent. Send again."


plugin_globals.current = plugin_globals.Globals(globals())   # read by plugin_bridge while it loads
sys.modules.pop((__package__ + "." if __package__ else "") + 'plugin_bridge', None)   # a fresh copy for every load of the plugin
from plugin_bridge import (  # noqa: E402,F401  (moved out to keep plugin.py under 150 kB)
    bridge_wanted, on_bridge, bridge_key, bridge_target, bridge_default, direct_address,
    cloud_route, _cloud_stored, _recheck_after_upload, _bridge_upload, sync_bridge, _sync_bridge,
    bridge_problem, stop_bridge, pipeline_state, _pipeline_state, _cover_text, U1PrintSetup,
    SentElsewhere, remember_printer, cover_fans, known_commands, printer_commands, setup_pa,
    setup_job, rfid_flags, setup_spools, doing, tell_experiments, remember_choice, open_setup,
    _run_setup_command, show_settings_tab, show_tab_after_print, _clean_answer, ask_setup, _post_top_view,
    _still_valid, setup_sent, setup_sent_line, _tail_lines, _route_hosts)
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
            + (["http://127.0.0.1"] if gateway_enabled(cfg) else []) + cloud_grants(cfg)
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
        folder = _storage()
        if folder:
            _cloud_account = snapid.Account(os.path.join(folder, ACCOUNT_FILE))
    return _cloud_account


def cloud_owner(account):
    """Bind a device choice to its account and region without keeping an email in settings."""
    return _cloud_owner(account.identity if account is not None else None)


def _cloud_owner(identity):
    if not identity:
        return ""
    region, email, _ = identity
    value = region + "\n" + email.strip().casefold()
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def gateway_enabled(cfg):
    """The optional read-only helper is never probed for a direct account."""
    if not cfg.get("snapmaker_cloud") or not cfg.get("snapmaker_gateway"):
        return False
    account = cloud_account()
    return account is None or not account.signed_in


def cloud_setup_reason():
    account = cloud_account()
    return tr(snapcloud.CHOOSE if account is not None and account.signed_in else snapid.SIGNED_OUT)


def cloud_use(cfg):
    """Point cloudlink at the signed-in account's chosen U1. The target's key names that printer and account, so a
    sign-in, sign-out or another choice makes a new client. An empty key means no account connection."""
    account, pick = cloud_account(), cfg["cloud_printer"]
    identity = account.identity if account is not None else None
    owner = _cloud_owner(identity)
    # Older settings have no account identifier. Confirm the printer once before using it again.
    sn = pick.get("sn") if cfg.get("snapmaker_cloud") and owner and pick.get("owner") == owner else ""
    if sn:
        store = get_store(None)
        if not store.cloud_selected(pick):
            sn = ""   # a different window changed the target; require an explicit new choice
    folder = os.path.join(os.path.dirname(account.path), "snapmaker_cloud") if sn else ""
    link = cloudlink.configure(account, sn or None, folder, pick.get("id", ""), pick.get("name", ""),
                               identity=identity, selected=(lambda: store.cloud_selected(pick)) if sn else None)
    # + the session: signed out and in again (same printer, same email) is a new Link the client must follow
    return link.target_key if link is not None else ""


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
    key = cloud_use(cfg)
    client = cloudlink.current() if key else None
    return client if client is not None and client.link.target_key == key else None


def cloud_account_view(account):
    """What the page may know of the account: never a token."""
    return {"signed_in": account.signed_in, "email": account.email, "region": account.region}


def cloud_state(account, gateway=False):
    """Settings chip for the direct connection or the optional read-only helper."""
    if not account.signed_in:
        if not gateway:
            return {"state": "sign_in", "text": tr(snapcloud.SIGN_IN_HERE)}
        state = snapcloud.Gateway().state()
        if state["state"] in ("not_running", "no_access"):   # no Snapmaker Orca to help: the sign-in here is the way
            return {**state, "text": tr(snapcloud.SIGN_IN_HERE)}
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
    """Snapmaker Orca's lock file (its local connection's port), for the load-time request when the setting is on and
    no account is signed in here (only then is Snapmaker Orca's connection read: cloud_state)."""
    try:
        wanted = gateway_enabled(load_settings(cap))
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
MOVED_NOTICE = "%s is now at %s"   # a saved printer followed its serial to a new address (_apply_scan)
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
    # A cloud hello can fail before the page receives its config. Even with a prior LAN grant, only
    # an explicit search in Settings should look for local printers while using the account.
    if not force and store.effective()["snapmaker_cloud"]:
        return False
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
    try:
        remember_origins(store, "http://" + discover.MDNS_GROUP)
    except Exception as e:   # only the next load's permission request misses it: the search goes on
        log("network permission: can't remember %s (%s)" % (discover.MDNS_GROUP, e))
    return True


AUTH_STATUS = (401, 403)
NEEDS_KEY = "the U1 at %s asks for a login: type its API key (Moonraker's API key) and try again"


def _saved_key(store, ip):
    """The API key of the saved printer at that address ("" for none): sent as X-Api-Key. Never by an mDNS serial:
    anything on the network can claim one, so a saved U1 at a new address is probed without its key."""
    return next((p["api_key"] for p in store.effective()["printers"] if discover.host_name(p["host"]) == ip), "")


def scan_network(store, force=False, search=None, probe=None, say=True):
    """Search the network for U1s; probe the reachable ones; saved printers follow their serial to a new address.
    Returns (offers, moved): the page's list ({ip, name, state, needs_allow}) and [(old, new)] saved printers that
    moved. At most one search per SCAN_EVERY seconds unless forced; meanwhile the last offers. say: each move is a
    notice on the open pages (False: the caller's reply says it, as the tab's own search does)."""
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
        return _apply_scan(store, found, say=say)
    finally:
        _scan_lock.release()


def _apply_scan(store, found, merge=False, held=True, say=True):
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
    if say and new is not None:   # every automatic move is said, whoever searched (U1-044)
        page = _page_ref()
        for ip, name in moved.items():
            to_pages({"type": "notice", "text": tr(MOVED_NOTICE) % (name, ip)}, page.post_message if page is not None else None)
    return offers, [{"name": name, "ip": ip} for ip, name in moved.items()] if new is not None else []


def add_found(store, ip, use=False, probe=None, api_key="", expected=None):
    """Worker thread, after allow_found: the U1 the user picked from the offers, saved (or a saved one followed to
    this address). Returns the saved printer's host. ValueError (shown) when it was not offered or is no U1."""
    probe = probe or (lambda ip, key="": discover.probe(Moonraker(ip, key, timeout=5)))
    with _scan_lock:
        offer = _scan["offers"].get(ip)
    # Another scan may have replaced the offer since the page showed it, including while permission was asked.
    if offer is None or (expected is not None and offer != expected) or (clean(api_key) and not offer.get("needs_key")):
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
        if _scan["offers"].get(ip) != offer:
            raise ValueError(tr(NOT_OFFERED))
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


plugin_globals.current = plugin_globals.Globals(globals())   # read by plugin_agent while it loads
sys.modules.pop((__package__ + "." if __package__ else "") + 'plugin_agent', None)   # a fresh copy for every load of the plugin
from plugin_agent import (  # noqa: E402,F401  (moved out to keep plugin.py under 150 kB)
    U1Agent)
NO_ADDRESS = "no U1 address set: set the printer preset's host to the U1's IP"


# ====================================================================== plugin mesh and start wizard

FOUNDATION = "6.2.1"   # the ui-foundation tag mesh.py and wizard.py come from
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
    cfg = _saved_print_options(get_store(None).effective())
    if _external_setup or cfg["external_print_setup"]:
        return [(tr("U1 printer preset"), False, tr(EXTERNAL_SETUP))]
    if cfg["snapmaker_cloud"]:
        if not _cloud_preset_ready(cfg):
            return [(tr("U1 printer preset"), False, cloud_setup_reason())]
        if not cfg["auto_add_pipeline"]:
            return [(tr("U1 printer preset"), False, tr(snapcloud.CLOUD_BRIDGE))]
    auto = bool(cfg.get("auto_add_pipeline"))
    rows = [(tr("U1 printer preset"), auto, tr("U1 Control fills in its address when you select it.") if auto
             else tr("Expert mode: set the preset's address yourself, or turn on its automation in Settings."))]
    if auto and _guide_preset["system"] and (bridge_wanted(cfg) or not _guide_preset["host"]):
        # U1-008: OrcaSlicer's own U1 preset is never changed: say what to do instead of a green row
        target = bridge_target(cfg)
        rows[0] = (tr("U1 printer preset"), False, tr(BRIDGE_SYSTEM) if bridge_wanted(cfg) else
                   tr(NO_PRESET_HOST) % target["host"] if target else
                   tr("Select your Snapmaker U1 printer and set its IP (Wi-Fi icon next to the printer)."))
    problem = _preset_bridge_problem(cfg)
    if problem is not None:
        if problem and cfg["snapmaker_cloud"]:
            return [(tr("Print bridge"), False, problem)]
        rows.append((tr("Print bridge"), not problem, problem or tr("Running: you pick the U1 in the print setup.")))
    else:
        rows.append((tr("Print bridge"), True, tr("Not needed with one U1: Print and Send go straight to it.")))
    return rows


def _printer_saved(host):
    """The guide set Settings > Printer address: Spooler's map, the next load's permission, and the tab follow it."""
    store = get_store(None)
    publish_locations(store.effective())
    try:
        remember_origins(store, host)
    except Exception as e:   # the address is saved already
        log("network permission: can't remember %s (%s)" % (host, e))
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


_guide_preset = {"system": False, "host": ""}   # the selected printer preset, read for the guide's Print and Send


def _guide_ask_send(args):
    """The guide window's UI thread, before its Print and Send check: the print bridge's address, and the selected
    printer preset (read here: never off the UI thread) for _send_rows."""
    ask_bridge()
    try:
        bundle = orca.host.preset_bundle()
        printer = bundle.current_printer_preset()
        u1_preset = is_u1_name(printer.config_value("printer_model"), printer.name, printer.config_value("inherits"))
        _guide_preset.update(system=bool(u1_preset and getattr(printer, "is_system", False)),
                             host=clean(preset_value(bundle, printer, "print_host")))
    except Exception as e:   # no preset to read: the row says what Automagic does
        log("setup guide: printer preset not read (%r)" % e)
        _guide_preset.update(system=False, host="")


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
        m.update(printers=printers, caps=mesh_caps(link))
    except (RuntimeError, TypeError, ValueError) as e:
        log("mesh: printers not published (%s)" % e)


def mesh_caps(link):
    """What U1 Control offers on the mesh: its printers, and "slot_links" (when it last linked or unlinked a spool),
    which Spooler 0.39.17+ reads from a mesh companion instead of its presence file (U1-001)."""
    return {"printers": {"v": 1, "family": MESH_FAMILY},
            "slot_links": link.slot_links() if link is not None else {"v": 1, "links": 0}}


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
    _mesh.join(caps=mesh_caps(_link), page={"kind": "tab"},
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


_links_warned = set()   # orca_filament_preset names already given a notice, this session
_file_ids = {}          # preset file -> (mtime, filament_id) for linked_filament_id
_file_misses = set()     # preset files linked_filament_id failed to read (read again next time)
_logged_once = set()


# --- Remembered matches (matches.json, filmatch) ---------------------------------------------------------------------
# The preset picked by hand for what a toolhead holds (its Spoolman spool, RFID tag, SKU, or vendor + material +
# subtype) is kept in matches.json: Spooler's, shared with Spooler and Kobra Control, read first; U1 Control's own in
# its storage folder. Written to Spooler's while Spooler is installed, else to U1 Control's own.


MATCH_CHOICES = 5   # candidates the toolhead card offers


# Snapmaker Orca's U1 process values that upstream 2.5 sets differently (fork profiles, 2026-10).
FORK_PROCESS_TUNING = (
    ("wall_generator", "classic"),
    ("precise_outer_wall", "0"),
    ("tree_support_branch_angle_organic", "45"),
)


plugin_globals.current = plugin_globals.Globals(globals())   # read by plugin_scripts while it loads
sys.modules.pop((__package__ + "." if __package__ else "") + 'plugin_scripts', None)   # a fresh copy for every load of the plugin
from plugin_scripts import (  # noqa: E402,F401  (moved out to keep plugin.py under 150 kB)
    _selected_u1, on_ui_thread, CheckConnection, u1_lines, u1_report, spooler_dir,
    spooler_keeping_slots, filament_meta, filament_catalog, preset_index, user_presets, _user_presets_safe,
    linked_preset, linked_filament_id, link_notice, notify, spooler_state, _remember_reads,
    _spooler_state, bound_spool_lookup, spooler_preference, _sync_reads, match_paths, migrated_overrides,
    _sub_words, _scoring_tag, _fits, _match_context, head_match, _loaded_heads,
    preset_matches, _with_shown, pick_preset, ace_arg, sync_project, _project_filaments,
    sync_result, SyncHeadsToProject, apply_heads, project_changed, tuning_changes, _tuning_reads, ApplyForkTuning)

@orca.plugin
class U1Control(orca.base):
    def register_capabilities(self):
        global _external_setup
        saved_external = False
        # Network I/O runs on the plugin's own worker threads; downloads are saved under ~/Downloads/u1control.
        # "<folder>/*" covers the folder and every file in it (a bare folder only itself: each new .part and final
        # name was its own audited open, refused off the UI thread, GitHub #248). Nothing outside that folder.
        # The printer agent reads the sliced job from OrcaSlicer's temp folder (job_read_grants).
        # The printer and Spoolman are asked for once each, as scheme://host (every port and path on it): a runtime
        # approval only covers the exact URL it saw (GitHub #48).
        grants = {"threading": True, "fs_read": job_read_grants() + [os.path.join(d, agent.U1_PROFILE) for d in model_profile_dirs()]
                  + cloud_reads(self),
                  "fs_readwrite": [os.path.join(os.path.expanduser("~"), "Downloads", "u1control") + "/*"]}
        folder = _storage()
        try:   # the guide's language: Settings', else OrcaSlicer's (read only: no store is kept before permissions)
            stored = load_settings(self)
            saved_external = stored.get("external_print_setup") is True
            i18n.use(i18n.resolve(stored["ui_language"], _host_language()))
        except Exception as e:
            log("language not read (%s)" % e)
        if _external_setup is None:
            _external_setup = saved_external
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
        # Set & Send 1.0.12 registers the same pipeline and script. Saved presets use the exact names.
        if not _external_setup:
            orca.register_capability(U1PrintSetup)
            orca.register_capability(CheckConnection)
        orca.register_capability(SyncHeadsToProject)
        orca.register_capability(ApplyForkTuning)
        orca.register_capability(U1Agent)
        orca.register_capability(SetUpU1Control)
