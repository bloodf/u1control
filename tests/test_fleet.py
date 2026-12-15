"""The Printers tab (fleet.py): every saved U1's card at once, one offline printer never holding the rest back, the
camera picture from Extended Firmware or the official one, each printer asked with its own API key. Never contacts a
printer: FakeClient answers in memory."""

import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fleet  # noqa: E402
import settings  # noqa: E402
from moonraker import PrinterError  # noqa: E402
import test_printer_picker as picker  # noqa: E402

JPEG = b"\xff\xd8fake"


def printing(filename="benchy.gcode", progress=0.5):
    return {"print_stats": {"state": "printing", "filename": filename, "print_duration": 600},
            "display_status": {"progress": progress}, "virtual_sdcard": {"progress": progress},
            "toolhead": {"extruder": "extruder1"}, "heater_bed": {"temperature": 60, "target": 60},
            "extruder": {"temperature": 25, "target": 0}, "extruder1": {"temperature": 220, "target": 220}}


class FakeClient:
    def __init__(self, host, key, status=None, down=False, pictures=()):
        self.host, self.key, self.status, self.down, self.pictures = host, key, status, down, set(pictures)
        self.calls, self.timeout = [], 5.0

    def query(self, objects):
        self.calls.append("query")
        if self.down:
            raise PrinterError("the connection timed out")
        return self.status

    def metadata(self, filename):
        self.calls.append("metadata " + filename)
        return {"estimated_time": 3600}

    def ws_call(self, method, params=None, timeout=None):
        self.calls.append(method)

    def pause(self):
        self.calls.append("pause")

    def resume(self):
        self.calls.append("resume")

    def cancel(self):
        self.calls.append("cancel")

    def raw(self, method, path, headers=None, timeout=None):
        self.calls.append(path)
        if path not in self.pictures:
            raise PrinterError("HTTP 404")
        return JPEG, {}


class Fleet(unittest.TestCase):
    def setUp(self):
        for cache in (fleet._clients, fleet._estimates, fleet._cameras, fleet._keepalive):
            cache.clear()
        self.clients = {}

    def factory(self, **by_host):
        def make(host, key):
            self.clients[host] = FakeClient(host, key, **by_host[host])
            return self.clients[host]
        return make

    def test_cards_in_order_one_offline_and_the_active_one_marked(self):
        make = self.factory(**{"192.0.2.10": {"status": printing()}, "192.0.2.11": {"down": True},
                               "192.0.2.12": {"status": {"print_stats": {"state": "standby"}}}})
        printers = [{"name": "A", "host": "192.0.2.10", "api_key": "ka"}, {"name": "B", "host": "192.0.2.11", "api_key": ""},
                    {"name": "C", "host": "192.0.2.12", "api_key": ""}]
        cards = fleet.summary(printers, "http://192.0.2.12/", factory=make, same=settings.same_printer)
        self.assertEqual([c["host"] for c in cards], ["192.0.2.10", "192.0.2.11", "192.0.2.12"])
        a, b, c = cards
        self.assertEqual((a["online"], a["state"], a["filename"], a["progress"]), (True, "printing", "benchy.gcode", 0.5))
        self.assertEqual(a["left"], 1800)   # the slicer's hour, half printed
        self.assertEqual(a["nozzle"], {"temp": 220, "target": 220})   # the head on the carriage, not T1
        self.assertEqual(a["bed"], {"temp": 60, "target": 60})
        self.assertEqual((b["online"], b["state"], b["error"]), (False, "offline", "the connection timed out"))
        self.assertEqual((c["state"], c["filename"], c["left"]), ("standby", "", None))
        self.assertEqual([x["active"] for x in cards], [False, False, True])
        self.assertEqual(self.clients["192.0.2.10"].key, "ka")   # each printer with its own key
        self.assertIsNone(a["image"])   # no camera asked
        self.assertNotIn("/webcam/snapshot.jpg", self.clients["192.0.2.10"].calls)

    def test_estimate_read_once_per_print(self):
        make = self.factory(**{"192.0.2.10": {"status": printing()}})
        for _ in range(3):
            fleet.summary([{"name": "A", "host": "192.0.2.10"}], "", factory=make)
        client = self.clients["192.0.2.10"]
        self.assertEqual(client.calls.count("metadata benchy.gcode"), 1)
        client.status = {"print_stats": {"state": "complete", "filename": "benchy.gcode"}}
        fleet.summary([{"name": "A", "host": "192.0.2.10"}], "", factory=make)
        self.assertEqual(fleet._estimates, {})   # the print ended: a new benchy.gcode (sliced again) is asked afresh
        client.status = printing()
        fleet.summary([{"name": "A", "host": "192.0.2.10"}], "", factory=make)
        self.assertEqual(client.calls.count("metadata benchy.gcode"), 2)

    def test_every_request_uses_the_short_timeout(self):
        make = self.factory(**{"192.0.2.10": {"status": printing()}})
        fleet.summary([{"name": "A", "host": "192.0.2.10"}], "", factory=make)
        self.assertEqual(self.clients["192.0.2.10"].timeout, fleet.TIMEOUT)

    def test_a_printer_not_allowed_is_not_asked(self):
        make = self.factory(**{"192.0.2.10": {"status": printing()}, "192.0.2.11": {"status": printing()}})
        printers = [{"name": "A", "host": "192.0.2.10"}, {"name": "B", "host": "192.0.2.11"}]
        a, b = fleet.summary(printers, "", camera=True, factory=make, allowed=lambda host: host == "192.0.2.10")
        self.assertTrue(a["online"])
        self.assertEqual((b["permission"], b["online"], b["state"]), (True, False, "offline"))
        self.assertNotIn("192.0.2.11", self.clients)   # no request, so no permission dialog from the poll

    def test_camera_extended_then_stock_with_its_keepalive(self):
        make = self.factory(**{"192.0.2.10": {"status": printing(), "pictures": [fleet.EXT_CAMERA]},
                               "192.0.2.11": {"status": printing(), "pictures": [fleet.STOCK_CAMERA]},
                               "192.0.2.12": {"status": printing()}})
        printers = [{"name": n, "host": h} for n, h in (("A", "192.0.2.10"), ("B", "192.0.2.11"), ("C", "192.0.2.12"))]
        a, b, c = fleet.summary(printers, "", camera=True, factory=make)
        self.assertTrue(a["image"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("camera.start_monitor", self.clients["192.0.2.10"].calls)
        self.assertIsNone(b["image"])   # monitor just started: monitor.jpg may be hours old, not shown
        self.assertIn("camera.start_monitor", self.clients["192.0.2.11"].calls)
        self.assertIsNone(c["image"])   # no picture: the card says so, the status is still there
        self.assertTrue(c["online"])
        b = fleet.summary(printers[1:2], "", camera=True, factory=make)[0]   # its own path first, no new keepalive
        self.assertTrue(b["image"].startswith("data:image/jpeg;base64,"))
        calls = self.clients["192.0.2.11"].calls
        self.assertEqual(calls.count("camera.start_monitor"), 1)
        self.assertEqual(calls[-1], fleet.STOCK_CAMERA)

    def test_actions_only_on_a_listed_printer_with_its_key(self):
        make = self.factory(**{"192.0.2.11": {"status": printing()}})
        printers = [{"name": "A", "host": "192.0.2.10"}, {"name": "B", "host": "192.0.2.11", "api_key": "kb"}]
        card = fleet.summary(printers[1:], "", factory=make)[0]
        job = {"job_id": card["job_id"], "filename": card["filename"]}
        self.assertEqual(self.clients["192.0.2.11"].calls, ["query", "metadata benchy.gcode"])
        for action in fleet.ACTIONS:
            self.assertEqual(fleet.act(printers, "http://192.0.2.11/", action, factory=make,
                                       same=settings.same_printer, job=job if action == "cancel" else None),
                             {"host": "192.0.2.11", "action": action})
        self.assertEqual(self.clients["192.0.2.11"].calls,
                         ["query", "metadata benchy.gcode", "pause", "resume", "query", "cancel"])
        self.assertEqual(self.clients["192.0.2.11"].key, "kb")
        with self.assertRaises(ValueError):
            fleet.act(printers, "198.51.100.7", "pause", factory=make)   # not saved: never asked
        with self.assertRaises(ValueError):
            fleet.act(printers, "192.0.2.11", "emergency_stop", factory=make)   # only the three
        self.assertNotIn("198.51.100.7", self.clients)

    def test_no_printers_no_requests(self):
        self.assertEqual(fleet.summary([], "", factory=lambda *_: self.fail("asked a printer")), [])


class PageFleet(unittest.TestCase):
    """The page's "fleet" message through the built wheel: the header select's printers, the one in use marked."""
    setUpClass = classmethod(picker.PipelineTests.setUpClass.__func__)

    def setUp(self):
        picker.PipelineTests.setUp(self)
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": self.a.host}.get(k)
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append

    def fleet(self, **msg):
        self.page.on_message({"type": "fleet", "id": 9, **msg})
        return self.fleet_reply()

    def fleet_reply(self):
        deadline = time.time() + 15
        while time.time() < deadline:
            reply = next((m for m in self.posted if m.get("type") == "reply" and m.get("id") == 9), None)
            if reply:
                return reply
            time.sleep(0.02)
        self.fail("no reply")

    def test_one_printer_alone_has_no_cards(self):
        self.assertEqual(self.fleet()["result"], {"printers": []})

    def test_every_offered_printer_with_the_active_one(self):
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}], "active_printer": self.b.host})
        cards = self.fleet()["result"]["printers"]
        self.assertEqual([c["host"] for c in cards], [self.a.host, self.b.host])   # the preset's first, as the select
        self.assertEqual([c["active"] for c in cards], [False, True])
        self.assertEqual(cards[1]["name"], "Garage")
        self.assertTrue(cards[0]["name"])   # the preset's printer: the default name, as the select shows it
        # Neither was asked for at this (fake) load nor allowed since: not asked, the card offers Allow.
        self.assertEqual([c["permission"] for c in cards], [True, True])
        self.posted.clear()
        self.page.on_message({"type": "fleet_allow", "id": 9, "host": self.b.host})
        self.assertEqual(self.fleet_reply()["result"], {"allowed": True})
        self.assertIn("http://127.0.0.1", self.store.effective()["network_origins"])   # asked for at the next load
        self.posted.clear()
        cards = self.fleet()["result"]["printers"]
        self.assertTrue(cards[1]["online"] and not cards[1]["permission"], cards[1])

    def test_saved_printers_are_asked_for_at_load(self):
        self.store.update({"printers": [{"name": "Garage", "host": "192.0.2.11", "api_key": ""}]})
        self.assertIn("http://192.0.2.11", self.ns["network_grants"](self.cap))

    def test_one_summary_at_a_time(self):
        lock = self.ns["_fleet_lock"]
        lock.acquire()
        try:
            reply = self.fleet()
        finally:
            lock.release()
        self.assertTrue(reply["result"]["busy"])
        self.assertIn("printers", reply["result"])

    def test_allow_refused_for_a_host_not_offered(self):
        self.page.on_message({"type": "fleet_allow", "id": 9, "host": "198.51.100.7"})
        self.assertIn("not in the list", self.fleet_reply()["error"])

    def test_action_refused_for_a_host_not_offered(self):
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})
        reply = self.fleet(type="fleet_action", host="198.51.100.7", action="pause")
        self.assertIn("not in the list", reply["error"])


if __name__ == "__main__":
    unittest.main()
