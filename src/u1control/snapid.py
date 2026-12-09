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
MAX_ANSWER = 4 << 20

WRONG_LOGIN = "Snapmaker didn't accept the sign-in: %s"
SIGNED_OUT = "Signed out of Snapmaker: sign in again in Settings > Snapmaker Cloud."
BUSY = "Snapmaker Cloud is busy. Try again in a minute."
NO_ANSWER = "Snapmaker Cloud didn't answer (%s)."
REFUSED = "Snapmaker Cloud refused the request: %s"


class CloudError(PrinterError):
    pass


class SignedOut(CloudError):
    status = 401


class Unreachable(CloudError):
    """No answer, or busy (rate limit): the tokens are not at fault."""


def password_hash(email, password):
    """What Snapmaker's sign-in takes for a password (its web sign-in hashes the same way before sending)."""
    return hashlib.sha256(("%s$sm-nonce@%s" % (email, password)).encode("utf-8")).hexdigest()


def file_sha256(path):
    """base64 sha256 of a file, as S3's x-amz-checksum-sha256 and Snapmaker's upload answer want it."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode("ascii")


class Account:
    def __init__(self, path, opener=None, clock=time.time):
        self.path = path
        self._open = (opener or _NO_PROXY).open
        self._clock = clock
        self._lock = threading.RLock()   # one refresh, save or sign-out at a time; a refresh's waiters use its tokens
        self._stamp = self._file_stamp()
        self._data = self._load()
        self._origins = set()   # scheme://host it reached (plugin.remember_origins: asked for at the next load)

    # ---------------------------------------------------------------- storage

    def _load(self, keep=None):
        """The saved account, {} when signed out (no file, or one that isn't an account). keep: returned instead when
        the file is there but can't be read now."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}
        except OSError:
            return {} if keep is None else keep
        except ValueError:
            return {}
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k]
                                                  for k in ("access_token", "refresh_token", "email")):
            return {}
        data["region"] = data.get("region") if data.get("region") in REGIONS else "global"
        return data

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
        """Take up the file when another window changed it: signed out there (the file gone), signed in or refreshed."""
        with self._lock:
            stamp = self._file_stamp()
            if stamp is not False and stamp != self._stamp:
                self._stamp, self._data = stamp, self._load(keep=self._data)

    def _save(self, data, since=None):
        """Write `data` and use it. since: the refresh token `data` was renewed from; it is written only while the file
        still holds that one (else another window signed out, in or refreshed meanwhile: its state is taken up and
        False returned). Without the file's lock a renewal is used here only, never written."""
        with locks.exclusive(self.path + ".lock") as got:
            if since is not None:
                if not got:
                    self._data = data
                    return True
                self._sync()
                if self._data.get("refresh_token") != since:
                    return False
            self._write(data)
        return True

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
    def email(self):
        return self._data.get("email", "")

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

    def sign_out(self, token=None):
        """Forget the tokens here and in every window (the file goes). token: only while the file still holds that
        access token (a refusal of an old one never signs out a newer sign-in or another window's refresh)."""
        with self._lock, locks.exclusive(self.path + ".lock"):   # a sign-out never waits on a lock it can't get
            if token is not None:
                self._sync()
                if self._data.get("access_token") != token:
                    return False
            self._data = {}
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            self._stamp = None
            return True

    # ---------------------------------------------------------------- sign-in

    def sign_in(self, email, password, region="global"):
        email = (email or "").strip()
        if not email or not password:
            raise CloudError(tr(WRONG_LOGIN) % tr("enter your email and password"))
        data = self._token(region, email, {"grant_type": "password", "username": email,
                                           "password": password_hash(email, password), "scope": "profile openid"})
        with self._lock:
            self._save(data)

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
            self._save(data)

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
        """New tokens from the refresh token, unless another thread or window already replaced `stale`. Signs out when
        refused, unless another window renewed or signed in meanwhile (its tokens are used then)."""
        with self._lock:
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
                if self.sign_out(stale):
                    raise SignedOut(tr(SIGNED_OUT)) from e
                if not self._data:
                    raise SignedOut(tr(SIGNED_OUT)) from e
                return   # another window's tokens
            if not self._save(data, since=used) and not self._data:
                raise SignedOut(tr(SIGNED_OUT))

    # ---------------------------------------------------------------- account API

    def api(self, method, path, body=None):
        """`data` of an account API answer, signed in; a token near its end, or refused once, is refreshed first."""
        self._sync()
        if not self._data:
            raise SignedOut(tr(SIGNED_OUT))
        if self._clock() >= self._data.get("expires_at", 0) - REFRESH_EARLY:
            self._refresh(self._data.get("access_token"))
        for attempt in (1, 2):
            data = self._data   # one snapshot: a sign-out meanwhile never sends this token to another region
            token = data.get("access_token")
            if not token:
                raise SignedOut(tr(SIGNED_OUT))
            try:
                return self._call(data.get("region", "global"), method, path, body, token)
            except SignedOut:
                if attempt == 2:
                    self.sign_out(token)   # not over a new sign-in or another window's refresh meanwhile
                    raise
                self._refresh(token)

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
            raise Unreachable(tr(NO_ANSWER) % "too large")
        try:
            answer = json.loads(body.decode("utf-8") or "{}")
        except ValueError:
            answer = {}
        return status, answer if isinstance(answer, dict) else {}

    # ---------------------------------------------------------------- devices

    def devices(self):
        """The account's printers: [{"id", "sn", "name", "model", "online"}]."""
        data = self.api("POST", "/user/device/list", {"name": None, "mac": None, "sn": None, "productName": None,
                                                     "productCode": None, "pageIndex": None, "pageRows": None})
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

    def mqtt_cert(self):
        """The account's broker login: {"endpoint", "port", "cert", "key", "client_id"} (PEM strings)."""
        d = self.api("GET", "/user/device/getMqttCert")
        if not isinstance(d, dict):
            raise CloudError(tr(REFUSED) % "no broker login")
        pick = lambda *keys: next((d[k] for k in keys if isinstance(d.get(k), str) and d[k]), "")  # noqa: E731
        cert = {"endpoint": pick("endpoint", "ip"), "port": d.get("port") if type(d.get("port")) is int else 8883,
                "cert": pick("cert", "secretId"), "key": pick("key", "secretKey"), "client_id": pick("clientId", "clientid")}
        if not (cert["endpoint"] and cert["cert"] and cert["key"] and cert["client_id"]):
            raise CloudError(tr(REFUSED) % "incomplete broker login")
        return cert

    def upload(self, device_id, local_path, name, cancelled=None):
        """Put a file in the account's cloud storage for a printer -> the URL the printer downloads it from.
        ponytail: one PUT per file (S3 takes up to 5 GB that way); Snapmaker Orca's 5 MiB parts only add retries."""
        body = {"fileName": name, "checkSum": file_sha256(local_path), "contentType": "application/octet-stream"}
        if device_id:
            body["deviceId"] = device_id
        target = self.api("POST", "/user/device/upload/create", body)
        if not isinstance(target, dict) or not isinstance(target.get("url"), str) or \
                not target["url"].startswith("https://"):
            raise CloudError(tr(REFUSED) % "no upload address")
        size = os.path.getsize(local_path)
        try:
            with open(local_path, "rb") as f:
                req = urllib.request.Request(target["url"], data=_Cancellable(f, cancelled), method=str(target.get("method") or "PUT").upper(),
                                             headers={"Content-Type": "application/octet-stream",
                                                      "Content-Length": str(size),
                                                      "x-amz-checksum-sha256": body["checkSum"]})
                if cancelled and cancelled():
                    raise UploadCancelled()
                status, _ = self._send(req, UPLOAD_TIMEOUT)
            if status not in (200, 201, 204):
                raise CloudError(tr(REFUSED) % ("upload HTTP %d" % status))
            if cancelled and cancelled():
                raise UploadCancelled()
            done = self.api("POST", "/user/device/upload/completed", {**body, **({"uploadId": target["uploadId"]}
                                                                                   if target.get("uploadId") else {})})
        except BaseException:
            if target.get("uploadId"):
                try:
                    self.api("POST", "/user/device/upload/cancel", {"uploadId": target["uploadId"]})
                except (CloudError, OSError):
                    pass
            raise
        url = (done or {}).get("url") or (done or {}).get("filePath") if isinstance(done, dict) else None
        if not isinstance(url, str) or not url:
            raise CloudError(tr(REFUSED) % "no file address")
        return url


class _Cancellable:
    """An upload body whose reads stop with UploadCancelled once cancelled() says so: a cancel ends the PUT between
    blocks, not after the whole file."""

    def __init__(self, f, cancelled):
        self._f, self._cancelled = f, cancelled

    def read(self, n=-1):
        if self._cancelled and self._cancelled():
            raise UploadCancelled()
        return self._f.read(n)


def _reason(answer, status):
    msg = answer.get("msg") or answer.get("message") or answer.get("error_description") or answer.get("error") \
        if isinstance(answer, dict) else None
    return msg if isinstance(msg, str) and msg else "HTTP %d" % status


def _private(path, flags):
    """open()'s opener: a new file readable by this user only, never followed through a link."""
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
