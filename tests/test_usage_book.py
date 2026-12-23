"""Recording an unconfirmed filament use in Spoolman by hand (cmd usage_book), v0.43.0.

Only entries no Spoolman call was made for ("restart": finished while OrcaSlicer was closed, "unseen") may be
recorded, once. Any entry whose call was tried may already be in Spoolman and is never offered. Spoolman is a fake.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402,F401
import spoolman as sm  # noqa: E402
import usage  # noqa: E402
from service import Service, Target  # noqa: E402
from test_corrections import MemClient  # noqa: E402
from test_multi_window import OtherWindow  # noqa: E402

SPOOLMAN = "http://owner:hidden@box:7912/site"


class BookSpoolman:
    """Spoolman for cmd_usage_book: a spool list, a use log, and errors to raise on connect or use."""
    urls, uses, spools, connect_error, use_error = [], [], {}, None, None

    def __init__(self, url="", moonraker=None, **_kw):
        BookSpoolman.urls.append(url)
        self.via_moonraker = False

    def connect(self):
        if BookSpoolman.connect_error:
            raise BookSpoolman.connect_error
        return {"via": "direct", "active_spool": None}

    def spool(self, sid):
        return dict(BookSpoolman.spools.get(sid) or {})

    def spools(self):
        return list(BookSpoolman.spools.values())

    def use_weight(self, sid, grams):
        if BookSpoolman.use_error:
            raise BookSpoolman.use_error
        BookSpoolman.uses.append((sid, grams))


def spool(sid, name="Matte Black", archived=False):
    return {"id": sid, "archived": archived, "filament": {"name": name, "material": "PLA", "vendor": {"name": "Prusament"}}}


class ManualBookTests(unittest.TestCase):
    def setUp(self):
        BookSpoolman.urls, BookSpoolman.uses = [], []
        BookSpoolman.spools = {7: spool(7), 9: spool(9, "Galaxy Blue"), 11: spool(11, "Old", archived=True)}
        BookSpoolman.connect_error = BookSpoolman.use_error = None
        patcher = mock.patch.object(sm, "Spoolman", BookSpoolman)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.mkdtemp(prefix="book-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.root = Path(folder)
        (self.root / "system").mkdir()
        self.path = str(self.root / "orca_plugins" / "plugin_data" / "u1control" / "usage_ledger.json")
        self.prints_file = self.root / "u1control" / "prints.json"
        self.pub, self.logs = [], []

    def start(self, bindings=None):
        """A new OrcaSlicer session on the same ledger file, U1 printer-A selected."""
        with mock.patch.object(threading.Thread, "start", lambda t: None):
            svc = Service(self.pub.append, log=self.logs.append, client_factory=MemClient, ledger_path=self.path)
        self.addCleanup(svc.ledger.store.close)
        svc.set_target(Target("printer-A", "key-A", spoolman_url=SPOOLMAN))
        svc.firmware, svc.firmware_sure = {"kind": "stock", "version": ""}, True
        svc.bindings = {0: 7, 1: 9} if bindings is None else bindings
        return svc

    def finished_while_closed(self, bindings=None):
        """Sent and seen printing, OrcaSlicer closed, seen finished after the restart: one "restart" entry per head."""
        svc = self.start(bindings)
        svc.remember_job("part.gcode", {0: 0, 1: 1}, [{"index": 0, "weight": 2.0}, {"index": 1, "weight": 3.0}])
        self.observe(svc, "printing")
        svc.ledger.store.close()
        svc = self.start(bindings)
        self.observe(svc, "complete")
        self.assertEqual(BookSpoolman.uses, [])
        return svc

    def observe(self, svc, state):
        for job, outcome in svc.ledger.observe(svc.target.ident, state, "part.gcode"):
            svc._settle(job, outcome)

    def saved(self):
        return json.loads(Path(self.path).read_text(encoding="utf-8"))

    def entry(self, svc, head):
        return next(u for u in svc.cmd_usage()["unconfirmed"] if u["head"] == head)

    def listed(self, svc, **extra):
        """An entry put straight into the ledger, as older versions or failed calls leave them."""
        e = {"id": "e1", "at": 1000.0, "spool": 7, "grams": 4.0, "head": 0, "file": "part.gcode", "error": "restart",
             "job": "a" * 32, "printer": svc.target.job_ident, "printer_name": "U1", "spoolman": SPOOLMAN,
             "spool_name": "", "started_at": 900.0, **extra}
        svc.ledger.unconfirmed_use(e)
        return e

    # 1 -----------------------------------------------------------------------------------------------------------

    def test_restart_entry_with_known_spool_is_recorded_once_with_a_receipt_for_spooler(self):
        svc = self.finished_while_closed()
        e = self.entry(svc, 0)
        self.assertEqual((e["error"], e["spool"], e["can_book"], e["same_printer"]), ("restart", 7, True, True))
        self.assertIn("started_at", svc.ledger.unconfirmed[0])
        view = svc.cmd_usage_book(e["id"])
        self.assertEqual(BookSpoolman.uses, [(7, 2.0)])
        self.assertEqual(BookSpoolman.urls, [SPOOLMAN])            # the stored address, credentials and all
        self.assertNotIn(e["id"], [u["id"] for u in view["unconfirmed"]])
        done = view["acknowledged"][-1]
        self.assertEqual((done["id"], done["spool"], done["spool_name"]), (e["id"], 7, "Prusament Matte Black"))
        self.assertIn("booked_at", done)
        self.assertEqual(self.saved()["acknowledged"][-1]["id"], e["id"])
        [record] = json.loads(self.prints_file.read_text(encoding="utf-8"))["prints"]
        self.assertEqual(record["slots"], [{"head": 0, "spool": 7, "grams": 2.0}])
        self.assertEqual(record["file"], "part.gcode")
        text = self.prints_file.read_text(encoding="utf-8")
        for secret in ("hidden", "owner", "box", "printer-A", "orca_plugins"):
            self.assertNotIn(secret, text)
        with self.assertRaises(ValueError):
            svc.cmd_usage_book(e["id"])                             # twice: refused
        self.assertEqual(BookSpoolman.uses, [(7, 2.0)])
        other = self.entry(svc, 1)                                  # the job's other head joins the same receipt
        svc.cmd_usage_book(other["id"])
        [record] = json.loads(self.prints_file.read_text(encoding="utf-8"))["prints"]
        self.assertEqual(sorted(s["head"] for s in record["slots"]), [0, 1])
        svc.ledger.store.close()
        svc = self.start()                                          # restart: nothing to record again
        self.assertEqual(svc.cmd_usage()["unconfirmed"], [])

    # 2 -----------------------------------------------------------------------------------------------------------

    def test_unseen_entry_without_spool_needs_a_live_unarchived_spool(self):
        svc = self.start()
        e = self.listed(svc, error="unseen", spool=None)
        self.assertTrue(self.entry(svc, 0)["can_book"])
        with self.assertRaises(ValueError):
            svc.cmd_usage_book("e1")                                # no spool chosen
        with self.assertRaises(ValueError):
            svc.cmd_usage_book("e1", spool_id=True)                 # not a spool id
        with self.assertRaises(ValueError):
            svc.cmd_usage_book("e1", spool_id=11)                   # archived
        with self.assertRaises(sm.SpoolmanError):
            svc.cmd_usage_book("e1", spool_id=42)                   # not in Spoolman
        self.assertEqual(BookSpoolman.uses, [])
        self.assertEqual(svc.ledger.unconfirmed[0]["error"], "unseen")   # refused before anything changed
        self.assertTrue(self.entry(svc, 0)["can_book"])
        svc.cmd_usage_book("e1", spool_id=9)
        self.assertEqual(BookSpoolman.uses, [(9, e["grams"])])
        self.assertEqual(svc.ledger.acknowledged[-1]["spool"], 9)

    def test_an_entry_linked_to_a_spool_is_recorded_on_that_spool_only(self):
        svc = self.start()
        self.listed(svc)
        with self.assertRaises(ValueError):
            svc.cmd_usage_book("e1", spool_id=9)
        svc.cmd_usage_book("e1", spool_id=7)
        self.assertEqual(BookSpoolman.uses, [(7, 4.0)])

    # 3 -----------------------------------------------------------------------------------------------------------

    def test_entries_whose_call_was_tried_are_never_offered(self):
        svc = self.start()
        for i, error in enumerate(("timeout", "closed", "failed", "wrong", "unknown", "refused", "rejected",
                                   "Spoolman didn't answer", None)):
            svc.ledger.unconfirmed_use({"id": "x%d" % i, "at": 1.0, "spool": 7, "grams": 2.0, "head": 0,
                                        "file": "a.gcode", "error": error, "spoolman": SPOOLMAN, "printer": "printer-A"})
        for u in svc.cmd_usage()["unconfirmed"]:
            self.assertFalse(u["can_book"], u["error"])
            with self.assertRaises(ValueError):
                svc.cmd_usage_book(u["id"])
        self.assertEqual((BookSpoolman.uses, BookSpoolman.urls), ([], []))

    def test_grams_head_and_address_must_be_usable(self):
        for bad in ({"grams": 0}, {"grams": -2.0}, {"grams": float("nan")}, {"grams": float("inf")}, {"grams": True},
                    {"grams": "2"}, {"grams": 0.001}, {"head": 9}, {"head": None}, {"spoolman": ""},
                    {"spoolman": "file:///etc"}, {"spoolman": None}):
            e = {"error": "restart", "grams": 2.0, "head": 0, "spoolman": SPOOLMAN, **bad}
            self.assertFalse(usage.bookable(e), bad)
        self.assertTrue(usage.bookable({"error": "unseen", "grams": 2, "head": 3, "spoolman": "https://s.example"}))
        self.assertFalse(usage.bookable(None))

    # 4 -----------------------------------------------------------------------------------------------------------

    def test_spoolman_offline_leaves_the_entry_recordable(self):
        svc = self.start()
        self.listed(svc)
        err = sm.SpoolmanError("can't reach Spoolman")
        err.code = "failed"
        BookSpoolman.connect_error = err
        with self.assertRaises(sm.SpoolmanError):
            svc.cmd_usage_book("e1")
        self.assertEqual(self.saved()["unconfirmed"][0]["error"], "restart")
        self.assertTrue(self.entry(svc, 0)["can_book"])
        BookSpoolman.connect_error = None
        svc.cmd_usage_book("e1")                                    # later, once Spoolman answers
        self.assertEqual(BookSpoolman.uses, [(7, 4.0)])

    # 5 -----------------------------------------------------------------------------------------------------------

    def test_nothing_is_sent_when_the_intent_cannot_be_saved(self):
        svc = self.start()
        self.listed(svc)
        with mock.patch.object(usage.LedgerStore, "save", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError) as e:
                svc.cmd_usage_book("e1")
        self.assertIn("disk full", str(e.exception))
        self.assertEqual(BookSpoolman.uses, [])
        self.assertEqual(svc.ledger.unconfirmed[0]["error"], "restart")
        self.assertEqual(svc.ledger._booking, set())
        svc.cmd_usage_book("e1")
        self.assertEqual(BookSpoolman.uses, [(7, 4.0)])

    # 6 -----------------------------------------------------------------------------------------------------------

    def test_a_failed_call_may_have_been_applied_so_it_is_never_offered_again(self):
        svc = self.start()
        self.listed(svc)
        err = sm.SpoolmanError("Spoolman didn't answer in time")
        err.code = "timeout"
        BookSpoolman.use_error = err
        with self.assertRaises(ValueError) as e:
            svc.cmd_usage_book("e1")
        self.assertIn("won't repeat it", str(e.exception))
        u = self.entry(svc, 0)
        self.assertEqual((u["error"], u["can_book"], u["spool_name"]), ("timeout", False, "Prusament Matte Black"))
        self.assertEqual(self.saved()["unconfirmed"][0]["error"], "timeout")
        BookSpoolman.use_error = OSError("reset")
        with self.assertRaises(ValueError):
            svc.cmd_usage_book("e1")
        self.assertEqual(BookSpoolman.uses, [])

    def test_a_network_error_is_said_as_failed(self):
        svc = self.start()
        self.listed(svc)
        BookSpoolman.use_error = OSError("reset")
        with self.assertRaises(ValueError):
            svc.cmd_usage_book("e1")
        self.assertEqual(self.entry(svc, 0)["error"], "failed")

    def test_a_crash_during_the_call_leaves_it_tried_after_a_restart(self):
        svc = self.start()
        self.listed(svc)
        BookSpoolman.use_error = SystemExit("OrcaSlicer died during the Spoolman call")
        with self.assertRaises(SystemExit):
            svc.cmd_usage_book("e1")
        svc.ledger.store.close()
        svc = self.start()
        self.assertEqual(self.entry(svc, 0)["error"], "closed")
        self.assertFalse(self.entry(svc, 0)["can_book"])

    def test_a_save_failing_after_spoolman_took_it_never_lists_it_again(self):
        svc = self.start()
        self.listed(svc)
        real = usage.LedgerStore.save
        calls = []

        def save(store, *a, **kw):
            calls.append(1)
            if len(calls) > 1:   # the intent saves; the result doesn't
                raise OSError("disk full")
            return real(store, *a, **kw)
        with mock.patch.object(usage.LedgerStore, "save", save):
            view = svc.cmd_usage_book("e1")
        self.assertEqual(BookSpoolman.uses, [(7, 4.0)])
        self.assertEqual(view["unconfirmed"], [])
        self.assertIn("disk full", view["save_error"])
        self.assertEqual(self.saved()["unconfirmed"][0]["error"], "closed")   # on disk: tried, never recordable

    # 7 -----------------------------------------------------------------------------------------------------------

    def test_another_window_owning_the_ledger_sends_nothing(self):
        lock = self.path + ".lock"
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        OtherWindow(self, lock)
        svc = self.start()
        self.assertFalse(svc.ledger.store.owned)
        self.listed(svc)                                            # in this window's memory only
        with self.assertRaises(ValueError) as e:
            svc.cmd_usage_book("e1")
        self.assertIn("another OrcaSlicer window", str(e.exception))
        self.assertEqual(BookSpoolman.uses, [])
        self.assertEqual(svc.ledger.unconfirmed[0]["error"], "restart")

    def test_acknowledging_or_booking_again_while_it_is_being_recorded_is_refused(self):
        svc = self.start()
        self.listed(svc)
        entered, release, errors = threading.Event(), threading.Event(), []

        def slow(self_, sid, grams):
            entered.set()
            release.wait(5)
            BookSpoolman.uses.append((sid, grams))
        with mock.patch.object(BookSpoolman, "use_weight", slow):
            t = threading.Thread(target=svc.cmd_usage_book, args=("e1",))
            t.start()
            self.assertTrue(entered.wait(5))
            for call in (lambda: svc.cmd_usage_ack("e1"), lambda: svc.cmd_usage_book("e1")):
                try:
                    call()
                except ValueError as e:
                    errors.append(str(e))
            release.set()
            t.join(5)
        self.assertEqual(len(errors), 2)
        self.assertEqual(BookSpoolman.uses, [(7, 4.0)])
        self.assertEqual(svc.ledger.acknowledged[-1]["id"], "e1")

    # 8 -----------------------------------------------------------------------------------------------------------

    def test_the_page_never_gets_spoolman_credentials(self):
        svc = self.start()
        self.listed(svc)
        view = svc.cmd_usage()
        self.assertEqual(view["unconfirmed"][0]["spoolman"], "http://box:7912/site")
        self.assertTrue(view["unconfirmed"][0]["same_spoolman"])
        self.assertEqual(svc.ledger.unconfirmed[0]["spoolman"], SPOOLMAN)   # the ledger keeps the full address
        view = svc.cmd_usage_book("e1")
        self.assertEqual(BookSpoolman.urls, [SPOOLMAN])
        self.assertEqual(view["acknowledged"][-1]["spoolman"], "http://box:7912/site")
        self.assertNotIn("hidden", json.dumps(view))

    def test_same_spoolman_and_printer_follow_the_selected_u1(self):
        svc = self.start()
        self.listed(svc, spoolman="http://other:7912", printer="printer-B")
        u = self.entry(svc, 0)
        self.assertEqual((u["same_spoolman"], u["same_printer"]), (False, False))
        svc.target = None
        u = self.entry(svc, 0)
        self.assertEqual((u["same_spoolman"], u["same_printer"]), (False, False))


if __name__ == "__main__":
    unittest.main()
