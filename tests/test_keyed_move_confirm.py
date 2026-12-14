"""Code review H2 (owner, 2026-12-07): a saved U1 with an API key never moves to a new address by itself. A search
that finds its serial elsewhere holds the move for the page's banner (Accept / Ignore); its key is never sent to the
new address before the owner accepts. U1s without a key keep following their serial. The search and the probe are
stubs: no multicast, no printer.
Run: python3 -m unittest tests/test_keyed_move_confirm.py -v"""

import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

KEYED = {"name": "Workshop", "host": "10.0.0.5", "api_key": "TOP-SECRET", "id": "SNA"}
HELD = {"name": "Workshop", "old": "10.0.0.5", "ip": "10.0.0.7"}


class KeyedMove(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        import pathlib
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1"})
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["log"] = lambda *a: None
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = self.ns["get_store"](self.page)
        self.keys = []   # (address probed, API key sent)
        disc = self.ns["discover"]
        disc.search = lambda *a, **k: [{"ip": "10.0.0.7", "name": "Workshop", "serial": "SNA"}]
        disc.probe = self.probe
        self.ns["_granted"].update({"http://224.0.0.251", "http://10.0.0.7"})

    def probe(self, client):
        self.keys.append((client.hostname, client.api_key))
        return {"name": "Workshop", "serial": "SNA"}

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

    def held(self, moves=None):
        """The held moves as the page last got them ("held"), or `moves` (pending_moves()): name, old and new address."""
        if moves is None:
            moves = [m for m in self.posted if m.get("type") == "held"][-1]["items"]
        return [{k: m[k] for k in ("name", "old", "ip")} for m in moves]

    def saved(self):
        return self.store.effective()["printers"]

    def keyed(self, *more):
        self.store.update({"printers": [dict(KEYED), *more], "active_printer": "10.0.0.5"})

    def test_keyed_u1_at_a_new_address_waits_and_its_key_stays_home(self):
        self.keyed()
        reply = self.send(type="discover", force=True)
        self.assertEqual(self.keys, [("10.0.0.7", "")])   # probed without the saved key
        self.assertEqual(reply["result"]["moved"], [])
        self.assertEqual(self.held(), [HELD])
        self.assertEqual(self.saved(), [KEYED])
        self.assertEqual(self.store.effective()["active_printer"], "10.0.0.5")
        self.assertEqual(self.ns["_moved"], {})
        self.assertNotIn("http://10.0.0.7", self.store.effective()["network_origins"])
        self.assertNotIn({"type": "selection_changed"}, self.posted)
        self.assertEqual(self.page._target().host, "10.0.0.5")
        words = self.ns["pending_moves"]()[0]
        self.assertEqual((words["yes"], words["no"]), ("Accept", "Ignore"))
        self.assertTrue(words["text"].startswith("Workshop answers at 10.0.0.7, not at its saved address 10.0.0.5."), words)

    def test_the_tab_gets_the_banner_when_it_opens(self):
        self.keyed()
        self.send(type="discover", force=True)
        self.posted.clear()

        def no_printer(svc):   # no connection attempt: only what hello posts first
            raise ValueError("no printer")
        self.page._select = no_printer
        self.send(type="hello")
        self.assertEqual(self.held(), [HELD])

    def test_accept_moves_it_like_the_automatic_path(self):
        self.keyed()
        self.send(type="discover", force=True)
        reply = self.send(type="held", ip="10.0.0.7", accept=True)
        self.assertEqual(reply["result"], {"host": "10.0.0.7"})
        self.assertEqual(self.saved(), [{**KEYED, "host": "10.0.0.7"}])
        self.assertEqual(self.store.effective()["active_printer"], "10.0.0.7")
        self.assertEqual(self.ns["_moved"], {"10.0.0.5": "10.0.0.7"})
        self.assertIn("http://10.0.0.7", self.store.effective()["network_origins"])
        self.assertIn({"type": "selection_changed"}, self.posted)
        self.assertEqual(self.held(self.ns["pending_moves"]()), [])
        self.assertIn("error", self.send(type="held", ip="10.0.0.7", accept=True))   # nothing left to accept

    def test_ignore_drops_it_for_the_session(self):
        self.keyed()
        self.send(type="discover", force=True)
        self.assertEqual(self.send(type="held", ip="10.0.0.7", accept=False)["result"], {"ignored": True})
        self.assertEqual(self.held(), [])   # the banner gone
        self.send(type="discover", force=True)
        self.assertEqual(self.held(), [])   # not raised again
        self.assertEqual(self.saved(), [KEYED])
        self.assertEqual(self.ns["_moved"], {})

    def test_keyless_u1_still_follows_by_itself(self):
        self.store.update({"printers": [{**KEYED, "api_key": ""}], "active_printer": "10.0.0.5"})
        reply = self.send(type="discover", force=True)
        self.assertEqual(reply["result"]["moved"], [{"name": "Workshop", "ip": "10.0.0.7"}])
        self.assertEqual(self.held(), [])
        self.assertEqual(self.saved()[0]["host"], "10.0.0.7")
        self.assertEqual(self.ns["_moved"], {"10.0.0.5": "10.0.0.7"})

    def test_every_automatic_move_is_said_once(self):
        """U1-044: a keyless U1 that follows its serial is a notice on the open page, whoever searched; the tab's own
        search says it in its reply instead (one line, not two)."""
        import weakref
        self.ns["_page_ref"] = weakref.ref(self.page)
        keyless = {**KEYED, "api_key": ""}
        notices = lambda: [m["text"] for m in self.posted if m.get("type") == "notice"]   # noqa: E731
        self.store.update({"printers": [dict(keyless)], "active_printer": "10.0.0.5"})
        self.assertEqual(self.ns["relocated"](dict(keyless))["host"], "10.0.0.7")   # Print and Send's search
        self.assertEqual(notices(), ["Workshop is now at 10.0.0.7"])
        self.posted.clear()
        self.store.update({"printers": [dict(keyless)], "active_printer": "10.0.0.5"})
        reply = self.send(type="discover", force=True)
        self.assertEqual(reply["result"]["moved"], [{"name": "Workshop", "ip": "10.0.0.7"}])
        self.assertEqual(notices(), [])

    def test_print_and_send_never_moves_a_keyed_u1(self):
        self.keyed()
        self.assertIsNone(self.ns["relocated"](dict(KEYED)))   # the upload's own error stands
        self.assertEqual(self.saved(), [KEYED])
        self.assertEqual(self.keys, [("10.0.0.7", "")])
        self.assertEqual(self.held(self.ns["pending_moves"]()), [HELD])   # left for the banner

    def test_a_search_outside_the_page_shows_the_banner_at_once(self):
        """Print and Send's forced search (relocated) or a background search, the tab already open: the held move
        reaches the open pages at once, with no hello."""
        import weakref
        self.ns["_page_ref"] = weakref.ref(self.page)
        self.keyed()
        self.ns["relocated"](dict(KEYED))
        self.assertEqual(self.held(), [HELD])
        self.posted.clear()
        self.ns["scan_network"](self.store, force=True)   # the same move again: nothing new to show
        self.assertEqual([m for m in self.posted if m.get("type") == "held"], [])
        self.ns["ignore_move"]("10.0.0.7")
        self.ns["_ignored"].clear()
        self.ns["scan_network"](self.store, force=True)   # held again after the banner went: shown again
        self.assertEqual(self.held(), [HELD])
        self.posted.clear()
        self.store.update({"printers": [{**KEYED, "name": "Bench"}]})   # renamed meanwhile
        self.ns["scan_network"](self.store, force=True)   # same address, the held move changed: shown again
        self.assertEqual([m["name"] for m in [m for m in self.posted if m.get("type") == "held"][-1]["items"]], ["Bench"])

    def test_a_merge_that_takes_the_key_to_the_new_address_waits_too(self):
        self.keyed({"name": "Typed", "host": "10.0.0.7", "api_key": ""})
        reply = self.send(type="discover", force=True)
        self.assertEqual(self.held(), [HELD])
        self.assertEqual(len(self.saved()), 2)
        self.assertEqual(self.saved()[1]["api_key"], "")
        self.send(type="held", ip="10.0.0.7", accept=True)
        self.assertEqual(self.saved(), [{"name": "Typed", "host": "10.0.0.7", "api_key": "TOP-SECRET", "id": "SNA"}])

    def test_adding_the_offer_does_not_save_a_keyless_copy(self):
        """An unreached new address is offered ("Allow and use"): the add holds the move for the banner too."""
        self.ns["_granted"].discard("http://10.0.0.7")
        self.keyed()
        self.send(type="discover", force=True)
        self.ns["_granted"].add("http://10.0.0.7")
        self.send(type="discover_add", ip="10.0.0.7", use=True)
        self.assertEqual(self.saved(), [KEYED])
        self.assertEqual(self.held(self.ns["pending_moves"]()), [HELD])

    def test_device_tab_accepts_an_address_already_allowed(self):
        self.keyed()
        self.send(type="discover", force=True)
        self.page.handle({"id": 7, "type": "held", "ip": "10.0.0.7", "accept": True}, browser=True)
        deadline = time.time() + 10
        while time.time() < deadline and not any(m.get("id") == 7 for m in self.posted):
            time.sleep(0.02)
        self.assertEqual(self.saved()[0]["host"], "10.0.0.7")


if __name__ == "__main__":
    unittest.main()
