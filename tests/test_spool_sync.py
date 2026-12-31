"""Spool links shared with Spooler: a location Spooler writes is read here (a renamed printer included), a link
made here moves this plugin's presence "links" so Spooler re-reads at once, and the page's Spoolman refresh setting."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
import peers  # noqa: E402
from unittest import mock  # noqa: E402
from service import Service, Target  # noqa: E402
import settings  # noqa: E402
import spoolman as sm  # noqa: E402
from test_unified import spooler_presence  # noqa: E402

NOW = 1_800_000_000.0


def spool(sid, location, last_used=""):
    return {"id": sid, "location": location, "last_used": last_used}


class SpoolerWrittenLocations(unittest.TestCase):
    def test_spooler_format_is_read(self):
        # Spooler's Assign writes "<printer model> T<n>".
        self.assertEqual(sm.bindings_from_locations([spool(7, "Snapmaker U1 T2")], "Snapmaker U1"), {1: 7})

    def test_renamed_printer_still_reads_spoolers_link(self):
        name = settings.printer_label("Workshop")   # stored as "Workshop U1"
        self.assertEqual(sm.bindings_from_locations([spool(7, "Snapmaker U1 T3")], name), {2: 7})

    def test_own_name_wins_over_model_name(self):
        spools = [spool(7, "Snapmaker U1 T1", "2026-01-02"), spool(8, "Workshop U1 T1", "2026-01-01")]
        self.assertEqual(sm.bindings_from_locations(spools, "Workshop U1"), {0: 8})

    def test_written_here_is_what_spooler_reads(self):
        # Spooler reads "<name> T<n>" for any name ending in "U1"; u1control writes that form.
        self.assertEqual(sm.LOCATION_FMT % ("Workshop U1", 2), "Workshop U1 T2")


class RefreshSetting(unittest.TestCase):
    def store(self):
        d = tempfile.mkdtemp()
        return settings.Store(os.path.join(d, "s.json"))

    def test_default_is_30(self):
        self.assertEqual(self.store().effective()["spoolman_refresh_s"], 30)

    def test_range_and_off(self):
        st = self.store()
        for value, want in ((10, 10), (300, 300), (0, 0), (9, 0), (301, 0), (True, 0), ("30", 0), (45, 45)):
            st.update({"spoolman_refresh_s": 0})
            self.assertEqual(st.update({"spoolman_refresh_s": value})["spoolman_refresh_s"], want, value)

    def test_bad_stored_value_falls_back(self):
        st = self.store()
        st._write({"spoolman_refresh_s": 5})
        self.assertEqual(st.effective()["spoolman_refresh_s"], 30)


class LinksSignal(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.now = NOW
        self.link = peers.SpoolerLink(self.root, "1.0", log=lambda *_: None, clock=lambda: self.now)

    def test_presence_carries_links_and_moves_on_change(self):
        self.assertEqual(self.link.presence.doc()["links"], 0)
        self.now += 1
        self.link.links_changed()
        self.assertEqual(self.link.presence.doc()["links"], int((NOW + 1) * 1000))

    def test_spoolers_links_are_read(self):
        os.makedirs(os.path.join(self.root, "spooler"))
        with open(os.path.join(self.root, "spooler", "presence.json"), "w") as f:
            json.dump(spooler_presence(ts=NOW, links=1234), f)
        self.assertEqual(self.link.spooler()["links"], 1234)

    def test_older_spooler_without_links(self):
        os.makedirs(os.path.join(self.root, "spooler"))
        with open(os.path.join(self.root, "spooler", "presence.json"), "w") as f:
            json.dump(spooler_presence(ts=NOW), f)
        self.assertEqual(self.link.spooler()["links"], 0)


class ServiceSync(unittest.TestCase):
    """Against the fake U1 and its fake Spoolman: Spoolman's locations are the only link store."""

    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.svc = Service(lambda m: None, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host, name="Workshop U1", spoolman_url="http://" + self.fake.host))
        self.svc.cmd_connect()
        self.svc.peers = mock.Mock()

    def test_a_link_spooler_wrote_shows_on_the_next_read(self):
        self.svc.cmd_spools()
        self.assertNotIn(2, self.svc.bindings)
        self.fake.spools[0]["location"] = "Snapmaker U1 T3"   # Spooler's Assign, with the model name
        self.assertEqual(self.svc.cmd_spools()["bindings"].get("2"), self.fake.spools[0]["id"])

    def test_link_and_unlink_here_tell_spooler(self):
        sid = self.fake.spools[0]["id"]
        self.svc.cmd_bind_spool(1, sid, reset_pa=True)
        self.assertEqual(self.svc.peers.links_changed.call_count, 1)
        self.assertEqual(next(s for s in self.fake.spools if s["id"] == sid)["location"], "Workshop U1 T2")
        self.svc.cmd_unbind_spool(1)
        self.assertEqual(self.svc.peers.links_changed.call_count, 2)


class MirrorSettingStore(unittest.TestCase):
    def test_mirror_switch_is_kept_and_applies_in_both_modes(self):
        """U1-021: its own switch on Settings > Connection & Spoolman, not an Automagic step; an Expert choice
        made before it moved is kept."""
        self.assertNotIn("spoolman_mirror_location", [a[0] for a in settings.AUTOMATIONS])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.json")
            with open(path, "w") as f:
                json.dump({"mode": "expert", "spoolman_mirror_location": True}, f)
            store = settings.Store(path)
            for mode in ("automagic", "expert"):
                self.assertIs(store.update({"mode": mode})["spoolman_mirror_location"], True, mode)
            self.assertIs(store.update({"mode": "automagic", "spoolman_mirror_location": False})
                          ["spoolman_mirror_location"], False)
            self.assertIs(store.update({"spoolman_mirror_location": "yes"})["spoolman_mirror_location"], False)
            self.assertIs(store.update({"spoolman_mirror_location": True})["spoolman_mirror_location"], True)


class ExtendedLocationMirror(unittest.TestCase):
    """spoolman_mirror_location: Extended Firmware's filament_spool_id copied to Spoolman's location on each status,
    whoever changed it (this page, an RFID/NFC scan, the touchscreen). Best effort: never breaks the status loop."""

    NAME = "Workshop #1 (A/B) U1"

    def _setup(self, mirror=True, name=NAME):
        fake = fakes.FakePrinter(extended=True, version="2.0.0.205-paxx12")
        self.addCleanup(fake.close)
        self.logs = []
        svc = Service(lambda m: None, log=self.logs.append)
        self.addCleanup(svc.close)
        svc.set_target(Target(fake.host, name=name, spoolman_url="http://" + fake.host,
                              spoolman_mirror_location=mirror))
        svc.cmd_connect()
        self.assertEqual(svc.firmware["kind"], "extended")
        self.fake, self.svc = fake, svc
        return fake, svc

    def status(self, ids):
        self.fake.task["filament_spool_id"] = list(ids)
        self.svc._push_status()

    def loc(self, sid):
        return next(s for s in self.fake.spools if s["id"] == sid)["location"]

    def set_loc(self, sid, location):
        next(s for s in self.fake.spools if s["id"] == sid)["location"] = location

    def slot(self, head):
        return "%s T%d" % (self.NAME, head)

    def test_off_by_default_writes_nothing(self):
        self.assertFalse(Target("h").spoolman_mirror_location)
        fake, svc = self._setup(mirror=False)
        self.set_loc(7, "Drawer")
        self.status([0, 0, 7, 0])
        svc.cmd_bind_spool(1, 9, reset_pa=True)
        self.assertEqual(fake.patches, [])

    def test_mirroring_never_moves_a_duplicate_catalogue_entry(self):
        fake, svc = self._setup()
        self.set_loc(7, "Drawer")
        fake.spools.append(dict(next(s for s in fake.spools if s["id"] == 7), location="Shelf"))
        self.status([0, 0, 7, 0])
        self.assertEqual(fake.patches, [])
        self.assertEqual(self.loc(7), "Drawer")
        fake.spools.pop()
        svc.mirror_retry_at = 0
        self.status([0, 0, 7, 0])
        self.assertEqual(self.loc(7), self.slot(3))

    def test_rfid_scan_on_the_printer_is_mirrored(self):
        # nothing from this page: the head's id changed on the U1 itself (NFC scan, touchscreen)
        fake, svc = self._setup()
        self.set_loc(7, "Drawer")
        self.status([0, 0, 7, 0])
        self.assertEqual(self.loc(7), self.slot(3))
        self.assertEqual(svc.bindings, {2: 7})

    def test_replace_moves_the_location_and_clears_the_old_spool(self):
        fake, svc = self._setup()
        self.status([0, 0, 7, 0])
        self.status([0, 0, 9, 0])
        self.assertEqual(self.loc(7), "")
        self.assertEqual(self.loc(9), self.slot(3))

    def test_unbind_clears_only_while_the_location_still_names_that_head(self):
        fake, svc = self._setup()
        self.status([7, 0, 9, 0])
        self.set_loc(7, "Drybox")   # moved by hand in Spoolman meanwhile
        self.status([0, 0, 0, 0])
        self.assertEqual(self.loc(7), "Drybox")
        self.assertEqual(self.loc(9), "")

    def test_spool_moved_to_another_head_keeps_its_new_location(self):
        fake, svc = self._setup()
        self.status([0, 0, 7, 0])
        self.status([0, 0, 0, 7])
        self.assertEqual(self.loc(7), self.slot(4))

    def test_initial_snapshot_keeps_orphan_and_other_printer_locations(self):
        fake, svc = self._setup()
        self.set_loc(9, self.slot(1))          # stale: this U1's T1, which now reports spool 7
        self.set_loc(11, "Garage U1 T1")       # another U1's T1: not ours
        self.status([7, 0, 0, 0])
        self.assertEqual((self.loc(7), self.loc(9), self.loc(11)), (self.slot(1), self.slot(1), "Garage U1 T1"))

    def test_empty_head_keeps_a_location_written_elsewhere(self):
        # Spooler may assign a spool to an empty head by location; with no id on the head there is nothing to mirror
        fake, svc = self._setup()
        self.set_loc(9, self.slot(2))
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(9), self.slot(2))

    def test_unchanged_ids_write_nothing_again(self):
        fake, svc = self._setup()
        self.set_loc(7, self.slot(1))
        self.status([7, 0, 0, 0])
        self.status([7, 0, 0, 0])
        self.assertEqual(fake.patches, [])   # already right: no PATCH, and no read loop on every status

    def test_page_bind_and_unbind_still_go_through_the_printer(self):
        fake, svc = self._setup()
        svc.cmd_bind_spool(2, 7, reset_pa=True)
        self.assertEqual(fake.scripts[-1], "SET_SPOOL_ID CHANNEL=2 SPOOL_ID=7")
        self.status([0, 0, 7, 0])   # what the firmware then reports
        self.assertEqual(self.loc(7), self.slot(3))
        svc.cmd_unbind_spool(2)
        self.assertEqual(fake.scripts[-1], "SET_SPOOL_ID CHANNEL=2 SPOOL_ID=0")
        self.status([0, 0, 0, 0])
        self.assertEqual(self.loc(7), "")

    def test_spoolman_down_never_breaks_status_or_binding_and_retries_later(self):
        fake, svc = self._setup()
        published = []
        svc.publish = published.append
        with mock.patch.object(sm.Spoolman, "spools", side_effect=sm.SpoolmanError("down")):
            self.status([0, 0, 7, 0])
            self.status([0, 0, 7, 0])
        self.assertEqual(svc.bindings, {2: 7})
        self.assertTrue(published and published[-1]["type"] == "status")
        self.assertEqual(self.loc(7), "")
        self.assertEqual(sum("mirror" in m for m in self.logs), 1)   # said once per outage
        self.status([0, 0, 7, 0])
        self.assertEqual(self.loc(7), "", "waits out the back-off")
        svc.mirror_retry_at = 0.0
        self.status([0, 0, 7, 0])
        self.assertEqual(self.loc(7), self.slot(3), "first snapshot: synchronized once Spoolman answers (U1-045)")
        self.status([0, 0, 9, 0])   # a new confirmed transition can reconcile normally
        self.assertEqual(self.loc(9), self.slot(3))

    def test_first_synchronization_is_retried_when_spoolman_fails_the_first_read(self):
        """U1-045: the first snapshot stays unbaselined until one Spoolman read succeeded."""
        fake, svc = self._setup()
        self.set_loc(7, "Drawer")
        real, calls = sm.Spoolman.spools, []

        def flaky(smc):
            calls.append(1)
            if len(calls) == 1:
                raise sm.SpoolmanError("still starting")
            return real(smc)
        with mock.patch.object(sm.Spoolman, "spools", flaky):
            self.status([7, 0, 0, 0])
            self.assertEqual(self.loc(7), "Drawer")
            self.assertIsNone(svc.mirrored)
            svc.mirror_retry_at = 0.0
            self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(1))
        self.assertEqual(svc.mirrored, (7, 0, 0, 0))

    def test_cmd_bind_spool_itself_survives_spoolman_down(self):
        fake, svc = self._setup()
        svc.cmd_spools()
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            svc.cmd_bind_spool(2, 7, reset_pa=True)
            self.status([0, 0, 7, 0])
        self.assertEqual(fake.scripts[-1], "SET_SPOOL_ID CHANNEL=2 SPOOL_ID=7")
        self.assertEqual(svc.bindings, {2: 7})

    def test_spool_spoolman_does_not_list_is_skipped(self):
        fake, svc = self._setup()
        self.status([0, 0, 404, 7])   # archived or deleted in Spoolman: no PATCH that would only fail
        self.assertEqual(self.loc(7), self.slot(4))
        self.assertFalse(any(sid == 404 for sid, _ in fake.patches))

    def test_turned_off_and_on_again_mirrors_what_changed_meanwhile(self):
        fake, svc = self._setup()
        self.status([7, 0, 0, 0])
        svc.set_target(Target(fake.host, name=self.NAME, spoolman_url="http://" + fake.host))   # setting off
        self.status([7, 0, 0, 0])
        self.set_loc(7, "Drawer")
        svc.set_target(Target(fake.host, name=self.NAME, spoolman_url="http://" + fake.host,
                              spoolman_mirror_location=True))
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(1))

    def test_target_change_mirrors_the_new_printer_from_scratch(self):
        fake, svc = self._setup()
        self.status([7, 0, 0, 0])
        svc.set_target(Target(fake.host, api_key="other", name=self.NAME, spoolman_url="http://" + fake.host,
                              spoolman_mirror_location=True))
        svc.cmd_connect()
        self.set_loc(7, "Drawer")
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(1))


    def test_unrelated_head_change_preserves_manual_location(self):
        self._setup()
        self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.status([7, 9, 0, 0])
        self.assertEqual(self.loc(7), "Shelf")
        self.assertEqual(self.loc(9), self.slot(2))

    def test_duplicate_id_is_not_mirrored_or_cleared(self):
        fake, _ = self._setup()
        self.set_loc(9, self.slot(1))
        self.status([7, 7, 0, 0])
        self.assertEqual(fake.patches, [])

    def test_initial_duplicate_then_unique_is_mirrored_once(self):
        self._setup()
        self.status([7, 7, 0, 0])
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(1))

    def test_initial_duplicate_unload_does_not_clear_manual_slot(self):
        self._setup()
        self.set_loc(7, self.slot(2))
        self.status([7, 7, 0, 0])
        self.status([0, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(2))

    def test_duplicate_recovery_does_not_replay_surviving_head(self):
        self._setup()
        self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.status([7, 7, 0, 0])
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), "Shelf")

    def test_incomplete_snapshot_does_not_clear_or_replay(self):
        fake, _ = self._setup()
        self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        before = list(fake.patches)
        self.status([7])
        self.status([7, 0, 0, 0])
        self.assertEqual(fake.patches, before)
        self.assertEqual(self.loc(7), "Shelf")

    def test_failed_assignment_then_manual_move_is_not_retried(self):
        self._setup()
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.svc.mirror_retry_at = 0.0
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), "Shelf")

    def test_retry_does_not_clear_new_manual_owner_after_assignment_cancelled(self):
        self._setup()
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.set_loc(9, self.slot(1))
        self.svc.mirror_retry_at = 0.0
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), "Shelf")
        self.assertEqual(self.loc(9), self.slot(1))

    def test_frozen_clear_cancelled_if_its_assignment_manually_moved(self):
        self._setup()
        self.set_loc(9, self.slot(1))
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.svc.mirror_retry_at = 0.0
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), "Shelf")
        self.assertEqual(self.loc(9), self.slot(1))

    def test_unrelated_transition_does_not_rediscover_manual_owner_for_old_retry(self):
        self._setup()
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.set_loc(9, self.slot(1))
        self.svc.mirror_retry_at = 0.0
        self.status([7, 0, 11, 0])
        self.assertEqual(self.loc(7), "Shelf")
        self.assertEqual(self.loc(9), self.slot(1))

    def test_new_transition_during_read_backoff_has_no_assignment_right(self):
        self._setup()
        with mock.patch.object(sm.Spoolman, "spools", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.status([7, 9, 0, 0])
        self.set_loc(9, "Shelf")
        self.svc.mirror_retry_at = 0.0
        self.status([7, 9, 0, 0])
        # U1-045: no read answered yet, so this is still the first synchronization, of the latest snapshot
        self.assertEqual((self.loc(7), self.loc(9)), (self.slot(1), self.slot(2)))

    def test_failed_clear_retries_on_same_complete_snapshot(self):
        fake, svc = self._setup()
        self.status([7, 0, 0, 0])
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([0, 0, 0, 0])
        self.assertEqual(svc.mirror_clear, {7: 0})
        fake.patches.clear()
        svc.mirror_retry_at = 0.0
        self.status([0, 0, 0, 0])
        self.assertEqual(fake.patches, [(7, {"location": ""})])
        self.assertEqual(svc.mirror_clear, {})

    def test_failed_clear_is_abandoned_on_newer_complete_snapshot(self):
        fake, svc = self._setup()
        self.status([7, 0, 0, 0])
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([0, 0, 0, 0])
        self.assertEqual(svc.mirror_clear, {7: 0})
        fake.patches.clear()
        self.status([0, 9, 0, 0])
        self.assertEqual(svc.mirror_clear, {})
        svc.mirror_retry_at = 0.0
        self.status([0, 9, 0, 0])
        self.assertFalse(any(sid == 7 for sid, _ in fake.patches))
        self.assertEqual(self.loc(7), self.slot(1))

    def test_clear_retries_stay_bounded_during_long_outage(self):
        fake, svc = self._setup()
        with mock.patch.object(sm.Spoolman, "spools", side_effect=sm.SpoolmanError("down")):
            for start in range(100, 500, 4):
                self.status(list(range(start, start + 4)))
                self.assertLessEqual(len(svc.mirror_clear), 4)
                self.assertLessEqual(len(svc.mirror_assign), 4)
            self.status([0, 0, 0, 0])
            self.assertEqual(svc.mirror_clear, {})   # never baselined (no read answered): nothing of ours to clear
        fake.patches.clear()
        svc.mirror_retry_at = 0.0
        self.status([0, 0, 0, 0])
        self.assertEqual(fake.patches, [])

    def test_failed_clear_then_manual_move_is_preserved(self):
        self._setup()
        self.status([7, 0, 0, 0])
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([0, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.svc.mirror_retry_at = 0.0
        self.status([0, 0, 0, 0])
        self.assertEqual(self.loc(7), "Shelf")

    def test_failed_write_retries_with_known_unchanged_baseline(self):
        self._setup()
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.svc.mirror_retry_at = 0.0
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(1))

    def test_failed_initial_read_is_retried_as_the_first_synchronization(self):
        # U1-045 (owner decision): no baseline before a read answered, so no manual edit after it to keep
        self._setup()
        with mock.patch.object(sm.Spoolman, "spools", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.set_loc(7, "Shelf")
        self.svc.mirror_retry_at = 0.0
        self.status([7, 0, 0, 0])
        self.assertEqual(self.loc(7), self.slot(1))

    def test_failed_assignment_obsolete_before_retry(self):
        self._setup()
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([7, 0, 0, 0])
        self.status([0, 9, 0, 0])
        self.svc.mirror_retry_at = 0.0
        self.status([0, 9, 0, 0])
        self.assertNotEqual(self.loc(7), self.slot(1))
        self.assertNotEqual(self.loc(9), self.slot(2), "transition during backoff has no baseline")

    def test_spooler_assign_on_empty_head_kept_when_printer_loads_another_spool(self):
        # Spooler's Assign writes a location only on an empty head. A later printer load on that head mirrors the new
        # spool but does not take the location from the assigned one: it was never observed on the head.
        self._setup()
        self.status([7, 0, 0, 0])
        self.set_loc(9, self.slot(2))
        self.status([7, 11, 0, 0])
        self.assertEqual((self.loc(9), self.loc(11), self.loc(7)), (self.slot(2), self.slot(2), self.slot(1)))

    def test_spooler_assign_survives_unrelated_snapshots_and_retries(self):
        self._setup()
        self.status([7, 0, 0, 0])
        with mock.patch.object(sm.Spoolman, "set_location", side_effect=sm.SpoolmanError("down")):
            self.status([0, 0, 0, 0])
        self.set_loc(9, self.slot(1))   # Assign on the now-empty T1 while the clear of 7 waits
        self.svc.mirror_retry_at = 0.0
        self.status([0, 0, 0, 0])
        self.assertEqual((self.loc(7), self.loc(9)), ("", self.slot(1)))

    def test_head_swap_tracks_ids_not_iteration_order(self):
        self._setup()
        self.status([7, 9, 0, 0])
        self.status([9, 7, 0, 0])
        self.assertEqual(self.loc(7), self.slot(2))
        self.assertEqual(self.loc(9), self.slot(1))


if __name__ == "__main__":
    unittest.main()
