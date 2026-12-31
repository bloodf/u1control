"""Automatic spool follow never writes a stock U1 toolhead (#313). Every SET_PRINT_FILAMENT_CONFIG runs the firmware's
FLOW_RESET_K and resets that head's pressure advance, and the status cannot prove that a filament change already did.
A partial, missing or malformed print_task_config is never a reference, and flickering filament_exist is no change.
The manual link and the manual filament edit still write, after the user confirmed the reset. Fake printer and
Spoolman only."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
import u1  # noqa: E402

FILAMENT_WRITE = "SET_PRINT_FILAMENT_CONFIG"


class FollowWritesNoHead(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.notices = []
        self.svc = Service(self.on_message, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host, spoolman_url="http://" + self.fake.host))
        self.svc.cmd_connect()
        self.full = self.fake.status
        self.status = None   # None: the full answer; else a function changing a copy of it

    def on_message(self, m):
        if m.get("type") == "notice":
            self.notices.append(m.get("text") or m.get("message") or str(m))

    def read(self, change=None):
        """One monitor round on the answer the fake gives, optionally changed."""
        def answer():
            status = self.full()
            status = {**status, "print_task_config": {k: (list(v) if isinstance(v, list) else v)
                                                      for k, v in status["print_task_config"].items()}}
            return change(status) or status if change else status
        self.fake.status = answer
        self.svc._push_status()

    def locations(self):
        return {s["id"]: s["location"] for s in self.fake.spools}

    def assert_untouched(self):
        self.assertEqual([s for s in self.fake.scripts if FILAMENT_WRITE in s], [])
        self.assertEqual(self.svc.bindings, {})
        self.assertEqual(set(self.locations().values()), {""})

    @staticmethod
    def without_task(status):
        status.pop("print_task_config")

    def test_a_partial_read_then_the_same_full_read_writes_nothing(self):
        """The #313 review: a read without print_task_config used to become the reference, and the next full read
        "changed" T2 and T4, which were then written (pressure advance reset) and linked."""
        self.read(self.without_task)
        self.read()
        self.read()
        self.assert_untouched()

    def test_malformed_or_short_task_config_is_no_reference(self):
        for broken in ({"filament_type": None}, {"filament_type": "PLA"}, {"filament_type": ["PLA", "PETG"]},
                       {"filament_exist": None}, {"filament_vendor": {"0": "Generic"}},
                       {"filament_color_rgba": []}, {"filament_official": [False] * 3}):
            with self.subTest(broken=broken):
                self.read(lambda status: status["print_task_config"].update(broken))
                self.read()
                self.assert_untouched()
        self.read(lambda status: status.update(print_task_config=[]))
        self.read()
        self.assert_untouched()

    def test_reconnecting_with_a_partial_first_read_writes_nothing(self):
        self.read()
        self.svc.set_target(Target(self.fake.host, spoolman_url="http://" + self.fake.host))
        self.svc.cmd_connect()
        self.read(self.without_task)
        self.read()
        self.assert_untouched()

    def test_filament_exist_flickering_is_no_change(self):
        self.read()
        for exist in ([True, True, False, False], [True, False, False, True], [True, True, False, True]):
            self.read(lambda status, e=exist: status["print_task_config"].update(filament_exist=e))
        self.assert_untouched()

    def test_a_metadata_change_links_at_most_and_writes_no_head(self):
        self.read()
        self.read(lambda status: status["print_task_config"]["filament_sub_type"].__setitem__(3, "Silk"))
        self.assert_untouched()   # the subtype is no filament change
        self.read(lambda status: status["print_task_config"]["filament_vendor"].__setitem__(3, "Sunlu"))
        self.assertEqual([s for s in self.fake.scripts if FILAMENT_WRITE in s], [])

    def test_a_real_change_links_locally_and_the_confirmed_manual_link_writes(self):
        self.read()
        task = self.fake.task
        task["filament_type"][3], task["filament_color_rgba"][3], task["filament_vendor"][3] = "PETG", "FAFAFAFF", "Generic"
        self.read()
        self.assertEqual(self.fake.scripts, [])   # linked in Spoolman only: T4 keeps its pressure advance
        self.assertEqual(self.svc.bindings, {3: 11})
        self.assertEqual(self.locations()[11], "Snapmaker U1 T4")
        self.assertTrue(any("not written" in n for n in self.notices), self.notices)
        with self.assertRaisesRegex(PrinterError, "pressure advance"):
            self.svc.cmd_bind_spool(3, 11)   # the same spool again: still asks first
        self.assertEqual(self.fake.scripts, [])
        self.svc.cmd_bind_spool(3, 11, reset_pa=True)
        self.assertEqual(len(self.fake.scripts), 1)
        self.assertTrue(self.fake.scripts[0].startswith(FILAMENT_WRITE + " CONFIG_EXTRUDER=3 VENDOR=Generic "
                                                                          "FILAMENT_TYPE=PETG"))
        self.read()   # the write the plugin made is no new change
        self.assertEqual((len(self.fake.scripts), self.svc.bindings), (1, {3: 11}))

    def test_a_manual_link_on_a_partial_read_writes_nothing(self):
        """The head may already show the spool; a read without its record cannot tell, so nothing is written."""
        self.fake.status = lambda: {k: v for k, v in self.full().items() if k != "print_task_config"}
        with self.assertRaisesRegex(PrinterError, "print_task_config"):
            self.svc.cmd_bind_spool(3, 7, reset_pa=True)
        self.assert_untouched()
        self.fake.status = self.full
        self.svc.cmd_bind_spool(3, 7, reset_pa=True)
        self.assertEqual(len(self.fake.scripts), 1)

    def test_a_busy_printer_still_holds_the_change(self):
        self.read()
        self.fake.task["filament_type"][3] = "PETG"
        self.fake.task["filament_color_rgba"][3] = "FAFAFAFF"
        self.fake.state = "printing"
        self.read()
        self.assertEqual(self.svc.bindings, {})
        self.fake.state = "standby"
        self.read()
        self.assertEqual((self.fake.scripts, self.svc.bindings), ([], {3: 11}))


class ManualFilamentEdit(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.svc = Service([].append, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host))
        self.svc.cmd_connect()

    def test_the_edit_writes_only_after_the_pressure_advance_confirmation(self):
        with self.assertRaisesRegex(PrinterError, "pressure advance"):
            self.svc.cmd_set_filament(1, "Generic", "PLA", "#112233")
        self.assertEqual(self.fake.scripts, [])
        self.svc.cmd_set_filament(1, "Generic", "PLA", "#112233", reset_pa=True)
        self.assertEqual(len(self.fake.scripts), 1)
        self.assertTrue(self.fake.scripts[0].startswith(FILAMENT_WRITE + " CONFIG_EXTRUDER=1 "))

    def test_an_rfid_head_still_needs_force(self):
        self.fake.tags = {1: {"VENDOR": "Snapmaker", "MAIN_TYPE": "PLA", "RGB_1": 0xFF0000, "CARD_UID": [1, 2]}}
        with self.assertRaisesRegex(PrinterError, "RFID"):
            self.svc.cmd_set_filament(1, "Generic", "PLA", "#112233", reset_pa=True)
        self.assertEqual(self.fake.scripts, [])


if __name__ == "__main__":
    unittest.main()
