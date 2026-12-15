"""LAN discovery and reconnect at the agent boundary. No network, poll thread or upload."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
NAME, PORT = "dupla.invalid", "8443"
HOST = NAME + ":" + PORT
A, B = "https://" + HOST + "/u1-a", "https://" + HOST + "/u1-b"
BRIDGE, CLOUD = "127.0.0.1:8766", "snapmaker-cloud"


class AnnounceProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch.dict(sys.modules))
        cls.enterClassContext(mock.patch.object(sys, "path", [str(ROOT / "src" / "u1control"),
                                                            str(ROOT / "tests"), *sys.path]))
        from fakes import install_orca
        cls.preset = {"name": "Test U1"}
        cls.orca = install_orca(preset=cls.preset, storage="unused")
        import plugin
        cls.p, cls.pa = plugin, cls.orca.printer_agent

    def setUp(self):
        self.preset["print_host"] = A
        self.profile = "{}"
        self.store = self.p.settings.Store(load=lambda: self.profile, save=lambda s: setattr(self, "profile", s))
        self.store.update({"printers": [{"name": "A", "host": A}, {"name": "B", "host": B}],
                           "active_printer": A, "snapmaker_cloud": False})
        self.lan = mock.Mock(side_effect=lambda base, *a, **kw: SimpleNamespace(candidates=[base], remote=False))
        self.enterContext(mock.patch.multiple(
            self.p, orca=self.orca, pa=self.pa, _store=self.store, _bridge=None, _agent_used=False, _model_id="test",
            log=mock.Mock(), remember_origins=mock.Mock(), cloud_client=mock.Mock(return_value=None),
            Moonraker=self.lan, _external_setup=False, use_language=mock.Mock()))
        self.agent = self.p.U1Agent()
        self.agent._refresh_catalog = mock.Mock()
        self.agent._start_poll = mock.Mock()

    def announce(self, ip=HOST, dev_id=None):
        found = []
        self.agent.set_on_ssdp_msg_fn(lambda text: found.append(json.loads(text)))
        calls = self.lan.call_count
        self.assertTrue(self.agent.start_discovery(True, False))
        self.assertEqual(self.lan.call_count, calls)
        self.assertEqual([(r["dev_ip"], r["dev_id"]) for r in found], [(ip, dev_id or ip)] if ip else [])
        if ip:
            detect = self.pa.DetectResult()
            self.assertEqual(self.agent.bind_detect(ip, found[0]["sec_link"], detect), self.p.OK)
            self.assertEqual((detect.dev_id, detect.connect_type), (dev_id or ip, "lan"))
            self.agent.set_user_selected_machine(detect.dev_id)

    def connect(self, host=HOST, dev_id=HOST, port="", use_ssl=False, password=""):
        params = self.pa.PrinterConnectionParams(host=host, dev_id=dev_id, port=port,
                                                 use_ssl=use_ssl, password=password)
        return self.agent.connect_printer(params)

    def check_lan(self, expected, *args, key="", **kwargs):
        self.lan.reset_mock()
        self.assertEqual(self.connect(*args, **kwargs), self.p.OK)
        self.lan.assert_called_once_with(expected, key, timeout=5)
        self.assertEqual((self.agent.base, self.agent.api_key), (expected, key))

    def check_send(self, expected):
        params = self.pa.PrintParams(dev_ip=HOST, dev_id=HOST, project_name="amostra", filename="amostra.gcode")
        with mock.patch.object(self.p.agent, "send_job") as send, \
                mock.patch.object(self.agent, "_work_dir", return_value=""):
            self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, None, None, None), self.p.OK)
        self.assertEqual(send.call_args.args[0].candidates, [expected])

    def test_f2_announce_reaches_send_with_the_original_url(self):
        self.announce()
        self.assertEqual(self.connect(), self.p.OK)
        self.check_send(A)
        self.assertEqual(self.agent.base, A)

    def test_separate_and_repeated_port_keep_the_public_pair(self):
        self.announce()
        self.check_lan(A, NAME, port=PORT, password="request", key="request")
        self.assertEqual((self.agent.host, self.agent.dev_id), (NAME, HOST))
        self.check_send(A)
        self.announce(NAME, HOST)
        self.check_lan(A, NAME, port=int(PORT))
        self.check_lan(A, NAME)
        self.check_lan(A, HOST, port=PORT)

    def test_preset_and_active_choice_change_after_discovery(self):
        self.announce()
        self.preset["print_host"] = B
        self.store.update({"active_printer": B, "host": B})
        self.check_lan(A)

    def test_fixed_url_wins_over_the_preset_and_saved_order(self):
        self.store.update({"host": B})
        self.announce()
        self.store.update({"host": ""})
        self.check_lan(B, NAME, port=PORT)

    def test_indistinguishable_announcements_require_an_explicit_url(self):
        self.announce()
        self.preset["print_host"] = B
        self.announce()
        self.assertEqual(self.connect(NAME, port=PORT), self.p.ERR_INVALID_HANDLE)
        self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()
        self.p.remember_origins.assert_not_called()
        self.agent._start_poll.assert_not_called()
        self.check_lan(B, B, password="new", key="new")

    def test_other_device_and_other_host_do_not_inherit_the_announcement(self):
        self.announce()
        self.check_lan("http://" + HOST, dev_id="unrelated")
        self.check_lan("http://other.invalid:8443", "other.invalid", port=PORT)

    def test_two_ids_share_the_proxy_but_never_the_prefix_or_key(self):
        self.announce()
        self.check_lan(B, B, "second", password="old", key="old")
        self.announce(HOST, "second")
        self.check_lan(A)
        self.check_lan(B, NAME, "second", port=PORT, use_ssl=True)

    def test_conflicting_port_cannot_reuse_a_proxy_route(self):
        self.announce()
        self.assertEqual(self.connect(HOST, port="9443"), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()
        self.check_lan("https://dupla.invalid:9443", NAME, port="9443", use_ssl=True)
        self.check_lan("http://dupla.invalid:7125", NAME, port="7125")

    def test_explicit_addresses_do_not_use_the_shortcut(self):
        self.announce()
        for url in (B, "https://" + HOST, "https://other.invalid/x", "http://" + HOST + "/other"):
            with self.subTest(url=url):
                self.check_lan(url, url, port="9443" if HOST in url else "")

    def test_reconnect_uses_connected_url_but_only_the_incoming_key(self):
        self.check_lan(B, B, "device", password="old", key="old")
        self.announce(HOST, "device")
        self.agent.disconnect_printer()
        self.check_lan(B, NAME, "device", port=PORT)
        self.check_lan(B, HOST, "device", password="new", key="new")

    def test_no_advertisement_does_not_guess_from_saved_urls(self):
        self.assertTrue(self.agent.start_discovery(False, False))
        self.assertTrue(self.agent.start_discovery(True, False))  # no callback registered
        self.check_lan("http://" + HOST)

    def test_query_cannot_change_the_announced_authority_or_prefix(self):
        self.preset["print_host"] = A + "/?next=https://other.invalid/u1-b#part"
        self.announce()
        self.check_lan(A)

    def test_discovery_never_copies_user_info_from_a_preset_to_the_public_id(self):
        self.preset["print_host"] = "https://example@" + HOST + "/u1-a"
        self.announce("")
        self.assertFalse(self.agent._announced)

    def test_root_query_and_fragment_are_not_part_of_the_public_address(self):
        self.preset["print_host"] = "https://" + HOST + "?next=/two#other"
        self.announce()
        self.check_lan("https://" + HOST)

    def test_https_root_and_http_prefix_are_preserved_independently(self):
        self.preset["print_host"] = "https://" + NAME
        self.announce(NAME)
        self.preset["print_host"] = "http://" + HOST + "/Case/u1-a/"
        self.announce()
        self.check_lan("http://" + HOST + "/Case/u1-a")
        self.check_lan("https://" + NAME, NAME, NAME)

    def test_explicit_default_tls_port_matches_only_the_https_origin(self):
        self.preset["print_host"] = "https://" + NAME + "/u1-a"
        self.announce(NAME)
        self.check_lan("https://" + NAME + ":443/u1-a", NAME, NAME, port="443")
        self.announce(NAME)
        self.check_lan("https://" + NAME + "/u1-a", NAME, NAME)
        self.check_lan("http://" + NAME + ":7125", NAME, NAME, port="7125")

    def test_ssl_flag_does_not_move_an_http_prefix_to_another_origin(self):
        self.preset["print_host"] = "http://" + HOST + "/u1-a"
        self.announce()
        self.assertEqual(self.connect(use_ssl=True), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()
        self.check_lan(B, B)

    def test_ambiguous_prefix_never_selects_a_different_path(self):
        self.preset["print_host"] = "https://" + HOST + "//u1-b"
        self.announce()
        self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()

    def test_bridge_resolved_lan_does_not_lend_its_key_to_the_echo(self):
        self.preset["print_host"] = BRIDGE
        self.store.update({"printers": [{"name": "A", "host": A, "api_key": "bridge-only"}]})
        self.announce()
        self.check_lan(A, NAME, port=PORT)
        self.check_lan(A, BRIDGE, BRIDGE, key="bridge-only")

    def test_plain_lan_with_separate_port(self):
        self.preset["print_host"] = ip = "192.0.2.11"
        self.announce(ip)
        self.check_lan("http://" + ip + ":7125", ip, ip, port="7125")
        self.check_lan("https://" + ip, ip, ip, use_ssl=True)

    def test_direct_preset_in_cloud_mode_keeps_its_own_url(self):
        self.store.update({"snapmaker_cloud": True, "active_printer": B})
        self.announce()
        self.preset["print_host"] = BRIDGE
        self.check_lan(A)
        self.p.cloud_client.assert_not_called()

    def test_cloud_and_bridge_keep_their_own_selection(self):
        self.preset["print_host"] = BRIDGE
        self.store.update({"snapmaker_cloud": True})
        self.announce(None)
        self.store.update({"cloud_printer": {"sn": "TEST-A", "id": "A", "owner": "0" * 64}})
        self.announce(CLOUD)
        self.assertEqual(self.connect(CLOUD, CLOUD), self.p.OK)
        self.assertIsNone(self.agent.client)
        self.p.cloud_client.return_value = SimpleNamespace(remote=True)
        self.assertEqual(self.connect(BRIDGE, BRIDGE), self.p.OK)
        self.assertIs(self.agent.client, self.p.cloud_client.return_value)
        self.p.cloud_client.return_value = None
        self.lan.assert_not_called()
        self.store.update({"snapmaker_cloud": False, "active_printer": B})
        self.check_lan(B, BRIDGE, BRIDGE)
        self.agent._start_poll.assert_called_with(self.agent._stop, self.agent.client, True)


if __name__ == "__main__":
    unittest.main()
