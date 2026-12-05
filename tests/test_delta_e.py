"""U1 Control's colour decisions on filmatch.delta_e (ui-foundation 5.22): DELTA_E_NEAR where the redmean cap was 120,
and score offsets scaled by 15/120. Never a delta_e compared with an old-scale number: a cap of 120 on the delta_e
scale would match every colour (the 5.19.6 kind of regression).
Run: python3 -m unittest tests/test_delta_e.py -v"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import filmatch  # noqa: E402
import spooler_bridge  # noqa: E402
import spoolman as sm  # noqa: E402
import u1  # noqa: E402


class Thresholds(unittest.TestCase):
    def test_every_cap_is_on_the_delta_e_scale(self):
        self.assertEqual(spooler_bridge.COLOUR_CAP, filmatch.DELTA_E_NEAR)
        self.assertEqual(sm.best_spool.__defaults__[1], filmatch.DELTA_E_NEAR)

    def test_offsets_are_scaled_by_15_over_120(self):
        spool = {"material": "PLA", "colour": "#FF0000", "vendor": "generic"}
        exact = sm.match_score({"type": "PLA", "colour": "#FF0000", "vendor": "generic"}, spool)
        self.assertEqual(exact, 0)
        self.assertEqual(sm.match_score({"type": "PLA+", "colour": "#FF0000", "vendor": "generic"}, spool), 6.25)
        self.assertEqual(sm.match_score({"type": "PLA", "colour": "#FF0000", "vendor": "Snapmaker"}, spool), 3.125)

    def test_far_colours_are_never_the_same_spool(self):
        """Red against blue: no pick (redmean 120 on the delta_e scale would take anything)."""
        spool = {"vendor": "eSun", "material": "PLA", "colour": "#FF0000"}
        presets = [{"name": "eSun PLA Blue", "vendor": "eSun", "colour": "#0000FF"}]
        self.assertIsNone(spooler_bridge.preset_for_spool(presets, spool))
        self.assertIsNone(sm.best_spool({"type": "PLA", "colour": "#FF0000"}, [{"id": 1, "material": "PLA",
                                                                               "colour": "#0000FF", "vendor": ""}]))

    def test_near_shades_still_match(self):
        spool = {"vendor": "eSun", "material": "PLA", "colour": "#D02727"}
        presets = [{"name": "eSun PLA Red", "vendor": "eSun", "colour": "#FF0000"},
                   {"name": "eSun PLA Black", "vendor": "eSun", "colour": "#000000"}]
        self.assertEqual(spooler_bridge.preset_for_spool(presets, spool), "eSun PLA Red")
        self.assertEqual(sm.best_spool({"type": "PLA", "colour": "#D02727"},
                                       [{"id": 1, "material": "PLA", "colour": "#FF0000", "vendor": ""}])["id"], 1)

    def test_auto_map_takes_the_nearest_colour_by_delta_e(self):
        """Two heads where redmean and delta_e disagree: the one that looks nearer (delta_e) wins."""
        heads = [{"index": 0, "loaded": True, "type": "PLA", "colour": "#A745AD"},
                 {"index": 1, "loaded": True, "type": "PLA", "colour": "#095066"}]
        f = {"index": 0, "type": "PLA", "colour": "#A6CD90"}
        self.assertLess(filmatch.delta_e(f["colour"], "#095066"), filmatch.delta_e(f["colour"], "#A745AD"))
        self.assertGreater(filmatch.colour_distance(f["colour"], "#095066"), filmatch.colour_distance(f["colour"], "#A745AD"))
        self.assertEqual(u1.auto_map([f], heads), {0: 1})

    def test_material_still_outweighs_colour(self):
        heads = [{"index": 0, "loaded": True, "type": "PETG", "colour": "#FF0000"},
                 {"index": 1, "loaded": True, "type": "PLA", "colour": "#0000FF"}]
        self.assertEqual(u1.auto_map([{"index": 0, "type": "PLA", "colour": "#FF0000"}], heads), {0: 1})


if __name__ == "__main__":
    unittest.main()
