"""Fable review, the Snapmaker Cloud items (U1-002, U1-006, U1-019, U1-051, U1-053, U1-054, U1-055, U1-088, U1-089):
a fetch is only done when the U1 says so or the file changed; the U1's own fetch outcome ends the wait; the chip and
the broker's failures say what the user can act on, in their language. Fakes only: no Snapmaker Cloud, no printer."""

import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import cloudlink  # noqa: E402
import fakes  # noqa: E402
import i18n_text  # noqa: E402
import mqtt  # noqa: E402
import snapcloud  # noqa: E402
import snapid  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from test_cloudlink import SN, FakeAccount  # noqa: E402
from test_snapid import Base as AccountBase  # noqa: E402


class FakeU1:
    """The U1 over the cloud: `statuses` for get_status (the last one stays), `meta` (a function of the reads) for
    the file's metadata, and `news`: the fetch notification the U1 sends once the pull is asked for."""

    def __init__(self, statuses, meta, news=None):
        self.statuses, self.meta, self.news, self.sn = list(statuses), meta, news, SN
        self.reads, self.calls, self._news = 0, [], None
        self.account = FakeAccount({})
        self.identity = self.account.identity
        self.transfer = threading.Lock()

    def _check_account(self):
        pass   # this fixture models one stable login

    def take_pull_news(self):
        news, self._news = self._news, None
        return news

    def call(self, method, params=None, timeout=None):
        self.calls.append(method)
        if method == "server.files.pull":
            self._news = self.news
            return {"state": "success"}
        if method == "server.files.get_status":
            self.reads += 1
            return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if method == "server.files.metadata":
            meta = self.meta(self)
            if meta is None:
                raise PrinterError("404: no such file")
            return meta
        return {}


class Clock:
    """cloudlink's clock and sleep, without waiting."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "benchy.gcode")
        with open(self.path, "wb") as f:
            f.write(b"G28\n")   # 4 bytes
        self.clock = Clock()
        for patcher in (mock.patch.object(cloudlink, "_clock", self.clock),
                        mock.patch.object(cloudlink.time, "sleep", self.clock.sleep)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def upload(self, u1):
        return cloudlink.Cloud(u1, "42").upload(self.path, "benchy.gcode")

    def test_downloading_then_idle_with_the_old_file_unchanged_fails(self):   # U1-002
        old = {"size": 4242, "modified": 1.0}
        u1 = FakeU1([{"state": "downloading"}, {"state": "idle"}], lambda u: old)
        with self.assertRaises(PrinterError) as e:
            self.upload(u1)
        self.assertIn("couldn't fetch", str(e.exception))
        self.assertNotIn("printer.print.start", u1.calls)
        self.assertLess(self.clock.now, 60, "gave up after the short idle grace, not the 15 minute timeout")

    def test_downloading_then_idle_with_the_file_rewritten_is_done(self):
        u1 = FakeU1([{"state": "downloading"}, {"state": "idle"}],
                    lambda u: {"size": 4, "modified": 2.0 if u.reads >= 2 else 1.0})
        self.assertEqual(self.upload(u1)["item"]["path"], "1234_benchy.gcode")

    def test_the_u1s_failure_notice_ends_the_wait_with_its_words(self):   # U1-006
        u1 = FakeU1([{"state": "idle"}], lambda u: None,
                    news={"state": "check_error", "message": "checksum error", "path": "1234_benchy.gcode"})
        with self.assertRaises(PrinterError) as e:
            self.upload(u1)
        self.assertIn("checksum error", str(e.exception))
        self.assertLessEqual(u1.reads, 1, "within one poll")

    def test_the_u1s_ready_notice_is_done(self):
        u1 = FakeU1([{"state": "downloading"}], lambda u: {"size": 4, "modified": 1.0},
                    news={"state": "ready", "path": "1234_benchy.gcode"})
        self.assertEqual(self.upload(u1)["item"]["path"], "1234_benchy.gcode")

    def test_ready_cannot_authorize_the_wrong_size_or_an_empty_metadata_response(self):
        for meta in ({"size": 40, "modified": 1}, {}, {"size": True}):
            with self.subTest(meta=meta):
                u1 = FakeU1([{"state": "idle"}], lambda u, meta=meta: meta,
                            news={"state": "ready", "path": "1234_benchy.gcode"})
                with self.assertRaises(PrinterError):
                    self.upload(u1)

    def test_a_pathless_ready_does_not_identify_an_unchanged_file(self):
        u1 = FakeU1([{"state": "idle"}], lambda u: {"size": 4, "modified": 1}, news={"state": "ready"})
        with self.assertRaises(PrinterError):
            self.upload(u1)

    def test_lost_contact_during_the_first_read_is_not_proof_the_file_was_absent(self):
        def meta(u):
            if not u.reads:
                raise cloudlink.CloudOffline("offline")
            return {"size": 4, "modified": 1}

        u1 = FakeU1([{"state": "idle"}], meta)
        with self.assertRaises(cloudlink.CloudOffline):
            self.upload(u1)
        self.assertNotIn("server.files.pull", u1.calls)

    def test_a_second_client_cannot_steal_a_pull_or_cancel_it(self):
        u1 = FakeU1([{"state": "idle"}], lambda u: {"size": 4, "modified": u.reads})
        second = cloudlink.Cloud(u1, "42")
        call = u1.call

        def overlap(method, params=None, timeout=None):
            if method == "server.files.get_status":
                u1.call = call
                with self.assertRaisesRegex(PrinterError, "transfer"):
                    second.upload(self.path, "second.gcode")
                self.assertEqual(u1.account.uploads, [("42", "benchy.gcode")])
            return call(method, params, timeout)

        u1.call = overlap
        self.upload(u1)
        self.assertEqual(u1.calls.count("server.files.pull"), 1)
        self.assertNotIn("server.files.cancel_pull", u1.calls)
        second.upload(self.path, "second.gcode")
        self.assertEqual(u1.calls.count("server.files.pull"), 2)

    def test_cancelling_during_the_initial_file_check_never_starts_a_pull(self):
        u1 = FakeU1([{"state": "idle"}], lambda u: {"size": 4, "modified": u.reads})
        with self.assertRaises(cloudlink.UploadCancelled):
            cloudlink.Cloud(u1, "42").upload(self.path, "benchy.gcode",
                                            cancelled=lambda: "server.files.metadata" in u1.calls)
        self.assertNotIn("server.files.pull", u1.calls)

    def test_a_replaced_upload_does_not_start_after_the_printer_check(self):
        for changed in ({"modified": 3}, {"size": 30}, {"uuid": "replacement"}, {"sha256": "other"}, None):
            with self.subTest(changed=changed):
                meta = {"size": 4, "modified": 2, "uuid": "id", "sha256": "digest"}
                u1 = FakeU1([{"state": "idle"}], lambda u, meta=meta: meta if u.reads else None)
                cloud = cloudlink.Cloud(u1, "42")
                cloud.upload(self.path, "benchy.gcode")
                u1.meta = lambda u, m=meta, v=changed: None if v is None else {**m, **v}
                with self.assertRaises(PrinterError):
                    cloud.print_start("benchy.gcode")
                self.assertNotIn("printer.print.start", u1.calls)

    def test_cancel_during_the_final_upload_check_still_prevents_start(self):
        u1 = FakeU1([{"state": "idle"}], lambda u: {"size": 4, "modified": u.reads})
        cloud = cloudlink.Cloud(u1, "42")
        cancelled = False
        cloud.upload(self.path, "benchy.gcode", cancelled=lambda: cancelled)

        def check(u):
            nonlocal cancelled
            cancelled = True
            return {"size": 4, "modified": u.reads}

        u1.meta = check
        with self.assertRaises(cloudlink.UploadCancelled):
            cloud.print_start("benchy.gcode")
        self.assertNotIn("printer.print.start", u1.calls)

    def test_the_upload_receipt_path_checks_cancellation_and_file_identity(self):
        for action in ("cancel", "replace", "unchanged"):
            with self.subTest(action=action):
                u1 = FakeU1([{"state": "idle"}], lambda u: {"size": 4, "modified": u.reads, "uuid": "a"})
                cloud = cloudlink.Cloud(u1, "42")
                abort = False
                saved = cloud.upload(self.path, "benchy.gcode", cancelled=lambda: abort)["item"]["path"]
                self.assertEqual(saved, "1234_benchy.gcode")
                abort = action == "cancel"
                if action == "replace":
                    u1.meta = lambda u: {"size": 4, "modified": u.reads, "uuid": "b"}
                if action == "unchanged":
                    with mock.patch.object(cloud, "ws_call", wraps=cloud.ws_call) as call:
                        cloud.print_start(saved)
                        call.assert_called_with("printer.print.start", {"filename": saved})
                    self.assertEqual(u1.calls.count("server.files.metadata"), 3)
                else:
                    with self.assertRaises(cloudlink.UploadCancelled if abort else PrinterError):
                        cloud.print_start(saved)
                    self.assertNotIn("printer.print.start", u1.calls)

    def test_a_stable_upload_and_an_unrelated_file_can_still_start(self):
        u1 = FakeU1([{"state": "idle"}], lambda u: {"size": 4, "modified": u.reads})
        cloud = cloudlink.Cloud(u1, "42")
        cloud.upload(self.path, "benchy.gcode")
        cloud.print_start("benchy.gcode")
        cloud.print_start("other.gcode")
        self.assertEqual(u1.calls.count("printer.print.start"), 2)

    def test_without_notices_an_idle_u1_is_given_up_on_soon(self):   # U1-006 fallback
        u1 = FakeU1([{"state": "idle"}], lambda u: None)
        with self.assertRaises(PrinterError) as e:
            self.upload(u1)
        self.assertNotIn("timeout", str(e.exception))
        self.assertLessEqual(self.clock.now, cloudlink.PULL_IDLE_GRACE + cloudlink.PULL_POLL)

    def test_addresses_are_trimmed_from_the_u1s_words(self):   # U1-089 (3)
        u1 = FakeU1([{"state": "idle"}], lambda u: None,
                    news={"state": "error", "message": "invalid URL: https://s3.example/u/x?X-Amz-Signature=abc"})
        with self.assertRaises(PrinterError) as e:
            self.upload(u1)
        self.assertNotIn("s3.example", str(e.exception))
        self.assertNotIn("Signature", str(e.exception))
        self.assertIn("invalid URL", str(e.exception))

    def test_a_refused_pull_has_no_address_either(self):
        u1 = FakeU1([{"state": "idle"}], lambda u: None)
        u1.call = lambda method, params=None, timeout=None: (
            {"state": "error", "message": "Invalid URL: https://s3.example/u/x?sig=1"} if method == "server.files.pull"
            else None)
        with self.assertRaises(PrinterError) as e:
            self.upload(u1)
        self.assertNotIn("s3.example", str(e.exception))

    def test_upload_progress_is_reported_during_the_put(self):   # U1-055
        seen = []

        def upload(device_id, path, name, cancelled=None, progress=None, *, session=None, check=None):
            progress(2, 4)
            return "https://files.example.com/u/1234_benchy.gcode"
        u1 = FakeU1([{"state": "idle"}], lambda u: None, news={"state": "ready", "path": "1234_benchy.gcode"})
        u1.meta = lambda u: {"size": 4, "modified": 1.0}
        u1.account.upload = upload
        cloudlink.Cloud(u1, "42").upload(self.path, "benchy.gcode", progress=lambda a, b: seen.append((a, b)))
        self.assertEqual(seen, [(2, 4), (4, 4)])


class LinkNoticeTests(unittest.TestCase):
    def setUp(self):
        self.link = cloudlink.Link(FakeAccount({}), SN, "")

    def notify(self, params, topic=SN + "/notification"):
        self.link._on_message(topic, json.dumps({"jsonrpc": "2.0", "method": "notify_file_pull_progress",
                                                 "params": params}).encode())

    def test_the_fetch_outcome_is_kept_until_taken(self):
        self.notify([{"state": "downloading", "percent": 40, "path": "a.gcode"}])
        self.assertIsNone(self.link.take_pull_news(), "progress is not an outcome")
        self.notify([{"state": "timeout", "message": "Timeout to download file", "path": "a.gcode"}])
        self.assertEqual(self.link.take_pull_news()["state"], "timeout")
        self.assertIsNone(self.link.take_pull_news())

    def test_a_non_json_message_is_logged_without_its_topic(self):   # U1-089 (4): the topic carries the serial
        with self.assertLogs(cloudlink.log, "DEBUG") as logs:
            self.link._on_message(SN + "/status", b"\xff not json")
        self.assertNotIn(SN, "\n".join(logs.output))

    def test_a_topic_map_from_the_broker_login_is_used(self):   # U1-054
        topics = {"subscribe": ["dev/%s/response" % SN, "dev/%s/status" % SN, "dev/%s/notification" % SN, "#",
                                "other/response"],
                  "publish": ["dev/%s/request" % SN]}
        sub, pub = cloudlink._topic_map({"topics": topics}, SN)
        self.assertEqual(sub, {"dev/%s/response" % SN: "response", "dev/%s/status" % SN: "status",
                               "dev/%s/notification" % SN: "notification"})
        self.assertEqual(pub, "dev/%s/request" % SN)

    def test_without_a_usable_topic_map_the_defaults(self):
        for cert in ({}, {"topics": {"subscribe": ["#", "x/+/response"], "publish": ["other/request"]}}):
            sub, pub = cloudlink._topic_map(cert, SN)
            self.assertEqual(sub, {SN + "/response": "response", SN + "/status": "status",
                                   SN + "/notification": "notification"})
            self.assertEqual(pub, SN + "/request")


class BrokerReasonTests(unittest.TestCase):   # U1-051
    def test_every_failure_is_said_in_catalogued_words(self):
        def ctx(error):
            try:
                raise mqtt.MqttError("x") from error
            except mqtt.MqttError as e:
                e.__suppress_context__ = True
                return e
        failures = [mqtt.MqttAuthError("refused", 5), mqtt.MqttError("tls", mqtt.TLS_REFUSED),
                    mqtt.MqttError("late", mqtt.TIMEOUT), mqtt.MqttError("keepalive"),
                    ctx(socket.gaierror(8, "nodename nor servname provided")), ctx(ConnectionRefusedError(61, "refused")),
                    ctx(TimeoutError("timed out")), ctx(OSError(51, "Network is unreachable")),
                    ssl.SSLError("bad"), OSError("x"), socket.gaierror(8, "dns"), TimeoutError(), ValueError("pem"),
                    KeyError("cert")]
        for error in failures:
            reason = cloudlink._why(error)
            self.assertTrue(reason in i18n_text.MESSAGES, "%r -> %r" % (error, reason))
            self.assertEqual(set(i18n_text.MESSAGES[reason]), {"pt-BR", "es", "de", "zh-CN", "pl", "cs", "ru", "fr"})
        self.assertEqual(cloudlink._why(snapid.CloudError("already said")), "already said")

    def test_the_raw_failure_goes_to_the_log_only(self):
        link = cloudlink.Link(FakeAccount({}), SN, "")
        error = mqtt.MqttError("no answer on the broker's MQTT port a1b2.iot.example:8883 (timed out)", mqtt.TIMEOUT)
        with self.assertLogs(cloudlink.log, "INFO") as logs, self.assertRaises(cloudlink.CloudOffline) as e:
            link._fail(error)
        self.assertNotIn("a1b2", str(e.exception))
        self.assertIn("a1b2", "\n".join(logs.output))

    def test_mqtt_names_the_broker_not_the_printer(self):
        with open(os.path.join(ROOT, "src", "u1control", "mqtt.py"), encoding="utf-8") as f:
            said = [line for line in f if "_say(" in line and "printer" in line]
        self.assertEqual(said, [])


class AccountTests(AccountBase):
    def test_a_non_numeric_expiry_forces_a_refresh(self):   # U1-088
        self.signed_in()
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        for bad in ("soon", None, [1]):
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({**data, "expires_at": bad}, f)
            self.assertEqual(self.make()._data["expires_at"], 0)

    def test_the_topic_map_is_kept_from_the_broker_login(self):   # U1-054
        self.signed_in()
        self.server.on("/api/user/device/getMqttCert", (200, {"code": 200, "data": {
            "endpoint": "e", "cert": "C", "key": "K", "clientId": "c",
            "subscribeTopics": ["dev/%s/response" % SN, 7], "publishTopics": "dev/%s/request" % SN}}))
        cert = self.account.mqtt_cert()
        self.assertEqual(cert["topics"], {"subscribe": ["dev/%s/response" % SN], "publish": ["dev/%s/request" % SN]})

    def test_a_multipart_answer_is_said_plainly(self):   # U1-055
        self.signed_in()
        file = os.path.join(os.path.dirname(self.path), "big.gcode")
        with open(file, "wb") as f:
            f.write(b"G28\n")
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {
            "uploadId": "up-9", "uploadParts": [{"partNumber": 1, "url": "https://s3.example/p1"}]}}))
        self.server.on("/api/user/device/upload/cancel", (200, {"code": 200}))
        with self.assertRaises(snapid.CloudError) as e:
            self.account.upload("42", file, "big.gcode")
        self.assertEqual(str(e.exception), snapid.MULTIPART)
        self.assertEqual(self.server.json(-1), {"uploadId": "up-9"})

    def test_the_put_reports_progress(self):   # U1-055
        self.signed_in()
        file = os.path.join(os.path.dirname(self.path), "part.gcode")
        with open(file, "wb") as f:
            f.write(b"G28\n" * 10)
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {"url": "https://s3.example/u/p"}}))
        self.server.on("/u/p", (200, b""))
        self.server.on("/api/user/device/upload/completed", (200, {"code": 200, "data": {"url": "https://f.example/p"}}))
        seen = []
        self.account.upload("42", file, "part.gcode", progress=lambda a, b: seen.append((a, b)))
        self.assertEqual(seen, [(40, 40)])


class LoopbackTests(unittest.TestCase):   # U1-089 (2)
    def test_the_loopback_opener_follows_no_redirect(self):
        import moonraker
        self.assertTrue(any(isinstance(h, moonraker._NoRedirect) for h in snapcloud._LOOPBACK.handlers))


class PluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pathlib
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.page = self.ns["U1ControlPage"]()
        self.page.post_message = lambda m: None
        self.store = self.ns["get_store"](self.page)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ns["snapcloud"].data_dirs = lambda: [tmp.name]   # no Snapmaker Orca here

    def test_signed_out_without_snapmaker_orca_the_chip_points_at_the_sign_in(self):   # U1-019
        snap = self.ns["snapcloud"]
        for state in ("not_running", "no_access"):
            with mock.patch.object(snap.Gateway, "state", lambda self, s=state: {"state": s, "name": ""}):
                chip = self.ns["cloud_state"](types.SimpleNamespace(signed_in=False), gateway=True)
            self.assertEqual(chip["text"], snap.SIGN_IN_HERE)
        with mock.patch.object(snap.Gateway, "state", lambda self: {"state": "no_printer", "name": ""}):
            chip = self.ns["cloud_state"](types.SimpleNamespace(signed_in=False), gateway=True)
        self.assertEqual(chip["text"], snap.NO_PRINTER, "Snapmaker Orca found: its own words")

    def test_snapmaker_orcas_lock_is_asked_for_only_while_signed_out(self):   # U1-053
        self.store.update({"snapmaker_cloud": True, "snapmaker_gateway": True})
        with mock.patch.dict(self.ns, cloud_account=lambda: types.SimpleNamespace(signed_in=True)):
            self.assertEqual(self.ns["cloud_reads"](self.page), [])
        with mock.patch.dict(self.ns, cloud_account=lambda: types.SimpleNamespace(signed_in=False)):
            self.assertTrue(self.ns["cloud_reads"](self.page))
        self.store.update({"snapmaker_cloud": False})
        with mock.patch.dict(self.ns, cloud_account=lambda: types.SimpleNamespace(signed_in=False)):
            self.assertEqual(self.ns["cloud_reads"](self.page), [])


if __name__ == "__main__":
    unittest.main()
