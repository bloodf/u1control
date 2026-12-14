"""Account mode must work in a fresh OrcaSlicer profile without Snapmaker Orca or a LAN route."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from test_cloudlink import FakeBroker, make_pair, SN
from test_snapcloud import AccountPluginBase
from test_snapid import token_answer


class DirectCloud(AccountPluginBase):
    def setUp(self):
        super().setUp()
        self.store.update({"snapmaker_cloud": True})
        self.service = sys.modules[self.ns["Service"].__module__]
        self.snap = self.ns["snapcloud"]
        self.link = self.ns["cloudlink"]
        self.account = self.ns["cloud_account"]()
        self.directory = Path(self.account.path).parent
        for obj, name in ((self.snap, "data_dirs"), (self.snap, "Gateway"), (self.ns["Moonraker"], "__init__")):
            patch = mock.patch.object(obj, name, side_effect=AssertionError("unexpected local connection"))
            guard = patch.start()
            self.addCleanup(patch.stop)
            self.addCleanup(guard.assert_not_called)

    def request(self, kind, **fields):
        rid = 100 + len(self.posted)
        self.page.on_message({"type": kind, "id": rid, **fields})
        return self._reply(rid)

    def choose(self):
        rows = self.request("cloud_printers")["result"]["printers"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sn"], SN)
        selected = {k: rows[0][k] for k in ("sn", "id", "name", "owner") if k in rows[0]}
        # Do not let a service monitor make network requests during the choice.
        with mock.patch.object(self.page, "_select"), mock.patch.object(self.page, "_auto_pipeline"), \
                mock.patch.object(sys.modules[self.page.__class__.__module__], "sync_bridge"):
            self.assertTrue(self.request("save_settings", settings={"cloud_printer": selected})["result"]["saved"])
        return selected

    def test_new_profile_never_needs_the_gateway(self):
        self.assertEqual(self.ns["cloud_reads"](self.page), [])
        self.assertNotIn("http://127.0.0.1", self.ns["network_grants"](self.page))
        state = self.request("cloud_state")["result"]
        self.assertEqual((state["state"], state["text"]), ("sign_in", self.snap.SIGN_IN_HERE))
        self.assertTrue(self.request("hello")["no_target"])
        self.assertFalse(self.server.requests)
        self.assertTrue(self._sign_in()["result"]["signed_in"])
        self.assertEqual(self.request("cloud_state")["result"]["state"], "no_printer")
        self.assertEqual(self.request("hello")["error"], self.snap.CHOOSE)
        with self.assertRaisesRegex(ValueError, "Choose"):
            self.ns["_selected_u1"]()

    def test_direct_signout_does_not_reconnect_to_another_printer(self):
        self._sign_in()
        self.choose()
        old = self.page._target()
        self.assertFalse(self.request("cloud_sign_out")["result"]["signed_in"])
        self.assertTrue(self.request("hello")["no_target"])
        self.assertEqual(self.request("cloud_state")["result"]["state"], "sign_in")
        self.assertFalse(Path(self.account.path).exists())
        with self.assertRaises(self.ns["PrinterError"]):
            self.service.connect(old.host, old.api_key)

    def test_no_setup_or_jobs_to_the_local_address_before_a_cloud_choice(self):
        self._sign_in()
        cfg = self.store.update({"host": "192.0.2.9", "bridge_used": True})
        self.assertIsNone(self.ns["host_plan"](cfg))
        part = self.directory / "empty.gcode"
        part.write_bytes(b";ok\n")
        with self.assertRaisesRegex(self.ns["bridge"].Refused, "Choose"):
            self.ns["_bridge_upload"](str(part), "empty.gcode", 1, True)
        context = type("Job", (), {"host": "Moonraker", "config_value": lambda _ctx, _k: "192.0.2.9"})()
        with self.assertRaisesRegex(self.ns["PrinterError"], "Choose"):
            self.ns["U1PrintSetup"]()._postprocess(context)
        agent = self.ns["U1Agent"]()
        agent.host = "192.0.2.9"
        self.assertIsNone(agent._bridge_target(None))
        with self.assertRaisesRegex(self.ns["PrinterError"], "Choose"):
            agent._job_client(type("Job", (), {"dev_ip": ""})())

    def test_a_legacy_choice_needs_one_confirmation_before_becoming_a_cloud_target(self):
        unbound = {"sn": SN, "id": "42", "name": "Shop"}
        self.store.update({"cloud_printer": unbound})
        self._sign_in()
        self.assertIsNone(self.link.current())
        self.assertTrue(self.request("hello")["no_target"])
        self.assertEqual(self.page._config_message()["settings"]["cloud_printer"], {})
        self.assertIn("error", self.request("save_settings", settings={"cloud_printer": unbound}))
        self.assertEqual(self.choose()["sn"], self.page._target().serial)

    def test_a_stale_ledger_entry_cannot_activate_the_optional_helper(self):
        with self.assertRaises(self.snap.OtherU1):
            self.service.connect("http://" + self.snap.HOST)

    def test_a_cloud_print_does_not_go_to_an_unconverted_preset_or_the_last_lan_connection(self):
        self._sign_in()
        self.choose()
        context = type("Job", (), {"host": "Moonraker", "config_value": lambda _ctx, _k: "192.0.2.9"})()
        agent = self.ns["U1Agent"]()
        agent.host = "192.0.2.9"
        for signed_in in (True, False):
            with self.subTest(signed_in=signed_in):
                if not signed_in:
                    self.request("cloud_sign_out")
                with self.assertRaises(self.ns["PrinterError"]):
                    self.ns["U1PrintSetup"]()._postprocess(context)
                with self.assertRaises(self.ns["PrinterError"]):
                    agent._job_client(type("Job", (), {"dev_ip": ""})())

    def test_agent_rechecks_an_account_change_before_sending(self):
        self._sign_in()
        self.choose()
        agent = self.ns["U1Agent"]()
        agent.host, agent.client = self.snap.HOST, self.ns["cloud_client"](self.store.effective())
        params = type("Job", (), {"dev_ip": self.snap.HOST})()
        self.assertIs(agent._job_client(params)[2].link, agent.client.link)
        other = self.ns["snapid"].Account(self.account.path)
        other.sign_in("new@example.invalid", self.password)
        with self.assertRaises(self.ns["PrinterError"]):
            agent._job_client(params)

    def test_switching_targets_revokes_the_previous_link_before_its_socket_is_closed(self):
        self._sign_in()
        self.choose()
        previous = self.ns["cloud_client"](self.store.effective())
        with mock.patch.object(previous.link, "close"):   # close worker has not run yet
            self.link.configure(None, None, "")
            with mock.patch.object(self.account, "upload", side_effect=AssertionError("inactive target")) as send:
                with self.assertRaises(self.ns["PrinterError"]):
                    previous.upload(__file__, "stale.gcode")
                send.assert_not_called()
        previous.link.close()

    def test_late_selection_and_old_link_cannot_jump_to_a_new_account(self):
        self._sign_in()
        selected = self.choose()
        target = self.page._target()
        old = self.service.connect(target.host, target.api_key)
        other = self.ns["snapid"].Account(self.account.path)
        other.sign_in("new@example.invalid", self.password)
        self.assertIsNone(self.ns["cloud_client"](self.store.effective()))
        self.assertEqual(self.page._config_message()["settings"]["cloud_printer"], {})
        self.assertIn("error", self.request("save_settings", settings={"cloud_printer": selected}))
        self.assertTrue(self.request("hello")["no_target"])
        self.assertIsNone(self.link.current())
        with mock.patch.object(self.account, "upload", side_effect=AssertionError("wrong account")) as send:
            with self.assertRaises(self.ns["PrinterError"]):
                old.upload(__file__, "old.gcode")
            send.assert_not_called()

    def test_replacing_the_active_printer_invalidates_an_already_selected_target(self):
        self._sign_in()
        self.choose()
        first = self.page._target()
        self.store.update({"cloud_printer": {"sn": "U1SN0002", "id": "2", "name": "Second",
                                             "owner": self.ns["cloud_owner"](self.account)}})
        second = self.page._target()
        self.assertNotEqual(first.api_key, second.api_key)
        with self.assertRaises(self.snap.OtherU1):
            self.service.connect(first.host, first.api_key)
        self.assertEqual(self.service.connect(second.host, second.api_key).link.sn, "U1SN0002")
        self.store.update({"snapmaker_cloud": False})
        self.page._target()
        self.assertIsNone(self.link.current())

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl for throwaway certificates")
    def test_account_reopen_refresh_mqtt_files_and_print_with_vendor_app_absent(self):
        # HTTPS responses are scripted in memory. The packaged MQTT client and mutual TLS are real on loopback.
        with tempfile.TemporaryDirectory() as folder:
            server, ca, _ = make_pair(folder, "server", "localhost")
            client, cert, key = make_pair(folder, "client", "acct")
            broker = FakeBroker(server, str(Path(folder) / "server_key.pem"), client)
            self.addCleanup(broker.close)
        self.server.on("/api/user/device/getMqttCert", (200, {"code": 200, "data": {
            "endpoint": "localhost", "port": broker.port, "cert": cert, "key": key, "clientId": "acct"}}))
        self.server.routes["/api/oauth2/token"] = [token_answer(), token_answer("local-renewed", "local-refresh")]
        self.server.on("/api/user/device/upload/create", (200, {"code": 200, "data": {"url": "https://storage.invalid/put"}}))
        self.server.on("/put", (200, b""))
        self.server.on("/api/user/device/upload/completed", (200, {"code": 200, "data": {
            "url": "https://storage.invalid/u/checked.gcode"}}))
        self.assertTrue(self.request("cloud_sign_in", email="me@example.com", code="123456")["result"]["signed_in"])
        self.choose()
        old = self.page._target()
        self.link.configure(None, None, "")
        # New account object, new settings store and a new MQTT session, using only this plugin's persisted files.
        saved = json.loads(Path(self.account.path).read_text())
        later = self.ns["snapid"].Account(self.account.path, clock=lambda: saved["expires_at"] + 1)
        module = sys.modules[self.page.__class__.__module__]
        fresh = self.ns["settings"].Store(self.store.path)
        self.assertEqual(fresh.effective()["cloud_printer"]["sn"], SN)
        revisions = iter(range(10))
        data = {"printer.info": {"hostname": "Shop"}, "printer.objects.query": {"status": {"print_stats": {"state": "idle"}}},
                "server.files.list": [{"path": "example.gcode"}], "server.files.pull": {"state": "success"},
                "server.files.get_status": {"state": "idle"}, "printer.print.start": "ok"}
        def answer(method, params):
            if method == "server.files.metadata":
                return {"result": {"size": 4, "modified": next(revisions)}}
            return {"result": data.get(method, "ok")}
        broker.printer = answer
        with mock.patch.object(module, "_cloud_account", later), mock.patch.object(module, "_store", fresh), \
                mock.patch.object(self.link, "ROOT_CA", ca), mock.patch.object(self.link, "PULL_POLL", 0.01):
            target = self.page._target()
            self.assertEqual(target.serial, old.serial)
            self.assertNotEqual(target.api_key, old.api_key)
            conn = self.service.connect(target.host, target.api_key)
            self.addCleanup(conn.link.close)
            self.assertEqual(conn.state()["state"], "connected")
            self.assertEqual(conn.query({"print_stats": None})["print_stats"]["state"], "idle")
            self.assertEqual(conn.file_list("gcodes"), [{"path": "example.gcode"}])
            part = self.directory / "test.gcode"
            part.write_bytes(b";ok\n")
            self.assertEqual(conn.upload(str(part), "test.gcode")["item"]["path"], "checked.gcode")
            conn.print_start("test.gcode")
            conn.pause()
            conn.resume()
            conn.cancel()
            self.assertEqual(broker.connects, ["acct"])
            self.assertTrue(all(topic == SN + "/request" for topic, _ in broker.requests))
            self.assertEqual([req["method"] for _, req in broker.requests[-4:]],
                             ["printer.print.start", "printer.print.pause", "printer.print.resume", "printer.print.cancel"])
            self.assertEqual(broker.requests[-4][1]["params"]["filename"], "checked.gcode")
            self.assertEqual([r["body"] for r in self.server.requests if r["method"] == "PUT"], [part.read_bytes()])
            self.assertEqual([self.server.form(i)["grant_type"] for i, r in enumerate(self.server.requests)
                              if r["path"].endswith("/token")], ["urn:ietf:params:oauth:grant-type:email", "refresh_token"])
            self.assertNotIn("local-renewed", json.dumps(self.posted))
            self.assertNotIn("local-refresh", json.dumps(self.posted))
            self.assertEqual(self.ns["cloud_reads"](self.page), [])
