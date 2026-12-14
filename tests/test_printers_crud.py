"""Settings > Printers add / edit / remove, one test per case (owner, 2026-12-02: "the edit of printers are not editing
the IP just name"). Edit changes name, address and API key in place; the key survives an address edit; the printer in
use stays in use at its new address; a rename moves its Spoolman links. Never contacts a printer: FakePrinter is local."""

import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import settings  # noqa: E402
import spoolman as sm  # noqa: E402
import test_printer_picker as picker  # noqa: E402
from test_u1control import wait_for  # noqa: E402

A, B = {"name": "Garage", "host": "10.0.0.2", "api_key": "ka"}, {"name": "Office", "host": "10.0.0.3", "api_key": ""}


class EditPrinter(unittest.TestCase):
    """settings.edit_printer: the pure edit, every case."""

    def edit(self, host, name, address, key=None, printers=(A, B)):
        return settings.edit_printer([dict(p) for p in printers], host, name, address, key)

    def test_name_only(self):
        self.assertEqual(self.edit("10.0.0.2", "Shed", "10.0.0.2")[0], {**A, "name": "Shed"})

    def test_address_only_keeps_the_api_key(self):
        self.assertEqual(self.edit("10.0.0.2", "Garage", "10.0.0.9")[0], {**A, "host": "10.0.0.9"})
        self.assertEqual(self.edit("10.0.0.2", "Garage", "10.0.0.9", "••••")[0]["api_key"], "ka")   # masked: kept

    def test_both_and_order_kept(self):
        out = self.edit("10.0.0.2", "Shed", "http://shed.local:7125")
        self.assertEqual(out, [{"name": "Shed", "host": "http://shed.local:7125", "api_key": "ka"}, B])

    def test_new_key_replaces_and_empty_clears(self):
        self.assertEqual(self.edit("10.0.0.2", "Garage", "10.0.0.2", "new")[0]["api_key"], "new")
        self.assertEqual(self.edit("10.0.0.2", "Garage", "10.0.0.2", "")[0]["api_key"], "")

    def test_same_address_other_spelling_is_not_a_clash(self):
        self.assertEqual(self.edit("10.0.0.2", "Garage", "HTTP://10.0.0.2/")[0]["host"], "HTTP://10.0.0.2/")

    def test_errors(self):
        for args, code in ((("10.0.0.2", "Garage", "10.0.0.3"), "address_taken"),
                           (("10.0.0.2", "office u1", "10.0.0.2"), "name_taken"),
                           (("10.0.0.2", "Garage", ""), "address"),
                           (("10.0.0.2", "Garage", "10.0.0.2/printer page"), "address"),
                           (("10.0.0.7", "Garage", "10.0.0.7"), "unknown")):
            with self.subTest(code=code), self.assertRaises(ValueError) as e:
                self.edit(*args)
            self.assertEqual(str(e.exception), code)

    def test_valid_addresses(self):
        for ok in ("192.168.1.40", "u1.local", "http://u1:7125", "https://printer.example/", "[fe80::1]:80"):
            self.assertTrue(settings.valid_address(ok), ok)
        for bad in ("", " ", "two words", "10.0.0.2/x", "http://", "-bad"):
            self.assertFalse(settings.valid_address(bad), bad)


class Relabel(unittest.TestCase):
    def test_rename_moves_only_that_printers_links(self):
        spools = [{"id": 1, "location": "Garage U1 T1"}, {"id": 2, "location": "garage  u1 t4"},
                  {"id": 3, "location": "Office U1 T1"}, {"id": 4, "location": "Garage U1 shelf"}, {"id": 5, "location": ""}]
        moved = []
        client = types.SimpleNamespace(spools=lambda: spools, set_location=lambda i, loc: moved.append((i, loc)))
        self.assertEqual(sm.relabel(client, "Garage U1", "Shed U1"), 2)
        self.assertEqual(moved, [(1, "Shed U1 T1"), (2, "Shed U1 T4")])


class PageCrud(unittest.TestCase):
    """The page's messages end to end through the built wheel: add, edit, remove, persistence."""
    setUpClass = classmethod(picker.PipelineTests.setUpClass.__func__)

    def setUp(self):
        picker.PipelineTests.setUp(self)
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": self.a.host}.get(k)
        self.page, self.posted = self.ns["U1ControlPage"](), []
        self.page.post_message = self.posted.append

    def send(self, **msg):
        self.page.on_message({"id": 7, **msg})
        deadline = time.time() + 10   # the edit answers from a thread (after moving Spoolman links)
        while time.time() < deadline:
            reply = next((m for m in self.posted if m.get("type") == "reply" and m.get("id") == 7), None)
            if reply or msg["type"] != "printer_edit":
                return reply
            time.sleep(0.02)
        self.fail("no reply")

    def saved(self):
        """The printers the page saved. The preset's own U1 (self.a) joins them on a thread once two are saved and the
        preset is pointed at the print bridge (U1-032); these tests are about the page's list, so it is left out."""
        return [p for p in self.store.effective()["printers"] if p["host"] != self.a.host]

    def add(self, name, host, key=""):
        result = self.send(type="printers", value=[*self.saved(), {"name": name, "host": host, "api_key": key}])
        self.assertTrue(wait_for(lambda: not self.ns["_presets_lock"].locked()))
        return result

    # ---- add

    def test_add_with_and_without_key(self):
        # Keep the printer preset direct. Automagic also saves its U1 when the bridge starts (below).
        self.store.update({"mode": "expert", "auto_add_pipeline": False})
        self.add("Garage", self.b.host, "kb")
        self.add("Office", "10.0.0.9")
        self.assertEqual([(p["name"], p["api_key"]) for p in self.saved()], [("Garage", "kb"), ("Office", "")])
        config = [m for m in self.posted if m.get("type") == "config"][-1]["settings"]
        self.assertEqual([p["api_key"] for p in config["printers"]], ["••••", ""])   # the page never sees a key

    def test_automagic_keeps_the_preset_printer_masked_and_falls_back_in_saved_order(self):
        preset = {"print_host": self.a.host, "printhost_apikey": "ka"}
        self.orca.host.preset_bundle().full_config_value = preset.get
        self.add("Garage", self.b.host, "kb")
        self.add("Office", "10.0.0.9")
        saved = self.store.effective()["printers"]
        self.assertEqual([(p["host"], p["api_key"]) for p in saved],
                         [(self.b.host, "kb"), ("10.0.0.9", ""), (self.a.host, "ka")])
        self.send(type="active_printer", value="10.0.0.9")
        config = [m for m in self.posted if m.get("type") == "config"][-1]["settings"]
        self.assertEqual([p["api_key"] for p in config["printers"]], ["••••", "", "••••"])
        self.send(type="printers", value=[p for p in saved if p["host"] != "10.0.0.9"])
        self.assertEqual(self.page._target().host, self.b.host)

    def test_pending_bridge_write_publishes_the_saved_printer_and_a_later_setting(self):
        self.add("Garage", self.b.host, "kb")
        apply, started, proceed = self.ns["apply_host"], threading.Event(), threading.Event()

        def pause(plan):
            started.set()
            if not proceed.wait(5):
                raise AssertionError("printer preset update not released")
            return apply(plan)

        with mock.patch("u1control.apply_host", pause):
            try:
                self.send(type="printers", value=[*self.saved(), B])
                self.assertTrue(started.wait(5))
                self.send(type="save_settings", settings={"ui_theme": "dark"})
            finally:
                proceed.set()
            self.assertTrue(wait_for(lambda: not self.ns["_presets_lock"].locked()))
        config = [m for m in self.posted if m.get("type") == "config"][-1]["settings"]
        self.assertEqual(config["ui_theme"], "dark")
        self.assertEqual([p["host"] for p in config["printers"]], [self.b.host, B["host"], self.a.host])
        self.assertEqual([p["api_key"] for p in config["printers"]], ["••••", "", ""])

    def test_queued_preset_refresh_reads_settings_when_delivered(self):
        self.add("Garage", self.b.host)
        callbacks = []
        self.ns["_queue_on_main"] = callbacks.append
        self.add("Office", B["host"])
        self.store.update({"ui_theme": "light"})
        self.assertEqual(len(callbacks), 1)
        callbacks.pop()()
        config = [m for m in self.posted if m.get("type") == "config"][-1]["settings"]
        self.assertEqual(config["ui_theme"], "light")
        self.assertEqual([p["host"] for p in config["printers"]], [self.b.host, B["host"], self.a.host])

    def test_refused_preset_queue_uses_cached_host_reads_and_current_settings(self):
        self.add("Garage", self.b.host)
        readers, real = [], self.orca.host.preset_bundle
        apply, read, release = self.ns["apply_host"], self.page._config_message, threading.Event()

        def after_snapshot(plan):
            if not release.wait(5):
                raise AssertionError("initial config never read")
            return apply(plan)

        def snapshot():
            message = read()
            if threading.current_thread() is threading.main_thread():
                # If a worker already started, let its reply arrive before returning this older snapshot.
                release.set()
                self.assertTrue(wait_for(lambda: not self.ns["_presets_lock"].locked()))
            return message

        def bundle():
            readers.append(threading.current_thread())
            return real()

        def refuse(callback):
            self.store.update({"ui_theme": "dark"})
            raise RuntimeError("agent closed")

        self.orca.host.preset_bundle = bundle
        self.ns["_queue_on_main"] = refuse
        with mock.patch("u1control.apply_host", after_snapshot), mock.patch.object(self.page, "_config_message", snapshot):
            self.add("Office", B["host"])
        config = [m for m in self.posted if m.get("type") == "config"][-1]["settings"]
        self.assertEqual(config["ui_theme"], "dark")
        self.assertEqual([p["host"] for p in config["printers"]], [self.b.host, B["host"], self.a.host])
        self.assertEqual(set(readers), {threading.current_thread()})

    def test_add_duplicate_name_is_renamed_and_said(self):
        self.add("Garage", self.b.host)
        self.add("Garage", "10.0.0.9")
        self.assertEqual([p["name"] for p in self.saved()], ["Garage", "Garage 2"])
        self.assertTrue(any(m.get("type") == "notice" and "Garage 2" in m["text"] for m in self.posted))

    def test_add_duplicate_address_is_not_added_and_said(self):
        self.add("Garage", self.b.host)
        self.add("Shed", self.b.host)
        self.assertEqual([p["name"] for p in self.saved()], ["Garage"])
        self.assertTrue(any(m.get("type") == "notice" and "Shed" in m["text"] for m in self.posted))

    def test_add_invalid_address_is_refused(self):
        reply = self.add("Garage", "my printer")
        self.assertEqual(reply["error"], "Type the printer's IP address or network name")
        self.assertEqual(self.saved(), [])

    # ---- edit

    def test_edit_address_of_printer_in_use_moves_the_connection(self):
        self.add("Garage", "10.0.0.9", "kb")
        self.store.update({"active_printer": "10.0.0.9"})
        self.assertEqual(self.send(type="printer_edit", host="10.0.0.9", name="Garage", address=self.b.host,
                                   api_key="••••")["result"], {"saved": True})
        self.assertEqual(self.saved(), [{"name": "Garage", "host": self.b.host, "api_key": "kb"}])
        self.assertEqual(self.store.effective()["active_printer"], self.b.host)
        target = self.page._target()
        self.assertEqual((target.host, target.api_key), (self.b.host, "kb"))   # no restart: the next hello uses it
        self.assertIn({"type": "selection_changed"}, self.posted)

    def test_edit_address_moves_the_printer_preset_too(self):   # U1-031
        self.orca.host.preset_bundle().full_config_value = lambda k: {"print_host": "10.0.0.9"}.get(k)
        self.add("Garage", "10.0.0.9")   # one U1: the preset holds its own address
        self.send(type="printer_edit", host="10.0.0.9", name="Garage", address="10.0.0.8")
        self.assertEqual(self.ns["moved_to"]("10.0.0.9"), "10.0.0.8")
        self.assertTrue(wait_for(lambda: {"print_host": "10.0.0.8"} in self.orca.printer_calls))
        self.assertTrue(any("new network address" in n for n in self.orca.notifications))

    def test_edit_printer_not_in_use_leaves_the_one_in_use(self):
        self.add("Garage", self.b.host)
        self.add("Office", "10.0.0.9")
        self.store.update({"active_printer": self.b.host})
        self.send(type="printer_edit", host="10.0.0.9", name="Shed", address="10.0.0.8")
        self.assertEqual([(p["name"], p["host"]) for p in self.saved()], [("Garage", self.b.host), ("Shed", "10.0.0.8")])
        self.assertEqual(self.page._target().host, self.b.host)

    def test_edit_name_only_renames_location_and_presence(self):
        self.add("Garage", self.b.host)
        self.store.update({"spoolman_url": "http://" + self.b.host})
        self.b.spools[0]["location"] = "Garage U1 T2"
        link = types.SimpleNamespace(presence=types.SimpleNamespace(locations=None, stop=lambda: None))
        self.ns["_link"] = link
        self.page._select(self.ns["service"]())   # the open tab is connected (to the preset's printer)
        self.send(type="printer_edit", host=self.b.host, name="Shed", address=self.b.host)
        self.assertEqual(self.saved()[0]["name"], "Shed")
        self.assertEqual(self.b.spools[0]["location"], "Shed U1 T2")
        self.assertIn({"host": self.b.host, "name": "Shed U1"}, link.presence.locations)

    def test_edit_errors_keep_the_list(self):
        self.add("Garage", self.b.host)
        self.add("Office", "10.0.0.9")
        before = self.saved()
        for address, name, text in ((self.b.host, "Office", "Another saved printer already has that address"),
                                    ("10.0.0.9", "Garage", "Another saved printer already has that name"),
                                    ("not an address!", "Office", "Type the printer's IP address or network name")):
            self.posted.clear()
            with self.subTest(text=text):
                self.assertEqual(self.send(type="printer_edit", host="10.0.0.9", name=name, address=address)["error"], text)
        self.assertEqual(self.saved(), before)

    # ---- remove

    def test_remove_not_in_use(self):
        self.add("Garage", self.b.host)
        self.add("Office", "10.0.0.9")
        self.store.update({"active_printer": self.b.host})
        self.send(type="printers", value=[p for p in self.saved() if p["host"] != "10.0.0.9"])
        self.assertEqual([p["name"] for p in self.saved()], ["Garage"])
        self.assertEqual(self.page._target().host, self.b.host)

    def test_remove_printer_in_use_falls_back_to_the_first(self):
        self.store.update({"mode": "expert", "auto_add_pipeline": False})
        self.add("Garage", self.b.host)
        self.add("Office", "10.0.0.9")
        self.store.update({"active_printer": "10.0.0.9"})
        self.send(type="printers", value=[p for p in self.saved() if p["host"] != "10.0.0.9"])
        self.assertEqual(self.page._target().host, self.a.host)   # the preset's printer comes first
        choices = [m for m in self.posted if m.get("type") == "config"][-1]["settings"]["printer_choices"]
        self.assertNotIn("10.0.0.9", [c["address"] for c in choices])

    def test_remove_last_printer_is_as_before(self):
        self.add("Garage", self.b.host)
        self.send(type="printers", value=[])
        self.assertEqual(self.saved(), [])
        self.assertEqual(self.page._target().host, self.a.host)

    # ---- persistence

    def test_edits_survive_a_restart(self):
        self.add("Garage", "10.0.0.9", "kb")
        self.send(type="printer_edit", host="10.0.0.9", name="Shed", address="10.0.0.8")
        again = self.ns["get_store"](self.ns["U1PrintSetup"]())
        again.data = again._read()
        self.assertEqual(again.effective()["printers"], [{"name": "Shed", "host": "10.0.0.8", "api_key": "kb"}])


if __name__ == "__main__":
    unittest.main()
