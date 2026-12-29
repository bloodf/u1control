"""The print bridge sends one plain G-code. OrcaSlicer's "Use 3MF instead of G-code" export (the optional advanced
setting on the legacy OctoPrint path) uploads a ZIP: with print=true and plateindex=2 the bridge once passed the whole
ZIP on as part.gcode. _bridge_upload now refuses a file that starts like a ZIP, whatever its name or plate, with the
bridge's 415 and a translated, actionable text, before any route, destination or printer client is touched.
Printers are in-memory doubles: no socket, no process. Real _bridge_upload calls; each test loads its own plugin and
undoes every change with itself."""

import http.client
import importlib
import io
import json
import os
import sys
import threading
import types
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

agent = importlib.import_module("agent")
i18n = importlib.import_module("i18n")
MESSAGES = importlib.import_module("i18n_text").MESSAGES
pa = importlib.import_module("test_pa_nozzle_guard")   # its Base (a fresh plugin per test) and in-memory U1

NEEDS_GCODE = "The U1 print bridge needs plain G-code. Turn off “Use 3MF instead of G-code” in the printer preset and send again."
OPTION = {"en": "Use 3MF instead of G-code", "pt-BR": "Usar 3MF em vez de G-code", "es": "Utiliza 3MF en lugar de G-code",
          "de": "Benutze 3MF statt G-Code", "zh-CN": "使用 3MF 代替 G-code", "pl": "Użyj 3MF zamiast G-code",
          "cs": "Použít 3MF místo G-code", "ru": "Сжатие G-кода перед отправкой",
          "fr": "Utiliser le 3MF au lieu du G-code"}


def archive(compression, plates=2):
    """An OrcaSlicer-like 3MF with one G-code per plate."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("3D/3dmodel.model", "<model/>" * 40)
        for n in range(1, plates + 1):
            z.writestr(f"Metadata/plate_{n}.gcode", (f"; plate {n}\n" + pa.GCODE) * 20)
    return buf.getvalue()


def empty_archive():
    buf = io.BytesIO()
    zipfile.ZipFile(buf, "w").close()
    return buf.getvalue()


class Bridge3mf(pa.Base):
    HOST = "192.0.2.10"

    def setUp(self):
        super().setUp()
        self.P.get_store(None).update({"host": self.HOST})
        self.addCleanup(i18n.use, i18n.language())

    def plain(self):
        text = pa.GCODE + "\n" + self.P.bridge.route_line(self.HOST, self.P.bridge_key())
        return pa.fakes.prepared_job(agent, os.path.join(self.P._storage(), self.P.JOBS_DIR), text,
                                     self.HOST, pa.BridgePrinter().raw()).encode()

    def file(self, data, name="bridge-1-x.part"):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def untouched(self):
        """Every way to a route, a destination or a printer fails the test if the invalid file reaches it."""
        if getattr(self, "_tripped", False):
            return
        self._tripped = True

        def trip(name):
            return mock.Mock(side_effect=AssertionError(f"{name} reached for a ZIP"))
        for owner, name in ((self.P.bridge, "routed_host"), (self.P.bridge, "resolve_route"), (self.P, "bridge_key"),
                            (self.P, "bridge_default"), (self.P, "cloud_client"), (self.P, "cloud_chosen"),
                            (self.P, "Moonraker"), (self.P, "relocated")):
            self.enterContext(mock.patch.object(owner, name, trip(name)))

    def refused_zip(self, data, *, name="bridge-1-x.part", filename="part.gcode", plate=2, start=True):
        path = self.file(data, name)
        self.untouched()
        with self.assertRaises(self.P.bridge.Refused) as caught:
            self.P._bridge_upload(path, filename, plate, start)
        self.assertEqual(caught.exception.status, 415)
        self.assertEqual(str(caught.exception), i18n.tr(NEEDS_GCODE))   # in the language in use
        self.assertTrue(os.path.exists(path))   # the bridge's own cleanup removes it, not the refusal
        return caught.exception

    def sent(self, data, *, filename="part.gcode", plate=1, start=True, name="bridge-1-x.part"):
        printer = pa.BridgePrinter()
        self.enterContext(mock.patch.object(self.P, "Moonraker", lambda host, key="", timeout=5, **kw: printer))
        self.P._bridge_upload(self.file(data, name), filename, plate, start)
        return printer

    # --- the ZIP is refused

    def test_a_two_plate_deflated_3mf_is_refused_for_print_and_for_send(self):
        data = archive(zipfile.ZIP_DEFLATED)
        self.assertTrue(data.startswith(b"PK\x03\x04"))
        for start in (True, False):
            with self.subTest(start=start):
                self.refused_zip(data, plate=2, start=start)

    def test_a_stored_zip_without_a_line_feed_is_refused_not_a_type_error(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            z.writestr("plate_2", "x" * 200)
        data = buf.getvalue()
        self.assertNotIn(b"\n", data)
        self.refused_zip(data, plate=2)

    def test_the_other_zip_signatures_are_refused(self):
        for label, data in (("empty archive", empty_archive()), ("split archive", b"PK\x07\x08" + archive(zipfile.ZIP_STORED))):
            with self.subTest(label):
                self.assertTrue(data.startswith(b"PK"))
                self.refused_zip(data)

    def test_the_bytes_decide_not_the_name_or_the_plate(self):
        data = archive(zipfile.ZIP_DEFLATED)
        for name, filename, plate in (("bridge-1-x.part", "part.gcode", 1), ("job.gcode", "part.gcode.3mf", 2),
                                      ("real.gcode", "real.gcode", 7), ("bridge-1-y.part", "", 1), ("x.txt", "a.zip", 3)):
            with self.subTest(name=name, filename=filename, plate=plate):
                self.refused_zip(data, name=name, filename=filename, plate=plate)

    # --- what stays as it was

    def test_a_plain_g_code_still_prints_and_sends_whatever_its_name(self):
        for filename, name in (("part.gcode", "bridge-1-x.part"), ("part.3mf", "bridge-1-y.part"), ("part.zip", "job.zip")):
            for start in (True, False):
                with self.subTest(filename=filename, start=start):
                    printer = self.sent(self.plain(), filename=filename, start=start, name=name)
                    self.assertEqual(printer.calls.count("upload"), 1)
                    self.assertEqual(printer.calls.count("print_start"), 1 if start else 0)

    def test_a_file_that_only_starts_with_pk_text_or_is_short_is_not_a_zip(self):
        for data in (b"", b"PK", b"PK\x03", b"PKZIP is a name\n" + self.plain(), b"; PK\x03\x04\n" + self.plain()):
            with self.subTest(data[:12]):
                self.assertFalse(sys.modules["plugin_bridge"]._is_zip(self.file(data)))

    def test_the_zip_check_reads_a_few_bytes_and_closes_the_file(self):
        path = self.file(archive(zipfile.ZIP_DEFLATED))
        real, spies = open, []

        class Spy:
            def __init__(self, handle):
                self.handle, self.reads = handle, []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.handle.close()

            def read(self, n=-1):
                self.reads.append(n)
                return self.handle.read(n)

        def spy(file, *a, **kw):
            handle = real(file, *a, **kw)
            if file != path:
                return handle
            spies.append(Spy(handle))
            return spies[-1]
        with mock.patch("builtins.open", spy):
            self.assertTrue(sys.modules["plugin_bridge"]._is_zip(path))
        self.assertEqual([(s.reads, s.handle.closed, s.handle.mode) for s in spies], [([4], True, "rb")])

    def test_the_external_setup_refusal_comes_first(self):
        self.P.get_store(None).update({"external_print_setup": True})
        path = self.file(archive(zipfile.ZIP_DEFLATED))
        self.untouched()
        with self.assertRaises(self.P.bridge.Refused) as caught:
            self.P._bridge_upload(path, "part.gcode", 2, True)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(str(caught.exception), self.P.tr(self.P.EXTERNAL_SETUP))

    # --- the text

    def test_the_refusal_is_translated_short_and_names_the_hosts_option(self):
        self.assertIn(NEEDS_GCODE, MESSAGES)
        self.assertEqual(set(MESSAGES[NEEDS_GCODE]), set(i18n.LANGUAGES) - {"en"})
        for language in i18n.LANGUAGES:
            with self.subTest(language):
                i18n.use(language)
                self.refused_zip(archive(zipfile.ZIP_DEFLATED))   # its text is i18n.tr(NEEDS_GCODE)
                text = i18n.tr(NEEDS_GCODE)
                self.assertIn(OPTION[language], text)
                self.assertLess(len(text), 200)
                if language != "en":
                    self.assertNotEqual(text, NEEDS_GCODE)

    # --- the refusal's bytes on the wire: the host shows the body as it is (OctoPrint format_error, FromUTF8)

    def handler(self, *, body=b"", content_type="", method="POST", path="/api/files/local"):
        """A real _Handler with in-memory transport: the request is parsed by the real do_POST, _upload, parse_upload
        and _bridge_upload; no socket, no thread, no printer."""
        bridge = self.P.bridge
        headers = http.client.HTTPMessage()
        for name, value in (("Host", f"{bridge.HOST}:7125"), ("X-Api-Key", "k"), ("Content-Type", content_type),
                            ("Content-Length", str(len(body)))):
            headers[name] = value
        owner = types.SimpleNamespace(
            port=7125, limiter=bridge._Limiter(), key=lambda: "k", pages=None, uploading=threading.Lock(), log=lambda *a: None,
            work_dir=self.tmp, on_upload=self.P._bridge_upload, guarded_upload=True)
        h = bridge._Handler.__new__(bridge._Handler)
        h.owner, h.headers, h.command, h.path = owner, headers, method, path
        h.request_version, h.requestline, h.client_address = "HTTP/1.1", f"{method} {path} HTTP/1.1",("127.0.0.1", 0)
        h.rfile, h.wfile = io.BytesIO(body), io.BytesIO()
        h.connection = types.SimpleNamespace(settimeout=lambda s: None)
        h._deadline = types.SimpleNamespace(cancel=lambda: None)
        return h

    def multipart(self, data, *, start, plate):
        boundary = "----u1control-bytes"
        parts = b"".join(b'--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary.encode(), k, v)
                         for k, v in ((b"print", b"true" if start else b"false"), (b"plateindex", b"%d" % plate)))
        parts += (b'--%s\r\nContent-Disposition: form-data; name="file"; filename="part.gcode"\r\n'
                  b"Content-Type: application/octet-stream\r\n\r\n" % boundary.encode()) + data + b"\r\n"
        return parts + b"--" + boundary.encode() + b"--\r\n", f"multipart/form-data; boundary={boundary}"

    @staticmethod
    def wire(h):
        """(status line, header lines, body) of what the handler wrote."""
        head, _, body = h.wfile.getvalue().partition(b"\r\n\r\n")
        status, *lines = head.split(b"\r\n")
        return status, lines, body

    def test_the_zip_refusal_reaches_the_host_as_readable_utf_8_not_u_escapes(self):
        self.untouched()
        for language in i18n.LANGUAGES:
            for start in (True, False):
                with self.subTest(language=language, start=start):
                    i18n.use(language)
                    h = self.handler(**dict(zip(("body", "content_type"), self.multipart(
                        archive(zipfile.ZIP_DEFLATED), start=start, plate=2))))
                    h.do_POST()
                    status, lines, body = self.wire(h)
                    text = i18n.tr(NEEDS_GCODE)
                    self.assertEqual(status.split()[1], b"415")
                    # the bytes themselves: the text as UTF-8, the host's option named in the host's script, no \u
                    self.assertIn(text.encode("utf-8"), body)
                    self.assertIn(OPTION[language].encode("utf-8"), body)
                    self.assertNotIn(b"\\u", body)
                    self.assertIn(b"Content-Length: %d" % len(body), lines)   # bytes, not characters
                    self.assertIn(b"Content-Type: application/json", lines)
                    self.assertEqual(json.loads(body), {"error": text})   # still {error: string}

    def test_the_readable_refusal_keeps_what_json_must_escape_and_a_lone_surrogate_encodes(self):
        message = 'quote " backslash \\ line\nbreak é я 中 \ud800 end'
        h = self.handler()
        h._refuse(400, message)
        _, lines, body = self.wire(h)
        self.assertIn("é я 中".encode(), body)
        self.assertIn(b'\\"', body)
        self.assertIn(b"\\\\", body)
        self.assertIn(b"\\n", body)
        self.assertNotIn(b"\n", body)
        self.assertIn(b"\\ud800", body)   # kept as the JSON escape, not an UnicodeEncodeError
        body.decode("utf-8")   # strictly valid UTF-8
        self.assertIn(b"Content-Length: %d" % len(body), lines)
        self.assertEqual(json.loads(body), {"error": message})   # the round trip

    def test_an_ascii_refusal_and_the_success_answers_keep_their_bytes(self):
        h = self.handler()
        h._refuse(404, "nothing here")
        self.assertEqual(self.wire(h)[2], b'{"error": "nothing here"}')
        h = self.handler()
        h._answer(201, {"done": True, "name": "é я 中 \ud800"})   # a success is not an error text: still escaped
        self.assertEqual(self.wire(h)[2], b'{"done": true, "name": "\\u00e9 \\u044f \\u4e2d \\ud800"}')


if __name__ == "__main__":
    unittest.main()
