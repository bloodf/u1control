"""The print bridge sends one plain G-code. OrcaSlicer's "Use 3MF instead of G-code" export (the optional advanced
setting on the legacy OctoPrint path) uploads a ZIP: with print=true and plateindex=2 the bridge once passed the whole
ZIP on as part.gcode. _bridge_upload now refuses a file that starts like a ZIP, whatever its name or plate, with the
bridge's 415 and a translated, actionable text, before any route, destination or printer client is touched.
Printers are in-memory doubles: no socket, no process. Real _bridge_upload calls; each test loads its own plugin and
undoes every change with itself."""

import importlib
import io
import os
import sys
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
          "cs": "Použít 3MF místo G-code", "ru": "Сжатие G-кода перед отправкой"}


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
        lines = pa.GCODE.split("\n") + [agent.SETUP_DONE, self.P.bridge.route_line(self.HOST, self.P.bridge_key())]
        return ("\n".join(lines) + "\n").encode()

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


if __name__ == "__main__":
    unittest.main()
