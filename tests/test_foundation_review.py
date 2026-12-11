"""ui-foundation 5.22.5 (codex review) in U1 Control's vendored copies (src/u1control): each fix reached the code the
wheel ships. Bundle file names stay in the bundle and an unreadable preset is never removed (filmatch), two threads
updating the mesh entry keep both fields (mesh), a raising page handler is a failure (pagehost), an old wizard worker
never answers a reopened window, every companion state has words, and the page blocks a failed form load and checks a
new printer again (wizard). Temp folders and fakes only.
Run: python3 -m unittest tests/test_foundation_review.py -v"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control")]

import filmatch  # noqa: E402
import mesh  # noqa: E402
import pagehost  # noqa: E402
import wizard  # noqa: E402


def tempdir(test):
    path = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, path, True)
    return path


def refuse(bundle):
    raise ValueError("refused")


class Filmatch(unittest.TestCase):
    def setUp(self):
        self.root = tempdir(self)
        self.filament = os.path.join(self.root, "user", "1", "_local", "b", "filament")
        os.makedirs(self.filament)

    def test_file_names_stay_in_the_bundle(self):
        outside = os.path.join(self.root, "user", "victim.json")
        for name in ("../../../victim.json", outside, "sub/a.json", "..", ""):
            with self.assertRaises(ValueError, msg=name):
                filmatch.install_bundle(self.root, ["1"], "b", "B", "1", {name: {}}, lambda b: None)
        self.assertFalse(os.path.exists(outside))

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs file modes")
    def test_an_unreadable_preset_is_never_removed(self):
        path = os.path.join(self.filament, "a.json")
        with open(path, "w") as f:
            f.write("{}")
        os.chmod(path, 0)
        self.addCleanup(lambda: os.path.exists(path) and os.chmod(path, 0o600))
        with self.assertRaises(PermissionError):
            filmatch.install_bundle(self.root, ["1"], "b", "B", "1", {"a.json": {"name": "new"}}, refuse)
        self.assertTrue(os.path.exists(path))


class Mesh(unittest.TestCase):
    def test_two_threads_updating_different_fields_keep_both(self):
        saved = sys.modules.pop(mesh.REGISTRY, None)   # an empty registry, as a new OrcaSlicer would have

        def restore():
            sys.modules.pop(mesh.REGISTRY, None)
            if saved is not None:
                sys.modules[mesh.REGISTRY] = saved
        self.addCleanup(restore)
        m = mesh.Mesh("u1control", "U1 Control", "0", clock=lambda: 1000.0)
        m.join()
        gate, real = threading.Barrier(2), mesh.plain

        def slow_plain(value, depth=0):   # both merges in flight at once, unless the lock keeps them apart
            if depth == 0 and "caps" in value:
                try:
                    gate.wait(0.3)
                except threading.BrokenBarrierError:
                    pass
            return real(value, depth)
        with mock.patch.object(mesh, "plain", side_effect=slow_plain):
            threads = [threading.Thread(target=m.update, kwargs=kw)
                       for kw in ({"printers": [{"id": "a"}]}, {"wizard": {"done": True}})]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
        entry = m.entry("u1control")
        self.assertEqual((entry["printers"], entry["wizard"]), ([{"id": "a"}], {"done": True}))


class PageHost(unittest.TestCase):
    def test_a_raising_handler_is_a_failure(self):
        sent = {}

        def boom(message):
            raise RuntimeError("bug")
        host = pagehost.PageHost(lambda: "", boom, lambda: "k", None, log=lambda m: None)
        with mock.patch.object(pagehost, "refusal", return_value=None), \
                mock.patch.object(host, "_authorise", return_value=0), \
                mock.patch.object(host, "_body", return_value={"type": "x", "id": 1}), \
                mock.patch.object(host, "_send", side_effect=lambda h, status, *a, **k: sent.setdefault("status", status)):
            handler = mock.Mock(path=pagehost.MESSAGE_PATH, headers={"X-Orca-Session": "a" * 32})
            host.handle(handler, 8000)
        self.assertEqual(sent["status"], 500)


class Window:
    def __init__(self, kwargs):
        self.kwargs, self.posts, self.open = kwargs, [], True

    def post(self, message):
        self.posts.append(message)

    def close(self):
        if self.open:
            self.open = False
            self.kwargs["on_close"]()

    def is_open(self):
        return self.open


class UI:
    def __init__(self):
        self.windows = []

    def create_window(self, html, **kwargs):
        self.windows.append(Window(kwargs))
        return self.windows[-1]


SPEC = {"id": "u1control", "version": 1, "title": "Set up", "steps": [
    {"id": "find", "kind": "scan", "title": "Find", "action": "find", "save": "use"},
    {"id": "done", "kind": "done", "title": "Done"}]}


class Wizard(unittest.TestCase):
    def test_an_old_action_never_answers_a_reopened_window(self):
        gate, ui = threading.Event(), UI()
        w = wizard.Wizard(SPEC, ui, os.path.join(tempdir(self), "wizard.json"),
                          {"find": lambda a: gate.wait(5) and {"ok": True}, "use": lambda a: {"ok": True}})
        w.open()
        ui.windows[0].kwargs["on_message"]({"wizard": {"op": "run", "name": "find", "id": 1}})
        ui.windows[0].close()
        w.open()
        gate.set()
        time.sleep(0.2)
        self.assertEqual([p for p in ui.windows[1].posts if p["wizard"].get("op") == "result"], [])

    def test_every_companion_state_has_words_in_every_language(self):
        for lang, words in wizard.TEXT.items():
            self.assertEqual(set(mesh.STATE_TEXT) - set(words), set(), lang)

    def test_the_page_blocks_a_failed_form_load_and_checks_a_new_printer_again(self):
        # the page's own behaviour is driven in headless Chrome by the foundation (scripts/wizard.test.mjs); here: the
        # shipped page carries it
        page = wizard.PAGE
        self.assertIn('if(!r.ok){ok[s.id]={load:r.text||""};return show()}', page)
        self.assertIn('if(s.kind==="form")return !("load" in o);', page)
        self.assertIn('if(k===sel[s.id])return;sel[s.id]=k;', page)   # 5.26.1: same check, an early return


if __name__ == "__main__":
    unittest.main()
