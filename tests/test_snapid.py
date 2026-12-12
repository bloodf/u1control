"""Snapmaker account sign-in and account API (snapid.py) against recorded answers: no request reaches Snapmaker.

The fake opener plays Snapmaker's server: it records each request and answers from a script, shaped as the
sign-in server and the account API answer ({code, msg, data}; HTTP errors as urllib raises them)."""

import base64
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import snapid  # noqa: E402

PASSWORD = "hunter2-very-secret"
ACCESS, REFRESH = "eyJaccess.token.one", "refresh-token-one"


class Answer(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode() if not isinstance(body, bytes) else body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeServer:
    """opener.open(req, timeout) -> scripted answers per path; requests kept (with their bodies) for checks."""

    def __init__(self):
        self.requests, self.routes = [], {}

    def on(self, path, *answers):
        self.routes.setdefault(path, []).extend(answers)

    def open(self, req, timeout=None):
        data = req.data
        if hasattr(data, "read"):
            data = data.read()
        path = urllib.parse.urlsplit(req.full_url).path
        self.requests.append({"url": req.full_url, "path": path, "method": req.get_method(),
                              "headers": {k.lower(): v for k, v in req.header_items()}, "body": data or b""})
        queue = self.routes.get(path) or self.routes.get(req.full_url)
        if not queue:
            raise urllib.error.URLError(ConnectionRefusedError("no route %s" % path))
        status, body = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(status, BaseException):
            raise status
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))
        return Answer(status, body)

    def form(self, i):
        return dict(urllib.parse.parse_qsl(self.requests[i]["body"].decode()))

    def json(self, i):
        return json.loads(self.requests[i]["body"].decode())


def token_answer(access=ACCESS, refresh=REFRESH, expires=7200):
    return 200, {"code": 200, "msg": "ok", "data": {"access_token": access, "refresh_token": refresh,
                                                   "token_type": "Bearer", "expires_in": expires}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "data", "snapmaker_account.json")
        self.server, self.now = FakeServer(), [1000.0]
        self.account = self.make()

    def make(self):
        return snapid.Account(self.path, opener=self.server, clock=lambda: self.now[0])

    def signed_in(self):
        self.server.on("/api/oauth2/token", token_answer())
        self.account.sign_in("me@example.com", PASSWORD)
        self.server.requests.clear()
        self.server.routes.clear()


class SignIn(Base):
    def test_password_is_sent_only_as_snapmakers_hash(self):
        self.server.on("/api/oauth2/token", token_answer())
        self.account.sign_in(" me@example.com ", PASSWORD)
        req = self.server.requests[0]
        self.assertEqual(req["url"], "https://id.snapmaker.com/api/oauth2/token")
        self.assertEqual(req["headers"]["authorization"], "Basic " + base64.b64encode(b"mall-app:123456").decode())
        form = self.server.form(0)
        self.assertEqual(form["grant_type"], "password")
        self.assertEqual(form["username"], "me@example.com")
        self.assertEqual(form["password"], hashlib.sha256(("me@example.com$sm-nonce@" + PASSWORD).encode()).hexdigest())
        self.assertNotIn(PASSWORD.encode(), req["body"])
        self.assertTrue(self.account.signed_in)
        self.assertEqual(self.account.email, "me@example.com")

    def test_tokens_are_kept_for_this_user_only_and_never_the_password(self):
        self.signed_in()
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        if os.name == "posix":
            self.assertEqual(mode, 0o600)
        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(REFRESH, text)
        self.assertNotIn(PASSWORD, text)
        self.assertNotIn(snapid.password_hash("me@example.com", PASSWORD), text)
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.path)) if f.endswith(".tmp")], [])
        again = self.make()   # the next OrcaSlicer start
        self.assertTrue(again.signed_in)
        self.assertEqual(again.email, "me@example.com")

    def test_wrong_password_says_snapmakers_reason_and_keeps_nothing(self):
        self.server.on("/api/oauth2/token", (400, {"code": 400, "msg": "Incorrect account or password"}))
        with self.assertRaises(snapid.CloudError) as e:
            self.account.sign_in("me@example.com", "wrong")
        self.assertIn("Incorrect account or password", str(e.exception))
        self.assertFalse(self.account.signed_in)
        self.assertFalse(os.path.exists(self.path))

    def test_a_code_answer_200_with_an_error_code_is_refused(self):
        self.server.on("/api/oauth2/token", (200, {"code": 10003, "msg": "captcha required"}))
        with self.assertRaises(snapid.CloudError) as e:
            self.account.sign_in("me@example.com", PASSWORD)
        self.assertIn("captcha required", str(e.exception))
        self.assertFalse(self.account.signed_in)

    def test_too_many_attempts_is_busy_not_wrong(self):
        self.server.on("/api/oauth2/token", (429, {"error": "too_many_requests"}))
        with self.assertRaises(snapid.Unreachable) as e:
            self.account.sign_in("me@example.com", PASSWORD)
        self.assertIn("busy", str(e.exception))

    def test_no_network_is_said(self):
        self.server.on("/api/oauth2/token", (urllib.error.URLError(OSError("no route to host")), None))
        with self.assertRaises(snapid.Unreachable):
            self.account.sign_in("me@example.com", PASSWORD)

    def test_empty_fields_never_reach_snapmaker(self):
        for email, pw in (("", PASSWORD), ("me@example.com", ""), ("  ", "x")):
            with self.assertRaises(snapid.CloudError):
                self.account.sign_in(email, pw)
        self.assertEqual(self.server.requests, [])

    def test_email_code_sign_in(self):
        self.server.on("/api/common/accounts/sendVerificationCode", (200, {"code": 200, "data": None}))
        self.server.on("/api/oauth2/token", token_answer())
        self.account.send_code("me@example.com")
        self.assertEqual(self.server.json(0), {"account": "me@example.com", "action": "oauth"})
        self.assertNotIn("authorization", self.server.requests[0]["headers"])
        self.account.sign_in_code("me@example.com", " 123456 ")
        form = self.server.form(1)
        self.assertEqual((form["grant_type"], form["email"], form["code"]),
                         ("urn:ietf:params:oauth:grant-type:email", "me@example.com", "123456"))
        self.assertTrue(self.account.signed_in)

    def test_china_uses_its_own_server_and_client(self):
        self.server.on("/api/oauth2/token", token_answer())
        self.account.sign_in("me@example.com", PASSWORD, "cn")
        req = self.server.requests[0]
        self.assertTrue(req["url"].startswith("https://api.snapmaker.cn/api/"))
        self.assertEqual(req["headers"]["authorization"], "Basic " + base64.b64encode(b"app-cn:123456").decode())
        self.assertEqual(self.make().region, "cn")

    def test_sign_out_forgets_the_tokens(self):
        self.signed_in()
        self.account.sign_out()
        self.assertFalse(self.account.signed_in)
        self.assertFalse(os.path.exists(self.path))
        self.account.sign_out()   # twice is fine

    def test_a_damaged_file_is_signed_out(self):
        os.makedirs(os.path.dirname(self.path))
        for text in ("{", "[]", json.dumps({"access_token": "a"})):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertFalse(self.make().signed_in)


class Refresh(Base):
    def setUp(self):
        super().setUp()
        self.signed_in()

    def test_api_sends_the_bearer_token(self):
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        self.account.devices()
        self.assertEqual(self.server.requests[0]["headers"]["authorization"], "Bearer " + ACCESS)

    def test_a_token_near_its_end_is_refreshed_first(self):
        self.now[0] += 7200 - 60
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.two", "refresh-two"))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        self.account.devices()
        self.assertEqual(self.server.form(0), {"grant_type": "refresh_token", "refresh_token": REFRESH})
        self.assertEqual(self.server.requests[1]["headers"]["authorization"], "Bearer eyJaccess.two")
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("refresh-two", f.read())

    def test_a_refused_token_is_refreshed_once_and_the_call_retried(self):
        self.server.on("/api/user/device/list", (401, {"code": 401, "msg": "expired"}), (200, {"code": 200, "data": []}))
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.two", "refresh-two"))
        self.assertEqual(self.account.devices(), [])
        self.assertEqual([r["path"] for r in self.server.requests],
                         ["/api/user/device/list", "/api/oauth2/token", "/api/user/device/list"])

    def test_a_refused_refresh_signs_out(self):
        self.server.on("/api/user/device/list", (401, {"code": 401}))
        self.server.on("/api/oauth2/token", (400, {"error": "invalid_grant"}))
        with self.assertRaises(snapid.SignedOut) as e:
            self.account.devices()
        self.assertIn("sign in again", str(e.exception))
        self.assertFalse(self.account.signed_in)
        self.assertFalse(os.path.exists(self.path))

    def test_no_network_during_refresh_keeps_the_sign_in(self):
        self.now[0] += 7200
        self.server.on("/api/oauth2/token", (urllib.error.URLError(OSError("offline")), None))
        with self.assertRaises(snapid.Unreachable):
            self.account.devices()
        self.assertTrue(self.account.signed_in)
        self.assertTrue(os.path.exists(self.path))

    def test_a_server_error_during_refresh_keeps_the_sign_in(self):
        self.now[0] += 7200
        for answer in ((502, {"message": "Bad Gateway"}), (302, {}), (200, b"<html>maintenance</html>")):
            self.server.routes.clear()
            self.server.on("/api/oauth2/token", answer)
            with self.assertRaises(snapid.Unreachable):
                self.account.devices()
            self.assertTrue(self.account.signed_in, answer)

    def test_a_refresh_answer_without_a_new_refresh_token_keeps_the_old_one(self):
        self.now[0] += 7200
        self.server.on("/api/oauth2/token", (200, {"code": 200, "data": {"access_token": "eyJaccess.two", "expires_in": 3600}}))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        self.account.devices()
        self.assertTrue(self.account.signed_in)
        with open(self.path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual((saved["access_token"], saved["refresh_token"]), ("eyJaccess.two", REFRESH))

    def test_a_late_refresh_of_an_old_token_never_touches_a_new_sign_in(self):
        old = self.account._data["access_token"]
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.B", "refresh-B"))
        self.account.sign_in("b@example.com", PASSWORD)
        self.server.requests.clear()
        self.account._refresh(old)   # the refresh that was waiting for the old token
        self.assertEqual(self.server.requests, [])
        self.assertEqual(self.account.email, "b@example.com")

    def test_a_server_error_on_the_api_is_no_answer(self):
        self.server.on("/api/user/device/list", (503, {}))
        with self.assertRaises(snapid.Unreachable):
            self.account.devices()
        self.assertTrue(self.account.signed_in)

    def test_rate_limited_api_is_busy(self):
        self.server.on("/api/user/device/list", (429, {}))
        with self.assertRaises(snapid.Unreachable):
            self.account.devices()
        self.assertTrue(self.account.signed_in)

    def test_signed_out_calls_never_reach_snapmaker(self):
        self.account.sign_out()
        with self.assertRaises(snapid.SignedOut):
            self.account.devices()
        self.assertEqual(self.server.requests, [])

    def test_where_it_went_is_remembered_for_the_next_load(self):
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        self.account.devices()
        self.assertEqual(self.account.origins, ["https://id.snapmaker.com"])


class Devices(Base):
    def setUp(self):
        super().setUp()
        self.signed_in()

    def test_printers_of_the_account(self):
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": [
            {"id": 42, "sn": "U1SN0001", "name": "Workshop", "productCode": "U1", "online": 1},
            {"deviceId": "7", "sn": "U1SN0002", "deviceModel": "Snapmaker U1", "online": 0},
            {"name": "no serial"}, "junk"]}))
        self.assertEqual(self.account.devices(), [
            {"id": "42", "sn": "U1SN0001", "name": "Workshop", "model": "U1", "online": True},
            {"id": "7", "sn": "U1SN0002", "name": "U1SN0002", "model": "Snapmaker U1", "online": False}])

    def test_broker_login(self):
        self.server.on("/api/user/device/getMqttCert", (200, {"code": 200, "data": {
            "endpoint": "abc123-ats.iot.us-east-1.amazonaws.com", "port": 8883, "cert": "CERT", "key": "KEY",
            "clientid": "user-77"}}))
        self.assertEqual(self.account.mqtt_cert(), {"endpoint": "abc123-ats.iot.us-east-1.amazonaws.com", "port": 8883,
                                                    "cert": "CERT", "key": "KEY", "client_id": "user-77"})
        self.assertEqual(self.server.requests[0]["method"], "GET")

    def test_an_incomplete_broker_login_is_refused(self):
        self.server.on("/api/user/device/getMqttCert", (200, {"code": 200, "data": {"endpoint": "x", "cert": "C"}}))
        with self.assertRaises(snapid.CloudError):
            self.account.mqtt_cert()


class Upload(Base):
    def setUp(self):
        super().setUp()
        self.signed_in()
        self.file = os.path.join(os.path.dirname(self.path), "part.gcode")
        with open(self.file, "wb") as f:
            f.write(b"G28\n" * 1000)
        self.sum = base64.b64encode(hashlib.sha256(b"G28\n" * 1000).digest()).decode()
        self.put = "https://bucket.s3.amazonaws.com/u/part.gcode?X-Amz-Signature=abc"

    def test_upload_create_put_completed(self):
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {"url": self.put, "method": "PUT"}}))
        self.server.on("/u/part.gcode", (200, b""))
        self.server.on("/api/user/device/upload/completed", (200, {"code": 200, "data": {
            "url": "https://files.snapmaker.com/u/1234_part.gcode"}}))
        url = self.account.upload("42", self.file, "part.gcode")
        self.assertEqual(url, "https://files.snapmaker.com/u/1234_part.gcode")
        create, put, done = self.server.requests
        self.assertEqual(self.server.json(0), {"fileName": "part.gcode", "checkSum": self.sum,
                                               "contentType": "application/octet-stream", "deviceId": "42"})
        self.assertEqual((put["method"], put["headers"]["x-amz-checksum-sha256"], put["body"]),
                         ("PUT", self.sum, b"G28\n" * 1000))
        self.assertNotIn("authorization", put["headers"])   # the account token never goes to the storage host
        self.assertEqual(self.server.json(2)["checkSum"], self.sum)
        self.assertIn("https://bucket.s3.amazonaws.com", self.account.origins)

    def test_a_failed_put_cancels_a_multipart_upload(self):
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {
            "url": self.put, "method": "PUT", "uploadId": "up-1"}}))
        self.server.on("/u/part.gcode", (403, {"error": "SignatureDoesNotMatch"}))
        self.server.on("/api/user/device/upload/cancel", (200, {"code": 200}))
        with self.assertRaises(snapid.CloudError):
            self.account.upload("42", self.file, "part.gcode")
        self.assertEqual(self.server.requests[-1]["path"], "/api/user/device/upload/cancel")
        self.assertEqual(self.server.json(-1), {"uploadId": "up-1"})

    def test_an_insecure_upload_address_is_refused(self):
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {"url": "http://evil/x"}}))
        with self.assertRaises(snapid.CloudError):
            self.account.upload("42", self.file, "part.gcode")
        self.assertEqual(len(self.server.requests), 1)


if __name__ == "__main__":
    unittest.main()
