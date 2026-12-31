"""Joint integration test: u1control and Spooler (github.com/bloodf/spooler) loaded in one process,
on one fake OrcaSlicer, one fake U1 + Spoolman and one OrcaSlicer data folder.

Spooler's source: env SPOOLER_SRC (repo root, plugin/spooler/ or spooler_any.py), else the sibling ../spooler.
The shared contract under test:
  1. toolhead -> spool: print_task_config.filament_spool_id, else Spoolman location "<printer> T<n>"
  2. <data dir>/spooler/profiles.json (Spooler writes, u1control picks presets from it)
  3. <data dir>/spooler/keep_slots.json (Spooler writes, u1control pauses automatic project sync)
  4. u1control writes the bound spool to the head; sub type = filament name, Spooler tie-breaks on it
  5. only u1control books U1 filament usage
"""

import asyncio
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src" / "u1control"), str(ROOT / "tests"), str(ROOT / "scripts")]

import build  # noqa: E402
import fakes  # noqa: E402
import spooler_bridge as sb  # noqa: E402
from test_u1control import wait_for  # noqa: E402

PRINTER_NAME = "Snapmaker U1"
U1_TARGET = "Snapmaker U1 (0.4 nozzle)"


def find_spooler():
    """(repo root, plugin source): the package folder plugin/spooler/ (Spooler 0.32.2+, one module per domain) or the
    single file spooler_any.py (older releases). Raises when Spooler can't be found: no silent skip."""
    env = os.environ.get("SPOOLER_SRC", "").strip()
    candidates = [Path(env).expanduser()] if env else [ROOT.parent / "spooler"]
    for c in candidates:
        if c.is_file():
            return c.parent.parent.parent, c
        if c.name == "spooler" and c.parent.name == "plugin":   # SPOOLER_SRC=<checkout>/plugin/spooler
            c = c.parent.parent
        package = c / "plugin" / "spooler"
        if (package / "__init__.py").is_file():
            return c, package
        if (package / "spooler_any.py").is_file():
            return c, package / "spooler_any.py"
    raise RuntimeError(
        "Spooler source not found (looked at %s). Set SPOOLER_SRC to a checkout of github.com/bloodf/spooler "
        "(release v0.21.0 or later: the joint tests need its presence/stock-list API) or put it next to this repo as ../spooler; "
        "expected <checkout>/plugin/spooler/ (__init__.py, or spooler_any.py before 0.32.2)." % ", ".join(str(c) for c in candidates))


def load_spooler_plugin(plugin_dir):
    """Spooler copied into plugin_dir and imported as OrcaSlicer would. A package is wrapped in Spooler's own
    tests/plugin_loader.Plugin: one namespace whose names read from and patch the module that defines them."""
    if SPOOLER_FILE.is_file():
        shutil.copy(SPOOLER_FILE, plugin_dir / "spooler_any.py")
        spec = importlib.util.spec_from_file_location("spooler_plugin_joint", plugin_dir / "spooler_any.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    shutil.copytree(SPOOLER_FILE, plugin_dir, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    name = "spooler_plugin_joint"
    for loaded in [n for n in sys.modules if n == name or n.startswith(name + ".")]:
        del sys.modules[loaded]   # each test gets fresh module state, as the single file did
    spec = importlib.util.spec_from_file_location(name, plugin_dir / "__init__.py", submodule_search_locations=[str(plugin_dir)])
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    loader_spec = importlib.util.spec_from_file_location("spooler_test_loader", SPOOLER_ROOT / "tests" / "plugin_loader.py")
    loader = importlib.util.module_from_spec(loader_spec)
    loader_spec.loader.exec_module(loader)
    return loader.Plugin(package)


SPOOLER_ROOT, SPOOLER_FILE = find_spooler()
FIXTURES = SPOOLER_ROOT / "tests" / "fixtures"
if not (FIXTURES / "orca_parents.json").is_file():
    raise RuntimeError("Spooler checkout %s lacks tests/fixtures/orca_parents.json" % SPOOLER_ROOT)
PARENTS = json.loads((FIXTURES / "orca_parents.json").read_text(encoding="utf-8"))
SPOOLER_PRINTERS = [{"target": U1_TARGET, "label": PRINTER_NAME, "model": PRINTER_NAME, "hosts": []}]


def spoolman_spool(sid, fid, vendor, material, name, colour, location="", tag=None, last_used=None):
    return {"id": sid, "archived": False, "remaining_weight": 700.0, "initial_weight": 1000.0,
            "location": location, "last_used": last_used, "extra": {"tag": json.dumps(tag)} if tag else {},
            "filament": {"id": fid, "name": name, "material": material, "color_hex": colour, "density": 1.24,
                         "diameter": 1.75, "weight": 1000.0, "vendor": {"name": vendor}}}


def stock_spools():
    return [
        spoolman_spool(9, 31, "Snapmaker", "PLA", "Fire Red", "EE1111"),
        spoolman_spool(7, 30, "Generic", "PLA", "Matte Black", "111111"),
        spoolman_spool(11, 32, "Generic", "PETG", "White", "FAFAFA", tag="AABBCC11"),
        spoolman_spool(13, 33, "Snapmaker", "PLA", "Silk Gold", "F4C032"),
    ]


def http_json(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read())


def apply_scripts(fake, scripts):
    """Make the fake U1 behave: SET_PRINT_FILAMENT_CONFIG changes what print_task_config reports."""
    for script in scripts:
        if not script.startswith("SET_PRINT_FILAMENT_CONFIG"):
            continue
        kv = dict(p.split("=", 1) for p in script.split()[1:])
        h = int(kv["CONFIG_EXTRUDER"])
        fake.task["filament_vendor"][h] = kv["VENDOR"]
        fake.task["filament_type"][h] = kv["FILAMENT_TYPE"]
        fake.task["filament_sub_type"][h] = kv["FILAMENT_SUBTYPE"]
        fake.task["filament_color_rgba"][h] = kv["FILAMENT_COLOR_RGBA"]
        fake.task["filament_exist"][h] = True


class JointCase(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.artifact = str(build.build(out_dir=Path(tempfile.mkdtemp())))

    def setUp(self):
        # <tmp>/OrcaSlicer is Orca's data folder; Spooler sits in orca_plugins next to u1control's storage.
        self.tmp = Path(tempfile.mkdtemp(prefix="joint-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = self.tmp / "OrcaSlicer"
        self.storage = self.data / "orca_plugins" / "plugin_data" / "u1control"
        self.storage.mkdir(parents=True)
        (self.data / "system").mkdir()   # OrcaSlicer makes it at startup: what marks this as its data folder
        self.bridge = self.data / "spooler"
        plugin_dir = self.data / "orca_plugins" / "spooler"
        plugin_dir.mkdir()

        # One OrcaSlicer process per test: the plugin mesh's in-memory registry starts empty (another test module that
        # loaded U1 Control and never unloaded it would otherwise still be "on the mesh" here).
        sys.modules.pop("orca_plugin_mesh", None)
        self.addCleanup(sys.modules.pop, "orca_plugin_mesh", None)
        self.orca = fakes.install_orca(preset={"name": U1_TARGET, "printer_model": PRINTER_NAME}, storage=str(self.storage))
        self.orca.host.preset.bundles.reload_local = lambda bundle: None
        self.orca.PluginType = types.SimpleNamespace(Pages="Pages")
        self.orca.slicing.Step.posSlice = "slice"
        pages = types.ModuleType("orca.pages")
        pages.PagesPluginCapabilityBase = self.orca.pages.PagesPluginCapabilityBase
        sys.modules["orca.pages"] = pages
        self.addCleanup(sys.modules.pop, "orca.pages", None)

        self.u1ns = fakes.load_wheel(self.artifact)
        self.sp = load_spooler_plugin(plugin_dir)
        self.assertEqual(self.sp._orca_data_dir(), self.data)  # Spooler resolves the same data folder
        self.assertEqual(sb.data_dir(str(self.storage)), str(self.bridge))
        self.assertEqual(self.sp.bridge_dir(), self.bridge)
        self.sp._ui_snap.clear()
        self.sp._ui_snap.update(printers=SPOOLER_PRINTERS, selected=U1_TARGET)
        self.sp._profiles.update(names={}, failed=("", 0.0))
        self.addCleanup(self.sp._ui_snap.clear)

    # ---------------------------------------------------------------- helpers

    def start(self, extended=False, spools=None):
        fake = fakes.FakePrinter(extended=extended, version="2.0.0.205-paxx12" if extended else "2.0.0.205")
        self.addCleanup(fake.close)
        fake.spools = spools if spools is not None else stock_spools()
        fake.task["filament_exist"] = [True] * 4
        self.fake = fake
        svc = self.u1ns["service"]()
        self.addCleanup(svc.close)
        svc.set_target(self.u1ns["Target"](fake.host, name=PRINTER_NAME, spoolman_url="http://" + fake.host))
        svc.cmd_connect()
        self.svc = svc
        return fake, svc

    def spoolman(self):
        return http_json("http://%s/api/v1/spool" % self.fake.host)

    def printer_status(self):
        status = http_json("http://%s/printer/objects/query" % self.fake.host)["result"]["status"]
        # A U1 answers for its four extruders. The fake has only "extruder", and newer Spooler reports no more
        # toolheads than the extruders that answered.
        for name in ("extruder1", "extruder2", "extruder3"):
            status.setdefault(name, dict(status["extruder"]))
        return status

    def spooler_trays(self):
        doc, heads = self.sp.moon_report(self.printer_status(), None, self.spoolman(), U1_TARGET)
        self.assertTrue(heads)
        return doc["print"]["ams"]["ams"][0]["tray"]

    def bind(self, head, spool_id):
        before = len(self.fake.scripts)
        result = self.svc.cmd_bind_spool(head, spool_id, reset_pa=True)
        self.assertEqual(result["bindings"][str(head)], spool_id)
        apply_scripts(self.fake, self.fake.scripts[before:])

    def spooler_profile_sync(self):
        snapshot = {"names": {p["name"] for p in PARENTS}, "parents": PARENTS, "folder": "4242",
                    "printers": SPOOLER_PRINTERS}
        state = self.sp.profile_sync(self.spoolman(), snapshot)
        self.assertEqual(state["error"], "")
        profiles = json.loads((self.bridge / "profiles.json").read_text(encoding="utf-8"))
        # OrcaSlicer's list of filament presets, as u1control reads it: Spooler's whole bundle.
        folder = self.data / "user" / "4242" / "_local" / "spooler" / "filament"
        metas = []
        for f in sorted(folder.glob("*.json")):
            cfg = json.loads(f.read_text(encoding="utf-8"))
            metas.append({"name": "_local/spooler/" + f.stem, "bundle_id": "spooler",
                          "compatible_printers": cfg.get("compatible_printers") or [],
                          "colour": (cfg.get("default_filament_colour") or [""])[0],
                          "vendor": (cfg.get("filament_vendor") or [""])[0]})
        self.orca.host.preset_bundle().filaments = types.SimpleNamespace(
            preset_names=lambda: [m["name"] for m in metas], size=lambda: len(metas),
            preset=lambda i: types.SimpleNamespace(
                name=metas[i]["name"], bundle_id="spooler",
                config_value=lambda key, m=metas[i]: {
                    "compatible_printers": m["compatible_printers"], "default_filament_colour": [m["colour"]],
                    "filament_vendor": [m["vendor"]]}.get(key)))
        return profiles

    def u1control_sync(self):
        """u1control's project sync as the print setup runs it; {slot: preset} of what it wrote."""
        self.svc._push_status()
        view = self.svc.last_view
        start = len(self.orca.filament_calls)
        done, problems = self.u1ns["sync_project"](view["heads"], view["rfid"], {},
                                                   bound=self.u1ns["bound_spool_lookup"](self.svc))
        self.assertEqual(problems, [])
        return {slot: name for slot, name, _ in self.orca.filament_calls[start:]}


class StockFirmwareTest(JointCase):
    def test_mixed_setup_both_plugins_resolve_the_same_spools(self):
        fake, svc = self.start()
        self.bind(0, 9)   # by Spoolman location
        self.bind(1, 7)   # by Spoolman location
        # T3: not bound, an RFID card the printer read; T4: not bound, only vendor/material/colour/sub type.
        fake.tags[2] = {"CARD_UID": "AABBCC11", "VENDOR": "Generic", "MAIN_TYPE": "PETG"}
        fake.task.update(filament_vendor=["x", "x", "Generic", "Snapmaker"],
                         filament_type=["x", "x", "PETG", "PLA"],
                         filament_sub_type=["x", "x", "Basic", "Silk_Gold"],
                         filament_color_rgba=["x", "x", "FAFAFAFF", "F4C032FF"])
        apply_scripts(fake, [s for s in fake.scripts if s.startswith("SET_PRINT")])  # T1/T2 as u1control wrote them

        # u1control's side: Spoolman locations ("<printer name> T<n>", 1-based) and the head's filament.
        by_id = {s["id"]: s for s in self.spoolman()}
        self.assertEqual(by_id[9]["location"], "Snapmaker U1 T1")
        self.assertEqual(by_id[7]["location"], "Snapmaker U1 T2")
        self.assertEqual(by_id[11]["location"], "")
        self.assertEqual(by_id[13]["location"], "")
        self.assertIn((9, {"location": "Snapmaker U1 T1"}), fake.patches)
        t1 = next(s for s in fake.scripts if "CONFIG_EXTRUDER=0" in s)
        self.assertTrue(t1.startswith("SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER=0 VENDOR=Snapmaker FILAMENT_TYPE=PLA "
                                      "FILAMENT_SUBTYPE=Fire_Red FILAMENT_COLOR_RGBA=EE1111FF"), t1)
        self.assertEqual(fake.task["filament_sub_type"][:2], ["Fire_Red", "Matte_Black"])  # name, spaces -> "_"
        svc.cmd_spools()
        self.assertEqual(svc.bindings, {0: 9, 1: 7})  # a re-read of Spoolman gives the same bindings

        # Spooler's side, fed the printer state and Spoolman's list as they stand now.
        trays = self.spooler_trays()
        self.assertEqual([t["spool_id"] for t in trays], [9, 7, 11, 13])
        self.assertEqual([t.get("linked", "") for t in trays], ["u1control", "u1control", "", ""])
        # ...and it agrees with u1control for every head u1control bound.
        for head, spool_id in svc.bindings.items():
            self.assertEqual(trays[head]["spool_id"], spool_id)

    def test_name_ending_in_u1_and_renamed_printer_still_bind(self):
        fake, svc = self.start()
        svc.target.name = "Workshop U1"  # the printer renamed in u1control's settings
        svc.bindings = {}
        self.bind(0, 9)
        self.assertEqual({s["id"]: s["location"] for s in self.spoolman()}[9], "Workshop U1 T1")
        self.assertEqual(self.spooler_trays()[0]["spool_id"], 9)  # Spooler accepts any name ending in "U1"

    def test_duplicate_legacy_and_archived_locations_resolve_identically(self):
        spools = [
            spoolman_spool(51, 61, "Snapmaker", "PLA", "Fire Red", "EE1111", "Snapmaker U1 T1", last_used="2026-11-01T00:00:00Z"),
            spoolman_spool(52, 61, "Snapmaker", "PLA", "Fire Red", "EE1111", "snapmaker u1 t1", last_used="2026-11-09T00:00:00Z"),
            spoolman_spool(53, 62, "Generic", "PLA", "Matte Black", "111111", "U1 T2"),
            dict(spoolman_spool(54, 63, "Generic", "PETG", "White", "FAFAFA", "Snapmaker U1 T3"), archived=True),
            spoolman_spool(55, 64, "Snapmaker", "PLA", "Silk Gold", "F4C032", "Workshop U1 T4", last_used="2026-11-09T00:00:00Z"),
            spoolman_spool(56, 64, "Snapmaker", "PLA", "Silk Gold", "F4C032", "Snapmaker U1 T4", last_used="2026-01-01T00:00:00Z"),
        ]
        fake, svc = self.start(spools=spools)
        fake.spools = [s for s in spools if not s["archived"]] + [s for s in spools if s["archived"]]
        svc.cmd_spools()
        live = [s for s in self.spoolman() if not s.get("archived")]
        self.assertEqual(svc.bindings, {0: 52, 1: 53, 3: 56})
        trays = self.sp.moon_report(self.printer_status(), None, live, U1_TARGET)[0]["print"]["ams"]["ams"][0]["tray"]
        for head, spool_id in svc.bindings.items():
            self.assertEqual(trays[head]["spool_id"], spool_id, "toolhead T%d" % (head + 1))

    def test_sub_type_u1control_wrote_breaks_a_colour_tie(self):
        twins = [spoolman_spool(21, 41, "Snapmaker", "PLA", "Basic Black", "080A0D"),
                 spoolman_spool(22, 42, "Snapmaker", "PLA", "Silk Black", "080A0D")]
        fake, svc = self.start(spools=twins)
        self.bind(3, 22)
        for s in self.spoolman():  # location gone: only the head's own report is left to decide
            fake.spools[[x["id"] for x in fake.spools].index(s["id"])]["location"] = ""
        self.assertEqual(fake.task["filament_sub_type"][3], "Silk_Black")
        self.assertEqual(self.spooler_trays()[3]["spool_id"], 22)


class ExtendedFirmwareTest(JointCase):
    def test_reported_spool_ids_resolve_identically(self):
        spools = stock_spools()
        spools[1]["location"] = "Snapmaker U1 T1"  # stale stock-firmware location; the reported id wins
        fake, svc = self.start(extended=True, spools=spools)
        self.assertEqual(svc.firmware["kind"], "extended")
        fake.task["filament_spool_id"] = [9, 7, 11, 13]
        svc._push_status()
        self.assertEqual(svc.bindings, {0: 9, 1: 7, 2: 11, 3: 13})
        svc.cmd_spools()
        self.assertEqual(svc.bindings, {0: 9, 1: 7, 2: 11, 3: 13})  # locations are not consulted
        trays = self.spooler_trays()
        self.assertEqual([t["spool_id"] for t in trays], [9, 7, 11, 13])
        # by the reported id, not by location: newer Spooler marks them "printer", v0.21.0 leaves them unmarked
        self.assertTrue(all(t.get("linked") in (None, "printer") for t in trays))
        lookup = self.u1ns["bound_spool_lookup"](svc)
        self.assertEqual([lookup(h)["id"] for h in range(4)], [t["spool_id"] for t in trays])

    def test_binding_on_extended_firmware_sets_the_id_not_a_location(self):
        fake, svc = self.start(extended=True)
        svc.cmd_bind_spool(2, 11, reset_pa=True)
        self.assertEqual(fake.scripts[-1], "SET_SPOOL_ID CHANNEL=2 SPOOL_ID=11")
        self.assertEqual(fake.patches, [])  # u1control writes no Spoolman location on this firmware
        fake.task["filament_spool_id"] = [0, 0, 11, 0]  # what the firmware then reports
        self.assertEqual(self.spooler_trays()[2]["spool_id"], 11)


class PresetsTest(JointCase):
    def bind_all(self):
        for head, spool_id in enumerate((9, 7, 11, 13)):
            self.bind(head, spool_id)

    def test_profile_sync_and_project_sync_choose_the_same_presets(self):
        self.start()
        self.bind_all()
        profiles = self.spooler_profile_sync()
        self.assertEqual(profiles["version"], 1)
        self.assertEqual(sorted(profiles["filaments"]), ["30", "31", "32", "33"])
        for fid, per_printer in profiles["filaments"].items():
            self.assertEqual(list(per_printer), [PRINTER_NAME])
            self.assertTrue(per_printer[PRINTER_NAME].startswith("_local/spooler/"), per_printer)
        # u1control reads the very file Spooler wrote, from its own storage path.
        self.assertEqual(sb.read_json(sb.data_dir(str(self.storage)), sb.PROFILES_FILE), profiles)

        written = self.u1control_sync()
        expected = {head + 1: profiles["filaments"][str(fid)][PRINTER_NAME]
                    for head, fid in enumerate((31, 30, 32, 33))}  # spools 9, 7, 11, 13
        self.assertEqual(written, expected)  # same slot = head + 1, exactly Spooler's names

    def test_two_nozzle_sizes_of_one_model_get_the_selected_printers_presets(self):
        """#296: with a 0.2 and a 0.4 U1 preset, Spooler labels them "Snapmaker U1 0.2" and "Snapmaker U1 0.4". Project
        sync on the 0.4 printer asks for "Snapmaker U1" and must write the 0.4 presets, not the 0.2 ones (which the 0.4
        printer can't use) nor a colour guess: spool 8's colour guess is the shorter-named Matte Black of the same colour."""
        printers = [{"target": "Snapmaker U1 (0.2 nozzle)", "label": PRINTER_NAME + " 0.2", "model": PRINTER_NAME,
                     "hosts": []},
                    {"target": U1_TARGET, "label": PRINTER_NAME + " 0.4", "model": PRINTER_NAME, "hosts": []}]
        with mock.patch(__name__ + ".SPOOLER_PRINTERS", printers):
            self.sp._ui_snap.update(printers=printers)
            self.start(spools=stock_spools() + [spoolman_spool(8, 34, "Generic", "PLA", "PLA+ 2.0 HS Black", "111111")])
            for head, spool_id in enumerate((9, 8, 11, 13)):
                self.bind(head, spool_id)
            profiles = self.spooler_profile_sync()
        for per_printer in profiles["filaments"].values():
            self.assertEqual(sorted(per_printer), [PRINTER_NAME + " 0.2", PRINTER_NAME + " 0.4"])
            self.assertNotEqual(per_printer[PRINTER_NAME + " 0.2"], per_printer[PRINTER_NAME + " 0.4"])
        written = self.u1control_sync()
        expected = {head + 1: profiles["filaments"][str(fid)][PRINTER_NAME + " 0.4"]
                    for head, fid in enumerate((31, 34, 32, 33))}  # spools 9, 8, 11, 13
        self.assertEqual(written, expected)

    def test_keep_slots_leaves_what_u1control_wrote_over_three_passes(self):
        self.start()
        self.bind_all()
        profiles = self.spooler_profile_sync()
        sp = self.sp
        names = {sp.PROFILE_PREFIX + n for n in sp._profiles["names"].values()}
        seen = {}
        for gen in (1, 2, 3):
            held = self.u1control_sync()
            trays = self.spooler_trays()
            # Spooler's own plan for the plate is what u1control just wrote...
            plan, missing = sp.slot_plan(trays, 4, names)
            self.assertEqual(missing, [])
            self.assertEqual(dict(plan), held)
            # ...so Keep Slots Synced has nothing to change, pass after pass.
            current = [(held[slot], False) for slot in (1, 2, 3, 4)]
            self.assertEqual(sp.keep_plan(trays, 4, names, current, gen, seen), [], "pass %d" % gen)
        self.assertEqual(sorted(seen), [1, 2, 3, 4])
        self.assertEqual(len({n for n in held.values()}), 4, profiles)  # four distinct presets, none shared

    def test_unbound_heads_do_not_flip_flop_either(self):
        # Nothing bound: u1control picks by colour/material. Spooler's matcher still sees spools by
        # tag/colour. Whatever u1control wrote, a later Keep Slots pass must settle (second pass no changes).
        self.start()
        self.fake.tags[2] = {"CARD_UID": "AABBCC11", "VENDOR": "Generic", "MAIN_TYPE": "PETG"}
        self.fake.task.update(filament_vendor=["Snapmaker", "Generic", "Generic", "Snapmaker"],
                              filament_type=["PLA", "PLA", "PETG", "PLA"],
                              filament_sub_type=["Basic", "Matte", "Basic", "Silk_Gold"],
                              filament_color_rgba=["EE1111FF", "111111FF", "FAFAFAFF", "F4C032FF"])
        self.spooler_profile_sync()
        sp = self.sp
        names = {sp.PROFILE_PREFIX + n for n in sp._profiles["names"].values()}
        trays = self.spooler_trays()
        self.assertEqual([t["spool_id"] for t in trays], [9, 7, 11, 13])
        held, seen = self.u1control_sync(), {}
        current = [(held[s], False) for s in (1, 2, 3, 4)]
        first = sp.keep_plan(trays, 4, names, current, 1, seen)
        for slot, name in first:  # Spooler's first pass may take slots over once
            current[slot - 1] = (name, False)
        for gen in (2, 3):
            self.assertEqual(sp.keep_plan(trays, 4, names, current, gen, seen), [], "pass %d" % gen)
        self.assertEqual({s: n for s, n in sp.slot_plan(trays, 4, names)[0]},
                         {s: current[s - 1][0] for s in (1, 2, 3, 4)})


class KeepSlotsMarkerTest(JointCase):
    def setUp(self):
        super().setUp()
        self.fake, self.svc = self.start()
        self.bind(0, 9)
        self.page = self.u1ns["U1ControlPage"]()
        self.svc._push_status()
        sp = self.sp
        patches = [mock.patch.object(sp, "sync_for", lambda snap: set()),
                   mock.patch.object(sp, "printer_trays", lambda base: []),
                   mock.patch.object(sp, "MOON_POLL", 0.02)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        sp._ui_snap.update(host="http://u1", slots=4, names=set(), current=[], gen=1)
        self.addCleanup(lambda: sp._keep.update(run=None))

    def sync(self, **extra):
        """The page's answer to Apply to project filaments; a sync that runs posts it from its own thread."""
        before = len(getattr(self.page, "posted", []))
        self.page.on_message({"type": "sync_project", **extra})
        deadline = time.time() + 5
        while len(getattr(self.page, "posted", [])) == before and time.time() < deadline:
            time.sleep(0.01)
        return self.page.posted[-1]["text"]

    def test_auto_sync_pauses_while_spooler_keeps_slots_and_resumes_after(self):
        sp, orca = self.sp, self.orca
        results = {}

        async def scenario():
            run = asyncio.ensure_future(sp.SpoolerKeepSlots().execute())
            await asyncio.sleep(0.1)
            marker = json.loads((self.bridge / "keep_slots.json").read_text(encoding="utf-8"))
            self.assertEqual((marker["active"], marker["printer"]), (True, PRINTER_NAME))
            calls = len(orca.filament_calls)
            results["auto_active"] = self.sync(auto=True)
            results["calls_blocked"] = len(orca.filament_calls) - calls
            results["manual_active"] = self.sync()
            results["calls_manual"] = len(orca.filament_calls) - calls
            await sp.SpoolerKeepSlots().execute()  # run it again: stops it
            await asyncio.wait_for(run, 2)

        asyncio.run(scenario())
        self.assertEqual(results["auto_active"], "Spooler is keeping slots synced")
        self.assertEqual(results["calls_blocked"], 0)  # auto sync touched no slot
        self.assertTrue(results["manual_active"].startswith("Project filaments set"), results["manual_active"])
        self.assertGreater(results["calls_manual"], 0)  # manual sync still works

        stopped = json.loads((self.bridge / "keep_slots.json").read_text(encoding="utf-8"))
        self.assertFalse(stopped["active"])
        before = len(orca.filament_calls)
        self.assertTrue(self.sync(auto=True).startswith("Project filaments set"))  # stopped marker: auto runs
        self.assertGreater(len(orca.filament_calls), before)

    def test_stale_marker_does_not_block_auto_sync(self):
        # Spooler crashed without writing "stopped": u1control must not stay locked out.
        self.sp.mark_keep_slots(True, PRINTER_NAME)
        marker = json.loads((self.bridge / "keep_slots.json").read_text(encoding="utf-8"))
        self.assertEqual(self.sync(auto=True), "Spooler is keeping slots synced")
        marker["ts"] = time.time() - (sb.KEEP_SLOTS_FRESH + 5)
        (self.bridge / "keep_slots.json").write_text(json.dumps(marker), encoding="utf-8")
        self.assertTrue(self.sync(auto=True).startswith("Project filaments set"))

    def test_unload_while_running_releases_u1control(self):
        sp = self.sp

        async def scenario():
            capability = sp.SpoolerKeepSlots()
            run = asyncio.ensure_future(capability.execute())
            await asyncio.sleep(0.1)
            self.assertEqual(self.sync(auto=True), "Spooler is keeping slots synced")
            capability.on_unload()
            await asyncio.wait_for(run, 2)

        asyncio.run(scenario())
        self.assertTrue(self.sync(auto=True).startswith("Project filaments set"))


class UsageBase(JointCase):
    def run_print(self):
        """Spooler's bookings for one print that u1control also follows."""
        fake, svc = self.fake, self.svc
        svc.remember_job("a.gcode", {0: 0, 1: 3}, [{"index": 0, "weight": 3.5}, {"index": 1, "weight": 1.5}])
        events = []
        sp = self.sp
        with mock.patch.object(sp, "source", return_value="spoolman"), \
                mock.patch.object(sp, "usage_mode", return_value="auto"), \
                mock.patch.object(sp, "usage_event", side_effect=lambda *e: events.append(e)):
            for state, gcode_state, pct in (("printing", "RUNNING", 5), ("printing", "RUNNING", 60),
                                            ("complete", "FINISH", 100), ("complete", "FINISH", 100)):
                fake.state = state
                svc._push_status()  # u1control's monitor pass
                doc, _ = sp.moon_report(self.printer_status(), None, self.spoolman(), U1_TARGET)
                doc["print"].update(gcode_state=gcode_state, mc_percent=pct)
                sp.live_apply("auto-u1", "U1", doc, link="auto-u1")  # Spooler's Moonraker poll of the same printer
        sp._live["printers"].clear()
        # What would reach Spoolman: an ended (or missed) run not marked "record". Newer Spooler follows a U1 print
        # too, but only notes it in its history ("record": u1control books the U1's toolheads).
        return [e for e in events if e[0] in ("end", "missed") and not e[2].get("record")]


class UsageTest(UsageBase):
    def test_one_booking_per_used_toolhead_from_u1control_none_from_spooler(self):
        self.start()
        self.bind(0, 9)
        self.bind(3, 13)
        self.assertEqual(self.svc.bindings, {0: 9, 3: 13})
        spooler_events = self.run_print()
        self.assertEqual(spooler_events, [])  # Spooler books nothing for a Moonraker printer
        self.assertEqual(sorted((sid, body["use_weight"]) for sid, body in self.fake.uses), [(9, 3.5), (13, 1.5)])
        self.assertEqual(len(self.fake.uses), 2)  # and no repeat on the later "complete" passes
        self.assertEqual({"state": self.svc.last_state}, {"state": "complete"})

    def test_usage_tracker_returns_nothing_for_a_moonraker_printer(self):
        state = {"link": "auto-u1", "job": {"gcode_state": "FINISH", "mc_percent": 100}}
        with mock.patch.object(self.sp, "source", return_value="spoolman"), \
                mock.patch.object(self.sp, "usage_mode", return_value="auto"):
            self.assertEqual(self.sp.usage_track("auto-u1", state, True), [])

    def test_no_booking_on_extended_firmware_either_from_spooler(self):
        self.start(extended=True)
        self.fake.task["filament_spool_id"] = [9, 7, 11, 13]
        self.assertEqual(self.run_print(), [])
        self.assertEqual(self.fake.uses, [])  # extended firmware: SpoolLink books, not u1control and not Spooler


class DiscoveryTest(UsageBase):
    """Both plugins as built now, in one process and one data folder: presence files, Spooler's stock in
    U1 Control, load orders, unload and reload. Spooler's beat thread is held still (PEER_BEAT) and its
    ticks are run by hand, so nothing depends on timing."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(self.sp, "PEER_BEAT", 3600.0)
        patch.start()
        self.addCleanup(patch.stop)

    def spooler_settings(self):
        return mock.patch.object(self.sp, "get_settings", return_value={
            "spool_source": "spoolman", "spoolman_url": "http://" + self.fake.host, "low_stock_grams": 100})

    def load_u1control(self):
        link = self.u1ns["start_link"]()
        self.addCleanup(self.u1ns["stop_link"])
        self.assertIs(self.u1ns["service"]().peers, link)
        return link

    def load_spooler(self):
        self.sp._peer.update(users=0, thread=None, stop=None)
        self.sp.start_presence()
        self.addCleanup(lambda: self.sp._peer["users"] and self.sp.stop_presence())

    def shown(self, refresh=False):
        """U1 Control's tab asks for the stock; Spooler's next beat answers; U1 Control reads it."""
        self.svc.cmd_stock(refresh)
        self.u1ns["_link"].presence.write()
        self.sp.peer_tick()
        return self.svc.cmd_stock()

    def check_linked(self):
        view = self.shown(refresh=True)
        self.assertEqual((view["spooler"]["state"], view["stock"]["state"], view["same_spoolman"], view["usage"]),
                         ("active", "ok", True, "u1control"))
        self.assertEqual(sorted(r["id"] for r in view["stock"]["rows"]), [7, 9, 11, 13])
        before = len(self.fake.scripts)
        self.assertEqual(self.svc.cmd_stock_assign(0, 9, view["stock"]["key"], reset_pa=True)["bindings"], {"0": 9})
        apply_scripts(self.fake, self.fake.scripts[before:])
        trays = self.spooler_trays()            # Spooler's own printer view agrees on what is on T1
        self.assertEqual((trays[0]["spool_id"], trays[0].get("linked")), (9, "u1control"))
        return view

    def test_u1control_first_then_spooler(self):
        self.start()
        with self.spooler_settings():
            self.load_u1control()
            self.assertEqual(self.svc.cmd_stock()["spooler"]["state"], "absent")
            self.load_spooler()
            self.check_linked()

    def test_spooler_first_then_u1control(self):
        self.start()
        with self.spooler_settings():
            self.load_spooler()
            self.sp.peer_tick()
            self.assertFalse((self.bridge / "stock.json").exists())     # nobody asked: no stock file
            self.load_u1control()
            self.check_linked()

    def test_spooler_unload_and_reload(self):
        self.start()
        with self.spooler_settings():
            self.load_u1control()
            self.load_spooler()
            old = self.shown()["stock"]["key"]
            self.sp.stop_presence()                                     # Spooler unloaded / disabled
            view = self.svc.cmd_stock()
            self.assertEqual((view["spooler"]["state"], view["stock"]["code"]), ("stopped", "own"))   # U1 Control's own read
            with self.assertRaises(ValueError):
                self.svc.cmd_stock_assign(0, 9, old, reset_pa=True)
            self.load_spooler()                                         # reloaded: a new run
            self.svc.cmd_stock()
            self.u1ns["_link"].presence.write()
            with self.assertRaises(ValueError) as e:                    # its old list is not this run's
                self.svc.cmd_stock_assign(0, 9, old, reset_pa=True)
            self.assertIn("changed since", str(e.exception))
            new = self.shown()["stock"]["key"]
            self.assertNotEqual(new, old)
            self.assertEqual(self.svc.cmd_stock_assign(0, 9, new, reset_pa=True)["bindings"], {"0": 9})
        self.assertEqual(sum(s.startswith("SET_PRINT_FILAMENT_CONFIG") for s in self.fake.scripts), 1)

    def test_u1control_unload_stops_spooler_publishing(self):
        self.start()
        with self.spooler_settings():
            self.load_spooler()
            self.load_u1control()
            seq = self.shown()["stock"]
            first = json.loads((self.bridge / "stock.json").read_text())["seq"]
            self.u1ns["stop_link"]()
            gone = json.loads((self.data / "u1control" / "presence.json").read_text())
            self.assertEqual(gone["state"], "stopped")
            self.sp._peer["stock_at"] = 0.0
            self.sp.peer_tick()
            self.assertEqual(json.loads((self.bridge / "stock.json").read_text())["seq"], first)
            wants = getattr(self.sp, "peer_wants", None)   # Spooler 0.33.1+ serves several peers
            self.assertIsNone(wants("u1control") if wants else self.sp.u1control_wants())
            self.assertTrue(seq["rows"])

    def test_stock_link_then_print_books_once_from_u1control_only(self):
        self.start()
        with self.spooler_settings():
            self.load_u1control()
            self.load_spooler()
            key = self.shown()["stock"]["key"]
            for head, sid in ((0, 9), (3, 13)):
                before = len(self.fake.scripts)
                self.svc.cmd_stock_assign(head, sid, key, reset_pa=True)
                apply_scripts(self.fake, self.fake.scripts[before:])
        self.assertEqual(self.run_print(), [])                           # Spooler books nothing
        self.assertEqual(sorted((sid, body["use_weight"]) for sid, body in self.fake.uses), [(9, 3.5), (13, 1.5)])

    def test_capability_lifecycle_drives_both_presences(self):
        """on_load (OrcaSlicer calls it for every capability, tab enabled or not) starts each presence;
        on_unload says "stopped"."""
        self.start()
        with self.spooler_settings(), mock.patch.object(self.sp, "sync_config"):
            page = self.u1ns["U1ControlPage"]()
            page.on_load()
            self.addCleanup(self.u1ns["stop_link"])
            self.sp._peer.update(users=0, thread=None, stop=None)
            spooler_page = self.sp.SpoolerPage()
            spooler_page.on_load()
            mine = json.loads((self.data / "u1control" / "presence.json").read_text())
            theirs = json.loads((self.bridge / "presence.json").read_text())
            self.assertEqual((mine["state"], theirs["state"]), ("active", "active"))
            self.assertEqual(self.svc.cmd_stock()["spooler"]["state"], "active")
            spooler_page.on_unload()
            page.on_unload()
        self.assertEqual(json.loads((self.bridge / "presence.json").read_text())["state"], "stopped")
        self.assertEqual(json.loads((self.data / "u1control" / "presence.json").read_text())["state"], "stopped")


class MeshDiscoveryTest(DiscoveryTest):
    """The same, with both plugins on the plugin mesh as in a real OrcaSlicer (U1-001, U1-005): U1 Control joins it in
    register_capabilities, so Spooler (0.39.17+) reads U1 Control from its mesh entry, and U1 Control reads Spooler's
    stock from its "spool_source" capability. The file-only runs above stand for an older Spooler."""

    def setUp(self):
        super().setUp()
        if not hasattr(self.sp, "_view"):
            self.skipTest("Spooler before 0.39.17 has no plugin mesh: the file-only runs above cover it")
        self.u1ns["GUIDE_AFTER_INSTALL"] = False

    def load_u1control(self):
        self.u1ns["join_mesh"](str(self.storage))   # register_capabilities: join_mesh, then mesh_ready
        self.u1ns["mesh_ready"]()
        self.addCleanup(self.u1ns["leave_mesh"])
        return super().load_u1control()

    def shown(self, refresh=False):
        view = super().shown(refresh)
        if view["stock"]["code"] == "own" and not hasattr(self.sp, "_merged"):
            # Spooler before 0.42.1 (SPL-001) ignores the stock request in a mesh companion's presence file: its own
            # tab's Spoolman read is what fills spool_source. Do that read, as its tab would, and look again.
            self.sp.get_spools("http://" + self.fake.host)
            view = self.svc.cmd_stock()
        return view

    def test_u1control_unload_stops_spooler_publishing(self):
        """Off the mesh and with its presence stopped, U1 Control is gone for Spooler: no peer, no stock request."""
        self.start()
        with self.spooler_settings():
            self.load_spooler()
            self.load_u1control()
            self.assertTrue(self.shown()["stock"]["rows"])
            self.u1ns["stop_link"]()
            self.u1ns["leave_mesh"]()
            self.assertIsNone(self.sp._read_peer("u1control"))
            self.assertIsNone(self.sp.peer_wants("u1control"))

    def test_stock_comes_with_spoolers_marks_over_the_mesh(self):
        self.start()
        with self.spooler_settings():
            self.load_spooler()
            self.load_u1control()
            self.assertIsNotNone(self.sp._view().peer("u1control", legacy=False))
            view = self.shown(refresh=True)
            self.assertEqual((view["spooler"]["state"], view["stock"]["code"], view["same_spoolman"]), ("active", "ok", True))
            self.assertEqual(view["stock"]["low_stock_grams"], 100)
            self.assertTrue(view["stock"]["key"].startswith(self.sp._peer["mesh"].session + ":"))
            self.assertEqual(self.svc.spooler_spoolman(), "http://" + self.fake.host)

    def test_spooler_sees_a_link_made_in_u1control_through_slot_links(self):
        self.start()
        with self.spooler_settings():
            self.load_spooler()
            self.load_u1control()
            self.sp.watch_peer_links()
            seen = self.sp._peer["seen"].get("u1control")
            self.svc.cmd_bind_spool(0, 9, reset_pa=True)
            self.u1ns["_link"].presence.write()   # the presence beat publishes slot_links on the mesh
            self.sp._core._spool_cache["time"] = 0.0
            self.sp.watch_peer_links()
            self.assertNotEqual(self.sp._peer["seen"]["u1control"], seen)
            self.assertEqual(self.sp._core._spool_cache["time"], float("-inf"))   # Spooler re-reads Spoolman at once


class MultiPrinterTest(JointCase):
    """Several U1s in U1 Control (the preset's printer plus saved "Garage" and "Office") sharing one Spoolman:
    U1 Control publishes each printer's location prefix in its presence, Spooler reads it, and both plugins
    bind, link and book every printer's toolheads alike, never another printer's spool. Spooler before 0.43
    compares host names only, so the shared fixtures use the preset's 127.0.0.1 (also Spoolman), Office
    at localhost (a second fake U1, reachable for its booking), Garage at a documentation address never
    contacted."""

    def setUp(self):
        super().setUp()
        spools = stock_spools() + [
            spoolman_spool(21, 41, "Generic", "PLA", "Garage Grey", "808080", "Garage U1 T1"),
            spoolman_spool(22, 42, "Generic", "PLA", "Office Blue", "2040C0", "Office U1 T1"),
            spoolman_spool(23, 43, "Generic", "PLA", "Old Green", "20A040", "U1 T2"),   # legacy: no printer named
            spoolman_spool(25, 45, "Generic", "PETG", "Garage Orange", "F08020", "Garage U1 T3"),
            spoolman_spool(24, 44, "Generic", "PLA", "New Pink", "F080C0")]
        self.start(spools=spools)
        self.office = fakes.FakePrinter()
        self.addCleanup(self.office.close)
        self.hosts = {"Snapmaker U1": self.fake.host, "Garage U1": "192.0.2.10:7125",
                      "Office U1": "localhost:%d" % self.office.server.server_address[1]}
        settings = self.u1ns["settings"]
        self.cfg = {"host": self.fake.host, "printer_name": PRINTER_NAME, "printers": settings.clean_printers([
            {"name": "Garage", "host": self.hosts["Garage U1"], "api_key": ""},
            {"name": "Office", "host": self.hosts["Office U1"], "api_key": ""}])}
        self.known = settings.printer_locations(self.cfg, self.fake.host)
        # The tab's printer is the preset's, told about the other two as U1ControlPage._target does.
        self.svc.target.others = settings.other_labels(self.known, self.fake.host)

        sp = self.sp
        sp._ui_snap.update(printers=[dict(SPOOLER_PRINTERS[0], hosts=["http://" + h for h in self.hosts.values()])])
        self.cards = {name: "auto-" + name.split()[0].lower() for name in self.hosts}
        sp._auto_printers[:] = [{"id": pid, "name": PRINTER_NAME, "ip": "http://" + self.hosts[name], "units": [],
                                 "kind": "moonraker", "auto": True} for name, pid in self.cards.items()]
        self.addCleanup(sp._auto_printers.clear)
        with sp._live_lock:
            for pid in self.cards.values():
                sp._live["printers"][pid] = {"name": pid, "units": {}, "ext": {}, "time": 0.0, "bind": "T"}
        self.addCleanup(sp._live["printers"].clear)

        link = self.u1ns["start_link"]()            # U1 Control loaded, its presence written with the locations
        self.addCleanup(self.u1ns["stop_link"])
        self.u1ns["publish_locations"](self.cfg)
        link.presence.write()
        sp.watch_peer_links()                       # Spooler's beat reads it

    def u1_bindings(self, name):
        """U1 Control's toolhead -> spool for the printer with this location prefix, from Spoolman as it stands."""
        spools = [self.u1ns["sm"].spool_view(s) for s in self.spoolman()]
        others = self.u1ns["settings"].other_labels(self.known, self.hosts[name])
        return self.u1ns["sm"].bindings_from_locations(spools, name, others)

    def spooler_bindings(self, name):
        """Spooler's toolhead -> spool linked by U1 Control, on the card at this printer's address."""
        doc, heads = self.sp.moon_report(self.printer_status(), None, self.spoolman(), U1_TARGET,
                                         None, "http://" + self.hosts[name])
        self.assertTrue(heads)
        return {i: t["spool_id"] for i, t in enumerate(doc["print"]["ams"]["ams"][0]["tray"])
                if t.get("linked") == "u1control"}

    @property
    def reads_ports(self):
        # Check the contract of the reader under test, including the 0.42 release fixture.
        return tuple(map(int, self.sp.PLUGIN_VERSION.split(".")[:2])) >= (0, 43)

    def test_presence_lists_every_printer_and_spooler_reads_it(self):
        presence = json.loads((self.data / "u1control" / "presence.json").read_text())
        self.assertEqual(presence["locations"], [{"host": h, "name": n} for n, h in self.hosts.items()])
        self.assertEqual(sorted(self.sp.peer_locations(presence, "u1control")),
                         sorted((h if self.reads_ports else h.split(":")[0], n) for n, h in self.hosts.items()))
        for name, host in self.hosts.items():
            names = self.sp.location_names(U1_TARGET, "http://" + host)
            self.assertEqual(names[0], name)          # the published name first...
            self.assertFalse({n for n in self.hosts if n != name} & set(names), names)   # ...never another's
            self.assertEqual(self.sp.location_write(U1_TARGET, "http://" + host), name)

    def test_two_u1s_on_one_host_publish_distinct_ports_and_link_names(self):
        first, second = "192.0.2.10:7125", "192.0.2.10:7126"
        cfg = {"host": first, "printer_name": "Garage U1", "printers": self.u1ns["settings"].clean_printers([
            {"name": "Office", "host": second, "api_key": ""}])}
        self.u1ns["publish_locations"](cfg)
        self.u1ns["_link"].presence.write()
        presence = json.loads((self.data / "u1control" / "presence.json").read_text())
        self.assertEqual(presence["locations"], [{"host": first, "name": "Garage U1"}, {"host": second, "name": "Office U1"}])
        peers = self.sp.peer_locations(presence, "u1control")
        if not self.reads_ports:
            # Both entries survive, but a legacy reader cannot select between them by port.
            self.assertEqual(peers, [("192.0.2.10", "Garage U1"), ("192.0.2.10", "Office U1")])
            return
        self.assertEqual(peers, [(first, "Garage U1"), (second, "Office U1")])
        self.sp.watch_peer_links()
        for address, name, other in [(first, "Garage U1", "Office U1"), (second, "Office U1", "Garage U1")]:
            with self.subTest(address=address):
                names = self.sp.location_names(U1_TARGET, "http://" + address)
                self.assertEqual(names[0], name)
                self.assertNotIn(other, names)
                self.assertEqual(self.sp.location_write(U1_TARGET, "http://" + address), name)

    def test_each_printer_binds_its_own_spools_in_both_plugins(self):
        expected = {"Snapmaker U1": {1: 23}, "Garage U1": {0: 21, 1: 23, 2: 25}, "Office U1": {0: 22, 1: 23}}
        for name in self.hosts:
            self.assertEqual(self.u1_bindings(name), expected[name], name)
            self.assertEqual(self.spooler_bindings(name), expected[name], name)
        self.assertEqual(self.svc.cmd_spools()["bindings"], {"1": 23})   # the tab's own printer

    def test_spooler_link_on_garage_stays_on_garage(self):
        with mock.patch.object(self.sp, "get_settings", return_value={
                "spool_source": "spoolman", "spoolman_url": "http://" + self.fake.host}), \
                mock.patch.dict(self.sp._spool_cache, {"spools": self.spoolman()}):
            self.assertTrue(self.sp.slot_bind(24, self.cards["Garage U1"], 0, True)["ok"])
        self.assertEqual(self.fake.patches, [(24, {"location": "Garage U1 T1"}), (21, {"location": None})])
        self.assertEqual(self.u1_bindings("Garage U1"), {0: 24, 1: 23, 2: 25})
        self.assertEqual(self.u1_bindings("Office U1"), {0: 22, 1: 23})         # Office's link untouched
        self.assertEqual(self.u1_bindings("Snapmaker U1"), {1: 23})
        self.assertEqual(self.spooler_bindings("Garage U1"), {0: 24, 1: 23, 2: 25})

    def test_finished_print_on_office_books_only_offices_spools(self):
        office = self.hosts["Office U1"]
        job = self.svc.remember_job("b.gcode", {0: 0, 1: 2}, [{"index": 0, "weight": 4.0}, {"index": 1, "weight": 1.5}],
                                    host=office, options={
                                        "printer_name": "Office U1", "spoolman_url": "http://" + self.fake.host,
                                        "others": self.u1ns["settings"].other_labels(self.known, office)})
        self.assertIsNone(job.bindings)   # another printer than the tab's: its links are read at the finish
        self.svc._book(job)
        self.assertEqual(self.fake.uses, [(22, {"use_weight": 4.0})])   # not Garage's spool 25 on T3


if __name__ == "__main__":
    unittest.main()
