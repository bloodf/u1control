"""Another installed copy of U1 Control (Orca Cloud comment: "Capability conflict for type Slice pipeline and name
'U1 print setup'"). OrcaSlicer loads each folder in <data>/orca_plugins and <data>/orca_plugins/_subscribed/<user>
as its own plugin, so a hand-installed wheel next to the Orca Cloud copy (or a second download saved as
"u1control_any (1).whl") registers the same capabilities twice and the second copy fails to load."""

import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control")]

import copies  # noqa: E402


def install(folder, wheel, package="u1control"):
    """A plugin folder as OrcaSlicer 2.5.3 lays it out: its entry wheel, .install_state.json and the package."""
    os.makedirs(os.path.join(folder, "site", package))
    with open(os.path.join(folder, ".install_state.json"), "w") as f:
        f.write("{}")
    with zipfile.ZipFile(os.path.join(folder, wheel), "w") as z:
        z.writestr(package + "/__init__.py", "")
    here = os.path.join(folder, "site", package, "plugin.py")
    open(here, "w").close()
    return here


class OtherCopiesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plugins = os.path.join(tmp.name, "orca_plugins")
        os.makedirs(os.path.join(tmp.name, "system"))   # OrcaSlicer's data folder; a checkout has none

    def test_alone(self):
        here = install(os.path.join(self.plugins, "u1control_any.whl"), "u1control_any.whl")
        install(os.path.join(self.plugins, "spooler_any.whl"), "spooler_any.whl", package="spooler")
        install(os.path.join(self.plugins, "set_send.whl"), "set_send.whl", package="set_send")
        os.makedirs(os.path.join(self.plugins, "plugin_data", "u1control_any.whl"))
        self.assertEqual(copies.other_copies(here), [])

    def test_hand_installed_and_cloud_copies_see_each_other(self):
        local = os.path.join(self.plugins, "u1control_any.whl")
        cloud = os.path.join(self.plugins, "_subscribed", "user-1", "3f2a6c1e-uuid")
        here_local, here_cloud = install(local, "u1control_any.whl"), install(cloud, "u1control_any.whl")
        self.assertEqual(copies.other_copies(here_local), [cloud])
        self.assertEqual(copies.other_copies(here_cloud), [local])

    def test_a_second_download(self):
        here = install(os.path.join(self.plugins, "u1control_any.whl"), "u1control_any.whl")
        second = os.path.join(self.plugins, "u1control_any (1).whl")
        install(second, "u1control_any (1).whl")
        self.assertEqual(copies.other_copies(here), [second])

    def test_unknown_place_or_broken_wheel(self):
        self.assertEqual(copies.other_copies(os.path.join(self.plugins, "..", "elsewhere", "plugin.py")), [])
        here = install(os.path.join(self.plugins, "u1control_any.whl"), "u1control_any.whl")
        broken = os.path.join(self.plugins, "broken")
        os.makedirs(broken)
        with open(os.path.join(broken, "x.whl"), "w") as f:
            f.write("not a zip")
        self.assertEqual(copies.other_copies(here), [])


if __name__ == "__main__":
    unittest.main()
