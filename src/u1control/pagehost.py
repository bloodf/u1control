"""A plugin page in a browser, for Kobra Control and U1 Control: OrcaSlicer's Device tab with printer agents off shows
the printer preset's host URL in a web view, so a plugin that answers on that URL (its local print host bridge) can
serve its own page there. The page side is src/browserHost.ts: it stands in for OrcaSlicer's window.orca and sends
each message with POST /orca/message, and takes the plugin's messages with POST /orca/poll (a long poll).

Standard library only, no `orca` import. It ships in @orca-plugins/ui-foundation as python/pagehost.py; each plugin's
build copies it into its own package. Edit it here, release a tag, then bump the plugins.

The server is the plugin's own http.server, bound to 127.0.0.1 and threaded (a poll waits up to POLL_WAIT s). It
calls PageHost.handle(handler, port) for the paths in PATHS. What is refused:
- a Host other than 127.0.0.1:<port> or localhost:<port> (DNS rebinding: a web site's name resolving to 127.0.0.1);
- an Origin or a Referer from anywhere but those two, and a Sec-Fetch-Site other than "none" or "same-origin": web
  pages can send requests to 127.0.0.1, and only this page may use the channel;
- channel requests without the plugin's key in X-Api-Key. OrcaSlicer's Device tab adds the preset's API key
  (printhost_apikey) to every fetch() of the page (PrinterWebView::SendAPIKey), so the page itself never holds it. A
  missing key is a 401 and does not count as a wrong one, and neither does a plugin key that can't be read (key()
  returns "": 503): OrcaSlicer loads the page once before it adds the key, then
  reloads it. A wrong key counts with the plugin's limiter (wrong_key()), and a locked limiter refuses every request.
- a message body that is not JSON (application/json, at most BODY_MAX bytes): a plain form can't send one.
The page itself (GET /) needs no key: it holds no data, everything comes over the channel. Its scripts run under a
nonce made for each response; no other script does.

Replies: the page's message ids are rewritten to "<REPLY_PREFIX><session>:<id>" on the way in, so a reply the plugin
publishes reaches only the page that asked (Channel.push returns True for it). Other messages go to every page.
"""

import collections
import hmac
import json
import re
import secrets
import threading
import time

PAGE_PATH, MESSAGE_PATH, POLL_PATH = "/", "/orca/message", "/orca/poll"
PATHS = (PAGE_PATH, MESSAGE_PATH, POLL_PATH)
# The page's own scripts carry a nonce made per response (page_with_nonce): no other script runs. Styles stay inline
# (Vue and PrimeVue set style attributes).
CSP = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; img-src data: blob:; media-src blob:; "
       "font-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
BODY_MAX = 256 * 1024
POLL_WAIT = 25.0        # s a poll waits for a message
SESSION_IDLE = 60.0     # s without a poll before a page counts as gone (active())
SESSION_KEEP = 600.0    # s without a poll before its queue is dropped: a laptop asleep a few minutes keeps its replies
SESSIONS_MAX = 4
QUEUE_MAX = 200         # messages kept for a page between two polls; evict events before replies
POLLS_MAX = SESSIONS_MAX   # polls waiting at once, one per page kept: more get a 503 and try again
REPLY_PREFIX = "pagehost:"
SESSION_RE = re.compile(r"[0-9a-f]{32}")
# A connect-src host source a plugin may add (PageHost connect_src): scheme, host or *.domain, optional port or *.
SOURCE_RE = re.compile(r"(?:https|wss|http|ws)://(?:\*\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*(?::(?:[0-9]{1,5}|\*))?")
FRAME = "frame"         # the type of a camera picture message: only the latest is kept


class Channel:
    """Each page's queue of the plugin's messages, by session (a random id the page makes when it loads)."""

    def __init__(self, clock=time.monotonic, log=print):
        self.log = log
        self.clock = clock
        self._cond = threading.Condition()
        self._sessions = {}   # session -> {"queue": deque, "seen": time}
        self._closed = False

    def _session(self, sid):
        now = self.clock()
        for old in [s for s, v in self._sessions.items() if now - v["seen"] > SESSION_KEEP]:
            del self._sessions[old]
        entry = self._sessions.get(sid)
        if entry is None:
            if len(self._sessions) >= SESSIONS_MAX:   # ponytail: the oldest page goes; a 5th tab is not a use case
                del self._sessions[min(self._sessions, key=lambda s: self._sessions[s]["seen"])]
            # sent: the last batch answered, kept until the next poll says it arrived (seq); a lost answer is sent again.
            entry = self._sessions[sid] = {"queue": collections.deque(maxlen=QUEUE_MAX), "seen": now, "seq": 0, "sent": []}
        entry["seen"] = now
        return entry

    def incoming(self, sid, message):
        """The page's message, its id made the session's own."""
        with self._cond:
            self._session(sid)
        if isinstance(message, dict) and "id" in message and message["id"] is not None:
            message = {**message, "id": "%s%s:%s" % (REPLY_PREFIX, sid, json.dumps(message["id"]))}
        return message

    def _enqueue(self, queue, message, reply=False):
        if len(queue) == QUEUE_MAX:
            for i, old in enumerate(queue):
                if not isinstance(old, dict) or old.get("type") != "reply":
                    del queue[i]
                    break
            else:
                if reply:
                    self.log("pagehost: reply queue saturated, new reply dropped")
                return
        queue.append(message)

    def push(self, message):
        """Queue a plugin message: a reply to a page's message for that page only (True: it was a page's), anything
        else for every page (False)."""
        rid = message.get("id") if isinstance(message, dict) and message.get("type") == "reply" else None
        with self._cond:
            if isinstance(rid, str) and rid.startswith(REPLY_PREFIX):
                sid, _, original = rid[len(REPLY_PREFIX):].partition(":")
                entry = self._sessions.get(sid)
                if entry is not None:
                    try:
                        self._enqueue(entry["queue"], {**message, "id": json.loads(original)}, reply=True)
                    except ValueError:
                        pass
                    self._cond.notify_all()
                return True
            if rid is not None:   # a reply to OrcaSlicer's own tab
                return False
            frame = isinstance(message, dict) and message.get("type") == FRAME
            for entry in self._sessions.values():
                if frame:   # a camera picture replaces the one not taken yet: a slow page gets the latest, not a backlog
                    for old in [m for m in entry["queue"] if isinstance(m, dict) and m.get("type") == FRAME]:
                        entry["queue"].remove(old)
                self._enqueue(entry["queue"], message)
            if self._sessions:
                self._cond.notify_all()
            return False

    def poll(self, sid, wait=POLL_WAIT, ack=None):
        """The page's queued messages; waits up to `wait` s for one. See batch()."""
        return self.batch(sid, wait, ack)[1]

    def batch(self, sid, wait=POLL_WAIT, ack=None):
        """(seq, messages): the page's queued messages, waiting up to `wait` s for one, numbered. ack: the seq of the
        last batch the page got; another number means that answer was lost, and its messages come again first. None
        (a page built before 5.27) acknowledges whatever was sent."""
        deadline = self.clock() + wait
        with self._cond:
            entry = self._session(sid)
            # Requeueing at the front of the bounded deque would evict the newest replies.
            # Replay first and leave any excess in the queue until this batch is acknowledged.
            out = list(entry["sent"]) if ack is not None and ack != entry["seq"] else []
            entry["sent"] = []
            while not out and not entry["queue"] and not self._closed:
                left = deadline - self.clock()
                if left <= 0:
                    break
                self._cond.wait(left)
                entry = self._session(sid)
            while entry["queue"] and len(out) < QUEUE_MAX:
                out.append(entry["queue"].popleft())
            if out:
                entry["seq"] += 1
                entry["sent"] = out
            return entry["seq"], out

    def active(self):
        """Whether a page polled lately."""
        now = self.clock()
        with self._cond:
            return any(now - v["seen"] <= SESSION_IDLE for v in self._sessions.values())

    @property
    def closed(self):
        return self._closed

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()


# A script element, its text and its end tag: the nonce goes on the start tag only, never on "<script" inside a
# script's own text (a boot JSON holding a printer's name, a string in the bundle).
SCRIPT_RE = re.compile(r"(<script)(\b[^>]*>.*?(?:</script\s*>|\Z))", re.I | re.S)


def connect_sources(sources):
    """The validated tuple of extra connect-src sources; ValueError for anything that is not a plain host source."""
    if isinstance(sources, str):
        raise ValueError("connect_src is a list of sources, not one string")
    out = tuple(sources or ())
    for source in out:
        if not isinstance(source, str) or not SOURCE_RE.fullmatch(source):
            raise ValueError("not a connect-src host source: %r" % (source,))
    return out


def page_with_nonce(html, connect_src=()):
    """(html with a fresh nonce on each of its <script> tags, the CSP that allows exactly those). connect_src: more
    sources the page may fetch from or open a WebSocket to, after 'self' (validated by connect_sources)."""
    nonce = secrets.token_urlsafe(18)
    csp = CSP % nonce
    extra = connect_sources(connect_src)
    if extra:
        csp = csp.replace("connect-src 'self'", "connect-src 'self' " + " ".join(extra), 1)
    return SCRIPT_RE.sub(lambda m: '%s nonce="%s"%s' % (m.group(1), nonce, m.group(2)), html), csp


def refusal(headers, port, post=False):
    """None when a request may reach the page or the channel, else (status, reason). headers: the request's; post:
    a channel request (a page's fetch() is same-origin, only a navigation is "none")."""
    allowed = ("127.0.0.1:%d" % port, "localhost:%d" % port)
    if (headers.get("Host") or "").strip().lower() not in allowed:
        return 403, "host"
    origin = headers.get("Origin")
    if origin is not None and origin.strip().lower() not in ["http://" + a for a in allowed]:
        return 403, "origin"
    referer = (headers.get("Referer") or "").strip().lower()
    if referer and not any(referer == "http://" + a or referer.startswith("http://%s/" % a) for a in allowed):
        return 403, "referer"
    site = headers.get("Sec-Fetch-Site")
    if site is not None and site.strip().lower() not in (("same-origin",) if post else ("none", "same-origin")):
        return 403, "site"
    return None


class PageHost:
    """page(): the page's HTML. on_message(message): one message from a page, on the request's thread (ids already
    rewritten; answer with publish(), through Channel.push). key(): the expected X-Api-Key ("" refuses all).
    limiter: the plugin's, with wrong_key() and locked(); None counts nothing. connect_src: host sources the page may
    also connect to ("https://*.example.com:*"), added to the CSP's connect-src; ValueError for anything else."""

    def __init__(self, page, on_message, key, limiter=None, log=print, connect_src=()):
        self.page, self.on_message, self.key, self.limiter, self.log = page, on_message, key, limiter, log
        self.connect_src = connect_sources(connect_src)
        self.channel = Channel(log=log)
        self.polls = threading.BoundedSemaphore(POLLS_MAX)

    @staticmethod
    def handles(method, path):
        path = path.split("?", 1)[0]
        return (method == "GET" and path == PAGE_PATH) or (method == "POST" and path in (MESSAGE_PATH, POLL_PATH))

    def handle(self, handler, port):
        """Answer the request on handler (http.server.BaseHTTPRequestHandler)."""
        path = handler.path.split("?", 1)[0]
        refused = refusal(handler.headers, port, post=path != PAGE_PATH)
        if refused is not None:
            self.log("page request refused (%s)" % refused[1])
            return self._send(handler, refused[0], {"error": "refused"})
        if path == PAGE_PATH:
            html, csp = page_with_nonce(self.page(), self.connect_src)
            return self._send(handler, 200, html.encode("utf-8"), "text/html; charset=utf-8", csp)
        status = self._authorise(handler)
        if status:
            return self._send(handler, status, {"error": "refused"})
        sid = (handler.headers.get("X-Orca-Session") or "").strip()
        if not SESSION_RE.fullmatch(sid):
            return self._send(handler, 400, {"error": "session"})
        message = self._body(handler)
        if message is None:
            return self._send(handler, 400, {"error": "body"})
        if path == POLL_PATH:
            if not self.polls.acquire(blocking=False):
                return self._send(handler, 503, {"error": "busy"})
            ack = message.get("ack") if isinstance(message, dict) else None
            try:
                seq, messages = self.channel.batch(sid, ack=ack if isinstance(ack, int) and not isinstance(ack, bool) else None)
            finally:
                self.polls.release()
            if not messages and self.channel.closed:   # an empty 200 at once would make the page poll again at once
                return self._send(handler, 503, {"error": "closed"})
            return self._send(handler, 200, {"messages": messages, "seq": seq})
        try:
            self.on_message(self.channel.incoming(sid, message))
        except Exception as e:   # a bug in the plugin's handler: a failure status, so the page answers it (lost())
            self.log("page message failed: %r" % (e,))
            return self._send(handler, 500, {"error": "failed"})
        return self._send(handler, 204, b"")

    def _authorise(self, handler):
        limiter = self.limiter
        if limiter is not None and limiter.locked():
            return 429
        given = (handler.headers.get("X-Api-Key") or "").encode()
        if not given:
            return 401
        expected = (self.key() or "").encode()
        if not expected:   # the plugin can't read its own key right now: not the client's fault, not counted
            return 503
        if not hmac.compare_digest(given, expected):
            if limiter is not None:
                limiter.wrong_key()
            return 403
        return 0

    @staticmethod
    def _body(handler):
        ctype = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        try:
            length = int(handler.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        if ctype != "application/json" or not 0 <= length <= BODY_MAX:
            return None
        try:
            return json.loads(handler.rfile.read(length).decode("utf-8"))
        except (ValueError, OSError, RecursionError):   # RecursionError: JSON nested too deep (Python < 3.15)
            return None

    @staticmethod
    def _send(handler, status, body, ctype="application/json", csp=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        handler.send_response(status)
        if status != 204:
            handler.send_header("Content-Type", ctype)
            handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Frame-Options", "DENY")
        handler.send_header("Referrer-Policy", "same-origin")
        handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if csp:
            handler.send_header("Content-Security-Policy", csp)
        handler.send_header("Connection", "close")
        handler.end_headers()
        if status != 204:
            handler.wfile.write(body)
        handler.close_connection = True
