"""Printer-agent AMS sync: each tray reports the filament_id (and type) of the preset its toolhead card shows, so
OrcaSlicer's "Synchronize AMS filament information" loads that preset instead of a Generic PLA one."""

import json
import os
import pathlib
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import fakes  # noqa: E402
import agent  # noqa: E402
import trays  # noqa: E402


def write(folder, name, **doc):
    path = os.path.join(folder, name + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"name": name, **doc}, f)
    return path


class PresetFilament(unittest.TestCase):
    """name -> (filament_id, filament_type) from the preset files, as OrcaSlicer's profiles nest them."""

    def setUp(self):
        sysdir, userdir = tempfile.mkdtemp(), tempfile.mkdtemp()
        write(sysdir, "fdm_filament_pla", filament_type=["PLA"])
        write(sysdir, "fdm_filament_pet", filament_type=["PETG"])
        write(sysdir, "fdm_filament_abs", filament_type=["ABS"])
        write(sysdir, "fdm_filament_tpu", filament_type=["TPU"])
        self.index = {
            "Generic PLA @System": {"file": write(sysdir, "Generic PLA @System", inherits="fdm_filament_pla", filament_id="OFDSrzZ8"), "inherits": "fdm_filament_pla", "user": False},
            "Generic PETG @System": {"file": write(sysdir, "Generic PETG @System", inherits="fdm_filament_pet", filament_id="OFYPdQJh"), "inherits": "fdm_filament_pet", "user": False},
            "Generic ABS @System": {"file": write(sysdir, "Generic ABS @System", inherits="fdm_filament_abs", filament_id="OFY9muEs"), "inherits": "fdm_filament_abs", "user": False},
            # a printer variant inheriting a vendor @base that carries the id
            "Brand TPU 95A @base": {"file": write(sysdir, "Brand TPU 95A @base", inherits="fdm_filament_tpu", filament_id="OFbrandTPU"), "inherits": "fdm_filament_tpu", "user": False},
            "Brand TPU 95A @U1": {"file": write(sysdir, "Brand TPU 95A @U1", inherits="Brand TPU 95A @base"), "inherits": "Brand TPU 95A @base", "user": False},
            # the user's own: one inheriting (the sync loads its parent), one standalone (loaded itself)
            "My PETG": {"file": write(userdir, "My PETG", inherits="Generic PETG @System"), "inherits": "Generic PETG @System", "user": True},
            "My ABS": {"file": write(userdir, "My ABS", filament_id="P1abs", filament_type=["ABS"]), "inherits": "", "user": True},
        }

    def test_system_presets_by_their_own_or_inherited_id_and_type(self):
        f = lambda n: trays.preset_filament(n, self.index)   # noqa: E731
        self.assertEqual(f("Generic PLA @System"), ("OFDSrzZ8", "PLA"))
        self.assertEqual(f("Generic PETG @System"), ("OFYPdQJh", "PETG"))
        self.assertEqual(f("Generic ABS @System"), ("OFY9muEs", "ABS"))
        self.assertEqual(f("Brand TPU 95A @U1"), ("OFbrandTPU", "TPU"))

    def test_user_presets(self):
        self.assertEqual(trays.preset_filament("My PETG", self.index), ("OFYPdQJh", "PETG"))   # its parent's
        self.assertEqual(trays.preset_filament("My ABS", self.index), ("P1abs", "ABS"))       # its own

    def test_unknown_or_not_compatible_gives_nothing(self):
        self.assertEqual(trays.preset_filament("Not here", self.index), ("", ""))
        self.assertEqual(trays.preset_filament("", self.index), ("", ""))

    def test_trays_carry_the_cards_presets(self):
        """The printer says PLA for every head (no tags): the trays carry what the cards show."""
        heads = [{"index": i, "loaded": True, "vendor": "", "type": "PLA", "sub_type": "", "colour": c}
                 for i, c in enumerate(("#FF0000", "#00FF00", "#0000FF", "#111111"))]
        cards = {0: "Generic PLA @System", 1: "My PETG", 2: "Generic ABS @System", 3: "Brand TPU 95A @U1"}
        got = agent.ams_block(heads, lambda h: trays.preset_filament(cards[h["index"]], self.index))["ams"]["ams"][0]["tray"]
        self.assertEqual([(t["tray_type"], t["tray_info_idx"], t["tray_color"]) for t in got],
                         [("PLA", "OFDSrzZ8", "FF0000FF"), ("PETG", "OFYPdQJh", "00FF00FF"),
                          ("ABS", "OFY9muEs", "0000FFFF"), ("TPU", "OFbrandTPU", "111111FF")])
        got = agent.ams_block(heads, lambda h: ("", ""))["ams"]["ams"][0]["tray"]   # nothing known: as before
        self.assertEqual({(t["tray_type"], t["tray_info_idx"]) for t in got}, {("PLA", "OFDSrzZ8")})


class AgentTrays(unittest.TestCase):
    """The agent in the built wheel: _preferred gives each head the preset its card shows (preset_matches)."""

    @classmethod
    def setUpClass(cls):
        import build
        cls.artifact = str(build.build(out_dir=pathlib.Path(tempfile.mkdtemp())))

    def test_preferred_uses_the_cards_preset(self):
        fakes.install_orca()
        ns = fakes.load_wheel(self.artifact)
        ns["U1Control"]().register_capabilities()
        ag = ns["U1Agent"]()
        self.addCleanup(ag.on_unload)
        ns["spooler_bridge"].read_json = lambda folder, name: {}
        ns["filament_catalog"] = lambda: ([], "Snapmaker U1")
        ns["user_presets"] = lambda: []
        folder = tempfile.mkdtemp()
        ag._index = {"Generic PETG @System": {"file": write(folder, "Generic PETG @System", filament_id="OFYPdQJh",
                                                            filament_type=["PETG"]), "inherits": "", "user": False}}
        heads = [{"index": i, "loaded": True, "vendor": "", "type": "PLA", "sub_type": "", "colour": "#FFFFFF"} for i in range(2)]
        ag.view = {"heads": heads, "rfid": [None, None]}
        calls = []
        ns["preset_matches"] = lambda view, bound, overrides=None: calls.append(1) or [{"head": 1, "name": "Generic PETG @System"}]
        preferred = ag._preferred()
        self.assertEqual((preferred(heads[0]), preferred(heads[1])), (("", ""), ("OFYPdQJh", "PETG")))
        ag._preferred()
        self.assertEqual(len(calls), 1)   # read again only when what the heads hold changes
        ag.view = {"heads": [heads[0], dict(heads[1], colour="#000000")], "rfid": [None, None]}
        ag._preferred()
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
