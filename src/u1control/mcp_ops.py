"""U1 Control's operations for OrcaSlicer's built-in MCP server (OrcaSlicer 2.6+, orca.register_operation): an AI
assistant the person connected to OrcaSlicer reads the saved U1s and, where the person allowed it, controls them.
Free of the `orca` module: plugin.py hands in the printers, the settings store and where to report each call.

Gates. Each saved U1 has an AI-control level in Settings > AI assistants (settings "ai_control"), read on every call:
"off" (the default) answers the read operations only; "pause" adds pause and cancel; "full" adds everything else.
Heating only on an idle U1; G-code only from ALLOWED_GCODE, one command a call. Operations reach only saved printers,
never an address from the arguments. Replies never hold an API key. Every call is logged and listed on the page.

What the gates can't stop (docs/mcp.md): OrcaSlicer's MCP can also press OrcaSlicer's buttons, answer its dialogs and
drive this plugin's page, so whoever reaches OrcaSlicer's MCP can change this setting the way a person would."""

import base64
import collections
import math
import os
import re
import sys
import threading
import time

import agent
import multiace_preflight
import settings
import u1
from files import FilesMixin, _local_name, _new_file, download_folder
from moonraker import Moonraker, PrinterError
from service import EXT_CAMERA, NO_CACHE, STOCK_CAMERA

LEVELS = ("off", "pause", "full")
ACTIVITY_MAX = 30
TIMEOUT = 10.0
UPLOAD_TIMEOUT = 600
FILES_LIMIT = 200
GCODE_EXTS = (".gcode", ".gco", ".g")
# Commands that only read or say something: none moves, heats, feeds or changes a setting.
ALLOWED_GCODE = ("M105", "M114", "M115", "M117", "M118", "M119", "M503", "GET_POSITION", "QUERY_ENDSTOPS",
                 "QUERY_FILAMENT_SENSOR", "HELP", "STATUS", "RESPOND")
PRINTER = {"type": "string", "description": "A saved U1's name or address, as `printers` lists them; default: the one in use"}


class Refused(Exception):
    """A call the gates refuse; the message tells the assistant what a person has to do."""


def _schema(**props):
    return {"type": "object", "properties": {"printer": PRINTER, **props}, "additionalProperties": False}


class _Files(FilesMixin):
    def __init__(self, client):
        self.client = client

    def _client(self):
        return self.client


class Ops:
    """printers() -> [{"name", "host", "api_key", "in_use"}]: the U1s U1 Control knows. config() -> the settings.
    upload_roots() -> folders `upload` may read from. mapping(view, host) -> each loaded toolhead's filament preset.
    notify(message): to the page. log(text): the plugin log."""

    def __init__(self, printers, config, log, notify, upload_roots, mapping=None):
        self.printers, self.config, self.log, self.notify = printers, config, log, notify
        self.upload_roots, self.mapping = upload_roots, mapping
        self.activity = collections.deque(maxlen=ACTIVITY_MAX)
        self.lock = threading.Lock()

    # gates and the record --------------------------------------------------

    def level(self, host):
        return level_of(self.config(), host)

    def _printer(self, args):
        wanted = str(args.get("printer") or "").strip()
        known = self.printers()
        if not known:
            raise Refused("No U1 is set up in U1 Control yet: a person adds one in U1 Control > Settings > Printers.")
        if not wanted:
            return next((p for p in known if p.get("in_use")), known[0])
        for p in known:
            if p["name"].casefold() == wanted.casefold() or settings.same_printer(p["host"], wanted):
                return p
        raise Refused("No saved U1 is called %r; `printers` lists them." % wanted)

    def _gate(self, printer, need):
        have = self.level(printer["host"])
        if LEVELS.index(have) < LEVELS.index(need):
            raise Refused("AI control of %s is %s; this needs %s. Only a person can change it, in U1 Control > "
                          "Settings > AI assistants." % (printer["name"], LABELS[have], LABELS[need]))

    def _record(self, op, printer, ok, note=""):
        entry = {"at": int(time.time()), "op": op, "printer": printer, "ok": ok}
        with self.lock:
            self.activity.appendleft(entry)
            items = list(self.activity)
        self.log("u1control: AI assistant (MCP) %s on %s: %s%s" % (op, printer or "-", "done" if ok else "refused",
                                                                 ": " + note if note else ""))
        try:
            self.notify({"type": "ai_activity", "items": items})
        except Exception as e:   # the page may be gone; the log has it
            self.log("u1control: AI activity not shown: %r" % e)

    def items(self):
        with self.lock:
            return list(self.activity)

    def call(self, op, need, fn, args):
        """Run fn(printer, args) for operation `op` behind its gate; every outcome is recorded."""
        args = args if isinstance(args, dict) else {}
        name = ""
        try:
            printer = self._printer(args)
            name = printer["name"]
            self._gate(printer, need)
            result = fn(printer, args)
        except Exception as e:
            self._record(op, name, False, str(e))
            raise
        self._record(op, name, True)
        return result

    # read --------------------------------------------------------------------

    @staticmethod
    def _client(printer):
        return Moonraker(printer["host"], printer["api_key"], timeout=TIMEOUT)

    def _view(self, printer):
        return u1.summarize(self._client(printer).query(u1.STATUS_OBJECTS))

    def op_printers(self, args):
        """No printer argument: every saved U1, each with its AI-control level."""
        try:
            out = [{"name": p["name"], "address": p["host"], "in_use": bool(p.get("in_use")),
                    "ai_control": self.level(p["host"])} for p in self.printers()]
        except Exception as e:
            self._record("printers", "", False, str(e))
            raise
        self._record("printers", "", True)
        return {"printers": out}

    def status(self, printer, args):
        v = self._view(printer)
        return {"printer": printer["name"], "state": v["state"], "busy": u1.machine_busy(v),
                "machine_state": v["machine_state"], "message": v["message"], "file": v["filename"],
                "progress": v["progress"], "layer": v["layer"], "total_layers": v["total_layers"],
                "print_seconds": v["print_duration"], "seconds_left": u1.time_left(v),
                "bed": v["bed"], "chamber": v["chamber"], "light": v["light"], "speed_factor": v["speed_factor"],
                "nozzles": [{"head": "T%d" % (i + 1), **{k: e[k] for k in ("temp", "target", "picked")}}
                            for i, e in enumerate(v["extruders"])]}

    def toolheads(self, printer, args):
        v = self._view(printer)
        return {"printer": printer["name"], "toolheads": [
            {"head": "T%d" % (h["index"] + 1), "loaded": h["loaded"], "type": h["type"], "sub_type": h["sub_type"],
             "vendor": h["vendor"], "colour": h["colour"], "rfid_tag": bool(h["official"]), "nozzle": h["nozzle"],
             "temp": v["extruders"][h["index"]]["temp"], "on_carriage": v["extruders"][h["index"]]["picked"]}
            for h in v["heads"]]}

    def filament_mapping(self, printer, args):
        if self.mapping is None:
            raise Refused("The filament mapping is not available in this OrcaSlicer.")
        rows = self.mapping(self._view(printer), printer["host"])
        return {"printer": printer["name"], "toolheads": [{"head": "T%d" % (r["head"] + 1), "preset": r.get("shown") or
                                                           r.get("name") or None} for r in rows]}

    def files(self, printer, args):
        path = "gcodes/" + str(args.get("folder") or "").strip("/") if args.get("folder") else "gcodes"
        limit = args.get("limit") if type(args.get("limit")) is int and 0 < args["limit"] <= FILES_LIMIT else 50
        listing = _Files(self._client(printer)).cmd_files(path)
        return {"printer": printer["name"], "folder": listing["path"], "folders": [d["name"] for d in listing["dirs"]],
                "files": [{"name": f["name"], "bytes": f["size"], "modified": f["modified"], "print_seconds": f["time"],
                           "filament_g": f["weight"]} for f in listing["files"][:limit]],
                "more": max(0, len(listing["files"]) - limit)}

    def camera_snapshot(self, printer, args):
        """The picture inline; kept in ~/Downloads/u1control only with save: true (U1-049: polling fills no folder)."""
        data = self._picture(self._client(printer))
        reply = {"printer": printer["name"], "bytes": len(data), "mime": "image/jpeg",
                 "base64": base64.b64encode(data).decode()}
        if args.get("save") is True:
            name = _local_name("%s %s.jpg" % (printer["name"].replace("/", "_"), time.strftime("%Y-%m-%d %H-%M-%S")))
            path, out = _new_file(download_folder(), name)
            with out:
                out.write(data)
            reply["path"] = path
        return reply

    @staticmethod
    def _picture(client):
        """One JPEG: the Extended Firmware's camera, else the stock one (started first: it only writes while asked)."""
        try:
            data, _ = client.raw("GET", EXT_CAMERA, headers=NO_CACHE, timeout=4)
            if data[:2] == b"\xff\xd8":
                return data
        except (PrinterError, OSError, ValueError):
            pass
        try:
            before, _ = client.raw("GET", STOCK_CAMERA, headers=NO_CACHE, timeout=4)
        except (PrinterError, OSError, ValueError):
            before = None
        client.ws_call("camera.start_monitor", {"domain": "lan", "interval": 0}, timeout=4)
        for _ in range(6):
            time.sleep(0.5)
            try:   # the U1 may answer 404 until the monitor wrote its first picture
                data, _ = client.raw("GET", STOCK_CAMERA, headers=NO_CACHE, timeout=4)
            except (PrinterError, OSError, ValueError):
                continue
            if data[:2] == b"\xff\xd8" and data != before:
                return data
        raise PrinterError("the camera returned no picture")

    # control -----------------------------------------------------------------

    def pause(self, printer, args):
        return self._done(printer, self._client(printer).pause())

    def cancel(self, printer, args):
        return self._done(printer, self._client(printer).cancel())

    def resume(self, printer, args):
        return self._done(printer, self._client(printer).resume())

    @staticmethod
    def _done(printer, _):
        return {"printer": printer["name"], "done": True}

    def _idle(self, printer, client):
        v = u1.summarize(client.query(u1.STATUS_OBJECTS))
        if u1.machine_busy(v):
            raise Refused("%s is busy (%s); this waits until it is idle." % (printer["name"],
                                                                             (v["machine_state"] or v["state"]).lower()))
        return v

    def set_temperature(self, printer, args):
        heater = str(args.get("heater") or "")
        target = args.get("target")
        if type(target) not in (int, float) or not 0 <= target < math.inf:
            raise ValueError("target is a temperature in °C (0 turns the heater off)")
        if heater == "bed":
            line = "M140 S%d" % min(int(target), u1.BED_MAX)
        elif re.fullmatch(r"T[1-4]", heater):
            line = "M104 T%d S%d" % (int(heater[1]) - 1, min(int(target), u1.HOTEND_MAX))
        else:
            raise ValueError("heater is bed, T1, T2, T3 or T4")
        client = self._client(printer)
        self._idle(printer, client)
        client.gcode(line, timeout=30)
        return {"printer": printer["name"], "sent": line}

    def light(self, printer, args):
        on = args.get("on")
        if not isinstance(on, bool):
            raise ValueError("on is true or false")
        self._client(printer).gcode("SET_LED LED=cavity_led WHITE=%d SYNC=0" % on, timeout=30)
        return {"printer": printer["name"], "light": on}

    def gcode(self, printer, args):
        line = str(args.get("command") or "").strip()
        word = line.split(None, 1)[0].upper() if line else ""
        if "\n" in line or "\r" in line or word not in ALLOWED_GCODE:
            raise Refused("Only these commands, one a call: %s." % ", ".join(ALLOWED_GCODE))
        self._client(printer).gcode(line, timeout=30)
        return {"printer": printer["name"], "sent": line}

    def upload(self, printer, args):
        path = os.path.realpath(str(args.get("path") or ""))
        roots = [os.path.realpath(r) for r in self.upload_roots()]
        fold = str.casefold if sys.platform in ("darwin", "win32") else str   # case-insensitive file systems there
        if not path.lower().endswith(GCODE_EXTS) \
                or not any(fold(path).startswith(fold(r.rstrip(os.sep) + os.sep)) for r in roots):
            raise Refused("upload sends a .gcode file from %s." % " or ".join(roots))
        if not os.path.isfile(path):
            raise ValueError("no such file: %s" % path)
        client = Moonraker(printer["host"], printer["api_key"], timeout=TIMEOUT)
        name = agent.upload_name(args.get("name") or os.path.basename(path), path)
        try:
            agent.refuse_running_name(u1.summarize(client.query(u1.STATUS_OBJECTS)), name)
        except agent.JobError as e:
            raise Refused(str(e)) from None
        client.upload(path, name, timeout=UPLOAD_TIMEOUT)
        return {"printer": printer["name"], "file": name}

    def print_start(self, printer, args):
        file = str(args.get("file") or "").strip().lstrip("/")
        if file.startswith("gcodes/"):
            file = file[len("gcodes/"):]
        if not file or ".." in file.split("/") or not file.lower().endswith(GCODE_EXTS):
            raise ValueError("file is a .gcode file on the U1, as `files` lists it")
        multiace_preflight.refuse_staged_reprint(file)
        client = self._client(printer)
        v = self._idle(printer, client)
        if u1.map_left_over(v):   # a map sent for a print that never started: never run a file on it unasked
            raise Refused(u1.MAP_LEFT_OVER if u1.multiace(v) else u1.MAP_NOT_CONFIRMED % u1.map_text(v))
        client.print_start(file)
        return {"printer": printer["name"], "printing": file}


LABELS = {"off": "Off", "pause": "Pause and cancel", "full": "Full"}

# (name, level needed, description, extra schema properties, changes)
OPERATIONS = [
    ("status", "off", "A U1's state: printing or idle, the file, progress, time left, layer, and the bed, chamber "
     "and four nozzle temperatures.", {}, False),
    ("toolheads", "off", "A U1's four toolheads: the filament in each (type, vendor, colour), RFID tag, nozzle and "
     "temperature.", {}, False),
    ("filament_mapping", "off", "The OrcaSlicer filament preset U1 Control matches to each loaded toolhead.", {}, False),
    ("files", "off", "The G-code files on a U1, newest first.",
     {"folder": {"type": "string", "description": "A folder under gcodes; default: gcodes itself"},
      "limit": {"type": "integer", "minimum": 1, "maximum": FILES_LIMIT}}, False),
    # a look into the room: not "Off" (U1-049); still no change to the printer
    ("camera_snapshot", "pause", "Take a picture with a U1's camera; the reply holds the JPEG as base64. With save: "
     "true it is also kept in ~/Downloads/u1control and the reply names the file. Needs AI control Pause and cancel "
     "or Full.",
     {"save": {"type": "boolean"}}, False),
    ("pause", "pause", "Pause a U1's print. Needs AI control Pause and cancel or Full.", {}, True),
    ("cancel", "pause", "Cancel a U1's print. Needs AI control Pause and cancel or Full.", {}, True),
    ("resume", "full", "Resume a paused print. Needs AI control Full.", {}, True),
    ("upload", "full", "Send a .gcode file from this computer to a U1 without starting it. Needs AI control Full.",
     {"path": {"type": "string", "description": "The .gcode file: in ~/Downloads/u1control or OrcaSlicer's slicing "
                                                 "folder"},
      "name": {"type": "string", "description": "Its name on the U1; default: the file's"}}, True),
    ("print_start", "full", "Start printing a file already on an idle U1. Needs AI control Full.",
     {"file": {"type": "string", "description": "The file as `files` names it"}}, True),
    ("set_temperature", "full", "Set a heater's target on an idle U1 (0 turns it off). Needs AI control Full.",
     {"heater": {"type": "string", "enum": ["bed", "T1", "T2", "T3", "T4"]}, "target": {"type": "number", "minimum": 0}},
     True),
    ("light", "full", "Turn a U1's chamber light on or off. Needs AI control Full.", {"on": {"type": "boolean"}}, True),
    ("gcode", "full", "Send one read-only G-code command to a U1 (%s). Needs AI control Full." % ", ".join(ALLOWED_GCODE),
     {"command": {"type": "string"}}, True),
]
REQUIRED = {"upload": ["path"], "print_start": ["file"], "set_temperature": ["heater", "target"], "light": ["on"],
            "gcode": ["command"]}


def register(register_operation, ops, log=print):
    """Offer every operation; one OrcaSlicer refuses is logged and the rest still offered. Returns the names offered."""
    offered = []
    specs = [("printers", "The U1s saved in U1 Control, with the AI control each allows (Off, Pause and cancel, "
              "Full).", {"type": "object", "properties": {}, "additionalProperties": False}, ops.op_printers, False)]
    for name, need, text, props, changes in OPERATIONS:
        schema = _schema(**props)
        if name in REQUIRED:
            schema["required"] = REQUIRED[name]
        fn = getattr(ops, name)
        specs.append((name, text, schema, lambda args, n=name, l=need, f=fn: ops.call(n, l, f, args), changes))
    for name, text, schema, handler, changes in specs:
        try:
            register_operation(name, text, schema, handler, changes)
            offered.append(name)
        except Exception as e:
            log("u1control: MCP operation %s not offered (%r)" % (name, e))
    return offered


def level_of(cfg, host):
    """The AI-control level stored for the printer at host ("off" when none)."""
    return (cfg.get("ai_control") or {}).get(settings.printer_key(host), "off")
