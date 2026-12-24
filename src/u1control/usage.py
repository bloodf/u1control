"""Filament use of the prints u1control sent, waiting to be booked in Spoolman (stock firmware).

A job is identified by printer (normalized address) and file path, plus an id of its own. It is booked
once its printer reports that same file printing and then complete. Every decision is taken under one
lock, so only one thread books a job. Spoolman's "use" call adds weight: a call that fails may or may not
have been applied, so it is never repeated by itself; it is listed as unconfirmed instead.

Jobs are kept in a file in the plugin's storage folder (LedgerStore), rewritten whole after every change,
so closing OrcaSlicer no longer forgets them. A toolhead's use is saved as "sending" before its Spoolman
call: one still "sending" when the file is read again (OrcaSlicer closed or crashed during the call) may
have been applied, so it becomes unconfirmed, never sent again. A job that had been seen printing is only
booked after the restart if u1control sees it printing again; seen finished, or another file, it is
unconfirmed (it can't tell that print from a later one). No API key is written to the file.
Free of the `orca` module.
"""

import hashlib
import json
import math
import os
import threading
import time
import traceback
import urllib.parse
import uuid

import extended as ext
import locks
import peers
import settings
import snapcloud
import spoolman as sm
import u1
from moonraker import PrinterError, normalize_host
from i18n import tr
JOB_POLL = 5.0                  # tracker: seconds between print_stats checks of a printer with a pending job
JOB_TTL = 3 * 24 * 3600.0       # a job that never finishes is dropped after this long
BOOKING_EXPIRED = "Spoolman usage for %s was not recorded: it waited three days for Spoolman or for that U1 to be " \
                  "chosen again. Check Spoolman."
RETRY_AFTER = 60.0              # heads not yet attempted (Spoolman unreachable before any write) retry after this
MAX_UNCONFIRMED = 20
MAX_PRINTS = 200                # confirmed prints shared with Spooler for its statistics, never for another debit
MAX_ACKNOWLEDGED = 50           # entries the user marked as checked in Spoolman, kept for audit
MAX_JOBS = 200
LEDGER_VERSION = 1
BOOKABLE_ERRORS = ("restart", "unseen")   # unconfirmed with no Spoolman call made: the user may record them from the page
ACTIVE = ("printing", "paused")
FAILED = ("cancelled", "error", "shutdown")


def job_key(filename):
    """Normalized printer path of a job: 'gcodes/Dir/Part.GCode' and 'dir/part.gcode' match; folders count."""
    path = str(filename or "").replace("\\", "/").strip().strip("/").lower()
    return path[len("gcodes/"):] if path.startswith("gcodes/") else path


def printer_ident(host):
    """One spelling per printer address: '192.168.1.5' and 'http://192.168.1.5/' are the same printer."""
    try:
        return normalize_host(host)
    except PrinterError:
        return str(host or "").strip()


class Job:
    def __init__(self, host, api_key, path, per_head, bindings=None, printer_name="", spoolman_url="", report=True,
                 now=None, job_id=None, others=()):
        self.id = job_id or uuid.uuid4().hex
        self.host, self.api_key, self.path = host, api_key, job_key(path)
        self.per_head = dict(per_head)             # toolhead -> grams still to book
        self.bindings = dict(bindings) if bindings else None   # toolhead -> spool id when sent, if known
        self.printer_name, self.spoolman_url, self.report = printer_name, spoolman_url, report
        self.others = tuple(others)   # the other printers' Spoolman location prefixes when it was sent
        self.created = time.time() if now is None else now
        self.started_at = self.finished_at = None  # observed print times, independent of retries
        self.armed = False        # seen printing this file after it was registered
        self.saw_other = False    # seen any other state or file after it was registered
        self.retry_at = None      # set when part of the job waits for a new attempt
        self.waiting_since = None  # when its booking first had to wait (JOB_TTL counts from there)
        self.restored = False     # read back from disk and not observed since
        self.sending = {}         # toolhead -> grams whose Spoolman call may be in flight
        self.booking = False      # taken out to be booked (still saved until that ends)

    @property
    def key(self):
        return (self.host, self.path)

    def to_dict(self):
        return {"id": self.id, "host": self.host, "path": self.path,
                "per_head": {str(h): g for h, g in self.per_head.items()},
                "bindings": None if self.bindings is None else {str(h): s for h, s in self.bindings.items()},
                "printer_name": self.printer_name, "spoolman_url": self.spoolman_url, "report": self.report,
                "others": list(self.others),
                "created": self.created, "started_at": self.started_at, "finished_at": self.finished_at,
                "armed": self.armed, "saw_other": self.saw_other, "retry_at": self.retry_at,
                "waiting_since": self.waiting_since,
                "sending": {str(h): g for h, g in self.sending.items()}, "booking": self.booking}

    @classmethod
    def from_dict(cls, d):
        """A job read back from disk; raises ValueError/TypeError/KeyError on a malformed entry."""
        heads = lambda m: {int(h): float(g) for h, g in (m or {}).items() if 0 <= int(h) < u1.TOOLHEADS}  # noqa: E731
        bindings = d.get("bindings")
        job = cls(str(d["host"]), "", str(d["path"]), heads(d["per_head"]),
                  {int(h): int(s) for h, s in bindings.items()} if isinstance(bindings, dict) else None,
                  str(d.get("printer_name") or ""), str(d.get("spoolman_url") or ""), bool(d.get("report", True)),
                  float(d["created"]), str(d["id"]),
                  [o for o in d["others"] if isinstance(o, str)] if isinstance(d.get("others"), list) else ())
        job.armed, job.saw_other = bool(d.get("armed")), bool(d.get("saw_other"))
        job.started_at, job.finished_at = d.get("started_at"), d.get("finished_at")
        job.retry_at = float(d["retry_at"]) if d.get("retry_at") is not None else None
        job.waiting_since = float(d["waiting_since"]) if d.get("waiting_since") is not None else None
        job.sending = heads(d.get("sending"))
        job.booking = bool(d.get("booking"))
        job.restored = True
        return job


def _receipt(record):
    """Allow only public receipt fields when restoring our private ledger, including after a downgrade."""
    def identifier(value, length):
        return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)

    def number(value):
        return type(value) in (int, float) and 0 < value < 1e12

    if not isinstance(record, dict) or not identifier(record.get("id"), 32) or not identifier(record.get("server"), 64) \
            or not identifier(record.get("job_key"), 64) or not number(record.get("started_at")) \
            or not number(record.get("finished_at")) or record["finished_at"] < record["started_at"] \
            or not isinstance(record.get("file"), str) or not isinstance(record.get("slots"), list):
        return None
    slots = [{"head": s["head"], "spool": s["spool"], "grams": s["grams"]} for s in record["slots"][:u1.TOOLHEADS]
             if isinstance(s, dict) and type(s.get("head")) is int and 0 <= s["head"] < u1.TOOLHEADS
             and type(s.get("spool")) is int and s["spool"] > 0 and number(s.get("grams"))]
    if not slots:
        return None
    text = lambda value: " ".join(value.split())[:80] if isinstance(value, str) else ""  # noqa: E731
    return {"id": record["id"], "server": record["server"], "job_key": record["job_key"],
            "started_at": record["started_at"], "finished_at": record["finished_at"], "slots": slots,
            "file": text(job_key(record.get("file")).rsplit("/", 1)[-1]), "printer": text(record.get("printer"))}


class LedgerStore:
    """The ledger file: {"version": 1, "jobs": [...], "unconfirmed": [...], "acknowledged": [...]}, replaced whole
    on every save. "acknowledged" (optional, older files have none) keeps unconfirmed entries the user marked as
    checked in Spoolman, with the time they did so: a local note only, nothing is sent to Spoolman for it."""

    def __init__(self, path, log=print):
        self.path, self.log = path, log
        self.prints = []
        self.publish_pending = False
        self.owned = None   # whether this window owns the file: the first OrcaSlicer window to open it does

    def _owner(self):
        """Only one window books the ledger's prints: another one would load and book them again in Spoolman, and
        write over the owner's file. Another window follows its prints in memory and books nothing (it couldn't
        record what it sends) until it holds the ledger itself: claim() then takes it over."""
        if self.owned is None:
            self.owned = locks.claim(self.path + ".lock")
            if not self.owned:
                self.log("u1control: another OrcaSlicer window keeps the print ledger %s; this window books its "
                         "prints once that window closes" % self.path)
        return self.owned

    def claim(self):
        """True when this window holds the ledger now; False while another window does. Cheap: no waiting."""
        if not self.owned:
            self.owned = locks.claim(self.path + ".lock")
        return self.owned

    def close(self):
        """Let the ledger's lock go (unload): a fresh load of the plugin in this process can take it again."""
        if self.owned:
            locks.release(self.path + ".lock")
        self.owned = False

    def load(self):
        """(jobs, unconfirmed, notice, acknowledged). A file that can't be read is set aside, never overwritten."""
        if not self._owner():
            return [], [], "", []
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return [], [], "", []
        except (OSError, ValueError) as e:
            return [], [], self._set_aside(tr("unreadable (%s)") % e), []
        if not isinstance(data, dict) or data.get("version") != LEDGER_VERSION:
            return [], [], self._set_aside(tr("of an unknown format")), []
        prints = data.get("prints")
        self.prints = list(filter(None, map(_receipt, prints[-MAX_PRINTS:]))) if isinstance(prints, list) else []
        self.publish_pending = bool(self.prints)
        jobs, bad = [], 0
        for entry in data.get("jobs") if isinstance(data.get("jobs"), list) else []:
            try:
                jobs.append(Job.from_dict(entry))
            except (KeyError, TypeError, ValueError, AttributeError):
                bad += 1
        raw = data.get("unconfirmed") if isinstance(data.get("unconfirmed"), list) else []
        unconfirmed = [u for u in raw if isinstance(u, dict)]
        bad_entries = len(raw) - len(unconfirmed)
        acked = data.get("acknowledged") if isinstance(data.get("acknowledged"), list) else []
        acknowledged = [u for u in acked if isinstance(u, dict)][-MAX_ACKNOWLEDGED:]
        notes = []
        if bad:
            notes.append(tr("%d unreadable job(s) in %s were skipped") % (bad, self.path))
        if bad_entries:
            notes.append((tr("%d unreadable unconfirmed entry in %s were skipped; check Spoolman for prints that "
                             "finished meanwhile") if bad_entries == 1 else
                          tr("%d unreadable unconfirmed entries in %s were skipped; check Spoolman for prints that "
                             "finished meanwhile")) % (bad_entries, self.path))
        return jobs, unconfirmed[-MAX_UNCONFIRMED:], "; ".join(notes), acknowledged

    def _set_aside(self, why):
        aside = "%s.bad-%d" % (self.path, int(time.time()))
        try:
            locks.replace(self.path, aside)
        except OSError as e:
            return tr("the print ledger %s is %s and could not be moved aside (%s); it was not used") % (self.path, why, e)
        return tr("the print ledger was %s; it was kept as %s and not used. Check Spoolman for prints that " \
               "finished meanwhile.") % (why, aside)

    def note_use(self, job, head, grams):
        """Remember only acknowledged toolhead deductions. Never share a URL, key or directory."""
        server = peers.normalize_origin(job.spoolman_url)
        sid = (job.bindings or {}).get(head)
        if not job.report or not job.finished_at or not job.path or not server or not sid or not grams:
            return
        self._remember(job.id, server, job.printer_name, job.host, job.path, job.started_at or job.created,
                       job.finished_at, head, sid, grams)

    def note_entry_use(self, entry, spool_id, now=None):
        """An unconfirmed use the user recorded in Spoolman from the page (cmd usage_book): the same receipt as
        note_use, so Spooler's statistics show the print. Spooler never sends a weight change for it."""
        now = time.time() if now is None else now
        server = peers.normalize_origin(entry.get("spoolman"))
        path, host = job_key(entry.get("file")), str(entry.get("printer") or "")
        if not server or not path or not host:
            return
        started = entry.get("started_at") or entry.get("at") or now
        self._remember(entry.get("job"), server, entry.get("printer_name") or "", host, path, started,
                       max(entry.get("at") or now, started), int(entry["head"]), int(spool_id), float(entry["grams"]))

    def _remember(self, job_id, server, printer_name, host, path, started_at, finished_at, head, sid, grams):
        digest = lambda text: hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()  # noqa: E731
        previous = next((p for p in self.prints if p["id"] == job_id), {})
        slots = [s for s in previous.get("slots", []) if s["head"] != head]
        slots.append({"head": head, "spool": sid, "grams": grams})
        record = _receipt({"id": job_id, "server": digest(server), "printer": printer_name, "file": path,
                           "job_key": digest((peers.normalize_origin(host) or host) + "\0" + path),
                           "started_at": started_at, "finished_at": finished_at, "slots": slots})
        if record:
            self.prints = ([p for p in self.prints if p["id"] != job_id] + [record])[-MAX_PRINTS:]
            self.publish_pending = True

    def _publish(self):
        if not self.publish_pending:
            return
        try:
            path = peers.peer_file(peers.data_root(self.path), peers.SELF, "prints.json")
            if path:
                peers.write_json(path, {"schema": "u1control-prints", "version": 1, "prints": self.prints})
                self.publish_pending = False
        except OSError:
            # The debit succeeded and the ledger is durable. Only the local copy needs another attempt.
            self.log("u1control: Spooler print history could not be updated, will retry on the next ledger save")

    def save(self, jobs, unconfirmed, acknowledged=()):
        """Raises OSError when the file can't be written, or another window keeps it (nothing is written then)."""
        if not self._owner():
            raise OSError(tr("another OrcaSlicer window keeps it"))
        folder = os.path.dirname(self.path) or "."
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, ".%s.%d.%d.tmp" % (os.path.basename(self.path), os.getpid(), threading.get_ident()))
        doc = {"version": LEDGER_VERSION, "jobs": [j.to_dict() for j in jobs], "unconfirmed": unconfirmed,
               "acknowledged": list(acknowledged)}
        if self.prints:
            doc["prints"] = self.prints
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            locks.replace(tmp, self.path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        self._publish()


class Ledger:
    def __init__(self, store=None):
        self.lock = threading.Lock()
        self.store = store
        self.jobs = {}
        self.unconfirmed = []     # [{"id", "at", "spool", "grams", "head", "file", "error", "job", "printer", "spoolman"}]
        self.acknowledged = []    # the same entries plus "acknowledged_at", once the user checked them in Spoolman
        self.seen = {}            # host -> time.monotonic() of the last observation
        self.keys = {}            # host -> API key fill_api_key was given: for jobs taken over from another window later
        self.save_error = ""
        self.restore_notice = ""
        self._booking = set()     # ids of unconfirmed entries the user is recording in Spoolman right now
        if store is not None:
            self._restore(*store.load())
            self._save()

    def _restore(self, jobs, unconfirmed, notice, acknowledged):
        """What the ledger file holds, added to this window's: at start, or when it takes the file over from a window
        that closed. Jobs and entries this window already has are kept as they are."""
        have = {j.id for j in self.jobs.values()}
        ids = {u.get("id") for u in self.unconfirmed + self.acknowledged}
        self.restore_notice = "; ".join(t for t in (self.restore_notice, notice) if t)
        self.acknowledged = (self.acknowledged + [u for u in acknowledged if u.get("id") not in ids])[-MAX_ACKNOWLEDGED:]
        self.unconfirmed = self.unconfirmed + [u for u in unconfirmed if not u.get("id") or u.get("id") not in ids]
        for job in (j for j in jobs if j.id not in have):
            job.api_key = job.api_key or self.keys.get(job.host, "")
            for head, grams in sorted(job.sending.items()):   # closed or crashed during this call
                self.unconfirmed.append(_unconfirmed(job, head, job.per_head.pop(head, grams), "closed"))
            job.sending = {}
            key = ("retry", job.id) if job.retry_at is not None else ("restored", job.id) if job.booking else job.key
            job.booking = False   # read back mid-booking: waits again, and restored + armed decides it
            if job.per_head and job.spoolman_url and job.report:   # nothing to book without both: drop silently
                self.jobs.setdefault(key, job)   # this window's newer send of the same file stays
        self.unconfirmed = [_with_id(u) for u in self.unconfirmed[-MAX_UNCONFIRMED:]]

    def _save(self):   # caller holds self.lock (or is __init__)
        """Write the ledger; False when it couldn't be (the change stays in memory, and is reported)."""
        if self.store is None:
            return True
        if getattr(self.store, "owned", None) is False and self.store.claim():   # the window that kept the ledger closed: take it over
            self._restore(*self.store.load())
        try:
            self.store.save(list(self.jobs.values()), self.unconfirmed, self.acknowledged)
        except OSError as e:
            self.save_error = tr("can't save the print ledger (%s); pending prints won't survive a restart") % e
            return False
        self.save_error = ""
        return True

    def add(self, job):
        """Track job; returns the earlier job of that printer and file, if any. An earlier job seen printing (armed)
        is the print in progress: it stays, and the new one is not tracked (it would be booked with that print)."""
        with self.lock:
            replaced = self.jobs.get(job.key)
            if printing(replaced):
                return replaced
            self.jobs.pop(job.key, None)
            self.jobs[job.key] = job
            if len(self.jobs) > MAX_JOBS:   # oldest first
                oldest = min(self.jobs, key=lambda k: self.jobs[k].created)
                self.jobs.pop(oldest)
            self._save()
        return replaced

    def rename(self, host, old, new):
        """The printer stored `old` as `new` (Snapmaker Cloud's storage renames uploads): the job waits for that name."""
        old, new = job_key(old), job_key(new)
        with self.lock:
            job = self.jobs.get((host, old)) if old != new else None
            if job is None:
                return
            del self.jobs[(host, old)]
            job.path = new
            self.jobs[job.key] = job
            self._save()

    def forget_pending(self, host=None):
        """Reporting was turned off (or `host`'s Spoolman URL cleared): drop every job (of `host`) not being booked
        right now, silently."""
        with self.lock:
            keep = {k: j for k, j in self.jobs.items() if j.booking or (host is not None and j.host != host)}
            if len(keep) != len(self.jobs):
                self.jobs = keep
                self._save()

    def fill_api_key(self, host, api_key):
        """Jobs read back from disk carry no key: give them the one of the printer at that address."""
        with self.lock:
            self.keys[host] = api_key
            for job in self.jobs.values():
                if job.host == host and not job.api_key:
                    job.api_key = api_key

    def hosts(self):
        with self.lock:
            return sorted({(j.host, j.api_key) for j in self.jobs.values() if j.retry_at is None and not j.booking})

    def pending(self):
        with self.lock:
            return list(self.jobs.values())

    def observe(self, host, state, filename, now=None):
        """Feed one print_stats sample of `host`. Returns [(job, outcome)] taken out of the ledger:
        "book" (printed and finished), "ambiguous" (finished but never seen printing, or seen printing before
        a restart and not since), "failed" (cancelled or error), "expired"."""
        now = time.time() if now is None else now
        path, out = job_key(filename), []
        with self.lock:
            self.seen[host] = time.monotonic()
            changed = False
            for key, job in list(self.jobs.items()):
                if job.host != host or job.retry_at is not None or job.booking:
                    continue
                before = (job.armed, job.saw_other, job.restored)
                outcome = _step(job, state, path, now)
                if job.armed and job.started_at is None:
                    job.started_at = now
                changed = changed or outcome is not None or before != (job.armed, job.saw_other, job.restored)
                if outcome:
                    del self.jobs[key]
                    if outcome == "book":   # stays saved until booked: a restart now leaves it unconfirmed
                        job.finished_at = now
                        job.booking = True
                        self.jobs[("booking", job.id)] = job
                    out.append((job, outcome))
            if changed:   # a status sample every few seconds rewrites the file only when something changed
                self._save()
        return out

    def expire(self, host, now=None):
        """`host`'s jobs waiting longer than JOB_TTL, taken out of the ledger, when it can't be asked how they went
        (another cloud U1 chosen, or no answer): observe drops them the same way for a printer that answers."""
        now = time.time() if now is None else now
        with self.lock:
            old = [k for k, j in self.jobs.items() if j.host == host and j.retry_at is None and not j.booking
                   and now - j.created > JOB_TTL]
            out = [self.jobs.pop(k) for k in old]
            if out:
                self._save()
        return out

    def due(self, now=None):
        """Jobs whose remaining heads may be tried again (nothing was written for them). Those older than JOB_TTL
        are not: stale() takes them out first."""
        now = time.time() if now is None else now
        with self.lock:
            ready = [(k, j) for k, j in self.jobs.items() if j.retry_at is not None and j.retry_at <= now
                     and not _waited_out(j, now)]
            for key, job in ready:
                del self.jobs[key]
                job.retry_at = None
                job.booking = True
                self.jobs[("booking", job.id)] = job
            # idle: no rewrite every JOB_POLL; only a takeover try, or another try at a save that failed
            if ready or self.save_error or getattr(self.store, "owned", None) is False:
                self._save()
        return [j for _, j in ready]

    def stale(self, now=None):
        """Jobs whose booking has waited for a retry longer than JOB_TTL (Spoolman never answered, or their cloud U1
        was never chosen again), taken out of the ledger: they would be retried forever."""
        now = time.time() if now is None else now
        with self.lock:
            old = [k for k, j in self.jobs.items() if j.retry_at is not None and _waited_out(j, now)]
            out = [self.jobs.pop(k) for k in old]
            if out:
                self._save()
        return out

    def retry_later(self, job, now=None):
        now = time.time() if now is None else now
        job.retry_at = now + RETRY_AFTER
        job.waiting_since = job.waiting_since or now
        with self.lock:
            self.jobs.pop(("booking", job.id), None)
            job.booking = False
            self.jobs[("retry", job.id)] = job   # never replaces a newer send of the same file
            self._save()

    def begin_use(self, job, head, grams):
        """Save that `grams` of `head` are about to be sent. False (send nothing) when that can't be saved."""
        with self.lock:
            job.sending[head] = grams
            if self._save():
                return True
            job.sending.pop(head, None)
            return False

    def end_use(self, job, head, applied, error="", spool_name=""):
        """After the Spoolman call: applied, or listed as unconfirmed (it may have been)."""
        with self.lock:
            grams = job.sending.pop(head, 0)
            if not applied:
                self.unconfirmed = (self.unconfirmed + [_unconfirmed(job, head, grams, error, spool_name)])[-MAX_UNCONFIRMED:]
            elif isinstance(self.store, LedgerStore):
                self.store.note_use(job, head, grams)
            self._save()

    def end_booking(self, job):
        """Booking finished or stopped: forget it, unless it waits for a retry (retry_later keeps it)."""
        with self.lock:
            if self.jobs.get(("booking", job.id)) is job:
                del self.jobs[("booking", job.id)]
            job.booking = False
            self._save()

    def unconfirmed_use(self, entry):
        with self.lock:
            self.unconfirmed = (self.unconfirmed + [entry])[-MAX_UNCONFIRMED:]
            self._save()


    def acknowledge(self, entry_id, now=None):
        """The user checked this unconfirmed use in Spoolman themselves: move it to the acknowledged list with the
        time. Only a local note; nothing is sent to Spoolman. Raises ValueError for an unknown id."""
        with self.lock:
            entry = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if entry is None:
                raise ValueError(tr("That unconfirmed entry is no longer listed; nothing was changed."))
            if entry_id in self._booking:
                raise ValueError(tr("That unconfirmed entry is already being recorded in Spoolman."))
            done = {**entry, "acknowledged_at": time.time() if now is None else now}
            self.unconfirmed = [u for u in self.unconfirmed if u is not entry]
            self.acknowledged = (self.acknowledged + [done])[-MAX_ACKNOWLEDGED:]
            if not self._save():
                self.unconfirmed = self.unconfirmed + [entry]
                self.acknowledged = [u for u in self.acknowledged if u is not done]
                raise ValueError(self.save_error)
            return done

    # Recording an unconfirmed use by hand (cmd usage_book). Only entries no Spoolman call was made for (bookable)
    # qualify. The entry is saved as tried ("closed") before its one Spoolman call, so neither a crash nor a failed
    # answer can lead to a second call: either it ends acknowledged, or it stays listed as maybe applied.

    def begin_manual_book(self, entry_id, spool_id=None):
        """(a copy of the entry, the spool id to record it on), and the entry is held until release_manual_book.
        Raises ValueError when it can't be recorded. Writes nothing."""
        with self.lock:
            if getattr(self.store, "owned", None) is False and self.store.claim():
                self._restore(*self.store.load())
            entry = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if entry is None:
                raise ValueError(tr("That unconfirmed entry is no longer listed; nothing was changed."))
            if entry_id in self._booking:
                raise ValueError(tr("That unconfirmed entry is already being recorded in Spoolman."))
            if not bookable(entry):
                raise ValueError(tr("This entry can't be recorded from here: Spoolman may already have it. Check that "
                                    "spool by hand."))
            if sm.valid_spool_id(entry.get("spool")):
                if spool_id is not None and spool_id != entry["spool"]:
                    raise ValueError(tr("That entry belongs to another spool; nothing was recorded."))
                sid = entry["spool"]
            elif sm.valid_spool_id(spool_id):
                sid = spool_id
            else:
                raise ValueError(tr("no spool chosen"))
            self._booking.add(entry_id)
            return dict(entry), sid

    def commit_manual_intent(self, entry_id, spool_id, spool_name):
        """Save the entry as tried before its Spoolman call. Raises ValueError (nothing changed) when that can't be."""
        with self.lock:
            entry = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if entry is None:
                raise ValueError(tr("That unconfirmed entry is no longer listed; nothing was changed."))
            tried = {**entry, "spool": spool_id, "spool_name": spool_name, "error": "closed"}
            self.unconfirmed = [tried if u is entry else u for u in self.unconfirmed]
            if not self._save():
                self.unconfirmed = [entry if u is tried else u for u in self.unconfirmed]
                raise ValueError(self.save_error)

    def finish_manual_book(self, entry_id, spool_id, spool_name, now=None):
        """Spoolman took it: acknowledged (booked_at), with a receipt for Spooler's statistics. A save that fails now
        leaves it in memory only (save_error says so); it is never listed as recordable again."""
        ts = time.time() if now is None else now
        with self.lock:
            entry = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if entry is None:   # pushed out of the list meanwhile (MAX_UNCONFIRMED)
                return
            done = {**entry, "acknowledged_at": ts, "booked_at": ts, "spool": spool_id, "spool_name": spool_name}
            self.unconfirmed = [u for u in self.unconfirmed if u is not entry]
            self.acknowledged = (self.acknowledged + [done])[-MAX_ACKNOWLEDGED:]
            if isinstance(self.store, LedgerStore):
                self.store.note_entry_use(done, spool_id, ts)
            self._save()

    def fail_manual_book(self, entry_id, code, spool_id, spool_name):
        """The Spoolman call failed: it may have been applied, so the entry says why and can't be recorded again."""
        with self.lock:
            self.unconfirmed = [{**u, "spool": spool_id, "spool_name": spool_name, "error": code}
                                if u.get("id") == entry_id else u for u in self.unconfirmed]
            self._save()

    def release_manual_book(self, entry_id):
        with self.lock:
            self._booking.discard(entry_id)


def bookable(entry):
    """Whether the user may record this unconfirmed use in Spoolman from the page: only when no Spoolman call was made
    for it (the print finished while OrcaSlicer was closed, or wasn't seen printing), with grams and a Spoolman
    address to record it at. Any other entry ("closed", a SPOOLMAN_REASONS code, older English text) may already be
    in Spoolman: recording it again could count it twice."""
    if not isinstance(entry, dict) or entry.get("error") not in BOOKABLE_ERRORS:
        return False
    grams, url, head = entry.get("grams"), entry.get("spoolman"), entry.get("head")
    if type(grams) not in (int, float) or not math.isfinite(grams) or round(float(grams), 2) <= 0:
        return False
    if type(head) is not int or not 0 <= head < u1.TOOLHEADS:
        return False
    return isinstance(url, str) and url.strip().lower().startswith(("http://", "https://")) \
        and bool(peers.normalize_origin(url))


def without_credentials(url):
    """A Spoolman address as the page may show it: 'http://user:pass@box:7912/x' -> 'http://box:7912/x'."""
    if not isinstance(url, str) or "@" not in url:
        return url
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    return parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()


def _with_id(entry):
    """Entries from older files have no id: give them a stable one (job + toolhead), and no time (unknown)."""
    if entry.get("id"):
        return entry
    return {**entry, "id": "%s:%s" % (entry.get("job") or "legacy", entry.get("head")), "at": entry.get("at")}


def _unconfirmed(job, head, grams, error, spool_name=""):
    """error: why it's unconfirmed, a code the page says in words (the SPOOLMAN_REASONS keys, "closed", "restart",
    "unseen"); entries from older files hold English text instead. spool_name: how the page names the spool."""
    return {"id": uuid.uuid4().hex, "at": time.time(), "spool": (job.bindings or {}).get(head), "grams": grams,
            "head": head, "file": job.path, "error": error, "job": job.id, "printer": job.host,
            "printer_name": job.printer_name, "spoolman": job.spoolman_url, "spool_name": spool_name,
            "started_at": job.started_at or job.created}


def said(e):
    """An error as the user reads it: the printer's and Spoolman's own are written for them; anything else (an OS or
    parse error, with addresses and numbers) is said as "can't reach Spoolman" and logged by the caller."""
    return str(e) if isinstance(e, (PrinterError, sm.SpoolmanError)) else tr(sm.SPOOLMAN_REASONS["failed"])


def spool_name(view):
    """A spool as the page names it: vendor and name (or material), "" when unknown."""
    return " ".join(x for x in ((view or {}).get("vendor"), (view or {}).get("name") or (view or {}).get("material")) if x)


def _step(job, state, path, now):
    if now - job.created > JOB_TTL:
        return "expired"
    if job.restored:
        job.restored = False
        if job.armed and path == job.path and state in FAILED:
            return "failed"
        if job.armed and not (path == job.path and state in ACTIVE):
            return "restart"   # printing before the restart; how it ended wasn't seen
    if path != job.path:
        job.saw_other = True
        return None
    if state in ACTIVE:
        job.armed = True
        return None
    if state == "complete":
        if job.armed:
            return "book"
        return "ambiguous" if job.saw_other else None   # else: the previous print of this file, still shown
    if state in FAILED and job.armed:
        return "failed"
    job.saw_other = True
    return None


def printing(job):
    """job was seen printing and is still followed (not read back from disk, not waiting to book again)."""
    return job is not None and job.armed and not job.restored and job.retry_at is None


def _waited_out(job, now):
    """A booking retry waiting longer than JOB_TTL since its first wait (since it was sent, for a ledger saved
    before waiting_since existed)."""
    return now - (job.waiting_since or job.created) > JOB_TTL


class UsageMixin:
    """Job tracking for service.Service: needs ledger, lock, target, firmware, bindings, client_factory, log,
    _closing and _notice."""

    def remember_job(self, filename, mapping, filaments, host=None, api_key="", options=None):
        """Called by the print setup step before Orca uploads the job: per-toolhead grams to book once this
        printer reports the file printed. host: the printer it goes to (default: the selected one).
        options: {"printer_name", "others", "spoolman_url", "spoolman_report_usage"} (default: the selected target's)."""
        per_head = {}
        for f in filaments:
            t = mapping.get(f["index"])
            if t is not None and f.get("weight"):
                per_head[t] = per_head.get(t, 0) + f["weight"]
        with self.lock:
            target, kind = self.target, self.firmware["kind"]
            # never the links of the saved list (spool_cache.json) before Spoolman was read this session: a spool
            # may have been swapped since; none makes the booking read Spoolman itself
            bindings = {} if getattr(self, "links_cached", False) else dict(self.bindings)
        ident = printer_ident(host) if host else (target.job_ident if target else "")
        if not ident or not per_head:
            return None
        same = target is not None and target.job_ident == ident
        opts = options or {}
        name = opts.get("printer_name") or (target.name if target else settings.CONNECTION["printer_name"])
        others = opts["others"] if "others" in opts else (target.others if same else ())
        url = opts["spoolman_url"] if "spoolman_url" in opts else (target.spoolman_url if target else "")
        url = url or self.spooler_spoolman()   # none set: the one Spooler uses, as _spoolman_url
        report = opts.get("spoolman_report_usage", target.spoolman_report_usage if target else True)
        if not report or not url or (same and kind == "extended"):
            return None   # nothing to book: usage is off, no Spoolman URL, or SpoolLink books it
        job = Job(ident, api_key or (target.api_key if same else ""), filename, per_head,
                        bindings if same and kind == "stock" and bindings else None, name, url, report, others=others)
        earlier = self.ledger.add(job)
        if printing(earlier):
            self.log("u1control: %s was sent again while the earlier copy prints; its filament use is not tracked"
                     % job.path)
            self._notice(tr("U1 Control: %s was sent again while the earlier copy prints; the running print is booked "
                            "with its own filament use, the new copy is not tracked.") % job.path)
            job = None
        elif earlier is not None:
            self.log("u1control: %s was sent again before the earlier copy finished; only the new one is tracked" % job.path)
        if self.ledger.save_error:
            self.log("u1control: " + self.ledger.save_error)
            self._notice(tr("U1 Control %s.") % self.ledger.save_error)
        return job

    def rename_job(self, host, old, new):
        """Track the job sent to `host` as `old` under the name the printer stored it as."""
        ident = printer_ident(host)
        if ident:
            self.ledger.rename(ident, old, new)

    def _track(self):
        """Follow every printer with a pending job, whether the page is open or not."""
        while not self._closing.wait(JOB_POLL):
            try:
                for job in self.ledger.stale():
                    self._notice(tr(BOOKING_EXPIRED) % job.path)
                for job in self.ledger.due():
                    self._settle(job, "book")
                for host, key in self.ledger.hosts():
                    if time.monotonic() - self.ledger.seen.get(host, 0.0) < JOB_POLL:
                        continue   # the page's own status already looked at it
                    try:
                        stats = u1.summarize(self.client_factory(host, key).query(
                            {"print_stats": ["state", "filename"], "webhooks": ["state", "state_message"]}))
                    except Exception as e:   # OtherU1: another of the account's U1s is chosen, its jobs wait quietly
                        if not isinstance(e, snapcloud.OtherU1):
                            self.log("u1control: job check on %s failed: %s" % (host, e))
                        for job in self.ledger.expire(host):   # never asked: they still time out
                            self._settle(job, "expired")
                        continue
                    for job, outcome in self.ledger.observe(host, stats.get("state"), stats.get("filename")):
                        self._settle(job, outcome)
            except Exception as e:   # never let the tracker die: no print would be booked again until a restart
                self.log("u1control: job tracking round failed: %s\n%s" % (e, traceback.format_exc()))

    def _settle(self, job, outcome):
        if outcome == "book":
            try:
                self._book(job)
            except Exception as e:  # keep the tracker alive; the job was taken out, so say so
                self.log("u1control: booking %s failed: %s\n%s" % (job.path, e, traceback.format_exc()))
                self._notice(tr("Spoolman usage for %s not recorded: %s") % (job.path, said(e)))
            finally:
                self.ledger.end_booking(job)
        elif outcome in ("ambiguous", "restart"):
            why = "restart" if outcome == "restart" else "unseen"
            for head, grams in sorted(job.per_head.items()):
                name = self._spool_name(job, (job.bindings or {}).get(head), None)
                self.ledger.unconfirmed_use(_unconfirmed(job, head, grams, why, name))
            if outcome == "restart":
                self._notice(tr("%s was printing before OrcaSlicer closed and u1control didn't see how it ended, so its "
                             "filament use was not recorded. Check Spoolman.") % job.path)
            else:
                self._notice(tr("%s finished, but u1control never saw it printing, so its filament use was not recorded. "
                             "Check Spoolman.") % job.path)
        elif outcome == "failed":
            self._notice(tr("%s was cancelled or failed; its filament use was not recorded.") % job.path)
        elif outcome == "expired":
            self._notice(tr("u1control stopped waiting for %s to finish; its filament use was not recorded.") % job.path)

    def _spool_name(self, job, sid, views):
        """The spool's name from the list this booking read, else from the page's list when it is the same Spoolman."""
        if views is None:
            with self.lock:
                same = self.target is not None and self.target.spoolman_url == job.spoolman_url
            views = [self.cached_spool(sid)] if same else []
        return spool_name(next((v for v in views if v and v.get("id") == sid), None))

    def _book(self, job):
        """Book one finished job, one Spoolman call per toolhead, each saved as "sending" first. A failed call
        may have been applied, so it is listed as unconfirmed and never repeated; heads not tried yet wait for
        another attempt."""
        if not job.spoolman_url or not job.report:
            return   # Spoolman not set up for this job: nothing to book, nothing to say
        try:
            client = self.client_factory(job.host, job.api_key)   # another cloud U1 chosen: waits (OtherU1)
            if self._job_on_extended(job, client):
                return   # SpoolLink / Moonraker book it
            smc = sm.Spoolman(job.spoolman_url, client)
            try:
                smc.connect()
            except (PrinterError, sm.SpoolmanError, OSError, ValueError):
                if getattr(smc, "printer_spoolman", None) is True:
                    return   # the printer's own Spoolman books it: the URL here need not answer
                raise
            if smc.via_moonraker or getattr(smc, "printer_spoolman", False) is True:
                return   # Moonraker's spoolman books the active spool
            if getattr(smc, "printer_spoolman", False) is None:
                # no clear answer (timeout, 5xx): Moonraker's own [spoolman] may book this print too
                raise PrinterError(tr("can't tell yet whether the printer books Spoolman use itself"))
            bindings, views = job.bindings, None
            if bindings is None:
                rows = sm.unique_active_spools(smc.spools(), strict=True)
                views = [sm.spool_view(s) for s in rows.values()]
                bindings = sm.bindings_from_locations(views, job.printer_name, job.others)
                sn = snapcloud.serial_of(job.host)
                if sn:   # a cloud U1's spools moved to its own location since it was sent: those come first,
                    own = settings.cloud_label(sn)   # only at exactly that location (never one that ends in "U1")
                    mine = [v for v in views
                            if any(sm.location_score(v.get("location"), own, t) == 2 for t in range(u1.TOOLHEADS))]
                    bindings = {**bindings, **sm.bindings_from_locations(mine, own, job.others)}
        except snapcloud.OtherU1:   # booked once that U1 is chosen again; no notice every retry meanwhile
            self.ledger.retry_later(job)
            return
        except (PrinterError, sm.SpoolmanError, OSError, ValueError) as e:
            self.ledger.retry_later(job)
            self.log("u1control: booking %s waits for a retry: %s" % (job.path, e))
            self._notice(tr("Spoolman usage for %s waits for a retry: %s") % (job.path, said(e)))
            return
        job.bindings = bindings
        booked, unlinked = [], []
        for head in sorted(job.per_head):
            grams, sid = job.per_head[head], bindings.get(head)
            if not sid:
                with self.ledger.lock:   # the ledger saves per_head from other threads
                    job.per_head.pop(head)
                unlinked.append("T%d" % (head + 1))
                continue
            if not self.ledger.begin_use(job, head, grams):
                self.ledger.retry_later(job)   # nothing sent for this head; try again once the file can be saved
                self._notice(tr("Spoolman usage for %s waits: %s.") % (job.path, self.ledger.save_error))
                return
            with self.ledger.lock:
                job.per_head.pop(head)
            try:
                smc.use_weight(sid, grams)
            except (PrinterError, sm.SpoolmanError, OSError, ValueError) as e:
                code = getattr(e, "code", None)
                code = code if code in sm.SPOOLMAN_REASONS else "failed"
                name = self._spool_name(job, sid, views)
                self.ledger.end_use(job, head, False, code, name)
                self.log("u1control: booking %s g of T%d on spool %d failed: %s" % (round(grams, 2), head + 1, sid, e))
                self._notice(tr("Spoolman may not have recorded %s g on %s (T%d): %s. Check that spool before adding it "
                             "by hand; u1control won't repeat it.") % (round(grams, 2), name or tr("the spool"), head + 1,
                                                                        tr(sm.SPOOLMAN_REASONS[code])))
                if job.per_head:
                    self.ledger.retry_later(job)
                return
            self.ledger.end_use(job, head, True)
            booked.append(head)
        if booked:
            self._notice(tr("Spoolman updated with this print's filament use"))
        if unlinked:
            self._notice(tr("No Spoolman spool was linked to %s; that filament use was not recorded.") % ", ".join(unlinked))

    def _job_on_extended(self, job, client):
        with self.lock:
            if self.target is not None and self.target.job_ident == job.host and self.firmware_sure:
                return self.firmware["kind"] == "extended"
        status, conclusive = ext.Extended(client).probe()
        firmware = u1.detect_firmware(client.info(), status)
        if firmware["kind"] != "extended" and not conclusive:   # booking now could book it twice: SpoolLink books too
            raise PrinterError(tr("can't tell yet whether the printer runs the Extended Firmware"))
        return firmware["kind"] == "extended"

    def cmd_usage(self):
        """What the page shows about filament use: unconfirmed entries (with identity, whether it may record them in
        Spoolman, and whether they are for the Spoolman and printer it shows), the last acknowledged ones, and notices
        about the ledger file (set aside, unreadable entries, can't be saved). Spoolman addresses without credentials."""
        with self.lock:
            target, via_printer = self.target, self.spoolman is not None and self.spoolman.via_moonraker
        origin = "" if target is None or via_printer else peers.normalize_origin(target.spoolman_url or self.spooler_spoolman())
        with self.ledger.lock:   # _book changes per_head from the tracker thread
            pending = [{"file": j.path, "printer": j.host, "grams": dict(j.per_head)} for j in self.ledger.jobs.values()]
            unconfirmed, acknowledged = list(self.ledger.unconfirmed), list(self.ledger.acknowledged[-5:])
        shown = lambda u: {**u, "spoolman": without_credentials(u.get("spoolman"))}  # noqa: E731
        unconfirmed = [{**shown(u), "can_book": bookable(u),
                        "same_spoolman": bool(origin and peers.normalize_origin(u.get("spoolman")) == origin),
                        "same_printer": bool(target is not None and u.get("printer") == target.job_ident)}
                       for u in unconfirmed]
        return {"pending": pending,
                "unconfirmed": unconfirmed, "acknowledged": [shown(u) for u in acknowledged],
                "acknowledged_total": len(self.ledger.acknowledged),
                "save_error": self.ledger.save_error, "restore_notice": self.ledger.restore_notice}

    def cmd_usage_ack(self, id):
        """Mark one unconfirmed use as checked by the user. Local and audited; never a Spoolman call."""
        self.ledger.acknowledge(str(id))
        return self.cmd_usage()

    def cmd_usage_book(self, id, spool_id=None):
        """Record one unconfirmed use in Spoolman because the user asked, only for an entry no Spoolman call was made
        for (bookable). spool_id: the spool to record it on, for an entry that names none. Spoolman is read first
        (reachable, the spool there and not archived) without changing the entry, so an offline Spoolman leaves it
        recordable later. Then the entry is saved as tried, and Spoolman's "use" is called once: an error leaves it
        listed as maybe applied, never recordable again."""
        entry, sid = self.ledger.begin_manual_book(str(id), spool_id)
        try:
            smc = sm.Spoolman(entry["spoolman"])
            smc.connect()
            raw = smc.spool(sid)
            if not isinstance(raw, dict) or raw.get("id") != sid:
                raise sm.SpoolmanError(tr(sm.SPOOLMAN_REASONS["wrong"]))
            if raw.get("archived"):
                raise ValueError(tr("That spool is archived in Spoolman; nothing was recorded."))
            name = entry.get("spool_name") or spool_name(sm.spool_view(raw))
            self.ledger.commit_manual_intent(entry["id"], sid, name)
            try:
                smc.use_weight(sid, entry["grams"])
            except (PrinterError, sm.SpoolmanError, OSError, ValueError) as e:
                code = getattr(e, "code", None)
                code = code if code in sm.SPOOLMAN_REASONS else "failed"
                self.ledger.fail_manual_book(entry["id"], code, sid, name)
                self.log("u1control: recording %s g of T%d on spool %d by hand failed: %s"
                         % (round(float(entry["grams"]), 2), int(entry["head"]) + 1, sid, e))
                raise ValueError(tr("Spoolman may not have recorded %s g on %s (T%d): %s. Check that spool before adding "
                                    "it by hand; u1control won't repeat it.")
                                 % (round(float(entry["grams"]), 2), name or tr("the spool"), int(entry["head"]) + 1,
                                    tr(sm.SPOOLMAN_REASONS[code]))) from e
            self.ledger.finish_manual_book(entry["id"], sid, name)
        finally:
            self.ledger.release_manual_book(entry["id"])
        if self.ledger.save_error:
            self.log("u1control: " + self.ledger.save_error)
        return self.cmd_usage()
