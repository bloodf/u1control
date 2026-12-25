"""Where the experimental prime tower features meet the plugin: Print Setup (the dry run it shows and the rewrite of the
job being sent) and the service's commands (swap times, strip test). The G-code work itself is in towerless.py, swapless.py
and striptest.py. With every setting off nothing here runs.
"""

import contextlib
import os

import gcode
import striptest
import swapless
import towerless
import u1
from files import _safe_path
from i18n import tr
from moonraker import PrinterError

HINT, DIAGNOSTICS, SWAPLESS, INPART = ("tower_savings_hint", "towerless_diagnostics", "experimental_swapless",
                                       "experimental_inpart_prime")
TEMPLATE_LIMIT = 200 * 1024 * 1024   # bytes: a bigger file is no template for a strip test
NOT_CONFIRMED = "confirm the strip test's warning first; nothing was written"
DIAGNOSTICS_OFF = "turn on tower diagnostics in Settings first"
NO_FOLDER = "no storage folder"
STRIP_REFUSED = "strip test not created: %s"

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


def _seconds(svc, host, same_printer):
    """((tower seconds, measured), (swap seconds, measured)) for this printer."""
    target = getattr(svc, "target", None)
    if target is None or not same_printer(target.host, host):
        return (towerless.TOWER_S, False), (towerless.SWAP_S, False)
    return svc.swaps.tower_seconds(target.job_ident), svc.swaps.swap_seconds(target.job_ident)


def _attempt(work, log, what):
    """One dry run: its report, or why the file does not qualify. A bug here never costs the user the print."""
    try:
        return work()
    except towerless.Refused as e:
        log("%s not offered: %s" % (what, e))
        return {"why": reason(e)}
    except Exception as e:
        log("%s failed: %r" % (what, e))
        return {"why": tr(REASONS["structure"])}


def preview(lines, cfg, options, svc=None, host="", same_printer=lambda a, b: a == b, multiace=False, log=_print):
    """What Print Setup shows for this job; reads only. Keys exist for the features turned on in Settings."""
    (tower_s, tower_measured), (swap_s, _) = _seconds(svc, host, same_printer)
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
    if multiace:
        blocked = {"why": tr(REASONS["multiace"])}
        out.update({k: blocked for k, key in (("swapless", SWAPLESS), ("inpart", INPART)) if options.get(key) is True})
        return out
    merged = lines
    if options.get(SWAPLESS) is True:
        def dry_run():
            nonlocal merged
            merged, report = swapless.rewrite(lines, cfg, options, swap_s=swap_s)
            return report
        out["swapless"] = _attempt(dry_run, log, "SwapLess")
    if options.get(INPART) is True:
        def prime(source):
            return lambda: towerless.inpart_prime(source, cfg, options["inpart_prime_max_mm"], swap_s=swap_s)[1]
        out["inpart"] = _attempt(prime(lines), log, "in-part prime")
        if merged is not lines:
            out["inpart_after"] = _attempt(prime(merged), log, "in-part prime")
    return out


def chosen(answer, options):
    """The features ticked for this one print, only those Settings offers. Nothing is remembered for the next."""
    asked = answer.get("experimental")
    asked = asked if isinstance(asked, dict) else {}
    return {k: options.get(key) is True and asked.get(k) is True for k, key in (("swapless", SWAPLESS), ("inpart", INPART))}


def apply(lines, cfg, options, choice, mapping, version="0", log=_print):
    """(lines to send, [what the user must know]). SwapLess first, the in-part prime on its result. Whatever does not
    pass its own check is left out and said; the lines stay as they were."""
    picked = (choice or {}).get("experimental") or {}
    notes = []
    if not any(picked.values()) or (choice or {}).get("multiace"):
        return lines, notes

    def step(what, work):
        nonlocal lines
        try:
            if len(set(mapping.values())) < len(mapping):
                raise towerless.Refused("mapping")
            lines, report = work()
            log("%s: %s" % (what, report))
        except towerless.Refused as e:
            log("%s refused: %s" % (what, e))
            notes.append(tr("%s was left out: %s") % (what, reason(e)))
        except Exception as e:
            log("%s failed: %r" % (what, e))
            notes.append(tr("%s was left out: %s") % (what, tr(REASONS["structure"])))

    if picked.get("swapless") and options.get(SWAPLESS) is True:
        step("SwapLess", lambda: swapless.rewrite(lines, cfg, options, version))
    if picked.get("inpart") and options.get(INPART) is True:
        step(tr("In-part prime"), lambda: towerless.inpart_prime(lines, cfg, options["inpart_prime_max_mm"], version))
    return lines, notes


def remember_tower(svc, options, choice, filename):
    """The sent file's tower, so the status samples of its print can tell a tower visit from the change itself."""
    if options.get(DIAGNOSTICS) is True and choice and "tower_box" in choice:
        svc.swaps.remember_box(filename, choice["tower_box"])


# ----------------------------------------------------------------------------------------------- the service

class TowerlessMixin:
    """Needs the Service's lock, target, last_view, _client(), _snapshot() and _names()."""

    def _tl_setup(self, path):
        self.swaps = towerless.SwapStats(path, self.log)
        self.experimental = dict   # plugin: experimental() -> the effective settings

    def _tl_on(self):
        return self.experimental().get(DIAGNOSTICS) is True

    def _tl_observe(self, target, status, view, now):
        """One status answer the monitor read anyway: a tool change is timed from it, nothing is asked."""
        if not self._tl_on():
            return
        tools = [i for i, e in enumerate(view.get("extruders") or []) if e.get("active")]
        head = status.get("toolhead") if isinstance(status, dict) else None
        self.swaps.feed(target.job_ident, now, str(view.get("state") or "").lower() == "printing", view.get("filename") or "",
                        tools[0] if len(tools) == 1 else None, (head or {}).get("position"))
        view["swap_times"] = {**self.swaps.summary(target.job_ident), "needed": towerless.MIN_SWAPS}

    def cmd_swap_times_reset(self):
        _, _, target = self._snapshot()
        if target is not None:
            self.swaps.reset(target.job_ident)
        return {"reset": True}

    def cmd_strip_test(self, path, mode="quick", confirmed=False):
        """Build the strip test from a print that is on the U1 and store it there under a new name. It is never
        started: the user does that, on an empty bed, after the warning this needs confirmed."""
        if not self._tl_on():
            raise ValueError(tr(DIAGNOSTICS_OFF))
        if confirmed is not True:
            raise ValueError(tr(NOT_CONFIRMED))
        path = _safe_path(path, ("gcodes",))
        client = self._client()
        with self.lock:
            view = self.last_view or {}
        if u1.multiace(view):
            raise PrinterError(tr(STRIP_REFUSED) % tr(REASONS["multiace"]))
        folder = os.path.dirname(self.swaps.path or "")
        if not folder:
            raise PrinterError(tr(NO_FOLDER))
        work = os.path.join(folder, "strip-test-%s.gcode" % os.urandom(6).hex())
        try:
            client.download_to(path, lambda: open(work, "wb"), limit=TEMPLATE_LIMIT)
            lines, newline = gcode.read(work)
            try:
                new, legend = striptest.build(lines, gcode.settings(lines), mode)
            except towerless.Refused as e:
                self.log("strip test refused: %s" % e)
                raise PrinterError(tr(STRIP_REFUSED) % reason(e)) from None
            gcode.write(work, new, newline)
            files, dirs = self._names("gcodes")
            n, name = 1, ""
            while not name or name in files or name in dirs:
                name = "U1 strip test %s%s.gcode" % (mode, " (%d)" % n if n > 1 else "")
                n += 1
            client.upload(work, name)
        finally:
            with contextlib.suppress(OSError):
                os.remove(work)
        return {**legend, "filename": name}
