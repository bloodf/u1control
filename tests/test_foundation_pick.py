"""Preset picks that ui-foundation's filmatch must get right on the U1 (regressions caught across releases)."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402

fakes.install_orca()

import filmatch  # noqa: E402
import spooler_bridge  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
