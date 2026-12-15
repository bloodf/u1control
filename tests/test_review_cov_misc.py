"""Edge cases of the support modules (2026-12 review): usage ledger, preview, files, peers, agent helpers,
Spoolman client, u1 helpers, G-code transforms, Spooler bridge and settings. Fakes only, no network beyond
127.0.0.1, no real printer."""

import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import agent  # noqa: E402
import fakes  # noqa: E402
import files  # noqa: E402
import gcode  # noqa: E402
import peers  # noqa: E402
import preview  # noqa: E402
import service as service_mod  # noqa: E402
import settings  # noqa: E402
import spooler_bridge as sb  # noqa: E402
import spoolman as sm  # noqa: E402
import u1  # noqa: E402
import usage  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Target  # noqa: E402
import test_corrections as tc  # noqa: E402  (module import: its TestCases are not re-run here)
from test_u1control import SAMPLE, wait_for  # noqa: E402


def tmpdir(test):
    folder = tempfile.mkdtemp(prefix="cov-misc-")
    test.addCleanup(__import__("shutil").rmtree, folder, ignore_errors=True)
    return folder


# ---------------------------------------------------------------------- usage

class UsageStoreTests(unittest.TestCase):
    def store(self, path):
        store = usage.LedgerStore(path)
        self.addCleanup(store.close)
        return store

    def test_printer_ident_keeps_an_unparseable_address_as_typed(self):
        self.assertEqual(usage.printer_ident("  ftp://box  "), "ftp://box")
        self.assertEqual(usage.printer_ident(None), "")

    def test_ledger_of_another_version_is_set_aside_not_used(self):
        path = os.path.join(tmpdir(self), "ledger.json")
        with open(path, "w") as f:
            json.dump({"version": 99, "jobs": []}, f)
        jobs, unconfirmed, notice, acked = self.store(path).load()
        self.assertEqual((jobs, unconfirmed, acked), ([], [], []))
        self.assertIn("unknown format", notice)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(len([n for n in os.listdir(os.path.dirname(path)) if ".bad-" in n]), 1)

    def test_ledger_that_cannot_be_moved_aside_is_left_and_said(self):
        path = os.path.join(tmpdir(self), "ledger.json")
        with open(path, "w") as f:
            f.write("{not json")
        with mock.patch.object(usage.os, "replace", side_effect=PermissionError("locked")):
            _, _, notice, _ = self.store(path).load()
        self.assertIn("could not be moved aside", notice)
        self.assertIn("locked", notice)
        self.assertTrue(os.path.exists(path))

    def test_failed_save_removes_its_temp_file_and_raises(self):
        folder = tmpdir(self)
        store = self.store(os.path.join(folder, "ledger.json"))
        with mock.patch.object(usage.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                store.save([], [])
        self.assertEqual(os.listdir(folder), ["ledger.json.lock"])   # only the lock between windows

    def test_failed_save_whose_temp_file_cannot_be_removed_still_raises_the_write_error(self):
        store = self.store(os.path.join(tmpdir(self), "ledger.json"))
        with mock.patch.object(usage.os, "replace", side_effect=OSError("disk full")), \
                mock.patch.object(usage.os, "remove", side_effect=OSError("busy")):
            with self.assertRaisesRegex(OSError, "disk full"):
                store.save([], [])

    def test_ledger_over_max_jobs_drops_the_oldest(self):
        ledger = usage.Ledger()
        with mock.patch.object(usage, "MAX_JOBS", 2):
            for i, created in enumerate((300.0, 100.0, 200.0)):
                ledger.add(usage.Job("h", "", "f%d.gcode" % i, {0: 1.0}, now=created))
        self.assertEqual(sorted(j.path for j in ledger.pending()), ["f0.gcode", "f2.gcode"])

    def test_job_past_its_ttl_expires(self):
        ledger = usage.Ledger()
        job = usage.Job("h", "", "a.gcode", {0: 1.0}, now=1000.0)
        ledger.add(job)
        out = ledger.observe("h", "printing", "a.gcode", now=1000.0 + usage.JOB_TTL + 1)
        self.assertEqual(out, [(job, "expired")])
        self.assertEqual(ledger.pending(), [])

    def test_armed_job_cancelled_fails(self):
        ledger = usage.Ledger()
        job = usage.Job("h", "", "a.gcode", {0: 1.0})
        ledger.add(job)
        self.assertEqual(ledger.observe("h", "printing", "a.gcode"), [])
        self.assertEqual(ledger.observe("h", "cancelled", "a.gcode"), [(job, "failed")])

    def test_unarmed_job_in_another_state_waits_and_a_later_complete_is_ambiguous(self):
        ledger = usage.Ledger()
        job = usage.Job("h", "", "a.gcode", {0: 1.0})
        ledger.add(job)
        self.assertEqual(ledger.observe("h", "standby", "a.gcode"), [])
        self.assertTrue(job.saw_other)
        self.assertEqual(ledger.observe("h", "complete", "a.gcode"), [(job, "ambiguous")])


class UsageServiceTests(unittest.TestCase):
    """Through service.Service with the in-memory client and Spoolman of test_corrections."""

    def setUp(self):
        tc.FakeSpoolman.uses, tc.FakeSpoolman.fail_on = [], set()
        tc.FakeSpoolman.spools_list, tc.FakeSpoolman.via_moonraker = [], False
        patcher = mock.patch.object(service_mod.sm, "Spoolman", tc.FakeSpoolman)
        patcher.start()
        self.addCleanup(patcher.stop)

    def service(self):
        svc, pub = tc.mem_service(self)
        svc.set_target(Target("printer-A", spoolman_url=tc.SPOOLMAN))
        svc.firmware, svc.firmware_sure = {"kind": "stock", "version": ""}, True
        svc.bindings = {0: 7, 1: 9}
        self.logs = []
        svc.log = self.logs.append
        return svc, pub

    @staticmethod
    def remember(svc, name="part.gcode", heads=((0, 2.0),)):
        return svc.remember_job(name, {i: t for i, (t, _) in enumerate(heads)},
                                [{"index": i, "weight": g} for i, (_, g) in enumerate(heads)])

    @staticmethod
    def notices(pub):
        return [m["text"] for m in pub if m.get("type") == "notice"]

    def test_sending_the_same_file_again_tracks_only_the_new_copy_and_logs_it(self):
        svc, _ = self.service()
        self.remember(svc)
        second = self.remember(svc)
        self.assertEqual(svc.ledger.pending(), [second])
        self.assertTrue(any("sent again" in m for m in self.logs))

    def test_ledger_that_cannot_be_saved_is_logged_and_noticed(self):
        svc, pub = self.service()
        broken = mock.Mock()
        broken.save.side_effect = OSError("read-only")
        svc.ledger.store = broken
        self.assertIsNotNone(self.remember(svc))
        self.assertIn("read-only", svc.ledger.save_error)
        self.assertTrue(any("read-only" in t for t in self.notices(pub)))
        self.assertTrue(any("read-only" in m for m in self.logs))

    def test_remember_without_weights_tracks_nothing(self):
        svc, _ = self.service()
        self.assertIsNone(svc.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": 0}]))
        self.assertEqual(svc.ledger.pending(), [])

    def test_unexpected_booking_error_is_noticed_and_the_job_dropped(self):
        svc, pub = self.service()
        self.remember(svc)
        with mock.patch.object(tc.FakeSpoolman, "connect", side_effect=RuntimeError("boom")):
            for job, outcome in svc.ledger.observe(svc.target.ident, "printing", "part.gcode") + \
                    svc.ledger.observe(svc.target.ident, "complete", "part.gcode"):
                svc._settle(job, outcome)
        self.assertTrue(any("not recorded" in t for t in self.notices(pub)))
        self.assertTrue(any("boom" in m for m in self.logs))
        self.assertEqual(svc.ledger.pending(), [])

    def test_expired_job_is_noticed(self):
        svc, pub = self.service()
        job = self.remember(svc)
        svc._settle(job, "expired")
        self.assertTrue(any("stopped waiting" in t for t in self.notices(pub)))

    def test_unknown_outcome_says_nothing(self):
        svc, pub = self.service()
        svc._settle(self.remember(svc), "later")
        self.assertEqual(self.notices(pub), [])

    def test_failed_last_head_names_the_spool_from_spoolmans_list_and_waits_for_nothing(self):
        svc, pub = self.service()
        svc.bindings = {}   # nothing linked when sent: the booking reads Spoolman's locations
        tc.FakeSpoolman.spools_list = [{"id": 7, "location": "Snapmaker U1 T1", "remaining_weight": 100,
                                        "filament": {"name": "Matte Black", "material": "PLA",
                                                     "vendor": {"name": "Generic"}}}]
        tc.FakeSpoolman.fail_on = {7}
        job = self.remember(svc)
        self.assertIsNone(job.bindings)
        for state in ("printing", "complete"):
            for j, outcome in svc.ledger.observe(svc.target.ident, state, "part.gcode"):
                svc._settle(j, outcome)
        self.assertEqual(svc.ledger.unconfirmed[-1]["spool_name"], "Generic Matte Black")
        self.assertEqual(svc.ledger.pending(), [])
        self.assertTrue(any("Generic Matte Black" in t for t in self.notices(pub)))

    def test_tracker_retries_due_jobs_on_its_own(self):
        with mock.patch.object(usage, "JOB_POLL", 0.02):
            svc, _ = self.service()
            job = self.remember(svc)
            for j, outcome in svc.ledger.observe(svc.target.ident, "printing", "part.gcode"):
                pass
            with mock.patch.object(tc.FakeSpoolman, "connect", side_effect=sm.SpoolmanError("down")):
                for j, outcome in svc.ledger.observe(svc.target.ident, "complete", "part.gcode"):
                    svc._settle(j, outcome)
            self.assertEqual(svc.ledger.pending(), [job])
            job.retry_at = time.time() - 1
            self.assertTrue(wait_for(lambda: tc.FakeSpoolman.uses == [(7, 2.0)], 3))
            self.assertTrue(wait_for(lambda: svc.ledger.pending() == [], 3))


# ---------------------------------------------------------------------- preview

def layer_gcode(body):
    return ["G1 X0 Y0 E0", ";LAYER_CHANGE"] + body


class PreviewTests(unittest.TestCase):
    def test_t_lines_that_are_not_tool_changes_are_ignored(self):
        lines = ["Tfoo", "T1"] + layer_gcode(["Tbar", "G1 X10 Y0 E1"])
        view = preview.top_view(lines)
        runs = base64.b64decode(view["runs"])
        self.assertIn(1, {runs[i + 1] for i in range(0, len(runs), 4)} - {255})

    def test_width_comment_sets_the_line_width_and_garbage_keeps_it(self):
        thin = preview._segments(layer_gcode([";WIDTH:abc", "G1 X10 Y0 E1"]), 1, 4, [], [], False)
        wide = preview._segments(layer_gcode([";WIDTH:0.8", "G1 X10 Y0 E1"]), 1, 4, [], [], False)
        self.assertEqual(thin[0][1], 0.45)
        self.assertEqual(wide[0][1], 0.8)

    def test_m82_and_g92_inside_a_layer_switch_to_absolute_and_reset(self):
        lines = ["M83", "G1 X0 Y0", ";LAYER_CHANGE", "M82", "G92 E5", "G1 X10 Y0 E4", "G1 X20 Y0 E6"]
        segs = preview._segments(lines, 2, len(lines), [], [(0, True)], False)
        self.assertEqual([(s[2], s[4]) for s in segs], [(10.0, 20.0)])   # E4 after G92 E5 retracts: not drawn

    def test_m83_inside_a_layer_switches_to_relative(self):
        lines = ["G1 X0 Y0 E0", ";LAYER_CHANGE", "M83", "G1 X10 Y0 E1"]
        self.assertEqual(len(preview._segments(lines, 1, len(lines), [], [], False)), 1)

    def test_g92_without_e_inside_a_layer_keeps_the_count(self):
        lines = ["G1 X0 Y0 E1", ";LAYER_CHANGE", "G92 X0", "G1 X10 Y0 E2"]
        self.assertEqual(len(preview._segments(lines, 1, len(lines), [], [], False)), 1)

    def test_position_before_starts_absolute_e_from_the_last_reset(self):
        self.assertEqual(preview._position_before(["G1 X1 Y2", "G92 E3"], 2), (1.0, 2.0, 3.0))
        self.assertEqual(preview._position_before(["G1 X1 Y2", "G92"], 2), (1.0, 2.0, None))


# ---------------------------------------------------------------------- files

class FilesClient:
    def __init__(self, listing=None, meta=None):
        self.listing, self.meta, self.calls = listing or {}, meta or {}, []

    def directory(self, path, extended=True):
        self.calls.append(("directory", path))
        return self.listing.get(path, {})

    def query(self, objects):
        self.calls.append(("query", objects))
        return {"print_stats": {"state": "standby"}}

    def metadata(self, rel):
        return self.meta

    def thumbnail(self, path):
        self.calls.append(("thumbnail", path))
        return b"PNG"

    def delete_directory(self, path, force=False):
        self.calls.append(("rmdir", path, force))
        return {"ok": True}

    def delete_file(self, path):
        self.calls.append(("rm", path))
        return {"ok": True}

    def move(self, src, dst):
        self.calls.append(("move", src, dst))


class FilesHost(files.FilesMixin):
    def __init__(self, client):
        self.client = client

    def _client(self):
        return self.client


class FilesTests(unittest.TestCase):
    def test_file_and_folder_paths_keep_the_listed_trailing_space(self):
        client = FilesClient({"gcodes": {"files": [{"filename": "a.gcode"}, {"filename": "a.gcode "}],
                                         "dirs": [{"dirname": "sub"}, {"dirname": "sub "}]}})
        host = FilesHost(client)
        listing = host.cmd_files()
        host.cmd_delete("gcodes/" + listing["files"][1]["name"])
        host.cmd_delete("gcodes/" + listing["dirs"][1]["name"], is_dir=True)
        self.assertEqual([c for c in client.calls if c[0] in ("rm", "rmdir")],
                         [("rm", "gcodes/a.gcode "), ("rmdir", "gcodes/sub ", True)])

    def test_a_directory_entry_cannot_supply_another_path(self):
        host = FilesHost(FilesClient({"gcodes": {"dirs": [{"dirname": "sub/other"}, {"dirname": "ok"}],
                                                 "files": [{"filename": "sub/a.gcode"}, {"filename": "a.gcode"}]}}))
        self.assertEqual([f["name"] for f in host.cmd_files()["files"]], ["a.gcode"])
        self.assertEqual(host.cmd_folders(), ["gcodes", "gcodes/ok"])

    def test_thumbnail_of_a_file_without_previews_is_none(self):
        host = FilesHost(FilesClient(meta={"thumbnails": []}))
        self.assertIsNone(host.cmd_thumbnail("gcodes/a.gcode"))
        self.assertNotIn("thumbnail", [c[0] for c in host.client.calls])

    def test_thumbnail_looked_up_picks_the_largest(self):
        host = FilesHost(FilesClient(meta={"thumbnails": [
            {"relative_path": ".thumbs/a-32x32.png", "width": 32, "height": 32},
            {"relative_path": ".thumbs/a-300x300.png", "width": 300, "height": 300}]}))
        self.assertEqual(host.cmd_thumbnail("gcodes/d/a.gcode"), "data:image/png;base64," + base64.b64encode(b"PNG").decode())
        self.assertIn(("thumbnail", "d/.thumbs/a-300x300.png"), host.client.calls)

    def test_deleting_a_folder_forces_it(self):
        host = FilesHost(FilesClient())
        host.cmd_delete("gcodes/old", is_dir=True)
        self.assertEqual(host.client.calls, [("query", {"print_stats": ["state", "filename"]}), ("rmdir", "gcodes/old", True)])

    def test_folders_are_only_listed_from_a_root(self):
        with self.assertRaisesRegex(ValueError, "file root"):
            FilesHost(FilesClient()).cmd_folders("gcodes/sub")

    def test_folder_listing_stops_at_the_limit(self):
        listing = {"gcodes": {"dirs": [{"dirname": "d%d" % i} for i in range(5)]}}
        self.assertEqual(len(FilesHost(FilesClient(listing)).cmd_folders("gcodes", limit=3)), 3)

    def test_moving_into_the_folder_it_is_in_does_nothing(self):
        host = FilesHost(FilesClient())
        self.assertEqual(host.cmd_move("gcodes/d/a.gcode", "gcodes/d"), {"path": "gcodes/d/a.gcode"})
        self.assertEqual(host.client.calls, [])


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.folder = tmpdir(self)
        patcher = mock.patch.object(files, "download_folder", return_value=self.folder)
        patcher.start()
        self.addCleanup(patcher.stop)

    def host(self, download_to):
        client = FilesClient()
        client.download_to = download_to
        return FilesHost(client)

    def test_interrupted_download_keeps_its_part_file_and_says_where(self):
        def download_to(path, open_out):
            with open_out() as out:
                out.write(b"half")
            raise ConnectionResetError("reset")
        with self.assertRaisesRegex(PrinterError, "partial file kept") as cm:
            self.host(download_to).cmd_download("camera/t.mp4")
        self.assertIn("reset", str(cm.exception))
        self.assertEqual(os.listdir(self.folder), ["t.mp4.part"])

    def test_download_that_fails_before_opening_anything_raises_as_is(self):
        def download_to(path, open_out):
            raise PrinterError("offline")
        with self.assertRaisesRegex(PrinterError, "^offline$"):
            self.host(download_to).cmd_download("camera/t.mp4")
        self.assertEqual(os.listdir(self.folder), [])

    def test_download_that_cannot_get_its_final_name_is_kept_as_part(self):
        def download_to(path, open_out):
            with open_out() as out:
                out.write(b"data")
        with mock.patch.object(files, "_link_new", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(PrinterError, "couldn't give it its final name"):
                self.host(download_to).cmd_download("camera/t.mp4")
        self.assertEqual(os.listdir(self.folder), ["t.mp4.part"])

    def test_publish_gives_up_after_every_candidate_name_is_taken(self):
        with mock.patch.object(files, "_link_new", side_effect=FileExistsError):
            with self.assertRaisesRegex(PrinterError, "too many files"):
                files._publish("src", self.folder, "t.mp4")

    def test_new_file_gives_up_after_every_candidate_name_is_taken(self):
        with mock.patch("builtins.open", side_effect=FileExistsError):
            with self.assertRaisesRegex(PrinterError, "too many files"):
                files._new_file(self.folder, "t.mp4.part")

    def test_removing_a_missing_file_is_quiet(self):
        files._remove_quietly(os.path.join(self.folder, "gone"))


# ---------------------------------------------------------------------- peers

class PeersTests(unittest.TestCase):
    def test_write_json_failure_leaves_no_temp_file(self):
        folder = tmpdir(self)
        with mock.patch.object(peers.os, "replace", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                peers.write_json(os.path.join(folder, "p.json"), {"a": 1})
        self.assertEqual(os.listdir(folder), [])

    def test_write_json_failure_with_an_unremovable_temp_still_raises(self):
        folder = tmpdir(self)
        with mock.patch.object(peers.os, "replace", side_effect=OSError("full")), \
                mock.patch.object(peers.os, "remove", side_effect=OSError("busy")):
            with self.assertRaisesRegex(OSError, "full"):
                peers.write_json(os.path.join(folder, "p.json"), {"a": 1})

    def test_unknown_presence_state_is_incompatible(self):
        doc = {"schema": peers.SCHEMA, "plugin": "spooler", "version": 1, "ts": 100.0, "session": "s",
               "pid": 42, "state": "sleeping"}
        self.assertEqual(peers.peer_status(doc, now=100.0, pid=42), ("incompatible", "state 'sleeping'"))

    def test_stock_without_origin_is_an_error(self):
        doc = {"schema": peers.STOCK_SCHEMA, "version": peers.STOCK_VERSION, "session": "s", "origin": "nope"}
        self.assertEqual(peers.parse_stock(doc, {"session": "s"})["code"], "no_origin")

    def test_presence_without_a_data_folder_writes_nothing_and_starts_no_thread(self):
        p = peers.Presence("")
        self.assertFalse(p.write())
        p.start()
        self.assertIsNone(p._thread)
        p.stop()

    def test_stop_without_start_still_says_stopped(self):
        root = tmpdir(self)
        p = peers.Presence(root)
        p.stop()
        doc, _ = peers.read_json(peers.peer_file(root, peers.SELF))
        self.assertEqual(doc["state"], "stopped")

    def spooler_presence(self, root, **kw):
        doc = {"schema": peers.SCHEMA, "version": 1, "plugin": "spooler", "session": "s1", "pid": os.getpid(),
               "ts": 1000.0, "state": "active", "provides": {"stock": 1}, **kw}
        peers.write_json(peers.peer_file(root, peers.SPOOLER), doc)

    def test_spooler_with_another_stock_version_is_incompatible(self):
        root = tmpdir(self)
        self.spooler_presence(root, provides={"stock": 2})
        peer = peers.SpoolerLink(root, clock=lambda: 1000.0).spooler()
        self.assertEqual(peer["state"], "incompatible")
        self.assertIn("2", peer["detail"])
        self.assertEqual(peer["session"], "")

    def test_invalid_stock_versions_do_not_look_active_or_leak_raw_values(self):
        root = tmpdir(self)
        link = peers.SpoolerLink(root, clock=lambda: 1000.0)
        for invalid in (None, True, {"unexpected": "value"}, "1"):
            for field in ({"version": invalid}, {"provides": {"stock": invalid}}):
                with self.subTest(field=field):
                    self.spooler_presence(root, **field)
                    peer = link.spooler()
                    self.assertEqual(peer["state"], "incompatible")
                    self.assertEqual(peer["detail"], "")
                    self.assertEqual(peer["session"], "")
        self.spooler_presence(root, provides={})
        self.assertEqual(link.spooler()["detail"], "")
        self.spooler_presence(root, version=2)
        self.assertIn("2", link.spooler()["detail"])

    def test_boolean_cannot_claim_stock_version_one(self):
        stock = peers.parse_stock({"schema": peers.STOCK_SCHEMA, "version": True}, None)
        self.assertEqual(stock["code"], "format")

    def test_unreadable_stock_list_is_an_error(self):
        root = tmpdir(self)
        self.spooler_presence(root)
        with open(peers.peer_file(root, peers.SPOOLER, peers.STOCK_FILE), "w") as f:
            f.write("{oops")
        peer, stock = peers.SpoolerLink(root, clock=lambda: 1000.0).stock()
        self.assertEqual(peer["state"], "active")
        self.assertEqual((stock["state"], stock["code"]), ("error", "unreadable"))


# ---------------------------------------------------------------------- agent

class AgentHelperTests(unittest.TestCase):
    def test_carbon_fibre_sub_type_names_the_cf_material(self):
        self.assertEqual(agent.generic_filament_id("PLA", "CF"), agent.generic_filament_id("PLA-CF"))
        self.assertTrue(agent.generic_filament_id("PLA", "CF"))

    def test_version_and_access_code_replies(self):
        self.assertEqual(agent.version_reply(None)["info"]["module"][0],
                         {"name": "ota", "sw_ver": "", "product_name": "Snapmaker U1"})
        self.assertEqual(agent.access_code_reply(None), {"system": {"command": "get_access_code", "access_code": ""}})

    def test_command_without_a_known_section_is_unsupported(self):
        self.assertEqual(agent.parse_command('{"camera": {"command": "x"}}'), {"kind": "unsupported", "seq": ""})

    def test_command_whose_name_is_not_text_is_invalid(self):
        self.assertEqual(agent.parse_command('{"print": {"command": 5}}'), {"kind": "invalid"})

    def three_mf(self, names):
        path = os.path.join(tmpdir(self), "job.gcode.3mf")
        with zipfile.ZipFile(path, "w") as z:
            for n in names:
                z.writestr(n, "G28 ; %s\n" % n)
        return path

    def test_single_plate_of_another_number_is_used(self):
        path = self.three_mf(["Metadata/plate_2.gcode", "Metadata/other.txt"])
        work = tmpdir(self)
        tmp = agent._copy_job(path, 1, work)
        with open(tmp) as f:
            self.assertIn("plate_2", f.read())

    def test_failed_copy_leaves_no_work_file(self):
        path = self.three_mf(["Metadata/plate_2.gcode", "Metadata/plate_3.gcode"])
        work = tmpdir(self)
        with self.assertRaisesRegex(agent.JobError, "no G-code for plate 1"):
            agent._copy_job(path, 1, work)
        self.assertEqual(os.listdir(work), [])

    def test_removing_a_missing_work_file_is_quiet(self):
        agent._remove(os.path.join(tmpdir(self), "gone.gcode"))


class RunJobTests(unittest.TestCase):
    """run_job's later checks, against FakePrinter (as test_agent.FakeJobTests)."""

    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.client = Moonraker(self.fake.host, timeout=5)
        self.work = tmpdir(self)
        self.path = os.path.join(self.work, "..", os.path.basename(self.work) + "-job.gcode")
        with open(self.path, "w", newline="") as f:
            f.write(SAMPLE)
        self.addCleanup(os.remove, self.path)

    def run_job(self, **kw):
        return agent.run_job(self.client, self.path, "My part", 1, "[3, 1]", {"purifier": "auto"},
                             lambda v: {"bed_level": False}, {"bed_leveling": False}, "0.10.0", self.work, **kw)

    @staticmethod
    def accept(view, filaments, mapping, prefs, lines, cfg):
        return {"map": mapping, "prefs": prefs, "purifier": "auto"}

    def test_cancel_while_the_print_setup_was_open_sends_nothing(self):
        with self.assertRaises(agent.Cancelled):
            self.run_job(choose=self.accept, cancelled=lambda: True)
        self.assertEqual(self.fake.order, [])
        self.assertEqual(os.listdir(self.work), [])

    def test_printer_busy_after_the_print_setup_sends_nothing(self):
        def choose(*a):
            self.fake.state = "printing"
            return self.accept(*a)
        with self.assertRaisesRegex(agent.JobError, "busy"):
            self.run_job(choose=choose)
        self.assertEqual(self.fake.order, [])

    def test_switchable_busy_printer_without_a_print_setup_is_refused(self):
        self.fake.state = "printing"
        with self.assertRaisesRegex(agent.JobError, "busy"):
            self.run_job(switchable=True)
        self.assertEqual(self.fake.order, [])

    def test_cancel_right_after_the_upload_starts_nothing(self):
        done = []
        real = self.client.upload

        def upload(*a, **kw):
            real(*a, **kw)
            done.append(1)
        self.client.upload = upload
        with self.assertRaises(agent.Cancelled):
            self.run_job(cancelled=lambda: bool(done))
        self.assertEqual([k for k, _ in self.fake.order], ["upload"])

    def test_nothing_to_set_before_the_print_sends_no_script(self):
        def choose(*a):
            return {"map": {}, "prefs": {}, "purifier": "auto", "multiace": True}
        job = self.run_job(choose=choose)
        self.assertEqual(job["script"], "")
        self.assertEqual([k for k, _ in self.fake.order], ["upload", "start"])


# ---------------------------------------------------------------------- spoolman

class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.body


class FakeOpener:
    def __init__(self, answers):
        self.answers, self.requests = answers, []

    def open(self, req, timeout=None):
        self.requests.append((req.get_method(), req.full_url))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(json.dumps(answer).encode())


class SpoolmanTests(unittest.TestCase):
    def test_url_without_scheme_gets_http(self):
        self.assertEqual(sm.Spoolman("box:7912/").url, "http://box:7912")

    def test_connect_without_a_printer_goes_direct(self):
        opener = FakeOpener([{"status": "healthy"}])
        smc = sm.Spoolman("http://box:7912", opener=opener)
        self.assertEqual(smc.connect(), {"via": "direct", "active_spool": None})
        self.assertEqual(opener.requests, [("GET", "http://box:7912/api/v1/health")])
        self.assertIsNone(smc.printer_spoolman)

    def test_proxy_answer_that_is_not_an_object_is_returned_as_is(self):
        mr = mock.Mock()
        mr.request.return_value = [1, 2]
        smc = sm.Spoolman("", mr)
        smc.via_moonraker = True
        self.assertEqual(smc.call("GET", "/v1/spool"), [1, 2])

    def test_http_error_is_a_rejection(self):
        err = urllib.error.HTTPError("http://box/api/v1/spool", 500, "boom", {}, io.BytesIO(b""))
        smc = sm.Spoolman("http://box", opener=FakeOpener([err]))
        with self.assertRaises(sm.SpoolmanError) as cm:
            smc.spools()
        self.assertEqual(cm.exception.code, "rejected")

    def test_save_pa_does_not_recreate_an_existing_field(self):
        opener = FakeOpener([[{"key": sm.PA_FIELD}], {"id": 3, "extra": {}}, {"id": 3}])
        sm.Spoolman("http://box", opener=opener).save_pa(3, "k", 0.04)
        self.assertEqual([m for m, _ in opener.requests], ["GET", "GET", "PATCH"])

    def test_match_score_needs_both_materials(self):
        self.assertIsNone(sm.match_score({"type": ""}, {"material": "PLA"}))

    def test_match_score_charges_another_type_of_the_same_family(self):
        spool = {"material": "PLA", "vendor": "Generic", "colour": "#FF0000"}
        exact = sm.match_score({"type": "PLA", "colour": "#FF0000"}, spool)
        self.assertEqual(sm.match_score({"type": "PLA+", "colour": "#FF0000"}, spool) - exact, 6.25)   # 50 * 15 / 120

    def test_match_score_prefers_the_same_vendor(self):
        spool = {"material": "PLA", "vendor": "Generic", "colour": "#FF0000"}
        same = sm.match_score({"type": "PLA", "colour": "#FF0000", "vendor": "generic"}, spool)
        other = sm.match_score({"type": "PLA", "colour": "#FF0000", "vendor": "Snapmaker"}, spool)
        self.assertEqual(other - same, 3.125)   # 25 * 15 / 120


# ---------------------------------------------------------------------- u1

def head(i, loaded=True, ftype="PLA", colour="#FF0000"):
    return {"index": i, "loaded": loaded, "type": ftype if loaded else "", "colour": colour if loaded else None,
            "vendor": "Generic", "nozzle": ""}


class U1HelperTests(unittest.TestCase):
    def test_cover_fan_without_a_usable_speed_changes_nothing(self):
        with self.assertRaisesRegex(ValueError, "nothing to change"):
            u1.cover_fan_command("inner", "fast")

    def test_more_filaments_than_loaded_heads_share_the_best_head(self):
        heads = [head(0), head(1, loaded=False), head(2, loaded=False), head(3, ftype="PETG", colour="#00FF00")]
        filaments = [{"index": 0, "type": "PLA", "colour": "#FF0000"}, {"index": 1, "type": "PETG", "colour": "#00FF00"},
                     {"index": 2, "type": "PLA", "colour": "#EE0000"}]
        self.assertEqual(u1.auto_map(filaments, heads), {0: 0, 1: 3, 2: 0})

    def test_mapping_to_unknown_filaments_or_heads_warns_nothing(self):
        heads = [head(i) for i in range(4)]
        filaments = [{"index": 0, "type": "PLA"}]
        mapping = {0: 9, 5: 0}
        self.assertEqual(u1.mapping_warnings(filaments, heads, mapping), [])
        self.assertEqual(u1.warning_ids(filaments, heads, mapping), [])

    def test_filament_config_can_carry_the_softening_point(self):
        self.assertIn(" SOFT=55", u1.filament_config_command(0, "Generic", "PLA", soft=55.7))

    def test_unreadable_softening_falls_back_to_the_material(self):
        self.assertEqual(u1.softening("PETG", "warm"), u1.softening("PETG"))

    def test_ace_view_skips_absent_units_and_reads_text_colours(self):
        ace = {"api_version": u1.ACE_API, "mode": "multi", "aces": [
            "junk", {"unit_present": False}, {"idx": 2, "slots": [{"material": "PLA", "color": "#00ff00"}]}]}
        view = u1.ace_view(ace)
        self.assertEqual([unit["index"] for unit in view["units"]], [2])
        self.assertEqual(view["units"][0]["slots"][0]["colour"], u1.norm_colour("#00ff00"))


# ---------------------------------------------------------------------- gcode

def png_b64(size):
    return base64.b64encode(b"\x89PNG" + bytes(size)).decode()


def thumb_block(w, data):
    return ["; thumbnail begin %dx%d %d" % (w, w, len(data)), "; " + data, "; thumbnail end"]


class GcodeTests(unittest.TestCase):
    def test_used_tools_counts_each_once_and_ignores_out_of_range(self):
        self.assertEqual(gcode.used_tools(["T0", "T1", "T0", "T99", "T1"]), [0, 1])

    def test_thumbnail_keeps_the_larger_when_a_smaller_follows(self):
        big, small = png_b64(30), png_b64(3)
        self.assertEqual(gcode.thumbnail(thumb_block(300, big) + thumb_block(32, small)), big)

    def test_thumbnail_absent_is_none(self):
        self.assertIsNone(gcode.thumbnail(["G28"]))

    def test_only_thumbnail_not_base64_is_none(self):
        self.assertIsNone(gcode.thumbnail(thumb_block(32, "not*base64!")))

    def test_earlier_purifier_without_was_is_removed_when_off(self):
        lines = ["PRINT_START", gcode.MARK + " purifier auto", "SET_PURIFIER_MODE MODE=1", ";LAYER_CHANGE", "G1 X1"]
        self.assertEqual(gcode.ensure_purifier(lines, "off"), ["PRINT_START", ";LAYER_CHANGE", "G1 X1"])

    def test_earlier_marker_not_followed_by_a_purifier_line_keeps_that_line(self):
        lines = ["PRINT_START", gcode.MARK + " purifier auto", "M400", ";LAYER_CHANGE", "G1 X1"]
        self.assertEqual(gcode.ensure_purifier(lines, "off"), ["PRINT_START", "M400", ";LAYER_CHANGE", "G1 X1"])

    def test_print_by_layer_needs_no_lift_fix(self):
        lines = ["; Change Tool0 -> Tool1", "G91", "G1 Z1 F600", "G90"]
        self.assertIs(gcode.by_object_toolchange_lift(lines, {"print_sequence": "by layer"}), lines)

    def test_g91_in_a_tool_change_that_is_not_a_lift_is_kept(self):
        lines = ["; print_sequence = by object", "; max_print_height = 100", "; Change Tool0 -> Tool1",
                 "G91", "G1 X5", "G90", "T1"]
        self.assertEqual(gcode.by_object_toolchange_lift(lines), lines)

    def test_recolour_skips_other_colour_settings_and_unloaded_or_missing_entries(self):
        lines = ["; filament_colour_type = 1;1", "; filament_colour = #111111;#222222"]
        heads = [head(0, colour="#FF0000"), head(1, loaded=False), head(2), head(3)]
        out = gcode.recolour_metadata(lines, {0: 1, 1: 0, 7: 2}, heads)
        self.assertEqual(out, ["; filament_colour_type = 1;1", "; filament_colour = #111111;#FF0000"])

    def test_process_with_every_option_off_only_tags_the_file(self):
        lines = ["; printer_model = Snapmaker U1", "M190 S60", "BED_MESH_CALIBRATE mesh_min=1,1 mesh_max=9,9"]
        off = {k: False for k in ("chamber_wait", "whole_bed_mesh", "by_object_lift_fix", "real_total_layers",
                                  "fan_off_probing", "recolour_metadata")}
        out, mode = gcode.process(lines, {}, {**off, "purifier": "off"}, {0: 0}, [head(0)], "1.0")
        self.assertEqual(out, [gcode.MARK + " version 1.0"] + lines)
        self.assertEqual(mode, "off")


# ---------------------------------------------------------------------- spooler_bridge

class SpoolerBridgeTests(unittest.TestCase):
    def test_read_json_without_a_folder_is_none(self):
        self.assertIsNone(sb.read_json("", "profiles.json"))

    def test_no_profiles_file_is_no_problem(self):
        self.assertEqual(sb.profiles_problem(None), "")

    def test_as_list_splits_orca_strings(self):
        self.assertEqual(sb.as_list('"Snapmaker U1"; "Other" ;'), ["Snapmaker U1", "Other"])

    def test_shown_name_leaves_other_presets_alone(self):
        self.assertEqual(sb.shown_name("Generic PLA"), "Generic PLA")

    def test_shown_names_keep_the_real_name_when_it_collides(self):
        names = ["Spooler/Red", sb.NAME_PREFIX + "Red"]
        self.assertEqual(sb.shown_names(names), {"Spooler/Red": "Spooler/Red", sb.NAME_PREFIX + "Red": sb.NAME_PREFIX + "Red"})

    def test_published_preset_that_is_not_installed_falls_back_to_colour(self):
        presets = [{"name": sb.NAME_PREFIX + "Generic PLA Red", "vendor": "Generic", "filament_type": "PLA",
                    "colour": "#FF0000"}]
        profiles = {"version": sb.PROFILES_VERSION, "filaments": {"5": {"Snapmaker U1": "Gone preset"}}}
        spool = {"id": 1, "filament_id": 5, "vendor": "Generic", "material": "PLA", "colour": "#FF0000"}
        self.assertNotEqual(sb.preset_for_spool(presets, spool, profiles, "Snapmaker U1"), "Gone preset")


# ---------------------------------------------------------------------- settings

class SettingsTests(unittest.TestCase):
    def store(self, data=None):
        saved = []
        return settings.Store(load=lambda: json.dumps(data or {}), save=saved.append), saved

    def test_expert_print_dialog_never_means_off(self):
        store, _ = self.store({"mode": settings.EXPERT, "print_dialog": "never"})
        self.assertIs(store.effective()["print_dialog"], False)

    def test_invalid_language_printers_and_wrong_types_are_ignored(self):
        store, saved = self.store()
        before = store.effective()
        after = store.update({"ui_language": "xx", "printers": "nope", "host": 5})
        self.assertEqual(after, before)
        self.assertEqual(saved, [])


if __name__ == "__main__":
    unittest.main()
