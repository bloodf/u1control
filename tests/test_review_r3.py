"""Review round 3: each of the account's Snapmaker Cloud U1s keeps its own print jobs and spool links, a sign-in to
the other region gets a new broker session, a certificate ssl can't load is fetched again, and the print bridge's
hang-up check works for any socket number. Fakes only: no printer, no Snapmaker Cloud."""

import contextlib
import http.client
import json
import os
import selectors
import shutil
import ssl
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import bridge  # noqa: E402
import cloudlink  # noqa: E402
import service  # noqa: E402
import snapcloud  # noqa: E402
import snapid  # noqa: E402
from test_cloudlink import SN, FakeAccount  # noqa: E402
from test_review_cov_bridge import KEY, multipart  # noqa: E402
from test_review_r1_cloud import FakeMqtt  # noqa: E402


def cloud_client(sn):
    """What cloudlink.current() gives while the account's U1 `sn` is the chosen one."""
    return types.SimpleNamespace(link=types.SimpleNamespace(sn=sn), remote=True)


class CloudIdentityTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_each_cloud_u1_has_its_own_identity(self):
        one, two = (service.Target(snapcloud.HOST, serial=sn) for sn in ("SN1", "SN2"))
        self.assertNotEqual(one.job_ident, two.job_ident)
        self.assertEqual(one.job_ident, service.printer_ident(snapcloud.host_for("SN1")))
        self.assertEqual(snapcloud.serial_of(one.job_ident), "SN1")
        self.assertEqual(snapcloud.serial_of(snapcloud.HOST), "")
        lan = service.Target("192.168.1.5")
        self.assertEqual(lan.job_ident, lan.ident)

    def test_a_jobs_u1_is_only_reached_while_it_is_the_chosen_one(self):
        host = snapcloud.host_for("SN1")
        with mock.patch.object(cloudlink, "current", lambda: cloud_client("SN2")):
            with self.assertRaises(snapcloud.OtherU1):
                service.connect(host)
        with mock.patch.object(cloudlink, "current", lambda: None):   # signed out: never Snapmaker Orca's printer
            with self.assertRaises(snapcloud.OtherU1):
                service.connect(host)
        chosen = cloud_client("SN1")
        with mock.patch.object(cloudlink, "current", lambda: chosen):
            self.assertIs(service.connect(host), chosen)

    def test_a_finished_job_waits_while_another_cloud_u1_is_chosen(self):
        notices = []
        svc = service.Service(notices.append, log=lambda m: None, ledger_path=os.path.join(self.dir, "ledger.json"))
        self.addCleanup(svc.close)
        job = svc.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": 3.0}], host=snapcloud.host_for("SN1"),
                               options={"spoolman_url": "http://spoolman.test:7912", "printer_name": "Shop"})
        with mock.patch.object(cloudlink, "current", lambda: cloud_client("SN2")):
            svc._book(job)
        self.assertIsNotNone(job.retry_at)   # kept for a later try, not dropped or booked against SN2
        self.assertIn(job, svc.ledger.pending())
        self.assertEqual(notices, [])   # it waits quietly: no notice every retry while SN2 is chosen

    def test_spool_links_stay_with_their_cloud_u1(self):
        path = os.path.join(self.dir, "spool_cache.json")
        svc = service.Service(lambda m: None, log=lambda m: None, spool_cache_path=path)
        self.addCleanup(svc.close)
        svc.target = service.Target(snapcloud.HOST, "SN1@me#1", spoolman_url="http://spoolman.test:7912", serial="SN1")
        svc.spools, svc.bindings = [{"id": 7, "name": "PLA"}], {0: 7}
        svc.save_spool_cache()
        svc.bindings = {}
        svc.load_spool_cache(service.Target(snapcloud.HOST, "SN2@me#1", spoolman_url="http://spoolman.test:7912",
                                            serial="SN2"))
        self.assertEqual(svc.bindings, {})   # SN1's links never show on SN2


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.account = FakeAccount({"endpoint": "broker.example.com", "port": 8883, "cert": "c", "key": "k",
                                    "client_id": "user-77"})
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.fail, self.drop_on_publish = None, False
        patch = mock.patch.object(cloudlink, "ask_host_wide", lambda url: None)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(cloudlink.configure, None, None, "")

    def link(self):
        link = cloudlink.Link(self.account, SN, self.folder, client_factory=lambda *a, **kw: FakeMqtt(self, *a, **kw))
        self.addCleanup(link.close)
        return link

    def test_a_certificate_ssl_cannot_load_is_not_kept(self):
        link, loads = self.link(), []

        def context(_link, cert):
            loads.append(1)
            if len(loads) == 1:
                raise ssl.SSLError("PEM lib")
        clock = [100.0]
        with mock.patch.object(cloudlink.Link, "_context", context), mock.patch.object(cloudlink, "_clock",
                                                                                         lambda: clock[0]):
            with self.assertRaises(cloudlink.PrinterError):
                link._ensure()
            self.assertIsNone(link._cert)
            clock[0] += cloudlink.RETRY_MAX
            link._ensure()
        self.assertEqual(self.account.cert_calls, 2)

    def test_a_sign_in_to_the_other_region_gets_a_new_session(self):
        first = cloudlink.configure(self.account, SN, self.folder)
        self.account.region = "cn"   # signed in again, same email, the other region
        with self.assertRaises(snapid.SignedOut):
            first._check_account()
        self.assertIsNone(cloudlink.current())
        second = cloudlink.configure(self.account, SN, self.folder)
        self.assertIsNot(second, first)
        self.assertGreater(second.session, first.session)
        self.assertIsNotNone(cloudlink.current())


class BridgeHangUpTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.seen = []
        self.server = bridge.Bridge(0, lambda: KEY, self.on_upload, self.dir, log=lambda m: None,
                                    guarded_upload=True).start()
        self.addCleanup(self.server.stop)

    def on_upload(self, path, name, plate, start, cancelled=None):
        self.seen.append(cancelled.hung_up())
        return {"name": name}

    def test_a_socket_number_above_1023_is_not_a_hang_up(self):
        # POSIX select.select refuses a descriptor >= FD_SETSIZE with ValueError: the check must not depend on it.
        # Windows' select has no such limit and is what DefaultSelector uses there, so it stays real on Windows.
        posix_limit = selectors.DefaultSelector is not selectors.SelectSelector
        with (mock.patch("select.select", side_effect=ValueError("filedescriptor out of range in select()"))
              if posix_limit else contextlib.nullcontext()):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
            self.addCleanup(conn.close)
            conn.request("POST", "/api/files/local", body=multipart((b"file", b"G1\n", b"a.gcode")),
                         headers={"X-Api-Key": KEY, "Content-Type": "multipart/form-data; boundary=BOUND"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 201, json.loads(resp.read() or b"{}"))
        self.assertEqual(self.seen, [False])


if __name__ == "__main__":
    unittest.main()
