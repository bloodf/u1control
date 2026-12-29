"""Test doubles: a fake `orca` module and a fake U1 (Moonraker + Spoolman) HTTP server."""

import json
import sys
import tempfile
import threading
import types
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


# ---------------------------------------------------------------------- no network beyond loopback

# Every test is mock-only (docs/release.md): a name lookup or connection to anything but this machine is refused
# (the code under test sees an offline network) and fails the test that was running.
LOOPBACK = {None, "", b"", "localhost", b"localhost", "127.0.0.1", b"127.0.0.1", "::1", b"::1"}
_blocked = []


class NetworkBlocked(ConnectionRefusedError):
    pass


def _network_guard(event, args):
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
        host = args[0]
    elif event == "socket.connect" and isinstance(args[1], tuple):   # AF_UNIX addresses are paths
        host = args[1][0]
    else:
        return
    if host not in LOOPBACK:
        _blocked.append(host)
        raise NetworkBlocked("tests use no network beyond loopback: %r" % (host,))


def _stop_test(self, test, _stop=unittest.TestResult.stopTest):
    if _blocked:   # also from the test's background threads, which swallow the error
        hosts = sorted({repr(h) for h in _blocked})
        _blocked.clear()
        self.addFailure(test, (AssertionError, AssertionError("network access beyond loopback: " + ", ".join(hosts)), None))
    _stop(self, test)


sys.addaudithook(_network_guard)
unittest.TestResult.stopTest = _stop_test


# ---------------------------------------------------------------------- printer

def task_config():
    return {
        "filament_vendor": ["Snapmaker", "Generic", "NONE", "Generic"],
        "filament_type": ["PLA", "PETG", "NONE", "PLA"],
        "filament_sub_type": ["Basic", "Basic", "NONE", "Matte"],
        "filament_color_rgba": ["FF0000FF", "FFFFFFFF", "FFFFFFFF", "000000FF"],
        "filament_color_multi": [{"nums": 1, "alpha": 255, "colors": ["FF0000"], "mode": 0}] * 4,
        "filament_official": [True, False, False, False],
        "filament_exist": [True, True, False, True],
        "auto_bed_leveling": False, "flow_calibrate": True, "time_lapse_camera": False,
        "auto_replenish_filament": True, "end_unload_filament": [False, False, False, False],
    }


def prepared_job(agent, folder, text, target, status, *, bridged=True, mapping=None, prefs=None):
    """Write the same single-use handoff as the pipeline for this synthetic job."""
    lines = text.split("\n") + [agent.SETUP_DONE, agent.setup_sent_line(mapping or {}, prefs or {}, False)]
    lines += agent.bind_setup(folder, lines, "\n", target, agent.u1.summarize(status), bridged)
    return "\n".join(lines)


def apply_print_script(task, script):
    """Model the next print's map and preferences as reported back by the U1."""
    for line in script.splitlines():
        words = line.split()
        if not words or words[0] not in ("SET_PRINT_EXTRUDER_MAP", "SET_PRINT_PREFERENCES", "SET_PRINT_USED_EXTRUDERS"):
            continue
        params = dict(w.split("=", 1) for w in words[1:] if "=" in w)
        if words[0] == "SET_PRINT_USED_EXTRUDERS":
            task["extruders_used"] = [str(t) in params["EXTRUDERS"].split(",") for t in range(4)]
            continue
        if words[0] == "SET_PRINT_EXTRUDER_MAP":
            table = task.setdefault("extruder_map_table", [0, 1, 2, 3] + [0] * 28)
            table[int(params["CONFIG_EXTRUDER"])] = int(params["MAP_EXTRUDER"])
            continue
        for key, value in params.items():
            if key == "END_UNLOAD_FILAMENT":
                task["end_unload_filament"] = json.loads(value)
            elif key == "FLOW_CALIBRATE_EXTRUDERS":
                task["flow_calib_extruders"] = [str(t) in value.split(",") for t in range(4)]
            elif key == "FILAMENT_ENTANGLE_SEN":
                task["filament_entangle_sen"] = value
            else:
                task["auto_bed_leveling" if key == "BED_LEVEL" else key.lower()] = value == "1"


def ext_settings():
    """GET /firmware-config/api/settings as firmware-config.py answers it (release v2.0.0-paxx12-24,
    handle_get_settings), with items from its functions/*.yaml: groups -> items -> options by value."""
    return {
        "web": {"label": "Web", "items": [
            {"id": "remote-screen", "label": "Remote Screen", "description": "Stream the printer touchscreen to the browser.",
             "help_url": None, "current": "false", "hidden": False,
             "options": {"true": {"label": "Enabled"}, "false": {"label": "Disabled"}}}]},
        "remote_access": {"label": "Remote Access", "items": [
            {"id": "ssh", "label": "SSH Access", "description": "Enable remote shell access to the printer over SSH.",
             "help_url": None, "current": "false", "hidden": False,
             "options": {"true": {"label": "Enabled"}, "false": {"label": "Disabled"}}}]},
        "snapmaker_components": {"label": "Snapmaker Components", "items": [
            {"id": "spoolman", "label": "Spoolman Integration",
             "description": "Track filament usage and metadata with Spoolman spool management.",
             "help_url": "http://snapmakeru1-extended-firmware.pages.dev/spoolman", "current": "disabled", "hidden": False,
             "options": {
                 "enabled": {"label": "Enabled", "confirm": "Enable Spoolman integration? Enter the Spoolman server URL below.",
                             "inputs": [{"name": "SPOOLMAN_URL", "label": "Spoolman URL",
                                         "placeholder": "http://192.168.1.100:7912", "regex": "^https?://.+"}]},
                 "disabled": {"label": "Disabled"},
                 "legacy": {"label": "Legacy", "hidden": True}}},
            {"id": "debug-only", "label": "Debug only", "description": None, "help_url": None, "current": "a",
             "hidden": True, "options": {"a": {"label": "A"}}}]},
    }


def fake_tag_info(tags):
    return [tags.get(t, {"VENDOR": "NONE", "MAIN_TYPE": "NONE"}) for t in range(4)]


class FakePrinter:
    def __init__(self, version="2.0.0.205", state="standby", extended=False, spoolman=False):
        self.version, self.state, self.extended, self.spoolman = version, state, extended, spoolman
        self.scripts, self.deleted, self.started = [], [], []
        self.uploads, self.order, self.last_body = {}, [], b""
        self.hold = None   # threading.Event: an M109 script waits for it (a G-code line that takes long)   # /server/files/upload: name -> bytes; request order
        self.files = {}   # "camera/t.mp4" -> bytes served under /server/files/
        self.task = task_config()
        # GET /printer/gcode/help: a U1's own command names (u1-klipper); tests drop some to mimic older firmware
        self.commands = {c: "" for c in ("SET_PRINT_PREFERENCES", "DEFECT_DETECTION_CONFIG", "SET_PURIFIER",
                                         "SET_PURIFIER_MODE", "PAUSE", "RESUME")}
        self.tags = {}   # head -> filament_detect info dict
        self.spools = [
            {"id": 7, "location": "", "remaining_weight": 800,
             "filament": {"name": "Matte Black", "material": "PLA", "color_hex": "111111", "vendor": {"name": "Generic"}}},
            {"id": 9, "location": "", "remaining_weight": 500,
             "filament": {"name": "Fire Red", "material": "PLA", "color_hex": "EE1111", "vendor": {"name": "Snapmaker"}}},
            {"id": 11, "location": "", "remaining_weight": 900,
             "filament": {"name": "White", "material": "PETG", "color_hex": "FAFAFA", "vendor": {"name": "Generic"}}},
        ]
        self.patches, self.uses = [], []
        self.screen = None   # PNG bytes served at /screen/snapshot (Extended Firmware remote screen)
        self.camera = None   # JPEG bytes served at /webcam/snapshot.jpg (Extended Firmware camera)
        self.taps = []
        self.fail_touch = None   # touch action (e.g. "move") answered with a 500
        self.made, self.moved = [], []
        self.ext_error = None   # HTTP status the Firmware Config API answers with instead (e.g. 503 while it starts)
        self.ext_probes = 0     # GET /firmware-config/api/status requests
        self.listing = None     # {"dirs": [...], "files": [...]} served by /server/files/directory instead of the default
        # File roots as on a U1 (seen 2026-11-16): `timelapse` and `camera` are one folder, `camera` read only.
        self.roots = [{"name": "gcodes", "path": "/oem/printer_data/gcodes", "permissions": "rw"},
                      {"name": "timelapse", "path": "/oem/printer_data/camera", "permissions": "rw"},
                      {"name": "camera", "path": "/oem/printer_data/camera", "permissions": "r"}]
        self.file_list = None   # served by /server/files/list instead of the files under that root
        self.undeletable = set()   # "timelapse/x.jpg": DELETE answers 500
        self.webcams = []   # served by /server/webcams/list
        self.thumbnails = []   # every file's metadata thumbnails
        self.estimated_time = None   # every file's metadata estimated_time (the slicer's estimate, s)
        self.extra = {}   # more status objects (multiACE's "ace", extruder fields, configfile), merged into status()
        self.fields = []   # Spoolman spool extra fields (GET /api/v1/field/spool)
        # ("GET" | "POST", path) -> (status, body[, content type]) or a function (query, json body) giving one; served
        # before every other route (the bloodf firmware's endpoints in test_wave7). Each hit: (method, path, body).
        self.routes, self.hits = {}, []
        self.requests = []   # every request: (method, path with its query), routed or not
        handler = self._handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def host(self):
        return "127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @staticmethod
    def parse_upload(content_type, body):
        """(filename, file bytes) of a Moonraker multipart upload."""
        boundary = content_type.split("boundary=", 1)[1].encode()
        for part in body.split(b"--" + boundary):
            head, _, data = part.partition(b"\r\n\r\n")
            if b'name="file"' in head:
                name = head.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
                return name, data[:-2] if data.endswith(b"\r\n") else data
        return None, b""

    def status(self):
        return {"print_stats": {"state": self.state, "filename": "a.gcode", "print_duration": 60,
                                "total_duration": 70, "info": {"current_layer": 3, "total_layer": 10}},
                "webhooks": {"state": "ready"}, "print_task_config": self.task,
                "toolhead": {"extruder": "extruder1"}, "heater_bed": {"temperature": 60.0, "target": 60},
                "extruder": {"temperature": 210.0, "target": 210}, "led cavity_led": {"color_data": [[0, 0, 0, 1]]},
                "purifier": {"power_detected": True}, "display_status": {"progress": 0.3},
                "filament_detect": {"info": fake_tag_info(self.tags)},
                "filament_feed left": {"extruder0": {"channel_state": "load_finish", "filament_detected": True}},
                **self.extra}

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                fake.last_body = raw
                try:
                    return json.loads(raw or b"{}")
                except ValueError:
                    return {}

            def _route(self, method, u, q, body=None):
                route = fake.routes.get((method, u.path))
                if route is None:
                    return False
                fake.hits.append((method, u.path, body))
                answer = route(q, body) if callable(route) else route
                self._send(*answer)
                return True

            def do_GET(self):
                fake.requests.append(("GET", self.path))
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                if self._route("GET", u, q):
                    return
                if u.path == "/printer/info":
                    return self._send(200, {"result": {"software_version": fake.version, "state": "ready", "hostname": "u1"}})
                if u.path == "/printer/gcode/help":
                    return self._send(200, {"result": dict(fake.commands)})
                if u.path == "/printer/objects/query":
                    return self._send(200, {"result": {"status": fake.status()}})
                if u.path == "/server/webcams/list":
                    return self._send(200, {"result": {"webcams": fake.webcams}})
                if u.path == "/server/files/directory" and fake.listing is not None:
                    return self._send(200, {"result": {**fake.listing, "disk_usage": {"free": 100}}})
                if u.path == "/server/files/directory":
                    top = q.get("path") == "gcodes"   # a.gcode and b.gcode live at the top; sub is empty
                    dirs = [{"dirname": "sub"}, {"dirname": ".thumbs"}] if top else []
                    return self._send(200, {"result": {"dirs": dirs,
                                                       "files": [{"filename": "a.gcode", "size": 10, "modified": 2},
                                                                 {"filename": "b.gcode", "size": 20, "modified": 5}] if top else [],
                                                       "disk_usage": {"free": 100}}})
                if u.path == "/server/files/roots":
                    return self._send(200, {"result": fake.roots})
                if u.path == "/server/files/list":
                    root = q.get("root", "gcodes") + "/"
                    if fake.file_list is not None:
                        return self._send(200, {"result": fake.file_list})
                    if not any(r["name"] + "/" == root for r in fake.roots):   # as Moonraker for an unknown root
                        return self._send(400, {"error": {"message": "Failed to build file list, invalid path: %s: None" % root[:-1]}})
                    names = sorted(n for n in fake.files if n.startswith(root))
                    return self._send(200, {"result": [{"path": n[len(root):], "size": len(fake.files[n]), "modified": 1000.0 + i,
                                                        "permissions": "rw"} for i, n in enumerate(names)]})
                if u.path == "/server/files/metadata":
                    return self._send(200, {"result": {"filename": q.get("filename"), "filament_weights": [3.5, 0, 0, 1.5],
                                                       "thumbnails": fake.thumbnails, "estimated_time": fake.estimated_time}})
                if u.path == "/server/spoolman/status":
                    return self._send(200, {"result": {"spoolman_connected": fake.spoolman, "spool_id": None}})
                if u.path == "/firmware-config/api/status":
                    fake.ext_probes += 1
                    if fake.ext_error:
                        return self._send(fake.ext_error, {"error": {"message": "unavailable"}})
                    if fake.extended:
                        return self._send(200, {"Version": fake.version, "Profile": "extended"})
                    return self._send(200, b"<html>fluidd</html>", "text/html")
                if u.path == "/webcam/snapshot.jpg" and fake.camera:
                    return self._send(200, fake.camera, "image/jpeg")
                if u.path == "/screen/snapshot" and fake.screen:
                    return self._send(200, fake.screen, "image/png")
                if u.path == "/firmware-config/api/settings":
                    return self._send(200, ext_settings())
                rel = urllib.parse.unquote(u.path[len("/server/files/"):])
                if u.path.startswith("/server/files/") and rel in fake.files:
                    return self._send(200, fake.files[rel], "application/octet-stream")
                if u.path == "/api/v1/health":
                    return self._send(200, {"status": "healthy"})
                if u.path == "/api/v1/spool":
                    return self._send(200, fake.spools)
                if u.path == "/api/v1/field/spool":
                    return self._send(200, fake.fields)
                if u.path.startswith("/api/v1/spool/"):
                    sid = int(u.path.rsplit("/", 1)[-1])
                    return self._send(200, next(s for s in fake.spools if s["id"] == sid))
                return self._send(404, {"error": {"message": "not found"}})

            def do_POST(self):
                fake.requests.append(("POST", self.path))
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                body = self._body()
                if self._route("POST", u, q, body):
                    return
                if u.path == "/printer/gcode/script":
                    if fake.hold is not None and body.get("script", "").startswith("M109"):
                        fake.hold.wait(10)   # a long G-code line (heating) the test releases
                    if fake.state == "printing" and "SET_PRINT_EXTRUDER_MAP" in body.get("script", ""):
                        return self._send(400, {"error": {"message": "printing"}})
                    fake.scripts.append(body.get("script"))
                    apply_print_script(fake.task, body.get("script") or "")
                    fake.order.append(("gcode", body.get("script")))
                    return self._send(200, {"result": "ok"})
                if u.path == "/server/files/upload":
                    if len(fake.last_body) != int(self.headers.get("Content-Length") or 0):
                        return self._send(400, {"error": {"message": "upload cut off"}})   # as Moonraker: no file
                    name, data = fake.parse_upload(self.headers.get("Content-Type", ""), fake.last_body)
                    fake.uploads[name] = data
                    fake.order.append(("upload", name))
                    return self._send(201, {"result": {"item": {"path": name, "root": "gcodes"}, "action": "create_file"}})
                if u.path in ("/printer/print/pause", "/printer/print/resume", "/printer/print/cancel"):
                    fake.order.append((u.path.rsplit("/", 1)[1], None))
                    return self._send(200, {"result": "ok"})
                if u.path == "/printer/print/start":
                    fake.started.append(body.get("filename"))
                    fake.order.append(("start", body.get("filename")))
                    return self._send(200, {"result": "ok"})
                if u.path == "/server/files/directory":
                    fake.made.append(body.get("path"))
                    return self._send(200, {"result": {"action": "create_dir"}})
                if u.path == "/server/files/move":
                    fake.moved.append((body.get("source"), body.get("dest")))
                    return self._send(200, {"result": {"action": "move_file"}})
                if u.path.startswith("/api/v1/field/spool/"):
                    fake.fields.append({"key": u.path.rsplit("/", 1)[-1], **body})
                    return self._send(200, fake.fields)
                if u.path == "/screen/touch":
                    fake.taps.append(q)
                    if q.get("a") == fake.fail_touch:
                        return self._send(500, {"error": {"message": "touch failed"}})
                    return self._send(200, {"status": "ok"})
                if u.path.startswith("/firmware-config/api/settings/"):
                    return self._send(200, b"running...\nSUCCESS: Setting updated successfully\n", "text/plain")
                return self._send(404, {"error": {"message": "not found"}})

            def do_PATCH(self):
                sid = int(self.path.rsplit("/", 1)[-1])
                body = self._body()
                fake.patches.append((sid, body))
                for s in fake.spools:
                    if s["id"] == sid:
                        s.update(body)
                return self._send(200, {})

            def do_PUT(self):
                fake.uses.append((int(self.path.split("/")[-2]), self._body()))
                return self._send(200, {})

            def do_DELETE(self):
                path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
                rel = path[len("/server/files/"):]
                if any(r["permissions"] == "r" and rel.startswith(r["name"] + "/") for r in fake.roots):
                    return self._send(405, {"error": {"message": "Path not available for DELETE: " + rel}})   # as Moonraker
                if rel in fake.undeletable:
                    return self._send(500, {"error": {"message": "delete failed"}})
                fake.deleted.append(path)
                fake.files.pop(rel, None)
                return self._send(200, {"result": {}})

        return Handler


# ---------------------------------------------------------------------- orca

# orca.printer_agent, modelled on OrcaSlicer v2.5.0 PrinterAgentPluginCapability.cpp (from kobracontrol tests/fake_orca.py)
class _Fields:
    _defaults = {}

    def __init__(self, **kw):
        for key, value in {**self._defaults, **kw}.items():
            setattr(self, key, value)


class AgentInfo(_Fields):
    def __init__(self, id="", name="", version="", description=""):
        self.id, self.name, self.version, self.description = id, name, version, description


class PrinterConnectionParams(_Fields):
    _defaults = {"dev_id": "", "host": "", "port": "", "username": "", "password": "", "use_ssl": False, "ca_file": ""}


class PrintParams(_Fields):
    _defaults = {"dev_id": "", "task_name": "", "project_name": "", "preset_name": "", "filename": "",
                 "config_filename": "", "plate_index": 1, "dst_file": "", "dev_ip": "", "dev_name": "",
                 "ams_mapping": "", "ams_mapping2": "", "ams_mapping_info": "", "connection_type": "lan",
                 "password": "", "username": "", "task_bed_leveling": False, "task_flow_cali": False,
                 "task_vibration_cali": False, "task_layer_inspect": False, "task_record_timelapse": False,
                 "task_use_ams": True, "task_bed_type": "", "auto_bed_leveling": 0}


class DetectResult(_Fields):
    _defaults = {k: "" for k in ("result_msg", "command", "dev_id", "model_id", "dev_name", "version", "bind_state",
                                 "connect_type")}


class _Enum:
    def __init__(self, name, *members):
        self._name = name
        for i, m in enumerate(members):
            setattr(self, m, "%s.%s" % (name, m))


def printer_agent_module():
    class PrinterAgentBase:
        def __init__(self):
            pass

        def get_type(self):
            return "printer-connection"

    return types.SimpleNamespace(
        PrinterAgentBase=PrinterAgentBase, AgentInfo=AgentInfo, PrinterConnectionParams=PrinterConnectionParams,
        PrintParams=PrintParams, DetectResult=DetectResult,
        FilamentSyncMode=_Enum("FilamentSyncMode", "None_", "Subscription", "Pull"),
        CameraStreamMode=_Enum("CameraStreamMode", "None_", "HTTP", "HTTPS", "HTTP_SNAPSHOT", "RTSP"))



class FakeWindow:
    def __init__(self, on_message, on_submit, answer):
        self.on_message, self.on_submit, self.answer, self.open, self.posted = on_message, on_submit, answer, True, []
        on_message({"ready": True})
        if on_submit is not None:   # the print setup window answers; the setup guide (wizard.py) has no submit
            on_submit(answer)

    def is_open(self):
        return self.open

    def close(self):
        self.open = False

    def post(self, data):
        self.posted.append(data)


def install_orca(answer=None, preset=None, filament_names=(), filament_meta=None, bundle_ids=(), storage=None):
    """Register a fake `orca` module. answer: what the print setup pop-up submits."""
    orca = types.ModuleType("orca")
    orca.windows, orca.guides = [], []

    class Base:
        _stored = None

        def get_config(self):
            return json.dumps(self._stored if self._stored is not None else self.get_default_config())

        def save_config(self, text):
            self._stored = json.loads(text)
            return True

        def get_default_config(self):
            return {}

        def post_message(self, data):
            self.posted = getattr(self, "posted", []) + [data]

    class Result:
        def __init__(self, status, message=""):
            self.status, self.message = status, message

    orca.ExecutionResult = types.SimpleNamespace(
        success=lambda message="", data="": Result("success", message),
        skipped=lambda message="": Result("skipped", message),
        failure=lambda status, message, data="": Result("failure", message))
    orca.PluginResult = types.SimpleNamespace(FatalError="fatal", RecoverableError="recoverable")
    orca.LifecycleEvent = types.SimpleNamespace(DeviceSelected=1, PresetSelected=2, ProjectOpened=3)
    orca.slicing = types.SimpleNamespace(SlicingPipelineCapabilityBase=Base,
                                         Step=types.SimpleNamespace(psGCodePostProcess="post", psSkirtBrim="brim"))
    orca.pages = types.SimpleNamespace(PagesPluginCapabilityBase=Base)
    orca.script = types.SimpleNamespace(ScriptPluginCapabilityBase=Base)
    orca.base = object
    orca.registered = []
    orca.plugin = lambda cls: cls
    orca.register_capability = orca.registered.append
    orca.printer_agent = printer_agent_module()
    orca.permission_requests = []
    orca.request_permissions = lambda **kw: orca.permission_requests.append(kw)

    def create_window(html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=None):
        w = FakeWindow(on_message, on_submit, answer if answer is not None else {"map": {}, "prefs": {}, "purifier": "auto"})
        w.html, w.title = html, title
        # The setup guide (no on_submit) goes to orca.guides: its after-install thread may open one in any test that
        # registers the plugin on a fresh storage folder, and print setup tests count orca.windows.
        (orca.windows if on_submit is not None else orca.guides).append(w)
        return w

    preset = preset or {}
    filament_meta = filament_meta or {}
    names = list(filament_names)

    class FPreset:
        def __init__(self, name):
            self.name = name
            meta = filament_meta.get(name, {})
            self.bundle_id = meta.get("bundle_id", "")
            self.file = meta.get("file", "")
            self.is_compatible = meta.get("is_compatible", True)
            self._user = meta.get("is_user", False)

        def is_user(self):
            return self._user

        def config_value(self, key):
            return filament_meta.get(self.name, {}).get(key)

    class Preset:
        name = preset.get("name", "Snapmaker U1 (0.4 nozzle)")
        file = ""

        def config_value(self, key):
            return preset.get(key)

    bundle = types.SimpleNamespace(current_printer_preset=lambda: Preset(),
                                   current_process_preset=lambda: Preset(),
                                   full_config_value=lambda k: preset.get(k),
                                   filaments=types.SimpleNamespace(preset_names=lambda: list(filament_names),
                                                                   size=lambda: len(names), preset=lambda i: FPreset(names[i])))
    orca.filament_calls = []
    orca.process_calls, orca.notifications = [], []

    class Tx:
        def __init__(self, slot, name):
            self.slot, self.name, self.values = slot, name, {}

        def set(self, key, value):
            self.values[key] = value

        def commit(self):
            orca.filament_calls.append((self.slot, self.name, self.values))

    def begin_update(slot, name):
        if slot == 99:
            raise RuntimeError("no such slot")
        return Tx(slot, name)

    class ProcessTx(Tx):
        def commit(self):
            orca.process_calls.append((self.name, self.values))
            preset["slicing_pipeline_plugin"] = self.values.get("slicing_pipeline_plugin")

    orca.printer_calls = []

    class PrinterTx(Tx):
        target_name = Preset.name

        def commit(self):
            orca.printer_calls.append(dict(self.values))
            preset.update(self.values)

    store_dir = storage or tempfile.mkdtemp()
    orca.host = types.SimpleNamespace(
        preset=types.SimpleNamespace(filament=types.SimpleNamespace(begin_update=begin_update),
                                     process=types.SimpleNamespace(begin_update=lambda name: ProcessTx(0, name)),
                                     printer=types.SimpleNamespace(begin_update=lambda name: PrinterTx(0, name)),
                                     bundles=types.SimpleNamespace(list_ids=lambda: list(bundle_ids))),
        ui=types.SimpleNamespace(create_window=create_window, WINDOW_MODAL=1, message=lambda *a, **k: "yes",
                                 NotificationLevel=types.SimpleNamespace(RegularNotificationLevel=1),
                                 push_notification=lambda level, text, **k: orca.notifications.append(text)),
        preset_bundle=lambda: bundle, plugin=types.SimpleNamespace(storage=lambda: store_dir),
        # OrcaSlicer 2.5.3: the UI language is app_info()["language"] (there is no app_language)
        app_info=lambda: {"version": "2.5.3", "language": orca.app_lang})
    orca.app_lang = "en_US"
    sys.modules["orca"] = orca
    return orca


def load_wheel(path):
    """Import the built wheel as package `u1control` (zipimport) with a fresh module set; returns its namespace.
    Call after install_orca()."""
    import importlib
    for name in [n for n in sys.modules if n == "u1control" or n.startswith("u1control.")]:
        del sys.modules[name]
    sys.path[:] = [p for p in sys.path if not p.endswith(".whl")]
    sys.path.insert(0, str(path))
    sys.path_importer_cache.pop(str(path), None)
    importlib.invalidate_caches()
    return vars(importlib.import_module("u1control"))


def unload_page(test, ns):
    """The agent, picker and print bridge can start the shared service without ever displaying the tab."""
    service = ns["_service"]
    ns["U1ControlPage"]().on_unload()
    test.assertIsNone(ns["_service"])
    if service is not None:
        workers = service.worker, service.monitor, service.thumb_worker, service.tracker, service.camera._thread
        test.assertEqual([worker.name for worker in workers if worker.is_alive()], [])
