"""Strict firmware-side eligibility and readbacks for the Standby operation."""

import math

import u1

CONFIRM_SECONDS = 60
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


def eligibility(status, *, settling=False):
    """Return a blocking reason, physical head, and the idle job identity."""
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
    ace_dict = u1._dict(ace) if ace is not None else None
    if ace_dict and any(value is not None for value in ace_dict.values()):
        if ace_dict.get("swap_in_progress") is not False:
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


class Blocked(Exception):
    """The target or its eligibility changed during the operation."""


def failure(step):
    return {"ok": False, "failed": [step]}
