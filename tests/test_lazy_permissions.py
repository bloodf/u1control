"""GitHub discussion #198: 0.32.0 asked for OrcaSlicer's tools, 127.0.0.1 and the mDNS group at load, and saying no
to that one dialog stopped the plugin from loading. Now the load asks only for what the saved settings use (the
printers, Spoolman, 127.0.0.1 with two or more U1s, the mDNS group once a search was allowed); the tools are asked for
by OrcaSlicer at the first project sync, the mDNS group at the first search and 127.0.0.1 when a second U1 is saved.
A "no" turns off that feature alone. Fake orca host, stub search; never a real printer.
Run: python3 -m unittest tests/test_lazy_permissions.py -v"""

import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

MDNS, LOOPBACK = "http://224.0.0.251", "http://127.0.0.1"
TWO = [{"name": "Left", "host": "10.0.0.5", "api_key": ""}, {"name": "Right", "host": "10.0.0.6", "api_key": ""}]


class LazyPermissions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.tmp = tempfile.mkdtemp()
        cls.artifact = str(build.build(out_dir=pathlib.Path(cls.tmp)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.storage, ignore_errors=True)
        self.load()

    def load(self):
        self.orca = fakes.install_orca(storage=self.storage)
        self.ns = ns = fakes.load_wheel(self.artifact)
        ns["log"] = lambda *a: None
        ns["bridge"].DEFAULT_PORT = 0   # a free port: never the real one an OrcaSlicer may hold
        self.addCleanup(fakes.unload_page, self, ns)
        self.page, self.posted = ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = ns["get_store"](self.page)
        self.searches, self.asked = [], []
        ns["discover"].search = lambda *a, **k: self.searches.append(1) or []

    def register(self):
        self.ns["U1Control"]().register_capabilities()
        return self.orca.permission_requests[-1]

    def answer(self, yes):
        """OrcaSlicer's network dialog, answered: records each scheme://host asked about at runtime (the audit event
        of moonraker's probe; its back-off keeps a refused host from being asked again at once)."""
        moonraker = self.ns["moonraker"]
        moonraker._host_wide.clear()
        moonraker._host_asked.clear()

        def ask(url):
            self.asked.append(url)
            if not yes:
                raise PermissionError("Plugin attempted audited operation without permission")
        return mock.patch.object(moonraker._PROBE, "open", side_effect=ask)

    def send(self, **msg):
        rid = len(self.posted) + 100
        self.page.on_message({"id": rid, **msg})
        deadline = time.time() + 10
        while time.time() < deadline:
            reply = next((m for m in self.posted if m.get("type") == "reply" and m.get("id") == rid), None)
            if reply:
                return reply
            time.sleep(0.02)
        self.fail("no reply to %r" % msg)

    # ---- at load

    def test_download_folder_grant_covers_the_files_in_it(self):
        """GitHub #248: the bare folder covered only the folder, so each new file (.part, then its final name) was its
        own audited open, refused off the UI thread. "<folder>/*" grants the folder and what is under it, nothing else."""
        folder = os.path.join(os.path.expanduser("~"), "Downloads", "u1control")
        self.assertEqual(self.register()["fs_readwrite"], [folder + "/*"])

    def test_one_u1_asks_for_neither_tools_nor_the_bridge_nor_the_search(self):
        self.store.update({"printers": TWO[:1]})
        self.load()
        asked = self.register()
        self.assertEqual(asked["network_http"], ["http://10.0.0.5"])
        self.assertNotIn("tools", asked)

    def test_two_u1s_ask_for_the_bridge_at_load(self):
        self.store.update({"printers": TWO})
        self.load()
        self.assertEqual(self.register()["network_http"], ["http://10.0.0.5", "http://10.0.0.6", LOOPBACK])

    # ---- the network search

    def test_first_search_asks_for_the_mdns_group_then_the_next_load_includes_it(self):
        with self.answer(True):
            reply = self.send(type="discover", force=True)
        self.assertNotIn("error", reply)
        self.assertEqual((self.asked, len(self.searches)), ([MDNS], 1))
        self.load()
        self.assertIn(MDNS, self.register()["network_http"])

    def guide_search(self):
        """The guide's Search, as its window delivers it: on this thread (OrcaSlicer's UI thread), the search itself
        on the guide's worker. (the asks' threads, the page's answer)"""
        guide = self.ns["make_guide"](self.storage)
        replies, threads = [], []
        guide._post = lambda message, window=None: replies.append(message)   # ui-foundation 5.22.5: the window that asked
        moonraker = self.ns["moonraker"]
        real = moonraker._PROBE.open
        moonraker._PROBE.open = lambda url: threads.append(threading.current_thread().name) or real(url)
        try:
            guide._on_message({"wizard": {"op": "run", "name": "find_printers", "args": {}, "id": 1}})
            deadline = time.time() + 10
            while not replies and time.time() < deadline:
                time.sleep(0.02)
        finally:
            moonraker._PROBE.open = real
        self.assertTrue(replies, "no answer to the search")
        return threads, replies[0]

    def test_the_setup_guide_search_asks_for_the_mdns_group_first_on_the_ui_thread(self):
        with self.answer(True):
            threads, reply = self.guide_search()
        self.assertEqual((self.asked, len(self.searches)), ([MDNS], 1))
        self.assertEqual(threads, [threading.current_thread().name])   # never on the guide's worker: refused there
        self.assertTrue(reply["ok"], reply)

    def test_no_to_the_setup_guide_search_says_so_and_a_new_search_asks_again(self):
        with self.answer(False):
            threads, reply = self.guide_search()
        self.assertFalse(reply["ok"])
        self.assertIn("did not allow U1 Control to search the network", reply["text"])
        self.assertEqual((self.searches, threads), ([], [threading.current_thread().name]))
        self.ns["moonraker"]._host_asked.clear()   # past the back-off: Search again asks again
        with self.answer(True):
            threads, reply = self.guide_search()
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(len(self.searches), 1)

    def test_the_guide_worker_never_asks(self):
        with self.answer(True):
            with self.assertRaises(PermissionError):
                self.ns["guide_actions"]()["find_printers"]({})
        self.assertEqual((self.asked, self.searches), ([], []))

    def test_no_to_the_search_says_so_and_searches_nothing(self):
        with self.answer(False):
            reply = self.send(type="discover", force=True)
        self.assertIn("did not allow U1 Control to search the network", reply["error"])
        self.assertEqual(self.searches, [])
        self.assertNotIn(MDNS, self.store.effective()["network_origins"])

    def test_automatic_search_for_a_saved_u1_never_opens_the_dialog(self):
        self.store.update({"printers": TWO[:1]})
        with self.answer(True):
            reply = self.send(type="discover", force=False)
        self.assertEqual((reply["result"]["printers"], self.asked, self.searches), ([], [], []))

    def test_cloud_recovery_never_discovers_on_lan_unless_asked(self):
        self.store.update({"snapmaker_cloud": True})
        with self.answer(True):
            reply = self.send(type="discover", force=False)
            self.assertEqual((reply["result"]["printers"], self.asked, self.searches), ([], [], []))
            self.assertIn("result", self.send(type="discover", force=True))
            self.assertEqual(len(self.searches), 1)
            self.assertFalse(self.ns["allow_search"](self.store, False))

    def test_print_and_send_never_searches_without_the_grant(self):
        self.store.update({"printers": [{"name": "W", "host": "10.0.0.5", "api_key": "", "id": "SNA"}]})
        with self.answer(True):
            self.assertIsNone(self.ns["relocated"]({"name": "W", "host": "10.0.0.5", "api_key": "", "id": "SNA"}))
        self.assertEqual((self.asked, self.searches), ([], []))

    # ---- the print bridge

    def test_second_u1_asks_for_the_bridge_and_no_turns_off_only_the_bridge(self):
        self.store.update({"printers": TWO[:1]})
        with self.answer(False):
            self.page.on_message({"type": "printers", "value": TWO, "id": 1})
        self.assertEqual(self.asked, [LOOPBACK])
        self.assertIsNone(self.ns["_bridge"])
        self.assertTrue([m for m in self.posted if m.get("type") == "notice" and "print bridge is not running" in m["text"]])
        self.assertEqual(len(self.store.effective()["printers"]), 2)   # the printers are saved all the same
        self.asked = []
        with self.answer(True):
            self.page.on_message({"type": "printers", "value": TWO, "id": 2})
        self.assertEqual(self.asked, [LOOPBACK])
        self.assertIsNotNone(self.ns["_bridge"])


if __name__ == "__main__":
    unittest.main()
