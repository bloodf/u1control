"""Printer-side work for the U1 Control tab, kept free of the `orca` module so it is testable.

Threads: one command worker (requests run in order), one thumbnail worker, one monitor (status,
screen, Spoolman sync) that only runs while the page holds a lease, the camera's own (camera.py), and one job tracker that
follows the prints u1control sent whether the page is open or not. They are the plugin's own threads,
so network I/O never blocks OrcaSlicer's UI or slicing threads.

Every request is tied to the printer that was selected when it arrived (generation + client). A
queued request whose printer is no longer selected is dropped before it does anything; so are
results and frames about a printer that is no longer selected. E-stop, pause and cancel run at once
on their own thread, against the printer they were pressed for.
"""

import base64
import contextlib
import hashlib
import math
import multiace_preflight
import queue
import re
import secrets
import threading
import time
import traceback

import extended as ext
import settings
import cloudlink
import snapcloud
import spoolman as sm
import standby
import u1
import usage
import wave7
from towerless_ops import TowerlessMixin
from wave7_ops import Wave7Mixin
from camera import CAMERA_KEEPALIVE, EXT_CAMERA, NO_CACHE, STOCK_CAMERA, Camera, ext_snapshot, snapshot  # noqa: F401  (the paths: fleet, mcp_ops)
from files import GCODE_ROOT, FilesMixin, _local_name, _new_file, _safe_path, download_folder  # noqa: F401  (_safe_path: used by tests and callers)
from moonraker import REACH_REASONS, Moonraker, PrinterError
from stockview import StockMixin
from usage import job_key, printer_ident  # noqa: F401  (job_key: used by tests)
from i18n import tr

LEASE_SECONDS = 6.0
STATUS_EVERY = 2.0
STATUS_RETRY = 3.0
SNAPSHOT_MAX_AGE = 10.0     # s: Save picture keeps only a camera frame this fresh
URGENT = ("emergency_stop", "pause", "cancel", "firmware_restart")   # never wait behind the command worker
FILE_CHANGES = ("delete", "move", "rename", "mkdir", "print_file", "timelapse_delete", "strip_test")
SWIPE_MAX_POINTS = 24   # a drag is thinned to this many points
SWIPE_MAX_IN = 5000     # longest path accepted at all
DEDICATED = URGENT + ("connect", "download", "screen_touch", "screen_swipe", "stock", "usage", "usage_ack", "usage_book", "snapshot", "bed_mesh", "strip_test")  # own short-lived thread
# ("stock" only reads files; "usage"/"usage_ack" only read or write the local ledger, never Spoolman; "usage_book"
# talks to Spoolman directly, never the printer, for one entry the user confirmed;
# "snapshot" only writes a camera picture to a local file)
THUMB_QUEUE = 8             # thumbnails waiting at most; the page asks for a few at a time
EXT_SCREEN = "/screen/snapshot"    # Extended Firmware remote screen (touchscreen mirror), PNG
EXT_TOUCH = "/screen/touch"
SCREEN_INTERVAL = 0.5             # remote screen refresh, as its own viewer (~2 Hz)
SCREEN_RETRY = 5.0
M112_RE = re.compile(r"(^|\n)\s*M112\b", re.I)
GCODE_STORE_COUNT = 100           # console: printer replies read back at most
CONSOLE_MAX_CHARS = 4000
STALE = "the selected printer changed; nothing was sent to it"
HOTEND_MAX, BED_MAX = u1.HOTEND_MAX, u1.BED_MAX   # °C: what cmd_temperature clamps to (the page shows and validates the same)
NO_U1 = "no U1 selected: choose a Snapmaker U1 printer with an address"
FOLLOW_RETRY, FOLLOW_RETRY_MAX = 30.0, 300.0   # s: spool follow back-off after a failed Spoolman read (doubling)
# The automatic follow linked a spool without writing the stock head it now shows on (#313)
KEPT_HEAD = ("T%d now uses Spoolman spool %s. The toolhead was not written and keeps its pressure advance; pick the "
             "spool on its card to write it.")
SAME_SPOOL = u1.DELTA_E_NEAR / 2   # a loaded head this close to its bound spool still holds it (was 60 of redmean 120)
MOVE_PATIENCE = 10   # Spoolman location move: tries a loaded head may not say what it holds before it is left out
FIRMWARE_RETRY = 30.0             # s between firmware checks while the Firmware Config API gave no clear answer


CANCEL_CHANGED = "The active print changed or could not be verified. Nothing was cancelled."
SHUT_DOWN = ("The U1 is shut down (Klipper halted, for example after an emergency stop). Nothing was cancelled. "
             "Use Restart firmware to bring it back to ready.")
HALTED = ("shutdown", "error")   # webhooks.state: Klipper stopped; only a firmware restart brings it back
_RUN_TIMES = ("total_duration", "print_duration")


def observed_job(previous, status):
    """Identify a continuous run, not a file. Klipper may start the same path again."""
    if not isinstance(status, dict) or not u1.is_busy(status.get("state")):
        return None
    name = status.get("filename")
    if not isinstance(name, str) or not name.strip():
        return None
    same = previous is not None and previous["filename"] == name
    current = {"filename": name}
    for key in _RUN_TIMES:
        value = status.get(key)
        if value is not None and (type(value) not in (int, float) or value < 0
                                  or (isinstance(value, float) and not math.isfinite(value))):
            return None
        if same and previous[key] is not None and (value is None or value < previous[key]):
            same = False
        current[key] = value
    current["job_id"] = previous["job_id"] if same else secrets.token_hex(12)
    return current


class PrintRuns:
    """Share one sequence of observations per connection between Dashboard and Printers."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs = {}

    @staticmethod
    def _key(connection):
        host, api_key = connection
        return settings.printer_key(host), api_key

    def observe(self, connection, view, *, fleet=False):
        key = self._key(connection)
        with self._lock:
            previous = self._jobs.get(key)
            job = observed_job(previous, view)
            if job is None:
                self._jobs.pop(key, None)
                return ""
            # Observations apply to both views. A confirmation still belongs to the view that opened it.
            if previous and previous["job_id"] == job["job_id"]:
                job["fleet_id"] = previous.get("fleet_id")
            if fleet and not job.get("fleet_id"):
                job["fleet_id"] = secrets.token_hex(12)
            self._jobs[key] = job
            return job["fleet_id" if fleet else "job_id"]

    def leave_dashboard(self, connection):
        """Switching tabs or printers does not end the run on a still-listed fleet card."""
        key = self._key(connection)
        with self._lock:
            job = self._jobs.pop(key, None)
            if job and job.get("fleet_id"):
                self._jobs[key] = {**job, "job_id": secrets.token_hex(12)}

    def latest(self, connection, consume=None, *, fleet=False):
        key = self._key(connection)
        with self._lock:
            job = self._jobs.get(key)
            if fleet:
                if not job or not job.get("fleet_id"):
                    return None
                job = {**job, "job_id": job["fleet_id"]}
            if job and job["job_id"] == consume:
                del self._jobs[key]
            return job


def cancel_confirmed(client, job, latest):
    """Recheck the print on the bound connection, without holding a lock across I/O."""
    if getattr(client, "read_only", False) is True:
        raise snapcloud.ReadOnly(tr(snapcloud.READ_ONLY))
    before = latest()
    if (not before or not isinstance(job, dict) or job.get("job_id") != before["job_id"]
            or job.get("filename") != before["filename"]):
        raise PrinterError(tr(CANCEL_CHANGED))
    try:
        status = client.query({"print_stats": ["state", "filename", *_RUN_TIMES], "webhooks": ["state", "state_message"]})
    finally:
        # Consume this confirmation once, even if the read failed. A new poll can authorize a new question.
        now = latest(consume=before["job_id"])
    webhooks = status.get("webhooks") if isinstance(status, dict) else None
    if isinstance(webhooks, dict) and str(webhooks.get("state") or "").strip().lower() in HALTED:
        raise PrinterError(tr(SHUT_DOWN))   # print_stats still says printing; cancel would fail on a halted Klipper
    # Either page may have observed a higher counter while query was in flight.
    checked = observed_job(now, status.get("print_stats") if isinstance(status, dict) else None)
    if not checked or not now or checked["job_id"] != before["job_id"] or now["job_id"] != before["job_id"]:
        raise PrinterError(tr(CANCEL_CHANGED))
    return client.cancel()


class Target:
    """Where to connect, resolved by the plugin on the UI thread."""

    def __init__(self, host, api_key="", name=settings.CONNECTION["printer_name"], spoolman_url="",
                 spoolman_auto=True, spoolman_report_usage=True, spoolman_write_printer=True, others=(), serial="",
                 moved_to="", spoolman_mirror_location=False, standby_corner=False):
        self.host, self.api_key, self.name = host, api_key, name or settings.CONNECTION["printer_name"]
        self.serial = serial   # Snapmaker Cloud: the account's U1 chosen (host is snapcloud.HOST for each of them)
        # Snapmaker Cloud U1 whose spools still sit at the printer name all cloud U1s shared (name): its own location
        # prefix (settings.cloud_names), moved to once (Service._move_cloud_links); "" = nothing to move
        self.moved_to = moved_to
        self.others = tuple(others)   # the other known printers' Spoolman location prefixes (settings.other_labels)
        self.spoolman_url = spoolman_url
        self.spoolman_auto = spoolman_auto
        self.spoolman_report_usage = spoolman_report_usage
        self.spoolman_write_printer = spoolman_write_printer
        self.spoolman_mirror_location = spoolman_mirror_location
        self.standby_corner = standby_corner   # Standby may offer the corner move; the page still asks each time

    def key(self):
        return (self.host, self.api_key, self.spoolman_url)

    @property
    def ident(self):
        return printer_ident(self.host)

    @property
    def job_ident(self):
        """The ledger's and spool cache's name for this printer: one per Snapmaker Cloud U1, else ident."""
        return printer_ident(snapcloud.host_for(self.serial)) if self.serial else self.ident


def connect(host, api_key=""):
    """Connect to the selected account session, the explicitly enabled helper, or a LAN printer."""
    if printer_ident(host) == printer_ident(snapcloud.HOST):   # a job kept in the ledger has it as http://snapmaker-cloud
        if api_key == snapcloud.GATEWAY_KEY:
            return snapcloud.Gateway()
        client = cloudlink.current()
        if client is None or (api_key and client.link.target_key != api_key):
            raise snapcloud.OtherU1(tr(snapcloud.OTHER_U1))
        return client
    sn = snapcloud.serial_of(host)
    if sn:   # a job of one of the account's U1s: only through the account, and only while that U1 is the chosen one
        cloud = cloudlink.current()
        if cloud is None or cloud.link.sn != sn:
            raise snapcloud.OtherU1(tr(snapcloud.OTHER_U1))
        return cloud
    return Moonraker(host, api_key)


class Service(FilesMixin, usage.UsageMixin, StockMixin, Wave7Mixin, TowerlessMixin):
    def __init__(self, publish, log=print, client_factory=connect, ledger_path=None, spool_cache_path=None,
                 swaps_path=None):
        self.publish = publish
        self._cache_saved = None
        self.spool_cache_path = spool_cache_path   # the last Spoolman list, so a fresh tab or restart shows it at once
        self.log = log
        self._tl_setup(swaps_path)   # tool change times (towerless_ops), nothing unless its setting is on
        self.client_factory = client_factory
        self.lock = threading.RLock()
        self.standby_interrupts = {}
        self._touch_lock = threading.Lock()   # one touchscreen gesture at a time
        self._op = threading.local()   # (generation, client, target, pinned) of the request this thread runs
        self.target = None
        self.client = None
        self.generation = 0         # bumps when the target changes; work for an older one is dropped
        self.closed = False
        self._closing = threading.Event()
        self.lease_until = 0.0
        self._camera_leases = {}    # page ("tab", "device") -> (until, wants the camera, can play H.264)
        self._camera_turns = 0      # bumps when the last page turns the camera off: the next start is a fresh one
        self.screen_on = False
        self.screen_mode_due = True   # GET /screen/mode before the next remote screen frame
        # Prints u1control sent, until their filament use is booked; kept in ledger_path across restarts.
        self.ledger = usage.Ledger(usage.LedgerStore(ledger_path, log) if ledger_path else None)
        if self.ledger.restore_notice:
            self.log("u1control: " + self.ledger.restore_notice)
        self.last_state = None
        self.on_moved = None   # plugin: on_moved(serial) keeps that a cloud U1's spools moved (cloud_links_moved)
        self._moved = {}   # serial -> None (done in this process) or time.monotonic() of the next try
        self._move_waits = {}   # serial -> tries a head didn't say what it holds (MOVE_PATIENCE, then it is skipped)
        self.print_runs = PrintRuns()
        self._reset_printer_state()
        self.jobs = queue.Queue()
        self.thumbs = queue.Queue(THUMB_QUEUE)
        self.worker = self._thread(self._work, self.jobs, "worker")
        self.thumb_worker = self._thread(self._work, self.thumbs, "thumbs")
        self.monitor = self._thread(self._watch, None, "monitor")
        self.tracker = self._thread(self._track, None, "jobs")
        self.camera = Camera(self._camera_want, lambda m: self.publish(m), log)

    @staticmethod
    def _thread(fn, arg, name):
        t = threading.Thread(target=fn, args=(arg,) if arg is not None else (), name="u1control-" + name, daemon=True)
        t.start()
        return t

    def _reset_printer_state(self):   # caller holds self.lock (or is __init__)
        self.firmware = {"kind": "unknown", "version": ""}
        self.firmware_sure = False      # the kind came from a clear answer; else checked again every FIRMWARE_RETRY
        self.firmware_retry_at = 0.0
        self.standby_confirmation = None
        self.standby_epoch = object()
        self.standby_running = None
        self.ace_absence = None   # (client, valid until, absent): standby.ace_absent for the Dashboard's polls
        self.gcode_cmds = frozenset()   # the printer's command list, read at connect (GET /printer/gcode/help)
        self.spoolman, self.spoolman_gen = None, None
        # How the last Spoolman connect went: "moonraker" / "direct", "none" (no URL and no Spoolman on the printer),
        # "" (not tried). Requirements read it; no probe of its own.
        self.spoolman_link = ""
        self.follow_wait, self.follow_retry_at = 0.0, 0.0   # spool follow back-off after a failed Spoolman read
        self.step_errors = {}   # step -> its last failure after the status read (_step_failed), said once
        self.mirrored = None   # last complete printer snapshot observed by the optional location mirror
        self.mirror_assign, self.mirror_clear = {}, {}   # independent retry intents
        self.mirror_settled = {}   # unique spool/head already synchronized or deliberately preserved
        self.mirror_wait, self.mirror_retry_at = 0.0, 0.0   # its back-off after a failed Spoolman call
        self.spools, self.bindings, self.written = [], {}, {}
        self.ambiguous_spools = set()
        self.spools_fresh = False   # a Spoolman read this generation made self.spools; else it is the saved list
        self.links_cached = False   # self.bindings came from the saved list (load_spool_cache), not a Spoolman read
        self.last_heads, self.last_view, self.last_rfid = None, None, None
        if self.target:
            self.print_runs.leave_dashboard((self.target.host, self.target.api_key))
        self.job_estimate = (None, None)   # (file name, its slicer estimated_time): read once per file
        self.screen_at = 0.0
        self.screen_digest = None
        # bloodf Extended Firmware (Wave 7), read at connect; the stock firmware and paxx12's keep these defaults
        self.capabilities, self.spoollink, self.cameras = None, None, ["internal"]
        self._w7, self._w7_at, self._w7_gone = {}, {}, {}   # Wave 7 reads in the status (wave7_ops)
        self.camera_id, self.screen_view_only = "internal", False

    # ------------------------------------------------------------------ plumbing

    def set_target(self, target):
        client = None
        if target.moved_to and target.serial and self._moved.get(target.serial, 0.0) is None:
            self._use_own(target)   # moved in this process; the setting saying so isn't read back yet
        with self.lock:
            prev = self.target
            changed = self.target is None or self.target.key() != target.key()
        if changed:
            try:
                client = self.client_factory(target.host, target.api_key)
            except Exception:
                self.clear_target()   # never keep controlling the previous printer
                raise
        with self.lock:
            if changed:
                self.swaps.stop_monitor()
                self.generation += 1
                self.client = client
                self._reset_printer_state()
            self.target = target
        if changed:
            self.camera.drop()
            self.load_spool_cache(target)
        self.ledger.fill_api_key(target.ident, target.api_key)   # jobs restored from disk keep no key
        # Reporting off, or the user cleared this printer's Spoolman URL: stop waiting (and retrying) silently. A URL
        # that is only missing now (Spooler not started yet) drops nothing: each job keeps the Spoolman it was sent with.
        cleared = prev is not None and prev.job_ident == target.job_ident and prev.spoolman_url \
            and not self._spoolman_url(target)
        if not target.spoolman_report_usage or cleared:
            self.ledger.forget_pending(None if not target.spoolman_report_usage else target.job_ident)

    def clear_target(self):
        """The selection is not a usable U1: stop controlling the previous printer."""
        with self.lock:
            if self.target is None and self.client is None:
                return
            self.swaps.stop_monitor()
            self.generation += 1
            self._reset_printer_state()
            self.target, self.client = None, None
        self.camera.drop()

    def touch(self, camera=None, screen=None, stock=None, mse=None, page="tab"):
        """A page's lease. camera: it wants the live camera, mse: it can play H.264 itself; kept per page, so one that is
        hidden does not turn off the camera of another."""
        if stock:
            self.want_stock()
        with self.lock:
            now = time.monotonic()
            self.lease_until = now + LEASE_SECONDS
            if screen is not None:
                if screen and not self.screen_on:
                    self.screen_digest = None   # send the first frame even when unchanged
                    self.screen_mode_due = True   # view-only may have changed since: asked again with that frame
                self.screen_on = bool(screen)
            if camera is not None:
                before = self._watching(now)
                self._camera_leases = {**self._camera_leases, page: (self.lease_until, bool(camera), mse is True)}
                if before and not self._watching(now):
                    self._camera_turns += 1
        if camera is not None:
            self.camera.wake()

    def set_camera_fps(self, fps):
        """Most single pictures a second (settings.CAMERA_FPS); the video runs at the printer's own rate."""
        if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not 0 < fps < math.inf:
            return   # 0, negative or not a number: the current rate stays
        self.camera.set_fps(fps)

    def _watching(self, now):   # caller holds self.lock
        """{page: can play H.264} of the pages that want the camera now."""
        return {page: mse for page, (until, on, mse) in self._camera_leases.items() if on and now < until}

    @property
    def camera_on(self):
        with self.lock:
            return bool(self._watching(time.monotonic()))

    def camera_pages(self):
        """The pages the camera's video goes to."""
        with self.lock:
            return set(self._watching(time.monotonic()))

    def _camera_want(self):
        """What camera.Camera runs: None, or (key, client, Extended Firmware, every page can play H.264)."""
        with self.lock:
            watching = self._watching(time.monotonic())
            if self.closed or not watching or self.client is None or getattr(self.client, "remote", False) is True:
                return None   # Snapmaker Cloud: no camera
            extended = self.firmware["kind"] == "extended"
            cam = self.camera_id if extended else "internal"
            return ((self.generation, self._camera_turns, extended, cam), self.client, extended, all(watching.values()),
                    wave7.CAMERAS[cam])

    def ack_frame(self):
        self.camera.ack()

    def submit(self, request_id, command, args, gen=None):
        """gen: the generation the page last saw (from "connect"); a different one means the page asked
        about a printer that is no longer selected."""
        args = args or {}
        if not isinstance(args, dict):   # a malformed page message: answered, never run with made-up arguments
            self.publish({"type": "reply", "id": request_id, "error": tr("unknown command %s") % command})
            return
        if command == "gcode" and M112_RE.search(str(args.get("script") or "")):
            command, args = "emergency_stop", {}   # M112 typed in the console takes the urgent path
        with self.lock:
            current, client, target = self.generation, self.client, self.target
        # A file action belongs to the printer that listed the path. Between selections there is no default.
        if (gen is not None or command in FILE_CHANGES or command in ("cancel", "standby")) and (type(gen) is not int or gen != current):
            self.publish({"type": "reply", "id": request_id, "error": tr(STALE)})
            return
        if command == "cancel" and isinstance(args.get("job"), dict):
            args = {**args, "job": args["job"].copy()}
        if command in FILE_CHANGES:
            args = args.copy()   # keep the selected path, revision and destination while queued
            if command == "print_file" and isinstance(args.get("extruder_map"), list):
                args["extruder_map"] = args["extruder_map"].copy()
        if command == "standby":
            args = args.copy()
        job = (request_id, command, args, (current, client, target))
        if command in (*URGENT, "screen_touch", "screen_swipe"):
            interrupt = object()
            with self.lock:
                if current == self.generation:
                    self.standby_confirmation = None
                    self.standby_epoch = object()
                self.standby_interrupts[interrupt] = (current, client)
            threading.Thread(target=self._run_standby_interrupt, args=(interrupt, job),
                             name="u1control-" + str(command), daemon=True).start()
        elif command in DEDICATED:   # downloads and independent reads must not queue behind a slow command
            threading.Thread(target=self._run, args=job, name="u1control-" + str(command), daemon=True).start()
        elif command in ("thumbnail", "timelapse_cover"):   # pictures share the thumbnail worker and its queue
            try:
                self.thumbs.put_nowait(job)
            except queue.Full:
                self.publish({"type": "reply", "id": request_id, "error": tr("too many thumbnails waiting")})
        else:
            self.jobs.put(job)

    def _run_standby_interrupt(self, interrupt, job):
        try:
            self._run(*job)
        finally:
            with self.lock:
                self.standby_interrupts.pop(interrupt, None)

    def close(self):
        with self.lock:
            self.closed = True
            self.swaps.stop_monitor()
        self._closing.set()
        self.jobs.put(None)
        try:
            self.thumbs.put_nowait(None)
        except queue.Full:
            pass
        self.camera.close()
        for t in (self.worker, self.monitor, self.thumb_worker, self.tracker):
            if t is not threading.current_thread():
                t.join(1.0)
        if self.ledger.store is not None:
            self.ledger.store.close()

    def _work(self, jobs):
        while not self.closed:
            job = jobs.get()
            if job is None:
                return
            self._run(*job)

    def _run(self, request_id, command, args, ctx=None):
        handler = getattr(self, "cmd_" + str(command), None)
        if handler is None:
            self.publish({"type": "reply", "id": request_id, "error": tr("unknown command %s") % command})
            return
        if ctx is None:
            ctx = self._snapshot()
        gen, client, target = ctx
        pinned = command in URGENT
        if not pinned and not self._current(gen):
            self.publish({"type": "reply", "id": request_id, "error": tr(STALE)})
            return
        try:
            with self._bound(gen, client, target, pinned):
                result = handler(**args)
            self.publish({"type": "reply", "id": request_id, "result": result})
        except (PrinterError, sm.SpoolmanError, ValueError) as e:
            extra = cloudlink.describe(e, client)   # the page's first answer (connect) always; any other: only an outage
            if command != "connect" and not cloudlink.shown_outage(e, client):   # the page shows (no toast on top)
                extra = {}
            self.publish({"type": "reply", "id": request_id, "error": str(e), **extra})
        except Exception as e:  # never kill the worker; keep details in the log only
            self.log("u1control: %s failed: %s\n%s" % (command, e, traceback.format_exc()))
            self.publish({"type": "reply", "id": request_id, "error": tr("%s failed: %s") % (command, e)})

    def _snapshot(self):
        with self.lock:
            return self.generation, self.client, self.target

    @contextlib.contextmanager
    def _bound(self, gen, client, target, pinned=False):
        """Run the block for one printer: _client()/_ctx() hand out that printer and refuse once it is stale."""
        previous = getattr(self._op, "ctx", None)
        self._op.ctx = (gen, client, target, pinned)
        try:
            yield
        finally:
            self._op.ctx = previous

    def _ctx(self):
        """(generation, client, target) this thread works for; raises when that printer is no longer selected."""
        ctx = getattr(self._op, "ctx", None)
        if ctx is None:
            gen, client, target = self._snapshot()
        else:
            gen, client, target, pinned = ctx
            if not pinned and not self._current(gen):
                raise PrinterError(tr(STALE))
        if client is None:
            raise PrinterError(tr(NO_U1))
        return gen, client, target

    def _client(self):
        return self._ctx()[1]

    def _read_directory(self, path, **options):
        gen, client, _ = self._ctx()
        listing = client.directory(path, **options)
        if not self._current(gen):
            raise PrinterError(tr(STALE))
        return gen, listing

    def _current(self, gen):
        with self.lock:
            return gen == self.generation

    def _notice(self, text, gen=None):
        if gen is None or self._current(gen):
            self.publish({"type": "notice", "text": text})

    # ------------------------------------------------------------------ monitor

    def _watch(self):
        next_status, failing = 0.0, False   # failing: the last status read failed (logged once per outage)
        while not self.closed:
            try:
                now = time.monotonic()
                with self.lock:
                    active = now < self.lease_until and self.client is not None
                    # Snapmaker Cloud: no screen
                    screen = active and self.screen_on and getattr(self.client, "remote", False) is not True
                    gen, client, target = self.generation, self.client, self.target
                if not active:
                    self.swaps.stop_monitor()
                    time.sleep(0.25)
                    continue
                if now >= next_status:
                    next_status = now + STATUS_EVERY
                    try:
                        self._push_status()
                        if failing:
                            self.log("u1control: the U1 answers again")
                        failing = False
                    except Exception as e:
                        next_status = time.monotonic() + STATUS_RETRY
                        if not failing:
                            self.log("u1control: status read failed: %s" % e)
                        failing = True
                        self.swaps.stop_monitor()
                        self._status_failed(gen)
                        if self._current(gen):   # kind/seen: a cloud U1 that is off is shown calmly (cloudlink.describe)
                            self.publish({"type": "offline", "error": str(e) if isinstance(e, (PrinterError, PermissionError))
                                          else tr(REACH_REASONS["failed"]), **cloudlink.describe(e, client)})
                if screen and now >= self.screen_at:
                    with self._bound(gen, client, target):
                        self._push_screen()
                time.sleep(0.2)
            except Exception as e:   # never let the monitor die: the page would get no status again until a restart
                self.log("u1control: monitor round failed: %s\n%s" % (e, traceback.format_exc()))
                time.sleep(STATUS_RETRY)

    def _push_status(self):
        gen, client, target = self._snapshot()
        if client is None:
            raise PrinterError(tr(NO_U1))
        with self._bound(gen, client, target):
            with self.lock:
                check = (self.firmware["kind"] == "unknown" and not self.firmware_sure) or (
                    not self.firmware_sure and time.monotonic() >= self.firmware_retry_at)
            if check:
                self.cmd_connect()
            with self.lock:
                standby_epoch = self.standby_epoch
            status = client.query({**u1.STATUS_OBJECTS, **self._w7_objects()})   # {} on stock and paxx12
            if not self._current(gen):
                return   # the target changed while we were asking: this answer is about the old printer
            ace_absent = self._ace_absent(client, status)
            view = u1.with_ace_labels(u1.summarize(status), client)
            view["busy"] = u1.machine_busy(view)
            view["read_only"] = tr(snapcloud.READ_ONLY) if getattr(client, "read_only", False) else ""   # why controls are off
            # Snapmaker Cloud: no camera or touchscreen (the U1's own web server); the cards say so instead of waiting
            view["lan_only"] = tr(cloudlink.LAN_ONLY) if getattr(client, "remote", False) is True else ""
            view["spool_ids"] = u1._dict(status.get("print_task_config")).get("filament_spool_id")
            view["estimated_time"] = self._estimate(client, view["filename"])
            view["left"] = u1.time_left(view)
            # Spoolman and the ledger follow the status; their failure is theirs, never "the printer is offline"
            for name, step in (("cloud links", lambda: self._move_cloud_links(view["heads"], gen)),
                               ("spool follow", lambda: self._spoolman_follow(view, gen)),
                               ("location mirror", lambda: self._mirror_locations(view.get("spool_ids"), gen)),
                               ("usage ledger", lambda: self._observe_jobs(target, view)),
                               ("wave7", lambda: self._w7_poll(client, gen, status))):
                try:
                    step()
                except Exception as e:
                    self._step_failed(name, e, gen)
            with self.lock:
                if self.closed or gen != self.generation:
                    return
                try:
                    self._tl_observe(target, status, view, time.monotonic())
                except Exception as e:
                    self._step_failed("swap times", e, gen)
                view["bindings"] = {str(k): v for k, v in self.bindings.items()}
                view["firmware"] = dict(self.firmware)
                view.update(self._wave7_view())
                view["features"] = u1.features(self.gcode_cmds)
                view["job_id"] = self.print_runs.observe((target.host, target.api_key), view)
                view["standby"] = self._standby_view(status, gen, client, target, standby_epoch, ace_absent)
                self.last_view, self.last_state = view, view["state"]
            self._rfid_follow(view, gen)
            if self._current(gen):
                self.publish({"type": "status", "data": view})

    def _observe_jobs(self, target, view):
        for job, outcome in self.ledger.observe(target.job_ident, view["state"], view["filename"]):
            self._settle(job, outcome)

    def _step_failed(self, name, e, gen):
        """A step after the status read failed: logged with its traceback, said once while it repeats."""
        if self.step_errors.get(name) != str(e):
            self.step_errors[name] = str(e)
            self.log("u1control: %s failed: %s\n%s" % (name, e, traceback.format_exc()))
            self._notice(tr("U1 Control: a Spoolman or print ledger step failed (%s); the printer status goes on.") % e,
                         gen)

    def cmd_bed_mesh(self):
        """Read the active mesh's measured points without starting a calibration."""
        status = self._client().query({"bed_mesh": ["probed_matrix", "mesh_min", "mesh_max", "profile_name"]})
        self._ctx()   # a reply from the previously selected printer must not reach the page
        mesh = status.get("bed_mesh") or {}
        points = mesh.get("probed_matrix")
        if not isinstance(points, list) or len(points) < 2 or not isinstance(points[0], list):
            return None
        width = len(points[0])
        if width < 2 or not all(isinstance(row, list) and len(row) == width and
                                all(type(z) in (int, float) and math.isfinite(z) for z in row)
                                for row in points):
            return None
        lo, hi = mesh.get("mesh_min"), mesh.get("mesh_max")
        if not all(isinstance(pair, list) and len(pair) == 2 and
                   all(type(v) in (int, float) and math.isfinite(v) for v in pair) for pair in (lo, hi)):
            return None
        size = [end - start for start, end in zip(lo, hi)]
        if not all(math.isfinite(v) and v > 0 for v in size):
            return None
        result = {"points": points, "origin": lo, "size": size}
        if isinstance(mesh.get("profile_name"), str) and mesh["profile_name"]:
            result["profile"] = mesh["profile_name"]
        return result

    def _estimate(self, client, filename):
        """The slicer's estimated_time of filename (file metadata), or None; asked once per file."""
        if not filename:   # idle: the last print's estimate is no longer this one's
            self.job_estimate = (None, None)
            return None
        if self.job_estimate[0] == filename:
            return self.job_estimate[1]
        if getattr(client, "read_only", False) is True:   # Snapmaker Cloud: no file metadata that way
            return None
        try:
            est = (client.metadata(filename.lstrip("/")) or {}).get("estimated_time")
        except (PrinterError, OSError, ValueError, AttributeError) as e:   # file gone, or not a print file
            self.log("u1control: estimated time of %s not read (%s)" % (filename, e))
            if not getattr(e, "status", None):
                return None   # no answer: asked again with the next status
            est = None
        self.job_estimate = (filename, est)
        return est

    def _status_failed(self, gen):
        """The printer stopped answering: check its firmware again once it is back (it may have been reflashed)."""
        with self.lock:
            if gen == self.generation:
                self.firmware_sure, self.firmware_retry_at = False, 0.0
                self.standby_confirmation = None
                self.standby_epoch = object()
                if self.target:
                    self.print_runs.observe((self.target.host, self.target.api_key), None)

    def _rfid_follow(self, view, gen):
        """Publish once when a toolhead reads a different tag than before (not on the first status)."""
        tags = view["rfid"]
        with self.lock:
            if gen != self.generation:
                return
            previous, self.last_rfid = self.last_rfid, [u1.rfid_signature(t) for t in tags]
        if previous is None:
            return
        changed = [t for t, sig in enumerate(self.last_rfid) if sig != previous[t] and tags[t]]
        if changed:
            self.publish({"type": "rfid", "heads": changed, "tags": tags})

    def cmd_snapshot(self):
        """Save the camera picture on screen (the last one shown, at most SNAPSHOT_MAX_AGE s old; asked from the printer
        while the page plays its video) to the download folder as '<printer> <date time>.jpg', never replacing a file.
        Returns the saved path."""
        _, client, target = self._ctx()
        data, at = self.camera.picture(client) or (None, -math.inf)
        if time.monotonic() - at > SNAPSHOT_MAX_AGE:
            if not self.camera.streaming(client):
                raise PrinterError(tr("no recent camera picture: start the camera first"))
            with self.lock:
                cam = self.camera_id
            data = snapshot(client, ext_snapshot(wave7.CAMERAS[cam]))
        name = _local_name("%s %s.jpg" % (target.name.replace("/", "_"), time.strftime("%Y-%m-%d %H-%M-%S")))
        path, out = _new_file(download_folder(), name)
        with out:
            out.write(data)
        return path

    def _push_screen(self):
        """Extended Firmware remote screen: publish the touchscreen PNG when it changed."""
        self.screen_at = time.monotonic() + SCREEN_INTERVAL
        if self.firmware["kind"] != "extended":
            return
        gen = (getattr(self._op, "ctx", None) or self._snapshot())[0]
        try:
            gen, client, _ = self._ctx()
            if self.screen_mode_due:
                self.screen_mode_due = False
                self._screen_mode(client, gen)
            data, _ = client.raw("GET", EXT_SCREEN, headers=NO_CACHE, timeout=4)
            if data[:8] != b"\x89PNG\r\n\x1a\n":
                raise PrinterError(tr("remote screen is off: turn on Remote Screen in Settings > Firmware"))
        except Exception as e:   # the screen has its own error and retry: it must never stop the monitor thread
            self.screen_at = time.monotonic() + SCREEN_RETRY
            self.screen_digest = None
            if self._current(gen):
                self.publish({"type": "screen_error", "error": str(e)})
            return
        digest = hashlib.sha1(data).digest()
        if digest == self.screen_digest or not self._current(gen):
            return
        self.screen_digest = digest
        self.publish({"type": "screen", "image": "data:image/png;base64," + base64.b64encode(data).decode()})

    # ------------------------------------------------------------------ spoolman

    def _spoolman(self):
        gen, client, target = self._ctx()
        with self.lock:
            if self.spoolman is not None and self.spoolman_gen == gen:
                return self.spoolman
        url = self._spoolman_url(target)
        smc = sm.Spoolman(url, client)
        try:
            smc.connect()
        except sm.SpoolmanError:
            # "none" only on the printer's clear answer; no answer leaves it unknown.
            if not url and smc.printer_spoolman is False:
                with self.lock:
                    if gen == self.generation:
                        self.spoolman_link = "none"
            raise
        with self.lock:
            if gen == self.generation:
                self.spoolman, self.spoolman_gen = smc, gen
                self.spoolman_link = "moonraker" if smc.via_moonraker else "direct"
        return smc

    def _spoolman_url(self, target):
        """target's Spoolman address; none set here: the one Spooler uses, if it runs ("" without either)."""
        return target.spoolman_url or self.spooler_spoolman()

    def _spoolman_follow(self, view, gen):
        """Keep toolhead bindings in sync when a head's filament changes on the printer. Only a full read of the heads
        is a reference (a partial one keeps the last good one), and a stock head is never written here: each write
        resets its pressure advance and the status cannot prove a change already did (#313)."""
        heads = view["heads"]
        with self.lock:
            if gen != self.generation or view.get("heads_read") is not True:
                return
            target, kind = self.target, self.firmware["kind"]
            spool_link = kind == "extended" and isinstance(view.get("spool_ids"), list)
            if self.last_heads is not None and not spool_link and (
                    time.monotonic() < self.follow_retry_at or u1.machine_busy(view)):
                # backing off after a failure, or the U1 is printing / loading: never write a head then (the manual
                # bind needs an idle U1 too). The change stays pending (last_heads kept) until it can go.
                return
            previous, self.last_heads = self.last_heads, heads
            # ponytail: with no address set, Spooler's file is read under the lock on each status; cache it if that shows
            if not target or (kind != "extended" and self.spoolman_link != "moonraker"
                              and not self._spoolman_url(target)):
                return   # no Spoolman: none set here or in Spooler, and the printer's Moonraker links none
            if kind == "extended" and isinstance(view.get("spool_ids"), list):
                self.bindings = {t: sid for t, sid in enumerate(view["spool_ids"]) if sm.valid_spool_id(sid)}
                return  # SpoolLink owns the binding on extended firmware
            if previous is None or not target.spoolman_auto or getattr(self.client, "read_only", False) is True:
                return   # Snapmaker Cloud: never a head write
            changed = [t for t in range(u1.TOOLHEADS) if sm.head_changed(previous[t], heads[t])
                       and not self._is_own_write(t, heads[t])]
        # Never overwrite a head that carries an RFID tag or is an official spool: that would destroy the
        # tag's data and the head's flow calibration. Automatic writes never use FORCE=1.
        changed = [t for t in changed if not heads[t]["official"] and not view["rfid"][t]]
        if not changed:
            return
        try:
            self.cmd_spools()
            for t in changed:
                with self.lock:
                    if gen != self.generation:
                        return
                    if self.ambiguous_spools:
                        # A hidden duplicate may be the closest match. Retry after a clean read.
                        raise sm.SpoolmanError(tr("unreadable (%s)") % "/v1/spool")
                    bound = next((s for s in self.spools if s["id"] == self.bindings.get(t)), None)
                    taken = set(self.bindings.values())
                    spools = list(self.spools)
                if not heads[t]["loaded"]:
                    continue  # removed: keep the binding until a new spool shows up
                if bound and sm.match_score(heads[t], bound) is not None and sm.match_score(heads[t], bound) < SAME_SPOOL:
                    continue  # still the same spool
                pick = sm.best_spool(heads[t], spools, exclude=taken, others=target.others)
                if pick:
                    self._bind(t, pick, state=heads[t], auto=True)
                    kept = kind != "extended" and target.spoolman_write_printer and not sm.head_shows(heads[t], pick)
                    self._notice(tr(KEPT_HEAD if kept else "T%d now uses Spoolman spool %s")
                                 % (t + 1, usage.spool_name(pick)), gen)
            with self.lock:
                if gen == self.generation:
                    self.follow_wait, self.follow_retry_at = 0.0, 0.0   # works again: next failure is said again
        except (PrinterError, sm.SpoolmanError) as e:
            with self.lock:
                if gen != self.generation:
                    return
                self.last_heads = previous   # retry this change once the back-off is over
                first = not self.follow_wait
                self.follow_wait = min(FOLLOW_RETRY_MAX, self.follow_wait * 2 or FOLLOW_RETRY)
                self.follow_retry_at = time.monotonic() + self.follow_wait
            if first:   # said once; later failures of the same outage stay quiet until it works again
                self._notice(str(e), gen)

    def _mirror_locations(self, ids, gen):
        """Mirror unique confirmed transitions; only clear a previously observed vacated id.
        Missing data is not an unload. No inferred orphan cleanup, and no assignment rights
        survive a read outage, back-off, or a newer printer snapshot. A known-baseline failed
        write may retry while that exact snapshot and captured location still match.
        """
        with self.lock:
            target = self.target if gen == self.generation else None
            if target is None:
                return
            if not target.spoolman_mirror_location or (self.spoollink or {}).get("mirror_location"):
                # off, or SpoolLink mirrors the location itself on this printer: the two must never both write it
                self.mirrored = None
                self.mirror_assign, self.mirror_clear, self.mirror_settled = {}, {}, {}
                self.mirror_wait, self.mirror_retry_at = 0.0, 0.0
                return
            if self.firmware["kind"] != "extended" or not isinstance(ids, list) or len(ids) != u1.TOOLHEADS \
                    or any(type(sid) is not int or sid < 0 for sid in ids):
                return
            now, old = tuple(ids), self.mirrored
            counts = {sid: now.count(sid) for sid in now if sid}
            unique = {sid: t for t, sid in enumerate(now) if sid and counts[sid] == 1}
            changed = now != old
            fresh = {}
            if changed:
                self.mirror_assign, self.mirror_clear = {}, {}   # retries belong only to this latest snapshot
                self.mirror_settled = {sid: t for sid, t in self.mirror_settled.items() if sid in now}
                for sid, t in unique.items():
                    if old is None or old[t] != sid or (old.count(sid) > 1 and self.mirror_settled.get(sid) != t):
                        fresh[sid] = t
                if old is not None:
                    for t, sid in enumerate(old):
                        if sid and old.count(sid) == 1 and sid not in now:
                            self.mirror_clear[sid] = t
                # the very first snapshot is the baseline only once Spoolman was read for it (or nothing needs a
                # read): a Spoolman still starting would otherwise skip the first synchronization for good (U1-045)
                if old is not None or not fresh:
                    self.mirrored = now
            self.mirror_clear = {sid: t for sid, t in self.mirror_clear.items()
                                 if sid not in now and (not now[t] or counts[now[t]] == 1)}
            if time.monotonic() < self.mirror_retry_at:
                return   # no captured baseline: fresh assignments are deliberately not queued
            if not fresh and not self.mirror_assign and not self.mirror_clear:
                return
        slots = [(sm.LOCATION_FMT % (target.name, t + 1))[:64] for t in range(u1.TOOLHEADS)]
        keys = [sm._location_key(slot) for slot in slots]
        try:
            smc = self._spoolman()
            unique_rows = sm.unique_active_spools(smc.spools(), strict=True)
            listed = {sid: sm._location_key(s.get("location")) for sid, s in unique_rows.items()}
            with self.lock:
                if gen == self.generation and self.target is target and self.mirrored is None and old is None:
                    self.mirrored = now   # U1-045: the first snapshot's read answered, so it is the baseline now
                if gen != self.generation or self.target is not target or self.mirrored != now:
                    return
                for sid, t in fresh.items():
                    if sid in listed:
                        self.mirror_assign[sid] = (t, listed[sid])
            for sid, t in list(self.mirror_clear.items()):
                with self.lock:
                    if gen != self.generation or self.target is not target or self.mirrored != now:
                        return
                if listed.get(sid) == keys[t]:
                    smc.set_location(sid, "")
                self.mirror_clear.pop(sid, None)
            for sid, (t, expected) in list(self.mirror_assign.items()):
                with self.lock:
                    if gen != self.generation or self.target is not target or self.mirrored != now:
                        return
                if listed.get(sid) == expected and expected != keys[t]:
                    smc.set_location(sid, slots[t])
                self.mirror_assign.pop(sid, None)
                self.mirror_settled[sid] = t
        except (PrinterError, sm.SpoolmanError) as e:
            with self.lock:
                if gen != self.generation:
                    return
                first = not self.mirror_wait
                self.mirror_wait = min(FOLLOW_RETRY_MAX, self.mirror_wait * 2 or FOLLOW_RETRY)
                self.mirror_retry_at = time.monotonic() + self.mirror_wait
            if first:
                self.log("u1control: Spoolman locations not mirrored yet (tried again later): %s" % e)
            return
        with self.lock:
            if gen == self.generation:
                self.mirror_wait, self.mirror_retry_at = 0.0, 0.0

    def _move_cloud_links(self, heads, gen):
        """Once per Snapmaker Cloud U1 (target.moved_to): the spools it holds that still sit at the printer name all
        cloud U1s shared ("<target.name> T<n>") move to its own location, then the U1 uses that one. Only a spool its
        toolhead n is loaded with (sm.cloud_moves) and no LAN printer links; each one is read again right before it
        moves, so a spool someone moved meanwhile stays put. Safe to run again (and from two windows): a moved spool
        no longer sits there. Spools it can't tell stay, and still show as links (a name ending in U1)."""
        with self.lock:
            target = self.target if gen == self.generation else None
        sn = target.serial if target is not None and target.moved_to else ""
        if not sn:
            return
        if self._moved.get(sn, 0.0) is None:   # done in this process: a target made before the setting was saved
            self._use_own(target)
            return
        if time.monotonic() < self._moved.get(sn, 0.0) or not self._spoolman_url(target) \
                or not any(h.get("loaded") for h in heads):   # no reading of the heads yet
            return
        self._moved[sn] = time.monotonic() + FOLLOW_RETRY
        old, new = target.name, target.moved_to
        try:   # on _push_status's thread: _spoolman() is this printer's
            mine = {printer_ident(snapcloud.host_for(sn)), printer_ident(snapcloud.HOST)}
            taken = {sid for ident, links in self._read_spool_cache()["bindings"].items()   # other printers' links
                     if isinstance(links, dict) and ident not in mine for sid in links.values()}
            smc = self._spoolman()
            waits = self._move_waits.get(sn, 0)
            rows = sm.unique_active_spools(smc.spools(), strict=True)
            moves = sm.cloud_moves([sm.spool_view(x) for x in rows.values()], heads, old, taken,
                                   patient=waits < MOVE_PATIENCE)
            if moves is None:
                self._move_waits[sn] = waits + 1
                return   # a head doesn't say what it holds yet
            moved = 0
            for sid, head in sorted(moves.items()):
                now = smc.spool(sid)
                if isinstance(now, dict) and sm._location_key(now.get("location")) == \
                        sm._location_key(sm.LOCATION_FMT % (old, head + 1)):
                    smc.set_location(sid, sm.LOCATION_FMT % (new, head + 1))
                    moved += 1
        except Exception as e:   # never the status loop's failure: tried again after FOLLOW_RETRY
            self.log("u1control: Spoolman locations of %s not moved yet: %s" % (new, e))
            return
        self._moved[sn] = None
        self.log("u1control: %d spool(s) moved from %s to %s" % (moved, old, new))
        if self.on_moved is not None:
            try:
                self.on_moved(sn)
            except Exception as e:   # moved again (nothing left to move) at the next start
                self.log("u1control: Spoolman location move not remembered: %s" % e)
        self._use_own(target)
        try:
            self.cmd_spools()   # the links by the new location
        except Exception as e:
            self.log("u1control: Spoolman links not read again: %s" % e)
        if moved:
            self.links_changed()
            self._notice(tr("This U1's spools now have their own Spoolman location: %s") % new, gen)

    def _use_own(self, target):
        """The cloud U1's spools moved: `target` (and the one the plugin made since, for the same U1) use its own name."""
        with self.lock:
            for t in {id(x): x for x in (target, self.target) if x is not None}.values():
                if t.serial == target.serial and t.moved_to:
                    t.name, t.moved_to = t.moved_to, ""

    def _is_own_write(self, head, state):   # caller holds self.lock
        """True once (and clears the mark) when the head now shows what _bind just wrote to it."""
        expected = self.written.pop(head, None)
        return expected is not None and expected == self._signature(state)

    @staticmethod
    def _signature(state):
        return (u1._gcode_word(state.get("vendor")).lower(), u1._gcode_word(state.get("type")).upper(),
                u1.norm_colour(state.get("colour")))

    def _bind(self, head, spool, force=False, state=None, auto=False):
        """Link `spool` to `head`. Order: the printer's head first (the step it may refuse), then the new spool's
        Spoolman location, then the old spool's. bindings change only once Spoolman has the new location; a
        failure after the first step reloads the links from Spoolman and says what is left half done. state: the
        head's record as just read; a stock head that already shows the spool is not written again (each write
        resets its pressure advance, #313). auto: the automatic follow, which never writes a stock head."""
        smc = self._spoolman()
        gen, _, target = self._ctx()
        with self.lock:
            extended = self.firmware["kind"] == "extended"
            previous = self.bindings.get(head)
            if any(s["id"] == previous and sm.on_other_printer(s.get("location"), target.others) for s in self.spools):
                previous = None   # another printer took it meanwhile: its location is not ours to clear
        if extended:
            if not self._spoollink_assign(head, spool["id"]):
                self._client().gcode(sm.filament_command_for(head, spool, True, force))
            self._set_binding(gen, head, spool["id"])
            return   # spoolman_mirror_location: _mirror_locations copies it once the printer reports it
        wrote = False
        if target.spoolman_write_printer and not auto and not sm.head_shows(state, spool, force):
            self._client().gcode(sm.filament_command_for(head, spool, False, force))
            wrote = True
            with self.lock:   # the next status shows this write; the change detector must not rebind on it
                self.written[head] = self._signature({"vendor": spool["vendor"], "type": spool["material"],
                                                      "colour": spool["colour"] or "#FFFFFF"})
        try:
            self._ctx()
            smc.set_location(spool["id"], sm.LOCATION_FMT % (target.name, head + 1))
        except (PrinterError, sm.SpoolmanError) as e:
            self._reconcile()
            raise sm.SpoolmanError(
                tr("T%d now shows that filament, but Spoolman did not record spool %s on T%d (%s); links reloaded "
                   "from Spoolman") % (head + 1, usage.spool_name(spool), head + 1, e) if wrote else
                tr("Spoolman did not record spool %s on T%d (%s); links reloaded from Spoolman")
                % (usage.spool_name(spool), head + 1, e)) from e
        self._set_binding(gen, head, spool["id"])
        if previous and previous != spool["id"]:
            try:
                self._ctx()
                if _on_head(smc, previous, head, target):
                    smc.set_location(previous, "")
            except (PrinterError, sm.SpoolmanError) as e:
                self._reconcile()
                raise sm.SpoolmanError(tr("spool %s is linked to T%d, but spool %s still lists T%d in Spoolman (%s); "
                                       "clear its location there") % (usage.spool_name(spool), head + 1,
                                                                      usage.spool_name(self.cached_spool(previous)), head + 1, e)) from e

    def _set_binding(self, gen, head, spool_id):
        with self.lock:
            if gen == self.generation:
                self.bindings = {h: s for h, s in self.bindings.items() if s != spool_id and h != head}
                self.bindings[head] = spool_id
        self.links_changed()
        self.save_spool_cache()

    def _reconcile(self):
        try:
            self.cmd_spools()
        except (PrinterError, sm.SpoolmanError) as e:
            self.log("u1control: re-reading Spoolman failed: %s" % e)

    # ------------------------------------------------------------------ commands

    def cmd_connect(self):
        gen, client, target = self._ctx()
        info = client.info() or {}
        status, conclusive = ext.Extended(client).probe()
        caps = self._optional("capabilities", lambda: ext.Extended(client).capabilities()) if status is not None else None
        firmware = u1.detect_firmware(info, status, caps)
        # only a printer whose capabilities answered (ForgeU1) is asked for its own parts: paxx12 and stock get nothing new
        extras = self._wave7_probe(client, caps) if firmware["kind"] == "extended" and isinstance(caps, dict) else {}
        if getattr(client, "read_only", False) is True and not firmware["version"]:   # Snapmaker Orca's: no version
            firmware = {"kind": "unknown", "version": ""}
        commands = self._commands(client)
        sure = conclusive or firmware["kind"] == "extended"
        with self.lock:
            if gen != self.generation:
                raise PrinterError(tr(STALE))
            if sure or self.firmware["kind"] != "extended":   # no answer never turns Extended back into stock
                self.firmware = firmware
                self.capabilities = caps
                self._w7, self._w7_at, self._w7_gone = {}, {}, {}   # read again for what it lists now
                self.spoollink = extras.get("spoollink")
                self.cameras = extras.get("cameras") or ["internal"]
                self.screen_view_only = extras.get("view_only") is True
                if self.camera_id not in self.cameras:
                    self.camera_id = "internal"
            self.firmware_sure = sure or self.firmware["kind"] == "extended"
            self.firmware_retry_at = time.monotonic() + FIRMWARE_RETRY
            self.gcode_cmds = commands
            firmware = dict(self.firmware)
        return {"address": client.address, "firmware": firmware, "hostname": info.get("hostname"),
                "klipper_state": info.get("state"), "printer": target.name, "generation": gen,
                # Snapmaker Cloud: known before the first status, so nothing asks the U1's web server meanwhile
                "lan_only": tr(cloudlink.LAN_ONLY) if getattr(client, "remote", False) is True else "",
                "limits": {"hotend": HOTEND_MAX, "bed": BED_MAX}, **self._wave7_view()}

    # bloodf Extended Firmware (Wave 7) ------------------------------------------------------------------

    def _optional(self, name, fn, default=None):
        """A Wave 7 probe: whatever goes wrong, the printer works as before (logged, never raised)."""
        try:
            return fn()
        except Exception as e:
            self.log("u1control: %s not read: %s" % (name, e))
            return default

    def _wave7_probe(self, client, caps):
        """SpoolLink, the cameras and the remote screen's mode: each None / its default where the firmware lacks it."""
        webcams = None
        if not isinstance((caps or {}).get("cameras"), list) and getattr(client, "remote", False) is not True:
            webcams = self._optional("webcams", lambda: client.request("GET", "/server/webcams/list", timeout=4))
        return {"spoollink": self._optional("spoollink", lambda: wave7.spoollink_status(client)),
                "cameras": wave7.cameras(caps, webcams),
                "view_only": self._optional("screen mode", lambda: wave7.screen_view_only(client, caps), False)}

    def _wave7_view(self):
        """What the page reads of Wave 7 (the connect answer and every status)."""
        with self.lock:
            caps = self.capabilities
            return {"capabilities": caps, "spoollink": self.spoollink, "cameras": list(self.cameras),
                    "camera": self.camera_id, "screen_view_only": self.screen_view_only,
                    "camera_controls": wave7.has_feature(caps, "camera_controls"), **self._w7_view()}

    def _screen_mode(self, client, gen):
        if not isinstance(self.capabilities, dict):   # paxx12: no /screen/mode to ask
            return
        view_only = self._optional("screen mode", lambda: wave7.screen_view_only(client, self.capabilities), False)
        with self.lock:
            if gen == self.generation:
                self.screen_view_only = view_only

    def _spoollink_assign(self, head, spool_id):
        """True once SpoolLink took the link (POST /server/spoollink/assign); False where the printer has no such
        endpoint (paxx12, an older bloodf): the caller sends SET_SPOOL_ID."""
        with self.lock:
            supported = (self.spoollink or {}).get("assign_supported") is True
        return supported and wave7.spoollink_assign(self._client(), head, spool_id)

    def cmd_select_camera(self, camera):
        """Show the internal camera or the USB one (Extended Firmware /webcam2/), where the printer serves both."""
        with self.lock:
            if camera not in self.cameras:
                raise ValueError(tr("this camera is not on the printer"))
            self.camera_id = camera   # part of the camera's key (_camera_want): its sources start again on that one
        self.camera.wake()
        return {"camera": camera}

    def cmd_camera_controls(self, camera, values=None):
        """The camera's picture controls (GET), or set them (values: see wave7.camera_controls)."""
        with self.lock:
            supported = wave7.has_feature(self.capabilities, "camera_controls")
        if not supported or camera not in self.cameras:
            raise PrinterError(tr("not supported by this firmware"))
        return wave7.camera_controls(self._client(), camera, values)

    def cmd_unlock_exhaust(self):
        """Hand the exhaust fan back to the purifier's mode (SET_PURIFIER EXHAUST_LOCK=0, bloodf Extended)."""
        purifier = u1.summarize(self._client().query(u1.STATUS_OBJECTS))["purifier"]   # safe mid-print: back to automatic
        if not purifier["exhaust_override"]:
            raise ValueError(tr("nothing to change"))
        return self._gcode("SET_PURIFIER EXHAUST_LOCK=0")

    def _gcode(self, script):
        self._client().gcode(script, timeout=600)
        return True

    def cmd_gcode(self, script):
        """Console: send, then read back the printer's replies logged since (Moonraker's gcode store)."""
        script = str(script or "").strip()
        if not script:
            raise ValueError(tr("empty command"))
        client = self._client()
        try:
            since = (self._gcode_store(client, 1) or [{}])[-1].get("time", 0.0)
        except (PrinterError, OSError, ValueError, AttributeError) as e:
            since, why = None, str(e)
        client.gcode(script, timeout=600)
        if since is None:
            return {"ok": True, "output": [], "note": tr("printer replies unavailable (%s)") % why}
        try:
            entries = self._gcode_store(client, GCODE_STORE_COUNT)
        except (PrinterError, OSError, ValueError) as e:
            return {"ok": True, "output": [], "note": tr("printer replies unavailable (%s)") % e}
        return {"ok": True, "output": _console_lines(entries, since),
                "note": tr("replies the printer logged since this command; other clients' messages can show up too")}

    @staticmethod
    def _gcode_store(client, count):
        if getattr(client, "remote", False) is True and hasattr(client, "ws_call"):   # Snapmaker Cloud: JSON-RPC, no HTTP
            result = client.ws_call("server.gcode_store", {"count": count}) or {}
        else:
            result = client.request("GET", "/server/gcode_store", {"count": count}) or {}
        entries = result.get("gcode_store") if isinstance(result, dict) else None
        if not isinstance(entries, list):
            raise ValueError(tr("unexpected gcode store answer"))
        return [e for e in entries if isinstance(e, dict)]

    def cmd_pause(self):
        return self._client().pause()

    def cmd_resume(self):
        return self._client().resume()

    def cmd_cancel(self, job=None):
        gen, client, target = self._ctx()

        def latest(consume=None):
            with self.lock:
                if gen == self.generation and client is self.client:
                    return self.print_runs.latest((target.host, target.api_key), consume)
                return None

        return cancel_confirmed(client, job, latest)

    def cmd_emergency_stop(self):
        return self._client().emergency_stop()

    def cmd_firmware_restart(self):
        # After an emergency stop the state is "shutdown" (not busy): only a running print is protected.
        self._refuse_while_printing(tr("the U1 is busy (%s); %s would end the print. Try again once it has finished."),
                                    tr("restarting the firmware"))
        return self._client().firmware_restart()

    def cmd_light(self, on):
        return self._gcode("SET_LED LED=cavity_led WHITE=%d SYNC=0" % (1 if on else 0))

    def cmd_temperature(self, heater, target):
        target = max(0, min(int(target), HOTEND_MAX))
        if heater == "bed":
            return self._gcode("M140 S%d" % min(target, BED_MAX))
        return self._gcode("M104 T%d S%d" % (_head(heater), target))

    def cmd_speed(self, percent):
        return self._gcode("M220 S%d" % max(10, min(int(percent), 300)))

    def cmd_purifier(self, mode):
        if mode == "idle":
            return self._gcode("SET_PURIFIER_MODE MODE=0")
        if mode not in u1.PURIFIER:
            raise ValueError(tr("bad purifier mode"))
        return self._gcode(u1.PURIFIER[mode])

    def cmd_preferences(self, prefs):
        """Toggle the printer's print preferences outside a print (as the touchscreen does)."""
        prefs = prefs or {}
        if "unload_when_done" in prefs:
            raise ValueError(tr("Unload when done is chosen for each print, per toolhead, in the U1 print setup pop-up"))
        self._require_idle()
        lines = u1.preference_commands(u1.clean_prefs(prefs, self._commands(self._client())))
        if not lines:
            raise ValueError(tr("nothing to change"))
        return self._gcode("\n".join(lines))

    def cmd_cover_fan(self, fan, percent):
        """Set a top-cover fan (exhaust or inner/recirculation) now, when the printer has SET_PURIFIER."""
        if "SET_PURIFIER" not in self._commands(self._client()):
            raise ValueError(tr("not supported by this firmware"))
        view = self._require_idle()
        purifier = view.get("purifier") or {}
        return self._gcode(u1.cover_fan_command(fan, percent, purifier.get("mode"), purifier.get("exhaust_lock") is True))

    def cmd_fan(self, fan, percent):
        """Set the part cooling fan or the aux cooling fan now (Temperatures & fans), on an idle U1 only."""
        line = u1.fan_command(fan, percent)
        self._require_idle()
        return self._gcode(line)

    @staticmethod
    def _commands(client):
        """The printer's G-code command list; empty when it can't be read, so the extra options stay off."""
        try:
            return client.gcode_commands()
        except PrinterError:
            return frozenset()

    # toolheads -----------------------------------------------------------

    def cmd_set_filament(self, head, vendor, type, colour, sub_type="Basic", force=False, reset_pa=False,
                         one_colour=False):
        """force=True (FORCE=1) only after the page confirmed overwriting an official or RFID-tagged head. reset_pa=True:
        the user confirmed that the write resets the head's pressure advance (#313). A head showing several colours keeps
        them all when `colour` is its main colour, unless one_colour=True (the user picked a colour); another colour
        writes that one alone. A write that would change nothing is not sent: {"written": False, "note"}."""
        head = _head(head)
        view = self._require_idle()
        _check_tag(view, head, force)
        if reset_pa is not True:
            raise PrinterError(tr("Writing spool %s to T%d resets its pressure advance; confirm it first")
                               % (" ".join(str(x) for x in (vendor, type)), head + 1))
        if not view["heads_read"]:   # a partial read hides the head's colours (#313)
            raise PrinterError(tr("unreadable (%s)") % "print_task_config")
        state, c = view["heads"][head], u1.norm_colour(colour) or "#FFFFFF"
        keep = one_colour is not True and len(state["colours"]) > 1 and c == state["colour"]
        if u1.head_holds(state, vendor, type, sub_type, state["colours"] if keep else [c]):
            return {"written": False, "note": tr("nothing to change")}
        return self._gcode(u1.filament_config_command(head, vendor, type, sub_type, c, bool(force), keep_colours=keep))

    def cmd_load(self, head):
        head = _head(head)
        self._require_idle()
        return self._gcode(u1.load_command(head))

    def cmd_unload(self, head):
        head = _head(head)
        self._require_idle()
        return self._gcode(u1.unload_command(head))

    def cmd_unload_many(self, heads):
        """Unload several toolheads one after another, as the screen does (u1.unload_batch)."""
        return self._feed_many(heads, u1.unload_batch, u1.unload_command)

    def cmd_load_many(self, heads):
        """Load several toolheads (filament waiting at their inlets) one after another, as the screen does."""
        return self._feed_many(heads, u1.load_batch, u1.load_command)

    def _feed_many(self, heads, batch, single):
        """The screen's AUTO_FEEDING_BATCH for the heads in order. The batch is always ended, also after a failed
        step, so no nozzle is left hot. A firmware without the batch macro gets the single commands in turn."""
        order = []
        for value in heads or []:
            head = _head(value)
            if head not in order:
                order.append(head)
        if not order:
            raise ValueError(tr("no toolhead chosen"))
        order.sort()
        self._require_idle()
        if u1.BATCH_MACRO not in self.gcode_cmds:
            for head in order:
                self._gcode(single(head))
            return {"ok": True, "heads": order, "batch": False}
        start, steps, end = batch(order)
        client = self._client()   # the end goes to this printer even when another one is picked meanwhile
        self._gcode(start)
        try:
            for lines in steps:
                for line in lines:
                    self._gcode(line)
        finally:
            try:
                client.gcode(end, timeout=600)
            except Exception as error:   # the step's own error matters more
                self.log("u1control: feeding batch: ending it failed: %s" % error)
        return {"ok": True, "heads": order, "batch": True}

    def cmd_park(self, head):
        """Put toolhead `head` back in its dock (the screen's park), e.g. after a manual bed mesh left it picked up."""
        head = _head(head)
        view = self._require_idle()
        # PARK_EXTRUDER homes before it checks the carriage, so a stale card must not send it for a docked head
        if not view["extruders"][head]["picked"]:
            raise PrinterError(tr("T%d is not on the carriage") % (head + 1))
        return self._gcode(u1.park_command(head))

    @staticmethod
    def _standby_target(target):
        return (target.key(), target.serial) if target is not None else None

    def _ace_absent(self, client, status, fresh=False):
        """standby.ace_absent from the printer's object list, asked only when the ace answer is an empty placeholder
        (#311). fresh: the command path asks every time; the Dashboard reuses an answer ACE_ABSENT_SECONDS. A failed
        or unclear answer, or a client that cannot list objects, is never absence."""
        if not standby.ace_placeholder(status.get("ace")):
            return False
        now = time.monotonic()
        with self.lock:
            cached = self.ace_absence
        if not fresh and cached is not None and cached[0] is client and now < cached[1]:
            return cached[2]
        lister = getattr(client, "object_list", None)
        try:
            absent = callable(lister) and standby.ace_absent(lister())
        except Exception:
            absent = False
        with self.lock:
            self.ace_absence = (client, now + standby.ACE_ABSENT_SECONDS, absent)
        return absent

    def _standby_view(self, status, gen, client, target, epoch, ace_absent=False):
        # Called under the service lock with the epoch captured before the poll.
        reason, head, job = standby.eligibility(status, ace_absent=ace_absent)
        corner = getattr(target, "standby_corner", False) is True
        if getattr(client, "read_only", False):
            reason = "readonly"
        elif self.standby_running is not None or (gen, client) in self.standby_interrupts.values():
            reason = "busy"
        elif epoch is not self.standby_epoch or self._standby_target(target) != self._standby_target(self.target):
            return {"allowed": False, "head": None, "token": "", "cool": standby.cool(status), "reason": "unknown"}
        token = ""
        if reason:
            self.standby_confirmation = None
        else:
            now = time.monotonic()
            # With the corner move offered, X/Y homing is part of what was confirmed: homing only after its own
            # confirmation of an unhomed printer, and any homing change before the command fails safe (#304)
            xy = standby.xy_homed(status) if corner else None
            binding = (gen, client, self._standby_target(target), head, job, xy)
            saved = self.standby_confirmation
            if saved is None or saved[1] <= now or saved[2] != binding:
                saved = (secrets.token_urlsafe(24), now + standby.CONFIRM_SECONDS, binding)
                self.standby_confirmation = saved
            token = saved[0]
        motors = standby.motors(status)
        outputs_off = motors is not None and not any(motors.values()) and standby.heaters_off(status) and standby.light_off(status)
        # Unknown X/Y homing (#304): the page does not offer the corner move, and cmd_standby refuses one.
        homed = standby.xy_homed(status) if corner else None
        return {"allowed": not reason, "head": head if not reason else None, "token": token,
                "cool": standby.cool(status), "outputs_off": outputs_off, "reason": reason,
                "corner": corner and homed is not None, "corner_home": bool(token) and corner and homed is False}

    def cmd_standby(self, token=None, head=..., confirmed=False, corner=False, home=False, **extra):
        if (type(token) is not str or confirmed is not True or extra or type(corner) is not bool
                or type(home) is not bool or (home and not corner)
                or (head is not None and (type(head) is not int or not 0 <= head < u1.TOOLHEADS))):
            return standby.failure("state")
        try:
            gen, client, target = self._ctx()
        except PrinterError:
            return standby.failure("state")
        if corner and getattr(target, "standby_corner", False) is not True:
            return standby.failure("state")   # the corner move runs only while Settings offers it
        identity = self._standby_target(target)
        with self.lock:
            saved = self.standby_confirmation
            if (saved is None or saved[0] != token or saved[1] <= time.monotonic()
                    or saved[2][:4] != (gen, client, identity, head)
                    or (home and saved[2][5] is not False)   # home: only what an unhomed offer confirmed (#304)
                    or (corner and saved[2][5] is None)):   # X/Y homing unknown when offered: no corner (#304)
                return standby.failure("state")
            self.standby_confirmation = None
            epoch = self.standby_epoch = object()
            self.standby_running = epoch
            job, xy = saved[2][4], saved[2][5]

        expected_head = head
        step = "state"

        def require_current():
            with self.lock:
                if (self.closed or gen != self.generation or client is not self.client
                        or identity != self._standby_target(self.target) or self.standby_epoch is not epoch
                        or (gen, client) in self.standby_interrupts.values() or getattr(client, "read_only", False)):
                    raise standby.Blocked("state")

        def read(*, settling=False, allow_park_transition=False):
            # Park and M84 can briefly set Klipper's idle timer to Printing. Only repeat reads, never writes.
            deadline = time.monotonic() + 2
            while True:
                require_current()
                status = client.query({**u1.STATUS_OBJECTS, "gcode": ["commands"], "toolhead": standby.TOOLHEAD_FIELDS,
                                       "gcode_move": standby.GCODE_MOVE_FIELDS})
                require_current()
                absent = self._ace_absent(client, status, fresh=True)
                require_current()
                reason, attached, current_job = standby.eligibility(status, settling=settling, ace_absent=absent)
                if current_job != job or reason not in ("", "settling"):
                    raise standby.Blocked("state")
                if attached != expected_head and not (allow_park_transition and attached is None):
                    raise standby.Blocked("park" if step == "park" else "state")
                if not reason:
                    return status
                if time.monotonic() >= deadline or self._closing.wait(0.25):
                    raise standby.Blocked("state")

        def send(script, timeout=30):
            require_current()
            client.gcode(script, timeout=timeout)

        try:
            status = read()
            if time.monotonic() >= saved[1]:
                return standby.failure("state")
            if corner and standby.xy_homed(status) != xy:
                return standby.failure("state")   # homed or unhomed since the question (#304)
            if head is not None:
                step = "park"
                park = u1.park_command(head)
                if not {park, "M400"} <= standby.commands(status).keys():
                    return standby.failure(step)
                send(park, timeout=600)
                status = read(settling=True, allow_park_transition=True)
                if "M400" not in standby.commands(status):
                    return standby.failure(step)
                send("M400", timeout=600)
                expected_head = None
                read()

            step = "heaters"
            send("TURN_OFF_HEATERS")
            status = read()
            if not standby.heaters_off(status):
                return standby.failure(step)

            step = "light"
            send("SET_LED LED=cavity_led WHITE=0 SYNC=0")
            status = read()
            if not standby.light_off(status):
                return standby.failure(step)

            moved = None
            if corner:
                # Opt-in (#311): every head parked (read() holds expected_head None), heaters and light off and X/Y
                # homed, all read again now. Unhomed skips the move unless homing was confirmed on its own (#304);
                # anything unreadable stops Standby.
                step = "corner"
                status = read()
                if not standby.heaters_off(status):
                    return standby.failure("heaters")
                if not standby.light_off(status):
                    return standby.failure("light")
                plan = standby.corner(status)
                if plan == "move" and xy is False and not home:
                    # Parking can home X/Y (the U1's PARK_EXTRUDERn does when they are unhomed): a move offered to
                    # an unhomed printer still needs its own homing answer, so without it the move is skipped (#304).
                    plan = "unhomed"
                if plan == "unhomed" and home:
                    step = "home"
                    if not standby.CORNER_COMMANDS | {"G28"} <= standby.commands(status).keys():
                        return standby.failure(step)
                    send(standby.HOME_XY, timeout=600)
                    status = read(settling=True)
                    if "M400" not in standby.commands(status):
                        return standby.failure(step)
                    send("M400", timeout=600)
                    status = read()
                    if not standby.heaters_off(status):
                        return standby.failure("heaters")
                    if not standby.light_off(status):
                        return standby.failure("light")
                    plan = standby.corner(status)
                    if plan != "move":
                        return standby.failure(step)
                    step = "corner"
                if plan is None:
                    return standby.failure(step)
                moved = plan == "move"
                if moved:
                    if not standby.CORNER_COMMANDS <= standby.commands(status).keys():
                        return standby.failure(step)
                    send("G90")
                    send(standby.CORNER_MOVE, timeout=600)
                    status = read(settling=True)
                    if "M400" not in standby.commands(status):
                        return standby.failure(step)
                    send("M400", timeout=600)
                    status = read()
                    if not standby.heaters_off(status):
                        return standby.failure("heaters")
                    if not standby.at_corner(status):
                        return standby.failure(step)

            step = "motors"
            before = standby.motors(status)
            if before is None:
                return standby.failure(step)
            if any(before.values()):
                if not standby.motor_release(status):
                    return standby.failure(step)
                send("M400", timeout=600)
                status = read()
                if not standby.heaters_off(status):
                    return standby.failure("heaters")
                if not standby.light_off(status):
                    return standby.failure("light")
                ready = standby.motors(status)
                if ready is None or ready.keys() != before.keys():
                    return standby.failure(step)
                if any(ready.values()):
                    release = standby.motor_release(status)
                    if not release:
                        return standby.failure(step)
                    send(release)
                    status = read(settling=True)
                    after = standby.motors(status)
                    if after is None or after.keys() != ready.keys() or any(after.values()):
                        return standby.failure(step)
            if not standby.heaters_off(status):
                return standby.failure("heaters")
            if not standby.light_off(status):
                return standby.failure("light")
            return {"ok": True, "failed": [], **({"corner": "moved" if moved else "skipped"} if corner else {})}
        except standby.Blocked as error:
            return standby.failure(str(error))
        except Exception:
            return standby.failure(step)
        finally:
            with self.lock:
                if self.standby_running is epoch:
                    self.standby_running = None
                    self.standby_epoch = object()

    def cmd_reread_rfid(self, head):
        return self._gcode("FILAMENT_DT_UPDATE CHANNEL=%d" % _head(head))

    def cmd_screen_touch(self, x, y):
        """Tap the printer's touchscreen at framebuffer pixel (x, y) through the remote screen."""
        x, y = int(x), int(y)
        if not (0 <= x < 4096 and 0 <= y < 4096):
            raise ValueError(tr("touch outside the screen"))
        with self._touch_lock:
            self._touch(self._client(), "a=tap&x=%d&y=%d" % (x, y))
        with self.lock:
            self.screen_at = 0.0   # show the result of the tap right away
        return True

    def cmd_screen_swipe(self, points):
        """Replay a drag on the printer's touchscreen: press at the first of `points` ([x, y] pairs), move through
        the rest, release. One command, so the firmware sees the calls in order."""
        if not isinstance(points, (list, tuple)) or not 2 <= len(points) <= SWIPE_MAX_IN:
            raise ValueError(tr("touch outside the screen"))
        path = []
        for pt in points:
            if not (isinstance(pt, (list, tuple)) and len(pt) == 2
                    and all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 4096 for v in pt)):
                raise ValueError(tr("touch outside the screen"))
            path.append((pt[0], pt[1]))
        if len(path) > SWIPE_MAX_POINTS:   # thin evenly, keeping the first and last
            n = SWIPE_MAX_POINTS - 1
            path = [path[i * (len(path) - 1) // n] for i in range(n + 1)]
        client = self._client()

        def send(query):
            self._touch(client, query)
        with self._touch_lock:   # the firmware has one touch slot: one gesture at a time
            try:
                send("a=down&x=%d&y=%d" % path[0])
                for pt in path[1:]:
                    send("a=move&x=%d&y=%d" % pt)
            finally:
                try:
                    send("a=up")   # never leave the touchscreen pressed
                finally:
                    with self.lock:
                        self.screen_at = 0.0
        return True

    def _touch(self, client, query):
        """POST /screen/touch. A 403 from a remote screen turned view only (bloodf Extended) says so, and the page
        stops sending touches; any other refusal is said as it is."""
        try:
            client.raw("POST", "%s?%s" % (EXT_TOUCH, query), b"", timeout=4)
        except PrinterError as e:
            if e.status != 403 or not isinstance(self.capabilities, dict) or not wave7.screen_view_only(client):
                raise
            with self.lock:
                self.screen_view_only = True
            raise PrinterError(tr("the printer's remote screen is set to view only; turn touches on in Settings > Firmware"))

    def cmd_print_file(self, path, extruder_map=None, revision=None, bed_level=None):
        """Start a file already on the U1. A toolhead map other than the U1's own (map_left_over) starts only when
        the caller confirmed exactly that map (extruder_map: the page showed it in its question, U1-039)."""
        multiace_preflight.refuse_staged_reprint(path)
        path = _safe_path(path, (GCODE_ROOT,))
        if "/" not in path:   # the gcodes folder itself, not a file
            raise ValueError(tr("bad path %r") % path)
        self._check_file(path, revision)
        view = self._require_idle()
        live = view.get("extruder_map")
        if u1.map_left_over(view):
            if u1.multiace(view):
                raise PrinterError(tr(u1.MAP_LEFT_OVER))
            if extruder_map != live[:4]:
                raise PrinterError(tr(u1.MAP_NOT_CONFIRMED) % u1.map_text(view))
        if extruder_map is not None:
            # True and False compare equal to 1 and 0 in Python. Neither identifies a toolhead.
            if (not isinstance(live, list) or len(live) < 4 or live[:4] != extruder_map
                    or any(type(h) is not int or h not in range(u1.TOOLHEADS) for h in live[:4] + extruder_map)):
                raise PrinterError(tr("The toolhead map changed or is unavailable. Check it before printing again."))
        if type(bed_level) is not bool or view["options"].get("bed_level") is not bed_level:
            raise PrinterError(tr("Auto bed leveling changed or is unavailable. Check it before printing again."))
        return self._client().print_start(path[len(GCODE_ROOT) + 1:])

    def cmd_save_pa(self, head, *, expected_spool_id=..., expected_pa=..., expected_nozzle=...):
        """Save the requested head's current pressure advance to its linked spool, keyed by the fitted nozzle.
        Confirm the values shown on the card. Older callers supply only the head, so pin its link before the query."""
        def valid_pa(v):
            return type(v) in (int, float) and 0 <= v < 2  # the range accepted by u1.stored_pa

        confirmed = any(x is not ... for x in (expected_spool_id, expected_pa, expected_nozzle))
        if not confirmed and isinstance(head, str) and head.isdecimal():
            head = int(head)
        if type(head) is not int:
            raise ValueError(tr("bad toolhead"))
        head = _head(head)
        if confirmed and (type(expected_spool_id) is not int or expected_spool_id <= 0 or not valid_pa(expected_pa)
                          or (expected_nozzle is not ... and not isinstance(expected_nozzle, str))):
            raise ValueError(tr("invalid inputs for %s") % sm.PA_FIELD)
        with self.lock:
            gen, client, _ = self._ctx()
            if not confirmed:
                expected_spool_id = self.bindings.get(head)
            elif expected_nozzle is ... and self.last_view:
                expected_nozzle = u1._dict(u1._at(self.last_view.get("heads"), head)).get("nozzle", ...)
        changed = tr("T%d changed. Check the spool, nozzle and pressure advance before saving again.") % (head + 1)

        def check_selection():
            with self.lock:
                if gen != self.generation:
                    raise PrinterError(tr(STALE))
                bound = self.bindings.get(head)
                if type(bound) is not int or bound <= 0:
                    raise ValueError(tr("T%d has no Spoolman spool") % (head + 1))
                if bound != expected_spool_id or bound in self.ambiguous_spools:
                    raise PrinterError(changed)
                if confirmed and self.last_view is not None:  # a status update can arrive during Spoolman's reads
                    shown = u1._dict(u1._at(self.last_view.get("extruders"), head)).get("pa")
                    kind = u1._dict(u1._at(self.last_view.get("heads"), head)).get("nozzle", "")
                    if (not valid_pa(shown) or shown != expected_pa
                            or (expected_nozzle is not ... and kind != expected_nozzle)):
                        raise PrinterError(changed)
                return bound

        spool_id = check_selection()
        name = u1.EXTRUDERS[head]
        status = u1._dict(client.query({name: ["pressure_advance", "nozzle_volume_type"], "configfile": ["settings"]}))
        check_selection()
        ext_status = u1._dict(status.get(name))
        raw = ext_status.get("pressure_advance")
        value = u1._pa_value(raw) if valid_pa(raw) else None  # same rounding as the card
        nozzle = ext_status.get("nozzle_volume_type")
        config = u1._dict(status.get("configfile"))
        diameter = u1._dict(u1._dict(config.get("settings")).get(name)).get("nozzle_diameter")
        try:
            diameter = float(diameter) if not isinstance(diameter, bool) else 0
        except (TypeError, ValueError, OverflowError):
            diameter = 0
        if not valid_pa(value) or not 0 < diameter < math.inf or (nozzle is not None and not isinstance(nozzle, str)):
            raise PrinterError(tr("the U1 didn't report T%d's pressure advance or nozzle") % (head + 1))
        kind = u1.norm_nozzle(nozzle)
        if confirmed and (value != expected_pa or (expected_nozzle is not ... and kind != expected_nozzle)):
            raise PrinterError(changed)
        key = u1.pa_key(diameter, kind)
        matrix = self._spoolman().save_pa(spool_id, key, value, before_write=check_selection)
        self._reconcile()   # the page shows the stored value from the spool list
        return {"spool": spool_id, "key": key, "value": value, "pa": matrix}

    def cmd_ace_dry(self, unit, start):
        """multiACE: start or stop one unit's dryer. Only from the page's confirmed click, never while the U1 prints
        or multiACE swaps; multiACE picks the temperature and time it has set for that unit."""
        if type(unit) is not int:
            raise ValueError(tr("that filament unit can't dry"))
        if u1.ACE_DRY_PROBE not in self._commands(self._client()):
            raise ValueError(tr("not supported by this firmware"))
        view = self._require_idle()
        ace = view.get("ace")
        if not ace or ace["swapping"]:
            raise PrinterError(tr("multiACE isn't ready (off, or swapping filament)"))
        if not any(a["index"] == unit and a["connected"] and a["dryer"] for a in ace["units"]):
            raise ValueError(tr("that filament unit can't dry"))
        return self._gcode(u1.ace_dry_command(unit, bool(start)))

    def _require_idle(self):
        view = u1.summarize(self._client().query(u1.STATUS_OBJECTS))
        if u1.machine_busy(view):
            raise PrinterError(tr("the U1 is busy (%s)") % (view["machine_state"] or view["state"]).lower())
        return view

    # maintenance -------------------------------------------------------------

    def cmd_calibrate(self, kind):
        if kind not in u1.CALIBRATIONS:
            raise ValueError(tr("unknown calibration"))
        self._require_idle()
        return self._gcode(u1.CALIBRATIONS[kind])

    def cmd_power_loss(self, action):
        """Resume or discard a print interrupted by a power cut."""
        if action == "resume":
            self._require_idle()
            return self._gcode("SDCARD_PRINT_PL_RESTORE")
        if action == "discard":
            self._require_idle()
            return self._gcode("SDCARD_PRINT_PL_CLEAR_ENV")
        raise ValueError(tr("bad action"))

    # spoolman --------------------------------------------------------------

    def cmd_spools(self):
        """Spools and links from Spoolman. An empty answer clears stock-firmware links; a failed read keeps
        the last ones (and raises)."""
        gen, _, target = self._ctx()
        smc = self._spoolman()
        spools, located, ambiguous = sm.inventory(smc.spools(), target.name, target.others)
        with self.lock:
            if gen != self.generation:
                raise PrinterError(tr(STALE))
            self.spools, self.spools_fresh, self.links_cached = spools, True, False
            self.ambiguous_spools = ambiguous
            if self.firmware["kind"] == "extended":
                # SpoolLink owns these IDs even while the list cannot resolve them.
                self.bindings = {h: sid for h, sid in self.bindings.items() if sm.valid_spool_id(sid)}
            else:
                self.bindings = located
            bindings = {str(k): v for k, v in self.bindings.items()}
        self.save_spool_cache()
        return {"spools": spools, "bindings": bindings, "via": "moonraker" if smc.via_moonraker else "direct"}

    def spool_names(self, host):
        """{"<toolhead>": {"name": "Vendor Name", "colour": "#RRGGBB" | None, "colours": [...], "remaining": g | None,
        "initial": g | None}} for the heads linked to a Spoolman spool, from what the tab already read (no I/O); {} unless
        `host` is the printer the tab follows. The weights draw how full the spool is in the print setup."""
        with self.lock:
            if self.target is None or printer_ident(self.target.host) != printer_ident(host):
                return {}
            by_id = sm.unique_active_spools(self.spools)
            return {str(h): {"name": " ".join(x for x in (by_id[sid]["vendor"], by_id[sid]["name"]) if x),
                             "colour": by_id[sid].get("colour"), "colours": by_id[sid].get("colours") or [],
                             "remaining": by_id[sid].get("remaining"), "initial": by_id[sid].get("initial"),
                             "pa": by_id[sid].get("pa") or {}}
                    for h, sid in self.bindings.items() if sm.valid_spool_id(sid) and sid in by_id}

    def cmd_bind_spool(self, head, spool_id, force=False, reset_pa=False):
        """force=True sends FORCE=1 (overrides an official/RFID head); only the page's confirmed manual bind sets it.
        reset_pa=True: the user confirmed that writing the head resets its pressure advance (#313); a stock head
        that would be written is refused without it, one that already shows the spool is not written."""
        head = _head(head)
        if isinstance(spool_id, str) and spool_id.isdecimal():
            spool_id = int(spool_id)
        if not sm.valid_spool_id(spool_id):
            raise ValueError(tr("spool not found"))
        spool = self.cached_spool(spool_id)
        if spool is None:   # not in the list we hold (new in Spoolman, or no list yet): one read
            self.cmd_spools()
            spool = self.cached_spool(spool_id)
        with self.lock:
            stock = self.firmware["kind"] != "extended"
        if spool is None:
            raise ValueError(tr("spool not found"))
        state = None
        if stock and self._ctx()[2].spoolman_write_printer:
            view = self._require_idle()   # re-read right before writing the head
            if not view["heads_read"]:   # a partial read hides that the head already shows the spool (#313)
                raise PrinterError(tr("unreadable (%s)") % "print_task_config")
            _check_tag(view, head, force)
            state = view["heads"][head]
            if reset_pa is not True and not sm.head_shows(state, spool, bool(force)):
                raise PrinterError(tr("Writing spool %s to T%d resets its pressure advance; confirm it first")
                                   % (usage.spool_name(spool), head + 1))
        self._bind(head, spool, bool(force), state=state)
        with self.lock:
            return {"bindings": {str(k): v for k, v in self.bindings.items()}}

    def cmd_unbind_spool(self, head):
        """The link goes away only after the printer (Extended) or Spoolman (stock) accepted the change."""
        head = _head(head)
        gen, _, target = self._ctx()
        with self.lock:
            sid, extended = self.bindings.get(head), self.firmware["kind"] == "extended"
        if extended:
            if not self._spoollink_assign(head, 0):
                self._client().gcode("SET_SPOOL_ID CHANNEL=%d SPOOL_ID=0" % head)
        elif sid:
            smc = self._spoolman()
            if _on_head(smc, sid, head, target):
                smc.set_location(sid, "")
        self.links_changed()
        with self.lock:
            if gen == self.generation and self.bindings.get(head) == sid:
                self.bindings.pop(head, None)
        self.save_spool_cache()
        with self.lock:
            return {"bindings": {str(k): v for k, v in self.bindings.items()}}

    # extended firmware -----------------------------------------------------

    def _extended(self):
        if self.firmware["kind"] != "extended":
            raise PrinterError(tr("this needs the U1 Extended Firmware (with Advanced Mode on)"))
        return ext.Extended(self._client())

    def cmd_ext_settings(self):
        """status: [{id, title, items}] (extended.normalize_status), settings, actions: the release's own actions
        (None: it lists none, the page offers ACTIONS), source_url: the firmware's project page."""
        e = self._extended()
        status = e.status()
        with self.lock:
            source = self.firmware.get("source_url") or ""
        return {"status": ext.normalize_status(status), "settings": e.settings(), "source_url": source,
                "actions": self._optional("firmware actions", e.actions)}

    def cmd_ext_set(self, setting_id, value, inputs=None):
        e = self._extended()
        state = self._print_state()
        # the setting's own block_while_printing (bloodf Wave 7), read again now; PRINT_SAFE where it says nothing
        if state and not ext.print_safe(e.settings(), setting_id, value):
            raise PrinterError(tr("the U1 is busy (%s); changing %s restarts Klipper or reboots the printer, "
                                  "which would end the print. Try again once it has finished.") % (state, setting_id))
        return e.set(setting_id, value, inputs)

    def _action(self, e, action_id):
        """The action as the release lists it (None: it lists none, so only ACTIONS), refused when unknown."""
        listed = self._optional("firmware actions", e.actions)
        found = ext.find_action(listed, action_id) if listed is not None else None
        if found is None and (listed is not None or action_id not in ext.ACTIONS):
            raise PrinterError(tr("unsupported action %r") % action_id)
        return found or {"id": action_id, "print_safe": action_id not in ext.PRINT_ENDING_ACTIONS, "download": False}

    def cmd_ext_action(self, action_id):
        e = self._extended()
        if not self._action(e, action_id)["print_safe"]:
            self._refuse_while_printing(tr("the U1 is busy (%s); %s would end the print. Try again once it has "
                                           "finished."), action_id)
        return e.action(action_id, (action_id,))   # checked against what the release lists (_action)

    def cmd_ext_download(self, action_id):
        """Save an action's file (logs, a config backup) to the download folder, never replacing one; its path."""
        e = self._extended()
        if not self._action(e, action_id)["download"]:
            raise PrinterError(tr("unsupported action %r") % action_id)
        data, name = e.download(action_id)
        path, out = _new_file(download_folder(), _local_name(name))
        with out:
            out.write(data)
        return path

    def _print_state(self):
        """The print's state while one runs (printing, paused), else ""."""
        state = u1.summarize(self._client().query(u1.STATUS_OBJECTS))["state"]
        return state if u1.is_busy(state) else ""

    def _refuse_while_printing(self, message, what):
        """Only a print blocks it: a stuck machine state is what a restart is for."""
        state = u1.summarize(self._client().query(u1.STATUS_OBJECTS))["state"]
        if u1.is_busy(state):
            raise PrinterError(message % (state, what))




def _on_head(smc, sid, head, target):
    """The spool still sits on this printer's toolhead `head` in Spoolman right now (re-read): only then is its
    location ours to clear; another printer or window may have moved it since the list we hold was read."""
    return sm.location_score(smc.spool(sid).get("location"), target.name, head, target.others) > 0


def _check_tag(view, head, force):
    """A manual write over a head's RFID data needs the user's confirmation (force). Official spools are also
    refused by the firmware without FORCE=1; third-party tags are not, so this is the only guard for them."""
    if view["rfid"][head] and not view["heads"][head].get("official") and not force:
        raise PrinterError(tr("T%d holds an RFID-tagged spool; confirm overwriting its tag data first") % (head + 1))


def _console_lines(entries, since):
    lines, size = [], 0
    for e in entries:
        if e.get("type") != "response" or not isinstance(e.get("time"), (int, float)) or e["time"] <= since:
            continue
        text = str(e.get("message") or "")
        size += len(text)
        if size > CONSOLE_MAX_CHARS:
            lines.append(tr("… (more in the printer's console)"))
            break
        lines.append(text)
    return lines


def _head(value):
    head = int(value)
    if not 0 <= head < u1.TOOLHEADS:
        raise ValueError(tr("bad toolhead"))
    return head
