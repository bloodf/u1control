"""U1 Control's start wizard (ui-foundation wizard.py): the steps as data and the plugin actions they run. Free of
the `orca` module; plugin.py wires it to the host, the service and the settings. Local network only.

Every text goes through tr(), so the guide is built in the plugin's language when it opens (spec())."""

import settings
from i18n import tr

VERSION = 1   # a higher version opens the guide once more for those who finished or skipped this one
HEADS = 4     # the U1's toolheads, drawn in the welcome step (the wizard window's toolhead art)


def spec():
    heads = [{"colour": None, "label": "T%d" % n} for n in range(1, HEADS + 1)]
    return {"id": "u1control", "version": VERSION, "title": tr("Set up U1 Control"), "steps": [
        {"id": "welcome", "kind": "info", "title": tr("Welcome"), "heads": heads,
         "body": [tr("U1 Control runs your Snapmaker U1 from OrcaSlicer over your local network: its status, camera, "
                     "toolheads and files, and Print and Send from OrcaSlicer."),
                  tr("Turn the U1 on and connect it to the same network as this computer first. This takes a minute.")]},
        {"id": "find", "kind": "scan", "title": tr("Find your U1"),
         "body": tr("The U1s on this network are listed. Pick yours, or type its address."),
         "action": "find_printers", "save": "use_printer",
         "manual": {"label": tr("Printer address"), "placeholder": "192.0.2.10"}},
        {"id": "test", "kind": "check", "title": tr("Connection"), "action": "check_printer", "optional": True,
         "body": tr("U1 Control reads the U1's status and toolheads. Nothing on the printer changes.")},
        {"id": "send", "kind": "check", "title": tr("Print and Send"), "action": "check_send", "optional": True,
         "body": tr("OrcaSlicer's Print and Send reach the U1 through the U1 printer preset. When you select it, U1 "
                    "Control fills in its address; with several U1s it sends through its print bridge, so you pick "
                    "the U1 in the print setup. Save the preset then.")},
        {"id": "spools", "kind": "companions", "title": tr("Spools"), "ids": ["spooler"],
         "body": tr("Spooler shows your Spoolman spools and links them to the toolheads. To use Spoolman without it, "
                    "set its address in U1 Control's Settings.")},
        {"id": "done", "kind": "done", "title": tr("All set"),
         "body": tr("Open the U1 Control tab to see your printer. You can change all of this later in Settings, "
                    "and open this guide again there or from Plugins > Run.")}]}


def _ok(text="", **data):
    return {"ok": True, "text": text, "data": data}


def _fail(text, **data):
    return {"ok": False, "text": text, "data": data}


def actions(store, scan, check, send_rows, on_saved=None):
    """{name: function(args) -> {"ok", "text", "data"}} for spec(). store() -> settings.Store; scan() -> (offers,
    moved) (plugin.scan_network); check(host) -> ([(label, ok, detail)], heads); send_rows() -> [(label, ok, detail)];
    on_saved(host): the printer address changed."""

    def find_printers(args):
        offers, _ = scan()
        items = [{"id": o["ip"], "label": o.get("name") or "Snapmaker U1", "detail": o["ip"]} for o in offers]
        return _ok("" if items else tr("No U1 answered. Check that it is on and on this network, or type its address."),
                   items=items)

    def use_printer(args):
        item = args.get("item") if isinstance(args.get("item"), dict) else {}
        host = str(item.get("id") or args.get("typed") or "").strip()
        if not settings.valid_address(host):
            return _fail(tr("Type the printer's IP address or network name"))
        # with saved printers the tab follows active_printer; a U1 picked here is used on the LAN, not Snapmaker Cloud
        cfg, change = store().effective(), {"host": host, "active_printer": host, "snapmaker_cloud": False}
        if not settings.same_printer(host, cfg.get("host") or ""):   # never the old address's API key to another device
            change["api_key"] = next((p.get("api_key") or "" for p in cfg.get("printers") or []
                                      if settings.same_printer(p.get("host") or "", host)), "")
        store().update(change)
        if on_saved:
            on_saved(host)
        return _ok()

    def rows_of(found):
        return [{"label": label, "ok": bool(ok), "detail": detail} for label, ok, detail in found]

    def check_printer(args):
        host = store().effective().get("host") or ""
        if not host:
            return _fail(tr("No printer chosen yet."), rows=[{"label": tr("Printer"), "ok": False,
                                                                 "detail": tr("No printer chosen yet.")}])
        found, heads = check(host)
        rows = rows_of(found)
        return {"ok": all(r["ok"] for r in rows), "text": "", "data": {"rows": rows, "heads": heads}}

    def check_send(args):
        rows = rows_of(send_rows())
        return {"ok": all(r["ok"] for r in rows), "text": "", "data": {"rows": rows}}

    return {"find_printers": find_printers, "use_printer": use_printer, "check_printer": check_printer,
            "check_send": check_send}
