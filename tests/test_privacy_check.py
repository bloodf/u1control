"""scripts/check-privacy.sh catches what it is meant to catch (U1-057), in a throwaway git repository."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-privacy.sh"
LEAKS = (
    "C:" "\\Users\\bob\\AppData",
    '"C:' '\\\\Users\\\\bob"',
    "-----BEGIN " "RSA PRIVATE KEY-----",
    "-----BEGIN " "OPENSSH PRIVATE KEY-----",
    "gh" "p_abcdefghijklmnopqrstuvwxyz0123456789",
    "mac 00:1A:2b:" "3c:4D:5e",
    "mac 00-1a-2b-" "3c-4d-5e",
    "e" "yJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.e" "yJzdWIiOiIxIn0.sig",
)
CLEAN = (
    "https://users.example.com/x C:\\Users\\<name>\\x fe80::1:2:3:4:5:6",
    "sha 3d3c42e5aac5ba805825da76410c181273ba90b1 printer-1 192.0.2.10 <serial>",
    # the PrimeUI licence key the page bundles (U1-090) is allowed
    "q=`e" "yJpZCI6IjRmYWE0NzViLTk3NjMtNDFlMi1iODgzLTJkZTdjMTI4M2QzNCIsInByb2R1Y3QiOiJwcmltZSJ9.x`",
)


class PrivacyCheck(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        (self.repo / "scripts").mkdir()
        shutil.copy(SCRIPT, self.repo / "scripts")
        self.git("init", "-q")
        self.commit("base")

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=self.repo, capture_output=True, text=True, check=True).stdout

    def commit(self, message, **files):
        for name, data in files.items():
            path = self.repo / name
            path.write_bytes(data) if isinstance(data, bytes) else path.write_text(data, "utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def check(self, *args):
        return subprocess.run(["sh", "scripts/check-privacy.sh", *args], cwd=self.repo, capture_output=True, text=True)

    def test_leaks_in_files_fail(self):
        for text in LEAKS:
            with self.subTest(text=text):
                (self.repo / "sample.txt").write_text(text + "\n", "utf-8")
                self.git("add", "-A")
                self.assertEqual(self.check().returncode, 1)

    def test_placeholders_pass(self):
        for text in CLEAN:
            with self.subTest(text=text):
                (self.repo / "sample.txt").write_text(text + "\n", "utf-8")
                self.git("add", "-A")
                self.assertEqual(self.check().returncode, 0, self.check().stderr)

    def test_range_checks_commit_messages_and_lists_binaries(self):
        self.commit("add a picture", **{"pic.png": b"\x89PNG\x00\x01\x02"})
        result = self.check("HEAD~1..HEAD")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pic.png", result.stdout)
        self.commit("found under " + LEAKS[0])
        self.assertEqual(self.check("HEAD~1..HEAD").returncode, 1)
        self.assertEqual(self.check().returncode, 0)  # without a range, messages are not read


if __name__ == "__main__":
    unittest.main()
