"""Several saved U1s sharing one Spoolman (multi-printer audit 2026-12-01, X1-X3, X7, U1, U2, U4, U7, presence
"locations"): a printer never reads, clears, moves or charges another known printer's spools, and a printer picked in
the print setup gets its own firmware command list, multiACE mode and stored pressure advance. Never contacts a
printer: FakePrinter is a local HTTP server."""

import json
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import settings  # noqa: E402
import spoolman as sm  # noqa: E402
import usage  # noqa: E402
from service import Service, Target  # noqa: E402
from test_multiace_nozzle import ace_status  # noqa: E402
import test_printer_picker as picker  # noqa: E402

GARAGE = "Garage U1"


def spool(sid, location, material="PLA", colour="111111", archived=False):
    return {"id": sid, "location": location, "material": material, "colour": "#" + colour, "vendor": "Generic",
            "name": "x", "archived": archived, "last_used": ""}


class LocationRules(unittest.TestCase):
    def test_another_known_printer_never_binds_by_the_loose_rule(self):
        self.assertEqual(sm.location_score("Garage U1 T3", "Office U1", 2), 1)   # no saved printers: as before
        self.assertEqual(sm.location_score("Garage U1 T3", "Office U1", 2, [GARAGE]), 0)
        self.assertEqual(sm.location_score("garage  u1 t3", "Office U1", 2, [GARAGE]), 0)
        self.assertEqual(sm.location_score("Office U1 T3", "Office U1", 2, [GARAGE]), 2)
        self.assertEqual(sm.location_score("Snapmaker U1 T3", "Office U1", 2, [GARAGE]), 1)   # unknown printer: loose
        self.assertEqual(sm.location_score("Office U1 T3", "Office U1", 2, ["office u1"]), 2)   # own name never excluded

    def test_bindings_skip_other_printers(self):
        spools = [spool(7, "Garage U1 T1"), spool(9, "U1 T2")]
        self.assertEqual(sm.bindings_from_locations(spools, "Office U1"), {0: 7, 1: 9})
        self.assertEqual(sm.bindings_from_locations(spools, "Office U1", [GARAGE]), {1: 9})

    def test_removed_printers_spools_bind_on_no_printer_left(self):
        """U1-011 (repro p2/t2.py): Garage removed, Lab added; Garage's spool binds on neither."""
        spools = [spool(7, "Garage U1 T1")]
        cfg = {"printers": settings.clean_printers([{"name": "Office", "host": "10.0.0.2", "api_key": ""},
                                                    {"name": "Lab", "host": "10.0.0.3", "api_key": ""}]),
               "printer_name": "Snapmaker U1"}
        known = settings.printer_locations(cfg)
        for p in known:
            self.assertEqual(sm.bindings_from_locations(spools, p["name"], settings.other_labels(known, p["host"])),
                             {}, p["name"])
        # the plain model names still bind on any of them
        plain = [spool(8, "U1 T2"), spool(9, "snapmaker  u1 T3")]
        self.assertEqual(sm.bindings_from_locations(plain, "Office U1", ["Lab U1"]), {1: 8, 2: 9})

    def test_best_spool_leaves_spools_on_another_printer(self):
        head = {"type": "PLA", "colour": "#111111", "vendor": ""}
        spools = [spool(7, "Garage U1 T1"), spool(9, "", colour="151515")]
        self.assertEqual(sm.best_spool(head, spools)["id"], 7)
        self.assertEqual(sm.best_spool(head, spools, others=[GARAGE])["id"], 9)
        self.assertIsNone(sm.best_spool(head, spools[:1], others=[GARAGE]))


class SavedPrinterNames(unittest.TestCase):
    def test_names_unique_by_their_spoolman_label(self):
        out = settings.clean_printers([{"name": "Garage", "host": "10.0.0.5"}, {"name": "garage u1", "host": "10.0.0.6"},
                                       {"name": "Garage", "host": "10.0.0.7"}, {"name": "Garage 2", "host": "10.0.0.8"}])
        labels = [settings.printer_label(p["name"]) for p in out]
        self.assertEqual(len({x.casefold() for x in labels}), 4, labels)
        self.assertEqual([p["name"] for p in out], ["Garage", "garage 2", "Garage 3", "Garage 2 2"])

    def test_locations_of_every_known_printer(self):
        cfg = {"printer_name": "Snapmaker U1", "printers": [{"name": "Garage", "host": "10.0.0.6", "api_key": ""}]}
        self.assertEqual(settings.printer_locations(cfg, "10.0.0.5"),
                         [{"host": "10.0.0.5", "name": "Snapmaker U1"}, {"host": "10.0.0.6", "name": GARAGE}])
        self.assertEqual(settings.other_labels(settings.printer_locations(cfg, "10.0.0.5"), "http://10.0.0.5"), (GARAGE,))
        self.assertEqual(settings.printer_locations({"printer_name": "Bob", "printers": []}, "10.0.0.5"),
                         [{"host": "10.0.0.5", "name": "Bob U1"}])
        self.assertEqual(settings.printer_locations({"printers": []}, ""), [])
        self.assertEqual(settings.other_labels(settings.printer_locations({"printers": []}, "10.0.0.5"), "10.0.0.5"), ())


class MaskedKey(unittest.TestCase):
    def test_address_edited_with_a_masked_key_keeps_the_key(self):
        store = settings.Store(os.path.join(tempfile.mkdtemp(), "s.json"))
        store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": "ka"}, {"name": "B", "host": "10.0.0.6", "api_key": "kb"}]})
        out = store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": "••••"},
                                         {"name": "B", "host": "10.0.0.9", "api_key": "••••"}]})
        self.assertEqual([p["api_key"] for p in out["printers"]], ["ka", "kb"])
        out = store.update({"printers": [{"name": "B", "host": "10.0.0.9", "api_key": "••••"}, {"name": "C", "host": "10.0.0.7", "api_key": "••••"}]})
        self.assertEqual([p["api_key"] for p in out["printers"]], ["kb", ""])   # a new address in another row: no key

    def test_removing_a_row_and_editing_another_never_moves_a_key(self):
        store = settings.Store(os.path.join(tempfile.mkdtemp(), "s.json"))
        store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": "ka"}, {"name": "B", "host": "10.0.0.6", "api_key": "kb"}]})
        out = store.update({"printers": [{"name": "B", "host": "10.0.0.9", "api_key": "••••"}]})
        self.assertEqual(out["printers"][0]["api_key"], "")   # A's key never goes to another host


class FollowAndLinks(unittest.TestCase):
    """X1/X2: Office (this printer) and Garage (another saved one) share one Spoolman."""

    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.fake.spools[0]["location"] = "Garage U1 T1"   # spool 7, black PLA: Garage's
        self.svc = Service(lambda m: None, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host, name="Office U1", spoolman_url="http://" + self.fake.host,
                                   others=(GARAGE,)))
        self.svc.cmd_connect()

    def locations(self):
        return {s["id"]: s["location"] for s in self.fake.spools}

    def test_another_printers_spool_is_not_shown_here(self):
        self.assertEqual(self.svc.cmd_spools()["bindings"], {})

    def test_bind_never_clears_a_spool_now_on_another_printer(self):
        self.svc.cmd_spools()
        with self.svc.lock:
            self.svc.bindings = {0: 7}   # read before Garage took it
        self.svc._bind(0, next(s for s in self.svc.spools if s["id"] == 9))
        self.assertEqual(self.locations()[7], "Garage U1 T1")
        self.assertEqual(self.locations()[9], "Office U1 T1")

    def test_auto_follow_never_moves_another_printers_spool(self):
        import u1
        with self.svc.lock:
            self.svc.firmware = {"kind": "stock", "version": "1.0"}
        view = u1.summarize(self.fake.status())
        self.svc._spoolman_follow(view, self.svc.generation)
        heads = [dict(h) for h in view["heads"]]
        heads[0].update(loaded=True, type="PLA", colour="#111111", vendor="Generic", official=False)
        self.svc._spoolman_follow(dict(view, heads=heads, rfid=[None] * u1.TOOLHEADS), self.svc.generation)
        self.assertEqual(self.locations()[7], "Garage U1 T1")


class Booking(unittest.TestCase):
    """X3: a job booked at its finish (no links known at send) never charges another printer's spool."""

    def test_job_keeps_others_and_books_only_its_own(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        fake.spools[0]["location"] = "Garage U1 T1"
        svc = Service(lambda m: None, log=lambda m: None)
        self.addCleanup(svc.close)
        job = svc.remember_job("a.gcode", {0: 0}, [{"index": 0, "weight": 4.0}], host=fake.host, options={
            "printer_name": "Office U1", "others": [GARAGE], "spoolman_url": "http://" + fake.host})
        self.assertEqual(usage.Job.from_dict(json.loads(json.dumps(job.to_dict()))).others, (GARAGE,))
        svc._book(job)
        self.assertEqual(fake.uses, [])


class PluginPaths(unittest.TestCase):
    """Target, printer agent (U2), presence locations, API keys (U4) and the print setup pick (U1)."""
    setUpClass = classmethod(picker.PipelineTests.setUpClass.__func__)
    window, run_setup, data = picker.PipelineTests.window, picker.PipelineTests.run_setup, picker.PipelineTests.data

    def setUp(self):
        picker.PipelineTests.setUp(self)
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": self.a.host}.get(k)

    def test_target_knows_the_other_printers(self):
        page = self.ns["U1ControlPage"]()
        self.assertEqual(page._target().others, ())
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})
        self.assertEqual(page._target().others, (GARAGE,))
        self.store.update({"active_printer": self.b.host})
        self.assertEqual((page._target().name, page._target().others), (GARAGE, ("Snapmaker U1",)))

    def test_presence_lists_every_printer(self):
        link = types.SimpleNamespace(presence=types.SimpleNamespace(locations=None))
        self.ns["publish_locations"](self.store.effective(), link)
        self.assertEqual(link.presence.locations, [{"host": self.a.host, "name": "Snapmaker U1"}])
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})
        self.ns["publish_locations"](self.store.effective(), link)
        self.assertEqual(link.presence.locations, [{"host": self.a.host, "name": "Snapmaker U1"},
                                                   {"host": self.b.host, "name": GARAGE}])
        doc = self.ns["peers"].Presence("", wants=lambda: {}).doc()
        self.assertEqual(doc["locations"], [])
        self.assertNotIn("locations", self.ns["peers"].Presence("").doc("stopped"))

    def test_agent_job_to_a_saved_printer_not_connected_uses_its_name(self):
        self.ns["U1Control"]().register_capabilities()
        agent = self.ns["U1Agent"]()
        self.addCleanup(agent.on_unload)
        agent.host, agent.base = self.ns["host_of"](self.a.host), self.a.host
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}],
                           "spoolman_url": "http://127.0.0.1:1"})
        self.window()
        jobs = []
        svc = self.ns["service"]()
        svc.remember_job = lambda *a, **kw: jobs.append(kw["options"])
        params = self.orca.printer_agent.PrintParams(filename=self.path, dev_ip=self.b.host, project_name="part",
                                                     ams_mapping="[0, 1]")
        self.assertEqual(agent.start_local_print(params, None, lambda: False), 0)
        self.assertEqual(self.b.started, ["part.gcode"])
        self.assertEqual(jobs[0]["printer_name"], GARAGE)
        self.assertEqual(tuple(jobs[0]["others"]), ("Snapmaker U1",))

    def test_api_keys_filled_for_every_saved_printer(self):
        svc = self.ns["service"]()
        svc.ledger.add(self.ns["usage"].Job(self.ns["usage"].printer_ident(self.b.host), "", "x.gcode", {0: 1.0}))
        page = self.ns["U1ControlPage"]()
        page.post_message = lambda m: None
        page.on_message({"type": "printers", "value": [{"name": "Garage", "host": self.b.host, "api_key": "kb"}]})
        self.assertEqual(svc.ledger.pending()[0].api_key, "kb")

    def test_invalid_printers_save_gets_an_error(self):
        page, posted = self.ns["U1ControlPage"](), []
        page.post_message = posted.append
        page.on_message({"type": "printers", "id": 4, "value": "nope"})
        self.assertTrue(any(m.get("type") == "reply" and m.get("id") == 4 and m.get("error") for m in posted), posted)

    # ---- U1: the picked printer's multiACE, commands and stored PA

    def test_pick_from_stock_to_multiace_sends_no_toolhead_map(self):
        self.b.extra["ace"] = ace_status()
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})
        self.window(pick=1)
        self.assertEqual(self.run_setup().status, "failure")   # sent elsewhere
        self.assertEqual((self.b.started, list(self.b.uploads)), ([], ["part.gcode"]))
        self.assertNotIn("SET_PRINT_EXTRUDER_MAP", " ".join(self.b.scripts))
        self.assertTrue(any(p.get("multiace") is True and "heads" in p for p in self.windows[0].posted))

    def test_pick_from_multiace_to_stock_only_stores_the_fixed_file(self):
        self.a.extra["ace"] = ace_status()
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})
        self.window(pick=1)
        self.assertEqual(self.run_setup().status, "failure")
        self.assertEqual(self.a.order, [])
        self.assertEqual([step for step, _ in self.b.order], ["upload"])
        self.assertEqual((self.b.scripts, self.b.started), ([], []))
        self.assertIn("; u1control:", self.b.uploads["part.gcode"].decode())   # the G-code fixes went in too

    def test_pick_uses_the_picked_printers_commands(self):
        for fake in (self.a, self.b):   # spaghetti detection on both; only Garage lacks the command (older firmware)
            fake.extra["defect_detection"] = {"main_enable": True, "noodle": {"enable": True, "sensitivity": "low"}}
        del self.b.commands["DEFECT_DETECTION_CONFIG"]
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})

        def create(html, on_message=None, on_submit=None, **kw):
            w = picker.PickerWindow(on_message, on_submit, {**picker.ANSWER, "printer": 1, "prefs": {"spaghetti_detect": True}}, 1)
            w.html = html
            self.windows.append(w)
            return w
        self.orca.host.ui.create_window = create
        self.assertEqual(self.run_setup().status, "failure")
        self.assertEqual(self.b.started, [])
        self.assertNotIn("DEFECT_DETECTION_CONFIG", " ".join(self.b.scripts))
        self.assertIn("spaghetti_detect", self.data()["prefs"])   # offered for the first printer
        offered = next(p["prefs"] for p in self.windows[0].posted if "heads" in p)
        self.assertNotIn("spaghetti_detect", offered)

    def test_pick_offers_the_picked_printers_stored_pressure_advance(self):
        ns, posted = self.ns, []
        filaments = [{"index": 0, "type": "PLA", "colour": "#111111", "weight": 1.0}]
        printers = [{"name": "", "host": self.a.host, "api_key": ""}, {"name": "Garage", "host": self.b.host, "api_key": ""}]
        extras = {"printers": printers, "printer_index": 0, "pa": {0: 0.05},
                  "reread": lambda client, host, view: {"commands": frozenset(), "multiace": False, "prefs": {}, "pa": {0: 0.07}}}

        def create(html, on_message=None, on_submit=None, **kw):
            w = picker.PickerWindow(on_message, on_submit, {**picker.ANSWER, "printer": 1, "map": {"0": 0}, "stored_pa": True,
                                                            "acknowledged": None}, 1)
            w.posted = posted
            return w
        self.orca.host.ui.create_window = create
        heads = ns["u1"].summarize(self.a.status())["heads"]
        out = ns["ask_setup"]({}, None, filaments, heads, {0: 0}, {}, "auto", ns["Moonraker"](self.a.host), extras)
        self.assertEqual(out["pa"], {0: 0.07})
        self.assertEqual(next(p["pa"] for p in posted if "heads" in p), {"0": 0.07})

    def test_unreadable_extras_of_a_picked_printer_fall_back_to_the_first(self):
        ns, posted = self.ns, []
        filaments = [{"index": 0, "type": "PLA", "colour": "#111111", "weight": 1.0}]
        printers = [{"name": "", "host": self.a.host, "api_key": ""}, {"name": "Garage", "host": self.b.host, "api_key": ""}]

        def broken(client, host, view):
            raise OSError("command list unreadable")
        extras = {"printers": printers, "printer_index": 0, "pa": {0: 0.05}, "reread": broken}

        def create(html, on_message=None, on_submit=None, **kw):
            w = picker.PickerWindow(on_message, on_submit, {**picker.ANSWER, "printer": 1, "map": {"0": 0}, "stored_pa": True,
                                                            "acknowledged": None}, 1)
            w.posted = posted
            return w
        self.orca.host.ui.create_window = create
        heads = ns["u1"].summarize(self.a.status())["heads"]
        out = ns["ask_setup"]({}, None, filaments, heads, {0: 0}, {}, "auto", ns["Moonraker"](self.a.host), extras)
        self.assertEqual(out["printer"]["host"], self.b.host)
        self.assertEqual(out["pa"], {})   # the first printer's stored PA is never used for another
        self.assertFalse(any("printer_offline" in p for p in posted))

    def test_agent_pick_from_stock_to_multiace(self):
        self.ns["U1Control"]().register_capabilities()
        agent = self.ns["U1Agent"]()
        self.addCleanup(agent.on_unload)
        agent.host, agent.base = self.ns["host_of"](self.a.host), self.a.host
        self.b.extra["ace"] = ace_status()
        self.store.update({"printers": [{"name": "Garage", "host": self.b.host, "api_key": ""}]})
        self.window(pick=1)
        params = self.orca.printer_agent.PrintParams(filename=self.path, dev_ip=self.a.host, project_name="part",
                                                     ams_mapping="[0, 1]")
        self.assertEqual(agent.start_local_print(params, None, lambda: False), 0)
        self.assertEqual(self.b.started, ["part.gcode"])
        self.assertNotIn("SET_PRINT_EXTRUDER_MAP", " ".join(self.b.scripts))
        self.assertNotIn("; u1control:", self.b.uploads["part.gcode"].decode())   # multiACE: the file as sliced


if __name__ == "__main__":
    unittest.main()
