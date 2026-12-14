"""The U1 through Snapmaker Cloud (cloudlink.py) against a fake broker on loopback: mutual TLS with throwaway
certificates, MQTT 3.1.1, and a U1 that answers Moonraker JSON-RPC on <SN>/request with <SN>/response, as
u1-moonraker's MQTT API does. Nothing here reaches Snapmaker, AWS or a printer."""

import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import cloudlink  # noqa: E402
import mqtt  # noqa: E402
from moonraker import PrinterError  # noqa: E402

SN = "U1SN0001"


def make_pair(folder, name, cn):
    crt, key = os.path.join(folder, name + ".pem"), os.path.join(folder, name + "_key.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=" + cn,
                    "-addext", "subjectAltName=DNS:" + cn, "-keyout", key, "-out", crt], check=True, capture_output=True)
    with open(crt) as c, open(key) as k:
        return crt, c.read(), k.read()


def _packet(head, body):
    return bytes([head]) + mqtt.encode_length(len(body)) + body


def _read(sock):
    head = sock.recv(1)
    if not head:
        raise ConnectionError
    length, mult = 0, 1
    while True:
        b = sock.recv(1)[0]
        length += (b & 0x7F) * mult
        mult *= 128
        if not b & 0x80:
            break
    body = b""
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            raise ConnectionError
        body += chunk
    return head[0], body


class FakeBroker:
    """One broker; `printer(method, params)` -> {"result": ...} | {"error": ...} | None (no answer)."""

    def __init__(self, server_crt, server_key, client_crt):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(server_crt, server_key)
        self.ctx.verify_mode = ssl.CERT_REQUIRED
        self.ctx.load_verify_locations(client_crt)
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.connack, self.connects, self.subscribed, self.requests, self.conns = 0, [], [], [], []
        self.printer = lambda method, params: {"result": {"method": method}}
        self.repeat = 1   # times each answer is sent (2: a duplicate)
        threading.Thread(target=self._accept, daemon=True).start()

    def push(self, topic, payload):
        """A message from the printer side (status, notification) to every connected client."""
        body = topic.encode()
        data = _packet(mqtt.PUBLISH << 4, len(body).to_bytes(2, "big") + body + json.dumps(payload).encode())
        for c in list(self.conns):
            try:
                c.sendall(data)
            except OSError:
                pass

    def close(self):
        self.sock.close()
        self.drop()

    def drop(self):
        for c in self.conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
                c.close()
            except OSError:
                pass

    def _accept(self):
        while True:
            try:
                raw, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(raw,), daemon=True).start()

    def _serve(self, raw):
        try:
            conn = self.ctx.wrap_socket(raw, server_side=True)
        except (ssl.SSLError, OSError):
            raw.close()
            return
        self.conns.append(conn)
        try:
            while True:
                head, body = _read(conn)
                kind = head >> 4
                if kind == mqtt.CONNECT:
                    n = int.from_bytes(body[10:12], "big")
                    self.connects.append(body[12:12 + n].decode())
                    conn.sendall(_packet(mqtt.CONNACK << 4, bytes([0, self.connack])))
                    if self.connack:
                        conn.close()
                        return
                elif kind == mqtt.SUBSCRIBE:
                    n = int.from_bytes(body[2:4], "big")
                    self.subscribed.append(body[4:4 + n].decode())
                    conn.sendall(_packet(mqtt.SUBACK << 4, body[:2] + b"\x00"))
                elif kind == mqtt.PUBLISH:
                    topic, payload = mqtt.parse_publish(head & 0x0F, body)
                    req = json.loads(payload)
                    self.requests.append((topic, req))
                    answer = self.printer(req["method"], req.get("params"))
                    if answer is not None and topic == SN + "/request":
                        out = json.dumps({"jsonrpc": "2.0", "id": req["id"], **answer}).encode()
                        resp = (SN + "/response").encode()
                        for _ in range(self.repeat):
                            conn.sendall(_packet(mqtt.PUBLISH << 4, len(resp).to_bytes(2, "big") + resp + out))
                elif kind == mqtt.PINGREQ:
                    conn.sendall(_packet(mqtt.PINGRESP << 4, b""))
                elif kind == mqtt.DISCONNECT:
                    return
        except (ConnectionError, OSError, ssl.SSLError, IndexError):
            pass
        finally:
            conn.close()


class FakeAccount:
    signed_in = True
    email = "me@example.com"
    region = "global"

    def __init__(self, cert):
        self.cert, self.cert_calls, self.uploads, self._origins = cert, 0, [], set()

    @property
    def identity(self):
        return (self.region, self.email, getattr(self, "since", None)) if self.signed_in else None

    def mqtt_cert(self, *, session=None):
        self.cert_calls += 1
        return dict(self.cert)

    def used(self, url):
        self._origins.add(url)

    def upload(self, device_id, path, name, cancelled=None, progress=None, *, session=None, check=None):
        self.uploads.append((device_id, name))
        return "https://files.example.com/u/1234_%s" % name


@unittest.skipUnless(shutil.which("openssl"), "needs openssl for throwaway certificates")
class Broker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.server_crt, server_pem, _ = make_pair(cls.tmp, "server", "localhost")
        cls.server_key = os.path.join(cls.tmp, "server_key.pem")
        cls.client_crt, cls.client_pem, cls.client_key = make_pair(cls.tmp, "client", "user-77")
        cls.root = server_pem

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.broker = FakeBroker(self.server_crt, self.server_key, self.client_crt)
        self.addCleanup(self.broker.close)
        patch = mock.patch.object(cloudlink, "ROOT_CA", self.root)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.account = FakeAccount({"endpoint": "localhost", "port": self.broker.port, "cert": self.client_pem,
                                    "key": self.client_key, "client_id": "user-77"})
        self.link = cloudlink.Link(self.account, SN, self.folder)
        self.addCleanup(self.link.close)


class LinkTests(Broker):
    def test_a_call_is_moonraker_json_rpc_on_the_printers_topics(self):
        self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})
        self.assertEqual(self.broker.connects, ["user-77"])
        self.assertEqual(self.broker.subscribed, [SN + "/response", SN + "/status", SN + "/notification"])
        topic, req = self.broker.requests[0]
        self.assertEqual(topic, SN + "/request")
        self.assertEqual((req["jsonrpc"], req["method"], req["params"]), ("2.0", "printer.info", {}))
        self.assertIn("https://localhost", self.account._origins)

    def test_the_certificate_files_are_gone_once_loaded(self):
        self.link.call("printer.info")
        self.assertEqual(os.listdir(self.folder), ["broker.lock"])   # the one-window lock (empty), no PEM

    def test_one_session_for_many_calls_from_many_threads(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.link.call("printer.info"))) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(len(results), 8)
        self.assertEqual(len(self.broker.connects), 1)

    def test_the_printers_error_is_said(self):
        self.broker.printer = lambda m, p: {"error": {"code": 400, "message": "Klippy Disconnected"}}
        with self.assertRaises(PrinterError) as e:
            self.link.call("printer.print.pause")
        self.assertIn("Klippy Disconnected", str(e.exception))

    def test_a_printer_that_is_off_is_said_after_the_timeout(self):
        self.broker.printer = lambda m, p: None
        with self.assertRaises(PrinterError) as e:
            self.link.call("printer.info", timeout=0.3)
        self.assertIn("didn't answer through Snapmaker Cloud", str(e.exception))

    def test_a_dropped_broker_connection_is_made_again(self):
        self.link.call("printer.info")
        self.link._connected_at -= cloudlink.STABLE_AFTER   # a session that lived: no backoff (test_release_lows_cloud)
        self.broker.drop()
        deadline = time.monotonic() + 5
        while self.link.connected and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})
        self.assertEqual(len(self.broker.connects), 2)

    def test_a_refused_login_fetches_a_new_certificate_after_a_pause(self):
        self.broker.connack = 5
        clock = [100.0]
        with mock.patch.object(cloudlink, "_clock", lambda: clock[0]):
            with self.assertRaises(PrinterError) as e:
                self.link.call("printer.info")
            self.assertIn("keeps trying", str(e.exception))
            with self.assertRaises(PrinterError):
                self.link.call("printer.info")   # within the pause: no new attempt
            self.assertEqual(len(self.broker.connects), 1)
            self.broker.connack = 0
            clock[0] += cloudlink.RETRY_MAX
            self.assertEqual(self.link.call("printer.info"), {"method": "printer.info"})
        self.assertEqual(self.account.cert_calls, 2)

    def test_a_broker_with_another_certificate_is_refused(self):
        with mock.patch.object(cloudlink, "ROOT_CA", cloudlink.AMAZON_ROOT_CA1):
            with self.assertRaises(PrinterError):
                self.link.call("printer.info")
        self.assertEqual(self.broker.requests, [])


class CloudTests(Broker):
    def answers(self, table):
        def printer(method, params):
            value = table.get(method)
            if callable(value):
                value = value(params)
            return {"result": value}
        self.broker.printer = printer

    def test_status_and_controls_are_the_moonraker_calls(self):
        self.answers({"printer.objects.query": {"status": {"print_stats": {"state": "printing"}}}})
        cloud = cloudlink.Cloud(self.link, "42", "Workshop")
        self.assertEqual(cloud.query({"print_stats": ["state"], "toolhead": None}), {"print_stats": {"state": "printing"}})
        self.assertEqual(self.broker.requests[-1][1]["params"], {"objects": {"print_stats": ["state"], "toolhead": None}})
        for call, method in ((cloud.pause, "printer.print.pause"), (cloud.resume, "printer.print.resume"),
                             (cloud.cancel, "printer.print.cancel"), (cloud.emergency_stop, "printer.emergency_stop")):
            call()
            self.assertEqual(self.broker.requests[-1][1]["method"], method)
        cloud.gcode("M106 S255")
        self.assertEqual(self.broker.requests[-1][1]["params"], {"script": "M106 S255"})
        cloud.delete_file("gcodes/a.gcode")
        self.assertEqual(self.broker.requests[-1][1]["method"], "server.files.delete_file")

    def test_upload_goes_through_the_cloud_and_the_u1_fetches_it(self):
        states = iter([{"state": "downloading", "percent": 40}, {"state": "idle"}])
        written = iter(range(100))   # the file is written again by this fetch (its modified time moves on)
        self.answers({"server.files.pull": {"state": "success"}, "server.files.get_status": lambda p: next(states),
                      "server.files.metadata": lambda p: {"size": 4, "modified": next(written)},
                      "printer.print.start": "ok"})
        cloud = cloudlink.Cloud(self.link, "42", "Workshop")
        path = os.path.join(self.folder, "part.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        seen = []
        with mock.patch.object(cloudlink, "PULL_POLL", 0.01):
            answer = cloud.upload(path, "part.gcode", progress=lambda a, b: seen.append((a, b)))
        self.assertEqual(answer["item"]["path"], "1234_part.gcode")
        self.assertEqual(self.account.uploads, [("42", "part.gcode")])
        pull = next(r for t, r in self.broker.requests if r["method"] == "server.files.pull")
        self.assertEqual(pull["params"], {"url": "https://files.example.com/u/1234_part.gcode", "type": "gcode",
                                          "auto_start": False, "size": 4})
        self.assertEqual(seen, [(4, 4)])
        cloud.print_start("part.gcode")   # started under the name the U1 saved it as
        self.assertEqual(self.broker.requests[-1][1]["params"], {"filename": "1234_part.gcode"})

    def test_a_refused_fetch_is_said(self):
        self.answers({"server.files.pull": {"state": "busy", "message": "printer is busy"}})
        cloud = cloudlink.Cloud(self.link)
        path = os.path.join(self.folder, "part.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        with self.assertRaises(PrinterError) as e:
            cloud.upload(path, "part.gcode")
        self.assertIn("printer is busy", str(e.exception))

    def test_a_storage_name_with_a_path_is_never_used(self):
        states = iter([{"state": "downloading"}, {"state": "idle"}])
        written = iter(range(100))
        self.answers({"server.files.pull": {"state": "success"}, "server.files.get_status": lambda p: next(states),
                      "server.files.metadata": lambda p: {"size": 4, "modified": next(written)}})
        self.account.upload = lambda *a, **kw: "https://files.example.com/u/..%2F..%2Fconfig%2Fprinter.cfg"
        cloud = cloudlink.Cloud(self.link)
        path = os.path.join(self.folder, "part.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        self.assertEqual(cloud.upload(path, "part.gcode")["item"]["path"], "part.gcode")

    def test_what_needs_the_u1s_web_server_stays_on_the_lan(self):
        cloud = cloudlink.Cloud(self.link)
        for call in (lambda: cloud.thumbnail("x.png"), lambda: cloud.file_bytes("gcodes/x", 10),
                     lambda: cloud.download_to("x", None), lambda: cloud.request("GET", "/server/webcams/list")):
            with self.assertRaises(PrinterError) as e:
                call()
            self.assertIn("on your network", str(e.exception))
        self.assertTrue(cloud.remote)
        self.assertFalse(cloud.read_only)
        self.assertEqual(self.broker.requests, [])


class ConfigureTests(unittest.TestCase):
    def tearDown(self):
        cloudlink.configure(None, None, "")

    def test_current_follows_the_chosen_printer(self):
        account = FakeAccount({})
        self.assertIsNone(cloudlink.current())
        cloudlink.configure(account, SN, "/tmp/x", "42", "Workshop")
        first = cloudlink.current()
        self.assertEqual((first.link.sn, first.device_id, first.hostname), (SN, "42", "Workshop"))
        cloudlink.configure(account, SN, "/tmp/x", "42", "Workshop")
        self.assertIs(cloudlink.current().link, first.link)   # same printer: same broker session
        cloudlink.configure(account, "OTHER", "/tmp/x")
        self.assertIsNot(cloudlink.current().link, first.link)
        account.signed_in = False
        self.assertIsNone(cloudlink.current())
        cloudlink.configure(None, None, "")
        self.assertIsNone(cloudlink.current())

    def test_another_account_on_the_same_printer_gets_its_own_session(self):
        account = FakeAccount({})
        account.email = "a@example.com"
        cloudlink.configure(account, SN, "")
        first = cloudlink.current().link
        account.email = "b@example.com"   # signed out (refused refresh) and in again as someone else
        self.assertIsNone(cloudlink.current())
        cloudlink.configure(account, SN, "")
        self.assertIsNot(cloudlink.current().link, first)

    def test_certificate_files_a_crash_left_are_removed(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        for n in ("broker-abc.pem", "broker-abc-key.pem", "other.json"):
            open(os.path.join(folder, n), "w").close()
        cloudlink.Link(FakeAccount({}), SN, folder)
        self.assertEqual(os.listdir(folder), ["other.json"])


if __name__ == "__main__":
    unittest.main()
