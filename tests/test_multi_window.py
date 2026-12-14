"""Two OrcaSlicer windows (separate processes) at once: shared files are never cut, crossed or rolled back."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "u1control")
sys.path[:0] = [SRC, os.path.join(ROOT, "tests")]

import fakes  # noqa: E402

fakes.install_orca()

import files  # noqa: E402
import gcode  # noqa: E402
import locks  # noqa: E402
import settings  # noqa: E402
import usage  # noqa: E402


class OtherWindow:
    """Another OrcaSlicer process holding locks.claim(path) until stopped."""

    def __init__(self, test, lock_path):
        folder = tempfile.mkdtemp()
        self.ready, self.stop = os.path.join(folder, "ready"), os.path.join(folder, "stop")
        script = textwrap.dedent("""
            import os, sys, time
            sys.path.insert(0, %r)
            import locks
            assert locks.claim(%r)
            open(%r, "w").close()
            while not os.path.exists(%r):
                time.sleep(0.02)
        """) % (SRC, lock_path, self.ready, self.stop)
        self.proc = subprocess.Popen([sys.executable, "-c", script])
        test.addCleanup(self.close)
        deadline = time.monotonic() + 20
        while not os.path.exists(self.ready):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("the other window didn't start")
            time.sleep(0.02)

    def close(self):
        open(self.stop, "w").close()
        self.proc.wait(10)


class Locks(unittest.TestCase):
    def test_a_claim_held_by_another_process_is_refused_and_free_once_it_ends(self):
        path = os.path.join(tempfile.mkdtemp(), "x.lock")
        other = OtherWindow(self, path)
        self.assertFalse(locks.claim(path))
        with locks.exclusive(path, wait=0.1) as got:
            self.assertFalse(got)   # gone ahead without it, never stuck
        other.close()
        self.assertTrue(locks.claim(path))
        self.assertTrue(locks.claim(path))   # again in this process
        locks.release(path)
        locks.release(path)

    def test_exclusive_serialises_two_holders_and_a_folder_without_room_goes_ahead(self):
        path = os.path.join(tempfile.mkdtemp(), "y.lock")
        order = []

        def hold(tag):
            with locks.exclusive(path) as got:
                order.append((tag, "in", got))
                time.sleep(0.1)
                order.append((tag, "out", got))
        threads = [threading.Thread(target=hold, args=(n,)) for n in range(2)]
        [t.start() for t in threads]
        [t.join(5) for t in threads]
        self.assertEqual([step for _, step, _ in order], ["in", "out", "in", "out"])
        self.assertTrue(all(got for _, _, got in order))
        with mock.patch("locks._open", side_effect=PermissionError(13, "read-only")):
            with locks.exclusive(path) as got:
                self.assertFalse(got)
        with mock.patch("locks._open", side_effect=PermissionError(13, "read-only")):
            self.assertFalse(locks.claim(os.path.join(tempfile.mkdtemp(), "z.lock")))


class SettingsBetweenWindows(unittest.TestCase):
    def test_a_save_in_the_other_window_during_this_one_is_kept(self):
        """Window B saves while window A is between reading and writing settings.json: B waits for A, then reads
        what A wrote, so neither change is lost."""
        path = os.path.join(tempfile.mkdtemp(), "settings.json")
        a, b = settings.Store(path), settings.Store(path)
        real_write, done, box = a._write, [], {}

        def write_with_b_saving(data):
            box["t"] = threading.Thread(target=lambda: done.append(b.update({"ui_theme": "dark"})))
            box["t"].start()
            box["t"].join(0.3)   # B can't finish while A holds the lock
            self.assertEqual(done, [])
            real_write(data)
        a._write = write_with_b_saving
        a.update({"host": "10.0.0.5"})
        box["t"].join(5)   # A released the lock: B saves now, from what A wrote
        saved = settings.Store(path).effective()
        self.assertEqual((saved["host"], saved["ui_theme"]), ("10.0.0.5", "dark"))


class GcodeWrite(unittest.TestCase):
    def test_the_temp_file_is_unique_per_process_and_thread(self):
        path = os.path.join(tempfile.mkdtemp(), "a.gcode")
        with open(path, "w") as f:
            f.write("G1\n")
        seen = []
        real = os.replace

        def spy(src, dst, *a, **k):
            if dst == path:
                seen.append(os.path.basename(src))
            return real(src, dst, *a, **k)
        with mock.patch("os.replace", spy):
            gcode.write(path, ["G1 X1"], "\n")
        self.assertEqual(len(seen), 1)
        self.assertIn(str(os.getpid()), seen[0])
        self.assertIn(str(threading.get_ident()), seen[0])

    def test_two_writers_at_once_each_leave_a_whole_file(self):
        path = os.path.join(tempfile.mkdtemp(), "a.gcode")
        bodies = [["; writer %d" % n] + ["G1 X%d" % i for i in range(20000)] for n in range(4)]
        errors = []

        def run(lines):
            try:
                for _ in range(5):
                    gcode.write(path, lines, "\n")
            except Exception as e:   # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=run, args=(b,)) for b in bodies]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        self.assertEqual(errors, [])
        lines, _ = gcode.read(path)
        self.assertIn(lines, bodies)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["a.gcode"])

    def test_a_replace_windows_refuses_for_a_moment_is_tried_again(self):
        """Windows refuses os.replace while another writer replaces the same file."""
        path = os.path.join(tempfile.mkdtemp(), "a.gcode")
        real, calls = os.replace, []

        def busy_twice(src, dst, *a, **k):
            if dst != path:
                return real(src, dst, *a, **k)
            calls.append(src)
            if len(calls) <= 2:
                raise PermissionError(13, "Access is denied")
            return real(src, dst, *a, **k)
        with mock.patch("os.replace", busy_twice):
            gcode.write(path, ["G1 X1"], "\n")
        self.assertEqual(len(calls), 3)
        self.assertEqual(gcode.read(path)[0], ["G1 X1"])

    def test_the_file_keeps_its_mode(self):
        path = os.path.join(tempfile.mkdtemp(), "a.gcode")
        with open(path, "w") as f:
            f.write("G1\n")
        os.chmod(path, 0o640)
        mode = stat.S_IMODE(os.stat(path).st_mode)   # Windows keeps only the read-only bit of it
        gcode.write(path, ["G1 X1"], "\n")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), mode)
        fresh = os.path.join(os.path.dirname(path), "new.gcode")
        gcode.write(fresh, ["G1"], "\n")   # a new file: the usual mode
        self.assertTrue(os.path.exists(fresh))


class Downloads(unittest.TestCase):
    def test_two_windows_downloading_the_same_file_get_their_own_part_files(self):
        folder = tempfile.mkdtemp()
        a, fa = files._new_file(folder, "clip.mp4.part")
        b, fb = files._new_file(folder, "clip.mp4.part")
        fa.close(), fb.close()
        self.assertNotEqual(a, b)
        self.assertEqual(sorted(os.listdir(folder)), ["clip.mp4 (1).part", "clip.mp4.part"])


class UsageLedger(unittest.TestCase):
    """The print ledger books filament use. Each window would load and book the same jobs (twice in Spoolman) and
    write over the other's: the window that has it first owns it; another keeps its jobs in memory only."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "usage_ledger.json")
        self.addCleanup(locks.release, self.path + ".lock")
        self.logs = []

    def job(self, name="part.gcode"):
        return usage.Job("printer-a", "", name, {0: 2.0}, None, "U1", "http://box:7912", True)

    def test_a_ledger_another_window_owns_is_neither_read_nor_written(self):
        mine = {"version": usage.LEDGER_VERSION, "jobs": [self.job("theirs.gcode").to_dict()], "unconfirmed": []}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(mine, f)
        OtherWindow(self, self.path + ".lock")
        ledger = usage.Ledger(usage.LedgerStore(self.path, log=self.logs.append))
        self.assertEqual(ledger.pending(), [])   # never booked twice
        ledger.add(self.job())
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), mine)   # the owner's file untouched
        self.assertIn("another OrcaSlicer window", ledger.save_error)   # said, and nothing booked (test_review_xrev2b)
        self.assertTrue(any("another" in m for m in self.logs))

    def test_the_owner_reads_and_writes_as_before(self):
        ledger = usage.Ledger(usage.LedgerStore(self.path, log=self.logs.append))
        ledger.add(self.job())
        again = usage.Ledger(usage.LedgerStore(self.path, log=self.logs.append))   # same process: still the owner
        self.assertEqual([j.path for j in again.pending()], ["part.gcode"])
        self.assertEqual(self.logs, [])

    def test_the_ledger_temp_file_is_unique_per_process(self):
        seen, real = [], os.replace

        def spy(src, dst, *a, **k):
            if dst == self.path:
                seen.append(os.path.basename(src))
            return real(src, dst, *a, **k)
        with mock.patch("os.replace", spy):
            usage.Ledger(usage.LedgerStore(self.path)).add(self.job())
        self.assertTrue(seen and all(str(os.getpid()) in s for s in seen))


if __name__ == "__main__":
    unittest.main()
