"""plugin.py edge cases and error paths (review coverage): host calls that raise, bad input from the page and the
print setup window, file-system errors, and the printer agent's job entry points. The built wheel against a fake
orca module; printers are FakePrinter on 127.0.0.1 or plain stand-ins. Nothing talks to a real U1."""

import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
from test_u1control import SAMPLE, wait_for  # noqa: E402

WHEEL = pathlib.Path(ROOT, "dist", "u1control_any.whl")


def _artifact():
    if WHEEL.exists():
        return str(WHEEL)
    import build
    return str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))


class Boom(Exception):
    pass


def boom(*a, **k):
    raise Boom("host gone")


def printer_status(state="standby"):
    """A U1's status objects as FakePrinter serves them, without a server."""
    return fakes.FakePrinter.status(types.SimpleNamespace(state=state, task=fakes.task_config(), tags={}, extra={}))


class ScriptWindow:
    """A print setup window driven by `script(window)` on its own thread, started once ask_setup polls is_open (the
    window is in place by then)."""

    def __init__(self, on_message, on_submit, script):
        self.on_message, self.on_submit, self.script, self.open, self.posted = on_message, on_submit, script, True, []
        self.started = False

    def is_open(self):
        if not self.started:
            self.started = True
            threading.Thread(target=self.script, args=(self,), daemon=True).start()
        return self.open

    def close(self):
        self.open = False

    def post(self, data):
        self.posted.append(data)


class Client:
    """A Moonraker stand-in: answers from `status`, records calls, raises what `fail` names."""

    def __init__(self, status=None, fail=(), address="10.0.0.9", base="http://10.0.0.9"):
        self.status, self.fail, self.calls = status or {}, set(fail), []
        self.address, self.base = address, base

    def _do(self, name, value=None):
        self.calls.append(name)
        if name in self.fail:
            raise Boom(name)
        return value

    def query(self, objects):
        return self._do("query", self.status)

    def gcode(self, script, timeout=None):
        return self._do("gcode:" + script)

    def gcode_commands(self):
        return self._do("gcode_commands", frozenset())

    def print_start(self, name):
        return self._do("print_start:" + name)

    def metadata(self, name):
        return self._do("metadata", {"estimated_time": 42, "thumbnails": []})

    def request(self, method, path):
        return self._do("request:" + path)

    def ws_call(self, method, params, timeout=None):
        return self._do("ws:" + method)

    def info(self):
        return self._do("info", {"software_version": "1.0"})

    def cancel(self):
        return self._do("cancel")

    def resume(self):
        return self._do("resume")

    def pause(self):
        return self._do("pause")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _artifact()

    def setUp(self):
        self.storage = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.storage, ignore_errors=True)
        self.orca = fakes.install_orca(storage=self.storage)
        for attempt in range(2):   # the lead may rebuild the wheel meanwhile
            try:
                self.ns = fakes.load_wheel(self.artifact)
                break
            except Exception:
                if attempt:
                    raise
        self.logged = []
        self.ns["log"] = lambda m: self.logged.append(str(m))
        self.addCleanup(self._shutdown)

    def _shutdown(self):
        ns = self.ns
        ns["stop_bridge"]()
        ns["stop_link"]()
        if ns["_service"] is not None:
            ns["_service"].close()
            ns["_service"] = None

    def page(self):
        page = self.ns["U1ControlPage"]()
        page.posted = []
        return page

    def logs(self, text):
        return any(text in m for m in self.logged)


# ---------------------------------------------------------------------------------------------------- module helpers
class ModuleHelpers(Base):
    def test_asset_missing_from_package_raises_file_not_found(self):
        with mock.patch.object(self.ns["pkgutil"], "get_data", return_value=None):
            with self.assertRaises(FileNotFoundError):
                self.ns["_asset"]("app.html")

    def test_asset_from_source_tree_when_not_packaged(self):
        self.ns["__package__"] = ""
        self.ns["__file__"] = os.path.join(ROOT, "src", "u1control", "plugin.py")
        self.assertTrue(self.ns["_asset"]("icon.png").startswith(b"\x89PNG"))
        self.assertIn("<html", self.ns["_asset"]("app.html").lower())

    def test_ui_read_on_device_thread_replays_kept_error(self):
        ns = self.ns
        with self.assertRaises(ValueError):
            ns["ui_read"]("x", lambda: (_ for _ in ()).throw(ValueError("no u1")), lambda: "fb")
        ns["_device"].page = True
        try:
            with self.assertRaisesRegex(ValueError, "no u1"):
                ns["ui_read"]("x", lambda: "never", lambda: "fb")
        finally:
            ns["_device"].page = False

    def test_ui_read_on_device_thread_returns_last_value_or_fallback(self):
        ns = self.ns
        self.assertEqual(ns["ui_read"]("y", lambda: 7, lambda: 0), 7)
        ns["_device"].page = True
        try:
            self.assertEqual(ns["ui_read"]("y", lambda: 8, lambda: 0), 7)
            self.assertEqual(ns["ui_read"]("unknown", lambda: 8, lambda: "fb"), "fb")
        finally:
            ns["_device"].page = False

    def test_device_page_is_built_once_per_key(self):
        ns, built = self.ns, []
        real = ns["page_html"]
        ns["page_html"] = lambda *a, **k: built.append(1) or real(*a, **k)
        first = ns["device_page"]()
        self.assertIs(ns["device_page"](), first)
        self.assertEqual(len(built), 1)

    def test_device_message_while_unloading_replies_with_an_error(self):
        sent = []
        self.ns["to_pages"] = lambda m, tab=None: sent.append(m)
        self.ns["device_message"]({"type": "cmd", "id": 5})
        self.ns["device_message"]({"type": "cmd"})          # no id: nobody waits
        self.ns["device_message"]("not a dict")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["id"], 5)
        self.assertIn("U1 Control tab", sent[0]["error"])

    def test_reply_for_a_stopped_bridge_page_is_dropped(self):
        got = []
        rid = self.ns["pagehost"].REPLY_PREFIX + "1"
        self.ns["to_pages"]({"type": "reply", "id": rid}, got.append)
        self.ns["to_pages"]({"type": "reply", "id": 3}, got.append)
        self.assertEqual(got, [{"type": "reply", "id": 3}])

    def test_camera_video_goes_only_to_the_pages_that_show_it(self):
        tab, device = [], []
        ns = self.ns
        channel = types.SimpleNamespace(push=lambda m: device.append(m))   # falsy, as for a broadcast: the tab gets it too
        video, frame = {"type": "video", "data": "AA=="}, {"type": "frame"}
        for watching, to_tab, to_device in (({"tab"}, 1, 0), ({"device"}, 0, 1), ({"tab", "device"}, 1, 1), (set(), 0, 0)):
            with self.subTest(watching=watching), \
                    mock.patch.dict(ns, {"_bridge": types.SimpleNamespace(pages=types.SimpleNamespace(channel=channel)),
                                         "_service": types.SimpleNamespace(camera_pages=lambda w=watching: w)}):
                tab.clear(), device.clear()
                ns["to_pages"](video, tab.append)
                self.assertEqual((len(tab), len(device)), (to_tab, to_device))
                ns["to_pages"](frame, tab.append)
                self.assertEqual((tab[-1], device[-1]), (frame, frame))

    def test_host_language_attribute_or_raising_call(self):
        ns = self.ns
        vars(self.orca.host).pop("app_info", None)   # a pre-release build: app_language only
        self.orca.host.app_language = "de_DE"   # an attribute, not a call
        self.assertEqual(ns["_host_language"](), "de_DE")
        self.orca.host.app_language = boom
        self.assertEqual(ns["_host_language"](), "de_DE")   # kept from the last answer
        self.orca.host.app_language = lambda: ""
        self.assertEqual(ns["_host_language"](), "de_DE")
        ns["_device"].page = True
        try:
            self.assertEqual(ns["_host_language"](), "de_DE")
        finally:
            ns["_device"].page = False

    def test_use_language_survives_unreadable_settings(self):
        self.ns["get_store"] = boom
        self.ns["use_language"](object())
        self.assertTrue(self.logs("language: settings not readable"))

    def test_log_never_raises_on_a_console_that_cant_encode(self):
        raw = io.BytesIO()
        err = io.TextIOWrapper(raw, encoding="ascii", errors="strict")
        with mock.patch.object(sys, "stderr", err):
            ns = fakes.load_wheel(self.artifact)
            ns["log"]("a → b")
            err.flush()
        self.assertIn(b"a ? b", raw.getvalue())

    def test_storage_or_raise_without_folder(self):
        self.orca.host.plugin.storage = lambda: ""
        with self.assertRaisesRegex(RuntimeError, "no storage folder"):
            self.ns["_storage_or_raise"]()

    def test_storage_raising_is_logged_and_empty(self):
        self.orca.host.plugin.storage = boom
        self.assertEqual(self.ns["_storage"](), "")
        self.assertTrue(self.logs("no storage folder"))

    def test_service_without_storage_keeps_ledger_in_memory(self):
        self.orca.host.plugin.storage = lambda: ""
        svc = self.ns["service"]()
        self.assertIsNone(svc.ledger.store)
        self.assertTrue(self.logs("print ledger stays in memory"))

    def test_start_link_twice_returns_the_same_link(self):
        svc = self.ns["service"](lambda m: None)
        self.assertIs(self.ns["service"](), svc)   # no publish: the first one stays
        with mock.patch.object(self.ns["peers"], "data_root", return_value=self.storage):
            link = self.ns["start_link"]()
        self.assertIsNotNone(link)
        self.assertIs(svc.peers, link)
        self.assertIs(self.ns["start_link"](), link)

    def test_start_link_without_data_root(self):
        with mock.patch.object(self.ns["peers"], "data_root", return_value=""):
            self.assertIsNone(self.ns["start_link"]())
        self.assertTrue(self.logs("no OrcaSlicer data folder"))

    def test_get_store_falls_back_to_capability_config(self):
        self.orca.host.plugin.storage = boom
        cap = self.orca.pages.PagesPluginCapabilityBase()
        store = self.ns["get_store"](cap)
        store.update({"printer_name": "Bench"})
        self.assertIn("Bench", json.loads(cap.get_config())["u1_settings"]["printer_name"])
        self.assertTrue(self.logs("using the plugin config"))

    def test_package_storage_only_for_an_installed_wheel(self):
        data = os.path.join(self.storage, "data")
        plugins = os.path.join(data, "orca_plugins")
        where = lambda *parts: self.ns["_package_storage"](os.path.join(plugins, *parts, "u1control", "plugin.py"))
        cloud = ("_subscribed", "user", "key", "__whl_extracted__")
        self.assertEqual(where(*cloud), "")   # no system/ beside it: not OrcaSlicer's data folder
        os.makedirs(os.path.join(data, "system"))
        kept = os.path.join(plugins, "plugin_data")
        self.assertEqual(where(*cloud), os.path.join(kept, "_subscribed", "user", "key"))
        self.assertEqual(where("u1control_any.whl", "__whl_extracted__"), os.path.join(kept, "u1control_any"))
        for parts in (("u1control",), ("__whl_extracted__",), ("_subscribed", "user", "__whl_extracted__"),
                      ("a", "b", "c", "__whl_extracted__")):
            with self.subTest(parts=parts):
                self.assertEqual(where(*parts), "")
        self.assertEqual(self.ns["_package_storage"](), "")   # this wheel is imported from its zip

    def test_without_any_storage_settings_wait_in_memory_for_the_tab(self):
        for storage in (boom, lambda: ""):
            for cap in (None, object()):   # object(): orca.base, which has no plugin config
                with self.subTest(storage=storage, cap=cap):
                    self.ns["_store"], self.ns["_mem_store"] = None, None
                    self.orca.host.plugin.storage = storage
                    self.ns["get_store"](cap).update({"host": "192.0.2.10"})
                    self.assertIsNone(self.ns["_store"])
                    self.assertEqual(self.ns["get_store"]().effective()["host"], "192.0.2.10")   # kept meanwhile
                    page = self.page()
                    store = self.ns["get_store"](page)
                    self.assertIs(self.ns["_store"], store)
                    self.assertIsNone(self.ns["_mem_store"])
                    self.assertEqual(store.effective()["host"], "192.0.2.10")
                    self.assertEqual(json.loads(page.get_config())["u1_settings"]["host"], "192.0.2.10")

    def test_settings_in_memory_that_cant_be_saved_are_said(self):
        self.orca.host.plugin.storage = boom
        self.ns["get_store"](None).update({"host": "192.0.2.10"})
        page = self.page()
        page.save_config = boom
        self.assertIs(self.ns["get_store"](page), self.ns["_store"])
        self.assertTrue(self.logs("is lost (host gone)"))

    def test_get_store_without_a_capability_uses_the_loaded_tab(self):
        self.orca.host.plugin.storage = boom
        page = self.page()
        page.on_load()
        self.ns["_store"] = None   # as if nothing had asked yet
        self.ns["get_store"](None).update({"host": "192.0.2.10"})
        self.assertIsNotNone(self.ns["_store"])
        self.assertEqual(json.loads(page.get_config())["u1_settings"]["host"], "192.0.2.10")

    def test_a_network_address_not_remembered_never_stops_the_search_or_the_guide(self):
        def busy(*a):
            raise self.ns["settings"].Busy("another window")
        store = self.ns["get_store"](None)
        self.ns["remember_origins"] = busy
        self.assertTrue(self.ns["allow_search"](store, True))
        self.assertTrue(self.ns["guide_actions"]()["use_printer"]({"typed": "192.0.2.10"})["ok"])
        self.assertEqual(store.effective()["host"], "192.0.2.10")
        self.assertEqual(len([m for m in self.logged if "network permission: can't remember" in m]), 2)

    def test_cap_config_bad_json_or_not_a_dict(self):
        cap = types.SimpleNamespace(get_config=lambda: "{not json")
        self.assertEqual(self.ns["_cap_config"](cap), {})
        cap = types.SimpleNamespace(get_config=lambda: None)
        self.assertEqual(self.ns["_cap_config"](cap), {})
        cap = types.SimpleNamespace(get_config=lambda: "[1, 2]")
        self.assertEqual(self.ns["_cap_config"](cap), {})

    def test_run_off_thread_times_out(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        with self.assertRaises(self.ns["PrinterError"]):
            self.ns["run_off_thread"](gate.wait, timeout=0.05)

    def test_later_result_times_out(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        with self.assertRaises(self.ns["PrinterError"]):
            self.ns["Later"](gate.wait).result(timeout=0.05)

# ---------------------------------------------------------------------------------------------------- the U1 Control tab
class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.p = self.page()

    def replies(self, rid=None):
        return [m for m in self.p.posted if m.get("type") == "reply" and (rid is None or m.get("id") == rid)]

    def test_icon_falls_back_to_temp_folder_without_storage(self):
        self.orca.host.plugin.storage = boom
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, tmp, ignore_errors=True)
        self.ns["_temp_base"] = lambda: tmp
        path = self.p.get_icon()
        self.assertEqual(path, os.path.join(tmp, "u1control-icon.png"))
        self.assertTrue(self.logs("icon: no storage folder"))

    def test_icon_unwritable_everywhere_is_empty(self):
        missing = os.path.join(self.storage, "gone", "deeper")
        self.orca.host.plugin.storage = lambda: missing
        self.ns["_temp_base"] = lambda: missing
        self.assertEqual(self.p.get_icon(), "")
        self.assertTrue(self.logs("icon: can't write"))

    def test_default_config_and_ui(self):
        self.assertEqual(self.p.get_default_config(), {})
        html = self.p.get_ui()
        self.assertIn('"mode": "app"', html)

    def test_non_dict_message_is_ignored(self):
        self.p.handle(["hello"])
        self.p.handle(None)
        self.assertEqual(self.p.posted, [])

    def test_hello_from_device_page_skips_auto_pipeline(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        self.ns["get_store"](self.p).update({"host": fake.host})
        ran = []
        self.p._auto_pipeline = lambda: ran.append(1)
        self.p.handle({"type": "hello", "id": 1}, browser=True)
        self.assertEqual(ran, [])
        self.assertTrue(any(m.get("type") == "config" for m in self.p.posted))
        self.p.handle({"type": "hello", "id": 2})
        self.assertEqual(ran, [1])

    def test_file_changes_require_the_pages_selection_generation(self):
        svc = self.ns["service"]()
        with mock.patch.object(svc.jobs, "put") as enqueue:
            rid = 0
            for cmd in ("delete", "move", "rename", "mkdir", "print_file", "timelapse_delete"):
                for gen in (None, True, "2"):
                    rid += 1
                    self.p.handle({"type": "cmd", "cmd": cmd, "gen": gen, "id": rid})
                    enqueue.assert_not_called()
                    self.assertIn("selected printer changed", self.replies(rid)[0]["error"])
            self.p.handle({"type": "cmd", "cmd": "delete", "gen": svc.generation, "id": 91, "args": {"path": "gcodes/a.gcode"}})
            enqueue.assert_called_once_with((91, "delete", {"path": "gcodes/a.gcode"}, svc._snapshot()))

    def test_sync_project_job_failure_says_so(self):
        svc = self.ns["service"]()
        svc.last_view = {"heads": [], "rfid": []}
        self.ns["sync_project"] = boom
        self.p.handle({"type": "sync_project", "id": 4})
        self.assertTrue(wait_for(lambda: self.replies(4)))
        self.assertEqual(self.replies(4)[0]["result"]["problems"], 1)
        self.assertTrue(self.logs("project sync failed"))

    def test_sync_project_while_another_preset_edit_runs(self):
        svc = self.ns["service"]()
        svc.last_view = {"heads": [], "rfid": []}
        lock = self.ns["_presets_lock"]
        lock.acquire()
        self.addCleanup(lock.release)
        self.p.handle({"type": "sync_project"})   # the RFID auto-sync: a notice, no reply
        self.assertIn("Another preset update", self.p.posted[-1]["text"])

    def test_preset_pick_runs_pick_then_lists_matches(self):
        self.ns["service"]().last_view = {"heads": [], "rfid": []}
        picks = []
        self.ns["pick_preset"] = lambda view, bound, head, name, overrides: picks.append((head, name))
        self.ns["preset_matches"] = lambda view, bound, overrides: [{"head": 0}]
        self.p.handle({"type": "preset_pick", "id": 6, "head": 0, "name": 12})
        self.assertTrue(wait_for(lambda: self.replies(6)))
        self.assertEqual(picks, [(0, "12")])   # a name is always text
        self.assertEqual(self.replies(6)[0]["result"], {"matches": [{"head": 0}]})

    def test_preset_pick_forget_passes_none(self):
        picks = []
        self.ns["pick_preset"] = lambda view, bound, head, name, overrides: picks.append(name)
        self.ns["preset_matches"] = lambda *a: []
        self.p.handle({"type": "preset_pick", "id": 6, "head": 0, "name": None})
        self.assertTrue(wait_for(lambda: self.replies(6)))
        self.assertEqual(picks, [None])

    def test_preset_matches_error_is_replied(self):
        self.ns["preset_matches"] = boom
        self.p.handle({"type": "preset_matches", "id": 7})
        self.assertTrue(wait_for(lambda: self.replies(7)))
        self.assertIn("host gone", self.replies(7)[0]["error"])

    def test_preset_matches_from_device_page_without_ui_queue_is_tab_only(self):
        self.p.handle({"type": "preset_matches", "id": 8}, browser=True)
        self.assertIn("U1 Control tab", self.replies(8)[0]["error"])

    def test_active_printer_blank_or_not_text_changes_nothing(self):
        for value in (None, "   ", 5):
            self.p.handle({"type": "active_printer", "value": value})
        self.assertEqual(self.ns["get_store"](self.p).raw().get("active_printer", ""), "")
        self.assertEqual([m["type"] for m in self.p.posted[-2:]], ["config", "selection_changed"])

    def test_save_settings_without_a_usable_u1_reports_connect_error(self):
        self.p._auto_pipeline = lambda: None
        self.p.handle({"type": "save_settings", "id": 9, "settings": {"printer_name": "Bench"}})
        result = self.replies(9)[0]["result"]
        self.assertTrue(result["saved"])
        self.assertIn("connect_error", result)

    def test_select_survives_remember_origins_failing(self):
        self.ns["get_store"](self.p).update({"host": "10.0.0.9"})
        self.ns["remember_origins"] = boom
        self.p._select(self.ns["service"]())
        self.assertTrue(self.logs("network permission: can't remember"))

    def test_config_message_without_choices(self):
        self.ns["get_store"](self.p).update({"printers": [{"name": "A", "host": "10.0.0.1", "api_key": "k"}]})
        self.p._choices = boom
        msg = self.p._config_message()
        self.assertEqual(msg["settings"]["printer_choices"], [])
        self.assertEqual(msg["settings"]["printers"][0]["api_key"], "••••")
        self.assertTrue(self.logs("printer choices not read"))

    def test_background_job_error_is_logged_and_lock_released(self):
        self.assertTrue(self.p._background(boom))
        lock = self.ns["_presets_lock"]
        self.assertTrue(wait_for(lambda: self.logs("preset update failed")))
        self.assertTrue(wait_for(lambda: lock.acquire(blocking=False)))
        lock.release()

    def test_auto_pipeline_survives_both_plans_raising(self):
        self.ns["pipeline_plan"] = boom
        self.ns["host_plan"] = boom
        self.p._auto_pipeline()
        self.assertTrue(wait_for(lambda: any(m.get("type") == "config" for m in self.p.posted)))
        self.assertTrue(self.logs("auto-add U1 print setup failed"))
        self.assertTrue(self.logs("printer preset address not checked"))

    def test_auto_pipeline_host_write_failing_says_how_to_add_it(self):
        ns = self.ns
        ns["pipeline_plan"] = lambda cfg: None
        ns["host_plan"] = lambda cfg: ("U1", {"print_host": "10.0.0.9"}, ns["HOST_ADDED"])
        ns["apply_host"] = boom
        self.p._auto_pipeline()
        self.assertTrue(wait_for(lambda: any("Wi-Fi icon" in m.get("text", "") for m in self.p.posted)))
        self.assertTrue(self.logs("printer preset address not set"))

    def test_auto_pipeline_while_busy_offers_both_plans_again(self):
        ns = self.ns
        ns["_pipeline_done"].add("proc")
        ns["_host_done"].add(("U1", "h", "n"))
        ns["pipeline_plan"] = lambda cfg: ("proc", "v")
        ns["host_plan"] = lambda cfg: ("U1", {"print_host": "h"}, "n")
        lock = ns["_presets_lock"]
        lock.acquire()
        self.addCleanup(lock.release)
        ns["get_store"](self.p).update({"mode": "expert", "auto_add_pipeline": True})
        self.p._auto_pipeline()
        self.assertNotIn("proc", ns["_pipeline_done"])
        self.assertNotIn(("U1", "h", "n"), ns["_host_done"])
        self.assertEqual(self.p.posted[-1]["type"], "config")

    def test_lifecycle_device_selected_and_project_opened(self):
        ran = []
        self.p._auto_pipeline = lambda: ran.append(1)
        self.p.on_lifecycle_event(self.orca.LifecycleEvent.DeviceSelected, types.SimpleNamespace())
        self.assertEqual(self.p.posted[-1], {"type": "selection_changed"})
        self.assertEqual(ran, [])
        self.p.on_lifecycle_event(self.orca.LifecycleEvent.ProjectOpened, types.SimpleNamespace())
        self.assertEqual(ran, [1])

    def test_unknown_message_type_does_nothing(self):
        self.p.handle({"type": "bogus", "id": 1})
        self.assertEqual(self.p.posted, [])

    def test_save_settings_starts_or_stops_the_bridge_before_the_preset_pass(self):   # review r3
        order = []
        # Restoring the entire module dictionary would discard the service created during Save.
        with mock.patch.multiple("u1control", sync_bridge=lambda: order.append("bridge"), bridge_wanted=lambda cfg: True,
                                 bridge_problem=lambda: "port 8766 not opened"):
            self.p._auto_pipeline = lambda: order.append("pipeline")
            self.p.handle({"type": "save_settings", "id": 3, "settings": {"snapmaker_cloud": True}})
        self.assertEqual(order, ["bridge", "pipeline"])   # a cloud U1 chosen: the preset pass sees the running bridge
        self.assertIn("port 8766 not opened", [m.get("text") for m in self.p.posted if m["type"] == "notice"])

    def test_save_settings_from_device_page_skips_auto_pipeline(self):
        ran = []
        self.p._auto_pipeline = lambda: ran.append(1)
        self.p.handle({"type": "save_settings", "id": 2, "settings": {"printer_name": "Bench"}}, browser=True)
        self.assertTrue(self.replies(2)[0]["result"]["saved"])
        self.assertEqual(ran, [])

    def test_lifecycle_other_preset_does_nothing(self):
        ran = []
        self.p._auto_pipeline = lambda: ran.append(1)
        self.p.on_lifecycle_event(self.orca.LifecycleEvent.PresetSelected, types.SimpleNamespace(msg="filament"))
        self.assertEqual((ran, self.p.posted), ([], []))

    def test_on_load_survives_weakref_link_and_bridge_failures(self):
        ns = self.ns
        ns["weakref"] = types.SimpleNamespace(ref=mock.Mock(side_effect=TypeError("no weakref")))
        ns["start_link"] = boom
        ns["sync_bridge"] = boom
        self.p.on_load()
        for text in ("Plugin settings link off", "Spooler discovery not started", "print bridge not started"):
            self.assertTrue(self.logs(text), text)

# ---------------------------------------------------------------------------------------------------- preset plans, bridge
class PlanAndBridgeTests(Base):
    U1 = {"printer_model": "Snapmaker U1"}

    def setUp(self):
        super().setUp()
        self.orca = fakes.install_orca(storage=self.storage, preset=dict(self.U1))
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda m: self.logged.append(str(m))

    def test_apply_pipeline_survives_notification_failure(self):
        self.orca.host.ui.push_notification = boom
        self.assertEqual(self.ns["apply_pipeline"](("P", "U1 print setup")), "P")
        self.assertEqual(self.orca.process_calls[-1][1], {"slicing_pipeline_plugin": "U1 print setup"})
        self.assertTrue(self.logs("notification failed"))

    def test_bridge_plan_sets_octoprint_host_type(self):
        ns = self.ns
        ns["_bridge"] = types.SimpleNamespace(port=8766, stop=lambda: None)
        cfg = {"auto_add_pipeline": True, "printers": [{"host": "a"}, {"host": "b"}]}
        name, values, notice = ns["host_plan"](cfg)
        self.assertEqual(values["host_type"], "octoprint")
        self.assertEqual(values["print_host"], ns["bridge"].address(8766))
        self.assertEqual(notice, ns["BRIDGE_ADDED"])
        self.assertIsNone(ns["host_plan"](cfg))   # once per preset and address per session

    def test_preset_on_bridge_without_known_u1_has_no_plan(self):
        self.orca = fakes.install_orca(storage=self.storage, preset={**self.U1, "print_host": "127.0.0.1:8766"})
        ns = fakes.load_wheel(self.artifact)
        self.assertIsNone(ns["host_plan"]({"auto_add_pipeline": True, "printers": []}))

    def test_apply_host_leaves_a_switched_preset_alone(self):
        ns = self.ns
        ns["_host_done"].add(("Other", "h", "n"))
        self.assertIsNone(ns["apply_host"](("Other", {"print_host": "h"}, "n")))
        self.assertNotIn(("Other", "h", "n"), ns["_host_done"])
        self.assertEqual(self.orca.printer_calls, [])

    def test_apply_host_survives_notification_failure(self):
        self.orca.host.ui.push_notification = boom
        name = self.orca.host.preset_bundle().current_printer_preset().name
        store = self.ns["get_store"](None)
        store.update({"host": "10.0.0.9"})
        plan = self.ns["host_plan"](store.effective())
        self.assertEqual(plan[:3], (name, {"print_host": "10.0.0.9"}, self.ns["HOST_ADDED"]))
        self.assertEqual(self.ns["apply_host"](plan), name)
        self.assertEqual(self.orca.printer_calls, [{"print_host": "10.0.0.9"}])
        self.assertTrue(self.logs("notification failed"))

    def test_direct_address_on_bridge_with_unreadable_settings(self):
        self.ns["get_store"] = boom
        self.assertEqual(self.ns["direct_address"]("127.0.0.1:8766", "k"), ("", ""))
        self.assertTrue(self.logs("print bridge: no default U1"))

    def bridge_failure(self, stage, *, receipt=None, accepted=False, status=None, reason="timed out", start=True):
        ns = self.ns
        left, right = "left.invalid", "right.invalid"
        store = ns["get_store"](None)
        store.data.update(active_printer=left, printers=[{"name": "Left", "host": left, "api_key": "qa-marker"},
                                                        {"name": "Right", "host": right, "api_key": ""}])
        error = reason if isinstance(reason, ns["PrinterError"]) else ns["PrinterError"](reason)
        error.status = status
        calls, effects = [], []

        def call(op, result=None):
            calls.append(op)
            if op == "upload":
                store.data["active_printer"] = right
            if op != "query" and (op != stage or accepted):
                effects.append(op)
            if op == stage:
                raise error
            return result

        client = Client(address=left)
        client.query = lambda objects: call("query", {})
        client.upload = lambda path, name, **kw: call("upload", receipt)
        client.print_start = lambda name: call("start")
        ns["Moonraker"] = mock.Mock(return_value=client)
        ns["bridge_key"] = lambda: "bridge-marker"
        path = os.path.join(self.storage, "part.gcode")
        pathlib.Path(path).write_text(SAMPLE, encoding="utf-8")
        self.logged.clear()
        with self.assertRaises(ns["bridge"].Refused) as caught:
            ns["_bridge_upload"](path, "part.gcode", 1, start)
        self.assertEqual(caught.exception.status, 502)
        ns["Moonraker"].assert_called_once_with(left, "qa-marker", timeout=10)
        self.assertEqual(calls, {"query": ["query"], "upload": ["query", "upload"],
                                 "start": ["query", "upload", "query", "start"]}[stage])
        self.assertEqual(effects, (["upload"] if stage == "start" else []) + ([stage] if accepted else []))
        message = str(caught.exception)
        self.assertIn("Left", message)
        self.assertNotIn("Right", message)
        return message

    def test_bridge_upload_printer_error_is_refused_502(self):
        self.assertIn("file was not sent", self.bridge_failure("query"))
        lost = self.bridge_failure("upload", accepted=True, start=False)
        self.assertIn("file may have arrived", lost)
        self.assertIn("No print start was requested", lost)
        self.assertIn("timed out", lost)
        self.assertNotIn("send again", lost)
        self.assertTrue(self.logs("timed out"))
        self.assertFalse(self.logs("did not take"))
        self.assertEqual(lost, self.bridge_failure("upload", start=False))

    def test_bridge_unconfirmed_receipt_does_not_repeat_start_or_advice(self):
        error = self.ns["moonraker"].UploadUnconfirmed("bad receipt qa-marker")
        message = self.bridge_failure("upload", accepted=True, reason=error)
        self.assertEqual(message.count("file may have arrived"), 1)
        self.assertIn("No print start was requested", message)
        self.assertIn("bad receipt", message)
        self.assertNotIn("qa-marker", message)
        self.assertNotIn("send again", message)

    def test_bridge_lost_start_reply_does_not_invite_a_second_print(self):
        item = {"path": "part.gcode", "root": "gcodes"}
        lost = self.bridge_failure("start", receipt={"item": item}, accepted=True)
        self.assertEqual(lost, self.bridge_failure("start", receipt={"result": {"item": item}}))
        self.assertIn("confirmed receipt of the file", lost)
        self.assertIn("Printing may already be in progress", lost)
        self.assertIn("do not repeat", lost)
        self.assertNotIn("send again", lost)
        self.assertFalse(self.logs("did not take"))
        for receipt in ({}, {"item": {**item, "path": "other.gcode"}}, {"item": {**item, "root": "config"}},
                        {"item": item, "error": "failed"}):
            message = self.bridge_failure("start", receipt=receipt)
            self.assertIn("File delivery was not confirmed", message)
            self.assertIn("Printing may already be in progress", message)

    def test_bridge_refusal_keeps_the_reason_without_echoing_a_key_or_url(self):
        for stage in ("upload", "start"):
            message = self.bridge_failure(stage, status=409, reason="busy qa-marker bridge-marker https://left.invalid/private")
            self.assertIn("refused", message)
            self.assertIn("HTTP 409", message)
            self.assertIn("busy", message)
            self.assertNotIn("Printing may already", message)
            for value in ("qa-marker", "bridge-marker", "left.invalid", "/private"):
                self.assertNotIn(value, message)
                self.assertFalse(self.logs(value))

    def test_bridge_uncertain_start_is_localized(self):
        self.ns["i18n"].use("pt-BR")
        message = self.bridge_failure("start", accepted=True)
        self.assertIn("impressão pode estar em andamento", message)
        self.assertIn("não repita", message)
        self.assertNotIn("envie de novo", message)

    def test_sync_bridge_stops_an_unwanted_bridge(self):
        stopped = threading.Event()
        self.ns["_bridge"] = types.SimpleNamespace(port=8766, stop=stopped.set)
        self.ns["sync_bridge"]()
        self.assertIsNone(self.ns["_bridge"])
        self.assertTrue(stopped.wait(2))

    def test_pipeline_state_unreadable_is_none(self):
        self.orca.host.preset_bundle = boom
        self.assertIsNone(self.ns["_pipeline_state"]())
        self.assertTrue(self.logs("reading the slicing pipeline failed"))


# ---------------------------------------------------------------------------------------------------- U1 print setup
class PrintSetupTests(Base):
    def setUp(self):
        super().setUp()
        self.fake = fakes.FakePrinter()
        self.addCleanup(self.fake.close)
        fd, self.path = tempfile.mkstemp(suffix=".gcode")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        with open(self.path, "w") as f:
            f.write(SAMPLE)
        self.cap = self.ns["U1PrintSetup"]()

    def ctx(self, **kw):
        return types.SimpleNamespace(**{"step": "post", "gcode_path": self.path, "host": "OctoPrint",
                                        "output_name": "part.gcode",
                                        "config_value": lambda k: {"print_host": self.fake.host}.get(k, ""), **kw})

    def test_name_default_config_and_other_steps(self):
        self.assertEqual(self.cap.get_name(), "U1 print setup")
        self.assertEqual(self.cap.get_default_config(), {})
        self.assertEqual(self.cap.execute(self.ctx(step="brim")).status, "skipped")

    def test_not_a_u1_gcode_is_left_alone(self):
        with open(self.path, "w") as f:
            f.write("; generated by PrusaSlicer\nG1 X1\n")
        result = self.cap.execute(self.ctx())
        self.assertEqual(result.status, "success")
        self.assertIn("not a Snapmaker U1", result.message)
        with open(self.path) as f:
            self.assertEqual(f.read(), "; generated by PrusaSlicer\nG1 X1\n")

    def test_without_print_setup_window_mapping_warnings_refuse(self):
        self.ns["get_store"](self.cap).update({"mode": "expert", "print_dialog": False})
        with mock.patch.object(self.ns["u1"], "mapping_warnings", return_value=["T1 holds PETG"]):
            result = self.cap.execute(self.ctx())
        self.assertEqual(result.status, "failure")
        self.assertIn("T1 holds PETG", result.message)
        self.assertEqual((self.fake.scripts, self.fake.started), ([], []))

    def test_destination_changes_during_the_final_read(self):
        config = {"print_host": self.fake.host}
        client = mock.Mock()

        def query(objects):
            config["print_host"] = "192.0.2.10"
            return self.fake.status()

        client.query.side_effect = query
        with self.assertRaisesRegex(self.ns["PrinterError"], "printer address changed"):
            self.ns["_still_valid"](self.ctx(config_value=config.get), self.fake.host, client, [], {})
        client.query.assert_called_once()

    def test_resend_to_another_printer_while_the_presets_printer_is_busy(self):
        busy = fakes.FakePrinter(state="printing")
        self.addCleanup(busy.close)
        with open(self.path, "a") as f:
            f.write("\n" + self.ns["agent"].SETUP_DONE + "\n")
        self.ns["get_store"](self.cap).update({"printers": [{"name": "B", "host": self.fake.host, "api_key": ""}],
                                               "active_printer": self.fake.host})
        result = self.cap.execute(self.ctx(config_value=lambda k: {"print_host": busy.host}.get(k, "")))
        # OrcaSlicer would upload to the busy preset, not the idle U1 whose status was read.
        self.assertEqual(result.status, "failure", result.message)
        self.assertIn("printer address changed", result.message)
        self.assertEqual((self.fake.order, busy.order), ([], []))

    def test_a_raising_cancel_check_counts_as_not_cancelled(self):
        seen, real = [], self.ns["open_setup"]

        def wrapped(*a, **k):
            seen.append(a[11]())
            return real(*a, **k)
        self.ns["open_setup"] = wrapped
        result = self.cap.execute(self.ctx(cancelled=boom))
        self.assertEqual(seen, [False])
        self.assertEqual(result.status, "success", result.message)

# ---------------------------------------------------------------------------------------------------- print setup helpers
class SetupHelperTests(Base):
    def test_known_commands_unreadable_service_is_none(self):
        class Svc:
            @property
            def target(self):
                raise Boom("gone")
        self.ns["_service"] = Svc()
        self.addCleanup(self.ns.__setitem__, "_service", None)
        self.assertIsNone(self.ns["known_commands"]("10.0.0.9"))
        self.assertTrue(self.logs("command list of the tab not read"))

    def test_printer_commands_unreadable_offers_basic_options(self):
        self.assertEqual(self.ns["printer_commands"](Client(fail={"gcode_commands"})), frozenset())
        self.assertTrue(self.logs("command list not read"))

    def test_setup_pa_without_stored_values_reads_nothing(self):
        client = Client()
        self.assertEqual(self.ns["setup_pa"]([], {0: {"pa": None}, 1: None}, client), {})
        self.assertEqual(client.calls, [])

    def test_setup_pa_unreadable_nozzles(self):
        self.assertEqual(self.ns["setup_pa"]([], {0: {"pa": {"0.4": 0.03}}}, Client(fail={"query"})), {})
        self.assertTrue(self.logs("nozzle diameters not read"))

    def test_setup_pa_reads_nozzles_once(self):
        client = Client(status={"configfile": {"settings": {}}})
        with mock.patch.object(self.ns["u1"], "stored_pa", return_value={0: 0.03}) as stored:
            self.assertEqual(self.ns["setup_pa"]([{"index": 0}], {0: {"pa": {"0.4": 0.03}}}, client), {0: 0.03})
        self.assertEqual(client.calls, ["query"])
        stored.assert_called_once()

    def test_setup_spools_unreadable(self):
        self.ns["_service"] = types.SimpleNamespace(spool_names=boom)
        self.addCleanup(self.ns.__setitem__, "_service", None)
        self.assertEqual(self.ns["setup_spools"]("10.0.0.9"), {})
        self.assertTrue(self.logs("spool names not read"))

    def test_open_setup_without_stored_pa_when_its_read_fails(self):
        ns, got = self.ns, {}
        ns["setup_pa"] = boom
        ns["ask_setup"] = lambda job, cancelled, filaments, heads, mapping, offered, purifier, client, extras, lang, host: \
            got.update(extras) or {"map": {}}
        view = ns["u1"].summarize(printer_status())
        options = ns["get_store"](None).effective()
        out = ns["open_setup"](ns["get_store"](None), options, view, "10.0.0.9", Client(), SAMPLE.split("\n"),
                               ns["gcode"].settings(SAMPLE.split("\n")), [], {}, {}, "part", None)
        self.assertEqual(got["pa"], {})
        self.assertEqual(out["commands"], frozenset())
        self.assertTrue(self.logs("stored pressure advance not offered"))

    def _svc(self, host):
        svc = types.SimpleNamespace(target=types.SimpleNamespace(ident=self.ns["usage"].printer_ident(host)),
                                    cmd_spools=lambda: ["spool"], _bound=lambda *a: contextlib.nullcontext())
        svc._snapshot = lambda: (1, None, svc.target)
        self.ns["_service"] = svc
        self.addCleanup(self.ns.__setitem__, "_service", None)
        return svc

    def test_setup_command_runs_on_the_tab_service(self):
        self._svc("10.0.0.9")
        window, refreshed = ScriptWindow(None, None, None), []
        self.ns["_run_setup_command"](window, "10.0.0.9", {"cmd": "spools", "id": 3}, lambda: refreshed.append(1),
                                      threading.Event())
        self.assertEqual(window.posted, [{"type": "reply", "id": 3, "result": ["spool"]}])
        self.assertEqual(refreshed, [1])

    def test_setup_command_unknown_or_bad_args(self):
        window = ScriptWindow(None, None, None)
        for msg in ({"cmd": "home", "id": 1}, {"cmd": "spools", "id": 2, "args": [1]}):
            self.ns["_run_setup_command"](window, "h", msg, lambda: None, threading.Event())
        self.assertEqual([r["error"] for r in window.posted], ["unknown command"] * 2)

    def test_setup_command_after_the_window_was_answered_does_nothing(self):
        stop, window, ran = threading.Event(), ScriptWindow(None, None, None), []
        stop.set()
        self._svc("10.0.0.9").cmd_spools = lambda: ran.append(1)
        self.ns["_run_setup_command"](window, "10.0.0.9", {"cmd": "spools", "id": 1}, lambda: None, stop)
        self.assertEqual((window.posted, ran), ([], []))

    def test_setup_command_answered_meanwhile_is_not_posted(self):
        stop, window = threading.Event(), ScriptWindow(None, None, None)
        self._svc("10.0.0.9").cmd_spools = lambda: stop.set()
        self.ns["_run_setup_command"](window, "10.0.0.9", {"cmd": "spools", "id": 1}, lambda: None, stop)
        self.assertEqual(window.posted, [])

    def test_setup_command_reply_to_a_closed_window(self):
        self._svc("10.0.0.9")
        window = types.SimpleNamespace(post=boom)
        refreshed = []
        self.ns["_run_setup_command"](window, "10.0.0.9", {"cmd": "spools", "id": 1}, lambda: refreshed.append(1),
                                      threading.Event())
        self.assertEqual(refreshed, [1])
        self.assertTrue(self.logs("print setup reply not shown"))

    def test_show_settings_tab_without_tab_or_failing(self):
        self.ns["show_settings_tab"]()   # no tab loaded: nothing
        self.ns["_page_ref"] = boom
        self.ns["show_settings_tab"]()
        self.assertTrue(self.logs("Plugin settings not opened"))

    def test_clean_answer_not_a_dict_is_cancelled(self):
        for answer in (None, "x", [1], {"cancelled": True}):
            with self.assertRaises(self.ns["Cancelled"]):
                self.ns["_clean_answer"](answer, [], {}, [], {}, "auto", True)

    def test_clean_answer_drops_out_of_range_and_unknown_slots(self):
        heads = self.ns["u1"].summarize(printer_status())["heads"]
        out = self.ns["_clean_answer"]({"map": {"0": 1, "x": 1, "5": 9, "1": True, "7": 2}, "remember": "yes"},
                                       [], {0: 0, 1: 1}, heads, {}, "auto", False)
        self.assertEqual(out["map"], {0: 1, 1: 1})
        self.assertFalse(out["remember"])   # not a bool: the default

    def test_post_top_view_to_a_closed_window(self):
        ready, stop = threading.Event(), threading.Event()
        ready.set()
        later = self.ns["Later"](lambda: {"paths": []})
        self.ns["_post_top_view"](types.SimpleNamespace(post=boom), later, ready, stop)
        self.assertTrue(self.logs("top view not shown"))

    def test_post_top_view_stops_when_answered_before_ready(self):
        ready, stop, window = threading.Event(), threading.Event(), ScriptWindow(None, None, None)
        stop.set()
        self.ns["_post_top_view"](window, self.ns["Later"](boom), ready, stop)
        self.assertEqual(window.posted, [])
        self.assertTrue(self.logs("top view not drawn"))

    def test_still_valid_refuses_a_changed_address(self):
        ctx = types.SimpleNamespace(config_value=lambda k: "10.0.0.8")
        with self.assertRaisesRegex(self.ns["PrinterError"], "address changed"):
            self.ns["_still_valid"](ctx, "10.0.0.9", Client(), [], {})


# ---------------------------------------------------------------------------------------------------- the print setup window
class AskSetupTests(Base):
    def setUp(self):
        super().setUp()
        self.view = self.ns["u1"].summarize(printer_status())
        self.windows = []

    def window(self, script):
        def create(html, on_message=None, on_submit=None, **kw):
            w = ScriptWindow(on_message, on_submit, script)
            w.html = html
            self.windows.append(w)
            return w
        self.orca.host.ui.create_window = create

    def ask(self, client, printers=(), cancelled=None, **extras):
        return self.ns["ask_setup"]({"name": "part"}, cancelled, [], self.view["heads"], {}, {}, "auto", client,
                                    {"printers": list(printers), **extras}, "auto", "10.0.0.1")

    def test_page_too_big_is_shown_without_its_thumbnail(self):
        self.ns["WEBVIEW_PAGE_LIMIT"] = 0
        self.window(lambda w: w.on_submit({"map": {}}))
        self.ns["ask_setup"]({"name": "part", "thumbnail": "QUJD"}, None, [], self.view["heads"], {}, {}, "auto",
                             Client(), {}, "auto", "10.0.0.1")
        self.assertTrue(self.logs("G-code thumbnail makes the page"))
        self.assertNotIn("QUJD", self.windows[0].html)

    def test_page_too_big_is_shown_without_its_plate_preview(self):
        self.ns["SETUP_PAGE_LIMIT"] = 0
        self.window(lambda w: w.on_submit({"map": {}}))
        self.ns["ask_setup"]({"name": "part", "preview": {"paths": "XYZPREVIEW"}}, None, [], self.view["heads"], {}, {},
                             "auto", Client(), {}, "auto", "10.0.0.1")
        self.assertTrue(self.logs("plate preview makes the page"))
        self.assertNotIn("XYZPREVIEW", self.windows[0].html)

    def test_raising_cancel_check_and_non_dict_messages(self):
        def script(w):
            w.on_message("not a dict")
            w.on_submit({"map": {}, "remember": True})
        self.window(script)
        out = self.ask(Client(), cancelled=boom)
        self.assertTrue(out["remember"])

    def test_picked_printer_that_does_not_answer_says_offline(self):
        printers = [{"name": "A", "host": "10.0.0.1", "api_key": ""}]

        def script(w):
            w.on_message({"refresh": True})
            wait_for(lambda: {"printer_offline": 0} in w.posted)
            w.on_submit({"cancelled": True})
        self.window(script)
        with self.assertRaises(self.ns["Cancelled"]):
            self.ask(Client(fail={"query"}), printers)
        self.assertIn({"printer_offline": 0}, self.windows[0].posted)

    def test_unreadable_printer_address_goes_back_to_the_previous_printer(self):
        printers = [{"name": "A", "host": "10.0.0.1", "api_key": ""}, {"name": "B", "host": "bad", "api_key": ""}]
        self.ns["Moonraker"] = boom

        def script(w):
            w.on_message({"printer": 1})
            wait_for(lambda: any("heads" in m for m in w.posted))
            w.on_submit({"cancelled": True})
        self.window(script)
        with self.assertRaises(self.ns["Cancelled"]):
            self.ask(Client(status=printer_status()), printers)
        self.assertIn({"printer_index": 0}, self.windows[0].posted)
        self.assertTrue(self.logs("printer bad not picked"))

    def test_answer_for_an_older_pick_is_dropped_and_the_new_one_read(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        first = Client(status=printer_status())
        first.query = lambda objects: gate.wait(5) and printer_status()
        second = Client(status=printer_status(), address="10.0.0.2")
        self.ns["Moonraker"] = lambda *a, **k: second
        printers = [{"name": "A", "host": "10.0.0.1", "api_key": ""}, {"name": "B", "host": "10.0.0.2", "api_key": ""}]
        reread = lambda c, h, v: {"commands": frozenset(), "multiace": False, "prefs": {}, "pa": {}}

        def script(w):
            w.on_message({"refresh": True})   # printer A's read hangs
            wait_for(lambda: False, 0.2)
            w.on_message({"printer": 1})
            gate.set()                         # A answers after B was picked: not shown
            wait_for(lambda: any(m.get("printer") == 1 for m in w.posted))
            w.on_submit({"map": {}, "printer": 1})
        self.window(script)
        out = self.ask(first, printers, reread=reread)
        self.assertEqual(out["printer"]["host"], "10.0.0.2")
        self.assertFalse(any(m.get("printer") == 0 and "heads" in m for m in self.windows[0].posted))

    def test_refresh_updates_head_topology_before_local_file_processing(self):
        from test_multiace_nozzle import ace_status
        status = {**printer_status(), "ace": ace_status(mode="head")}
        def script(w):
            w.on_message({"refresh": True})
            wait_for(lambda: any("heads" in m for m in w.posted))
            w.on_submit({"map": {}})
        self.window(script)
        out = self.ask(Client(status=status), multiace=False)
        self.assertIs(out["multiace"], True)
        self.assertEqual(out["ace_mode"], "head")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "raw.gcode")
            with open(path, "w") as f:
                f.write(SAMPLE)
            tmp = self.ns["agent"].prepare_gcode(path, 1, {}, self.view, "", "t", folder,
                                                 choose=lambda *args: out)[0]
            with open(tmp) as f:
                self.assertEqual(f.read(), SAMPLE)

    def test_failed_picked_printer_reread_never_inherits_first_topology(self):
        second = Client(status=printer_status(), address="10.0.0.2")
        self.ns["Moonraker"] = lambda *a, **k: second
        printers = [{"name": "A", "host": "10.0.0.1", "api_key": ""},
                    {"name": "B", "host": "10.0.0.2", "api_key": ""}]
        def script(w):
            w.on_message({"printer": 1})
            wait_for(lambda: any(m.get("printer") == 1 and "heads" in m for m in w.posted))
            w.on_submit({"map": {}, "printer": 1})
        self.window(script)
        out = self.ask(Client(status=printer_status()), printers, reread=boom, multiace=True, ace_mode="head", pa={0: .05})
        self.assertEqual(out["printer"]["host"], "10.0.0.2")
        self.assertIs(out["multiace"], False)
        self.assertIsNone(out["ace_mode"])
        self.assertIsNone(out["commands"])
        self.assertEqual(out["pa"], {})

# ---------------------------------------------------------------------------------------------------- printer agent
class AgentTests(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.ns["U1Agent"]()
        self.addCleanup(self.agent.on_unload)
        self.updates = []

    def update(self, stage, code, text):
        self.updates.append((stage, code, text))

    def params(self, **kw):
        return self.orca.printer_agent.PrintParams(**{"filename": "", "project_name": "part", **kw})

    def connect(self, client):
        with self.agent._lock:
            self.agent.client, self.agent.view, self.agent.host = client, {"heads": []}, "10.0.0.9"

    def test_names_and_stubs(self):
        a, ns = self.agent, self.ns
        self.assertEqual(a.get_name(), ns["AGENT_NAME"])
        for setter in (a.set_on_ssdp_msg_fn, a.set_on_local_connect_fn, a.set_on_message_fn, a.set_on_user_message_fn,
                       a.set_on_subscribe_failure_fn, a.set_server_callback):
            self.assertEqual(setter(None), ns["OK"])
        self.assertEqual(a.set_user_selected_machine(None), ns["OK"])
        self.assertEqual(a.get_user_selected_machine(), "")
        self.assertEqual((a.check_cert(), a.install_device_cert("d", True), a.ping_bind("c"), a.unbind("d"),
                          a.request_bind_ticket(), a.bind("ip", "d", "m", "s", "tz", False, None)),
                         (0, None, 0, 0, (0, ""), 0))
        self.assertEqual(a.get_filament_sync_mode(), self.orca.printer_agent.FilamentSyncMode.Subscription)
        self.assertTrue(a.fetch_filament_info("d"))
        self.assertTrue(a._wake.is_set())
        self.assertEqual(a.start_print(self.params(), None, None, None), self.ns["agent"].UNSUPPORTED)

    def test_emit_without_queue_survives_a_raising_callback(self):
        self.agent.set_on_local_message_fn(boom)
        self.agent._emit("local_message", "dev", "{}")
        self.assertTrue(self.logs("host callback local_message failed"))

    def test_call_safely_survives_a_raising_log(self):
        self.ns["log"] = boom
        self.ns["call_safely"]("k", boom)   # must return

    def test_connect_without_address_or_id_is_invalid(self):
        P = self.orca.printer_agent.PrinterConnectionParams
        self.assertEqual(self.agent.connect_printer(P(dev_id="", host="10.0.0.9")), self.ns["ERR_INVALID_HANDLE"])
        self.assertEqual(self.agent.connect_printer(P(dev_id="d", host="")), self.ns["ERR_INVALID_HANDLE"])

    def test_connect_through_bridge_uses_default_u1_and_survives_origin_failure(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        self.ns["get_store"](None).update({"host": fake.host, "api_key": "k"})
        self.ns["remember_origins"] = boom
        P = self.orca.printer_agent.PrinterConnectionParams
        self.assertEqual(self.agent.connect_printer(P(dev_id="d", host="127.0.0.1:8766", port="9", password="x")),
                         self.ns["OK"])
        self.assertEqual((self.agent.host, self.agent.api_key, self.agent.base), (fake.host, "k", "http://" + fake.host))
        self.assertTrue(self.logs("network permission: can't remember"))

    def test_disconnect_keeps_a_pending_worker_stop(self):
        self.agent._commands.put((None, {"kind": "gcode"}))
        self.agent._commands.put(None)
        self.agent.disconnect_printer()
        self.assertIsNone(self.agent._commands.get_nowait())

    def test_on_load_without_storage_sweeps_nothing(self):
        self.orca.host.plugin.storage = lambda: ""
        self.agent.on_load()
        self.assertTrue(self.logs("work files not checked"))

    def test_refresh_catalog_with_unindexable_presets(self):
        self.ns["preset_index"] = boom
        self.agent._refresh_catalog()
        self.assertTrue(self.logs("filament presets not indexed"))

    def test_thumbnail_of_no_file_and_of_unreadable_metadata(self):
        thumb = self.ns["U1Agent"]._thumbnail
        self.assertEqual(thumb(Client(), ""), ("", None))
        self.assertIsNone(thumb(Client(fail={"metadata"}), "/a.gcode"))   # no answer: read again with the next status
        self.assertTrue(self.logs("thumbnail of /a.gcode not read"))

    def test_camera_without_webcam_api_or_after_disconnect(self):
        stop = threading.Event()
        self.agent._read_camera(stop, Client(fail={"request:/server/webcams/list"}))
        self.assertTrue(self.logs("webcam list not read"))
        self.assertTrue(self.agent.camera_url.endswith(self.ns["agent"].STOCK_CAMERA))
        stop.set()
        self.agent.camera_url = ""
        self.agent._read_camera(stop, Client(fail={"request:/server/webcams/list"}))
        self.assertEqual(self.agent.camera_url, "")

    def test_keep_camera_asks_for_monitor_and_logs_failure(self):
        a = self.agent
        a.camera_url = "http://10.0.0.9" + self.ns["agent"].STOCK_CAMERA
        a.get_camera_url()   # the Device tab shows it
        client = Client(fail={"ws:camera.start_monitor"})
        a._keep_camera(threading.Event(), client)
        self.assertTrue(wait_for(lambda: self.logs("camera.start_monitor")))
        a._keep_camera(threading.Event(), client)   # not due again yet
        self.assertEqual(client.calls, ["ws:camera.start_monitor"])

    def test_device_tab_info_commands(self):
        a, sent = self.agent, []
        a.set_on_local_message_fn(lambda dev, text: sent.append(json.loads(text)))
        self.assertEqual(a.send_message("d", "not json", 0, 0), self.ns["ERR_INVALID_RESULT"])
        for cmd in ({"info": {"command": "get_version"}}, {"system": {"command": "get_access_code"}},
                    {"pushing": {"command": "pushall"}}, {"pushing": {"command": "stop"}}):
            self.assertEqual(a.send_message_to_printer("d", json.dumps(cmd), 0, 0), self.ns["OK"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(a.send_message_to_printer("d", json.dumps({"print": {"command": "pause"}}), 0, 0),
                         self.ns["ERR_CONNECT"])

    def test_guarded_line_allowed_runs(self):
        client = Client(status=printer_status())
        self.agent._run_command(client, {"kind": "gcode", "script": "G28", "seq": "1"})
        self.assertIn("gcode:G28", " ".join(client.calls))

    def test_urgent_command_runs_on_its_own_thread(self):
        client = Client()
        self.connect(client)
        self.assertEqual(self.agent.send_message_to_printer("d", json.dumps({"print": {"command": "stop"}}), 0, 0),
                         self.ns["OK"])
        self.assertTrue(wait_for(lambda: "cancel" in client.calls))

    def test_card_presets_failure_is_logged_once(self):
        a = self.agent
        self.ns["preset_matches"] = boom
        for colour in ("#111111", "#222222"):
            a.view = {"heads": [{"index": 0, "loaded": True, "colour": colour}], "rfid": []}
            self.assertEqual(a._card_presets({}), {})
        self.assertEqual(sum("toolhead presets not matched" in m for m in self.logged), 1)

    def test_job_without_any_address(self):
        with self.assertRaises(self.ns["PrinterError"]):
            self.agent._job_client(self.params(dev_ip=""))

    def test_fail_without_progress_callback(self):
        self.assertEqual(self.ns["U1Agent"]._fail(None, -5, "x"), -5)

    def test_send_to_sdcard_cancelled(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        with mock.patch.object(self.ns["agent"], "send_job", side_effect=self.ns["agent"].Cancelled()):
            code = self.agent.start_send_gcode_to_sdcard(self.params(dev_ip=fake.host), None, None, None)
        self.assertEqual(code, self.ns["ERR_CANCELED"])

    def test_send_to_sdcard_without_progress_callback(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        with mock.patch.object(self.ns["agent"], "send_job", return_value=None):
            self.assertEqual(self.agent.start_send_gcode_to_sdcard(self.params(dev_ip=fake.host), None, None, None),
                             self.ns["OK"])

    def test_sdcard_print_on_a_busy_u1_is_refused(self):
        fake = fakes.FakePrinter(state="printing")
        self.addCleanup(fake.close)
        code = self.agent.start_sdcard_print(self.params(dev_ip=fake.host, dst_file="part.gcode"), self.update, None)
        self.assertEqual(code, self.ns["ERR_LP_PUBLISH"])
        self.assertEqual(fake.started, [])
        self.assertIn("busy", self.updates[-1][2])

    def test_sdcard_print_starts_the_file(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        code = self.agent.start_sdcard_print(self.params(dev_ip=fake.host, filename="part.gcode"), self.update, None)
        self.assertEqual(code, self.ns["OK"])
        self.assertEqual(fake.started, ["part.gcode"])
        self.assertEqual(self.updates[-1][0], self.ns["STAGE_FINISHED"])

    def test_local_print_with_record_starts_on_the_printer_picked_last(self):
        a, b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        store = self.ns["get_store"](None)
        store.update({"printers": [{"name": "A", "host": a.host, "api_key": ""}, {"name": "B", "host": b.host, "api_key": ""}],
                      "active_printer": b.host})
        self.agent.host, self.agent.base = a.host, "http://" + a.host
        hosts = []
        with mock.patch.object(self.ns["agent"], "run_job", side_effect=lambda client, *x, **k: hosts.append(client.address)
                               or (_ for _ in ()).throw(self.ns["agent"].Cancelled())):
            code = self.agent.start_local_print_with_record(self.params(dev_ip=a.host), self.update, None, None)
        self.assertEqual(code, self.ns["ERR_CANCELED"])
        self.assertEqual(hosts, [self.ns["Moonraker"](b.host).address])

# ---------------------------------------------------------------------------------------------------- scripts and presets
class ScriptTests(Base):
    def test_selected_u1_without_address(self):
        with self.assertRaises(ValueError):
            self.ns["_selected_u1"]()

    def test_check_connection_unreachable_is_skipped(self):
        cap = self.ns["CheckConnection"]()
        self.assertEqual(cap.get_name(), "Check U1 connection")
        result = cap.execute()
        self.assertEqual(result.status, "skipped")
        self.assertIn("Couldn't reach the U1", result.message)

    def test_spooler_dir_unknown(self):
        with mock.patch.object(self.ns["spooler_bridge"], "data_dir", side_effect=Boom("x")):
            self.assertEqual(self.ns["spooler_dir"](), "")

    def test_spooler_keeping_slots_without_a_preset(self):
        self.orca.host.preset_bundle = boom
        self.assertFalse(self.ns["spooler_keeping_slots"]())

    def test_filament_catalog_lists_compatible_spooler_presets_only(self):
        meta = {"Spooler/Red": {"bundle_id": "spooler", "filament_vendor": ["Acme"], "filament_colour": ["#FF0000"]},
                "Spooler/Old": {"bundle_id": "spooler", "is_compatible": False},
                "Generic PLA": {}}
        self.orca = fakes.install_orca(storage=self.storage, filament_names=list(meta), filament_meta=meta,
                                       preset={"printer_model": "Snapmaker U1"})
        ns = fakes.load_wheel(self.artifact)
        presets, label = ns["filament_catalog"]()
        self.assertEqual(presets, [{"name": "Spooler/Red", "bundle_id": "spooler", "vendor": "Acme", "colour": "#FF0000"}])
        self.assertEqual(label, "Snapmaker U1")
        self.assertEqual(sorted(ns["preset_index"]()), ["Generic PLA", "Spooler/Red"])

    def test_spooler_state_when_every_read_fails(self):
        ns = self.ns
        self.orca.host.preset.bundles.list_ids = boom
        self.orca.host.preset_bundle = boom
        ns["spooler_dir"] = boom
        state = ns["_spooler_state"]()
        self.assertFalse(state["installed"])
        self.assertEqual(state["url"], ns["spooler_bridge"].URL)

    def test_spooler_preference_logs_unusable_profiles(self):
        with mock.patch.object(self.ns["spooler_bridge"], "profiles_problem", return_value="not a list"):
            prefer = self.ns["spooler_preference"]([], lambda i: None)
        self.assertTrue(self.logs("can't be used (not a list)"))
        self.assertIsNone(prefer([], {"index": 0}, None))

    def test_sync_reads_without_printer(self):
        meta, printer, mine = self.ns["_sync_reads"](with_printer=False)
        self.assertEqual((meta, printer, mine), ([], None, []))

    def test_migrated_overrides_kept_without_a_folder(self):
        ns = self.ns
        self.orca.host.plugin.storage = lambda: ""
        ns["spooler_dir"] = lambda: ""
        store = ns["settings"].Store(os.path.join(self.storage, "s.json"))
        store.update({"profile_overrides": {"PLA": "Generic PLA"}})
        pins = store.effective()["profile_overrides"]
        self.assertEqual(ns["migrated_overrides"](store), pins)
        self.assertFalse(store.effective()["overrides_migrated"])
        self.assertTrue(self.logs("not copied to matches.json yet"))

    def test_preset_matches_without_view(self):
        self.assertEqual(self.ns["preset_matches"](None, None), [])

    def test_project_filaments_unreadable_or_listed(self):
        ns = self.ns
        self.assertIsNone(ns["_project_filaments"]())   # the fake bundle has no current_filament_preset_names
        bundle = self.orca.host.preset_bundle()
        bundle.current_filament_preset_names = lambda: ["A", "B"]
        bundle.full_config_value = lambda k: "#111111;#222222" if k == "filament_colour" else None
        with mock.patch.object(ns["spooler_bridge"], "as_list", return_value=["#111111"]):
            self.assertEqual(ns["_project_filaments"](), [{"preset": "A", "colour": "#111111"}, {"preset": "B", "colour": ""}])

    def test_sync_result_with_a_note_warns(self):
        text, tone = self.ns["sync_result"]([], [["note", "T1: no preset X"]])
        self.assertEqual(tone, "warn")
        self.assertIn("T1: no preset X", text)

    def test_sync_heads_unreachable_and_synced(self):
        ns = self.ns
        cap = ns["SyncHeadsToProject"]()
        self.assertEqual(cap.get_name(), "Sync U1 toolheads to project filaments")
        self.assertEqual(cap.execute().status, "skipped")
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        self.orca = fakes.install_orca(storage=self.storage, preset={"print_host": fake.host})
        ns = fakes.load_wheel(self.artifact)
        ns["sync_project"] = lambda heads, rfid, overrides, bound=None: ([[1, "Generic PLA"]], [])
        result = ns["SyncHeadsToProject"]().execute()
        self.assertEqual(result.status, "success")

    def test_tuning_reads_not_a_u1(self):
        self.orca = fakes.install_orca(storage=self.storage, preset={"name": "Prusa MK4"})
        ns = fakes.load_wheel(self.artifact)
        self.assertEqual(ns["_tuning_reads"](), (None, []))
        self.assertEqual(ns["ApplyForkTuning"]().execute().status, "skipped")

    def test_apply_tuning_paths(self):
        ns = self.ns
        cap = ns["ApplyForkTuning"]()
        self.assertEqual(cap.get_name(), "Apply Snapmaker Orca U1 process tuning")
        ns["on_ui_thread"] = mock.Mock(side_effect=TimeoutError("busy"))
        self.assertEqual(cap.execute().message, "busy")
        ns["on_ui_thread"] = lambda fn: ("0.20 Standard", [])
        self.assertEqual(cap.execute().status, "success")
        ns["on_ui_thread"] = lambda fn: ("0.18 Standard", [("layer_height", "0.25", "0.18")])
        self.orca.host.ui.message = lambda *a, **k: "no"
        self.assertEqual(cap.execute().status, "skipped")
        self.assertEqual(self.orca.process_calls, [])
        self.orca.host.ui.message = lambda *a, **k: "yes"
        self.assertEqual(cap.execute().status, "success")
        self.assertEqual(self.orca.process_calls[-1][1], {"layer_height": "0.18"})

    def test_register_capabilities_on_older_hosts(self):
        ns, asked = self.ns, []

        def request(**kw):
            asked.append(sorted(kw))
            if "network_http" in kw:
                raise TypeError("unexpected keyword")
        self.orca.request_permissions = request
        ns["U1Control"]().register_capabilities()
        self.assertEqual(len(asked), 2)
        self.assertEqual(asked[-1], ["fs_read", "fs_readwrite", "threading"])
        self.assertEqual(len(self.orca.registered), 7)   # SetUpU1Control too

    def test_network_grants_with_unreadable_settings(self):
        self.ns["load_settings"] = boom
        self.assertEqual(self.ns["network_grants"](None), [])
        self.assertTrue(self.logs("settings not readable at load"))
        self.ns["U1Control"]().register_capabilities()   # the load still asks for the rest
        self.assertEqual(self.orca.permission_requests[-1]["network_http"], [])

    def test_job_read_grants_once_when_realpath_is_the_same(self):
        with mock.patch.object(self.ns["os"].path, "realpath", side_effect=lambda p: p):
            self.assertEqual(len(self.ns["job_read_grants"]()), 1)


if __name__ == "__main__":
    unittest.main()
