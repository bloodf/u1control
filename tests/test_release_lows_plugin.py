"""Release lows (plugin): Settings' chip says "offline" the same way after a probe nobody answered; "Use" on a found
U1 with Snapmaker Cloud on puts the preset back as a saved U1's "Use" does; unload waits for all status threads
together, never 2 s each. Fakes only: no printer, no Snapmaker Cloud."""

import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

from test_network_discovery import Discovery  # noqa: E402


class ReleaseLowsTests(Discovery):
    def test_the_chip_says_offline_after_an_unanswered_probe_too(self):
        cloudlink = self.ns["cloudlink"]

        def state():
            raise cloudlink.CloudOffline(cloudlink.NOT_ANSWERING)
        client = types.SimpleNamespace(name="Shop", state=state,
                                       link=types.SimpleNamespace(presence=lambda: "offline", sn="SN1"))
        with mock.patch.object(cloudlink, "current", lambda: client):
            chip = self.ns["cloud_state"](types.SimpleNamespace(signed_in=True))
        self.assertEqual(chip, {"state": "offline", "text": "Shop is offline"})
        client.link.presence = lambda: "unknown"   # the broker unreachable: its own words
        with mock.patch.object(cloudlink, "current", lambda: client):
            chip = self.ns["cloud_state"](types.SimpleNamespace(signed_in=True))
        self.assertEqual(chip["text"], cloudlink.NOT_ANSWERING)

    def test_use_on_a_found_u1_with_cloud_on_puts_the_preset_back(self):
        self.store.update({"snapmaker_cloud": True})
        ran = []
        self.page._auto_pipeline = lambda: ran.append(threading.current_thread())
        self.send(type="discover", force=True)
        self.send(type="discover_add", ip="10.0.0.8", use=True)
        self.assertFalse(self.store.effective()["snapmaker_cloud"])
        self.assertEqual(len(ran), 1)
        self.send(type="discover_add", ip="10.0.0.7", use=True)   # Cloud off already: nothing to put back
        self.assertEqual(len(ran), 1)

    def test_unload_waits_for_all_status_threads_together(self):
        agent = self.ns["U1Agent"]()
        release = threading.Event()
        polls = [threading.Thread(target=release.wait, args=(5,), daemon=True) for _ in range(3)]
        for t in polls:
            t.start()
        agent._polls = list(polls)
        started = time.monotonic()
        agent.on_unload()
        took = time.monotonic() - started
        release.set()
        self.assertLess(took, 3.0, "one 2 s deadline, not 2 s per thread")


for name in [n for n in dir(Discovery) if n.startswith("test_")]:   # run once, in test_network_discovery
    setattr(ReleaseLowsTests, name, None)
del Discovery

if __name__ == "__main__":
    unittest.main()
