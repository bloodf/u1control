"""LAN discovery and reconnect at the agent boundary. No network, poll thread or upload."""

import json
import queue
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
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

    def reopen(self, preset, selected=HOST):
        # Reconstruct the agent and Store as after a restart. Only the saved profile survives.
        self.preset["print_host"] = preset
        self.store = self.p.settings.Store(load=lambda: self.profile, save=lambda s: setattr(self, "profile", s))
        self.p._store = self.store
        self.agent = self.p.U1Agent()
        self.agent._refresh_catalog = mock.Mock()
        self.agent._start_poll = mock.Mock()
        self.agent.set_user_selected_machine(selected)
        self.lan.reset_mock()

    def first_session(self, address=A, public=HOST, port=PORT):
        self.preset["print_host"] = address
        self.announce(public)
        self.check_lan(address, NAME, public, port=port, password="session-only", key="session-only")
        self.announce(NAME, public)
        self.agent.disconnect_printer()

    def test_restart_recovers_only_a_matching_preset_without_its_key(self):
        self.first_session()
        self.reopen(A)
        self.check_lan(A, NAME, port=PORT)
        self.assertNotIn("session-only", self.profile)

    def test_restart_cannot_connect_to_another_prefix_or_the_proxy_root(self):
        self.first_session()
        for current in (B, "https://" + HOST + "/U1-a", "", HOST, "http://" + HOST + "/u1-a"):
            for advertise in (False, True):
                with self.subTest(current=current, advertise=advertise):
                    self.reopen(current)
                    if advertise and current:
                        self.announce()
                    self.assertEqual(self.connect(NAME, port=PORT), self.p.ERR_INVALID_HANDLE)
                    self.lan.assert_not_called()
                    self.agent._start_poll.assert_not_called()

    def test_default_tls_port_and_changed_port_after_restart(self):
        url = "https://" + NAME + "/u1-a"
        self.first_session(url, NAME, "")
        explicit = "https://" + NAME + ":443/u1-a"
        self.reopen(explicit, NAME)
        self.announce(NAME + ":443")
        self.agent.set_user_selected_machine(NAME)
        self.check_lan(explicit, NAME, NAME, port="443")
        self.reopen(url, NAME)
        self.announce(NAME)
        self.assertEqual(self.connect(NAME, NAME, port="9443"), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()

    def test_preserve_tls_on_root_and_http_on_prefix(self):
        for url in ("https://" + HOST, "http://" + HOST + "/case"):
            with self.subTest(url=url):
                self.profile = "{}"
                self.reopen(url)
                self.first_session(url)
                self.reopen(url)
                self.check_lan(url, NAME, port=PORT)

    def test_explicit_choice_replaces_previous_proxy_destination(self):
        self.first_session()
        self.reopen(B)
        self.announce()
        self.assertEqual(self.connect(NAME, port=PORT), self.p.ERR_INVALID_HANDLE)
        self.check_lan(B, B)
        self.reopen(B)
        self.announce()
        self.check_lan(B, NAME, port=PORT)
        self.reopen(A)
        self.announce()
        self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()

    def test_disconnect_then_discover_reads_current_preset_not_previous_client(self):
        self.first_session()
        self.agent.set_user_selected_machine("")
        self.preset["print_host"] = B
        self.announce()
        self.assertEqual(self.connect(NAME, port=PORT), self.p.ERR_INVALID_HANDLE)
        self.check_lan(B, B)

    def test_last_client_and_its_password_are_unavailable_after_disconnect(self):
        self.first_session()
        self.lan.reset_mock()
        with self.assertRaises(self.p.PrinterError):
            self.agent._job_client(self.pa.PrintParams(dev_ip="", dev_id=HOST))
        self.lan.assert_not_called()

    def test_disconnected_jobs_must_not_fall_back_to_the_proxy_root(self):
        self.first_session()
        for ip in (NAME, HOST):
            with self.subTest(ip=ip), self.assertRaises(self.p.PrinterError):
                self.agent._job_client(self.pa.PrintParams(dev_ip=ip, dev_id=HOST))
        self.reopen(B)
        self.announce()
        self.assertEqual(self.connect(NAME, port=PORT), self.p.ERR_INVALID_HANDLE)
        with self.assertRaises(self.p.PrinterError):
            self.agent._job_client(self.pa.PrintParams(dev_ip=HOST, dev_id=HOST))
        self.lan.assert_not_called()
        self.agent._job_client(self.pa.PrintParams(dev_ip=B, dev_id=HOST))
        self.lan.assert_called_once_with(B, "", timeout=10)

    def test_route_markers_keep_no_key_path_or_public_device_name(self):
        self.profile = "{}"
        self.reopen(A)
        self.first_session()
        routes = json.loads(self.profile)["agent_routes"]
        self.assertEqual(len(routes), 1)
        for value in (*routes, *routes.values()):
            self.assertRegex(value, "^[0-9a-f]{64}$")
        self.assertNotIn("agent_routes", self.store.effective())
        self.store.update({"agent_routes": {}})
        self.assertEqual(routes, self.store.raw()["agent_routes"])

    def test_first_choice_cannot_be_replaced_by_another_window(self):
        old = self.store
        self.reopen(A)
        self.first_session()
        self.p._store = old   # this Store was loaded before the first window completed the selection
        self.preset["print_host"] = B
        self.agent = self.p.U1Agent()
        self.agent._start_poll = self.agent._refresh_catalog = mock.Mock()
        self.announce()
        self.lan.reset_mock()
        self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()
        old.update({"printer_name": "Office"})
        self.reopen(A)
        self.check_lan(A, NAME, port=PORT)

    def test_unavailable_or_invalid_route_record_never_chooses_the_proxy(self):
        self.first_session()
        for data in ('{"agent_routes":false}', '{"agent_routes":[]}', 'null'):
            with self.subTest(data=data):
                self.profile = data
                self.reopen(B)
                self.announce()
                self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
                self.lan.assert_not_called()
                self.assertEqual(self.profile, data)

    def test_route_cannot_be_saved_before_connect(self):
        self.announce()
        with mock.patch.object(self.store, "_save", side_effect=OSError("not saved")):
            self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()
        self.assertNotIn("agent_routes", self.store.raw())
        self.check_lan(A)

    def test_file_backed_route_respects_another_windows_choice_and_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            win1 = self.p.settings.Store(str(path))
            win2 = self.p.settings.Store(str(path))
            win2.update({"ui_theme": "dark"})
            self.p._store = win1
            self.first_session()
            self.assertEqual(win1.effective()["ui_theme"], "dark")
            self.p._store = win2
            self.agent = self.p.U1Agent()
            self.agent._refresh_catalog = self.agent._start_poll = mock.Mock()
            self.preset["print_host"] = B
            self.announce()
            self.lan.reset_mock()
            before = path.read_bytes()
            self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
            with self.assertRaises(self.p.PrinterError):
                self.agent._job_client(self.pa.PrintParams(dev_ip=HOST, dev_id=HOST))
            self.lan.assert_not_called()
            self.assertEqual(path.read_bytes(), before)
            self.check_lan(B, B)
            self.p._store = win1
            self.assertFalse(win1.matches_agent_route(self.agent._route_digest(HOST, NAME),
                                                       self.agent._route_signature(A)))

    def test_unreadable_route_file_refuses_short_address_without_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            self.p._store = self.p.settings.Store(str(path))
            self.first_session()
            self.lan.reset_mock()
            path.write_text("{broken")
            self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
            with self.assertRaises(self.p.PrinterError):
                self.agent._job_client(self.pa.PrintParams(dev_ip=HOST, dev_id=HOST))
            self.assertEqual(path.read_text(), "{broken")
            self.lan.assert_not_called()

    def test_new_agent_cannot_use_a_port_from_another_preset_on_first_echo(self):
        self.announce()
        self.assertEqual(self.connect(NAME, port="9443"), self.p.ERR_INVALID_HANDLE)
        self.lan.assert_not_called()
        self.check_lan("https://" + NAME + ":9443", NAME, NAME + ":9443", port="9443", use_ssl=True)

    def test_disconnected_short_job_without_id_does_not_inherit_a_proxy(self):
        self.first_session()
        self.lan.reset_mock()
        for address in (NAME, HOST):
            with self.subTest(address=address), self.assertRaises(self.p.PrinterError):
                self.agent._job_client(self.pa.PrintParams(dev_ip=address))
        self.lan.assert_not_called()

    def test_restoring_a_damaged_file_does_not_require_an_unrelated_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            self.p._store = self.p.settings.Store(str(path), log=lambda _: None)
            self.first_session()
            before = path.read_bytes()
            path.write_text("{")
            self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
            path.write_bytes(before)
            self.check_lan(A, NAME, port=PORT)
            self.assertEqual(before, path.read_bytes())

    def test_explicit_reselection_is_available_before_reopening(self):
        self.first_session()
        self.preset["print_host"] = B
        self.announce()
        self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        self.check_lan(B, B)
        self.announce()
        self.check_lan(B, NAME, port=PORT)

    def test_a_known_device_id_cannot_follow_a_different_echoed_host(self):
        self.first_session()
        self.reopen(A)
        self.assertEqual(self.connect("other.invalid", HOST, port=PORT), self.p.ERR_INVALID_HANDLE)
        with self.assertRaises(self.p.PrinterError):
            self.agent._job_client(self.pa.PrintParams(dev_id=HOST, dev_ip="other.invalid:" + PORT))
        self.lan.assert_not_called()
        self.check_lan("http://other.invalid:8443", "other.invalid", "other.invalid:8443", port=PORT)

    def test_clearing_the_selection_after_refusal_cannot_authorize_a_short_job(self):
        self.first_session()
        self.reopen(B)
        self.assertEqual(self.connect(NAME, port=PORT), self.p.ERR_INVALID_HANDLE)
        self.agent.set_user_selected_machine("")
        for ip in (NAME, HOST):
            with self.assertRaises(self.p.PrinterError):
                self.agent._job_client(self.pa.PrintParams(dev_ip=ip, dev_id=""))
        self.lan.assert_not_called()
        self.check_lan(B, B)
        self.check_send(B)

    def test_a_config_only_store_created_before_another_selection_rechecks_jobs(self):
        old = self.store
        self.reopen(A)
        self.first_session()
        self.p._store = old
        self.agent = self.p.U1Agent()
        self.preset["print_host"] = B
        self.announce()
        self.lan.reset_mock()
        self.assertEqual(self.connect(), self.p.ERR_INVALID_HANDLE)
        with self.assertRaises(self.p.PrinterError):
            self.agent._job_client(self.pa.PrintParams(dev_ip=HOST, dev_id=HOST))
        self.lan.assert_not_called()

    def test_bound_job_rechecks_the_profile_on_the_ui_thread_after_a_second_window_switches(self):
        self.first_session()
        self.reopen(A)
        self.check_lan(A)
        old, original = self.store, self.agent
        self.reopen(B)
        self.check_lan(B, B)
        self.agent, self.p._store = original, old
        self.lan.reset_mock()
        readers = []
        def load():
            readers.append(threading.current_thread())
            return self.profile
        old._load = load
        params = self.pa.PrintParams(dev_ip=NAME, dev_id=HOST)
        mailbox = queue.Queue()
        with mock.patch.object(self.p, "_queue_on_main", mailbox.put), ThreadPoolExecutor(1) as pool:
            result = pool.submit(self.agent._job_client, params)
            mailbox.get(timeout=2)()
            with self.assertRaises(self.p.PrinterError):
                result.result(timeout=2)
        self.assertEqual(readers, [threading.current_thread()])
        self.lan.assert_not_called()

    def test_a_worker_cannot_read_host_configuration_if_the_ui_queue_is_absent(self):
        self.first_session()
        self.reopen(A)
        self.check_lan(A)
        self.lan.reset_mock()
        with mock.patch.object(self.store, "_load") as load, mock.patch.object(self.p, "_queue_on_main", None), ThreadPoolExecutor(1) as pool:
            with self.assertRaises(self.p.PrinterError):
                pool.submit(self.agent._job_client, self.pa.PrintParams(dev_ip=HOST, dev_id=HOST)).result(timeout=2)
        load.assert_not_called()
        self.lan.assert_not_called()

    def test_a_plain_root_selected_after_a_proxy_still_requires_its_port(self):
        original = "https://" + NAME + "/u1-a"
        self.first_session(original, NAME, "")
        root = "http://" + NAME + ":9443"
        self.reopen(root, NAME)
        self.check_lan(root, root, NAME)
        self.reopen(original, NAME)
        self.assertEqual(self.connect(NAME, NAME), self.p.ERR_INVALID_HANDLE)
        with self.assertRaises(self.p.PrinterError):
            self.agent._job_client(self.pa.PrintParams(dev_ip=NAME, dev_id=NAME))
        self.lan.assert_not_called()
        self.reopen(root, NAME)
        self.check_lan(root, NAME, NAME, port="9443")

    def test_first_unrelated_plain_lan_does_not_need_a_private_entry(self):
        self.check_lan("http://dupla.invalid:7125", NAME, NAME, port="7125")
        self.assertNotIn("agent_routes", self.store.raw())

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
        self.assertEqual(self.connect(NAME, port="9443", use_ssl=True), self.p.ERR_INVALID_HANDLE)
        self.check_lan("https://dupla.invalid:9443", NAME, NAME + ":9443", port="9443", use_ssl=True)
        # A second port under the same public ID could be from another preset. A new ID is unambiguous.
        self.assertEqual(self.connect(NAME, port="7125"), self.p.ERR_INVALID_HANDLE)
        self.check_lan("http://dupla.invalid:7125", NAME, NAME + ":7125", port="7125")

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
        self.assertEqual(self.connect(NAME, NAME, port="7125"), self.p.ERR_INVALID_HANDLE)
        self.check_lan("http://" + NAME + ":7125", "http://" + NAME, NAME, port="7125")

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
