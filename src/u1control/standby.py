"""Strict firmware-side eligibility and readbacks for the Standby operation."""

import math

import u1

CONFIRM_SECONDS = 60
ACE_ABSENT_SECONDS = 30   # the Dashboard reuses an object-list answer this long; the command path always asks again
COOL_TEMP = 45
HEATERS = (*u1.EXTRUDERS, "heater_bed")
STEPPERS = frozenset(("stepper_x", "stepper_y", "stepper_z", *u1.EXTRUDERS))
RESTING_FEED_STATES = frozenset({
    "none", "inited", "wait_insert", "preload_finish", "load_finish", "unload_finish", "manual_sta_finish",
})


def number(value):
    return type(value) in (int, float) and (type(value) is int or math.isfinite(value))


def cool(status):
    temperatures = [u1._dict(status.get(name)).get("temperature") for name in HEATERS]
    if any(not number(temp) or temp < 0 for temp in temperatures):
        return None
    return all(temp <= COOL_TEMP for temp in temperatures)


def ace_placeholder(ace):
    """An ace answer with no value at all. A U1 without multiACE can answer the requested ACE fields this way (#311)."""
    return isinstance(ace, dict) and all(value is None for value in ace.values())


def ace_absent(objects):
    """True only for a valid Klipper object list (/printer/objects/list) that names print_stats and not ace."""
    return (isinstance(objects, list) and all(isinstance(name, str) for name in objects)
            and "print_stats" in objects and "ace" not in objects)


def eligibility(status, *, settling=False, ace_absent=False):
    """Return a blocking reason, physical head, and the idle job identity. ace_absent: the printer's object list
    proved multiACE absent, so an empty ace placeholder is no ACE. Without that proof the placeholder stays busy."""
    sd = u1._dict(status.get("virtual_sdcard"))
    machine = u1._dict(status.get("machine_state_manager"))
    pause = u1._dict(status.get("pause_resume")).get("is_paused")
    faults = u1._dict(status.get("exception_manager")).get("exceptions")
    stats = u1._dict(status.get("print_stats"))
    firmware = u1._dict(status.get("webhooks")).get("state")
    action = machine.get("action_code")
    if sd.get("pl_env_valid") is True or action == 128 or action == "PRINT_PL_RESTORE":
        return "recovery", None, None
    if pause is True or sd.get("is_active") is True or stats.get("state") in ("printing", "paused"):
        return "busy", None, None
    if sd.get("pl_env_valid") is not False or sd.get("is_active") is not False or pause is not False:
        return "unknown", None, None
    if firmware != "ready" or not isinstance(faults, list) or faults:
        return "unknown", None, None

    idle = u1._dict(status.get("idle_timeout")).get("state")
    if idle not in ("Idle", "Ready", "Printing"):
        return "unknown", None, None

    maintenance = machine.get("maintenance_mode")
    if type(maintenance) is not int:
        return "unknown", None, None
    if maintenance != 0:
        return "busy", None, None
    for value in (machine.get("main_state"), action):
        if type(value) is int:
            if value != 0:
                return "busy", None, None
        elif value != "IDLE":
            return "unknown", None, None
    job = (stats.get("state"), stats.get("filename"), stats.get("total_duration"), stats.get("print_duration"))
    if (job[0] not in ("standby", "complete", "cancelled") or not isinstance(job[1], str)
            or not all(number(duration) for duration in job[2:])
            or not isinstance(stats.get("exception"), dict) or stats["exception"]):
        return "unknown", None, None

    ace = status.get("ace")
    if ace is not None and not (ace_absent and ace_placeholder(ace)) and u1._dict(ace).get("swap_in_progress") is not False:
        return "busy", None, None
    for side, indexes in (("left", (0, 1)), ("right", (2, 3))):
        feeds = u1._dict(status.get("filament_feed " + side))
        for index in indexes:
            channel = u1._dict(feeds.get("extruder%d" % index))
            values = (channel.get("channel_state"), channel.get("channel_action_state"))
            if channel.get("channel_error") != "ok" or any(
                not isinstance(value, str) or value not in RESTING_FEED_STATES for value in values
            ):
                return ("busy" if channel else "unknown"), None, None

    heads = [u1._dict(status.get(name)).get("state") for name in u1.EXTRUDERS]
    if heads.count("ACTIVATE") > 1 or any(state not in ("ACTIVATE", "PARKED") for state in heads):
        return "unknown", None, None
    head = heads.index("ACTIVATE") if "ACTIVATE" in heads else None
    if idle == "Printing":
        return ("settling" if settling else "busy"), head, job
    return "", head, job


def heaters_off(status):
    targets = [u1._dict(status.get(name)).get("target") for name in HEATERS]
    return all(number(target) and target == 0 for target in targets)


def light_off(status):
    colors = u1._dict(status.get("led cavity_led")).get("color_data")
    return isinstance(colors, (list, tuple)) and bool(colors) and all(
        isinstance(pixel, (list, tuple)) and len(pixel) == 4
        and all(number(value) and value == 0 for value in pixel) for pixel in colors
    )


def commands(status):
    return u1._dict(u1._dict(status.get("gcode")).get("commands"))


def motor_release(status):
    registered = commands(status)
    if "M400" not in registered:
        return None
    return next((command for command in ("M84", "M18") if command in registered), None)


def motors(status):
    values = u1._dict(status.get("stepper_enable")).get("steppers")
    if isinstance(values, dict) and STEPPERS <= values.keys() and all(type(value) is bool for value in values.values()):
        return values
    return None


CORNER = (5.0, 5.0)   # where the stock U1 PRINT_END macro leaves the empty carriage, in G-code coordinates
CORNER_MOVE = "G0 X5 Y5 F3000"
CORNER_TOLERANCE = 0.05
CORNER_COMMANDS = frozenset(("G90", "G0", "M400"))
HOME_XY = "G28 X Y"   # only after its own confirmation (#304)
TOOLHEAD_FIELDS = ["extruder", "homed_axes", "position", "axis_minimum", "axis_maximum"]
GCODE_MOVE_FIELDS = [*u1.STATUS_OBJECTS["gcode_move"], "homing_origin", "gcode_position"]


def _xy(value):
    return isinstance(value, (list, tuple)) and len(value) >= 2 and all(number(v) for v in value[:2])


def xy_homed(status):
    """True when toolhead.homed_axes names x and y, False when it lacks one, None when unreadable."""
    homed = u1._dict(status.get("toolhead")).get("homed_axes")
    return "x" in homed.lower() and "y" in homed.lower() if isinstance(homed, str) else None


def _gcode_xy(status):
    """gcode_move.gcode_position, only when toolhead.position minus gcode_move.homing_origin agrees with it on X and Y
    (#304). toolhead.position is in machine coordinates and includes the G-code offset (homing_origin); Klipper's
    gcode_position is last_position - base_position, and base_position equals homing_origin unless G92 moved it. So
    this also proves that a G0 to X lands at X + homing_origin in machine coordinates. None for anything unreadable."""
    position = u1._dict(status.get("toolhead")).get("position")
    move = u1._dict(status.get("gcode_move"))
    origin, gcode = move.get("homing_origin"), move.get("gcode_position")
    if not (_xy(position) and _xy(origin) and _xy(gcode)):
        return None
    if all(abs(position[i] - origin[i] - gcode[i]) <= CORNER_TOLERANCE for i in (0, 1)):
        return gcode
    return None


def corner(status):
    """The optional corner move (#311): "move" when X and Y are homed and CORNER, shifted by the G-code offset into
    machine coordinates, lies inside both axes' limits, "unhomed" when X or Y is not homed (Standby homes for this move
    only after its own confirmation, #304), None for anything unreadable."""
    homed = xy_homed(status)
    if homed is None:
        return None
    if not homed:
        return "unhomed"
    tool = u1._dict(status.get("toolhead"))
    low, high = tool.get("axis_minimum"), tool.get("axis_maximum")
    origin = u1._dict(status.get("gcode_move")).get("homing_origin")
    if not (_xy(low) and _xy(high) and _gcode_xy(status) is not None):
        return None
    return "move" if all(low[i] <= CORNER[i] + origin[i] <= high[i] for i in (0, 1)) else None


def at_corner(status):
    """X and Y homed and the G-code position at CORNER, with the machine position agreeing with it (#304)."""
    gcode = _gcode_xy(status)
    return (xy_homed(status) is True and gcode is not None
            and all(abs(gcode[i] - CORNER[i]) <= CORNER_TOLERANCE for i in (0, 1)))


class Blocked(Exception):
    """The target or its eligibility changed during the operation."""


def failure(step):
    return {"ok": False, "failed": [step]}
