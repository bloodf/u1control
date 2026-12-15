"""File manager commands of the U1 Control tab (the `gcodes` and `camera` roots), its time-lapse list (the
`timelapse` root) and safe local downloads.
Mixed into service.Service, which provides _client() and _require_idle(). Free of the `orca` module."""

import base64
import hashlib
import json
import os
import posixpath
import re

import locks
import u1
from moonraker import DownloadTooLarge, PrinterError
from i18n import tr
from usage import job_key

GCODE_ROOT = "gcodes"
FOLDER_NAME_RE = re.compile(r"^[\w .-]{1,64}\Z")
THUMB_RE = re.compile(r"^[^/\\\x00-\x1f]+(/[^/\\\x00-\x1f]+)*\.(png|jpg|jpeg)\Z", re.I)   # any name the slicer gave
FILE_ROOTS = ("gcodes", "camera")   # camera = U1 timelapse videos and snapshots
GCODE_EXTS = (".gcode", ".gco", ".g")
NAME_MAX = 200
RESERVED_NAME_RE = re.compile(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])\s*(\.|$)")
UNSAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')   # separators, drive colons, Windows-reserved, control
# The U1 shares its time-lapse folder under two roots: `camera` (read only: Moonraker answers 405 to a DELETE
# there) and `timelapse` (read and write). The time-lapse commands only take `timelapse/...`; the file manager
# keeps its two roots.
TIMELAPSE_ROOT = "timelapse"
DOWNLOAD_ROOTS = FILE_ROOTS + (TIMELAPSE_ROOT,)
VIDEO_EXT = ".mp4"
PICTURE_EXTS = (".jpg", ".jpeg")
COVER_SUFFIX = "_cover"            # '<video>_cover.jpg' is a video's cover, '<video>.jpg' its last frame
COVER_MAX = 1024 * 1024            # bytes: a cover is 30-45 kB; a bigger picture is never sent to the page
STAMP_RE = re.compile(r"^(.+)_\d{14}$")   # '<print name>_<YYYYMMDDHHMMSS>'
UNKNOWN_JOB = "Could not check the active print. Try again when the U1 reports its status."
FILE_CHANGED = "The file changed or is unavailable. Refresh Files and select it again."


class FilesMixin:

    def _read_directory(self, path, **options):
        """Single-printer hosts use a fixed generation. Service checks its selection across the read."""
        return 0, self._client().directory(path, **options)

    def _file_listing(self, path, **options):
        """A failed lookup cannot establish that a name is free or unique."""
        gen, listing = self._read_directory(path, **options)
        if not isinstance(listing, dict) or any(not isinstance(listing.get(k, []), list) for k in ("files", "dirs")):
            raise PrinterError(tr(FILE_CHANGED))
        return gen, listing

    def cmd_files(self, path=GCODE_ROOT):
        path = _safe_path(path)
        gen, listing = self._file_listing(path)
        dirs = [{"name": d["dirname"], "modified": d.get("modified"), "size": d.get("size")}
                for d in _entries(listing, "dirs", "dirname")]
        files = []
        for f in _entries(listing, "files", "filename"):
            name = f["filename"]
            files.append({"name": name, "size": f.get("size"), "modified": f.get("modified"),
                          "time": f.get("estimated_time"), "weight": f.get("filament_weight_total"),
                          "thumb": _best_thumb(f), "revision": _file_revision(path, f, gen)})
        return {"path": path, "dirs": sorted(dirs, key=lambda d: d["name"].lower()),
                "files": sorted(files, key=lambda f: -(_number(f["modified"]) or 0)),
                "disk": listing.get("disk_usage")}

    def cmd_file_revision(self, path):
        """Re-read the selected path. Print again has no open Files list to take this from."""
        return self._file_selection(_safe_path(path))[0]

    def _file_selection(self, path):
        if "/" in path:
            folder, name = path.rsplit("/", 1)
            gen, listing = self._file_listing(folder)
            if not any(d["dirname"] == name for d in _entries(listing, "dirs", "dirname")):
                matches = [f for f in _entries(listing, "files", "filename") if f["filename"] == name]
                if len(matches) == 1:
                    return _file_revision(folder, matches[0], gen), listing
        raise PrinterError(tr(FILE_CHANGED))

    def _check_file(self, path, revision):
        if revision is not None:
            current, listing = self._file_selection(path)
            if current != revision:
                raise PrinterError(tr(FILE_CHANGED))
            return listing

    def cmd_thumbnail(self, path, thumb=None):
        """thumb: the relative_path the file listing gave (saves a metadata request); else looked up."""
        path = _safe_path(path, (GCODE_ROOT,))
        rel = path[len(GCODE_ROOT) + 1:]
        folder = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
        if thumb is None:
            thumb = _best_thumb(self._client().metadata(rel))
            if thumb is None:
                return None
        thumb = str(thumb)
        if not THUMB_RE.match(thumb) or ".." in thumb.split("/"):
            raise ValueError(tr("bad thumbnail path"))
        data = self._client().thumbnail(folder + thumb)
        mime = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
        return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())

    def cmd_delete(self, path, is_dir=False, revision=None):
        path = _safe_path(path)
        if "/" not in path:
            raise ValueError(tr("refusing to delete a file root"))
        self._check_file(path, revision)
        self._protect_print(path)
        if is_dir:
            return self._client().delete_directory(path, force=True)
        return self._client().delete_file(path)

    def _protect_print(self, *paths):
        """Check just before each write, including a forced directory delete. A paused file is still in use."""
        if not paths[0].startswith(GCODE_ROOT + "/"):
            return
        status = self._client().query({"print_stats": ["state", "filename"]})
        stats = status.get("print_stats") if isinstance(status, dict) else None
        state = stats.get("state") if isinstance(stats, dict) else None
        state = state.strip().lower() if isinstance(state, str) else ""
        if state in ("", "unknown"):
            raise PrinterError(tr(UNKNOWN_JOB))
        if not u1.is_busy(state):
            return
        filename = stats.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            raise PrinterError(tr(UNKNOWN_JOB))
        # Moonraker normally reports a path relative to gcodes. Also accept the root prefix and full paths.
        name = posixpath.normpath(filename.strip().replace("\\", "/"))
        job = job_key(name)
        if name.startswith("/") and "/gcodes/" in name.lower():
            job = name.lower().split("/gcodes/", 1)[1]
        if not job or job in (".", "..") or job.startswith("../"):
            raise PrinterError(tr(UNKNOWN_JOB))
        for path in paths:
            key = job_key(path)
            if job == key or job.startswith(key + "/"):
                raise PrinterError(tr("The file %s is in use. Wait for the print to finish before changing it or its folders.") % posixpath.basename(name))

    def cmd_mkdir(self, path):
        path = _safe_path(path)
        name = path.rsplit("/", 1)[-1]
        if "/" not in path or name.startswith(".") or not FOLDER_NAME_RE.match(name):
            raise ValueError(tr("folder names use letters, digits, spaces, '-', '_' and '.'"))
        return self._client().create_directory(path)

    def cmd_folders(self, root=GCODE_ROOT, limit=200):
        """Every folder under a root (breadth first, at most `limit`), for the Move dialog."""
        root = _safe_path(root)
        if "/" in root:
            raise ValueError(tr("folders are listed from a file root"))
        client, out, todo = self._client(), [root], [root]
        while todo and len(out) < limit:
            here = todo.pop(0)
            for d in _entries(client.directory(here, extended=False), "dirs", "dirname"):
                out.append(here + "/" + d["dirname"])
                todo.append(here + "/" + d["dirname"])
        return sorted(out[:limit], key=str.lower)

    def cmd_move(self, path, folder, revision=None):
        """Move a file or folder into another folder of the same root (keeps its name)."""
        path, folder = _safe_path(path), _safe_path(folder)
        if "/" not in path:
            raise ValueError(tr("refusing to move a file root"))
        if path.split("/")[0] != folder.split("/")[0]:
            raise ValueError(tr("files stay in their own root"))
        if folder == path or folder.startswith(path + "/"):
            raise ValueError(tr("can't move a folder into itself"))
        dest = folder + "/" + path.rsplit("/", 1)[-1]
        if dest == path:
            return {"path": path}
        self._check_file(path, revision)
        self._refuse_taken(folder, path.rsplit("/", 1)[-1])
        self._protect_print(path, dest)
        self._client().move(path, dest)
        return {"path": dest}

    def cmd_rename(self, path, name, revision=None):
        """Rename a file or folder where it is. Refused: a name the folder already has (Moonraker's move would
        replace it), separators or characters Windows can't keep, a hidden name, and a print file losing its G-code
        extension (the printer only lists and prints those)."""
        path = _safe_path(path)
        if "/" not in path:
            raise ValueError(tr("refusing to rename a file root"))
        folder, old = path.rsplit("/", 1)
        name = str(name or "").strip()
        if not name or name.startswith(".") or len(name) > NAME_MAX or UNSAFE_NAME_RE.search(name):
            raise ValueError(tr("a name can't be empty, start with '.', be longer than %d characters or hold "
                             "/ \\ : * ? \" < > | or control characters") % NAME_MAX)
        if name == old:
            return {"path": path}
        # Check source and destination in the same snapshot. A later names-only read can see a replacement.
        listing = self._check_file(path, revision)
        files, dirs = self._names(folder, listing)
        if old not in files and old not in dirs:
            raise ValueError(tr("%s is no longer in %s; nothing was renamed") % (old, folder))
        if name in files or name in dirs:
            raise ValueError(tr("%s already has something named %s; nothing was renamed") % (folder, name))
        if old in files and folder.split("/")[0] == GCODE_ROOT and old.lower().endswith(GCODE_EXTS) \
                and not name.lower().endswith(GCODE_EXTS):
            raise ValueError(tr("a print file keeps a G-code extension (.gcode, .gco or .g)"))
        dest = folder + "/" + name
        self._protect_print(path, dest)
        self._client().move(path, dest)
        return {"path": dest}

    def _names(self, folder, listing=None):
        """(file names, folder names) in a printer folder."""
        if listing is None:
            _, listing = self._file_listing(folder, extended=False)
        return ({e["filename"] for e in _entries(listing, "files", "filename")},
                {e["dirname"] for e in _entries(listing, "dirs", "dirname")})

    def _refuse_taken(self, folder, name):
        """Moonraker's move replaces what has that name: refuse instead, so nothing is lost."""
        files, dirs = self._names(folder)
        if name in files or name in dirs:
            raise ValueError(tr("%s already has something named %s; nothing was moved") % (folder, name))

    def cmd_timelapses(self):
        """The U1's time-lapse videos, newest first (see timelapse_videos). supported is False when the firmware
        has no `timelapse` file root."""
        client = self._client()
        roots = client.roots()
        if not any(isinstance(r, dict) and r.get("name") == TIMELAPSE_ROOT for r in (roots if isinstance(roots, list) else [])):
            return {"supported": False, "videos": []}
        return {"supported": True, "videos": timelapse_videos(client.file_list(TIMELAPSE_ROOT))}

    def cmd_timelapse_cover(self, path):
        """A time-lapse picture as a data: URL (the page can't fetch from the printer): only a JPEG of at most
        COVER_MAX bytes from the time-lapse folder. Runs on the thumbnail worker."""
        path = _safe_path(path, (TIMELAPSE_ROOT,))
        if not path.lower().endswith(PICTURE_EXTS):
            raise ValueError(tr("not a time-lapse picture: %r") % path)
        data = self._client().file_bytes(path, COVER_MAX)
        if not data.startswith(b"\xff\xd8"):
            raise PrinterError(tr("%s is not a JPEG picture") % path)
        return "data:image/jpeg;base64," + base64.b64encode(data).decode()

    def cmd_timelapse_delete(self, path):
        """Delete a time-lapse video with its cover and last-frame pictures. The pictures are the ones the printer
        lists for that video now, never names from the page. They go first: when a delete fails, the video is
        still in the list to try again. Returns what was deleted."""
        path = _safe_path(path, (TIMELAPSE_ROOT,))
        client = self._client()
        video = next((v for v in timelapse_videos(client.file_list(TIMELAPSE_ROOT)) if v["path"] == path), None)
        if video is None:
            raise ValueError(tr("%s is not a time-lapse on the printer; nothing was deleted") % path)
        doomed = video["pictures"] + [path]
        for item in doomed:
            client.delete_file(item)
        return {"deleted": doomed}

    def cmd_download(self, path):
        """Stream a printer file (e.g. a timelapse) to ~/Downloads/u1control/, never overwriting.
        The data goes to '<name>.part', then gets a final name that no other file has (see _publish); an
        interrupted download keeps its .part file. Runs on its own thread (see DEDICATED). Returns the saved path."""
        path = _safe_path(path, DOWNLOAD_ROOTS)
        folder = download_folder()
        name = _local_name(path)
        part = []

        def open_out():
            target, out = _new_file(folder, name + ".part")
            part.append(target)
            return out

        try:
            self._client().download_to(path, open_out)
        except DownloadTooLarge:
            for target in part:   # a file past the limit is no partial download to resume: don't leave it
                _remove_quietly(target)
            raise
        except BaseException as e:
            if part:
                raise PrinterError(tr("download interrupted, partial file kept at %s (%s)") % (part[0], e))
            raise
        try:
            return _publish(part[0], folder, name)
        except OSError as e:
            raise PrinterError(tr("download kept at %s: couldn't give it its final name (%s)") % (part[0], e)) from e


def timelapse_videos(listing):
    """One entry per .mp4 of a `timelapse` root listing (Moonraker's flat file list), newest first, with the
    pictures the printer saved for it. A picture belongs to one video only, the one with its exact name first:
    'a_cover.jpg' is the last frame of 'a_cover.mp4' when that video exists, else the cover of 'a.mp4'. Videos
    that share a name ('a.mp4' and 'a.MP4') get no pictures: nothing says whose they are, so none is deleted.
    name is the print's name (the file name without its time stamp); cover is the picture to show, or None."""
    files = {}
    for entry in listing if isinstance(listing, list) else []:
        path = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(path, str) and all(p and not p.startswith(".") for p in path.split("/")):
            files[path] = entry   # no hidden name and no '', '.' or '..' part
    videos = sorted(p for p in files if p.lower().endswith(VIDEO_EXT))
    pictures = {v: ([], []) for v in videos}   # video -> (covers, last frames)
    stems = [v[:-len(VIDEO_EXT)] for v in videos]
    owner = {stem: video for stem, video in zip(stems, videos) if stems.count(stem) == 1}
    for path in sorted(files):
        stem, ext = posixpath.splitext(path)
        if ext.lower() not in PICTURE_EXTS:
            continue
        if stem in owner:
            pictures[owner[stem]][1].append(path)
        elif stem.endswith(COVER_SUFFIX) and stem[:-len(COVER_SUFFIX)] in owner:
            pictures[owner[stem[:-len(COVER_SUFFIX)]]][0].append(path)
    out = []
    for video in videos:
        paired = [TIMELAPSE_ROOT + "/" + p for kind in pictures[video] for p in kind]
        base = posixpath.basename(video)
        stamped = STAMP_RE.match(base[:-len(VIDEO_EXT)])
        out.append({"path": TIMELAPSE_ROOT + "/" + video, "file": base,
                    "name": stamped.group(1) if stamped else base[:-len(VIDEO_EXT)],
                    "size": _number(files[video].get("size")), "modified": _number(files[video].get("modified")),
                    "cover": paired[0] if paired else None, "pictures": paired})
    return sorted(out, key=lambda v: -(v["modified"] or 0))


def download_folder():
    """~/Downloads/u1control, created when missing: where saved printer files and camera pictures go."""
    folder = os.path.join(os.path.expanduser("~"), "Downloads", "u1control")
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    return folder


def _entries(listing, kind, key):
    """The listing's entries of one kind with a usable, visible name (a malformed entry is skipped)."""
    raw = listing.get(kind) if isinstance(listing, dict) else None
    return [e for e in raw if isinstance(e, dict) and isinstance(e.get(key), str) and e[key]
            and not e[key].startswith(".") and "/" not in e[key] and "\x00" not in e[key]] if isinstance(raw, list) else []


def _file_revision(folder, row, gen):
    """Bind the displayed facts to this path and printer selection."""
    facts = [gen, folder, row["filename"], row.get("size"), row.get("modified"), row.get("estimated_time"),
             row.get("filament_weight_total"), _best_thumb(row), row.get("uuid"), row.get("sha256")]
    return hashlib.sha256(json.dumps(facts, separators=(",", ":")).encode()).hexdigest()


def _best_thumb(meta):
    """The relative_path of the largest picture in a file's metadata, or None; odd entries are skipped."""
    found = meta.get("thumbnails") if isinstance(meta, dict) else None
    thumbs = [t for t in found if isinstance(t, dict) and t.get("relative_path")] if isinstance(found, list) else []
    best = max(thumbs, key=lambda t: (_number(t.get("width")) or 0) * (_number(t.get("height")) or 0), default=None)
    return best["relative_path"] if best else None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _local_name(path):
    """The printer file's name as saved here. The printer names its files (Linux allows '\\' and ':'); on
    Windows those would point into another folder or drive, so they become '_'."""
    name = UNSAFE_NAME_RE.sub("_", path.rsplit("/", 1)[-1]).strip().rstrip(". ")   # Windows drops a trailing dot
    if RESERVED_NAME_RE.match(name):   # CON, NUL, COM1... are devices on Windows, whatever the extension
        name = "_" + name
    name = _fit(name, NAME_BYTES).rstrip(". ")   # cut after the "_": it fits with what _candidates adds
    return name if name.strip(".") else "download"   # checked after the cut: it can leave only dots


NAME_BYTES = 255 - len(" (9999)") - len(".part")   # a file name is at most 255 bytes, with what _candidates adds


def _fit(name, limit):
    """name cut to `limit` UTF-8 bytes, keeping its extension, never inside a character."""
    if len(name.encode("utf-8")) <= limit:
        return name
    stem, ext_ = os.path.splitext(name)
    ext_ = ext_ if len(ext_.encode("utf-8")) <= 16 else ""
    return stem.encode("utf-8")[:limit - len(ext_.encode("utf-8"))].decode("utf-8", "ignore").rstrip() + ext_


def _candidates(name):
    stem, ext_ = os.path.splitext(name or "download")
    for n in range(10000):
        yield name if n == 0 else "%s (%d)%s" % (stem, n, ext_)


def _publish(src, folder, name):
    """Give a finished download a final name that no file has, never replacing one, even one another
    program creates at the same moment: a hard link fails when the name exists; where the filesystem has
    no hard links, the name is first reserved with an exclusive create."""
    for candidate in _candidates(name):
        target = os.path.join(folder, candidate)
        try:
            _link_new(src, target)
        except FileExistsError:
            continue
        return target
    raise PrinterError(tr("too many files named %s in %s") % (name, folder))


def _link_new(src, dst):
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:   # no hard links here: reserve the name, then move the data over our own empty file
        with open(dst, "xb"):
            pass
        try:
            locks.replace(src, dst)
        except OSError:
            _remove_quietly(dst)   # no empty file left under the name
            raise
        return
    os.unlink(src)


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _new_file(folder, name):
    """Open folder/name for writing without overwriting: 'name (1).ext', 'name (2).ext', ..."""
    for candidate in _candidates(name):
        target = os.path.join(folder, candidate)
        try:
            return target, open(target, "xb")
        except FileExistsError:
            continue
    raise PrinterError(tr("too many files named %s in %s") % (name, folder))


def _safe_path(path, roots=FILE_ROOTS):
    """Normalize a Moonraker path under one of roots; reject traversal."""
    # A trailing space is part of the printer's file or folder name. Stripping it can target a sibling.
    path = str(path or "").strip("/")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts or parts[0] not in roots or ".." in parts:
        raise ValueError(tr("bad path %r") % path)
    return "/".join(parts)
