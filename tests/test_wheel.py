"""The built wheel: expected files, valid RECORD, metadata, and no dynamic code execution."""

import ast
import base64
import hashlib
import re
import sys
import tempfile
import tomllib
import unittest
import zipfile
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build  # noqa: E402

PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
DIST_INFO = "u1control-%s.dist-info/" % PROJECT["version"]
EXPECTED = {"u1control/%s.py" % n for n in ("__init__", "_assets") + build.MODULES} | {"u1control/app.html", "u1control/app.js", "u1control/app.css"} | {
    "u1control/" + n for n in build.ART} | {
    DIST_INFO + n for n in ("METADATA", "WHEEL", "RECORD", "top_level.txt", "licenses/LICENSE", "licenses/NOTICE.md",
                            "licenses/AriaHidden.txt", "licenses/Clsx.txt", "licenses/FloatingUI.txt", "licenses/Lucide.txt", "licenses/Manrope.txt",
                            "licenses/Ohash.txt", "licenses/RekaUI.txt", "licenses/TailwindCSS.txt", "licenses/TailwindMerge.txt",
                            "licenses/TanStackVirtual.txt", "licenses/Vue.txt", "licenses/VueUse.txt", "licenses/Orca-UI-Foundation.txt")}
# (?<![.\w]): a JS method call such as RegExp .exec( in the embedded page is not Python exec().
FORBIDDEN = re.compile(r"(?<![.\w])exec\(|(?<![.\w])eval\(|__import__|importlib")
DYNAMIC_BUILTINS = {"exec", "eval", "compile", "__import__"}


class WheelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = build.build(out_dir=Path(tempfile.mkdtemp()))
        cls.zip = zipfile.ZipFile(cls.path)
        cls.addClassCleanup(cls.zip.close)

    def read(self, name):
        return self.zip.read(name).decode("utf-8")

    def test_exact_file_list(self):
        self.assertEqual(set(self.zip.namelist()), EXPECTED)
        self.assertEqual(len(self.zip.namelist()), len(EXPECTED))

    def test_record_hashes_and_sizes(self):
        rows = {}
        for line in self.read(DIST_INFO + "RECORD").splitlines():
            name, digest, size = line.rsplit(",", 2)
            rows[name] = (digest, size)
        self.assertEqual(set(rows), EXPECTED)
        self.assertEqual(rows[DIST_INFO + "RECORD"], ("", ""))
        for name in EXPECTED - {DIST_INFO + "RECORD"}:
            data = self.zip.read(name)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            self.assertEqual(rows[name], ("sha256=" + digest, str(len(data))), name)

    def test_metadata_and_wheel_files(self):
        meta = dict(line.split(": ", 1) for line in self.read(DIST_INFO + "METADATA").splitlines() if ": " in line)
        self.assertEqual(meta["Name"], "u1control")
        self.assertEqual(meta["Version"], PROJECT["version"])
        self.assertEqual(meta["Summary"], PROJECT["description"])
        self.assertEqual(meta["Author"], PROJECT["authors"][0]["name"])
        self.assertEqual(meta["License"], PROJECT["license"])
        self.assertNotIn("Requires-Dist", self.read(DIST_INFO + "METADATA"))
        wheel = self.read(DIST_INFO + "WHEEL")
        for line in ("Wheel-Version: 1.0", "Root-Is-Purelib: true", "Tag: py3-none-any"):
            self.assertIn(line, wheel.splitlines())
        self.assertIn("Generator:", wheel)
        self.assertEqual(self.read(DIST_INFO + "top_level.txt").strip(), "u1control")

    def test_licenses_travel_with_the_wheel(self):
        """Our LICENSE and the notices of the bundled Vue, Reka UI, Floating UI, VueUse, TanStack Virtual, aria-hidden, ohash, Tailwind CSS,
        clsx, tailwind-merge, Lucide icons and Manrope font, byte for byte."""
        self.assertEqual(self.zip.read(DIST_INFO + "licenses/LICENSE"), (ROOT / "LICENSE").read_bytes())
        shared = sorted((ROOT / "ui" / "node_modules" / "@orca-plugins" / "ui-foundation" / "licenses").glob("*.txt"))
        self.assertEqual({f.name for f in shared}, {"AriaHidden.txt", "Clsx.txt", "FloatingUI.txt", "Lucide.txt", "Manrope.txt", "Ohash.txt",
                                                   "RekaUI.txt", "TailwindCSS.txt", "TailwindMerge.txt", "TanStackVirtual.txt", "Vue.txt", "VueUse.txt"})
        for f in shared:
            self.assertEqual(self.zip.read(DIST_INFO + "licenses/" + f.name), f.read_bytes())

    def test_the_foundation_licence_travels_with_the_wheel(self):
        """mesh.py, wizard.py, filmatch.py and the page's shared parts are Orca UI Foundation's (MIT): its LICENSE from the
        pinned ui/package.json tag goes in as Orca-UI-Foundation.txt, byte for byte, and LICENSE and NOTICE.md stay."""
        lic = self.zip.read(DIST_INFO + "licenses/Orca-UI-Foundation.txt")
        self.assertEqual(lic, (build.FOUNDATION / "LICENSE").read_bytes())
        self.assertTrue(lic.startswith(b"MIT License") and b"bloodf" in lic and b"Permission is hereby granted" in lic)
        self.assertEqual(self.zip.read(DIST_INFO + "licenses/NOTICE.md"), (ROOT / "NOTICE.md").read_bytes())
        for name in ("mesh.py", "wizard.py", "filmatch.py"):   # the build drops comments: the source names its origin
            self.assertIn("u1control/" + name, self.zip.namelist())
            self.assertIn("of @orca-plugins/ui-foundation", (build.SRC / name).read_text("utf-8").splitlines()[0], name)

    def test_the_build_stops_without_the_foundation_licences(self):
        with tempfile.TemporaryDirectory() as empty:
            (Path(empty) / "licenses").mkdir()
            with mock.patch.object(build, "FOUNDATION", Path(empty)), self.assertRaises(SystemExit) as stop:
                build.build(out_dir=Path(empty) / "dist")
        self.assertIn("ui-foundation licences", str(stop.exception))
        with tempfile.TemporaryDirectory() as partial:   # the page's notices without the foundation's own LICENSE
            (Path(partial) / "licenses").mkdir()
            for f in (build.FOUNDATION / "licenses").glob("*.txt"):
                (Path(partial) / "licenses" / f.name).write_bytes(f.read_bytes())
            with mock.patch.object(build, "FOUNDATION", Path(partial)), self.assertRaises(SystemExit):
                build.build(out_dir=Path(partial) / "dist")

    def test_version_matches_pyproject(self):
        self.assertIn("VERSION = %r" % PROJECT["version"], self.read("u1control/__init__.py"))

    def test_no_dynamic_execution(self):
        for name in (n for n in EXPECTED if n.endswith(".py")):
            text = self.read(name)
            self.assertIsNone(FORBIDDEN.search(text), name)
            for node in ast.walk(ast.parse(text)):   # builtin compile()/exec()/eval() calls; re.compile is fine
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, DYNAMIC_BUILTINS, name)

    def test_every_python_module_under_150_kb(self):
        """Orca Cloud's review rejects files over 150 kB (U1-003): every .py in the wheel and in src stays under it."""
        for name in self.zip.namelist():
            if name.endswith(".py"):
                self.assertLess(len(self.zip.read(name)), build.PY_LIMIT, name)
        for path in build.SRC.glob("*.py"):
            self.assertLess(path.stat().st_size, build.PY_LIMIT, path.name)

    def test_module_list_matches_the_sources(self):
        """A new source module left out of build.MODULES would ship without its relative imports (U1-097)."""
        self.assertEqual(set(build.MODULES), {p.stem for p in build.SRC.glob("*.py")} - {"plugin"})

    def test_build_refuses_a_module_over_150_kb(self):
        with self.assertRaises(SystemExit):
            build.check_py_size("u1control/big.py", b"x" * build.PY_LIMIT)

    def test_reproducible(self):
        again = build.build(out_dir=Path(tempfile.mkdtemp()))
        self.assertEqual(again.read_bytes(), self.path.read_bytes())

    def test_sha256sums(self):
        line = (self.path.parent / "SHA256SUMS").read_text("utf-8").strip()
        self.assertEqual(line, "%s  u1control_any.whl" % hashlib.sha256(self.path.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
