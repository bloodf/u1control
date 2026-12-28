"""Behaviour of the compiled U1 Control page (Vue 3 + ui-foundation 6, ui/ -> src/u1control/ui/app.html): its real
production build runs in an owned headless Chrome under a host-like CSP, with a scripted OrcaSlicer bridge
(ui/tests/page/run.mjs). Replaces the former fake-DOM harness; every scenario of it was ported first.
Needs Node.js (`node` on PATH or NODE=...) and Chrome/Chromium (found automatically or CHROME=...)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import build  # noqa: E402
import extended  # noqa: E402
import fakes  # noqa: E402
import u1  # noqa: E402

NODE = os.environ.get("NODE") or shutil.which("node")
RUNNER = os.path.join(ROOT, "ui", "tests", "page", "run.mjs")
# Time for the whole page run, per scenario: it grows with the scenarios instead of a fixed total they outgrow. One
# scenario takes about 1.1 s on the Linux runner and 2.7 s on the macOS one (WORKERS=1); each keeps its own limits
# inside the page (until()'s 4 s, PAGE_STALL_MS).
SECONDS_PER_SCENARIO = 4


UNIT = os.path.join(ROOT, "ui", "tests", "unit")


class PageLogic(unittest.TestCase):
    def test_unit_tests_of_the_page_rules(self):
        """node --test of ui/tests/unit (temperature parsing, setup warnings, tracker timeout/no-retry, locale)."""
        if not NODE:
            self.fail("Node.js is needed: put node on PATH or set NODE")
        files = sorted(os.path.join(UNIT, f) for f in os.listdir(UNIT) if f.endswith(".test.ts"))
        proc = subprocess.run([NODE, "--import", "./tests/unit/foundation-ts.mjs", "--test", *files], capture_output=True, text=True, timeout=120, cwd=os.path.join(ROOT, "ui"))
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-2000:])

    def test_setup_warnings_match_the_plugin(self):
        """The page builds the same warning ids the plugin requires as acknowledgement (u1.warning_ids)."""
        if not NODE:
            self.fail("Node.js is needed: put node on PATH or set NODE")
        types = ["PLA", "PLA+", "PETG", "PETG-CF", "PA6-CF", "Silk PLA", "TPU 95A", "", "ABS"]
        cases = []
        for n, ftype in enumerate(types):
            heads = [{"index": i, "loaded": i != 2, "type": types[(n + i) % len(types)] if i != 2 else ""} for i in range(4)]
            filaments = [{"index": 0, "type": ftype}, {"index": 1, "type": types[(n + 3) % len(types)]}]
            for mapping in ({0: 0, 1: 1}, {0: 2, 1: 3}, {0: 1, 1: 2}):
                cases.append({"f": filaments, "h": heads, "m": {str(k): v for k, v in mapping.items()},
                              "want": u1.warning_ids(filaments, heads, mapping)})
        logic = Path(ROOT, "ui", "src", "core", "logic.ts").as_uri()
        script = ("import { setupWarnings } from %s;\nconst cases = %s;\n"
                  "console.log(JSON.stringify(cases.map(c => setupWarnings(c.f, c.h, c.m).map(w => w.id))));") % (json.dumps(logic), json.dumps(cases))
        with tempfile.TemporaryDirectory() as tmp:
            probe = os.path.join(tmp, "probe.mjs")
            with open(probe, "w", encoding="utf-8") as f:
                f.write(script)
            proc = subprocess.run([NODE, "--no-warnings", probe], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [c["want"] for c in cases])


class BuiltPage(unittest.TestCase):
    def test_page_scenarios_in_headless_chrome(self):
        if not NODE:
            self.fail("Node.js is needed for the page tests: put node on PATH or set NODE")
        with tempfile.TemporaryDirectory() as tmp:
            page = os.path.join(tmp, "app.html")
            with open(page, "w", encoding="utf-8") as f:
                f.write(build.page_html("app.html"))   # icons injected exactly as in the wheel
            results = os.path.join(tmp, "results.json")
            env = {**os.environ, "PAGE": page, "RESULTS": results,
                   "EXT_GROUPS": json.dumps(extended.normalize_settings(fakes.ext_settings()))}
            # Node writes UTF-8; Windows would decode with its ANSI code page and lose the whole output.
            run = dict(capture_output=True, text=True, encoding="utf-8", env=env, cwd=os.path.join(ROOT, "ui"))
            listed = subprocess.run([NODE, RUNNER], **{**run, "env": {**env, "LIST": "1"}}, timeout=120)
            self.assertEqual(listed.returncode, 0, listed.stderr[-3000:])
            names = json.loads(listed.stdout)
            self.assertGreaterEqual(len(names), 31)
            budget = SECONDS_PER_SCENARIO * len(names)
            try:
                proc = subprocess.run([NODE, RUNNER], **run, timeout=budget)
            except subprocess.TimeoutExpired as e:   # which scenarios finished (POSIX hands back bytes even with text=True)
                out = [x.decode("utf-8", "replace") if isinstance(x, bytes) else x or "" for x in (e.stdout, e.stderr)]
                self.fail("page scenarios still running after %d s (%d scenarios):\n" % (budget, len(names))
                          + out[0][-3000:] + out[1][-2000:])
            failed = "\n".join(l for l in proc.stdout.splitlines() if l.startswith("FAIL") or l.startswith("     "))
            self.assertEqual(proc.returncode, 0, failed[-6000:] + "\n" + proc.stdout[-1500:] + proc.stderr[-3000:])
            self.assertIn("PASS", proc.stdout)
            with open(results, encoding="utf-8") as f:
                done = json.load(f)
            self.assertEqual(sorted(r["name"] for r in done), sorted(names))   # every scenario listed ran, once
            self.assertTrue(all(r["ok"] for r in done))


if __name__ == "__main__":
    unittest.main()
