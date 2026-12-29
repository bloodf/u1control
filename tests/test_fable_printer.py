"""Fable review fixes for the printer, transport and service (U1-009 .. U1-086). Fakes only: no printer is contacted."""

import importlib.util
import io
import json
import math
import os
import socket
import sys
import tempfile
import types
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import agent  # noqa: E402
import extended  # noqa: E402
import fakes  # noqa: E402
import files  # noqa: E402
import fleet  # noqa: E402
import moonraker  # noqa: E402
import multiace_preflight as preflight  # noqa: E402
import settings  # noqa: E402
import u1  # noqa: E402
import usage  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
from test_multiace_preflight import PreflightBase  # noqa: E402

REFUSED = urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))


class Answer(io.BytesIO):
    def __init__(self, body, ctype="application/json"):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.headers = {"Content-Type": ctype}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    """answer(url) -> Answer or an exception to raise; every URL and timeout is kept."""

    def __init__(self, answer):
        self.answer, self.urls, self.timeouts = answer, [], []

    def open(self, req, timeout=None):
        self.urls.append(req.full_url)
        self.timeouts.append(timeout)
        got = self.answer(req.full_url)
        if isinstance(got, BaseException):
            raise got
        return got


def moonraker_only(url):
    """A U1 whose web server (port 80) is down: only Moonraker on :7125 answers."""
    if ":7125" not in url:
        return REFUSED
    return Answer({"result": {"state": "ready"}})


class WebServerPathTests(unittest.TestCase):   # U1-009
    def test_a_client_made_with_7125_asks_the_camera_on_port_80(self):
        op = Opener(lambda url: Answer(b"\xff\xd8x", "image/jpeg"))
        Moonraker("10.0.0.5:7125", opener=op).raw("GET", "/webcam/snapshot.jpg")
        self.assertEqual(op.urls, ["http://10.0.0.5/webcam/snapshot.jpg"])

    def test_screen_and_firmware_config_go_to_port_80_after_settling_on_7125(self):
        op = Opener(moonraker_only)
        mr = Moonraker("10.0.0.5", opener=op)
        mr.info()
        self.assertEqual(mr.base, "http://10.0.0.5:7125")
        for path in ("/screen/snapshot", "/firmware-config/api/status"):
            with self.assertRaises(PrinterError):
                mr.raw("GET", path)
            self.assertEqual(op.urls[-1], "http://10.0.0.5" + path)

    def test_reviewers_sequence_ends_with_the_probe_on_port_80(self):
        """p2/t4.py: port 80 refuses the first request only."""
        seen = []

        def answer(url):
            if ":7125" not in url:
                seen.append(url)
                if len(seen) == 1:
                    return REFUSED
                if "/firmware-config/api/status" in url:
                    return Answer({"firmware_version": "1.2.0-paxx12-18"})
            if "/printer/info" in url:
                return Answer({"result": {"software_version": "v1.2.0", "state": "ready"}})
            return urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b"{}"))

        op = Opener(answer)
        mr = Moonraker("10.0.0.5", opener=op)
        mr.info()
        status, conclusive = extended.Extended(mr).probe()
        self.assertEqual(op.urls[-1], "http://10.0.0.5/firmware-config/api/status")
        self.assertEqual((status, conclusive), ({"firmware_version": "1.2.0-paxx12-18"}, True))

    def test_a_pinned_fallback_port_is_forgotten_once_it_fails(self):
        down = []
        op = Opener(lambda url: REFUSED if down or ":7125" not in url else Answer({"result": {}}))
        mr = Moonraker("10.0.0.5", opener=op)
        mr.info()
        self.assertEqual(mr.base, "http://10.0.0.5:7125")
        down.append(1)
        with self.assertRaises(PrinterError):
            mr.info()
        self.assertIsNone(mr.base)
        down.clear()
        op.answer = lambda url: Answer({"result": {}})   # port 80 is back
        mr.info()
        self.assertEqual(mr.base, "http://10.0.0.5")

    def test_https_and_prefixed_addresses_keep_their_base(self):
        self.assertEqual(Moonraker("https://u1.example.com/u1").web, "https://u1.example.com/u1")
        self.assertEqual(Moonraker("10.0.0.5:8080").web, "http://10.0.0.5:8080")


class PrintActionTimeoutTests(unittest.TestCase):   # U1-010
    def test_pause_resume_cancel_wait_longer_than_the_poll(self):
        op = Opener(lambda url: Answer({"result": "ok"}))
        mr = Moonraker("10.0.0.5", timeout=3.0, opener=op)
        for action in ("pause", "resume", "cancel"):
            getattr(mr, action)()
            self.assertGreaterEqual(op.timeouts[-1], 30)

    def test_from_the_printers_tab_too(self):
        op = Opener(lambda url: Answer({"result": "ok"}))
        fleet._clients.clear()
        self.addCleanup(fleet._clients.clear)
        printers = [{"host": "10.0.0.5", "name": "A", "api_key": ""}]
        fleet.act(printers, "10.0.0.5", "pause", factory=lambda h, k: Moonraker(h, k, opener=op))
        self.assertEqual(fleet._clients[("10.0.0.5", "")].timeout, fleet.TIMEOUT)
        self.assertGreaterEqual(op.timeouts[-1], 30)

    def test_a_timeout_says_the_printer_may_still_be_doing_it(self):
        mr = Moonraker("10.0.0.5", opener=Opener(lambda url: urllib.error.URLError(socket.timeout("timed out"))))
        with self.assertRaisesRegex(PrinterError, "may still be doing it"):
            mr.cancel()


class LedgerLockTests(unittest.TestCase):   # U1-016
    def test_close_lets_a_fresh_load_claim_the_ledger(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "usage_ledger.json")
        svc = Service(lambda m: None, log=lambda m: None, ledger_path=path)
        self.assertTrue(svc.ledger.store.owned)
        svc.close()
        spec = importlib.util.spec_from_file_location("locks_reloaded", os.path.join(ROOT, "src", "u1control", "locks.py"))
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        self.assertTrue(fresh.claim(path + ".lock"))
        fresh.release(path + ".lock")


class MultiacePreflightTests(PreflightBase):   # U1-017, U1-047
    def test_an_empty_or_unlabelled_slot_is_skipped(self):
        self.client.live["live_slots"] += [{"ace": 1, "slot": 0, "material": "", "color": ""},
                                           {"ace": 1, "slot": 1, "material": "PLA", "color": "white"}]
        self.rewrite()

    def test_rgba_project_colours_compare_on_six_digits(self):
        with open(self.path, "wb") as f:
            f.write(self.original.replace(b"#ff0000;#00ff00", b"#FF0000FF;#00FF0080"))
        self.client.live["live_slots"][0]["color"] = "#ff0000ff"
        self.rewrite()

    def test_a_staged_copy_says_what_it_is(self):
        with self.assertRaisesRegex(PrinterError, "copy prepared for one multiACE print"):
            preflight.refuse_staged_reprint("gcodes/part-u1ma-" + "a" * 16 + ".gcode")


T1_CASES = {   # p2/t1.py
    "purifier_num": {"purifier": {"exhaust_fan": 0.5}},
    "led_dict": {"led cavity_led": {"color_data": {"a": 1}}},
    "feed_list": {"filament_feed left": [1, 2]},
    "ace_caps_list": {"ace": {"api_version": 1, "mode": "multi", "aces": [{"idx": 0, "caps": [1]}]}},
    "task_str": {"print_task_config": "x"},
    "nan_ace": {"ace": {"api_version": 1, "mode": "head", "aces": [{"idx": 0, "connected": True,
                                                                  "humidity": math.nan, "temp": math.inf, "slots": []}]}},
    "str_layer": {"print_stats": {"state": "printing", "filename": "a.gcode", "info": {"current_layer": "x"}}},
    "nan_layer": {"print_stats": {"state": "printing", "filename": "a.gcode", "info": {"current_layer": math.nan}}},
}


def status():
    return fakes.FakePrinter.status(types.SimpleNamespace(state="standby", task=fakes.task_config(), tags={}, extra={}))


def make(test, client, **kw):
    pub = []
    svc = Service(pub.append, log=lambda m: None, client_factory=lambda h, k: client, **kw)
    test.addCleanup(svc.close)
    svc.set_target(Target("10.0.0.7"))
    return svc, pub


class OddStatusTests(unittest.TestCase):   # U1-036, U1-084
    def test_reviewers_cases_give_a_view_and_a_device_tab_status(self):
        for name, st in T1_CASES.items():
            with self.subTest(name):
                view = u1.summarize(st)
                view["busy"], view["left"] = u1.machine_busy(view), u1.time_left(view)
                json.dumps(agent.push_status(view), allow_nan=False)

    def test_layer_and_ace_numbers_that_are_not_finite_are_zero(self):
        self.assertEqual([agent._int(v) for v in (math.nan, math.inf, "x", None, True, 7.9)], [0, 0, 0, 0, 0, 7])

    def test_unhashable_slot_idx_from_the_multiace_page_is_skipped(self):
        ace = u1.ace_view({"api_version": 1, "mode": "multi", "aces": [{"idx": 0, "slots": [{"material": "PLA"}]}]})
        state = {"aces": [{"idx": 0, "slots": [{"idx": [0], "material": "PETG"}, {"idx": 0, "brand": "X"}]}]}
        self.assertEqual(u1.ace_with_labels(ace, state)["units"][0]["slots"][0]["brand"], "X")

    def test_query_with_a_null_status_is_empty(self):
        for result in ({"status": None}, [], "x"):
            mr = Moonraker("10.0.0.5", opener=Opener(lambda url, r=result: Answer({"result": r})))
            self.assertEqual(mr.query({"print_stats": None}), {})

    def test_a_failing_spoolman_step_is_a_notice_not_offline(self):
        client = mock.MagicMock()
        client.query.return_value = status()
        svc, pub = make(self, client)
        svc.firmware, svc.firmware_sure = {**svc.firmware, "kind": "stock"}, True
        with mock.patch.object(svc, "_spoolman_follow", side_effect=RuntimeError("boom")), \
                mock.patch.object(svc, "_mirror_locations", side_effect=KeyError("x")):
            svc._push_status()
            svc._push_status()
        kinds = [m["type"] for m in pub]
        self.assertIn("status", kinds)
        self.assertNotIn("offline", kinds)
        self.assertEqual(len([m for m in pub if m["type"] == "notice" and "boom" in m["text"]]), 1)


class RawErrorTests(unittest.TestCase):   # U1-037
    def test_refused_screen_touch_says_why(self):
        svc, _ = make(self, Moonraker("10.0.0.5", opener=Opener(lambda url: REFUSED)))
        with self.assertRaisesRegex(PrinterError, "^the connection was refused"):
            svc.cmd_screen_touch(10, 10)

    def test_refused_firmware_setting_says_why(self):
        ext = extended.Extended(Moonraker("10.0.0.5", opener=Opener(lambda url: REFUSED)))
        with self.assertRaisesRegex(PrinterError, "^the connection was refused"):
            ext.set("ssh", "enabled")

    def test_request_still_falls_back_to_7125(self):
        mr = Moonraker("10.0.0.5", opener=Opener(moonraker_only))
        self.assertEqual(mr.info(), {"state": "ready"})


class FleetCardTests(unittest.TestCase):   # U1-038, U1-085(c)
    def setUp(self):
        for m in (fleet._clients, fleet._estimates, fleet._cameras, fleet._keepalive):
            m.clear()

    def test_one_odd_metadata_answer_is_one_offline_card(self):
        printing = {"print_stats": {"state": "printing", "filename": "a.gcode"}}

        def factory(host, key):
            client = mock.MagicMock()
            client.query.return_value = printing
            client.metadata.return_value = ["odd"] if host == "bad" else {"estimated_time": 60}
            return client

        cards = fleet.summary([{"host": "bad", "name": "B"}, {"host": "good", "name": "G"}], "", factory=factory)
        self.assertEqual([c["online"] for c in cards], [False, True])

    def test_printers_no_longer_saved_are_forgotten(self):
        factory = lambda h, k: mock.MagicMock(**{"query.return_value": {}})
        fleet.summary([{"host": "a"}, {"host": "b"}], "", factory=factory)
        fleet._cameras["b"] = "stock"
        fleet.summary([{"host": "a"}], "", factory=factory)
        self.assertEqual(list(fleet._clients), [("a", "")])
        self.assertNotIn("b", fleet._cameras)


class SettingsFileTests(unittest.TestCase):   # U1-040, U1-041
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.path = os.path.join(self.folder, "settings.json")

    def test_a_damaged_live_file_reads_the_previous_one(self):
        store = settings.Store(self.path, log=lambda m: None)
        store.update({"printers": [{"name": "A", "host": "10.0.0.5", "api_key": "k"}]})
        store.update({"printers": [{"name": "B", "host": "10.0.0.6", "api_key": "k"}]})
        self.assertTrue(os.path.exists(self.path + ".prev"))
        open(self.path, "w").close()   # the rename survived a power cut, the data did not
        hosts = [p["host"] for p in settings.Store(self.path, log=lambda m: None).effective()["printers"]]
        self.assertEqual(hosts, ["10.0.0.5"])

    def test_the_save_is_on_disk_before_the_rename(self):
        order = []
        with mock.patch.object(os, "fsync", lambda fd: order.append("fsync")), \
                mock.patch.object(settings.locks, "replace", lambda a, b: (order.append("replace"), os.replace(a, b))):
            settings.Store(self.path, log=lambda m: None).update({"mode": settings.EXPERT})
        self.assertEqual(order[-2:], ["fsync", "replace"])

    def test_invalid_addresses_are_left_out_with_a_log_line(self):
        logs = []
        out = settings.clean_printers([{"name": "A", "host": "not an address"}, {"name": "B", "host": "10.0.0.5"}],
                                      log=logs.append)
        self.assertEqual([p["host"] for p in out], ["10.0.0.5"])
        self.assertTrue(logs)

    def test_default_ports_name_the_same_printer(self):
        for a, b in (("192.168.1.5", "192.168.1.5:7125"), ("http://u1.local:80", "u1.local"),
                     ("https://u1.example.com:443/u1", "https://u1.example.com/u1")):
            self.assertTrue(settings.same_printer(a, b), (a, b))
        self.assertFalse(settings.same_printer("192.168.1.5", "192.168.1.5:8080"))
        self.assertFalse(settings.same_printer("https://u1.example.com:80", "https://u1.example.com"))
        self.assertEqual(settings.printer_key("fe80::7125"), "fe80::7125")


class SpoolFollowTests(unittest.TestCase):   # U1-042
    def test_follow_runs_through_the_printers_moonraker(self):
        client = mock.MagicMock()
        svc, _ = make(self, client)
        svc.firmware = {**svc.firmware, "kind": "stock"}
        svc.spoolman_link = "moonraker"
        with mock.patch.object(Service, "spooler_spoolman", return_value=""):
            view = u1.summarize(status())
            svc._spoolman_follow(view, svc.generation)
            changed = {**view, "heads": [dict(h) for h in view["heads"]]}
            changed["heads"][0].update(colour="#123456", official=False)
            with mock.patch.object(svc, "cmd_spools", return_value=[]) as spools:
                svc._spoolman_follow(changed, svc.generation)
        spools.assert_called_once()


class LedgerReplaceTests(unittest.TestCase):   # U1-046
    def test_a_resend_while_printing_keeps_the_running_jobs_grams(self):
        ledger = usage.Ledger()
        a = usage.Job("h", "", "part.gcode", {0: 5.0})
        ledger.add(a)
        ledger.observe("h", "printing", "part.gcode")
        self.assertIs(ledger.add(usage.Job("h", "", "part.gcode", {0: 50.0})), a)
        booked = ledger.observe("h", "complete", "part.gcode")
        self.assertEqual([(j.per_head, outcome) for j, outcome in booked], [({0: 5.0}, "book")])

    def test_a_resend_before_it_prints_replaces_it(self):
        ledger = usage.Ledger()
        ledger.add(usage.Job("h", "", "part.gcode", {0: 5.0}))
        ledger.add(usage.Job("h", "", "part.gcode", {0: 50.0}))
        ledger.observe("h", "printing", "part.gcode")
        self.assertEqual([j.per_head for j, _ in ledger.observe("h", "complete", "part.gcode")], [{0: 50.0}])


class SmallThingsTests(unittest.TestCase):   # U1-082, U1-083, U1-085(a), U1-086
    def test_gcode_word_drops_backslash_and_hash(self):
        self.assertNotIn("\\", u1._gcode_word("PLA\\"))
        self.assertNotIn("#", u1._gcode_word("PLA#1"))

    def test_log_once_keeps_two_alternating_messages_quiet(self):
        written = []
        with mock.patch.object(moonraker, "_recent_logged", {}), \
                mock.patch.object(sys, "stderr", mock.Mock(write=written.append)):
            for _ in range(5):
                moonraker.log_once("printer A away")
                moonraker.log_once("Spoolman away")
        self.assertEqual(len([w for w in written if "away" in w]), 2)

    def test_peer_state_detail_is_translated(self):
        import i18n_text
        self.assertEqual(set(i18n_text.MESSAGES["state %r"]), {"pt-BR", "es", "de", "zh-CN", "pl", "cs", "ru", "fr"})

    def test_odd_thumbnail_metadata_never_fails_the_listing(self):
        meta = {"thumbnails": [{"width": "a", "height": "b", "relative_path": ".thumbs/a.png"}, "odd",
                               {"width": 300, "height": 300, "relative_path": ".thumbs/b.png"}, {"width": 999}]}
        self.assertEqual(files._best_thumb(meta), ".thumbs/b.png")
        self.assertIsNone(files._best_thumb(["odd"]))
        self.assertIsNone(files._best_thumb({"thumbnails": "x"}))


if __name__ == "__main__":
    unittest.main()
