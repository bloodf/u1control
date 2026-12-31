"""Spoolman integration, one spool per U1 toolhead.

Transport: Moonraker's /server/spoolman/proxy when the printer has [spoolman] configured
(extended firmware's SpoolLink does this), otherwise Spoolman's REST API directly.

Binding toolhead -> spool:
  * extended firmware: print_task_config.filament_spool_id[] + SET_SPOOL_ID CHANNEL=n SPOOL_ID=id
    (SpoolLink then writes the filament info and switches the active spool on tool change).
  * stock firmware: the spool's `location` is set to "<printer> T<n>" so the binding lives in
    Spoolman and every client sees it; the plugin writes filament info with SET_PRINT_FILAMENT_CONFIG.
"""

import http.client
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request

import u1
from moonraker import PrinterError, _NO_PROXY, log_once, reach_kind
from i18n import tr

LOCATION_FMT = "%s T%d"
PRESET_FIELD = "orca_filament_preset"   # Spoolman extra field, spool then filament: an OrcaSlicer filament preset name
# Spool extra field shared with SpoolLink's pressure advance (paxx12 Extended Firmware PR #649) and multiACE: a JSON
# object {"<nozzle diameter>_<nozzle volume type>": PA}, e.g. {"0.4_standard": 0.032}. Same name and keys, on purpose.
PA_FIELD = "pressure_advance_matrix"


# Why a Spoolman call failed (SpoolmanError.code), in words; the usage ledger stores the code and the page says it in
# the language it shows. Spoolman's own text, its address and the system's reason go to the log.
SPOOLMAN_REASONS = {
    "wrong": "another service answers at Spoolman's address",
    "unknown": "Spoolman's address wasn't found on the network",
    "refused": "Spoolman refused the connection",
    "timeout": "Spoolman didn't answer in time",
    "rejected": "Spoolman turned the request down",
    "failed": "can't reach Spoolman",
}


class SpoolmanError(RuntimeError):
    code = None   # a SPOOLMAN_REASONS key when Spoolman itself couldn't be used


def _failed(code, detail):
    log_once("Spoolman: %s" % detail)
    err = SpoolmanError(tr(SPOOLMAN_REASONS[code]))
    err.code = code
    return err


class Spoolman:
    def __init__(self, url="", moonraker=None, timeout=5.0, opener=None):
        self.url = (url or "").strip().rstrip("/")
        if self.url and "://" not in self.url:
            self.url = "http://" + self.url
        if not self.url.lower().startswith(("http://", "https://")):
            self.url = ""   # file:// and the like: no Spoolman address
        try:
            parts = urllib.parse.urlsplit(self.url)
        except ValueError:   # a typo such as an unclosed "[": no Spoolman address, never an error up the status loop
            self.url, parts = "", urllib.parse.urlsplit("")
        self.shown = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()   # for the log: no password
        self.mr = moonraker
        self.timeout = timeout
        self._open = (opener or _NO_PROXY).open
        self.via_moonraker = False
        # What the printer said about its own Spoolman: True / False (a clear answer: spoolman_connected, or a 404
        # because Moonraker has no [spoolman]), None (no answer: offline, timeout, 5xx).
        self.printer_spoolman = None

    def connect(self):
        """Prefer the printer's own Spoolman link; fall back to the configured URL."""
        if self.mr is not None:
            remote = getattr(self.mr, "remote", False) is True   # Snapmaker Cloud: Moonraker's JSON-RPC, no HTTP
            try:
                status = (self.mr.ws_call("server.spoolman.status", timeout=5) if remote
                          else self.mr.request("GET", "/server/spoolman/status", timeout=3)) or {}
                status = status if isinstance(status, dict) else {}
                self.printer_spoolman = bool(status.get("spoolman_connected"))
                if self.printer_spoolman and not remote:   # its proxy is HTTP: through the cloud, the URL below
                    self.via_moonraker = True
                    return {"via": "moonraker", "active_spool": status.get("spool_id")}
            except PrinterError as e:
                if e.status == 404:
                    self.printer_spoolman = False
        if not self.url:
            raise SpoolmanError(tr("Spoolman not configured: set its URL in u1control settings"))
        self.via_moonraker = False
        self.call("GET", "/v1/health")
        return {"via": "direct", "active_spool": None}

    def call(self, method, path, query=None, body=None):
        if self.via_moonraker:
            result = self.mr.request("POST", "/server/spoolman/proxy", json_body={
                "use_v2_response": True, "request_method": method, "path": path,
                "query": urllib.parse.urlencode(query or {}), "body": body})
            if isinstance(result, dict) and result.get("error"):
                err = result["error"]
                raise _failed("rejected", err.get("message", err) if isinstance(err, dict) else err)
            return result.get("response") if isinstance(result, dict) else result
        url = self.url + "/api" + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self._open(req, timeout=self.timeout) as resp:
                raw = resp.read(32 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            raise _failed("rejected", "%s said HTTP %d" % (self.shown, e.code))
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise _failed(reach_kind(e), "can't reach %s (%s)" % (self.shown, getattr(e, "reason", e)))
        try:
            return json.loads(raw.decode("utf-8")) if raw else None
        except ValueError as e:   # a proxy's login page, or not Spoolman at that address
            raise _failed("wrong", "%s didn't answer like Spoolman (%s)" % (self.shown, e)) from e

    # ------------------------------------------------------------------ api

    def spools(self):
        return self.call("GET", "/v1/spool", {"allow_archived": "false", "sort": "last_used:desc"}) or []

    def spool(self, spool_id):
        return self.call("GET", "/v1/spool/%d" % int(spool_id)) or {}

    def set_location(self, spool_id, location):
        return self.call("PATCH", "/v1/spool/%d" % int(spool_id), body={"location": location[:64]})

    def use_weight(self, spool_id, grams):
        return self.call("PUT", "/v1/spool/%d/use" % int(spool_id), body={"use_weight": round(float(grams), 2)})

    def save_pa(self, spool_id, key, value, *, before_write=None):
        """Merge {key: value} into the spool's PA_FIELD, creating the text field first when Spoolman lacks it
        (a PATCH with an unknown extra key is refused). before_write may raise before each mutation.
        Returns the spool's new matrix."""
        if isinstance(spool_id, str) and spool_id.isdecimal():
            spool_id = int(spool_id)
        if type(spool_id) is not int or spool_id <= 0 or not _pa_entry(key, value):
            raise SpoolmanError(tr("invalid inputs for %s") % PA_FIELD)

        fields = self.call("GET", "/v1/field/spool")
        if not isinstance(fields, list) or any(
                not isinstance(f, dict) or not isinstance(f.get("key"), str) or not f["key"].strip() for f in fields):
            raise SpoolmanError(tr("unreadable (%s)") % "/v1/field/spool")
        # Accept a legacy key-only entry, but never duplicate or incompatible definitions.
        pa_types = [f.get("field_type", "text") for f in fields if f["key"] == PA_FIELD]
        if pa_types and pa_types != ["text"]:
            raise SpoolmanError(tr("unreadable (%s)") % PA_FIELD)

        path = "/v1/spool/%d" % spool_id

        def read_extra():
            spool = self.call("GET", path)
            if (not isinstance(spool, dict) or type(spool.get("id")) is not int or spool["id"] != spool_id
                    or spool.get("archived") or not isinstance(spool.get("extra"), dict)):
                raise SpoolmanError(tr("unreadable (%s)") % path)
            return spool["extra"].copy()

        extra = read_extra()
        creating = not pa_types
        if creating:
            if PA_FIELD in extra:
                raise SpoolmanError(tr("unreadable (%s)") % PA_FIELD)
            if before_write is not None:
                before_write()
            self.call("POST", "/v1/field/spool/" + PA_FIELD, body={"name": "Pressure Advance Matrix", "field_type": "text"})
            # Stop if cancelled during POST. The check before PATCH also covers the new read.
            if before_write is not None:
                before_write()
            # PATCH can replace all extras. Re-read edits made during registration, including deletions.
            extra = read_extra()

        # Never write back a filtered matrix or overwrite a value just saved for this nozzle.
        current = _pa_object(extra.get(PA_FIELD, {}), for_edit=True)
        if (current is None or not all(_pa_entry(k, v) for k, v in current.items())
                or (creating and key in current)):
            raise SpoolmanError(tr("unreadable (%s)") % PA_FIELD)
        matrix = {**current, key: round(float(value), 6)}
        extra[PA_FIELD] = json.dumps(json.dumps(matrix))
        if before_write is not None:
            before_write()
        self.call("PATCH", path, body={"extra": extra})
        return matrix


# ---------------------------------------------------------------------- matching

def _weight(v):
    """A positive weight in grams, or None (Spoolman leaves these empty when unknown)."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def preset_link(obj):
    """The PRESET_FIELD extra value of a Spoolman spool or filament, or "". Spoolman keeps extras JSON-encoded
    ('"My PETG"'); a value that isn't JSON is taken as it is."""
    extra = (obj or {}).get("extra")
    raw = extra.get(PRESET_FIELD) if isinstance(extra, dict) else None
    if not isinstance(raw, str):
        return ""
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    return value.strip() if isinstance(value, str) else ""   # null, true, numbers, lists, objects: no name


def _pa_object(raw, *, for_edit=False):
    """Decode a bare object, JSON or a Spoolman JSON-encoded text field. None means unreadable."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):   # json.loads would silently keep only the last value
            raise ValueError
        return obj

    try:
        for _ in range(2):
            if isinstance(raw, str):
                raw = json.loads(raw, object_pairs_hook=unique if for_edit else None)
    except (ValueError, RecursionError):
        return None
    return raw if isinstance(raw, dict) else None


def _pa_entry(key, value):
    try:
        return isinstance(key, str) and bool(key.strip()) and type(value) in (int, float) and math.isfinite(value)
    except OverflowError:   # an integer too large for a float
        return False


def pa_matrix(spool):
    """The readable entries for display as {key: float}, even if the whole matrix cannot be saved."""
    extra = spool.get("extra") if isinstance(spool, dict) else None
    raw = _pa_object(extra.get(PA_FIELD)) if isinstance(extra, dict) else None
    return {k: float(v) for k, v in (raw or {}).items() if _pa_entry(k, v)}


def _vendor_name(vendor):
    """Spoolman's vendor object's name; a vendor given as plain text is its name."""
    name = vendor.get("name") if isinstance(vendor, dict) else vendor
    return name.strip() if isinstance(name, str) else ""


def valid_spool_id(sid):
    """Only positive JSON integers identify spools. True and 1.0 compare equal to 1 in Python."""
    return type(sid) is int and sid > 0


def unique_active_spools(spools, *, strict=False):
    """Map ID to the sole active row, in input order. Works on raw Spoolman rows and saved views."""
    unique, duplicates = {}, set()
    for spool in spools:
        if not isinstance(spool, dict) or spool.get("archived") or not valid_spool_id(spool.get("id")):
            continue
        sid = spool["id"]
        if sid in unique:
            if strict:
                raise SpoolmanError(tr("unreadable (%s)") % "/v1/spool")
            del unique[sid]
            duplicates.add(sid)
        elif sid not in duplicates:
            unique[sid] = spool
    return unique


def inventory(spools, printer_name, others=()):
    """The same views and location links for the page and the independent printer agent."""
    rows = [s for s in spools if isinstance(s, dict) and not s.get("archived") and valid_spool_id(s.get("id"))]
    by_id = unique_active_spools(rows)
    ambiguous = {s["id"] for s in rows if s["id"] not in by_id}
    if ambiguous:
        # Rank before filtering. An unresolved winner must not promote a tied or weaker spare.
        rows.sort(key=lambda s: s["id"] in by_id)
    located = bindings_from_locations(rows, printer_name, others)
    bindings = {head: sid for head, sid in located.items() if sid in by_id}
    return [spool_view(s) for s in by_id.values()], bindings, ambiguous


def coaxial_colours(filament):
    """Every colour of one coaxial multi-colour filament as a stock U1 head can hold them (#313), or []: 2 to 5 valid
    six-digit colours in multi_color_hexes, multi_color_direction "coaxial", and color_hex empty or the first of
    them. Anything else (longitudinal, no direction, a bad entry) keeps the single-colour write."""
    raw = filament.get("multi_color_hexes")
    if not isinstance(raw, str) or filament.get("multi_color_direction") != "coaxial":
        return []
    parts = [p.strip() for p in raw.split(",")]
    if not all(re.fullmatch(r"#?[0-9A-Fa-f]{6}", p) for p in parts):
        return []
    colours = u1.stock_colours(["#" + p.lstrip("#").upper() for p in parts])
    main = filament.get("color_hex")
    if not colours or (main not in (None, "") and u1.norm_colour(main) != colours[0]):
        return []
    return colours


def spool_view(spool):
    """Flatten a Spoolman spool for the UI and for matching."""
    f = spool.get("filament") if isinstance(spool.get("filament"), dict) else {}
    colours = f.get("multi_color_hexes")
    colours = [u1.norm_colour(c) for c in colours.split(",")] if isinstance(colours, str) else []
    return {
        "id": spool.get("id"),
        "filament_id": f.get("id"),
        "name": f.get("name") or "",
        "vendor": _vendor_name(f.get("vendor")) or "Generic",
        "material": f.get("material") or "",
        "colour": u1.norm_colour(f.get("color_hex")) or (colours[0] if colours else None),
        "colours": [c for c in colours if c],
        "multi": coaxial_colours(f),   # what a stock head's write may hold (filament_command_for); [] = one colour
        "remaining": spool.get("remaining_weight"),
        "initial": _weight(spool.get("initial_weight")) or _weight(f.get("weight")),
        "location": spool.get("location") or "",
        "last_used": spool.get("last_used") or "",
        "archived": bool(spool.get("archived")),
        "extruder_temp": f.get("settings_extruder_temp"),
        "bed_temp": f.get("settings_bed_temp"),
        "orca_preset": preset_link(spool) or preset_link(f),
        "pa": pa_matrix(spool),
    }


def match_score(head, spool):
    """Lower is better; None = incompatible material."""
    if not head.get("type") or not spool.get("material"):
        return None
    if u1.material_family(head["type"]) != u1.material_family(spool["material"]):
        return None
    score = u1.delta_e(head.get("colour"), spool.get("colour"))
    if head["type"].upper() != spool["material"].upper():
        score += OTHER_SPELLING
    if head.get("vendor") and head["vendor"].lower() != spool["vendor"].lower():
        score += OTHER_VENDOR
    return score


# The redmean offsets (+50, +25) on the delta_e scale: scaled by DELTA_E_NEAR / 120 (ui-foundation 5.22 notes)
OTHER_SPELLING = 50 * u1.DELTA_E_NEAR / 120   # 6.25
OTHER_VENDOR = 25 * u1.DELTA_E_NEAR / 120     # 3.125


def best_spool(head, spools, exclude=(), max_score=u1.DELTA_E_NEAR, others=()):
    """Closest compatible spool for a toolhead, or None when nothing is close enough. others: the Spoolman location
    prefixes of the other known printers; a spool located on one of their slots is theirs, never picked."""
    ranked = sorted((s for s in ((match_score(head, sp), sp) for sp in spools
                                 if sp["id"] not in exclude and not on_other_printer(sp.get("location"), others))
                     if s[0] is not None), key=lambda x: x[0])
    return ranked[0][1] if ranked and ranked[0][0] <= max_score else None


def _location_key(text):
    return " ".join(str(text or "").split()).lower()


def relabel(client, old, new):
    """A renamed printer keeps its links: spools at "<old> T<n>" move to "<new> T<n>". Returns how many moved."""
    moved = 0
    for sp in unique_active_spools(client.spools(), strict=True).values():
        m = re.fullmatch(r"(.*\S)\s+[tT](\d+)", " ".join(str(sp.get("location") or "").split()))
        if m and _location_key(m.group(1)) == _location_key(old):
            client.set_location(sp["id"], "%s T%s" % (new, m.group(2)))
            moved += 1
    return moved


def cloud_moves(spools, heads, old, taken=(), patient=True):
    """{spool id: head index} of the spools a Snapmaker Cloud U1 holds that still sit at the shared "<old> T<n>": the
    U1's toolhead n is loaded with that material and a close colour (best_spool's limit). A head two such spools fit,
    an empty head, and a spool in `taken` (another printer's links) stay as they are: nothing is moved on a guess.
    None while a loaded head with a spool waiting there doesn't say its material and colour yet (ask again later);
    patient=False: such a head's spools stay too."""
    out = {}
    for t in range(u1.TOOLHEADS):
        head = heads[t] if t < len(heads) else {}
        slot = _location_key(LOCATION_FMT % (old, t + 1))
        waiting = [sp for sp in spools if not sp.get("archived") and _location_key(sp.get("location")) == slot]
        if not waiting or not head.get("loaded"):
            continue
        if not head.get("type") or not u1.norm_colour(head.get("colour")):
            if patient:
                return None
            continue
        fits = [sp["id"] for sp in waiting
                if match_score(head, sp) is not None and match_score(head, sp) <= u1.DELTA_E_NEAR]
        if len(fits) == 1 and fits[0] not in taken:
            out[fits[0]] = t
    return out


def on_other_printer(location, others):
    """The location is a toolhead slot ("<name> T<n>") of one of `others` (other printers' location prefixes)."""
    m = re.fullmatch(r"(.*\S)\s+t\d+", _location_key(location))
    return bool(m and others) and m.group(1) in {_location_key(o) for o in others}


PLAIN_NAMES = ("u1", "snapmaker u1")   # location prefixes any U1 may claim (location_score)


def location_score(location, printer_name, head, others=()):
    """How surely a Spoolman location binds toolhead index `head` (0-based) of this printer, the same
    rule Spooler uses: 2 for "<printer name> T<n>", 1 for any name ending in the word "U1" (the old
    "U1 T<n>" included) unless it is exactly one of `others` (the other known printers' prefixes), 0 for none.
    With other known printers only the plain model names ("U1", "Snapmaker U1") score 1: a removed or renamed
    printer's "<name> U1 T<n>" would otherwise bind on every printer left (U1-011)."""
    key, suffix = _location_key(location), " t%d" % (head + 1)
    if not key.endswith(suffix):
        return 0
    name = key[:-len(suffix)].strip()
    if name == _location_key(printer_name):
        return 2
    if name in {_location_key(o) for o in others}:
        return 0
    if others:
        return 1 if name in PLAIN_NAMES else 0
    return 1 if re.fullmatch(r"(?:.*\s)?u1", name) else 0


def bindings_from_locations(spools, printer_name, others=()):
    """{toolhead: spool_id} from spool locations like "Snapmaker U1 T2" (1-based in the UI). Matches
    Spooler (github.com/bloodf/spooler) so both plugins see the same spool on each head: archived
    spools never bind; this printer's exact name beats a name that only ends in "U1"; another known
    printer's name (others) never binds; between equals the spool used last wins."""
    out = {}
    for t in range(u1.TOOLHEADS):
        scored = [(location_score(sp.get("location"), printer_name, t, others), sp) for sp in spools
                  if not sp.get("archived")]
        best = max((score for score, _ in scored), default=0)
        found = [sp for score, sp in scored if score and score == best]
        if found:
            found.sort(key=lambda sp: str(sp.get("last_used") or ""), reverse=True)
            out[t] = found[0]["id"]
    return out


def head_changed(old, new):
    """The head's filament record changed. filament_exist alone (it can flicker) is no change (#313)."""
    keys = ("type", "colour", "vendor")
    return any((old or {}).get(k) != (new or {}).get(k) for k in keys)


def _written_colours(spool, force):
    """The colours a stock write gives the head: a coaxial spool's all of them, unless forced (#313)."""
    multi = None if force else u1.stock_colours(spool.get("multi"))
    return multi or [u1.norm_colour(spool.get("colour")) or "#FFFFFF"]


def filament_command_for(head_index, spool, extended, force=False):
    """Printer command that applies a spool to a toolhead. force=True (FORCE=1) overrides an official /
    RFID-tagged head: only for a manual bind the user confirmed, never for automatic follow. A stock, unforced
    write of one coaxial multi-colour spool carries every colour (#313); forced and Extended writes are unchanged."""
    if extended:
        return "SET_SPOOL_ID CHANNEL=%d SPOOL_ID=%d" % (int(head_index), int(spool["id"]))
    colours = _written_colours(spool, force)
    return u1.filament_config_command(head_index, spool["vendor"], spool["material"],
                                      spool["name"] or "Basic", spool["colour"] or "#FFFFFF", force=force,
                                      colours=colours if len(colours) > 1 else None)


def head_shows(head, spool, force=False):
    """The head's record already holds what filament_command_for would write on stock firmware: not official, same
    vendor, type, subtype and every colour, side by side. Writing it again would only reset its pressure advance."""
    if not isinstance(head, dict) or head.get("official") or not head.get("loaded") or head.get("gradient"):
        return False
    return (head.get("vendor") == u1._gcode_word(spool.get("vendor"))
            and head.get("type") == u1._gcode_word(spool.get("material")).upper()
            and head.get("sub_type") == u1._gcode_word(spool.get("name") or "Basic")
            and list(head.get("colours") or []) == _written_colours(spool, force))
