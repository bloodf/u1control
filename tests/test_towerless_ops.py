"""The experimental prime tower features inside the plugin: settings (all off), the status samples (no request of their
own), the strip test command and Print Setup. FakePrinter is a local HTTP server; no printer is contacted."""

import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import gcode  # noqa: E402
import settings  # noqa: E402
import test_agent  # noqa: E402  (its wheel fixture; imported whole so its tests are not collected here again)
import swapless  # noqa: E402
import towerless  # noqa: E402
import towerless_ops as ops  # noqa: E402
from service import Service, Target  # noqa: E402
from test_print_setup_window import boot  # noqa: E402
from test_u1control import wait_for  # noqa: E402
from towerless_gcode import sliced  # noqa: E402

FLAGS = (ops.HINT, ops.DIAGNOSTICS, ops.SWAPLESS, ops.INPART)
DEFAULTS = {**dict.fromkeys(FLAGS, False), "swapless_batch": 2, "swapless_clear_radius_mm": 35.0, "swapless_max_dz_mm": 1.2,
            "swapless_z_hop_mm": 1.0, "inpart_prime_max_mm": 3.0}
ON = {**DEFAULTS, **dict.fromkeys(FLAGS, True)}
SAME = {t: t for t in range(4)}


class SettingsTests(unittest.TestCase):
    def store(self):
        return settings.Store(os.path.join(tempfile.mkdtemp(), "settings.json"))

    def test_everything_is_off_in_both_modes(self):
        store = self.store()
        for mode in ("automagic", "expert", "automagic"):
            store.update({"mode": mode})
            eff = store.effective()
            self.assertEqual({k: eff[k] for k in DEFAULTS}, DEFAULTS)

    def test_only_true_turns_a_feature_on_and_the_mode_does_not(self):
        store = self.store()
        for value in ("yes", 1, None, [True]):
            store.update({ops.SWAPLESS: value})
            self.assertIs(store.effective()[ops.SWAPLESS], False)
        store.update({ops.SWAPLESS: True})
        store.update({"mode": "automagic"})
        eff = store.effective()
        self.assertEqual([eff[k] for k in FLAGS], [False, False, True, False])

    def test_numbers_outside_their_limits_are_refused(self):
        store = self.store()
        for key, good, bad in (("swapless_batch", (2, 3, 4), (1, 5, 2.5, "3", True, None)),
                               ("swapless_clear_radius_mm", (25, 40.5), (24.9, 121, float("nan"))),
                               ("swapless_max_dz_mm", (0.1, 2.0), (2.01, 0, float("inf"))),
                               ("swapless_z_hop_mm", (0.5, 3), (0.4, 3.1)), ("inpart_prime_max_mm", (0, 3), (-1, 3.01, 8))):
            for value in good:
                store.update({key: value})
                self.assertEqual(store.effective()[key], value)
            for value in bad:
                store.update({key: value})
                self.assertEqual(store.effective()[key], good[-1], (key, value))


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.logged = []
        self.lines = sliced(infill_first=True, layers=7)
        self.cfg = gcode.settings(self.lines)

    def apply(self, options, swapless=True, inpart=True, mapping=SAME, lines=None, **choice):
        lines = self.lines if lines is None else lines
        return ops.apply(lines, gcode.settings(lines), options, {"experimental": {"swapless": swapless, "inpart": inpart}, **choice},
                         mapping, "1.2.3", self.logged.append)

    def test_off_changes_nothing(self):
        for options in (DEFAULTS, {}):
            for choice in (None, {}, {"experimental": {}}, {"experimental": {"swapless": True, "inpart": True}}):
                new, notes = ops.apply(self.lines, self.cfg, options, choice, SAME)
                self.assertIs(new, self.lines)
                self.assertEqual(notes, [])
        self.assertIs(self.apply(ON, False, False)[0], self.lines)       # on in Settings, not ticked for this print
        self.assertEqual(ops.preview(self.lines, self.cfg, DEFAULTS), {})
        self.assertFalse(ops.wanted(DEFAULTS))

    def test_ticked_without_the_setting_is_no_choice(self):
        ticked = {"experimental": {"swapless": True, "inpart": True}}
        self.assertEqual(ops.chosen(ticked, DEFAULTS), {"swapless": False, "inpart": False})
        self.assertEqual(ops.chosen(ticked, ON), {"swapless": True, "inpart": True})
        for answer in ({}, {"experimental": None}, {"experimental": [1]}, {"experimental": {"swapless": 1, "inpart": "yes"}}):
            self.assertEqual(ops.chosen(answer, ON), {"swapless": False, "inpart": False})

    def test_the_prime_runs_on_swapless_result(self):
        new, notes = self.apply(ON)
        self.assertEqual(notes, [])
        self.assertTrue(any(l.startswith("; SWAPLESS v1.2.3") for l in new))
        self.assertTrue(any(l.startswith("; TOWERLESS v1.2.3") for l in new))
        shown = ops.preview(self.lines, self.cfg, ON)
        self.assertEqual(shown["inpart_after"]["primed"], sum(l.endswith(towerless.PRIME_TAG) and " E" in l for l in new))
        self.assertLess(shown["inpart_after"]["primed"], shown["inpart"]["primed"])
        self.assertEqual(shown["swapless"]["swaps_after"], 12)

    def test_what_is_refused_is_said_and_sent_as_sliced(self):
        new, notes = self.apply(ON, mapping={0: 1, 1: 1, 2: 2, 3: 3})
        self.assertIs(new, self.lines)
        self.assertEqual(len(notes), 2)
        self.assertIn("SwapLess", notes[0])
        self.assertIn("In-part prime", notes[1])
        self.assertIn("two filaments go to the same toolhead", notes[0])
        with mock.patch.object(swapless, "verify", side_effect=towerless.Refused("verify", "plastic")):
            new, notes = self.apply(ON, inpart=False)
        self.assertIs(new, self.lines)
        self.assertIn("safety check", notes[0])
        with mock.patch.object(swapless, "Plan", side_effect=ZeroDivisionError):       # a bug is no reason to send a broken file
            new, notes = self.apply(ON, inpart=False)
        self.assertIs(new, self.lines)
        self.assertEqual(len(notes), 1)
        self.assertEqual(self.apply(ON, multiace=True), (self.lines, []))

    def test_one_refusal_leaves_a_combined_request_as_sliced(self):
        """The in-part prime alone would work here: without the SwapLess it was shown with, it does not run."""
        for damage in (towerless.Refused("verify", "plastic"), ZeroDivisionError()):
            with mock.patch.object(swapless, "verify", side_effect=damage):
                new, notes = self.apply(ON)
            self.assertIs(new, self.lines)
            self.assertEqual(len(notes), 2)
        self.assertEqual(self.apply(ON, swapless=False)[1], [])

    def test_what_is_sent_is_what_was_shown(self):
        """The printer's own change time decides how much is primed: 30 s a change must not be sent as 6 s."""
        doses = {}
        for swap_s in (6.0, 30.0):
            shown = ops.preview(self.lines, self.cfg, ON, ((13.8, False), (swap_s, True)), SAME)
            for both, key in ((True, "inpart_after"), (False, "inpart")):
                new, notes = self.apply(ON, swapless=both, swap_s=swap_s)
                sent = [towerless.words(l)["E"] for l in new if l.endswith(towerless.PRIME_TAG) and " E" in l]
                self.assertEqual((len(sent), notes), (shown[key]["primed"], []))
                self.assertAlmostEqual(sum(sent), sum(shown[key]["added_mm"].values()), places=2)
            self.assertEqual(shown["swapless"]["saved_s"], 9 * swap_s)
            doses[swap_s] = sum(sent)
        self.assertGreater(doses[30.0], 2 * doses[6.0])

    def test_two_filaments_on_one_toolhead_are_refused_in_the_dry_run_too(self):
        shown = ops.preview(self.lines, self.cfg, ON, mapping={0: 1, 1: 1, 2: 2, 3: 3})
        for key in ("swapless", "inpart"):
            self.assertIn("two filaments go to the same toolhead", shown[key]["why"])
        self.assertNotIn("inpart_after", shown)

    def test_combined_preview_preserves_swapless_refusal(self):
        with mock.patch.object(swapless, "verify", side_effect=towerless.Refused("verify", "plastic")):
            shown = ops.preview(self.lines, self.cfg, ON, mapping=SAME)
        self.assertGreater(shown["inpart"]["primed"], 0)
        self.assertEqual(shown["inpart_after"], shown["swapless"])

    def test_dry_runs_ask_once_for_a_printers_times(self):
        times = {"a": [((13.8, False), (6.0, False)), ((20.0, True), (9.0, True))], "b": [((13.8, False), (8.0, True))]}
        dry = ops.DryRuns(self.lines, self.cfg, ON, lambda host: times[host].pop(0), self.logged.append)
        first = dry.preview("a", SAME, False)
        self.assertIs(dry.preview("a", {0: 3, 1: 2, 2: 1, 3: 0}, False), first)
        self.assertEqual(dry.preview("b", SAME, False)["swapless"]["saved_s"], 72)
        self.assertIn("same toolhead", dry.preview("a", {0: 1, 1: 1}, False)["swapless"]["why"])
        self.assertIn("multiACE", dry.preview("a", SAME, True)["swapless"]["why"])
        self.assertEqual((dry.seconds("a")[1][0], len(times["a"])), (6.0, 1))        # measured meanwhile: not for this window

    def test_a_file_changed_before_is_known_by_its_marks(self):
        new, _ = self.apply(ON, inpart=False)
        primed, _ = self.apply(ON, swapless=False)
        path = os.path.join(tempfile.mkdtemp(), "x.gcode")
        for lines, want in ((self.lines, False), (new, True), (primed, True), ([*self.lines, "; SWAPLESS v1"], False)):
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write("\r\n".join(lines))
            self.assertIs(ops.rewritten_file(path), want)
        self.assertTrue(ops.rewritten(new) and ops.rewritten(primed) and not ops.rewritten(self.lines))

    def test_the_dry_run_says_why_not(self):
        tower = sliced(tower=True)
        shown = ops.preview(tower, gcode.settings(tower), ON, log=self.logged.append)
        self.assertEqual(shown["savings"]["toolchanges"], 18)
        self.assertEqual(shown["tower_box"], shown["savings"]["tower_box"])
        for key in ("swapless", "inpart"):
            self.assertIn("prime tower off", shown[key]["why"])
        self.assertNotIn("inpart_after", shown)
        shown = ops.preview(self.lines, self.cfg, ON, multiace=True)
        self.assertIn("multiACE", shown["swapless"]["why"])
        only = ops.preview(tower, gcode.settings(tower), {**DEFAULTS, ops.HINT: True})
        self.assertEqual(set(only), {"tower_box", "savings"})

    def test_materials_of_the_loaded_filament(self):
        heads = [{"loaded": True, "type": "PLA", "sub_type": "Basic"}, {"loaded": True, "type": "PLA", "sub_type": "Silk"},
                 {"loaded": False, "type": "PLA"}, {"loaded": True, "type": "PLA", "sub_type": ""}]
        kinds = ops.material_kinds([{"index": 0, "type": "PLA", "name": "Generic PLA"}, {"index": 1, "type": "PETG"}], heads,
                                   {"3": {"name": "Silk Copper"}})
        self.assertEqual(kinds, {"filaments": {"0": "plain", "1": "stringy"}, "heads": ["plain", "stringy", "unknown", "stringy"]})

    def test_every_reason_has_a_text(self):
        import re
        used = set()
        for name in ("towerless", "swapless", "striptest", "towerless_ops"):
            with open(os.path.join(ROOT, "src", "u1control", name + ".py"), encoding="utf-8") as f:
                used |= set(re.findall(r'Refused\("(\w+)"', f.read()))
        self.assertEqual(used, set(ops.REASONS))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.folder = tempfile.mkdtemp()
        self.published, self.on = [], {ops.DIAGNOSTICS: True}
        self.svc = Service(self.published.append, log=lambda m: None, swaps_path=os.path.join(self.folder, "swap_times.json"))
        self.addCleanup(self.svc.close)
        self.svc.experimental = lambda: self.on
        self.svc.set_target(Target(self.fake.host))

    def call(self, cmd, **args):
        rid = len(self.published) + 1000
        self.svc.submit(rid, cmd, args, self.svc.generation)
        self.assertTrue(wait_for(lambda: any(m.get("id") == rid for m in self.published)))
        reply = next(m for m in self.published if m.get("id") == rid)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["result"]

    def poll(self, tool, z):
        self.fake.state = "printing"
        self.fake.extra = {"toolhead": {"extruder": "extruder%s" % (tool or ""), "position": [50, 50, z, 0]}}
        self.svc._push_status()

    def test_telemetry_only_reads_the_status_already_polled(self):
        self.svc._push_status()              # the first one also reads the firmware
        counts = []
        for on in (False, True):
            self.on = {ops.DIAGNOSTICS: on}
            self.fake.requests.clear()
            self.fake.scripts.clear()
            with mock.patch("service.time.monotonic", side_effect=iter(range(1000, 9000)).__next__):
                for tool, z in ((0, 1.0), (0, 2.5), (1, 2.5), (1, 1.0)):
                    self.poll(tool, z)
            counts.append(len(self.fake.requests))
            self.assertEqual(self.fake.scripts, [])
        self.assertEqual(counts[0], counts[1])

    def test_off_leaves_the_status_as_it_was(self):
        self.on = {}
        self.poll(0, 1.0)
        self.assertNotIn("swap_times", self.svc.last_view)
        self.assertEqual(self.svc.swaps._live, {})
        self.assertFalse(os.path.exists(self.svc.swaps.path))

    def test_changes_are_timed_shown_and_reset(self):
        ident = self.svc.target.job_ident
        with mock.patch("towerless_ops.TowerlessMixin._tl_observe", autospec=True, side_effect=ops.TowerlessMixin._tl_observe) as seen:
            self.poll(0, 1.0)
            self.assertEqual(seen.call_count, 1)
        target, status = self.svc.target, lambda t, z: ({"toolhead": {"position": [50, 50, z, 0]}},
                                                       {"state": "printing", "filename": "a.gcode",
                                                        "extruders": [{"active": i == t} for i in range(4)]})
        view = {}
        for now, (tool, z) in enumerate(((0, 1.0), (0, 2.5), (1, 2.5), (1, 1.0))):
            answer, view = status(tool, z)
            self.svc._tl_observe(target, answer, view, 9e6 + now * 2.0)
        self.assertEqual((view["swap_times"]["count"], view["swap_times"]["mean"], view["swap_times"]["needed"]), (1, 4.0, 10))
        self.assertTrue(os.path.exists(self.svc.swaps.path))
        self.assertEqual(self.call("swap_times_reset"), {"reset": True})
        self.assertEqual(self.svc.swaps.summary(ident)["count"], 0)

    def test_measured_times_reach_the_cost(self):
        ident = self.svc.target.job_ident
        for _ in range(10):
            self.svc.swaps._add(ident, "swaps", 5.0)
            self.svc.swaps._add(ident, "tower", 21.0)
        lines = sliced(tower=True)
        options = {**DEFAULTS, ops.HINT: True}
        dry = ops.DryRuns(lines, gcode.settings(lines), options, lambda at: ops.seconds(self.svc, at, lambda a, b: a == b))
        found = dry.preview(self.fake.host, SAME, False)["savings"]
        self.assertEqual((found["swap_s"], found["swap_s_source"]), (21.0, "measured"))
        found = dry.preview("192.0.2.9", SAME, False)["savings"]   # another printer's
        self.assertEqual((found["swap_s"], found["swap_s_source"]), (13.8, "default"))

    def test_the_tower_is_remembered_only_with_diagnostics_on(self):
        for on, want in ((False, {}), (True, {"p": {"a.gcode": [1.0, 2.0, 3.0, 4.0]}})):
            ops.remember_tower(self.svc, {ops.DIAGNOSTICS: on}, {"tower_box": [1, 2, 3, 4]}, "p", "a.gcode")
            self.assertEqual(self.svc.swaps._now()["boxes"], want)

    def test_a_reset_that_could_not_be_saved_is_an_error(self):
        self.svc.swaps._add(self.svc.target.job_ident, "swaps", 5.0)
        with mock.patch.object(towerless.locks, "WAIT", 0.05), towerless.locks.exclusive(self.svc.swaps.path + ".lock"):
            with self.assertRaisesRegex(RuntimeError, "another OrcaSlicer window"):
                self.call("swap_times_reset")
        self.assertEqual(self.svc.swaps.summary(self.svc.target.job_ident)["count"], 1)

    def template(self, lines):
        text = "\n".join(lines).encode()
        self.fake.files["gcodes/t.gcode"] = text
        self.fake.listing = {"dirs": [], "files": [{"filename": "t.gcode", "size": len(text), "modified": 5}]}

    def strip(self, **args):
        """The command as the page sends it: with the revision the Files list has for the template now."""
        path = args.pop("path", "gcodes/t.gcode")
        if "revision" not in args:
            args["revision"] = self.call("file_revision", path=path)
        return self.call("strip_test", path=path, **{"confirmed": True, **args})

    def test_strip_test_is_stored_and_never_started(self):
        self.template(sliced())
        made = self.strip(mode="quick")
        self.assertRegex(made["filename"], r"^U1 strip test quick [0-9a-f]{8}\.gcode$")
        self.assertEqual(len(made["strips"]), 56)
        text = self.fake.uploads[made["filename"]].decode()
        self.assertIn("strip test, mode quick", text)
        self.assertEqual((self.fake.started, self.fake.scripts), ([], []))
        self.assertNotIn(b'name="print"', self.fake.last_body)
        self.assertFalse([n for n in os.listdir(self.folder) if n.startswith("strip-test-")])

    def test_strip_test_takes_no_existing_name(self):
        self.template(sliced())
        revision = self.call("file_revision", path="gcodes/t.gcode")
        ids = [bytes([n]) * 4 for n in (1, 2, 3)]
        with mock.patch("towerless_ops.os.urandom", side_effect=[b"work", *ids, b"body"]), \
                mock.patch.object(self.svc, "_names", return_value=({"U1 strip test quick 01010101.gcode"}, {"U1 strip test quick 02020202.gcode"})):
            made = self.svc.cmd_strip_test("gcodes/t.gcode", confirmed=True, revision=revision)
        self.assertEqual(made["filename"], "U1 strip test quick 03030303.gcode")

    def test_two_strip_tests_at_once_get_two_names_one_after_the_other(self):
        self.template(sliced())
        revision, inside, most, real = self.call("file_revision", path="gcodes/t.gcode"), [], [], self.svc._client().upload

        def upload(*args, **kw):
            inside.append(1)
            most.append(len(inside))
            time.sleep(0.1)
            try:
                return real(*args, **kw)
            finally:
                inside.pop()
        made = []
        with mock.patch.object(type(self.svc._client()), "upload", side_effect=upload):
            work = [threading.Thread(target=lambda: made.append(self.svc.cmd_strip_test("gcodes/t.gcode", confirmed=True, revision=revision)))
                    for _ in range(3)]
            [t.start() for t in work]
            [t.join(30) for t in work]
        self.assertEqual((len({m["filename"] for m in made}), max(most)), (3, 1))

    def test_strip_test_needs_a_real_list_of_names(self):
        self.template(sliced())
        revision = self.call("file_revision", path="gcodes/t.gcode")
        real = self.svc._file_listing
        for broken in ({}, {"files": []}, {"dirs": []}):
            def listing(path, broken=broken, **options):
                return (real(path)[0], broken) if options else real(path)
            with mock.patch.object(self.svc, "_file_listing", side_effect=listing), self.assertRaisesRegex(Exception, "Refresh Files"):
                self.svc.cmd_strip_test("gcodes/t.gcode", confirmed=True, revision=revision)
        self.assertEqual(self.fake.uploads, {})

    def test_strip_test_is_made_of_the_file_that_was_picked(self):
        self.template(sliced())
        revision = self.call("file_revision", path="gcodes/t.gcode")
        for bad in (None, "", 5, "other"):
            with self.assertRaisesRegex(RuntimeError, "Refresh Files"):
                self.strip(revision=bad)
        real, calls = self.svc._check_file, []

        def check(path, wanted):              # saved over while it was being read
            calls.append(path)
            return real(path, wanted if len(calls) == 1 else "older")
        with mock.patch.object(self.svc, "_check_file", side_effect=check), self.assertRaisesRegex(RuntimeError, "Refresh Files"):
            self.strip(revision=revision)
        self.assertEqual((len(calls), self.fake.uploads), (2, {}))

    def test_strip_test_asks_for_multiace_right_before_the_upload(self):
        """Neither the status the tab saw last nor the one from before the file was built decides."""
        self.template(sliced())
        self.svc._push_status()
        ace = {"ace": {"api_version": ops.u1.ACE_API, "mode": "multi", "aces": []}}
        with mock.patch.object(self.fake, "extra", ace):             # the tab's view still says there is none
            self.assertFalse(ops.u1.multiace(self.svc.last_view))
            with self.assertRaisesRegex(RuntimeError, "multiACE"):
                self.strip()
        real = ops.striptest.build

        def build(*args):
            self.fake.extra = ace                                    # switched on while the file was built
            return real(*args)
        with mock.patch.object(ops.striptest, "build", side_effect=build), self.assertRaisesRegex(RuntimeError, "multiACE"):
            self.strip()
        self.assertEqual(self.fake.uploads, {})
        self.fake.extra = {}
        self.svc.last_view = {**(self.svc.last_view or {}), **ace}   # and an old one that says so is no reason to refuse
        self.strip()
        self.assertEqual(len(self.fake.uploads), 1)

    def test_strip_test_reads_nothing_through_snapmaker_cloud(self):
        self.template(sliced())
        client = mock.Mock(remote=True)
        with mock.patch.object(self.svc, "_client", return_value=client), self.assertRaisesRegex(Exception, "on your network"):
            self.svc.cmd_strip_test("gcodes/t.gcode", confirmed=True, revision="r")
        self.assertEqual(client.method_calls, [])

    def test_strip_test_needs_the_setting_and_the_warning_confirmed(self):
        self.template(sliced())
        for confirmed in (False, "true", 1, None):
            with self.assertRaisesRegex(RuntimeError, "confirm"):
                self.strip(confirmed=confirmed)
        self.on = {}
        with self.assertRaisesRegex(RuntimeError, "turn on tower diagnostics"):
            self.strip()
        self.assertEqual(self.fake.uploads, {})

    def test_strip_test_refusals_write_nothing(self):
        for lines, why in ((sliced(tower=True), "prime tower off"), (sliced(printer_model="Other", printer_settings_id="x"), "U1"),
                           (sliced(tools=2), "all 4")):
            self.template(lines)
            with self.assertRaisesRegex(RuntimeError, why):
                self.strip()
        for path in ("gcodes/../x.gcode", "config/printer.cfg", ""):
            with self.assertRaises(RuntimeError):
                self.strip(path=path, revision="r")
        self.fake.requests.clear()
        for mode in ("dock", "", None, ["quick"]):                 # known before anything is read from the U1
            with self.assertRaisesRegex(RuntimeError, "unknown command"):
                self.strip(mode=mode, revision="r")
        self.assertFalse([r for r in self.fake.requests if "t.gcode" in str(r)])
        self.assertEqual(self.fake.uploads, {})
        self.assertFalse([n for n in os.listdir(self.folder) if n.startswith("strip-test-")])


class PrintSetupTests(unittest.TestCase):
    """The window and what is sent after it, in the built wheel."""
    setUpClass = classmethod(test_agent.PluginAgentTests.setUpClass.__func__)
    setUp, params = test_agent.PluginAgentTests.setUp, test_agent.PluginAgentTests.params
    update, answer = test_agent.PluginAgentTests.update, test_agent.PluginAgentTests.answer
    setting = test_agent.PluginAgentTests.setting

    ANSWER = {"map": {"0": 0, "1": 1, "2": 2, "3": 3}, "prefs": {}, "purifier": "auto",
              "acknowledged": ["material:%d:%d" % (t, t) for t in range(4)] + ["empty:2"]}

    def send(self, lines, **answer):
        task = dict(fakes.task_config())
        task.update(filament_exist=[True] * 4, filament_type=["PLA"] * 4, filament_sub_type=["Basic"] * 4,
                    filament_vendor=["Generic"] * 4)
        self.fake.task = task
        with open(self.path, "w", newline="") as f:
            f.write("\n".join(lines))
        windows = self.answer({**self.ANSWER, **answer})
        code = self.agent.start_local_print(self.params(ams_mapping="[0, 1, 2, 3]"), self.update, None)
        self.assertEqual(code, 0, self.updates)
        return windows[0], self.fake.uploads[sorted(self.fake.uploads)[-1]].decode()

    def test_off_the_window_and_the_file_are_as_before(self):
        lines = sliced(infill_first=True)
        window, text = self.send(lines, experimental={"swapless": True, "inpart": True})   # even if a page asked for it
        self.assertNotIn("experimental", boot(window))
        self.assertFalse([m for m in window.posted if "experimental" in m])
        self.assertNotIn("SWAPLESS", text)
        self.assertNotIn("TOWERLESS", text)
        self.assertEqual([l for l in text.split("\n") if l.startswith("G1 X")], [l for l in lines if l.startswith("G1 X")])

    def test_on_but_not_ticked_the_file_is_as_before(self):
        self.setting(**dict.fromkeys(FLAGS, True))
        lines = sliced(infill_first=True)
        window, text = self.send(lines)
        self.assertEqual(boot(window)["experimental"]["kinds"]["filaments"], dict.fromkeys("0123", "plain"))
        self.assertEqual(len(boot(window)["experimental"]["kinds"]["heads"]), 4)
        self.assertNotIn("SWAPLESS", text)
        self.assertNotIn("TOWERLESS", text)

    def test_ticked_the_changed_file_is_sent(self):
        self.setting(**dict.fromkeys(FLAGS, True))
        _, text = self.send(sliced(infill_first=True), experimental={"swapless": True, "inpart": True})
        self.assertIn("; SWAPLESS v", text)
        self.assertIn("; TOWERLESS v", text)

    def test_the_dry_run_is_posted_to_the_window(self):
        plugin = self.ns
        window = mock.Mock()
        import threading
        ready = threading.Event()
        ready.set()
        later = mock.Mock(result=lambda timeout: {"swapless": {"swaps_before": 9, "swaps_after": 5}})
        plugin["_post_top_view"](window, later, ready, threading.Event(), "experimental")
        window.post.assert_called_once_with({"experimental": {"swapless": {"swaps_before": 9, "swaps_after": 5}}})

    def test_a_refusal_is_told_and_the_original_is_sent(self):
        self.setting(**dict.fromkeys(FLAGS, True))
        page = mock.Mock()
        with mock.patch.dict(self.ns, {"_page_ref": lambda: page}):
            _, text = self.send(sliced(tower=True), experimental={"swapless": True, "inpart": False})
        self.assertNotIn("SWAPLESS", text)
        notes = [c.args[0]["text"] for c in page.post_message.call_args_list if c.args[0].get("type") == "notice"]
        self.assertTrue(any("SwapLess" in n and "prime tower off" in n for n in notes), notes)


if __name__ == "__main__":
    unittest.main()
