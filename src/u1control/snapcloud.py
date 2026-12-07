"""Snapmaker Cloud, read-only, through Snapmaker Orca's own local connection.

Snapmaker Orca (AGPL-3.0, github.com/Snapmaker/OrcaSlicer) runs a helper that serves the printer selected in its
device tab on 127.0.0.1. It writes its port to a lock file; its open source documents the answers (GatewayProtocol.cpp
parse_health, GatewayAccount.cpp, GatewayDevice.cpp). We read three of them, the same way Snapmaker Orca does:
/api/health, /api/account (only "signed in or not"; the token in that answer is never kept) and /api/cache/all (the
printer's Moonraker objects, as u1-moonraker publishes them). Nothing is ever sent to the printer this way: every
command raises ReadOnly. Anything we don't recognise reads as "not available", never as a guess."""

import json
import os
import sys
import urllib.error
import urllib.request

from i18n import tr
from moonraker import PrinterError

APP_DIR = "Snapmaker_Orca"
HOST = "snapmaker-cloud"   # the target host of the printer seen this way (Service makes a Gateway for it)
LOCK = os.path.join("snapmaker_control", "data", "snapmaker_control.lock")
TIMEOUT = 3
MAX_ANSWER = 8 << 20

READ_ONLY = "Not available through Snapmaker Orca's connection"
NOT_RUNNING = "Snapmaker Orca isn't running. Open it to see your U1 through Snapmaker Cloud."
SIGNED_OUT = "Sign in to Snapmaker Orca to see your U1 through Snapmaker Cloud."
NO_PRINTER = "Select your U1 in Snapmaker Orca's Device tab."
REASONS = {"not_running": NOT_RUNNING, "signed_out": SIGNED_OUT, "no_printer": NO_PRINTER}
CONNECTED = "Connected to %s"
# Settings > Snapmaker Cloud: sent with the config, so the page carries no copy of them in every language
TEXT = {"title": "Snapmaker Cloud (experimental)",
        "help": "See the U1 selected in Snapmaker Orca through Snapmaker Cloud, also away from your network. Read-only: "
                "status, temperatures, progress, time left and toolheads.",
        "enable": "Use Snapmaker Orca's connection",
        "note": "Snapmaker Orca must be open on this computer and signed in. Printer controls stay off, and U1 Control "
                "never sees or keeps your Snapmaker sign-in."}

_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy


class ReadOnly(PrinterError):
    status = 405


class Unavailable(PrinterError):
    def __init__(self, state):
        super().__init__(tr(REASONS[state]))
        self.state = state


def data_dirs(platform=sys.platform, env=os.environ):
    """Where Snapmaker Orca keeps its data (wxStandardPaths user data dir + its app key)."""
    if platform == "darwin":
        return [os.path.join(env.get("HOME", ""), "Library", "Application Support", APP_DIR)]
    if platform.startswith("win"):
        return [os.path.join(env.get("APPDATA", ""), APP_DIR)]
    base = env.get("XDG_CONFIG_HOME") or os.path.join(env.get("HOME", ""), ".config")
    return [os.path.join(base, APP_DIR)]


def _port(data_dir):
    """The helper's port from its lock file when it says it is serving Snapmaker Orca, else None."""
    try:
        with open(os.path.join(data_dir, LOCK), encoding="utf-8") as f:
            lock = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(lock, dict) or lock.get("mode") != "orca" or lock.get("state") != "serving":
        return None
    port = lock.get("port")
    return port if type(port) is int and 0 < port < 65536 else None


def _healthy(health):
    if not isinstance(health, dict) or not (health.get("status") == "ok" or health.get("ok") is True):
        return False
    parts = health.get("components")
    return isinstance(parts, dict) and parts.get("ipc_server") == "ok" and parts.get("web_server") == "ok"


def _signed_in(account):
    """GatewayAccount::parse: the wrapped {code, data} form or the flat form. Only the yes/no is read."""
    if not isinstance(account, dict):
        return False
    data = account.get("data")
    if isinstance(data, dict):
        ok = account.get("code", 0) in (0, 200)
        return ok and any(data.get(k) not in (None, "") for k in ("accessToken", "access_token", "token",
                                                                   "userid", "uid", "id"))
    flag = account.get("is_login", account.get("isLogin"))
    if isinstance(flag, bool):
        return flag
    return (account.get("status") or account.get("stauts")) == "online"


def _text(*values):
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), "")


def _printer(cache):
    """(name, objects) of the selected printer when it is a U1, else None."""
    data = cache.get("data") if isinstance(cache, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("objects"), dict):
        return None
    identity = data.get("identity") if isinstance(data.get("identity"), dict) else {}
    product = (data.get("info") or {}).get("product") if isinstance(data.get("info"), dict) else None
    product = product if isinstance(product, dict) else {}
    model = _text(product.get("machine_type"), identity.get("productName"))
    if "u1" not in model.lower().split():
        return None
    name = _text(identity.get("name"), identity.get("device_name"), product.get("device_name")) or model
    return name, data["objects"]


class Gateway:
    """Moonraker-shaped, read-only client for the printer Snapmaker Orca has selected."""

    address = "Snapmaker Orca"
    candidates = ()
    read_only = True

    def __init__(self, host=HOST, api_key="", data_dirs=None):
        self.dirs = list(data_dirs) if data_dirs is not None else globals()["data_dirs"]()

    def _get(self, port, path):
        try:
            with _LOOPBACK.open("http://127.0.0.1:%d%s" % (port, path), timeout=TIMEOUT) as r:
                return json.loads(r.read(MAX_ANSWER + 1)[:MAX_ANSWER].decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError):
            return None

    def _read(self):
        """(state, health, name, objects); state is one of REASONS or "connected"."""
        port = next((p for p in map(_port, self.dirs) if p), None)
        health = self._get(port, "/api/health") if port else None
        if not _healthy(health):
            return "not_running", None, None, None
        if not _signed_in(self._get(port, "/api/account")):
            return "signed_out", health, None, None
        if health.get("device_connected") is False:
            return "no_printer", health, None, None
        printer = _printer(self._get(port, "/api/cache/all"))
        if printer is None:
            return "no_printer", health, None, None
        return ("connected", health) + printer

    def state(self):
        state, health, name, _ = self._read()
        if state != "connected":
            return {"state": state}
        sn = health.get("sn")
        return {"state": state, "name": name, "sn": sn if isinstance(sn, str) else "",
                "version": _text(health.get("cli_version"))}

    def _objects(self):
        state, _, name, objects = self._read()
        if state != "connected":
            raise Unavailable(state)
        return name, objects

    def query(self, objects):
        _, status = self._objects()
        out = {}
        for key, fields in objects.items():
            value = status.get(key)
            if isinstance(value, dict):
                out[key] = {f: value[f] for f in fields if f in value} if fields else dict(value)
        return out

    def info(self):
        name, _ = self._objects()
        return {"hostname": name, "state": "ready", "software_version": ""}

    def _refuse(self, *args, **kwargs):
        raise ReadOnly(tr(READ_ONLY))

    # every other Moonraker call: nothing is ever sent through this connection
    raw = download_to = request = gcode_commands = gcode = print_start = upload = pause = resume = cancel = \
        emergency_stop = directory = metadata = thumbnail = roots = file_list = file_bytes = delete_file = \
        create_directory = move = delete_directory = ws_call = _refuse
