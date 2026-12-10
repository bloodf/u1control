"""Review round 4: every cloud U1's own Spoolman location stays its own (other printers, other cloud U1s and its
own booking never take another's spool), booking retries time out, a changed head colour rebinds, a stale or
another printer's link is never cleared, a mistyped Spoolman URL never stops the status, and turning Snapmaker
Cloud off and on again keeps the preset's U1. Fakes only: no printer, no Spoolman, no Snapmaker Cloud."""

import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
import snapcloud  # noqa: E402
import spoolman as sm  # noqa: E402
import usage  # noqa: E402
from test_owner_items_3 import OLD, SN1, SN2, URL, FakeSpoolman, head, spool  # noqa: E402
from test_review_cov_plugin import _artifact  # noqa: E402


class OtherCloudU1Tests(unittest.TestCase):
    def test_every_moved_cloud_u1_is_a_known_printer(self):
        cfg = {"printer_name": "Workshop U1", "printers": [], "cloud_printer": {"sn": SN2},
               "cloud_links_moved": [SN1, SN2]}
        known = settings.printer_locations(cfg, "10.0.0.5")
        self.assertEqual([p["name"] for p in known],
                         ["Workshop U1", settings.cloud_label(SN2), settings.cloud_label(SN1)])
        theirs = {"id": 10, "location": settings.cloud_label(SN1) + " T1"}
        for here in ("10.0.0.5", snapcloud.host_for(SN2)):   # a LAN U1, and the other cloud U1
            self.assertEqual(sm.bindings_from_locations([theirs], "Workshop U1",
                                                        settings.other_labels(known, here)), {}, here)


class BookingTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.notices = []
        self.svc = service.Service(self.notices.append, log=lambda m: None,
                                   ledger_path=os.path.join(self.dir, "ledger.json"))
        self.addCleanup(self.svc.close)

    def book(self, fake, job):
        uses = []
        client = types.SimpleNamespace(via_moonraker=False, printer_spoolman=False, connect=lambda: {},
                                       spools=fake.client(URL).spools, use_weight=lambda sid, g: uses.append((sid, g)))
        with mock.patch.object(service.sm, "Spoolman", lambda url, c: client), \
                mock.patch.object(self.svc, "client_factory", lambda host, key: object()), \
                mock.patch.object(self.svc, "_job_on_extended", lambda job, c: False):
            self.svc._book(job)
        return uses

    def test_the_exact_location_beats_a_newer_spool_that_only_ends_in_u1(self):
        fake = FakeSpoolman([spool(1, OLD + " T2"), dict(spool(2, "Garage U1 T2"), last_used="2026-12-09")])
        job = self.svc.remember_job("part.gcode", {0: 1}, [{"index": 0, "weight": 4.0}], host=snapcloud.host_for(SN1),
                                    options={"spoolman_url": URL, "printer_name": OLD, "others": ()})
        self.assertEqual(self.book(fake, job), [(1, 4.0)])

    def test_a_booking_that_keeps_waiting_times_out(self):
        sent = time.time()
        job = self.svc.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": 3.0}], host=snapcloud.host_for(SN1),
                                    options={"spoolman_url": URL, "printer_name": OLD})
        ledger = self.svc.ledger
        with ledger.lock:   # finished, as observe leaves it: being booked
            del ledger.jobs[next(k for k, j in ledger.jobs.items() if j is job)]
            ledger.jobs[("booking", job.id)], job.booking = job, True
        first_wait = sent + usage.JOB_TTL - 60   # a long print: it finished just before JOB_TTL after it was sent
        ledger.retry_later(job, now=first_wait)   # Spoolman didn't answer, or another cloud U1 is chosen
        self.assertEqual(ledger.stale(now=first_wait + 3600), [])   # measured from the first wait, not the send
        reread = usage.Job.from_dict(job.to_dict())
        self.assertEqual(reread.waiting_since, first_wait)   # kept across a restart
        late = first_wait + usage.JOB_TTL + 1
        self.assertEqual(ledger.due(now=late), [])   # never retried forever
        self.assertEqual(ledger.stale(now=late), [job])
        self.assertEqual(ledger.pending(), [])

    def test_links_from_an_earlier_session_are_not_frozen_into_a_job(self):
        self.svc.target = service.Target("10.0.0.5", name="Workshop U1", spoolman_url=URL)
        self.svc.firmware = {"kind": "stock", "version": "1"}
        self.svc.bindings, self.svc.links_cached = {0: 7}, True   # spool_cache.json: a spool may be swapped since
        job = self.svc.remember_job("a.gcode", {0: 0}, [{"index": 0, "weight": 1.0}])
        self.assertIsNone(job.bindings)   # the booking reads Spoolman itself
        self.svc.links_cached = False   # Spoolman read this session
        job = self.svc.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": 1.0}])
        self.assertEqual(job.bindings, {0: 7})


class LinkTests(unittest.TestCase):
    def test_a_different_colour_of_the_same_material_is_not_the_same_spool(self):
        red = {"type": "PLA", "colour": "#FF0000", "vendor": "Generic"}
        for colour in ("#0000FF", "#000000", "#FF8800"):
            self.assertGreaterEqual(sm.match_score(red, {"material": "PLA", "colour": colour, "vendor": "Generic"}),
                                    service.SAME_SPOOL, colour)
        self.assertLess(sm.match_score(red, {"material": "PLA", "colour": "#FE0101", "vendor": "Generic"}),
                        service.SAME_SPOOL)

    def test_unlink_never_clears_a_spool_another_printer_took(self):
        fake = FakeSpoolman([spool(10, "Garage U1 T1")])   # taken after this window read its list
        svc = service.Service(lambda m: None, log=lambda m: None)
        self.addCleanup(svc.close)
        svc.target = service.Target("10.0.0.5", name="Workshop U1", spoolman_url=URL, others=("Garage U1",))
        svc.firmware, svc.bindings = {"kind": "stock", "version": "1"}, {0: 10}
        with mock.patch.object(service.sm, "Spoolman", fake.client), mock.patch.object(svc, "_ctx",
                                                                                     return_value=(0, None, svc.target)):
            svc.cmd_unbind_spool(0)
            self.assertEqual(fake.patches, [])
            fake.spools[10]["location"] = "Workshop U1 T1"
            svc.bindings = {0: 10}
            svc.cmd_unbind_spool(0)
        self.assertEqual(fake.patches, [(10, "")])

    def test_a_mistyped_spoolman_url_is_no_address_not_an_error(self):
        self.assertEqual(sm.Spoolman("http://[192.168.1.5:7912").url, "")


class PluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _artifact()

    def load(self, preset):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.storage, True)
        self.orca = fakes.install_orca(storage=self.storage, preset=preset)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        return self.ns

    def test_a_cloud_u1_never_takes_another_cloud_u1s_spools(self):
        ns = self.load({"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        store = ns["get_store"](None)
        store.update({"snapmaker_cloud": True, "cloud_printer": {"sn": SN2, "id": "43", "name": "Two"},
                      "cloud_links_moved": [SN1], "printers": [{"name": "Workshop", "host": "10.0.0.9", "api_key": ""}]})
        page = ns["U1ControlPage"]()
        with mock.patch.dict(ns, {"cloud_use": lambda cfg: "%s@me#1" % SN2,
                                  "preset_address": mock.Mock(side_effect=ValueError("no preset"))}):
            target = page._target()
        self.assertIn(settings.cloud_label(SN1), target.others)
        self.assertNotIn(settings.cloud_label(SN2), target.others)

    def test_a_cloud_print_before_the_tab_opened_uses_its_own_name_beside_a_lan_u1_with_the_shared_one(self):
        ns = self.load({"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        cfg = {"printer_name": OLD, "printers": [], "cloud_printer": {"sn": SN1}, "cloud_links_moved": []}
        known = settings.printer_locations(cfg, "10.0.0.5")   # the LAN U1 there uses the shared name
        self.assertEqual(ns["job_label"](snapcloud.host_for(SN1), "", cfg, known), settings.cloud_label(SN1))
        self.assertEqual(ns["job_label"](snapcloud.host_for(SN1), "", cfg, known[1:]), OLD)   # no such LAN U1

    def test_a_worker_thread_publishing_locations_never_reads_the_presets(self):
        import threading
        ns = self.load({"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        link = types.SimpleNamespace(presence=types.SimpleNamespace(locations=None))
        ns["publish_locations"]({"printer_name": OLD, "printers": []}, link)   # UI thread: read, and remembered
        self.assertEqual(link.presence.locations, [{"host": "10.0.0.5", "name": OLD}])
        self.orca.host.preset_bundle = mock.Mock(side_effect=AssertionError("preset read off the UI thread"))
        worker = threading.Thread(target=ns["publish_locations"], args=({"printer_name": OLD, "printers": []}, link))
        link.presence.locations = None
        worker.start()
        worker.join(10)
        self.assertEqual(link.presence.locations, [{"host": "10.0.0.5", "name": OLD}])   # as last read there

    def test_cloud_on_off_on_points_the_preset_at_the_bridge_again(self):
        ns = self.load({"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        ns["_bridge"] = types.SimpleNamespace(port=8766, stop=lambda: None)
        store = ns["get_store"](None)
        store.update({"auto_add_pipeline": True, "host": "10.0.0.5", "snapmaker_cloud": True,
                      "cloud_printer": {"sn": SN1, "id": "4"}})
        on = ns["host_plan"](store.effective())
        self.assertEqual(on[2], ns["BRIDGE_ADDED"])
        self.assertEqual(ns["apply_host"](on), "My U1")
        store.update({"snapmaker_cloud": False})
        off = ns["host_plan"](store.effective())
        self.assertEqual((off[1]["print_host"], off[2]), ("10.0.0.5", ns["BRIDGE_REMOVED"]))
        ns["apply_host"](off)
        store.update({"snapmaker_cloud": True})
        again = ns["host_plan"](store.effective())
        self.assertIsNotNone(again)   # not taken for done: Print goes to the cloud U1 again
        self.assertEqual(again[2], ns["BRIDGE_ADDED"])

if __name__ == "__main__":
    unittest.main()
