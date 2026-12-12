"""The filament_id (and filament_type) a printer-agent tray reports for the preset a toolhead card shows, so
OrcaSlicer's "Synchronize AMS filament information" loads that preset, not a Generic one. Free of the `orca` module.

OrcaSlicer's sync (PresetBundle::sync_ams_list) loads the compatible preset that is its own base and carries the
tray's tray_info_idx as filament_id; the tray's type shown is the system preset's filament_type for that id
(MachineObject::setting_id_to_type), else tray_type. A user preset that inherits is not its own base: the sync
loads its parent, so the parent's id is the one to report. OrcaSlicer's plugin API doesn't show filament_id, so it
is read from the preset's file, following "inherits" to a file next to it as OrcaSlicer's profiles do."""

import json
import os

_INHERITS_DEPTH = 6   # system profiles nest a few levels (vendor @base, then the printer's variant)
_files = {}           # path -> (mtime, parsed JSON object or None)


def _read(path):
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return None
    cached = _files.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        doc = None
    doc = doc if isinstance(doc, dict) else None
    _files[path] = (mtime, doc)
    return doc


def _first(value):
    if isinstance(value, list):
        value = value[0] if value else ""
    return value.strip() if isinstance(value, str) else ""


def _from_file(path):
    """(filament_id, filament_type) from a preset file and the files it inherits from, nearest first."""
    fid = ftype = ""
    for _ in range(_INHERITS_DEPTH):
        doc = _read(path) if path else None
        if doc is None:
            break
        fid, ftype = fid or _first(doc.get("filament_id")), ftype or _first(doc.get("filament_type"))
        parent = _first(doc.get("inherits"))
        if (fid and ftype) or not parent:
            break
        if "/" in parent or "\\" in parent or ".." in parent or os.path.isabs(parent) or os.path.splitdrive(parent)[0]:
            break   # a name next to this file only: never a path out of the profile folder
        path = os.path.join(os.path.dirname(path), parent + ".json")
    return fid, ftype


def preset_filament(name, index):
    """(filament_id, filament_type) the sync needs to load preset `name`, ("", "") when unknown. index: {name:
    {"file", "inherits", "user"}} of the presets compatible with the selected printer (plugin.preset_index)."""
    entry = index.get(name) if name else None
    for _ in range(16):   # the sync loads the system preset a chain of user presets inherits from (a loop ends here)
        if not (entry and entry.get("user") and entry.get("inherits")):
            break
        entry = index.get(entry["inherits"])
    if not entry or not entry.get("file"):
        return "", ""
    return _from_file(entry["file"])
