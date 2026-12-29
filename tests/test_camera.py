"""The live camera (camera.py): H.264 to fragmented MP4, the 50 ms payloads, the three sources against a small fake of the
Extended Firmware's camera server, and how they fall back. tests/camera_30fps.h264 is two seconds of ffmpeg's test
picture (H.264 High 640x360, 30 fps, two slices a picture, a keyframe every 15 pictures). Playback of the same bytes in a browser is
ui/tests/page/run.mjs ("camera: the page plays the H.264 stream itself").
Run: python3 -m unittest tests/test_camera.py -v"""

import contextlib
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import camera  # noqa: E402
from moonraker import Moonraker, PrinterError  # noqa: E402
from service import Service, Target  # noqa: E402
from test_u1control import wait_for  # noqa: E402

with open(os.path.join(ROOT, "tests", "camera_30fps.h264"), "rb") as _f:
    SAMPLE = _f.read()
AUD = b"\x00\x00\x00\x01\x09"
PICTURES = [AUD + p for p in SAMPLE.split(AUD)[1:]]   # 60 of them
JPEG = b"\xff\xd8\xff\xe0" + b"picture" * 20 + b"\xff\xd9"


def nals(data):
    """The NAL units of an Annex B stream, without start codes."""
    return [n.rstrip(b"\x00") for n in data.split(b"\x00\x00\x01")[1:]]


def annexb(units, code=b"\x00\x00\x01"):
    return b"".join(code + n for n in units)


def boxes(data):
    out, off = [], 0
    while off < len(data):
        size = struct.unpack(">I", data[off:off + 4])[0]
        out.append((data[off + 4:off + 8], data[off + 8:off + size]))
        off += size
    return out


def find(data, *path):
    body = next(b for k, b in boxes(data) if k == path[0])
    return find(body, *path[1:]) if len(path) > 1 else body


def samples(payload):
    """[(decode time, duration, flags, mdat)] of a payload's moof+mdat pairs; checks that each points at its data."""
    out, parts = [], boxes(payload)
    for (moof_kind, moof), (mdat_kind, mdat) in zip(parts[::2], parts[1::2], strict=True):
        assert (moof_kind, mdat_kind) == (b"moof", b"mdat")
        trun = find(moof, b"traf", b"trun")
        count, offset, duration, size, flags, cts = struct.unpack(">IiIIIi", trun[4:28])
        assert (count, offset, size, cts) == (1, len(moof) + 16, len(mdat), 0)
        out.append((struct.unpack(">Q", find(moof, b"traf", b"tfdt")[4:12])[0], duration, flags, mdat))
    return out


def units(mdat):
    """The NAL units of one sample (4-byte lengths)."""
    out, off = [], 0
    while off < len(mdat):
        size = struct.unpack(">I", mdat[off:off + 4])[0]
        out.append(mdat[off + 4:off + 4 + size])
        off += 4 + size
    return out


def remux(pictures, times=None):
    r, events = camera.AnnexBRemuxer(), []
    for n, p in enumerate(pictures):
        events += r.feed(p, times[n] if times else n * 100 / 3)
    return events


class BitWriter:
    def __init__(self):
        self.bits = ""

    def u(self, n, v):
        self.bits += format(v, "0%db" % n)
        return self

    def ue(self, *values):
        for v in values:
            s = format(v + 1, "b")
            self.bits += "0" * (len(s) - 1) + s
        return self

    def bytes(self):
        s = self.bits + "1"
        return int(s + "0" * (-len(s) % 8), 2).to_bytes((len(s) + 7) // 8, "big")


def make_sps(vui=None, sid=0):
    """A baseline 1280x720 SPS; vui: (num_units_in_tick, time_scale)."""
    w = BitWriter().u(8, 66).u(8, 0xC0).u(8, 31).ue(sid, 0, 2, 1).u(1, 0).ue(79, 44).u(1, 1).u(1, 1).u(1, 0)
    if vui is None:
        w.u(1, 0)
    else:   # sample aspect ratio, overscan, colours and chroma location before the timing
        w.u(1, 1).u(1, 1).u(8, 255).u(16, 1).u(16, 1).u(1, 1).u(1, 0).u(1, 1).u(4, 10).u(1, 1).u(24, 0x010101)
        w.u(1, 1).ue(0, 0).u(1, 1).u(32, vui[0]).u(32, vui[1]).u(1, 1)
    raw, out, zeros = b"\x67" + w.bytes(), bytearray(), 0
    for b in raw:   # emulation prevention
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


SMALL_PPS = b"\x68\xce\x3c\x80"
KEY, DELTA = b"\x65\x88\x11\x22", b"\x41\x9a\x33\x44"         # first_mb_in_slice 0: the byte after the header starts with a 1
KEY_2ND, DELTA_2ND = b"\x65\x40\x55\x66", b"\x41\x40\x77\x88"   # a later slice of the same picture


class RemuxTests(unittest.TestCase):
    def test_init_then_one_fragment_per_picture(self):
        events = remux(PICTURES)
        self.assertEqual([e[0] for e in events], ["init"] + ["media"] * 59)   # the last one waits for the next
        self.assertEqual(events[0][1], "avc1.640028")
        self.assertEqual(find(events[0][2], b"moov", b"trak", b"tkhd")[-8:], struct.pack(">II", 640 << 16, 360 << 16))
        self.assertEqual([e[2] for e in events[1:]], [n % 15 == 0 for n in range(59)])
        end = 0
        for n, (_, data, key) in enumerate(events[1:]):
            (dts, duration, flags, mdat), = samples(data)
            self.assertEqual((dts, flags), (end, camera.SYNC if key else camera.NON_SYNC))
            self.assertIn(duration, (33, 34))
            self.assertEqual([u[0] & 0x1F for u in units(mdat)], [5 if key else 1] * 2)   # both slices, nothing else
            end += duration

    def test_the_avcc_holds_the_parameter_sets(self):
        init = remux(PICTURES[:2])[0][2]
        sps, pps = (next(n for n in nals(PICTURES[0]) if n[0] & 0x1F == k) for k in (7, 8))
        avcc = (b"\x01" + sps[1:4] + b"\xff\xe1" + struct.pack(">H", len(sps)) + sps + b"\x01" + struct.pack(">H", len(pps)) + pps
                + b"\xfd\xf8\xf8\x00")   # High: 4:2:0, 8 bit
        self.assertIn(struct.pack(">I", 8 + len(avcc)) + b"avcC" + avcc, init)

    def test_chunking_does_not_matter(self):
        whole = camera.AnnexBRemuxer().feed(SAMPLE, 0)
        self.assertEqual(len(whole), 60)
        rnd = random.Random(7)
        for biggest in (1, 5, 700, 65536):
            with self.subTest(biggest=biggest):
                r, got, i, data = camera.AnnexBRemuxer(), [], 0, SAMPLE if biggest > 5 else SAMPLE[:6000]
                while i < len(data):
                    n = rnd.randint(1, biggest)
                    got += r.feed(data[i:i + n], 0)
                    i += n
                self.assertEqual(got, whole[:len(got)])
                self.assertGreaterEqual(len(got), 60 if biggest > 5 else 2)

    def test_three_and_four_byte_start_codes_and_no_delimiters(self):
        stream = [make_sps(), SMALL_PPS, KEY, KEY_2ND, DELTA, DELTA_2ND, DELTA, DELTA]
        for code in (b"\x00\x00\x01", b"\x00\x00\x00\x01"):
            events = camera.AnnexBRemuxer().feed(annexb(stream, code), 0)
            self.assertEqual([units(samples(e[1])[0][3]) for e in events[1:]], [[KEY, KEY_2ND], [DELTA, DELTA_2ND], [DELTA]])
            self.assertEqual([e[2] for e in events[1:]], [True, False, False])

    def test_nothing_before_sps_pps_and_a_keyframe(self):
        self.assertEqual(remux(PICTURES[1:15]), [])                     # no parameter sets, no keyframe
        late = remux(PICTURES[7:20])                                    # joined in the middle of a group
        self.assertEqual((late[0][0], late[1][2], samples(late[1][1])[0][0]), ("init", True, 0))
        r = camera.AnnexBRemuxer()
        self.assertEqual(r.feed(annexb([make_sps(), KEY, DELTA, DELTA]), 0), [])                    # no PPS yet
        self.assertEqual(r.feed(annexb([SMALL_PPS, DELTA, DELTA]), 0), [])                          # no keyframe since
        self.assertEqual([e[0] for e in r.feed(annexb([KEY, DELTA]), 0)], ["init", "media"])

    def test_a_new_sps_starts_a_new_stream_and_a_repeated_one_does_not(self):
        other = bytes([*make_sps()[:3], 40, *make_sps()[4:]])           # level 4.0 instead of 3.1
        one = [make_sps(), SMALL_PPS, KEY, DELTA]
        events = remux([annexb(one), annexb(one), annexb([other, SMALL_PPS, DELTA, KEY, DELTA, DELTA])])
        self.assertEqual([e[0] for e in events], ["init"] + ["media"] * 4 + ["init"] + ["media"] * 2)
        self.assertEqual((events[0][1], events[5][1]), ("avc1.42c01f", "avc1.42c028"))
        self.assertEqual(samples(events[6][1])[0][0], 0)                # its decode times start again
        self.assertTrue(events[6][2])                                   # the delta picture before its keyframe is left out

    def test_a_second_pps_is_added_once(self):
        second = b"\x68" + BitWriter().ue(1, 0).u(6, 0).bytes()
        stream = [make_sps(), SMALL_PPS, KEY, second, SMALL_PPS, KEY, second, SMALL_PPS, KEY, DELTA]
        events = camera.AnnexBRemuxer().feed(annexb(stream), 0)
        self.assertEqual([e[0] for e in events], ["init", "media", "init", "media", "media"])

    def test_the_vui_gives_the_usual_duration(self):
        self.assertEqual(camera.sps_info(make_sps()), {"width": 1280, "height": 720, "chroma": 1, "depth": (8, 8), "ms": None})
        self.assertEqual(camera.sps_info(make_sps((1, 50)))["ms"], 40)    # 25 fps
        for nonsense in ((0, 50), (1, 0), (1, 100000), (50, 1)):
            self.assertIsNone(camera.sps_info(make_sps(nonsense))["ms"], nonsense)
        events = camera.AnnexBRemuxer().feed(annexb([make_sps((1, 50)), SMALL_PPS, KEY, DELTA, DELTA]), 0)
        self.assertGreater(samples(events[1][1])[0][1], self.durations([0, 0])[0])   # no clock yet: the stream's own word

    def durations(self, times):
        return [samples(e[1])[0][1] for e in remux(PICTURES[:len(times)], times) if e[0] == "media"]

    def test_durations_follow_the_clock(self):
        self.assertEqual(self.durations([0, 40, 80, 120]), [40, 40, 40])
        self.assertEqual(self.durations([0, 5000, 5040, 5080]), [1000, 40, 40])   # a stall: at most 1 s, then on as usual
        burst = self.durations([0, 40, 40, 40, 160])                    # a burst is spread over the gap after it
        self.assertEqual(sum(burst), 160)
        self.assertGreater(min(burst), 25)

    def test_bursts_never_drift_away_from_real_time(self):
        for burst in (1, 4, 15):
            with self.subTest(burst=burst):
                times = [n // burst * burst * 100 / 3 for n in range(60)]
                done = 59 // burst * burst - burst                       # up to where the last burst but one began
                self.assertLess(abs(sum(self.durations(times)[:done]) - times[done]), 50)
        steady = self.durations([n // 4 * 4 * 100 / 3 for n in range(60)])
        self.assertTrue(all(20 <= d <= 60 for d in steady), steady)     # four at a time still plays evenly
        fast = self.durations([n * 10 for n in range(60)])              # 100 fps: not what a 16 ms floor can follow
        self.assertGreaterEqual(min(fast), camera.MIN_MS)

    def test_broken_streams(self):
        with self.assertRaises(camera.StreamError):                     # a web page, an MJPEG stream: no start code at all
            camera.AnnexBRemuxer().feed(b"<html>" * 50000, 0)
        with self.assertRaises(camera.StreamError):
            camera.AnnexBRemuxer().feed(annexb([make_sps()]) + b"\xaa" * (camera.MAX_NAL + 1), 0)
        with self.assertRaises(camera.StreamError):                     # an SPS of nothing
            camera.AnnexBRemuxer().feed(annexb([b"\x67\x42\x00\x1f\x80\x00\x10", SMALL_PPS, KEY, DELTA]), 0)
        with self.assertRaises(camera.StreamError):                     # 16384 wide
            w = BitWriter().u(8, 66).u(8, 0xC0).u(8, 31).ue(0, 0, 2, 1).u(1, 0).ue(1023, 44).u(1, 1).u(1, 1).u(1, 0).u(1, 0)
            camera.sps_info(b"\x67" + w.bytes())
        rnd = random.Random(3)
        for _ in range(100):
            junk = bytes(rnd.choice((0, 0, 1, rnd.randrange(256))) for _ in range(3000))
            with contextlib.suppress(ValueError):
                camera.AnnexBRemuxer().feed(junk, 0)                    # a StreamError at most

    def test_damage_in_the_middle_goes_on_at_the_next_start_code(self):
        damaged = PICTURES[:3] + [PICTURES[3][:40] + b"\xff" * 300] + PICTURES[4:8]
        self.assertEqual([e[0] for e in remux(damaged)], ["init"] + ["media"] * 7)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_ffmpeg_decodes_every_picture(self):
        events = remux(PICTURES)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.mp4")
            with open(path, "wb") as f:
                f.write(events[0][2] + b"".join(e[1] for e in events[1:]))
            r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-stats", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stderr.strip(), r"^frame=\s*59 [^\n]*$")     # every picture, no complaint


class BatcherTests(unittest.TestCase):
    def run_at(self, step, keys):
        """The payloads of pictures `step` s apart, as (names, key); one read a picture."""
        batch, out = camera.Batcher(), []
        for n, key in enumerate(keys):
            out += batch.add(bytes([65 + n]), key) + batch.due(n * step)
        return [(d.decode(), k) for d, k in out]

    def test_the_first_picture_goes_at_once_then_two_a_payload_at_30_fps(self):
        self.assertEqual(self.run_at(1 / 30, [True] + [False] * 6), [("A", True), ("BC", False), ("DE", False), ("FG", False)])

    def test_slow_streams_are_never_held_back(self):
        self.assertEqual(self.run_at(0.1, [True, False, False]), [("A", True), ("B", False), ("C", False)])

    def test_a_keyframe_begins_its_payload(self):
        self.assertEqual(self.run_at(1 / 30, [True, False, True, False, False]), [("A", True), ("B", False), ("C", True), ("DE", False)])

    def test_at_most_four_pictures(self):
        batch, out = camera.Batcher(), []
        batch.add(b"A", True), batch.due(0)
        for _ in range(9):
            out += batch.add(b"B", False)
        self.assertEqual([len(d) for d, _ in out], [4, 4])
        self.assertEqual(batch.due(0.01), [])                            # a payload went just now
        self.assertEqual(batch.due(0.06), [(b"B", False)])

    def test_every_key_payload_of_a_stream_begins_with_its_keyframe(self):
        for step in (0.001, 0.01, 1 / 30, 0.2):
            batch, payloads, r = camera.Batcher(), [], camera.AnnexBRemuxer()
            for n, p in enumerate(PICTURES):
                for e in r.feed(p, n * step * 1000):
                    if e[0] == "media":
                        payloads += batch.add(e[1], e[2])
                payloads += batch.due(n * step)
            payloads += batch.flush()
            seen = 0
            for data, key in payloads:
                flags = [s[2] == camera.SYNC for s in samples(data)]
                self.assertEqual((flags[0], any(flags[1:])), (key, False), step)
                self.assertLessEqual(len(flags), camera.BATCH_FRAMES)
                seen += len(flags)
            self.assertEqual(seen, 59)


class SplitterTests(unittest.TestCase):
    def test_pictures_cut_anywhere(self):
        pictures = [b"\xff\xd8" + bytes([n]) * 50 + b"\xff\x00\xff\xd9" for n in range(5)]
        stream = b"".join(b"--b\r\nContent-Type: image/jpeg\r\n\r\n" + p + b"\r\n" for p in pictures)
        for size in (1, 2, 3, 17, 1000):
            s, got = camera.FrameSplitter(), []
            for i in range(0, len(stream), size):
                got += s.feed(stream[i:i + size])
            self.assertEqual(got, pictures, size)

    def test_a_picture_without_an_end_is_given_up(self):
        s = camera.FrameSplitter(limit=100)
        self.assertEqual(s.feed(b"\xff\xd8" + b"x" * 200), [])
        self.assertEqual(s.feed(JPEG), [JPEG])


class CameraServer:
    """The camera part of the U1's web server. h264 / mjpeg / snapshot: a function(handler), or None for a 404."""

    def __init__(self, test, h264=None, mjpeg=None, snapshot=None, page=None):
        self.hits = []
        routes = {camera.H264_STREAM: h264, camera.MJPEG_STREAM: mjpeg, camera.EXT_CAMERA: snapshot, camera.STOCK_CAMERA: page}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                answer = routes.get(self.path)
                with contextlib.suppress(OSError):
                    if answer is None:
                        self.reply(404, "text/html", b"<html>no</html>")
                    else:
                        answer(self)

            def reply(self, status, kind, body=b""):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # Measure stream rates on the camera's timeline. Runner sleeps can exceed a frame interval.
        self.server.frame_time = 0.0
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)
        self.host = "127.0.0.1:%d" % self.server.server_address[1]
        self.client = Moonraker(self.host)

    def clock(self):
        return self.server.frame_time


def h264(pictures=PICTURES, step=1 / 30, loops=100, hold=0.0):
    def answer(handler):
        handler.reply(200, "video/h264; charset=binary")
        for _ in range(loops):
            for p in pictures:
                handler.server.frame_time += step
                handler.wfile.write(p)
                time.sleep(step)
        time.sleep(hold)
    return answer


def mjpeg(step=1 / 30, count=3000):
    def answer(handler):
        handler.reply(200, "multipart/x-mixed-replace;boundary=b")
        for n in range(count):
            handler.server.frame_time += step
            handler.wfile.write(b"--b\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8%06d\xff\xd9\r\n" % n)
            time.sleep(step)
    return answer


def plain(status, kind, body):
    return lambda handler: handler.reply(status, kind, body)


class SourceTests(unittest.TestCase):
    def source(self, kind, client, ack=True, **options):
        self.events = events = []

        def emit(source, what, value):
            events.append((what, value, source.clock()))
            if ack and what == "frame":
                source.ack()
        source = kind(client, emit, log=lambda m: None, **options)
        self.addCleanup(source.stop)
        source.start()
        return source

    def of(self, kind):
        return [e[1] for e in self.events if e[0] == kind]


class H264RelayTests(SourceTests):
    def test_init_then_payloads_at_half_the_picture_rate(self):
        server = CameraServer(self, h264=h264())
        relay = self.source(camera.H264Relay, server.client, clock=server.clock)
        self.assertTrue(wait_for(lambda: len(self.of("video")) >= 12))
        relay.stop()
        video = self.of("video")
        self.assertEqual((video[0]["codec"], video[0]["init"][4:8], video[1]["key"]), ("avc1.640028", b"ftyp", True))
        self.assertEqual(server.hits, [camera.H264_STREAM])              # the fixed address, without a query
        pictures = [s for v in video[1:] for s in samples(v["data"])]
        times = [e[2] for e in self.events]
        self.assertGreater(len(pictures), 1.4 * (len(video) - 1))        # about two pictures a payload
        self.assertLess(len(video) / (times[-1] - times[0]), 22)
        self.assertEqual([p[0] for p in pictures], sorted({p[0] for p in pictures}))
        for v in video[1:]:
            self.assertEqual(samples(v["data"])[0][2] == camera.SYNC, v["key"])

    def test_answers_that_are_not_the_stream_are_unsupported(self):
        for name, answer in {"404": None, "502": plain(502, "video/h264", b""), "a page": plain(200, "text/html", b"<html>"),
                             "not H.264": plain(200, "video/h264", b"\xff\xd8" * 200000), "ends at once": plain(200, "video/h264", b""),
                             "no keyframe": h264(PICTURES[1:10], 0, 1)}.items():
            with self.subTest(name):
                relay = self.source(camera.H264Relay, CameraServer(self, h264=answer).client)
                self.assertTrue(wait_for(lambda: self.of("unsupported")))
                self.assertEqual([e[0] for e in self.events], ["unsupported"])
                self.assertTrue(wait_for(lambda: not relay.alive))       # it has ended

    def test_data_without_a_picture_gives_up_in_time(self):
        with mock.patch.object(camera, "NO_FRAME_S", 0.2):
            self.source(camera.H264Relay, CameraServer(self, h264=h264(PICTURES[1:10], 0.02)).client)
            self.assertTrue(wait_for(lambda: self.of("unsupported")))

    def test_a_printer_that_is_away_is_an_error_tried_again(self):
        # Each connection is refused at once. A closed local port measured the OS instead: Windows retries a refused
        # localhost connection for about 2 s, so six tries did not fit in wait_for's 5 s on the Windows runner.
        server = CameraServer(self)
        server.server.shutdown()
        server.server.server_close()
        stream_request = server.client.stream_request

        def refused(path, timeout):
            conn, target, headers = stream_request(path, timeout)
            conn.connect = mock.Mock(side_effect=ConnectionRefusedError("Connection refused"))
            return conn, target, headers
        with mock.patch.object(camera, "BACKOFF", (0.01, 0.01)), mock.patch.object(server.client, "stream_request", refused):
            relay = self.source(camera.H264Relay, server.client)
            self.assertTrue(wait_for(lambda: len(self.of("error")) >= 6))
        self.assertTrue(relay.alive and not self.of("unsupported"))
        self.assertEqual(set(self.of("error")[:6]), {"Connection refused"})

    def test_a_dropped_stream_starts_anew_and_one_that_keeps_dropping_is_given_up(self):
        server = CameraServer(self, h264=h264(PICTURES[:6], 0.005, 1))
        with mock.patch.object(camera, "BACKOFF", (0.01, 0.01)):
            self.source(camera.H264Relay, server.client)
            self.assertTrue(wait_for(lambda: self.of("unsupported")))
        self.assertEqual(len([v for v in self.of("video") if "init" in v]), camera.MAX_FAILS)
        self.assertEqual(self.of("error"), [])                           # it played each time: no error shown

    def test_a_stream_that_played_may_restart_behind_a_502(self):
        """Another resolution restarts the camera service: nginx answers 502 for a moment."""
        answers = iter([h264(PICTURES[:6], 0.005, 1), plain(502, "text/html", b""), h264()])
        server = CameraServer(self, h264=lambda handler: next(answers)(handler))
        with mock.patch.object(camera, "BACKOFF", (0.01, 0.01)):
            self.source(camera.H264Relay, server.client)
            self.assertTrue(wait_for(lambda: len([v for v in self.of("video") if "init" in v]) == 2))
        self.assertEqual(self.of("unsupported") + self.of("error"), [])

    def test_a_page_that_falls_behind_goes_on_at_a_keyframe(self):
        relay = camera.H264Relay(None, lambda *e: events.append(e), log=lambda m: None, clock=lambda: clock[0])
        events, clock = [], [100.0]
        for n in range(camera.MAX_UNACKED + 5):
            relay._media([(b"x", n == 0)])
        self.assertEqual(len(events), camera.MAX_UNACKED)
        for _ in range(10):
            relay.video_ack()
        relay._media([(b"delta", False)])
        self.assertEqual(len(events), camera.MAX_UNACKED)                # room again, but no keyframe yet
        relay._media([(b"key", True), (b"delta", False)])
        self.assertEqual([e[2]["key"] for e in events[-2:]], [True, False])
        for n in range(camera.MAX_UNACKED):
            relay._media([(b"x", True)])
        held = len(events)
        clock[0] += camera.VIDEO_ACK_TIMEOUT + 1                         # a page that reloaded owes acks for ever
        relay._media([(b"key", True)])
        self.assertEqual(len(events), held + 1)

    def test_a_player_that_attaches_gets_the_init_again(self):
        relay = self.source(camera.H264Relay, CameraServer(self, h264=h264()).client)
        relay.resend_init()                                              # nothing to send yet: no harm
        self.assertTrue(wait_for(lambda: len(self.of("video")) > 3))
        relay.resend_init()
        self.assertTrue(wait_for(lambda: len([v for v in self.of("video") if "init" in v]) == 2))

    def test_stop_never_waits_for_a_silent_printer(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        server = CameraServer(self, h264=lambda h: (h.reply(200, "video/h264", PICTURES[0]), gate.wait(20)))
        relay = self.source(camera.H264Relay, server.client)
        self.assertTrue(wait_for(lambda: relay._sock is not None))
        began = time.monotonic()
        relay.close()
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertTrue(wait_for(lambda: not relay.alive, 2))
        self.assertEqual(self.events, [])

    def test_stop_lets_go_of_the_socket_handle_on_windows_only(self):
        # Windows' shutdown leaves a read on a silent printer waiting, so stop() closes the handle there. The socket
        # object drops it first: the reader's next call fails and cannot reach a handle that was given out again.
        for windows in (True, False):
            mine, printer = socket.socketpair()
            mine.settimeout(5)   # a read that is not ended fails the test instead of hanging it
            self.addCleanup(mine.close)
            self.addCleanup(printer.close)
            held = mine.makefile("rb")   # as http.client's response holds it: mine.close() alone would close nothing
            self.addCleanup(held.close)
            relay = camera.H264Relay(FakeClient(), lambda *a: None)
            relay._sock = mine
            with mock.patch.object(camera, "WINDOWS", windows):
                relay.stop()
            self.assertEqual(mine.fileno() == -1, windows)
            if os.name == "nt" and not windows:
                continue   # mocking the POSIX branch cannot make Winsock wake a read on shutdown
            try:   # either way the read ends at once: shut down, or no handle left at all
                ended = held.read1(1) == b""
            except TimeoutError:
                ended = False
            except OSError:
                ended = True
            self.assertTrue(ended)

    def test_orcaslicers_permission_is_asked_for_the_host_only(self):
        server = CameraServer(self, h264=h264())
        with mock.patch("moonraker.ask_host_wide", side_effect=PermissionError("not allowed")) as ask:
            self.source(camera.H264Relay, server.client)
            self.assertTrue(wait_for(lambda: self.of("error")))
        self.assertEqual((ask.call_args.args[0], self.of("error")[0], server.hits), ("http://" + server.host, "not allowed", []))


class MjpegStreamTests(SourceTests):
    def rate(self, fps, seconds=1.5, step=1 / 30):
        server = CameraServer(self, mjpeg=mjpeg(step))
        source = self.source(camera.MjpegStream, server.client, fps=fps, clock=server.clock)
        self.assertTrue(wait_for(lambda: server.clock() >= seconds, 10))
        source.stop()
        times = [e[2] for e in self.events]
        self.assertEqual(server.hits, [camera.MJPEG_STREAM])             # one connection, the fixed address
        return (len(times) - 1) / (times[-1] - times[0])

    def test_thirty_pictures_a_second(self):
        rate = self.rate(30.0)
        self.assertGreater(rate, 20)                                     # ~30; a busy test machine may lose some
        self.assertLess(rate, 33)

    def test_never_more_than_camera_fps(self):
        self.assertAlmostEqual(self.rate(10.0), 10, delta=1.5)
        self.assertEqual(self.of("frame"), sorted(set(self.of("frame"))))   # the latest each time, none twice

    def test_the_next_picture_waits_for_the_page(self):
        clock = [0.0]
        server = CameraServer(self, mjpeg=mjpeg())
        source = self.source(camera.MjpegStream, server.client, ack=False, fps=30.0, clock=lambda: clock[0])
        self.assertTrue(wait_for(lambda: self.of("frame")))
        first = self.of("frame")[0]
        clock[0] = 0.4
        with source._cond:
            self.assertTrue(source._cond.wait_for(
                lambda: source._latest and int(source._latest[2:8]) > int(first[2:8]) + 5, timeout=5))
            latest = source._latest
            self.assertEqual(len(self.of("frame")), 1)
            self.assertEqual(source.last_frame[0], first)                # Save picture: the one on screen
            source.ack()
        self.assertTrue(wait_for(lambda: len(self.of("frame")) == 2))
        self.assertGreater(int(self.of("frame")[1][2:8]), int(first[2:8]) + 5)   # the latest, not a backlog
        self.assertGreaterEqual(self.of("frame")[1], latest)
        clock[0] += camera.FRAME_ACK_TIMEOUT - 0.01
        with source._cond:
            self.assertTrue(source._cond.wait_for(lambda: source._latest is not None, timeout=5))
            self.assertEqual(len(self.of("frame")), 2)
            clock[0] += 0.02
        self.assertTrue(wait_for(lambda: len(self.of("frame")) == 3))    # a lost ack

    def test_other_answers_are_unsupported(self):
        for name, answer in {"404": None, "a page": plain(200, "text/html", b"<html>"),
                             "no picture": plain(200, "multipart/x-mixed-replace; boundary=b", b"--b\r\n\r\nnothing")}.items():
            with self.subTest(name):
                self.source(camera.MjpegStream, CameraServer(self, mjpeg=answer).client)
                self.assertTrue(wait_for(lambda: self.of("unsupported")))
                self.assertFalse(self.of("frame") or self.of("error"))


class FakeClient:
    """A U1 whose camera picture is `picture`; counts the GETs and the keepalives."""

    def __init__(self, picture=JPEG):
        self.picture, self.gets, self.woken, self.ws_error = picture, [], 0, None

    def ws_call(self, method, params, timeout):
        assert method == "camera.start_monitor"
        self.woken += 1
        if self.ws_error:
            raise self.ws_error

    def raw(self, method, path, headers=None, timeout=None):
        self.gets.append((path, headers))
        return self.picture, {}


class SnapshotPollerTests(unittest.TestCase):
    """camera_fps is a ceiling: an unchanged picture is neither sent again nor asked for at that rate."""

    def poller(self, extended=False, fps=15.0):
        self.client, self.shown, self.logs, self.clock = FakeClient(b"\xff\xd8one"), [], [], [1000.0]
        return camera.SnapshotPoller(self.client, lambda s, kind, value: self.shown.append((kind, value)), extended, fps,
                                     self.logs.append, lambda: self.clock[0])

    def test_unchanged_picture_is_not_sent_again_and_needs_no_ack(self):
        p = self.poller()
        for _ in range(6):
            p.ack()
            p.poll()
        self.assertEqual((self.shown, p._awaiting), ([("frame", b"\xff\xd8one")], False))
        self.client.picture = b"\xff\xd8two"
        p.poll()
        self.assertEqual((len(self.shown), p.last_frame[0]), (2, b"\xff\xd8two"))

    def test_polling_slows_to_what_the_printer_renews_and_never_passes_the_ceiling(self):
        p = self.poller()
        for _ in range(12):
            p.poll()
        self.assertEqual(p.wait, camera.FRAME_SLOWEST)                   # a still picture: once a second
        self.client.picture = b"\xff\xd8two"
        p.poll()
        self.assertEqual(p.wait, camera.FRAME_SLOWEST / 2)               # it changes again: ask faster
        for n in range(10):
            self.client.picture = b"\xff\xd8" + bytes([n])
            p.poll()
        self.assertAlmostEqual(p.wait, 1 / 15)
        p.set_fps(5)
        self.assertAlmostEqual(p.wait, 0.2)

    def test_the_official_firmware_is_kept_awake_every_50_seconds(self):
        p = self.poller()
        for at in (0, 10, 49, 50, 60):
            self.clock[0] = 1000.0 + at
            p.poll()
        self.assertEqual(self.client.woken, 2)
        self.assertEqual({path for path, _ in self.client.gets}, {camera.STOCK_CAMERA})   # one fixed address (GitHub #48)
        self.assertEqual(self.client.gets[0][1]["Cache-Control"], "no-cache")
        p = self.poller(extended=True)
        p.poll()
        self.assertEqual((self.client.woken, self.client.gets[0][0]), (0, camera.EXT_CAMERA))

    def test_a_failed_keepalive_is_logged_and_the_picture_still_read(self):
        p = self.poller()
        self.client.ws_error = PrinterError("ws down")
        p.poll()
        self.assertTrue(any("camera.start_monitor: ws down" in m for m in self.logs))
        self.assertEqual(self.shown[-1][0], "frame")

    def test_an_answer_that_is_no_picture_is_an_error(self):
        p = self.poller()
        self.client.picture = b"<html>"
        with self.assertRaisesRegex(PrinterError, "no image"):
            p.poll()

    def test_it_waits_for_the_ack_and_for_the_rate(self):
        p, done = self.poller(fps=20.0), threading.Event()
        p.clock = time.monotonic
        p.poll()
        t = threading.Thread(target=lambda: (p._pause(time.monotonic()), done.set()), daemon=True)
        t.start()
        self.assertFalse(done.wait(0.2))                                 # due, but the page has not shown the picture
        p.ack()
        self.assertTrue(done.wait(1))
        began = time.monotonic()
        p._pause(began)
        self.assertGreaterEqual(time.monotonic() - began, 0.045)


class ServiceCamera(unittest.TestCase):
    """The choice of source, driven by the pages' leases."""

    def service(self, server, kind="extended"):
        self.pub = []
        svc = Service(self.pub.append, log=lambda m: None)
        self.addCleanup(svc.close)
        svc.set_target(Target(server.host, name="Bench U1"))
        svc.firmware, svc.firmware_sure = {"kind": kind, "version": ""}, True
        svc._push_status = lambda: None
        svc.client.ws_call = lambda *a, **k: None
        return svc

    def watch(self, svc, mse=True, page="tab"):
        svc.touch(camera=True, mse=mse, page=page)

    def types(self):
        return {m["type"] for m in self.pub}

    def running(self, svc, kind):
        return wait_for(lambda: type(svc.camera.source) is kind)

    def test_h264_for_a_page_that_plays_it(self):
        svc = self.service(CameraServer(self, h264=h264(), mjpeg=mjpeg(), snapshot=plain(200, "image/jpeg", JPEG)))
        self.watch(svc)
        self.assertTrue(wait_for(lambda: len([m for m in self.pub if m["type"] == "video"]) > 3))
        first, second = [m for m in self.pub if m["type"] == "video"][:2]
        self.assertEqual((sorted(first), first["codec"], sorted(second), second["key"]),
                         (["codec", "init", "type"], "avc1.640028", ["data", "key", "type"], True))
        self.assertEqual(self.types(), {"video"})
        svc.touch(camera=False)
        self.assertTrue(wait_for(lambda: svc.camera.source is None))

    def test_mjpeg_for_a_page_that_does_not(self):
        server = CameraServer(self, h264=h264(), mjpeg=mjpeg())
        svc = self.service(server)
        self.watch(svc, mse=False)
        self.assertTrue(wait_for(lambda: "frame" in self.types()))
        self.assertEqual(server.hits, [camera.MJPEG_STREAM])
        self.assertTrue(self.pub[0]["image"].startswith("data:image/jpeg;base64,/9g"))

    def test_the_chain_falls_back_to_snapshots(self):
        server = CameraServer(self, snapshot=plain(200, "image/jpeg", JPEG))
        svc = self.service(server)
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "frame" in self.types()))
        self.assertEqual(server.hits[:3], [camera.H264_STREAM, camera.MJPEG_STREAM, camera.EXT_CAMERA])
        self.assertEqual(self.types(), {"frame"})                        # no error on the way
        self.watch(svc)
        time.sleep(0.5)
        self.assertEqual(server.hits.count(camera.H264_STREAM), 1)       # left alone for a while
        svc.touch(camera=False)
        self.watch(svc)                                                  # turned on anew: everything is tried again
        self.assertTrue(wait_for(lambda: server.hits.count(camera.H264_STREAM) == 2))

    def test_the_official_firmware_only_has_snapshots(self):
        server = CameraServer(self, h264=h264(), page=plain(200, "image/jpeg", JPEG))
        svc = self.service(server, "stock")
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "frame" in self.types()))
        self.assertEqual(set(server.hits), {camera.STOCK_CAMERA})

    def test_a_page_that_cannot_play_the_stream_gets_mjpeg(self):
        server = CameraServer(self, h264=h264(), mjpeg=mjpeg())
        svc = self.service(server)
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "video" in self.types()))
        svc.camera.video_error()
        self.assertTrue(wait_for(lambda: "frame" in self.types()))
        svc.camera.video_error()                                         # said again, late: MJPEG is not to blame
        self.watch(svc)
        self.assertIs(type(svc.camera.source), camera.MjpegStream)

    def test_the_rate_is_the_pages_not_the_print_states(self):
        server = CameraServer(self, mjpeg=mjpeg())
        svc = self.service(server)
        svc.last_state = "standby"                                       # an idle printer streams at the full rate too
        svc.set_camera_fps(30)
        with mock.patch.object(svc, "publish", lambda m: (self.pub.append(m), svc.ack_frame())):
            self.watch(svc, mse=False)
            self.assertTrue(wait_for(lambda: server.clock() >= 1))
            self.assertGreater(len(self.pub), 15)
            self.assertEqual(svc.camera.source.fps, 30)

    def test_each_page_holds_its_own_camera(self):
        """A hidden U1 Control tab says "no camera" every 2 s: that must not restart the Device tab page's stream."""
        svc = self.service(CameraServer(self, h264=h264(), mjpeg=mjpeg()))
        self.watch(svc, page="device")
        self.assertTrue(self.running(svc, camera.H264Relay))
        source = svc.camera.source
        svc.touch(camera=False, page="tab")
        time.sleep(0.4)
        self.assertIs(svc.camera.source, source)
        self.assertEqual(svc.camera_pages(), {"device"})
        self.watch(svc, mse=False, page="tab")                           # now one of them can't play H.264
        self.assertTrue(self.running(svc, camera.MjpegStream))
        svc.touch(camera=False, page="tab")
        self.assertTrue(self.running(svc, camera.H264Relay))

    def test_a_lease_that_lapses_stops_the_camera(self):
        svc = self.service(CameraServer(self, h264=h264()))
        with mock.patch("service.LEASE_SECONDS", 0.3):
            self.watch(svc)
            self.assertTrue(self.running(svc, camera.H264Relay))
            self.assertTrue(wait_for(lambda: svc.camera.source is None))

    def test_another_printer_gets_nothing_of_the_old_ones_camera(self):
        svc = self.service(CameraServer(self, h264=h264()))
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "video" in self.types()))
        old = svc.camera.source
        svc.set_target(Target(CameraServer(self).host))
        self.pub.clear()
        self.addCleanup(old.stop)                                        # or its thread reconnects until the run ends
        old._stop.clear()                                                # even if it were still running
        old.emit("frame", JPEG)
        self.assertNotIn("frame", self.types())

    def test_errors_reach_the_page_and_never_say_offline(self):
        svc = self.service(CameraServer(self, page=plain(200, "text/html", b"<html>")), "stock")
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "camera_error" in self.types()))
        self.assertEqual(self.types(), {"camera_error"})

    def snapshot(self, svc):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            with open(svc.cmd_snapshot(), "rb") as f:
                return f.read()

    def test_save_picture_during_h264_asks_the_printer_for_one(self):
        server = CameraServer(self, h264=h264(), snapshot=plain(200, "image/jpeg", JPEG))
        svc = self.service(server)
        with self.assertRaisesRegex(PrinterError, "start the camera"):   # the camera is off
            self.snapshot(svc)
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "video" in self.types()))
        self.assertNotIn(camera.EXT_CAMERA, server.hits)                 # only when asked
        self.assertEqual(self.snapshot(svc), JPEG)
        self.assertEqual(server.hits.count(camera.EXT_CAMERA), 1)

    def test_save_picture_during_h264_says_when_the_printer_has_none(self):
        svc = self.service(CameraServer(self, h264=h264(), snapshot=plain(200, "text/html", b"<html>")))
        self.watch(svc)
        self.assertTrue(wait_for(lambda: "video" in self.types()))
        with self.assertRaisesRegex(PrinterError, "no image"):
            self.snapshot(svc)


class StreamRequestTests(unittest.TestCase):
    """Moonraker.stream_request: the U1's own web server, wherever Moonraker answers."""

    def request(self, host, key=""):
        with mock.patch("moonraker.ask_host_wide"):
            conn, target, headers = Moonraker(host, key).stream_request("/webcam/stream.h264", 3)
        return type(conn).__name__, conn.host, conn.port, target, headers.get("X-Api-Key")

    def test_port_80_or_the_proxys_own_address(self):
        self.assertEqual(self.request("10.0.0.5:7125", "k"), ("HTTPConnection", "10.0.0.5", 80, "/webcam/stream.h264", "k"))
        self.assertEqual(self.request("[fd00::5]")[:3], ("HTTPConnection", "fd00::5", 80))
        self.assertEqual(self.request("https://u1.example.com/u1")[:4],
                         ("HTTPSConnection", "u1.example.com", 443, "/u1/webcam/stream.h264"))


if __name__ == "__main__":
    unittest.main()
