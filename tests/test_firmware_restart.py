"""Emergency stop leaves Klipper shut down: the status says so, Cancel is refused, Restart firmware brings it back."""

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import cloudlink  # noqa: E402
import service as service_mod  # noqa: E402
import snapcloud  # noqa: E402
import u1  # noqa: E402
import usage  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Target  # noqa: E402
from test_corrections import mem_service, reply  # noqa: E402

SHUTDOWN = {"print_stats": {"state": "printing", "filename": "part.gcode", "message": ""},
            "virtual_sdcard": {"pl_env_valid": True},
            "webhooks": {"state": "shutdown", "state_message": "Shutdown due to webhooks request"}}


class SummarizeTests(unittest.TestCase):
    def test_shutdown_overrides_a_stale_print_state(self):
        view = u1.summarize(SHUTDOWN)
        self.assertEqual(view["state"], "shutdown")
        self.assertIs(view["halted"], True)
        self.assertEqual(view["message"], "Shutdown due to webhooks request")
        self.assertIs(view["power_loss"], False)
        self.assertFalse(u1.is_busy(view["state"]))

    def test_error_overrides_too(self):
        view = u1.summarize({"print_stats": {"state": "paused", "message": "old"},
                             "webhooks": {"state": " Error ", "state_message": "MCU 'mcu' shutdown"}})
        self.assertEqual((view["state"], view["message"]), ("error", "MCU 'mcu' shutdown"))
        self.assertIs(view["halted"], True)   # the page treats it as shut down, not as an ended print

    def test_ready_keeps_the_print_state(self):
        view = u1.summarize({"print_stats": {"state": "printing", "message": ""},
                             "webhooks": {"state": "ready", "state_message": "Printer is ready"}})
        self.assertEqual((view["state"], view["message"]), ("printing", "Printer is ready"))
        self.assertIs(view["halted"], False)
        self.assertEqual(u1.summarize({"webhooks": {"state": "startup"}})["state"], "startup")
        self.assertIs(u1.summarize({"print_stats": {"state": "error", "message": "x"}})["halted"], False)   # a failed print


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.svc, self.pub = mem_service(self)
        self.svc.set_target(Target("192.0.2.40"))
        self.client = self.svc.client
        self.client.firmware_restart = mock.Mock(return_value="ok")

    def test_firmware_restart_is_urgent(self):
        self.assertIn("firmware_restart", service_mod.URGENT)

    def test_restart_after_emergency_stop(self):
        self.client.status = SHUTDOWN
        self.svc.submit(1, "firmware_restart", {})
        self.assertEqual(reply(self.pub, 1)["result"], "ok")
        self.client.firmware_restart.assert_called_once_with()

    def test_refused_while_printing(self):
        self.client.status = {"print_stats": {"state": "printing", "filename": "part.gcode"},
                              "webhooks": {"state": "ready"}}
        self.svc.submit(2, "firmware_restart", {})
        self.assertIn("printing", reply(self.pub, 2)["error"])
        self.client.firmware_restart.assert_not_called()

    def test_cancel_refused_when_klipper_is_shut_down(self):
        self.client.cancel = mock.Mock(return_value="sent")
        self.client.status = {"print_stats": {"state": "printing", "filename": "part.gcode",
                                              "total_duration": 10, "print_duration": 8}}
        self.svc._push_status()
        job = {"filename": "part.gcode", "job_id": self.svc.last_view["job_id"]}
        self.client.status = {**self.client.status, "webhooks": {"state": "shutdown"}}   # before the next status
        self.svc.submit(3, "cancel", {"job": job}, gen=self.svc.generation)
        self.assertEqual(reply(self.pub, 3)["error"], service_mod.SHUT_DOWN)
        self.client.cancel.assert_not_called()

    def test_cancel_still_works_without_webhooks(self):
        self.client.cancel = mock.Mock(return_value="sent")
        self.client.status = {"print_stats": {"state": "printing", "filename": "part.gcode",
                                              "total_duration": 10, "print_duration": 8}}
        self.svc._push_status()
        job = {"filename": "part.gcode", "job_id": self.svc.last_view["job_id"]}
        self.svc.submit(4, "cancel", {"job": job}, gen=self.svc.generation)
        self.assertEqual(reply(self.pub, 4)["result"], "sent")


class ClientTests(unittest.TestCase):
    def moonraker(self, error=None):
        client = Moonraker("192.0.2.41", timeout=2)
        client.request = mock.Mock(side_effect=error, return_value="ok")
        client.ws_call = mock.Mock(return_value="ws")
        return client

    def test_moonraker_posts_firmware_restart(self):
        client = self.moonraker()
        self.assertEqual(client.firmware_restart(), "ok")
        self.assertEqual(client.request.call_args.args, ("POST", "/printer/firmware_restart"))
        client.ws_call.assert_not_called()

    def test_moonraker_falls_back_to_the_websocket(self):
        for status, reach in ((404, None), (405, None), (None, "wrong")):
            with self.subTest(status=status, reach=reach):
                err = PrinterError("no route")
                err.status, err.reach = status, reach
                client = self.moonraker(err)
                self.assertEqual(client.firmware_restart(), "ws")
                client.ws_call.assert_called_once_with("printer.firmware_restart", timeout=15)

    def test_moonraker_other_errors_are_raised(self):
        err = PrinterError("printer said: boom")
        err.status = 500
        client = self.moonraker(err)
        with self.assertRaises(PrinterError):
            client.firmware_restart()
        client.ws_call.assert_not_called()

    def test_cloud_sends_the_moonraker_method(self):
        calls = []
        link = types.SimpleNamespace(sn="SN1", call=lambda method, params, timeout: calls.append(method) or "ok")
        self.assertEqual(cloudlink.Cloud(link, "42", "Workshop").firmware_restart(), "ok")
        self.assertEqual(calls, ["printer.firmware_restart"])

    def test_snapmaker_orca_connection_refuses(self):
        with tempfile.TemporaryDirectory() as data:
            with self.assertRaises(snapcloud.ReadOnly):
                snapcloud.Gateway(data_dirs=[data]).firmware_restart()


class LedgerTests(unittest.TestCase):
    def test_shutdown_ends_an_armed_job_as_failed(self):
        ledger = usage.Ledger()
        job = usage.Job("h", "", "part.gcode", {0: 5.0})
        ledger.add(job)
        ledger.observe("h", "printing", "part.gcode")
        self.assertEqual(ledger.observe("h", "shutdown", "part.gcode"), [(job, "failed")])


if __name__ == "__main__":
    unittest.main()
