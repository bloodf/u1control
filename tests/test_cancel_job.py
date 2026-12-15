"""Cancel belongs to the job in the question, even after a quick reprint."""
import unittest
from unittest.mock import Mock, patch

from test_corrections import PrinterError, Target, mem_service, reply
from test_fleet import FakeClient, fleet

HOST = "192.0.2.91"
FILE = "batch/a.gcode"


def sample(**changes):
    return {"print_stats": dict({"filename": FILE, "state": "printing",
                                 "total_duration": 180, "print_duration": 150}, **changes)}


def shown(view):
    return {"filename": view["filename"], "job_id": view["job_id"]}


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.svc, self.pub = mem_service(self)
        self.svc.set_target(Target(HOST))
        self.client = self.svc.client
        self.client.cancel = Mock(return_value="sent")
        self.job = self.observe()

    def observe(self, **changes):
        self.client.status = sample(**changes)
        self.svc._push_status()
        return shown(self.svc.last_view)

    def test_submit_binds_job_and_generation(self):
        gen = self.svc.generation
        for i, args in enumerate(({}, {"job": {}}, {"job": {"filename": FILE}},
                                  {"job": {**self.job, "filename": "other.gcode"}})):
            self.svc.submit(i, "cancel", args, gen=gen)
            self.assertIn("error", reply(self.pub, i))
        self.svc.submit(5, "cancel", {"job": self.job})
        self.assertIn("error", reply(self.pub, 5))
        self.client.cancel.assert_not_called()
        self.assertEqual(self.observe(state="paused", total_duration=185), self.job)
        self.svc.submit(6, "cancel", {"job": self.job}, gen=gen)
        self.assertEqual(reply(self.pub, 6)["result"], "sent")
        self.client.cancel.assert_called_once_with()

    def test_submit_freezes_nested_binding_before_dispatch(self):
        args = {"job": dict(self.job)}
        with patch("service.threading.Thread") as thread:
            self.svc.submit(7, "cancel", args, gen=self.svc.generation)
        args["job"].update(self.observe(total_duration=5))
        call = thread.call_args.kwargs
        call["target"](*call["args"])
        self.assertIn("error", reply(self.pub, 7))
        self.client.cancel.assert_not_called()

    def test_intermediate_observation_invalidates_even_an_identical_reprint(self):
        for change in ({"state": "standby"}, {"state": "complete"}, {"state": "error"},
                       {"filename": "other/a.gcode"}, {"total_duration": 185}, {"print_duration": 152}):
            with self.subTest(change=change):
                old = self.observe()
                self.observe(**change)
                self.assertNotEqual(self.observe(), old)
                with self.assertRaises(PrinterError):
                    self.svc.cmd_cancel(old)
        self.client.cancel.assert_not_called()

    def test_live_change_between_confirmation_and_dispatch(self):
        for change in ({"filename": FILE + " "}, {"state": "cancelled"}, {"print_duration": 1},
                       {"total_duration": 170}, {"total_duration": True}, {"print_duration": float("nan")},
                       {"print_duration": None}, {"filename": ""}):
            with self.subTest(change=change):
                job = self.observe()
                self.client.status = sample(**change)
                with self.assertRaises(PrinterError):
                    self.svc.cmd_cancel(job)
                self.client.status = sample()
                with self.assertRaises(PrinterError):
                    self.svc.cmd_cancel(job)
        self.client.cancel.assert_not_called()

    def test_concurrent_confirmation_is_consumed_once(self):
        def race(_objects):
            self.client.query = lambda _: sample()
            self.svc.cmd_cancel(self.job)
            return sample()
        self.client.query = race
        with self.assertRaises(PrinterError):
            self.svc.cmd_cancel(self.job)
        self.client.cancel.assert_called_once_with()

    def test_target_switch_during_last_check(self):
        def switch(_objects):
            self.svc.set_target(Target("192.0.2.92"))
            return sample()
        self.client.query = switch
        with self.assertRaises(PrinterError):
            self.svc.cmd_cancel(self.job)
        self.client.cancel.assert_not_called()

    def test_disconnect_requires_new_confirmation(self):
        self.svc._status_failed(self.svc.generation)
        new = self.observe()
        self.assertNotEqual(self.job, new)
        with self.assertRaises(PrinterError):
            self.svc.cmd_cancel(self.job)
        self.svc.cmd_cancel(new)
        self.client.cancel.assert_called_once_with()


class Fleet(unittest.TestCase):
    def setUp(self):
        self.printers = [{"host": HOST}]
        self.client = FakeClient(HOST, "", status=sample())
        fleet.summary([], "")
        self.addCleanup(fleet.summary, [], "")
        self.job = self.observe()

    def observe(self, **changes):
        self.client.status = sample(**changes)
        return shown(fleet.summary(self.printers, "", factory=lambda *_: self.client)[0])

    def act(self, job):
        return fleet.act(self.printers, HOST, "cancel", job=job)

    def test_recheck_before_sending(self):
        self.client.status = sample(filename="second.gcode")
        for wrong in (None, {}, self.job):
            with self.assertRaises(PrinterError):
                self.act(wrong)
        self.assertNotIn("cancel", self.client.calls)
        self.act(self.observe(filename="second.gcode"))
        self.assertEqual(self.client.calls.count("cancel"), 1)

    def test_reprint_without_a_filename_change(self):
        self.observe(state="complete")
        self.assertNotEqual(self.observe(), self.job)
        with self.assertRaises(PrinterError):
            self.act(self.job)
        previous = self.observe(total_duration=189)
        new = self.observe(total_duration=181)
        self.assertNotEqual(previous, new)
        with self.assertRaises(PrinterError):
            self.act(previous)
        self.assertEqual(self.observe(state="paused", total_duration=190), new)
        self.act(new)
        self.assertEqual(self.client.calls.count("cancel"), 1)

    def test_missing_counters_and_offline(self):
        job = self.observe(total_duration=None, print_duration=None)
        self.assertEqual(self.observe(total_duration=None, print_duration=None), job)
        self.act(job)
        self.client.down = True
        fleet.summary(self.printers, "")
        self.client.down = False
        self.assertNotEqual(self.observe(total_duration=None, print_duration=None), job)
        with self.assertRaises(PrinterError):
            self.act(job)
        self.assertEqual(self.client.calls.count("cancel"), 1)
