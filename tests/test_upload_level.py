"""Orca Cloud report (2026-12-28): a file sent with Upload to a busy U1 did not level when it was started later, although
the print setup showed "Auto bed leveling" ticked (greyed out). A busy U1 refuses the print options (error 531) and its
firmware clears them when a print ends, so nothing of them can wait in the file. The print setup now shows them
unticked on a busy U1 (ui/tests/page/run.mjs), and Files > Print / Print again say the U1's own value and lead to
Settings > Printing > Printer print options. Here, with the project's fakes (no printer): Upload to a busy U1 sends no
command and writes no record into the file, whatever the saved defaults; straight to the U1 it is refused (OrcaSlicer's
own upload could start it once free), through the print bridge or to another saved printer it is stored and never
started, multiACE included; Upload to an idle U1 is as before; the existing preferences command turns leveling on for
an idle U1 only, and Files > Print then starts exactly that file with nothing else sent."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
from moonraker import PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
from test_cloudlink import SN  # noqa: E402
from test_corrections import build_wheel, with_machine  # noqa: E402
from test_multiace_nozzle import ace_status  # noqa: E402
from test_no_agent_mode import post  # noqa: E402
from test_printer_picker import PickerWindow, answer  # noqa: E402
from test_review_r1_cloud import CLOUD  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402


def send_through_print_setup(test, prefs, during_window):
    """OrcaSlicer's Print with the preset pointing at the U1: U1 Control's print setup answers `prefs`, then OrcaSlicer
    uploads the file itself (Upload or Upload and Print)."""
    fake = fakes.FakePrinter()
    test.addCleanup(fake.close)
    with_machine(fake)
    orca = fakes.install_orca(answer={"map": {}, "prefs": dict(prefs), "purifier": "auto"})
    ns = fakes.load_wheel(build_wheel())
    test.addCleanup(lambda: ns["service"]().close())
    create = orca.host.ui.create_window

    def window(*a, **kw):
        during_window(fake)
        return create(*a, **kw)
    orca.host.ui.create_window = window
    fd, path = tempfile.mkstemp(suffix=".gcode")
    os.close(fd)
    test.addCleanup(os.remove, path)
    Path(path).write_text(SAMPLE)
    ctx = types.SimpleNamespace(step="post", gcode_path=path, host="OctoPrint", output_name="part.gcode",
                                config_value=lambda k: {"print_host": fake.host}.get(k, ""))
    result = ns["U1PrintSetup"]().execute(ctx)
    return result, fake, Path(path).read_text()


def printing(fake):
    fake.state = "printing"
    with_machine(fake, "PRINTING")


def idle(fake):
    fake.state = "standby"
    with_machine(fake)


def multiace(fake):
    fake.extra["ace"] = ace_status(mode="head")   # multiACE routes the filaments: head mode, the preflight's own


class UploadToABusyU1(unittest.TestCase):
    def test_no_command_and_no_record_in_the_file_with_defaults_on_or_off(self):
        for level in (True, False):
            with self.subTest(bed_level=level):
                prefs = {"bed_level": level, "flow_calibrate": level, "time_lapse_camera": level}
                result, fake, text = send_through_print_setup(self, prefs, printing)
                self.assertEqual(result.status, "failure")    # OrcaSlicer's own upload could start it once free
                self.assertIn("so nothing was sent", result.message)
                self.assertEqual(fake.scripts, [])            # nothing reaches a busy U1 (it refuses BED_LEVEL anyway)
                self.assertEqual((fake.started, fake.uploads), ([], {}))   # nothing is uploaded, started or scheduled
                self.assertNotIn("print setup sent", text)    # the file keeps no record of options or toolhead map
                self.assertNotIn("SET_PRINT_PREFERENCES", text)
                self.assertNotIn("SET_PRINT_EXTRUDER_MAP", text)

    def test_an_idle_u1_still_gets_the_options_when_the_setup_is_applied(self):
        result, fake, text = send_through_print_setup(self, {"bed_level": True, "flow_calibrate": False,
                                                             "time_lapse_camera": False}, lambda f: None)
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(len(fake.scripts), 1)
        self.assertIn("SET_PRINT_PREFERENCES BED_LEVEL=1", fake.scripts[0])
        self.assertIn("print setup sent", text)


class ConfirmedWhileBusy(unittest.TestCase):
    """Review of 26da93e: the window showed the U1 busy (options off and locked) and the saved defaults still went back
    in its answer; a U1 free again by the check right before the send got BED_LEVEL=1 and a SETUP_DONE record. The
    answer now says shown_busy, and the plugin decides with it and with the U1's own state."""

    SAVED_ON = {"bed_level": True, "flow_calibrate": True, "time_lapse_camera": True}

    def direct(self, shown_busy, busy_at_check, ace=False, preflight=False):
        orca_answer = {"map": {}, "prefs": dict(self.SAVED_ON), "purifier": "auto", "shown_busy": shown_busy}
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        with_machine(fake)
        if ace:
            multiace(fake)
        orca = fakes.install_orca(answer=orca_answer)
        ns = fakes.load_wheel(build_wheel())
        self.addCleanup(lambda: ns["service"]().close())
        if preflight:
            ns["get_store"](None).update({"multiace_preflight": True})
        create = orca.host.ui.create_window

        def window(*a, **kw):
            if busy_at_check:   # busy by the time the plugin checks, whatever the window showed
                printing(fake)
            return create(*a, **kw)
        orca.host.ui.create_window = window
        fd, path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, path)
        Path(path).write_text(SAMPLE)
        ctx = types.SimpleNamespace(step="post", gcode_path=path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": fake.host}.get(k, ""))
        return ns["U1PrintSetup"]().execute(ctx), fake, Path(path).read_text()

    def test_busy_shown_then_free_through_orcaslicers_own_upload_sends_nothing(self):
        """OrcaSlicer's Print would start it on the now idle U1 with nothing chosen: refused before any command."""
        result, fake, text = self.direct(shown_busy=True, busy_at_check=False)
        self.assertNotEqual(result.status, "success")
        self.assertIn("was busy when you confirmed the print setup, so nothing was sent", result.message)
        self.assertEqual((fake.scripts, fake.started, fake.uploads), ([], [], {}))
        self.assertNotIn("print setup sent", text)

    def test_busy_shown_and_still_busy_is_refused_too(self):
        """OrcaSlicer's Upload and Print would have the U1 start it once free, during the upload too: nothing is sent."""
        result, fake, text = self.direct(shown_busy=True, busy_at_check=True)
        self.assertEqual(result.status, "failure")
        self.assertIn("is busy (printing), so nothing was sent", result.message)
        self.assertEqual((fake.scripts, fake.started, fake.uploads), ([], [], {}))
        self.assertNotIn("print setup sent", text)

    def test_idle_shown_then_busy_is_refused(self):
        """The other way round: chosen on an idle U1 that is busy at the check: nothing goes to it."""
        result, fake, text = self.direct(shown_busy=False, busy_at_check=True)
        self.assertEqual(result.status, "failure")
        self.assertIn("is busy (printing), so nothing was sent", result.message)
        self.assertEqual((fake.scripts, fake.started, fake.uploads), ([], [], {}))
        self.assertNotIn("print setup sent", text)

    def test_idle_shown_and_idle_sends_the_options_shown(self):
        result, fake, text = self.direct(shown_busy=False, busy_at_check=False)
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(len(fake.scripts), 1)
        self.assertIn("BED_LEVEL=1", fake.scripts[0])
        self.assertIn("print setup sent", text)

    def test_multiace_busy_shown_through_orcaslicers_own_upload(self):
        """multiACE: free again, refused before any command; its preflight on, only the bridge may take it; still
        busy, refused as well."""
        result, fake, _ = self.direct(shown_busy=True, busy_at_check=False, ace=True)
        self.assertIn("was busy when you confirmed the print setup, so nothing was sent", result.message)
        self.assertEqual((fake.scripts, fake.started, fake.uploads), ([], [], {}))
        result, fake, _ = self.direct(shown_busy=True, busy_at_check=False, ace=True, preflight=True)
        self.assertIn("use the U1 Control print bridge", result.message)
        self.assertEqual((fake.scripts, fake.started, fake.uploads), ([], [], {}))
        result, fake, _ = self.direct(shown_busy=True, busy_at_check=True, ace=True)
        self.assertIn("is busy (printing), so nothing was sent", result.message)
        self.assertEqual((fake.scripts, fake.started, fake.uploads), ([], [], {}))


class ConfirmedWhileBusyOnTheBridge(unittest.TestCase):
    """The preset on U1 Control's print bridge, which knows Print from Send: a print setup confirmed while it showed
    the U1 busy stays an upload without options or map, never started, even though the U1 is free again."""

    def setUp(self):
        self.u1 = fakes.FakePrinter()
        self.addCleanup(self.u1.close)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        Path(self.path).write_text(SAMPLE)
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1",
                                               "slicing_pipeline_plugin": '"U1 print setup"'})
        self.ns = fakes.load_wheel(build_wheel())
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["bridge"].DEFAULT_PORT = 0   # a free port, never the real one
        self.cap = self.ns["U1PrintSetup"]()
        self.other = other = fakes.FakePrinter()   # the bridge serves saved printers: two, as in PrintHostMode
        self.addCleanup(other.close)
        self.ns["get_store"](self.cap).update({"printers": [{"name": "Bench", "host": self.u1.host, "api_key": ""},
                                                            {"name": "Other", "host": other.host, "api_key": ""}],
                                               "prefs": {"bed_level": True}, "remember_print_options": True})
        self.ns["sync_bridge"]()
        self.port, self.key = self.ns["_bridge"].port, self.ns["bridge_key"]()

    def run_setup(self, shown_busy, busy_at_check=False):
        reply = {**answer(None), "prefs": {"bed_level": True, "flow_calibrate": True, "time_lapse_camera": True},
                 "shown_busy": shown_busy}

        def create(html, on_message=None, on_submit=None, **kw):
            if busy_at_check:   # busy by the check right before the send, whatever the window showed
                printing(self.u1)
            w = PickerWindow(on_message, on_submit, reply)   # answers at once, the first printer
            w.html = html
            return w
        self.orca.host.ui.create_window = create
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": "127.0.0.1:%d" % self.port,
                                                            "printhost_apikey": self.key}.get(k, ""))
        return self.cap.execute(ctx)

    def orca_uploads(self, start):
        """OrcaSlicer's own upload to the preset's print host (the bridge) after the print setup."""
        return post(self.port, self.key, Path(self.path).read_bytes(), start)

    def test_send_stores_it_without_options_and_print_starts_nothing(self):
        result = self.run_setup(shown_busy=True)   # the fake U1 is idle again by now
        self.assertEqual(result.status, "success", result.message)
        self.assertIn("without print options or a toolhead map, and nothing is started", result.message)
        self.assertEqual(self.u1.scripts, [])
        self.assertNotIn("print setup sent", Path(self.path).read_text())
        self.assertEqual(self.orca_uploads(start=False)[0], 201)   # Send: stored
        status, body = self.orca_uploads(start=True)                # Print: stored, never started
        self.assertEqual(status, 409, body)
        self.assertEqual(self.u1.started, [])
        self.assertEqual(self.u1.scripts, [])
        self.assertIn("part.gcode", self.u1.uploads)
        self.assertIs(self.ns["get_store"](self.cap).effective()["prefs"]["bed_level"], True)   # saved choice kept

    def test_later_comments_cannot_hide_storage_only_or_change_the_destination(self):
        self.assertEqual(self.run_setup(True).status, "success")
        with open(self.path, "a") as f:
            f.write("\n; " + "x" * 9000 + "\n" + "; comment\n" * 250)
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.ns["get_store"](self.cap).update({"active_printer": self.other.host, "host": self.other.host})
        self.assertEqual(self.orca_uploads(False)[0], 201)
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual([k for k, _ in self.u1.order], ["upload"] * 3)
        self.assertEqual(self.other.order, [])

    def test_buried_setup_does_not_fall_back_to_the_new_default(self):
        self.assertEqual(self.run_setup(False).status, "success")
        with open(self.path, "a") as f:
            f.write("\n" + "; later postprocessor comment follows\n" * 250)
        self.ns["get_store"](self.cap).update({"active_printer": self.other.host, "host": self.other.host})
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual(self.other.order, [])
        self.assertEqual(self.u1.started, [])

    def test_reformatted_metadata_never_falls_back_to_either_default_on_print(self):
        self.check_reformatted(True)

    def test_reformatted_metadata_never_falls_back_to_either_default_on_send(self):
        self.check_reformatted(False)

    def check_reformatted(self, start):
        store = self.ns["get_store"](self.cap)
        path = Path(self.path)
        for busy in (True, False):
            path.write_text(SAMPLE)
            store.update({"active_printer": self.u1.host, "host": self.u1.host})
            self.assertEqual(self.run_setup(busy).status, "success")
            original = path.read_bytes()
            markers = {s.encode() for s in self.ns["agent"].tail_lines(path)}
            self.assertTrue(markers)
            for default in (self.u1.host, self.other.host):
                store.update({"active_printer": default, "host": default})
                for prefix in (b" ; ", b"\t;\t", b";  ", b";", b" ; \t"):
                    with self.subTest(busy=busy, default=default, prefix=prefix):
                        path.write_bytes(b"".join(prefix + line[2:] if line.rstrip(b"\r\n") in markers else line
                                                  for line in original.splitlines(keepends=True)))
                        self.assertEqual(self.orca_uploads(start)[0], 409)
                        self.assertEqual((self.u1.order, self.other.order), ([], []))
            path.write_bytes(original)
            self.assertEqual(self.orca_uploads(True)[0], 409 if busy else 201)
            self.assertEqual([k for k, _ in self.u1.order], ["upload"] if busy else ["upload", "gcode", "start"])
            self.assertEqual(self.other.order, [])
            self.u1.order.clear()

    def test_plain_gcode_with_indented_comments_can_still_print(self):
        with open(self.path, "a") as f:
            f.write("\n \t;  a note\n;\tu1control: cover fans\nG1 X5 ; a note\n")
        self.assertEqual(self.orca_uploads(True)[0], 201)
        self.assertEqual([k for k, _ in self.u1.order], ["upload", "start"])

    def test_missing_route_on_prepared_job_never_selects_the_default(self):
        self.assertEqual(self.run_setup(False).status, "success")
        self.ns["get_store"](self.cap).update({"active_printer": self.other.host, "host": self.other.host})
        path = Path(self.path)
        path.write_text(path.read_text().replace(self.ns["bridge"].route_line(self.u1.host, self.key), ""))
        for start in (True, False):
            self.assertEqual(self.orca_uploads(start)[0], 409)
        self.assertEqual((self.u1.order, self.other.order), ([], []))

    def test_storage_only_needs_one_valid_route(self):
        self.assertEqual(self.run_setup(True).status, "success")
        body = Path(self.path).read_text()
        bridge = self.ns["bridge"]
        route = bridge.route_line(self.u1.host, self.key)
        self.assertIn(route, body)
        for replacement in ("", route + "x", route + "\n" + bridge.route_line(self.other.host, self.key)):
            Path(self.path).write_text(body.replace(route, replacement))
            for start in (True, False):
                with self.subTest(route=replacement, start=start):
                    self.assertEqual(self.orca_uploads(start)[0], 409)
        self.assertEqual((self.u1.order, self.other.order), ([], []))

    def test_busy_resend_stays_stored_when_free_again(self):
        self.assertEqual(self.run_setup(shown_busy=False).status, "success")
        scripts = list(self.u1.scripts)
        self.assertEqual(scripts, [])
        printing(self.u1)
        result = self.run_setup(shown_busy=False)
        self.assertEqual(result.status, "success", result.message)
        self.assertIn(self.ns["agent"].STORED_ONLY, Path(self.path).read_text())
        idle(self.u1)
        self.assertEqual(self.run_setup(shown_busy=False).status, "success")
        self.assertEqual(self.orca_uploads(start=True)[0], 409)
        self.assertIn("part.gcode", self.u1.uploads)
        self.assertEqual((self.u1.scripts, self.u1.started), (scripts, []))

    def test_stored_job_cannot_be_redirected_to_direct_upload(self):
        self.assertEqual(self.run_setup(shown_busy=True).status, "success")
        self.orca.host.ui.create_window = mock.Mock(side_effect=AssertionError("unexpected second setup"))
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": self.u1.host}.get(k, ""))
        result = self.cap.execute(ctx)
        self.assertEqual(result.status, "failure")
        self.assertIn("busy", result.message)
        self.orca.host.ui.create_window.assert_not_called()
        self.assertEqual(self.u1.order, [])

    def test_resend_refuses_a_different_active_printer(self):
        self.assertEqual(self.run_setup(shown_busy=False).status, "success")
        store = self.ns["get_store"](self.cap)
        store.update({"active_printer": store.effective()["printers"][1]["host"]})
        result = self.run_setup(shown_busy=False)
        self.assertEqual(result.status, "failure")
        self.assertIn("printer address changed", result.message)

    def test_idle_shown_and_idle_still_prints_with_the_options_chosen(self):
        result = self.run_setup(shown_busy=False)
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(self.u1.scripts, [])
        self.assertEqual(self.orca_uploads(start=True)[0], 201)
        self.assertIn("BED_LEVEL=1", " ".join(self.u1.scripts))
        self.assertEqual([k for k, _ in self.u1.order], ["upload", "gcode", "start"])
        self.assertEqual(self.u1.started, ["part.gcode"])

    def test_idle_upload_consumes_the_setup_without_running_it(self):
        self.assertEqual(self.run_setup(False).status, "success")
        self.assertEqual(self.orca_uploads(False)[0], 201)
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual((self.u1.scripts, self.u1.started), ([], []))

    def test_incomplete_setup_cannot_fall_back_to_an_unprepared_print(self):
        self.assertEqual(self.run_setup(False).status, "success")
        path = Path(self.path)
        path.write_text(path.read_text().replace(self.ns["agent"].SETUP_DONE, ""))
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual((self.u1.scripts, self.u1.started), ([], []))

    def test_changed_setup_cannot_authorize_a_bridge_start(self):
        self.u1.task["extruder_map_table"] = [0, 1, 2, 3]
        self.assertEqual(self.run_setup(False).status, "success")
        self.u1.task["extruder_map_table"] = [1, 0, 2, 3]
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual((self.u1.scripts, self.u1.started), ([], []))
        self.u1.task["extruder_map_table"] = [0, 1, 2, 3]
        self.assertEqual(self.orca_uploads(True)[0], 409)   # no replay after refusal
        Path(self.path).write_text(SAMPLE)
        self.assertEqual(self.run_setup(False).status, "success")
        Path(self.path).write_bytes(b"; another file\n" + Path(self.path).read_bytes())
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual((self.u1.scripts, self.u1.started), ([], []))

    def test_preflight_enabled_after_common_setup_requires_new_confirmation_for_print(self):
        multiace(self.u1)
        self.assertEqual(self.run_setup(False).status, "success")
        self.ns["get_store"](self.cap).update({"multiace_preflight": True})
        self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual(self.u1.order, [])
        self.assertEqual(self.orca_uploads(False)[0], 201)
        self.assertEqual([k for k, _ in self.u1.order], ["upload"])

    def test_preflight_enabled_during_bridge_upload_stops_before_script(self):
        multiace(self.u1)
        self.assertEqual(self.run_setup(False).status, "success")
        original = self.u1.parse_upload

        def toggle(*args):
            self.ns["get_store"](self.cap).update({"multiace_preflight": True})
            return original(*args)
        with mock.patch.object(self.u1, "parse_upload", toggle):
            status, body = self.orca_uploads(True)
        self.assertEqual(status, 409, body)
        self.assertIn("multiACE", str(body))
        self.assertEqual([k for k, _ in self.u1.order], ["upload"])

    def test_another_window_enables_preflight_during_bridge_upload(self):
        multiace(self.u1)
        self.assertEqual(self.run_setup(False).status, "success")
        store = self.ns["get_store"](self.cap)
        original = self.u1.parse_upload

        def toggle(*args):
            type(store)(store.path).update({"multiace_preflight": True, "active_printer": self.other.host})
            return original(*args)
        with mock.patch.object(self.u1, "parse_upload", toggle):
            status, body = self.orca_uploads(True)
        self.assertEqual(status, 409, body)
        self.assertIn("multiACE", str(body))
        self.assertEqual([k for k, _ in self.u1.order], ["upload"])
        self.assertEqual(self.other.order, [])
        saved = type(store)(store.path).effective()
        self.assertTrue(saved["multiace_preflight"])
        self.assertEqual(saved["active_printer"], self.other.host)
        self.assertFalse(store.effective()["multiace_preflight"])

    def test_another_window_enables_preflight_in_direct_dialog(self):
        multiace(self.u1)
        store = self.ns["get_store"](self.cap)

        def toggle(*args, **kw):
            type(store)(store.path).update({"multiace_preflight": True})
            return dict(map={}, prefs={"bed_level": True}, purifier="auto", commands={"SET_PRINT_PREFERENCES"},
                        multiace=True, ace_mode="head")
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": self.u1.host}.get(k, ""))
        with mock.patch.dict(self.ns, open_setup=toggle):
            result = self.cap.execute(ctx)
        self.assertEqual(result.status, "failure")
        self.assertIn("multiACE", result.message)
        self.assertEqual(self.u1.order, [])
        self.assertTrue(type(store)(store.path).effective()["multiace_preflight"])

    def test_ace_mode_changed_during_upload_without_preflight(self):
        multiace(self.u1)
        self.assertEqual(self.run_setup(False).status, "success")
        original = self.u1.parse_upload

        def upload(*args):
            self.u1.extra["ace"] = ace_status(mode="multi")
            return original(*args)
        with mock.patch.object(self.u1, "parse_upload", upload):
            status, body = self.orca_uploads(True)
        self.assertEqual(status, 409, body)
        self.assertIn("multiACE", str(body))
        self.assertEqual([k for k, _ in self.u1.order], ["upload"])

    def test_bridge_checks_used_extruders_after_the_script(self):
        self.assertEqual(self.run_setup(False).status, "success")
        apply = fakes.apply_print_script

        def wrong_heads(task, script):
            apply(task, script)
            task["extruders_used"] = [False, False, False, True]
        with mock.patch.object(fakes, "apply_print_script", wrong_heads):
            self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual([k for k, _ in self.u1.order], ["upload", "gcode"])

    def test_level_changed_during_upload_or_ignored_by_printer(self):
        self.u1.task["auto_bed_leveling"] = True
        self.assertEqual(self.run_setup(False).status, "success")
        original = self.u1.parse_upload

        def upload(*args):
            self.u1.task["auto_bed_leveling"] = False
            return original(*args)
        with mock.patch.object(self.u1, "parse_upload", upload):
            self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertEqual((self.u1.scripts, self.u1.started), ([], []))
        Path(self.path).write_text(SAMPLE)
        self.assertEqual(self.run_setup(False).status, "success")
        with mock.patch.object(fakes, "apply_print_script", return_value=None):
            self.assertEqual(self.orca_uploads(True)[0], 409)
        self.assertTrue(self.u1.scripts)
        self.assertEqual(self.u1.started, [])

    def stored_never_started(self, result):
        self.assertEqual(result.status, "success", result.message)
        self.assertIn("nothing is started", result.message)
        self.assertEqual(self.u1.scripts, [])
        text = Path(self.path).read_text()
        self.assertIn(self.ns["agent"].STORED_ONLY, text)
        self.assertNotIn("print setup sent", text)
        self.assertFalse(self.ns["bridge"].has_preflight(self.path))   # no multiACE preparation at Print either
        idle(self.u1)   # free by the time OrcaSlicer uploads
        self.assertEqual(self.orca_uploads(start=False)[0], 201)   # Send: stored
        status, body = self.orca_uploads(start=True)                # Print: stored, never started
        self.assertEqual(status, 409, body)
        self.assertIn("print options and toolhead map were not sent", body.decode() if isinstance(body, bytes) else str(body))
        self.assertEqual((self.u1.started, self.u1.scripts), ([], []))
        self.assertIn("part.gcode", self.u1.uploads)

    def test_idle_shown_then_busy_at_the_check_then_free_is_never_started(self):
        """The other way round: chosen on an idle U1, busy at the check, free before OrcaSlicer's upload."""
        self.stored_never_started(self.run_setup(shown_busy=False, busy_at_check=True))

    def test_multiace_busy_shown_then_free_is_stored_never_started(self):
        """Review of 77a2954: multiACE files never get SETUP_DONE, so the bridge started them at Print once free."""
        multiace(self.u1)
        for preflight in (False, True):
            with self.subTest(preflight=preflight):
                Path(self.path).write_text(SAMPLE)
                self.u1.uploads.clear()
                self.ns["get_store"](self.cap).update({"multiace_preflight": preflight})
                self.stored_never_started(self.run_setup(shown_busy=True))

    def test_multiace_busy_shown_and_still_busy_is_stored_never_started(self):
        multiace(self.u1)
        for preflight in (False, True):
            with self.subTest(preflight=preflight):
                Path(self.path).write_text(SAMPLE)
                self.u1.uploads.clear()
                self.ns["get_store"](self.cap).update({"multiace_preflight": preflight})
                self.stored_never_started(self.run_setup(shown_busy=True, busy_at_check=True))

    def test_multiace_idle_shown_then_busy_at_the_check_then_free_is_never_started(self):
        multiace(self.u1)
        self.stored_never_started(self.run_setup(shown_busy=False, busy_at_check=True))

    def test_busy_only_at_preflight_stays_stored(self):
        self.ns["get_store"](self.cap).update({"multiace_preflight": True})
        multiace(self.u1)
        status = self.u1.status

        def snapshot():
            view = status()
            if self.u1.state == "printing":
                self.u1.state = "standby"
            return view

        with mock.patch.object(self.u1, "status", snapshot), \
                mock.patch(__name__ + ".printing", lambda fake: setattr(fake, "state", "printing")):
            result = self.run_setup(shown_busy=False, busy_at_check=True)
        self.assertEqual(self.u1.state, "standby")
        self.stored_never_started(result)

    def test_multiace_idle_shown_and_idle_is_as_before(self):
        """Safe sends stay: without the preflight Print starts it; with it, the preparation is left to the bridge."""
        multiace(self.u1)
        result = self.run_setup(shown_busy=False)
        self.assertEqual(result.status, "success", result.message)
        self.assertNotIn(self.ns["agent"].STORED_ONLY, Path(self.path).read_text())
        self.assertEqual(self.orca_uploads(start=True)[0], 201)
        self.assertEqual(self.u1.started, ["part.gcode"])
        Path(self.path).write_text(SAMPLE)
        self.ns["get_store"](self.cap).update({"multiace_preflight": True})
        result = self.run_setup(shown_busy=False)
        self.assertEqual(result.status, "success", result.message)
        self.assertIn("deferred to the upload", result.message)
        self.assertTrue(self.ns["bridge"].has_preflight(self.path))
        self.assertNotIn(self.ns["agent"].STORED_ONLY, Path(self.path).read_text())


class ConfirmedWhileBusyOnTheCloud(unittest.TestCase):
    """The same through Snapmaker Cloud: the print bridge sends to the account's U1 (a fake behind the cloud client)."""

    def setUp(self):
        self.u1 = fakes.FakePrinter()
        self.addCleanup(self.u1.close)
        multiace(self.u1)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        Path(self.path).write_text(SAMPLE)
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1",
                                               "slicing_pipeline_plugin": '"U1 print setup"'})
        self.ns = fakes.load_wheel(build_wheel())
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.ns["bridge"].DEFAULT_PORT = 0
        self.cap = self.ns["U1PrintSetup"]()
        self.store = self.ns["get_store"](self.cap)
        self.store.update({**CLOUD, "prefs": {"bed_level": True}, "remember_print_options": True})
        self.ns["sync_bridge"]()
        self.port, self.key = self.ns["_bridge"].port, self.ns["bridge_key"]()
        self.client = self.ns["Moonraker"](self.u1.host, "", timeout=10)
        self.client.hostname, self.client.remote, self.client.device_id = "Shop", True, "42"
        self.client.link = types.SimpleNamespace(sn=SN, since=12, identity=("global", "user@example.invalid", 12))
        patch = mock.patch("u1control.cloud_client", lambda cfg: self.client)
        patch.start()
        self.addCleanup(patch.stop)

    def run_setup(self, shown_busy, busy_at_check=False):
        reply = {**answer(None), "prefs": {"bed_level": True}, "shown_busy": shown_busy}

        def create(html, on_message=None, on_submit=None, **kw):
            if busy_at_check:
                printing(self.u1)
            w = PickerWindow(on_message, on_submit, reply)
            w.html = html
            return w
        self.orca.host.ui.create_window = create
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": "127.0.0.1:%d" % self.port,
                                                            "printhost_apikey": self.key}.get(k, ""))
        return self.cap.execute(ctx)

    def test_multiace_busy_shown_or_busy_at_the_check_is_stored_never_started(self):
        for preflight, shown_busy, busy_at_check in ((False, True, False), (True, True, False), (False, True, True),
                                                     (True, True, True), (False, False, True)):
            with self.subTest(preflight=preflight, shown_busy=shown_busy, busy_at_check=busy_at_check):
                Path(self.path).write_text(SAMPLE)
                idle(self.u1)
                self.u1.uploads.clear()
                self.store.update({"multiace_preflight": preflight})
                result = self.run_setup(shown_busy, busy_at_check)
                self.assertEqual(result.status, "success", result.message)
                self.assertIn(self.ns["agent"].STORED_ONLY, Path(self.path).read_text())
                idle(self.u1)
                status, body = post(self.port, self.key, Path(self.path).read_bytes(), True)
                self.assertEqual(status, 409, body)
                self.assertEqual((self.u1.started, self.u1.scripts), ([], []))
                self.assertIn("part.gcode", self.u1.uploads)   # stored through the cloud client

    def test_multiace_idle_shown_and_idle_still_starts(self):
        result = self.run_setup(shown_busy=False)
        self.assertEqual(result.status, "success", result.message)
        self.assertNotIn(self.ns["agent"].STORED_ONLY, Path(self.path).read_text())
        self.assertEqual(post(self.port, self.key, Path(self.path).read_bytes(), True)[0], 201)
        self.assertEqual(self.u1.started, ["part.gcode"])


class ConfirmedWhileBusyElsewhere(unittest.TestCase):
    """A saved printer picked in the print setup, not the preset's: U1 Control uploads it itself and never starts it."""

    def setUp(self):
        self.a, self.b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        multiace(self.b)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        Path(self.path).write_text(SAMPLE)
        self.orca = fakes.install_orca()
        self.ns = fakes.load_wheel(build_wheel())
        self.ns["bridge"].DEFAULT_PORT = 0
        self.addCleanup(fakes.unload_page, self, self.ns)
        self.cap = self.ns["U1PrintSetup"]()
        self.store = self.ns["get_store"](self.cap)
        self.store.update({"printers": [{"name": "Right", "host": self.b.host, "api_key": ""}]})

    def run_setup(self, shown_busy, busy_at_check=False):
        b = self.b

        class Window(PickerWindow):
            def post(self, data):
                if busy_at_check and "heads" in data and not self.done:   # busy from the answer on
                    printing(b)
                super().post(data)

        def create(html, on_message=None, on_submit=None, **kw):
            w = Window(on_message, on_submit, {**answer(1), "prefs": {"bed_level": True}, "shown_busy": shown_busy}, 1)
            w.html = html
            return w
        self.orca.host.ui.create_window = create
        ctx = types.SimpleNamespace(step="post", gcode_path=self.path, host="OctoPrint", output_name="part.gcode",
                                    config_value=lambda k: {"print_host": self.a.host}.get(k, ""))
        return self.cap.execute(ctx)

    def stored_never_started(self, result):
        self.assertEqual(result.status, "failure")   # stops OrcaSlicer's own upload to the preset's printer
        self.assertIn("nothing is started", result.message)
        self.assertIn("part.gcode", self.b.uploads)
        self.assertEqual((self.b.scripts, self.b.started, self.a.uploads), ([], [], {}))

    def test_multiace_busy_shown_then_free_is_stored_never_started(self):
        self.stored_never_started(self.run_setup(shown_busy=True))

    def test_multiace_busy_shown_and_still_busy_is_stored_never_started(self):
        self.stored_never_started(self.run_setup(shown_busy=True, busy_at_check=True))

    def test_multiace_idle_shown_then_busy_at_the_check_is_stored_never_started(self):
        self.stored_never_started(self.run_setup(shown_busy=False, busy_at_check=True))

    def test_multiace_with_its_preflight_needs_the_bridge(self):
        self.store.update({"multiace_preflight": True})
        result = self.run_setup(shown_busy=True)
        self.assertIn("use the U1 Control print bridge", result.message)
        self.assertEqual((self.b.scripts, self.b.started, self.b.uploads, self.a.uploads), ([], [], {}, {}))


class LevelingThenFilesPrint(unittest.TestCase):
    def setUp(self):
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        self.fake.task["auto_bed_leveling"] = False   # what the firmware holds after any print ends
        self.replies = []
        self.svc = Service(self.replies.append, log=lambda m: None)
        self.addCleanup(self.svc.close)
        self.svc.set_target(Target(self.fake.host))

    def run_cmd(self, rid, cmd, args):
        self.svc.submit(rid, cmd, args, self.svc.generation)
        self.assertTrue(wait_for(lambda: any(m.get("id") == rid for m in self.replies)))
        return next(m for m in self.replies if m.get("id") == rid)

    def test_files_cannot_start_with_a_partial_swapped_map(self):
        self.fake.task["extruder_map_table"] = [1, 0]
        args = {"path": "gcodes/b.gcode", "bed_level": False}
        self.assertIn("toolhead map", self.run_cmd(1, "print_file", args)["error"])
        self.assertIn("toolhead map", self.run_cmd(2, "print_file", {**args, "extruder_map": [1, 0]})["error"])
        multiace(self.fake)
        self.assertIn("toolhead map", self.run_cmd(3, "print_file", args)["error"])
        self.assertEqual(self.fake.order, [])

    def test_missing_stale_or_non_boolean_level_cannot_start(self):
        for i, value in enumerate((None, True, 0, "false")):
            args = {"path": "gcodes/b.gcode"}
            if value is not None:
                args["bed_level"] = value
            self.assertIn("Auto bed leveling", self.run_cmd(i + 1, "print_file", args)["error"])
        self.fake.task.pop("auto_bed_leveling")
        self.assertIn("error", self.run_cmd(5, "print_file", {"path": "gcodes/b.gcode", "bed_level": False}))
        self.assertEqual(self.fake.order, [])

    def test_turned_on_while_idle_then_that_file_starts_with_nothing_else_sent(self):
        reply = self.run_cmd(1, "preferences", {"prefs": {"bed_level": True}})
        self.assertNotIn("error", reply)
        self.assertEqual(len(self.fake.scripts), 1)
        self.assertIn("SET_PRINT_PREFERENCES BED_LEVEL=1", self.fake.scripts[0])
        self.assertNotIn("FLOW_CALIBRATE", self.fake.scripts[0])   # only what was changed
        reply = self.run_cmd(2, "print_file", {"path": "gcodes/b.gcode", "bed_level": True})
        self.assertNotIn("error", reply)
        self.assertEqual(self.fake.started, ["b.gcode"])
        self.assertEqual(len(self.fake.scripts), 1)   # Start print sends no print options or map of its own

    def test_refused_while_the_u1_is_busy(self):
        with_machine(self.fake, "PRINTING")
        with self.assertRaises(PrinterError):
            self.svc.cmd_preferences({"bed_level": True})
        self.assertEqual(self.fake.scripts, [])


if __name__ == "__main__":
    unittest.main()
