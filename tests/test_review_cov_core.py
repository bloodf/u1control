"""Edge cases of service, moonraker, extended, projectsync, stockview and trays the rest of the suite leaves out."""

import io
import json
import os
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import extended  # noqa: E402
import fakes  # noqa: E402
import moonraker  # noqa: E402
import projectsync  # noqa: E402
import service as service_mod  # noqa: E402
import spoolman as sm  # noqa: E402
import stockview  # noqa: E402
import trays  # noqa: E402
import u1  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402


def idle_status(state="standby", **extra):
    fake = types.SimpleNamespace(state=state, task=fakes.task_config(), tags={}, extra=extra)
    return fakes.FakePrinter.status(fake)


# ====================================================================== projectsync

class FakeTx:
    def __init__(self, host, slot, name):
        self.host, self.slot, self.name, self.values = host, slot, name, {}

    def set(self, key, value):
        if key == "filament_colour" and self.host.refuse_tx_colour:
            raise RuntimeError(self.host.refuse_tx_colour)
        self.values[key] = value

    def commit(self):
        if self.slot in self.host.fail_slots:
            raise RuntimeError("slot %d refused" % self.slot)
        self.host.commits.append((self.slot, self.name, dict(self.values)))


class FakeHost:
    """orca.host with the parts projectsync feature-detects."""

    def __init__(self, tools=False, set_slot_color=False, add_fails_after=None, colour_fails=False):
        self.commits, self.calls, self.colours, self.fail_slots = [], [], [], set()
        self.refuse_tx_colour = None
        host = self

        class Filament:
            def begin_update(self, slot, name):
                return FakeTx(host, slot, name)
        self.preset = types.SimpleNamespace(filament=Filament())
        if set_slot_color:
            self.preset.filament.set_slot_color = lambda n, colours: self.colours.append((n, colours))
        if tools:
            def call(name, args=None):
                if name == "filament_add" and add_fails_after is not None and \
                        sum(1 for c in self.calls if c[0] == "filament_add") >= add_fails_after:
                    raise RuntimeError("no more slots")
                if name == "filament_set_colour" and colour_fails:
                    raise RuntimeError("tools permission missing")
                self.calls.append((name, args))
            self.tools = types.SimpleNamespace(call=call)


def orca_with(host):
    return types.SimpleNamespace(host=host)


class ProjectSyncPlanTests(unittest.TestCase):
    def test_generic_preset_is_none_for_a_material_without_a_family(self):
        self.assertIsNone(projectsync.generic_preset("Unobtainium"))

    def test_generic_preset_picks_the_system_variant_the_selector_offers(self):
        self.assertEqual(projectsync.generic_preset("PLA", ["Generic PLA @System", "Other"]), "Generic PLA @System")

    def test_generic_preset_keeps_the_exact_name_when_offered(self):
        self.assertEqual(projectsync.generic_preset("PLA", ["Generic PLA"]), "Generic PLA")

    def test_generic_preset_is_none_when_the_selector_offers_no_generic(self):
        self.assertIsNone(projectsync.generic_preset("PLA", ["Bambu PLA"]))

    def test_keep_positions_leaves_an_empty_slot_and_adds_slots_up_to_the_loaded_one(self):
        printer = [{"loaded": False}, {"type": "PETG", "colour": "00ff00", "preset": "My PETG", "loaded": True}]
        planned = projectsync.plan(printer, [{"preset": "A", "colour": "#000000"}], keep_positions=True)
        self.assertEqual([s["slot"] for s in planned["steps"]], [2])
        self.assertEqual(planned["add"], 1)
        self.assertEqual(planned["steps"][0]["current"], "")

    def test_without_keep_positions_loaded_slots_pack_from_slot_one(self):
        printer = [{"loaded": False}, {"type": "PLA", "colour": "#FF0000", "preset": "X", "loaded": True}]
        planned = projectsync.plan(printer, [{"preset": "Y", "colour": "#FF0000"}])
        self.assertEqual(planned["steps"], [{"slot": 1, "type": "PLA", "current": "Y", "preset": "X", "colour": None}])
        self.assertEqual(planned["add"], 0)

    def test_a_preset_the_selector_does_not_offer_falls_back_to_generic(self):
        printer = [{"type": "PLA", "colour": "", "preset": "Spooler/Odd PLA"}]
        planned = projectsync.plan(printer, [{"preset": "Generic PLA @System", "colour": ""}],
                                   available=["Generic PLA @System"])
        self.assertIsNone(planned["steps"][0]["preset"])   # already the generic one: nothing to change
        self.assertIsNone(planned["steps"][0]["colour"])

    def test_an_unknown_material_without_preset_keeps_the_slot_preset(self):
        planned = projectsync.plan([{"type": "", "colour": None}], [{"preset": "Keep", "colour": None}])
        self.assertIsNone(planned["steps"][0]["preset"])

    def test_no_printer_slots_plans_nothing(self):
        self.assertEqual(projectsync.plan([], [{"preset": "A"}]), {"steps": [], "count": 1, "add": 0})


class ProjectSyncApplyTests(unittest.TestCase):
    def setUp(self):
        self.logs = []

    def step(self, slot, preset, colour, current="Old", type_="PLA"):
        return {"slot": slot, "preset": preset, "colour": colour, "current": current, "type": type_}

    def test_tools_route_adds_slots_and_sets_colours_through_tools(self):
        host = FakeHost(tools=True)
        planned = {"steps": [self.step(1, "P1", "#FF0000"), self.step(2, None, "#00FF00")], "count": 1, "add": 1}
        done, problems = projectsync.apply(planned, orca_with(host), self.logs.append)
        self.assertEqual(problems, [])
        self.assertEqual(done, [[1, "P1"], [2, "Old"]])
        self.assertEqual([c[0] for c in host.calls], ["filament_add", "filament_set_colour", "filament_set_colour"])
        self.assertEqual(host.commits, [(1, "P1", {})])

    def test_refused_add_reports_the_missing_slots_and_skips_their_steps(self):
        host = FakeHost(tools=True, add_fails_after=1)
        planned = {"steps": [self.step(1, "P1", None), self.step(3, "P3", None)], "count": 1, "add": 2}
        done, problems = projectsync.apply(planned, orca_with(host), self.logs.append)
        self.assertEqual(problems, [["add_slots", 1]])
        self.assertEqual(done, [[1, "P1"]])
        self.assertTrue(any("filament_add refused" in m for m in self.logs))

    def test_no_tools_add_slots_becomes_a_note(self):
        host = FakeHost()
        done, problems = projectsync.apply({"steps": [], "count": 0, "add": 2}, orca_with(host), self.logs.append)
        self.assertEqual((done, problems), ([], [["add_slots", 2]]))

    def test_set_slot_color_route_is_used_without_tools(self):
        host = FakeHost(set_slot_color=True)
        done, _ = projectsync.apply({"steps": [self.step(1, None, "#123456")], "count": 1, "add": 0},
                                    orca_with(host), self.logs.append)
        self.assertEqual(host.colours, [(1, ["#123456"])])
        self.assertEqual(done, [[1, "Old"]])

    def test_colour_route_failure_falls_back_to_by_hand_for_the_rest(self):
        host = FakeHost(tools=True, colour_fails=True)
        planned = {"steps": [self.step(1, "P1", "#FF0000"), self.step(2, None, "#00FF00")], "count": 2, "add": 0}
        done, problems = projectsync.apply(planned, orca_with(host), self.logs.append)
        self.assertEqual(done, [[1, "P1"]])
        self.assertEqual(problems, [["colour_by_hand", None]])
        self.assertEqual(host.commits, [(1, "P1", {})])   # never a colour in the transaction after a route refusal

    def test_transaction_colour_when_there_is_no_route(self):
        host = FakeHost()
        done, problems = projectsync.apply({"steps": [self.step(1, "P1", "#ABCDEF")], "count": 1, "add": 0},
                                           orca_with(host), self.logs.append)
        self.assertEqual(host.commits, [(1, "P1", {"filament_colour": "#ABCDEF"})])
        self.assertEqual((done, problems), ([[1, "P1"]], []))

    def test_transaction_refusing_filament_colour_sets_the_preset_alone_and_asks_for_colours(self):
        host = FakeHost()
        host.refuse_tx_colour = "unknown key filament_colour"
        planned = {"steps": [self.step(1, "P1", "#ABCDEF"), self.step(2, None, "#000001")], "count": 2, "add": 0}
        done, problems = projectsync.apply(planned, orca_with(host), self.logs.append)
        self.assertEqual(host.commits, [(1, "P1", {})])
        self.assertEqual(done, [[1, "P1"]])
        self.assertEqual(problems, [["colour_by_hand", None]])

    def test_transaction_refusing_colour_on_a_colour_only_step_changes_nothing(self):
        host = FakeHost()
        host.refuse_tx_colour = "filament_colour is read only"
        done, problems = projectsync.apply({"steps": [self.step(1, None, "#ABCDEF")], "count": 1, "add": 0},
                                           orca_with(host), self.logs.append)
        self.assertEqual((done, problems, host.commits), ([], [["colour_by_hand", None]], []))

    def test_another_transaction_error_fails_that_slot_only(self):
        host = FakeHost()
        host.fail_slots = {1}
        planned = {"steps": [self.step(1, "P1", "#ABCDEF"), self.step(2, "P2", None)], "count": 2, "add": 0}
        done, problems = projectsync.apply(planned, orca_with(host), self.logs.append)
        self.assertEqual(done, [[2, "P2"]])
        self.assertEqual(problems, [["slot_failed", 1]])

    def test_colour_without_a_preset_name_and_no_route_is_left_by_hand(self):
        host = FakeHost()
        done, problems = projectsync.apply({"steps": [self.step(1, None, "#ABCDEF", current="")], "count": 1,
                                            "add": 0}, orca_with(host), self.logs.append)
        self.assertEqual((done, problems), ([], [["colour_by_hand", None]]))


class ProjectSyncTextTests(unittest.TestCase):
    def test_language_maps_loose_tags(self):
        self.assertEqual(projectsync.language("pt_BR"), "pt-BR")
        self.assertEqual(projectsync.language("de-AT"), "de")
        self.assertEqual(projectsync.language(None), "en")
        self.assertEqual(projectsync.language("xx"), "en")

    def test_problem_text_fills_the_value(self):
        self.assertEqual(projectsync.problem_text(["slot_failed", 3], "de"), "Nicht geändert: Filament 3.")

    def test_preset_label_strips_plugin_folders_and_printer(self):
        self.assertEqual(projectsync.preset_label("_local/spooler/Spooler/My PLA @Snapmaker U1"), "My PLA")
        self.assertEqual(projectsync.preset_label("Spooler/My PLA @Snapmaker U1", keep_printer=True),
                         "My PLA @Snapmaker U1")
        self.assertEqual(projectsync.preset_label(None), "")
        self.assertEqual(projectsync.preset_label("Spooler/ @U1"), "@U1")

    def test_summary_ok_when_done_without_notes(self):
        self.assertEqual(projectsync.summary([[1, "P"]], []),
                         {"severity": "ok", "text": "Project filaments set from the printer."})

    def test_summary_warn_dedupes_notes(self):
        out = projectsync.summary([], [["colour_by_hand", None], ["colour_by_hand", None]])
        self.assertEqual(out["severity"], "warn")
        self.assertEqual(out["text"].count("Only the colours"), 1)
        self.assertNotIn("already match", out["text"])   # foundation 5.19.8: not true next to a note

    def test_summary_error_names_failed_slots_once(self):
        out = projectsync.summary([[2, "P"]], [["slot_failed", 1], ["slot_failed", 1], ["slot_failed", 3]], "en")
        self.assertEqual(out["severity"], "error")
        self.assertTrue(out["text"].endswith("Not changed: filament 1, 3."))

    def test_text_is_the_summary_line(self):
        self.assertEqual(projectsync.text([], [], "es"), "Los filamentos del proyecto ya coinciden con la impresora.")


# ====================================================================== extended

class FakeMr:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def raw(self, method, path, body=None, headers=None, timeout=None):
        self.calls.append((method, path, body, headers, timeout))
        if self.error is not None:
            raise self.error
        return self.answer


JSON = {"Content-Type": "application/json"}


class ExtendedTests(unittest.TestCase):
    def test_settings_without_json_means_no_api(self):
        e = extended.Extended(FakeMr((b"<html>", {"Content-Type": "text/html"})))
        with self.assertRaisesRegex(PrinterError, "not available"):
            e.settings()

    def test_probe_os_error_is_not_conclusive(self):
        self.assertEqual(extended.Extended(FakeMr(error=ConnectionRefusedError())).probe(), (None, False))

    def test_probe_broken_json_is_not_conclusive(self):
        self.assertEqual(extended.Extended(FakeMr((b"{nope", JSON))).probe(), (None, False))

    def test_probe_json_that_is_not_an_object_is_not_conclusive(self):
        self.assertEqual(extended.Extended(FakeMr((b"[1]", JSON))).probe(), (None, False))

    def test_probe_4xx_is_conclusive_and_5xx_is_not(self):
        e404, e503 = PrinterError("x"), PrinterError("y")
        e404.status, e503.status = 404, 503
        self.assertEqual(extended.Extended(FakeMr(error=e404)).probe(), (None, True))
        self.assertEqual(extended.Extended(FakeMr(error=e503)).probe(), (None, False))

    def test_unsupported_action_is_refused_before_any_request(self):
        mr = FakeMr()
        with self.assertRaisesRegex(PrinterError, "unsupported action"):
            extended.Extended(mr).action("format-disk")
        self.assertEqual(mr.calls, [])

    def test_action_posts_and_reads_the_log(self):
        mr = FakeMr((b"working\nSUCCESS: restarted\n", {}))
        self.assertTrue(extended.Extended(mr).action("restart-klipper")["ok"])
        self.assertEqual(mr.calls[0][:2], ("POST", "/firmware-config/api/action/restart-klipper"))

    def test_set_refuses_bad_inputs(self):
        e = extended.Extended(FakeMr((b"SUCCESS", {})))
        for inputs in ("x", {"lower": "v"}, {"URL": 5}, {"URL": "x" * 513}):
            with self.assertRaisesRegex(PrinterError, "invalid inputs"):
                e.set("spoolman", "enabled", inputs)

    def test_set_sends_inputs_as_json(self):
        mr = FakeMr((b"SUCCESS: ok", {}))
        extended.Extended(mr).set("spoolman", "enabled", {"SPOOLMAN_URL": "http://x:7912"})
        self.assertEqual(json.loads(mr.calls[0][2]), {"SPOOLMAN_URL": "http://x:7912"})
        self.assertEqual(mr.calls[0][3], {"Content-Type": "application/json"})

    def test_outcome_without_an_ending_is_unknown(self):
        out = extended._outcome(b"step 1\nstep 2\n")
        self.assertIsNone(out["ok"])
        self.assertIn("error", out)

    def test_outcome_lowercase_error_raises(self):
        with self.assertRaisesRegex(PrinterError, "error: disk full"):
            extended._outcome(b"error: disk full\n")

    def test_outcome_of_an_empty_log_is_unknown(self):
        self.assertIsNone(extended._outcome(b"")["ok"])

    def settings_with(self, **item):
        base = {"id": "ssh", "options": {"true": {"label": "On"}}}
        base.update(item)
        return {"g": {"items": [base]}}

    def test_inputs_that_are_not_a_list_are_refused(self):
        with self.assertRaisesRegex(PrinterError, "inputs"):
            extended.normalize_settings(self.settings_with(options={"true": {"inputs": {"NAME": 1}}}))

    def test_an_input_with_a_bad_name_is_refused(self):
        with self.assertRaisesRegex(PrinterError, "input"):
            extended.normalize_settings(self.settings_with(options={"true": {"inputs": [{"name": "lower"}]}}))

    def test_an_option_that_is_not_an_object_is_refused(self):
        with self.assertRaisesRegex(PrinterError, "option"):
            extended.normalize_settings(self.settings_with(options={"true": "On"}))

    def test_an_option_with_a_bad_value_is_refused(self):
        with self.assertRaisesRegex(PrinterError, "option"):
            extended.normalize_settings(self.settings_with(options={"a b": {}}))

    def test_a_top_level_that_is_not_an_object_is_refused(self):
        with self.assertRaisesRegex(PrinterError, "top level"):
            extended.normalize_settings([])

    def test_input_label_and_confirm_defaults(self):
        groups = extended.normalize_settings(self.settings_with(
            options={"true": {"confirm": True, "inputs": [{"name": "URL", "label": None}]}, "false": {"confirm": 0}}))
        opts = groups[0]["items"][0]["options"]
        self.assertEqual(opts[0]["inputs"][0], {"name": "URL", "label": "URL", "placeholder": "", "regex": ""})
        self.assertEqual(opts[0]["confirm"], "Apply this change?")
        self.assertEqual(opts[1]["confirm"], "")
        self.assertEqual(groups[0]["label"], "g")


# ====================================================================== trays

class TraysTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))
        patcher = mock.patch.object(trays, "_files", {})
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, doc):
        path = os.path.join(self.dir, name + ".json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))
        return path

    def test_a_missing_file_gives_nothing(self):
        index = {"P": {"file": os.path.join(self.dir, "gone.json")}}
        self.assertEqual(trays.preset_filament("P", index), ("", ""))

    def test_broken_json_gives_nothing(self):
        index = {"P": {"file": self.write("P", "{not json")}}
        self.assertEqual(trays.preset_filament("P", index), ("", ""))

    def test_json_that_is_not_an_object_gives_nothing(self):
        index = {"P": {"file": self.write("P", "[1, 2]")}}
        self.assertEqual(trays.preset_filament("P", index), ("", ""))

    def test_a_second_read_uses_the_cache(self):
        index = {"P": {"file": self.write("P", {"filament_id": ["GFL99"], "filament_type": ["PLA"]})}}
        self.assertEqual(trays.preset_filament("P", index), ("GFL99", "PLA"))
        with mock.patch("builtins.open", side_effect=AssertionError("read again")):
            self.assertEqual(trays.preset_filament("P", index), ("GFL99", "PLA"))

    def test_inherits_chain_stops_at_the_depth_limit(self):
        for i in range(10):
            self.write("p%d" % i, {"inherits": "p%d" % (i + 1)})
        self.write("p10", {"filament_id": "DEEP", "filament_type": "PLA"})
        index = {"P": {"file": os.path.join(self.dir, "p0.json")}}
        self.assertEqual(trays.preset_filament("P", index), ("", ""))

    def test_inherits_into_a_missing_parent_keeps_what_was_found(self):
        index = {"P": {"file": self.write("P", {"filament_type": " PETG ", "inherits": "missing"})}}
        self.assertEqual(trays.preset_filament("P", index), ("", "PETG"))

    def test_user_preset_reports_its_parent(self):
        parent = self.write("Base", {"filament_id": "GFB", "filament_type": "ABS"})
        index = {"Mine": {"file": "unused", "user": True, "inherits": "Base"}, "Base": {"file": parent}}
        self.assertEqual(trays.preset_filament("Mine", index), ("GFB", "ABS"))

    def test_unknown_or_empty_name(self):
        self.assertEqual(trays.preset_filament("", {}), ("", ""))
        self.assertEqual(trays.preset_filament("X", {"X": {}}), ("", ""))


# ====================================================================== stockview

class FakePeers:
    def __init__(self, spooler=None, stock=None):
        self.spooler_state = spooler or {"state": "active", "origin": "http://spool:7912", "text": "", "detail": "",
                                         "version": "1", "session": "s"}
        self.stock_doc = stock or {"state": "ok", "key": "K", "rows": [], "code": "ok", "text": ""}
        self.wanted, self.changed = [], 0

    def stock(self):
        return dict(self.spooler_state), dict(self.stock_doc)

    def spooler(self):
        return self.spooler_state

    def want_stock(self, refresh):
        self.wanted.append(refresh)

    def links_changed(self):
        self.changed += 1


class Stock(stockview.StockMixin):
    def __init__(self, target=None, spools=None, path=None, read=None):
        self.lock = threading.RLock()
        self.target, self.spools, self.bindings, self.spools_fresh = target, list(spools or []), {}, False
        self.spool_cache_path, self._cache_saved, self.logs = path, None, []
        self.firmware, self.spoolman, self.spoolman_link = {"kind": "stock"}, None, ""
        self.read, self.bound = read, []

    def log(self, msg):
        self.logs.append(msg)

    def _snapshot(self):
        return 1, None, self.target

    def _ctx(self):
        return self._snapshot()

    def cmd_spools(self):
        if isinstance(self.read, Exception):
            raise self.read
        if self.read is not None:
            self.spools, self.spools_fresh = list(self.read), True

    def cmd_bind_spool(self, head, spool_id, force=False):
        self.bound.append((head, spool_id, force))
        return {"bindings": {str(head): spool_id}}


class StockViewTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))
        self.path = os.path.join(self.dir, "spools.json")
        self.target = Target("10.0.0.5", spoolman_url="http://spool:7912")

    def save(self, doc):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(doc, f)

    def test_cache_with_bindings_that_are_not_numbers_is_ignored(self):
        self.save({"version": stockview.SPOOL_CACHE_VERSION, "spools": {"http://spool:7912": [{"id": 1}]},
                   "bindings": {self.target.ident: {"a": "b"}}})
        s = Stock(self.target, path=self.path)
        s.load_spool_cache(self.target)
        self.assertEqual((s.spools, s.bindings), ([], {}))

    def test_cache_is_not_loaded_for_a_printer_no_longer_selected(self):
        self.save({"version": stockview.SPOOL_CACHE_VERSION, "spools": {"http://spool:7912": [{"id": 1}]},
                   "bindings": {}})
        s = Stock(Target("10.0.0.6"), path=self.path)
        s.load_spool_cache(self.target)
        self.assertEqual(s.spools, [])

    def test_save_without_a_printer_writes_nothing(self):
        s = Stock(None, path=self.path)
        s.save_spool_cache()
        self.assertFalse(os.path.exists(self.path))

    def test_save_failure_is_logged_and_retried_next_time(self):
        s = Stock(self.target, spools=[{"id": 3}], path=self.path)
        with mock.patch.object(stockview.peers, "write_json", side_effect=OSError("disk full")):
            s.save_spool_cache()
        self.assertTrue(any("can't save the spool list" in m for m in s.logs))
        self.assertIsNone(s._cache_saved)
        s.save_spool_cache()
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["spools"], {"http://spool:7912": [{"id": 3}]})

    def test_without_peers_want_stock_and_links_changed_do_nothing(self):
        s = Stock(self.target)
        s.want_stock(True)
        s.links_changed()
        self.assertEqual(s.spooler_spoolman(), "")

    def test_own_stock_without_a_printer_is_none(self):
        self.assertIsNone(Stock(None).own_stock(None))

    def test_own_stock_read_failure_with_spoolman_set_is_own_error(self):
        s = Stock(self.target, read=sm.SpoolmanError("refused"))
        out = s.own_stock(self.target)
        self.assertEqual((out["state"], out["code"], out["detail"]), ("error", "own_error", "refused"))

    def test_own_stock_without_any_spoolman_is_no_spoolman(self):
        target = Target("10.0.0.5")
        out = Stock(target, read=PrinterError("none")).own_stock(target)
        self.assertEqual(out["code"], "no_spoolman")

    def test_own_stock_rows_skip_archived_and_fill_defaults(self):
        s = Stock(self.target, read=[{"id": 1, "archived": True}, {"id": 2, "name": None, "vendor": ""}])
        out = s.own_stock(self.target)
        self.assertEqual([r["id"] for r in out["rows"]], [2])
        self.assertEqual((out["rows"][0]["vendor"], out["rows"][0]["name"]), ("Generic", ""))
        self.assertEqual(out["key"], stockview.OWN_KEY + "http://spool:7912")

    def test_usage_owner(self):
        s = Stock(self.target)
        self.assertEqual(s._usage_owner(None), "unknown")
        self.assertEqual(s._usage_owner(self.target), "u1control")
        s.spoolman = types.SimpleNamespace(via_moonraker=True)
        self.assertEqual(s._usage_owner(self.target), "printer")
        s.spoolman = None
        self.assertEqual(s._usage_owner(Target("h", spoolman_report_usage=False)), "off")
        s.firmware = {"kind": "extended"}
        self.assertEqual(s._usage_owner(self.target), "printer")

    def test_stock_without_peers_or_printer_stays_unavailable(self):
        out = Stock(None).cmd_stock()
        self.assertEqual((out["stock"]["state"], out["spooler"]["state"], out["same_spoolman"]),
                         ("unavailable", "absent", None))

    def test_stock_from_spooler_reports_the_same_spoolman(self):
        s = Stock(self.target)
        s.peers = FakePeers()
        out = s.cmd_stock(refresh=True)
        self.assertTrue(out["same_spoolman"])
        self.assertNotIn("session", out["spooler"])
        self.assertEqual(s.peers.wanted, [True])

    def test_assign_without_peers_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Spooler"):
            Stock(self.target).cmd_stock_assign(0, 5, "K")

    def test_assign_while_spooler_is_not_active_is_refused(self):
        s = Stock(self.target)
        s.peers = FakePeers(spooler={"state": "stale", "origin": "", "text": "Spooler stopped answering."})
        with self.assertRaisesRegex(ValueError, "stopped answering"):
            s.cmd_stock_assign(0, 5, "K")

    def test_assign_of_a_spool_gone_from_the_list_is_refused(self):
        s = Stock(self.target)
        s.peers = FakePeers()
        with self.assertRaisesRegex(ValueError, "no longer in Spooler"):
            s.cmd_stock_assign(0, 5, "K")

    def test_assign_with_a_changed_key_is_refused(self):
        s = Stock(self.target)
        s.peers = FakePeers()
        with self.assertRaisesRegex(ValueError, "changed"):
            s.cmd_stock_assign(0, 5, "OTHER")

    def test_assign_from_own_stock_with_a_stale_key_is_refused(self):
        s = Stock(self.target)
        with self.assertRaisesRegex(ValueError, "changed"):
            s.cmd_stock_assign(0, 5, stockview.OWN_KEY + "http://elsewhere:7912")
        self.assertEqual(s.bound, [])

    def test_assign_from_own_stock_binds(self):
        s = Stock(self.target)
        s.cmd_stock_assign(1, 5, stockview.OWN_KEY + "http://spool:7912", force=1)
        self.assertEqual(s.bound, [(1, 5, True)])

    def test_assign_args_are_checked(self):
        for spool in (0, True, "5", -1):
            with self.assertRaises(ValueError):
                Stock(self.target).cmd_stock_assign(0, spool, "K")
        with self.assertRaises(ValueError):
            Stock(self.target).cmd_stock_assign(0, 5, "")

    def test_assign_refuses_another_filament_in_our_spoolman(self):
        s = Stock(self.target, spools=[{"id": 5, "filament_id": 1}], read=[{"id": 5, "filament_id": 1}])
        s.peers = FakePeers(stock={"state": "ok", "key": "K", "rows": [{"id": 5, "filament_id": 2, "name": "N"}]})
        with self.assertRaisesRegex(ValueError, "another filament"):
            s.cmd_stock_assign(0, 5, "K")

    def test_assign_refuses_a_different_spoolman(self):
        s = Stock(Target("10.0.0.5", spoolman_url="http://other:7912"))
        s.peers = FakePeers(stock={"state": "ok", "key": "K", "rows": [{"id": 5, "filament_id": None}]})
        with self.assertRaisesRegex(ValueError, "isn't the one Spooler uses"):
            s.cmd_stock_assign(0, 5, "K")


# ====================================================================== moonraker

class Resp(io.BytesIO):
    def __init__(self, data=b"{}", headers=None):
        super().__init__(data)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Opener:
    def __init__(self, *answers):
        self.answers, self.urls = list(answers), []

    def open(self, req, timeout=None):
        self.urls.append(req.full_url)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


class MoonrakerTests(unittest.TestCase):
    def test_log_once_never_raises_on_a_broken_stream(self):
        broken = mock.Mock()
        broken.write.side_effect = UnicodeEncodeError("cp1252", "x", 0, 1, "no")
        with mock.patch.object(moonraker, "_recent_logged", {}), mock.patch.object(sys, "stderr", broken):
            moonraker.log_once("ünïcode")
            self.assertIn("ünïcode", moonraker._recent_logged)

    def test_download_connection_failure_says_why(self):
        mr = Moonraker("10.0.0.9", opener=Opener(urllib.error.URLError(ConnectionRefusedError())))
        opened = []
        with self.assertRaisesRegex(PrinterError, "download failed: the connection was refused"):
            mr.download_to("gcodes/a.gcode", lambda: opened.append(1))
        self.assertEqual(opened, [])

    def test_a_timeout_on_the_first_port_does_not_try_the_second(self):
        opener = Opener(urllib.error.URLError(socket.timeout("timed out")))
        mr = Moonraker("10.0.0.9", opener=opener)
        with self.assertRaisesRegex(PrinterError, "timed out"):
            mr.info()
        self.assertEqual(len(opener.urls), 1)

    def test_upload_connection_failure_says_why(self):
        fd, path = tempfile.mkstemp()
        os.write(fd, b"G1 X1\n")
        os.close(fd)
        self.addCleanup(os.remove, path)
        mr = Moonraker("10.0.0.9", opener=Opener(ConnectionResetError("reset")))
        mr.base = mr.candidates[0]
        with self.assertRaisesRegex(PrinterError, "upload failed"):
            mr.upload(path, "a.gcode")

    def test_upload_answer_that_is_not_json_does_not_confirm_the_file(self):
        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, path)
        mr = Moonraker("10.0.0.9", opener=Opener(Resp(b"<html>ok</html>")))
        mr.base = mr.candidates[0]
        with self.assertRaisesRegex(PrinterError, "file may have arrived"):
            mr.upload(path, "a.gcode")

    def test_delete_directory_sends_force(self):
        opener = Opener(Resp(b'{"result": {"ok": 1}}'))
        mr = Moonraker("10.0.0.9", opener=opener)
        self.assertEqual(mr.delete_directory("gcodes/old", force=True), {"ok": 1})
        self.assertIn("path=gcodes%2Fold&force=true", opener.urls[0])

    def test_access_denied_names_the_api_key(self):
        err = urllib.error.HTTPError("http://10.0.0.9/printer/info", 401, "Unauthorized", {},
                                     io.BytesIO(b'{"error": {"message": "Unauthorized"}}'))
        mr = Moonraker("10.0.0.9", opener=Opener(err))
        with self.assertRaisesRegex(PrinterError, "access denied \\(Unauthorized\\); set the API key") as cm:
            mr.info()
        self.assertEqual(cm.exception.status, 401)

    def test_ws_call_closes_the_socket_when_tls_fails(self):
        plain = mock.Mock()
        ctx = mock.Mock()
        ctx.wrap_socket.side_effect = ssl.SSLError("handshake")
        with mock.patch.object(moonraker, "ask_host_wide"), \
                mock.patch.object(moonraker.socket, "create_connection", return_value=plain), \
                mock.patch.object(moonraker.ssl, "create_default_context", return_value=ctx):
            with self.assertRaises(ssl.SSLError):
                Moonraker("https://u1.example.com").ws_call("server.info")
        plain.close.assert_called_once()
        ctx.wrap_socket.assert_called_once_with(plain, server_hostname="u1.example.com")


def frame(opcode, payload, fin=True, length_override=None):
    n = len(payload) if length_override is None else length_override
    b1 = (0x80 if fin else 0) | opcode
    if n < 126:
        head = struct.pack("!BB", b1, n)
    elif n < 65536:
        head = struct.pack("!BBH", b1, 126, n)
    else:
        head = struct.pack("!BBQ", b1, 127, n)
    return head + payload


class WsRecvTests(unittest.TestCase):
    def reader(self, data):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(data)
        b.shutdown(socket.SHUT_WR)
        self.peer = b
        return moonraker._Reader(a)

    def test_medium_length_frame(self):
        text = "x" * 300
        self.assertEqual(moonraker._ws_recv(self.reader(frame(1, text.encode()))), text)

    def test_long_length_over_the_limit_is_refused(self):
        data = frame(1, b"", length_override=70000)
        with self.assertRaisesRegex(PrinterError, "too large"):
            moonraker._ws_recv(self.reader(data), limit=65536)

    def test_close_frame_raises(self):
        with self.assertRaisesRegex(PrinterError, "websocket closed"):
            moonraker._ws_recv(self.reader(frame(8, b"")))

    def test_ping_is_answered_pong_and_binary_are_skipped(self):
        data = frame(9, b"hi") + frame(0xA, b"") + frame(2, b"\x00", fin=False) + frame(0, b"\x01") + \
            frame(1, b"he", fin=False) + frame(0, b"llo")
        reader = self.reader(data)
        self.assertEqual(moonraker._ws_recv(reader), "hello")
        pong = self.peer.recv(64)
        self.assertEqual(pong[0], 0x8A)   # FIN + pong

    def test_long_client_frames_round_trip(self):
        for size in (200, 70000):
            a, b = socket.socketpair()
            self.addCleanup(a.close)
            self.addCleanup(b.close)
            text = "y" * size
            sender = threading.Thread(target=moonraker._ws_send, args=(b, text))
            sender.start()
            self.assertEqual(moonraker._ws_recv(moonraker._Reader(a)), text)
            sender.join(5)

    def test_a_stream_that_ends_mid_frame_raises(self):
        with self.assertRaisesRegex(PrinterError, "websocket closed"):
            moonraker._ws_recv(self.reader(b"\x81"))

    def test_handshake_cut_short_raises(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        b.sendall(b"HTTP/1.1 101 Switching")
        b.close()
        with self.assertRaisesRegex(PrinterError, "handshake"):
            moonraker._read_handshake(a)


class FakeWs:
    """One-connection websocket server on 127.0.0.1 answering a ws_call in the way `mode` says."""

    def __init__(self, mode):
        self.mode = mode
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        conn, _ = self.sock.accept()
        with conn:
            head, _ = moonraker._read_handshake(conn)
            key = next(l.split(b":", 1)[1].strip() for l in head.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key"))
            if self.mode == "refuse":
                conn.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                return
            import base64
            import hashlib
            accept = base64.b64encode(hashlib.sha1(key + moonraker.WS_GUID).digest())
            if self.mode == "badaccept":
                accept = b"nope"
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            try:
                req = json.loads(moonraker._ws_recv(moonraker._Reader(conn)))
            except PrinterError:   # the client gave up on the handshake
                return
            if self.mode == "error":
                answer = {"id": req["id"], "error": {"message": "Method not found"}}
            elif self.mode == "errortext":
                answer = {"id": req["id"], "error": "plain"}
            elif self.mode == "spam":
                try:
                    for _ in range(40):
                        conn.sendall(frame(1, json.dumps({"method": "notify_status_update"}).encode()))
                        time.sleep(0.02)
                except OSError:
                    pass
                return
            else:
                answer = {"id": req["id"], "result": {"ok": True}}
            conn.sendall(frame(1, json.dumps({"method": "notify"}).encode()) + frame(1, json.dumps(answer).encode()))

    def close(self):
        self.thread.join(5)
        self.sock.close()


class WsCallTests(unittest.TestCase):
    def call(self, mode, timeout=3):
        ws = FakeWs(mode)
        self.addCleanup(ws.close)
        mr = Moonraker("127.0.0.1:%d" % ws.port, api_key="k")
        with mock.patch.object(moonraker, "ask_host_wide"):
            return mr.ws_call("server.info", timeout=timeout)

    def test_result(self):
        self.assertEqual(self.call("result"), {"ok": True})

    def test_refused_upgrade(self):
        with self.assertRaisesRegex(PrinterError, "refused the websocket"):
            self.call("refuse")

    def test_bad_accept(self):
        with self.assertRaisesRegex(PrinterError, "bad websocket handshake"):
            self.call("badaccept")

    def test_error_object(self):
        with self.assertRaisesRegex(PrinterError, "Method not found"):
            self.call("error")

    def test_error_text(self):
        with self.assertRaisesRegex(PrinterError, "printer said: plain"):
            self.call("errortext")

    def test_no_answer_before_the_deadline(self):
        with self.assertRaisesRegex(PrinterError, "didn't answer server.info"):
            self.call("spam", timeout=0.2)


# ====================================================================== service

def make(test, client=None, **target):
    client = client or mock.MagicMock()
    client.query.return_value = idle_status()
    client.address = "10.0.0.7"
    pub, logs = [], []
    svc = Service(pub.append, log=logs.append, client_factory=lambda h, k: client)
    test.addCleanup(svc.close)
    svc.set_target(Target("10.0.0.7", **target))
    return svc, client, pub, logs


def run(svc, pub, cmd, **args):
    svc._run("r%d" % len(pub), cmd, args)
    return pub[-1]


class ServicePlumbingTests(unittest.TestCase):
    def test_touch_camera_and_screen_on_twice_keep_state(self):
        pub = []
        svc = Service(pub.append, log=lambda m: None)
        self.addCleanup(svc.close)
        svc.touch(camera=True, screen=True)
        svc.frame_same, svc.screen_digest = 3, b"d"
        svc.touch(camera=True, screen=True)   # already on: no fresh start
        self.assertEqual((svc.frame_same, svc.screen_digest), (3, b"d"))
        svc.camera_keepalive_at = 99.0
        svc.touch(camera=False, screen=False)
        self.assertEqual((svc.camera_on, svc.screen_on, svc.camera_keepalive_at), (False, False, 0.0))

    def test_close_from_one_of_its_own_threads_does_not_join_itself(self):
        svc = Service(lambda m: None, log=lambda m: None)
        done = threading.Event()

        def closer():
            svc.close()
            done.set()
        t = threading.Thread(target=closer)
        svc.tracker = t
        t.start()
        self.assertTrue(done.wait(5))

    def test_an_unexpected_error_is_logged_and_answered(self):
        svc, client, pub, logs = make(self)
        client.resume.side_effect = KeyError("boom")
        reply = run(svc, pub, "resume")
        self.assertIn("resume failed", reply["error"])
        self.assertTrue(any("Traceback" in m for m in logs))

    def test_notice_for_an_older_printer_is_dropped(self):
        svc, _, pub, _ = make(self)
        svc._notice("old", gen=svc.generation - 1)
        svc._notice("now", gen=svc.generation)
        self.assertEqual([m["text"] for m in pub if m.get("type") == "notice"], ["now"])

    def test_push_status_without_a_printer_raises(self):
        svc = Service(lambda m: None, log=lambda m: None)
        self.addCleanup(svc.close)
        with self.assertRaises(PrinterError):
            svc._push_status()

    def test_status_failed_for_an_older_printer_keeps_the_firmware_check(self):
        svc, _, _, _ = make(self)
        svc.firmware_sure, svc.firmware_retry_at = True, 5.0
        svc._status_failed(svc.generation - 1)
        self.assertEqual((svc.firmware_sure, svc.firmware_retry_at), (True, 5.0))
        svc._status_failed(svc.generation)
        self.assertEqual((svc.firmware_sure, svc.firmware_retry_at), (False, 0.0))

    def test_rfid_follow_for_an_older_printer_does_nothing(self):
        svc, _, pub, _ = make(self)
        svc._rfid_follow({"rfid": [None] * 4}, svc.generation - 1)
        self.assertIsNone(svc.last_rfid)


class ServiceCommandTests(unittest.TestCase):
    def setUp(self):
        self.svc, self.client, self.pub, self.logs = make(self)

    def run_cmd(self, cmd, **args):
        return run(self.svc, self.pub, cmd, **args)

    def test_simple_commands_reach_the_client(self):
        self.run_cmd("pause")
        self.client.pause.assert_called_once()
        self.client.cancel.return_value = "c"
        self.assertIn("error", self.run_cmd("cancel"))
        self.client.cancel.assert_not_called()
        self.svc.firmware_sure = True
        self.client.metadata.return_value = {"estimated_time": 100}
        self.client.query.return_value = idle_status("paused")
        self.client.query.return_value["print_stats"]["filename"] = "part.gcode"
        self.svc._push_status()
        job = {key: self.svc.last_view[key] for key in ("job_id", "filename")}
        self.assertEqual(self.run_cmd("cancel", job=job)["result"], "c")
        self.client.cancel.assert_called_once_with()
        self.run_cmd("resume")
        self.client.resume.assert_called_once()

    def test_light_speed_and_purifier(self):
        self.run_cmd("light", on=True)
        self.run_cmd("speed", percent=1000)
        self.run_cmd("purifier", mode="idle")
        scripts = [c.args[0] for c in self.client.gcode.call_args_list]
        self.assertEqual(scripts, ["SET_LED LED=cavity_led WHITE=1 SYNC=0", "M220 S300", "SET_PURIFIER_MODE MODE=0"])
        self.assertEqual(self.run_cmd("purifier", mode="turbo!")["error"], "bad purifier mode")
        mode = next(iter(u1.PURIFIER))
        self.run_cmd("purifier", mode=mode)
        self.assertEqual(self.client.gcode.call_args.args[0], u1.PURIFIER[mode])

    def test_unload_one_head(self):
        self.run_cmd("unload", head=2)
        self.assertEqual(self.client.gcode.call_args.args[0], u1.unload_command(2))

    def test_calibrate_and_power_loss(self):
        self.assertEqual(self.run_cmd("calibrate", kind="nope")["error"], "unknown calibration")
        self.run_cmd("calibrate", kind="flow")
        self.assertEqual(self.client.gcode.call_args.args[0], "FLOW_CALIBRATE")
        self.run_cmd("power_loss", action="resume")
        self.assertEqual(self.client.gcode.call_args.args[0], "SDCARD_PRINT_PL_RESTORE")
        self.assertEqual(self.run_cmd("power_loss", action="later")["error"], "bad action")

    def test_commands_unreadable_turn_the_extras_off(self):
        self.client.gcode_commands.side_effect = PrinterError("no help")
        self.assertEqual(self.run_cmd("cover_fan", fan="exhaust", percent=50)["error"], "not supported by this firmware")

    def test_gcode_empty_is_refused(self):
        self.assertEqual(self.run_cmd("gcode", script="  ")["error"], "empty command")
        self.client.gcode.assert_not_called()

    def test_gcode_store_failing_after_the_command_still_succeeds(self):
        self.client.request.side_effect = [{"gcode_store": [{"time": 1.0}]}, PrinterError("gone")]
        out = self.run_cmd("gcode", script="M115")["result"]
        self.assertEqual((out["ok"], out["output"]), (True, []))
        self.assertIn("gone", out["note"])

    def test_gcode_store_of_another_shape_says_replies_are_unavailable(self):
        self.client.request.return_value = {"gcode_store": "nope"}
        out = self.run_cmd("gcode", script="M115")["result"]
        self.assertIn("unexpected gcode store answer", out["note"])
        self.client.gcode.assert_called_once_with("M115", timeout=600)

    def test_console_lines_of_nothing_new(self):
        self.assertEqual(service_mod._console_lines([{"type": "response", "time": 1, "message": "ok"}], 2), [])
        self.assertEqual(service_mod._console_lines([{"type": "response", "time": 3, "message": "ok"}], 2), ["ok"])

    def test_feed_batch_end_failure_is_logged_and_the_step_error_wins(self):
        self.svc.gcode_cmds = frozenset([u1.BATCH_MACRO])
        calls = []

        def gcode(script, timeout=None):
            calls.append(script)
            if len(calls) > 1:
                raise PrinterError("step %d" % len(calls))
        self.client.gcode.side_effect = gcode
        self.assertEqual(self.run_cmd("load_many", heads=[0, 1])["error"], "step 2")
        self.assertTrue(any("ending it failed" in m for m in self.logs))

    def test_save_pa_without_a_reported_value_is_refused(self):
        self.svc.bindings = {0: 7}
        self.client.query.return_value = {}
        self.assertIn("didn't report T1", self.run_cmd("save_pa", head=0)["error"])

    def test_bed_mesh_rejects_bad_bounds_and_sizes(self):
        points = [[0.1, 0.2], [0.3, 0.4]]
        for lo, hi in (([0, 0], [1]), ([0, float("nan")], [1, 1]), ([5, 5], [5, 10])):
            self.client.query.return_value = {"bed_mesh": {"probed_matrix": points, "mesh_min": lo, "mesh_max": hi}}
            self.assertIsNone(self.run_cmd("bed_mesh")["result"], (lo, hi))

    def test_bed_mesh_without_a_profile_name(self):
        self.client.query.return_value = {"bed_mesh": {"probed_matrix": [[0, 1], [1, 0]], "mesh_min": [0, 0],
                                                       "mesh_max": [10, 20], "profile_name": ""}}
        self.assertEqual(self.run_cmd("bed_mesh")["result"],
                         {"points": [[0, 1], [1, 0]], "origin": [0, 0], "size": [10, 20]})

    def test_unbind_on_extended_firmware_goes_to_the_printer(self):
        self.svc.firmware = {"kind": "extended", "version": ""}
        self.svc.bindings = {1: 9}
        out = self.run_cmd("unbind_spool", head=1)["result"]
        self.client.gcode.assert_called_with("SET_SPOOL_ID CHANNEL=1 SPOOL_ID=0")
        self.assertEqual(out, {"bindings": {}})

    def test_unbind_of_an_unlinked_head_touches_nothing(self):
        with mock.patch.object(self.svc, "_spoolman") as spoolman:
            self.assertEqual(self.run_cmd("unbind_spool", head=3)["result"], {"bindings": {}})
        spoolman.assert_not_called()

    def test_connect_answer_for_a_printer_no_longer_selected_is_stale(self):
        def info():
            self.svc.generation += 1
            return {}
        self.client.info.side_effect = info
        self.client.raw.side_effect = OSError("no firmware config")
        self.assertEqual(self.run_cmd("connect")["error"], service_mod.STALE)

    def bump(self, value=None):
        def go(*a, **k):
            self.svc.generation += 1
            return value
        return go

    def test_spools_read_for_a_printer_no_longer_selected_is_stale(self):
        smc = mock.Mock(via_moonraker=False)
        smc.spools.side_effect = self.bump([])
        with mock.patch.object(self.svc, "_spoolman", return_value=smc):
            self.assertEqual(self.run_cmd("spools")["error"], service_mod.STALE)
        self.assertEqual(self.svc.spools, [])

    def test_unbind_finishing_after_a_printer_switch_keeps_the_links(self):
        self.svc.bindings = {2: 9}
        smc = mock.Mock()
        smc.spool.return_value = {"location": sm.LOCATION_FMT % (self.svc.target.name, 3)}   # still on T3
        smc.set_location.side_effect = self.bump()
        with mock.patch.object(self.svc, "_spoolman", return_value=smc):
            self.run_cmd("unbind_spool", head=2)
        smc.set_location.assert_called_once_with(9, "")
        self.assertEqual(self.svc.bindings, {2: 9})

    def test_reconcile_failure_is_logged(self):
        with mock.patch.object(self.svc, "cmd_spools", side_effect=sm.SpoolmanError("down")):
            self.svc._reconcile()
        self.assertTrue(any("re-reading Spoolman failed: down" in m for m in self.logs))


class ServiceMonitorTests(unittest.TestCase):
    def setUp(self):
        self.svc, self.client, self.pub, self.logs = make(self)

    def bound(self):
        return self.svc._bound(*self.svc._snapshot())

    def test_estimate_without_an_answer_is_asked_again(self):
        self.client.metadata.side_effect = PrinterError("no answer")
        self.assertIsNone(self.svc._estimate(self.client, "/a.gcode"))
        self.assertEqual(self.svc.job_estimate, (None, None))

    def test_estimate_of_a_missing_file_is_remembered(self):
        err = PrinterError("404")
        err.status = 404
        self.client.metadata.side_effect = err
        self.assertIsNone(self.svc._estimate(self.client, "a.gcode"))
        self.assertEqual(self.svc.job_estimate, ("a.gcode", None))

    def test_camera_keepalive_failure_is_logged_and_frame_still_read(self):
        self.client.ws_call.side_effect = PrinterError("ws down")
        self.client.raw.return_value = (b"\xff\xd8jpeg", {})
        with self.bound():
            self.svc._push_frame()
        self.assertTrue(any("camera.start_monitor: ws down" in m for m in self.logs))
        self.assertEqual(self.pub[-1]["type"], "frame")

    def test_camera_answer_that_is_not_a_jpeg_raises(self):
        self.svc.camera_keepalive_at = time.monotonic() + 100
        self.client.raw.return_value = (b"<html>", {})
        with self.bound(), self.assertRaisesRegex(PrinterError, "no image"):
            self.svc._push_frame()

    def test_screen_answer_that_is_not_a_png_is_a_screen_error(self):
        self.svc.firmware = {"kind": "extended", "version": ""}
        self.client.raw.return_value = (b"not png", {})
        with self.bound():
            self.svc._push_screen()
        self.assertEqual(self.pub[-1]["type"], "screen_error")
        self.assertIn("remote screen is off", self.pub[-1]["error"])

    def test_spoolman_refusal_during_a_printer_switch_leaves_the_link_unknown(self):
        svc = self.svc

        class Smc:
            via_moonraker, printer_spoolman = False, False

            def __init__(self, url, client):
                pass

            def connect(self):
                svc.generation += 1
                raise sm.SpoolmanError("none")
        with mock.patch.object(service_mod.sm, "Spoolman", Smc), mock.patch.object(svc, "spooler_spoolman", return_value=""):
            gen, client, target = svc._snapshot()
            with svc._bound(gen, client, target, pinned=True), self.assertRaises(sm.SpoolmanError):
                svc._spoolman()
        self.assertEqual(svc.spoolman_link, "")

    def test_spoolman_connected_after_a_printer_switch_is_not_kept(self):
        svc = self.svc

        class Smc:
            via_moonraker = True

            def __init__(self, url, client):
                pass

            def connect(self):
                svc.generation += 1
        with mock.patch.object(service_mod.sm, "Spoolman", Smc):
            gen, client, target = svc._snapshot()
            with svc._bound(gen, client, target, pinned=True):
                self.assertIsInstance(svc._spoolman(), Smc)
        self.assertIsNone(svc.spoolman)

    def follow_setup(self):
        svc = self.svc
        svc.target = Target("10.0.0.7", spoolman_url="http://spool:7912")
        svc.firmware = {"kind": "stock", "version": ""}
        head = {"type": "PLA", "colour": "#111111", "vendor": "Generic", "loaded": True, "official": False}
        svc.last_heads = [dict(head, colour="#EEEEEE")] + [dict(head) for _ in range(3)]
        svc.bindings = {0: 7}
        svc.spools = [{"id": 7, "vendor": "Generic", "name": "Black", "material": "PLA", "colour": "#111111"}]
        return {"heads": [dict(head) for _ in range(4)], "rfid": [None] * 4, "state": "standby", "machine_state": ""}

    def test_follow_keeps_a_head_still_showing_its_bound_spool(self):
        view = self.follow_setup()
        with mock.patch.object(self.svc, "cmd_spools"), mock.patch.object(self.svc, "_bind") as bind:
            self.svc._spoolman_follow(view, self.svc.generation)
        bind.assert_not_called()
        self.assertEqual(self.svc.last_heads, view["heads"])

    def test_follow_finishing_after_a_printer_switch_keeps_its_back_off(self):
        view = self.follow_setup()
        self.svc.follow_wait = 30.0
        with mock.patch.object(self.svc, "cmd_spools", side_effect=lambda: setattr(self.svc, "generation", self.svc.generation + 1)):
            self.svc._spoolman_follow(view, self.svc.generation)
        self.assertEqual(self.svc.follow_wait, 30.0)

    def test_follow_failing_after_a_printer_switch_says_nothing(self):
        view = self.follow_setup()

        def fail():
            self.svc.generation += 1
            raise sm.SpoolmanError("down")
        with mock.patch.object(self.svc, "cmd_spools", side_effect=fail):
            self.svc._spoolman_follow(view, self.svc.generation)
        self.assertEqual(self.svc.follow_wait, 0.0)
        self.assertFalse([m for m in self.pub if m.get("type") == "notice"])

    def status_setup(self):
        self.svc.firmware = {"kind": "stock", "version": ""}
        self.svc.firmware_sure, self.svc.firmware_retry_at = True, time.monotonic() + 600
        self.client.query.return_value = idle_status()
        self.client.metadata.return_value = {"estimated_time": 100}

    def test_status_answer_after_a_printer_switch_is_not_kept(self):
        self.status_setup()
        with mock.patch.object(self.svc.ledger, "observe", side_effect=self.bump_gen([])):
            self.svc._push_status()
        self.assertIsNone(self.svc.last_view)
        self.assertFalse([m for m in self.pub if m.get("type") == "status"])

    def test_status_is_not_published_when_the_printer_changes_at_the_end(self):
        self.status_setup()
        with mock.patch.object(self.svc, "_rfid_follow", side_effect=self.bump_gen(None)):
            self.svc._push_status()
        self.assertIsNotNone(self.svc.last_view)
        self.assertFalse([m for m in self.pub if m.get("type") == "status"])

    def bump_gen(self, value):
        def go(*a, **k):
            self.svc.generation += 1
            return value
        return go

    def test_follow_for_an_older_printer_does_nothing(self):
        self.svc._spoolman_follow({"heads": [1, 2, 3, 4]}, self.svc.generation - 1)
        self.assertIsNone(self.svc.last_heads)

    def test_set_binding_for_an_older_printer_keeps_the_links(self):
        self.svc.bindings = {0: 1}
        self.svc._set_binding(self.svc.generation - 1, 0, 5)
        self.assertEqual(self.svc.bindings, {0: 1})


if __name__ == "__main__":
    unittest.main()
