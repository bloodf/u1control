"""External print setup. Test both registration orders without loading another plugin."""
import json
from pathlib import Path
import sys
import tempfile
import types
from unittest import mock

import fakes
from test_automagic import PluginBase


class ExternalSetup(PluginBase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.config = self.path / "settings.json"
        self.preset = {"name": "Snapmaker U1", "printer_model": "Snapmaker U1",
                       "slicing_pipeline_plugin": ["Other", "U1 print setup"]}

    def activate(self):
        orca, ns = self.load(storage=str(self.path), preset=self.preset)
        self.addCleanup(fakes.unload_page, self, ns)
        ns["U1Control"]().register_capabilities()
        return orca, ns, ns["U1ControlPage"]()

    def test_same_names_no_longer_collide_in_either_order(self):
        # Set & Send 1.0.12 declares both names. Keep both out of the host registry.
        self.config.write_text(json.dumps({"external_print_setup": True}))
        orca, ns, page = self.activate()
        other = {"U1 print setup", "Check U1 connection"}
        names = [cap().get_name() for cap in orca.registered]
        for order in (names + list(other), list(other) + names):
            self.assertEqual(len(order), len(set(order)), order)
        for keep in ("U1ControlPage", "U1Agent", "SyncHeadsToProject", "SetUpU1Control"):
            self.assertIn(ns[keep], orca.registered)
        self.assertIsNone(ns["pipeline_state"]())
        self.assertTrue(page._config_message()["external_setup_active"])
        self.assertEqual(self.preset["slicing_pipeline_plugin"], ["Other", "U1 print setup"])

    def test_default_legacy_settings_and_invalid_flags_keep_our_names(self):
        self.config.write_text('{"external_print_setup": "true"}')
        orca, ns, page = self.activate()
        self.assertFalse(page._config()["external_print_setup"])
        self.assertFalse(page._config_message()["external_setup_active"])
        for cap in ("U1PrintSetup", "CheckConnection"):
            self.assertEqual(orca.registered.count(ns[cap]), 1)
        self.assertTrue(ns["pipeline_state"]()["on"])
        self.assertNotIn("external_print_setup", ns["settings"].automagic_values())

    def test_no_automatic_edits_in_either_mode_or_while_a_restart_is_pending(self):
        orca, ns, page = self.activate()
        previous = list(orca.registered)
        self.preset["slicing_pipeline_plugin"] = ["Other"]
        store = page._settings()
        for mode in ("automagic", "expert"):
            cfg = store.update({"mode": mode, "external_print_setup": True, "host": "192.0.2.4",
                                "auto_add_pipeline": True, "bridge_used": True})
            self.assertIsNone(ns["ensure_pipeline"](cfg))
            self.assertIsNone(ns["host_plan"](cfg))
            self.assertFalse(ns["bridge_wanted"](cfg))
            self.assertEqual(orca.registered, previous, "registration is fixed for this session")
            self.assertFalse(page._config_message()["external_setup_active"])
        self.assertEqual((orca.process_calls, orca.printer_calls), ([], []))
        self.assertTrue(json.loads(self.config.read_text())["external_print_setup"])

    def test_pending_choice_stops_previously_queued_edits_and_print_setup(self):
        orca, ns, page = self.activate()
        self.preset["slicing_pipeline_plugin"] = ["Other"]
        options = page._settings().update({"host": "192.0.2.4"})
        process, host = ns["pipeline_plan"](options), ns["host_plan"](options)
        self.assertIsNotNone(process)
        self.assertIsNotNone(host)
        page._settings().update({"external_print_setup": True})
        ns["apply_pipeline"](process)
        ns["apply_host"](host)
        self.assertEqual((orca.process_calls, orca.printer_calls), ([], []))
        context = types.SimpleNamespace(host="Moonraker", config_value=lambda _: "192.0.2.4")
        with mock.patch.object(ns["Moonraker"], "__init__", side_effect=AssertionError("no printer")), \
                self.assertRaisesRegex(ns["PrinterError"], "external"):
            ns["U1PrintSetup"]()._postprocess(context)

    def test_registration_stays_in_the_same_mode_until_reload(self):
        orca, ns, page = self.activate()
        first = list(orca.registered)
        page._settings().update({"external_print_setup": True})
        orca.registered.clear()
        ns["U1Control"]().register_capabilities()
        self.assertEqual(orca.registered, first)
        message = page._config_message()
        self.assertFalse(message["external_setup_active"])
        self.assertTrue(message["settings"]["external_print_setup"])

    def test_peer_change_between_staging_and_commit_cancels_both_edits(self):
        self.preset["slicing_pipeline_plugin"] = ["Other"]
        self.config.write_text(json.dumps({"host": "192.0.2.4"}))
        orca, ns, page = self.activate()
        peer = ns["settings"].Store(str(self.config))
        for kind, tag in (("process", "pipeline"), ("printer", "host")):
            with self.subTest(kind=kind):
                peer.update({"external_print_setup": False})
                plan = ns[tag + "_plan"](page._config())
                self.assertIsNotNone(plan)
                api = getattr(orca.host.preset, kind)
                tx = api.begin_update("")
                stage = tx.set
                def switch(key, value):
                    stage(key, value)
                    peer.update({"external_print_setup": True})
                tx.set = switch
                with mock.patch.object(api, "begin_update", return_value=tx):
                    self.assertIsNone(ns["apply_" + tag](plan))
                self.assertEqual((orca.process_calls, orca.printer_calls), ([], []))
                self.assertTrue(page._config_message()["settings"]["external_print_setup"])
                self.assertFalse(ns["_" + tag + "_done"])

    def test_cloud_does_not_substitute_the_saved_lan_host_or_another_windows_bridge(self):
        self.config.write_text(json.dumps({"host": "192.0.2.4", "snapmaker_cloud": True,
                                          "cloud_printer": {"sn": "QA01", "id": "42", "name": "Fixture", "owner": "a" * 64}}))
        orca, ns, page = self.activate()
        for elsewhere in ("", "window", "program"):
            with self.subTest(elsewhere=elsewhere), mock.patch.dict(ns, _bridge=None, _bridge_elsewhere=elsewhere):
                self.assertIsNone(ns["host_plan"](page._config()))
        self.assertEqual(orca.printer_calls, [])

    def test_another_window_can_change_the_lan_destination_while_an_edit_is_queued(self):
        self.config.write_text(json.dumps({"host": "192.0.2.4"}))
        orca, ns, page = self.activate()
        plan = ns["host_plan"](page._config())
        self.assertEqual(plan[1]["print_host"], "192.0.2.4")
        peer = ns["settings"].Store(str(self.config))
        peer.update({"host": "192.0.2.5"})
        self.assertIsNone(ns["apply_host"](plan))
        self.assertFalse(orca.printer_calls)
        self.assertEqual(ns["host_plan"](page._config())[1]["print_host"], "192.0.2.5")

    def test_changed_process_is_never_overwritten_by_a_pending_edit(self):
        orca, ns, page = self.activate()
        self.preset["slicing_pipeline_plugin"] = ["Other"]
        options = page._config()
        plan = ns["pipeline_plan"](options)
        self.assertIsNotNone(plan)
        process = orca.host.preset.process
        other = process.begin_update("")
        other.target_name = "Unrelated process"
        with mock.patch.object(process, "begin_update", return_value=other):
            self.assertIsNone(ns["apply_pipeline"](plan))
        self.assertEqual((orca.process_calls, orca.notifications), ([], []))
        self.assertEqual(ns["ensure_pipeline"](options), plan[0], "original can be selected again")

    def test_early_activation_reads_the_install_folder_when_storage_is_not_ready(self):
        self.config.write_text(json.dumps({"external_print_setup": True}))
        orca, ns = self.load(storage=str(self.path), preset=self.preset)
        self.addCleanup(fakes.unload_page, self, ns)
        with mock.patch.object(orca.host.plugin, "storage", side_effect=RuntimeError("not ready")), \
                mock.patch.object(sys.modules[ns["U1Control"].__module__],
                                  "_package_storage", return_value=str(self.path)):
            ns["U1Control"]().register_capabilities()
        self.assertNotIn(ns["U1PrintSetup"], orca.registered)
        self.assertNotIn(ns["CheckConnection"], orca.registered)

    def test_reset_restores_both_names_only_after_a_real_reload(self):
        self.config.write_text(json.dumps({"external_print_setup": True, "bridge_used": True}))
        orca, ns, page = self.activate()
        self.assertNotIn(ns["U1PrintSetup"], orca.registered)
        normal = page._settings().update({"external_print_setup": False})
        self.assertFalse(ns["bridge_wanted"](normal))
        self.assertIsNone(ns["host_plan"](normal))
        self.assertIsNone(ns["pipeline_plan"](normal))
        self.assertTrue(page._config_message()["external_setup_active"])
        ns["leave_mesh"]()
        new_orca, new, new_page = self.activate()
        self.assertIn(new["U1PrintSetup"], new_orca.registered)
        self.assertIn(new["CheckConnection"], new_orca.registered)
        self.assertFalse(new_page._config_message()["external_setup_active"])

    def test_external_setup_never_sends_through_our_upload_paths(self):
        self.config.write_text(json.dumps({"external_print_setup": True, "bridge_used": True}))
        _, ns, _ = self.activate()
        agent = ns["U1Agent"]()
        calls = []
        job = self.path / "job.gcode"
        job.write_text("G28\n")
        with mock.patch.object(agent, "_job_client", side_effect=AssertionError("no printer")) as client, \
                mock.patch.object(sys.modules[ns["U1Control"].__module__], "bridge_key", side_effect=AssertionError("no bridge")):
            with self.assertRaises(ns["bridge"].Refused) as caught:
                ns["_bridge_upload"](str(job), "job.gcode", 1, True)
            self.assertIn("external", str(caught.exception).lower())
            for action in (agent.start_send_gcode_to_sdcard, agent.start_local_print_with_record):
                self.assertNotEqual(action(types.SimpleNamespace(project_name="part"), lambda *a: calls.append(a), None, None), ns["OK"])
                self.assertIn("external", calls[-1][-1].lower())
            client.assert_not_called()
        self.assertFalse(ns["_send_rows"]()[0][1])

    def test_unavailable_storage_does_not_offer_an_unsavable_option(self):
        orca, ns = self.load()
        orca.host.plugin.storage = lambda: ""
        page = ns["U1ControlPage"]()
        self.assertIsNone(page._config_message().get("external_setup_active"))
