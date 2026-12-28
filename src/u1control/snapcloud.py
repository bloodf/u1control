"""Snapmaker Cloud, read-only, through Snapmaker Orca's own local connection.

Snapmaker Orca (AGPL-3.0, github.com/Snapmaker/OrcaSlicer) runs a helper that serves the printer selected in its
device tab on 127.0.0.1. It writes its port to a lock file; its open source documents the answers (GatewayProtocol.cpp
parse_health, GatewayAccount.cpp, GatewayDevice.cpp). We read three of them, the same way Snapmaker Orca does:
/api/health, /api/account (only "signed in or not"; the token in that answer is never kept) and /api/cache/all (the
printer's Moonraker objects, as u1-moonraker publishes them). Nothing is ever sent to the printer this way: every
command raises ReadOnly. Anything we don't recognise reads as "not available", never as a guess.

All callers share one snapshot of those answers (SNAPSHOT_FOR), read one at a time. Only a real answer decides a
state: a timeout, a 5xx or a broken answer keeps the last reading through a short blip (GRACE_READS, GRACE_SECONDS),
then says Snapmaker Orca isn't answering."""

import http.client
import json
import ntpath
import os
import posixpath
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from i18n import tr
from moonraker import PrinterError, _NoRedirect

APP_DIR = "Snapmaker_Orca"
HOST = "snapmaker-cloud"
GATEWAY_KEY = "snapmaker-orca-read-only"   # only an explicit opt-in may use the local helper
LOCK = os.path.join("snapmaker_control", "data", "snapmaker_control.lock")
TIMEOUT = 3          # s: /api/health and /api/account
CACHE_TIMEOUT = 8    # s: /api/cache/all, every Moonraker object of the printer
MAX_ANSWER = 8 << 20
SNAPSHOT_FOR = 1.0   # s: one reading answers every caller this long
ACCOUNT_FOR = 30.0   # s: a "signed in" answer is trusted this long (and again checked after any failure)
GRACE_READS = 2      # failed readings in a row that still show the last good one ...
GRACE_SECONDS = 6.0  # ... for at most this long after the first of them
_clock = time.monotonic

READ_ONLY = "Not available through Snapmaker Orca's connection"
NOT_RUNNING = "Snapmaker Orca isn't running. Open it to see your U1 through Snapmaker Cloud."
SIGNED_OUT = "Sign in to Snapmaker Orca to see your U1 through Snapmaker Cloud."
OTHER_U1 = "the U1 it went to isn't the one chosen in Settings > Snapmaker Cloud now"


class OtherU1(PrinterError):
    """A job of one of the account's U1s while another one is chosen: it waits, never reads the other U1."""


def host_for(sn):
    """One of the account's U1s by serial: its print jobs and spool links are its own, never another U1's."""
    return HOST + "/" + urllib.parse.quote(sn, safe="") if sn else HOST


def serial_of(host):
    """host_for's serial, "" for any other host (the plain HOST included)."""
    text = str(host or "").strip().rstrip("/").split("://", 1)[-1]
    head, _, sn = text.partition("/")
    return urllib.parse.unquote(sn) if head.lower() == HOST and sn else ""
NO_PRINTER = "Select your U1 in Snapmaker Orca's Device tab."
NO_ANSWER = "Snapmaker Orca isn't answering. U1 Control keeps trying."
NO_ACCESS = "OrcaSlicer didn't let U1 Control read Snapmaker Orca's connection. Restart OrcaSlicer and allow it."
CLOUD_BRIDGE = "Select a user preset with the U1 Control print bridge to print through Snapmaker Cloud."
CHOOSE = "Signed in. Choose your U1 below."
SIGN_IN_HERE = "Sign in below to use your Snapmaker account."   # signed out, and no Snapmaker Orca found to help
REASONS = {"not_running": NOT_RUNNING, "signed_out": SIGNED_OUT, "no_printer": NO_PRINTER, "no_answer": NO_ANSWER,
           "no_access": NO_ACCESS}
CONNECTED = "Connected to %s"
# Settings > Snapmaker Cloud: sent with the config, so the page carries no copy of them in every language
TEXT = {"title": "Snapmaker Cloud (experimental)",
        "help": "See and control your U1 through your Snapmaker account, also away from your network.",
        "enable": "Use Snapmaker Cloud",
        "note": "Sign in here and choose your U1. Snapmaker Orca can stay closed. The camera and touchscreen need LAN.",
        "gateway": "Allow read-only access through Snapmaker Orca",
        "gateway_help": "Only while signed out here. This option requires Snapmaker Orca to be open and signed in.",
        "account": "Snapmaker account",
        "account_help": "U1 Control sends your password to Snapmaker only as a one-way code and never keeps it; "
                        "it keeps the sign-in on this computer.",
        "email": "Email", "password": "Password", "code": "Code from the email", "region": "Region",
        "region_global": "Global", "region_cn": "China mainland", "sign_in": "Sign in",
        "send_code": "Email me a code", "code_sent": "Code sent. Check your email.", "use_password": "Use my password",
        "signed_in_as": "Signed in as %s", "sign_out": "Sign out", "printer": "Printer",
        "choose_printer": "Choose your U1", "no_printers": "No printer on this account. Add your U1 in the Snapmaker app first.",
        "reload": "Reload"}

_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())   # never a proxy or a redirect


class SetupRequired(PrinterError):
    """Account mode is on, but there is no printer yet. Keep the other connections out of it."""


class ReadOnly(PrinterError):
    status = 405


class _Failed(Exception):
    """No answer to trust (timeout, refused, 5xx, cut or too big): `state` is what it means once the blip lasts."""

    def __init__(self, state):
        super().__init__(state)
        self.state = state


class _Refused(_Failed):
    def __init__(self):
        super().__init__("not_running")


class Unavailable(PrinterError):
    def __init__(self, state):
        super().__init__(tr(REASONS[state]))
        self.state = state


def data_dirs(platform=sys.platform, env=os.environ):
    """Where Snapmaker Orca keeps its data (wxStandardPaths user data dir + its app key), in that platform's path form."""
    if platform == "darwin":
        return [posixpath.join(env.get("HOME", ""), "Library", "Application Support", APP_DIR)]
    if platform.startswith("win"):
        return [ntpath.join(env.get("APPDATA", ""), APP_DIR)]
    base = env.get("XDG_CONFIG_HOME") or posixpath.join(env.get("HOME", ""), ".config")
    return [posixpath.join(base, APP_DIR)]


def _port(data_dir):
    """The helper's port from its lock file when it says it is serving Snapmaker Orca, else None."""
    try:
        with open(os.path.join(data_dir, LOCK), encoding="utf-8") as f:
            lock = json.load(f)
    except PermissionError:
        raise   # OrcaSlicer's sandbox, not a missing Snapmaker Orca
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
        flag = data.get("is_login", data.get("isLogin"))
        if isinstance(flag, bool):
            return ok and flag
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
    if "u1" not in model.lower().replace("-", " ").replace("_", " ").split():
        return None
    name = _text(identity.get("name"), identity.get("device_name"), product.get("device_name")) or model
    return name, data["objects"]


class Gateway:
    """Moonraker-shaped, read-only client for the printer Snapmaker Orca has selected."""

    address = "Snapmaker Orca"
    candidates = ()
    read_only = True
    remote = True   # no camera or screen this way

    def __init__(self, host=HOST, api_key="", data_dirs=None):
        self.dirs = list(data_dirs) if data_dirs is not None else globals()["data_dirs"]()
        self._lock = threading.Lock()   # one reading at a time; the others wait for it and share it
        self._snap, self._snap_at = None, float("-inf")
        self._good, self._fails, self._first_fail = None, 0, None
        self._signed_at = None   # when /api/account last said "signed in" (only that yes, never the answer)

    def _get(self, port, path, timeout, state):
        """The JSON answer of a GET; None for a 4xx (the helper's own answer). Raises _Failed when there is none."""
        try:
            with _LOOPBACK.open("http://127.0.0.1:%d%s" % (port, path), timeout=timeout) as r:
                body = r.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code >= 500:
                raise _Failed(state) from e
            return None
        except urllib.error.URLError as e:
            if isinstance(e.reason, PermissionError):
                raise e.reason from e
            if isinstance(e.reason, ConnectionRefusedError):
                raise _Refused() from e
            raise _Failed(state) from e
        except PermissionError:
            raise
        except ConnectionRefusedError as e:
            raise _Refused() from e
        except (OSError, http.client.HTTPException) as e:
            raise _Failed(state) from e
        if len(body) > MAX_ANSWER:
            raise _Failed(state)
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError as e:
            raise _Failed(state) from e

    def _fetch(self):
        """(state, health, name, objects) from the helper; a refused GET re-reads the lock and tries its new port once."""
        port = next((p for p in map(_port, self.dirs) if p), None)
        if not port:
            return "not_running", None, None, None
        try:
            return self._fetch_from(port)
        except _Refused:
            again = next((p for p in map(_port, self.dirs) if p), None)
            if not again:
                return "not_running", None, None, None
            if again == port:
                raise
            return self._fetch_from(again)

    def _fetch_from(self, port):
        health = self._get(port, "/api/health", TIMEOUT, "not_running")
        if not _healthy(health):
            return "not_running", None, None, None
        if self._signed_at is None or _clock() - self._signed_at >= ACCOUNT_FOR:
            if not _signed_in(self._get(port, "/api/account", TIMEOUT, "no_answer")):
                self._signed_at = None
                return "signed_out", health, None, None
            self._signed_at = _clock()
        if health.get("device_connected") is False:
            self._signed_at = None   # checked again with the printer back
            return "no_printer", health, None, None
        printer = _printer(self._get(port, "/api/cache/all", CACHE_TIMEOUT, "no_answer"))
        if printer is None:
            return "no_printer", health, None, None
        return ("connected", health) + printer

    def _read(self):
        """(state, health, name, objects); state is one of REASONS or "connected"."""
        with self._lock:
            now = _clock()
            if now - self._snap_at < SNAPSHOT_FOR:
                return self._snap
            try:
                snap = self._fetch()
                self._fails, self._first_fail = 0, None
            except PermissionError:
                snap = ("no_access", None, None, None)
            except _Failed as e:
                self._signed_at = None
                self._fails += 1
                if self._first_fail is None:
                    self._first_fail = now
                keep = self._good is not None and self._fails <= GRACE_READS and now - self._first_fail < GRACE_SECONDS
                snap = self._good if keep else (e.state, None, None, None)
            if snap[0] == "connected":
                self._good = snap
            elif snap is not self._good:
                self._good = None
            self._snap, self._snap_at = snap, _clock()
            return snap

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
        emergency_stop = firmware_restart = directory = metadata = thumbnail = roots = file_list = file_bytes = delete_file = \
        create_directory = move = delete_directory = ws_call = _refuse
