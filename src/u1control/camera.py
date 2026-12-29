"""The live camera of the U1 Control tab. Standard library only, free of the `orca` module, no ffmpeg.

Three sources, best first; Camera picks one and falls back to the next by itself:

- H264Relay: Extended Firmware's GET /webcam/stream.h264 (raw H.264, up to 1080p30), wrapped by AnnexBRemuxer into
  fragmented MP4 for the page's own player (ui/src/core/player.ts). Only for pages that can play it (lease `mse`).
- MjpegStream: Extended Firmware's GET /webcam/stream.mjpg, one connection that stays open, up to camera_fps.
- SnapshotPoller: one GET per picture: /webcam/snapshot.jpg, or on the official firmware monitor.jpg, which that
  firmware renews about once a second and only while camera.start_monitor asks for it.

Every address is fixed: OrcaSlicer saves a runtime network approval for the exact URL, so a query that changes would
ask again each time (GitHub #48).
"""

import base64
import contextlib
import http.client
import math
import os
import socket
import struct
import threading
import time
import traceback

from i18n import tr
from moonraker import PrinterError

STOCK_CAMERA = "/server/files/camera/monitor.jpg"
EXT_CAMERA = "/webcam/snapshot.jpg"
H264_STREAM = "/webcam/stream.h264"
MJPEG_STREAM = "/webcam/stream.mjpg"
NO_CACHE = {"Cache-Control": "no-cache", "Pragma": "no-cache"}   # fresh pictures through headers, never a ?t= (above)

CAMERA_RETRY = 2.0          # s before a failed snapshot is asked again
CAMERA_KEEPALIVE = 50.0     # s between camera.start_monitor calls
FRAME_SLOWEST = 1.0         # s: an unchanging snapshot is still fetched this often
FRAME_SAME_BEFORE_SLOWING = 2   # unchanged snapshots in a row before asking half as often
FRAME_ACK_TIMEOUT = 2.0     # s: the next picture goes out without an ack after this long
MAX_UNACKED = 45            # H.264 payloads the page has not taken (~3 s at 30 fps): drop to the next keyframe
VIDEO_ACK_TIMEOUT = 5.0     # s without any ack: they were lost (a reloaded page), start counting again
READ = 65536
MAX_NAL = 4 * 1024 * 1024
MAX_FRAME = 8 * 1024 * 1024
NO_START = 256 * 1024       # bytes without a single start code: not H.264
STALL_S = 10.0              # s without a byte: the connection is dead
WINDOWS = os.name == "nt"
NO_FRAME_S = 15.0           # s of data without a picture: use the next source
STEADY_S = 5.0              # a connection that played this long was good: reconnect at once
RECONNECT_S = 0.5
BACKOFF = (1.0, 10.0)       # s between failed connections, doubling
MAX_FAILS = 4               # short or refused connections in a row of a stream that did play: use the next source
REFUSED_S = (30.0, 600.0)   # s a source that did not work is left alone, 5x longer each time
TICK = 0.25

TIMESCALE = 1000            # decode times are milliseconds
MIN_MS, MAX_MS, DEFAULT_MS = 16, 1000, 33
BATCH_S, BATCH_FRAMES = 0.05, 4   # frames joined into one payload: ~15 messages a second instead of 30
SYNC, NON_SYNC = 0x02000000, 0x01010000   # trun sample flags: depends on nothing / depends on others, not sync
IDR, SPS, PPS = 5, 7, 8
NEW_PICTURE = (6, SPS, PPS, 9)   # a SEI, SPS, PPS or AUD after a picture's slices starts the next picture
HIGH_PROFILES = (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135)
MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
SOI, EOI = b"\xff\xd8", b"\xff\xd9"


class StreamError(ValueError):
    """The stream is broken."""


class Unsupported(StreamError):
    """Not the stream this source reads: use the next source."""


# ---------------------------------------------------------------------- H.264 to fragmented MP4

class Bits:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def u(self, n):
        v = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3] if self.pos >> 3 < len(self.data) else 0
            v = v << 1 | (byte >> (7 - (self.pos & 7))) & 1
            self.pos += 1
        return v

    def ue(self):
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros > 31:
                raise StreamError("bad parameter set")
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self):
        v = self.ue()
        return (v + 1) // 2 if v & 1 else -(v // 2)


def sps_info(sps):
    """{width, height, chroma, depth (luma, chroma), ms (frame duration the VUI gives, or None)} of an SPS NAL unit
    (ITU-T H.264 7.3.2.1.1 and E.1.1)."""
    b = Bits(bytes(sps).replace(b"\x00\x00\x03", b"\x00\x00")[1:])   # without emulation prevention
    profile = b.u(8)
    b.u(16)                          # constraint flags, level
    b.ue()                           # seq_parameter_set_id
    chroma, depth = 1, (8, 8)
    if profile in HIGH_PROFILES:
        chroma = b.ue()
        if chroma == 3:
            b.u(1)
        depth = (8 + b.ue(), 8 + b.ue())
        b.u(1)                       # qpprime_y_zero_transform_bypass
        if b.u(1):                   # seq_scaling_matrix_present
            for i in range(12 if chroma == 3 else 8):
                if b.u(1):
                    last = nxt = 8
                    for _ in range(16 if i < 6 else 64):
                        if nxt:
                            nxt = (last + b.se()) % 256
                        last = nxt or last
    b.ue()                           # log2_max_frame_num_minus4
    poc = b.ue()
    if poc == 0:
        b.ue()
    elif poc == 1:
        b.u(1), b.se(), b.se()
        for _ in range(b.ue()):
            b.se()
    b.ue(), b.u(1)                   # max_num_ref_frames, gaps_in_frame_num_allowed
    w_mbs, h_units = b.ue() + 1, b.ue() + 1
    frame_mbs_only = b.u(1)
    if not frame_mbs_only:
        b.u(1)
    b.u(1)                           # direct_8x8_inference
    width, height = w_mbs * 16, (2 - frame_mbs_only) * h_units * 16
    if b.u(1):                       # frame_cropping
        left, right, top, bottom = b.ue(), b.ue(), b.ue(), b.ue()
        cx = 1 if chroma in (0, 3) else 2
        cy = (2 - frame_mbs_only) * (2 if chroma == 1 else 1)
        width, height = width - (left + right) * cx, height - (top + bottom) * cy
    if not (16 <= width <= 8192 and 16 <= height <= 8192):
        raise StreamError("bad SPS size %dx%d" % (width, height))
    return {"width": width, "height": height, "chroma": chroma, "depth": depth, "ms": _vui_ms(b) if b.u(1) else None}


def _vui_ms(b):
    if b.u(1) and b.u(8) == 255:     # aspect_ratio_idc Extended_SAR
        b.u(32)
    if b.u(1):                       # overscan_info
        b.u(1)
    if b.u(1):                       # video_signal_type
        b.u(4)
        if b.u(1):                   # colour_description
            b.u(24)
    if b.u(1):                       # chroma_loc_info
        b.ue(), b.ue()
    if not b.u(1):                   # timing_info
        return None
    units, scale = b.u(32), b.u(32)
    ms = round(2000 * units / scale) if scale else 0   # two fields a frame
    return ms if MIN_MS <= ms <= MAX_MS else None


def avc_config(sps, pps):
    """The avcC record of these SPS and PPS NAL units (ISO/IEC 14496-15 5.3.3.1)."""
    info = sps_info(sps[0])
    out = bytes([1]) + sps[0][1:4] + bytes([0xFF, 0xE0 | len(sps)])   # 4-byte sample lengths
    out += b"".join(struct.pack(">H", len(n)) + n for n in sps) + bytes([len(pps)])
    out += b"".join(struct.pack(">H", len(n)) + n for n in pps)
    if sps[0][1] in (100, 110, 122, 144):
        out += bytes([0xFC | info["chroma"], 0xF8 | info["depth"][0] - 8, 0xF8 | info["depth"][1] - 8, 0])
    return out


def box(kind, *parts):
    payload = b"".join(parts)
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def full(kind, version, flags, *parts):
    return box(kind, struct.pack(">I", version << 24 | flags), *parts)


def init_segment(avcc, width, height):
    zero = struct.pack(">I", 0)
    avc1 = box(b"avc1", bytes(6), struct.pack(">H", 1), bytes(16), struct.pack(">HH", width, height),
               struct.pack(">IIIH", 0x480000, 0x480000, 0, 1), bytes(32), struct.pack(">Hh", 0x18, -1),
               box(b"avcC", avcc))
    stbl = box(b"stbl", full(b"stsd", 0, 0, struct.pack(">I", 1), avc1), full(b"stts", 0, 0, zero),
               full(b"stsc", 0, 0, zero), full(b"stsz", 0, 0, zero, zero), full(b"stco", 0, 0, zero))
    minf = box(b"minf", full(b"vmhd", 0, 1, bytes(8)),
               box(b"dinf", full(b"dref", 0, 0, struct.pack(">I", 1), full(b"url ", 0, 1))), stbl)
    mdia = box(b"mdia", full(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, TIMESCALE, 0, 0x55C4, 0)),
               full(b"hdlr", 0, 0, zero, b"vide", bytes(12), b"VideoHandler\x00"), minf)
    tkhd = full(b"tkhd", 0, 3, struct.pack(">IIIII", 0, 0, 1, 0, 0), bytes(8), struct.pack(">hhhH", 0, 0, 0, 0),
                MATRIX, struct.pack(">II", width << 16, height << 16))
    mvhd = full(b"mvhd", 0, 0, struct.pack(">IIIIIH", 0, 0, TIMESCALE, 0, 0x10000, 0x100), bytes(10), MATRIX,
                bytes(24), struct.pack(">I", 2))
    mvex = box(b"mvex", full(b"trex", 0, 0, struct.pack(">IIIII", 1, 1, 0, 0, 0)))
    ftyp = box(b"ftyp", b"isom", struct.pack(">I", 0x200), b"isomiso6avc1mp41")
    return ftyp + box(b"moov", mvhd, box(b"trak", tkhd, mdia), mvex)


def media_segment(seq, dts, duration, key, data):
    def moof(offset):
        trun = full(b"trun", 1, 0xF01, struct.pack(">Ii", 1, offset),
                    struct.pack(">IIIi", duration, len(data), SYNC if key else NON_SYNC, 0))
        traf = box(b"traf", full(b"tfhd", 0, 0x20000, struct.pack(">I", 1)), full(b"tfdt", 1, 0, struct.pack(">Q", dts)),
                   trun)
        return box(b"moof", full(b"mfhd", 0, 0, struct.pack(">I", seq)), traf)
    head = moof(len(moof(0)) + 8)
    return head + box(b"mdat", data)


class AnnexBRemuxer:
    """Raw H.264 (Annex B), however its bytes are chunked, as fragmented MP4:

        for event in remux.feed(chunk, now_ms):   # ("init", codec, bytes) before the first keyframe and whenever the
            ...                                   # SPS or PPS changes, then ("media", bytes, keyframe) per picture

    The stream has no timestamps: a picture lasts until the next one arrives, so it goes out when that one starts (one
    picture of latency). Nothing goes out before the first SPS, PPS and keyframe."""

    def __init__(self):
        self.buf, self.scan, self.synced = bytearray(), 0, False
        self.sps, self.pps = {}, {}              # id -> NAL unit, as last seen
        self.config = None                       # what the last init segment was made of
        self.slices, self.key = [], False        # the picture being collected
        self.opened = None                       # when its first NAL unit came
        self.last_duration = DEFAULT_MS          # the usual one: the mean of the last gaps between pictures
        self.seq, self.dts, self.due = 0, 0, 0.0   # due: when, by the clock, the next picture's decode time falls

    def feed(self, chunk, now):
        self.buf += chunk
        events = []
        while True:
            i = self.buf.find(b"\x00\x00\x01", self.scan)
            if i < 0 or len(self.buf) < i + 5:   # the NAL header and the byte after it say where pictures end
                self.scan = i if i >= 0 else max(0, len(self.buf) - 2)
                break
            if self.synced:
                self._nal(bytes(self.buf[:i]).rstrip(b"\x00"))
            del self.buf[:i + 3]
            self.synced, self.scan = True, 0
            self._starts(self.buf[0] & 0x9F, self.buf[1], now, events)   # with the forbidden bit: no kind at all
        if len(self.buf) > (MAX_NAL if self.synced else NO_START):
            raise StreamError("no H.264 start code")
        return events

    def _starts(self, kind, after, now, events):
        """A NAL unit begins: the picture before it is complete when this one belongs to the next."""
        if self.slices and (kind in NEW_PICTURE or kind in (1, IDR) and after & 0x80):   # first_mb_in_slice == 0
            self._picture(now, events)
            self.opened = now
        elif self.opened is None:
            self.opened = now

    def _nal(self, nal):
        kind = nal[0] & 0x9F if nal else 0
        if kind in (1, IDR):
            self.slices.append(nal)
            self.key = self.key or kind == IDR
        elif kind == SPS and len(nal) >= 4:
            self.sps = {**self.sps, self._id(nal, 4, 30): nal}
        elif kind == PPS and len(nal) >= 2:
            self.pps = {**self.pps, self._id(nal, 1, 254): nal}

    @staticmethod
    def _id(nal, offset, highest):   # also how many of them an avcC can hold
        value = Bits(nal[offset:offset + 8]).ue()
        if value > highest:
            raise StreamError("bad parameter set")
        return value

    def _picture(self, now, events):
        slices, key, opened = self.slices, self.key, self.opened
        self.slices, self.key = [], False
        config = (tuple(self.sps.values()), tuple(self.pps.values()))
        if config != self.config:
            if not key or not all(config):
                return   # the decoder can start nowhere else
            info = sps_info(config[0][0])
            avcc = avc_config(*config)
            events.append(("init", "avc1.%02x%02x%02x" % tuple(avcc[1:4]),
                           init_segment(avcc, info["width"], info["height"])))
            self.config, self.dts, self.due = config, 0, opened
            self.last_duration = info["ms"] or DEFAULT_MS
        duration = self._duration(now)
        self.seq += 1
        data = b"".join(struct.pack(">I", len(n)) + n for n in slices)
        events.append(("media", media_segment(self.seq, self.dts, duration, key, data), key))
        self.dts += duration

    def _duration(self, now):
        """Milliseconds until the next picture by the clock. A picture that came in one burst with the next gets the
        usual duration, shorter the further it runs ahead, so decode times never drift away from real time."""
        gap, late = now - self.opened, now - self.due
        if gap <= MAX_MS:   # a stall is not the frame rate
            self.last_duration += (gap - self.last_duration) / 16
        usual = self.last_duration
        duration = min(max(round(late if late >= MIN_MS else usual + (late - usual) / 16), MIN_MS), MAX_MS)
        self.due = now if late > MAX_MS else self.due + duration
        return duration


class Batcher:
    """Joins pictures that come within BATCH_S into one payload. A keyframe always begins its payload, so a player that
    may only start at a keyframe can start at any payload marked key."""

    def __init__(self):
        self.parts, self.key, self.sent = [], False, -math.inf

    def add(self, data, key):
        """The payloads (bytes, key) that are complete before this picture; due() gives the one it is in."""
        out = self.flush() if key or len(self.parts) >= BATCH_FRAMES else []
        self.key = key if not self.parts else self.key
        self.parts.append(data)
        return out

    def due(self, now):
        """After each read: what waits goes out unless a payload went less than BATCH_S ago."""
        if not self.parts or now - self.sent < BATCH_S:
            return []
        self.sent = now
        return self.flush()

    def flush(self):
        out = [(b"".join(self.parts), self.key)] if self.parts else []
        self.parts, self.key = [], False
        return out


class FrameSplitter:
    """Cuts a byte stream into JPEGs at the SOI and EOI markers; what is between them (part headers) is dropped."""

    def __init__(self, limit=MAX_FRAME):
        self.buf, self.scan, self.limit = bytearray(), 0, limit

    def feed(self, chunk):
        self.buf += chunk
        frames = []
        while True:
            if not self.scan:   # before a picture
                start = self.buf.find(SOI)
                if start < 0:
                    del self.buf[:-1]   # the last byte can be half a marker
                    return frames
                del self.buf[:start]
                self.scan = 2
            end = self.buf.find(EOI, self.scan)
            if end < 0:
                self.scan = max(2, len(self.buf) - 1)
                if len(self.buf) > self.limit:
                    self.buf, self.scan = bytearray(), 0
                return frames
            frames.append(bytes(self.buf[:end + 2]))
            del self.buf[:end + 2]
            self.scan = 0


# ---------------------------------------------------------------------- sources

class Source:
    """One run of one source, from start() to stop(), on threads of its own; the next run gets a new object. stop() only
    signals them: it never waits on the network. emit(source, kind, value): "frame" (a JPEG), "video" ({codec, init} or
    {data, key}), "error" (text) or "unsupported" (text: use the next source; this one has ended)."""

    def __init__(self, client, emit, extended=True, fps=5.0, log=print, clock=time.monotonic, path="/webcam/"):
        self.client, self.extended, self.log, self.clock = client, extended, log, clock
        self.path = path   # the camera's folder: /webcam/ (internal) or /webcam2/ (a USB camera, Extended Firmware)
        self._emit = emit
        self.fps = fps
        self.last_frame = None   # (JPEG, time.monotonic()) last shown, for Save picture
        self._stop, self._cond = threading.Event(), threading.Condition()
        self._awaiting, self._sent_at = False, 0.0
        self._sock = None
        self._threads = [threading.Thread(target=f, name="u1control-camera-" + type(self).__name__, daemon=True)
                         for f in self._loops()]

    def _loops(self):
        return (self._run,)

    def start(self):
        for t in self._threads:
            t.start()

    @property
    def alive(self):
        return all(t.is_alive() for t in self._threads)

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)   # ends a read that waits on a silent printer
            except OSError:
                pass
            if WINDOWS:
                # Windows' shutdown does not wake that read; closing the handle does. sock.close() would not close it
                # while http.client's file holds the socket, so detach() it: the socket object has no handle from
                # then on and the reader's next call fails, never reaching a handle that was given out again. On
                # POSIX closing would not wake the read and would open that race, so the shutdown is all it gets.
                try:
                    socket.close(sock.detach())
                except OSError:
                    pass

    def close(self):
        self.stop()

    def set_fps(self, fps):
        with self._cond:
            self.fps = fps
            self._cond.notify_all()

    def ack(self):
        """The page has shown the last picture."""
        with self._cond:
            self._awaiting = False
            self._cond.notify_all()

    def emit(self, kind, value):
        if not self._stop.is_set():
            self._emit(self, kind, value)

    def _held(self, now):
        return self._awaiting and now - self._sent_at < FRAME_ACK_TIMEOUT

    def _show(self, jpeg):
        with self._cond:
            self._awaiting, self._sent_at = True, self.clock()
            self.last_frame = (jpeg, time.monotonic())
        self.emit("frame", jpeg)


class HttpStream(Source):
    """A source on one HTTP connection that stays open, reconnected when it drops."""

    def _run(self):
        fails, played = 0, False
        while not self._stop.is_set():
            began, self._opened, self._got = self.clock(), False, False
            text, refused = "the camera stream ended", False
            try:
                self._session()
            except Unsupported as e:
                text, refused = str(e), True
            except Exception as e:   # the network, OrcaSlicer's permission, a broken stream: said, and tried again
                text = str(e) or type(e).__name__
            if self._stop.is_set():
                return
            played = played or self._got
            fails = 0 if self._got and self.clock() - began >= STEADY_S else fails + 1
            refused = refused or self._opened and not self._got
            # One that never played is not there. One that did may only be restarting (a new resolution).
            if refused and not played or (refused or self._got) and fails >= MAX_FAILS:
                self.emit("unsupported", text)
                return
            if not self._got and not refused and (not played or fails > 1):
                self.emit("error", text)
            self._stop.wait(min(BACKOFF[0] * 2 ** min(fails - 1, 8), BACKOFF[1]) if fails else RECONNECT_S)

    def _chunks(self, path, types):
        """Connect and yield the body as it arrives. Unsupported for any answer that is not one of these types."""
        conn, target, headers = self.client.stream_request(path, STALL_S)
        resp, began = None, self.clock()
        try:
            conn.connect()
            self._sock = conn.sock
            if self._stop.is_set():   # stop() came before there was a socket to shut
                return
            conn.request("GET", target, headers=headers)
            resp = conn.getresponse()
            if resp.status in (401, 403):   # a login missing is not a stream missing: tried again, never given up
                raise StreamError(tr("access denied (%s); set the API key in the printer connection settings")
                                  % ("HTTP %d" % resp.status))
            if resp.status not in (200, 206):
                raise Unsupported("HTTP %d" % resp.status)
            kind = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if kind not in types:
                raise Unsupported("the camera answered with %s" % (kind or "no type"))
            self._opened = True
            while not self._stop.is_set():
                chunk = resp.read1(READ)
                if not chunk:
                    return
                yield chunk
                if not self._got and self.clock() - began > NO_FRAME_S:
                    raise Unsupported("the camera stream has no picture")
        finally:
            self._sock = None
            if resp is not None:
                resp.close()
            conn.close()


class H264Relay(HttpStream):
    """Extended Firmware's H.264 stream for the page's own player, at the rate the firmware is set to. ack(): the page
    took a payload; while MAX_UNACKED are outstanding, payloads are dropped up to the next keyframe. resend_init(): a
    player that (re)attached gets the init segment again (it then waits for a keyframe)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init = None
        self._unacked, self._skipping, self._acked_at = 0, False, 0.0

    def ack(self):
        """A picture's ack says nothing about the video."""

    def video_ack(self):
        with self._cond:
            self._unacked = max(0, self._unacked - 1)
            self._acked_at = self.clock()

    def resend_init(self):
        init = self._init
        if init is not None:
            with self._cond:   # acks the old player owed will never come
                self._unacked, self._skipping = 0, False
            self.emit("video", init)

    def _session(self):
        remux, batch = AnnexBRemuxer(), Batcher()
        self._init = None
        with contextlib.closing(self._chunks(self.path + H264_STREAM[len("/webcam/"):], ("video/h264",))) as body:
            for chunk in body:
                now = self.clock()
                for event in remux.feed(chunk, now * 1000):
                    if event[0] == "init":
                        self._media(batch.flush())
                        self._start(event[1], event[2])
                    else:
                        self._media(batch.add(event[1], event[2]))
                self._media(batch.due(now))

    def _start(self, codec, init):
        self._init = {"codec": codec, "init": init}
        with self._cond:
            self._unacked, self._skipping = 0, False
        self.emit("video", self._init)

    def _media(self, payloads):
        for data, key in payloads:
            self._got = True
            if self._room(key):
                self.emit("video", {"data": data, "key": key})

    def _room(self, key):
        """Whether the page keeps up; else skip to a keyframe rather than queue without end."""
        with self._cond:
            now = self.clock()
            if self._unacked and now - self._acked_at > VIDEO_ACK_TIMEOUT:
                self._unacked = 0
            if self._unacked >= MAX_UNACKED or self._skipping and not key:
                self._skipping = True
                return False
            self._skipping = False
            if not self._unacked:
                self._acked_at = now   # the timeout runs from the first payload not acknowledged
            self._unacked += 1
            return True


class MjpegStream(HttpStream):
    """Extended Firmware's MJPEG stream: one thread reads it and keeps only the latest picture, another hands that to the
    page at most `fps` times a second, never before the page showed the last one (or FRAME_ACK_TIMEOUT passed)."""
    _latest = None

    def _loops(self):
        return self._run, self._send

    def _session(self):
        splitter = FrameSplitter()
        with contextlib.closing(self._chunks(self.path + MJPEG_STREAM[len("/webcam/"):], ("multipart/x-mixed-replace", "image/jpeg"))) as body:
            for chunk in body:
                frames = splitter.feed(chunk)
                if frames:
                    self._got = True
                    with self._cond:
                        self._latest = frames[-1]
                        self._cond.notify_all()

    def _send(self):
        due = 0.0
        while not self._stop.is_set():
            with self._cond:
                now = self.clock()
                if self._latest is None or self._held(now):
                    self._cond.wait(0.05)
                    continue
                if now < due:
                    self._cond.wait(min(max(0.002, due - now), 0.05))
                    continue
                frame, self._latest = self._latest, None
                step = 1.0 / self.fps
                due = due + step if now - due < step else now + step   # keeps the rate through a late picture
            self._show(frame)


class SnapshotPoller(Source):
    """One GET per picture. An unchanged picture is not sent again, and slows the asking down to FRAME_SLOWEST until it
    changes: the official firmware renews its picture at its own pace, about once a second."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.wait, self.same = 1.0 / self.fps, 0
        self._keepalive_at = -math.inf

    def set_fps(self, fps):
        self.wait = 1.0 / fps
        super().set_fps(fps)

    def _run(self):
        while not self._stop.is_set():
            began = self.clock()
            try:
                self.poll()
            except Exception as e:   # the camera has its own error and retry: the status goes on
                self.emit("error", str(e) or type(e).__name__)
                self._stop.wait(CAMERA_RETRY)
                continue
            self._pause(began)

    def poll(self):
        data = self._fetch()
        if self._stop.is_set():
            return
        if self.last_frame is not None and self.last_frame[0] == data:
            self.last_frame = (data, time.monotonic())   # still the picture on screen: Save picture may use it
            self.same += 1
            if self.same >= FRAME_SAME_BEFORE_SLOWING:
                self.wait = min(self.wait * 2, FRAME_SLOWEST)
            return
        self.same = 0
        self.wait = max(1.0 / self.fps, self.wait / 2)
        self._show(data)

    def _fetch(self):
        if not self.extended and self.clock() - self._keepalive_at >= CAMERA_KEEPALIVE:
            self._keepalive_at = self.clock()
            try:   # registered for websocket clients only
                self.client.ws_call("camera.start_monitor", {"domain": "lan", "interval": 0}, timeout=4)
            except (PrinterError, OSError, ValueError) as e:
                self.log("u1control: camera.start_monitor: %s" % e)
        return snapshot(self.client, ext_snapshot(self.path) if self.extended else STOCK_CAMERA)

    def _pause(self, began):
        with self._cond:
            while not self._stop.is_set():
                now = self.clock()
                left = began + self.wait - now
                if left <= 0 and not self._held(now):
                    return
                self._cond.wait(left if left > 0 else 0.05)


def ext_snapshot(folder):
    """The Extended Firmware's snapshot of the camera in folder (/webcam/ or /webcam2/)."""
    return folder + EXT_CAMERA[len("/webcam/"):]


def snapshot(client, path):
    """One JPEG from the printer."""
    data, _ = client.raw("GET", path, headers=NO_CACHE, timeout=4)
    if data[:2] != SOI:
        raise PrinterError(tr("camera returned no image"))
    return data


# ---------------------------------------------------------------------- choosing one

class Camera:
    """Runs the best source while a page wants the camera. want(): None, or (key, client, extended, mse): key changes
    with the printer and whenever the camera is turned on anew (every source is then tried again), extended: the printer
    runs Extended Firmware, mse: every page watching can play H.264. publish(message): to the pages."""

    def __init__(self, want, publish, log=print, fps=5.0, clock=time.monotonic):
        self.want, self.publish, self.log, self.fps, self.clock = want, publish, log, fps, clock
        self.source = None
        self._key, self._refused = None, {}   # source class -> (times refused, until)
        self._lock, self._drops = threading.Lock(), 0
        self._wake, self._closed = threading.Event(), False
        self._thread = threading.Thread(target=self._run, name="u1control-camera", daemon=True)
        self._thread.start()

    # ---- called by the service
    def wake(self):
        """A lease or the printer changed: look again now."""
        self._wake.set()

    def drop(self):
        """The printer changed: nothing more from the old one's camera."""
        with self._lock:
            self._drops += 1
            self._swap(None)
        self._wake.set()

    def close(self):
        self._closed = True
        self.drop()
        if self._thread is not threading.current_thread():
            self._thread.join(1.0)

    def set_fps(self, fps):
        self.fps = fps
        source = self.source
        if source is not None:
            source.set_fps(fps)

    def ack(self):
        source = self.source
        if source is not None:
            source.ack()

    def video_ack(self):
        if isinstance(self.source, H264Relay):
            self.source.video_ack()

    def video_reset(self):
        """A page's player (re)attached: it needs the stream's init segment."""
        source = self.source
        if isinstance(source, H264Relay):
            source.resend_init()

    def video_error(self):
        """A page's player could not play the stream: no H.264 until the camera is turned on anew."""
        if isinstance(self.source, H264Relay):
            self._refuse(H264Relay, "the page could not play the stream", math.inf)

    def picture(self, client):
        """(JPEG, time.monotonic()) last shown from this printer, or None."""
        source = self.source
        return source.last_frame if source is not None and source.client is client else None

    def streaming(self, client):
        """Whether the page plays this printer's video itself, so there is no picture here to save."""
        source = self.source
        return isinstance(source, H264Relay) and source.client is client

    # ---- its own thread
    def _run(self):
        while not self._closed:
            try:
                self._tick()
            except Exception as e:   # never let it die: there would be no camera until a restart
                self.log("u1control: camera round failed: %s\n%s" % (e, traceback.format_exc()))
            self._wake.wait(TICK if self.source is not None else None)   # nothing to watch over: only a wake-up
            self._wake.clear()

    def _tick(self):
        drops = self._drops
        want = self.want()
        with self._lock:
            if self._closed or drops != self._drops:   # the printer changed meanwhile: drop() woke us again
                return
            if want is None:
                self._key = None
                self._swap(None)
                return
            key, client, extended, mse, *more = want   # more: the camera's folder (default /webcam/)
            if key != self._key:
                self._key, self._refused = key, {}
                self._swap(None)
            kind = self._pick(extended, mse)
            if type(self.source) is not kind or not self.source.alive:
                self._swap(kind(client, self._on, extended, self.fps, self.log, self.clock, *more[:1]))

    def _swap(self, source):   # caller holds self._lock
        old, self.source = self.source, source
        if old is not None:
            old.stop()
        if source is not None:
            source.start()

    def _pick(self, extended, mse):
        now = self.clock()
        for kind in (H264Relay, MjpegStream) if extended else ():
            if (mse or kind is not H264Relay) and now >= self._refused.get(kind, (0, 0.0))[1]:
                return kind
        return SnapshotPoller

    def _refuse(self, kind, why, wait=None):
        times = self._refused.get(kind, (0, 0.0))[0] + 1
        wait = wait or min(REFUSED_S[0] * 5 ** (times - 1), REFUSED_S[1])
        self._refused = {**self._refused, kind: (times, self.clock() + wait)}
        self.log("u1control: camera: %s not used (%s)" % (kind.__name__, why))
        self._wake.set()

    def _on(self, source, kind, value):
        """A source's event, on its thread; one that was replaced has nothing more to say."""
        if source is not self.source:
            return
        if kind == "unsupported":
            self._refuse(type(source), value)
        elif kind == "frame":
            self.publish({"type": "frame", "image": "data:image/jpeg;base64," + base64.b64encode(value).decode()})
        elif kind == "video":
            self.publish({"type": "video", **{k: base64.b64encode(v).decode() if isinstance(v, bytes) else v
                                              for k, v in value.items()}})
        else:
            self.publish({"type": "camera_error", "error": value})
