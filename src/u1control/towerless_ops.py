"""Where the experimental prime tower features meet the plugin: Print Setup (the dry run it shows and the rewrite of the
job being sent) and the service's commands (swap times, strip test). The G-code work itself is in towerless.py, swapless.py
and striptest.py. With every setting off nothing here runs.
"""

import contextlib
import os
import re
import threading
import time

import cloudlink
import gcode
import striptest
import swapless
import towerless
import u1
from files import FILE_CHANGED, _safe_path
from i18n import tr
from moonraker import PrinterError

HINT, DIAGNOSTICS, SWAPLESS, INPART = ("tower_savings_hint", "towerless_diagnostics", "experimental_swapless",
                                       "experimental_inpart_prime")
TEMPLATE_LIMIT = 200 * 1024 * 1024   # bytes: a bigger file is no template for a strip test
NOT_CONFIRMED = "confirm the strip test's warning first; nothing was written"
DIAGNOSTICS_OFF = "turn on tower diagnostics in Settings first"
NO_FOLDER = "no storage folder"
STRIP_REFUSED = "strip test not created: %s"
NOT_RESET = "Swap times not reset: another OrcaSlicer window is saving them. Try again."
ALREADY = "this G-code was already changed by an experimental feature; slice it again. Nothing was sent"
ACE_NOW = "multiACE routes the filaments now, and an experimental feature changed this G-code for a U1 without it; slice it again"

REASONS = {   # towerless.Refused.reason -> what the page and the notices say
    "not_u1": "the G-code was not sliced for a Snapmaker U1",
    "by_object": "it is sliced by object; it needs the print sequence by layer",
    "tower_on": "it has a prime tower; slice it again with the prime tower off",
    "absolute_e": "it uses absolute extrusion; it needs relative extrusion",
    "tools": "it does not use toolheads the way this needs (strip test: a print with all 4)",
    "single_tool": "it prints with one toolhead only",
    "processed": "this file was already changed by this feature",
    "multiace": "it does not work together with multiACE",
    "mapping": "two filaments go to the same toolhead",
    "timelapse": "it does not work with the smooth time-lapse",
    "custom": "it has custom G-code, a pause or a manual change inside the print",
    "command": "it has a command this feature does not know",
    "z_move": "it has lines that change height while printing",
    "outside": "a move leaves the bed",
    "nozzle": "it needs 0.4 mm nozzles on every toolhead",
    "structure": "its layout is not one this feature knows",
    "verify": "the result did not pass the safety check",
}


def _print(message):
    print("u1control: " + message)


def reason(refused):
    return tr(REASONS.get(refused.reason, REASONS["structure"]))


# ------------------------------------------------------------------------------------------------- Print Setup

def wanted(options):
    return any(options.get(k) is True for k in (HINT, DIAGNOSTICS, SWAPLESS, INPART))


def material_kinds(filaments, heads, spools=None):
    """What oozes and what does not: {"filaments": {index: kind}, "heads": [kind]} from the sliced presets and the loaded
    spools (RFID or tray, and the linked Spoolman spool's name). An empty head says nothing."""
    spools = spools or {}
    return {"filaments": {str(f["index"]): towerless.material_kind(f.get("type"), f.get("name")) for f in filaments},
            "heads": [towerless.material_kind(h.get("type"), h.get("sub_type"), (spools.get(str(t)) or {}).get("name"))
                      if h.get("loaded") else "unknown" for t, h in enumerate(heads)]}


def seconds(svc, host, same_printer):
    """((tower seconds, measured), (swap seconds, measured)) for this printer."""
    target = getattr(svc, "target", None)
    if target is None or not same_printer(target.host, host):
        return (towerless.TOWER_S, False), (towerless.SWAP_S, False)
    return svc.swaps.tower_seconds(target.job_ident), svc.swaps.swap_seconds(target.job_ident)


def transform(lines, cfg, options, picked, mapping, swap_s=towerless.SWAP_S, version="0", multiace=False, log=_print):
    """The one way a file is changed, for the dry run Print Setup shows and for the print it sends: SwapLess first, the
    in-part prime on its result. Returns (lines, {feature: its report, or {"why": text}}) for the features picked.

    When SwapLess was picked and fails, the in-part prime does not run either: the lines come back as sliced, not as a
    mix nobody saw in the dry run. A bug in here never costs the user the print."""
    out, reports = lines, {}
    steps = (("swapless", SWAPLESS, lambda: swapless.rewrite(out, cfg, options, version, swap_s)),
             ("inpart", INPART, lambda: towerless.inpart_prime(out, cfg, options["inpart_prime_max_mm"], version, swap_s)))
    for key, setting, work in steps:
        if picked.get(key) is not True or options.get(setting) is not True:
            continue
        if "why" in reports.get("swapless", {}):
            reports[key] = reports["swapless"]
            continue
        try:
            if multiace:
                raise towerless.Refused("multiace")
            if len(set(mapping.values())) < len(mapping):
                raise towerless.Refused("mapping")
            out, reports[key] = work()
        except towerless.Refused as e:
            log("%s refused: %s" % (key, e))
            reports[key] = {"why": reason(e)}
        except Exception as e:
            log("%s failed: %r" % (key, e))
            reports[key] = {"why": tr(REASONS["structure"])}
    return out, reports


def preview(lines, cfg, options, times=((towerless.TOWER_S, False), (towerless.SWAP_S, False)), mapping=None, multiace=False,
            log=_print):
    """What Print Setup shows for this job; reads only. Keys exist for the features turned on in Settings. times: the
    printer's seconds(); mapping: the toolheads picked now."""
    (tower_s, tower_measured), (swap_s, _) = times
    out = {}
    if options.get(HINT) is True or options.get(DIAGNOSTICS) is True:
        try:
            found = towerless.analyze_prime_tower(lines, cfg, tower_s, tower_measured)
        except Exception as e:
            log("prime tower not read: %r" % e)
            found = None
        out["tower_box"] = found and found["tower_box"]
        if options.get(HINT) is True:
            out["savings"] = found

    def dry_run(source, key):
        return transform(source, cfg, options, {key: True}, mapping or {}, swap_s, multiace=multiace, log=log)
    merged, reports = dry_run(lines, "swapless")
    out.update(reports)
    out.update(dry_run(lines, "inpart")[1])
    if "inpart" in out and "swapless" in reports:
        if "why" in reports["swapless"] and "why" not in out["inpart"]:
            out["inpart_after"] = reports["swapless"]
        elif merged is not lines:
            out["inpart_after"] = dry_run(merged, "inpart")[1]["inpart"]
    return out


class DryRuns:
    """The previews of one print setup window. A printer's times are read once, so what is shown is what is sent, and a
    question already answered (another toolhead, the same printer) is not worked out again."""

    def __init__(self, lines, cfg, options, times, log=_print):
        self._job, self._times, self._log = (lines, cfg, options), times, log
        self._lock, self._seen, self._done = threading.Lock(), {}, {}

    def seconds(self, host):
        with self._lock:
            if host not in self._seen:
                self._seen[host] = self._times(host)
            return self._seen[host]

    def preview(self, host, mapping, multiace):
        times = self.seconds(host)
        key = (times, bool(multiace), len(set(mapping.values())) < len(mapping))
        with self._lock:         # a second question waits for the first one's answer, which is often its own
            if key not in self._done:
                self._done[key] = preview(*self._job, times, mapping, multiace, self._log)
            return self._done[key]


def chosen(answer, options):
    """The features ticked for this one print, only those Settings offers. Nothing is remembered for the next."""
    asked = answer.get("experimental")
    asked = asked if isinstance(asked, dict) else {}
    return {k: options.get(key) is True and asked.get(k) is True for k, key in (("swapless", SWAPLESS), ("inpart", INPART))}


def apply(lines, cfg, options, choice, mapping, version="0", log=_print):
    """(lines to send, [what the user must know]): transform() with this print's choice and the times its window showed.
    Whatever does not pass its own check is left out and said; the lines stay as they were."""
    choice = choice or {}
    if choice.get("multiace"):
        return lines, []
    lines, reports = transform(lines, cfg, options, choice.get("experimental") or {}, mapping,
                               choice.get("swap_s") or towerless.SWAP_S, version, log=log)
    names = {"swapless": "SwapLess", "inpart": tr("In-part prime")}
    for key, report in reports.items():
        log("%s: %s" % (names[key], report))
    return lines, [tr("%s was left out: %s") % (names[key], r["why"]) for key, r in reports.items() if "why" in r]


def rewritten(lines):
    """The G-code was already changed by one of these features."""
    return any(l.startswith((towerless.MARK, towerless.SWAPLESS_MARK)) for l in lines if l[:1] == ";")


HANDOFF = gcode.MARK + " handoff "     # in a changed file, for the one upload that follows the print setup that made it
HANDOFF_S = 600                        # seconds until an upload that never came is no longer expected


def hand_off(folder, bind=None):
    """[the line that lets a changed file be printed once] by the bridge or the printer agent, in any OrcaSlicer window:
    its number names a file in `folder` (the plugin's own), which take_handoff() removes. [] when it can't be written."""
    name = "handoff-" + os.urandom(16).hex()
    try:
        os.makedirs(folder, exist_ok=True)
        for old in os.listdir(folder):
            if old.startswith("handoff-") and time.time() - os.path.getmtime(os.path.join(folder, old)) > HANDOFF_S:
                with contextlib.suppress(OSError):      # another window was first
                    os.remove(os.path.join(folder, old))
        with open(os.path.join(folder, name), "x", encoding="ascii") as f:
            if bind:
                f.write(bind(HANDOFF + name))
    except OSError as e:
        _print("changed G-code not announced to the upload: %s" % e)
        return []
    return [HANDOFF + name]


def take_handoff(lines, folder, *, bound=False):
    """This changed G-code comes straight from its print setup. True once: the same file sent again is refused, whatever
    it says about a finished print setup."""
    line = next((l for l in reversed(lines[-50:]) if l.startswith(HANDOFF)), "")
    m = re.fullmatch(r"handoff-[0-9a-f]{32}", line[len(HANDOFF):].strip())
    if not m:
        return False
    path = os.path.join(folder, m[0])
    try:
        fresh = time.time() - os.path.getmtime(path) <= HANDOFF_S
        if bound:
            with open(path, encoding="ascii") as f:
                binding = f.read(65)
        os.remove(path)             # only one window's remove succeeds
    except OSError:
        return False
    return (binding if fresh else "") if bound else fresh


def rewritten_file(path):
    """rewritten() for a file on disk: the marks stand right before its first layer, so nothing behind that is read."""
    with open(path, "rb") as f:
        for raw in f:
            if raw[:1] == b";":
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if rewritten([line]):
                    return True
                if gcode.LAYER_RE.match(line):
                    return False
    return False


def refuse_multiace_now(changed, client):
    """refuse_multiace() on what the printer the file goes to says at this moment; an unchanged file asks nothing."""
    if changed:
        refuse_multiace(True, u1.summarize(client.query(u1.STATUS_OBJECTS)))


def refuse_multiace(changed, view):
    """A changed file is for a U1 whose toolheads hold one filament each: raises PrinterError when multiACE routes them
    now, whatever its preflight setting says."""
    if changed and u1.multiace(view):
        raise PrinterError(tr(ACE_NOW))


def remember_tower(svc, options, choice, printer, filename):
    """The sent file's tower, so the status samples of its print can tell a tower visit from the change itself.
    printer: usage.printer_ident of the U1 it went to."""
    if options.get(DIAGNOSTICS) is True and choice and "tower_box" in choice:
        svc.swaps.remember_box(printer, filename, choice["tower_box"])


# ----------------------------------------------------------------------------------------------- the service

class TowerlessMixin:
    """Needs the Service's lock, target, _client(), _snapshot() and _names()."""

    def _tl_setup(self, path):
        self.swaps = towerless.SwapStats(path, self.log)
        self._strip_locks = {}     # printer -> one strip test at a time: its free name is taken before the next one looks
        self.experimental = dict   # plugin: experimental() -> the effective settings

    def _tl_on(self):
        return self.experimental().get(DIAGNOSTICS) is True

    def _tl_observe(self, target, status, view, now):
        """One status answer the monitor read anyway: a tool change is timed from it, nothing is asked."""
        if not self._tl_on():
            self.swaps.stop_monitor()
            return
        tools = [i for i, e in enumerate(view.get("extruders") or []) if e.get("active")]
        head = status.get("toolhead") if isinstance(status, dict) else None
        self.swaps.feed(target.job_ident, now, str(view.get("state") or "").lower() == "printing", view.get("filename") or "",
                        tools[0] if len(tools) == 1 else None, (head or {}).get("position"))
        view["swap_times"] = {**self.swaps.summary(target.job_ident), "needed": towerless.MIN_SWAPS}

    def cmd_swap_times_reset(self):
        _, _, target = self._snapshot()
        if target is not None and not self.swaps.reset(target.job_ident):
            raise PrinterError(tr(NOT_RESET))
        return {"reset": True}

    def cmd_strip_test(self, path, mode="quick", confirmed=False, revision=None):
        """Build the strip test from a print that is on the U1 and store it there under a new name. It is never
        started: the user does that, on an empty bed, after the warning this needs confirmed. revision: the file as the
        Files list had it when it was picked."""
        if not self._tl_on():
            raise ValueError(tr(DIAGNOSTICS_OFF))
        if confirmed is not True:
            raise ValueError(tr(NOT_CONFIRMED))
        if mode not in tuple(striptest.MODES):
            raise ValueError(tr("unknown command"))
        path = _safe_path(path, ("gcodes",))
        client = self._client()
        if getattr(client, "remote", False) is True:       # the template is read from the U1's own web server
            raise PrinterError(tr(cloudlink.LAN_ONLY))
        if not isinstance(revision, str) or not revision:
            raise PrinterError(tr(FILE_CHANGED))
        with self.lock:
            turn = self._strip_locks.setdefault(self.target.job_ident, threading.Lock())

        def refuse_routed():
            """Asked now, of the printer selected now (_client() refuses another one): never what the tab saw last."""
            if u1.multiace(u1.summarize(self._client().query(u1.STATUS_OBJECTS))):
                raise PrinterError(tr(STRIP_REFUSED) % tr(REASONS["multiace"]))
        refuse_routed()
        folder = os.path.dirname(self.swaps.path or "")
        if not folder:
            raise PrinterError(tr(NO_FOLDER))
        work = os.path.join(folder, "strip-test-%s.gcode" % os.urandom(6).hex())
        self._check_file(path, revision)
        try:
            client.download_to(path, lambda: open(work, "wb"), limit=TEMPLATE_LIMIT)
            lines, newline = gcode.read(work)
            try:
                new, legend = striptest.build(lines, gcode.settings(lines), mode)
            except towerless.Refused as e:
                self.log("strip test refused: %s" % e)
                raise PrinterError(tr(STRIP_REFUSED) % reason(e)) from None
            gcode.write(work, new, newline)
            self._check_file(path, revision)        # still the file that was picked, not one saved over it meanwhile
            with turn:
                _, listing = self._file_listing("gcodes", extended=False)
                if any(not isinstance(listing.get(k), list) for k in ("files", "dirs")):
                    raise PrinterError(tr(FILE_CHANGED))       # no list, so no name is known to be free
                files, dirs = self._names("gcodes", listing)
                name = ""
                while not name or name in files or name in dirs:       # another window's name is random too
                    name = "U1 strip test %s %s.gcode" % (mode, os.urandom(4).hex())
                refuse_routed()
                client.upload(work, name)
        finally:
            with contextlib.suppress(OSError):
                os.remove(work)
        return {**legend, "filename": name}
