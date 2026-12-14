"""Owner items (2026-12-09): each Snapmaker Cloud U1 has its own Spoolman location and its spools move there once from
the printer name all cloud U1s shared; a sign-out holds in every OrcaSlicer window; jobs of a cloud U1 that isn't
chosen still time out. Fakes only: no printer, no Spoolman, no Snapmaker Cloud."""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import cloudlink  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
import snapcloud  # noqa: E402
import snapid  # noqa: E402
import spoolman as sm  # noqa: E402
import usage  # noqa: E402
from test_snapid import ACCESS, PASSWORD, REFRESH, FakeServer, token_answer  # noqa: E402

URL = "http://spoolman.test:7912"
SN1, SN2 = "U1SN000001", "U1SN000002"
OLD = "Snapmaker U1"   # the printer name setting every cloud U1 used before


class FakeSpoolman:
    """One Spoolman shared by every "window" (Service) of a test: spools by id; every location change kept."""

    def __init__(self, spools):
        self.spools = {s["id"]: dict(s) for s in spools}
        self.patches, self.lock = [], threading.Lock()
        self.before_patch = None   # called with the spool id right before a location change lands

    def client(self, url, printer=None):
        fake = self

        class Client:
            via_moonraker, printer_spoolman = False, False

            def connect(self):
                return {}

            def spools(self):
                with fake.lock:
                    return [dict(s) for s in fake.spools.values()]

            def spool(self, sid):
                with fake.lock:
                    return dict(fake.spools[sid])

            def set_location(self, sid, location):
                if fake.before_patch:
                    fake.before_patch(sid)
                with fake.lock:
                    fake.spools[sid]["location"] = location
                    fake.patches.append((sid, location))
        return Client()

    def locations(self):
        return {sid: s["location"] for sid, s in self.spools.items()}


def spool(sid, location, material="PLA", colour="FF0000"):
    return {"id": sid, "location": location, "filament": {"id": sid, "name": "Basic", "material": material,
                                                          "color_hex": colour, "vendor": {"name": "Generic"}}}


def head(material="PLA", colour="#FF0000", loaded=True):
    return {"loaded": loaded, "type": material, "colour": colour, "vendor": "Generic", "official": False}


EMPTY = head(loaded=False)


class CloudLabelTests(unittest.TestCase):
    def test_each_cloud_u1_has_its_own_stable_label_spooler_binds(self):
        one, two = settings.cloud_label(SN1), settings.cloud_label(SN2)
        self.assertNotEqual(one, two)
        self.assertTrue(one.endswith(" U1"))   # Spooler binds "<name> T<n>" only for names ending in U1
        self.assertEqual(one, settings.cloud_label(SN1))

    def test_the_chosen_cloud_u1_is_a_known_printer_so_lan_u1s_never_take_its_spools(self):
        cfg = {"printer_name": "Workshop U1", "printers": [], "cloud_printer": {"sn": SN1, "name": "Shop"}}
        known = settings.printer_locations(cfg, "10.0.0.5")
        self.assertEqual(known, [{"host": "10.0.0.5", "name": "Workshop U1"},
                                 {"host": snapcloud.host_for(SN1), "name": settings.cloud_label(SN1)}])
        self.assertEqual(settings.other_labels(known, "10.0.0.5"), (settings.cloud_label(SN1),))
        self.assertEqual(settings.other_labels(known, snapcloud.host_for(SN1)), ("Workshop U1",))
        cloud_spool = {"id": 1, "location": settings.cloud_label(SN1) + " T1"}
        self.assertEqual(sm.bindings_from_locations([cloud_spool], "Workshop U1",
                                                    settings.other_labels(known, "10.0.0.5")), {})

    def test_the_moved_marker_only_grows_across_windows(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "settings.json")
        one, two = settings.Store(path), settings.Store(path)
        one.effective(), two.effective()
        one.update({"cloud_links_moved": [SN1]})
        self.assertEqual(two.update({"cloud_links_moved": [SN2]})["cloud_links_moved"], [SN1, SN2])
        self.assertEqual(one.update({"cloud_links_moved": ["bad/sn", SN1]})["cloud_links_moved"], [SN1, SN2])


class CloudMoveTests(unittest.TestCase):
    """The one-time move of a cloud U1's spools from the shared printer name to its own location."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.cache = os.path.join(self.dir, "spool_cache.json")
        self.notices, self.marked = [], []

    def window(self, fake, sn=SN1, moved=False):
        svc = service.Service(self.notices.append, log=lambda m: None, spool_cache_path=self.cache)
        self.addCleanup(svc.close)
        svc.on_moved = self.marked.append
        own = settings.cloud_label(sn)
        svc.target = service.Target(snapcloud.HOST, "%s@me#1" % sn, own if moved else OLD, URL, serial=sn,
                                    moved_to="" if moved else own)
        svc.client = types.SimpleNamespace(remote=True)
        patch = mock.patch.object(service.sm, "Spoolman", fake.client)
        patch.start()
        self.addCleanup(patch.stop)
        return svc

    def run_move(self, svc, heads):
        with svc._bound(svc.generation, svc.client, svc.target):
            svc._move_cloud_links(heads, svc.generation)

    def test_spools_loaded_on_the_u1_move_to_its_own_location(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1"), spool(2, "Snapmaker U1 T2", "PETG", "00FF00"),
                             spool(3, "Shelf B"), spool(4, "Snapmaker U1 T3", "PLA", "0000FF")])
        svc = self.window(fake)
        self.run_move(svc, [head(), head("PETG", "#00FF00"), EMPTY, EMPTY])
        own = settings.cloud_label(SN1)
        self.assertEqual(fake.locations(), {1: own + " T1", 2: own + " T2", 3: "Shelf B",
                                            4: "Snapmaker U1 T3"})   # T3 empty: not attributable, untouched
        self.assertEqual(self.marked, [SN1])
        self.assertEqual((svc.target.name, svc.target.moved_to), (own, ""))   # the U1 uses its own location now
        # the links by the new location; the spool left at the shared name still shows as before (ends in "U1")
        self.assertEqual(svc.bindings, {0: 1, 1: 2, 2: 4})
        self.assertEqual(len(fake.spools), 4)   # nothing created or lost

    def test_a_spool_the_u1s_head_does_not_hold_stays(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1", "PETG"), spool(2, "Snapmaker U1 T2", "PLA", "FFFFFF")])
        self.run_move(self.window(fake), [head(), head("PLA", "#000000"), EMPTY, EMPTY])
        self.assertEqual(fake.patches, [])   # other material on T1, far colour on T2

    def test_two_spools_that_fit_one_head_both_stay(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1"), spool(2, "snapmaker u1  t1")])
        self.run_move(self.window(fake), [head(), EMPTY, EMPTY, EMPTY])
        self.assertEqual(fake.patches, [])

    def test_a_spool_a_lan_u1_links_stays(self):
        with open(self.cache, "w") as f:
            json.dump({"version": 2, "spools": {}, "bindings": {
                usage.printer_ident("10.0.0.5"): {"0": 1},   # the LAN U1 that used the same name
                usage.printer_ident(snapcloud.host_for(SN2)): {"1": 2},   # another cloud U1's link
                usage.printer_ident(snapcloud.host_for(SN1)): {"2": 3}}}, f)   # its own: no say
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1"), spool(2, "Snapmaker U1 T2"), spool(3, "Snapmaker U1 T3")])
        self.run_move(self.window(fake), [head(), head(), head(), EMPTY])
        self.assertEqual(fake.patches, [(3, settings.cloud_label(SN1) + " T3")])

    def test_a_spool_moved_meanwhile_is_not_taken_back(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1")])
        svc = self.window(fake)
        real = fake.client(URL).spool

        def spool_read(sid):   # another window put it on a LAN U1 between the list and the move
            fake.spools[sid]["location"] = "Workshop U1 T4"
            return real(sid)
        with mock.patch.object(service.sm, "Spoolman", lambda url, client: types.SimpleNamespace(
                connect=lambda: {}, spools=fake.client(URL).spools, spool=spool_read,
                set_location=fake.client(URL).set_location, via_moonraker=False)):
            self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])
        self.assertEqual(fake.locations(), {1: "Workshop U1 T4"})

    def test_it_runs_once_and_running_it_again_changes_nothing(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1")])
        svc = self.window(fake)
        self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])
        fake.spools[1]["location"] = "Snapmaker U1 T1"   # put back by hand: this process never moves it again
        self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])
        self.assertEqual(len(fake.patches), 1)
        again = self.window(fake)   # a restart before the marker was saved: same answer, no duplicate
        fake.spools[1]["location"] = settings.cloud_label(SN1) + " T1"
        self.run_move(again, [head(), EMPTY, EMPTY, EMPTY])
        self.assertEqual(len(fake.patches), 1)
        self.assertEqual(self.marked, [SN1, SN1])

    def test_two_windows_at_once_move_each_spool_to_the_same_place(self):
        fake = FakeSpoolman([spool(i + 1, "Snapmaker U1 T%d" % (i + 1), "PLA", c)
                             for i, c in enumerate(("FF0000", "00FF00", "0000FF", "FFFF00"))])
        heads = [head("PLA", "#" + c) for c in ("FF0000", "00FF00", "0000FF", "FFFF00")]
        one, two = self.window(fake), self.window(fake)
        threads = [threading.Thread(target=self.run_move, args=(w, heads)) for w in (one, two)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        own = settings.cloud_label(SN1)
        self.assertEqual(fake.locations(), {i: "%s T%d" % (own, i) for i in range(1, 5)})
        self.assertEqual(len(fake.spools), 4)

    def test_nothing_happens_without_a_loaded_head_or_once_done(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1")])
        self.run_move(self.window(fake), [EMPTY] * 4)
        self.run_move(self.window(fake, moved=True), [head(), EMPTY, EMPTY, EMPTY])   # cloud_links_moved has it
        self.assertEqual((fake.patches, self.marked), ([], []))

    def test_a_head_that_does_not_say_what_it_holds_yet_waits(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1"), spool(2, "Snapmaker U1 T2")])
        svc = self.window(fake)
        self.run_move(svc, [head(), dict(head(), type=""), EMPTY, EMPTY])   # T2 loaded, its material not read yet
        self.assertEqual((fake.patches, self.marked, svc.target.name), ([], [], OLD))

    def test_a_head_that_never_says_what_it_holds_is_left_out_in_the_end(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1"), spool(2, "Snapmaker U1 T2")])
        svc = self.window(fake)
        for _ in range(service.MOVE_PATIENCE + 1):
            svc._moved[SN1] = 0.0
            self.run_move(svc, [head(), dict(head(), type=""), EMPTY, EMPTY])
        self.assertEqual(fake.locations(), {1: settings.cloud_label(SN1) + " T1", 2: "Snapmaker U1 T2"})
        self.assertEqual(self.marked, [SN1])

    def test_a_target_made_after_the_move_uses_the_own_name(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1")])
        svc = self.window(fake)
        self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])
        later = service.Target(snapcloud.HOST, "%s@me#1" % SN1, OLD, URL, serial=SN1,
                               moved_to=settings.cloud_label(SN1))   # the setting wasn't saved (another window)
        with mock.patch.object(svc, "load_spool_cache"):
            svc.set_target(later)
        self.assertEqual((svc.target.name, svc.target.moved_to), (settings.cloud_label(SN1), ""))

    def test_a_failing_spoolman_or_marker_never_breaks_the_status_loop(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1")])
        svc = self.window(fake)
        with mock.patch.object(svc, "_read_spool_cache", side_effect=RuntimeError("broken cache")):
            self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])   # no exception
        self.assertEqual(fake.patches, [])
        svc._moved[SN1], svc.on_moved = 0.0, mock.Mock(side_effect=OSError("disk full"))
        self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])
        self.assertEqual(svc.target.name, settings.cloud_label(SN1))

    def test_a_job_sent_before_the_move_is_booked_on_the_moved_spool(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1")])
        svc = self.window(fake)
        job = svc.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": 3.0}], host=snapcloud.host_for(SN1),
                               options={"spoolman_url": URL, "printer_name": OLD, "others": ("Workshop U1",)})
        self.run_move(svc, [head(), EMPTY, EMPTY, EMPTY])
        views = [sm.spool_view(x) for x in fake.client(URL).spools()]
        found = sm.bindings_from_locations(views, job.printer_name, job.others)
        found = {**found, **sm.bindings_from_locations(views, settings.cloud_label(SN1), job.others)}
        self.assertEqual(found, {0: 1})
        uses = []
        client = types.SimpleNamespace(via_moonraker=False, printer_spoolman=False, connect=lambda: {},
                                       spools=fake.client(URL).spools, use_weight=lambda sid, g: uses.append((sid, g)))
        with mock.patch.object(service.sm, "Spoolman", lambda url, c: client), \
                mock.patch.object(svc, "client_factory", lambda host, key: object()), \
                mock.patch.object(svc, "_job_on_extended", lambda job, c: False):
            svc._book(job)
        self.assertEqual(uses, [(1, 3.0)])

    def test_a_failed_move_is_tried_again_later(self):
        fake = FakeSpoolman([spool(1, "Snapmaker U1 T1"), spool(2, "Snapmaker U1 T2")])
        svc = self.window(fake)
        fail = [True]

        def before(sid):
            if sid == 2 and fail[0]:
                fail[0] = False
                raise sm.SpoolmanError("timed out")
        fake.before_patch = before
        self.run_move(svc, [head(), head(), EMPTY, EMPTY])
        self.assertEqual(self.marked, [])
        svc._moved[SN1] = 0.0   # the retry is due
        self.run_move(svc, [head(), head(), EMPTY, EMPTY])
        self.assertEqual(self.marked, [SN1])
        self.assertEqual(set(fake.locations().values()), {settings.cloud_label(SN1) + " T1",
                                                          settings.cloud_label(SN1) + " T2"})


class PluginTargetTests(unittest.TestCase):
    """The tab's target and a cloud print's booking use the U1's own location."""

    @classmethod
    def setUpClass(cls):
        import pathlib
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        import fakes
        fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.page = self.ns["U1ControlPage"]()
        self.store = self.ns["get_store"](self.page)
        self.store.update({"snapmaker_cloud": True, "cloud_printer": {"sn": SN1, "id": "42", "name": "Shop"},
                           "host": "10.0.0.5"})

    def target(self):
        with mock.patch.dict(self.ns, {"cloud_use": lambda cfg: "%s@me#1" % SN1}):
            return self.page._target()

    def test_the_cloud_u1_moves_to_its_own_label_once(self):
        self.store.update({"host": "", "printers": [{"name": "Workshop", "host": "10.0.0.9", "api_key": ""}]})
        with mock.patch.dict(self.ns, {"preset_address": mock.Mock(side_effect=ValueError("no preset"))}):
            target = self.target()   # the LAN U1s are named otherwise: its spools at the shared name are its own
            self.assertEqual((target.name, target.serial, target.moved_to), (OLD, SN1, settings.cloud_label(SN1)))
            self.assertEqual(target.others, ("Workshop U1",))   # the LAN U1's spools are never its own
            self.ns["_cloud_links_moved"](SN1)
            self.assertEqual((self.target().name, self.target().moved_to), (settings.cloud_label(SN1), ""))

    def test_a_lan_u1_with_the_shared_name_keeps_its_spools(self):
        target = self.target()   # the U1 at 10.0.0.5 uses the printer name setting too: nothing moves
        self.assertEqual((target.name, target.moved_to), (settings.cloud_label(SN1), ""))
        self.assertEqual(target.others, (OLD,))
        self.assertIn(SN1, self.store.effective()["cloud_links_moved"])   # kept: another preset later changes nothing
        self.store.update({"host": ""})
        with mock.patch.dict(self.ns, {"preset_address": mock.Mock(side_effect=ValueError("no preset"))}):
            self.assertEqual((self.target().name, self.target().moved_to), (settings.cloud_label(SN1), ""))

    def test_settings_that_cannot_be_saved_never_stop_the_tab(self):
        with mock.patch.object(type(self.store), "update", mock.Mock(side_effect=OSError("disk full"))):
            target = self.target()
        self.assertEqual(target.name, settings.cloud_label(SN1))

    def test_signed_out_the_optional_gateway_keeps_the_printer_name_and_every_link(self):
        self.store.update({'snapmaker_gateway': True})
        with mock.patch.dict(self.ns, {"cloud_use": lambda cfg: ""}):
            target = self.page._target()
        self.assertEqual((target.name, target.moved_to, target.others), (OLD, "", ()))

    def test_a_cloud_print_books_by_the_name_its_tab_uses(self):
        cfg = self.store.effective()   # no preset read: a print's thread may not read them
        with mock.patch.dict(self.ns, {"preset_address": mock.Mock(side_effect=AssertionError("preset read"))}):
            self.assertEqual(self.ns["job_label"](snapcloud.host_for(SN1), "Workshop", cfg), OLD)
            self.assertEqual(self.ns["job_label"]("10.0.0.5", "Workshop", cfg), "Workshop U1")
            cfg = {**cfg, "cloud_links_moved": [SN1]}
            self.assertEqual(self.ns["job_label"](snapcloud.host_for(SN1), "Workshop", cfg), settings.cloud_label(SN1))


class SignOutAcrossWindowsTests(unittest.TestCase):
    """Two Account objects on one file stand for two OrcaSlicer processes."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "data", "snapmaker_account.json")
        self.server, self.now = FakeServer(), [1000.0]
        self.server.on("/api/oauth2/token", token_answer())
        self.one = self.make()
        self.one.sign_in("me@example.com", PASSWORD)
        self.two = self.make()
        self.server.requests.clear()
        self.server.routes.clear()

    def make(self):
        return snapid.Account(self.path, opener=self.server, clock=lambda: self.now[0])

    def test_a_sign_out_in_one_window_signs_the_other_out(self):
        self.assertTrue(self.two.signed_in)
        self.one.sign_out()
        self.assertFalse(self.two.signed_in)
        with self.assertRaises(snapid.SignedOut):
            self.two.devices()
        self.assertEqual(self.server.requests, [])   # its old token is never sent

    def test_a_refresh_racing_a_sign_out_never_signs_back_in(self):
        self.now[0] += 7200   # two's token is due for renewal
        self.two.signed_in   # noqa: B018  (two read the file before one signs out)
        real = self.server.open

        def open_(req, timeout=None):
            answer = real(req, timeout)
            if req.full_url.endswith("/oauth2/token"):
                self.one.sign_out()   # while two waits for Snapmaker's answer
            return answer
        self.two._open = open_
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.two", "refresh-two"))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        with self.assertRaises(snapid.SignedOut):
            self.two.devices()
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(self.two.signed_in)
        self.assertFalse(self.make().signed_in)   # a restart stays signed out

    def test_a_refresh_by_the_other_window_is_used_not_repeated(self):
        self.now[0] += 7200
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.two", "refresh-two"))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        self.one.devices()
        self.server.requests.clear()
        self.two.devices()
        self.assertEqual([r["path"] for r in self.server.requests], ["/api/user/device/list"])
        self.assertEqual(self.server.requests[0]["headers"]["authorization"], "Bearer eyJaccess.two")

    def test_a_refused_old_refresh_token_does_not_sign_the_other_window_out(self):
        self.now[0] += 7200
        self.two.signed_in   # noqa: B018
        real = self.server.open

        def open_(req, timeout=None):
            if req.full_url.endswith("/oauth2/token") and urllib_form(req).get("refresh_token") == REFRESH:
                self.one._write({**self.one._data, "access_token": "eyJaccess.one2", "refresh_token": "refresh-one2",
                                 "expires_at": self.now[0] + 3600})   # one renewed first: the old token is spent
            return real(req, timeout)
        self.two._open = open_
        self.server.on("/api/oauth2/token", (400, {"error": "invalid_grant"}))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        self.assertEqual(self.two.devices(), [])
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(self.server.requests[-1]["headers"]["authorization"], "Bearer eyJaccess.one2")

    def test_two_windows_due_at_once_refresh_once_and_neither_signs_out(self):
        self.now[0] += 7200   # both windows' token is due; Snapmaker spends a refresh token once used
        self.two.signed_in   # noqa: B018
        started, release = threading.Event(), threading.Event()
        real = self.server.open

        def slow(req, timeout=None):   # one's renewal is under way while two wants one too
            if req.full_url.endswith("/oauth2/token"):
                started.set()
                release.wait(10)
            return real(req, timeout)
        self.one._open = slow
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.two", "refresh-two"),
                       (400, {"error": "invalid_grant"}))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        first = threading.Thread(target=self.one.devices)
        first.start()
        self.assertTrue(started.wait(10))
        second = threading.Thread(target=self.two.devices)
        second.start()
        release.set()
        first.join(10)
        second.join(30)
        self.assertEqual([r["path"] for r in self.server.requests].count("/api/oauth2/token"), 1)
        self.assertTrue(os.path.exists(self.path))
        self.assertTrue(self.one.signed_in and self.two.signed_in)
        self.assertEqual(self.server.requests[-1]["headers"]["authorization"], "Bearer eyJaccess.two")

    def test_reading_the_sign_in_never_waits_on_a_refresh(self):
        took = threading.Event()
        hold = threading.Thread(target=lambda: (self.two._lock.acquire(), took.set(), time.sleep(1),
                                                self.two._lock.release()))
        hold.start()
        took.wait(5)
        started = time.monotonic()
        self.assertTrue(self.two.signed_in)
        self.assertLess(time.monotonic() - started, 0.5)
        hold.join()

    def test_a_refresh_that_cannot_have_the_file_says_busy_and_spends_nothing(self):
        self.now[0] += 7200
        with mock.patch.object(snapid, "REFRESH_WAIT", 0.05), \
                mock.patch.object(snapid.locks, "_try", lambda f: False):
            with self.assertRaises(snapid.Unreachable):
                self.two.devices()
        self.assertEqual(self.server.requests, [])
        self.assertTrue(self.two.signed_in)

    def test_a_folder_without_a_lock_file_still_renews(self):
        self.now[0] += 7200
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.two", "refresh-two"))
        self.server.on("/api/user/device/list", (200, {"code": 200, "data": []}))
        with mock.patch.object(snapid.locks, "_open", mock.Mock(side_effect=OSError("read-only"))):
            self.assertEqual(self.two.devices(), [])
        self.assertEqual(self.server.requests[-1]["headers"]["authorization"], "Bearer eyJaccess.two")

    def test_a_file_being_replaced_is_read_again_later(self):
        with mock.patch.object(self.two, "_load", return_value=({}, False)):
            self.one.sign_out()
            self.assertTrue(self.two.signed_in)   # can't tell yet: keeps what it has, asks again
        self.assertFalse(self.two.signed_in)

    def test_a_sign_in_in_the_other_window_is_taken_up(self):
        self.one.sign_out()
        self.assertFalse(self.two.signed_in)
        self.server.on("/api/oauth2/token", token_answer("eyJaccess.b", "refresh-b"))
        self.one.sign_in("b@example.com", PASSWORD)
        self.assertTrue(self.two.signed_in)
        self.assertEqual(self.two.email, "b@example.com")

    def test_a_cloud_session_ends_when_another_window_signs_out(self):
        link = cloudlink.Link(self.two, SN1, "")
        self.addCleanup(link.close)
        link._check_account()
        self.assertEqual(link.identity, self.one.identity)
        self.one.sign_out()
        with self.assertRaises(snapid.SignedOut):
            link._check_account()
        self.assertTrue(link._closed)
        self.assertEqual(ACCESS, "eyJaccess.token.one")


def urllib_form(req):
    import urllib.parse
    return dict(urllib.parse.parse_qsl((req.data or b"").decode()))


class UnchosenCloudJobExpiryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_job_of_a_cloud_u1_that_is_not_chosen_times_out(self):
        notices = []
        svc = service.Service(notices.append, log=lambda m: None, ledger_path=os.path.join(self.dir, "ledger.json"))
        self.addCleanup(svc.close)
        host = snapcloud.host_for(SN1)
        job = svc.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": 3.0}], host=host,
                               options={"spoolman_url": URL, "printer_name": "Shop"})
        fresh = svc.remember_job("new.gcode", {0: 0}, [{"index": 0, "weight": 3.0}], host=host,
                                 options={"spoolman_url": URL, "printer_name": "Shop"})
        job.created -= usage.JOB_TTL + 1
        rounds = [0]

        def wait(timeout):   # one tracker round, then stop
            rounds[0] += 1
            return rounds[0] > 1
        with mock.patch.object(svc._closing, "wait", wait), mock.patch.object(cloudlink, "current", lambda: types.SimpleNamespace(link=types.SimpleNamespace(sn=SN2))):
            svc._track()
        self.assertEqual(svc.ledger.pending(), [fresh])
        self.assertEqual([m["text"] for m in notices if m.get("type") == "notice"],
                         ["u1control stopped waiting for part.gcode to finish; its filament use was not recorded."])


if __name__ == "__main__":
    unittest.main()
