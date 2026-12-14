"""Cloud storage boundary, using only the in-memory account and storage servers."""
import os
import sys
import unittest
import urllib.error
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import snapid  # noqa: E402
from test_snapid import Base  # noqa: E402

CREATE = "/api/user/device/upload/create"
CANCEL = "/api/user/device/upload/cancel"
DONE = "/api/user/device/upload/completed"
PUT = "https://storage.example/object?signature=private"


class Storage(Base):
    def setUp(self):
        super().setUp()
        self.file = Path(self.path).with_name("part.gcode")
        self.file.parent.mkdir(exist_ok=True)
        self.file.write_bytes(b"G28\n")

    def prepare(self, target, done=None):
        self.signed_in()
        self.server.on(CREATE, (200, {"code": 200, "data": {"uploadId": "up-1", **target}}))
        self.server.on("/object", (204, b""))
        self.server.on(DONE, (200, {"code": 200, "data": done or {"url": PUT}}))
        self.server.on(CANCEL, (200, {"code": 200}))

    def upload(self, **kwargs):
        return self.account.upload("42", self.file, self.file.name, **kwargs)

    def paths(self):
        return [r["path"] for r in self.server.requests]

    def test_cancel_before_hash_never_opens_file_or_contacts_account(self):
        self.prepare({"url": PUT})
        self.file.unlink()
        with self.assertRaises(snapid.UploadCancelled):
            self.upload(cancelled=lambda: True)
        self.assertEqual(self.paths(), [])

    def test_cancel_during_hash_never_creates_upload(self):
        self.prepare({"url": PUT})
        self.file.write_bytes(b"x" * (3 << 20))
        checks = iter([False, False, True])
        with self.assertRaises(snapid.UploadCancelled):
            self.upload(cancelled=lambda: next(checks, True))
        self.assertEqual(self.paths(), [])

    def test_bad_targets_cancel_without_sending_file(self):
        for target in ({"url": "http://storage.example/object"}, {"url": "https:///object"},
                       {"url": "https://user@storage.example/object"}, {"url": "https://[bad/object"},
                       {"url": "https://storage.example:bad/object"}, {"url": PUT, "method": "DELETE"},
                       {"url": PUT, "uploadParts": [{"partNumber": 1, "url": PUT}]}):
            with self.subTest(target=target):
                self.prepare(target)
                with self.assertRaises(snapid.CloudError) as error:
                    self.upload()
                self.assertNotIn("private", str(error.exception))
                self.assertEqual(self.paths(), [CREATE, CANCEL])
                self.assertEqual(self.server.json(-1), {"uploadId": "up-1"})

    def test_storage_transport_error_does_not_expose_signed_url(self):
        self.prepare({"url": PUT})

        def opening(req, timeout):
            if req.full_url == PUT:
                raise urllib.error.URLError("failed to send " + PUT)
            return self.server.open(req, timeout)

        self.account._open = opening
        with self.assertRaises(snapid.Unreachable) as error:
            self.upload()
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.paths(), [CREATE, CANCEL])

    def test_missing_source_after_create_cancels_reservation(self):
        self.prepare({"url": PUT})
        api = self.account.api

        def removing(*args, **kwargs):
            result = api(*args, **kwargs)
            if args[1].endswith("/create"):
                self.file.unlink()
            return result

        self.account.api = removing
        with self.assertRaises(FileNotFoundError):
            self.upload()
        self.assertEqual(self.paths(), [CREATE, CANCEL])

    def test_bad_completion_never_reaches_printer_and_cancels_reservation(self):
        for answer in ({"url": None}, {"url": "http://files.example/object"}, {"url": "https:///object"},
                       {"filePath": "//files.example/object"}, {"filePath": "http://files.example/object"}):
            with self.subTest(answer=answer):
                self.prepare({"url": PUT}, answer)
                with self.assertRaises(snapid.CloudError):
                    self.upload()
                self.assertEqual(self.paths(), [CREATE, "/object", DONE, CANCEL])

    def test_sign_in_change_stops_at_each_boundary_without_cross_account_cleanup(self):
        for phase in ("hash", CREATE, "/object", DONE):
            with self.subTest(phase=phase):
                self.prepare({"url": PUT})
                other = self.make()
                switched = False

                def switch():
                    nonlocal switched
                    if not switched:
                        other._save({**other._data, "since": other.since + 1, "access_token": "new"})
                        switched = True

                def opening(req, timeout):
                    answer = self.server.open(req, timeout)
                    if self.paths()[-1] == phase:
                        switch()
                    return answer

                def cancelled():
                    if phase == "hash":
                        switch()
                    return False

                self.account._open = opening
                with self.assertRaises(snapid.SignedOut):
                    self.upload(cancelled=cancelled)
                self.assertEqual(self.paths(), [CREATE, "/object", DONE][:("hash", CREATE, "/object", DONE).index(phase)])

    def test_refused_completion_does_not_retry_under_new_sign_in(self):
        self.prepare({"url": PUT})
        other = self.make()

        def opening(req, timeout):
            answer = self.server.open(req, timeout)
            if self.paths()[-1] == DONE:
                other._save({**other._data, "since": other.since + 1, "access_token": "new"})
                answer.status = 401
            return answer

        self.account._open = opening
        with self.assertRaises(snapid.SignedOut):
            self.upload()
        self.assertEqual(self.paths(), [CREATE, "/object", DONE])
        self.assertTrue(other.signed_in)

    def test_refresh_during_put_can_finish_the_same_session(self):
        self.prepare({"url": PUT})
        other = self.make()
        self.upload(progress=lambda *_: other._save({**other._data, "access_token": "renewed"}))
        self.assertEqual(self.paths(), [CREATE, "/object", DONE])
        self.assertEqual(self.server.requests[-1]["headers"]["authorization"], "Bearer renewed")

    def test_file_path_and_signed_url_preserved(self):
        for value in ("/bucket/object", "bucket/object", PUT):
            with self.subTest(value=value):
                self.prepare({"url": PUT, "method": "put"}, {"filePath": value})
                self.assertEqual(self.upload(), value)
                self.assertEqual(self.paths(), [CREATE, "/object", DONE])
                self.assertEqual(self.server.requests[1]["url"], PUT)
                self.assertEqual(self.server.json(-1), {**self.server.json(0), "uploadId": "up-1"})


if __name__ == "__main__":
    unittest.main()
