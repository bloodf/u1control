"""Preset picks that ui-foundation's filmatch must get right on the U1 (regressions caught across releases)."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402

fakes.install_orca()

import json  # noqa: E402
import tempfile  # noqa: E402

import agent  # noqa: E402
import filmatch  # noqa: E402
import spooler_bridge  # noqa: E402
import projectsync  # noqa: E402
import trays  # noqa: E402

NAMES = ["Generic PETG @U1", "Generic PET-CF @U1", "Generic PETG-CF @U1", "Generic PLA @U1", "Generic PLA-CF @U1",
         "Generic PET @U1"]


class CarbonFibrePet(unittest.TestCase):
    """ui-foundation 5.19.6 and 5.19.7 picked plain PETG for a PET-CF spool; 5.19.8 fixed it."""

    def test_a_pet_cf_toolhead_picks_the_pet_cf_preset(self):
        for ftype in ("PET-CF", "PET CF", "pet-cf"):
            with self.subTest(ftype=ftype):
                self.assertEqual(filmatch.pick_filament_preset(NAMES, {"type": ftype, "vendor": "Generic"}),
                                 "Generic PET-CF @U1")

    def test_neighbours_keep_their_own_presets(self):
        pick = filmatch.pick_filament_preset
        self.assertEqual(pick(NAMES, {"type": "PETG", "vendor": "Generic"}), "Generic PETG @U1")
        self.assertEqual(pick(NAMES, {"type": "PETG-CF", "vendor": "Generic"}), "Generic PETG-CF @U1")
        self.assertEqual(pick(NAMES, {"type": "PET", "vendor": "Generic"}), "Generic PET @U1")
        self.assertEqual(pick(NAMES, {"type": "PLA-CF", "vendor": "Generic"}), "Generic PLA-CF @U1")

    def test_a_pet_cf_spool_takes_its_spooler_preset(self):
        presets = [{"name": "_local/spooler/Esun PETG Black", "vendor": "Esun", "colour": "#000000"},
                   {"name": "_local/spooler/Esun PET-CF Black", "vendor": "Esun", "colour": "#101010"}]
        spool = {"vendor": "Esun", "material": "PET-CF", "colour": "#000000"}
        self.assertEqual(spooler_bridge.preset_for_spool(presets, spool), "_local/spooler/Esun PET-CF Black")



class CarbonFibrePa(unittest.TestCase):
    """ui-foundation 5.19.9: a PA6-CF or PA12-CF filament takes a PA-CF parent preset (5.19.8 offered only plain PA),
    and a preset without the filament's filler loses to one with it."""

    PARENTS = [{"name": "Generic PA @System", "vendor": "Generic", "type": "PA", "printers": []},
               {"name": "Generic PA-CF @System", "vendor": "Generic", "type": "PA-CF", "printers": []}]

    def test_a_graded_pa_cf_filament_takes_the_pa_cf_parent(self):
        for material in ("PA6-CF", "PA12-CF", "PA-CF"):
            with self.subTest(material=material):
                ranked = filmatch.rank_parents({"name": material, "material": material, "vendor": {"name": "Generic"}},
                                               "Snapmaker U1", self.PARENTS)
                self.assertEqual(ranked[0]["name"], "Generic PA-CF @System")

    def test_plain_pa_is_offered_only_as_the_filler_missing(self):
        ranked = filmatch.rank_parents({"name": "X", "material": "PA-CF", "vendor": {"name": "Generic"}},
                                       "Snapmaker U1", self.PARENTS[:1])
        self.assertIn(["no_filler", "CF"], ranked[0]["reasons"])
        plain = filmatch.rank_parents({"name": "X", "material": "PA", "vendor": {"name": "Generic"}},
                                      "Snapmaker U1", self.PARENTS)
        self.assertEqual(plain[0]["name"], "Generic PA @System")

    def test_toolheads_pick_their_filler(self):
        names = ["Generic PA @U1", "Generic PA-CF @U1", "Generic PETG @U1"]
        pick = filmatch.pick_filament_preset
        self.assertEqual(pick(names, {"type": "PA6-CF", "vendor": "Generic"}), "Generic PA-CF @U1")
        self.assertEqual(pick(names, {"type": "PA", "vendor": "Generic"}), "Generic PA @U1")


class GradedNylon(unittest.TestCase):
    """PA6-CF and PA12-CF (a nylon grade with a filler) have no Generic family of their own. Each picks its own
    preset, never plain PA and never the other grade; with none of its own, the tray reports Generic PA-CF (same
    polymer, same filler), not an empty id, which OrcaSlicer's sync turns into Generic PLA."""

    NAMES = ["Generic PA @U1", "Generic PA6-CF @U1", "Generic PA12-CF @U1", "Generic PA-CF @U1"]

    def test_each_grade_picks_its_own_preset(self):
        for grade in ("PA6-CF", "PA12-CF"):
            with self.subTest(grade=grade):
                self.assertEqual(filmatch.pick_filament_preset(self.NAMES, {"type": grade, "vendor": "Generic"}),
                                 "Generic %s @U1" % grade)
        only_pa_cf = ["Generic PA @U1", "Generic PA-CF @U1"]
        for grade in ("PA6-CF", "PA12-CF"):
            self.assertEqual(filmatch.pick_filament_preset(only_pa_cf, {"type": grade}), "Generic PA-CF @U1")

    def test_without_a_preset_the_tray_reports_generic_pa_cf_or_pa(self):
        for grade, family in (("PA6-CF", "PA-CF"), ("PA12-CF", "PA-CF"), ("PA6", "PA"), ("PA12", "PA"),
                              ("pa6-cf", "PA-CF")):
            with self.subTest(grade=grade):
                head = {"index": 0, "loaded": True, "vendor": "Generic", "type": grade, "sub_type": "", "colour": "#111"}
                tray = agent.ams_block([head])["ams"]["ams"][0]["tray"][0]
                self.assertEqual(tray["tray_info_idx"], filmatch.GENERIC_IDS[family])
        self.assertEqual(agent.material_family("PA6-CF"), "PA-CF")
        self.assertEqual(agent.material_family("PA6-GF"), agent.material_family("PA-GF"))   # as plain PA-GF: Generic PA


class PetCfTrays(unittest.TestCase):
    """What the printer agent reports per toolhead for OrcaSlicer's AMS sync (Kobra's slot_match): the PET-CF preset
    when one exists; another material's Generic (PETG) only when no preset of PET-CF exists. The plugin's path:
    the card's pick (filmatch) -> its filament_id (trays) -> agent.ams_block, else the Generic id."""

    def setUp(self):
        folder = tempfile.mkdtemp()

        def preset(name, fid, ftype):
            path = os.path.join(folder, name + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"name": name, "filament_id": fid, "filament_type": [ftype]}, f)
            return {"file": path, "inherits": "", "user": False}
        self.index = {"Generic PET-CF @U1": preset("Generic PET-CF @U1", "OFpetcf1", "PET-CF"),
                      "Generic PETG @U1": preset("Generic PETG @U1", "OFYPdQJh", "PETG")}

    def tray(self, kind, names):
        head = {"index": 0, "loaded": True, "vendor": "Generic", "type": kind, "sub_type": "", "colour": "#141414"}
        card = filmatch.pick_filament_preset(names, head)
        got = agent.ams_block([head], lambda h: trays.preset_filament(card, self.index))
        return got["ams"]["ams"][0]["tray"][0]

    def test_a_pet_cf_toolhead_reports_the_pet_cf_preset(self):
        for kind in ("PET-CF", "PET CF", "pet-cf"):
            with self.subTest(kind=kind):
                tray = self.tray(kind, list(self.index))
                self.assertEqual((tray["tray_info_idx"], tray["tray_type"]), ("OFpetcf1", "PET-CF"))

    def test_plain_petg_still_reports_petg(self):
        self.assertEqual(self.tray("PETG", list(self.index))["tray_info_idx"], "OFYPdQJh")

    def test_no_pet_cf_preset_falls_back_to_generic_petg(self):
        self.assertEqual(self.tray("PET-CF", ["Generic PETG @U1"])["tray_info_idx"], "OFYPdQJh")
        self.assertEqual(self.tray("PET-CF", [])["tray_info_idx"], filmatch.GENERIC_IDS["PETG"])

    def test_a_spooler_preset_of_another_material_is_never_the_pet_cf_spools(self):
        presets = [{"name": "_local/spooler/Esun PETG Black", "vendor": "Esun", "colour": "#000000"}]
        profiles = {"ids": {"_local/spooler/Esun PETG Black": "P1petg"}}
        spool = {"vendor": "Esun", "material": "PET-CF", "colour": "#000000"}
        self.assertEqual(spooler_bridge.tray_filament_id(spool, presets, profiles), "")   # the card decides


    def test_apply_to_project_keeps_the_pet_cf_match_and_falls_back_only_without_one(self):
        slot = {"type": "PET-CF", "colour": "#141414", "loaded": True}
        steps = projectsync.plan([{**slot, "preset": "Generic PET-CF @U1"}], [{"preset": "Generic PLA @U1"}],
                                 keep_positions=True)["steps"]
        self.assertEqual(steps[0]["preset"], "Generic PET-CF @U1")
        steps = projectsync.plan([{**slot, "preset": ""}], [{"preset": "Generic PLA @U1"}], keep_positions=True)["steps"]
        self.assertEqual(steps[0]["preset"], "Generic PETG")   # no PET-CF preset matched: the family's Generic


if __name__ == "__main__":
    unittest.main()
