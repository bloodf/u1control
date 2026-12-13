"""Fable review fixes in the plugin's host glue (U1-007, -031, -033, -035, -048, -071, -080, -081, -025's page sign-in,
ORG-001). The built wheel against a fake orca module; printers are plain stand-ins or bridges on 127.0.0.1. Nothing
talks to a real U1 or Snapmaker Cloud.
Run: python3 -m unittest tests/test_fable_host.py -v"""

import json
import os
import sys
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tests")]

import fakes  # noqa: E402
from test_review_cov_plugin import Base, Client, ScriptWindow, printer_status  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402

TWO = [{"name": "Left", "host": "10.0.0.5", "api_key": "a"}, {"name": "Right", "host": "10.0.0.6", "api_key": "b"}]


class Language(Base):
    def test_orcaslicer_253_gives_its_language_in_app_info(self):   # ORG-001
        vars(self.orca.host).pop("app_language", None)   # 2.5.3 has none
        self.orca.app_lang = "pt_BR"
        self.assertEqual(self.ns["_host_language"](), "pt_BR")

        def off_ui_thread():
            raise RuntimeError("app_info must be called on the main thread")
        self.orca.host.app_info = off_ui_thread
        self.assertEqual(self.ns["_host_language"](), "pt_BR")   # the last one read

    def test_app_info_without_a_language_falls_back_to_app_language(self):
        self.orca.host.app_info = lambda: {"version": "2.5.0"}
        self.orca.host.app_language = lambda: "de_DE"
        self.assertEqual(self.ns["_host_language"](), "de_DE")


class SecondWindow(Base):
    """U1-007: a second OrcaSlicer window finds the bridge port held by the first window's bridge."""

    def first_window_bridge(self):
        ns = self.ns
        ns["get_store"](None).update({"printers": TWO})   # several U1s: the bridge is wanted
        first = ns["bridge"].Bridge(0, ns["bridge_key"], lambda *a, **k: {"name": "x"}, ns["_storage"](),
                                    log=lambda m: None).start()   # same storage folder: same key file
        self.addCleanup(first.stop)
        ns["bridge"].DEFAULT_PORT = first.port   # this wheel load's module only
        return first

    def test_the_first_windows_bridge_serves_the_second(self):
        first = self.first_window_bridge()
        self.assertEqual(self.ns["bridge_problem"](), "")
        self.assertIsNone(self.ns["_bridge"])   # this window's own did not bind
        self.assertTrue(self.logs("another OrcaSlicer window runs it"))
        plan = self.ns["host_plan"](self.ns["get_store"](None).effective())
        self.assertEqual(plan[1]["print_host"], "127.0.0.1:%d" % first.port)
        self.assertEqual(plan[1]["printhost_apikey"], self.ns["bridge_key"]())

    def test_another_program_on_the_port_is_said_as_such(self):
        import socket
        other = socket.socket()
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        self.addCleanup(other.close)
        self.ns["get_store"](None).update({"printers": TWO})
        self.ns["bridge"].DEFAULT_PORT = other.getsockname()[1]
        with mock.patch.object(self.ns["bridge"], "serves", return_value=False):   # a socket that never answers HTTP
            problem = self.ns["bridge_problem"]()
        self.assertIn("another program uses port %d" % other.getsockname()[1], problem)
        self.assertNotIn("allow its network access", problem)

    def test_serves_needs_the_bridge_and_the_key(self):
        first = self.first_window_bridge()
        bridge = self.ns["bridge"]
        self.assertTrue(bridge.serves(self.ns["bridge_key"](), first.port))
        self.assertFalse(bridge.serves("wrong-key", first.port))
        first.stop()
        self.assertFalse(bridge.serves(self.ns["bridge_key"](), first.port, timeout=0.5))


class SetupWindowMultiace(Base):
    """U1-033: multiACE switched on or off on the U1 while the print setup window is open."""

    def setUp(self):
        super().setUp()
        self.windows = []
        lines, _ = self.ns["gcode"].read(self.sample())
        self.filaments = self.ns["gcode"].filaments(lines, self.ns["gcode"].settings(lines))

    def sample(self):
        path = os.path.join(self.storage, "part.gcode")
        with open(path, "w") as f:
            f.write(SAMPLE)
        return path

    def ask(self, status, opened_ace, answer):
        from test_multiace_nozzle import ace_status
        heads = self.ns["u1"].summarize(printer_status())["heads"]
        mapping = {} if opened_ace else self.ns["u1"].auto_map(self.filaments, heads)

        def script(w):
            w.on_message({"refresh": True})
            wait_for(lambda: any("heads" in m for m in w.posted))
            w.on_submit(answer)

        def create(html, on_message=None, on_submit=None, **kw):
            w = ScriptWindow(on_message, on_submit, script)
            self.windows.append(w)
            return w
        self.orca.host.ui.create_window = create
        client = Client(status={**printer_status(), **({"ace": ace_status(mode="head")} if status else {})})
        return self.ns["ask_setup"]({"name": "part"}, None, self.filaments, heads, mapping, {}, "auto", client,
                                    {"multiace": opened_ace}, "auto", "10.0.0.1")

    def test_multiace_switched_on_drops_the_map(self):
        out = self.ask(status=True, opened_ace=False, answer={"map": {"0": 1}})
        self.assertEqual(out["map"], {})
        self.assertTrue(out["multiace"])
        self.assertIn(True, [m.get("multiace") for m in self.windows[0].posted])   # told without saved printers too

    def test_multiace_switched_off_maps_the_filaments(self):
        out = self.ask(status=False, opened_ace=True, answer={"map": {}, "acknowledged": ["material:1:1"]})
        self.assertEqual(out["map"], self.ns["u1"].auto_map(self.filaments, out["heads"]))
        self.assertTrue(out["map"])
        self.assertFalse(out["multiace"])


class Scripts(Base):
    def test_sync_heads_to_project_says_a_failure(self):   # U1-035
        cap = self.ns["SyncHeadsToProject"]()
        with mock.patch.dict(self.ns, {"on_ui_thread": lambda fn: Client(status=printer_status()),
                                       "sync_project": mock.Mock(side_effect=TimeoutError("OrcaSlicer did not answer in time"))}):
            result = cap.execute()
        self.assertEqual((result.status, result.message), ("skipped", "Couldn't update the project filaments"))
        self.assertTrue(self.logs("OrcaSlicer did not answer in time"))
        with mock.patch.dict(self.ns, {"on_ui_thread": lambda fn: Client(status=printer_status()),
                                       "migrated_overrides": mock.Mock(side_effect=self.ns["settings"].Busy("held"))}):
            self.assertEqual(cap.execute().status, "skipped")

    def test_forgetting_a_preset_never_makes_spoolers_folder(self):   # U1-048
        data = os.path.join(self.storage, "data")
        spooler = os.path.join(data, "spooler")
        match = {"remembered_key": "PLA|Generic", "keys": ["PLA|Generic"], "candidates": []}
        view = {"heads": [{"loaded": True, "type": "PLA"}], "rfid": []}
        remembered = []
        with mock.patch.dict(self.ns, {"spooler_dir": lambda: spooler, "head_match": lambda *a: match,
                                       "_match_context": lambda bound: {"printer": "U1", "names": []}}), \
                mock.patch.object(self.ns["filmatch"], "remember", lambda path, *a: remembered.append(path)):
            self.ns["pick_preset"](view, None, 0, None)
            self.assertEqual(remembered, [])
            own = os.path.join(self.ns["_storage"](), self.ns["filmatch"].MATCHES_FILE)
            with open(own, "w") as f:
                f.write("{}")
            self.ns["pick_preset"](view, None, 0, None)
        self.assertEqual(remembered, [own, own])
        self.assertFalse(os.path.exists(spooler))

    def test_a_failed_preset_read_is_read_again(self):   # U1-081
        path = os.path.join(self.storage, "My PLA.json")
        with open(path, "w") as f:
            json.dump({"filament_id": "P123"}, f)
        preset = {"inherits": "", "file": path}
        real_open, failures = open, [PermissionError(13, "shared")]

        def flaky(p, *a, **k):
            if p == path and failures:
                raise failures.pop()
            return real_open(p, *a, **k)
        with mock.patch.dict(self.ns, {"linked_preset": lambda name, presets: preset, "open": flaky}):
            self.assertEqual(self.ns["linked_filament_id"]({"orca_preset": "My PLA"}, []), "")
            self.assertEqual(self.ns["linked_filament_id"]({"orca_preset": "My PLA"}, []), "P123")

    def test_the_multiace_preflight_hint_has_no_expert_mode(self):   # U1-071
        i18n = self.ns["i18n"]
        self.addCleanup(i18n.use, "en")
        note = self.ns["multiace_preflight"].TEXT["note"]
        for lang in i18n.LANGUAGES:
            i18n.use(lang)
            text = i18n.tr(note)
            for word in ("Expert", "Especialista", "Experto", "Experte", "专家", "eksperck", "Expert", "эксперт"):
                self.assertNotIn(word, text, lang)


class Agent(Base):
    def test_a_refused_connect_still_ends_the_last_one(self):   # U1-080
        agent = self.ns["U1Agent"]()
        agent.client, stopped = object(), []
        real = agent.disconnect_printer
        agent.disconnect_printer = lambda: stopped.append(1) or real()
        params = types.SimpleNamespace(host="", password="", port="", dev_id="dev")
        self.assertEqual(agent.connect_printer(params), self.ns["ERR_INVALID_HANDLE"])
        self.assertEqual(stopped, [1])
        self.assertIsNone(agent.client)


class CloudSignIn(Base):
    """U1-025: Settings > Snapmaker Cloud's email-code route through the page."""

    def test_send_code_then_sign_in_with_the_code(self):
        calls = []
        account = types.SimpleNamespace(signed_in=False, region="global", origins=(),
                                        api_origin=lambda region: "https://api.example",
                                        send_code=lambda email, region: calls.append(("send", email, region)),
                                        sign_in_code=lambda email, code, region: calls.append(("code", email, code, region)),
                                        sign_in=lambda *a: calls.append(("password",)))
        page = self.page()
        page.post_message = lambda m: page.posted.append(m)
        with mock.patch.dict(self.ns, {"cloud_account": lambda: account, "cloud_use": lambda cfg: None,
                                       "cloud_account_view": lambda a: {"signed_in": True}}), \
                mock.patch.object(self.ns["moonraker"], "ask_host_wide", lambda *a, **k: None):
            page._cloud("cloud_send_code", {"id": 1, "email": "me@example.com"})
            self.assertTrue(wait_for(lambda: any(m.get("id") == 1 for m in page.posted)))
            page._cloud("cloud_sign_in", {"id": 2, "email": "me@example.com", "code": "123456"})
            self.assertTrue(wait_for(lambda: any(m.get("id") == 2 for m in page.posted)))
        replies = {m["id"]: m for m in page.posted if m.get("type") == "reply"}
        self.assertEqual(replies[1]["result"], {"sent": True})
        self.assertEqual(replies[2]["result"], {"signed_in": True})
        self.assertEqual(calls, [("send", "me@example.com", "global"), ("code", "me@example.com", "123456", "global")])


if __name__ == "__main__":
    unittest.main()
