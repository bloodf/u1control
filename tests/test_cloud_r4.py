"""Review round 4, Snapmaker Cloud items: the chip finds the chosen U1 right after a sign-in (#13); a LAN U1 picked
with "Use" leaves Snapmaker Cloud (#14); another window's sign-in to the other region asks for that region's host
(#16); the agent never opens a cloud session after unload and drops OrcaSlicer's callbacks (#20); the scripts use the
account's U1 whatever the preset says (#22); an account file unreadable at start is read once it can be (#29).
Fakes only: no printer, no Snapmaker, no AWS."""

import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import snapid  # noqa: E402
import test_snapcloud  # noqa: E402
from test_snapid import ACCESS, REFRESH  # noqa: E402

CHOSEN = {"sn": "U1SN0001", "id": "42", "name": "Shop"}


class PluginR4(test_snapcloud.AccountPluginTests):
    def test_13_the_chosen_u1s_session_is_there_right_after_a_sign_in(self):
        self.store.update({"snapmaker_cloud": True, "cloud_printer": CHOSEN})
        self._sign_in()
        self.assertIsNotNone(self.ns["cloudlink"].current())

    def test_14_use_on_a_lan_u1_leaves_snapmaker_cloud(self):
        self.store.update({"snapmaker_cloud": True, "cloud_printer": CHOSEN,
                           "printers": [{"host": "http://10.0.0.7", "name": "Bench", "api_key": ""}]})
        self.page.on_message({"type": "active_printer", "value": "http://10.0.0.7"})
        cfg = self.store.effective()
        self.assertFalse(cfg["snapmaker_cloud"])
        self.assertEqual(self.page._target().host, "http://10.0.0.7")

    def test_14_add_found_with_use_leaves_snapmaker_cloud(self):
        self.store.update({"snapmaker_cloud": True, "cloud_printer": CHOSEN})
        self.ns["_scan"]["offers"]["10.0.0.9"] = {"ip": "10.0.0.9", "name": "Found"}
        self.ns["add_found"](self.store, "10.0.0.9", use=True, probe=lambda ip, key="": {"name": "Found", "serial": ""})
        self.assertFalse(self.store.effective()["snapmaker_cloud"])

    def test_16_another_windows_sign_in_to_china_asks_for_the_china_host(self):
        account = self.ns["cloud_account"]()
        self.assertFalse(account.signed_in)
        with open(account.path, "w", encoding="utf-8") as f:   # another window signed in, China mainland
            json.dump({"region": "cn", "email": "me@example.com", "access_token": ACCESS, "refresh_token": REFRESH,
                       "expires_at": 9e12}, f)
        asked = []
        with mock.patch.object(self.ns["moonraker"], "ask_host_wide", lambda origin, force=False: asked.append(origin)):
            self.page.on_message({"type": "cloud_printers", "id": 3})
            self._reply(3)
        self.assertEqual(asked, ["https://api.snapmaker.cn"])

    def test_22_the_scripts_use_the_accounts_u1_whatever_the_preset_says(self):
        self._sign_in()
        self.store.update({"snapmaker_cloud": True, "cloud_printer": CHOSEN})   # the preset still says 10.0.0.5
        client = self.ns["_selected_u1"]()
        self.assertEqual(client.link.sn, "U1SN0001")
        self.ns["cloud_account"]().sign_out()
        with self.assertRaises(ValueError) as e:
            self.ns["_selected_u1"]()
        self.assertIn("Signed out of Snapmaker", str(e.exception))
        self.store.update({"cloud_printer": {}})   # none chosen: Snapmaker Orca's read-only connection, as the tab
        self.assertIs(type(self.ns["_selected_u1"]()), self.ns["snapcloud"].Gateway)

    def test_20_no_status_thread_cloud_session_or_callback_after_unload(self):
        agent = self.ns["U1Agent"]()
        queue_fn = lambda task: task()  # noqa: E731
        agent.set_queue_on_main_fn(queue_fn)
        self.assertIs(self.ns["_queue_on_main"], queue_fn)
        agent.on_unload()
        self.assertEqual(agent._cb, {})
        agent.set_on_message_fn(lambda *a: None)
        self.assertEqual(agent._cb, {}, "nothing kept after unload")
        self.assertIsNone(self.ns["_queue_on_main"])
        before = {t.ident for t in threading.enumerate()}
        agent._start_poll(threading.Event(), None, True)
        self.assertEqual({t.ident for t in threading.enumerate() if t.name == "u1control-agent"} - before, set())
        self.store.update({"snapmaker_cloud": True, "cloud_printer": CHOSEN})
        self.assertIsNone(agent._bridge_target(None))
        conn = self.orca.printer_agent.PrinterConnectionParams(dev_id="u1", host="127.0.0.1:8766") \
            if hasattr(self, "orca") else type("P", (), {"dev_id": "u1", "host": "127.0.0.1:8766"})()
        self.assertNotEqual(agent.connect_printer(conn), self.ns["OK"])


for _name in dir(test_snapcloud.AccountPluginTests):   # only this round's tests here, not the parent's again
    if _name.startswith("test") and not _name.startswith(("test_13", "test_14", "test_16", "test_20", "test_22")):
        setattr(PluginR4, _name, None)


@unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX file modes")
class AccountReadTests(unittest.TestCase):
    def test_29_an_account_file_unreadable_at_start_is_read_once_it_can_be(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "account.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"region": "global", "email": "me@example.com", "access_token": ACCESS,
                       "refresh_token": REFRESH, "expires_at": 9e12}, f)
        os.chmod(path, 0)
        try:
            account = snapid.Account(path)
            self.assertFalse(account.signed_in)
        finally:
            os.chmod(path, 0o600)
        self.assertTrue(account.signed_in, "read again although the file itself didn't change")
        self.assertEqual(account.email, "me@example.com")

    def test_6_a_renewal_keeps_the_sign_in_a_new_sign_in_changes_it(self):
        from test_snapid import FakeServer, token_answer, PASSWORD
        server = FakeServer()
        server.on("/api/oauth2/token", token_answer())
        path = os.path.join(tempfile.mkdtemp(), "account.json")
        account = snapid.Account(path, opener=server)
        account.sign_in("me@example.com", PASSWORD)
        first = account.since
        self.assertIsNotNone(first)
        server.on("/api/oauth2/token", token_answer(access="eyJaccess.two", refresh="refresh-two"))
        account._refresh(account._data["access_token"])
        self.assertEqual(account.since, first, "a renewal is the same sign-in")
        with mock.patch.object(snapid.time, "time", lambda: first + 5):
            account.sign_in("me@example.com", PASSWORD)
        self.assertNotEqual(account.since, first)


if __name__ == "__main__":
    unittest.main()
