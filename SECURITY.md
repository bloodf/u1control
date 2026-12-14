# Security

By default u1control talks only to your printer and, if you set one up, your Spoolman server, on your local
network. It sends nothing to the internet. The one exception is the opt-in Snapmaker Cloud mode, listed below.

## What it touches

- **Printer:** Moonraker over HTTP or HTTPS (and WS or WSS), the way OrcaSlicer itself does. Plain HTTP is the
  default for a LAN address, so use it on a network you trust.
- **API key:** if you enter one, it stays in the plugin's settings file and in memory. It is never sent
  to the page or written to logs.
- **Files:** the plugin edits the G-code OrcaSlicer is exporting, keeps its settings in its own storage
  folder, and saves downloaded time-lapses to `~/Downloads/u1control`, never overwriting a file.
- **Spooler:** it reads Spooler's `profiles.json`, `keep_slots.json`, `stock.json` and settings file and never
  writes them. It writes its own `presence.json` in its own folder. When U1 Control books filament,
  it also keeps the last 200 confirmed prints in its ledger and shares a local `u1control/prints.json`
  with compatible versions of Spooler. Other plugins can read this folder. It includes the file name,
  printer label, times, spool IDs, toolheads and confirmed weights. The server and printer job are
  matched by hashes. The file contains no login, API key, server address or project directory.
- **Print bridge:** a small HTTP server on `127.0.0.1:8766` (this computer only) that OrcaSlicer's Print and Send
  talk to. It needs the key in `bridge_key.txt` in the plugin's data folder, readable only by you.
- **Printer search:** the Printers search sends an mDNS question (multicast to `224.0.0.251:5353`) on your local
  network to find U1s.
- **Snapmaker Orca** is optional. Only if you enable read-only access and are signed out here does U1 Control
  read Snapmaker Orca's lock file and query its local helper on `127.0.0.1`.
- **AI assistants (MCP):** with OrcaSlicer's MCP server on, an assistant can use U1 Control's operations. Camera
  pictures and reading the printer and its files work at every AI control level, including the default **Off**;
  pausing, cancelling and everything else need a higher level you set per printer. See docs/mcp.md.
- **Snapmaker Cloud (off by default):** if you turn it on and sign in, U1 Control contacts Snapmaker's sign-in
  servers (`https://id.snapmaker.com/api`, or `https://api.snapmaker.cn/api` for a China mainland account), the
  Snapmaker Cloud connection of your U1 (AWS IoT, MQTT over TLS on port 8883) and Snapmaker's file storage, where
  files you print that way are uploaded. The access and refresh tokens are kept in `snapmaker_account.json` in the
  plugin's data folder, with owner-only file permissions on macOS and Linux. **Sign out** removes this file
  for all OrcaSlicer windows. Saved printer choices include the serial, device ID, name and a SHA-256 digest of
  the region and normalized account email. This digest matches a choice to the right account. It is not a
  credential and does not anonymize the address. Settings and the printer choice remain after sign-out.

Deleting files, loading or unloading filament, calibration, emergency stop and Extended Firmware
changes all ask first.

## Reporting a vulnerability

Please don't open a public issue. Use GitHub's private
[security advisory](https://github.com/bloodf/u1control/security/advisories/new) form and include the
version, what an attacker can do, and how to reproduce it. You'll get an answer within a week.
