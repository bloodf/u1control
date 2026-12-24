"""The page's commands for the bloodf Extended Firmware's Wave 7 additions (wave7.py reads and checks them), mixed into
service.Service. Every command first checks the printer lists the feature in GET /firmware-config/api/capabilities:
the stock firmware and paxx12's list none, so they are never asked, and a layer that lists a feature but answers 404
is said as "not supported", never as a fault. The status follows the active schedule, night mode and health alerts
on their own slower clocks (POLL_EVERY), again only where listed.
"""

import json
import time

import u1
import wave7
from i18n import tr
from moonraker import PrinterError

NOT_SUPPORTED = "not supported by this firmware"
POLL_EVERY = {"print_schedule": 15.0, "night_mode_schedule": 30.0, "u1_health": 120.0}   # s between reads in the status
GONE_FOR = 600.0   # s a listed endpoint that answered 404 is left alone before it is tried again
RFID_TIMEOUT = 40   # s: a peek waits for the reader (PEEK_TIMEOUT), a write for the tag check (START_WAIT)


class Wave7Mixin:
    """Needs the Service's lock, capabilities, gcode_cmds, _client(), _gcode() and _print_state()."""

    # ---- plumbing

    def _w7_state(self):
        if not hasattr(self, "_w7"):
            self._w7, self._w7_at, self._w7_gone = {}, {}, {}
        return self._w7

    def _w7_reset(self):
        """A new printer, or a new connect: nothing of the last one's Wave 7 state is shown for it."""
        with self.lock:
            self._w7, self._w7_at, self._w7_gone = {}, {}, {}

    def _w7_client(self, feature):
        """The printer, where it lists `feature`; PrinterError("not supported") everywhere else."""
        client = self._client()
        with self.lock:
            caps = self.capabilities
        if feature not in wave7.features(caps, client):
            raise PrinterError(tr(NOT_SUPPORTED))
        return client

    def _w7_call(self, feature, method, path, body=None, params=None, timeout=10):
        result = wave7.optional(self._w7_client(feature), method, path, body, params, timeout)
        if result is None:   # listed, yet this layer has no such endpoint
            raise PrinterError(tr(NOT_SUPPORTED))
        return result

    def _w7_idle(self):
        state = self._print_state()
        if state:
            raise PrinterError(tr("the U1 is busy; wait for it to finish first"))

    def _w7_objects(self):
        """The runtime Klipper objects to add to the status read ({} on the stock firmware and paxx12)."""
        with self.lock:
            caps = self.capabilities
        return wave7.klipper_objects(caps) if wave7.features(caps, self.client) else {}

    def _w7_poll(self, client, gen, status):
        """Each status: the runtime objects it read, and, on their own clocks, the schedule, night mode and health."""
        with self.lock:
            caps = self.capabilities
        feats = wave7.features(caps, client)
        if not feats:   # stock, paxx12, Snapmaker Cloud: nothing kept, so the status carries no "wave7"
            return
        with self.lock:
            self._w7_state()["runtime"] = wave7.runtime(status, caps)
        reads = (("print_schedule", "schedule", "/server/print_schedule/status", wave7.schedule_view),
                 ("night_mode_schedule", "night_mode", "/server/night_mode/status", wave7.night_view),
                 ("u1_health", "health", "/server/u1_health", wave7.health_view))
        now = time.monotonic()
        for feat, key, path, view in reads:
            if feat not in feats or now < self._w7_at.get(key, 0.0) or now < self._w7_gone.get(key, 0.0):
                continue
            self._w7_at[key] = now + POLL_EVERY[feat]
            try:
                raw = wave7.optional(client, "GET", path, timeout=4)
            except (PrinterError, OSError, ValueError) as e:   # the status goes on; the next round asks again
                self.log("u1control: %s not read: %s" % (key, e))
                continue
            if raw is None:
                self._w7_gone[key] = now + GONE_FOR
            with self.lock:
                if gen == self.generation:
                    self._w7[key] = view(raw)

    def _w7_view(self):
        """What the status carries of Wave 7: {} where the printer lists none of it (stock, paxx12)."""
        w = self._w7_state()
        if not w:
            return {}
        health = w.get("health") or {}
        return {"wave7": {**(w.get("runtime") or {}), "schedule": w.get("schedule"), "night_mode": w.get("night_mode"),
                          "health_alerts": health.get("alerts") or []}}

    def _w7_keep(self, key, value):
        with self.lock:
            self._w7_state()[key] = value
        return value

    # ---- print schedule (F3)

    def cmd_schedule_status(self):
        return self._w7_keep("schedule", wave7.schedule_view(self._w7_call("print_schedule", "GET", "/server/print_schedule/status")))

    def cmd_schedule_set(self, filename, start_at, extruder_map=None, preferences=None, preheat_lead_s=None,
                         preheat_bed_temp=None, preheat_chamber_temp=None):
        body = wave7.schedule_body(filename, start_at, time.time(), extruder_map, preferences, preheat_lead_s,
                                   preheat_bed_temp, preheat_chamber_temp)
        return self._w7_keep("schedule", wave7.schedule_view(self._w7_call("print_schedule", "POST", "/server/print_schedule/set", body)))

    def cmd_schedule_cancel(self):
        return self._w7_keep("schedule", wave7.schedule_view(self._w7_call("print_schedule", "POST", "/server/print_schedule/cancel", {})))

    # ---- RFID (F2)

    def _rfid(self, method, path, body=None):
        return wave7.rfid_view(self._w7_call("rfid_api", method, path, body, timeout=RFID_TIMEOUT))

    def cmd_rfid_status(self):
        return self._rfid("GET", "/server/rfid/status")

    def cmd_rfid_peek(self, head):
        return self._rfid("POST", "/server/rfid/peek", {"channel": wave7._channel(head)})

    def cmd_rfid_write(self, head, payload):
        body = wave7.rfid_write_body(head, payload)   # checked before anything is asked
        self._w7_idle()   # the writer refuses mid-print too; said here in the page's words
        return self._rfid("POST", "/server/rfid/write", body)

    def cmd_rfid_cancel(self):
        return self._rfid("POST", "/server/rfid/cancel", {})

    # ---- chamber soak, pause at layer, night mode (F7, F8)

    def cmd_chamber_soak(self, target, hold=None, bed_temp=None, heater_temp=None, inner_fan=None):
        script = wave7.soak_command(target, hold, bed_temp, heater_temp, inner_fan)
        self._w7_client("chamber_soak")
        self._w7_idle()   # it sets the bed: never under a running print
        return self._gcode(script)

    def cmd_chamber_soak_cancel(self):
        self._w7_client("chamber_soak")
        return self._gcode("CHAMBER_SOAK_CANCEL")

    def cmd_pause_at_layer(self, enable, layer=None):
        script = wave7.pause_command(enable, layer)
        self._w7_client("pause_at_layer")
        return self._gcode(script)

    def cmd_night_mode_status(self):
        return self._w7_keep("night_mode", wave7.night_view(self._w7_call("night_mode_schedule", "GET", "/server/night_mode/status")))

    def cmd_night_mode_toggle(self, enable=None, clear_override=False):
        body = {"clear_override": True} if wave7._bool(clear_override, "clear_override") else \
            {"enable": wave7._bool(enable, "enable")}
        return self._w7_keep("night_mode", wave7.night_view(self._w7_call("night_mode_schedule", "POST", "/server/night_mode/toggle", body)))

    def cmd_night_mode_config(self, cfg):
        body = wave7.night_config(cfg)
        return self._w7_keep("night_mode", wave7.night_view(self._w7_call("night_mode_schedule", "POST", "/server/night_mode/config", body)))

    # ---- AI defect detection (F9)

    def cmd_ai_status(self):
        return wave7.ai_view(self._w7_call("ai_detection", "GET", "/server/ai_detection/status"))

    def cmd_ai_config(self, cfg):
        body = wave7.ai_config(cfg)
        self._w7_call("ai_detection", "POST", "/server/ai_detection/config", body)
        return self.cmd_ai_status()

    def cmd_ai_trigger(self, kind):
        if kind not in ("noodle", "bed"):
            raise ValueError(tr("unknown check %s") % kind)
        try:
            return self._w7_call("ai_detection", "POST", "/server/ai_detection/trigger", {"type": kind}, timeout=60)
        except PrinterError as e:
            if e.status == 409:   # the bed check waits for the print to end
                raise PrinterError(tr("the U1 is busy; wait for it to finish first")) from None
            raise

    # ---- preflight and quick reprint (F10)

    def cmd_preflight(self, filename=None):
        if filename is None:
            return wave7.preflight_view(self._w7_call("print_preflight", "GET", "/server/print_preflight/last_job"))
        return wave7.preflight_view(self._w7_call("print_preflight", "GET", "/server/print_preflight",
                                                  params={"filename": wave7.valid_filename(filename)}))

    def cmd_quick_reprint(self, filename=None, force=False, run_bed_check=False):
        """{"started": True, ...preflight} or {"started": False, "reason": "mismatch" | "busy", "message"}: a 409 is
        an answer the page asks about (start anyway), not a failure."""
        body = {"force": wave7._bool(force, "force"), "run_bed_check": wave7._bool(run_bed_check, "run_bed_check")}
        if filename is not None:
            body["filename"] = wave7.valid_filename(filename)
        try:
            raw = self._w7_call("quick_reprint", "POST", "/server/print_preflight/reprint", body, timeout=60)
        except PrinterError as e:
            if e.status != 409:
                raise
            text = str(e)
            return {"started": False, "reason": "mismatch" if "Preflight failed" in text else "busy", "message": text}
        return {**(wave7.preflight_view(raw) or {}), "started": True}

    # ---- health and calibration (F4, F5)

    def cmd_health(self):
        view = wave7.health_view(self._w7_call("u1_health", "GET", "/server/u1_health"))
        self._w7_keep("health", view)
        return view

    def cmd_calibration_summary(self):
        view = wave7.calibration_view(self._w7_call("calibration_api", "GET", "/server/calibration/summary"))
        cmds = set(self.gcode_cmds or ())
        view["macros"] = {"smart_flow": "SMART_FLOW_RESET" in cmds, "apa": "APA_COIL_RUN_ALL" in cmds,
                          "phase": "RESULTAT_PHASE_STEPPING" in cmds}
        return view

    def cmd_calibration_artifact(self, name):
        wave7.artifact_name(name)
        raw = self._w7_call("calibration_api", "GET", "/server/calibration/artifact",
                            params={"name": name, "format": "base64"}, timeout=30)
        data = raw.get("data_base64") if isinstance(raw, dict) else None
        if not isinstance(data, str) or not name.endswith(".png") or raw.get("content_type") != "image/png":
            raise PrinterError(tr("the printer sent no picture"))
        return {"name": name, "png": data}

    def cmd_smart_flow(self, action, head=None):
        macro = {"reset": "SMART_FLOW_RESET", "mark_valid": "SMART_FLOW_MARK_VALID"}.get(action)
        if macro is None:
            raise ValueError(tr("unknown check %s") % action)
        self._w7_client("calibration_api")
        return self._gcode(macro + ("" if head is None else " EXTRUDER=%d" % wave7._channel(head)))

    def cmd_calibration_macro(self, kind, head=None, temp=None):
        self._w7_client("calibration_api")
        if kind == "phase_result":
            return self._gcode("RESULTAT_PHASE_STEPPING")
        if kind != "apa":
            raise ValueError(tr("unknown check %s") % kind)
        if "APA_COIL_RUN_ALL" not in set(self.gcode_cmds or ()):
            raise PrinterError(tr(NOT_SUPPORTED))
        script = "APA_COIL_RUN_ALL EXTRUDER=%d TEMP=%d" % (wave7._channel(head), wave7._int_in(temp, 150, u1.HOTEND_MAX, "temp"))
        self._w7_idle()   # it picks up a head and heats it
        return self._gcode(script)


# ---- the print setup's scheduled start, kept by the printer (bloodf print_schedule) in place of the G-code's wait

SCHEDULE_LINE = "; u1control: printer schedule "   # in the G-code's tail (bridge): the start the printer is to keep
SCHEDULE_GONE = ("this printer no longer keeps a scheduled start; the file is on the U1, nothing was started. "
                 "Slice again to schedule it")
SCHEDULE_PAST = ("the scheduled start time has passed; the file is on the U1, nothing was started. "
                 "Slice again to schedule it")


def schedules_itself(svc, host, same):
    """True when the U1 Control service follows `host` and that printer lists print_schedule. Else (stock, paxx12, a
    printer the tab doesn't follow) the G-code itself waits (gcode.apply_schedule), as always."""
    lock = getattr(svc, "lock", None)
    if lock is None or not host:
        return False
    with lock:   # a service not connected yet has no capabilities
        target, caps, client = (getattr(svc, k, None) for k in ("target", "capabilities", "client"))
    return target is not None and same(target.host, host) and "print_schedule" in wave7.features(caps, client)


def plan(start_at, mapping, script, preheat=None):
    """{"start_at", "extruder_map", "preferences", preheat...}: what the printer applies, then starts, at start_at."""
    out = {"start_at": start_at, "extruder_map": wave7.schedule_map(mapping or {}), "preferences": wave7.schedule_prefs(script)}
    for key in ("preheat_lead_s", "preheat_bed_temp", "preheat_chamber_temp"):
        if isinstance(preheat, dict) and preheat.get(key) is not None:
            out[key] = preheat[key]
    return out


def schedule_line(planned):
    return SCHEDULE_LINE + json.dumps(planned, sort_keys=True, separators=(",", ":"))


def read_schedule_line(lines):
    """The plan of a schedule_line in the G-code's tail, else None."""
    line = next((x for x in reversed(lines[-60:]) if x.startswith(SCHEDULE_LINE)), "")
    try:
        data = json.loads(line[len(SCHEDULE_LINE):]) if line else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def arm(client, filename, planned):
    """POST /server/print_schedule/set for an uploaded file; PrinterError where the printer no longer has it."""
    keys = ("extruder_map", "preferences", "preheat_lead_s", "preheat_bed_temp", "preheat_chamber_temp")
    try:
        body = wave7.schedule_body(filename, planned.get("start_at"), time.time(), **{k: planned.get(k) for k in keys})
    except ValueError:   # the time picked in the print setup has gone by (or the plan no longer checks out)
        raise PrinterError(tr(SCHEDULE_PAST)) from None
    result = wave7.optional(client, "POST", "/server/print_schedule/set", body, timeout=15)
    if result is None:
        raise PrinterError(tr(SCHEDULE_GONE))
    return wave7.schedule_view(result)
