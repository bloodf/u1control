"""Print setup: the stored pressure advance (PA) the window offers follows the spools across every refresh.

Runs the real plugin_bridge.open_setup / ask_setup / setup_pa / refresher and the real Service.spool_names and
u1.stored_pa. In memory: the printers (clients on documentation addresses), the U1 Control tab's state and the window
(a double that records each post, passes it through JSON like the bridge and drives on_message / on_submit like
OrcaSlicer). The page is modelled in Python (PageModel: SetupApp.vue's rules for pa, stored_pa, heads and the submit).

Isolated, whatever else was collected before or after it: nothing is installed or imported when this module is loaded
(no audit hook, no fake orca). Each class gets its own copy of the plugin's modules and its own fake orca, and
sys.modules goes back to what it was when the class ends. Each test refuses sockets, subprocesses and servers, and
fails if the product tried one; the guards of fakes.py stay on."""

import http.server
import importlib
import json
import logging
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src", "u1control")
if HERE not in sys.path:
    sys.path.insert(0, HERE)

fakes = importlib.import_module("fakes")   # as every test module: its network guard; install_orca is called per class, not here

LOG = logging.getLogger(__name__)
H0, H1 = "192.0.2.10", "192.0.2.20"   # RFC 5737: never contacted
PRINTERS = [{"name": "U1 first", "host": H0, "api_key": ""}, {"name": "U1 alt", "host": H1, "api_key": ""}]
LINES = ["; synthetic, in memory", "PRINT_START", "T0", "G1 X10 Y10 E1", ";LAYER_CHANGE", "T1", "G1 X20 Y20 E1", ";LAYER_CHANGE", "T0",
         "G1 X30 Y30 E1"]
CFG = {"filament_type": "PLA;PLA", "filament_colour": "#E02020;#2040E0", "filament_settings_id": "Red PLA;Blue PLA",
       "filament used [g]": "5;7", "printer_model": "Snapmaker U1"}
STD, HF, STD6 = "0.4_standard", "0.4_high_flow", "0.6_standard"


class World:
    """What the in-memory printers and the in-memory U1 Control tab know; a step of a scenario changes it."""

    def __init__(self, env):
        self.reads, self.gate, self.nozzle, self.ace = [], None, {}, False
        self.diameters = {H0: [0.4] * 4, H1: [0.4] * 4}   # what each printer's configfile says

        def raw(sid, name, matrix, remaining=900, colour="2040E0"):
            return {"id": sid, "remaining_weight": remaining, "initial_weight": 1000, "location": "",
                    "filament": {"id": 100 + sid, "name": name, "material": "PLA", "color_hex": colour, "vendor": {"name": "Acme"}},
                    "extra": {env.sm.PA_FIELD: json.dumps(matrix)} if matrix is not None else {}}
        rows = [raw(11, "Red", {STD: 0.045}, 800, "E02020"), raw(12, "Green PETG", {STD: 0.052}, 700, "20B040"),
                raw(13, "Blue A", {STD: 0.031, STD6: 0.031}, 250.0),   # one number under two diameters
                raw(14, "Blue B", {STD: 0.067}), raw(15, "Blue A", {STD: 0.071}),   # 15: the name of 13, another matrix
                raw(16, "Blue C", {STD: 0.031, STD6: 0.031}),   # 16: another name, 13's matrix
                raw(17, "Zero", {STD: 0}), raw(18, "Both", {STD: 0.031, HF: 0.08}), raw(19, "No PA", None)]
        self.spools = [env.sm.spool_view(r) for r in rows]
        self.bindings = {0: 11, 1: 12, 2: 13}

    def spool(self, sid):
        return next(s for s in self.spools if s["id"] == sid)


def make_client(env, w):
    """The in-memory Moonraker of a world: status, command list, configfile. Counts what the product reads."""
    class FakeClient:
        def __init__(self, host, key="", timeout=5):
            self.host, self.address, self.api_key = host, host, key

        def query(self, objects):
            if "configfile" in objects:
                w.reads.append((self.host, "configfile"))
                return {"configfile": {"settings": {n: {"nozzle_diameter": d} for n, d in zip(env.u1.EXTRUDERS, w.diameters[self.host])}}}
            w.reads.append((self.host, "status"))
            if w.gate is not None:
                w.gate.wait(10)
            kinds = [("PLA", "E02020FF"), ("PETG", "20B040FF"), ("PLA", "20E0E0FF" if self.host == H1 else "2040E0FF"), ("ABS", "101010FF")]
            st = {"print_task_config": {"filament_type": [k[0] for k in kinds], "filament_vendor": ["Generic"] * 4,
                                        "filament_sub_type": [""] * 4, "filament_color_rgba": [k[1] for k in kinds],
                                        "filament_official": [False] * 4, "filament_exist": [True] * 4},
                  "print_stats": {"state": "standby"}, "machine_state_manager": {"main_state": 0}}
            for i, n in enumerate(env.u1.EXTRUDERS):
                st[n] = {"nozzle_volume_type": w.nozzle.get((self.host, i), "Standard"), "temperature": 25.0, "target": 0.0}
            if w.ace:
                st["ace"] = {"api_version": env.u1.ACE_API, "mode": "multi", "aces": []}
            return st

        def gcode_commands(self):
            w.reads.append((self.host, "gcode_help"))
            return frozenset({"SET_PRINT_PREFERENCES"})
    return FakeClient


class PageModel:
    """SetupApp.vue's handling of pa / stored_pa / heads / spools / printers: a missing "pa" key leaves the old list."""

    def __init__(self, env, D):
        self.env, self.D = env, D
        self.pa, self.storedPa = dict(D.get("pa") or {}), bool(D.get("stored_pa"))
        self.printers, self.printerIndex = D.get("printers") or [], D.get("printer_index", 0)
        self.switching = self.offline = False
        self.heads, self.spools, self.map = D["heads"], D.get("spools") or {}, dict(D["map"])
        self.heads_posts, self.lock = 0, threading.Lock()

    def paText(self):
        return "" if self.switching or self.offline else ", ".join(f"T{int(h) + 1} {v}" for h, v in self.pa.items())

    def shown_pa(self):
        """{head index: value} of the list the page shows next to the checkbox."""
        return {} if not self.paText() else {int(h): v for h, v in self.pa.items()}

    def tick(self, value):
        with self.lock:
            self.storedPa = bool(value)

    def pick(self, i):
        with self.lock:
            self.printerIndex, self.switching = i, True

    def on_message(self, m):
        with self.lock:
            if m and isinstance(m.get("printer_index"), int):
                self.printerIndex, self.switching = m["printer_index"], False
            if m and m.get("printer_offline") == self.printerIndex:
                self.offline = True
            if not m or not isinstance(m.get("heads"), list) or (isinstance(m.get("printer"), int) and m["printer"] != self.printerIndex):
                return
            self.heads = m["heads"]
            self.switching = self.offline = False
            if isinstance(m.get("spools"), dict):
                self.spools = m["spools"]
            if isinstance(m.get("pa"), dict):
                self.pa = m["pa"]
            self.heads_posts += 1

    def submit_payload(self):
        with self.lock:
            ack = self.env.u1.warning_ids(self.D["filaments"], self.heads, {int(k): v for k, v in self.map.items()})
            out = {"map": dict(self.map), "prefs": {}, "purifier": self.D["purifier"], "acknowledged": ack, "remember": False,
                   "stored_pa": bool(self.paText()) and self.storedPa}
            if self.printers:
                out["printer"] = self.printerIndex
            return out


class WindowDouble:
    def __init__(self, env, html, on_message, on_close, on_submit):
        self.on_message, self.on_close, self.on_submit, self.open_ = on_message, on_close, on_submit, True
        self.boot = json.loads(re.search(r'id="u1-boot">(.*?)</script>', html, re.DOTALL).group(1))["data"]
        self.page, self.posts = PageModel(env, self.boot), []

    def is_open(self):
        return self.open_

    def close(self):
        self.open_ = False

    def post(self, data):
        wire = json.loads(json.dumps(data))   # what the bridge carries
        self.posts.append(wire)
        self.page.on_message(wire)


# mutations of the world (what Heads settings, the touchscreen or Spoolman do while the window is open) -------------------
def bind(head, sid):
    return lambda w: w.bindings.__setitem__(head, sid)


def unbind(head):
    return lambda w: w.bindings.pop(head)


def duplicate_row(sid):
    return lambda w: w.spools.append({**w.spool(sid), "name": "copy of the row"})


def balance(sid, grams):
    return lambda w: w.spool(sid).__setitem__("remaining", grams)


def edit_matrix(sid, key, value):   # in place, in the very dict the tab's cache holds
    return lambda w: w.spool(sid)["pa"].__setitem__(key, value)


def drop_key(sid, key):
    return lambda w: w.spool(sid)["pa"].pop(key)


def nozzle(host, head, kind):
    return lambda w: w.nozzle.__setitem__((host, head), kind)


def diameter(head, mm, host=H0):   # a nozzle of another diameter: set before the window opens, the printer's configfile is read once
    return lambda w: w.diameters[host].__setitem__(head, mm)


def several(*fns):
    return lambda w: [f(w) for f in fns]


class Scenario:
    """open_setup over a world, a script of steps, and what came out."""

    def __init__(self, t, selector, initial, remembered, world):
        self.t, self.selector, self.initial, self.remembered, self.world = t, selector, initial, remembered, world
        self.w, self.errors, self.window, self.result, self.states = None, [], None, None, []

    def wait_for(self, pred, what, timeout=12):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred():
                return True
            time.sleep(0.02)
        self.errors.append("timeout waiting for " + what)
        return False

    def reads_of(self, kind):
        return sum(1 for _, k in self.w.reads if k == kind)

    def do(self, step):
        w, kind = self.window, step[0]
        if kind == "mutate":
            step[1](self.w)
        elif kind in ("refresh", "pick"):
            n = w.page.heads_posts
            if kind == "pick":
                w.page.pick(step[1])
            w.on_message({"refresh": True} if kind == "refresh" else {"printer": step[1]})
            self.wait_for(lambda: w.page.heads_posts > n, kind + " post")
        elif kind == "slow_refresh":   # the printer's status answer is slow; step[1] happens while it is pending
            n, reads = w.page.heads_posts, self.reads_of("status")
            self.w.gate = threading.Event()
            w.on_message({"refresh": True})
            self.wait_for(lambda: self.reads_of("status") > reads, "the slow read")
            step[1](self.w)
            self.w.gate.set()
            self.wait_for(lambda: w.page.heads_posts > n, "the late post")
            self.w.gate = None
        elif kind == "tick":
            w.page.tick(step[1])
        elif kind == "look":
            pg = w.page
            self.states.append({"shown": pg.shown_pa(), "tick": pg.storedPa, "printer": pg.printerIndex})
        elif kind == "submit":
            self.payload = w.page.submit_payload()
            w.on_submit(self.payload)

    def run(self, steps, ticked=True):
        t, env = self.t, self.t.env
        steps = list(steps) + ([("tick", True)] if ticked else []) + [("submit",)]
        self.w = t.w = World(env)
        if self.world is not None:
            self.world(self.w)
        t.FakeClient = make_client(env, self.w)
        t.enterContext(mock.patch.object(env.P, "Moonraker", t.FakeClient))   # a pick builds its client through it
        t.world_install()
        P, u1 = env.P, env.u1
        options = {**P.get_store(None).effective(), "stored_pa": self.remembered, "remember_print_options": False,
                   "print_dialog": True, "printer_name": "U1 first"}
        host = PRINTERS[self.initial]["host"] if self.selector else H0
        client = t.FakeClient(host)
        view = u1.summarize(client.query(u1.STATUS_OBJECTS))
        filaments = P.gcode.filaments(LINES, CFG)
        mapping = u1.auto_map(filaments, view["heads"])
        self.mapping = dict(mapping)
        self.w.reads.clear()

        def refreshers():
            return {th for th in threading.enumerate() if th.name == "u1control-refresh"}

        def driver(win, earlier):   # earlier: the refreshers of a window before this one, maybe not gone yet
            try:
                self.wait_for(lambda: refreshers() - earlier, "refresher")   # started once the window is in place
                win.on_message({"shown": True})
                win.on_message({"ready": True})
                for step in steps:
                    self.do(step)
            except Exception as e:   # reported, never hidden
                self.errors.append(f"driver: {e!r}")
                LOG.exception("setup window driver failed")
                win.on_submit({"cancelled": True})

        def create_window(html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=None):
            self.window = WindowDouble(env, html, on_message, on_close, on_submit)
            threading.Thread(target=driver, args=(self.window, refreshers()), daemon=True).start()
            return self.window

        t.enterContext(mock.patch.object(env.orca.host.ui, "create_window", create_window))
        self.result = P.open_setup(None, options, view, host, client, LINES, CFG, filaments, mapping, {}, "synthetic",
                                   lambda: False, printers=PRINTERS if self.selector else [], printer_index=self.initial if self.selector else 0)
        t.assertEqual(self.errors, [])
        return self

    @property
    def pa(self):
        return self.result["pa"]

    @property
    def posts(self):
        return [p for p in self.window.posts if "heads" in p]

    def truth(self):
        """What the tab and the printer say now for the heads the print uses: the real stored_pa over the real spool_names."""
        env, host = self.t.env, (self.result.get("printer") or {}).get("host", H0)
        heads = env.u1.summarize(self.t.FakeClient(host).query(env.u1.STATUS_OBJECTS))["heads"]
        got = env.u1.stored_pa(heads, self.w.diameters[host], env.P._service.spool_names(host))
        return {t: v for t, v in got.items() if t in set(self.result["map"].values())}


class SetupPaRefresh(unittest.TestCase):
    BOTH = (False, True)   # without / with the printer selector

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch.dict(sys.modules))   # all that is imported below goes away with the class
        cls.enterClassContext(mock.patch.object(sys, "path", [SRC, *sys.path]))
        for name in os.listdir(SRC):   # a copy of the plugin of its own, bound to the fake orca of its own
            if name.endswith(".py"):
                sys.modules.pop(name[:-3], None)
        folder = cls.enterClassContext(tempfile.TemporaryDirectory())
        orca = fakes.install_orca(storage=folder)
        env = types.SimpleNamespace(orca=orca, **{m: importlib.import_module(n) for m, n in
                                                  (("P", "plugin"), ("svc", "service"), ("sm", "spoolman"), ("u1", "u1"))})
        cls.env = env
        cls.addClassCleanup(setattr, cls, "env", None)

    def setUp(self):
        hits = []

        def refuse(what):
            def refused(*a, **k):
                hits.append(what)
                raise OSError("this test is in memory: " + what)
            return refused
        for owner, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"),
                            (socket, "getaddrinfo"), (subprocess, "Popen"), (http.server.HTTPServer, "__init__")):
            self.enterContext(mock.patch.object(owner, name, refuse(f"{owner.__name__}.{name}")))
        self.addCleanup(lambda: self.assertEqual(hits, [], "the product reached for I/O"))   # also from its threads
        self.addCleanup(self.env.P.__dict__.update, _service=self.env.P._service)   # the tab's service as the class found it

    def world_install(self):
        env = self.env
        s = env.svc.Service.__new__(env.svc.Service)   # the real class: only what spool_names and known_commands read is set
        s.lock = threading.RLock()
        s.target = env.svc.Target(H0)
        s.gcode_cmds = frozenset({"SET_PRINT_PREFERENCES"})
        s.spools, s.bindings = self.w.spools, self.w.bindings
        with env.P._service_lock:
            env.P._service = s

    def go(self, steps, selector=False, initial=0, remembered=False, ticked=True, world=None):
        return Scenario(self, selector, initial, remembered, world).run(steps, ticked=ticked)

    def assertFresh(self, s):
        """Whatever came back is what the tab and the printer say now (no stale value), for the heads in use."""
        for t, v in s.pa.items():
            self.assertEqual(s.truth().get(t), v, f"stale PA for T{t + 1}: {v!r} (now {s.truth()!r})")


class Baseline(SetupPaRefresh):
    def test_unchanged_spools_keep_every_value(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("refresh",), ("refresh",)], selector=sel)
                self.assertEqual(s.mapping, {0: 0, 1: 2})   # T1 and T3
                self.assertEqual(s.pa, {0: 0.045, 2: 0.031})
                self.assertTrue(s.result["stored_pa"])
                self.assertEqual(s.truth(), s.pa)

    def test_every_refresh_posts_pa_explicitly_with_or_without_the_printer_list(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", unbind(2)), ("refresh",), ("mutate", unbind(0)), ("refresh",)], selector=sel)
                self.assertTrue(len(s.posts) == 2 and all("pa" in p for p in s.posts), s.posts)
                self.assertEqual(s.posts[0]["pa"], {"0": 0.045, "1": 0.052})   # T3's gone; T2's (not mapped) is still offered
                self.assertEqual(s.posts[1]["pa"], {"1": 0.052})
                self.assertEqual(("prefs" in s.posts[0]), sel)
                s = self.go([("mutate", several(unbind(0), unbind(1), unbind(2))), ("refresh",)], selector=sel)
                self.assertEqual(s.posts[0]["pa"], {})   # present and empty: the page replaces its old list

    def test_a_refresh_posts_the_card_and_the_pa_from_the_same_read(self):
        s = self.go([("mutate", bind(2, 14)), ("refresh",)])
        self.assertEqual(s.posts[0]["spools"]["2"]["name"], "Acme Blue B")   # the new card ...
        self.assertNotIn("2", s.posts[0]["pa"])                               # ... and not the old spool's value

    def test_setup_pa_keeps_its_arguments_and_its_result_and_reads_the_printer_once(self):
        env = self.env
        s = self.go([])
        client = self.FakeClient(H0)
        heads, spools = env.u1.summarize(client.query(env.u1.STATUS_OBJECTS))["heads"], env.P.setup_spools(H0)
        self.w.reads.clear()
        pa = env.P.setup_pa(heads, spools, client)   # three arguments, as ever
        self.assertEqual(pa, {0: 0.045, 1: 0.052, 2: 0.031})
        self.assertEqual(pa, env.u1.stored_pa(heads, self.w.diameters[H0], spools))
        self.assertEqual(json.loads(json.dumps(pa)), {"0": 0.045, "1": 0.052, "2": 0.031})
        self.assertEqual(self.w.reads, [(H0, "configfile")])
        self.assertEqual(env.P.setup_pa(heads, {}, client), {})
        self.assertEqual(s.errors, [])


class StaleValues(SetupPaRefresh):
    def test_t3_changes_from_spool_a_to_b(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", bind(2, 14)), ("refresh",), ("look",)], selector=sel)
                self.assertEqual(s.posts[0]["pa"], {"0": 0.045, "1": 0.052})   # B's .067 is not offered under this window's tick
                self.assertEqual(s.states[0]["shown"], {0: 0.045, 1: 0.052})
                self.assertEqual(s.pa, {0: 0.045})                           # T1 stays; neither T3's .031 nor B's .067 is applied
                self.assertTrue(s.result["stored_pa"])
                self.assertFresh(s)

    def test_t3_spool_is_unlinked(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                self.assertEqual(self.go([("mutate", unbind(2)), ("refresh",)], selector=sel).pa, {0: 0.045})

    def test_t3_spool_becomes_ambiguous(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", duplicate_row(13)), ("refresh",)], selector=sel)
                self.assertNotIn("2", s.posts[0]["spools"])   # the tab no longer knows which row it is
                self.assertEqual(s.pa, {0: 0.045})

    def test_same_name_other_matrix_is_another_spool(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", bind(2, 15)), ("refresh",)], selector=sel)
                self.assertEqual(s.posts[0]["spools"]["2"]["name"], "Acme Blue A")   # the card looks the same ...
                self.assertEqual(s.pa, {0: 0.045})                                   # ... its .071 isn't .031

    def test_the_name_is_not_the_identity_the_value_of_the_key_is(self):
        s = self.go([("mutate", bind(2, 16)), ("refresh",)])   # another name, the same value for the same key
        self.assertEqual(s.pa, {0: 0.045, 2: 0.031})
        self.assertFresh(s)

    def test_a_matrix_edited_in_place_in_the_tabs_cache(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                self.assertEqual(self.go([("mutate", edit_matrix(13, STD, 0.09)), ("refresh",)], selector=sel).pa, {0: 0.045})

    def test_the_entry_that_applies_goes_away(self):
        self.assertEqual(self.go([("mutate", drop_key(13, STD)), ("refresh",)]).pa, {0: 0.045})

    def test_only_the_exact_diameter_key_of_the_head_decides(self):
        """13 holds .031 for 0.4 and for 0.6. The head's own key changing takes the value out; the other one doesn't."""
        for sel in self.BOTH:
            for mm, key, kept in ((0.4, STD6, True), (0.4, STD, False), (0.6, STD, True), (0.6, STD6, False)):
                with self.subTest(selector=sel, head_nozzle=mm, changed=key):
                    s = self.go([("mutate", edit_matrix(13, key, 0.2)), ("refresh",), ("look",)], selector=sel, world=diameter(2, mm))
                    self.assertEqual(s.posts[0]["pa"].get("2"), 0.031 if kept else None)
                    self.assertEqual(s.states[0]["shown"].get(2), 0.031 if kept else None)
                    self.assertEqual(s.pa, {0: 0.045, 2: 0.031} if kept else {0: 0.045})
                    self.assertFresh(s)

    def test_another_nozzle_type_of_the_same_diameter_changing_keeps_the_value(self):
        s = self.go([("mutate", edit_matrix(18, HF, 0.2)), ("refresh",)], world=bind(2, 18))
        self.assertEqual(s.pa, {0: 0.045, 2: 0.031})

    def test_only_the_balance_changes(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", balance(13, 238.5)), ("refresh",)], selector=sel)
                self.assertEqual(s.posts[0]["spools"]["2"]["remaining"], 238.5)
                self.assertEqual(s.pa, {0: 0.045, 2: 0.031})

    def test_the_nozzle_type_of_t3_changes(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                self.assertEqual(self.go([("mutate", nozzle(H0, 2, "High Flow")), ("refresh",)], selector=sel).pa, {0: 0.045})

    def test_a_new_nozzle_types_value_is_not_applied_under_the_old_tick(self):
        s = self.go([("mutate", nozzle(H0, 2, "High Flow")), ("refresh",), ("look",)], world=bind(2, 18))   # 18: .031 standard, .08 high flow
        self.assertEqual(s.pa, {0: 0.045})
        self.assertNotIn(2, s.states[0]["shown"])

    def test_a_value_is_not_offered_again_after_the_window_stopped_showing_it(self):
        s = self.go([("mutate", bind(2, 14)), ("refresh",), ("mutate", bind(2, 13)), ("look",)])
        self.assertNotIn(2, s.states[0]["shown"])
        self.assertEqual(s.pa, {0: 0.045})     # back to A before Send, without a refresh: not seen, not applied
        s = self.go([("mutate", bind(2, 14)), ("refresh",), ("mutate", bind(2, 13)), ("refresh",), ("look",)])
        self.assertEqual(s.states[0]["shown"], {0: 0.045, 1: 0.052})
        self.assertEqual(s.pa, {0: 0.045})

    def test_changed_after_the_last_refresh_before_send(self):
        for sel in self.BOTH:
            for label, change, expect in (("to B", bind(2, 14), {0: 0.045}), ("unlinked", unbind(2), {0: 0.045}),
                                          ("ambiguous", duplicate_row(13), {0: 0.045}), ("same name, other matrix", bind(2, 15), {0: 0.045}),
                                          ("its key edited", edit_matrix(13, STD, 0.09), {0: 0.045}),
                                          ("another diameter edited", edit_matrix(13, STD6, 0.09), {0: 0.045, 2: 0.031}),
                                          ("balance", balance(13, 100), {0: 0.045, 2: 0.031})):
                with self.subTest(selector=sel, change=label):
                    s = self.go([("refresh",), ("mutate", change)], selector=sel)   # the window still shows the old list
                    self.assertEqual(s.pa, expect)
                    self.assertFresh(s)

    def test_the_tab_follows_another_printer_before_send(self):
        def away(w):
            with self.env.P._service_lock:
                self.env.P._service.target = self.env.svc.Target(H1)
        self.assertEqual(self.go([("refresh",), ("mutate", away)]).pa, {})   # no spools to compare with: nothing is applied

    def test_a_switch_to_a_spool_with_no_value_for_the_key(self):
        self.assertEqual(self.go([("mutate", bind(2, 19)), ("refresh",)]).pa, {0: 0.045})

    def test_a_late_status_answer_sees_the_spool_it_arrives_with(self):
        s = self.go([("slow_refresh", bind(2, 14))])   # the spool is switched while the status read is pending
        self.assertEqual(s.posts[0]["spools"]["2"]["name"], "Acme Blue B")
        self.assertEqual(s.posts[0]["pa"], {"0": 0.045, "1": 0.052})
        self.assertEqual(s.pa, {0: 0.045})

    def test_a_late_status_answer_does_not_bring_back_a_value_that_was_dropped(self):
        s = self.go([("mutate", bind(2, 14)), ("refresh",), ("slow_refresh", bind(2, 13))])   # back to A while it is pending
        self.assertEqual(s.posts[1]["spools"]["2"]["name"], "Acme Blue A")
        self.assertNotIn("2", s.posts[1]["pa"])
        self.assertEqual(s.pa, {0: 0.045})


class Preserved(SetupPaRefresh):
    def test_a_zero_value_is_a_value(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", balance(17, 10)), ("refresh",)], selector=sel, world=bind(2, 17))
                self.assertEqual(s.posts[0]["pa"]["2"], 0)
                self.assertEqual(s.pa, {0: 0.045, 2: 0.0})
                self.assertIn(2, s.pa)
                self.assertEqual(self.go([("mutate", bind(2, 14)), ("refresh",)], selector=sel, world=bind(2, 17)).pa, {0: 0.045})

    def test_the_unticked_option_stays_unticked(self):
        for sel in self.BOTH:
            for steps in ([("mutate", bind(2, 14)), ("refresh",), ("tick", False)], [("refresh",), ("tick", False)]):
                with self.subTest(selector=sel, steps=len(steps)):
                    s = self.go(steps, selector=sel, remembered=True, ticked=False)
                    self.assertFalse(s.result["stored_pa"])
                    self.assertEqual(s.pa, {})

    def test_a_tick_given_before_the_change_is_kept_but_applies_only_what_still_holds(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("mutate", bind(2, 14)), ("refresh",)], selector=sel, remembered=True, ticked=False)
                self.assertTrue(s.result["stored_pa"])
                self.assertEqual(s.pa, {0: 0.045})

    def test_nothing_left_to_apply_the_page_sends_no_tick(self):
        s = self.go([("mutate", several(unbind(0), unbind(1), unbind(2))), ("refresh",), ("look",)], remembered=True, ticked=False)
        self.assertEqual((s.posts[0]["pa"], s.states[0]["shown"]), ({}, {}))
        self.assertFalse(s.result["stored_pa"])
        self.assertEqual(s.pa, {})

    def test_heads_that_are_not_mapped_never_come_back(self):
        s = self.go([("mutate", bind(1, 14)), ("refresh",)])   # T2 is not in the map
        self.assertEqual(s.pa, {0: 0.045, 2: 0.031})

    def test_the_map_the_options_and_the_other_values_are_untouched(self):
        a, b = self.go([("refresh",)]), self.go([("mutate", bind(2, 14)), ("refresh",)])
        for key in ("map", "prefs", "purifier", "heads"):
            self.assertEqual(a.result[key], b.result[key])
        self.assertEqual((a.posts[0]["map"], a.pa[0]), (b.posts[0]["map"], b.pa[0]))

    def test_nothing_new_is_read_from_the_printer(self):
        s = self.go([("refresh",), ("mutate", bind(2, 14)), ("refresh",), ("refresh",)])
        self.assertEqual((s.reads_of("configfile"), s.reads_of("status"), s.reads_of("gcode_help")), (1, 3, 0))

    def test_multiace_offers_no_value_and_posts_the_explicit_empty_list(self):
        for sel in self.BOTH:
            with self.subTest(selector=sel):
                s = self.go([("refresh",)], selector=sel, world=lambda w: setattr(w, "ace", True))
                self.assertEqual((s.result["multiace"], s.pa, s.posts[0]["pa"], s.reads_of("configfile")), (True, {}, {}, 0))

    def test_callers_that_pass_no_basis_keep_what_they_pass(self):
        """ask_setup called with extras of its own (no pa_basis): nothing to compare with, the value is taken as given."""
        env, got = self.env, {}

        def create_window(html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=None):
            w = got["w"] = WindowDouble(env, html, on_message, on_close, on_submit)
            threading.Thread(target=lambda: (time.sleep(0.2), w.on_message({"shown": True}), w.on_message({"ready": True}),
                                             w.on_submit({"map": {"0": 0}, "prefs": {}, "purifier": "auto", "acknowledged": [], "stored_pa": True})),
                             daemon=True).start()
            return w
        self.enterContext(mock.patch.object(env.orca.host.ui, "create_window", create_window))
        self.w = World(env)
        self.FakeClient = make_client(env, self.w)
        self.world_install()
        view = env.u1.summarize(self.FakeClient(H0).query(env.u1.STATUS_OBJECTS))
        job = {"name": "part"}
        out = env.P.ask_setup(job, None, [], view["heads"], {}, {}, "auto", self.FakeClient(H0), {"pa": {0: 0.05}}, "auto", H0)
        self.assertEqual(out["pa"], {})   # the map is empty: no head uses it
        fil = [{"index": 0, "type": "PLA", "colour": "#E02020", "weight": 1.0}]
        out = env.P.ask_setup(job, None, fil, view["heads"], {0: 0}, {}, "auto", self.FakeClient(H0), {"pa": {0: 0.05}}, "auto", H0)
        self.assertEqual(out["pa"], {0: 0.05})


class Printers(SetupPaRefresh):
    """The saved-printers selector: a picked printer is read with its own spools; the first one comes back."""

    def test_alt_printer_has_no_values_and_does_not_borrow_the_firsts(self):
        s = self.go([("pick", 1), ("look",), ("refresh",)], selector=True)
        self.assertEqual(s.states[0]["shown"], {})   # the tab follows the first printer: no spools for the alt one
        self.assertEqual(s.pa, {})
        self.assertEqual(s.result["printer"]["host"], H1)

    def test_back_to_the_first_after_a_change_keeps_only_what_holds(self):
        s = self.go([("pick", 1), ("mutate", bind(2, 14)), ("pick", 0), ("look",)], selector=True)
        self.assertEqual(s.states[0]["shown"], {0: 0.045, 1: 0.052})
        self.assertEqual(s.pa, {0: 0.045})
        self.assertEqual(s.result["printer"]["host"], H0)

    def test_back_to_the_first_then_changed_before_send(self):
        s = self.go([("pick", 1), ("pick", 0), ("mutate", bind(2, 14))], selector=True)
        self.assertEqual(s.pa, {0: 0.045})
        self.assertFresh(s)

    def test_back_to_the_first_unchanged_shows_the_values_again(self):
        s = self.go([("pick", 1), ("pick", 0), ("look",)], selector=True)
        self.assertEqual(s.states[0]["shown"], {0: 0.045, 1: 0.052, 2: 0.031})
        self.assertEqual(s.pa, {0: 0.045, 2: 0.031})

    def test_a_change_while_the_window_is_on_the_other_printer_and_back(self):
        s = self.go([("mutate", bind(2, 14)), ("pick", 1), ("pick", 0), ("refresh",), ("look",)], selector=True)
        self.assertEqual(s.states[0]["shown"], {0: 0.045, 1: 0.052})
        self.assertEqual(s.pa, {0: 0.045})

    def test_first_alt_first_change_refresh(self):
        self.assertEqual(self.go([("pick", 1), ("pick", 0), ("mutate", bind(2, 14)), ("refresh",)], selector=True).pa, {0: 0.045})

    def test_the_window_opened_on_the_alt_printer_reads_the_first_when_picked(self):
        # opened on printer 1, T3 switched to B before the first printer is picked: its read already sees B
        s = self.go([("mutate", bind(2, 14)), ("pick", 0), ("look",), ("refresh",)], selector=True, initial=1)
        self.assertEqual(s.states[0]["shown"], {0: 0.045, 1: 0.052, 2: 0.067})
        self.assertEqual(s.pa, {0: 0.045, 2: 0.067})
        self.assertFresh(s)

    def test_the_window_opened_on_the_alt_printer_then_a_change_after_the_pick(self):
        s = self.go([("pick", 0), ("mutate", bind(2, 14)), ("refresh",)], selector=True, initial=1)
        self.assertEqual(s.pa, {0: 0.045})
        self.assertFresh(s)

    def test_a_picked_printer_is_judged_by_the_diameters_it_was_read_with(self):
        # opened on the alt printer (0.4 mm), the first one (0.6 mm on T3) picked: its own read gives the key
        for key, kept in ((STD, True), (STD6, False)):
            with self.subTest(changed=key):
                s = self.go([("pick", 0), ("mutate", edit_matrix(13, key, 0.2)), ("refresh",)], selector=True, initial=1, world=diameter(2, 0.6))
                self.assertEqual(s.pa, {0: 0.045, 2: 0.031} if kept else {0: 0.045})
                self.assertFresh(s)

    def test_a_failed_reread_of_the_picked_printer_uses_none_of_the_firsts(self):
        orig = self.env.P.setup_pa

        def broken(heads, spools, client):   # three arguments: a stand-in written for them still works
            if client.host == H1:
                raise OSError("config unreadable")
            return orig(heads, spools, client)
        self.enterContext(mock.patch.object(self.env.P, "setup_pa", broken))
        self.assertEqual(self.go([("pick", 1), ("look",)], selector=True).pa, {})


if __name__ == "__main__":
    unittest.main()
