"""An OrcaSlicer job can check a Cloud printer, then send using the same shared address."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_snapcloud


class CheckedPrinter(test_snapcloud.PluginBase):
    def setUp(self):
        super().setUp()
        self.store.update({"snapmaker_cloud": True, "print_dialog": False})
        self.agent = self.ns["U1Agent"]()
        self.agent._work_dir = lambda: "unused"
        self.address = self.ns["snapcloud"].HOST
        self.agent.host = self.address
        self.choose("A")
        self.ns["cloud_client"] = lambda cfg: self.agent.client
        self.outputs = []

        def intercept(name):
            replacement = patch.object(self.ns["agent"], name, side_effect=self.ns["agent"].Cancelled)
            self.addCleanup(replacement.stop)
            return replacement.start()

        self.upload = intercept("send_job")
        self.print_job = intercept("run_job")

    def choose(self, serial):
        link = SimpleNamespace(sn=serial, account=SimpleNamespace(origins=([], [])))
        self.agent.client = SimpleNamespace(link=link, remote=True, info=Mock())
        return self.agent.client

    def params(self, check=False, address=None):
        address = self.address if address is None else address
        return SimpleNamespace(dev_id=address, dev_ip=address, project_name="verify_job" if check else "part",
                               filename="probe.3mf" if check else "part.3mf")

    def verify(self, address=None, cancel=None):
        return self.agent.start_send_gcode_to_sdcard(self.params(True, address), None, cancel, None)

    def update(self, *args):
        self.outputs.append(args)

    def send(self, address=None):
        return self.agent.start_send_gcode_to_sdcard(self.params(address=address), self.update, None, None)

    def start(self, cancel=None):
        return self.agent.start_local_print(self.params(), self.update, cancel)

    def assert_refused(self, result, error):
        self.upload.assert_not_called()
        self.print_job.assert_not_called()
        self.assertEqual(result, self.ns[error])
        self.assertIn(self.ns["tr"](self.ns["CLOUD_MOVED"]), self.outputs[-1][-1])

    def test_send_refuses_another_serial_on_the_same_address(self):
        first = self.agent.client
        self.assertEqual(self.verify(), self.ns["OK"])
        first.info.assert_called_once_with()
        self.choose("B")
        self.assert_refused(self.send(), "ERR_SG_UPLOAD")

    def test_print_refuses_another_serial_after_reconnection(self):
        self.assertEqual(self.verify(), self.ns["OK"])
        self.choose("B")
        self.assert_refused(self.start(), "ERR_LP_PUBLISH")

    def test_setup_is_not_confirmation_for_another_cloud_machine(self):
        self.store.update({"print_dialog": True})
        self.assertEqual(self.verify(), self.ns["OK"])
        self.choose("B")
        self.assert_refused(self.start(), "ERR_LP_PUBLISH")

    def test_implicit_address_still_identifies_the_checked_machine(self):
        self.assertEqual(self.verify(""), self.ns["OK"])
        self.choose("B")
        self.assert_refused(self.send(""), "ERR_SG_UPLOAD")

    def test_reconnecting_the_same_printer_can_continue(self):
        self.assertEqual(self.verify(), self.ns["OK"])
        current = self.choose("A")
        self.assertEqual(self.send(), self.ns["ERR_CANCELED"])
        self.upload.assert_called_once()
        self.assertIs(self.upload.call_args.args[0], current)

    def test_a_new_verification_supersedes_the_earlier_check(self):
        self.assertEqual(self.verify(), self.ns["OK"])
        current = self.choose("B")
        self.assertEqual(self.verify(), self.ns["OK"])
        current.info.assert_called_once_with()
        self.assertEqual(self.start(), self.ns["ERR_CANCELED"])
        self.print_job.assert_called_once()
        self.assertIs(self.print_job.call_args.args[0], current)

    def test_pre_cancelled_verification_does_not_read_a_printer(self):
        self.assertEqual(self.verify(cancel=lambda: True), self.ns["ERR_CANCELED"])
        self.agent.client.info.assert_not_called()
        current = self.choose("B")
        self.assertEqual(self.send(), self.ns["ERR_CANCELED"])
        self.assertIs(self.upload.call_args.args[0], current)

    def test_cancellation_during_verification_leaves_no_check(self):
        info = self.agent.client.info
        self.assertEqual(self.verify(cancel=lambda: info.called), self.ns["ERR_CANCELED"])
        info.assert_called_once_with()
        current = self.choose("B")
        self.assertEqual(self.start(), self.ns["ERR_CANCELED"])
        self.assertIs(self.print_job.call_args.args[0], current)

    def test_cancellation_consumes_the_check(self):
        self.assertEqual(self.verify(), self.ns["OK"])
        current = self.choose("B")
        self.assertEqual(self.start(lambda: True), self.ns["ERR_CANCELED"])
        self.print_job.assert_not_called()
        self.assertEqual(self.send(), self.ns["ERR_CANCELED"])
        self.assertIs(self.upload.call_args.args[0], current)

    def test_verification_on_another_worker_cannot_redirect_this_job(self):
        with ThreadPoolExecutor(max_workers=1) as worker:
            self.assertEqual(self.verify(), self.ns["OK"])
            current = self.choose("B")
            self.assertEqual(worker.submit(self.verify).result(3), self.ns["OK"])
            self.assert_refused(self.send(), "ERR_SG_UPLOAD")
            self.assertEqual(worker.submit(self.send).result(3), self.ns["ERR_CANCELED"])
        self.upload.assert_called_once()
        self.assertIs(self.upload.call_args.args[0], current)

    def local(self, active="192.0.2.11"):
        self.address = self.agent.host = "192.0.2.11"
        self.agent.base = "http://" + self.address
        self.agent.client = None
        printers = [{"host": self.address, "name": "One", "api_key": ""},
                    {"host": "192.0.2.22", "name": "Two", "api_key": ""}]
        self.store.update({"snapmaker_cloud": False, "printers": printers, "active_printer": active})
        info = patch.object(self.ns["Moonraker"], "info", return_value={})
        self.addCleanup(info.stop)
        return info.start()

    def test_print_cannot_silently_switch_the_saved_lan_target(self):
        self.local()
        self.assertEqual(self.verify(), self.ns["OK"])
        self.store.update({"active_printer": "192.0.2.22"})
        self.assertEqual(self.start(), self.ns["ERR_LP_PUBLISH"])
        self.print_job.assert_not_called()
        self.upload.assert_not_called()

    def test_send_keeps_the_named_lan_printer_when_the_saved_print_pick_changes(self):
        self.local()
        self.assertEqual(self.verify(), self.ns["OK"])
        self.store.update({"active_printer": "192.0.2.22"})
        self.assertEqual(self.send(), self.ns["ERR_CANCELED"])
        self.assertEqual(self.upload.call_args.args[0].hostname, self.address)

    def test_stable_saved_print_pick_and_named_send_are_distinct(self):
        self.local("192.0.2.22")
        self.assertEqual(self.verify(), self.ns["OK"])
        self.assertEqual(self.start(), self.ns["ERR_CANCELED"])
        self.assertEqual(self.print_job.call_args.args[0].hostname, "192.0.2.22")
        self.assertEqual(self.verify(), self.ns["OK"])
        self.assertEqual(self.send(), self.ns["ERR_CANCELED"])
        self.assertEqual(self.upload.call_args.args[0].hostname, self.address)

    def test_same_proxy_cannot_redirect_a_checked_send_to_another_path(self):
        self.local()
        self.agent.base += "/a"
        self.assertEqual(self.verify(), self.ns["OK"])
        self.agent.base = "http://" + self.address + "/b"
        self.assertEqual(self.send(), self.ns["ERR_SG_UPLOAD"])
        self.upload.assert_not_called()

    def test_explicit_multi_device_path_survives_the_saved_lan_pick(self):
        self.local("192.0.2.22")
        self.agent.base += "/a"
        self.address = "http://" + self.address + "/b"
        self.assertEqual(self.verify(), self.ns["OK"])
        self.assertEqual(self.start(), self.ns["ERR_CANCELED"])
        self.assertEqual(self.print_job.call_args.args[0].candidates, [self.address])
