"""The filament edit (toolhead card Edit, print setup Heads settings Save) keeps every colour of a multi-colour head
unless the user picked a colour (#313). A write that would change nothing is not sent, since every
SET_PRINT_FILAMENT_CONFIG resets the head's pressure advance. Fake printer only; apply() repeats the colour rules of
the firmware's cmd_SET_PRINT_FILAMENT_CONFIG (Snapmaker u1-klipper, print_task_config.py, GPL-3.0) on the fake's
record, so a sent command changes what the next read shows."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
import u1  # noqa: E402

TRI = ["3065CA", "27A869", "8546BA"]


def apply(task, script):
    """The record after SET_PRINT_FILAMENT_CONFIG, as the firmware writes it: no colour parameter keeps the colours,
    FILAMENT_COLOR_RGBA alone leaves one, COLOR_NUMS/COLORS sets them all."""
    words = dict(w.split("=", 1) for w in script.split()[1:])
    t = int(words["CONFIG_EXTRUDER"])
    for key, field in (("VENDOR", "filament_vendor"), ("FILAMENT_TYPE", "filament_type"),
                       ("FILAMENT_SUBTYPE", "filament_sub_type")):
        task[field][t] = words[key]
    task["filament_color_multi"] = list(task["filament_color_multi"])
    if "COLOR_NUMS" in words:
        colours = words["COLORS"].split(",")
        task["filament_color_multi"][t] = {"nums": int(words["COLOR_NUMS"]), "alpha": 255, "colors": colours,
                                           "mode": int(words["MULTI_MODE"])}
        task["filament_color_rgba"][t] = colours[0] + "FF"
    elif "FILAMENT_COLOR_RGBA" in words:
        rgba = words["FILAMENT_COLOR_RGBA"]
        task["filament_color_multi"][t] = {"nums": 1, "alpha": 255, "colors": [rgba[:6]], "mode": 0}
        task["filament_color_rgba"][t] = rgba
    task["filament_official"][t] = False


class MultiColourEdit(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.svc = Service([].append, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host))
        self.svc.cmd_connect()
        task = self.fake.task
        for field in ("filament_vendor", "filament_type", "filament_sub_type", "filament_color_rgba",
                      "filament_official"):
            task[field] = list(task[field])
        # T2 after the 0.49.1 link of the coaxial SUNLU spool: SUNLU PLA Silk, 3 colours side by side
        task["filament_vendor"][1], task["filament_type"][1] = "SUNLU", "PLA"
        task["filament_sub_type"][1], task["filament_color_rgba"][1] = "Silk_PLA+_Tri-Color", "3065CAFF"
        task["filament_color_multi"] = list(task["filament_color_multi"])
        task["filament_color_multi"][1] = {"nums": 3, "alpha": 255, "colors": list(TRI), "mode": 0}

    def edit(self, vendor="SUNLU", ftype="PLA", colour="#3065CA", sub="Silk_PLA+_Tri-Color", **kw):
        before = len(self.fake.scripts)
        got = self.svc.cmd_set_filament(1, vendor, ftype, colour, sub, reset_pa=True, **kw)
        for script in self.fake.scripts[before:]:
            apply(self.fake.task, script)
        return got

    def shown(self):
        head = u1.summarize(self.fake.status())["heads"][1]
        return head["colours"], head["type"], head["vendor"]

    def test_saving_without_any_change_writes_nothing(self):
        got = self.edit()
        self.assertEqual(self.fake.scripts, [])
        self.assertEqual(got["written"], False)
        self.assertEqual(self.shown()[0], ["#" + c for c in TRI])

    def test_saving_with_the_colour_in_lower_case_writes_nothing(self):
        self.edit(colour="#3065ca")   # the colour inputs answer in lower case
        self.assertEqual(self.fake.scripts, [])

    def test_changing_only_the_record_keeps_every_colour(self):
        for change in ({"vendor": "Sunlu Co"}, {"ftype": "PETG"}, {"sub": "Basic"}):
            with self.subTest(change=change):
                self.edit(**change)
                script = self.fake.scripts[-1]
                self.assertNotIn("COLOR", script)   # no colour parameter: the firmware keeps the colours
                self.assertEqual(self.shown()[0], ["#" + c for c in TRI])
        self.assertEqual(self.shown()[1:], ("PLA", "SUNLU"))   # the last edit put type and vendor back

    def test_another_colour_is_the_users_single_colour(self):
        self.edit(colour="#112233")
        self.assertTrue(self.fake.scripts[-1].endswith("FILAMENT_COLOR_RGBA=112233FF"))
        self.assertEqual(self.shown()[0], ["#112233"])

    def test_one_colour_writes_the_main_colour_alone_when_picked(self):
        self.edit(one_colour=True)
        self.assertTrue(self.fake.scripts[-1].endswith("FILAMENT_COLOR_RGBA=3065CAFF"))
        self.assertEqual(self.shown()[0], ["#3065CA"])
        self.edit(one_colour=True)   # the head now shows that one colour: nothing to write
        self.assertEqual(len(self.fake.scripts), 1)

    def test_a_gradient_head_keeps_its_colours_and_mode(self):
        self.fake.task["filament_color_multi"][1] = {"nums": 3, "alpha": 255, "colors": list(TRI), "mode": 1}
        self.edit(ftype="PETG")
        self.assertNotIn("COLOR", self.fake.scripts[-1])
        self.assertEqual(self.fake.task["filament_color_multi"][1]["mode"], 1)

    def test_a_single_colour_head_is_not_rewritten_unchanged(self):
        self.fake.task["filament_color_multi"][1] = {"nums": 1, "alpha": 255, "colors": ["3065CA"], "mode": 0}
        self.edit()
        self.assertEqual(self.fake.scripts, [])
        self.edit(colour="#445566")
        self.assertTrue(self.fake.scripts[-1].endswith("FILAMENT_COLOR_RGBA=445566FF"))

    def test_an_official_head_is_still_written_with_force(self):
        self.fake.task["filament_official"][1] = True   # the firmware refuses it without FORCE=1
        self.edit(force=True)   # the confirmed overwrite clears the official flag, so it is sent; colours kept
        self.assertTrue(self.fake.scripts[-1].endswith("FORCE=1"))
        self.assertNotIn("COLOR", self.fake.scripts[-1])
        self.assertEqual(self.shown()[0], ["#" + c for c in TRI])

    def test_unconfirmed_busy_and_unreadable_still_write_nothing(self):
        with self.assertRaisesRegex(PrinterError, "pressure advance"):
            self.svc.cmd_set_filament(1, "SUNLU", "PETG", "#3065CA")
        self.fake.state = "printing"
        with self.assertRaisesRegex(PrinterError, "busy"):
            self.edit(ftype="PETG")
        self.fake.state = "standby"
        self.fake.task.pop("filament_sub_type")
        with self.assertRaisesRegex(PrinterError, "print_task_config"):
            self.edit(ftype="PETG")
        self.assertEqual(self.fake.scripts, [])


if __name__ == "__main__":
    unittest.main()
