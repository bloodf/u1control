"""The plugin mesh (ui-foundation mesh.py) and the start wizard (wizard.py) in U1 Control, through the built wheel:
joined as "u1control" with the U1s it knows, the legacy presence file kept for Spooler (docs/spooler-contract.md), and
a setup guide that opens right after install only when nothing was set up yet. Fake orca host, FakePrinter on
127.0.0.1, stubbed network search: no printer, no LAN traffic.
Run: python3 -m unittest tests/test_wizard.py -v"""

import builtins
import contextlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402

FOUND = [{"ip": "10.0.0.7", "name": "Workshop", "serial": "SNA"}, {"ip": "10.0.0.8", "name": "", "serial": "SNB"}]


def storage():
    """A storage folder inside an OrcaSlicer-like data folder: (<data>, <data>/orca_plugins/u1control)."""
    data = tempfile.mkdtemp()
    folder = os.path.join(data, "orca_plugins", "u1control")
    os.makedirs(folder)
    os.makedirs(os.path.join(data, "system"))   # OrcaSlicer makes it at startup: what marks this as its data folder
    return data, folder


class _Writes:
    """Audit hook (process-wide, can't be removed): file writes under `root` while `on`."""
    on, root, seen = False, "", []

    @classmethod
    def hook(cls, event, args):
        if not cls.on or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
            return
        path = os.fsdecode(args[0])
        if not path.startswith(cls.root):
            return
        if event == "open" and len(args) > 1 and isinstance(args[1], str) and set(args[1]) & set("wax+"):
            cls.seen.append((event, path))
        elif event in ("os.mkdir", "os.replace", "os.rename", "os.remove", "os.unlink"):
            cls.seen.append((event, path))


sys.addaudithook(_Writes.hook)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def setUp(self):
        self.data, self.folder = storage()
        self.orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1"}, storage=self.folder)
        self.ns = fakes.load_wheel(self.artifact)
        self.ns["log"] = lambda *a: None
        reg = self.ns["mesh"]._registry()
        self.addCleanup(setattr, reg, "entries", {})
        self.addCleanup(setattr, reg, "inbox", {})
        self.addCleanup(lambda: self.ns["leave_mesh"]())
        self.addCleanup(self.ns["stop_bridge"])
        self.activated = []

    def register(self, asked=None):
        """register_capabilities; the guide's after-install thread recorded, run by hand where a test wants it."""
        asked = asked if asked is not None else []
        wiz = self.ns["wizard"].Wizard
        with mock.patch.object(self.orca, "request_permissions", lambda **kw: asked.append(kw)), \
                mock.patch.object(wiz, "activate", lambda guide, test=None, **kw: self.activated.append(test)):
            self.ns["U1Control"]().register_capabilities()
        return asked

    def page(self):
        page = self.ns["U1ControlPage"]()
        page.posted = []
        page.post_message = page.posted.append
        return page

    def store(self):
        return self.ns["get_store"](None)

    def entry(self):
        return self.ns["mesh"]._registry().entries["u1control"]

    def presence(self):
        with open(os.path.join(self.data, "u1control", "presence.json"), encoding="utf-8") as f:
            return json.load(f)


class Mesh(Base):
    def test_joined_as_u1control_with_the_u1s_it_knows(self):
        self.register()
        entry = self.entry()
        self.assertEqual((entry["name"], entry["version"], entry["foundation"]), ("U1 Control", self.ns["VERSION"], self.ns["FOUNDATION"]))
        self.assertEqual(entry["caps"]["printers"], {"v": 1, "family": "u1"})
        self.store().update({"host": "192.0.2.10"})
        page = self.page()
        page.on_load()
        self.addCleanup(page.on_unload)
        self.ns["_mesh_beat"]()
        self.assertEqual(self.entry()["printers"],
                         [{"host": "192.0.2.10", "name": "Snapmaker U1", "family": "u1", "connected": False}])

    def test_nothing_is_written_before_the_permissions(self):
        asked = []
        _Writes.root, _Writes.seen = self.data, []

        def permissions(**kw):
            _Writes.on = False
            asked.append(kw)
        _Writes.on = True
        try:
            with mock.patch.object(self.ns["wizard"].Wizard, "activate", lambda *a, **k: None), \
                    mock.patch.object(self.orca, "request_permissions", permissions):
                self.ns["U1Control"]().register_capabilities()
        finally:
            _Writes.on = False
        self.assertTrue(asked)
        self.assertEqual(_Writes.seen, [])

    def test_legacy_presence_keeps_the_fields_spooler_reads(self):
        self.register()
        page = self.page()
        page.on_load()
        link = self.ns["_link"]
        link.presence.links = 1234
        link.presence.locations = [{"host": "192.0.2.10", "name": "Snapmaker U1"}]
        self.assertTrue(link.presence.write())
        doc = self.presence()
        peers = self.ns["peers"]
        self.assertEqual((doc["schema"], doc["version"], doc["plugin"], doc["state"]), (peers.SCHEMA, 1, "u1control", "active"))
        for key in ("links", "wants", "locations", "session", "pid", "ts", "plugin_version"):
            self.assertIn(key, doc)
        self.assertEqual(doc["links"], 1234)
        self.assertEqual(doc["locations"], [{"host": "192.0.2.10", "name": "Snapmaker U1"}])
        self.assertEqual(peers.peer_status(doc, plugin="u1control")[0], "active")   # as Spooler reads it
        page.on_unload()
        self.assertEqual(self.presence()["state"], "stopped")
        self.assertNotIn("u1control", self.ns["mesh"]._registry().entries)

    def test_a_failing_beat_never_stops_the_presence_file(self):
        self.register()
        page = self.page()
        page.on_load()
        self.addCleanup(page.on_unload)
        link = self.ns["_link"]
        link.presence.on_beat = mock.Mock(side_effect=KeyError("name"))
        self.assertTrue(link.presence.write())
        self.assertEqual(self.presence()["state"], "active")

    def test_a_wizard_request_from_another_plugin_opens_the_guide(self):
        self.register()
        other = self.ns["mesh"].Mesh("spooler", "Spooler", "1.0.0")
        other.join()
        self.assertTrue(other.send("u1control", "wizard"))
        self.ns["_mesh_beat"]()
        self.assertEqual(len(self.orca.guides), 1)


class FirstInstall(unittest.TestCase):
    """A new install on OrcaSlicer 2.5.3: plugin.storage() fails at load and its folder isn't made yet. The folder
    worked out from the package's path still counts (XREV3): the guide opens by itself, the mesh has its root and the
    presence file is written once the permissions were asked, and nothing is written before."""

    def test_a_storage_folder_not_made_yet_is_still_a_new_install(self):
        import build
        data = tempfile.mkdtemp()
        root = os.path.join(data, "orca_plugins", "_subscribed", "user", "key")
        package = os.path.join(root, "__whl_extracted__")
        os.makedirs(package)
        os.makedirs(os.path.join(data, "system"))
        with open(os.path.join(root, ".install_state.json"), "w") as f:
            f.write("{}")
        with zipfile.ZipFile(build.build(out_dir=pathlib.Path(tempfile.mkdtemp()))) as z:
            z.extractall(package)
        folder = os.path.join(data, "orca_plugins", "plugin_data", "_subscribed", "user", "key")
        orca = fakes.install_orca(storage=folder)
        ns = fakes.load_wheel(package)
        ns["log"] = lambda *a: None
        reg = ns["mesh"]._registry()
        self.addCleanup(setattr, reg, "entries", {})
        self.addCleanup(setattr, reg, "inbox", {})
        self.addCleanup(lambda: ns["leave_mesh"]())
        self.addCleanup(ns["stop_bridge"])
        activated = []
        _Writes.root, _Writes.seen = data, []

        def permissions(**kw):
            _Writes.on = False

        def not_yet():
            raise RuntimeError("plugin.storage() must be called from a plugin callback")
        _Writes.on = True
        try:
            with mock.patch.object(orca.host.plugin, "storage", not_yet), \
                    mock.patch.object(orca, "request_permissions", permissions), \
                    mock.patch.object(ns["wizard"].Wizard, "activate", lambda g, test=None, **kw: activated.append(test)):
                ns["U1Control"]().register_capabilities()
        finally:
            _Writes.on = False
        self.assertEqual(_Writes.seen, [])
        self.assertTrue(ns["_fresh"])
        self.assertIsNotNone(ns["_guide"])
        self.assertEqual(activated, [ns["needs_setup"]])
        self.assertTrue(ns["needs_setup"]())
        self.assertEqual(os.path.realpath(ns["_mesh"].root), os.path.realpath(data))
        link = ns["start_link"]()
        self.addCleanup(ns["stop_link"])
        self.assertTrue(link.presence.write())
        self.assertTrue(os.path.isfile(link.presence.path))


class FreshInstallGuide(unittest.TestCase):
    """The guide opens about a second after a new install, before the tab's on_load, and its callbacks run outside
    plugin callbacks: plugin.storage() raises all the way through. Its search and typed address failed with "'NoneType'
    object has no attribute 'save_config'" (OrcaSlicer 2.5.4), and so did Settings until the next start."""

    LAYOUTS = {"cloud": (("_subscribed", "user", "key"), ("_subscribed", "user", "key")),
               "local": (("u1control_any.whl",), ("u1control_any",))}   # installed folder, its plugin_data folder

    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def install(self, layout):
        """(orca, ns, <data>, the storage folder): no storage folder made yet, plugin.storage() refusing."""
        installed, kept = self.LAYOUTS[layout]
        data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, data, True)
        package = os.path.join(data, "orca_plugins", *installed, "__whl_extracted__")
        os.makedirs(package)
        os.makedirs(os.path.join(data, "system"))
        with zipfile.ZipFile(self.artifact) as z:
            z.extractall(package)
        orca = fakes.install_orca(preset={"name": "My U1", "printer_model": "Snapmaker U1"})

        def outside_callback():
            raise RuntimeError("plugin.storage() must be called from a plugin callback")
        orca.host.plugin.storage = outside_callback
        ns = fakes.load_wheel(package)
        reg = ns["mesh"]._registry()
        self.addCleanup(setattr, reg, "entries", {})
        self.addCleanup(setattr, reg, "inbox", {})
        self.addCleanup(lambda: ns["leave_mesh"]())
        self.addCleanup(fakes.unload_page, self, ns)
        self.logged = []
        ns["log"] = lambda m: self.logged.append(str(m))
        return orca, ns, data, os.path.join(data, "orca_plugins", "plugin_data", *kept)

    def register(self, orca, ns, data):
        """register_capabilities; the writes under <data> before it asked for the permissions."""
        _Writes.root, _Writes.seen = data, []

        def permissions(**kw):
            _Writes.on = False
        _Writes.on = True
        try:
            with mock.patch.object(orca, "request_permissions", permissions), \
                    mock.patch.object(ns["wizard"].Wizard, "activate", lambda *a, **k: None):
                ns["U1Control"]().register_capabilities()
        finally:
            _Writes.on = False
        return _Writes.seen

    def test_the_whole_guide_before_the_tab_loads(self):
        for layout in self.LAYOUTS:
            with self.subTest(layout=layout):
                fake = fakes.FakePrinter()
                self.addCleanup(fake.close)
                orca, ns, data, folder = self.install(layout)
                self.assertEqual(self.register(orca, ns, data), [])
                self.assertFalse(os.path.exists(os.path.join(folder, "settings.json")))
                self.assertTrue(ns["needs_setup"]())
                before, actions = ns["GUIDE_BEFORE"], ns["guide_actions"]()
                with mock.patch.object(ns["discover"], "search", lambda *a, **k: list(FOUND)):
                    before["find_printers"]({})
                    found = actions["find_printers"]({})
                self.assertEqual([i["id"] for i in found["data"]["items"]], ["10.0.0.7", "10.0.0.8"])
                self.assertTrue(actions["use_printer"]({"typed": fake.host})["ok"])
                with open(os.path.join(folder, "settings.json"), encoding="utf-8") as f:
                    saved = json.load(f)
                self.assertEqual(saved["host"], fake.host)
                self.assertIn("http://127.0.0.1", saved["network_origins"])   # asked for at the next load
                before["check_printer"]({})
                self.assertTrue(actions["check_printer"]({})["ok"])
                before["check_send"]({})
                self.assertTrue(actions["check_send"]({})["ok"])
                self.assertIsNone(ns["_storage_dir"])   # worked out, not OrcaSlicer's own answer: not kept
                self.assertEqual([m for m in self.logged if "no storage folder" in m], [])

                orca.host.plugin.storage = lambda: folder   # on_load is a plugin callback
                page = ns["U1ControlPage"]()
                page.post_message = lambda m: None
                page.on_load()
                self.assertEqual(ns["_storage_dir"], folder)
                self.assertEqual(page._config()["host"], fake.host)
                page.on_unload()

    def test_the_folder_is_worked_out_without_looking_at_install_state(self):
        for layout in self.LAYOUTS:
            with self.subTest(layout=layout):
                _, ns, data, folder = self.install(layout)
                looked = []

                def spy(real):
                    return lambda path, *a, **k: (looked.append(str(path)), real(path, *a, **k))[1]
                with contextlib.ExitStack() as patches:
                    for owner, name in ((os, "stat"), (os, "lstat"), (os, "access"), (os, "listdir"), (os, "scandir"), (os, "open"),
                                        (os.path, "isfile"), (os.path, "isdir"), (os.path, "exists"), (builtins, "open")):
                        patches.enter_context(mock.patch.object(owner, name, spy(getattr(owner, name))))
                    self.assertEqual(ns["_package_storage"](), folder)
                self.assertIn(os.path.join(data, "system"), looked)   # the spies see what it does look at
                self.assertEqual([p for p in looked if ".install_state.json" in p], [])
                self.assertFalse(os.path.exists(folder))


class InstallStateDenied(unittest.TestCase):
    """OrcaSlicer refuses every plugin access to .install_state.json (and shows it blocked the plugin). In a child
    process whose audit hook refuses it, registering and the guide's Spools step (companions) read no such file and
    show a Spooler that isn't running as "absent", with its listing: never "not installed"."""

    def test_the_companions_step_never_reads_install_state(self):
        data, folder = storage()
        spooler = os.path.join(data, "orca_plugins", "spooler")
        os.makedirs(spooler)
        with open(os.path.join(spooler, ".install_state.json"), "w") as f:
            json.dump({"plugin_name": "Spooler", "version": "0.40.0", "enabled": True}, f)
        with open(os.path.join(folder, ".install_state.json"), "w") as f:
            json.dump({"plugin_name": "U1 Control", "enabled": True}, f)
        code = r"""
import json, os, sys
sys.path[:0] = [%r, %r]
touched = []
def hook(event, args):
    if event == "open" and args and isinstance(args[0], str) and args[0].endswith(".install_state.json"):
        touched.append(args[0])
        raise PermissionError("OrcaSlicer: access denied")
sys.addaudithook(hook)
import fakes
orca = fakes.install_orca(storage=%r)
import plugin
plugin.log = lambda *a: None
plugin.GUIDE_AFTER_INSTALL = False
plugin.U1Control().register_capabilities()
plugin.open_guide()
plugin._guide._companions("spools")
rows = [m["wizard"] for m in orca.guides[-1].posted if m["wizard"].get("op") == "companions"][0]["rows"]
print(json.dumps({"touched": touched, "rows": rows}))
""" % (os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), folder)
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["touched"], [])
        self.assertEqual([(r["id"], r["state"]) for r in out["rows"]], [("spooler", "absent")])
        self.assertTrue(out["rows"][0]["url"].startswith("https://cloud.orcaslicer.com/p/"))


class NeedsSetup(Base):
    def test_a_fresh_install_needs_setup(self):
        self.register()
        self.assertTrue(self.ns["needs_setup"]())

    def test_an_existing_user_never_sees_it(self):
        for name in ("settings.json", "usage_ledger.json", "spool_cache.json", "bridge_key.txt", "matches.json",
                     "u1control-icon.png", "wizard.json"):
            with self.subTest(name=name):
                for old in os.listdir(self.folder):
                    os.remove(os.path.join(self.folder, old))
                with open(os.path.join(self.folder, name), "w") as f:
                    f.write("{}")
                self.ns["_store"] = None
                self.register()
                self.assertFalse(self.ns["needs_setup"]())

    def test_a_printer_set_up_meanwhile_ends_it(self):
        self.register()
        self.store().update({"host": "192.0.2.10"})
        self.assertFalse(self.ns["needs_setup"]())

    def test_opens_once_after_install_and_not_for_an_existing_user(self):
        self.register()
        self.assertEqual(self.activated, [self.ns["needs_setup"]])   # handed the strict test
        self.ns["_guide"].activate(self.ns["needs_setup"], wait=5, delay=0).join(5)
        self.assertEqual(len(self.orca.guides), 1)
        self.assertEqual(self.orca.windows, [])   # never in the print setup's list
        self.orca.guides.clear()
        self.ns["_guide"].close()
        with open(os.path.join(self.folder, "settings.json"), "w") as f:   # an existing user
            f.write("{}")
        self.ns["_store"] = None
        self.activated = []
        self.register()
        self.assertEqual(self.activated, [])   # not even its thread for an existing user
        self.ns["_guide"].activate(self.ns["needs_setup"], wait=5, delay=0).join(5)
        self.assertEqual(self.orca.guides, [])


class Guide(Base):
    def test_the_guide_is_valid_in_every_language(self):
        self.register()
        i18n = self.ns["i18n"]
        self.addCleanup(i18n.use, "en")
        for lang in i18n.LANGUAGES:
            i18n.use(lang)
            clean = self.ns["wizard"].validate(self.ns["guide"].spec(), self.ns["guide_actions"]())
            self.assertEqual([s["kind"] for s in clean["steps"]], ["info", "scan", "check", "check", "companions", "done"])
            if lang != "en":
                self.assertNotEqual(clean["title"], "Set up U1 Control", lang)

    def test_find_offers_the_u1s_on_the_network_and_saves_the_pick(self):
        self.register()
        disc = self.ns["discover"]
        with mock.patch.object(disc, "search", lambda *a, **k: list(FOUND)), \
                mock.patch.object(disc, "probe", side_effect=AssertionError("not reachable: never probed")):
            self.ns["_guide_ask"]({})   # the window's thread asks for the search first
            found = self.ns["guide_actions"]()["find_printers"]({})
        self.assertTrue(found["ok"])
        self.assertEqual(found["data"]["items"], [{"id": "10.0.0.7", "label": "Workshop", "detail": "10.0.0.7"},
                                                  {"id": "10.0.0.8", "label": "Snapmaker U1", "detail": "10.0.0.8"}])
        actions = self.ns["guide_actions"]()
        self.assertTrue(actions["use_printer"]({"item": {"id": "10.0.0.8"}})["ok"])
        self.assertEqual(self.store().effective()["host"], "10.0.0.8")
        self.assertIn("http://10.0.0.8", self.store().effective()["network_origins"])   # asked for at the next load
        self.assertTrue(actions["use_printer"]({"typed": " 10.0.0.9 "})["ok"])
        self.assertEqual(self.store().effective()["host"], "10.0.0.9")
        bad = actions["use_printer"]({"typed": "not an address"})
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["text"])
        self.assertEqual(self.store().effective()["host"], "10.0.0.9")

    def test_the_printer_picked_in_the_guide_is_the_one_the_tab_uses(self):
        """With saved printers the tab and the print setup follow active_printer: the guide's pick moves it (XREV3)."""
        self.register()
        self.store().update({"printers": [{"name": "Old U1", "host": "192.0.2.10", "api_key": "old-key"},
                                          {"name": "Shop", "host": "192.0.2.30", "api_key": "shop-key"}],
                             "active_printer": "192.0.2.10"})
        actions = self.ns["guide_actions"]()
        self.assertTrue(actions["use_printer"]({"typed": "192.0.2.20"})["ok"])
        self.assertEqual(self.ns["U1ControlPage"]()._target().host, "192.0.2.20")
        self.assertTrue(actions["use_printer"]({"item": {"id": "192.0.2.30"}})["ok"])
        target = self.ns["U1ControlPage"]()._target()
        self.assertEqual((target.host, target.api_key), ("192.0.2.30", "shop-key"))

    def test_a_new_address_never_gets_the_old_api_key(self):   # U1-027
        self.register()
        self.store().update({"host": "10.0.0.5", "api_key": "K",
                             "printers": [{"name": "Shop", "host": "10.0.0.6", "api_key": "shop-key"}]})
        actions = self.ns["guide_actions"]()
        self.assertTrue(actions["use_printer"]({"typed": "10.0.0.5"})["ok"])   # the same printer: key kept
        self.assertEqual(self.store().effective()["api_key"], "K")
        self.assertTrue(actions["use_printer"]({"item": {"id": "10.0.0.9"}})["ok"])
        self.assertEqual(self.store().effective()["api_key"], "")
        self.assertTrue(actions["use_printer"]({"item": {"id": "10.0.0.6"}})["ok"])   # a saved printer: its own key
        self.assertEqual(self.store().effective()["api_key"], "shop-key")

    def test_nothing_found_says_so(self):
        self.register()
        with mock.patch.object(self.ns["discover"], "search", lambda *a, **k: []):
            self.ns["_guide_ask"]({})
            found = self.ns["guide_actions"]()["find_printers"]({})
        self.assertEqual(found["data"]["items"], [])
        self.assertTrue(found["text"])

    def test_print_and_send_rows(self):
        self.register()
        out = self.ns["guide_actions"]()["check_send"]({})
        self.assertTrue(out["ok"])   # Automagic, one U1: the preset is filled in, no bridge needed
        self.assertEqual(len(out["data"]["rows"]), 2)
        self.store().update({"mode": "expert", "auto_add_pipeline": False})
        out = self.ns["guide_actions"]()["check_send"]({})
        self.assertFalse(out["ok"])
        self.assertFalse(out["data"]["rows"][0]["ok"])

    def test_plugins_run_and_settings_open_it(self):
        self.register()
        self.assertIn(self.ns["SetUpU1Control"], self.orca.registered)
        self.assertEqual(self.ns["SetUpU1Control"]().execute().status, "success")
        self.assertEqual(len(self.orca.guides), 1)
        page = self.page()
        self.addCleanup(page.on_unload)
        page.on_message({"type": "open_wizard", "id": 3})
        self.assertEqual([m for m in page.posted if m.get("id") == 3][0]["result"], {"opened": False})   # already open
        page.handle({"type": "open_wizard", "id": 4}, browser=True)   # the Device tab's page: its own tab only
        self.assertEqual([m for m in page.posted if m.get("id") == 4][0]["error"], str(self.ns["TabOnly"]()))
        self.orca.guides[-1].close()
        page.on_message({"type": "open_wizard", "id": 5})
        self.assertEqual([m for m in page.posted if m.get("id") == 5][0]["result"], {"opened": True})

    def test_the_toolhead_art_is_in_the_guide_window_only(self):
        self.register()
        self.ns["open_guide"]()
        html = self.orca.guides[-1].html
        self.assertIn('<html lang="en" class="auto">', html)   # follows the system theme
        art = self.ns["guide_art"]()
        self.assertEqual(set(art), {"light", "dark", "mask"})
        self.assertIn('<style id="art">', html)
        for url in art.values():
            self.assertIn(url, html)
        tab = self.ns["_asset"]("app.html")
        self.assertFalse(any(url.split(",", 1)[1][:200] in tab for url in art.values()))


class Check(Base):
    """The Connection step reaches the U1 as Check U1 connection does, and hands its toolheads to the art."""

    def test_rows_for_a_reachable_printer(self):
        fake = fakes.FakePrinter()
        self.addCleanup(fake.close)
        self.register()
        self.store().update({"host": fake.host})
        out = self.ns["guide_actions"]()["check_printer"]({})
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["data"]["rows"]), 2)
        heads = out["data"]["heads"]
        self.assertEqual([h["label"] for h in heads], ["T1", "T2", "T3", "T4"])
        self.assertTrue(heads[0]["colour"])

    def test_rows_for_no_printer(self):
        self.register()
        out = self.ns["guide_actions"]()["check_printer"]({})
        self.assertFalse(out["ok"])
        self.store().update({"host": "127.0.0.1:1"})   # nothing listens there
        out = self.ns["guide_actions"]()["check_printer"]({})
        self.assertFalse(out["ok"])
        self.assertFalse(out["data"]["rows"][0]["ok"])
        self.assertEqual(out["data"]["heads"], [])


if __name__ == "__main__":
    unittest.main()
