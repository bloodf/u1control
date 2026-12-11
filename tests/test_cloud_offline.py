"""Snapmaker Cloud: a U1 that is off is a state, not an error. Presence from the printer's own topics (<SN>/status,
<SN>/notification, answers) plus a staleness timeout; commands to an offline U1 refused at once; the broker session
reconnects with capped, jittered backoff and resubscribes; a refused certificate stops the retries and is said once;
late and duplicate answers are ignored; one broker session per account across OrcaSlicer windows; a clean shutdown.
Fake broker on loopback only: no printer, no Snapmaker, no AWS."""

import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import cloudlink  # noqa: E402
import locks  # noqa: E402
import mqtt  # noqa: E402
import snapid  # noqa: E402
from test_cloudlink import SN, Broker, FakeAccount  # noqa: E402


_patches = []


def setUpModule():   # the tests' short waits stand for the real 15 s
    _patches.append(mock.patch.object(cloudlink, "PRESENCE_WAIT", 0.2))
    _patches[-1].start()


def tearDownModule():
    for p in _patches:
        p.stop()


def wait(cond, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not cond():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


class PresenceTests(Broker):
    def test_offline_at_start_then_commands_are_refused_without_being_sent(self):
        self.broker.printer = lambda m, p: None   # the U1 is off: the broker is up, nobody answers
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.objects.query", {"objects": {}}, timeout=0.3)
        self.assertEqual(self.link.presence(), "offline")
        sent = len(self.broker.requests)
        started = time.monotonic()
        with self.assertRaises(cloudlink.CloudOffline) as e:
            self.link.call("printer.print.pause")
        self.assertLess(time.monotonic() - started, 0.2, "refused up front, not after a timeout")
        self.assertEqual(len(self.broker.requests), sent, "never published to an offline U1")
        self.assertIn("offline", str(e.exception))
        self.assertEqual(cloudlink.describe(e.exception)["kind"], "cloud")

    def test_goes_offline_mid_session_and_status_probes_keep_going(self):
        self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})
        self.assertEqual(self.link.presence(), "online")
        self.broker.printer = lambda m, p: None
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.objects.query", timeout=0.3)
        self.assertEqual(self.link.presence(), "offline")
        sent = len(self.broker.requests)
        with self.assertRaises(cloudlink.CloudOffline):   # a probe still goes out: it is how the U1 is seen again
            self.link.call("printer.objects.query", timeout=0.3)
        self.assertEqual(len(self.broker.requests), sent + 1)

    def test_comes_back_silently_on_any_message_from_it(self):
        self.broker.printer = lambda m, p: None
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.info", timeout=0.3)
        self.assertEqual(self.link.presence(), "offline")
        self.broker.push(SN + "/status", {"jsonrpc": "2.0", "method": "notify_status_update", "params": [{}, 1.0]})
        self.assertTrue(wait(lambda: self.link.presence() == "online"))
        self.broker.printer = lambda m, p: {"result": "ok"}
        self.assertEqual(self.link.call("printer.print.resume"), "ok")
        self.assertIsNotNone(self.link.seen_at)

    def test_the_printers_own_offline_notice_is_taken_at_once(self):
        self.link.call("printer.info")
        self.broker.push(SN + "/notification", {"server": "offline"})
        self.assertTrue(wait(lambda: self.link.presence() == "offline"))
        self.broker.push(SN + "/notification", {"server": "online"})
        self.assertTrue(wait(lambda: self.link.presence() == "online"))

    def test_another_printers_topics_say_nothing_about_this_one(self):
        self.broker.printer = lambda m, p: None
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.info", timeout=0.3)
        self.broker.push("OTHER/status", {"jsonrpc": "2.0", "method": "notify_status_update", "params": [{}, 1.0]})
        time.sleep(0.2)
        self.assertEqual(self.link.presence(), "offline")

    def test_emergency_stop_is_always_tried(self):
        self.broker.printer = lambda m, p: None
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.info", timeout=0.3)
        sent = len(self.broker.requests)
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.emergency_stop", timeout=0.3)
        self.assertEqual(len(self.broker.requests), sent + 1)

    def test_a_duplicate_answer_and_a_late_one_are_ignored(self):
        self.broker.repeat = 2
        self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})
        self.assertEqual(self.link.call("server.info"), {"method": "server.info"})
        late = json.dumps({"jsonrpc": "2.0", "id": 999999, "result": "late"}).encode()
        self.link._on_message(SN + "/response", late)   # no waiter: dropped
        self.link._on_message(SN + "/response", b"not json")
        self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})
        ids = [r["id"] for _, r in self.broker.requests]
        self.assertEqual(len(ids), len(set(ids)), "every request has its own id")

    def test_resubscribes_after_a_broker_drop(self):
        self.link.call("printer.info")
        self.link._connected_at -= cloudlink.STABLE_AFTER   # a session that lived: no backoff (test_release_lows_cloud)
        self.broker.drop()
        self.assertTrue(wait(lambda: not self.link.connected))
        self.link.call("printer.info")
        topics = [SN + "/response", SN + "/status", SN + "/notification"]
        self.assertEqual(self.broker.subscribed, topics * 2)

    def test_shutdown_leaves_no_thread_socket_or_lock(self):
        self.link.call("printer.info")
        self.broker.printer = lambda m, p: None
        errors = []

        def waiting():
            try:
                self.link.call("printer.objects.query", timeout=10)
            except Exception as e:
                errors.append(e)
        t = threading.Thread(target=waiting)
        t.start()
        time.sleep(0.2)
        started = time.monotonic()
        self.link.close()
        t.join(5)
        self.assertLess(time.monotonic() - started, 3, "a waiting call ends with the session")
        self.assertEqual(len(errors), 1)
        self.assertTrue(wait(lambda: not any(x.name == "u1control-mqtt" and x.is_alive() for x in threading.enumerate())))
        self.assertNotIn(locks._key(os.path.join(self.folder, "broker.lock")), locks._held)


class BackoffTests(Broker):
    def test_failed_logins_back_off_exponentially_with_jitter_up_to_a_cap(self):
        self.broker.connack = 3   # server unavailable: not an account problem
        clock = [100.0]
        waits = []
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]), \
                mock.patch.object(cloudlink.random, "uniform", lambda a, b: b):
            for _ in range(12):
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")
                waits.append(self.link._retry_at - clock[0])
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")   # within the pause: no new login
                clock[0] = self.link._retry_at
        self.assertEqual(len(self.broker.connects), 12)
        self.assertEqual(waits[:3], [cloudlink.RETRY_AFTER, cloudlink.RETRY_AFTER * 2, cloudlink.RETRY_AFTER * 4])
        self.assertEqual(max(waits), cloudlink.RETRY_MAX)
        self.assertEqual(waits, sorted(waits))

    def test_jitter_spreads_the_wait(self):
        self.broker.connack = 3
        with mock.patch.object(cloudlink.random, "uniform", lambda a, b: a):
            with self.assertRaises(cloudlink.CloudOffline):
                self.link.call("printer.info")
        self.assertLess(self.link._retry_at - cloudlink._clock(), cloudlink.RETRY_AFTER)

    def test_a_good_login_resets_the_backoff(self):
        self.broker.connack = 3
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            for _ in range(3):
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")
                clock[0] = self.link._retry_at
            self.broker.connack = 0
            self.link.call("printer.info")
        self.assertEqual(self.link._failures, 0)


class AccountProblemTests(Broker):
    def test_a_refused_certificate_is_fetched_again_then_reported_once_and_not_retried(self):
        self.broker.connack = 5   # not authorised
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            with self.assertRaises(cloudlink.CloudOffline):   # first refusal: maybe an old certificate
                self.link.call("printer.info")
            clock[0] = self.link._retry_at
            with self.assertRaises(cloudlink.AccountProblem) as e:   # a fresh one refused too: the account
                self.link.call("printer.info")
            self.assertEqual(cloudlink.describe(e.exception)["kind"], "account")
            clock[0] += 3600
            with self.assertRaises(cloudlink.AccountProblem):
                self.link.call("printer.info")
        self.assertEqual(len(self.broker.connects), 2, "no login after the account problem")
        self.assertEqual(self.account.cert_calls, 2)

    def test_a_link_with_an_account_problem_is_kept_until_a_new_sign_in(self):
        self.addCleanup(cloudlink.configure, None, None, "")
        first = cloudlink.configure(self.account, SN, self.folder)
        first._account_problem = "refused"
        self.assertIs(cloudlink.configure(self.account, SN, self.folder), first, "no new session to retry with")
        self.account.signed_in = False   # signed out (and in again): the old session is closed, a new one is made
        with self.assertRaises(snapid.SignedOut):
            first.call("printer.info")
        self.account.signed_in = True
        self.assertIsNot(cloudlink.configure(self.account, SN, self.folder), first)

    def test_tls_failures_alone_never_become_an_account_problem(self):
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]), \
                mock.patch.object(self.link, "_login", side_effect=mqtt.MqttError(mqtt.CLOSED_IN_LOGIN, mqtt.TLS_REFUSED)):
            for _ in range(8):
                with self.assertRaises(cloudlink.CloudOffline):
                    self.link.call("printer.info")
                clock[0] = self.link._retry_at
        self.assertEqual(self.link._account_problem, "")

    def test_signed_out_is_an_account_problem_for_the_page(self):
        self.assertEqual(cloudlink.describe(snapid.SignedOut("x"))["kind"], "account")

    def test_a_lan_error_is_not_described_as_cloud(self):
        self.assertEqual(cloudlink.describe(ValueError("x"))["kind"], "")


class OneSessionTests(Broker):
    def test_another_window_holding_the_session_is_waited_for_quietly(self):
        with mock.patch.object(cloudlink.locks, "claim", lambda path: False):
            with self.assertRaises(cloudlink.CloudOffline) as e:
                self.link.call("printer.info")
        self.assertIn("another OrcaSlicer window", str(e.exception))
        self.assertEqual(self.broker.connects, [], "never kicks the other window's session (same client id)")
        self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})   # that window closed

    def test_this_window_holds_the_session_lock_while_linked(self):
        self.link.call("printer.info")
        self.assertIn(locks._key(os.path.join(self.folder, "broker.lock")), locks._held)


class ChipTests(Broker):
    def test_the_chip_asks_an_offline_u1_again_at_most_every_probe_interval(self):
        self.broker.printer = lambda m, p: None
        cloud = cloudlink.Cloud(self.link, "42", "Shop")
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("printer.info", timeout=0.3)
        self.link._probed_at = cloudlink._clock()   # just asked
        sent = len(self.broker.requests)
        self.assertEqual(cloud.state()["state"], "offline")
        self.assertEqual(len(self.broker.requests), sent, "not asked again within the interval")
        self.link._probed_at -= cloudlink.PROBE_EVERY
        self.broker.printer = lambda m, p: {"result": {"hostname": "u1"}}
        self.assertEqual(cloud.state()["state"], "connected", "back: seen by the chip without the tab")

    def test_a_short_wait_never_marks_the_u1_offline(self):
        self.broker.printer = lambda m, p: None
        with self.assertRaises(cloudlink.CloudOffline):
            self.link.call("server.files.cancel_pull", timeout=0.05)
        self.assertNotEqual(self.link.presence(), "offline")

    def test_an_id_that_is_not_ours_is_ignored(self):
        self.link._on_message(SN + "/response", b'{"id": [1], "result": 1}')
        self.link._on_message(SN + "/response", b'{"id": {"a": 1}, "result": 1}')


class SignedOutTests(Broker):
    def test_an_automatic_sign_out_closes_the_session_and_drops_the_certificate(self):
        self.link.call("printer.info")
        self.assertTrue(self.link.connected)
        self.account.signed_in = False   # a refused refresh, or another window signed out
        with self.assertRaises(snapid.SignedOut):
            self.link.call("printer.info")
        self.assertTrue(wait(lambda: not self.link.connected))
        self.assertIsNone(self.link._cert)
        self.account.signed_in = True   # signed in again, same email and region
        with self.assertRaises(snapid.SignedOut):
            self.link.call("printer.info")   # the old session never logs in again

    def test_a_sign_in_again_that_nobody_saw_the_sign_out_of_gets_a_new_session(self):
        self.addCleanup(cloudlink.configure, None, None, "")
        self.account.since = 1.0
        first = cloudlink.configure(self.account, SN, self.folder)
        self.account.since = 2.0   # signed out and in again as the same user while nothing polled
        self.assertIsNone(cloudlink.current())
        self.assertIsNot(cloudlink.configure(self.account, SN, self.folder), first)

    def test_a_session_made_after_close_never_connects_by_itself(self):
        self.addCleanup(cloudlink.configure, None, None, "")
        cloudlink.configure(self.account, SN, self.folder)
        cloudlink.configure(None, None, "")   # unload
        late = cloudlink.configure(self.account, SN, self.folder)   # a status thread finishing its round
        time.sleep(0.2)
        self.assertFalse(late.connected)
        self.assertEqual(len(self.broker.connects), 0, "connected only on a call, which nothing makes after unload")

    def test_current_never_hands_out_a_closed_session(self):
        self.addCleanup(cloudlink.configure, None, None, "")
        link = cloudlink.configure(self.account, SN, self.folder)
        link.close()
        self.assertIsNone(cloudlink.current())


class ServiceOfflineMessageTests(unittest.TestCase):
    def test_the_offline_message_says_cloud_and_when_it_was_last_seen(self):
        link = cloudlink.Link(FakeAccount({}), SN, "")
        link.seen_at = 1234.5
        cloud = cloudlink.Cloud(link)
        info = cloudlink.describe(cloudlink.CloudOffline("x"), cloud)
        self.assertEqual(info, {"kind": "cloud", "seen": 1234.5})
        self.assertEqual(cloudlink.describe(mqtt.MqttError("x"), object()), {"kind": "", "seen": None})


class OffCloud(cloudlink.Cloud):
    def ws_call(self, method, params=None, timeout=None):
        raise cloudlink.CloudOffline(cloudlink.OFFLINE)


class ServiceTests(unittest.TestCase):
    """The monitor's offline message and the first connect's answer carry kind/seen, so the page stays calm."""

    def test_offline_and_connect_say_cloud(self):
        import service
        link = cloudlink.Link(FakeAccount({}), SN, "")
        link.seen_at = 1234.5
        published = []
        svc = service.Service(published.append, log=lambda m: None, client_factory=lambda host, key: OffCloud(link))
        self.addCleanup(svc.close)
        svc.set_target(service.Target("http://snapmaker-cloud", "k"))
        svc.submit(7, "connect", {})
        self.assertTrue(wait(lambda: any(m.get("id") == 7 for m in published)))
        reply = next(m for m in published if m.get("id") == 7)
        self.assertEqual((reply["kind"], reply["seen"]), ("cloud", 1234.5))
        svc.touch()
        self.assertTrue(wait(lambda: any(m.get("type") == "offline" for m in published)))
        offline = next(m for m in published if m.get("type") == "offline")
        self.assertEqual((offline["kind"], offline["seen"]), ("cloud", 1234.5))
        self.assertFalse([m for m in published if m.get("type") == "notice"], "no notice while offline")


if __name__ == "__main__":
    unittest.main()
