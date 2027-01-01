"""Use simulated firmware and block socket I/O while testing Standby's safety gates."""

import copy
import socket
import unittest
from unittest.mock import Mock, patch

from test_corrections import PrinterError, Target, mem_service, reply
import standby
import u1


def sample(head=None):
    return {
        "webhooks": {"state": "ready"},
        "idle_timeout": {"state": "Ready"},
        "print_stats": {"state": "standby", "filename": "", "total_duration": 0,
                        "print_duration": 0, "exception": {}},
        "virtual_sdcard": {"is_active": False, "pl_env_valid": False},
        "pause_resume": {"is_paused": False},
        "machine_state_manager": {"main_state": 0, "action_code": 0, "maintenance_mode": 0},
        "exception_manager": {"exceptions": []},
        "filament_feed left": {f"extruder{i}": resting_feed() for i in (0, 1)},
        "filament_feed right": {f"extruder{i}": resting_feed() for i in (2, 3)},
        "heater_bed": {"temperature": 40, "target": 50},
        "led cavity_led": {"color_data": [[0, 0, 0, 1]]},
        "stepper_enable": {"steppers": dict.fromkeys(standby.STEPPERS, True)},
        "gcode": {"commands": {key: {} for key in ("M84", "M400", *(u1.park_command(i) for i in range(4)))}},
        **{name: {"state": "ACTIVATE" if i == head else "PARKED", "temperature": 40, "target": 170}
           for i, name in enumerate(u1.EXTRUDERS)},
    }


def resting_feed():
    return {"channel_state": "load_finish", "channel_action_state": "load_finish", "channel_error": "ok"}


class Standby(unittest.TestCase):
    def setUp(self):
        def deny(*args, **kwargs):
            self.fail("unexpected network I/O")

        self.enterContext(patch.object(socket.socket, "connect", side_effect=deny))
        self.enterContext(patch.object(socket.socket, "connect_ex", side_effect=deny))
        self.svc, self.pub = mem_service(self)
        self.svc.set_target(Target("192.0.2.91"))
        self.client = self.svc.client
        self.status = sample()
        self.client.query = Mock(side_effect=self.query)
        self.settling = False
        self.client.gcode = Mock(side_effect=self.apply)
        self.ignore = set()
        self.after_command = lambda _: None

    def query(self, objects):
        status = copy.deepcopy(self.status)
        if self.settling:
            status["idle_timeout"]["state"] = "Printing"
            self.settling = False
        return status

    def apply(self, script, **kwargs):
        if script not in self.ignore:
            if script.startswith("PARK_"):
                for name in u1.EXTRUDERS:
                    self.status[name]["state"] = "PARKED"
                self.settling = True
            elif script == "TURN_OFF_HEATERS":
                for name in standby.HEATERS:
                    self.status[name]["target"] = 0
            elif script.startswith("SET_LED"):
                self.status["led cavity_led"]["color_data"] = [[0, 0, 0, 0]]
            elif script in ("M84", "M18"):
                self.status["stepper_enable"]["steppers"] = dict.fromkeys(self.status["stepper_enable"]["steppers"], False)
                self.settling = True
        self.after_command(script)

    def observe(self):
        self.svc._push_status()
        return self.svc.last_view["standby"]

    def command(self, view):
        return self.svc.cmd_standby(view["token"], view["head"], True)

    def scripts(self):
        return [call.args[0] for call in self.client.gcode.call_args_list]

    def test_poll_token_survives_temperatures_but_expires_and_tracks_head(self):
        with patch("service.time.monotonic", return_value=100) as now:
            shown = self.observe()
            self.assertTrue(shown["allowed"])
            self.assertIsNone(shown["head"])
            self.assertTrue(shown["cool"])
            self.status["heater_bed"]["temperature"] = 65
            hot = self.observe()
            self.assertFalse(hot["cool"])
            self.assertEqual(hot["token"], shown["token"])
            self.status["extruder1"]["state"] = "ACTIVATE"
            picked = self.observe()
            self.assertEqual(picked["head"], 1)
            self.assertNotEqual(picked["token"], shown["token"])
            now.return_value += standby.CONFIRM_SECONDS
            self.assertEqual(self.command(picked), standby.failure("state"))
            self.assertNotEqual(self.observe()["token"], picked["token"])
        self.client.gcode.assert_not_called()

    def test_generation_and_arguments_are_frozen_before_dispatch(self):
        view = self.observe()
        args = {"token": view["token"], "head": view["head"], "confirmed": True}
        self.svc.submit(1, "standby", args)
        self.assertIn("error", reply(self.pub, 1))
        with patch.object(self.svc.jobs, "put") as put:
            self.svc.submit(2, "standby", args, gen=self.svc.generation)
        args["confirmed"] = False
        self.svc._run(*put.call_args.args[0])
        self.assertTrue(reply(self.pub, 2)["result"]["ok"])

    def test_strict_confirmation_and_single_use(self):
        self.status = sample(1)
        view = self.observe()
        self.assertFalse(self.svc.cmd_standby(view["token"], True, True)["ok"])
        self.assertFalse(self.svc.cmd_standby(view["token"], 1, 1)["ok"])
        self.assertFalse(self.svc.cmd_standby(view["token"], 2, True)["ok"])
        self.client.gcode.assert_not_called()
        self.assertTrue(self.command(view)["ok"])
        self.assertEqual(self.command(view), standby.failure("state"))
        self.assertEqual(self.scripts(), [
            "PARK_EXTRUDER1", "M400", "TURN_OFF_HEATERS", "SET_LED LED=cavity_led WHITE=0 SYNC=0", "M400", "M84",
        ])

    def test_unsafe_or_unknown_status_disables_and_invalidates_token(self):
        for obj, fields, reason in (
            ("virtual_sdcard", {"pl_env_valid": True}, "recovery"),
            ("virtual_sdcard", {"is_active": True}, "busy"),
            ("virtual_sdcard", {"pl_env_valid": None}, "unknown"),
            ("pause_resume", {"is_paused": True}, "busy"),
            ("print_stats", {"state": "printing"}, "busy"),
            ("idle_timeout", {"state": "Printing"}, "busy"),
            ("machine_state_manager", {"action_code": 128}, "recovery"),
            ("machine_state_manager", {"action_code": 1}, "busy"),
            ("machine_state_manager", {"main_state": 3}, "busy"),
            ("machine_state_manager", {"maintenance_mode": 1}, "busy"),
            ("machine_state_manager", {"main_state": False}, "unknown"),
            ("exception_manager", {"exceptions": ["fault"]}, "unknown"),
            ("webhooks", {"state": "shutdown"}, "unknown"),
            ("filament_feed left", {"extruder1": {**resting_feed(), "channel_action_state": "load_heating"}}, "busy"),
            ("extruder2", {"state": "UNKNOWN"}, "unknown"),
            ("ace", {"swap_in_progress": True}, "busy"),
        ):
            with self.subTest(obj=obj, fields=fields):
                self.status = sample(0)
                original = self.observe()
                self.status.setdefault(obj, {}).update(fields)
                blocked = self.observe()
                self.assertEqual((blocked["allowed"], blocked["token"], blocked["reason"]), (False, "", reason))
                self.status = sample(0)
                self.assertEqual(self.command(original), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_fresh_change_before_dispatch_is_rejected_and_consumes_token(self):
        view = self.observe()
        self.status["extruder"]["state"] = "ACTIVATE"
        self.assertEqual(self.command(view), standby.failure("state"))
        self.status["extruder"]["state"] = "PARKED"
        self.assertEqual(self.command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_confirmation_can_expire_during_the_last_read_before_motion(self):
        self.status = sample(2)
        with patch("service.time.monotonic", return_value=100) as now:
            view = self.observe()

            def slow_read(objects):
                now.return_value += standby.CONFIRM_SECONDS
                return self.query(objects)

            self.client.query.side_effect = slow_read
            self.assertEqual(self.command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_selection_changes_during_read(self):
        view = self.observe()

        def change(_):
            self.svc.set_target(Target("192.0.2.92"))
            return self.status

        self.client.query.side_effect = change
        self.assertEqual(self.command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_all_parked_and_already_unpowered_skips_motion(self):
        self.status["gcode"] = {}
        self.status["stepper_enable"]["steppers"] = dict.fromkeys(standby.STEPPERS, False)
        self.assertTrue(self.command(self.observe())["ok"])
        self.assertEqual(self.scripts(), ["TURN_OFF_HEATERS", "SET_LED LED=cavity_led WHITE=0 SYNC=0"])

    def test_ready_requires_complete_feedback_and_five_known_temperatures(self):
        self.assertFalse(self.observe()["outputs_off"])
        self.assertTrue(self.command(self.observe())["ok"])
        self.assertTrue(self.observe()["outputs_off"])
        for name in standby.HEATERS:
            for temp, cool in ((45, True), (45.1, False), (float("nan"), None), (None, None), (True, None), (-1, None)):
                with self.subTest(name=name, temp=temp):
                    self.status[name]["temperature"] = temp
                    self.assertIs(self.observe()["cool"], cool)
            self.status[name]["temperature"] = 40
        self.status["led cavity_led"]["color_data"].append([1, 0, 0, 0])
        self.assertFalse(self.observe()["outputs_off"])
        self.status["led cavity_led"]["color_data"].pop()
        self.status["stepper_enable"]["steppers"]["stepper_z"] = True
        self.assertFalse(self.observe()["outputs_off"])

    def test_missing_motor_or_malformed_feedback_never_claims_release(self):
        for name in ("stepper_x", "stepper_y", "stepper_z", *u1.EXTRUDERS):
            with self.subTest(missing=name):
                self.status = sample()
                del self.status["stepper_enable"]["steppers"][name]
                self.client.gcode.reset_mock()
                self.assertEqual(self.command(self.observe()), standby.failure("motors"))
                self.assertEqual(self.scripts(), ["TURN_OFF_HEATERS", "SET_LED LED=cavity_led WHITE=0 SYNC=0"])
                self.assertFalse(self.observe()["outputs_off"])
        self.status = sample()
        self.status["stepper_enable"]["steppers"]["stepper_z"] = 0
        self.assertIsNone(standby.motors(self.status))

    def test_park_requires_live_park_and_motion_wait_commands(self):
        for missing in ("M400", "PARK_EXTRUDER3"):
            self.status = sample(3)
            del self.status["gcode"]["commands"][missing]
            self.assertEqual(self.command(self.observe()), standby.failure("park"))
            self.client.gcode.assert_not_called()
        self.status = sample()
        del self.status["gcode"]["commands"]["M400"]
        self.assertEqual(self.command(self.observe()), standby.failure("motors"))
        self.assertNotIn("M84", self.scripts())

    def test_motor_release_m18_only_after_wait_then_reads_until_idle(self):
        self.status["gcode"]["commands"] = {"M18": {}, "M400": {}}
        self.assertTrue(self.command(self.observe())["ok"])
        self.assertEqual(self.scripts()[-2:], ["M400", "M18"])
        self.assertFalse(self.settling)
        self.assertTrue(self.observe()["outputs_off"])

    def test_idle_timer_stays_busy_or_new_job_starts_while_docking(self):
        for state in ("idle_timeout", "print_stats"):
            with self.subTest(state=state):
                self.status = sample(0)
                self.client.gcode.reset_mock()
                view = self.observe()

                def busy(_):
                    self.status[state]["state"] = "Printing" if state == "idle_timeout" else "printing"

                self.after_command = busy
                with patch.object(self.svc._closing, "wait", return_value=False) as wait, \
                        patch("service.time.monotonic", side_effect=range(100, 200)):
                    self.assertEqual(self.command(view), standby.failure("state"))
                    self.assertEqual(wait.call_count, int(state == "idle_timeout"))
                self.assertEqual(self.scripts(), ["PARK_EXTRUDER"])

    def test_invalid_readback_stops_on_first_failure(self):
        for command, step, head, count in (
            ("PARK_EXTRUDER", "park", 0, 2),
            ("TURN_OFF_HEATERS", "heaters", None, 1),
            ("SET_LED LED=cavity_led WHITE=0 SYNC=0", "light", None, 2),
            ("M84", "motors", None, 4),
        ):
            with self.subTest(step=step):
                self.status = sample(head)
                self.ignore = {command}
                self.client.gcode.reset_mock()
                view = self.observe()
                self.assertEqual(self.command(view), standby.failure(step))
                self.assertEqual(len(self.scripts()), count)
                self.assertEqual(self.command(view), standby.failure("state"))

    def test_motors_require_live_registration_and_readback(self):
        for key, value in (("gcode", {}), ("stepper_enable", {})):
            with self.subTest(key=key):
                self.status = sample()
                self.client.gcode.reset_mock()
                self.status[key] = value
                self.svc.gcode_cmds = frozenset({"M84"})
                self.assertEqual(self.command(self.observe()), standby.failure("motors"))
                self.assertEqual(len(self.scripts()), 2)

        self.status = sample()
        self.client.gcode.reset_mock()

        def command_disappears(command):
            if command == "M400":
                self.status["gcode"] = {}

        self.after_command = command_disappears
        self.assertEqual(self.command(self.observe()), standby.failure("motors"))
        self.assertEqual(self.scripts()[-1], "M400")

    def test_rechecks_eligibility_after_motion_wait(self):
        def recovery(command):
            if command == "M400":
                self.status["virtual_sdcard"]["pl_env_valid"] = True

        self.after_command = recovery
        self.assertEqual(self.command(self.observe()), standby.failure("state"))
        self.assertEqual(self.scripts(), ["TURN_OFF_HEATERS", "SET_LED LED=cavity_led WHITE=0 SYNC=0", "M400"])

    def test_transport_failure_returns_step_without_details_or_retry(self):
        def fail(command):
            if command == "TURN_OFF_HEATERS":
                raise PrinterError("private details")

        self.after_command = fail
        view = self.observe()
        self.assertEqual(self.command(view), standby.failure("heaters"))
        self.assertEqual(self.command(view), standby.failure("state"))
        self.assertEqual(self.scripts(), ["TURN_OFF_HEATERS"])

    def test_duplicate_confirmation_during_verification_cannot_act(self):
        view = self.observe()
        results = []

        def overlap(_):
            results.append(self.command(view))
            self.client.query.side_effect = lambda _: copy.deepcopy(self.status)
            return copy.deepcopy(self.status)

        self.client.query.side_effect = overlap
        self.assertTrue(self.command(view)["ok"])
        self.assertEqual(results, [standby.failure("state")])
        self.assertEqual(self.scripts().count("TURN_OFF_HEATERS"), 1)

    def test_offline_and_read_only_clear_confirmation(self):
        view = self.observe()
        self.svc._status_failed(self.svc.generation)
        self.assertEqual(self.command(view), standby.failure("state"))
        next_view = self.observe()
        self.assertNotEqual(next_view["token"], view["token"])
        self.client.read_only = True
        self.assertEqual(self.observe()["reason"], "readonly")
        self.assertEqual(self.command(next_view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_urgent_command_during_standby_blocks_further_writes(self):
        view = self.observe()

        def interrupt(command):
            if command == "TURN_OFF_HEATERS":
                self.svc.submit(3, "pause", {}, gen=self.svc.generation)
                reply(self.pub, 3)

        self.after_command = interrupt
        self.assertEqual(self.command(view), standby.failure("state"))
        self.assertEqual(self.scripts(), ["TURN_OFF_HEATERS"])


class StandbyAceDiscovery(Standby):
    """#311: an all-null ace answer is no ACE only when the printer's own object list proves it absent."""

    LISTED = ["webhooks", "print_stats", "toolhead"]

    def setUp(self):
        super().setUp()
        self.status["ace"] = dict.fromkeys(u1.ACE_FIELDS)
        self.client.object_list = Mock(return_value=list(self.LISTED))

    def test_placeholder_with_proven_absence_is_allowed_and_rechecked_for_the_command(self):
        view = self.observe()
        self.assertEqual((view["allowed"], view["reason"]), (True, ""))
        self.observe()
        self.assertEqual(self.client.object_list.call_count, 1)   # the Dashboard reuses the answer
        self.assertTrue(self.command(view)["ok"])
        self.assertGreater(self.client.object_list.call_count, 1)   # every command read asks again
        self.assertIn("TURN_OFF_HEATERS", self.scripts())

    def test_unproven_absence_keeps_standby_busy(self):
        for answer in (["webhooks", "print_stats", "ace"], ["webhooks"], None, {"objects": self.LISTED},
                       ["print_stats", 3], PrinterError("offline")):
            with self.subTest(answer=answer):
                self.svc.ace_absence = None
                if isinstance(answer, Exception):
                    self.client.object_list = Mock(side_effect=answer)
                else:
                    self.client.object_list = Mock(return_value=answer)
                view = self.observe()
                self.assertEqual((view["allowed"], view["token"], view["reason"]), (False, "", "busy"))
        del self.client.object_list
        self.svc.ace_absence = None
        self.assertEqual(self.observe()["reason"], "busy")   # a client that cannot list objects
        self.client.gcode.assert_not_called()

    def test_ace_with_any_value_or_another_shape_stays_guarded(self):
        for ace in ({**dict.fromkeys(u1.ACE_FIELDS), "swap_in_progress": True},
                    {**dict.fromkeys(u1.ACE_FIELDS), "mode": "multi"}, [], "ace", 0):
            with self.subTest(ace=ace):
                self.svc.ace_absence = None
                self.status["ace"] = ace
                self.assertEqual(self.observe()["reason"], "busy")
        self.client.gcode.assert_not_called()

    def test_ace_appearing_after_the_poll_blocks_the_command(self):
        view = self.observe()
        self.assertTrue(view["allowed"])
        self.client.object_list.return_value = self.LISTED + ["ace"]
        self.assertEqual(self.command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_discovery_failing_during_the_command_blocks_it(self):
        view = self.observe()
        self.client.object_list.side_effect = PrinterError("timeout")
        self.assertEqual(self.command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()


class StandbyCorner(Standby):
    """#311: the optional move to the stock PRINT_END corner, offered by Settings and confirmed for each run."""

    def setUp(self):
        super().setUp()
        self.svc.target.standby_corner = True
        self.status["gcode"]["commands"].update({"G90": {}, "G0": {}, "G28": {}})
        self.status["toolhead"] = {"extruder": "extruder", "homed_axes": "xyz", "position": [170.52, 250.0, 10.0, 0.0],
                                   "axis_minimum": [-0.5, -2.0, 0.0, 0.0], "axis_maximum": [270.0, 270.0, 270.0, 0.0]}
        self.status["gcode_move"] = {"speed_factor": 1.0, "extrude_factor": 1.0, "homing_origin": [0.0, 0.0, 0.0, 0.0],
                                     "gcode_position": [170.52, 250.0, 10.0, 0.0]}
        self.move_ignored = False
        self.homing_fails = False
        self.base_apply = self.apply
        self.client.gcode.side_effect = self.apply_corner

    def place(self, x, y):
        """Klipper's readback after a move to G-code X/Y: toolhead.position is machine coordinates, so it carries
        gcode_move.homing_origin (the G-code offset); gcode_position does not."""
        origin = self.status["gcode_move"]["homing_origin"]
        self.status["gcode_move"]["gcode_position"][:2] = [x, y]
        self.status["toolhead"]["position"][:2] = [x + origin[0], y + origin[1]]

    def apply_corner(self, script, **kwargs):
        if script == standby.CORNER_MOVE and not self.move_ignored:
            self.place(5.0, 5.0)
            self.settling = True
        elif script == standby.HOME_XY and not self.homing_fails:
            self.status["toolhead"]["homed_axes"] = "xy" + ("z" if "z" in self.status["toolhead"]["homed_axes"] else "")
            self.place(135.0, 265.0)
            self.settling = True
        self.base_apply(script, **kwargs)

    def corner_command(self, view):
        return self.svc.cmd_standby(view["token"], view["head"], True, corner=True)

    def test_view_says_whether_settings_offer_the_move(self):
        self.assertTrue(self.observe()["corner"])
        self.svc.target.standby_corner = False
        self.assertFalse(self.observe()["corner"])

    def test_move_only_when_offered_and_asked(self):
        self.svc.target.standby_corner = False
        self.assertEqual(self.corner_command(self.observe()), standby.failure("state"))
        self.client.gcode.assert_not_called()
        self.svc.target.standby_corner = True
        self.assertEqual(self.svc.cmd_standby(self.observe()["token"], None, True, corner=1), standby.failure("state"))
        self.client.gcode.assert_not_called()
        self.assertEqual(self.command(self.observe()), {"ok": True, "failed": []})   # not asked: no move
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())

    def test_parks_then_moves_waits_and_rechecks_before_releasing_motors(self):
        self.status = {**sample(3), "toolhead": self.status["toolhead"], "gcode": self.status["gcode"],
                       "gcode_move": self.status["gcode_move"]}
        self.assertEqual(self.corner_command(self.observe()), {"ok": True, "failed": [], "corner": "moved"})
        self.assertEqual(self.scripts(), [
            "PARK_EXTRUDER3", "M400", "TURN_OFF_HEATERS", "SET_LED LED=cavity_led WHITE=0 SYNC=0",
            "G90", standby.CORNER_MOVE, "M400", "M400", "M84",
        ])
        self.assertFalse(any(s.startswith("G28") for s in self.scripts()))

    def test_all_docked_still_moves(self):
        self.assertEqual(self.corner_command(self.observe())["corner"], "moved")
        self.assertEqual(self.scripts()[2:5], ["G90", standby.CORNER_MOVE, "M400"])

    def test_unhomed_xy_skips_the_move_and_never_homes(self):
        for homed in ("", "z", "xz", "yz"):
            with self.subTest(homed=homed):
                self.client.gcode.reset_mock()
                self.status["stepper_enable"]["steppers"] = dict.fromkeys(standby.STEPPERS, True)
                self.status["toolhead"]["homed_axes"] = homed
                self.assertEqual(self.corner_command(self.observe()), {"ok": True, "failed": [], "corner": "skipped"})
                self.assertNotIn(standby.CORNER_MOVE, self.scripts())
                self.assertFalse(any(s.startswith("G28") for s in self.scripts()))
                self.assertEqual(self.scripts()[-1], "M84")

    def test_unknown_limits_position_or_commands_stop_before_moving(self):
        for change in ({"axis_minimum": [6.0, -2.0, 0.0, 0.0]}, {"axis_maximum": [4.0, 270.0, 270.0, 0.0]},
                       {"axis_minimum": None}, {"position": [float("nan"), 250.0]},
                       {"axis_maximum": [270.0, True]}, "no G0", "no gcode_move",
                       {"homing_origin": None}, {"homing_origin": [float("inf"), 0.0]}, {"gcode_position": None},
                       {"gcode_position": [170.52, "250"]}, {"gcode_position": [170.0, 250.0, 10.0, 0.0]}):
            with self.subTest(change=change):
                self.setUp()
                if change == "no G0":
                    del self.status["gcode"]["commands"]["G0"]
                elif change == "no gcode_move":
                    del self.status["gcode_move"]
                elif "homing_origin" in change or "gcode_position" in change:
                    self.status["gcode_move"].update(change)
                else:
                    self.status["toolhead"].update(change)
                self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))
                self.assertNotIn(standby.CORNER_MOVE, self.scripts())
                self.assertNotIn("M84", self.scripts())

    def test_position_not_reached_stops_before_releasing_motors(self):
        self.move_ignored = True
        self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))
        self.assertEqual(self.scripts()[-1], "M400")
        self.assertNotIn("M84", self.scripts())

    def test_heater_on_again_or_head_picked_before_the_move_stops(self):
        def heat(script):
            if script.startswith("SET_LED"):
                self.status["heater_bed"]["target"] = 60

        self.after_command = heat
        self.assertEqual(self.corner_command(self.observe()), standby.failure("heaters"))
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())

        self.setUp()

        def pick(script):
            if script.startswith("SET_LED"):
                self.status["extruder2"]["state"] = "ACTIVATE"

        self.after_command = pick
        self.assertEqual(self.corner_command(self.observe()), standby.failure("state"))
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())

    def test_state_change_during_the_move_blocks_motor_release(self):
        def recovery(script):
            if script == standby.CORNER_MOVE:
                self.status["virtual_sdcard"]["pl_env_valid"] = True

        self.after_command = recovery
        self.assertEqual(self.corner_command(self.observe()), standby.failure("state"))
        self.assertNotIn("M84", self.scripts())

    # #304: the U1 reports toolhead.position in machine coordinates, G-code offset included. AliTavsan's two
    # physical readings after G0 X5 Y5: gcode_position (5, 5) both times.
    READINGS = (((5.07204, 4.98383), (0.07204, -0.01617)), ((5.350811, 4.995569), (0.350811, -0.004431)))

    def reading(self, position, origin, gcode=(5.0, 5.0)):
        return {"toolhead": {"homed_axes": "xyz", "position": [*position, 10.0, 0.0],
                             "axis_minimum": [-0.5, -2.0, 0.0, 0.0], "axis_maximum": [270.0, 270.0, 270.0, 0.0]},
                "gcode_move": {"homing_origin": [*origin, 0.0, 0.0], "gcode_position": [*gcode, 10.0, 0.0]}}

    def test_physical_readings_with_a_gcode_offset_are_at_the_corner(self):
        for position, origin in self.READINGS:
            with self.subTest(position=position):
                self.assertTrue(standby.at_corner(self.reading(position, origin)))
                self.assertFalse(standby.at_corner(self.reading(position, (0.0, 0.0))), "offset ignored")
                self.assertFalse(standby.at_corner(self.reading(position, origin, (5.0, 5.2))), "G-code position off")
                self.assertFalse(standby.at_corner({"toolhead": self.reading(position, origin)["toolhead"]}))

    def test_offset_corner_move_completes_and_releases_motors(self):
        for _, origin in self.READINGS:
            with self.subTest(origin=origin):
                self.setUp()
                self.status["gcode_move"]["homing_origin"][:2] = origin
                self.place(170.52, 250.0)
                self.assertEqual(self.corner_command(self.observe()), {"ok": True, "failed": [], "corner": "moved"})
                self.assertEqual(self.scripts()[-4:], [standby.CORNER_MOVE, "M400", "M400", "M84"])
                self.assertEqual(self.status["toolhead"]["position"][:2], [5.0 + origin[0], 5.0 + origin[1]])

    def test_wrong_real_position_stops_before_releasing_motors(self):
        def drift(script):
            if script == standby.CORNER_MOVE:
                self.status["toolhead"]["position"][0] += 0.2   # G-code says X5, the machine is elsewhere

        self.after_command = drift
        self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))
        self.assertNotIn("M84", self.scripts())

    def test_missing_offset_fields_after_the_move_stop_before_releasing_motors(self):
        for field in ("homing_origin", "gcode_position", None):
            with self.subTest(field=field):
                self.setUp()

                def lose(script, field=field):
                    if script == standby.CORNER_MOVE:
                        if field:
                            del self.status["gcode_move"][field]
                        else:
                            del self.status["gcode_move"]

                self.after_command = lose
                self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))
                self.assertIn(standby.CORNER_MOVE, self.scripts())
                self.assertNotIn("M84", self.scripts())

    def test_axis_limits_are_checked_at_the_machine_target(self):
        self.status["toolhead"]["axis_minimum"][0] = 5.2
        self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))   # machine X5 < 5.2
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())
        self.setUp()
        self.status["toolhead"]["axis_minimum"][0] = 5.2
        self.status["gcode_move"]["homing_origin"][0] = 0.350811
        self.place(170.52, 250.0)
        self.assertEqual(self.corner_command(self.observe())["corner"], "moved")   # machine X5.350811
        self.setUp()
        self.status["toolhead"]["axis_maximum"][1] = 5.0
        self.status["gcode_move"]["homing_origin"][1] = 0.1
        self.place(170.52, 4.0)
        self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))   # machine Y5.1 > 5
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())

    def test_g92_shifted_position_stops_before_moving(self):
        self.status["gcode_move"]["gcode_position"][:2] = [0.0, 0.0]   # G92 X0 Y0: base_position is not the origin
        self.assertEqual(self.corner_command(self.observe()), standby.failure("corner"))
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())

    # #304: with X or Y unhomed, the corner move homes only after its own confirmation of that offer.
    def unhomed(self):
        self.setUp()
        self.status["toolhead"]["homed_axes"] = ""

    def home_command(self, view, **kwargs):
        return self.svc.cmd_standby(view["token"], view["head"], True, **{"corner": True, "home": True, **kwargs})

    def test_view_offers_homing_only_for_an_unhomed_corner_offer(self):
        self.unhomed()
        self.assertTrue(self.observe()["corner_home"])
        self.status["toolhead"]["homed_axes"] = "xyz"
        self.assertFalse(self.observe()["corner_home"])
        self.status["toolhead"]["homed_axes"] = None
        self.assertFalse(self.observe()["corner_home"])
        self.status["toolhead"]["homed_axes"] = ""
        self.svc.target.standby_corner = False
        self.assertFalse(self.observe()["corner_home"])
        self.svc.target.standby_corner = True
        self.status["pause_resume"]["is_paused"] = True
        self.assertFalse(self.observe()["corner_home"])

    def test_confirmed_homing_homes_waits_rechecks_then_moves(self):
        self.unhomed()
        self.assertEqual(self.home_command(self.observe()), {"ok": True, "failed": [], "corner": "moved"})
        self.assertEqual(self.scripts(), [
            "TURN_OFF_HEATERS", "SET_LED LED=cavity_led WHITE=0 SYNC=0", standby.HOME_XY, "M400",
            "G90", standby.CORNER_MOVE, "M400", "M400", "M84",
        ])

    def test_parks_an_attached_head_before_homing(self):
        self.unhomed()
        self.status = {**sample(2), "toolhead": self.status["toolhead"], "gcode": self.status["gcode"],
                       "gcode_move": self.status["gcode_move"]}
        self.assertEqual(self.home_command(self.observe())["corner"], "moved")
        self.assertEqual(self.scripts()[:6], ["PARK_EXTRUDER2", "M400", "TURN_OFF_HEATERS",
                                              "SET_LED LED=cavity_led WHITE=0 SYNC=0", standby.HOME_XY, "M400"])

    def test_without_the_homing_answer_nothing_homes(self):
        self.unhomed()
        self.assertEqual(self.corner_command(self.observe()), {"ok": True, "failed": [], "corner": "skipped"})
        self.assertNotIn(standby.HOME_XY, self.scripts())
        self.assertNotIn(standby.CORNER_MOVE, self.scripts())
        self.client.gcode.reset_mock()
        self.assertEqual(self.command(self.observe()), {"ok": True, "failed": []})   # plain Standby
        self.assertFalse(any(s.startswith("G28") for s in self.scripts()))

    def test_malformed_or_unoffered_homing_requests_send_nothing(self):
        self.unhomed()
        view = self.observe()
        for kwargs in ({"home": 1}, {"home": "true"}, {"corner": False}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.home_command(view, **kwargs), standby.failure("state"))
        self.svc.target.standby_corner = False
        self.assertEqual(self.home_command(self.observe()), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_forged_homing_on_a_homed_offer_sends_nothing_and_keeps_the_token(self):
        self.unhomed()
        self.status["toolhead"]["homed_axes"] = "xyz"
        view = self.observe()
        self.assertFalse(view["corner_home"])
        self.assertEqual(self.home_command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()
        self.assertEqual(self.corner_command(view)["corner"], "moved")

    def test_stale_or_reused_consent_never_homes(self):
        self.unhomed()
        with patch("service.time.monotonic", return_value=100) as now:
            view = self.observe()
            now.return_value += standby.CONFIRM_SECONDS
            self.assertEqual(self.home_command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()
        view = self.observe()
        self.assertEqual(self.home_command(view)["corner"], "moved")
        self.client.gcode.reset_mock()
        self.status["toolhead"]["homed_axes"] = ""
        self.assertEqual(self.home_command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_homing_state_change_between_question_and_command_fails_safe(self):
        self.unhomed()
        view = self.observe()
        self.status["toolhead"]["homed_axes"] = "xyz"   # homed meanwhile
        self.assertEqual(self.home_command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()
        self.status["toolhead"]["homed_axes"] = "xyz"
        view = self.observe()
        self.status["toolhead"]["homed_axes"] = ""   # unhomed meanwhile: no move, no skip either
        self.assertEqual(self.corner_command(view), standby.failure("state"))
        self.status["toolhead"]["homed_axes"] = None
        view = self.observe()
        self.status["toolhead"]["homed_axes"] = ""
        self.assertEqual(self.home_command(view), standby.failure("state"))
        self.client.gcode.assert_not_called()

    def test_failed_homing_never_moves_or_releases_motors(self):
        self.unhomed()
        self.homing_fails = True   # G28 returns but X/Y stay unhomed
        self.assertEqual(self.home_command(self.observe()), standby.failure("home"))
        self.assertEqual(self.scripts()[-2:], [standby.HOME_XY, "M400"])

        self.unhomed()

        def refuse(script):
            if script == standby.HOME_XY:
                raise PrinterError("Homing failed")

        self.after_command = refuse
        self.assertEqual(self.home_command(self.observe()), standby.failure("home"))
        self.assertEqual(self.scripts()[-1], standby.HOME_XY)
        for missing in ("G28", "G0", "M400"):
            with self.subTest(missing=missing):
                self.unhomed()
                del self.status["gcode"]["commands"][missing]
                self.assertEqual(self.home_command(self.observe()), standby.failure("home"))
                self.assertNotIn(standby.HOME_XY, self.scripts())
                self.assertNotIn("M84", self.scripts())

    def test_rechecks_after_homing_stop_before_moving(self):
        self.unhomed()
        for change, step in ((lambda: self.status["heater_bed"].update(target=60), "heaters"),
                             (lambda: self.status["led cavity_led"].update(color_data=[[0, 0, 0, 1]]), "light"),
                             (lambda: self.status["toolhead"].update(axis_maximum=[4.0, 270.0, 270.0, 0.0]), "home"),
                             (lambda: self.status["gcode_move"].update(homing_origin=None), "home"),
                             (lambda: self.status["extruder1"].update(state="ACTIVATE"), "state")):
            with self.subTest(step=step):
                self.unhomed()
                self.after_command = lambda script, change=change: script == standby.HOME_XY and change()
                self.assertEqual(self.home_command(self.observe()), standby.failure(step))
                self.assertIn(standby.HOME_XY, self.scripts())
                self.assertNotIn(standby.CORNER_MOVE, self.scripts())
                self.assertNotIn("M84", self.scripts())

    def parking_homes(self, head=2):
        """The U1's PARK_EXTRUDERn homes X and Y when they are unhomed (u1-klipper extruder.py), carriage anywhere."""
        self.unhomed()
        self.status = {**sample(head), "toolhead": self.status["toolhead"], "gcode": self.status["gcode"],
                       "gcode_move": self.status["gcode_move"]}

        def park_homes(script):
            if script.startswith("PARK_"):
                self.status["toolhead"]["homed_axes"] = "xy"
                self.place(135.0, 265.0)

        self.after_command = park_homes

    def test_parking_that_homes_never_moves_without_the_homing_answer(self):
        self.parking_homes()
        view = self.observe()
        self.assertTrue(view["corner_home"])
        self.assertEqual(self.corner_command(view), {"ok": True, "failed": [], "corner": "skipped"})
        self.assertEqual(self.scripts(), ["PARK_EXTRUDER2", "M400", "TURN_OFF_HEATERS",
                                          "SET_LED LED=cavity_led WHITE=0 SYNC=0", "M400", "M84"])
        self.parking_homes()
        self.assertEqual(self.home_command(self.observe()), {"ok": True, "failed": [], "corner": "moved"})
        self.assertEqual(self.scripts(), ["PARK_EXTRUDER2", "M400", "TURN_OFF_HEATERS",
                                          "SET_LED LED=cavity_led WHITE=0 SYNC=0", "G90", standby.CORNER_MOVE,
                                          "M400", "M400", "M84"])   # already homed by parking: no second G28

    def test_one_unhomed_axis_is_offered_and_homed_only_with_the_answer(self):
        for homed in ("x", "y", "xz", "yz"):
            with self.subTest(homed=homed):
                self.unhomed()
                self.status["toolhead"]["homed_axes"] = homed
                view = self.observe()
                self.assertTrue(view["corner_home"])
                self.assertEqual(self.corner_command(view)["corner"], "skipped")
                self.assertFalse(any(s.startswith("G28") for s in self.scripts()))
                self.unhomed()
                self.status["toolhead"]["homed_axes"] = homed
                self.assertEqual(self.home_command(self.observe())["corner"], "moved")
                self.assertEqual(self.scripts()[2:6], [standby.HOME_XY, "M400", "G90", standby.CORNER_MOVE])

    def homing(self, xy, head):
        """X/Y homed (True), unhomed (False) or unreadable (None) when offered; parking an attached head homes X/Y."""
        self.parking_homes(head) if head is not None else self.unhomed()
        if xy is None:
            self.status["toolhead"]["homed_axes"] = None
        elif xy:
            self.status["toolhead"]["homed_axes"] = "xyz"

    def test_unknown_homing_refuses_the_corner_before_any_write(self):
        for head in (None, 2):
            for unknown in ("missing", "null"):
                with self.subTest(head=head, unknown=unknown):
                    self.homing(None, head)
                    if unknown == "missing":
                        del self.status["toolhead"]["homed_axes"]
                    view = self.observe()
                    self.assertTrue(view["allowed"])
                    self.assertFalse(view["corner"])   # the page does not offer the move
                    self.assertFalse(view["corner_home"])
                    self.assertEqual(self.corner_command(view), standby.failure("state"))
                    self.assertEqual(self.home_command(view), standby.failure("state"))
                    self.client.gcode.assert_not_called()   # no parking, heaters or light either
                    self.assertEqual(self.command(view), {"ok": True, "failed": []})   # plain Standby still runs
                    self.assertFalse({"G90", standby.CORNER_MOVE, standby.HOME_XY} & set(self.scripts()))
                    self.assertEqual(self.scripts()[-1], "M84")

    def test_every_homing_offer_reaches_the_corner_only_when_homed_or_homing_was_confirmed(self):
        for xy in (True, False, None):
            for head in (None, 2):
                for home in (False, True):
                    with self.subTest(xy=xy, head=head, home=home):
                        self.homing(xy, head)
                        result = self.home_command(self.observe(), home=home)
                        moved = standby.CORNER_MOVE in self.scripts()
                        self.assertEqual(moved, (xy is True and not home) or (xy is False and home))
                        if moved:
                            self.assertTrue(xy is True or home)
                            self.assertEqual(result, {"ok": True, "failed": [], "corner": "moved"})
                            self.assertTrue(standby.at_corner(self.status))
                        elif xy is False:
                            self.assertEqual(result, {"ok": True, "failed": [], "corner": "skipped"})
                        else:   # forged homing on a homed offer, or homing unknown: nothing sent
                            self.assertEqual(result, standby.failure("state"))
                            self.client.gcode.assert_not_called()
                        self.assertEqual(standby.HOME_XY in self.scripts(), xy is False and home and head is None)

    def test_urgent_command_during_homing_or_its_wait_stops_every_later_write(self):
        for at in (standby.HOME_XY, "M400"):
            with self.subTest(at=at):
                self.unhomed()
                view = self.observe()

                def interrupt(script, at=at):
                    if script == at and (at != "M400" or standby.HOME_XY in self.scripts()):
                        self.svc.submit(3, "pause", {}, gen=self.svc.generation)
                        reply(self.pub, 3)

                self.after_command = interrupt
                self.assertEqual(self.home_command(view), standby.failure("state"))
                self.assertEqual(self.scripts()[-1], at)
                self.assertFalse({"G90", standby.CORNER_MOVE, "M84", "M18"} & set(self.scripts()))

    def test_homing_needs_g90_registered(self):
        self.unhomed()
        del self.status["gcode"]["commands"]["G90"]
        self.assertEqual(self.home_command(self.observe()), standby.failure("home"))
        self.assertNotIn(standby.HOME_XY, self.scripts())
        self.assertNotIn("M84", self.scripts())

    def test_light_on_again_before_the_move_stops(self):
        for home in (False, True):
            with self.subTest(home=home):
                if home:
                    self.unhomed()
                else:
                    self.setUp()
                reads = []

                def light_back(objects):
                    status = self.query(objects)
                    if standby.light_off(status) and self.scripts()[-1:] == ["SET_LED LED=cavity_led WHITE=0 SYNC=0"]:
                        reads.append(1)
                        if len(reads) == 1:   # the light step's own read sees it off; it is on again right after
                            self.status["led cavity_led"]["color_data"] = [[0, 0, 0, 1]]
                    return status

                self.client.query.side_effect = light_back
                command = self.home_command if home else self.corner_command
                self.assertEqual(command(self.observe()), standby.failure("light"))
                self.assertFalse({standby.HOME_XY, "G90", standby.CORNER_MOVE, "M84"} & set(self.scripts()))
