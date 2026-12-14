"""Only confirmed U1 deductions are shared with Spooler. All printers and storage are isolated fakes."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "u1control"))

import peers  # noqa: E402
import usage  # noqa: E402


class PrintHistory(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "system").mkdir()
        self.file = root / "u1control" / "prints.json"
        self.path = str(root / "orca_plugins" / "plugin_data" / "u1control" / "usage_ledger.json")
        self.open()

    def open(self):
        self.store = usage.LedgerStore(self.path, log=lambda _: None)
        self.addCleanup(self.store.close)
        self.ledger = usage.Ledger(self.store)

    def job(self, name="Private/Part.gcode", end="complete", start=100):
        job = usage.Job("http://printer.example:7125", "key-not-for-peers", name, {0: 2.5, 1: 1.75},
                        {0: 7, 1: 9}, "Desk", "https://owner:hidden@Server.Example:443/site/?token=secret", now=start)
        self.ledger.add(job)
        self.assertEqual(self.ledger.observe(job.host, "printing", name, now=start + 2), [])
        [(confirmed, outcome)] = self.ledger.observe(job.host, end, name, now=start + 20)
        self.assertIs(confirmed, job)
        self.assertEqual(outcome, "book" if end == "complete" else "failed")
        return job

    def apply(self, job, head, applied=True):
        self.assertTrue(self.ledger.begin_use(job, head, job.per_head[head]))
        del job.per_head[head]
        self.ledger.end_use(job, head, applied)

    def prints(self):
        doc = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual((doc["schema"], doc["version"]), ("u1control-prints", 1))
        return doc["prints"]

    def test_reports_only_successful_heads_without_paths_or_addresses(self):
        job = self.job()
        self.assertFalse(self.file.exists())
        self.apply(job, 0)
        self.apply(job, 1, False)
        self.ledger.end_booking(job)
        [record] = self.prints()
        self.assertEqual(record["id"], job.id)
        self.assertEqual((record["started_at"], record["finished_at"]), (102, 120))
        self.assertEqual((record["file"], record["printer"]), ("part.gcode", "Desk"))
        self.assertEqual(record["slots"], [{"head": 0, "spool": 7, "grams": 2.5}])
        self.assertEqual(record["server"], hashlib.sha256(b"https://server.example/site").hexdigest())
        for hidden in ("key-not-for-peers", "private", "hidden", "owner", "secret", ".example", ":7125"):
            self.assertNotIn(hidden, self.file.read_text().lower())

    def test_same_file_after_a_retry_and_restart_keeps_two_distinct_prints(self):
        first = self.job()
        self.apply(first, 0)
        self.ledger.retry_later(first, now=121)
        self.store.close()
        self.open()
        [retry] = self.ledger.due(now=121 + usage.RETRY_AFTER)
        self.apply(retry, 1)
        self.ledger.end_booking(retry)
        second = self.job(start=300)
        self.apply(second, 0)
        self.ledger.end_booking(second)
        records = self.prints()
        self.assertEqual([r["id"] for r in records], [first.id, second.id])
        self.assertEqual([r["finished_at"] for r in records], [120, 320])
        self.assertEqual([len(r["slots"]) for r in records], [2, 1])
        self.assertEqual(records[0]["job_key"], records[1]["job_key"])

    def test_unconfirmed_and_cancelled_jobs_have_no_receipt(self):
        self.job(end="cancelled")
        job = self.job(start=200)
        self.apply(job, 0, False)
        self.ledger.end_booking(job)
        self.assertFalse(self.file.exists())

    def test_ledger_is_bounded_and_never_copies_unrelated_fields_to_the_peer(self):
        with mock.patch.object(usage, "MAX_PRINTS", 2):
            jobs = [self.job(start=100*i) for i in range(1, 4)]
            for job in jobs:
                self.apply(job, 0)
                self.ledger.end_booking(job)
        self.assertEqual([r["id"] for r in self.prints()], [j.id for j in jobs[1:]])
        self.store.close()
        doc = json.loads(Path(self.path).read_text())
        doc["prints"][0]["api_key"] = "do-not-share"
        doc["prints"][0]["slots"][0]["extra"] = "do-not-share"
        doc["prints"].extend([None, {"server": "do-not-share"}])
        Path(self.path).write_text(json.dumps(doc))
        self.open()
        self.assertEqual(len(self.prints()), 2)
        self.assertNotIn("do-not-share", self.file.read_text())

    def test_peer_write_error_never_requeues_the_deduction(self):
        job = self.job()
        with mock.patch.object(peers, "write_json", side_effect=OSError("locked")):
            self.apply(job, 0)
            self.ledger.end_booking(job)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.ledger.pending(), [])
        self.assertEqual(self.ledger.unconfirmed, [])
        self.store.close()
        self.open()
        self.assertEqual(self.ledger.pending(), [])
        self.assertEqual(self.prints()[0]["slots"], [{"head": 0, "spool": 7, "grams": 2.5}])
