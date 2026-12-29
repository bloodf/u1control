"""The print bridge: a minimal OctoPrint-compatible HTTP server on 127.0.0.1 only (the API Moonraker also offers,
and what OrcaSlicer's U1 printer presets use), so OrcaSlicer's Upload and Upload-and-Print reach the U1 picked in
U1 Control's print setup instead of only the preset's printer. Automagic points the U1 printer preset at it when
several U1s are saved; one U1 keeps the preset's own address and never needs it. Free of the `orca` module.
Adapted from Kobra Control's upload bridge (same guards).

OrcaSlicer's client (src/slic3r/Utils/OctoPrint.cpp): GET /api/version must answer JSON with "api" and a "text"
starting with "OctoPrint"; POST /api/files/local is multipart/form-data with the fields "print" ("true"/"false"),
"path", "plateindex" (optional) and the "file" part; both send the key in the X-Api-Key header. A failed request's
body is shown to the user, so refusals say why in plain words.

Guards: bound to 127.0.0.1 (never all interfaces); every request needs the key (compared in constant time) and a
Host header naming 127.0.0.1 or localhost (DNS rebinding); no CORS headers, so a web page can't send the key;
at most CONNECTIONS_MAX connections and one upload at a time, a request budget per minute and a lockout after
repeated wrong keys (a missing key, or a path the bridge doesn't serve, is never counted); uploads capped at UPLOAD_MAX. The log names files and outcomes only, never the key or headers.

OrcaSlicer's Device tab (printer agents off) opens the preset's host URL, this server: GET / is the U1 Control page,
and its messages use /orca/message and /orca/poll (pagehost.py, shared with Kobra Control: same-origin only, the key
OrcaSlicer adds to the page's fetch()). Those paths are not counted in the request budget: the page talks often."""

import base64
import collections
import glob
import hmac
import hashlib
import http.client
import http.server
import json
import os
import re
import secrets
import selectors
import socket
import socketserver
import sys
import tempfile
import threading
import time

import locks
import pagehost
from i18n import tr

HOST = "127.0.0.1"
DEFAULT_PORT = 8766   # Kobra Control's bridge uses 8765: both plugins can run side by side
KEY_FILE = "bridge_key.txt"
UPLOAD_MAX = 1024 ** 3          # 1 GiB of G-code
FIELD_MAX = 1024                # bytes of a form field other than the file
REQUESTS_PER_MINUTE = 30
WRONG_KEYS_PER_MINUTE = 5
SOCKET_TIMEOUT = 30.0           # s per read once the request is admitted
HEADER_TIMEOUT = 5.0            # s per read before that
HEADER_DEADLINE = 10.0          # s for the request line and all headers together
DRAIN_MAX = 64 * 1024           # bytes of a refused request's body read before answering
PARTS_MAX = 16
VERSION = {"api": "0.1", "server": "1.0.0", "text": "OctoPrint 1.0.0 (U1 Control bridge)"}
CHUNK = 64 * 1024
STALE_PART_S = 3600.0          # an upload's temp file older than this was left by a crash
PART_RE = re.compile(r"bridge-(\d+)-.*\.part$")   # an upload's temp file, named after the process writing it
CONNECTIONS_MAX = 8             # the page's long poll holds one; OrcaSlicer's requests and a reload the others
NOT_UNDERSTOOD = "OrcaSlicer's upload was not understood; send it again"
NOT_OURS = "the U1 printer preset does not point at U1 Control: select the U1 printer again, then send again"
LOCKED = "too many wrong API keys; U1 Control waits a minute: select the U1 printer again, then send again"
KEY_UNREADABLE = "U1 Control can't read the print bridge's key right now; send again in a moment"
SERVED = {("GET", "/api/version"), ("POST", "/api/files/local")}
ROUTE = "; u1control: send to "   # the print setup's pick, the G-code's last lines (route_line, routed_host)


class Refused(Exception):
    """An upload refused with an HTTP status and a message for the user."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def address(port=DEFAULT_PORT):
    return "%s:%d" % (HOST, port)


def serves(key, port=DEFAULT_PORT, timeout=2.0):
    """True when U1 Control's bridge answers on this computer's port with this key: another OrcaSlicer window runs it
    (every window shares the key file). Anything else there (another program, no answer) is False."""
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("GET", "/api/version", headers={"X-Api-Key": key})
        answer = conn.getresponse()
        return answer.status == 200 and json.loads(answer.read(4096)).get("text") == VERSION["text"]
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def is_bridge(print_host, port=None):
    """A printer preset's print_host that points at this bridge: 127.0.0.1 or localhost on its port (DEFAULT_PORT
    unless given). Another port on this computer is not the bridge (a U1 reached through a local tunnel)."""
    host = str(print_host or "").strip().strip('"').lower().split("://", 1)[-1].split("/", 1)[0]
    name, _, at = host.rpartition(":")
    return name in (HOST, "localhost") and at == str(DEFAULT_PORT if port is None else port)


def _route_tag(host, key):
    return hmac.new(key.encode("utf-8"), host.encode("utf-8"), "sha256").hexdigest()[:16]


ROUTE_ID = "id:"   # a route line's opaque printer id (route_id), never the address or serial itself (U1-056)
_ROUTE_ID_RE = re.compile(r"(.*?)id:([0-9a-f]{16})")


def route_id(host, key):
    """The opaque id a route line names `host` by: the first 16 hex digits of HMAC(bridge key, host)."""
    return _route_tag("".join(str(host).split()), key)


def route_line(host, key, scope=""):
    """The G-code line naming the U1 the print setup picked; the bridge sends the upload there. It carries only
    route_id (after `scope`, e.g. the Snapmaker Cloud prefix, kept so the bridge can tell a cloud route), never the
    address: an exported or shared file names no printer. Signed with the bridge key: a downloaded G-code is not
    routed (routed_host)."""
    text = "%s%s%s" % (scope, ROUTE_ID, route_id(host, key))
    return "%s%s #%s" % (ROUTE, text, _route_tag(text, key))


def comment(line):
    """Recognize setup comments across formatting changes. Never use this text to verify a signature."""
    line = line.lstrip(" \t\ufeff")
    return "; " + line[1:].lstrip(" \t") if line.startswith(";") else ""


def _metadata(raw, prefixes):
    if b"u1control" not in raw:
        return ""
    line = raw.decode("utf-8", "replace").rstrip("\r\n")
    if line.startswith(prefixes):
        return line
    if comment(line).startswith(prefixes):
        raise Refused(409, tr(BAD_PREFLIGHT))
    return ""


def metadata_lines(path, prefixes):
    """A later postprocessor can append arbitrarily many comments. Keep only bounded setup metadata."""
    lines = []
    with open(path, "rb") as src:
        for raw in iter(lambda: src.readline(64 * 1024), b""):
            line = _metadata(raw, prefixes)
            if len(raw) == 64 * 1024:   # even the delimiter and the rest of a marker may straddle chunks
                part = comment(raw.decode("utf-8", "replace"))
                if line or not raw.strip() or part and any(p.startswith(part) for p in prefixes):
                    raise Refused(409, tr(BAD_PREFLIGHT))
            if line:
                if len(lines) >= 32:
                    raise Refused(409, tr(BAD_PREFLIGHT))
                lines.append(line)
    return lines


def routed_host(path, key, lines=None):
    """Return the unique signed route, either an opaque id or a legacy address."""
    if lines is None:
        lines = metadata_lines(path, (ROUTE,))
    routes = [line[len(ROUTE):].strip() for line in lines if line.startswith(ROUTE)]
    if len(routes) != 1:
        return ""
    host, _, tag = routes[0].rpartition(" #")
    return host if key and host and tag.isascii() and hmac.compare_digest(tag, _route_tag(host, key)) else ""


def resolve_route(routed, key, known):
    """routed_host's answer as an address: the one of `known` (the addresses U1 Control knows) its id names. An id
    none of them matches comes back as it is, which names no printer, so the upload is refused as for an unknown
    address. An old line's address is returned unchanged."""
    m = _ROUTE_ID_RE.fullmatch(routed or "")
    if not m or not key:
        return routed
    return next((h for h in known if h and str(h).startswith(m.group(1))
                 and hmac.compare_digest(route_id(h, key), m.group(2))), routed)


PREFLIGHT = "; u1control multiACE: "
BAD_PREFLIGHT = "invalid multiACE preparation metadata"


def preflight_line(host, key, prefs, commands, path, mode, *, selection, expected=None):
    """Only our setup can request deferred preferences; never trust commands from a G-code comment."""
    digest = hashlib.sha256()
    with open(path, "rb") as src:
        while chunk := src.read(256 * 1024):
            digest.update(chunk)
    if expected is not None and digest.digest() != expected:
        return None
    payload = base64.urlsafe_b64encode(json.dumps({"v": 3, "host": ROUTE_ID + route_id(host, key),
                                                 "mode": mode, "prefs": prefs, "selection": selection,
                                                 "size": os.path.getsize(path), "sha256": digest.hexdigest(),
                                                 "commands": sorted(commands) if commands else []},
                                                sort_keys=True, separators=(",", ":")).encode()).decode()
    return PREFLIGHT + payload + " #" + _route_tag(payload, key)


def has_preflight(path):
    return bool(metadata_lines(path, (PREFLIGHT,)))


def preflight_copy(source, dest, key, host):
    """Copy the export, dropping only our verified routing/envelope lines. Return deferred prefs, else None."""
    envelope = None
    with open(source, "rb") as src, open(dest, "wb") as out:
        for line in iter(lambda: src.readline(1024 * 1024), b""):
            text = _metadata(line, (PREFLIGHT, ROUTE))
            if text.startswith(PREFLIGHT):
                if len(line) > 16 * 1024:
                    raise Refused(409, tr(BAD_PREFLIGHT))
                payload, _, tag = text[len(PREFLIGHT):].rpartition(" #")
                if not key or not hmac.compare_digest(tag, _route_tag(payload, key)):
                    raise Refused(409, tr(BAD_PREFLIGHT))
                try:
                    data = json.loads(base64.b64decode(payload, altchars=b"-_", validate=True))
                except (ValueError, TypeError):
                    raise Refused(409, tr(BAD_PREFLIGHT)) from None
                # the printer by its route_id (U1-056); the address itself in a file made by an earlier version
                if envelope is not None or not isinstance(data, dict) or data.get("v") != 3 \
                        or data.get("mode") not in ("head", "multi") \
                        or data.get("host") not in (host, ROUTE_ID + route_id(host, key)) \
                        or set(data) != {"v", "host", "mode", "selection", "prefs", "commands", "size", "sha256"}:
                    raise Refused(409, tr(BAD_PREFLIGHT))
                envelope = data
            elif text in (route_line(host, key), "%s%s #%s" % (ROUTE, host, _route_tag(host, key))):   # new, earlier
                continue
            else:
                out.write(line)
    if envelope:
        size = envelope["size"]
        if type(size) is not int or not 0 < size <= os.path.getsize(dest) or os.path.getsize(dest) - size > 4:
            raise Refused(409, tr(BAD_PREFLIGHT))
        digest = hashlib.sha256()
        with open(dest, "r+b") as out:
            remaining = size
            while remaining:
                data = out.read(min(256 * 1024, remaining))
                if not data:
                    raise Refused(409, tr(BAD_PREFLIGHT))
                digest.update(data)
                remaining -= len(data)
            if out.read().strip(b"\r\n") or digest.hexdigest() != envelope["sha256"]:
                raise Refused(409, tr(BAD_PREFLIGHT))
            out.truncate(size)
    return envelope


# ---------------------------------------------------------------------- the key

def new_key():
    return secrets.token_urlsafe(24)


def read_key(folder, missing=""):
    """The saved key; `missing` when there is no key file or what it holds is no key, "" when it can't be read (a
    passing error: kept, never replaced)."""
    try:
        with open(os.path.join(folder, KEY_FILE), encoding="ascii") as f:
            key = f.read().strip()
    except FileNotFoundError:
        return missing
    except ValueError:   # not ASCII (a BOM an editor added): no key, so a new one is made instead of a lockout
        return missing
    except OSError:
        return ""
    return key if re.fullmatch(r"[\w-]{20,}", key) else missing


def write_key(folder, key):
    """The key in its own file, readable by the user only (0600; created that way, never widened)."""
    os.makedirs(folder, exist_ok=True)   # a fresh install's storage folder may not exist yet
    fd, tmp = tempfile.mkstemp(prefix="bridge_key-", dir=folder)   # created 0600
    try:
        try:   # os.write, not os.fdopen: a file object on a descriptor is an audited "open" without a path
            os.write(fd, key.encode("ascii"))
        finally:
            os.close(fd)
        locks.replace(tmp, os.path.join(folder, KEY_FILE))   # a reader sees the old key or the new one, never an empty file
    except BaseException:
        os.remove(tmp)
        raise
    return key


def key_for(folder):
    """The saved key, a new saved one when there is no key file ("" when it is there but unreadable: kept)."""
    key = read_key(folder, missing=None)
    return key if key is not None else _create_key(folder)


def _create_key(folder):
    """A new key saved only if no other OrcaSlicer window saved one first (a link fails on an existing file): every
    window then uses the same key, and none replaces another's."""
    os.makedirs(folder, exist_ok=True)   # a fresh install's storage folder may not exist yet
    fd, tmp = tempfile.mkstemp(prefix="bridge_key-", dir=folder)   # created 0600
    try:
        try:
            os.write(fd, new_key().encode("ascii"))
        finally:
            os.close(fd)
        try:
            os.link(tmp, os.path.join(folder, KEY_FILE))
        except OSError:   # another window was first (its key is the one), or links aren't supported
            if read_key(folder, missing=None) is None:   # no valid key there (a broken file, or no links): replace
                # ponytail: on a file system without links two windows starting at once can still both write; last wins
                with open(tmp, encoding="ascii") as f:
                    write_key(folder, f.read())
    finally:
        os.remove(tmp)
    key = read_key(folder, missing=None)
    return key or ""


# ---------------------------------------------------------------------- multipart, streamed

class _Body:
    """The request body: at most `length` bytes of rfile, with bytes pushed back."""

    def __init__(self, rfile, length):
        self.rfile, self.left, self.back, self.at = rfile, length, b"", 0

    def push(self, data):
        self.back, self.at = data + self.back[self.at:], 0

    def read(self, n):
        """n bytes, fewer only at the body's end: pushed-back bytes first, the rest from the stream (a read that
        returned only what was pushed back split the closing "--" when a delimiter ended 1 byte before a chunk)."""
        out = self.back[self.at:self.at + n]
        self.at += len(out)
        while len(out) < n and self.left > 0:
            data = self.rfile.read(min(n - len(out), self.left))
            if not data:
                break
            self.left -= len(data)
            out += data
        return out

    def readline(self, limit):
        out = b""
        while not out.endswith(b"\n") and len(out) < limit:
            data = self.read(1)
            if not data:
                break
            out += data
        return out


def _disposition(headers):
    text = headers.get("content-disposition", "")
    name = re.search(r'\bname="([^"]*)"', text)
    filename = re.search(r'\bfilename="([^"]*)"', text)
    return (name.group(1) if name else ""), (filename.group(1) if filename else None)


def _part_headers(body):
    headers = {}
    for _ in range(16):
        line = body.readline(FIELD_MAX)
        if line in (b"\r\n", b"\n"):
            return headers
        if not line.endswith(b"\n"):
            break
        key, _, value = line.decode("utf-8", "replace").partition(":")
        headers[key.strip().lower()] = value.strip()
    raise Refused(400, tr(NOT_UNDERSTOOD))


def _copy_part(body, delim, sink, cap):
    """Copy the part's data to sink up to the delimiter; returns the bytes written."""
    buf, written = b"", 0
    while True:
        chunk = body.read(CHUNK)
        if not chunk:
            raise Refused(400, tr(NOT_UNDERSTOOD))
        buf += chunk
        i = buf.find(delim)
        if i >= 0:
            written += i
            if written > cap:
                raise Refused(413, tr("the file is too large to send"))
            sink(buf[:i])
            body.push(buf[i + len(delim):])
            return written
        keep = len(buf) - len(delim) + 1
        if keep > 0:
            written += keep
            if written > cap:
                raise Refused(413, tr("the file is too large to send"))
            sink(buf[:keep])
            buf = buf[keep:]


def parse_upload(rfile, length, boundary, open_file):
    """(fields, filename) of a multipart body; the "file" part streams to open_file(), a writable binary file."""
    body = _Body(rfile, length)
    marker = b"--" + boundary
    if body.readline(len(marker) + 4).rstrip(b"\r\n") != marker:
        raise Refused(400, tr(NOT_UNDERSTOOD))
    fields, filename, delim = {}, None, b"\r\n" + marker
    for _ in range(PARTS_MAX):
        name, part_file = _disposition(_part_headers(body))
        if name == "file" and part_file is not None and filename is None:
            filename, out = part_file, open_file()
            _copy_part(body, delim, out.write, UPLOAD_MAX)
        else:
            value = []
            _copy_part(body, delim, value.append, FIELD_MAX)
            fields[name] = b"".join(value).decode("utf-8", "replace")
        tail = body.read(2)
        if tail == b"--":
            return fields, filename
        if tail != b"\r\n":
            break
    raise Refused(400, tr(NOT_UNDERSTOOD))


# ---------------------------------------------------------------------- the server

class _Limiter:
    def __init__(self, clock=time.monotonic):
        self.clock, self.requests, self.wrong = clock, collections.deque(), collections.deque()
        self.lock = threading.Lock()

    def _recent(self, events):
        while events and self.clock() - events[0] > 60.0:
            events.popleft()
        return events

    def allow(self):
        with self.lock:
            if len(self._recent(self.wrong)) >= WRONG_KEYS_PER_MINUTE or len(self._recent(self.requests)) >= REQUESTS_PER_MINUTE:
                return False
            self.requests.append(self.clock())
            return True

    def locked(self):
        """Too many wrong keys this minute."""
        with self.lock:
            return len(self._recent(self.wrong)) >= WRONG_KEYS_PER_MINUTE

    def wrong_key(self):
        with self.lock:
            self.wrong.append(self.clock())


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = os.name != "nt"   # on Windows SO_REUSEADDR would let another program take the port
    daemon_threads = True
    block_on_close = False

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(CONNECTIONS_MAX)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):   # a connection over the cap is closed at once
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    log = print

    def handle_error(self, request, client_address):   # one line in the plugin log, not a traceback on stderr
        self.log("u1control: print bridge request ended early: %r" % (sys.exc_info()[1],))

    def server_bind(self):   # HTTPServer's own also looks up the host name (socket.getfqdn): not needed here
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]


def _alive(pid):
    """Whether process pid runs. Windows: assumed so (os.kill there would signal it), the age rule decides."""
    if os.name == "nt" or pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:   # another user's process: it runs
        return True
    return True


class Bridge:
    """The server. on_upload(path, filename, plate_index, start) stores the file on the printer and returns a
    message for OrcaSlicer, or raises Refused. key() returns the current key. start() binds on the caller's
    thread (OrcaSlicer asks for the network permission there) and serves on a thread of its own. page() and
    on_message(message) serve the page in OrcaSlicer's Device tab (pagehost.PageHost; self.pages.channel.push()
    sends to it); without them GET / is refused."""

    def __init__(self, port, key, on_upload, work_dir, log=print, page=None, on_message=None, guarded_upload=False):
        self.port, self.key, self.on_upload, self.work_dir, self.log = port, key, on_upload, work_dir, log
        self.guarded_upload = guarded_upload
        self.limiter = _Limiter()
        self.pages = pagehost.PageHost(page, on_message, key, self.limiter, log) if page is not None else None
        self.uploading = threading.Lock()
        self.server = None
        self.thread = None

    def start(self):
        bridge = self

        class Handler(_Handler):
            owner = bridge
        self.server = _Server((HOST, self.port), Handler)   # a thread per connection, at most CONNECTIONS_MAX
        self._sweep()   # after the bind: another OrcaSlicer window holding the port keeps its uploads
        self.server.log = self.log
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, name="u1control-bridge", daemon=True)
        self.thread.start()
        self.log("u1control: print bridge listening on %s:%d" % (HOST, self.port))
        return self

    def _sweep(self):
        """Remove upload temp files left by a crash: those of a process that is gone, or older than STALE_PART_S (an
        older name without a process id, or a process id reused since). Another window's live upload stays."""
        for stale in glob.glob(os.path.join(glob.escape(self.work_dir), "bridge-*.part")):
            m = PART_RE.match(os.path.basename(stale))
            try:
                if (m and not _alive(int(m.group(1)))) or time.time() - os.path.getmtime(stale) > STALE_PART_S:
                    os.remove(stale)
            except OSError:
                pass

    def stop(self):
        server, self.server = self.server, None
        if server is None:
            return
        if self.pages is not None:
            self.pages.channel.close()   # a waiting poll answers now
        server.shutdown()
        server.server_close()
        self.log("u1control: print bridge stopped")


class _Handler(http.server.BaseHTTPRequestHandler):
    owner = None
    timeout = HEADER_TIMEOUT
    server_version = "U1ControlBridge"
    sys_version = ""

    def log_message(self, fmt, *args):   # the default logs every request line and address to stderr
        pass

    def setup(self):
        super().setup()
        # one deadline for the whole request line and headers: a client sending a byte every few seconds can't hold
        # a slot; cancelled once the request is admitted
        self._deadline = threading.Timer(HEADER_DEADLINE, self._expire)
        self._deadline.daemon = True
        self._deadline.start()

    def _expire(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self):
        self._deadline.cancel()
        super().finish()

    def _drain(self):
        """Read (and drop) up to DRAIN_MAX of a refused request's body, so the client reads the answer instead of a
        connection reset."""
        try:
            left = min(int(self.headers.get("Content-Length") or 0), DRAIN_MAX)
            while left > 0:
                data = self.rfile.read(min(left, CHUNK))
                if not data:
                    break
                left -= len(data)
        except (OSError, ValueError):
            pass

    def _answer(self, status, data, readable=False):
        # An error text is shown by the host as the body is, so it goes out as UTF-8, not \u escapes (a lone surrogate
        # keeps its JSON escape); a success stays ASCII-escaped
        body = json.dumps(data, ensure_ascii=False).encode("utf-8", "backslashreplace") if readable else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _refuse(self, status, message):
        if self.command == "POST" and not getattr(self, "_reading", False):
            self._drain()
        self._answer(status, {"error": message}, readable=True)

    def _admitted(self):
        """Host, rate and key checks for every request; answers the refusal itself."""
        owner = self.owner
        if self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"):   # a browser; OrcaSlicer sends neither
            self._refuse(403, tr("requests from web pages are not accepted"))
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in ("%s:%d" % (HOST, owner.port), "localhost:%d" % owner.port):
            self._refuse(403, tr(NOT_OURS))
            return False
        # Only OrcaSlicer's two OctoPrint calls are served. Anything else (OrcaSlicer's Moonraker printer agent polls
        # /server/info on the preset's host, with no key) is a 404, and a request without a key a 401: neither is
        # counted, so they can never lock out OrcaSlicer's own upload. Only a key that is present and wrong counts.
        if (self.command, self.path.split("?", 1)[0]) not in SERVED:
            self._refuse(404, tr(NOT_UNDERSTOOD))
            return False
        key = (self.headers.get("X-Api-Key") or "").encode()
        if not key:
            self._refuse(401, tr(NOT_OURS))
            return False
        if owner.limiter.locked():
            self._refuse(429, tr(LOCKED))
            return False
        if not owner.limiter.allow():
            self._refuse(429, tr("too many uploads at once; wait a minute and send again"))
            return False
        expected = (owner.key() or "").encode()
        if not expected:   # U1 Control can't read its own key right now: not the client's fault, not counted
            self._refuse(503, tr(KEY_UNREADABLE))
            return False
        if not hmac.compare_digest(key, expected):
            owner.limiter.wrong_key()
            self._refuse(403, tr(NOT_OURS))
            return False
        self._deadline.cancel()
        self.connection.settimeout(SOCKET_TIMEOUT)
        return True

    def _page(self):
        """The Device tab's page and its messages: True when this request was one (pagehost answered it)."""
        pages = self.owner.pages
        if pages is None or not pages.handles(self.command, self.path):
            return False
        self._deadline.cancel()
        self.connection.settimeout(SOCKET_TIMEOUT)
        pages.handle(self, self.owner.port)
        return True

    def do_GET(self):
        if self._page() or not self._admitted():
            return
        if self.path.split("?", 1)[0] == "/api/version":
            self._answer(200, VERSION)
        else:
            self._refuse(404, tr(NOT_UNDERSTOOD))

    def do_POST(self):
        if self._page() or not self._admitted():
            return
        if self.path.split("?", 1)[0] != "/api/files/local":
            self._refuse(404, tr(NOT_UNDERSTOOD))
            return
        try:
            with self.owner.uploading:
                self._answer(201, self._upload())
        except Refused as e:
            self.owner.log("u1control: print bridge refused an upload (%d): %s" % (e.status, e))
            self._refuse(e.status, str(e))
        except Exception as e:   # never leave OrcaSlicer without an answer; details to the log
            self.owner.log("u1control: print bridge failed: %r" % e)
            self._refuse(500, tr("sending failed; the OrcaSlicer log says why"))

    def _upload(self):
        owner = self.owner
        try:
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        if length < 0:
            raise Refused(411, tr(NOT_UNDERSTOOD))
        if length > UPLOAD_MAX + 64 * 1024:
            raise Refused(413, tr("the file is too large to send"))
        m = re.match(r'multipart/form-data;.*\bboundary="?([^";]{1,70})"?', self.headers.get("Content-Type") or "", re.I)
        if not m:
            raise Refused(415, tr(NOT_UNDERSTOOD))
        fd, path = tempfile.mkstemp(prefix="bridge-%d-" % os.getpid(), suffix=".part", dir=owner.work_dir)
        os.close(fd)   # reopened by path: os.fdopen would be an audited "open" without a path OrcaSlicer can show
        self._reading = True   # the body is being read: a refusal from here on can't drain what is left
        try:
            with open(path, "wb") as out:
                fields, filename = parse_upload(self.rfile, length, m.group(1).encode(), lambda: out)
            if not filename:
                raise Refused(400, tr(NOT_UNDERSTOOD))
            start = fields.get("print", "").strip().lower() == "true"
            plate = fields.get("plateindex", "").strip()
            plate = plate if re.fullmatch(r"[0-9]{1,3}", plate) else ""
            owner.log("u1control: print bridge received %r (%d bytes, print %s)" % (filename, os.path.getsize(path),
                                                                                      "asked" if start else "no"))
            deadline = time.monotonic() + 240

            def hung_up():   # OrcaSlicer cancelled the upload or went away
                try:   # not select.select: it fails for a descriptor above 1023 (a long OrcaSlicer session)
                    with selectors.DefaultSelector() as sel:
                        sel.register(self.connection, selectors.EVENT_READ)
                        readable = sel.select(0)
                    return bool(readable and not self.connection.recv(1, socket.MSG_PEEK))
                except (OSError, ValueError):
                    return True

            def cancelled():   # the multiACE preparation (spool picker included) also has a clock
                return time.monotonic() >= deadline or hung_up()
            cancelled.hung_up = hung_up   # a plain upload runs as long as it takes (UPLOAD_TIMEOUT), unless hung up
            args = (path, os.path.basename(filename.replace("\\", "/")), int(plate) if plate else 1, start)
            result = owner.on_upload(*args, cancelled=cancelled) if owner.guarded_upload else owner.on_upload(*args)
        finally:
            try:
                os.remove(path)
            except OSError as e:   # a scanner holding it (Windows): _sweep takes it later; the answer stands
                owner.log("u1control: print bridge: %s not removed (%s)" % (path, e))
        return {"done": True, "files": {"local": {"name": result["name"], "origin": "local"}}, **result}
