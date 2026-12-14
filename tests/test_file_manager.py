"""File manager: create folders and move files or folders between folders of one root."""

import os
import sys
import unittest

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
