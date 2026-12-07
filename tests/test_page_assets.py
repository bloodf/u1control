"""The page as a small shell plus its script and styles (src/u1control/ui/app.html, app.js, app.css): OrcaSlicer shows
a plugin page with SetPage (WebView2 caps it at about 2 MB), so the shell's loader asks the plugin for the rest in
parts ({"type": "__asset", id, name, part}). Only the allow-listed names are served, never a path from the page, and
every page path answers: the U1 Control tab, the Device tab's page (through the print bridge) and the print setup
window (tests/test_print_setup_window.py). Fake orca host; no printer.
Run: python3 -m unittest tests/test_page_assets.py -v"""

import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

UI = pathlib.Path(ROOT, "src", "u1control", "ui")


class PageAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1"})
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append

    def ask(self, name, part=0, rid="x"):
        self.posted.clear()
        self.page.on_message({"type": "__asset", "id": rid, "name": name, "part": part})
        replies = [m for m in self.posted if m.get("type") == "reply" and m.get("id") == rid]
        self.assertEqual(len(replies), 1, self.posted)
        return replies[0]

    def test_shipped_in_the_wheel(self):
        with zipfile.ZipFile(self.artifact) as z:
            for name in ("app.js", "app.css"):
                self.assertEqual(z.read("u1control/" + name), (UI / name).read_bytes(), name)

    def test_served_in_parts_with_their_hash(self):
        size = self.ns["ASSET_PART"]
        self.assertEqual(size, 256 * 1024)
        for name in ("app.js", "app.css"):
            text = (UI / name).read_text("utf-8")
            first = self.ask(name)["result"]
            parts = -(-len(text) // size)
            self.assertEqual(first["parts"], parts, name)
            self.assertEqual(first["sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest())
            joined = first["text"] + "".join(self.ask(name, i)["result"]["text"] for i in range(1, parts))
            self.assertEqual(joined, text, name)
        self.assertGreater(self.ask("app.js")["result"]["parts"], 1)   # the script needs several

    def test_parts_split_by_code_point(self):
        """A character outside the BMP right at the part boundary stays whole: parts are cut by code point (Python
        str), each part is valid text, and the joined text hashes to the whole file's sha256."""
        size = self.ns["ASSET_PART"]
        text = "a" * (size - 1) + "\U0001F600" + "b" * 10
        self.ns["_asset"] = lambda name: text
        self.ns["_asset_parts"].clear()
        first, second = self.ask("app.js")["result"], self.ask("app.js", 1)["result"]
        self.assertEqual((first["parts"], len(first["text"]), first["text"][-1]), (2, size, "\U0001F600"))
        self.assertEqual(second["text"], "b" * 10)
        joined = (first["text"] + second["text"]).encode("utf-8")
        self.assertEqual(first["sha256"], hashlib.sha256(joined).hexdigest())
        self.assertEqual(json.loads(json.dumps(first))["text"][-1], "\U0001F600")   # survives the JSON trip

    def test_dev_mode_keeps_line_ends(self):
        """From the source tree (not the wheel) the text is read as stored: a CRLF stays CRLF, so the hash matches."""
        import plugin
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, "ui"))
            with open(os.path.join(tmp, "ui", "app.css"), "wb") as f:
                f.write(b"a{}\r\nb{}\r\n")
            real = plugin.__file__
            plugin.__file__ = os.path.join(tmp, "plugin.py")
            try:
                self.assertEqual(plugin._asset("app.css"), "a{}\r\nb{}\r\n")
            finally:
                plugin.__file__ = real

    def test_only_the_allow_listed_names(self):
        for name in ("app.html", "../plugin.py", "/etc/passwd", "ui/app.js", "APP.JS", "icon.png", "", None, ["app.js"], 7):
            self.assertIn("error", self.ask(name), name)
        for part in (-1, 99, "0", True, None, 0.0):
            self.assertIn("error", self.ask("app.css", part), part)

    def test_matches_the_shell(self):
        """The shell carries each asset's sha256 and size, as the build recorded them (ui/build.json)."""
        shell = (UI / "app.html").read_text("utf-8")
        info = json.loads((pathlib.Path(ROOT) / "ui" / "build.json").read_text("utf-8"))
        for name in ("app.js", "app.css"):
            data = (UI / name).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            self.assertIn('"%s":["%s",%d]' % (name, digest, len(data)), shell)
            self.assertEqual((info[name]["sha256"], info[name]["bytes"]), (digest, len(data)))
        self.assertLess(len(shell.encode("utf-8")), 64 * 1024)   # a shell, not the app
        self.assertNotRegex(shell, r'<style rel="stylesheet"')

    def test_device_tab_page_gets_its_answer(self):
        """The Device tab page's message (a bridge thread, browser=True) is answered there, and while the tab
        unloads (no page left) too."""
        self.page.handle({"type": "__asset", "id": "d1", "name": "app.css", "part": 0}, browser=True)
        self.assertEqual([m["id"] for m in self.posted if m.get("type") == "reply"], ["d1"])
        self.assertNotIn("error", self.posted[-1])
        sent = []
        self.ns["to_pages"] = lambda m, tab=None: sent.append(m)
        self.ns["_page_ref"] = lambda: None
        self.ns["device_message"]({"type": "__asset", "id": "d2", "name": "app.css", "part": 0})
        self.assertEqual([(m["id"], "result" in m) for m in sent], [("d2", True)])


if __name__ == "__main__":
    unittest.main()
