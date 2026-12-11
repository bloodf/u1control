"""Release lows (Snapmaker Cloud link): a TLS login the verified broker refused counts against the account (a proxy's
or captive portal's never does); a retained will never marks a U1 heard since offline; the same user signing in again
elsewhere is calm, not "sign in again"; a session dropped right after its login backs off. Fake broker on loopback
only: no printer, no Snapmaker, no AWS."""

import os
import ssl
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import cloudlink  # noqa: E402
import mqtt  # noqa: E402
import snapid  # noqa: E402
from test_cloudlink import SN, Broker  # noqa: E402

NOTIFY = SN + "/notification"


def wait(cond, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not cond():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


class ByPeerTests(unittest.TestCase):
    def test_only_the_verified_peer_refusing_counts(self):
        verify = ssl.SSLCertVerificationError(1, "certificate verify failed")
        verify.reason = "CERTIFICATE_VERIFY_FAILED"
        self.assertFalse(mqtt._by_peer(verify, False))   # a captive portal or TLS-inspecting proxy
        self.assertFalse(mqtt._by_peer(verify, True))
        alert = ssl.SSLError(1, "alert")
        alert.reason = "TLSV13_ALERT_CERTIFICATE_REQUIRED"
        self.assertTrue(mqtt._by_peer(alert, False))   # the broker refused our certificate in the handshake
        self.assertTrue(mqtt._by_peer(ConnectionResetError(), True))   # hung up after verifying it
        self.assertFalse(mqtt._by_peer(ConnectionResetError(), False))   # a flapping network


class TlsRefusalTests(Broker):
    def test_a_tls_refusal_by_the_broker_twice_with_a_fresh_certificate_is_an_account_problem(self):
        clock = [100.0]
        refused = mqtt.MqttError(mqtt.CLOSED_IN_LOGIN, mqtt.TLS_REFUSED, by_peer=True)
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]), \
                mock.patch.object(self.link, "_login", side_effect=refused):
            for _ in range(3):
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")
                clock[0] = self.link._retry_at
            with self.assertRaises(cloudlink.AccountProblem):
                self.link.call("printer.info")
        self.assertTrue(self.link._account_problem)

    def test_a_network_failure_in_between_restarts_the_count(self):
        clock = [100.0]
        refused = mqtt.MqttError(mqtt.CLOSED_IN_LOGIN, mqtt.TLS_REFUSED, by_peer=True)
        errors = [refused, refused, mqtt.MqttError("no answer to the MQTT login"), refused, refused, refused]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]), \
                mock.patch.object(self.link, "_login", side_effect=errors):
            for _ in errors:
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")
                clock[0] = self.link._retry_at
        self.assertEqual(self.link._account_problem, "")

    def test_a_hang_up_by_a_proxy_the_system_trusts_never_counts(self):
        clock = [100.0]
        proxy = {"issuer": ((("countryName", "US"),), (("organizationName", "Zscaler Inc."),))}
        hung_up = mqtt.MqttError(mqtt.CLOSED_IN_LOGIN, mqtt.TLS_REFUSED, by_peer=True, peer=proxy)
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]), \
                mock.patch.object(self.link, "_login", side_effect=hung_up):
            for _ in range(8):
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")
                clock[0] = self.link._retry_at
        self.assertEqual(self.link._account_problem, "")
        amazon = {"issuer": ((("organizationName", "Amazon"),), (("commonName", "Amazon RSA 2048 M02"),))}
        self.assertTrue(cloudlink._amazon_issued(amazon))


class RetainedWillTests(Broker):
    def test_a_retained_offline_will_never_marks_a_u1_heard_since_offline(self):
        self.link.call("printer.info")
        self.link._on_message(NOTIFY, b'{"server": "offline"}', retained=True)   # replayed on resubscribe
        self.assertEqual(self.link.presence(), "online")
        self.link._on_message(NOTIFY, b'{"server": "offline"}')   # live: taken
        self.assertEqual(self.link.presence(), "offline")

    def test_a_retained_will_says_offline_only_before_anything_was_heard(self):
        seen = self.link.seen_at
        self.link._on_message(NOTIFY, b'{"server": "online"}', retained=True)
        self.assertEqual((self.link.presence(), self.link.seen_at), ("unknown", seen))   # an old "online": nothing
        self.link._on_message(NOTIFY, b'{"server": "offline"}', retained=True)
        self.assertEqual(self.link.presence(), "offline")


class SignedInAgainTests(Broker):
    def test_the_same_user_signing_in_again_elsewhere_is_calm(self):
        self.link.since, self.account.since = 1.0, 1.0
        self.link.call("printer.info")
        self.account.since = 2.0   # another window signed out and in again as the same user
        for _ in range(2):
            with self.assertRaises(cloudlink.CloudOffline) as e:
                self.link.call("printer.info")
            self.assertNotIsInstance(e.exception, snapid.SignedOut)
            self.assertEqual(cloudlink.describe(e.exception)["kind"], "cloud")
        self.assertTrue(wait(lambda: not self.link.connected))

    def test_calm_too_when_configure_closed_the_old_session_first(self):
        self.addCleanup(cloudlink.configure, None, None, "")
        self.account.since = 1.0
        old = cloudlink.configure(self.account, SN, self.folder)
        self.account.since = 2.0
        self.assertIsNot(cloudlink.configure(self.account, SN, self.folder), old)   # a status poll got there first
        with self.assertRaises(cloudlink.CloudOffline) as e:
            old.call("printer.info")   # a call still holding the old session
        self.assertNotIsInstance(e.exception, snapid.SignedOut)

    def test_another_user_is_still_signed_out(self):
        self.link.call("printer.info")
        self.account.email = "other@example.com"
        with self.assertRaises(snapid.SignedOut):
            self.link.call("printer.info")


class DropBackoffTests(Broker):
    def test_a_session_dropped_right_after_its_login_backs_off(self):
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]), \
                mock.patch.object(cloudlink.random, "uniform", lambda a, b: b):
            self.link.call("printer.info")
            self.broker.drop()   # a single blip: reconnects at once
            self.assertTrue(wait(lambda: not self.link.connected))
            time.sleep(0.1)
            self.assertIsNone(self.link._retry_at)
            self.link.call("printer.info")
            self.broker.drop()   # dropped again right after: the same client id logged in elsewhere
            self.assertTrue(wait(lambda: self.link._retry_at is not None))
            self.assertEqual(self.link._retry_at - clock[0], cloudlink.RETRY_AFTER)
            with self.assertRaises(cloudlink.CloudOffline):
                self.link.call("printer.info")   # within the pause: no new login
            self.assertEqual(len(self.broker.connects), 2)
            clock[0] = self.link._retry_at
            self.link.call("printer.info")
            self.broker.drop()   # again: a longer pause
            self.assertTrue(wait(lambda: self.link._retry_at is not None))
            self.assertEqual(self.link._retry_at - clock[0], cloudlink.RETRY_AFTER * 2)

    def test_a_long_session_dropping_reconnects_at_once(self):
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            self.link.call("printer.info")
            clock[0] += cloudlink.STABLE_AFTER + 1
            self.broker.drop()
            self.assertTrue(wait(lambda: not self.link.connected))
            time.sleep(0.1)
            self.assertIsNone(self.link._retry_at)
            self.link.call("printer.info")
        self.assertEqual(len(self.broker.connects), 2)


class ServiceReplyTests(unittest.TestCase):
    def test_a_command_failing_on_a_cloud_outage_says_so(self):
        import service
        from test_cloud_offline import OffCloud, FakeAccount
        link = cloudlink.Link(FakeAccount({}), SN, "")
        link._offline = True   # known offline: the page shows it
        published = []
        svc = service.Service(published.append, log=lambda m: None, client_factory=lambda host, key: OffCloud(link))
        self.addCleanup(svc.close)
        svc.set_target(service.Target("http://snapmaker-cloud", "k"))
        svc.submit(8, "pause", {})
        self.assertTrue(wait(lambda: any(m.get("id") == 8 for m in published)))
        reply = next(m for m in published if m.get("id") == 8)
        self.assertEqual(reply["kind"], "cloud")   # the page keeps it calm: no error toast
        link._offline = False   # not known offline (an emergency stop's short wait): said as an error
        svc.submit(9, "emergency_stop", {})
        self.assertTrue(wait(lambda: any(m.get("id") == 9 for m in published)))
        self.assertNotIn("kind", next(m for m in published if m.get("id") == 9))


if __name__ == "__main__":
    unittest.main()
