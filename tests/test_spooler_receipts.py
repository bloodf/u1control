"""A stock U1's real ledger and a local Spooler import on the same fake OrcaSlicer."""

import json
from unittest import mock

from test_spooler_joint import U1_TARGET, UsageBase


class BookingReceipts(UsageBase):
    def setUp(self):
        super().setUp()
        self.start()
        self.bind(0, 9)
        self.bind(3, 13)
        self.url = "http://" + self.fake.host

    def receipts(self):
        path = self.data / "u1control" / "prints.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((doc["schema"], doc["version"]), ("u1control-prints", 1))
        self.assertNotIn(self.fake.host, str(doc))
        return doc["prints"]

    def uses(self):
        return sorted((sid, body["use_weight"]) for sid, body in self.fake.uses)

    def test_the_built_wheel_publishes_the_two_confirmed_deductions(self):
        self.assertEqual(self.run_print(), [])
        [record] = self.receipts()
        self.assertEqual(record["file"], "a.gcode")
        self.assertEqual(self.uses(), [(9, 3.5), (13, 1.5)])
        self.assertEqual([(s["spool"], s["grams"]) for s in record["slots"]], self.uses())

    def check_import(self, *, file=True, inventory=True, receipt_first=False, named=True):
        sp, svc, fake = self.sp, self.svc, self.fake
        if not hasattr(sp, "note_u1_prints"):
            self.skipTest("This older Spooler has no U1 receipt reader")
        events = []
        dev = "auto-u1"
        settings = {"spool_source": "spoolman", "spoolman_url": self.url, "book_usage": "ask"}
        link = {"ip": self.url, "kind": "moonraker"}
        items = [{"n": n, "preset": "", "material": "PLA", "colour": colour, "grams": grams}
                 for n, grams, colour in [(1, 3.5, "EE1111"), (4, 1.5, "F4C032")]]
        with mock.patch.object(sp, "get_settings", return_value=settings), \
                mock.patch.dict(sp._local, {dev: {"link": link}}), \
                mock.patch.object(sp, "_try_fetch", return_value=items if file else None), \
                mock.patch.object(sp, "plate_spools", return_value=self.spoolman() if inventory else None), \
                mock.patch.object(sp, "usage_event", side_effect=lambda *e: events.append(e)), \
                mock.patch.object(sp, "END_TRIES", 1), \
                mock.patch.object(sp, "usage_book", side_effect=AssertionError("Spooler must not debit a receipt")):
            svc.remember_job("a.gcode", {0: 0, 1: 3}, [{"index": 0, "weight": 3.5}, {"index": 1, "weight": 1.5}])
            for state, gcode, pct in [("printing", "RUNNING", 5), ("printing", "RUNNING", 60),
                                      ("complete", "FINISH", 100), ("complete", "FINISH", 100)]:
                fake.state = state
                svc._push_status()
                status = self.printer_status()
                doc, _ = sp.moon_report(status, None, self.spoolman(), U1_TARGET)
                # moon_poll adds print_stats to the toolhead report. A tray report alone has no job identity.
                doc["print"].update(sp.moon_progress(status))
                self.assertEqual(doc["print"]["gcode_state"], gcode)
                self.assertEqual(doc["print"]["gcode_file"], "a.gcode")
                if not named:
                    doc["print"].update(gcode_file="", subtask_name="")
                doc["print"]["mc_percent"] = pct
                sp.live_apply(dev, "U1", doc, link=dev)
            [end] = [e for e in events if e[0] == "end"]
            self.assertTrue(end[2]["record"])
            if receipt_first:
                sp.note_u1_prints()
            sp._end(dev, end[2])
            sp.note_u1_prints()
            sp._peer["u1_prints"] = None  # read the same publication after a restart
            sp.note_u1_prints()
            hist = sp.hist_here(sp.hist_load())
            self.assertEqual(len(hist), 1, hist)
            self.assertEqual(hist[0]["receipt"], self.receipts()[0]["id"])
            self.assertEqual(sorted((r["spool"], r["grams"]) for r in hist[0]["rows"]), [(9, 3.5), (13, 1.5)])
            with mock.patch.object(sp, "stats_currency", return_value="USD"):
                stats = sp.stats_data("30")
            self.assertEqual((stats["prints"], stats["grams"]), (1, 5.0))
            self.assertEqual(len(stats["history"]), 1)
            self.assertEqual([(s["spool"], s["g"]) for s in stats["top"]], [(9, 3.5), (13, 1.5)])
            self.assertEqual(self.uses(), [(9, 3.5), (13, 1.5)])
            self.assertEqual(sp.usage_load()["prints"], [])

    def test_completion_without_the_job_file(self):
        self.check_import(file=False)

    def test_completion_without_the_spool_list(self):
        self.check_import(inventory=False)

    def test_no_filename_on_the_spooler_monitor(self):
        self.check_import(file=False, named=False)

    def test_live_print_first(self):
        self.check_import()

    def test_receipt_first(self):
        self.check_import(receipt_first=True)
