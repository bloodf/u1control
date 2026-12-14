"""Several U1s on one printer preset (discussion #109): saved printers in the settings, a printer picked in the print
setup, the send going to it. Never contacts a printer: FakePrinter is a local HTTP server."""

import json
import os
import re
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import settings  # noqa: E402
from test_u1control import SAMPLE  # noqa: E402

ANSWER = {"map": {}, "prefs": {}, "purifier": "auto", "acknowledged": ["material:1:1"]}


def answer(pick):
    return {**ANSWER, "printer": pick} if pick is not None else ANSWER


class SettingsTests(unittest.TestCase):
    def test_list_is_cleaned_and_one_entry_per_address(self):
        out = settings.clean_printers([{"name": "  Left   U1 ", "host": "10.0.0.5"}, {"name": "dup", "host": "http://10.0.0.5/"},
                                       {"name": "", "host": "10.0.0.6", "api_key": "k"}, {"name": "no address", "host": " "}])
        self.assertEqual(out, [{"name": "Left U1", "host": "10.0.0.5", "api_key": ""},
                               {"name": "10.0.0.6", "host": "10.0.0.6", "api_key": "k"}])
        self.assertIsNone(settings.clean_printers([{"host": 5}]))
        self.assertIsNone(settings.clean_printers("10.0.0.5"))

    def test_no_saved_printers_offers_nothing(self):
        self.assertEqual(settings.printer_choices({"printers": []}, "10.0.0.5", "k"), [])
        self.assertIsNone(settings.chosen_printer({}, []))

    def test_default_printer_first_unless_saved(self):
        saved = [{"name": "B", "host": "10.0.0.6", "api_key": ""}]
        self.assertEqual(settings.printer_choices({"printers": saved}, "10.0.0.5", "k"),
                         [{"name": "", "host": "10.0.0.5", "api_key": "k"}] + saved)
        self.assertEqual(settings.printer_choices({"printers": saved}, "http://10.0.0.6", ""), saved)

    def test_last_pick_wins_while_offered(self):
        choices = [{"host": "10.0.0.5"}, {"host": "10.0.0.6"}]
        self.assertEqual(settings.chosen_printer({"active_printer": "10.0.0.6"}, choices), choices[1])
        self.assertEqual(settings.chosen_printer({"active_printer": "10.0.0.9"}, choices), choices[0])

    def test_masked_key_keeps_the_stored_one(self):
        store = settings.Store(os.path.join(tempfile.mkdtemp(), "s.json"))
        store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": "secret"}]})
        out = store.update({"printers": [{"name": "A2", "host": "10.0.0.5", "api_key": "••••"},
                                         {"name": "B", "host": "10.0.0.6", "api_key": "••••"}]})
        self.assertEqual([p["api_key"] for p in out["printers"]], ["secret", ""])


class PickerWindow(fakes.FakeWindow):
    """Picks printer `pick`, then answers once that printer's toolheads arrived (as the page does)."""

    def __init__(self, on_message, on_submit, answer, pick=None):
        self.on_message, self.on_submit, self.answer, self.open, self.posted = on_message, on_submit, answer, True, []
        self.done = False
        on_message({"ready": True})
        if pick is None:
            self.done = True
            on_submit(answer)
        else:
            on_message({"printer": pick})

    def post(self, data):
        self.posted.append(data)
        if "heads" in data and not self.done:
            self.done = True
            self.on_submit(self.answer)


class PipelineTests(unittest.TestCase):
    """The print-host path: OrcaSlicer uploads to the preset's printer, so U1 Control sends to another one itself."""

    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=__import__("pathlib").Path(tempfile.mkdtemp())))

    def setUp(self):
        self.a, self.b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        with open(self.path, "w") as f:
            f.write(SAMPLE)
        self.orca = fakes.install_orca()
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["bridge"].DEFAULT_PORT = 0   # isolate parallel fake printers from any real print bridge
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.cap = self.ns["U1PrintSetup"]()
        self.store = self.ns["get_store"](self.cap)
        self.windows = []

    def window(self, pick=None):
        def create(html, on_message=None, on_submit=None, **kw):
            w = PickerWindow(on_message, on_submit, answer(pick), pick)
            w.html = html
            self.windows.append(w)
            return w
        self.orca.host.ui.create_window = create

    def run_setup(self):
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": self.a.host}.get(k, ""))
        return self.cap.execute(ctx)

    def data(self):
        return json.loads(re.search(r'id="u1-boot">(.*?)</script>', self.windows[0].html, re.S).group(1))["data"]

    def test_without_saved_printers_nothing_changes(self):
        self.window()
        result = self.run_setup()
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(self.data()["printers"], [])
        self.assertEqual((self.a.uploads, self.b.scripts), ({}, []))   # OrcaSlicer uploads to the preset's printer
        self.assertEqual(self.store.effective()["active_printer"], "")

    def test_picked_printer_gets_the_print(self):
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})
        self.window(pick=1)
        result = self.run_setup()
        self.assertEqual(result.status, "failure")   # stops OrcaSlicer's own upload to the preset's printer
        self.assertIn("sent to Right, not started", result.message)
        self.assertEqual(self.data()["printers"], [{"name": "", "address": self.a.host}, {"name": "Right", "address": self.b.host}])
        self.assertEqual(self.data()["printer_index"], 0)
        self.assertIn("SET_PRINT_EXTRUDER_MAP", " ".join(self.b.scripts))
        self.assertFalse(self.b.uploads["part.gcode"].decode().rstrip().endswith("; u1control: print setup done"))
        with open(self.path) as f:   # unmarked: a resend shows the window again instead of OrcaSlicer's own upload
            self.assertNotIn("; u1control: print setup done", f.read())
        self.assertEqual(self.b.started, [])   # stored: Print or Send is not known here
        self.assertEqual((self.a.scripts, self.a.uploads), ([], {}))
        self.assertEqual(self.store.effective()["active_printer"], self.b.host)

    def test_a_busy_picked_printer_gets_the_file_and_nothing_starts(self):
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})
        self.b.state = "printing"
        self.window(pick=1)
        result = self.run_setup()
        self.assertEqual(result.status, "failure")   # still stops OrcaSlicer's own upload to the preset's printer
        self.assertIn("nothing is started", result.message)
        self.assertIn("part.gcode", self.b.uploads)
        self.assertEqual((self.b.started, self.b.scripts), ([], []))
        self.assertEqual((self.a.scripts, self.a.uploads), ([], {}))

    def test_a_busy_picked_printer_refuses_the_name_it_prints(self):
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})
        self.b.state = "printing"   # the fake prints a.gcode
        self.window(pick=1)
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="a.gcode",
                                    config_value=lambda k: {"print_host": self.a.host}.get(k, ""))
        result = self.cap.execute(ctx)
        self.assertEqual(result.status, "failure")
        self.assertIn("is printing a.gcode now", result.message)
        self.assertEqual((self.b.uploads, self.b.started), ({}, []))

    def test_last_pick_is_the_next_default(self):
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}], "active_printer": self.b.host})
        self.window()
        self.assertEqual(self.run_setup().status, "failure")
        self.assertEqual(self.data()["printer_index"], 1)
        self.assertEqual(self.b.started, [])

    def test_preset_printer_picked_back_goes_through_orcaslicer(self):
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}], "active_printer": self.b.host})
        self.window(pick=0)
        result = self.run_setup()
        self.assertEqual(result.status, "success", result.message)
        self.assertIn("SET_PRINT_EXTRUDER_MAP", " ".join(self.a.scripts))
        self.assertEqual((self.a.uploads, self.b.uploads, self.b.scripts), ({}, {}, []))
        self.assertEqual(self.store.effective()["active_printer"], self.a.host)

    def test_agent_sends_to_the_picked_printer_even_with_the_first_busy(self):
        self.ns["U1Control"]().register_capabilities()
        agent = self.ns["U1Agent"]()
        self.addCleanup(agent.on_unload)
        agent.host, agent.base = self.ns["host_of"](self.a.host), self.a.host   # the U1 OrcaSlicer connected to
        self.a.state = "printing"
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})
        self.window(pick=1)
        params = self.orca.printer_agent.PrintParams(filename=self.path, dev_ip=self.a.host, project_name="part",
                                                     ams_mapping="[0, 1]")
        self.assertEqual(agent.start_local_print(params, None, lambda: False), 0)
        self.assertEqual(self.b.started, ["part.gcode"])
        self.assertEqual((self.a.uploads, self.a.started), ({}, []))
        self.assertEqual(self.store.effective()["active_printer"], self.b.host)

    def test_tab_follows_the_printer_picked_last(self):
        page = self.ns["U1ControlPage"]()
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": self.a.host}.get(k)
        self.assertEqual(page._target().host, self.a.host)   # no saved printers: the preset's, as before
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": "k"}], "active_printer": self.b.host})
        target = page._target()
        self.assertEqual((target.host, target.api_key, target.name), (self.b.host, "k", "Right U1"))
        self.assertEqual(page._config_message()["settings"]["printers"][0]["api_key"], "••••")   # never sent to the page

    def test_printers_page_and_header_select(self):
        page, posted = self.ns["U1ControlPage"](), []
        page.post_message = posted.append
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": self.a.host}.get(k)
        page.on_message({"type": "printers", "value": [{"name": "Right", "host": self.b.host, "api_key": "k"}]})
        config = [m for m in posted if m.get("type") == "config"][-1]["settings"]
        self.assertEqual(config["printer_choices"], [{"name": "Snapmaker U1", "address": self.a.host, "active": True},
                                                     {"name": "Right", "address": self.b.host, "active": False}])
        page.on_message({"type": "active_printer", "value": self.b.host})
        self.assertEqual(page._target().host, self.b.host)
        self.assertEqual(posted[-1], {"type": "selection_changed"})   # the page says hello again: every tab follows
        page.on_message({"type": "printers", "value": [{"name": "Right", "host": self.b.host, "api_key": "••••"}]})
        self.assertEqual(page._target().api_key, "k")   # a masked key keeps the stored one
        page.on_message({"type": "printers", "value": []})
        self.assertEqual(page._target().host, self.a.host)   # empty list: as before

    def test_answer_for_another_printer_than_shown_sends_nothing(self):
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})

        def create(html, on_message=None, on_submit=None, **kw):
            w = PickerWindow(on_message, on_submit, {**ANSWER, "printer": 1})   # the page never picked it here
            w.html = html
            self.windows.append(w)
            return w
        self.orca.host.ui.create_window = create
        result = self.run_setup()
        self.assertEqual(result.status, "failure")
        self.assertIn("weren't read yet", result.message)
        self.assertEqual((self.a.scripts, self.b.scripts, self.b.uploads), ([], [], {}))


if __name__ == "__main__":
    unittest.main()
