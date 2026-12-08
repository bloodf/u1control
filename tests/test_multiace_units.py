"""multiACE units as OrcaSlicer AMS units, ACE slots synced into the project, and the hand-set slot labels read from
multiACE's page (docs/LOADOUT_API.md section 5). Payloads follow decay71/multiACE docs; no printer is contacted."""

import io
import json
import os
import sys
import unittest
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import agent  # noqa: E402
import u1  # noqa: E402
from moonraker import Moonraker  # noqa: E402
import test_automagic  # noqa: E402
from test_multiace_nozzle import ace_status  # noqa: E402


class Answer(io.BytesIO):
    headers = {"Content-Type": "application/json"}


def heads(loaded=(0, 1, 2, 3)):
    return [{"index": i, "loaded": i in loaded, "type": "PLA", "vendor": "Generic", "sub_type": "", "colour": "#00FF00"}
            for i in range(4)]


def head_mode():
    """Head mode: ACE 0 wired to T1, ACE 1 to T2, T3 and T4 on the printer's own side feeders."""
    return {**ace_status(mode="head"), "head_ace": {"0": 0, "1": 1, "2": 2, "3": 3},
            "head_feeder": {"0": False, "1": False, "2": True, "3": True}}


def active(head):
    return [{"active": i == head} for i in range(4)]


class AmsUnits(unittest.TestCase):
    def test_one_unit_per_ace_with_its_climate(self):
        ams = agent.ams_block(heads(), ace=u1.ace_view(ace_status()), extruders=active(0))["ams"]
        self.assertEqual([u["id"] for u in ams["ams"]], ["0", "1"])
        self.assertEqual([len(u["tray"]) for u in ams["ams"]], [4, 4])
        self.assertEqual((ams["ams"][0]["temp"], ams["ams"][0]["humidity"]), ("26", "41"))
        self.assertEqual(ams["ams"][0]["display_name"], "ACE 1")
        self.assertEqual(ams["ams_exist_bits"], "3")
        self.assertEqual(ams["tray_exist_bits"], "BB")   # slots 0, 1 and 3 of both units hold filament
        tray = ams["ams"][0]["tray"]
        self.assertEqual((tray[0]["tray_type"], tray[0]["tray_color"]), ("PLA", "FF0000FF"))
        self.assertEqual((tray[1]["tray_type"], tray[1]["tray_color"]), ("PETG", "000000FF"))   # black, material set
        self.assertEqual(tray[2]["tray_slot_placeholder"], "1")
        self.assertEqual(ams["tray_now"], "1")   # head 0 is fed from unit 0, slot 1

    def test_tray_now_follows_the_unit_index(self):
        ace = u1.ace_view({**ace_status(), "head_source": {"0": {"ace_index": 1, "slot": 3}}})
        self.assertEqual(agent.ams_block(heads(), ace=ace, extruders=active(0))["ams"]["tray_now"], "7")
        self.assertEqual(agent.ams_block(heads(), ace=ace, extruders=active(2))["ams"]["tray_now"], "255")
        self.assertEqual(agent.ams_block(heads(), ace=ace)["ams"]["tray_now"], "255")

    def test_head_mode_adds_u1_direct_for_side_feeder_heads(self):
        ams = agent.ams_block(heads(loaded=(0, 1, 3)), ace=u1.ace_view(head_mode()), extruders=active(3))["ams"]
        self.assertEqual([u["display_name"] for u in ams["ams"]], ["ACE 1 (T1)", "ACE 2 (T2)", "U1 Direct"])
        self.assertEqual(ams["ams_exist_bits"], "7")
        direct = ams["ams"][2]["tray"]
        self.assertEqual([t.get("tray_slot_placeholder") for t in direct], ["1", "1", "1", None])   # T4 loaded only
        self.assertEqual(direct[3]["tray_info_idx"], agent.generic_filament_id("PLA"))
        self.assertEqual(ams["tray_now"], "11")   # U1 Direct is unit 2, T4 its slot 3

    def test_without_multiace_one_u1_unit(self):
        ams = agent.ams_block(heads(), ace=None)["ams"]
        self.assertEqual([u["display_name"] for u in ams["ams"]], ["U1"])
        self.assertNotIn("tray_now", ams)


class SlotLabels(unittest.TestCase):
    STATE = {"aces": [{"idx": 0, "slots": [{"idx": 2, "state": "ready", "material": "ASA", "brand": "Acme",
                                            "color": "#112233", "source": "override"},
                                           {"idx": 3, "material": "PC", "color": "#445566", "source": "derived"}]}]}

    def setUp(self):
        u1._ace_labels.clear()
        self.requests, self.answers = [], []

    def opener(self, req, timeout=None):
        self.requests.append(req)
        answer = self.answers.pop(0) if self.answers else self.STATE
        if isinstance(answer, Exception):
            raise answer
        return Answer(json.dumps(answer).encode())

    def client(self, host="https://u1.lan:8443"):
        client = Moonraker(host, api_key="secret")
        client._open = self.opener
        return client

    def test_same_scheme_and_port_no_key(self):
        state = u1.multiace_labels(self.client(), now=0)
        self.assertEqual(state, self.STATE)
        req = self.requests[0]
        self.assertEqual(req.full_url, "https://u1.lan:8443/multiace/api/state")
        self.assertNotIn("X-api-key", req.headers)

    def test_cached_then_asked_again(self):
        client = self.client()
        u1.multiace_labels(client, now=0)
        u1.multiace_labels(client, now=u1.ACE_LABELS_TTL - 1)
        self.assertEqual(len(self.requests), 1)
        u1.multiace_labels(client, now=u1.ACE_LABELS_TTL + 1)
        self.assertEqual(len(self.requests), 2)

    def test_backs_off_on_404_and_timeout(self):
        for failure in (urllib.error.HTTPError("x", 404, "Not Found", {}, None), TimeoutError("timed out")):
            u1._ace_labels.clear()
            self.requests, self.answers = [], [failure]
            client = self.client()
            self.assertIsNone(u1.multiace_labels(client, now=0))
            self.assertIsNone(u1.multiace_labels(client, now=u1.ACE_LABELS_BACKOFF - 1))
            self.assertEqual(len(self.requests), 1)
            self.assertEqual(u1.multiace_labels(client, now=u1.ACE_LABELS_BACKOFF + 1), self.STATE)

    def test_labels_fill_blanks_and_leave_the_view_alone(self):
        view = {"ace": u1.ace_view(ace_status())}
        before = json.dumps(view, sort_keys=True)
        out = u1.with_ace_labels(view, self.client())
        self.assertEqual(json.dumps(view, sort_keys=True), before)
        slots = out["ace"]["units"][0]["slots"]
        self.assertEqual((slots[2]["material"], slots[2]["brand"], slots[2]["colour"]), ("ASA", "Acme", "#112233"))
        self.assertEqual(slots[0]["material"], "PLA")   # the spool's own wins
        self.assertEqual(slots[3]["material"], "TPU")
        self.assertEqual(out["ace"]["units"][1], view["ace"]["units"][1])

    def test_derived_labels_are_ignored(self):
        status = ace_status()
        status["aces"][0]["slots"][3] = {"index": 3, "status": "empty", "material": "", "color": [0, 0, 0]}
        out = u1.with_ace_labels({"ace": u1.ace_view(status)}, self.client())
        self.assertEqual(out["ace"]["units"][0]["slots"][3]["material"], "")

    def test_not_asked_without_multiace(self):
        view = {"ace": None}
        self.assertIs(u1.with_ace_labels(view, self.client()), view)
        self.assertEqual(self.requests, [])


class SyncSlots(test_automagic.PluginBase):
    off_main = test_automagic.PipelineTests.off_main
    with_ui_queue = test_automagic.PipelineTests.with_ui_queue

    def sync(self, ace, loaded=(0, 1, 2, 3)):
        meta = {name: {"default_filament_colour": ["#FFFFFF"]}
                for name in ("Generic PLA @Snapmaker U1", "Generic PETG @Snapmaker U1", "Generic TPU @Snapmaker U1")}
        orca, ns = self.load(filament_names=list(meta), filament_meta=meta)
        self.with_ui_queue(orca, ns)
        done, problems = self.off_main(lambda: ns["sync_project"](heads(loaded), [], {}, bound=lambda i: None, ace=ace))
        return {slot: preset for slot, preset in done}, problems

    def test_ace_slots_go_to_their_tool_numbers(self):
        done, _ = self.sync(u1.ace_view(ace_status()))
        self.assertEqual(sorted(done), [1, 2, 4, 5, 6, 8])   # T = unit * 4 + slot; slot 2 of each unit is empty
        self.assertIn("PETG", done[2])
        self.assertIn("TPU", done[8])

    def test_head_mode_appends_the_side_feeder_heads(self):
        done, _ = self.sync(u1.ace_view(head_mode()), loaded=(0, 3))
        self.assertEqual(sorted(done), [1, 2, 4, 5, 6, 8, 9])   # T4 on its side feeder after the units

class SetupAdvisory(unittest.TestCase):
    FILAMENT = {"index": 0, "type": "PLA", "colour": "#FF0000"}

    def advice(self, status, filaments=None):
        return u1.ace_setup_advice(filaments or [self.FILAMENT], u1.ace_view(status))

    def state(self):
        # Klipper get_status() at multiACE b0ee844a exposes slot index, status, material and color.
        # The browser's mock_state_head.json is a different API, not a Klipper status fixture.
        state = head_mode()
        for unit in state["aces"]:
            for index, slot in enumerate(unit["slots"]):
                slot["index"] = index
        return state

    def test_only_head_mode_and_unique_exact_slot(self):
        state = self.state()
        self.assertEqual(self.advice(state), [])  # both connected units report identical red PLA
        state["aces"][1]["connected"] = False
        self.assertEqual(self.advice(state), [{"filament": 0, "unit": 0, "slot": 0, "head": 0}])
        self.assertEqual(self.advice({**state, "mode": "multi"}), [])
        self.assertEqual(self.advice({**state, "swap_in_progress": True}), [])

    def test_does_not_guess_physical_slot_after_compaction(self):
        state = self.state()
        state["aces"][1]["connected"] = False
        state["aces"][0]["slots"][0] = None
        state["aces"][0]["slots"][1] = {"material": "PLA", "color": [255, 0, 0], "status": "ready", "index": 1}
        self.assertEqual(self.advice(state), [])

    def test_does_not_offer_a_shared_head_as_an_independent_match(self):
        state = self.state()
        state["aces"][1]["connected"] = False
        black = {"index": 1, "type": "PETG", "colour": "#000000"}
        self.assertEqual(self.advice(state, [self.FILAMENT, black]), [])

    def test_uses_wire_slot_index_not_list_position(self):
        state = self.state()
        state["aces"][1]["connected"] = False
        state["aces"][0]["slots"].reverse()
        self.assertEqual(self.advice(state), [{"filament": 0, "unit": 0, "slot": 0, "head": 0}])
        state["aces"][0]["slots"][0]["index"] = 0
        self.assertEqual(self.advice(state), [])


    def test_bad_connected_unit_never_makes_other_slot_unique(self):
        for defect in ("duplicate_slot", "unknown_status", "missing_colour", "missing_head", "unknown_connection"):
            with self.subTest(defect=defect):
                state = self.state()
                unit = state["aces"][1]
                if defect == "duplicate_slot":
                    unit["slots"][0]["index"] = 1
                elif defect == "unknown_status":
                    unit["slots"][0]["status"] = "unknown"
                elif defect == "missing_colour":
                    unit["slots"][0]["color"] = None
                elif defect == "missing_head":
                    del state["head_ace"]["1"]
                else:
                    del unit["connected"]
                self.assertEqual(self.advice(state), [])

    def test_ambiguous_second_filament_still_claims_possible_shared_head(self):
        state = self.state()
        state["aces"][1]["connected"] = False
        state["aces"][0]["slots"][2] = {"index": 2, "material": "PETG", "color": [0, 0, 0], "status": "ready"}
        black = {"index": 1, "type": "PETG", "colour": "#000000"}
        self.assertEqual(self.advice(state, [self.FILAMENT, black]), [])


    def test_reported_name_and_missing_unit(self):
        state = self.state()
        state["aces"][0]["unit_name"] = "Upper feeder"
        state["aces"][1]["connected"] = False
        self.assertEqual(self.advice(state)[0]["unit_name"], "Upper feeder")
        state["aces"].pop()
        self.assertEqual(self.advice(state), [])


if __name__ == "__main__":
    unittest.main()
