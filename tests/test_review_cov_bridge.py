"""Edge cases of the print bridge (bridge.py) and the Device tab page host (pagehost.py)."""

import glob
import http.client
import io
import json
import os
import shutil
import socket
import socketserver
import sys
import tempfile
import time
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import bridge  # noqa: E402
import pagehost  # noqa: E402

KEY = "k" * 24
SID = "0123456789abcdef0123456789abcdef"


def multipart(*parts, boundary=b"BOUND", end=b"--\r\n"):
    out = b""
    for name, value, filename in parts:
        disp = b'Content-Disposition: form-data; name="%s"' % name
        if filename is not None:
            disp += b'; filename="%s"' % filename
        out += b"--" + boundary + b"\r\n" + disp + b"\r\n\r\n" + value + b"\r\n"
    return out + b"--" + boundary + end


def parse(data, boundary=b"BOUND"):
    out = io.BytesIO()
    fields, filename = bridge.parse_upload(io.BytesIO(data), len(data), boundary, lambda: out)
    return fields, filename, out.getvalue()


# ====================================================================== bridge: pure parts

class KeyFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_failed_replace_leaves_no_temporary_file(self):
        with mock.patch.object(bridge.os, "replace", side_effect=OSError("read-only")):
            with self.assertRaises(OSError):
                bridge.write_key(self.dir, bridge.new_key())
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_key_that_is_too_short_is_replaced(self):
        with open(os.path.join(self.dir, bridge.KEY_FILE), "w") as f:
            f.write("short")
        key = bridge.key_for(self.dir)
        self.assertGreaterEqual(len(key), 20)
        self.assertEqual(bridge.read_key(self.dir), key)


class ParseUploadTests(unittest.TestCase):
    def test_file_and_fields(self):
        data = multipart((b"print", b"true", None), (b"file", b"G1 X1\n", b"a.gcode"))
        self.assertEqual(parse(data), ({"print": "true"}, "a.gcode", b"G1 X1\n"))

    def test_an_empty_body_is_refused(self):
        with self.assertRaises(bridge.Refused):
            parse(b"")

    def test_a_wrong_first_marker_is_refused(self):
        with self.assertRaises(bridge.Refused):
            parse(multipart((b"a", b"1", None), boundary=b"OTHER"))

    def test_headers_cut_short_are_refused(self):
        with self.assertRaises(bridge.Refused):
            parse(b"--BOUND\r\nContent-Disposition: form-data")

    def test_too_many_header_lines_are_refused(self):
        with self.assertRaises(bridge.Refused) as cm:
            parse(b"--BOUND\r\n" + b"X-A: b\r\n" * 20 + b"\r\nvalue\r\n--BOUND--\r\n")
        self.assertEqual(cm.exception.status, 400)

    def test_a_body_without_the_closing_delimiter_is_refused(self):
        with self.assertRaises(bridge.Refused):
            parse(b'--BOUND\r\nContent-Disposition: form-data; name="a"\r\n\r\nvalue that never ends')

    def test_a_large_field_is_refused_as_too_large(self):
        with self.assertRaises(bridge.Refused) as cm:
            parse(multipart((b"path", b"p" * (bridge.FIELD_MAX + 1), None)))
        self.assertEqual(cm.exception.status, 413)

    def test_a_file_larger_than_a_chunk_streams_whole(self):
        content = bytes(range(256)) * 1000   # 256 000 bytes, several chunks
        self.assertEqual(parse(multipart((b"file", content, b"big.gcode")))[2], content)

    def test_a_file_over_the_cap_is_refused_while_streaming(self):
        with mock.patch.object(bridge, "UPLOAD_MAX", 100000):
            with self.assertRaises(bridge.Refused) as cm:
                parse(multipart((b"file", b"x" * 300000, b"big.gcode")))
        self.assertEqual(cm.exception.status, 413)

    def test_garbage_after_a_delimiter_is_refused(self):
        with self.assertRaises(bridge.Refused):
            parse(multipart((b"a", b"1", None), end=b"XX"))

    def test_more_parts_than_allowed_are_refused(self):
        with self.assertRaises(bridge.Refused):
            parse(multipart(*[(b"f%d" % i, b"v", None) for i in range(bridge.PARTS_MAX + 1)]))

    def test_part_data_arriving_a_byte_at_a_time_parses(self):
        class Trickle(io.BytesIO):   # reads of more than 2 bytes come a byte at a time
            def read(self, n=-1):
                return super().read(1 if n > 2 else n)
        data = multipart((b"print", b"false", None), (b"file", b"G1 X1\nG1 Y2\n", b"a.gcode"))
        out = io.BytesIO()
        fields, filename = bridge.parse_upload(Trickle(data), len(data), b"BOUND", lambda: out)
        self.assertEqual((fields, filename, out.getvalue()), ({"print": "false"}, "a.gcode", b"G1 X1\nG1 Y2\n"))

    def test_a_second_file_part_is_kept_as_a_field(self):
        fields, filename, content = parse(multipart((b"file", b"one", b"a.gcode"), (b"file", b"two", b"b.gcode")))
        self.assertEqual((filename, content, fields), ("a.gcode", b"one", {"file": "two"}))


class LimiterTests(unittest.TestCase):
    def test_requests_are_capped_per_minute_and_expire(self):
        now = [0.0]
        limiter = bridge._Limiter(clock=lambda: now[0])
        self.assertTrue(all(limiter.allow() for _ in range(bridge.REQUESTS_PER_MINUTE)))
        self.assertFalse(limiter.allow())
        now[0] = 61.0
        self.assertTrue(limiter.allow())

    def test_wrong_keys_lock_and_unlock_after_a_minute(self):
        now = [0.0]
        limiter = bridge._Limiter(clock=lambda: now[0])
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE):
            limiter.wrong_key()
        self.assertTrue(limiter.locked())
        self.assertFalse(limiter.allow())
        now[0] = 60.5
        self.assertFalse(limiter.locked())


class ServerPartsTests(unittest.TestCase):
    def test_a_failed_dispatch_gives_its_slot_back(self):
        srv = bridge._Server(("127.0.0.1", 0), bridge._Handler, bind_and_activate=False)
        self.addCleanup(srv.server_close)
        with mock.patch.object(socketserver.ThreadingMixIn, "process_request", side_effect=RuntimeError("no thread")):
            for _ in range(bridge.CONNECTIONS_MAX + 1):
                with self.assertRaises(RuntimeError):
                    srv.process_request(mock.Mock(), ("127.0.0.1", 1))
        self.assertTrue(srv.slots.acquire(blocking=False))

    def test_handle_error_logs_one_line(self):
        srv = bridge._Server(("127.0.0.1", 0), bridge._Handler, bind_and_activate=False)
        self.addCleanup(srv.server_close)
        logs = []
        srv.log = logs.append
        try:
            raise ConnectionResetError("peer gone")
        except ConnectionResetError:
            srv.handle_error(None, None)
        self.assertEqual(len(logs), 1)
        self.assertIn("peer gone", logs[0])

    def test_expire_shuts_the_connection_and_ignores_a_closed_one(self):
        conn = mock.Mock()
        bridge._Handler._expire(types.SimpleNamespace(connection=conn))
        conn.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        conn.shutdown.side_effect = OSError("not connected")
        bridge._Handler._expire(types.SimpleNamespace(connection=conn))

    def test_drain_stops_at_the_end_of_the_stream(self):
        rfile = io.BytesIO(b"abc")
        bridge._Handler._drain(types.SimpleNamespace(headers={"Content-Length": "100"}, rfile=rfile))
        self.assertEqual(rfile.tell(), 3)

    def test_drain_with_an_unreadable_length_reads_nothing(self):
        rfile = io.BytesIO(b"abc")
        bridge._Handler._drain(types.SimpleNamespace(headers={"Content-Length": "lots"}, rfile=rfile))
        self.assertEqual(rfile.tell(), 0)

    def test_stop_before_start_does_nothing(self):
        logs = []
        bridge.Bridge(0, lambda: KEY, None, tempfile.gettempdir(), log=logs.append).stop()
        self.assertEqual(logs, [])


# ====================================================================== bridge: the server

class BridgeServerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.logs, self.uploads = [], []
        self.upload_error = None
        self.server = bridge.Bridge(0, lambda: KEY, self.on_upload, self.dir, log=self.logs.append).start()
        self.addCleanup(self.server.stop)

    def on_upload(self, path, name, plate, start):
        if self.upload_error:
            raise self.upload_error
        with open(path, "rb") as f:
            self.uploads.append((f.read(), name, plate, start))
        return {"name": name}

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request(method, path, body=body, headers={"X-Api-Key": KEY, **(headers or {})})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")

    def raw(self, head):
        """Send a request's head and end the stream (no body follows): (status, answer)."""
        sock = socket.create_connection(("127.0.0.1", self.server.port), timeout=10)
        self.addCleanup(sock.close)
        sock.sendall(head.replace(b"PORT", str(self.server.port).encode()))
        sock.shutdown(socket.SHUT_WR)
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        status = int(data.split(b" ", 2)[1])
        return status, json.loads(data.split(b"\r\n\r\n", 1)[1] or b"{}")

    def post(self, body, ctype="multipart/form-data; boundary=BOUND"):
        return self.request("POST", "/api/files/local", body, {"Content-Type": ctype})

    def test_start_survives_a_stale_part_it_cannot_remove(self):
        stale = os.path.join(self.dir, "bridge-old.part")
        open(stale, "w").close()
        other = bridge.Bridge(0, lambda: KEY, self.on_upload, self.dir, log=lambda m: None)
        with mock.patch.object(bridge.os, "remove", side_effect=OSError("busy")):
            other.start()
        self.addCleanup(other.stop)
        self.assertTrue(os.path.exists(stale))
        self.assertEqual(self.request("GET", "/api/version")[0], 200)

    def test_start_removes_stale_parts(self):
        self.server.stop()
        stale = os.path.join(self.dir, "bridge-old.part")
        open(stale, "w").close()
        os.utime(stale, (time.time() - bridge.STALE_PART_S - 60,) * 2)   # a fresh one may be a live upload
        self.server = bridge.Bridge(0, lambda: KEY, self.on_upload, self.dir, log=lambda m: None).start()
        self.assertFalse(os.path.exists(stale))

    def test_unknown_get_path_is_404(self):
        self.assertEqual(self.request("GET", "/api/job")[0], 404)

    def test_unknown_post_path_is_404(self):
        self.assertEqual(self.request("POST", "/api/files/sdcard", b"x")[0], 404)

    def test_the_request_budget_answers_429(self):
        with mock.patch.object(bridge, "REQUESTS_PER_MINUTE", 1):
            self.assertEqual(self.request("GET", "/api/version")[0], 200)
            status, answer = self.request("GET", "/api/version")
        self.assertEqual(status, 429)
        self.assertIn("wait a minute", answer["error"])

    def test_upload_reaches_on_upload(self):
        body = multipart((b"print", b"TRUE", None), (b"plateindex", b"3", None), (b"file", b"G1\n", b"C:\\x\\a.gcode"))
        status, answer = self.post(body)
        self.assertEqual(status, 201)
        self.assertEqual(self.uploads, [(b"G1\n", "a.gcode", 3, True)])
        self.assertEqual(answer["files"]["local"]["name"], "a.gcode")
        self.assertEqual(glob.glob(os.path.join(self.dir, "bridge-*.part")), [])

    def test_a_bad_plate_index_is_plate_one(self):
        self.post(multipart((b"plateindex", b"x1", None), (b"file", b"G1\n", b"a.gcode")))
        self.assertEqual(self.uploads[0][2:], (1, False))

    def test_on_upload_crashing_answers_500_and_removes_the_part(self):
        self.upload_error = RuntimeError("printer exploded")
        status, answer = self.post(multipart((b"file", b"G1\n", b"a.gcode")))
        self.assertEqual(status, 500)
        self.assertIn("OrcaSlicer log", answer["error"])
        self.assertTrue(any("printer exploded" in m for m in self.logs))
        self.assertEqual(glob.glob(os.path.join(self.dir, "bridge-*.part")), [])

    def test_upload_without_a_file_part_is_refused(self):
        status, _ = self.post(multipart((b"print", b"true", None)))
        self.assertEqual(status, 400)

    def test_upload_that_is_not_multipart_is_415(self):
        self.assertEqual(self.post(b"{}", ctype="application/json")[0], 415)

    def test_upload_with_an_unreadable_length_is_411(self):
        status, _ = self.raw(b"POST /api/files/local HTTP/1.1\r\nHost: 127.0.0.1:PORT\r\nX-Api-Key: " + KEY.encode() +
                             b"\r\nContent-Type: multipart/form-data; boundary=B\r\nContent-Length: lots\r\n\r\n")
        self.assertEqual(status, 411)

    def test_upload_without_a_length_is_411(self):
        status, _ = self.raw(b"POST /api/files/local HTTP/1.1\r\nHost: 127.0.0.1:PORT\r\nX-Api-Key: " + KEY.encode() +
                             b"\r\nContent-Type: multipart/form-data; boundary=B\r\n\r\n")
        self.assertEqual(status, 411)

    def test_upload_announcing_more_than_the_cap_is_413(self):
        length = str(bridge.UPLOAD_MAX + 64 * 1024 + 1).encode()
        status, answer = self.raw(b"POST /api/files/local HTTP/1.1\r\nHost: localhost:PORT\r\nX-Api-Key: " +
                                  KEY.encode() + b"\r\nContent-Type: multipart/form-data; boundary=B\r\n"
                                  b"Content-Length: " + length + b"\r\n\r\n")
        self.assertEqual(status, 413)
        self.assertIn("too large", answer["error"])


# ====================================================================== pagehost

class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.channel = pagehost.Channel(clock=self.clock)

    def test_an_idle_session_is_forgotten(self):
        # ui-foundation 5.27.0: a page's queue is kept SESSION_KEEP seconds (a laptop asleep keeps its replies)
        self.channel.incoming("a" * 32, {})
        self.clock.now = pagehost.SESSION_KEEP + 1
        self.channel.incoming("b" * 32, {})
        self.assertEqual(list(self.channel._sessions), ["b" * 32])

    def test_a_fifth_page_drops_the_oldest(self):
        for i in range(pagehost.SESSIONS_MAX + 1):
            self.clock.now = float(i)
            self.channel.incoming("%032d" % i, {})
        self.assertNotIn("%032d" % 0, self.channel._sessions)
        self.assertEqual(len(self.channel._sessions), pagehost.SESSIONS_MAX)

    def test_a_reply_for_a_gone_page_is_still_a_page_reply(self):
        self.assertTrue(self.channel.push({"type": "reply", "id": pagehost.REPLY_PREFIX + "gone:1"}))

    def test_a_reply_with_a_broken_id_is_dropped(self):
        self.channel.incoming(SID, {})
        self.assertTrue(self.channel.push({"type": "reply", "id": "%s%s:{broken" % (pagehost.REPLY_PREFIX, SID)}))
        self.assertEqual(self.channel.poll(SID, wait=0), [])

    def test_a_reply_to_orcas_own_tab_is_not_queued(self):
        self.channel.incoming(SID, {})
        self.assertFalse(self.channel.push({"type": "reply", "id": 5}))
        self.assertEqual(self.channel.poll(SID, wait=0), [])

    def test_only_the_latest_camera_frame_waits(self):
        self.channel.incoming(SID, {})
        self.channel.push({"type": "frame", "image": 1})
        self.channel.push({"type": "status"})
        self.channel.push({"type": "frame", "image": 2})
        self.assertEqual(self.channel.poll(SID, wait=0), [{"type": "status"}, {"type": "frame", "image": 2}])

    def test_active_follows_the_last_poll(self):
        self.assertFalse(self.channel.active())
        self.channel.poll(SID, wait=0)
        self.assertTrue(self.channel.active())
        self.clock.now = pagehost.SESSION_IDLE + 0.5
        self.assertFalse(self.channel.active())

    def test_a_closed_channel_answers_a_poll_at_once(self):
        self.channel.close()
        self.assertEqual(pagehost.Channel().poll(SID, wait=0), [])
        self.assertEqual(self.channel.poll(SID, wait=60), [])


class FakeHandler:
    def __init__(self, path, headers, body=b""):
        self.path, self.headers, self.rfile, self.wfile = path, headers, io.BytesIO(body), io.BytesIO()
        self.status, self.sent = None, {}

    def send_response(self, status):
        self.status = status

    def send_header(self, k, v):
        self.sent[k] = v

    def end_headers(self):
        pass


class FakeLimiter:
    def __init__(self, locked=False):
        self.is_locked, self.wrong = locked, 0

    def locked(self):
        return self.is_locked

    def wrong_key(self):
        self.wrong += 1


class PageHostTests(unittest.TestCase):
    PORT = 8766

    def setUp(self):
        self.messages, self.logs = [], []
        self.host = pagehost.PageHost(lambda: "<script>x</script>", self.messages.append, lambda: KEY,
                                      FakeLimiter(), self.logs.append)

    def call(self, path="/orca/message", body=b"{}", **headers):
        h = {"Host": "127.0.0.1:%d" % self.PORT, "X-Api-Key": KEY, "X-Orca-Session": SID,
             "Content-Type": "application/json", "Content-Length": str(len(body))}
        h.update({k.replace("_", "-"): v for k, v in headers.items() if v is not None})
        for k in [k for k, v in headers.items() if v is None]:
            h.pop(k.replace("_", "-"), None)
        handler = FakeHandler(path, h, body)
        self.host.handle(handler, self.PORT)
        return handler

    def test_message_is_handed_on_with_its_id_made_the_pages(self):
        self.assertEqual(self.call(body=b'{"id": 3, "type": "x"}').status, 204)
        self.assertEqual(self.messages, [{"id": "%s%s:3" % (pagehost.REPLY_PREFIX, SID), "type": "x"}])

    def test_a_bad_session_is_400(self):
        self.assertEqual(self.call(X_Orca_Session="nope").status, 400)

    def test_a_body_that_is_not_json_is_400(self):
        self.assertEqual(self.call(body=b"{nope").status, 400)

    def test_a_wrong_content_type_is_400(self):
        self.assertEqual(self.call(Content_Type="text/plain").status, 400)

    def test_an_unreadable_length_is_400(self):
        self.assertEqual(self.call(Content_Length="ten").status, 400)

    def test_a_body_over_the_cap_is_400(self):
        self.assertEqual(self.call(Content_Length=str(pagehost.BODY_MAX + 1)).status, 400)

    def test_a_locked_limiter_refuses_with_429(self):
        self.host.limiter = FakeLimiter(locked=True)
        self.assertEqual(self.call().status, 429)
        self.assertEqual(self.messages, [])

    def test_a_wrong_key_without_a_limiter_is_403(self):
        self.host.limiter = None
        self.assertEqual(self.call(X_Api_Key="wrong").status, 403)

    def test_a_wrong_key_counts_with_the_limiter(self):
        self.assertEqual(self.call(X_Api_Key="wrong").status, 403)
        self.assertEqual(self.host.limiter.wrong, 1)

    def test_no_key_configured_refuses_everyone(self):
        self.host.key = lambda: ""   # the plugin can't read its own key: 503, never counted (foundation 5.19.3)
        self.assertEqual(self.call().status, 503)

    def test_a_failing_handler_is_logged_and_a_failure(self):
        # ui-foundation 5.22.5: 500, so the page answers the message itself instead of waiting for a reply
        self.host.on_message = mock.Mock(side_effect=KeyError("bug"))
        self.assertEqual(self.call().status, 500)
        self.assertTrue(any("page message failed" in m for m in self.logs))

    def test_a_third_waiting_poll_is_busy(self):
        for _ in range(pagehost.POLLS_MAX):
            self.host.polls.acquire()
        self.assertEqual(self.call(path="/orca/poll").status, 503)

    def test_poll_returns_queued_messages(self):
        self.host.channel.incoming(SID, {})
        self.host.channel.push({"type": "status"})
        handler = self.call(path="/orca/poll")
        # ui-foundation 5.27.0: a batch carries its seq and is sent again until the page acknowledges it
        self.assertEqual(json.loads(handler.wfile.getvalue()), {"messages": [{"type": "status"}], "seq": 1})

    def test_page_gets_a_nonce_and_csp(self):
        handler = self.call(path="/", X_Api_Key=None, Sec_Fetch_Site="none")
        self.assertEqual(handler.status, 200)
        nonce = handler.sent["Content-Security-Policy"].split("'nonce-", 1)[1].split("'", 1)[0]
        self.assertIn(('<script nonce="%s">' % nonce).encode(), handler.wfile.getvalue())

    def test_cross_site_requests_are_refused(self):
        self.assertEqual(self.call(Origin="http://evil.example").status, 403)
        self.assertEqual(self.call(Referer="http://127.0.0.1:%d.evil/" % self.PORT).status, 403)
        self.assertEqual(self.call(Sec_Fetch_Site="none").status, 403)
        self.assertEqual(self.call(Host="evil:%d" % self.PORT).status, 403)
        self.assertEqual(self.messages, [])

    def test_handles_only_its_paths(self):
        self.assertTrue(pagehost.PageHost.handles("GET", "/?x=1"))
        self.assertFalse(pagehost.PageHost.handles("GET", "/orca/poll"))
        self.assertFalse(pagehost.PageHost.handles("POST", "/"))


if __name__ == "__main__":
    unittest.main()
