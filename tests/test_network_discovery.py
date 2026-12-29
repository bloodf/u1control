"""U1s found on the network through the built wheel (owner, 2026-12-05: "the u1 need to find the printers the same
way kobra x does, scanning the network"): zero config, the found list, Add, a saved U1 followed to its new DHCP
address by serial, the preset's address following it, the multicast group asked for at load. The search and the
probe are stubs: no multicast, no printer.
Run: python3 -m unittest tests/test_network_discovery.py -v"""

import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
from test_u1control import wait_for  # noqa: E402

U1S = {"10.0.0.7": {"name": "Workshop", "serial": "SNA"}, "10.0.0.8": {"name": "Garage", "serial": "SNB"}}


class Discovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        import pathlib
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self, preset=None):
        self.orca = fakes.install_orca(preset=preset or {"name": "My U1", "printer_model": "Snapmaker U1"})
        self.ns = fakes.load_wheel(self.artifact)
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["bridge"].DEFAULT_PORT = 0
        self.ns["log"] = lambda *a: None
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append
        self.store = self.ns["get_store"](self.page)
        self.searches, self.probed = [], []
        self.answers = [{"ip": ip, "name": u["name"], "serial": u["serial"]} for ip, u in U1S.items()]
        disc = self.ns["discover"]
        disc.search = lambda *a, **k: self.searches.append(1) or list(self.answers)
        disc.probe = self.probe
        self.grant("224.0.0.251")   # the search allowed (tests/test_lazy_permissions.py asks for it)

    def probe(self, client):
        ip = client.hostname
        self.probed.append(ip)
        if ip not in U1S:
            raise ValueError("not a Snapmaker U1")
        return dict(U1S[ip])

    def grant(self, *ips):
        self.ns["_granted"].update("http://" + ip for ip in ips)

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

    def saved(self):
        return self.store.effective()["printers"]

    # ---- zero config

    def test_fresh_install_lists_every_u1_found(self):
        self.grant("10.0.0.7")
        reply = self.send(type="discover", force=True)
        self.assertEqual(reply["result"]["printers"], [
            {"ip": "10.0.0.7", "name": "Workshop", "state": "new", "needs_allow": False},
            {"ip": "10.0.0.8", "name": "Garage", "state": "new", "needs_allow": True}])
        self.assertEqual(self.probed, ["10.0.0.7"])   # an address OrcaSlicer was not asked about is never probed
        self.assertEqual(self.saved(), [])            # found is only offered, never saved by itself

    def test_add_saves_by_serial_and_uses_it(self):
        self.send(type="discover", force=True)
        reply = self.send(type="discover_add", ip="10.0.0.8", use=True)
        self.assertEqual(reply["result"], {"host": "10.0.0.8"})
        self.assertEqual(self.saved(), [{"name": "Garage", "host": "10.0.0.8", "api_key": "", "id": "SNB"}])
        self.assertEqual(self.store.effective()["active_printer"], "10.0.0.8")
        self.assertIn("http://10.0.0.8", self.store.effective()["network_origins"])   # asked for at the next load
        self.assertTrue(wait_for(lambda: {"type": "selection_changed"} in self.posted), self.posted)
        target = self.page._target()   # no preset address, no Settings address: the found U1
        self.assertEqual(target.host, "10.0.0.8")

    def test_two_found_u1s_added_one_after_the_other(self):
        self.grant("10.0.0.7", "10.0.0.8")
        self.send(type="discover", force=True)
        self.send(type="discover_add", ip="10.0.0.7")
        self.assertEqual(self.send(type="discover_add", ip="10.0.0.8")["result"], {"host": "10.0.0.8"})
        self.assertEqual([p["id"] for p in self.saved()], ["SNA", "SNB"])

    def asks(self):
        """moonraker.ask_host_wide calls as (origin, on the calling thread), granted at once."""
        import threading
        calls, main = [], threading.current_thread()
        mr = self.ns["moonraker"]

        def ask(url, force=False):
            calls.append((mr.permission_origin(url), threading.current_thread() is main))
            mr._host_wide.add(mr.permission_origin(url))
        mr.ask_host_wide = ask
        self.addCleanup(mr._host_wide.clear)
        return calls

    def test_the_second_saved_u1_asks_for_the_print_bridge_on_the_ui_thread(self):
        """NEON H3: OrcaSlicer asks for a permission only on its UI thread; the bridge's grant used to be asked on
        the add's worker thread, where OrcaSlicer refuses."""
        self.grant("10.0.0.7", "10.0.0.8")
        self.send(type="discover", force=True)
        calls = self.asks()
        self.send(type="discover_add", ip="10.0.0.7")
        self.assertNotIn(("http://127.0.0.1", False), calls)
        self.send(type="discover_add", ip="10.0.0.8")
        self.assertIn(("http://127.0.0.1", True), calls)
        self.assertNotIn(("http://127.0.0.1", False), calls)

    def test_the_guide_asks_for_the_printer_and_the_bridge_on_the_ui_thread(self):
        """NEON H3: the guide's checks run on a worker; their grants are asked before, on the guide's UI thread."""
        calls = self.asks()
        self.store.update({"host": "10.0.0.9", "printers": [{"name": "A", "host": "10.0.0.7", "api_key": ""},
                                                            {"name": "B", "host": "10.0.0.8", "api_key": ""}]})
        before = self.ns["GUIDE_BEFORE"]
        before["check_printer"]({})
        before["check_send"]({})
        self.assertIn(("http://10.0.0.9", True), calls)
        self.assertIn(("http://127.0.0.1", True), calls)
        self.assertEqual(sorted(before), ["check_printer", "check_send", "find_printers"])

    def test_add_refuses_what_was_not_offered_or_is_no_u1(self):
        self.assertIn("not among the ones found", self.send(type="discover_add", ip="10.0.0.8")["error"])
        self.answers.append({"ip": "10.0.0.20", "name": "Voron", "serial": ""})
        self.send(type="discover", force=True)
        self.assertIn("not a Snapmaker U1", self.send(type="discover_add", ip="10.0.0.20")["error"])
        self.assertEqual(self.saved(), [])

    def test_add_is_tab_only(self):
        self.send(type="discover", force=True)
        self.page.handle({"id": 5, "type": "discover_add", "ip": "10.0.0.8"}, browser=True)
        self.assertTrue(any(m.get("id") == 5 and "error" in m for m in self.posted))
        self.assertEqual(self.saved(), [])

    def test_search_at_most_once_a_minute_unless_asked(self):
        self.send(type="discover")
        self.send(type="discover")
        self.assertEqual(len(self.searches), 1)
        self.send(type="discover", force=True)
        self.assertEqual(len(self.searches), 2)

    # ---- a U1 whose Moonraker asks for a login (Spooler #175)

    def locked(self, key):
        """10.0.0.7 answers 401 unless asked with `key` (X-Api-Key); the logs are kept."""
        self.logs, keys = [], []
        self.ns["log"] = lambda *a: self.logs.append(" ".join(map(str, a)))
        real = self.probe

        def probe(client):
            keys.append(client.api_key)
            if client.hostname == "10.0.0.7" and client.api_key != key:
                err = self.ns["moonraker"].PrinterError("printer said: access denied (Unauthorized)")
                err.status = 401
                raise err
            return real(client)
        self.ns["discover"].probe = probe
        self.grant("10.0.0.7")
        return keys

    def test_a_u1_that_asks_for_a_login_is_offered_with_a_key_field(self):
        self.locked("sekret")
        offers = self.send(type="discover", force=True)["result"]["printers"]
        self.assertEqual(offers[0], {"ip": "10.0.0.7", "name": "Workshop", "state": "new", "needs_allow": False,
                                     "needs_key": True})
        self.assertNotIn("needs_key", offers[1])
        self.assertFalse(any("not a Snapmaker U1" in line for line in self.logs))

    def test_refresh_cannot_move_a_typed_key_to_another_offer_at_the_same_ip(self):
        keys = self.locked("fixture-key")
        offer = self.send(type="discover", force=True)["result"]["printers"][0]
        self.assertTrue(offer["needs_key"])
        self.answers[0]["name"] = "Another printer"
        changed = self.send(type="discover", force=True)["result"]["printers"][0]
        self.assertNotEqual(changed["name"], offer["name"])
        before = list(keys)
        reply = self.send(type="discover_add", ip=offer["ip"], api_key="fixture-key", offer=offer)
        self.assertIn("search again", reply.get("error", ""))
        self.assertEqual(keys, before, "a stale draft must never reach the probe")
        self.assertEqual(self.saved(), [])
        reply = self.send(type="discover_add", ip=changed["ip"], api_key="fixture-key", offer=changed)
        self.assertEqual(reply["result"], {"host": changed["ip"]})

    def test_an_offer_replaced_while_probing_is_not_saved(self):
        self.locked("fixture-key")
        offer = self.send(type="discover", force=True)["result"]["printers"][0]

        def change_offer(ip, key):
            self.ns["_scan"]["offers"][ip] = {**offer, "name": "Another printer"}
            return dict(U1S[ip])

        with self.assertRaisesRegex(ValueError, "search again"):
            self.ns["add_found"](self.store, offer["ip"], probe=change_offer, api_key="fixture-key", expected=offer)
        self.assertEqual(self.saved(), [])

    def test_discovery_refuses_a_typed_key_if_the_offer_has_no_key_field(self):
        self.grant("10.0.0.7")
        offer = self.send(type="discover", force=True)["result"]["printers"][0]
        self.assertNotIn("needs_key", offer)
        before = list(self.probed)
        reply = self.send(type="discover_add", ip=offer["ip"], api_key="stale-draft")
        self.assertIn("search again", reply.get("error", ""))
        self.assertEqual(self.probed, before)
        self.assertEqual(self.saved(), [])

    def test_adding_it_without_its_key_says_so(self):
        self.locked("sekret")
        self.send(type="discover", force=True)
        error = self.send(type="discover_add", ip="10.0.0.7")["error"]
        self.assertIn("API key", error)
        self.assertNotIn("not a Snapmaker U1", error)
        self.assertEqual(self.saved(), [])

    def test_adding_it_with_its_key_saves_the_key_and_never_logs_it(self):
        keys = self.locked("sekret")
        self.send(type="discover", force=True)
        reply = self.send(type="discover_add", ip="10.0.0.7", use=True, api_key=" sekret ")
        self.assertEqual(reply["result"], {"host": "10.0.0.7"})
        self.assertEqual(keys[-1], "sekret")
        self.assertEqual(self.saved(), [{"name": "Workshop", "host": "10.0.0.7", "api_key": "sekret", "id": "SNA"}])
        self.assertEqual(self.page._target().api_key, "sekret")
        self.assertFalse(any("sekret" in line for line in self.logs))

    def test_a_saved_u1_is_probed_again_with_its_key_on_each_search(self):
        keys = self.locked("sekret")
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.7", "api_key": "sekret"}]})
        offers = self.send(type="discover", force=True)["result"]["printers"]
        self.assertEqual(offers[0], {"ip": "10.0.0.7", "name": "Workshop", "state": "saved", "needs_allow": False})
        self.assertEqual(keys[0], "sekret")
        self.assertEqual(self.saved()[0]["id"], "SNA")   # confirmed by its serial
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.7", "api_key": "old"}]})
        offers = self.send(type="discover", force=True)["result"]["printers"]
        self.assertTrue(offers[0]["needs_key"])   # a changed key shows again on the next search
        self.assertEqual(self.send(type="discover_add", ip="10.0.0.7", api_key="sekret")["result"], {"host": "10.0.0.7"})
        self.assertEqual([p["api_key"] for p in self.saved()], ["sekret"])   # the new key typed in replaces it

    # ---- address changes

    def test_saved_u1_follows_its_serial_to_a_new_address(self):
        # without an API key (one with a key waits for the owner: tests/test_keyed_move_confirm.py)
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.5", "api_key": "", "id": "SNA"}],
                           "active_printer": "10.0.0.5"})
        self.grant("10.0.0.7")
        reply = self.send(type="discover", force=True)
        self.assertEqual(reply["result"]["moved"], [{"name": "Workshop", "ip": "10.0.0.7"}])
        self.assertEqual(self.saved(), [{"name": "Workshop", "host": "10.0.0.7", "api_key": "", "id": "SNA"}])
        self.assertEqual(self.store.effective()["active_printer"], "10.0.0.7")
        self.assertEqual((self.page._target().host, self.page._target().api_key), ("10.0.0.7", ""))
        self.assertTrue(wait_for(lambda: {"type": "selection_changed"} in self.posted), self.posted)

    def test_same_u1_saved_twice_is_merged(self):
        # without an API key (one whose key the merge takes to a new address waits: tests/test_keyed_move_confirm.py)
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.5", "api_key": "", "id": "SNA"},
                                        {"name": "Typed", "host": "10.0.0.7", "api_key": ""}], "active_printer": "10.0.0.5"})
        self.grant("10.0.0.7")
        reply = self.send(type="discover", force=True)
        self.assertEqual(self.saved(), [{"name": "Typed", "host": "10.0.0.7", "api_key": "", "id": "SNA"}])
        self.assertEqual(self.store.effective()["active_printer"], "10.0.0.7")
        self.assertEqual(reply["result"]["moved"], [{"name": "Typed", "ip": "10.0.0.7"}])

    def test_unreached_new_address_is_offered_not_followed(self):
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.5", "api_key": "", "id": "SNA"}]})
        reply = self.send(type="discover", force=True)
        self.assertEqual(reply["result"]["printers"][0], {"ip": "10.0.0.7", "name": "Workshop", "state": "moved", "needs_allow": True})
        self.assertEqual(self.saved()[0]["host"], "10.0.0.5")
        self.send(type="discover_add", ip="10.0.0.7")   # Allow and use: OrcaSlicer's dialog, then the probe
        self.assertEqual(self.saved(), [{"name": "Workshop", "host": "10.0.0.7", "api_key": "", "id": "SNA"}])

    def test_preset_address_follows_a_moved_u1(self):
        self.setUp(preset={"name": "My U1", "printer_model": "Snapmaker U1", "print_host": "10.0.0.5"})
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.5", "api_key": "", "id": "SNA"}],
                           "auto_add_pipeline": True})
        self.grant("10.0.0.7")
        self.send(type="discover", force=True)
        plan = self.ns["host_plan"](self.store.effective())
        self.assertEqual(plan[1], {"print_host": "10.0.0.7"})
        self.assertEqual(plan[2], self.ns["HOST_MOVED"])

    def test_print_and_send_follows_a_moved_u1(self):
        self.store.update({"printers": [{"name": "Workshop", "host": "10.0.0.5", "api_key": "", "id": "SNA"}]})
        self.grant("10.0.0.7")
        moved = self.ns["relocated"]({"name": "Workshop", "host": "10.0.0.5", "api_key": "", "id": "SNA"})
        self.assertEqual(moved["host"], "10.0.0.7")
        self.assertIsNone(self.ns["relocated"]({"name": "X", "host": "10.0.0.9", "api_key": ""}))   # no serial: no search

    def test_preset_without_address_gets_the_found_u1(self):
        self.store.update({"printers": [{"name": "Garage", "host": "10.0.0.8", "api_key": "", "id": "SNB"}],
                           "active_printer": "10.0.0.8", "auto_add_pipeline": True})
        plan = self.ns["host_plan"](self.store.effective())
        self.assertEqual(plan[1], {"print_host": "10.0.0.8"})

    # ---- permissions

    def test_multicast_group_not_asked_for_at_load_until_a_search_was_allowed(self):
        self.ns["U1Control"]().register_capabilities()
        self.assertEqual(self.orca.permission_requests[-1]["network_http"], [])   # GitHub #198
        self.store.update({"network_origins": ["http://224.0.0.251"]})   # allow_search remembers it
        self.ns["U1Control"]().register_capabilities()
        self.assertIn("http://224.0.0.251", self.orca.permission_requests[-1]["network_http"])


if __name__ == "__main__":
    unittest.main()
