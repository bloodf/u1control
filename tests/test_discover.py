"""Finding U1s on the network (discover.py): the mDNS question, replies built in the RFC 6762/1035 format (made-up
serials and names, never captured traffic), the loopback search, the Moonraker probe and how found printers
follow saved ones across address changes. No real printer, no multicast.
Run: python3 -m unittest tests/test_discover.py -v"""

import os
import socket
import struct
import sys
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import discover  # noqa: E402

SVC = "_snapmaker._tcp.local"


def labels(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"


def rr(owner, rtype, rdata, cls=0x8001, ttl=120):
    return (owner if isinstance(owner, bytes) else labels(owner)) + struct.pack(">HHIH", rtype, cls, ttl, len(rdata)) + rdata


def txt(**keys):
    items = [("%s=%s" % kv).encode() for kv in keys.items()]
    return b"".join(bytes([len(i)]) + i for i in items)


def reply(instance="U1-2", sn="TESTSN0000000000001A", device="Workshop", model="Snapmaker U1", ip="10.9.9.9",
          compress=True, question=True):
    """A U1's answer as the Paxx firmware lays it out: the question echoed, PTR answer, SRV/TXT/A additionals,
    instance names compressed against the question's service name."""
    q = labels(SVC) + struct.pack(">HH", 12, 1) if question else b""
    svc_ptr = b"\xc0\x0c" if compress and question else labels(SVC)
    inst = bytes([len(instance)]) + instance.encode() + svc_ptr
    host = labels("U1-%s.local" % sn)
    keys = {"version": "2.0.0", "machine_type": model, "device_name": device, "sn": sn, "ip": ip}
    body = (rr(svc_ptr, 12, inst, cls=1, ttl=4500) + rr(inst, 33, struct.pack(">HHH", 0, 0, 1884) + host)
            + rr(inst, 16, txt(**{k: v for k, v in keys.items() if v is not None})) + rr(host, 1, socket.inet_aton("10.9.9.9")))
    return struct.pack(">6H", 0, 0x8400, 1 if question else 0, 1, 0, 3) + q + body


class Packet(unittest.TestCase):
    def test_question_asks_ptr_with_unicast_response(self):
        p = discover.query_packet()
        self.assertEqual(struct.unpack(">6H", p[:12]), (0, 0, 1, 0, 0, 0))
        self.assertEqual(p[12:-4], labels(SVC))
        self.assertEqual(struct.unpack(">HH", p[-4:]), (12, 0x8001))

    def test_reply_gives_name_serial_model(self):
        self.assertEqual(discover.parse(reply()), [{"name": "Workshop", "serial": "TESTSN0000000000001A", "model": "Snapmaker U1"}])

    def test_without_compression_and_without_question(self):
        self.assertEqual(discover.parse(reply(compress=False, question=False))[0]["serial"], "TESTSN0000000000001A")

    def test_without_device_name_the_instance_name(self):
        self.assertEqual(discover.parse(reply(device=None))[0]["name"], "U1-2")

    def test_other_snapmaker_skipped(self):
        self.assertEqual(discover.parse(reply(model="Snapmaker J1")), [])

    def test_other_services_ignored(self):
        other = struct.pack(">6H", 0, 0x8400, 0, 1, 0, 0) + rr("_http._tcp.local", 12, labels("Box._http._tcp.local"))
        self.assertEqual(discover.parse(other), [])

    def test_damaged_packets_never_raise(self):
        good = reply()
        for cut in range(len(good)):
            discover.parse(good[:cut])
        loop = struct.pack(">6H", 0, 0x8400, 1, 0, 0, 0) + b"\xc0\x0c"   # a pointer to itself
        self.assertEqual(discover.parse(loop), [])
        self.assertEqual(discover.parse(b"\xff" * 40), [])

    def test_lan_addresses_only(self):
        for ip in ("10.0.0.5", "192.168.1.2", "172.16.0.9", "169.254.1.1"):
            self.assertTrue(discover.lan_address(ip), ip)
        for ip in ("8.8.8.8", "224.0.0.251", "0.0.0.0", "127.0.0.1", "nope", ""):   # loopback: NEON H2
            self.assertFalse(discover.lan_address(ip), ip)


class Search(unittest.TestCase):
    """The search against a fake responder on loopback: the sender's address is used, never the TXT ip."""

    def responder(self, answers):
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        srv.bind(("127.0.0.1", 0))
        srv.settimeout(3)
        self.addCleanup(srv.close)
        asked = []

        def run():
            try:
                data, who = srv.recvfrom(2048)
                asked.append(data)
                for a in answers:
                    srv.sendto(a, who)
            except OSError:
                pass
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.addCleanup(t.join, 3)
        return srv.getsockname(), asked

    def test_found_at_sender_address(self):
        addr, asked = self.responder([reply(ip="10.1.2.3"), reply(), b"junk"])
        found = discover.search(timeout=0.8, addr=addr, interfaces=[])
        self.assertEqual(found, [{"ip": "127.0.0.1", "name": "Workshop", "serial": "TESTSN0000000000001A"}])
        self.assertEqual(asked[0], discover.query_packet())

    def test_nothing_answers(self):
        addr, _ = self.responder([])
        self.assertEqual(discover.search(timeout=0.4, addr=addr, interfaces=[]), [])


class Client:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.paths = result, error, []

    def request(self, method, path, **kw):
        self.paths.append((method, path))
        if self.error:
            raise self.error
        return self.result


def system_info(model="Snapmaker U1", sn="TESTSN0000000000001A", name="Workshop"):
    return {"system_info": {"product_info": {"machine_type": model, "serial_number": sn, "device_name": name}}}


class Probe(unittest.TestCase):
    def test_u1_gives_name_and_serial(self):
        c = Client(system_info())
        self.assertEqual(discover.probe(c), {"name": "Workshop", "serial": "TESTSN0000000000001A"})
        self.assertEqual(c.paths, [("GET", "/machine/system_info")])

    def test_other_printer_refused(self):
        for result in (system_info(model="Voron"), {}, None, {"system_info": "x"}):
            with self.assertRaises(ValueError):
                discover.probe(Client(result))

    def test_network_error_propagates(self):
        with self.assertRaises(OSError):
            discover.probe(Client(error=OSError("down")))


def saved(name, host, sid=None):
    p = {"name": name, "host": host, "api_key": ""}
    return {**p, "id": sid} if sid else p


class Reconcile(unittest.TestCase):
    def test_address_change_follows_the_serial(self):
        printers = [saved("Left", "10.0.0.5", "SNA"), saved("Right", "http://10.0.0.6:7125", "SNB")]
        new, offers, moves = discover.reconcile(printers, [{"ip": "10.0.0.9", "name": "Left", "serial": "SNA", "confirmed": True},
                                                    {"ip": "10.0.0.7", "name": "Right", "serial": "SNB", "confirmed": True}])
        self.assertEqual([p["host"] for p in new], ["10.0.0.9", "http://10.0.0.7:7125"])
        self.assertEqual([o["state"] for o in offers], ["saved", "saved"])
        self.assertEqual(printers[0]["host"], "10.0.0.5")   # the input is not changed

    def test_unconfirmed_serial_never_moves(self):
        new, offers, moves = discover.reconcile([saved("Left", "10.0.0.5", "SNA")],
                                         [{"ip": "10.0.0.9", "name": "Left", "serial": "SNA", "confirmed": False}])
        self.assertIsNone(new)
        self.assertEqual(offers, [{"ip": "10.0.0.9", "name": "Left", "state": "moved", "needs_allow": True}])

    def test_serial_attached_to_printer_at_its_address(self):
        new, offers, moves = discover.reconcile([saved("Left", "10.0.0.5")], [{"ip": "10.0.0.5", "name": "L", "serial": "SNA", "confirmed": True}])
        self.assertEqual(new[0]["id"], "SNA")
        self.assertEqual(offers[0]["state"], "saved")

    def test_new_printer_offered(self):
        new, offers, moves = discover.reconcile([], [{"ip": "10.0.0.5", "name": "Workshop", "serial": "SNA", "confirmed": True}])
        self.assertIsNone(new)
        self.assertEqual(offers, [{"ip": "10.0.0.5", "name": "Workshop", "state": "new", "needs_allow": False}])

    def test_moves_reported(self):
        _, _, moves = discover.reconcile([saved("Left", "http://10.0.0.5:7125", "SNA")],
                                         [{"ip": "10.0.0.9", "name": "Left", "serial": "SNA", "confirmed": True}])
        self.assertEqual(moves, [("http://10.0.0.5:7125", "http://10.0.0.9:7125", "Left")])

    def test_same_u1_saved_twice_becomes_one(self):
        printers = [saved("Old", "10.0.0.5", "SNA"), {**saved("Typed", "10.0.0.9"), "api_key": ""},
                    {**saved("Older", "10.0.0.4", "SNA"), "api_key": "k"}]
        new, offers, moves = discover.reconcile(printers, [{"ip": "10.0.0.9", "name": "Left", "serial": "SNA", "confirmed": True}])
        self.assertEqual(new, [{"name": "Typed", "host": "10.0.0.9", "api_key": "k", "id": "SNA"}])
        self.assertEqual(sorted(moves), [("10.0.0.4", "10.0.0.9", "Typed"), ("10.0.0.5", "10.0.0.9", "Typed")])
        self.assertEqual(offers[0]["state"], "saved")

    def test_same_serial_twice_elsewhere_follows_and_merges(self):
        printers = [saved("A", "10.0.0.5", "SNA"), saved("B", "10.0.0.6", "SNA")]
        new, _, moves = discover.reconcile(printers, [{"ip": "10.0.0.9", "name": "A", "serial": "SNA", "confirmed": True}])
        self.assertEqual([p["host"] for p in new], ["10.0.0.9"])
        self.assertEqual(moves, [("10.0.0.5", "10.0.0.9", "A"), ("10.0.0.6", "10.0.0.9", "A")])

    def test_no_move_onto_another_saved_printer(self):
        printers = [saved("Left", "10.0.0.5", "SNA"), saved("Old", "10.0.0.9", "SNB")]
        new, offers, moves = discover.reconcile(printers, [{"ip": "10.0.0.9", "name": "Left", "serial": "SNA", "confirmed": True}])
        self.assertIsNone(new)
        self.assertEqual(offers[0]["state"], "moved")


class SavedSerial(unittest.TestCase):
    def test_kept_through_save_and_edit(self):
        import settings
        stored = settings.clean_printers([saved("Left", "10.0.0.5", "SNA"), {**saved("Bad", "10.0.0.6"), "id": "x y"}])
        self.assertEqual(stored[0]["id"], "SNA")
        self.assertNotIn("id", stored[1])
        self.assertEqual(settings.edit_printer(stored, "10.0.0.5", "Shed", "10.0.0.5")[0]["id"], "SNA")   # renamed: same U1
        edited = settings.edit_printer(stored, "10.0.0.5", "Left", "10.0.0.8")   # another address may be another U1
        self.assertEqual(edited[0], {"name": "Left", "host": "10.0.0.8", "api_key": ""})


class Addresses(unittest.TestCase):
    def test_host_name_and_with_host(self):
        for address, name in (("10.0.0.5", "10.0.0.5"), ("http://U1.local:7125/x", "u1.local"), ("[fe80::1]:80", "fe80::1"), ("", "")):
            self.assertEqual(discover.host_name(address), name, address)
        for address, moved in (("10.0.0.5", "10.0.0.9"), ("http://10.0.0.5:7125", "http://10.0.0.9:7125"),
                               ("https://p.example/u1", "https://10.0.0.9/u1"), ("http://U1.local", "http://10.0.0.9")):
            self.assertEqual(discover.with_host(address, "10.0.0.9"), moved, address)

    def test_names_from_the_network_are_printable(self):
        self.assertEqual(discover.parse(reply(device="Bad\nname\x07"))[0]["name"], "Badname")


if __name__ == "__main__":
    unittest.main()
