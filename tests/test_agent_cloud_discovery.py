"""Discovery must not turn a bridge's automatic LAN choice into an explicit Multi-device target."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
with mock.patch.object(sys, "path", [str(ROOT / "tests"), *sys.path]):
    from fakes import install_orca as fake_orca


BRIDGE = "127.0.0.1:8766"
CLOUD = "snapmaker-cloud"
FIRST, SECOND = "192.0.2.11", "192.0.2.22"
PRINTERS = [{"name": "One", "host": FIRST}, {"name": "Two", "host": SECOND}]
CHOICE = {"sn": "TEST-A", "id": "A", "owner": "0" * 64}


class AgentCloudDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch.dict(sys.modules))
        cls.enterClassContext(mock.patch.object(sys, "path", [str(ROOT / "src" / "u1control"), *sys.path]))
        cls.preset = {"name": "Test U1"}
        cls.orca = fake_orca(preset=cls.preset, storage="unused")
        import plugin
        cls.p, cls.pa = plugin, cls.orca.printer_agent

    def setUp(self):
        self.preset["print_host"] = BRIDGE
        self.profile = "{}"
        self.store = self.window()
        self.store.update({"snapmaker_cloud": True, "printers": PRINTERS, "active_printer": SECOND})
        self.enterContext(mock.patch.multiple(
            self.p, orca=self.orca, pa=self.pa, _store=self.store, _bridge=None, _agent_used=False, _model_id="test",
            log=mock.Mock(), remember_origins=mock.Mock(), cloud_setup_reason=lambda: "no cloud link",
            cloud_client=mock.Mock(return_value=None),
            Moonraker=mock.Mock(side_effect=lambda base, *a, **kw: SimpleNamespace(address=base, remote=False))))
        self.agent = self.p.U1Agent()
        self.agent._refresh_catalog = mock.Mock()
        self.agent._start_poll = mock.Mock()

    def window(self):
        return self.p.settings.Store(load=lambda: self.profile, save=lambda text: setattr(self, "profile", text))

    def discover(self):
        found = []
        self.agent.set_on_ssdp_msg_fn(lambda text: found.append(json.loads(text)))
        with mock.patch.object(self.p, "cloud_client") as cloud, mock.patch.object(self.p, "Moonraker") as lan:
            self.assertTrue(self.agent.start_discovery(True, False))
            cloud.assert_not_called()
            lan.assert_not_called()
        return [(row["dev_ip"], row["dev_id"]) for row in found]

    def connect(self, ip, dev_id):
        detect = self.pa.DetectResult()
        self.assertEqual(self.agent.bind_detect(ip, "secure", detect), self.p.OK)
        self.assertEqual(detect.dev_id, dev_id)
        params = self.pa.PrinterConnectionParams(host=ip, dev_id=dev_id)
        self.assertEqual(self.agent.connect_printer(params), self.p.OK)

    def resolve(self, ip, dev_id):
        return self.agent._job_client(self.pa.PrintParams(dev_ip=ip, dev_id=dev_id))[2]

    def test_pending_cloud_never_lists_the_active_or_first_saved_lan(self):
        for active, printers in ((SECOND, PRINTERS), (FIRST, PRINTERS), ("", PRINTERS), ("", PRINTERS[::-1])):
            with self.subTest(active=active, first=printers[0]["host"]):
                self.store.update({"active_printer": active, "printers": printers})
                self.assertEqual(self.discover(), [])

    def test_pending_cloud_never_lists_the_lan_kept_for_this_preset(self):
        self.store.update({"printers": [], "active_printer": ""})
        self.assertEqual(self.discover(), [])
        self.store.update({"preset_hosts": {"Test U1": {"host": SECOND}}})
        self.assertEqual(self.discover(), [])
        self.store.update({"snapmaker_cloud": False})
        self.assertEqual(self.discover(), [(SECOND, SECOND)])

    def test_indirect_preset_takes_priority_over_fixed_lan(self):
        self.store.update({"host": FIRST})
        for address in (BRIDGE, "http://localhost:8766/", CLOUD, "https://snapmaker-cloud/"):
            self.preset["print_host"] = address
            for choice, expected in (({}, []), (CHOICE, [(CLOUD, CLOUD)])):
                with self.subTest(address=address, chosen=bool(choice)):
                    self.store.update({"cloud_printer": choice})
                    self.assertEqual(self.discover(), expected)

    def test_only_the_running_bridge_port_is_indirect(self):
        self.p._bridge = SimpleNamespace(port=18766)
        self.preset["print_host"] = "localhost:18766"
        self.assertEqual(self.discover(), [])
        self.preset["print_host"] = BRIDGE  # a local tunnel on a different port
        self.assertEqual(self.discover(), [(BRIDGE, BRIDGE)])

    def test_unreadable_preset_cannot_authorize_a_fixed_lan_in_cloud_mode(self):
        self.store.update({"host": FIRST})
        with mock.patch.object(self.orca.host, "preset_bundle", side_effect=TimeoutError):
            self.assertEqual(self.discover(), [])
            self.store.update({"snapmaker_cloud": False})
            self.assertEqual(self.discover(), [(FIRST, FIRST)])

    def test_another_window_changed_the_connection(self):
        for change in ({"snapmaker_cloud": False, "host": FIRST},
                       {"cloud_printer": {**CHOICE, "sn": "TEST-B", "id": "B"}}):
            with self.subTest(peer="LAN" if "host" in change else "Cloud B"):
                self.store.update({"snapmaker_cloud": True, "host": "", "cloud_printer": CHOICE})
                self.window().update(change)
                cfg = self.store.update({"ui_language": "pt_BR"})  # merge without accepting the new connection
                self.assertTrue(cfg["snapmaker_cloud"])
                self.assertEqual(cfg["cloud_printer"], {})
                self.assertIsNone(self.agent._bridge_target(None))
                with self.assertRaisesRegex(self.p.PrinterError, "no cloud link"):
                    self.resolve(BRIDGE, BRIDGE)
                self.assertEqual(self.discover(), [])
                self.store.update(change)  # accept it here
                expected = FIRST if "host" in change else CLOUD
                self.assertEqual(self.discover(), [(expected, expected)])

    def test_selected_cloud_without_a_link_never_resolves_the_advertisement_to_lan(self):
        self.store.update({"cloud_printer": CHOICE, "host": FIRST})
        self.assertEqual(self.discover(), [(CLOUD, CLOUD)])
        self.connect(CLOUD, CLOUD)
        self.assertIsNone(self.agent.client)
        with self.assertRaisesRegex(self.p.PrinterError, "no cloud link"):
            self.resolve(CLOUD, CLOUD)
        self.p.Moonraker.assert_not_called()

    def test_connected_cloud_and_explicit_multi_device_destinations(self):
        self.store.update({"cloud_printer": CHOICE, "host": FIRST})
        self.p.cloud_client.return_value = SimpleNamespace(remote=True, link=SimpleNamespace(sn=CHOICE["sn"]))
        advertised = self.discover()
        self.assertEqual(advertised, [(CLOUD, CLOUD)])
        self.connect(*advertised[0])
        self.assertIs(self.resolve(*advertised[0]), self.p.cloud_client.return_value)
        for ip in (FIRST, SECOND):
            self.assertEqual(self.resolve(ip, ip).address, "http://" + ip)
        self.assertEqual(self.discover(), [(CLOUD, CLOUD)])

    def test_direct_preset_and_connection_remain_explicit(self):
        self.preset["print_host"] = FIRST
        self.assertEqual(self.discover(), [(FIRST, FIRST)])
        self.store.update({"cloud_printer": CHOICE})
        self.assertEqual(self.discover(), [(FIRST, FIRST)])
        self.connect(FIRST, FIRST)
        self.preset["print_host"] = BRIDGE
        self.store.update({"host": SECOND, "cloud_printer": {}})
        self.assertEqual(self.discover(), [(FIRST, FIRST)])
        self.assertEqual(self.resolve(SECOND, SECOND).address, "http://" + SECOND)

    def test_lan_mode_preserves_saved_and_fixed_choices(self):
        self.store.update({"snapmaker_cloud": False})
        self.assertEqual(self.discover(), [(SECOND, SECOND)])
        self.store.update({"active_printer": ""})
        self.assertEqual(self.discover(), [(FIRST, FIRST)])
        self.store.update({"host": SECOND})
        self.assertEqual(self.discover(), [(SECOND, SECOND)])

    def test_lan_chosen_by_the_bridge_is_not_explicit_while_waiting_for_the_next_poll(self):
        self.store.update({"snapmaker_cloud": False})
        self.connect(BRIDGE, BRIDGE)
        self.assertEqual(self.agent.host, SECOND)
        self.store.update({"snapmaker_cloud": True})
        self.assertEqual(self.agent._bridge_target(self.agent.client)[:2], (None, CLOUD))
        self.assertEqual(self.discover(), [])

    def test_changing_the_preset_between_ui_reads_cannot_substitute_a_saved_lan(self):
        self.store.update({"cloud_printer": CHOICE})
        self.preset["print_host"] = FIRST

        def switch_after_read(read):
            result = read()
            self.preset["print_host"] = BRIDGE
            return result

        with mock.patch.object(self.p, "on_ui_thread", switch_after_read):
            self.assertEqual(self.discover(), [(FIRST, FIRST)])
        self.assertEqual(self.discover(), [(CLOUD, CLOUD)])
        self.preset["print_host"] = SECOND
        self.assertEqual(self.discover(), [(SECOND, SECOND)])


if __name__ == "__main__":
    unittest.main()
