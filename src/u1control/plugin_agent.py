"""The printer agent `u1control` (OrcaSlicer's Print / Send dialog and Device tab).

Moved out of plugin.py so every module stays well under Orca Cloud's 150 kB review limit. Every plugin name
is read through P, the plugin module itself, so it behaves exactly as when it lived there (tests patch plugin names)."""

import json
import os
import queue
import threading

import towerless_ops
from plugin_globals import current as P   # the plugin's globals: set by plugin.py right before it imports this


class U1Agent(P.pa.PrinterAgentBase):
    """Printer agent `u1control`: OrcaSlicer's Print / Send dialog and Device tab for the U1, with the same toolhead
    map, print options and G-code fixes as U1 print setup. Printer I/O runs on the agent's own threads."""

    def __init__(self):
        super().__init__()
        self._cb = {}
        self._lock = threading.Lock()
        self._job_checks = {}
        self.selected = ""
        self.dev_id, self.host, self.api_key = "", "", ""
        self.client = None
        self.view = None
        self.firmware = ""
        self._bridged_preset = ""            # a bridged connection's printer preset (UI thread, connect_printer)
        self._refused_host = ""             # a short job without an ID cannot undo a failed reconnect
        self._announced = {}                 # (device id, LAN authority) -> base URL, "" if ambiguous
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
        return P.AGENT_NAME

    def get_agent_info(self):
        P.use_language()
        return P.pa.AgentInfo(P.AGENT_ID, P.AGENT_NAME, P.VERSION, P.tr("Snapmaker U1 over Moonraker, by u1control"))

    def _settings(self):
        return P.get_store(self)

    # host callbacks: stored, may be None -------------------------------------------------------------
    def _store_cb(self, key, fn):
        with self._lock:
            if self._unloaded:   # nothing of OrcaSlicer's is kept (or called) after unload
                return P.OK
            self._cb[key] = fn
        return P.OK

    def set_on_ssdp_msg_fn(self, fn): return self._store_cb("ssdp", fn)
    def set_on_local_connect_fn(self, fn): return self._store_cb("local_connect", fn)
    def set_on_local_message_fn(self, fn): return self._store_cb("local_message", fn)
    def set_on_message_fn(self, fn): return self._store_cb("message", fn)
    def set_on_user_message_fn(self, fn): return self._store_cb("user_message", fn)
    def set_on_printer_connected_fn(self, fn): return self._store_cb("printer_connected", fn)
    def set_on_subscribe_failure_fn(self, fn): return self._store_cb("subscribe_failure", fn)
    def set_server_callback(self, fn): return self._store_cb("server_error", fn)
    def set_queue_on_main_fn(self, fn):
        P._queue_on_main = fn   # also for the scripts' preset reads (on_ui_thread)
        return self._store_cb("queue_on_main", fn)

    def _emit(self, key, *args):
        """Call a host callback the way MoonrakerPrinterAgent dispatches: through queue_on_main when set."""
        with self._lock:
            fn, queue = self._cb.get(key), self._cb.get("queue_on_main")
        if fn is None:
            return
        try:
            if queue is not None:
                queue(lambda: P.call_safely(key, fn, *args))
            else:
                fn(*args)
        except Exception as e:
            P.log("host callback %s failed: %r" % (key, e))

    def _dev_id(self):
        with self._lock:
            return self.dev_id

    def _message(self, payload):
        self._emit("local_message", self._dev_id(), json.dumps(payload))

    # discovery and selection ---------------------------------------------------------------------------
    def _announce_host(self):
        """The U1 to list in the Device tab. A discovery address can become an explicit job destination."""
        return self._announcement()[0]

    def _announcement(self):
        """Keep the public address and id together with the URL that produced them, from a single read."""
        with self._lock:
            host, dev_id, base, bridged_preset = self.host, self.dev_id, self.base, self._bridged_preset
            if self._stop.is_set():
                host = dev_id = ""
        cfg = self._settings().effective()
        # A LAN picked by the bridge can still be waiting for _bridge_target to follow Cloud.
        if host and bridged_preset and cfg.get("snapmaker_cloud") and host != P.snapcloud.HOST:
            return "", "", ""
        if not host:
            base = self._discovery_address(cfg)
            host = P.host_of(P.clean(base).split("?", 1)[0].split("#", 1)[0])
        # A preset must never put user info, a path or a query into the public device address.
        if not P.settings.valid_address(host):
            return "", "", ""
        return host, dev_id or host, base

    def _discovery_address(self, cfg):
        fixed = P.clean(cfg.get("host"))
        if not cfg.get("snapmaker_cloud"):
            return fixed or self._preset_lan_address()

        # Never turn a bridge default into an explicit LAN address while this window awaits a Cloud choice.
        address = self._preset_print_host()
        if address is None:
            return ""
        preset_host = P.host_of(address)
        if P.on_bridge(address) or preset_host == P.snapcloud.HOST:
            return P.snapcloud.HOST if P.cloud_chosen(cfg) else ""
        return fixed or address

    @staticmethod
    def _preset_print_host():
        """Read the U1 preset once, before LAN resolution. An unreadable preset returns None, a missing one ""."""
        def read():
            bundle = P.orca.host.preset_bundle()
            preset = P.selected_u1_preset(bundle)
            return P.preset_value(bundle, preset, "print_host") if preset is not None else ""
        try:
            return P.on_ui_thread(read)
        except Exception as e:
            P.log("agent: the selected printer's address is not readable (%s)" % e)
            return None

    @staticmethod
    def _preset_name():
        """UI thread: the selected U1 printer preset's name (its kept U1, direct_address), None if none."""
        try:
            preset = P.selected_u1_preset(P.orca.host.preset_bundle())
        except Exception as e:
            P.log("agent: the selected printer preset is not readable (%s)" % e)
            return None
        return None if preset is None else preset.name

    @staticmethod
    def _preset_lan_address():
        """The selected U1 printer preset's address, read on OrcaSlicer's UI thread; "" (and why, in the log) if none."""
        def read():
            bundle = P.orca.host.preset_bundle()
            preset = P.selected_u1_preset(bundle)
            return None if preset is None else \
                P.direct_address(P.preset_value(bundle, preset, "print_host"), "", preset.name)[0]
        try:
            host = P.on_ui_thread(read)
        except Exception as e:
            P.log("agent: discovery lists nothing: the selected printer's address is not readable (%s)" % e)
            return ""
        if host is None:
            P.log("agent: discovery lists nothing: the selected printer is not a Snapmaker U1")
        elif not host:
            P.log("agent: discovery lists nothing: no U1 address set (set the printer preset's host to the U1's IP)")
        return host or ""

    @staticmethod
    def _announcement_routes(host, address):
        """The complete URL and the short spellings Orca can produce from it, without keys."""
        host = host.lower()
        routes = {host: ""}   # an unreadable source cannot authorize a connection to the proxy root
        try:
            base = P.moonraker.normalize_host(address)
        except P.PrinterError:
            pass
        else:
            url = P.urllib.parse.urlsplit(base)
            authority = url.netloc.lower()
            path = P.urllib.parse.unquote(url.path)
            ambiguous = path.startswith("//") or any(part in (".", "..") for part in path.split("/"))
            # A connected host can lack the port Orca supplied separately.
            if (authority in (host, f"{host}:{url.port}") and P.settings.valid_address(base)
                    and not ambiguous and not P.re.search(r"%(?![0-9a-fA-F]{2})", url.path)):
                routes[host] = routes[authority] = base
                default = 443 if url.scheme == "https" else 80
                if url.port is None:
                    routes[f"{host}:{default}"] = P.base_url(base, default)
                elif authority != host and url.port == default:
                    routes[host] = url._replace(netloc=host).geturl()
        return routes

    def _remember_announcement(self, host, dev_id, address):
        routes = self._announcement_routes(host, address)
        with self._lock:
            if self._cb.get("ssdp") is None:
                return
            for authority, base in routes.items():
                pair = dev_id, authority
                self._announced[pair] = base if self._announced.get(pair, base) == base else ""

    def start_discovery(self, start, sending):
        if not start:
            return True
        host, dev_id, address = self._announcement()   # never a network scan (MRA announce_printhost_device)
        if host:
            if host != P.snapcloud.HOST and not P.on_bridge(host):
                self._remember_announcement(host, dev_id, address)
            self._emit("ssdp", json.dumps({
                "dev_name": "Snapmaker U1", "dev_id": dev_id, "dev_ip": host,
                "dev_type": P.u1_model_id(), "dev_signal": "0", "connect_type": "lan", "bind_state": "free",
                "sec_link": "secure", "ssdp_version": "v1"}))
        return True

    def get_user_selected_machine(self):
        return self.selected

    def set_user_selected_machine(self, dev_id):
        self.selected = dev_id or ""
        return P.OK

    def bind_detect(self, dev_ip, sec_link, detect):
        with self._lock:
            active = not self._stop.is_set() and self.host and self.host == P.host_of(dev_ip)
            detect.dev_id = self.dev_id if active else dev_ip
        detect.dev_name, detect.model_id = "Snapmaker U1", P.u1_model_id()
        detect.version = self.firmware
        detect.connect_type, detect.bind_state = "lan", "free"
        return P.OK

    # connection -------------------------------------------------------------------------------------------
    @staticmethod
    def _route_digest(*parts):
        return P.hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()

    def _route_keys(self, dev_id, hostname):
        # A discovered ID can itself be a host:port. An echo pairing that ID with an unrelated
        # host must not bypass a known route just because the new pair has no entry.
        device = self._route_digest(dev_id.lower(), hostname)
        try:
            advertised = P._hostname(dev_id)
        except ValueError:   # opaque IDs may not be parseable as addresses
            advertised = ""
        original = self._route_digest(dev_id.lower(), advertised) if advertised and advertised != hostname else None
        return device, original

    def _route_signature(self, base):
        url = P.urllib.parse.urlsplit(base)
        default = 443 if url.scheme == "https" else 80
        return self._route_digest(url.scheme, url.hostname, url.port or default, url.path)

    def _lan_base(self, dev_id, given, port, use_ssl):
        """A saved Device row loses HTTPS and its prefix. A new announcement alone cannot change its U1."""
        base = P.base_url(given, port, use_ssl)
        host = P.host_of(given)
        short = given == host
        store = self._settings()
        device, original = self._route_keys(dev_id, P._hostname(base))
        if short:
            authority = P.host_of(base).lower()
            with self._lock:
                announced = self._announced.get((dev_id, authority))
                if announced is None:
                    # Orca can fill a missing port from the *current* preset. A different device or an
                    # explicit URL may choose that port, the echo of a known proxy may not.
                    name = P._hostname(base)
                    if any(identity == dev_id and P._hostname(other) == name
                           and (not route or route.startswith("https://") or P.urllib.parse.urlsplit(route).path)
                           for (identity, other), route in self._announced.items()):
                        return ""
            saved = store.raw().get("agent_routes", {})
            if not isinstance(saved, dict):
                return ""
            if announced is None and saved.get(device) and saved[device] != self._route_signature(base):
                # After restart, recover only a URL that matches the previous selection, never a saved key.
                address = self._discovery_address(store.effective())
                announced = self._announcement_routes(P.host_of(address), address).get(authority, "")
            if announced is not None:
                port = P.clean(str(port or ""))
                route = P.urllib.parse.urlsplit(announced)
                if (not announced or (port and port != str(route.port))
                        or (use_ssl and route.scheme == "http" and route.path)):
                    return ""
                base = P.base_url(announced, use_ssl=use_ssl)
        url = P.urllib.parse.urlsplit(base)
        if not store.confirm_agent_route(device, self._route_signature(base), explicit=not short,
                                         original=original, plain=url.scheme == "http" and not url.path):
            return ""
        if not short:
            # A full choice resolves a previous conflict, including the host's split-port spelling.
            routes = self._announcement_routes(host, base)
            with self._lock:
                for authority, route in routes.items():
                    self._announced[dev_id, authority] = route
        return base

    def connect_printer(self, params):
        """UI thread: remember the printer and start the status thread (which does all the I/O)."""
        if self._unloaded:
            return P.ERR_INVALID_HANDLE
        given, key, port = P.clean(getattr(params, "host", "")), P.clean(getattr(params, "password", "")), getattr(params, "port", "")
        cloud = None
        bridged = P.on_bridge(given) or P.host_of(given) == P.snapcloud.HOST
        preset = (self._preset_name() or "") if bridged else ""   # its kept U1 (direct_address), for _bridge_target too
        if bridged:   # through the print bridge: the U1 it sends to by default (followed by _poll: _bridge_target)
            cfg = self._settings().effective()
            cloud = P.cloud_client(cfg)   # Snapmaker Cloud with the account's U1 chosen: that one, through the account
            signed_out = cloud is None and (cfg.get("snapmaker_cloud") or P.host_of(given) == P.snapcloud.HOST)
            # signed out: no client until a sign-in (never the LAN U1 instead)
            (given, key), port = ((P.snapcloud.HOST, ""), "") if cloud is not None or signed_out \
                else (P.direct_address(given, key, preset), "")
        host = P.host_of(given)
        self.disconnect_printer()   # a refused connect too: the last printer's status thread never goes on under its dev_id
        if not host or not getattr(params, "dev_id", ""):
            return P.ERR_INVALID_HANDLE
        # the address as given: an https scheme or a reverse-proxy path prefix is part of how the U1 is reached
        use_ssl = bool(getattr(params, "use_ssl", False))
        try:
            with self._lock:
                self._refused_host = P._hostname(given) if not bridged else ""
            base = P.base_url(given, port, use_ssl) if bridged else self._lan_base(params.dev_id, given, port, use_ssl)
        except (OSError, ValueError, P.PrinterError):
            return P.ERR_INVALID_HANDLE
        if not base:
            return P.ERR_INVALID_HANDLE
        P._agent_seen()   # OrcaSlicer uses us as the printer agent: its "Use printer agents" preference is on
        client = cloud or (P.Moonraker(base, key, timeout=5) if host != P.snapcloud.HOST else None)
        try:
            if client is not None and cloud is None:
                P.remember_origins(self._settings(), base)
        except Exception as e:   # only the next load's permission request misses it
            P.log("network permission: can't remember %s (%s)" % (base, e))
        self._catalog_at = float("-inf")   # the first push re-reads Spooler's profiles.json
        with self._lock:   # one step: a reader under the lock never sees the new printer with the old one's id
            self._refused_host = ""
            self.dev_id, self.host, self.api_key, self.base = params.dev_id, host, key, base
            self._bridged_preset = preset
            self.firmware = ""   # another printer, or the same one updated meanwhile
            self.client = client
            self._stop = threading.Event()
            stop = self._stop
            self._links = ([], {})   # another printer's links never reach this one's trays
        self._refresh_catalog()
        self._start_poll(stop, client, bridged)
        return P.OK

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
        cloud = P.cloud_client(cfg)
        if cloud is not None or cfg.get("snapmaker_cloud"):
            if (cloud is None and client is None) or (cloud is not None and getattr(client, "link", None) is cloud.link):
                return None
            return cloud, P.snapcloud.HOST, "", P.base_url(P.snapcloud.HOST)
        if client is not None and getattr(client, "remote", False) is not True:
            return None
        picked = P.bridge_default(cfg, preset_name=self._bridged_preset)
        if picked is None:
            return None if client is None else (None, "", "", "")
        return (P.Moonraker(P.base_url(picked["host"]), picked["api_key"], timeout=5), P.host_of(picked["host"]),
                picked["api_key"], P.base_url(picked["host"]))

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
                P.remember_origins(self._settings(), base)
            except Exception as e:   # only the next load's permission request misses it
                P.log("network permission: can't remember %s (%s)" % (base, e))
        P.log("agent: now %s (print bridge's U1 changed)" % (getattr(client, "address", "") or "waiting for a sign-in"))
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
        return P.OK

    def on_load(self):
        P.u1_model_id()   # a plugin callback: OrcaSlicer's version can be read here (app_info, UI thread only)
        try:
            removed = P.agent.sweep_jobs(self._work_dir())
        except Exception as e:   # no storage folder yet: nothing of ours to sweep
            P.log("agent: work files not checked (%s)" % e)
            return
        if removed:
            P.log("agent: removed %d work file(s) left by an earlier session" % removed)

    def on_unload(self):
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
        if queue_fn is not None and P._queue_on_main is queue_fn:
            P._queue_on_main = None
        end = P.time.monotonic() + 2.0   # one deadline for them all: never 2 s each on the UI thread
        for t in polls:   # a status thread mid-round may be opening a cloud session: it ends first (_bridge_target)
            if t is not threading.current_thread():
                t.join(max(0.0, end - P.time.monotonic()))
        P.close_cloud()

    def _refresh_catalog(self):
        """UI thread, no I/O: re-read Spooler's presets (it adds its own at any time), then the toolheads' links
        from Spoolman on a thread of their own, so sync from AMS knows them without the tab ever opening."""
        try:
            presets, label = P.filament_catalog()
            mine = P._user_presets_safe()
            cfg = self._settings().effective()
        except Exception as e:
            P.log("agent: filament presets not readable (%s); trays show generic presets" % e)
            return
        self._mine = mine
        self._catalog = (presets, label)
        try:
            self._index = P.preset_index()
        except Exception as e:   # the trays keep the Spooler, Snapmaker and Generic ids
            P.log("agent: filament presets not indexed (%s)" % e)
        with self._lock:
            host, client = self.base or self.host, self.client
        if client is None:
            return
        tracked = P.job_host(host, client)   # a Snapmaker Cloud U1 by its serial: its own Spoolman location
        known = P.settings.printer_locations(cfg, P.lan_default(cfg, host))
        name = P.job_label(tracked, "", cfg, known) if P.snapcloud.serial_of(tracked) else \
            next((p["name"] for p in known if self._same_spool_source(host, p["host"])),
                 P.settings.printer_label(P.clean(cfg.get("printer_name"))))
        args = (P.clean(cfg.get("spoolman_url")), name, P.settings.other_labels(known, tracked))
        threading.Thread(target=self._load_links, args=(*args, client), name="u1control-links", daemon=True).start()

    def _load_links(self, url, printer_name, others=(), expected=None):
        """Spools and links by Spoolman location ("<printer name> T<n>"), through the U1's own Spoolman link
        when it has one, else url."""
        with self._lock:
            client = self.client
        if client is None or (expected is not None and client is not expected) or not self._links_busy.acquire(blocking=False):
            return   # not connected, or the last read is still running
        try:
            smc = P.sm.Spoolman(url, client)
            smc.connect()
            spools, bindings, _ = P.sm.inventory(smc.spools(), printer_name, others)
            with self._lock:
                if self.client is client:   # not another printer's since (connect_printer, _retarget)
                    self._links = spools, bindings
        except Exception as e:   # no Spoolman, or it is down: keep the last links
            P.log("agent: Spoolman links for the Device tab not read (%s)" % e)
        finally:
            self._links_busy.release()

    def _same_spool_source(self, base, other, *, tab=False):
        """Keep proxy paths case-sensitive. A plain LAN tab can omit the agent's port."""
        if not base or not other:
            return False
        a, b = P.base_url(base), P.base_url(other)
        try:
            u, v = P.urllib.parse.urlsplit(a), P.urllib.parse.urlsplit(b)
            if u.path or v.path or u.scheme == "https" or v.scheme == "https":
                return self._route_signature(a) == self._route_signature(b)
            if tab and v.port is None:
                return u.hostname == v.hostname
            return P.settings.same_printer(a, b)
        except ValueError:
            return False

    def _bound_spools(self):
        """{toolhead index: Spoolman spool} for this U1's toolheads linked to spools: the tab's (up to date with
        every link made there, Extended Firmware's too) when it shows this U1, else the agent's own read: the links
        Extended Firmware keeps on the U1, or else Spoolman locations."""
        svc = P._service
        tab = False
        with self._lock:   # one connection's address and view, never a reconnect's mix
            spools, bindings = self._links
            host, view = self.base or self.host, self.view
            serial = P.snapcloud.serial_of(P.job_host(host, self.client)) if self.host == P.snapcloud.HOST else ""
        if svc is not None:
            with svc.lock:
                if (svc.target and self._same_spool_source(host, svc.target.host, tab=True)
                        and getattr(svc.target, "serial", "") == serial
                        and (svc.spools or getattr(svc, "spools_fresh", False))):
                    spools, bindings, tab = list(svc.spools), dict(svc.bindings), True
        if not tab:
            ids = (view or {}).get("spool_ids")
            if isinstance(ids, list) and any(ids):   # Extended Firmware's own links, over Spoolman locations
                bindings = dict(enumerate(ids))
        by_id = P.sm.unique_active_spools(spools)
        return {h: by_id[sid] for h, sid in bindings.items() if P.sm.valid_spool_id(sid) and sid in by_id}

    def _preferred(self):
        """preferred(head) for agent.push_status: the filament_id of the head's spool's preset, or ""."""
        with self._lock:
            on_main = self._cb.get("queue_on_main")
        if P.time.monotonic() - self._catalog_at >= P.CATALOG_EVERY:   # this thread may read files, not presets
            self._catalog_at = P.time.monotonic()   # a steady clock: setting the wall clock back never stops it
            folder = P.spooler_dir()
            profiles = P.spooler_bridge.read_json(folder, P.spooler_bridge.PROFILES_FILE)
            if not profiles and "profiles" not in P._logged_once:
                P._logged_once.add("profiles")
                P.log("agent: Spooler's profiles.json not read from %r" % (folder,))
            self._profiles = profiles or {}   # now: plain data; the queued refresh no longer carries (older) profiles
            if on_main is not None:
                on_main(lambda: P.call_safely("catalog", self._refresh_catalog))
        bound = self._bound_spools()
        (presets, label), profiles = self._catalog, self._profiles
        mine = self._mine

        if mine and on_main is not None:   # ponytail: no readable user preset at all -> no notice; Apply gives one
            for index, spool in bound.items():
                text = P.link_notice(index + 1, spool.get("orca_preset"), mine)
                if text:
                    on_main(lambda text=text: P.call_safely("notice", P.notify, text))

        cards, index = self._card_presets(bound), self._index

        def preferred(head):   # a linked standalone user preset, the Spooler preset, else the preset the card shows
            spool = bound.get(head["index"])
            fid = P.linked_filament_id(spool, mine) or P.spooler_bridge.tray_filament_id(spool, presets, profiles, label)
            card = P.trays.preset_filament(cards.get(head["index"]), index) if not fid else ("", "")
            seen = (spool and spool.get("id"), fid, bool(profiles), len(presets))
            if spool and self._tray_log.get(head["index"]) != seen:   # once per change: why a tray got its preset
                self._tray_log[head["index"]] = seen
                P.log("agent: T%d spool %s -> %s" % (head["index"] + 1, spool.get("id"), fid or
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
        if now == held and P.time.monotonic() - at < P.CATALOG_EVERY:
            return names
        try:
            names = {m["head"]: m["name"] for m in P.preset_matches(view, bound.get, P.migrated_overrides(self._settings()))}
        except Exception as e:   # the trays keep the Spooler, Snapmaker and Generic ids
            if "cards" not in P._logged_once:
                P._logged_once.add("cards")
                P.log("agent: toolhead presets not matched (%r); trays show generic presets" % e)
            names = {}
        self._cards = (now, names, P.time.monotonic())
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
                    raise P.PrinterError(P.tr(P.snapid.SIGNED_OUT if P.cloud_chosen(self._settings().effective())
                                          else P.NO_ADDRESS))
                if not self.firmware:
                    firmware = str((client.info() or {}).get("software_version") or "")
                    with self._lock:   # as the view below: never about the printer of an earlier connection
                        if stop.is_set():
                            return
                        self.firmware = firmware
                status = client.query(P.u1.STATUS_OBJECTS)
                view = P.u1.with_ace_labels(P.u1.summarize(status), client)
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
                self._message(P.agent.push_status(view, self._preferred(), thumb[1], P.u1_model_id()))
                if not remote:
                    self._keep_camera(stop, client)
            except Exception as e:
                if connected:
                    P.log("agent: the U1 stopped answering (%s)" % e)
                elif not logged_unreachable:
                    P.log("agent: the U1 did not answer the first status read (%s)" % e)
                logged_unreachable = True
                connected = False
                with self._lock:
                    if not stop.is_set():
                        self.view = None   # Device tab commands answer "not connected" instead of queueing
            self._wake.wait(P.AGENT_POLL)
            self._wake.clear()

    @staticmethod
    def _thumbnail(client, filename):
        """(The Device tab's picture of the file the U1 prints or printed last, or "" (no file, no thumbnail); the
        slicer's estimated_time of that file, or None); None when the printer gave no answer (read again later)."""
        if not filename:
            return "", None
        try:
            meta = client.metadata(filename.lstrip("/"))
            return P.agent.thumbnail_url(meta, filename, client.base or ""), meta.get("estimated_time")
        except Exception as e:   # no metadata (file gone, or not a print file): OrcaSlicer's placeholder
            P.log("agent: thumbnail of %s not read (%s)" % (filename, e))
            return ("", None) if getattr(e, "status", None) else None

    def _read_camera(self, stop, client):
        try:
            webcams = client.request("GET", "/server/webcams/list")
        except Exception as e:   # no webcam API (stock firmware): its own camera picture
            P.log("agent: webcam list not read (%s); the stock camera picture" % e)
            webcams = None
        mode, url = P.agent.camera_source(webcams, client.base or "")
        with self._lock:   # as the poll: never about an earlier connection's printer
            if not stop.is_set():
                self.camera_mode, self.camera_url = mode, url
        self._wake.set()

    def _keep_camera(self, stop, client):
        """Poll thread: while the Device tab shows the stock camera picture, ask the U1 to keep renewing it."""
        now = P.time.monotonic()
        with self._lock:
            stock = self.camera_url.endswith(P.agent.STOCK_CAMERA)
            if not stock or stop.is_set() or not P.agent.monitor_due(now, self._camera_watched, self._monitor_at):
                return
            self._monitor_at = now

        def start():
            try:   # registered for websocket clients only (as service._push_frame)
                client.ws_call("camera.start_monitor", {"domain": "lan", "interval": 0}, timeout=4)
            except Exception as e:
                P.log("agent: camera.start_monitor: %s" % e)
        threading.Thread(target=start, name="u1control-camera-monitor", daemon=True).start()

    def get_camera_stream_mode(self):
        return getattr(P.pa.CameraStreamMode, self.camera_mode, P.pa.CameraStreamMode.None_) if self.camera_url \
            else P.pa.CameraStreamMode.None_

    def get_camera_url(self):
        self._camera_watched = P.time.monotonic()   # OrcaSlicer asks on every Device tab update while it shows the U1
        return self.camera_url

    def command_start_camera(self, dev_id):
        """The Device tab's Play: renew the stock camera picture now rather than at the next keepalive."""
        with self._lock:
            self._camera_watched, self._monitor_at = P.time.monotonic(), None
        self._wake.set()
        return P.OK

    # Device tab commands ------------------------------------------------------------------------------------
    def send_message(self, dev_id, json_str, qos, flag):
        return self.send_message_to_printer(dev_id, json_str, qos, flag)

    def send_message_to_printer(self, dev_id, json_str, qos, flag):
        command = P.agent.parse_command(json_str)
        kind = command["kind"]
        if kind == "invalid":
            return P.ERR_INVALID_RESULT
        if kind == "unsupported":
            return P.agent.UNSUPPORTED
        if kind == "get_version":
            self._message(P.agent.version_reply(self.firmware))
            return P.OK
        if kind == "get_access_code":
            self._message(P.agent.access_code_reply(self.api_key))
            return P.OK
        if kind == "pushall":
            self._wake.set()
            return P.OK
        if kind == "noop":
            return P.OK
        with self._lock:
            client, view = self.client, self.view
        if client is None or view is None:
            return P.ERR_CONNECT
        if kind in P.URGENT_KINDS:   # never behind a long G-code line in the queue (as the tab's URGENT/DEDICATED)
            threading.Thread(target=self._run_command, args=(client, command), name="u1control-device-urgent",
                             daemon=True).start()
            return P.OK
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._command_worker, name="u1control-device", daemon=True)
                self._worker.start()
        self._commands.put((client, command))
        return P.OK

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
                P.log("agent: Device tab %s dropped: the printer was disconnected" % command["kind"])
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
                client.gcode(P.agent.LIGHT_ON if command["on"] else P.agent.LIGHT_OFF)
            elif kind == "gcode":
                if P.agent.guarded_line(command["script"]):   # home, heaters, fans: limits, and the U1's state
                    why = P.agent.line_refusal(command["script"], P.u1.summarize(client.query(P.u1.STATUS_OBJECTS)))
                    if why:
                        raise P.PrinterError(why)
                client.gcode(P.agent.device_script(command["script"]), timeout=P.DEVICE_GCODE_TIMEOUT)
            ok = True
        except Exception as e:
            P.log("agent: Device tab %s failed: %s" % (kind, e))
        if kind == "gcode":
            self._message(P.agent.gcode_reply(command["seq"], command["script"], ok))
        self._wake.set()

    # jobs (OrcaSlicer's job threads: blocking is fine) ---------------------------------------------------------
    def _job_client(self, params):
        """The printer the job names (PrintParams.dev_ip, as OrcaSlicer's Multi-device tab sends it), else the
        connected one. Never the connected U1 for a job that names another."""
        address = P.clean(getattr(params, "dev_ip", ""))
        asked = ""
        if address:
            # Ignore the query and fragment as base_url does. Reject a broken URL before it can look like
            # an empty address or an unsupported scheme can turn into HTTP.
            address = address.split("?", 1)[0].split("#", 1)[0]
            explicit_scheme = "://" in address
            url = address if explicit_scheme else "http://" + address
            if not P.settings.valid_address(url):
                raise P.PrinterError(P.PRINTER_EDIT_ERRORS["address"]())
            job = P.urllib.parse.urlsplit(P.moonraker.normalize_host(url))
            asked = "" if P.on_bridge(address) else job.netloc   # the bridge stands for the connected U1
            # Neither the local bridge nor the cloud placeholder can select a printer by a URL prefix.
            path = P.urllib.parse.unquote(job.path)
            reserved = not asked or job.hostname == P.snapcloud.HOST
            ambiguous = path.startswith("//") or any(part in (".", "..") for part in path.split("/"))
            if (path and reserved) or ambiguous or P.re.search(r"%(?![0-9a-fA-F]{2})", job.path):
                raise P.PrinterError(P.PRINTER_EDIT_ERRORS["address"]())
        cfg = self._settings().effective()
        with self._lock:
            connected, key, base, current = self.host, self.api_key, self.base, self.client
            known_id = self.selected or self.dev_id
            refused = self._refused_host
            if self._stop.is_set():
                connected = key = base = ""
        if cfg.get("snapmaker_cloud") and asked in ("", P.snapcloud.HOST):
            cloud = P.cloud_client(cfg)
            if cloud is None:
                raise P.PrinterError(P.cloud_setup_reason())
            if connected != P.snapcloud.HOST or getattr(current, "link", None) is not cloud.link:
                raise P.PrinterError(P.tr(P.CLOUD_MOVED))
            return connected, "", cloud
        host = asked or connected
        if not host:
            raise P.PrinterError(P.tr(P.NO_ADDRESS))
        if host == P.snapcloud.HOST:   # the cloud printer, but this agent isn't connected through the account (any more)
            raise P.PrinterError(P.tr(P.snapid.SIGNED_OUT))
        if asked:
            active = P.urllib.parse.urlsplit(base)   # the port may have been supplied separately at connect
            alias = P.settings.same_printer(asked, connected)
            same_host = job.hostname == active.hostname
            secure = same_host and active.scheme == "https"
            if secure and explicit_scheme and job.scheme == "http" and job.port in (None, active.port or 443):
                raise P.PrinterError(P.PRINTER_EDIT_ERRORS["address"]())
            # A short address keeps the known transport. Explicit ports and case-sensitive proxy paths
            # must agree even when printer_key would consider them equivalent.
            port = job.port
            if same_host and port is None and (not explicit_scheme or (alias and not job.path)):
                port = active.port
            same = same_host and port == active.port and (not explicit_scheme or job.scheme == active.scheme)
            if not same or (job.path and job.path != active.path):
                key = P.clean(getattr(params, "password", ""))
                base = P.base_url(address, port, use_ssl=secure and not explicit_scheme)
                if job.path and alias:
                    host = base   # keep the prefix when start_local_print compares this job with the connected U1
            # A refused reconnect cannot turn the same saved row into a Multi-device job at the proxy root.
            dev_id = P.clean(getattr(params, "dev_id", ""))
            if not explicit_scheme and not job.path:
                if not dev_id and refused == job.hostname:
                    raise P.PrinterError(P.PRINTER_EDIT_ERRORS["address"]())
                if dev_id or known_id:
                    device, original = self._route_keys(dev_id or known_id, job.hostname)
                    on_main = P.on_ui_thread if P._queue_on_main is not None else None
                    if not self._settings().matches_agent_route(device, self._route_signature(base),
                                                               original=original, on_main=on_main):
                        raise P.PrinterError(P.PRINTER_EDIT_ERRORS["address"]())
        return host, key, P.Moonraker(base, key, timeout=10)

    def _job_check(self, params, verified=None):
        """OrcaSlicer checks and sends on one worker, with different filenames but the same device."""
        worker = threading.get_ident()
        address = getattr(params, "dev_id", ""), getattr(params, "dev_ip", "")
        with self._lock:
            if verified is not None:
                self._job_checks[worker] = address, verified
                return None
            prior = self._job_checks.pop(worker, None)
        return prior[1] if prior and prior[0] == address else None

    def _job_route(self, options, host, key, client):
        """Send always uses the named device. Print can start on a different saved LAN printer."""
        with self._lock:
            connected, base = ("", "") if self._stop.is_set() else (self.host, self.base)
        printers = []
        if host == P.snapcloud.HOST:
            # Every account printer advertises the same address. Compare serials instead.
            target = P.job_host(host, client)
        else:
            bases = getattr(client, "candidates", None)
            target = bases[0] if bases else host
            # A Multi-device job for another U1, including another path on the proxy, has no picker.
            if (P.settings.same_printer(host, connected) and not getattr(client, "remote", False)
                    and (not base or not bases or target == P.base_url(base))):
                printers = P.settings.printer_choices(options, host, key)
        index = printers.index(P.settings.chosen_printer(options, printers)) if printers else 0
        pick = printers[index]["host"] if printers else None
        override = pick if pick and not P.settings.same_printer(pick, host) else None
        return (target, override), printers, index, connected

    @staticmethod
    def _check_route(checked, current, printing=False):
        if checked is None or checked == current or (not printing and checked[0] == current[0]):
            return
        if P.snapcloud.serial_of(checked[0]) or P.snapcloud.serial_of(current[0]):
            raise P.PrinterError(P.tr(P.CLOUD_MOVED))
        raise P.PrinterError(P.tr("the printer address changed while the print setup was open; nothing was sent"))

    def _remember_cloud(self, client):
        """Snapmaker Cloud's file storage and broker hosts a job reached: asked for at the next load (as the bridge)."""
        if getattr(client, "remote", False) is not True or not hasattr(client, "link"):
            return
        try:
            P.remember_origins(self._settings(), *client.link.account.origins)
        except Exception as e:
            P.log("network permission: Snapmaker Cloud hosts not remembered (%s)" % e)

    @staticmethod
    def _job_path(params):
        dst = P.clean(getattr(params, "dst_file", ""))
        return dst if dst and os.path.exists(dst) else P.clean(params.filename)

    @staticmethod
    def _progress(update_fn):
        last = [-1]

        def progress(sent, total):
            pct = int(sent * 100 / total) if total else 100
            if update_fn and pct != last[0]:
                last[0] = pct
                update_fn(P.STAGE_UPLOAD, pct, P.tr("Uploading G-code..."))
        return progress

    @staticmethod
    def _fail(update_fn, code, error):
        P.log("agent: job failed (%d): %s" % (code, error))
        if update_fn:
            update_fn(P.STAGE_ERROR, code, "U1: %s" % error)
        return code

    @staticmethod
    def _work_dir():
        return os.path.join(P._storage_or_raise(), P.JOBS_DIR)

    def start_send_gcode_to_sdcard(self, params, update_fn, cancel_fn, wait_fn):
        P.use_language(self)
        checked = self._job_check(params)
        client = None
        try:
            options = self._settings().effective()
            verifying = getattr(params, "project_name", "") == "verify_job"
            if verifying and cancel_fn and cancel_fn():
                return P.ERR_CANCELED
            if not verifying and P.external_setup(options):
                raise P.PrinterError(P.tr(P.EXTERNAL_SETUP))
            host, key, client = self._job_client(params)
            target, _, _, _ = self._job_route(options, host, key, client)
            if verifying:   # PrintJob.cpp: a connectivity check only
                client.info()
                if cancel_fn and cancel_fn():
                    return P.ERR_CANCELED
                self._job_check(params, target)
                return P.OK
            self._check_route(checked, target)
            if update_fn:
                update_fn(P.STAGE_CREATE, 0, P.tr("Preparing..."))
            P.agent.send_job(client, self._job_path(params), P.clean(params.project_name) or P.clean(params.task_name),
                           getattr(params, "plate_index", 1), options, P.VERSION, self._work_dir(),
                           self._progress(update_fn), cancel_fn)
        except P.agent.Cancelled:
            return P.ERR_CANCELED
        except Exception as e:
            return self._fail(update_fn, P.ERR_SG_UPLOAD, e)
        finally:
            self._remember_cloud(client)
        if update_fn:
            update_fn(P.STAGE_FINISHED, 100, P.tr("File uploaded"))
        return P.OK

    def start_local_print(self, params, update_fn, cancel_fn):
        P.use_language(self)
        checked = self._job_check(params)
        if update_fn:
            update_fn(P.STAGE_CREATE, 0, P.tr("Preparing..."))
        if cancel_fn and cancel_fn():
            return P.ERR_CANCELED
        stage = ["prepare"]

        def on_stage(name):
            stage[0] = name
            if update_fn and name == "start":
                update_fn(P.STAGE_SENDING, 0, P.tr("Starting print..."))
        client = None
        try:
            options = self._settings().effective()
            if P.external_setup(options):
                raise P.PrinterError(P.tr(P.EXTERNAL_SETUP))
            host, key, client = self._job_client(params)
            target, printers, index, connected = self._job_route(options, host, key, client)
            self._check_route(checked, target, printing=True)
            if target[1] is not None:
                host, key = printers[index]["host"], printers[index]["api_key"]
                client = P.Moonraker(host, key, timeout=10)
            task = {"bed_leveling": getattr(params, "task_bed_leveling", False),
                    "flow_cali": getattr(params, "task_flow_cali", False),
                    "timelapse": getattr(params, "task_record_timelapse", False)}
            name = P.clean(params.project_name) or P.clean(params.task_name)
            job = P.agent.run_job(client, self._job_path(params), name,
                                getattr(params, "plate_index", 1), getattr(params, "ams_mapping", ""), options,
                                lambda view: P.U1PrintSetup._offered_prefs(options, view["options"]), task, P.VERSION,
                                self._work_dir(), self._progress(update_fn), cancel_fn, on_stage,
                                self._chooser(options, host, name, client, cancel_fn, printers, index),
                                switchable=bool(printers),
                                current_options=lambda: P.settings.preflight_options(self._settings()))
        except P.agent.Cancelled:
            return P.ERR_CANCELED
        except Exception as e:
            return self._fail(update_fn, P.ERR_LP_UPLOAD if stage[0] == "upload" else P.ERR_LP_PUBLISH, e)
        finally:
            self._remember_cloud(client)
        P.tell_experiments((job.get("choice") or {}).get("experimental_notes"))
        picked = (job.get("choice") or {}).get("printer")
        if picked:
            host, key = picked["host"], picked["api_key"]
        P.log("agent: sent %s to %s: %s" % (job["filename"], host, job["script"].replace("\n", " | ")))
        delay = (job.get("choice") or {}).get("delay_s", 0)
        if delay:
            P.log("agent: %s is scheduled: it waits %dh %02dm before printing" % (job["filename"], delay // 3600, delay % 3600 // 60))
        try:   # the print started: settings another window holds never fail it (as U1PrintSetup._postprocess)
            if job.get("choice"):
                P.remember_choice(self._settings(), options, job["choice"])
            self._settings().update({"printed_before": True})
            printer_name = P.remember_printer(self._settings(), options, printers, host)
        except P.settings.Busy as e:
            P.log("agent: options and printer not remembered (%s)" % e)
            printer_name = next((p["name"] for p in printers if P.settings.same_printer(p["host"], host)), "") \
                or options.get("printer_name")
        tracked = P.job_host(host, client)
        known = P.settings.printer_locations(options, P.lan_default(options, connected))
        others = P.settings.other_labels(known, tracked)
        try:
            P.service().remember_job(job["filename"], job["mapping"], job["filaments"], host=tracked,
                                   api_key=key, options={
                "printer_name": P.job_label(tracked, printer_name, options, known), "others": others,
                "spoolman_url": P.clean(options.get("spoolman_url")),
                "spoolman_report_usage": bool(options.get("spoolman_report_usage", True))})
            towerless_ops.remember_tower(P.service(), options, job.get("choice"), P.usage.printer_ident(tracked), job["filename"])
        except Exception as e:   # the print runs; only the filament booking is lost
            P.log("agent: filament use not recorded: %r" % e)
        self._wake.set()
        P.show_tab_after_print()
        if update_fn:
            update_fn(P.STAGE_FINISHED, 100, P.tr("Print started"))
        return P.OK

    def _chooser(self, options, host, name, client, cancel_fn, printers=(), index=0):
        """prepare_gcode's choose: U1 print setup after OrcaSlicer's Print dialog, on this job thread, starting
        from the dialog's slots and options. None (OrcaSlicer's choice as is) when the setting is off."""
        def choose(view, filaments, mapping, prefs, lines, cfg):
            if not options["print_dialog"]:
                return None
            return P.open_setup(self._settings(), options, view, host, client, lines, cfg, filaments, mapping, prefs,
                              name, cancel_fn, keep_map=True, printers=printers, printer_index=index,
                              busy_refused=True)   # run_job refuses a busy U1 at every step
        return choose

    def start_local_print_with_record(self, params, update_fn, cancel_fn, wait_fn):
        return self.start_local_print(params, update_fn, cancel_fn)

    def start_print(self, params, update_fn, cancel_fn, wait_fn):
        return P.agent.UNSUPPORTED   # cloud printing: the U1 is driven over the LAN only

    def start_sdcard_print(self, params, update_fn, cancel_fn):
        """Print a file already on the U1 with the printer's own toolhead map and options."""
        name = os.path.basename(P.clean(getattr(params, "dst_file", "")) or P.clean(params.filename))
        P.use_language()
        try:
            P.multiace_preflight.refuse_staged_reprint(name)
            _, _, client = self._job_client(params)
            view = P.u1.summarize(client.query(P.u1.STATUS_OBJECTS))
            if P.u1.machine_busy(view):
                raise P.PrinterError(P.tr("the U1 is busy; wait for it to finish first"))
            if P.u1.multiace(view) and P.u1.map_left_over(view):
                raise P.PrinterError(P.tr(P.u1.MAP_LEFT_OVER))
            client.print_start(name)
        except Exception as e:
            return self._fail(update_fn, P.ERR_LP_PUBLISH, e)
        P.show_tab_after_print()
        if update_fn:
            update_fn(P.STAGE_FINISHED, 100, P.tr("Print started"))
        return P.OK

    # no binding or certificates on this printer -------------------------------------------------------------
    def check_cert(self): return P.OK
    def install_device_cert(self, dev_id, lan_only): return None
    def ping_bind(self, ping_code): return P.OK
    def bind(self, dev_ip, dev_id, dev_model, sec_link, timezone, improved, update_fn): return P.OK
    def unbind(self, dev_id): return P.OK
    def request_bind_ticket(self): return (P.OK, "")

    # filaments ----------------------------------------------------------------------------------------------
    def get_filament_sync_mode(self):
        return P.pa.FilamentSyncMode.Subscription

    def fetch_filament_info(self, dev_id, sync_mode=None):
        self._wake.set()   # the next push carries the toolheads
        return True
