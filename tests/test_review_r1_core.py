"""Review round 1 (core): Spoolman booking without a clear printer answer, idle ledger saves, pending jobs while
Spooler starts, ledger takeover keys, multiACE preflight guards, settings backup and permissions, file names,
Moonraker's port, camera retries, data folders and small leftovers. Fakes only; never a real printer.
Run: python3 -m unittest tests/test_review_r1_core.py -v"""

import contextlib
import json
import copy
import io
import os
import shutil
import stat
import sys
import tempfile
import time
import types
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import bridge  # noqa: E402
import files  # noqa: E402
import fleet  # noqa: E402
import locks  # noqa: E402
import mcp_ops  # noqa: E402
import multiace_preflight as preflight  # noqa: E402
import peers  # noqa: E402
import settings  # noqa: E402
import spooler_bridge  # noqa: E402
import trays  # noqa: E402
import u1  # noqa: E402
import usage  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
import fakes  # noqa: E402
from test_automagic import PluginBase, write  # noqa: E402
from test_multiace_nozzle import ace_status  # noqa: E402
from test_neon_leftovers_core import make  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402

JPEG = b"\xff\xd8 picture"


def tmpdir(test):
    path = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def job(host="10.0.0.7", per_head=None):
    return usage.Job(host, "", "a.gcode", per_head or {0: 3.0}, {0: 5}, "U1", "http://sm:7912")


class BookingTests(unittest.TestCase):
    def book(self, printer_spoolman, remote=False):
        ledger, notices = usage.Ledger(), []
        j = job()
        ledger.add(j)
        smc = mock.MagicMock(via_moonraker=False, printer_spoolman=printer_spoolman)
        fake = types.SimpleNamespace(client_factory=lambda h, k: types.SimpleNamespace(remote=remote),
                                     _job_on_extended=lambda j, c: False, ledger=ledger, _notice=notices.append,
                                     log=lambda m: None)
        with mock.patch.object(usage.sm, "Spoolman", return_value=smc):
            usage.UsageMixin._book(fake, j)
        return smc, j

    def test_no_clear_answer_from_moonraker_waits_instead_of_booking_twice(self):
        smc, j = self.book(None)
        smc.use_weight.assert_not_called()
        self.assertIsNotNone(j.retry_at)

    def test_a_clear_no_books_directly(self):
        smc, _ = self.book(False)
        smc.use_weight.assert_called_once_with(5, 3.0)


class IdleLedgerTests(unittest.TestCase):
    def test_idle_due_writes_nothing(self):
        store = usage.LedgerStore(os.path.join(tmpdir(self), "usage_ledger.json"))
        self.addCleanup(locks.release, store.path + ".lock")
        ledger = usage.Ledger(store)
        with mock.patch.object(store, "save") as save:
            for _ in range(3):
                self.assertEqual(ledger.due(), [])
        save.assert_not_called()

    def test_idle_due_tries_a_failed_save_again(self):
        ledger = usage.Ledger()
        ledger.store = mock.MagicMock(owned=True)
        ledger.save_error = "disk full"
        ledger.due()
        ledger.store.save.assert_called_once()
        self.assertEqual(ledger.save_error, "")

    def test_idle_due_still_takes_over_a_ledger_another_window_left(self):
        store = mock.MagicMock(owned=False)
        store.claim.return_value = True
        store.load.return_value = ([], [], "", [])
        ledger = usage.Ledger()
        ledger.store = store
        ledger.due()
        store.claim.assert_called_once()
        store.save.assert_called_once()


class PendingJobTests(unittest.TestCase):
    def test_spooler_not_started_yet_keeps_pending_jobs(self):
        with mock.patch.object(Service, "spooler_spoolman", return_value=""):
            svc, _, _, _ = make(self)
            svc.ledger.add(job(svc.target.ident))
            svc.set_target(Target("10.0.0.7"))   # restart: no URL of its own, Spooler's not known yet
        self.assertEqual([j.path for j in svc.ledger.pending()], ["a.gcode"])

    def test_clearing_a_printers_url_drops_only_its_jobs(self):
        with mock.patch.object(Service, "spooler_spoolman", return_value=""):
            svc, _, _, _ = make(self, spoolman_url="http://sm:7912")
            svc.ledger.add(job(svc.target.ident))
            other = usage.Job("http://10.0.0.8", "", "b.gcode", {0: 1.0}, {0: 5}, "U1", "http://sm:7912")
            svc.ledger.add(other)
            svc.set_target(Target("10.0.0.7"))   # the user cleared its URL
        self.assertEqual([j.path for j in svc.ledger.pending()], ["b.gcode"])

    def test_turning_reporting_off_drops_them(self):
        svc, _, _, _ = make(self)
        svc.ledger.add(job(svc.target.ident))
        svc.set_target(Target("10.0.0.7", spoolman_report_usage=False))
        self.assertEqual(svc.ledger.pending(), [])

    def test_taken_over_jobs_get_the_printers_key(self):
        ledger = usage.Ledger()
        ledger.fill_api_key("10.0.0.7", "KEY")
        ledger._restore([job()], [], "", [])   # what another window left, read later
        self.assertEqual([j.api_key for j in ledger.pending()], ["KEY"])

    def test_usage_reply_reads_per_head_under_the_ledger_lock(self):
        svc, _, _, _ = make(self)
        seen = []

        class Watched(dict):
            def __iter__(self):
                seen.append(svc.ledger.lock.locked())
                return super().__iter__()

            def keys(self):
                seen.append(svc.ledger.lock.locked())
                return super().keys()

        j = job()
        j.per_head = Watched(j.per_head)
        svc.ledger.add(j)
        self.assertEqual(svc.cmd_usage()["pending"][0]["grams"], {0: 3.0})
        self.assertTrue(seen and all(seen))


class PreflightGuardTests(unittest.TestCase):
    def test_a_client_without_an_address_is_refused_not_crashed(self):
        with self.assertRaises(PrinterError):
            preflight._origin(types.SimpleNamespace(candidates=()))

    def test_multiace_off_in_livedata_is_invalid(self):
        live = {"head_ctx": {"mode": "normal"}, "live_slots": [{"ace": 0, "slot": 0, "material": "PLA", "color": "#ff0000"}]}
        with mock.patch.object(preflight, "_json", return_value={**live, "head_ctx": {}}):
            self.assertEqual(preflight._snapshot_unchecked(None, time.monotonic() + 5, None)["mode"], "multi")   # no mode: older multiACE
        with mock.patch.object(preflight, "_json", return_value=live), self.assertRaises(PrinterError) as e:
            preflight._snapshot_unchecked(None, time.monotonic() + 5, None)
        self.assertEqual(str(e.exception), preflight.INVALID)

    def test_printer_engine_gets_a_copy_of_the_live_snapshot(self):
        live = {"mode": "head", "live_slots": [{"ace": 1, "slot": 2}], "head_ctx": {"mode": "head"},
                "cost_params": {"a": 1}}
        before = copy.deepcopy(live)

        def build_report(pp, **kw):
            kw["live_slots"].append({"ace": 9})
            kw["head_ctx"]["mode"] = "multi"
            kw["cost_params"].clear()
            raise RuntimeError("engine")
        core = types.SimpleNamespace(parse_meta=lambda pp, fh, with_header: ([], [], 1, [], None, {}, ""),
                                     build_report=build_report)
        path = os.path.join(tmpdir(self), "job.gcode")
        with open(path, "w") as f:
            f.write("G1\n")
        with mock.patch.object(preflight, "_load_local_engine", return_value=(core, None)), \
                self.assertRaises(preflight._LocalUnavailable):
            preflight._rewrite_local(None, path, live, time.monotonic() + 5, None, {})
        self.assertEqual(live, before)

    def test_remote_staging_error_is_a_printer_error(self):
        path = os.path.join(tmpdir(self), "job.gcode")
        with open(path, "wb") as f:
            f.write(b"G1\n")
        data = preflight.PROCESSED_MARKER + b" x\n"
        client = mock.MagicMock(candidates=["http://u1"])
        client.raw.return_value = (data, {})
        report = {"token": "t"}
        answers = iter([report, {"job_id": "a" * 32, "deliver": "return", "mode": "multi"},
                        {"job_id": "a" * 32, "deliver": "return", "mode": "multi", "done": True, "result": True,
                         "size": len(data)}])
        with mock.patch.object(preflight, "_compat", return_value=False), \
                mock.patch.object(preflight, "_json", side_effect=lambda *a, **k: next(answers)), \
                mock.patch.object(preflight, "_resolve_assignment", return_value=({}, "loadout", False)), \
                mock.patch.object(preflight, "_snapshot", return_value={"mode": "multi"}), \
                mock.patch.object(preflight.locks, "replace", side_effect=PermissionError(13, "in use")), \
                self.assertRaises(PrinterError):
            preflight._rewrite_remote(client, path, {"mode": "multi"}, 3, time.monotonic() + 5, None, {})
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), ["job.gcode"])


class RememberedPurifierTests(PluginBase):
    def test_slicing_without_print_setup_refuses_the_remembered_top_cover_mode(self):
        storage = tmpdir(self)
        with open(os.path.join(storage, "settings.json"), "w") as f:
            json.dump({"mode": settings.EXPERT, "print_dialog": False, "multiace_preflight": True,
                       "remember_print_options": True, "purifier_last": "strong"}, f)
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        fake.extra["ace"] = ace_status()
        path = os.path.join(storage, "job.gcode")
        write(path, SAMPLE)
        ctx = type("X", (), dict(step="post", gcode_path=path, host="OctoPrint", output_name="p.gcode",
                                 config_value=lambda self, k: {"print_host": fake.host}.get(k, "")))()
        orca, ns = self.load(storage=storage)
        self.addCleanup(lambda: ns["service"]().close())
        result = ns["U1PrintSetup"]().execute(ctx)
        self.assertNotEqual(result.status, "success")
        self.assertIn(preflight.LOCAL, result.message)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tmpdir(self), "settings.json")

    def test_damaged_file_stays_when_its_backup_fails(self):
        with open(self.path, "w") as f:
            f.write("{broken")
        os.mkdir(self.path + ".bak")   # can't be written as a file
        store = settings.Store(self.path, log=lambda m: None)
        with self.assertRaises(OSError):
            store.update({"ui_theme": "dark"})
        with open(self.path) as f:
            self.assertEqual(f.read(), "{broken")

    @unittest.skipUnless(hasattr(os, "fchmod"), "POSIX modes")
    def test_existing_backup_is_narrowed_to_the_user(self):
        bak = self.path + ".bak"
        with open(bak, "w") as f:
            f.write("old")
        os.chmod(bak, 0o644)
        with open(bak, "w", opener=settings.private) as f:
            f.write("new")
        self.assertEqual(stat.S_IMODE(os.stat(bak).st_mode), 0o600)

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "no O_NOFOLLOW")
    def test_private_files_are_never_opened_through_a_symlink(self):
        target = self.path + ".elsewhere"
        os.symlink(target, self.path + ".bak")
        with self.assertRaises(OSError):
            open(self.path + ".bak", "w", opener=settings.private).close()
        self.assertFalse(os.path.exists(target))

    def test_cloud_printer_from_disk_is_cleaned(self):
        store = settings.Store(self.path, log=lambda m: None)
        store.data = {"cloud_printer": {"sn": "a/#", "name": "x"}}
        self.assertEqual(store.effective()["cloud_printer"], {})


class LocalNameTests(unittest.TestCase):
    def test_trailing_dot_is_dropped(self):
        self.assertEqual(files._local_name("gcodes/part.gcode."), "part.gcode")
        self.assertEqual(files._local_name("gcodes/..."), "download")

    def test_reserved_long_name_still_fits(self):
        name = files._local_name("gcodes/CON." + "a" * 239)
        self.assertTrue(name.startswith("_CON"))
        self.assertLessEqual(len(name.encode("utf-8")), files.NAME_BYTES)


class Opener:
    """:80 isn't Moonraker (404), :7125 is."""

    def __init__(self):
        self.urls = []

    def open(self, req, timeout=None):
        self.urls.append(req.full_url)
        if ":7125" not in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return _Resp(b'{"result": {}}' if req.full_url.endswith("/printer/info") else JPEG)


class _Resp:
    def __init__(self, body):
        self.body, self.headers = io.BytesIO(body), {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.body.read(n)


class MoonrakerPortTests(unittest.TestCase):
    def test_file_reads_find_moonraker_on_its_own_port(self):
        for call in (lambda c: c.thumbnail("a.png"), lambda c: c.file_bytes("gcodes/a.gcode", 100)):
            opener = Opener()
            client = Moonraker("192.0.2.5", opener=opener)
            self.assertEqual(call(client), JPEG)
            self.assertIn(":7125/server/files/", opener.urls[-1])

    def test_snapshot_retries_after_a_404_while_the_monitor_starts(self):
        client = mock.MagicMock()
        client.raw.side_effect = [PrinterError("HTTP 404"), PrinterError("HTTP 404"), (JPEG, {})]
        with mock.patch.object(mcp_ops.time, "sleep"):
            self.assertEqual(mcp_ops.Ops._picture(client), JPEG)


class FleetCameraTests(unittest.TestCase):
    def setUp(self):
        fleet._keepalive.clear()
        self.addCleanup(fleet._keepalive.clear)

    def test_failed_monitor_start_is_asked_again_next_poll(self):
        client = mock.MagicMock()
        client.raw.return_value = (JPEG, {})
        client.ws_call.side_effect = [PrinterError("busy"), None]
        fleet._stock_picture(client, "h")
        self.assertNotIn("h", fleet._keepalive)
        fleet._stock_picture(client, "h")
        self.assertEqual(client.ws_call.call_count, 2)


class DataFolderTests(unittest.TestCase):
    def test_no_storage_path_never_means_the_current_folder(self):
        here = os.path.join(tmpdir(self), "orca_plugins", "u1control")
        os.makedirs(here)
        cwd = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(peers.data_root(""), "")
        self.assertEqual(spooler_bridge.data_dir(""), "")
        self.assertEqual(peers.data_root(None), "")


class LoaderTextTests(unittest.TestCase):
    def test_page_loader_speaks_every_language_the_page_does(self):
        langs = sorted(f[len("messages-"):-3] for f in os.listdir(os.path.join(ROOT, "ui", "src", "core"))
                       if f.startswith("messages-") and f.endswith(".ts"))
        for name in (os.path.join(ROOT, "ui", "scripts", "loader.js"), os.path.join(ROOT, "src", "u1control", "ui", "app.html")):
            with open(name, encoding="utf-8") as f:
                text = f.read()
            for lang in langs:
                with self.subTest(file=os.path.basename(name), lang=lang):
                    self.assertRegex(text, r"\b%s: \[" % lang)


class SmallLeftoverTests(unittest.TestCase):
    def test_upload_root_matches_whatever_the_case_on_case_insensitive_systems(self):
        root = tmpdir(self)
        path = os.path.join(root, "a.gcode")
        open(path, "w").close()
        ops = mcp_ops.Ops([], {}, lambda m: None, lambda m: None, lambda: [root.upper() if sys.platform == "darwin" else root])
        printer = {"name": "U1", "host": "192.0.2.5", "api_key": ""}
        with mock.patch.object(mcp_ops.Moonraker, "query", side_effect=PrinterError("stop here")), \
                self.assertRaises(PrinterError):   # got past the root check
            ops.upload(printer, {"path": path})

    def test_multiace_labels_ask_the_web_port_not_moonraker(self):
        u1._ace_labels.clear()
        self.addCleanup(u1._ace_labels.clear)
        client = mock.MagicMock(candidates=["http://192.0.2.5:7125"])
        client.raw.side_effect = PrinterError("HTTP 404")
        u1.multiace_labels(client)
        self.assertEqual(client.raw.call_args[1]["base"], "http://192.0.2.5")

    def test_preset_inheritance_is_followed_to_the_system_preset(self):
        index = {"A": {"file": "a.json", "inherits": "B", "user": True},
                 "B": {"file": "b.json", "inherits": "C", "user": True},
                 "C": {"file": "c.json", "inherits": "", "user": False}}
        with mock.patch.object(trays, "_from_file", side_effect=lambda f: (f, "PLA")):
            self.assertEqual(trays.preset_filament("A", index), ("c.json", "PLA"))
        loop = {"A": {"file": "a.json", "inherits": "B", "user": True}, "B": {"file": "b.json", "inherits": "A", "user": True}}
        with mock.patch.object(trays, "_from_file", side_effect=lambda f: (f, "PLA")):
            trays.preset_filament("A", loop)   # ends

    def test_one_lock_whatever_the_spelling(self):
        path = os.path.join(tmpdir(self), "x.lock")
        self.assertTrue(locks.claim(path))
        self.addCleanup(locks.release, path)
        self.assertIn(locks._key(path), locks._held)
        self.assertTrue(locks.claim(os.path.join(os.path.dirname(path), ".", "x.lock")))

    def test_spool_cache_is_not_written_without_the_lock_between_windows(self):
        svc, _, _, _ = make(self)
        svc.spool_cache_path = os.path.join(tmpdir(self), "spool_cache.json")
        svc.spools = [{"id": 1}]

        @contextlib.contextmanager
        def held(path, wait=None):
            yield False
        with mock.patch.object(locks, "exclusive", held):
            svc.save_spool_cache()
        self.assertFalse(os.path.exists(svc.spool_cache_path))
        svc.save_spool_cache()
        self.assertTrue(os.path.exists(svc.spool_cache_path))

    def test_bridge_key_write_retries_a_busy_file(self):
        folder = tmpdir(self)
        real, calls = os.replace, []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) == 1:
                raise PermissionError(13, "in use")
            return real(src, dst)
        with mock.patch.object(locks.os, "replace", flaky), mock.patch.object(locks.time, "sleep"):
            bridge.write_key(folder, "k" * 24)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
