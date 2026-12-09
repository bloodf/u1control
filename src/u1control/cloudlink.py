"""Snapmaker Cloud without Snapmaker Orca: the U1 through the user's own Snapmaker account (snapid.py).

The U1 bridges Moonraker's MQTT API to the account's AWS IoT broker (u1-moonraker components/mqtt.py: JSON-RPC 2.0
on <SN>/request, answers on <SN>/response). Link is one broker session for one printer, logged in with the account's
own certificate (GET /user/device/getMqttCert), the broker checked against Amazon Root CA 1 and the system's CAs. Cloud is a Moonraker-shaped client
on it, so the tab, its controls and the print path work as on the LAN; what needs the U1's own web server (camera,
screen, file bytes) stays LAN-only.

configure() sets the printer the tab uses; current() hands it to service.connect.
"""

import itertools
import json
import os
import random
import ssl
import threading
import time
import urllib.parse

import mqtt
import snapid
from i18n import tr
from moonraker import PrinterError, UploadCancelled, ask_host_wide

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
RPC_TIMEOUT = 15        # s: one answer from the U1 through the cloud
RETRY_AFTER = 10.0      # s: after a failed broker login, calls fail at once this long instead of trying again
PULL_POLL = 2.0         # s: between download status reads while the U1 fetches an uploaded file
PULL_TIMEOUT = 900.0    # s: the longest the U1 may take to fetch one
_clock = time.monotonic

NOT_ANSWERING = "The U1 didn't answer through Snapmaker Cloud. Check that it is on and online."
NO_BROKER = "Snapmaker Cloud's connection failed (%s). U1 Control keeps trying."
LAN_ONLY = "Not available through Snapmaker Cloud: connect to the U1 on your network for this."
PULL_FAILED = "The U1 couldn't fetch the file from Snapmaker Cloud (%s)."
PRINTER_SAID = "printer said: %s"


class Link:
    """One broker session for one printer. Thread-safe: callers share it; answers are matched by JSON-RPC id."""

    def __init__(self, account, sn, folder, client_factory=mqtt.Client):
        self.account, self.sn, self.folder = account, sn, folder
        self.email = account.email   # the account this session is for: another sign-in gets a new Link
        self.region = account.region   # and its region: a sign-in to the other region's broker gets a new Link too
        self.session = next(_sessions)   # this Link's number: a new one after a close gives the target a new key
        _sweep(folder)
        self._factory = client_factory
        self._client = None
        self._cert = None
        self._lock = threading.Lock()       # one login at a time
        self._pending = {}                  # id -> [Event, answer]
        self._failed_at, self._failure = None, ""
        self._closed = False
        self._tls_refused = 0   # TLS logins refused in a row with the current certificate

    @property
    def connected(self):
        return self._client is not None and self._client.connected

    def close(self):
        """For good: a closed session (signed out, another printer or account) never logs in again, and its
        certificate is dropped."""
        with self._lock:
            client, self._client, self._closed, self._cert = self._client, None, True, None
        if client:
            client.close()

    def _check_account(self):
        """A closed session, or one whose account signed out (or is someone else's now), never reaches the broker."""
        if self._closed or not _same_account(self):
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
            if self._failed_at is not None and _clock() - self._failed_at < RETRY_AFTER:
                raise PrinterError(tr(NO_BROKER) % self._failure)
            try:
                cert = self._cert or self.account.mqtt_cert()
                context = self._context(cert)   # a certificate ssl can't load is never kept: a new one next time
                self._cert = cert
                self.account.used("https://" + cert["endpoint"])
                ask_host_wide("https://" + cert["endpoint"])   # OrcaSlicer's grant for the broker's host
                client = self._factory(cert["endpoint"], cert["port"], cert["client_id"], ssl_context=context,
                                       keepalive=60, timeout=10, on_message=self._on_message,
                                       on_close=lambda reason: self._on_close(client))
                client.connect()
                try:
                    client.subscribe(self.sn + "/response")
                except BaseException:
                    client.close()
                    raise
            except mqtt.MqttError as e:
                # Refused (expired, revoked, rotated): a new certificate next time. A TLS login that fails could
                # also be the network: only twice in a row with this certificate counts as a refusal.
                self._tls_refused = self._tls_refused + 1 if e.code == mqtt.TLS_REFUSED else 0
                if isinstance(e, mqtt.MqttAuthError) or self._tls_refused >= 2:
                    self._cert, self._tls_refused = None, 0
                return self._fail(e)
            except (ssl.SSLError, OSError, ValueError, KeyError) as e:
                if isinstance(e, PermissionError):
                    raise
                return self._fail(e)
            self._client, self._failed_at, self._tls_refused = client, None, 0
            return client

    def _fail(self, e):
        self._failed_at, self._failure = _clock(), str(e) or type(e).__name__
        raise PrinterError(tr(NO_BROKER) % self._failure) from e

    def _on_close(self, client):
        """A broker session ended: every call waiting for an answer on it fails now, not at its timeout."""
        for waiter in list(self._pending.values()):
            if waiter[2] is client:
                waiter[0].set()

    def _on_message(self, topic, payload):
        try:
            answer = json.loads(payload.decode("utf-8"))
        except ValueError:
            return
        waiter = self._pending.get(answer.get("id")) if isinstance(answer, dict) else None
        if waiter:
            waiter[1] = answer
            waiter[0].set()

    def call(self, method, params=None, timeout=RPC_TIMEOUT):
        """Moonraker's "result" for one JSON-RPC call to the U1."""
        client = self._ensure()
        rid = random.randint(1, 0x7FFFFFFF)
        waiter = self._pending[rid] = [threading.Event(), None, client]
        try:
            client.publish(self.sn + "/request", json.dumps({"jsonrpc": "2.0", "method": method,
                                                             "params": params or {}, "id": rid}))
            if not waiter[0].wait(timeout):
                raise PrinterError(tr(NOT_ANSWERING))
        except mqtt.MqttError as e:
            raise PrinterError(tr(NO_BROKER) % e) from e
        finally:
            self._pending.pop(rid, None)
        answer = waiter[1]
        if answer is None:   # woken by the session's end (_on_close)
            raise PrinterError(tr(NO_BROKER) % "connection lost")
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
        self._fetched = {}   # our file name -> the name the U1 saved it under (the upload URL's last part)

    def ws_call(self, method, params=None, timeout=None):
        return self.link.call(method, params, timeout or RPC_TIMEOUT)

    def state(self):
        """For Settings' chip: {"state": "connected", "name", "sn"} once the U1 answers; raises otherwise."""
        info = self.info() or {}
        return {"state": "connected", "name": self.name or info.get("hostname") or self.link.sn, "sn": self.link.sn}

    # ---------------------------------------------------------------- printer

    def info(self):
        return self.ws_call("printer.info")

    def query(self, objects):
        result = self.ws_call("printer.objects.query", {"objects": {k: list(v) if v else None for k, v in objects.items()}})
        return (result or {}).get("status", {})

    def gcode_commands(self):
        result = self.ws_call("printer.gcode.help")
        return frozenset(str(k).upper() for k in result) if isinstance(result, dict) else frozenset()

    def gcode(self, script, timeout=30):
        return self.ws_call("printer.gcode.script", {"script": script}, timeout)

    def print_start(self, filename):
        return self.ws_call("printer.print.start", {"filename": self._fetched.get(filename, filename)})

    def pause(self):
        return self.ws_call("printer.print.pause")

    def resume(self):
        return self.ws_call("printer.print.resume")

    def cancel(self):
        return self.ws_call("printer.print.cancel")

    def emergency_stop(self):
        return self.ws_call("printer.emergency_stop", timeout=5)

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
        size = os.path.getsize(local_path)
        url = self.link.account.upload(self.device_id, local_path, name, cancelled)
        if cancelled and cancelled():   # never ask the U1 to fetch a file OrcaSlicer no longer sends
            raise UploadCancelled()
        if progress:
            progress(size, size)
        saved = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
        if not saved or "/" in saved or "\\" in saved or saved.startswith("."):
            saved = name   # never a path from the storage address
        kind = "3mf" if name.lower().endswith(".3mf") else "gcode"
        answer = self.ws_call("server.files.pull", {"url": url, "type": kind, "auto_start": False, "size": size})
        if isinstance(answer, dict) and answer.get("state") not in (None, "success"):
            raise PrinterError(tr(PULL_FAILED) % (answer.get("message") or answer.get("state")))
        deadline = _clock() + (timeout or PULL_TIMEOUT)
        reads = 0
        while True:
            status = self.ws_call("server.files.get_status") or {}
            state = str(status.get("state") or "").lower() if isinstance(status, dict) else ""
            # A failure is never taken for a finished fetch. The first read may still say how an earlier one ended:
            # a failure counts from the second read on.
            failed = any(word in state for word in ("fail", "error", "cancel"))
            if failed and reads:
                raise PrinterError(tr(PULL_FAILED) % (status.get("message") or state))
            reads += 1
            if state != "downloading" and not failed:
                break
            if cancelled and cancelled():
                try:   # best effort: the cancel stands even when the U1 can't be told
                    self.ws_call("server.files.cancel_pull", timeout=3)
                except PrinterError:
                    pass
                raise UploadCancelled()
            if _clock() >= deadline:
                raise PrinterError(tr(PULL_FAILED) % "timeout")
            time.sleep(PULL_POLL)
        if cancelled and cancelled():
            raise UploadCancelled()
        try:
            self.metadata(saved)
        except PrinterError as e:
            raise PrinterError(tr(PULL_FAILED) % e) from e
        self._fetched[name] = saved
        return {"item": {"path": saved, "root": "gcodes"}, "action": "create_file"}

    def _lan_only(self, *args, **kwargs):
        raise PrinterError(tr(LAN_ONLY))

    raw = request = download_to = thumbnail = file_bytes = _lan_only


# ---------------------------------------------------------------- the printer the tab uses

_current = {"link": None, "device_id": "", "name": ""}
_current_lock = threading.Lock()
_sessions = itertools.count(1)


def _same_account(link):
    """The link's account is still signed in as the same user, in the same region."""
    account = link.account
    return account.signed_in and account.email == link.email and account.region == link.region


def configure(account, sn, folder, device_id="", name=""):
    """Use the account's printer `sn` (None: none). An unchanged printer and account keep their broker session; the
    old one is closed on its own thread (it may be in the middle of a login: never wait for that here). Returns the
    Link now in use, or None."""
    signed_in = account is not None and account.signed_in
    old = None
    with _current_lock:
        link = _current["link"]
        if link is not None and (not sn or not signed_in or link.sn != sn or link.account is not account
                                 or link._closed or not _same_account(link)):
            old, link = link, None
        if sn and signed_in and link is None:
            link = Link(account, sn, folder)
        _current.update(link=link, device_id=device_id, name=name)
    if old is not None:
        threading.Thread(target=old.close, name="u1control-cloud-close", daemon=True).start()
    return link


def current():
    """A Cloud client of the configured printer, or None (signed out, or signed in to another account since)."""
    with _current_lock:
        link = _current["link"]
        ok = link is not None and _same_account(link)
        return Cloud(link, _current["device_id"], _current["name"]) if ok else None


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
