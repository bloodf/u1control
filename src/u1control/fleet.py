"""The Printers tab: every saved U1 at once (state, file, progress, time left, temperatures and a camera snapshot).

Only the printers the header's select offers (settings.printer_choices: the saved ones and the default one) are asked,
all at once and each with a short timeout, so one printer that is off never holds the others back. Nothing here moves,
heats or prints: a status query, the print file's metadata (once per file) and one camera picture. act() pauses,
resumes or cancels the print of one of those printers (the page asks before a cancel), as the Dashboard does.
"""

import base64
import concurrent.futures
import threading
import time

import u1
from i18n import tr
from moonraker import REACH_REASONS, Moonraker, PrinterError
from service import CAMERA_KEEPALIVE, EXT_CAMERA, NO_CACHE, STOCK_CAMERA, cancel_confirmed, observed_job

TIMEOUT = 3.0            # s per request: an answer later than this is an offline card, not a slow tab
MAX_WORKERS = 8

_lock = threading.Lock()   # guards the maps below (pool threads of one summary, and act())
_clients = {}      # (host, api_key) -> Moonraker: keeps the port each printer answered on
_jobs = {}        # (host, api_key) -> last observed active print on this connection
_estimates = {}    # (host, file name) -> the slicer's estimated_time of the print running now (None: the file has none)
_cameras = {}      # host -> "extended" | "stock": the picture path that answered last
_keepalive = {}    # host -> time.monotonic() of the last camera.start_monitor
_start_failed = set()   # hosts whose last camera.start_monitor failed and was asked again at once


def _client(host, key, factory):
    with _lock:
        client = _clients.get((host, key))
        if client is None:
            _jobs.pop((host, key), None)
            client = _clients[(host, key)] = factory(host, key)
            client.timeout = TIMEOUT   # every request, not only the pictures: one slow printer stays a short wait
        return client


def _forget_estimates(host):
    """The printer isn't printing: a later print of a file with the same name (sliced again) is asked afresh."""
    with _lock:
        for key in [k for k in _estimates if k[0] == host]:
            del _estimates[key]


def _estimate(client, host, filename):
    if not filename:
        return None
    with _lock:
        if (host, filename) in _estimates:
            return _estimates[(host, filename)]
    try:
        est = (client.metadata(filename.lstrip("/")) or {}).get("estimated_time")
    except (PrinterError, OSError, ValueError):
        return None   # asked again next time
    with _lock:
        _estimates[(host, filename)] = est
    return est


def _jpeg(client, path):
    data, _ = client.raw("GET", path, headers=NO_CACHE, timeout=TIMEOUT)
    if data[:2] != b"\xff\xd8":
        raise PrinterError(tr("camera returned no image"))
    return data


def _stock_picture(client, host):
    """monitor.jpg, or None right after the monitor was first started: until then the file is the camera's last
    picture, which can be hours old."""
    now = time.monotonic()
    with _lock:
        last = _keepalive.get(host)
        due = last is None or now - last >= CAMERA_KEEPALIVE
        if due:
            _keepalive[host] = now
    if due:
        try:
            client.ws_call("camera.start_monitor", {"domain": "lan", "interval": 0}, timeout=TIMEOUT)
        except (PrinterError, OSError, ValueError):   # not started: asked again on the next poll, once
            with _lock:
                if _keepalive.get(host) == now and host not in _start_failed:
                    _start_failed.add(host)
                    if last is None:
                        _keepalive.pop(host, None)
                    else:
                        _keepalive[host] = last
            # the last picture may still be there
        else:
            with _lock:
                _start_failed.discard(host)
    data = _jpeg(client, STOCK_CAMERA)   # read even when just started: it says the official camera is there
    return None if last is None else data


def _picture(client, host):
    """The camera picture as a data URL, or None. Extended Firmware's snapshot first, then the official firmware's."""
    with _lock:
        order = ("stock", "extended") if _cameras.get(host) == "stock" else ("extended", "stock")
    for kind in order:
        try:
            data = _jpeg(client, EXT_CAMERA) if kind == "extended" else _stock_picture(client, host)
        except (PrinterError, OSError, ValueError):
            continue
        with _lock:
            _cameras[host] = kind
        return "data:image/jpeg;base64," + base64.b64encode(data).decode() if data else None
    return None


def _heater(value):
    return {"temp": value.get("temp"), "target": value.get("target")} if isinstance(value, dict) else None


def printer_status(printer, active, camera, factory=Moonraker, allowed=lambda host: True):
    """One card: {host, name, active, online, error, state, filename, progress (0..1), left (s), nozzle, bed, image,
    permission}. permission: OrcaSlicer doesn't let the plugin reach the printer yet; it is not asked (a background
    poll must not raise its dialog), the page offers Allow."""
    host = printer["host"]
    card = {"host": host, "name": printer.get("name") or "", "active": active, "online": False, "error": "",
            "state": "offline", "filename": "", "progress": None, "left": None, "nozzle": None, "bed": None, "image": None,
            "permission": False}
    key = (host, printer.get("api_key") or "")
    if not allowed(host):
        with _lock:
            _jobs.pop(key, None)
        card["permission"] = True
        return card
    try:   # PermissionError, PrinterError, OSError, a bad answer: this card is offline, the rest go on
        client = _client(*key, factory)
        view = u1.summarize(client.query(u1.STATUS_OBJECTS))
        busy = u1.is_busy(view["state"])
        if busy:
            view["estimated_time"] = _estimate(client, host, view["filename"])
        else:
            _forget_estimates(host)
        heads = view.get("extruders") or []
        head = next((h for h in heads if h.get("active")), heads[0] if heads else None)
        found = dict(online=True, state=view["state"], filename=view["filename"] if busy else "",
                     progress=view["progress"], left=u1.time_left(view) if busy else None,
                     nozzle=_heater(head), bed=_heater(view.get("bed")))
        if camera:
            found["image"] = _picture(client, host)
    except Exception as e:
        with _lock:
            _jobs.pop(key, None)
        card["error"] = str(e) if isinstance(e, (PrinterError, PermissionError)) else tr(REACH_REASONS["failed"])
        return card
    with _lock:
        if _clients.get(key) is client:
            job = _jobs[key] = observed_job(_jobs.get(key), view)
            found["job_id"] = job["job_id"] if job else ""
    card.update(found)
    return card


def _prune(printers):
    """Forget the clients (with their API keys), estimates and camera choices of printers no longer saved."""
    hosts = {p["host"] for p in printers}
    with _lock:
        for key in [k for k in _clients if k[0] not in hosts]:
            del _clients[key]
            _jobs.pop(key, None)
        for key in [k for k in _estimates if k[0] not in hosts]:
            del _estimates[key]
        for name in (_cameras, _keepalive):
            for host in [h for h in name if h not in hosts]:
                del name[host]
        _start_failed.intersection_update(hosts)


def summary(printers, active_host, camera=False, factory=Moonraker, same=lambda a, b: a == b, allowed=lambda host: True):
    """Every printer's card, in the given order, asked at once; a printer not `allowed` is not asked."""
    _prune(printers)
    if not printers:
        return []
    workers = min(MAX_WORKERS, len(printers))
    with concurrent.futures.ThreadPoolExecutor(workers, thread_name_prefix="u1control-fleet") as pool:
        jobs = [pool.submit(printer_status, p, same(p["host"], active_host), camera, factory, allowed) for p in printers]
        return [j.result() for j in jobs]


ACTIONS = ("pause", "resume", "cancel")


def act(printers, host, action, factory=Moonraker, same=lambda a, b: a == b, *, job=None):
    """Pause, resume or cancel the print on the printer at `host`, which must be one of `printers` (no other host)."""
    if action not in ACTIONS:
        raise ValueError(tr("unknown command %s") % action)
    printer = next((p for p in printers if same(p["host"], host)), None)
    if printer is None:
        raise ValueError(tr("that printer is not in the list"))
    key = (printer["host"], printer.get("api_key") or "")
    client = _client(*key, factory)
    if action == "cancel":
        def latest(consume=None):
            with _lock:
                current = _jobs.get(key) if _clients.get(key) is client else None
                if current and current["job_id"] == consume:
                    _jobs.pop(key)
                return current

        cancel_confirmed(client, job, latest)
    else:
        getattr(client, action)()
    return {"host": printer["host"], "action": action}
