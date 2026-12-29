"""File manager: create folders and move files or folders between folders of one root."""

import os
import sys
import unittest
from unittest import mock

sys.path[:0] = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests")]

import fakes  # noqa: E402
from test_review_fixes import call, make_service  # noqa: E402
from service import Target  # noqa: E402


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.svc, self.pub = make_service(self, self.fake)

    def run_cmd(self, cmd, **args):
        return call(self, self.svc, self.pub, cmd, **args)

    def test_active_file_and_all_its_folders_are_protected(self):
        for state, filename in (("printing", "prints/set/part.gcode"),
                                ("paused", "/gcodes/prints/set/part.gcode"),
                                ("printing", "/oem/printer_data/gcodes/prints/set/part.gcode")):
            self.fake.extra["print_stats"] = {"state": state, "filename": filename}
            for path in ("gcodes/prints/set/part.gcode", "gcodes/prints/set", "gcodes/prints"):
                folder = not path.endswith(".gcode")
                for cmd, args in (("delete", {"is_dir": folder}), ("move", {"folder": "gcodes/archive"}),
                                  ("rename", {"name": "other" if folder else "other.gcode"})):
                    with self.subTest(state=state, filename=filename, path=path, cmd=cmd):
                        # The source exists for rename and the destination folder is empty for move.
                        self.fake.listing = ({"dirs": [{"dirname": "prints"}, {"dirname": "set"}],
                                              "files": [{"filename": "part.gcode"}]} if cmd == "rename" else None)
                        reply = self.run_cmd(cmd, path=path, **args)
                        self.assertIn("in use", reply.get("error", ""))
                        self.assertIn("part.gcode", reply["error"])
        self.assertEqual(self.fake.deleted, [])
        self.assertEqual(self.fake.moved, [])

    def test_siblings_and_similarly_named_folders_remain_editable(self):
        self.fake.extra["print_stats"] = {"state": "paused", "filename": "submarine/a.gcode"}
        self.assertIn("result", self.run_cmd("delete", path="gcodes/sub", is_dir=True))
        self.assertIn("result", self.run_cmd("move", path="gcodes/submarine/b.gcode", folder="gcodes/archive"))
        self.assertIn("result", self.run_cmd("rename", path="gcodes/a.gcode", name="other.gcode"))
        self.assertEqual(len(self.fake.deleted), 1)
        self.assertEqual(self.fake.moved, [("gcodes/submarine/b.gcode", "gcodes/archive/b.gcode"),
                                           ("gcodes/a.gcode", "gcodes/other.gcode")])

    def test_job_is_rechecked_before_each_write_and_released_on_completion(self):
        self.assertIn("result", self.run_cmd("delete", path="gcodes/b.gcode"))
        self.fake.state = "printing"
        self.assertIn("in use", self.run_cmd("delete", path="gcodes/a.gcode")["error"])
        self.assertEqual(self.fake.deleted, ["/server/files/gcodes/b.gcode"])
        self.fake.state = "complete"
        self.assertIn("result", self.run_cmd("delete", path="gcodes/a.gcode"))
        self.assertEqual(self.fake.deleted[-1], "/server/files/gcodes/a.gcode")

    def test_a_stale_directory_listing_cannot_allow_replacing_the_active_file(self):
        self.fake.extra["print_stats"] = {"state": "printing", "filename": "sub/a.gcode"}
        self.assertIn("in use", self.run_cmd("move", path="gcodes/a.gcode", folder="gcodes/sub")["error"])
        self.fake.extra["print_stats"] = {"state": "paused", "filename": "new.gcode"}
        self.assertIn("in use", self.run_cmd("rename", path="gcodes/b.gcode", name="new.gcode")["error"])
        self.assertEqual(self.fake.moved, [])

    def test_a_printer_change_during_the_job_check_cancels_the_delete(self):
        other = fakes.FakePrinter()
        self.addCleanup(other.close)

        def query(objects):
            self.svc.set_target(Target(other.host))
            return {"print_stats": {"state": "standby"}}

        self.svc.client.query = query
        self.assertIn("selected printer changed", self.run_cmd("delete", path="gcodes/a.gcode")["error"])
        self.assertEqual((self.fake.deleted, other.deleted), ([], []))

    def _listed(self):
        self.fake.listing = {"dirs": [], "files": [
            {"filename": "a.gcode", "size": 81, "modified": 12, "estimated_time": 30},
            {"filename": "b.gcode", "size": 81, "modified": 12, "estimated_time": 30}]}
        return self.run_cmd("files", path="gcodes")["result"]["files"][0]["revision"]

    def test_file_revision_belongs_to_one_selection_even_after_switching_back(self):
        revision = self._listed()
        other = fakes.FakePrinter()
        self.addCleanup(other.close)
        other.listing = self.fake.listing
        for device in (other, self.fake):
            self.svc.set_target(Target(device.host))
            result = self.run_cmd("delete", path="gcodes/a.gcode", revision=revision)
            self.assertIn("file changed", result.get("error", ""))
            self.assertNotEqual(self.run_cmd("file_revision", path="gcodes/a.gcode")["result"], revision)
        self.assertEqual((self.fake.deleted, other.deleted), ([], []))

    def test_file_reply_does_not_outlive_the_printer_queried(self):
        self._listed()
        other = fakes.FakePrinter()
        self.addCleanup(other.close)

        def switch(*args, **kwargs):
            self.svc.set_target(Target(other.host))
            return self.fake.listing

        self.svc.client.directory = switch
        self.assertIn("selected printer changed", self.run_cmd("files", path="gcodes").get("error", ""))

    def test_queued_file_actions_keep_the_original_arguments_and_toolhead_map(self):
        revision = self._listed()
        args = {"path": "gcodes/a.gcode", "revision": revision, "extruder_map": [0, 1, 2, 3]}
        with mock.patch.object(self.svc.jobs, "put") as enqueue:
            self.svc.submit(777, "print_file", args, self.svc.generation)
        args["extruder_map"].reverse()
        args.pop("revision")
        args["path"] = "gcodes/b.gcode"
        self.assertEqual(enqueue.call_args.args[0][2],
                         {"path": "gcodes/a.gcode", "revision": revision, "extruder_map": [0, 1, 2, 3]})

    def test_identical_duplicate_rows_are_ambiguous(self):
        revision = self._listed()
        self.fake.listing["files"].append(self.fake.listing["files"][0].copy())
        answer = self.run_cmd("delete", path="gcodes/a.gcode", revision=revision)
        self.assertIn("file changed", answer.get("error", ""))
        self.assertEqual(self.fake.deleted, [])

    def test_malformed_listing_cannot_clear_a_move_destination(self):
        revision = self._listed()
        self.svc.client.directory = lambda path, **kw: ({"files": "invalid"} if path == "gcodes/sub" else self.fake.listing)
        result = self.run_cmd("move", path="gcodes/a.gcode", folder="gcodes/sub", revision=revision)
        self.assertIn("error", result)
        self.assertEqual(self.fake.moved, [])

    def test_rename_checks_source_and_destination_in_one_listing(self):
        revision = self._listed()
        with mock.patch.object(self.svc.client, "directory", return_value=self.fake.listing) as listing:
            result = self.run_cmd("rename", path="gcodes/a.gcode", name="next.gcode", revision=revision)
        self.assertIn("result", result)
        self.assertEqual(listing.call_count, 1)
        self.assertEqual(self.fake.moved, [("gcodes/a.gcode", "gcodes/next.gcode")])

    def test_every_reviewed_file_operation_rechecks_the_printer_without_a_ui_refresh(self):
        for change in ({"size": 82}, {"modified": 12.5}, {"estimated_time": 31}, {"filament_weight_total": 7},
                       {"thumbnails": [{"relative_path": "new.png"}]}, {"filename": "left.gcode"}):
            revision = self._listed()
            self.fake.listing["files"][0].update(change)
            for cmd, args in (("delete", {}), ("move", {"folder": "gcodes/sub"}),
                              ("rename", {"name": "other.gcode"}), ("print_file", {})):
                with self.subTest(change=change, cmd=cmd):
                    reply = self.run_cmd(cmd, path="gcodes/a.gcode", revision=revision, **args)
                    self.assertIn("file changed", reply.get("error", ""))
        self.assertEqual((self.fake.started, self.fake.moved, self.fake.deleted), ([], [], []))

    def test_review_does_not_transfer_to_a_sibling_folder_or_ambiguous_entry(self):
        revision = self._listed()
        for path in ("gcodes/b.gcode", "gcodes/sub/a.gcode"):
            self.assertIn("file changed", self.run_cmd("delete", path=path, revision=revision)["error"])
        for bad in (False, 1, "", {}, []):
            self.assertIn("file changed", self.run_cmd("delete", path="gcodes/a.gcode", revision=bad)["error"])
        listing = self.fake.listing
        listing["dirs"].append({"dirname": "a.gcode"})
        self.assertIn("file changed", self.run_cmd("delete", path="gcodes/a.gcode", revision=revision)["error"])
        listing["dirs"].clear()
        listing["files"].append(dict(listing["files"][0], size=1))
        self.assertIn("file changed", self.run_cmd("delete", path="gcodes/a.gcode", revision=revision)["error"])
        self.assertIn("error", self.run_cmd("file_revision", path="gcodes/a.gcode"))
        self.assertEqual(self.fake.deleted, [])

    def test_unchanged_file_and_reprint_can_proceed_with_the_reviewed_revision(self):
        revision = self._listed()
        args = {"path": "gcodes/a.gcode", "revision": revision}
        self.assertEqual(self.run_cmd("file_revision", path=args["path"])["result"], revision)
        self.fake.listing["files"].reverse()
        self.fake.listing["files"][0]["size"] = 1  # an unrelated file changed
        self.assertIn("result", self.run_cmd("print_file", bed_level=False, **args))
        self.assertEqual(self.fake.started, ["a.gcode"])
        # FakePrinter normally serves one listing for every folder. The real destination must be empty.
        directory = self.svc.client.directory
        self.svc.client.directory = lambda path, **kw: {} if path == "gcodes/sub" else directory(path, **kw)
        self.assertIn("result", self.run_cmd("move", folder="gcodes/sub", **args))
        self.assertIn("result", self.run_cmd("rename", name="new.gcode", **args))
        self.assertIn("result", self.run_cmd("delete", **args))
        self.assertEqual(self.fake.deleted, ["/server/files/gcodes/a.gcode"])
        self.assertEqual(self.fake.moved, [("gcodes/a.gcode", "gcodes/sub/a.gcode"), ("gcodes/a.gcode", "gcodes/new.gcode")])

    def test_a_printer_change_during_the_final_directory_read_stops_the_operation(self):
        revision = self._listed()
        other = fakes.FakePrinter()
        self.addCleanup(other.close)
        def switch(*a, **kw):
            self.svc.set_target(Target(other.host))
            return self.fake.listing
        self.svc.client.directory = switch
        reply = self.run_cmd("delete", path="gcodes/a.gcode", revision=revision)
        self.assertIn("selected printer changed", reply["error"])
        self.assertEqual((self.fake.deleted, other.deleted), ([], []))

    def test_unverified_job_does_not_allow_a_destructive_guess(self):
        for stats in (None, {}, {"state": "unknown"}, {"state": "printing"}, {"state": "paused", "filename": ""}):
            with self.subTest(stats=stats):
                self.fake.extra["print_stats"] = stats
                reply = self.run_cmd("delete", path="gcodes/prints", is_dir=True)
                self.assertIn("check the active print", reply.get("error", ""))
        self.assertEqual(self.fake.deleted, [])

    def test_mkdir(self):
        self.assertIn("result", self.run_cmd("mkdir", path="gcodes/Benchy prints"))
        self.assertEqual(self.fake.made, ["gcodes/Benchy prints"])
        for bad in ("gcodes", "gcodes/.hidden", "gcodes/a;b", "gcodes/../x", "config/x"):
            self.assertIn("error", self.run_cmd("mkdir", path=bad), bad)
        self.assertEqual(self.fake.made, ["gcodes/Benchy prints"])

    def test_folders_skips_hidden(self):
        self.assertEqual(self.run_cmd("folders", root="gcodes")["result"], ["gcodes", "gcodes/sub"])

    def test_move_keeps_name(self):
        self.assertEqual(self.run_cmd("move", path="gcodes/a.gcode", folder="gcodes/sub")["result"], {"path": "gcodes/sub/a.gcode"})
        self.assertEqual(self.fake.moved, [("gcodes/a.gcode", "gcodes/sub/a.gcode")])

    def test_move_refusals(self):
        for path, folder in (("gcodes/sub", "gcodes/sub/inner"), ("gcodes/a.gcode", "camera"),
                             ("gcodes", "gcodes/sub"), ("gcodes/../a", "gcodes")):
            self.assertIn("error", self.run_cmd("move", path=path, folder=folder), (path, folder))
        self.assertEqual(self.fake.moved, [])


if __name__ == "__main__":
    unittest.main()
