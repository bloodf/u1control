"""Moonraker client for the Snapmaker U1 (stdlib only).

Stock and extended U1 firmware both serve Moonraker behind nginx on port 80 and
directly on 7125. The client tries the address as given, then :7125 (a plain http address without a port or
path only). The address may also be a reverse proxy: https://u1.example.com[:port][/prefix]; the prefix is kept for
every request, and the websocket goes over TLS (wss) for https.
"""

import base64
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# Load hostname codecs up front so the first request on a worker thread does not import them lazily.
import encodings.idna  # noqa: F401
from i18n import tr

MOONRAKER_PORT = 7125
MAX_BODY = 64 * 1024 * 1024
MAX_DOWNLOAD = 4 * 1024 ** 3   # bytes: a saved printer file (time-lapses are tens of MB); more is not a U1 file


WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
FALLBACK_STATUSES = (404, 502, 503)   # "not Moonraker here": try the next candidate port
# Served by the U1's web server on port 80, never by Moonraker on :7125 (Extended camera, remote screen, Firmware Config)
WEB_PATHS = ("/webcam/", "/webcam2/", "/screen/", "/firmware-config/")
ACTION_TIMEOUT = 60.0   # s: Moonraker answers pause/resume/cancel only once Klipper's macro (park, reheat) has run
NO_ANSWER = "no answer from the printer in time; it may still be doing it. Check its state before trying again"


# Why the printer couldn't be reached, in words the user can act on; the addresses and the system's own text go to the log.
REACH_REASONS = {
    "wrong": "another device answers at the printer address. Check the address",
    "unknown": "the printer address wasn't found on the network. Check the address",
    "refused": "the connection was refused. Check the address, or wait until the printer has started",
    "timeout": "the connection timed out. Check that the printer is on and on the same network",
    "failed": "the connection failed. Check that the printer is on and on the same network",
}


def reach_kind(e):
    """The REACH_REASONS key for a failed connection (an OSError, its URLError reason, or a ValueError)."""
    e = getattr(e, "reason", e)
    if isinstance(e, (json.JSONDecodeError, UnicodeDecodeError)):   # something answered, but not Moonraker / Spoolman
        return "wrong"
    if isinstance(e, (ssl.SSLError, ValueError)):   # a TLS failure or an address urllib can't use
        return "failed"
    if isinstance(e, socket.gaierror):
        return "unknown"
    if isinstance(e, ConnectionRefusedError):
        return "refused"
    if isinstance(e, (TimeoutError, socket.timeout)):
        return "timeout"
    return "failed"


_recent_logged = {}   # message -> when it was last written
LOG_AGAIN_AFTER = 600.0   # s: a message still repeating is written again this often
LOG_RECENT_MAX = 32


def log_once(msg):
    """stderr (OrcaSlicer's python log), each failure once while it repeats: the status poll retries every few seconds.
    Recent messages are kept per message, so two printers (or a printer and Spoolman) failing in turn don't alternate."""
    now = time.monotonic()
    last = _recent_logged.get(msg)
    if last is not None and now - last < LOG_AGAIN_AFTER:
        return
    _recent_logged.pop(msg, None)
    _recent_logged[msg] = now
    while len(_recent_logged) > LOG_RECENT_MAX:
        del _recent_logged[next(iter(_recent_logged))]
    try:
        print("[u1control] " + str(msg), file=sys.stderr, flush=True)
    except Exception:   # logging never raises (a cp1252 console, a closed stream)
        pass


def _local(fn, *args):
    """fn(*args) on this computer's disk: its OSError (disk full, no permission) is said as it is, never as a
    network failure."""
    try:
        return fn(*args)
    except OSError as e:
        raise PrinterError(tr("download failed: %s") % (e.strerror or e)) from e


class PrinterError(RuntimeError):
    """A printer request failed; the message is safe to show the user."""
    status = None   # HTTP status when the printer answered with one
    reach = None    # REACH_REASONS key when the printer wasn't reached at all


class DownloadTooLarge(PrinterError):
    """A download went over its limit: what was written is not worth keeping."""


class UploadCancelled(Exception):
    """The caller's cancelled() said stop while an upload was running."""


def unconfirmed_upload_advice():
    return tr("The file may have arrived. No print start was requested. "
              "Check Files on this U1. If in doubt, do not resend the file.")


class UploadUnconfirmed(PrinterError):
    """The U1 may have stored the file. Do not replay the upload or start the requested name."""

    def __init__(self, message=None):
        detail = message or tr("printer didn't answer %s") % "/server/files/upload"
        super().__init__(unconfirmed_upload_advice() + "\n" + detail)


def upload_matches(answer, filename, size=None):
    """Check the direct and wrapped forms of the upload-only receipt."""
    if not isinstance(answer, dict) or ("result" in answer and "item" in answer):
        return False
    result = answer.get("result", answer)
    item = result.get("item") if isinstance(result, dict) else None
    if not isinstance(item, dict) or item.get("root") != "gcodes" or not filename:
        return False
    if item.get("path") not in (filename, "/" + filename):
        return False
    if "size" in item and (type(item["size"]) is not int or item["size"] < 0
                           or (size is not None and item["size"] != size)):
        return False
    # A plain upload never starts or queues the file. Never issue Start on a contradictory reply.
    return all("error" not in part and part.get("print_started", False) is False
               and part.get("print_queued", False) is False
               and part.get("action", "create_file") in ("create_file", "modify_file")
               for part in (answer, result, item))


def _upload_receipt(data, headers, filename, size):
    """Keep the original response for callers after verifying the file."""
    def unique_object(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):   # a second item.path must not silently replace the first
            raise ValueError
        return obj

    def invalid_number(token):
        raise ValueError   # json.loads would accept NaN and Infinity

    if not data:
        raise UploadUnconfirmed()
    try:
        length = (headers or {}).get("Content-Length")
        if length is not None and int(length) != len(data):   # read(limit + 1) can return short at EOF
            raise ValueError
        answer = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=invalid_number)
        if not upload_matches(answer, filename, size):
            raise ValueError
    except (ValueError, RecursionError):
        raise UploadUnconfirmed(tr("the printer sent a broken answer (%s)") % "/server/files/upload") from None
    return answer


def normalize_host(host):
    """'192.168.1.5' -> 'http://192.168.1.5'; 'HTTPS://u1.example.com/u1/' -> 'https://u1.example.com/u1'
    (scheme, host, port and path prefix kept; query and fragment dropped). Raises PrinterError."""
    host = (host or "").strip().strip('"')
    if not host.rstrip("/"):
        raise PrinterError(tr("no printer address configured"))
    if "://" not in host:
        host = "http://" + host
    try:
        parts = urllib.parse.urlsplit(host)
        parts.port   # a port that isn't a number raises here
    except ValueError:
        raise PrinterError(tr("can't read printer address %r") % host) from None
    scheme = parts.scheme.lower()
    # A space or control character in the prefix would break the websocket's hand-made request line (ws_call).
    bad_path = any(c.isspace() or not c.isprintable() for c in parts.path)
    if scheme not in ("http", "https") or not parts.hostname or bad_path:
        raise PrinterError(tr("can't read printer address %r") % host)
    netloc = parts.netloc.rpartition("@")[2]   # user:password@ never travels on (Moonraker on the U1 takes no login)
    return "%s://%s%s" % (scheme, netloc, parts.path.rstrip("/"))


def permission_origin(host):
    """The scheme://host OrcaSlicer's network permission is granted for (every port and path on it): one grant per
    printer instead of one per URL. "" when the address can't be read."""
    try:
        parts = urllib.parse.urlsplit(normalize_host(host))
    except PrinterError:
        return ""
    name = parts.hostname
    return "%s://%s" % (parts.scheme, "[%s]" % name if ":" in name else name)


# OrcaSlicer saves a runtime network approval for the exact URL it saw, so a printer or Spoolman not declared at load
# (first used this session) asked once per thumbnail, time-lapse picture and screen tap (GitHub #73). Before anything
# else goes to a host, OrcaSlicer is asked for the bare scheme://host: that approval covers every path and port on it.
_PROBE = urllib.request.OpenerDirector()   # no handlers: open() raises urllib's audit event and reaches nothing
_host_wide = set()    # scheme://host OrcaSlicer let through
_host_asked = {}      # scheme://host -> (time of the last refused ask, seconds before asking again)
_host_lock = threading.Lock()
HOST_ASK_RETRY, HOST_ASK_RETRY_MAX = 10.0, 60.0


def ask_host_wide(url, force=False):
    """Raise PermissionError until OrcaSlicer lets scheme://host of url through. Asked again only after a back-off:
    OrcaSlicer 2.5.1 shows one dialog per refused attempt, and there is no way to ask whether a grant exists.
    force: the user's own click on the UI thread (Allow, Search again) asks at once."""
    origin = permission_origin(url)
    if not origin or origin in _host_wide:
        return
    now = time.monotonic()
    with _host_lock:
        last, wait = _host_asked.get(origin, (None, 0.0))
        if not force and last is not None and now - last < wait:
            raise PermissionError(tr("waiting for your answer to OrcaSlicer's network permission for %s") % origin)
        _host_asked[origin] = (now, min(max(wait * 2, HOST_ASK_RETRY), HOST_ASK_RETRY_MAX))
    _PROBE.open(origin)   # OrcaSlicer raises PermissionError while the answer is pending or no
    _host_wide.add(origin)


class _AskHostWide(urllib.request.BaseHandler):
    """Runs before urllib's audit event, so the exact URL is only judged once its host is let through."""

    def http_request(self, req):
        ask_host_wide(req.full_url)
        return req

    https_request = http_request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is answered as the HTTP error it is: following it would carry X-Api-Key to wherever it points."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# http(s) only: no file:, ftp: or data: handlers, no redirects, no system proxy.
_NO_PROXY = urllib.request.OpenerDirector()
for _h in (urllib.request.ProxyHandler({}), _AskHostWide(), urllib.request.UnknownHandler(),
           urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(), urllib.request.HTTPDefaultErrorHandler(),
           _NoRedirect(), urllib.request.HTTPErrorProcessor()):
    _NO_PROXY.add_handler(_h)
del _h


# The commands U1 Control looks for before it offers an option (u1.FEATURE_COMMANDS and the live cover fans).
FEATURE_COMMANDS = frozenset({"SET_PRINT_PREFERENCES", "DEFECT_DETECTION_CONFIG", "SET_PURIFIER", "SET_PURIFIER_MODE"})


def merge_gcode_commands(primary, query):
    """The printer's command names, upper case: primary (gcode/help) plus, when it lacks one of FEATURE_COMMANDS, the
    gcode object's "commands". Klipper's help leaves out commands without a description; there their value is {}."""
    cmds = frozenset(str(k).upper() for k in primary) if isinstance(primary, dict) else frozenset()
    if FEATURE_COMMANDS <= cmds:
        return cmds
    try:
        status = query({"gcode": ["commands"]})
    except PrinterError:
        return cmds
    gcode = status.get("gcode") if isinstance(status, dict) else None
    extra = gcode.get("commands") if isinstance(gcode, dict) else None
    return cmds | frozenset(str(k).upper() for k in extra) if isinstance(extra, dict) else cmds


class Moonraker:
    def __init__(self, host, api_key="", timeout=5.0, opener=None):
        base = normalize_host(host)
        parts = urllib.parse.urlsplit(base)
        name = "[%s]" % parts.hostname if ":" in parts.hostname else parts.hostname
        # Moonraker's own port answers plain http at the root: no fallback for https (a proxy) or a path prefix.
        direct = parts.scheme == "http" and not parts.port and not parts.path
        self.candidates = [base, "http://%s:%d" % (name, MOONRAKER_PORT)] if direct else [base]
        # The web server's own pages (WEB_PATHS) live on port 80 even when Moonraker was given or found on :7125.
        plain = parts.scheme == "http" and not parts.path and parts.port in (None, MOONRAKER_PORT)
        self.web = "http://%s" % name if plain else base
        self.hostname = parts.hostname
        # A key is one token: whitespace or control characters (a pasted line break) would end the header early and
        # write the rest as headers of its own into the hand-made websocket handshake (ws_call).
        self.api_key = "".join(c for c in (api_key or "") if c.isprintable() and not c.isspace())
        self.timeout = timeout
        self.base = None
        self._open = (opener or _NO_PROXY).open

    # ---------------------------------------------------------------- transport

    def _headers(self, extra=None, key=True):
        headers = {"Accept": "application/json"}
        if self.api_key and key:
            headers["X-Api-Key"] = self.api_key
        headers.update(extra or {})
        return headers

    def raw(self, method, path, body=None, headers=None, timeout=None, base=None, limit=MAX_BODY, key=True):
        """One HTTP request against one base URL. Returns (bytes, response headers); an answer of more than
        `limit` bytes is refused. key=False leaves the API key out (a page that is not Moonraker's).
        A printer not reached raises PrinterError with .reach set (the translated reason); PermissionError (OrcaSlicer's
        network permission) passes as it is."""
        if base is None and path.startswith(WEB_PATHS):
            base = self.web
        req = urllib.request.Request((base or self.base or self.candidates[0]) + path, data=body,
                                     method=method, headers=self._headers(headers, key))
        try:
            with self._open(req, timeout=timeout or self.timeout) as resp:
                data = resp.read(limit + 1)
                if len(data) > limit:
                    raise PrinterError(tr("printer response too large"))
                return data, resp.headers
        except urllib.error.HTTPError as e:
            raise _http_error(e)
        except http.client.HTTPException as e:   # not an OSError: a broken answer must not escape as one
            raise PrinterError(tr("the printer sent a broken answer (%s)") % (type(e).__name__,)) from e
        except PermissionError:
            raise
        except (OSError, ValueError) as e:   # URLError, a timeout, a reset, an address urllib can't use
            raise _unreached(e) from e

    def stream_request(self, path, timeout):
        """(connection not opened yet, request target, headers) for a page of the U1's web server whose body does not
        end (the camera's streams, WEB_PATHS): the caller reads it. Raises PermissionError as raw() does."""
        ask_host_wide(self.web)
        parts = urllib.parse.urlsplit(self.web)
        secure = parts.scheme == "https"   # TLS to the proxy, verified as any https request is
        connection = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        conn = connection(parts.hostname, parts.port or (443 if secure else 80), timeout=timeout)
        return conn, parts.path + path, self._headers({"Accept": "*/*", "Cache-Control": "no-cache"})

    def download_to(self, path, open_out, timeout=30, limit=MAX_DOWNLOAD):
        """Stream /server/files/<path> into the binary file returned by open_out(), which is only
        called once the printer has answered, so a missing file creates nothing. Returns the byte count.
        More than `limit` bytes raises DownloadTooLarge: before open_out() when the announced length says so,
        else as soon as the stream passes it, so a printer can't fill the disk."""
        req = urllib.request.Request(self._resolved() + "/server/files/" + urllib.parse.quote(path),
                                     headers=self._headers())
        total = 0
        too_large = DownloadTooLarge(tr("%s is larger than %s; nothing was saved")
                                     % (path.rsplit("/", 1)[-1], _size_text(limit)))
        try:
            with self._open(req, timeout=timeout) as resp:
                length = resp.headers.get("Content-Length")
                if length and length.isdigit() and int(length) > limit:
                    raise too_large
                with _local(open_out) as out:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            # http.client ends a body cut short without an error: the length says it is incomplete
                            if length and length.isdigit() and total != int(length):
                                raise PrinterError(tr("download incomplete: %d of %s bytes") % (total, length))
                            return total
                        total += len(chunk)
                        if total > limit:
                            raise too_large
                        _local(out.write, chunk)
        except urllib.error.HTTPError as e:
            raise _http_error(e)
        except (OSError, http.client.HTTPException) as e:
            log_once("download %s failed: %s" % (path, getattr(e, "reason", e)))
            raise PrinterError(tr("download failed: %s") % tr(REACH_REASONS[reach_kind(e)]))

    def request(self, method, path, params=None, json_body=None, timeout=None):
        """JSON request; returns Moonraker's "result". Picks the working port on first use."""
        if params:
            path += ("&" if "?" in path else "?") + urllib.parse.urlencode(params, doseq=True)
        body, headers = None, None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        pinned = self.base
        bases = [pinned] if pinned else self.candidates
        errors, kinds = [], []
        for base in bases:
            try:
                data, _ = self.raw(method, path, body, headers, timeout, base)
                payload = json.loads(data.decode("utf-8") or "{}")
            except (PrinterError, OSError, ValueError) as e:   # OSError: OrcaSlicer's permission said no
                answered = isinstance(e, PrinterError) and e.reach is None
                if pinned and pinned != self.candidates[0] and (not answered or e.status in FALLBACK_STATUSES):
                    self.base = None   # the fallback port it settled on failed: every port is tried again next time
                if answered:
                    if pinned or e.status not in FALLBACK_STATUSES or base == bases[-1]:
                        raise
                    errors.append("%s (HTTP %d)" % (base, e.status))
                    kinds.append("wrong")
                    continue
                cause = e.__cause__ if isinstance(e, PrinterError) else e   # unreachable, or not Moonraker here
                errors.append("%s (%s)" % (base, getattr(cause, "reason", cause)))
                kinds.append(reach_kind(cause))
                if kinds[-1] == "timeout":
                    break  # host is down: the other port won't answer either
                continue
            self.base = base
            return payload.get("result") if isinstance(payload, dict) else payload
        log_once("can't reach the U1 at %s" % "; ".join(errors))
        # The most telling one: a port that refused says the host is up, more than another port that timed out.
        kind = next((k for k in ("refused", "unknown", "timeout", "wrong") if k in kinds), "failed")
        err = PrinterError(tr(REACH_REASONS[kind]))
        err.reach = kind
        raise err

    def _resolved(self):
        """The base URL that answers (Moonraker on :80 or :7125), probed with /printer/info when not known yet. A probe
        that fails leaves the first one: the request itself then says what is wrong."""
        if not self.base and len(self.candidates) > 1:
            try:
                self.request("GET", "/printer/info", timeout=3)   # short: the call itself waits its own time after it
            except Exception:   # best effort, whatever went wrong
                pass
        return self.base or self.candidates[0]

    @property
    def address(self):
        return (self.base or self.candidates[0]).split("://", 1)[1]

    # ---------------------------------------------------------------- printer

    def info(self):
        return self.request("GET", "/printer/info")

    def query(self, objects):
        """objects: {"print_stats": None | ["state", ...]} -> status dict."""
        params = {name: ",".join(fields) if fields else "" for name, fields in objects.items()}
        query = "&".join(urllib.parse.quote(k, safe="") + ("=" + urllib.parse.quote(v, safe=",") if v else "")
                         for k, v in params.items())
        result = self.request("GET", "/printer/objects/query?" + query)
        status = result.get("status") if isinstance(result, dict) else None
        return status if isinstance(status, dict) else {}

    def object_list(self):
        """Klipper's loaded object names (/printer/objects/list), or None for an answer without that list."""
        result = self.request("GET", "/printer/objects/list")
        objects = result.get("objects") if isinstance(result, dict) else None
        return objects if isinstance(objects, list) else None

    def gcode_commands(self):
        """The G-code commands this printer's Klipper registers (read only), upper case."""
        return merge_gcode_commands(self.request("GET", "/printer/gcode/help"), self.query)

    def gcode(self, script, timeout=30):
        return self.request("POST", "/printer/gcode/script", json_body={"script": script}, timeout=timeout)

    def print_start(self, filename):
        return self.request("POST", "/printer/print/start", json_body={"filename": filename})

    def upload(self, local_path, name, progress=None, cancelled=None, timeout=300):
        """POST /server/files/upload (root gcodes) as multipart, streamed from disk. progress(sent, total) after
        each chunk; cancelled() -> True stops the upload (raises UploadCancelled). Returns the confirmed receipt."""
        boundary = "u1control" + os.urandom(12).hex()
        quoted = re.sub(r"[\r\n]+", " ", name).replace("\\", "_").replace('"', "_")   # nothing breaks the header
        head = ('--%s\r\nContent-Disposition: form-data; name="root"\r\n\r\ngcodes\r\n'
                '--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n' % (boundary, boundary, quoted)).encode("utf-8")
        tail = ("\r\n--%s--\r\n" % boundary).encode("ascii")
        size = os.path.getsize(local_path)
        tail_offered = False

        def body():
            nonlocal tail_offered
            yield head
            sent = 0
            with open(local_path, "rb") as f:
                while True:
                    if cancelled and cancelled():
                        raise UploadCancelled()
                    chunk = f.read(256 * 1024)
                    if not chunk:
                        break
                    sent += len(chunk)
                    yield chunk
                    if progress:
                        progress(sent, size)
            tail_offered = True   # the last bytes may reach the printer even if the reply never reaches us
            yield tail

        if cancelled and cancelled():
            raise UploadCancelled()
        if not self.base:
            self.info()   # pick the working port first: a streamed body can't be replayed on the next one
        headers = {"Content-Type": "multipart/form-data; boundary=" + boundary,
                   "Content-Length": str(len(head) + size + len(tail))}
        try:
            data, reply_headers = self.raw("POST", "/server/files/upload", body(), headers, timeout)
        except (PrinterError, OSError) as e:
            cause = e.__cause__ if isinstance(e, PrinterError) else e
            if tail_offered and getattr(e, "status", None) is None:
                raise UploadUnconfirmed(None if isinstance(cause, OSError) else str(e)) from e
            if isinstance(e, PrinterError) and e.reach is None:
                raise
            log_once("upload of %s failed: %s" % (name, getattr(cause, "reason", cause)))
            raise PrinterError(tr("upload failed: %s") % tr(REACH_REASONS[reach_kind(cause)]))
        return _upload_receipt(data, reply_headers, quoted, size)

    def _print_action(self, path):
        """pause/resume/cancel: Moonraker answers once Klipper's macro has run, which takes longer than a status read."""
        try:
            return self.request("POST", path, timeout=max(ACTION_TIMEOUT, self.timeout))
        except PrinterError as e:
            if e.reach != "timeout":
                raise
            raise PrinterError(tr(NO_ANSWER)) from e

    def pause(self):
        return self._print_action("/printer/print/pause")

    def resume(self):
        return self._print_action("/printer/print/resume")

    def cancel(self):
        return self._print_action("/printer/print/cancel")

    def emergency_stop(self):
        # U1 Moonraker registers printer.emergency_stop for websocket/MQTT only. It bypasses the gcode
        # queue, so it is tried first; M112 is the fallback when the websocket is unavailable.
        try:
            return self.ws_call("printer.emergency_stop", timeout=3)
        except (PrinterError, OSError, ValueError):
            return self.gcode("M112", timeout=5)

    def firmware_restart(self):
        """Brings Klipper back from shutdown (after an emergency stop). Falls back to the websocket method
        when this Moonraker doesn't serve the HTTP route."""
        try:
            return self._print_action("/printer/firmware_restart")
        except PrinterError as e:
            if e.status not in (404, 405) and e.reach != "wrong":   # "wrong": every port said 404
                raise
            return self.ws_call("printer.firmware_restart", timeout=15)

    # ---------------------------------------------------------------- files

    def directory(self, path="gcodes", extended=True):
        return self.request("GET", "/server/files/directory",
                            {"path": path, "extended": "true" if extended else "false"}) or {}

    def metadata(self, filename):
        return self.request("GET", "/server/files/metadata", {"filename": filename}) or {}

    def thumbnail(self, relative_path):
        """Thumbnail bytes for a path relative to the gcodes root."""
        data, _ = self.raw("GET", "/server/files/gcodes/" + urllib.parse.quote(relative_path), base=self._resolved())
        return data

    def roots(self):
        """Moonraker's file roots: [{"name", "path", "permissions"}]."""
        return self.request("GET", "/server/files/roots") or []

    def file_list(self, root):
        """Every file under a root, as a flat list: [{"path" (relative to the root), "size", "modified"}]."""
        return self.request("GET", "/server/files/list", {"root": root}) or []

    def file_bytes(self, path, limit):
        """A small file's bytes; path includes the root. A file of more than `limit` bytes is refused."""
        data, _ = self.raw("GET", "/server/files/" + urllib.parse.quote(path), limit=limit, base=self._resolved())
        return data

    def delete_file(self, path):
        """path includes the root, e.g. 'gcodes/sub/part.gcode'."""
        return self.request("DELETE", "/server/files/" + urllib.parse.quote(path))

    def create_directory(self, path):
        return self.request("POST", "/server/files/directory", json_body={"path": path})

    def move(self, source, dest):
        """Move or rename a file or folder; both paths include the root."""
        return self.request("POST", "/server/files/move", json_body={"source": source, "dest": dest})

    def delete_directory(self, path, force=False):
        return self.request("DELETE", "/server/files/directory", {"path": path, "force": str(bool(force)).lower()})

    # ---------------------------------------------------------------- websocket rpc

    def ws_call(self, method, params=None, timeout=None):
        """One JSON-RPC call over Moonraker's websocket. Some U1 methods (camera.*, printer.emergency_stop)
        are registered for websocket/MQTT only, not HTTP."""
        # An emergency stop waits for no port probe: M112 over HTTP (which probes) is its fallback.
        base = (self.base or self.candidates[0]) if method == "printer.emergency_stop" else self._resolved()
        if method != "printer.emergency_stop":   # never held back by a pending ask; OrcaSlicer still judges it
            ask_host_wide(base)
        parts = urllib.parse.urlsplit(base)
        secure = parts.scheme == "https"   # wss: TLS to the proxy, verified as any https request is
        port = parts.port or (443 if secure else 80)
        plain = socket.create_connection((parts.hostname, port), timeout=timeout or self.timeout)
        try:
            sock = ssl.create_default_context().wrap_socket(plain, server_hostname=parts.hostname) if secure else plain
        except BaseException:
            plain.close()
            raise
        with sock:
            key = base64.b64encode(os.urandom(16)).decode()
            extra = "X-Api-Key: %s\r\n" % self.api_key if self.api_key else ""
            sock.sendall(("GET %s/websocket HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
                          "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n%s\r\n"
                          % (parts.path, parts.netloc.rsplit("@", 1)[-1], key, extra)).encode())
            head, buf = _read_handshake(sock)
            lines = head.split(b"\r\n")
            if b" 101 " not in lines[0]:
                raise PrinterError(tr("printer refused the websocket"))
            accept = base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest())
            got = next((l.split(b":", 1)[1].strip() for l in lines[1:] if l.lower().startswith(b"sec-websocket-accept:")), b"")
            if got != accept:
                raise PrinterError(tr("bad websocket handshake"))
            reader = _Reader(sock, buf)
            req_id = int(time.time() * 1000) & 0x7FFFFFFF
            _ws_send(sock, json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {}, "id": req_id}))
            deadline = time.monotonic() + (timeout or self.timeout)
            while time.monotonic() < deadline:
                msg = json.loads(_ws_recv(reader))
                if isinstance(msg, dict) and msg.get("id") == req_id:
                    if "error" in msg:
                        err = msg["error"]
                        raise PrinterError(tr("printer said: %s") % (err.get("message", err) if isinstance(err, dict) else err))
                    return msg.get("result")
            raise PrinterError(tr("printer didn't answer %s") % method)


def _size_text(size):
    """A byte count as people read it: '4 GB', '512 MB', else '1000 B' (whole units only, as the limits are)."""
    for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("kB", 1024)):
        if size >= scale and size % scale == 0:
            return "%d %s" % (size // scale, unit)
    return "%d B" % size


def _unreached(e):
    """PrinterError for a printer not reached (an OSError or ValueError from urllib), in the user's words."""
    log_once("can't reach the U1: %s" % (getattr(e, "reason", e),))
    err = PrinterError(tr(REACH_REASONS[reach_kind(e)]))
    err.reach = reach_kind(e)
    return err


def _http_error(e):
    try:
        body = e.read(65536).decode("utf-8", "replace")
    except Exception:
        body = ""
    finally:
        e.close()
    try:
        msg = json.loads(body)["error"]["message"]
    except Exception:
        msg = _plain_error(body, e) or "HTTP %d" % e.code
    if e.code in (401, 403):
        msg = tr("access denied (%s); set the API key in the printer connection settings") % msg
    err = PrinterError(tr("printer said: %s") % msg)
    err.status = e.code
    return err


def _plain_error(body, e):
    """The first line of a text/plain error (Firmware Config's "ERROR: Another operation is already in progress" with
    its 409), without the "ERROR:"; "" for any other body (a web page is not a message)."""
    kind = ((getattr(e, "headers", None) or {}).get("Content-Type") or "").split(";", 1)[0].strip().lower()
    line = next((l.strip() for l in body.splitlines() if l.strip()), "")
    if kind != "text/plain" or not line:
        return ""
    return (line[6:].strip() if line.upper().startswith("ERROR:") else line)[:300]


def _read_handshake(sock, limit=16384):
    """(header bytes, bytes already received after the headers: the start of the frame stream)."""
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk or len(buf) > limit:
            raise PrinterError(tr("bad websocket handshake"))
        buf += chunk
    head, _, rest = buf.partition(b"\r\n\r\n")
    return head, rest


class _Reader:
    def __init__(self, sock, buf=b""):
        self.sock, self.buf = sock, buf

    def exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise PrinterError(tr("websocket closed"))
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


def _ws_send(sock, text, opcode=0x1):
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    mask = os.urandom(4)
    n = len(data)
    if n < 126:
        header = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
    elif n < 65536:
        header = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
    sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def _ws_recv(reader, limit=4 * 1024 * 1024):
    """Next text message (fragments joined; pings answered, binary frames ignored)."""
    parts, binary, size = [], False, 0
    while True:
        b1, b2 = reader.exact(2)
        opcode, n = b1 & 0x0F, b2 & 0x7F
        if n == 126:
            n = struct.unpack("!H", reader.exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", reader.exact(8))[0]
        if n > limit or (opcode in (0x0, 0x1) and size + n > limit):   # fragments count together
            raise PrinterError(tr("websocket message too large"))
        mask = reader.exact(4) if b2 & 0x80 else None
        payload = reader.exact(n)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        if opcode == 0x8:
            raise PrinterError(tr("websocket closed"))
        if opcode == 0x9:
            _ws_send(reader.sock, payload, 0xA)
            continue
        if opcode == 0xA:
            continue
        if opcode == 0x2:
            binary = True
        elif opcode == 0x1:
            binary = False
            parts, size = [], 0
        if not binary:
            parts.append(payload)
            size += n
        if b1 & 0x80:
            if binary:
                binary = False
                continue
            return b"".join(parts).decode("utf-8")
