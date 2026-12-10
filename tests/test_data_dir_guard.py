"""A source checkout or worktree that sits in a folder named orca_plugins (…/orca_plugins/u1control, or
…/orca_plugins/_agents/wt/<x>) is never taken for OrcaSlicer's data folder: that needs the system/ folder OrcaSlicer
makes next to orca_plugins at startup. Before, running the plugin from such a checkout wrote U1 Control's presence and
read Spooler's files in the checkout root's parent."""

import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import copies  # noqa: E402
import fakes  # noqa: E402
import peers  # noqa: E402
import spooler_bridge  # noqa: E402


def checkout_parent():
    """The parent of the nearest orca_plugins folder above this checkout; "" when there is none."""
    cur = ROOT
    while os.path.dirname(cur) != cur:
        if os.path.basename(cur) == "orca_plugins":
            return os.path.dirname(cur)
        cur = os.path.dirname(cur)
    return ""


def snapshot(parent):
    """Names directly in `parent` (sibling folders change on their own), and every file with its mtime under
    <parent>/u1control and <parent>/spooler."""
    if not parent:
        return {}
    seen = {e.name: 0 for e in os.scandir(parent)}
    for plugin in ("u1control", "spooler"):
        for dirpath, _, files in os.walk(os.path.join(parent, plugin)):
            for name in files:
                path = os.path.join(dirpath, name)
                seen[path] = os.stat(path, follow_symlinks=False).st_mtime_ns
    return seen


class CheckoutIsNotTheDataFolder(unittest.TestCase):
    def test_paths_inside_this_checkout_resolve_to_not_found(self):
        own = os.path.join(ROOT, "src", "u1control", "plugin.py")
        storage = os.path.join(ROOT, "orca_plugins", "plugin_data", "u1control")   # never made: a path only
        self.assertEqual(peers.data_root(own), "")
        self.assertEqual(peers.data_root(storage), "")
        self.assertEqual(spooler_bridge.data_dir(own), "")
        self.assertEqual(spooler_bridge.data_dir(storage), "")
        self.assertEqual(copies.other_copies(own), [])

    def test_real_layouts_resolve_as_before(self):
        data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, data, True)
        plugins = os.path.join(data, "orca_plugins")
        paths = (os.path.join(plugins, "u1control_any.whl", "site", "u1control", "plugin.py"),
                 os.path.join(plugins, "_subscribed", "user", "key", "__whl_extracted__", "u1control", "plugin.py"),
                 os.path.join(plugins, "plugin_data", "u1control_any.whl"),
                 os.path.join(plugins, "plugin_data", "_subscribed", "user", "key"))
        for path in paths:
            self.assertEqual(peers.data_root(path), "")   # no system/: a checkout
            self.assertEqual(spooler_bridge.data_dir(path), "")
        os.makedirs(os.path.join(data, "system"))
        for path in paths:
            self.assertEqual(peers.data_root(path), data)
            self.assertEqual(spooler_bridge.data_dir(path), os.path.join(data, "spooler"))

    def run_from_checkout(self, storage):
        """Register the built plugin unpacked inside this checkout, OrcaSlicer's storage() answering `storage()`;
        returns its namespace once start_link was tried."""
        import build
        import pathlib
        os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
        package = tempfile.mkdtemp(prefix="guard-", dir=os.path.join(ROOT, "dist"))   # inside the checkout
        self.addCleanup(shutil.rmtree, package, True)
        with zipfile.ZipFile(build.build(out_dir=pathlib.Path(package))) as z:
            z.extractall(package)
        orca = fakes.install_orca()
        orca.host.plugin.storage = storage
        ns = fakes.load_wheel(package)
        ns["log"] = lambda *a: None
        reg = ns["mesh"]._registry()
        self.addCleanup(setattr, reg, "entries", {})
        self.addCleanup(setattr, reg, "inbox", {})
        self.addCleanup(lambda: ns["leave_mesh"]())
        self.addCleanup(ns["stop_bridge"])
        self.addCleanup(ns["stop_link"])
        ns["U1Control"]().register_capabilities()
        self.assertEqual(ns["data_dir"](), "")
        self.assertEqual(ns["spooler_dir"](), "")
        self.assertEqual(ns["_package_storage"](), "")
        self.assertEqual(ns["_mesh"].root, "")
        self.assertIsNone(ns["start_link"]())
        self.assertEqual(ns["other_copies"](), [])
        return ns

    def test_the_plugin_run_from_this_checkout_writes_nothing_beside_it(self):
        parent = checkout_parent()
        if not parent:
            self.skipTest("this checkout is not inside a folder named orca_plugins")
        before = snapshot(parent)

        def no_storage():   # OrcaSlicer 2.5.3 at load: the package path is all there is
            raise RuntimeError("plugin.storage() must be called from a plugin callback")
        self.run_from_checkout(no_storage)
        inside = tempfile.mkdtemp(prefix="guard-storage-", dir=os.path.join(ROOT, "dist"))
        self.addCleanup(shutil.rmtree, inside, True)
        storage = os.path.join(inside, "orca_plugins", "plugin_data", "u1control")   # a storage path in the checkout
        os.makedirs(storage)
        self.run_from_checkout(lambda: storage)
        self.assertEqual(snapshot(parent), before)

    def test_a_folder_named_orca_plugins_without_system_is_left_alone(self):
        """The same, anywhere: X/orca_plugins/<checkout> with no X/system gets nothing written in X."""
        x = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, x, True)
        storage = os.path.join(x, "orca_plugins", "u1control", "plugin_data", "u1control")
        os.makedirs(storage)
        before = sorted(os.listdir(x))
        self.run_from_checkout(lambda: storage)
        self.assertEqual(sorted(os.listdir(x)), before)
        self.assertEqual(sorted(os.listdir(os.path.join(x, "orca_plugins"))), ["u1control"])

if __name__ == "__main__":
    unittest.main()
