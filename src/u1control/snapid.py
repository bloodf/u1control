"""The user's Snapmaker account, signed in from U1 Control itself: no Snapmaker Orca needed.

Protocol facts (our own code; see _agents/cloud-research-u1control.md): Snapmaker's sign-in server is a standard
OAuth 2 token endpoint at <api>/oauth2/token, used with the client Snapmaker's own apps use. A password is sent as
sha256("<email>$sm-nonce@<password>") (what Snapmaker's web sign-in sends); the password itself is never sent or kept.
An emailed code signs in without a password. The account API answers {code, msg, data} (code 200 = done).

Account keeps {region, email, access_token, refresh_token, expires_at} in one file readable by this user only
(0600, written fresh and moved into place). Tokens are never logged or sent to the page; a refused refresh signs out.
The file is shared by every OrcaSlicer window (process): each one takes up what another saved before it uses or
refreshes the tokens (_sync), so a sign-out (the file gone) holds everywhere, and a refresh is only written back
over the tokens it started from (under the file's lock), never over another window's sign-out or sign-in.
"""

import base64
import hashlib
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import locks
from i18n import tr
from moonraker import _NO_PROXY, PrinterError, UploadCancelled

REGIONS = {   # region -> (API base, client "id:secret" of Snapmaker's own apps)
    "global": ("https://id.snapmaker.com/api", "mall-app:123456"),
    "cn": ("https://api.snapmaker.cn/api", "app-cn:123456"),
}
TIMEOUT = 20
UPLOAD_TIMEOUT = 600
REFRESH_EARLY = 120   # s: a token this close to its end is refreshed before use
REFRESH_WAIT = 2 * TIMEOUT + 5   # s a refresh waits for another window's (its sign-in server answer and file write)
MAX_ANSWER = 4 << 20

WRONG_LOGIN = "Snapmaker didn't accept the sign-in: %s"
SIGNED_OUT = "Signed out of Snapmaker: sign in again in Settings > Snapmaker Cloud."
BUSY = "Snapmaker Cloud is busy. Try again in a minute."
NO_ANSWER = "Snapmaker Cloud didn't answer (%s)."
REFUSED = "Snapmaker Cloud refused the request: %s"
MULTIPART = "Snapmaker Cloud asked for this file in parts, which U1 Control can't send yet."


class CloudError(PrinterError):
    pass


class SignedOut(CloudError):
    status = 401


class Unreachable(CloudError):
    """No answer, or busy (rate limit): the tokens are not at fault."""


def password_hash(email, password):
    """What Snapmaker's sign-in takes for a password (its web sign-in hashes the same way before sending)."""
    return hashlib.sha256(("%s$sm-nonce@%s" % (email, password)).encode("utf-8")).hexdigest()


def file_sha256(path, cancelled=None):
    """base64 sha256 of a file, as S3's x-amz-checksum-sha256 and Snapmaker's upload answer want it."""
    if cancelled and cancelled():
        raise UploadCancelled()
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
            if cancelled and cancelled():
                raise UploadCancelled()
    return base64.b64encode(digest.digest()).decode("ascii")


class Account:
    def __init__(self, path, opener=None, clock=time.time):
        self.path = path
        self._open = (opener or _NO_PROXY).open
        self._clock = clock
        self._lock = threading.RLock()   # one refresh, save or sign-out at a time; a refresh's waiters use its tokens
        stamp = self._file_stamp()
        self._data, read = self._load()
        self._stamp = stamp if read else False   # a file that couldn't be read now is read again at the next _sync
        self._origins = set()   # scheme://host it reached (plugin.remember_origins: asked for at the next load)

    # ---------------------------------------------------------------- storage

    def _load(self):
        """(the saved account, {} when signed out: no file, or one that isn't an account; read: False when the file is
        there but can't be read now)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}, True
        except OSError:
            return {}, False
        except ValueError:
            return {}, True
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k]
                                                  for k in ("access_token", "refresh_token", "email")):
            return {}, True
        data["region"] = data.get("region") if data.get("region") in REGIONS else "global"
        if type(data.get("expires_at")) not in (int, float):   # a damaged file: 0 refreshes the tokens before use
            data["expires_at"] = 0
        return data, True

    def _file_stamp(self):
        """What tells another window's save or sign-out apart: None without the file, False when unknown now."""
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return None
        except OSError:
            return False
        return st.st_mtime_ns, st.st_size, st.st_ino

    def _sync(self):
        """Take up the file when another window changed it: signed out there (the file gone), signed in or refreshed.
        A file that can't be read now (another window replacing it) is read again next time."""
        if not self._lock.acquire(blocking=False):   # a refresh is under way (it syncs itself): never wait on it
            return
        try:
            stamp = self._file_stamp()
            if stamp is not False and stamp != self._stamp:
                data, read = self._load()
                if read:
                    self._stamp, self._data = stamp, data
        finally:
            self._lock.release()

    def _save(self, data):
        """A sign-in: written for every window (under the file's lock when it can be had: a sign-in never fails on it)."""
        with locks.exclusive(self.path + ".lock"):
            self._write(data)

    def _forget(self):   # caller holds self._lock
        locks.remove(self.path)   # refused for good (Windows, another window reading): signed in still, as the file says
        self._data, self._stamp = {}, None

    def _write(self, data):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, 0o700, exist_ok=True)
        tmp = "%s.%s.tmp" % (self.path, os.urandom(4).hex())
        try:
            with open(tmp, "x", encoding="utf-8", opener=_private) as f:
                json.dump(data, f)
            locks.replace(tmp, self.path)   # another window may be reading it (Windows refuses a bare replace)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        self._data, self._stamp = data, self._file_stamp()

    @property
    def signed_in(self):
        self._sync()
        return bool(self._data)

    @property
    def identity(self):
        """One sign-in across token renewals. Never pair fields from different account snapshots."""
        self._sync()
        data, stamp = self._data, self._stamp
        if not data or not stamp or stamp != self._file_stamp():
            return None   # another writer, or a file we couldn't read: don't dispatch on cached credentials
        return _session(data)

    @property
    def email(self):
        return self._data.get("email", "")

    @property
    def since(self):
        """When this sign-in was made (kept through renewals): tells a new sign-in as the same user apart."""
        return self._data.get("since")

    @property
    def region(self):
        return self._data.get("region", "global")

    @property
    def origins(self):
        return sorted(self._origins)

    def used(self, url):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme == "https" and parts.hostname:
            self._origins.add("https://" + parts.hostname)

    def api_origin(self, region=None):
        return REGIONS[region or self.region][0].rsplit("/", 1)[0]

    def sign_out(self):
        """Forget the tokens here and in every window (the file goes). After another window's refresh that holds the
        file's lock (else that refresh could write its tokens back just after); one that takes longer sees the file
        gone after its answer and keeps nothing."""
        with self._lock, locks.exclusive(self.path + ".lock"):
            self._forget()

    def _drop(self, token):
        """A refused `token`: sign out, unless another window has renewed or signed in since (its tokens are used)."""
        with self._lock, locks.exclusive(self.path + ".lock"):
            self._sync()
            if self._data.get("access_token") == token:
                self._forget()

    # ---------------------------------------------------------------- sign-in

    def sign_in(self, email, password, region="global"):
        email = (email or "").strip()
        if not email or not password:
            raise CloudError(tr(WRONG_LOGIN) % tr("enter your email and password"))
        data = self._token(region, email, {"grant_type": "password", "username": email,
                                           "password": password_hash(email, password), "scope": "profile openid"})
        with self._lock:
            self._save({**data, "since": time.time()})

    def send_code(self, email, region="global"):
        email = (email or "").strip()
        if not email:
            raise CloudError(tr(WRONG_LOGIN) % tr("enter your email"))
        self._call(region, "POST", "/common/accounts/sendVerificationCode", {"account": email, "action": "oauth"})

    def sign_in_code(self, email, code, region="global"):
        email, code = (email or "").strip(), (code or "").strip()
        if not email or not code:
            raise CloudError(tr(WRONG_LOGIN) % tr("enter your email and the code"))
        data = self._token(region, email, {"grant_type": "urn:ietf:params:oauth:grant-type:email", "email": email,
                                           "code": code, "scope": "profile openid"})
        with self._lock:
            self._save({**data, "since": time.time()})

    def _token(self, region, email, form):
        """The account data a token answer gives (not saved). Unreachable when Snapmaker didn't really answer (no
        network, rate limit, a server error or a redirect): only a clear refusal is a CloudError."""
        if region not in REGIONS:
            raise CloudError(tr(WRONG_LOGIN) % region)
        base, client = REGIONS[region]
        req = urllib.request.Request(base + "/oauth2/token", data=urllib.parse.urlencode(form).encode("ascii"),
                                     method="POST", headers={
                                         "Authorization": "Basic " + base64.b64encode(client.encode()).decode(),
                                         "Content-Type": "application/x-www-form-urlencoded",
                                         "Accept": "application/json"})
        status, answer = self._send(req)
        data = answer.get("data") if isinstance(answer, dict) else None
        code = answer.get("code") if isinstance(answer, dict) else None
        if status == 429 or code == 429:   # as _call: a busy or failing server inside a 200 is no refusal (no sign-out)
            raise Unreachable(tr(BUSY))
        if type(code) is int and 500 <= code < 600:   # an HTTP-style server error (Snapmaker's own codes are 5 digits)
            raise Unreachable(tr(NO_ANSWER) % ("code %d" % code))
        if status not in (200, 400, 401, 403) or (status == 200 and not answer):
            raise Unreachable(tr(NO_ANSWER) % ("HTTP %d" % status))
        refresh = data.get("refresh_token") if isinstance(data, dict) else None
        if form["grant_type"] == "refresh_token" and not refresh:
            refresh = form["refresh_token"]   # RFC 6749 6: a refresh answer may keep the old one
        if status != 200 or answer.get("code") not in (200, None) or not isinstance(data, dict) \
                or not isinstance(data.get("access_token"), str) or not data["access_token"] or not isinstance(refresh, str):
            raise CloudError(tr(WRONG_LOGIN) % _reason(answer, status))
        expires = data.get("expires_in")
        return {"region": region, "email": email, "access_token": data["access_token"], "refresh_token": refresh,
                "expires_at": self._clock() + (expires if type(expires) in (int, float) and expires > 0 else 3600)}

    def _refresh(self, stale):
        """New tokens from the refresh token, unless another thread or window already replaced `stale`. One window at a
        time (the file's lock): the others then use its tokens. Signs out when refused; never writes the tokens back
        over another window's sign-out or sign-in meanwhile."""
        asked = time.monotonic()
        with self._lock, locks.exclusive(self.path + ".lock", wait=REFRESH_WAIT) as got:
            if not got and time.monotonic() - asked >= REFRESH_WAIT:   # never spend a refresh token beside another
                raise Unreachable(tr(BUSY))   # window's renewal; a folder that can't hold a lock file renews anyway
            self._sync()
            if not self._data:
                raise SignedOut(tr(SIGNED_OUT))
            if self._data["access_token"] != stale:
                return
            used = self._data["refresh_token"]
            try:
                data = self._token(self.region, self.email, {"grant_type": "refresh_token", "refresh_token": used})
            except Unreachable:
                raise
            except CloudError as e:
                self._sync()
                if self._data.get("access_token") == stale:
                    self._forget()
                if not self._data:
                    raise SignedOut(tr(SIGNED_OUT)) from e
                return   # another window renewed or signed in meanwhile: its tokens
            self._sync()
            if self._data.get("refresh_token") != used:   # signed out (or in) in another window meanwhile
                if not self._data:
                    raise SignedOut(tr(SIGNED_OUT))
                return
            self._write({**data, "since": self._data.get("since")})   # a renewal is the same sign-in

    # ---------------------------------------------------------------- account API

    def api(self, method, path, body=None, *, session=None):
        """`data` of an account API answer, signed in; a token near its end, or refused once, is refreshed first."""
        self._sync()
        data = self._data
        if not data or (session is not None and _session(data) != session):
            raise SignedOut(tr(SIGNED_OUT))
        if self._clock() >= data.get("expires_at", 0) - REFRESH_EARLY:
            self._refresh(data.get("access_token"))
        for attempt in (1, 2):
            data = self._data   # one snapshot: a sign-out meanwhile never sends this token to another region
            token = data.get("access_token")
            if not token or (session is not None and _session(data) != session):
                raise SignedOut(tr(SIGNED_OUT))
            try:
                answer = self._call(data.get("region", "global"), method, path, body, token)
            except SignedOut:
                if attempt == 2:
                    self._drop(token)   # not over a new sign-in or another window's refresh meanwhile
                    raise
                self._refresh(token)
                continue
            if session is not None:
                self._sync()
                if _session(self._data) != session:
                    raise SignedOut(tr(SIGNED_OUT))
            return answer

    def _call(self, region, method, path, body=None, token=None):
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(REGIONS[region][0] + path, method=method, headers=headers,
                                     data=None if body is None else json.dumps(body).encode("utf-8"))
        status, answer = self._send(req)
        code = answer.get("code") if isinstance(answer, dict) else None
        if status == 401 or code == 401:
            raise SignedOut(tr(SIGNED_OUT))
        if status == 429 or code == 429:
            raise Unreachable(tr(BUSY))
        if status >= 500 or 300 <= status < 400:
            raise Unreachable(tr(NO_ANSWER) % ("HTTP %d" % status))
        if status != 200 or code != 200:
            raise CloudError(tr(REFUSED) % _reason(answer, status))
        return answer.get("data")

    def _send(self, req, timeout=TIMEOUT):
        """(HTTP status, JSON answer or {}). Never logs the request: it carries the tokens."""
        self.used(req.full_url)
        try:
            with self._open(req, timeout=timeout) as r:
                status, body = r.status, r.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as e:
            status, body = e.code, e.read(65536)
            e.close()
        except urllib.error.URLError as e:
            if isinstance(e.reason, PermissionError):   # OrcaSlicer's network permission: not "no answer"
                raise e.reason from e
            raise Unreachable(tr(NO_ANSWER) % e.reason) from e
        except PermissionError:
            raise
        except (OSError, http.client.HTTPException) as e:   # HTTPException: a broken answer, not an OSError
            raise Unreachable(tr(NO_ANSWER) % (getattr(e, "reason", None) or repr(e))) from e
        if len(body) > MAX_ANSWER:
            raise Unreachable(tr(NO_ANSWER) % tr("too large"))
        try:
            answer = json.loads(body.decode("utf-8") or "{}")
        except ValueError:
            answer = {}
        return status, answer if isinstance(answer, dict) else {}

    # ---------------------------------------------------------------- devices

    def devices(self, *, session=None):
        """The account's printers: [{"id", "sn", "name", "model", "online"}]."""
        data = self.api("POST", "/user/device/list", {"name": None, "mac": None, "sn": None, "productName": None,
                                                     "productCode": None, "pageIndex": None, "pageRows": None}, session=session)
        rows = data if isinstance(data, list) else (data or {}).get("list") if isinstance(data, dict) else None
        out = []
        for d in rows or []:
            if not isinstance(d, dict) or not isinstance(d.get("sn"), str) or not d["sn"]:
                continue
            name = next((d[k] for k in ("name", "deviceName", "nickname") if isinstance(d.get(k), str) and d[k]), d["sn"])
            model = next((d[k] for k in ("productName", "deviceModel", "productCode")
                          if isinstance(d.get(k), str) and d[k]), "")
            out.append({"id": str(d.get("id") or d.get("deviceId") or ""), "sn": d["sn"], "name": name,
                        "model": model, "online": d.get("online") in (1, True, "1")})
        return out

    def mqtt_cert(self, *, session=None):
        """The account's broker login: {"endpoint", "port", "cert", "key", "client_id"} (PEM strings), and "topics":
        {"subscribe": [...], "publish": [...]} when the answer has its own topic map (cloudlink checks each one)."""
        d = self.api("GET", "/user/device/getMqttCert", session=session)
        if not isinstance(d, dict):
            raise CloudError(tr(REFUSED) % tr("no broker login"))
        pick = lambda *keys: next((d[k] for k in keys if isinstance(d.get(k), str) and d[k]), "")  # noqa: E731
        cert = {"endpoint": pick("endpoint", "ip"), "port": d.get("port") if type(d.get("port")) is int else 8883,
                "cert": pick("cert", "secretId"), "key": pick("key", "secretKey"), "client_id": pick("clientId", "clientid")}
        if not (cert["endpoint"] and cert["cert"] and cert["key"] and cert["client_id"]):
            raise CloudError(tr(REFUSED) % tr("incomplete broker login"))
        given = d.get("topics") if isinstance(d.get("topics"), dict) else {}
        listed = lambda v: [v] if isinstance(v, str) else [t for t in v if isinstance(t, str)] if isinstance(v, list) else []  # noqa: E731
        topics = {"subscribe": listed(given.get("subscribe", d.get("subscribeTopics"))),
                  "publish": listed(given.get("publish", d.get("publishTopics")))}
        if topics["subscribe"] or topics["publish"]:
            cert["topics"] = topics
        return cert

    def upload(self, device_id, local_path, name, cancelled=None, progress=None, *, session=None, check=None):
        """Single PUT. Keep all calls, including retries and cleanup, on the sign-in that started the upload."""
        if session is None:
            session = _session(self._data)
        body = {"fileName": name, "checkSum": file_sha256(local_path, cancelled),
                "contentType": "application/octet-stream"}
        if device_id:
            body["deviceId"] = device_id
        if check:
            check()
        target = self.api("POST", "/user/device/upload/create", body, session=session)
        if not isinstance(target, dict):
            raise CloudError(tr(REFUSED) % tr("no upload address"))
        upload_id = target.get("uploadId")
        try:
            if cancelled and cancelled():
                raise UploadCancelled()
            if check:
                check()
            url = target.get("url")
            if target.get("uploadParts") or (not url and upload_id):
                raise CloudError(tr(MULTIPART))
            if not _storage_address(url) or str(target.get("method") or "PUT").upper() != "PUT":
                raise CloudError(tr(REFUSED) % tr("no upload address"))
            with open(local_path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                req = urllib.request.Request(url, data=_Cancellable(f, cancelled, progress, size, check), method="PUT",
                                             headers={"Content-Type": body["contentType"], "Content-Length": str(size),
                                                      "x-amz-checksum-sha256": body["checkSum"]})
                try:
                    status, _ = self._send(req, UPLOAD_TIMEOUT)
                except Unreachable:
                    # A storage transport's reason may contain the entire signed URL.
                    raise Unreachable(tr(NO_ANSWER) % "HTTPS PUT") from None
            if status not in (200, 201, 204):
                raise CloudError(tr(REFUSED) % ("upload HTTP %d" % status))
            if cancelled and cancelled():
                raise UploadCancelled()
            if check:
                check()
            if upload_id:
                body = {**body, "uploadId": upload_id}
            done = self.api("POST", "/user/device/upload/completed", body, session=session)
            url = done.get("url") if isinstance(done, dict) else None
            path = done.get("filePath") if isinstance(done, dict) else None
            if not _storage_address(url or path, allow_path=not url):
                raise CloudError(tr(REFUSED) % tr("no file address"))
            return url or path
        except BaseException:
            if upload_id:
                try:
                    self.api("POST", "/user/device/upload/cancel", {"uploadId": upload_id}, session=session)
                except (CloudError, OSError):
                    pass
            raise


def _session(data):
    return data.get("region"), data.get("email"), data.get("since")


def _storage_address(value, allow_path=False):
    """Only filePath may be a storage key for the printer to authorize. Absolute addresses require TLS."""
    if not isinstance(value, str) or not value.strip() or "\\" in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return False
    try:
        parts = urllib.parse.urlsplit(value)
        if allow_path and not parts.scheme and not parts.netloc:
            return bool(parts.path) and not value.lstrip().startswith("//")
        return (parts.scheme == "https" and bool(parts.hostname) and parts.username is None
                and parts.port != 0 and not any(c.isspace() for c in value))
    except ValueError:
        return False


class _Cancellable:
    """An upload body whose reads stop with UploadCancelled once cancelled() says so: a cancel ends the PUT between
    blocks, not after the whole file. progress(sent, size) after each block."""

    def __init__(self, f, cancelled, progress=None, size=0, check=None):
        self._check, self._next_check = check, 0
        self._f, self._cancelled, self._progress, self._size, self._sent = f, cancelled, progress, size, 0

    def read(self, n=-1):
        if self._cancelled and self._cancelled():
            raise UploadCancelled()
        # Recheck after opening the storage connection, then periodically during long transfers.
        if self._check and time.monotonic() >= self._next_check:
            self._check()
            self._next_check = time.monotonic() + 0.5
        block = self._f.read(n)
        if block and self._progress:
            self._sent += len(block)
            self._progress(self._sent, self._size)
        return block


def _reason(answer, status):
    msg = answer.get("msg") or answer.get("message") or answer.get("error_description") or answer.get("error") \
        if isinstance(answer, dict) else None
    return msg if isinstance(msg, str) and msg else "HTTP %d" % status


def _private(path, flags):
    """open()'s opener: a new file readable by this user only, never followed through a link."""
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
