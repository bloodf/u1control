# AI assistants (OrcaSlicer's MCP server)

OrcaSlicer 2.6 has a built-in MCP server. With it, an AI assistant on your computer (Claude Code, Claude Desktop,
Codex, Cursor and others) can work with OrcaSlicer. U1 Control adds its own operations to that server, so the
assistant can also read your U1s and, if you allow it, control them. Everything stays on your computer and your
local network. U1 Control opens no port of its own for this and sends nothing to the cloud.

OrcaSlicer 2.5 has no MCP server for plugins. There, nothing on this page applies and U1 Control works as before.

## Turn it on

1. In OrcaSlicer, open Preferences > General > AI features and turn on the MCP server. OrcaSlicer shows how to connect
   your assistant to it.
2. In U1 Control, open Settings > AI assistants. Each saved U1 has an **AI control** choice. It starts at **Off**.
3. Ask your assistant something like "what is my U1 printing?". OrcaSlicer's `tool_list` lists U1 Control's
   operations as `plugin.u1control.<name>`.

## What the assistant can do

Reading is always allowed, at every AI control level, except the camera:

| Operation | What it gives |
|---|---|
| `printers` | The saved U1s, the one in use, and each one's AI control level |
| `status` | Printing or idle, the file, progress, time left, layer, bed, chamber and nozzle temperatures |
| `toolheads` | The filament in each of the four toolheads (type, vendor, colour), RFID tag, nozzle, temperature |
| `filament_mapping` | The OrcaSlicer filament preset U1 Control matches to each loaded toolhead |
| `files` | The G-code files on the U1, newest first |

Control depends on the printer's AI control level:

| Operation | Off | Pause and cancel | Full |
|---|---|---|---|
| `camera_snapshot` (a picture of the room, returned as base64; also saved in `~/Downloads/u1control` with `save: true`) | no | yes | yes |
| `pause`, `cancel` | no | yes | yes |
| `resume` | no | no | yes |
| `upload` (a `.gcode` file from `~/Downloads/u1control` or OrcaSlicer's slicing folder; never starts it) | no | no | yes |
| `print_start` (a file already on the U1) | no | no | yes |
| `set_temperature` (bed or T1-T4, 0 turns it off) | no | no | yes |
| `light` | no | no | yes |
| `gcode` (one command from a short list that only reads or shows a message: M105, M114, M115, M117, M118, M119, M503, GET_POSITION, QUERY_ENDSTOPS, QUERY_FILAMENT_SENSOR, HELP, STATUS, RESPOND) | no | no | yes |

More limits, at every level:

- Starting a print and heating wait until the U1 is idle. Pausing and cancelling never wait.
- Temperatures are capped at the U1's limits.
- The assistant can only name printers saved in U1 Control. It can never give its own address.
- Load, unload, park, calibrations, firmware settings, the touchscreen and the emergency stop are not offered.
- Replies never contain an API key.

Every call, allowed or refused, is written to the plugin log and listed under Settings > AI assistants > AI activity
until OrcaSlicer closes.

## What the gates can't stop

Please read this before you choose **Full**.

- OrcaSlicer's MCP server can do what a person does in OrcaSlicer: press buttons, answer dialogs, and use plugin pages,
  U1 Control's included. So an assistant that can use OrcaSlicer's MCP server can also open Settings > AI assistants
  and change the level, or press OrcaSlicer's own Print button. The AI control levels stop mistakes and casual
  requests. They do not stop an assistant that sets out to drive OrcaSlicer's window.
- With **Full**, whoever can reach OrcaSlicer's MCP server can start prints, heat the printer and send commands to it
  with nobody watching. Only choose it for a printer you can see, or one that is safe to run unattended.
- The level is stored per printer address. If you change a printer's address, its level goes back to Off.
- OrcaSlicer's MCP server is reached on your computer only and needs OrcaSlicer's own token. Keep that token to
  yourself, like a password.
