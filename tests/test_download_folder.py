"""Local download directory creation does not ask to recreate an existing directory."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "u1control"))

import files  # noqa: E402


class DownloadFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.folder = self.home / "Downloads" / "u1control"
        patcher = mock.patch.object(files.os.path, "expanduser", return_value=str(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_existing_directory_does_not_request_mkdir(self):
        self.folder.mkdir(parents=True)
        with mock.patch.object(files.os, "makedirs", side_effect=PermissionError("mkdir denied")) as mkdir:
            self.assertEqual(files.download_folder(), str(self.folder))
        mkdir.assert_not_called()

    def test_missing_directory_is_created_at_the_designated_path(self):
        original = os.makedirs
        with mock.patch.object(files.os, "makedirs", wraps=original) as mkdir:
            self.assertEqual(files.download_folder(), str(self.folder))
        self.assertTrue(self.folder.is_dir())
        mkdir.assert_any_call(str(self.folder), exist_ok=True)

    def test_existing_file_is_not_accepted_or_changed(self):
        self.folder.parent.mkdir(parents=True)
        self.folder.write_text("preserve", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            files.download_folder()
        self.assertEqual(self.folder.read_text(encoding="utf-8"), "preserve")

    def test_directory_created_between_check_and_mkdir_is_accepted(self):
        self.folder.mkdir(parents=True)
        # Only the first check is stale; makedirs must retain its real race handling.
        original = os.path.isdir
        calls = iter([False])
        def isdir(path):
            try:
                return next(calls)
            except StopIteration:
                return original(path)
        with mock.patch.object(files.os.path, "isdir", side_effect=isdir):
            self.assertEqual(files.download_folder(), str(self.folder))

    def test_file_created_between_check_and_mkdir_is_refused(self):
        self.folder.parent.mkdir(parents=True)
        original = os.makedirs
        def mkdir(path, **kwargs):
            self.folder.write_text("preserve", encoding="utf-8")
            return original(path, **kwargs)
        with mock.patch.object(files.os, "makedirs", side_effect=mkdir):
            with self.assertRaises(FileExistsError):
                files.download_folder()
        self.assertEqual(self.folder.read_text(encoding="utf-8"), "preserve")

    def test_denied_creation_is_not_swallowed(self):
        with mock.patch.object(files.os, "makedirs", side_effect=PermissionError("mkdir denied")):
            with self.assertRaisesRegex(PermissionError, "mkdir denied"):
                files.download_folder()

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_existing_directory_symlink_keeps_previous_behavior(self):
        target = self.home / "saved"
        target.mkdir()
        self.folder.parent.mkdir(parents=True)
        try:
            self.folder.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with mock.patch.object(files.os, "makedirs", side_effect=AssertionError("unneeded mkdir")):
            self.assertEqual(files.download_folder(), str(self.folder))
        self.assertTrue(self.folder.is_symlink())


if __name__ == "__main__":
    unittest.main()
