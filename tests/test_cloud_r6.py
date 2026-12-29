"""Review round 6, the Snapmaker Cloud items: a fetch status left from an earlier fetch is never taken for this one's
end; a sign-out survives Windows' sharing refusals and another window's refresh; a permission still being asked is
said as such; the details inside cloud errors are in the user's language. Fakes only."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import cloudlink  # noqa: E402
import i18n  # noqa: E402
import locks  # noqa: E402
import snapid  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from test_cloudlink import SN, FakeAccount  # noqa: E402

ACCOUNT = {"region": "global", "email": "me@example.com", "access_token": "eyJaccess.one",
           "refresh_token": "refresh-one", "expires_at": 9e12}


class FetchingU1:
    """The U1 over the cloud: get_status answers from `statuses` (the last one stays); the file is there (its size)
    once `there` says so."""

    def __init__(self, statuses, there):
        self.statuses, self.there, self.reads, self.sn = list(statuses), there, 0, SN
        self.account = FakeAccount({})
        self.identity = self.account.identity
        self.transfer = threading.Lock()
        self.modified = lambda u: float(u.reads)

    def _check_account(self):
        pass   # this fixture models one stable login

    def take_pull_news(self):   # this U1 sends no fetch notices: the status and the file tell
        return None

    def call(self, method, params=None, timeout=None):
        if method == "server.files.pull":
            return {"state": "success"}
        if method == "server.files.get_status":
            self.reads += 1
            return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if method == "server.files.metadata":
            size = self.there(self)
            if size is None:
                raise PrinterError("404: no such file")
            return {"size": size, "modified": self.modified(self)}
        return {}


class PullTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.path = os.path.join(folder, "part.gcode")
        with open(self.path, "wb") as f:
            f.write(b"G28\n")   # 4 bytes

    def upload(self, u1):
        with mock.patch.object(cloudlink, "PULL_POLL", 0.01):
            return cloudlink.Cloud(u1, "42").upload(self.path, "part.gcode")

    def test_a_status_left_from_an_earlier_fetch_is_not_this_ones_end(self):
        u1 = FetchingU1([{"state": "idle"}, {"state": "downloading"}, {"state": "idle"}],
                        lambda u: 4 if u.reads >= 3 else None)
        self.assertEqual(self.upload(u1)["item"]["path"], "1234_part.gcode")
        self.assertGreaterEqual(u1.reads, 3, "waited for this fetch")

    def test_a_fetch_done_before_the_first_read_is_seen_by_the_file(self):
        u1 = FetchingU1([{"state": "complete"}], lambda u: 4)
        self.assertEqual(self.upload(u1)["item"]["path"], "1234_part.gcode")

    def test_an_older_file_of_the_same_name_is_not_taken_for_this_one(self):
        u1 = FetchingU1([{"state": "idle"}], lambda u: 4 if u.reads >= 3 else 99)
        self.upload(u1)
        self.assertGreaterEqual(u1.reads, 3, "the old file's size is not this upload's")

    def test_downloading_then_idle_with_the_old_file_unchanged_is_no_fetch(self):   # Fable U1-002
        u1 = FetchingU1([{"state": "downloading"}, {"state": "idle"}], lambda u: 4)
        u1.modified = lambda u: 100.0   # the file sent last time, never written again: this fetch failed
        with mock.patch.object(cloudlink, "PULL_IDLE_GRACE", 0.05), self.assertRaises(PrinterError):
            self.upload(u1)

    def test_the_same_file_already_there_is_not_taken_for_this_fetch(self):   # sent again: same name, same size
        u1 = FetchingU1([{"state": "idle"}], lambda u: 4)
        u1.modified = lambda u: 100.0 if u.reads < 3 else 200.0   # the U1 wrote it again on the third read
        self.upload(u1)
        self.assertGreaterEqual(u1.reads, 3, "waited until the file was written again")

    def test_a_fetch_that_never_shows_up_times_out(self):
        u1 = FetchingU1([{"state": "idle"}], lambda u: None)
        with mock.patch.object(cloudlink, "PULL_POLL", 0.01), self.assertRaises(PrinterError) as e:
            cloudlink.Cloud(u1, "42").upload(self.path, "part.gcode", timeout=0.1)
        self.assertIn("couldn't fetch", str(e.exception))


class SignOutTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "account.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(ACCOUNT, f)
        self.account = snapid.Account(self.path)
        self.assertTrue(self.account.signed_in)

    def test_a_remove_refused_for_a_moment_is_tried_again(self):   # Windows: another window reads the file
        real, refused = os.remove, [2]

        def remove(path):
            if refused[0]:
                refused[0] -= 1
                raise PermissionError(13, "in use")
            real(path)
        with mock.patch.object(snapid.os, "remove", remove), mock.patch.object(locks.os, "remove", remove):
            self.account.sign_out()
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(self.account.signed_in)

    def test_a_remove_refused_for_good_keeps_the_account_as_the_file_says(self):
        def remove(path):
            raise PermissionError(13, "in use")
        with mock.patch.object(snapid.os, "remove", remove), mock.patch.object(locks.os, "remove", remove), \
                mock.patch.object(locks.time, "sleep", lambda s: None), self.assertRaises(PermissionError):
            self.account.sign_out()
        self.assertTrue(os.path.exists(self.path))
        self.assertTrue(self.account.signed_in, "never signed out here while the tokens stay for every window")

    def test_another_windows_refresh_never_brings_the_account_back(self):
        holding, release = threading.Event(), threading.Event()

        def refresh_elsewhere():   # holds the file's lock, then writes the renewed tokens (as _refresh does)
            with locks.exclusive(self.path + ".lock"):
                holding.set()
                release.wait(2)
                with open(self.path, "w", encoding="utf-8") as f:
                    json.dump({**ACCOUNT, "access_token": "eyJaccess.two"}, f)
        other = threading.Thread(target=refresh_elsewhere)
        other.start()
        self.assertTrue(holding.wait(2))
        threading.Timer(0.2, release.set).start()
        self.account.sign_out()
        other.join(3)
        self.assertFalse(os.path.exists(self.path), "the sign-out came after the refresh: the file is gone")
        self.assertFalse(self.account.signed_in)


class MonitorTests(unittest.TestCase):
    def test_a_permission_being_asked_is_said_not_a_failed_connection(self):
        import service
        published = []

        class Asking(cloudlink.Cloud):
            def ws_call(self, method, params=None, timeout=None):
                raise PermissionError("waiting for your answer to OrcaSlicer's network permission")
        link = cloudlink.Link(FakeAccount({}), SN, "")
        svc = service.Service(published.append, log=lambda m: None, client_factory=lambda host, key: Asking(link))
        self.addCleanup(svc.close)
        svc.set_target(service.Target("http://snapmaker-cloud", "k"))
        svc.touch()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(m.get("type") == "offline" for m in published):
            time.sleep(0.02)
        offline = next(m for m in published if m.get("type") == "offline")
        self.assertIn("network permission", offline["error"])


class ElsewhereTests(unittest.TestCase):
    def test_a_session_held_by_another_window_is_told_apart_from_an_offline_u1(self):
        link = cloudlink.Link(FakeAccount({}), SN, "")
        self.assertEqual(cloudlink.describe(cloudlink.CloudElsewhere("x"), cloudlink.Cloud(link))["kind"], "elsewhere")
        self.assertEqual(cloudlink.describe(cloudlink.CloudOffline("x"), cloudlink.Cloud(link))["kind"], "cloud")
        self.assertTrue(issubclass(cloudlink.CloudElsewhere, cloudlink.CloudOffline), "still a calm state")


class DetailTextTests(unittest.TestCase):
    DETAILS = ("too large", "no broker login", "incomplete broker login", "no upload address", "no file address",
               "connection lost", "timeout")

    def test_every_cloud_detail_is_in_every_language(self):
        for detail in self.DETAILS:
            for language in ("pt-BR", "es", "de", "zh-CN", "pl", "cs", "ru", "fr"):
                with self.subTest(detail=detail, language=language):
                    mock.patch.object(i18n, "_language", language).start()
                    self.addCleanup(mock.patch.stopall)
                    self.assertNotEqual(i18n.tr(detail), detail)

    def test_the_details_are_passed_through_tr(self):
        sources = "".join(Path(ROOT, "src", "u1control", n).read_text(encoding="utf-8")
                          for n in ("snapid.py", "cloudlink.py"))
        for detail in self.DETAILS:
            with self.subTest(detail=detail):
                self.assertNotIn('%% "%s"' % detail, sources)
                self.assertIn('tr("%s")' % detail, sources)


if __name__ == "__main__":
    unittest.main()
