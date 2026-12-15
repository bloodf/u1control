"""Job routing at the agent boundary. No connection, worker, client I/O or print job."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "u1control"), str(ROOT / "tests")]

import fakes  # noqa: E402

HOST = "dupla.invalid:8443"
A = "https://" + HOST + "/u1-a"
B = "https://" + HOST + "/u1-b"


class AgentJobPrefixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch.dict(sys.modules))
        cls.fake_orca = fakes.install_orca(storage=str(ROOT))
        import plugin
        cls.p = plugin

    def setUp(self):
        self.agent = self.p.U1Agent()
        self.cfg = {}
        self.agent._settings = lambda: SimpleNamespace(effective=lambda: self.cfg)
        self.enterContext(mock.patch.object(self.p, "_bridge", None))
        self.client = self.enterContext(mock.patch.object(self.p, "Moonraker", return_value=object()))
        self.connected(A)

    def connected(self, base, host=None):
        # connect_printer can receive the port separately, leaving it out of self.host.
        self.agent.host = self.p.host_of(base) if host is None else host
        self.agent.base = base
        self.agent.api_key = "connection-marker"

    def job(self, address, marker="job-marker"):
        params = self.fake_orca.printer_agent.PrintParams(dev_ip=address, password=marker)
        return self.agent._job_client(params)

    def check_job(self, address, expected, key, marker="job-marker"):
        before = self.agent.host, self.agent.base, self.agent.api_key, self.agent.client
        self.client.reset_mock()
        host, actual_key, client = self.job(address, marker)
        self.client.assert_called_once_with(expected, key, timeout=10)
        self.assertIs(client, self.client.return_value)
        self.assertEqual(actual_key, key)
        self.assertEqual(before, (self.agent.host, self.agent.base, self.agent.api_key, self.agent.client))
        return host

    def test_explicit_prefix_wins_in_both_directions(self):
        for current, target in ((A, B), (B, A)):
            with self.subTest(current=current, target=target):
                self.connected(current)
                host = self.check_job(target, target, "job-marker")
                # start_local_print compares this result to the pathless connection before offering a pick.
                self.assertFalse(self.p.settings.same_printer(host, self.agent.host))
                self.assertTrue(self.p.settings.same_printer(host, target))

    def test_missing_job_option_never_borrows_the_other_prefix_option(self):
        self.check_job(B, B, "", marker="")

    def test_prefix_is_case_sensitive_and_may_have_several_segments(self):
        for path in ("/U1-A", "/u1-a/second", "/u1-ab", "/line%20one/u1-b"):
            with self.subTest(path=path):
                target = "https://" + HOST + path
                self.check_job(target + "/", target, "job-marker", marker=' "job-marker" ')

    def test_query_and_fragment_are_not_part_of_the_prefix(self):
        self.check_job(B + "/?x=1#part", B, "job-marker")
        self.check_job(A + "?x=1", A, "connection-marker")

    def test_prefix_without_scheme_keeps_tls(self):
        self.check_job(HOST + "/u1-b", B, "job-marker")
        self.check_job(HOST + "/u1-a", A, "connection-marker")

    def test_missing_prefix_can_only_mean_the_current_connection(self):
        self.cfg["printers"] = [{"name": "A", "host": A}, {"name": "B", "host": B}]
        for current in (A, B):
            self.connected(current)
            self.cfg["active_printer"] = B if current == A else A
            for address in ("", HOST, "https://" + HOST + "/"):
                with self.subTest(current=current, address=address):
                    self.check_job(address, current, "connection-marker")

    def test_same_explicit_prefix_keeps_the_connection(self):
        self.check_job(A + "/", A, "connection-marker")
        self.check_job(A.replace("dupla", "DUPLA"), A, "connection-marker")

    def test_connection_with_port_supplied_separately(self):
        self.connected(A, host="dupla.invalid")
        for address in ("dupla.invalid", "https://dupla.invalid", HOST, "dupla.invalid/u1-a"):
            with self.subTest(address=address):
                self.check_job(address, A, "connection-marker")
        self.check_job("dupla.invalid/u1-b", B, "job-marker")
        self.check_job(B, B, "job-marker")

    def test_root_connection_does_not_guess_a_saved_prefix(self):
        self.cfg.update(printers=[{"name": "A", "host": A}, {"name": "B", "host": B}], active_printer=B)
        self.connected("https://" + HOST)
        self.check_job(HOST, "https://" + HOST, "connection-marker")
        self.check_job(A, A, "job-marker")

    def test_an_explicit_https_job_never_becomes_http(self):
        self.connected(A.replace("https:", "http:"))
        self.check_job(A, A, "job-marker")

    def test_a_conflicting_http_scheme_is_refused(self):
        for address in (A.replace("https:", "http:"), B.replace("https:", "http:")):
            with self.subTest(address=address), self.assertRaises(self.p.PrinterError):
                self.job(address)
        self.client.assert_not_called()

    def test_another_explicit_port_and_scheme_use_only_the_job_options(self):
        for target in ("http://dupla.invalid:8080/u1-b", "https://dupla.invalid:9443/u1-a"):
            with self.subTest(target=target):
                self.check_job(target, target, "job-marker")

    def test_explicit_ports_survive_printer_key_normalization(self):
        self.connected("https://dupla.invalid/u1-a")
        for port in (8443, 7125, 443):
            with self.subTest(port=port):
                target = "https://dupla.invalid:%d/u1-a" % port
                self.check_job(target, target, "job-marker")

    def test_other_host_keeps_the_existing_host_and_client_contract(self):
        host = self.check_job("https://other.invalid:8443/x/", "https://other.invalid:8443/x", "job-marker")
        self.assertEqual(host, "other.invalid:8443")
        self.assertEqual(self.check_job("other.invalid", "http://other.invalid", "", marker=""), "other.invalid")

    def test_malformed_job_never_falls_back_to_connected_or_constructs_a_client(self):
        for address in ("https://", "https:///u1-b", "?x=1", "ftp://" + HOST + "/u1-b", "https://[bad]/u1-b",
                        "https://dupla.invalid:bad/u1-b", "dupla.invalid:65536", "dupla.invalid:0",
                        "https://" + HOST + "/two words", "https://" + HOST + "//u1-b",
                        A + "/../u1-b", A + "/%2e%2e/u1-b", A + "/%zz"):
            with self.subTest(address=address), self.assertRaises(self.p.PrinterError):
                self.job(address)
        self.client.assert_not_called()

    def test_no_connection_requires_a_job_address(self):
        self.connected("")
        with self.assertRaises(self.p.PrinterError):
            self.job("")
        self.client.assert_not_called()
        self.check_job(B, B, "job-marker")

    def test_bridge_still_denotes_the_connection(self):
        self.check_job(self.p.bridge.address(), A, "connection-marker")

    def test_bridge_and_cloud_cannot_resolve_an_explicit_prefix(self):
        self.cfg["snapmaker_cloud"] = True
        with mock.patch.object(self.p, "cloud_client") as lookup:
            for address in (self.p.bridge.address(), self.p.snapcloud.HOST):
                with self.subTest(address=address), self.assertRaises(self.p.PrinterError):
                    self.job(address + "/u1-b")
            lookup.assert_not_called()
        self.client.assert_not_called()

    def test_cloud_placeholder_still_checks_the_current_link(self):
        cloud = SimpleNamespace(link=object())
        with self.assertRaises(self.p.PrinterError):
            self.job(self.p.snapcloud.HOST)
        self.cfg["snapmaker_cloud"] = True
        self.agent.host, self.agent.client = self.p.snapcloud.HOST, cloud
        with mock.patch.object(self.p, "cloud_client", return_value=cloud):
            self.assertEqual(self.job(""), (self.p.snapcloud.HOST, "", cloud))
            self.agent.client = SimpleNamespace(link=object())
            with self.assertRaises(self.p.PrinterError):
                self.job(self.p.snapcloud.HOST)
        self.client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
