"""Other installed copies of U1 Control.

OrcaSlicer (2.5.3 and 2.6) loads every folder in <data>/orca_plugins and <data>/orca_plugins/_subscribed/<user> as
its own plugin: a hand-installed wheel lives in a folder named after the file ("u1control_any.whl", or
"u1control_any (1).whl" for a second download), an Orca Cloud copy in a folder named by its cloud id. Two copies
register the same capabilities, and OrcaSlicer refuses the second one ("Capability collision for type Slice
pipeline and name 'U1 print setup'"). The copy that did load finds the others here, so it can say where they are.
Only reads OrcaSlicer's plugin folders (inside its data folder); never at import or while the plugin registers.
"""

import glob
import os
import zipfile

STATE = ".install_state.json"
PACKAGE = "u1control/__init__.py"   # plugin.py, as scripts/build.py packs it


def _install_root(here):
    cur = os.path.dirname(os.path.abspath(here))
    while not os.path.isfile(os.path.join(cur, STATE)):
        cur, below = os.path.dirname(cur), cur
        if cur == below:
            return ""
    return cur


def _is_u1control(folder):
    for wheel in glob.glob(os.path.join(glob.escape(folder), "*.whl")):
        try:
            with zipfile.ZipFile(wheel) as z:
                if PACKAGE in z.namelist():
                    return True
        except (OSError, zipfile.BadZipFile):
            continue
    return False


def other_copies(here):
    """Install folders of the other U1 Control copies, given a file of this one; [] when alone or unknown."""
    own = _install_root(here)
    base, found, _ = own.rpartition(os.sep + "orca_plugins" + os.sep)
    if not own or not found:
        return []
    plugins = base + os.sep + "orca_plugins"
    folders = glob.glob(os.path.join(glob.escape(plugins), "*", "")) + \
        glob.glob(os.path.join(glob.escape(plugins), "_subscribed", "*", "*", ""))
    own = os.path.realpath(own)
    return sorted(f.rstrip(os.sep) for f in folders if os.path.realpath(f) != own and _is_u1control(f))
