"""Finding U1s on the local network, as Kobra Control finds its printers (no address typed). Free of `orca`.

A U1 announces itself over mDNS as `<instance>._snapmaker._tcp.local` (SRV port 1884, its MQTT) with TXT keys
sn (serial), device_name (the name set on its screen), machine_type ("Snapmaker U1"), version and ip. One PTR
question goes to 224.0.0.251:5353 from an ephemeral port with the unicast-response bit, so each U1 answers to us
alone (RFC 6762 5.4, 6.7). A reply is untrusted: only the sender's address is used (never the TXT "ip"), it must be
a LAN IPv4 address, at most MAX_REPLIES replies of at most MAX_REPLY bytes are read, and a found printer is a U1
only once its own Moonraker says so (probe: /machine/system_info, which also gives the serial that identifies
the printer across address changes; Klipper's hostname is "lava" on every U1).
"""

import ipaddress
import socket
import struct
import time
import urllib.parse

MDNS_GROUP = "224.0.0.251"
MDNS_ADDR = (MDNS_GROUP, 5353)
SERVICE = "_snapmaker._tcp.local"
SEARCH_SECONDS = 2.0
SEND_GAP = 0.25        # s between the two copies of the question (UDP loss)
MAX_REPLIES = 64
MAX_REPLY = 9000       # bytes read of a reply; mDNS answers fit in one Ethernet jumbo frame
RECV_BUFFER = 65535
MAX_FOUND = 16
MAX_HOPS = 40          # name compression pointers followed per name


def lan_address(ip):
    """True for an IPv4 address a printer on the LAN can have (private or link-local). Never loopback: a program on
    this computer is no printer."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return (addr.is_private or addr.is_link_local) and not (addr.is_loopback or addr.is_multicast
                                                             or addr.is_unspecified)


def _labels(name):
    return b"".join(bytes([len(p)]) + p for p in (s.encode("ascii") for s in name.split(".")) if p) + b"\0"


def query_packet():
    """One PTR question for SERVICE, class IN with the unicast-response (QU) bit."""
    return struct.pack(">6H", 0, 0, 1, 0, 0, 0) + _labels(SERVICE) + struct.pack(">HH", 12, 0x8001)


def _name(data, pos):
    """(dotted name, position after it); compression pointers followed at most MAX_HOPS times. ValueError if cut."""
    labels, end, hops = [], None, 0
    while True:
        if pos >= len(data):
            raise ValueError("name runs past the packet")
        n = data[pos]
        if n == 0:
            return ".".join(labels), end if end is not None else pos + 1
        if n >= 0xC0:
            if pos + 1 >= len(data) or hops >= MAX_HOPS:
                raise ValueError("bad pointer")
            end = pos + 2 if end is None else end
            pos, hops = (n & 0x3F) << 8 | data[pos + 1], hops + 1
            continue
        labels.append(data[pos + 1:pos + 1 + n].decode("utf-8", "replace"))
        pos += 1 + n


def _txt(rdata):
    out, i = {}, 0
    while i < len(rdata):
        n = rdata[i]
        key, sep, value = rdata[i + 1:i + 1 + n].decode("utf-8", "replace").partition("=")
        if sep and key:
            out.setdefault(key.lower(), value[:80])
        i += 1 + n
    return out


def parse(data):
    """The U1 instances an mDNS reply names: [{"name", "serial", "model"}]. Records of other services are ignored;
    a packet that is cut or malformed yields what was read before the damage."""
    if len(data) < 12:
        return []
    qd, an, ns, ar = struct.unpack(">4H", data[4:12])
    found, pos = {}, 12
    try:
        for _ in range(qd):
            pos = _name(data, pos)[1] + 4
        for _ in range(an + ns + ar):
            owner, pos = _name(data, pos)
            rtype, _cls, _ttl, length = struct.unpack(">HHIH", data[pos:pos + 10])
            pos += 10
            rdata = data[pos:pos + length]
            if len(rdata) < length:
                break
            if rtype == 12 and owner.lower() == SERVICE:   # PTR: an instance of the service
                instance = _name(data, pos)[0]
                if instance.lower().endswith("." + SERVICE):
                    found.setdefault(instance.lower(), {"instance": instance})
            elif rtype in (16, 33) and owner.lower().endswith("." + SERVICE):
                entry = found.setdefault(owner.lower(), {"instance": owner})
                if rtype == 16:
                    entry["txt"] = _txt(rdata)
            pos += length
    except (ValueError, struct.error):
        pass
    out = []
    for entry in found.values():
        txt = entry.get("txt", {})
        model = txt.get("machine_type", "")
        if model and "u1" not in model.lower():
            continue   # another Snapmaker product
        instance = entry["instance"][:-len(SERVICE) - 1]
        out.append({"name": _clean(txt.get("device_name") or instance, 80), "serial": _clean(txt.get("sn", ""), 64), "model": model})
    return out


def local_addresses(addr=None):
    """The local IPv4 address the system routes the question through ([] without one). A UDP connect sends nothing;
    the standard library can't list interfaces without a host-name lookup (an OrcaSlicer prompt)."""
    probe_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe_sock.connect(addr or MDNS_ADDR)
        ip = probe_sock.getsockname()[0]
    except OSError:
        return []
    finally:
        probe_sock.close()
    return [ip] if ip and ip != "0.0.0.0" else []


def search(timeout=SEARCH_SECONDS, addr=None, interfaces=None):
    """U1s that answer the question: [{"ip", "name", "serial"}], in reply order, one per address.
    addr: where the question goes (default MDNS_ADDR; tests point it at loopback); interfaces: local addresses
    to send from (default local_addresses())."""
    addr = addr or MDNS_ADDR
    if interfaces is None:
        interfaces = local_addresses(addr) if addr[0] == MDNS_GROUP else []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        for attempt in range(2):
            for local in interfaces or [None]:
                if local:
                    try:
                        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
                    except OSError:
                        continue
                sock.sendto(query_packet(), addr)
            if attempt == 0:
                time.sleep(SEND_GAP)
        return _collect(sock, addr, timeout)
    finally:
        sock.close()


def _collect(sock, addr, timeout):
    found, replies = {}, 0
    deadline = time.monotonic() + timeout
    while replies < MAX_REPLIES and len(found) < MAX_FOUND:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        sock.settimeout(left)
        try:
            data, (ip, port) = sock.recvfrom(RECV_BUFFER)
        except (TimeoutError, socket.timeout):
            break
        except OSError:   # Windows: oversized datagram or an ICMP error of an earlier send; one useless reply
            replies += 1
            continue
        replies += 1
        if port != addr[1] or ip in found or not (lan_address(ip) or ip == addr[0]):   # or the very address asked
            continue
        for u1 in parse(data[:MAX_REPLY])[:1]:
            found[ip] = {"ip": ip, "name": u1["name"][:80], "serial": u1["serial"][:64]}
    return list(found.values())


def probe(client):
    """{"name", "serial"} of the U1 whose Moonraker `client` (moonraker.Moonraker) reaches; ValueError when the
    device there is not a Snapmaker U1. Network errors propagate (PrinterError, OSError)."""
    product = client.request("GET", "/machine/system_info")
    for key in ("system_info", "product_info"):
        product = product.get(key) if isinstance(product, dict) else None
    product = product if isinstance(product, dict) else {}
    model = str(product.get("machine_type") or "")
    if "u1" not in model.lower():
        raise ValueError("not a Snapmaker U1")
    return {"name": _clean(product.get("device_name") or "", 80), "serial": _clean(product.get("serial_number") or "", 64)}


def _split(address):
    address = str(address or "").strip().strip('"')
    try:
        return urllib.parse.urlsplit(address if "://" in address else "//" + address)
    except ValueError:
        return None


def host_name(address):
    """The host alone, lower case: "http://10.0.0.5:7125/x" -> "10.0.0.5"; "" when there is none."""
    parts = _split(address)
    try:
        return (parts.hostname or "") if parts else ""
    except ValueError:
        return ""


def with_host(address, ip):
    """The address with its host replaced by ip, scheme, port and path kept ("http://u1:7125" -> "http://ip:7125")."""
    parts = _split(address)
    try:
        port = parts.port if parts else None
    except ValueError:
        port = None
    if parts is None or not parts.hostname:
        return ip
    out = urllib.parse.urlunsplit((parts.scheme, ip + (":%d" % port if port else ""), parts.path, parts.query, parts.fragment))
    return out[2:] if out.startswith("//") else out


def _clean(text, limit):
    return "".join(c for c in str(text) if c.isprintable())[:limit]


def reconcile(printers, found, ask=None):
    """Saved printers (settings "printers": {"name", "host", "api_key", "id"?}) against found U1s ({"ip", "name",
    "serial", "confirmed"}: confirmed when its own Moonraker gave the serial). Returns (printers, offers, moves):
    printers is the new list when it changed, else None. A saved printer whose serial a confirmed U1 has at another
    address follows it there; one without a serial found at its address gets it; two saved entries that turn out to be
    the same U1 become one (the one at the U1's address, keeping the other's API key when it has none). moves:
    [(old host, new host, name)] for every saved address that now points elsewhere. offers: [{"ip", "name", "state":
    "saved" | "moved" | "new", "needs_allow"}] for the page. Only a confirmed serial ever changes the list: an mDNS
    reply alone says where a U1 might be, never moves a saved printer. ask: a list, to hold instead every change that
    takes a saved API key to a new address (a serial can be claimed by anything): {"name", "old", "ip", "serial"}
    appended for the owner to accept."""
    out, changed, offers, moves = [dict(p) for p in printers], False, [], []
    for f in found:
        ip, serial = f["ip"], f.get("serial") or ""
        here = next((p for p in out if host_name(p["host"]) == ip), None)
        same = [p for p in out if serial and p.get("id") == serial]
        mine = same[0] if same else None
        state = "saved" if here is not None and (mine is None or here in same) else "moved" if mine is not None else "new"
        keyed = [p for p in same if p["api_key"] and host_name(p["host"]) != ip] if ask is not None else []
        if f.get("confirmed") and serial:
            if here is not None and here.get("id") not in (None, serial):
                pass   # another saved U1 answered at this address before: left to the user
            elif keyed:   # its key would go to the new address: the owner's call
                ask.append({"name": keyed[0]["name"], "old": keyed[0]["host"], "ip": ip, "serial": serial})
            elif here is not None or mine is not None:
                keep = here if here is not None else mine
                if host_name(keep["host"]) != ip:
                    new = with_host(keep["host"], ip)
                    moves.append((keep["host"], new, keep["name"]))
                    keep["host"] = new
                for p in [p for p in same if p is not keep]:   # the same U1 saved twice
                    keep["api_key"] = keep["api_key"] or p["api_key"]
                    moves.append((p["host"], keep["host"], keep["name"]))
                    out.remove(p)
                changed = changed or bool(same and (len(same) > 1 or keep is not here)) or keep.get("id") != serial
                keep["id"], state = serial, "saved"
        offers.append({"ip": ip, "name": f.get("name") or (mine or here or {}).get("name", ""), "state": state,
                       "needs_allow": not f.get("confirmed") and not f.get("needs_key"),
                       **({"needs_key": True} if f.get("needs_key") else {})})
    return (out if changed else None), offers, moves
