"""LAN uploads use the requested name only after Moonraker confirms it. No sockets."""
import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "u1control"))

import agent  # noqa: E402
import fakes  # noqa: E402
import multiace_preflight  # noqa: E402
from moonraker import Moonraker, PrinterError, UploadCancelled, UploadUnconfirmed  # noqa: E402


NAME = "Peça 1.gcode"
GOOD = {"item": {"root": "gcodes", "path": NAME}}
STATUS = {"print_stats": {"state": "standby"}, "print_task_config": {"filament_type": ["PLA"]}}


class LanUploadReceipt(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "part.gcode")
        self.work = os.path.join(folder.name, "jobs")
        Path(self.path).write_bytes(b"T0\n; printer_model = Snapmaker U1\n; filament_type = PLA\n")

    def client(self, answer):
        client = Moonraker("printer.invalid")
        client.base = client.candidates[0]
        task = dict(STATUS["print_task_config"])
        client.query = mock.Mock(return_value={**STATUS, "print_task_config": task})
        client.gcode = mock.Mock(side_effect=lambda script: fakes.apply_print_script(task, script))
        client.print_start = mock.Mock()

        def raw(method, path, body, headers, timeout):
            self.assertEqual((method, path), ("POST", "/server/files/upload"))
            self.wire = b"".join(body)
            self.assertEqual(len(self.wire), int(headers["Content-Length"]))
            return (answer if isinstance(answer, bytes) else json.dumps(answer).encode()), {}

        client.raw = mock.Mock(side_effect=raw)
        return client

    def job(self, client, **kw):
        return agent.run_job(client, self.path, NAME, 1, "[0]", {}, lambda view: {}, {}, "dev", self.work, **kw)

    def test_other_path_cannot_start_an_older_file(self):
        client = self.client({"result": {"item": {"root": "gcodes", "path": "renamed.gcode"}}})
        with self.assertRaises(PrinterError):
            self.job(client)
        client.raw.assert_called_once()
        client.gcode.assert_not_called()
        client.print_start.assert_not_called()
        self.assertEqual(os.listdir(self.work), [])

    def test_confirmed_print_starts_once(self):
        client = self.client({"result": {**GOOD, "action": "create_file"}})
        self.assertEqual(self.job(client)["filename"], NAME)
        client.raw.assert_called_once()
        client.gcode.assert_called_once()
        client.print_start.assert_called_once_with(NAME)

    def test_send_does_not_report_an_unconfirmed_upload(self):
        for answer in (b"", b"\xff", b"<html>ok</html>", b'{"result":', None, [], {}, {"result": "ok"},
                       {"result": {"state": "ready"}}, {"item": {"path": NAME}},
                       {"item": {"root": "config", "path": NAME}}, {"item": {"root": "gcodes", "path": None}},
                       {"item": {"root": "gcodes", "path": "other/" + NAME}}):
            with self.subTest(answer=answer):
                client = self.client(answer)
                with self.assertRaises(PrinterError):
                    agent.send_job(client, self.path, NAME, 1, {}, "dev", self.work)
                client.raw.assert_called_once()
                self.assertEqual(os.listdir(self.work), [])

    def test_error_or_contradiction_cannot_be_masked_by_a_valid_item(self):
        error = {"message": "untrusted detail"}
        bad = {"root": "gcodes", "path": "other.gcode"}
        for answer in ({"error": error}, {**GOOD, "error": error}, {"result": GOOD, "error": error},
                       {"result": {**GOOD, "error": error}}, {"item": {**GOOD["item"], "error": error}},
                       {"item": bad, "result": GOOD}, {**GOOD, "action": "delete_file"},
                       {"result": {**GOOD, "print_started": True}}, {**GOOD, "print_queued": True},
                       b'{"item":{},"item":' + json.dumps(GOOD["item"]).encode() + b'}',
                       b'{"x":NaN,"result":' + json.dumps(GOOD).encode() + b'}'):
            with self.subTest(answer=answer):
                client = self.client(answer)
                with self.assertRaises(PrinterError) as caught:
                    self.job(client)
                self.assertNotIn("untrusted detail", str(caught.exception))
                client.raw.assert_called_once()
                client.gcode.assert_not_called()
                client.print_start.assert_not_called()

    def test_reported_size_and_start_flags_must_agree_with_upload_only(self):
        for answer in ({"item": {**GOOD["item"], "size": 0}}, {"item": {**GOOD["item"], "size": True}},
                       {**GOOD, "print_started": []}, {**GOOD, "print_queued": None},
                       {"item": {**GOOD["item"], "path": "//" + NAME}}):
            with self.subTest(answer=answer):
                client = self.client(answer)
                with self.assertRaisesRegex(UploadUnconfirmed, "file may have arrived"):
                    client.upload(self.path, NAME)
                client.raw.assert_called_once()
                client.print_start.assert_not_called()

    def test_direct_and_nested_receipts_are_returned_intact_for_multiace(self):
        modified = {"root": "gcodes", "path": "/" + NAME, "size": os.path.getsize(self.path), "permissions": "rw"}
        for answer in (GOOD, {"result": {**GOOD, "action": "create_file"}},
                       {"item": {"root": "gcodes", "path": "/" + NAME}, "print_started": False},
                       {"result": {"item": modified, "action": "modify_file", "print_queued": False}}):
            with self.subTest(answer=answer):
                client = self.client(answer)
                seen = []
                result = client.upload(self.path, NAME, progress=lambda n, size: seen.append((n, size)))
                self.assertEqual(result, answer)
                multiace_preflight.uploaded_as(result, NAME)
                self.assertIn(('filename="%s"' % NAME).encode(), self.wire)
                size = os.path.getsize(self.path)
                self.assertEqual(seen, [(size, size)])
                client.raw.assert_called_once()

    def test_identity_is_the_filename_actually_sent(self):
        quoted = "a b__c.gcode"
        answer = {"item": {"root": "gcodes", "path": quoted}}
        self.assertEqual(self.client(answer).upload(self.path, 'a\r\nb"\\c.gcode'), answer)
        self.assertIn(('filename="%s"' % quoted).encode(), self.wire)

    def test_cancel_before_and_during_stream(self):
        for midstream in (False, True):
            client = self.client(GOOD)
            cancelled = mock.Mock(side_effect=[not midstream, True])
            with self.assertRaises(UploadCancelled):
                self.job(client, cancelled=cancelled)
            self.assertEqual(client.raw.call_count, int(midstream))
            client.print_start.assert_not_called()
            client.gcode.assert_not_called()

    def test_lost_reply_after_body_is_uncertain_and_is_not_replayed(self):
        for error in (http.client.RemoteDisconnected(), http.client.IncompleteRead(b"{"),
                      TimeoutError(), ConnectionResetError()):
            with self.subTest(error=error):
                def opened(req, timeout):
                    self.assertEqual(len(b"".join(req.data)), int(req.get_header("Content-length")))
                    raise error
                opener = mock.Mock()
                opener.open.side_effect = opened
                client = Moonraker("printer.invalid", opener=opener)
                client.base = client.candidates[0]
                with self.assertRaises(PrinterError) as caught:
                    client.upload(self.path, NAME)
                self.assertIsInstance(caught.exception, UploadUnconfirmed)
                self.assertIn("do not resend", str(caught.exception))
                self.assertNotIn("upload failed", str(caught.exception))
                self.assertNotIn("again", str(caught.exception))
                opener.open.assert_called_once()

    def test_a_short_read_is_not_a_receipt_even_if_the_prefix_parses(self):
        client = self.client(GOOD)
        data = json.dumps(GOOD).encode()
        client.raw.side_effect = None
        client.raw.return_value = data, {"Content-Length": str(len(data) + 1)}
        with self.assertRaises(PrinterError):
            client.upload(self.path, NAME)
        client.raw.assert_called_once()


if __name__ == "__main__":
    unittest.main()
