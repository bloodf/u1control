"""A stock U1 head gets every colour of one coaxial multi-colour Spoolman spool (#313), is not written again when it
already shows the spool, and is written only after the user confirmed the pressure advance reset. Fake printer and
Spoolman only."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
import spoolman as sm  # noqa: E402
import u1  # noqa: E402

TRI = {"name": "Silk PLA+ Tri-Color", "material": "PLA", "vendor": {"name": "SUNLU"},
       "multi_color_hexes": "3065CA,27A869,8546BA", "multi_color_direction": "coaxial"}
TRI_COMMAND = ("SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER=1 VENDOR=SUNLU FILAMENT_TYPE=PLA "
               "FILAMENT_SUBTYPE=Silk_PLA+_Tri-Color COLOR_NUMS=3 COLORS=3065CA,27A869,8546BA MULTI_MODE=0")


def view(filament, sid=21):
    return sm.spool_view({"id": sid, "filament": filament})


class CoaxialColours(unittest.TestCase):
    def test_only_proven_coaxial_lists_of_two_to_five_valid_colours(self):
        self.assertEqual(sm.coaxial_colours(TRI), ["#3065CA", "#27A869", "#8546BA"])
        self.assertEqual(sm.coaxial_colours(dict(TRI, color_hex="3065ca")), ["#3065CA", "#27A869", "#8546BA"])
        for change in ({"multi_color_direction": "longitudinal"}, {"multi_color_direction": None},
                       {"multi_color_hexes": "3065CA"}, {"multi_color_hexes": "3065CA,27A869,8546BA,111111,222222,333333"},
                       {"multi_color_hexes": "3065CA,27A86,8546BA"}, {"multi_color_hexes": "3065CA,,8546BA"},
                       {"multi_color_hexes": "3065CAFF,27A869"}, {"multi_color_hexes": None},
                       {"color_hex": "27A869"}):
            with self.subTest(change=change):
                self.assertEqual(sm.coaxial_colours(dict(TRI, **change)), [])
        self.assertEqual(len(sm.coaxial_colours(dict(TRI, multi_color_hexes="111111,222222,333333,444444,555555"))), 5)

    def test_command_carries_every_colour_only_on_an_unforced_stock_write(self):
        spool = view(TRI)
        self.assertEqual(sm.filament_command_for(1, spool, False), TRI_COMMAND)
        forced = sm.filament_command_for(1, spool, False, force=True)
        self.assertIn("FILAMENT_COLOR_RGBA=3065CAFF", forced)
        self.assertNotIn("COLOR_NUMS", forced)
        self.assertTrue(forced.endswith("FORCE=1"))
        self.assertEqual(sm.filament_command_for(1, spool, True), "SET_SPOOL_ID CHANNEL=1 SPOOL_ID=21")
        single = sm.filament_command_for(1, view(dict(TRI, multi_color_direction="longitudinal")), False)
        self.assertIn("FILAMENT_COLOR_RGBA=3065CAFF", single)
        self.assertNotIn("COLOR_NUMS", single)
        plain = sm.filament_command_for(1, view({"name": "Red", "material": "PLA", "color_hex": "EE1111"}), False)
        self.assertTrue(plain.endswith("FILAMENT_COLOR_RGBA=EE1111FF"))
        self.assertIsNone(u1.stock_colours(["#3065CA", "#27a869"]))

    def test_head_shows_needs_the_same_record_and_every_colour(self):
        spool = view(TRI)
        head = {"loaded": True, "official": False, "gradient": False, "vendor": "SUNLU", "type": "PLA",
                "sub_type": "Silk_PLA+_Tri-Color", "colours": ["#3065CA", "#27A869", "#8546BA"]}
        self.assertTrue(sm.head_shows(head, spool))
        self.assertFalse(sm.head_shows(head, spool, force=True))   # a forced write holds one colour
        for change in ({"official": True}, {"loaded": False}, {"gradient": True}, {"vendor": "Sunlu"},
                       {"type": "PETG"}, {"sub_type": "Basic"}, {"colours": ["#3065CA"]},
                       {"colours": ["#3065CA", "#8546BA", "#27A869"]}):
            with self.subTest(change=change):
                self.assertFalse(sm.head_shows(dict(head, **change), spool))
        self.assertFalse(sm.head_shows(None, spool))


class StockBind(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.fake.spools.append({"id": 21, "location": "", "remaining_weight": 900, "filament": dict(TRI)})
        self.svc = Service([].append, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host, spoolman_url="http://" + self.fake.host))
        self.svc.cmd_connect()

    def show_tri_on_head_1(self):
        task = self.fake.task
        task["filament_vendor"][1], task["filament_type"][1] = "SUNLU", "PLA"
        task["filament_sub_type"][1], task["filament_color_rgba"][1] = "Silk_PLA+_Tri-Color", "3065CAFF"
        task["filament_color_multi"] = list(task["filament_color_multi"])
        task["filament_color_multi"][1] = {"nums": 3, "alpha": 255, "colors": ["3065CA", "27A869", "8546BA"], "mode": 0}

    def test_write_needs_the_pressure_advance_confirmation(self):
        with self.assertRaisesRegex(PrinterError, "pressure advance"):
            self.svc.cmd_bind_spool(1, 21)
        self.assertEqual((self.fake.scripts, self.svc.bindings), ([], {}))
        self.svc.cmd_bind_spool(1, 21, reset_pa=True)
        self.assertEqual(self.fake.scripts, [TRI_COMMAND])
        self.assertEqual(self.svc.bindings, {1: 21})

    def test_head_that_already_shows_the_spool_is_not_written_again(self):
        self.show_tri_on_head_1()
        self.svc.cmd_bind_spool(1, 21)   # nothing to confirm: nothing is written
        self.assertEqual(self.fake.scripts, [])
        self.assertEqual(self.svc.bindings, {1: 21})
        self.assertEqual(next(s for s in self.fake.spools if s["id"] == 21)["location"], "Snapmaker U1 T2")

    def test_a_different_colour_order_is_written(self):
        self.show_tri_on_head_1()
        self.fake.task["filament_color_multi"][1] = {"nums": 3, "alpha": 255, "colors": ["3065CA", "8546BA", "27A869"],
                                                     "mode": 0}
        with self.assertRaisesRegex(PrinterError, "pressure advance"):
            self.svc.cmd_bind_spool(1, 21)
        self.svc.cmd_bind_spool(1, 21, reset_pa=True)
        self.assertEqual(self.fake.scripts, [TRI_COMMAND])

    def test_writing_off_needs_no_confirmation_and_writes_nothing(self):
        self.svc.target.spoolman_write_printer = False
        self.svc.cmd_bind_spool(1, 21)
        self.assertEqual(self.fake.scripts, [])
        self.assertEqual(self.svc.bindings, {1: 21})


if __name__ == "__main__":
    unittest.main()
