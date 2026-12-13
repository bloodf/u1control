"""Spooler found on the plugin mesh (U1-001, U1-004): its stock and Spoolman come from its "spool_source" capability,
whichever OrcaSlicer window writes the presence files, and U1 Control's link changes reach it as "slot_links"."""

import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "u1control"))
import mesh  # noqa: E402
import peers  # noqa: E402


def rows():
    return [{"id": 9, "filament_id": 31, "name": "Fire Red", "vendor": "Snapmaker", "material": "PLA",
             "colour": "EE1111", "colours": [], "remaining": 80.0, "initial": 1000.0, "location": "",
             "low": True, "use_first": True, "u1_bound": False},
            {"id": 7, "filament_id": 30, "name": "Matte Black", "vendor": "Generic", "material": "PLA",
             "colour": "111111", "colours": [], "remaining": 700.0, "initial": 1000.0, "location": "Snapmaker U1 T1",
             "low": False, "use_first": False, "u1_bound": True}]


def source(**over):
    return {"v": 1, "source": "spoolman", "origin": "http://box:7912", "gen": 3, "count": 2, "ts": time.time(),
            "low_stock_grams": 100, "rows": rows(), "error": "", **over}


class MeshSpoolerTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.spooler = mesh.Mesh("spooler", "Spooler", "0.42.0", self.root)
        self.u1 = mesh.Mesh("u1control", "U1 Control", "0.39.1", self.root)
        for m in (self.spooler, self.u1):
            m.ready()
            self.addCleanup(m.leave)
        self.u1.join(caps={"printers": {"v": 1, "family": "u1"}})
        self.link = peers.SpoolerLink(self.root, "0.39.1", log=lambda text: None)
        self.link.presence.mesh = self.u1

    def leader_elsewhere(self):
        """Spooler's presence and stock.json written by the leader window: another OrcaSlicer process."""
        os.makedirs(os.path.join(self.root, "spooler"))
        presence = {"schema": "orca-plugin-presence", "version": 1, "plugin": "spooler", "session": "leader",
                    "pid": os.getpid() + 1, "ts": time.time(), "state": "active", "provides": {"stock": 1},
                    "spoolman": {"source": "spoolman", "origin": "http://box:7912"}, "links": 5}
        with open(os.path.join(self.root, "spooler", "presence.json"), "w", encoding="utf-8") as f:
            json.dump(presence, f)

    def test_spooler_in_this_window_is_running_with_its_spoolman_though_another_window_writes_the_file(self):
        self.leader_elsewhere()
        self.spooler.join(caps={"spool_source": source(), "stock": {"v": 1}})
        peer = self.link.spooler()
        self.assertEqual((peer["state"], peer["origin"], peer["session"]), ("active", "http://box:7912", self.spooler.session))

    def test_stock_comes_from_the_capability_with_spoolers_marks(self):
        self.spooler.join(caps={"spool_source": source(), "stock": {"v": 1}})
        peer, stock = self.link.stock()
        self.assertNotIn("source", peer)
        self.assertEqual((stock["state"], stock["code"], stock["key"]), ("ok", "ok", "%s:3" % self.spooler.session))
        self.assertEqual([(r["id"], r["low"], r["use_first"]) for r in stock["rows"]], [(9, True, True), (7, False, False)])
        self.assertEqual((stock["low_stock_grams"], stock["origin"]), (100, "http://box:7912"))

    def test_not_read_yet_waits_and_errors_and_other_sources_are_said(self):
        self.spooler.join(caps={"spool_source": source(ts=0, rows=[])})
        self.assertEqual(self.link.stock()[1]["code"], "waiting")
        self.spooler.update(caps={"spool_source": source(rows=[])})   # Spooler's unread cap re-published with a time
        self.assertEqual(self.link.stock()[1]["code"], "waiting")
        self.spooler.update(caps={"spool_source": source(error="refused")})
        self.assertEqual(self.link.stock()[1]["code"], "spoolman_error")
        self.spooler.update(caps={"spool_source": source(source="bambu", origin="")})
        self.assertEqual(self.link.stock()[1]["code"], "not_spoolman")

    def test_a_mesh_spooler_without_the_capability_reads_the_leaders_files(self):
        self.leader_elsewhere()
        self.spooler.join(caps={"stock": {"v": 1}})
        peer = self.link.spooler()
        self.assertEqual((peer["state"], peer["origin"], peer["links"]), ("active", "http://box:7912", 5))

    def test_off_the_mesh_another_windows_file_is_still_another_window(self):
        self.leader_elsewhere()
        self.link.presence.mesh = None
        self.assertEqual(self.link.spooler()["state"], "other_process")

    def test_a_refresh_asks_spooler_through_the_mailbox_and_link_changes_move_slot_links(self):
        self.spooler.join(caps={"spool_source": source()})
        self.link.want_stock(refresh=True)
        self.assertEqual([r["action"] for r in self.spooler.drain_inbox()], ["refresh"])
        self.link.want_stock()
        self.assertEqual(self.spooler.drain_inbox(), [])
        self.assertEqual(self.link.slot_links(), {"v": 1, "links": 0})
        self.link.links_changed()
        self.assertGreater(self.link.slot_links()["links"], 0)


if __name__ == "__main__":
    unittest.main()
