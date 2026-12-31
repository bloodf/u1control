"""Snapmaker Cloud without Snapmaker Orca: the U1 through the user's own Snapmaker account (snapid.py).

The U1 bridges Moonraker's MQTT API to the account's AWS IoT broker (u1-moonraker components/mqtt.py: JSON-RPC 2.0
on <SN>/request, answers on <SN>/response). Link is one broker session for one printer, logged in with the account's
own certificate (GET /user/device/getMqttCert), the broker checked against Amazon Root CA 1 and the system's CAs. Cloud is a Moonraker-shaped client
on it, so the tab, its controls and the print path work as on the LAN; what needs the U1's own web server (camera,
screen, file bytes) stays LAN-only. A U1 that is off is a state (CloudOffline, describe), not an alarm.

configure() sets the printer the tab uses; current() hands it to service.connect.
"""

import errno
import itertools
import json
import logging
import os
import random
import re
import socket
import ssl
import threading
import time
import urllib.parse

import locks
import mqtt
import snapcloud
import snapid
from i18n import tr
from moonraker import PrinterError, UploadCancelled, ask_host_wide, merge_gcode_commands

AMAZON_ROOT_CA1 = """-----BEGIN CERTIFICATE-----
MIIDQTCCAimgAwIBAgITBmyfz5m/jAo54vB4ikPmljZbyjANBgkqhkiG9w0BAQsF
ADA5MQswCQYDVQQGEwJVUzEPMA0GA1UEChMGQW1hem9uMRkwFwYDVQQDExBBbWF6
b24gUm9vdCBDQSAxMB4XDTE1MDUyNjAwMDAwMFoXDTM4MDExNzAwMDAwMFowOTEL
MAkGA1UEBhMCVVMxDzANBgNVBAoTBkFtYXpvbjEZMBcGA1UEAxMQQW1hem9uIFJv
b3QgQ0EgMTCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBALJ4gHHKeNXj
ca9HgFB0fW7Y14h29Jlo91ghYPl0hAEvrAIthtOgQ3pOsqTQNroBvo3bSMgHFzZM
9O6II8c+6zf1tRn4SWiw3te5djgdYZ6k/oI2peVKVuRF4fn9tBb6dNqcmzU5L/qw
IFAGbHrQgLKm+a/sRxmPUDgH3KKHOVj4utWp+UhnMJbulHheb4mjUcAwhmahRWa6
VOujw5H5SNz/0egwLX0tdHA114gk957EWW67c4cX8jJGKLhD+rcdqsq08p8kDi1L
93FcXmn/6pUCyziKrlA4b9v7LWIbxcceVOF34GfID5yHI9Y/QCB/IIDEgEw+OyQm
jgSubJrIqg0CAwEAAaNCMEAwDwYDVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMC
AYYwHQYDVR0OBBYEFIQYzIU07LwMlJQuCFmcx7IQTgoIMA0GCSqGSIb3DQEBCwUA
A4IBAQCY8jdaQZChGsV2USggNiMOruYou6r4lK5IpDB/G/wkjUu0yKGX9rbxenDI
U5PMCCjjmCXPI6T53iHTfIUJrU6adTrCC2qJeHZERxhlbI1Bjjt/msv0tadQ1wUs
N+gDS63pYaACbvXy8MWy7Vu33PqUXHeeE6V/Uq2V8viTO96LXFvKWlJbYK8U90vv
o/ufQJVtMVT8QtPHRh8jrdkPSHCa2XV4cdFyQzR1bldZwgJcJmApzyMZFo6IQ6XU
5MsI+yMRQ+hDKXJioaldXgjUkK642M4UwtBV8ob2xJNDd2ZhwLnoQdeXeGADbkpy
rqXRfboQnoZsG4q5WTP468SQvvG5
-----END CERTIFICATE-----
"""
ROOT_CA = AMAZON_ROOT_CA1   # what the broker's certificate must chain to
RPC_TIMEOUT = 15        # s: one answer from the U1 through the cloud; unanswered this long = offline (staleness)
RETRY_AFTER = 5.0       # s: the first pause after a failed broker login; doubles after each failure in a row
RETRY_MAX = 300.0       # s: the longest pause (each pause is jittered down to half, so windows never retry in step)
STABLE_AFTER = 30.0     # s: a broker session dropped sooner than this counts as a failed login (backoff)
PRESENCE_WAIT = 10.0   # s: only a request left unanswered at least this long marks the U1 offline
PROBE_EVERY = 30.0     # s: Settings' chip asks an offline U1 again at most this often
PULL_POLL = 2.0         # s: between download status reads while the U1 fetches an uploaded file
PULL_TIMEOUT = 900.0    # s: the longest the U1 may take to fetch one
PULL_IDLE_GRACE = 20.0  # s: a U1 not fetching (and no file written) this long has given up, notice or not
PULL_OUTCOMES = frozenset({"downloading", "extracting"})   # the U1's fetch notices that are progress, not an end
# Sent even to a U1 known to be offline: the status read is how it is seen again; an emergency stop is always tried.
ALWAYS_SENT = frozenset({"printer.info", "printer.objects.query", "printer.emergency_stop"})
_clock = time.monotonic
log = logging.getLogger(__name__)

NOT_ANSWERING = "The U1 didn't answer through Snapmaker Cloud. Check that it is on and online."
NO_BROKER = "Snapmaker Cloud's connection failed (%s). U1 Control keeps trying."
OFFLINE = "The U1 is offline in Snapmaker Cloud. It works again here once it is back online."
OFFLINE_CHIP = "%s is offline"
ELSEWHERE = "Snapmaker Cloud is connected in another OrcaSlicer window. This one connects once that window closes."
CERT_REFUSED = "Snapmaker Cloud refused this account's printer connection. Sign out and in again in Settings > Snapmaker Cloud."
LAN_ONLY = "Not available through Snapmaker Cloud: connect to the U1 on your network for this."
PULL_FAILED = "The U1 couldn't fetch the file from Snapmaker Cloud (%s)."
PRINTER_SAID = "printer said: %s"
PULL_STOPPED = "the U1 stopped without saving the file"
# Why the broker can't be reached, in the user's words (the raw failure goes to the log only)
NO_INTERNET = "no internet connection"
NO_REPLY = "no answer"
TLS_FAILED = "secure connection failed"
LOGIN_REFUSED = "the broker refused the login"
CONN_REFUSED = "connection refused"
LOST = "connection lost"
BAD_LOGIN = "incomplete broker login"
TOPIC_KINDS = ("response", "status", "notification")


class CloudOffline(PrinterError):
    """The U1 or the broker can't be reached now. A state the page shows calmly, never an alarm."""


class CloudElsewhere(CloudOffline):
    """Another OrcaSlicer window holds the account's broker session: as calm, but the page says that, not "off"."""


class AccountProblem(PrinterError):
    """The broker refused the account's certificate twice (a fresh one too): no more logins until a new session."""


def describe(error, client=None):
    """What the page needs to tell an outage apart: {"kind": "account" | "cloud" | "elsewhere" | "", "seen": wall time the U1 was
    last heard through the cloud, or None}. "" is any other error (the LAN printer's)."""
    kind = "account" if isinstance(error, (snapid.SignedOut, AccountProblem)) else \
        "elsewhere" if isinstance(error, CloudElsewhere) else "cloud" if isinstance(error, CloudOffline) else ""
    link = getattr(client, "link", None)
    return {"kind": kind, "seen": link.seen_at if isinstance(link, Link) else None}


def shown_outage(error, client):
    """A command's failure the page already shows as a calm state: another window holds the session, or the U1 is
    known offline. Anything else (an emergency stop left unanswered, a lost connection) is said as an error."""
    link = getattr(client, "link", None)
    return isinstance(error, CloudElsewhere) or (isinstance(error, CloudOffline) and isinstance(link, Link)
                                                 and link.presence() == "offline")


def _why(e):
    """A broker or socket failure as a few words the user can act on, in their language."""
    if isinstance(e, snapid.CloudError):   # already said in the user's language
        return str(e)
    if isinstance(e, mqtt.MqttAuthError):
        return tr(LOGIN_REFUSED)
    if isinstance(e, mqtt.MqttError):
        if e.code == mqtt.TLS_REFUSED:
            return tr(TLS_FAILED)
        if e.code == mqtt.TIMEOUT:
            return tr(NO_REPLY)
        e = e.__context__ if isinstance(e.__context__, OSError) else e   # the socket's own failure, when there was one
    if isinstance(e, socket.gaierror):   # no DNS: no internet, as a rule
        return tr(NO_INTERNET)
    if isinstance(e, ssl.SSLError):
        return tr(TLS_FAILED)
    if isinstance(e, TimeoutError):
        return tr(NO_REPLY)
    if isinstance(e, ConnectionRefusedError):
        return tr(CONN_REFUSED)
    if isinstance(e, OSError) and e.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return tr(NO_INTERNET)
    if isinstance(e, (ValueError, KeyError)):   # a broker login ssl or this code can't use
        return tr(BAD_LOGIN)
    return tr(LOST)


def _topic_map(cert, sn):
    """({topic: kind}, the topic requests go to): the broker login's own topic map when it gives one (plain topics that
    name this U1), else <SN>/response, /status, /notification and <SN>/request."""
    def plain(t):
        return isinstance(t, str) and sn in t and len(t) <= 256 and not any(c in t for c in "+#\0")
    topics = cert.get("topics") if isinstance(cert.get("topics"), dict) else {}
    subscribe = {t: t.rsplit("/", 1)[-1] for t in topics.get("subscribe", ())
                 if plain(t) and t.rsplit("/", 1)[-1] in TOPIC_KINDS}
    if "response" not in subscribe.values():
        subscribe = {sn + "/" + kind: kind for kind in TOPIC_KINDS}
    publish = [t for t in topics.get("publish", ()) if plain(t)]
    return subscribe, next((t for t in publish if t.endswith("/request")), publish[0] if publish else sn + "/request")


def _plain(text):
    """The U1's words without any address in them: a refused fetch quotes the storage address, which grants read access
    to the file until it expires."""
    return re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://\S+", "…", str(text))


def _amazon_issued(peer):
    """The broker's certificate (ssl's getpeercert() dict) is Amazon's: a hang-up after the handshake is AWS IoT's own
    refusal, never a TLS-inspecting proxy trusted by the system's CAs."""
    return any(k == "organizationName" and "Amazon" in v for rdn in (peer or {}).get("issuer", ()) for k, v in rdn)


class Link:
    """One broker session for one printer. Thread-safe: callers share it; answers are matched by JSON-RPC id.

    Presence comes from the printer itself: anything it publishes on its topics (answers, status, notifications) says
    it is online; its own {"server": "offline"} notice, or a request left unanswered for its whole timeout with nothing
    heard since, says it is offline. Retained copies the broker replays on subscribe say nothing either way, except
    the printer's own online/offline notice (its will). Commands to an offline U1 are refused at once (ALWAYS_SENT
    excepted). A failed broker login waits RETRY_AFTER, doubling to RETRY_MAX, jittered; a certificate refused twice
    (a fresh one too) is an AccountProblem: reported, never retried by this session. Only one OrcaSlicer window holds
    the account's broker session (the broker drops a session when another logs in with the same client id)."""

    def __init__(self, account, sn, folder, client_factory=mqtt.Client, *, identity=None, selected=None):
        self.account, self.sn, self.folder = account, sn, folder
        self.region, self.email, self.since = identity or account.identity
        self._selected = selected
        self.session = next(_sessions)   # this Link's number: a new one after a close gives the target a new key
        _sweep(folder)
        self._factory = client_factory
        self._client = None
        self._cert = None
        self._lock = threading.Lock()       # one login at a time
        self._state = threading.Lock()      # _pending and presence
        self._pending = {}                  # id -> [Event, answer, client]
        self._ids = itertools.count(random.randint(1, 0x3FFFFFFF))   # unique here, unlikely to match another app's
        self._failures, self._retry_at, self._failure = 0, None, ""
        self._connected_at, self._dropped_after = None, 0   # the session's login time; failures before it
        self._closed = False
        self._tls_refused = 0   # TLS logins refused in a row with the current certificate
        self._certs_refused = 0   # certificates refused in a row
        self._account_problem = ""
        self._topics, self._request_topic = _topic_map({}, sn)   # the broker login's own map once it is read (_login)
        self.transfer = threading.Lock()   # pull notices and cancellation are shared by this printer
        self._pull_news = None   # the U1's last fetch outcome (smcloud:file_pull_progress), until taken
        self._heard_at = None   # _clock() of the last message from the U1
        self.seen_at = None     # its wall time, for the page ("last seen")
        self._offline = False
        self._probed_at = None

    @property
    def identity(self):
        return self.region, self.email, self.since

    @property
    def target_key(self):
        """Bind a tab selection to exactly this printer and sign-in."""
        return "%s@%s#%d" % (self.sn, self.email, self.session)

    @property
    def connected(self):
        return self._client is not None and self._client.connected

    @property
    def _claim_path(self):
        return os.path.join(self.folder, "broker.lock")

    def close(self):
        """For good: a closed session (signed out, another printer or account) never logs in again, and its
        certificate is dropped."""
        with self._lock:
            client, self._client, self._closed, self._cert = self._client, None, True, None
        if client:
            client.close()
        if self.folder:
            _unclaim(self._claim_path, self)

    def presence(self):
        """"online", "offline" or "unknown" (nothing heard and nothing missed yet)."""
        with self._state:
            if self._offline:
                return "offline"
            return "unknown" if self._heard_at is None else "online"

    def probe_due(self):
        """Settings' chip asks an offline U1 again at most every PROBE_EVERY seconds (the tab's status reads ask it
        anyway): without the tab open nothing else would ever see it back."""
        with self._state:
            now = _clock()
            if self._probed_at is not None and now - self._probed_at < PROBE_EVERY:
                return False
            self._probed_at = now
            return True

    def _heard(self, online=True):
        with self._state:
            self._offline = not online
            if online:
                self._heard_at, self.seen_at = _clock(), time.time()

    def _missed(self, sent):
        """A request sent at `sent` got no answer in time: offline, unless the U1 was heard since. Heard on the same
        clock reading counts as before it: Windows' monotonic clock moves in 15.6 ms steps."""
        with self._state:
            if self._heard_at is None or self._heard_at <= sent:
                self._offline = True

    def _check_account(self):
        """A closed session, or one whose account signed out (a refused refresh, another window) or is someone else's
        now, never reaches the broker: such a session is closed for good (its socket, thread and certificate), so a
        sign-in again makes a new one (configure)."""
        identity = self.account.identity
        moved = identity == self.identity and self._selected is not None and not self._selected()
        if not self._closed and (identity != self.identity or moved):
            self._closed = True
            threading.Thread(target=self.close, name="u1control-cloud-close", daemon=True).start()   # may hold _lock
        if self._closed:
            if moved:
                raise snapcloud.OtherU1(tr(snapcloud.OTHER_U1))
            if identity and identity[:2] == self.identity[:2] and identity != self.identity:
                raise CloudOffline(tr(NO_BROKER) % tr("signed in again"))
            raise snapid.SignedOut(tr(snapid.SIGNED_OUT))

    def _context(self, cert):
        """TLS with the account's certificate, the broker checked against Amazon Root CA 1. The PEMs are on disk only
        while ssl loads them (load_cert_chain reads files), in a fresh 0600 file each."""
        ctx = ssl.create_default_context()   # the system's CAs as well: an older (non-ATS) AWS IoT endpoint chains elsewhere
        ctx.load_verify_locations(cadata=ROOT_CA)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        os.makedirs(self.folder, 0o700, exist_ok=True)
        stem = os.path.join(self.folder, "broker-%s" % os.urandom(6).hex())
        paths = (stem + ".pem", stem + "-key.pem")
        try:
            for path, text in zip(paths, (cert["cert"], cert["key"])):
                with open(path, "x", encoding="utf-8", opener=_private) as f:   # new, 0600, never through a link
                    f.write(text)
            ctx.load_cert_chain(*paths)
        finally:
            for path in paths:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return ctx

    def _ensure(self):
        self._check_account()
        if self.connected:
            return self._client
        with self._lock:
            self._check_account()
            if self.connected:
                return self._client
            if self._account_problem:
                raise AccountProblem(tr(CERT_REFUSED))
            if self._retry_at is not None and _clock() < self._retry_at:
                raise CloudOffline(tr(NO_BROKER) % self._failure)
            if self.folder and not _claim(self._claim_path, self):
                raise CloudElsewhere(tr(ELSEWHERE))
            try:
                client = self._login()
            except mqtt.MqttError as e:
                return self._refused(e)
            except snapid.SignedOut:
                raise
            except (snapid.CloudError, ssl.SSLError, OSError, ValueError, KeyError) as e:
                if isinstance(e, PermissionError):
                    raise
                self._certs_refused = 0   # "in a row": a network failure in between
                return self._fail(e)
            # the failures so far are kept aside: a session dropped soon after (_on_close) backs off from them
            self._connected_at = _clock()   # before _client: a drop right away reads this session's login time
            self._client, self._dropped_after, self._failures, self._retry_at = client, self._failures, 0, None
            self._tls_refused = self._certs_refused = 0
            return client

    def _login(self):
        """A new broker session with every printer topic subscribed (again, after a drop)."""
        cert = self._cert or self.account.mqtt_cert(session=self.identity)
        self._check_account()
        context = self._context(cert)   # a certificate ssl can't load is never kept: a new one next time
        self._cert = cert
        self._topics, self._request_topic = _topic_map(cert, self.sn)
        self.account.used("https://" + cert["endpoint"])
        ask_host_wide("https://" + cert["endpoint"])   # OrcaSlicer's grant for the broker's host
        client = self._factory(cert["endpoint"], cert["port"], cert["client_id"], ssl_context=context,
                               keepalive=60, timeout=10, on_message=self._on_message,
                               on_close=lambda reason: self._on_close(client))
        self._check_account()
        client.connect()
        try:
            self._check_account()
            for topic in self._topics:   # QoS 0, as u1-moonraker's default_qos
                client.subscribe(topic)
            self._check_account()
        except BaseException:
            client.close()
            raise
        return client

    def _refused(self, e):
        """A failed broker login. Refused (expired, revoked, rotated): a new certificate next time; a TLS login that
        fails could also be the network, so only twice in a row with one certificate counts as a refusal. A fresh
        certificate refused as well (by the broker itself) is the account's problem: said once, never tried again by this
        session; a new sign-in makes a new one."""
        if e.code != mqtt.TLS_REFUSED and not isinstance(e, mqtt.MqttAuthError):   # the network: "in a row" restarts
            self._certs_refused = 0
        self._tls_refused = self._tls_refused + 1 if e.code == mqtt.TLS_REFUSED else 0
        if isinstance(e, mqtt.MqttAuthError) or self._tls_refused >= 2:
            self._cert, self._tls_refused = None, 0
            # Only the broker's own refusal counts against the account: CONNACK, or a TLS login the verified broker
            # refused (by_peer). One that fails verifying the broker is what a captive portal or a proxy looks like.
            refused = isinstance(e, mqtt.MqttAuthError) or (e.by_peer and (e.peer is None or _amazon_issued(e.peer)))
            self._certs_refused = self._certs_refused + 1 if refused else 0
            if self._certs_refused >= 2:
                self._account_problem = _why(e)
                log.warning("Snapmaker Cloud: the broker refused the account's certificate twice (%s)", self._account_problem)
                raise AccountProblem(tr(CERT_REFUSED)) from e
        return self._fail(e)

    def _fail(self, e):
        self._failures += 1
        pause = min(RETRY_MAX, RETRY_AFTER * 2 ** min(self._failures - 1, 16))
        self._retry_at = _clock() + pause * random.uniform(0.5, 1.0)
        self._failure = _why(e)
        log.info("Snapmaker Cloud: the broker login failed (%s)", str(e) or type(e).__name__)
        raise CloudOffline(tr(NO_BROKER) % self._failure) from e

    def _on_close(self, client):
        """A broker session ended: every call waiting for an answer on it fails now, not at its timeout. One that ended
        within STABLE_AFTER of its login (the broker dropping it: the same client id logged in elsewhere) counts as
        a failed login: the next one backs off, never a reconnect loop."""
        # ponytail: plain attribute writes on the reader thread (no _lock: a login holds it while waiting on this thread)
        # ponytail: a login racing this write may slip one attempt past the pause; harmless, it backs off after
        if client is self._client and self._connected_at is not None and _clock() - self._connected_at < STABLE_AFTER:
            self._failures = self._dropped_after + 1
            if self._failures >= 2:   # a single blip reconnects at once; a second quick drop in a row waits
                pause = min(RETRY_MAX, RETRY_AFTER * 2 ** min(self._failures - 2, 16))
                self._retry_at = _clock() + pause * random.uniform(0.5, 1.0)
                self._failure = tr("connection lost")
        with self._state:
            waiting = [w for w in self._pending.values() if w[2] is client]
        for waiter in waiting:
            waiter[0].set()

    def _on_message(self, topic, payload, retained=False):
        kind = self._topics.get(topic)
        if kind is None:
            return
        try:
            message = json.loads(payload.decode("utf-8"))
        except ValueError:   # UnicodeDecodeError is a ValueError
            log.debug("Snapmaker Cloud: a message on the %s topic that isn't JSON was ignored", kind)   # never the serial
            return
        said = message.get("server") if kind == "notification" and isinstance(message, dict) else None
        if said in ("online", "offline"):   # the printer's own state (its will says offline)
            # retained: the broker's copy, replayed on every subscribe; an old will says offline only while nothing
            # was heard (never over a U1 heard since), and an old "online" says nothing
            if not retained or (said == "offline" and self._heard_at is None):
                self._heard(said == "online")
            return
        if retained:   # an old copy the broker kept: says nothing about now
            return
        self._heard()
        if kind == "notification" and isinstance(message, dict) and message.get("method") == "notify_file_pull_progress":
            params = message.get("params")
            news = params[0] if isinstance(params, list) and params and isinstance(params[0], dict) else None
            if news is not None and news.get("state") not in PULL_OUTCOMES:
                with self._state:
                    self._pull_news = news
            return
        if kind != "response" or not isinstance(message, dict):
            return
        rid = message.get("id")
        if type(rid) is not int:   # ours are ints; anything else (a list, another client's id) is not for us
            return
        with self._state:
            waiter = self._pending.get(rid)
            if waiter is None or waiter[1] is not None:   # late (gave up already) or a duplicate: ignored
                return
            waiter[1] = message
        waiter[0].set()

    def take_pull_news(self):
        """The U1's fetch outcome notified since this was asked last ({"state", "message", "path"}), or None."""
        with self._state:
            news, self._pull_news = self._pull_news, None
        return news

    def call(self, method, params=None, timeout=RPC_TIMEOUT):
        """Moonraker's "result" for one JSON-RPC call to the U1."""
        if method not in ALWAYS_SENT and self.presence() == "offline":
            raise CloudOffline(tr(OFFLINE))
        client = self._ensure()
        rid = next(self._ids)
        waiter = [threading.Event(), None, client]
        with self._state:
            self._pending[rid] = waiter
        sent = _clock()
        try:
            self._check_account()   # even an established link may have waited for another login
            client.publish(self._request_topic, json.dumps({"jsonrpc": "2.0", "method": method,
                                                             "params": params or {}, "id": rid}))
            if not waiter[0].wait(timeout) and waiter[1] is None:
                if timeout >= PRESENCE_WAIT:   # a short wait (a cancel, a quick probe) says nothing about presence
                    self._missed(sent)
                raise CloudOffline(tr(NOT_ANSWERING))
        except mqtt.MqttError as e:
            log.info("Snapmaker Cloud: a request failed (%s)", e)
            raise CloudOffline(tr(NO_BROKER) % _why(e)) from e
        finally:
            with self._state:
                self._pending.pop(rid, None)
        answer = waiter[1]
        if answer is None:   # woken by the session's end (_on_close)
            raise CloudOffline(tr(NO_BROKER) % tr("connection lost"))
        if "error" in answer:
            err = answer["error"]
            e = PrinterError(tr(PRINTER_SAID) % (err.get("message", err) if isinstance(err, dict) else err))
            if isinstance(err, dict) and err.get("code") in (404, -32601):   # no such method: Moonraker's HTTP 404
                e.status = 404
            raise e
        return answer.get("result")


class Cloud:
    """Moonraker-shaped client of the U1 over Snapmaker Cloud (service.connect)."""

    address = "Snapmaker Cloud"
    candidates = ()
    base = None
    read_only = False
    remote = True    # no camera, screen or file bytes: those need the U1's own web server

    def __init__(self, link, device_id="", name=""):
        self.link, self.device_id, self.name = link, device_id, name
        self.hostname = name or link.sn
        self._fetched = {}   # requested or returned path -> saved name, file identity and job cancellation check

    def ws_call(self, method, params=None, timeout=None):
        return self.link.call(method, params, timeout or RPC_TIMEOUT)

    def state(self):
        """For Settings' chip: {"state": "connected" | "offline", "name", "sn"}; raises when the U1 can't be asked.
        Known offline: said without asking it again (and waiting for the timeout)."""
        if self.link.presence() == "offline" and not self.link.probe_due():
            return {"state": "offline", "name": self.name or self.link.sn, "sn": self.link.sn}
        info = self.info() or {}
        return {"state": "connected", "name": self.name or info.get("hostname") or self.link.sn, "sn": self.link.sn}

    # ---------------------------------------------------------------- printer

    def info(self):
        return self.ws_call("printer.info")

    def query(self, objects):
        result = self.ws_call("printer.objects.query", {"objects": {k: list(v) if v else None for k, v in objects.items()}})
        return result.get("status", {}) if isinstance(result, dict) else {}

    def object_list(self):
        result = self.ws_call("printer.objects.list")
        objects = result.get("objects") if isinstance(result, dict) else None
        return objects if isinstance(objects, list) else None

    def gcode_commands(self):
        return merge_gcode_commands(self.ws_call("printer.gcode.help"), self.query)

    def gcode(self, script, timeout=30):
        return self.ws_call("printer.gcode.script", {"script": script}, timeout)

    def print_start(self, filename):
        if filename in self._fetched:
            filename, facts, cancelled = self._fetched[filename]
            current = self._file_facts(filename)
            if cancelled and cancelled():
                raise UploadCancelled()
            if current != facts:
                raise PrinterError(tr("The file changed or is unavailable. Refresh Files and select it again."))
        return self.ws_call("printer.print.start", {"filename": filename})

    def pause(self):
        return self.ws_call("printer.print.pause")

    def resume(self):
        return self.ws_call("printer.print.resume")

    def cancel(self):
        return self.ws_call("printer.print.cancel")

    def emergency_stop(self):
        return self.ws_call("printer.emergency_stop", timeout=5)

    def firmware_restart(self):
        return self.ws_call("printer.firmware_restart")

    # ---------------------------------------------------------------- files

    def directory(self, path="gcodes", extended=True):
        return self.ws_call("server.files.get_directory", {"path": path, "extended": bool(extended)}) or {}

    def metadata(self, filename):
        return self.ws_call("server.files.metadata", {"filename": filename}) or {}

    def roots(self):
        return self.ws_call("server.files.roots") or []

    def file_list(self, root):
        return self.ws_call("server.files.list", {"root": root}) or []

    def delete_file(self, path):
        return self.ws_call("server.files.delete_file", {"path": path})

    def create_directory(self, path):
        return self.ws_call("server.files.post_directory", {"path": path})

    def move(self, source, dest):
        return self.ws_call("server.files.move", {"source": source, "dest": dest})

    def delete_directory(self, path, force=False):
        return self.ws_call("server.files.delete_directory", {"path": path, "force": bool(force)})

    def upload(self, local_path, name, progress=None, cancelled=None, timeout=None):
        """Through the account's cloud storage: the file goes up, then the U1 fetches it into gcodes (as Snapmaker's
        own cloud print does, server.files.pull). Returns once the U1 has it, shaped as Moonraker's upload answer."""
        if not self.link.transfer.acquire(blocking=False):
            raise PrinterError(tr("Another file transfer is in progress. Wait for it to finish and try again."))
        try:
            return self._upload(local_path, name, progress, cancelled, timeout)
        finally:
            self.link.transfer.release()

    def _upload(self, local_path, name, progress, cancelled, timeout):
        size = os.path.getsize(local_path)
        self.link._check_account()
        url = self.link.account.upload(self.device_id, local_path, name, cancelled, progress,
                                       session=self.link.identity, check=self.link._check_account)
        self.link._check_account()
        if cancelled and cancelled():   # never ask the U1 to fetch a file OrcaSlicer no longer sends
            raise UploadCancelled()
        if progress:
            progress(size, size)
        stored = saved = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
        if not saved or "/" in saved or "\\" in saved or saved.startswith("."):
            saved = name   # never a path from the storage address
        kind = "3mf" if name.lower().endswith(".3mf") else "gcode"
        before = self._file_facts(saved)   # a file of that name already there (sent before) is not this fetch's
        if cancelled and cancelled():
            raise UploadCancelled()
        self.link.take_pull_news()   # an earlier fetch's outcome is not this one's
        answer = self.ws_call("server.files.pull", {"url": url, "type": kind, "auto_start": False, "size": size})
        if isinstance(answer, dict) and answer.get("state") not in (None, "success"):
            raise PrinterError(tr(PULL_FAILED) % _plain(answer.get("message") or answer.get("state")))
        deadline = _clock() + (timeout or PULL_TIMEOUT)
        reads, idle_since = 0, _clock()
        while True:
            # Done only when the U1 says so (its "ready" notice) or the file is there at its size, written since the
            # pull: its status never says a fetch failed (it goes back to "idle"), so a U1 that isn't fetching and
            # wrote nothing for PULL_IDLE_GRACE has given up. Its failure notice ends the wait at once, in its words.
            news = self.link.take_pull_news()
            if news is not None and news.get("path") in (None, saved, stored):
                if news.get("state") != "ready":
                    raise PrinterError(tr(PULL_FAILED) % _plain(news.get("message") or news.get("state")))
                if news.get("path") == saved:   # anonymous notices need evidence of a new file below
                    facts = self._file_facts(saved)
                    if facts is None or facts[0] != size:
                        raise PrinterError(tr(PULL_FAILED) % tr(PULL_STOPPED))
                    break
            status = self.ws_call("server.files.get_status") or {}
            state = str(status.get("state") or "").lower() if isinstance(status, dict) else ""
            failed = any(word in state for word in ("fail", "error", "cancel"))
            if failed and reads:   # the first read may still say how an earlier fetch ended
                raise PrinterError(tr(PULL_FAILED) % _plain(status.get("message") or state))
            reads += 1
            if state in PULL_OUTCOMES:
                idle_since = None
            else:
                facts = None if failed else self._file_facts(saved)
                if facts is not None and facts[0] == size and facts != before:
                    break
                idle_since = _clock() if idle_since is None else idle_since
                if _clock() - idle_since >= PULL_IDLE_GRACE:
                    raise PrinterError(tr(PULL_FAILED) % tr(PULL_STOPPED))
            if cancelled and cancelled():
                try:   # best effort: the cancel stands even when the U1 can't be told
                    self.ws_call("server.files.cancel_pull", timeout=3)
                except PrinterError:
                    pass
                raise UploadCancelled()
            if _clock() >= deadline:
                raise PrinterError(tr(PULL_FAILED) % tr("timeout"))
            time.sleep(PULL_POLL)
        if cancelled and cancelled():
            raise UploadCancelled()
        # Both the caller's name and the path in the upload receipt identify the same transfer.
        self._fetched[name] = self._fetched[saved] = saved, facts, cancelled
        return {"item": {"path": saved, "root": "gcodes"}, "action": "create_file"}

    def _file_facts(self, saved):
        """Compare the U1's upload metadata before the pull and again before starting."""
        try:
            meta = self.metadata(saved)
        except (CloudOffline, AccountProblem, snapid.CloudError):
            raise   # losing the session does not establish that no file existed
        except PrinterError:   # not there (yet)
            return None
        if not isinstance(meta, dict) or type(meta.get("size")) is not int or meta["size"] < 0:
            return None
        return meta["size"], meta.get("modified"), meta.get("uuid"), meta.get("sha256")

    def _lan_only(self, *args, **kwargs):
        raise PrinterError(tr(LAN_ONLY))

    raw = request = download_to = thumbnail = file_bytes = _lan_only


# ---------------------------------------------------------------- the printer the tab uses

_current = {"link": None, "device_id": "", "name": ""}
_current_lock = threading.Lock()
_sessions = itertools.count(1)


def configure(account, sn, folder, device_id="", name="", *, identity=None, selected=None):
    """Use the account's printer `sn` (None: none). An unchanged printer and account keep their broker session; the
    old one is closed on its own thread (it may be in the middle of a login: never wait for that here). Returns the
    Link now in use, or None."""
    old = None
    with _current_lock:
        observed = account.identity if account is not None else None
        if identity is not None and identity != observed:
            return None   # the choice was checked for another sign-in; don't displace a newer link
        link = _current["link"]
        if link is not None and (not sn or not observed or link.sn != sn or link.account is not account
                                 or link._closed or link.identity != observed or _current["device_id"] != device_id):
            link._closed = True   # revoke the old target now, even if the close worker waits behind a login
            old, link = link, None
        if sn and observed and link is None:
            link = Link(account, sn, folder, identity=observed, selected=selected)
        _current.update(link=link, device_id=device_id, name=name)
    if old is not None:
        threading.Thread(target=old.close, name="u1control-cloud-close", daemon=True).start()
    return link


def configured_key():
    """Last target, even when revoked. A different key tells the page to refresh the service."""
    with _current_lock:
        link = _current["link"]
        return link.target_key if link is not None else ""


def current():
    """A Cloud client of the configured printer, or None (signed out, or signed in to another account since)."""
    with _current_lock:
        link = _current["link"]
        ok = link is not None and not link._closed and link.account.identity == link.identity
        return Cloud(link, _current["device_id"], _current["name"]) if ok else None


_claims = {}   # broker lock path -> the Link of this process that holds it
_claims_lock = threading.Lock()


def _claim(path, link):
    """The account's broker session for `link`: True when this window holds it (locks.claim), False when another does."""
    with _claims_lock:
        if not locks.claim(path):
            return False
        _claims[path] = link
        return True


def _unclaim(path, link):
    """Let another window take the session, unless a newer Link of this window holds it now."""
    with _claims_lock:
        if _claims.get(path) is not link:
            return
        del _claims[path]
        locks.release(path)


def _sweep(folder):
    """Remove broker certificate files a crash left behind (_context deletes its own at once)."""
    try:
        names = os.listdir(folder) if folder else []
    except OSError:
        return
    for n in names:
        if n.startswith("broker-") and n.endswith(".pem"):
            try:
                os.remove(os.path.join(folder, n))
            except OSError:
                pass


def _private(path, flags):
    """open()'s opener: a new file readable by this user only, never followed through a link."""
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
