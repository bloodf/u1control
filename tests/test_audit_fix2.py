"""2026-12-02 audit fixes: connection failures said in words (no addresses, ports or system errors), each printer's
spool links kept apart in the saved list, and printer-list edits the user didn't type said back."""

import json
import os
import socket
import ssl
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402

fakes.install_orca()
import plugin  # noqa: E402
import settings  # noqa: E402
import spoolman as sm  # noqa: E402
from i18n_text import MESSAGES  # noqa: E402
from moonraker import REACH_REASONS, Moonraker, PrinterError, reach_kind  # noqa: E402
from service import Service, Target  # noqa: E402


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ReachReasons(unittest.TestCase):
    def test_unreachable_printer_is_said_without_address_or_system_text(self):
        port = closed_port()   # Windows retries a refused connect until the timeout: the refusal is given, not waited for
        client = Moonraker("127.0.0.1:%d" % port, timeout=2)
        with mock.patch.object(client, "raw", side_effect=ConnectionRefusedError(61, "Connection refused")), \
                mock.patch("sys.stderr"), self.assertRaises(PrinterError) as e:
            client.info()
        self.assertEqual(str(e.exception), REACH_REASONS["refused"])
        for leak in ("127.0.0.1", str(port), "Errno", "http"):
            self.assertNotIn(leak, str(e.exception))

    def test_each_cause_has_its_words_in_every_language(self):
        self.assertEqual(reach_kind(socket.gaierror(8, "nodename nor servname")), "unknown")
        self.assertEqual(reach_kind(TimeoutError()), "timeout")
        self.assertEqual(reach_kind(ConnectionRefusedError()), "refused")
        self.assertEqual(reach_kind(json.JSONDecodeError("not JSON", "<html>", 0)), "wrong")
        self.assertEqual(reach_kind(ssl.SSLCertVerificationError("bad certificate")), "failed")
        self.assertEqual(reach_kind(OSError("no route")), "failed")
        for text in list(REACH_REASONS.values()) + list(sm.SPOOLMAN_REASONS.values()):
            self.assertIn(text, MESSAGES)

    def test_a_refusing_port_is_said_over_one_that_is_not_moonraker(self):
        client = Moonraker("192.0.2.9")   # port 80 answers 404 (nginx, Moonraker down), 7125 refuses
        err = PrinterError("printer said: HTTP 404")
        err.status = 404
        with mock.patch.object(client, "raw", side_effect=[err, ConnectionRefusedError()]), mock.patch("sys.stderr"), \
                self.assertRaises(PrinterError) as e:
            client.info()
        self.assertEqual(str(e.exception), REACH_REASONS["refused"])

    def test_unreachable_spoolman_has_a_code_and_no_address(self):
        port = closed_port()
        with mock.patch("sys.stderr"), self.assertRaises(sm.SpoolmanError) as e:
            sm.Spoolman("http://127.0.0.1:%d" % port).spools()
        self.assertEqual(e.exception.code, "refused")
        self.assertEqual(str(e.exception), sm.SPOOLMAN_REASONS["refused"])


class PerPrinterSpoolCache(unittest.TestCase):
    """U6: one Spoolman, two printers. A -> B -> A shows A's links at once, before Spoolman answers."""

    def setUp(self):
        self.a, self.b = fakes.FakePrinter(), fakes.FakePrinter()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.url = "http://" + self.a.host
        self.svc = Service(lambda m: None, log=lambda m: None, spool_cache_path=os.path.join(tempfile.mkdtemp(), "c.json"))
        self.addCleanup(self.svc.close)

    def use(self, fake, name):
        self.svc.set_target(Target(fake.host, name=name, spoolman_url=self.url, others=("Workshop", "Bench")))
        self.svc.cmd_connect()

    def test_switching_back_shows_the_first_printers_links_at_once(self):
        self.use(self.a, "Workshop")
        self.svc.cmd_bind_spool(1, 7, reset_pa=True)
        self.use(self.b, "Bench")
        self.svc.cmd_spools()
        self.svc.cmd_bind_spool(0, 9, reset_pa=True)
        self.svc.set_target(Target(self.a.host, name="Workshop", spoolman_url=self.url, others=("Workshop", "Bench")))
        shown = self.svc.cached_spools()   # no Spoolman read yet
        self.assertEqual(shown["bindings"], {"1": 7})
        self.assertEqual(sorted(s["id"] for s in shown["spools"]), [7, 9, 11])


class PrinterListNotes(unittest.TestCase):
    def test_renamed_and_dropped_entries_are_noted(self):
        notes = []
        out = settings.clean_printers([{"name": "Garage", "host": "10.0.0.2"}, {"name": "Garage U1", "host": "10.0.0.3"},
                                       {"name": "Copy", "host": "HTTP://10.0.0.2/"}], notes)
        self.assertEqual([p["name"] for p in out], ["Garage", "Garage 2"])
        self.assertEqual(notes, [("renamed", "Garage U1", "Garage 2"), ("dropped", "Copy")])
        self.assertEqual(plugin.printer_note(notes[0]), "Saved as Garage 2: another printer already uses the name Garage U1")
        self.assertEqual(plugin.printer_note(notes[1]), "Copy wasn't added: that address is already in the list")

    def test_a_clean_list_has_no_notes(self):
        notes = []
        settings.clean_printers([{"name": "A", "host": "10.0.0.2"}, {"name": "B", "host": "10.0.0.3"}], notes)
        self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
