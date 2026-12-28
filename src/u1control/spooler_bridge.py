"""Interop with the Spooler plugin (github.com/bloodf/spooler), which turns Spoolman filaments into
OrcaSlicer filament presets in the local bundle "spooler". Free of the `orca` module.

preset meta: {"name", "bundle_id", "compatible_printers": [..], "colour": "#RRGGBB", "vendor"}
"""

import json
import os
import re

import peers
import u1

BUNDLE_ID = "spooler"
URL = "https://github.com/bloodf/spooler"
NAME_PREFIX = "_local/spooler/"
DATA_SUBDIR = "spooler"                  # <Orca data dir>/spooler/, the data dir being the parent of orca_plugins
SETTINGS_FILE = "spooler_settings.json"
PROFILES_FILE = "profiles.json"          # {"version": 1, "filaments": {"<filament id>": {"<printer label>": "<preset>"}},
                                         #  "spools": {"<spool id>": {...}}, "ids": {"<preset>": "<filament_id>"}};
                                         #  "spools" only with presets per spool
KEEP_SLOTS_FILE = "keep_slots.json"      # {"active": true, "printer": "<label>", "ts": <unix s>}, refreshed ~5 s
KEEP_SLOTS_FRESH = 30.0                  # seconds
PROFILES_VERSION = 1
COLOUR_CAP = u1.DELTA_E_NEAR   # delta_e beyond which "nearest colour" is no longer the same spool (was redmean 120)


def detect(bundle_ids, filament_presets_meta, settings_file_exists=False):
    count = sum(1 for m in filament_presets_meta or () if m.get("bundle_id") == BUNDLE_ID)
    installed = BUNDLE_ID in (bundle_ids or ()) or count > 0 or bool(settings_file_exists)
    return {"installed": installed, "presets": count}


def data_dir(storage_path):
    """Spooler's data folder from this plugin's storage path ("" when OrcaSlicer's data folder is not above it)."""
    root = peers.data_root(storage_path)
    return os.path.join(root, DATA_SUBDIR) if root else ""


def read_json(folder, name):
    """Parsed JSON object from folder/name; None when missing, unreadable or not an object."""
    if not folder:
        return None
    try:
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def keep_slots_active(marker, now, printer_labels=()):
    """Spooler's "Keep Slots Synced" is running for this printer: "active" is true, "ts" was refreshed within
    KEEP_SLOTS_FRESH seconds, and its "printer" label matches one of printer_labels. Spooler's label is the
    printer model, or "<model> <nozzle>" when two presets share a model.
    A fresh marker without a usable "printer" label (or nothing to compare it with) also counts as a match:
    the printer it is for is unknown, so u1control pauses its automatic sync rather than risk two automations
    writing the same project slots. Manual sync is never paused. A marker of the wrong shape counts as
    inactive."""
    if not isinstance(marker, dict) or marker.get("active") is not True:
        return False
    ts = marker.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or abs(now - ts) >= KEEP_SLOTS_FRESH:
        return False
    printer = marker.get("printer")
    label = printer.strip().lower() if isinstance(printer, str) else ""
    wanted = [str(p).strip().lower() for p in printer_labels if p]
    return not label or not wanted or any(label == w or label.startswith(w + " ") or w.startswith(label + " ")
                                          for w in wanted)


def profiles_problem(profiles):
    """Why a profiles.json can't be used ("" when it can, or when there is none): callers then fall back
    to colour matching."""
    if profiles is None:
        return ""
    if profiles.get("version") != PROFILES_VERSION or isinstance(profiles.get("version"), bool):
        return "unsupported version %r" % (profiles.get("version"),)
    if not isinstance(profiles.get("filaments"), dict):
        return "\"filaments\" is not an object"
    return ""


def profile_lookup(profiles, filament_id, printer_label, spool_id=None):
    """Preset name Spooler published for a Spoolman spool (its own preset, made when Spooler has presets per
    spool) or else its filament, on the printer with this label; None when there is none (also for a file of
    another version or shape)."""
    names = profile_candidates(profiles, filament_id, printer_label, spool_id)
    return names[0] if names else None


def profile_candidates(profiles, filament_id, printer_label, spool_id=None):
    """Every preset name Spooler published for the spool, best first: the spool's own before its filament's, and
    under each the exact printer label before "<label> <nozzle>" labels (Spooler adds the nozzle when two printer
    presets share a model, so a model can have one per nozzle size). [] when there is none."""
    if not isinstance(profiles, dict) or profiles_problem(profiles):
        return []
    spools = profiles.get("spools") if isinstance(profiles.get("spools"), dict) else {}
    out = []
    for table, key in ((spools, spool_id), (profiles["filaments"], filament_id)):
        if key is not None:
            out += [n for n in _label_matches(table.get(str(key)), printer_label) if n not in out]
    return out


def _label_matches(entry, printer_label):
    if not isinstance(entry, dict) or not entry:
        return []
    label = str(printer_label or "").casefold()
    names = [(str(k).casefold(), v) for k, v in entry.items() if isinstance(v, str) and v]
    exact = [name for key, name in names if key == label]
    longer = [name for key, name in names if label and key != label and key.startswith(label)]
    return exact + longer


def as_list(value):
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [p.strip().strip('"') for p in str(value or "").split(";") if p.strip()]


def spooler_presets(names_meta, printer_names=()):
    """Spooler presets usable with the current printer (any when it, or the preset's list, is unknown)."""
    wanted = {n for n in printer_names if n}
    out = []
    for m in names_meta or ():
        if m.get("bundle_id") != BUNDLE_ID:
            continue
        compatible = as_list(m.get("compatible_printers"))
        if not compatible or not wanted or wanted & set(compatible):
            out.append(m)
    return out


def _norm(text):
    return re.sub(r"[^a-z0-9+]", "", str(text or "").lower())


def _has_words(name, material):
    """Whether whole words of the preset name spell material (normalised): PET is not in "PETG", PLA-CF is in
    "PLA-CF" and "PLA CF"."""
    words = [_norm(w) for w in _bare(name).split()]
    return any("".join(words[i:j]) == material for i in range(len(words)) for j in range(i + 1, len(words) + 1))


def _bare(name):
    return name[len(NAME_PREFIX):] if name.startswith(NAME_PREFIX) else name


def shown_name(name):
    """How the page shows a preset: Spooler's as "Spooler/<preset>", any other as it is."""
    return "Spooler/" + _bare(name) if name.startswith(NAME_PREFIX) else name


def shown_names(names):
    """{name: shown} for presets listed together; one whose shown name is another's real name keeps its own."""
    names = set(names)
    return {n: n if shown_name(n) in names - {n} else shown_name(n) for n in names}


def preset_for_spool(presets, spool, profiles=None, printer_label=""):
    """Name of the Spooler preset for a bound spool: the first of Spooler's published profiles.json entries that is
    among presets (those usable with the printer: one per nozzle size can share the printer label), else the
    nearest colour of the same vendor + material."""
    by_bare = {_bare(p["name"]).casefold(): p["name"] for p in presets}
    for published in profile_candidates(profiles, spool.get("filament_id"), printer_label, spool.get("id")):
        if _bare(published).casefold() in by_bare:   # the first one usable with this printer (#296)
            return by_bare[_bare(published).casefold()]
    vendor, material = _norm(spool.get("vendor")), _norm(spool.get("material"))
    near = []
    for p in presets:
        bare = _norm(_bare(p["name"]))
        same_vendor = _norm(p.get("vendor")) == vendor if p.get("vendor") else vendor in bare
        if material and _has_words(p["name"], material) and vendor and same_vendor:
            near.append((u1.delta_e(spool.get("colour"), p.get("colour")), len(p["name"]), p["name"]))
    near.sort()
    return near[0][2] if near and near[0][0] <= COLOUR_CAP else None


def tray_filament_id(spool, presets, profiles=None, printer_label=""):
    """The filament_id a printer agent reports for a tray holding this Spoolman spool (tray_info_idx), or "".
    OrcaSlicer's sync from AMS (PresetBundle::sync_ams_list) loads the compatible base preset carrying that
    id; Spooler's presets are standalone ones with ids of their own, which only profiles.json "ids" tells
    (OrcaSlicer's plugin API doesn't show a preset's filament_id). presets: Spooler's preset meta
    {"name", "bundle_id", "colour", "vendor"} usable with this printer. "" leaves it to the Generic id."""
    if not spool or not isinstance(profiles, dict) or not isinstance(profiles.get("ids"), dict):
        return ""
    name = preset_for_spool(presets, spool, profiles, printer_label)
    ids = {_bare(str(k)).casefold(): v for k, v in profiles["ids"].items() if isinstance(v, str)}
    return ids.get(_bare(name).casefold(), "") if name else ""
