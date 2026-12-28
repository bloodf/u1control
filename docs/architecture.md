# Architecture

u1control ships as a standard pure-Python wheel, `u1control_any.whl`, which OrcaSlicer loads as a
plugin. The sources live in `src/u1control/`, and `scripts/build.py` packs them.

## Modules

| Module | Job | Uses `orca`? |
|---|---|---|
| `moonraker.py` | HTTP client for Moonraker (port 80, then 7125) and a small websocket client for the calls Moonraker only offers over websocket | no |
| `u1.py` | U1 knowledge: toolheads, print options, filament mapping, RFID tags, top-cover rule, command builders | no |
| `gcode.py` | Reads exported G-code and applies the U1 fixes | no |
| `agent.py` | The printer agent's pure part: the Bambu-style status push and Device tab commands, and Print / Send from OrcaSlicer's dialog (map, fixes, upload, options, start) | no |
| `extended.py` | Client for the Extended Firmware's Firmware Config API | no |
| `spoolman.py` | Spoolman client and spool matching | no |
| `settings.py` | The shared settings store and the Automagic / Expert rules | no |
| `spooler_bridge.py` | Finds Spooler and reads its `profiles.json` and `keep_slots.json` | no |
| `peers.py` | Presence files in Orca's data folder: says U1 Control runs, finds a running Spooler and reads its stock list | no |
| `usage.py` | Prints u1control sent, by printer and file, until their filament use is booked in Spoolman; kept in `usage_ledger.json` | no |
| `stockview.py` | Spooler's stock in the tab and linking one of its spools to a toolhead through u1control's own bind | no |
| `files.py` | File manager commands, the time-lapse list (videos paired with their cover pictures) and downloads that never overwrite a local file | no |
| `requirements.py` | What the plugin needs and can't install (printer agents preference, Extended Firmware, Spoolman): ok / missing / unknown from what the plugin already knows, no I/O | no |
| `bridge.py` | The print bridge: a loopback HTTP server (`127.0.0.1:8766`, key in `bridge_key.txt`) that OrcaSlicer's Print and Send talk to | no |
| `pagehost.py` | Serves the page to OrcaSlicer's Device tab | no |
| `cloudlink.py`, `snapid.py`, `snapcloud.py`, `mqtt.py` | Snapmaker Cloud: account sign-in, the MQTT session to the U1's cloud connection, and the read-only view through Snapmaker Orca's local helper | no |
| `fleet.py` | The Printers tab: state of every saved U1 at once | no |
| `discover.py` | Finds U1s on the network by mDNS | no |
| `mcp_ops.py` | The operations U1 Control adds to OrcaSlicer's MCP server | no |
| `multiace_preflight.py`, `copies.py`, `trays.py` | multiACE: the preflight check, staged file copies and tray data | no |
| `towerless.py`, `swapless.py`, `striptest.py` | Experimental, off by default: the prime tower's cost, the in-part prime and tool change times; SwapLess and the simulator that must accept its result; the strip test and its own check | no |
| `towerless_ops.py`, `i18n_text_towerless.py` | Their dry run and choice in print setup, their commands, and their texts | no |
| `mesh.py` | The plugin mesh: talks to Spooler and Kobra Control when they run in the same OrcaSlicer | no |
| `filmatch.py`, `projectsync.py` | Filament preset matching (`matches.json`) and the sync of toolhead filaments into the project | no |
| `wizard.py`, `guide.py` | The setup guide | no |
| `locks.py`, `preview.py`, `i18n.py` | File locks, G-code preview pictures, and the translated texts the plugin sends | no |
| `camera.py` | The live camera: Extended Firmware's H.264 stream remuxed to fragmented MP4 for the page's own player, its MJPEG stream, or single pictures; chooses between them | no |
| `standby.py` | Checks idle state, dock sensors, temperatures, heater targets, chamber light and motor feedback for Standby | no |
| `service.py` | Runs printer work for the U1 Control tab: command worker, status monitor, Spoolman follow, job tracker | no |
| `plugin.py` | OrcaSlicer glue: the capabilities (including the `U1Agent` printer agent), settings wiring, preset changes | yes |
| `ui/app.html` | The U1 Control tab and the print setup pop-up: one compiled Vue 3 + Tailwind CSS 4 + Reka UI page (built from the top-level `ui/` project; mode chosen by the boot JSON `plugin.page_html` fills in) | — |

Only `plugin.py` imports `orca`, so everything else is tested without OrcaSlicer.

The wheel is the package `u1control`: `plugin.py` becomes `u1control/__init__.py`, each module keeps
its name (`u1control.service`, and so on), `u1control/_assets.py` holds the PNG tab icon, and the
compiled page ships as a plain file, `u1control/app.html`, which `plugin._asset` reads with `pkgutil.get_data` (from an
unpacked folder or a zip alike). Nothing is embedded as source text or executed at load time, and the
modules never use plain names like `settings` or `service` that could clash with other plugins.
The sources keep `import u1` style so they run and test in place; the build rewrites those imports
to relative form (`from . import u1`) in the wheel copies. The build stores shared English keys once for the Polish, Czech and Russian base translations. The wheel test checks every translated entry against the source.
The build writes the zip with fixed timestamps so the same sources give the
same bytes. It also writes `dist/SHA256SUMS`.

## Capabilities

| Name | OrcaSlicer type | Where it shows |
|---|---|---|
| U1 Control | Pages | a tab next to Prepare / Preview / Device |
| U1 print setup | Slicing Pipeline | Process > Others > Slicing Pipeline Plugin; runs at G-code post-processing |
| Check U1 connection | Script | Plugins > Run |
| Sync U1 toolheads to project filaments | Script | Plugins > Run |
| Apply Snapmaker Orca U1 process tuning | Script | Plugins > Run |
| U1 printer agent (`U1Agent`) | Printer agent | Printer Agent setting, when OrcaSlicer's printer agents are on |
| Set up U1 Control | Script | Plugins > Run (the setup guide) |

## Device tab page

With printer agents off, OrcaSlicer's Device tab loads the printer preset's host URL in a web view
(`MainFrame::load_printer_url`). With two or more saved U1s that URL is the print bridge (`bridge.py`, Automagic), so
the bridge serves the U1 Control page there: `GET /` is `app.html` with a fresh script nonce and a strict CSP, and
the page's messages go over `POST /orca/message` and a long `POST /orca/poll` (ui-foundation's `pagehost.py`,
copied in at build; the page side is the foundation's `browserHost.ts`, installed first by `ui/src/core/host.ts`).

- **Checks:** 127.0.0.1 only; Host `127.0.0.1:<port>` or `localhost:<port>`; Origin and Referer the bridge itself;
  Sec-Fetch-Site `same-origin` (`none` too for the page load); the bridge key on every message and poll, which
  OrcaSlicer's web view adds to the page's `fetch()` (`PrinterWebView::SendAPIKey`). A missing key is refused
  without counting (OrcaSlicer's first load); a wrong one counts towards the bridge's lockout. The OctoPrint upload
  API keeps refusing anything a browser sends.
- **Threads:** the bridge is threaded, at most `CONNECTIONS_MAX` (8) connections and one upload at a time, so a
  waiting poll never holds up OrcaSlicer's upload.
- **Messages:** run through the tab's own handler (`U1ControlPage.handle(data, browser=True)`) on the bridge thread,
  with no host call: what the plugin reads from OrcaSlicer (the preset's address, Spooler, the print setup preset,
  the printer agent, OrcaSlicer's language) is the value the UI thread last read (`ui_read`). The project sync and
  the printer list raise `TabOnly` ("Works only in the U1 Control tab."); the toolheads' preset matches go through
  `queue_on_main` when OrcaSlicer gave it, else `TabOnly`. Automagic never runs for that page.
- **Replies** reach only the page that asked (`pagehost` rewrites the ids); status and notices go to both.

## Threads

OrcaSlicer runs the print setup on its slicing thread, page messages on its UI thread and scripts on
its script worker. u1control never sends printer traffic from those threads. All network work runs on
threads the plugin starts:

- **Command worker:** one thread runs page commands in order.
- **Thumbnail worker:** one thread fetches file thumbnails and time-lapse covers, at most 8 waiting; the
  page asks only for rows on screen, 2 at a time per list, and drops the rest when you change folder or
  printer. Commands never wait for it. A cover is a JPEG of at most 1 MB; a bigger one is not fetched whole.
- **Urgent commands:** emergency stop, pause and cancel each get their own short-lived thread, so they
  never wait behind a long job like a bed mesh. Downloads and Save picture also get their own thread.
- **Monitor:** polls status every 2 s, and follows RFID, Spoolman and touchscreen changes. It only runs while the page
  holds a lease, which the page renews every 2 s. The lease lapses after 6 s. While the firmware answer was unclear
  it checks the firmware again every 30 s (see docs/firmware.md).
- **Camera** (`camera.py`): one thread chooses the source while a page's lease asks for the camera, and each source reads the
  printer on a thread of its own, so a broken or slow camera shows its own message and never delays status, RFID or
  Spoolman follow. The sources, best first:
  1. `H264Relay` (Extended Firmware, when every page watching says it can play H.264): reads `/webcam/stream.h264`
     and wraps each picture in fragmented MP4 without decoding it, so no ffmpeg is needed. Pictures go out in payloads of
     at most 4, about 50 ms apart; a keyframe always begins a payload. The page plays them with Media Source
     Extensions (`ui/src/core/player.ts`) and acknowledges each; with 45 outstanding the relay skips to a keyframe.
     It runs at the printer's own rate.
  2. `MjpegStream` (Extended Firmware): reads `/webcam/stream.mjpg`, keeps only the latest picture and sends at most
     `camera_fps` a second, the next one once the page has shown the last (or after 2 s).
  3. `SnapshotPoller` (stock firmware, or when both streams are missing): one GET per picture at the same pace. An
     unchanged picture is not sent again and slows the asking down to once a second until the picture changes.

  A source the printer doesn't have, or the page can't play, is left out for 30 s (longer each time, up to 10 minutes) and tried
  again at once when the camera is turned on anew. A stream that drops is reconnected. Every address is fixed, without
  a query, because OrcaSlicer saves a network permission per exact address. Save picture (`snapshot`) writes the last
  picture shown to a local file; while the page plays the video it asks the printer for one.
- **Job tracker:** follows every printer with a print u1control sent (`print_stats` every 5 s unless the
  monitor just looked), whether the page is open or not, and books its filament use when it finishes.
- **Presence:** rewrites `<data folder>/u1control/presence.json` every 5 s from load to unload (see
  docs/spooler-contract.md, "Detecting Spooler").
- **Preset work:** changes to presets (adding the print setup step, putting filament profiles into
  the project) run on a plugin thread, one at a time, never on the UI thread.

A generation counter tags each printer target. Every request carries the generation and client of the
printer that was selected when it arrived (the page also sends the generation it shows). File changes,
including time-lapse deletion and starting a stored print, require the displayed generation. A queued
request whose printer is no longer selected is refused before it does anything, and a running one stops
before its next printer or Spoolman call. Results, status, frames and screen pictures about the old
printer are dropped. When the selection is not a usable U1, the service lets go of the old printer and
the page clears what it showed, including open confirmations. Emergency stop, pause and cancel go to the
printer they were pressed for, on their own thread.

## Print setup flow

1. OrcaSlicer exports the G-code and calls the capability at `psGCodePostProcess`.
2. Exporting to a file: u1control applies the G-code fixes and returns.
3. For a new job, U1 Control reads the printer's state, matches filaments to toolheads and opens
   print setup when `print_dialog` is on (the default). Expert can turn it off. A file carrying
   `agent.SETUP_DONE` skips the second window and can reuse the saved options when the printer is idle.
4. The pop-up is a modal window. It refreshes the toolheads while it is open and gives up after
   15 minutes.
   When the chosen mapping has warnings (empty toolhead, other material; `u1.warning_ids`), the pop-up
   sends them back as `acknowledged` only after the user ticks the confirmation; the plugin compares them
   with the warnings of the mapping and the toolheads it last showed, and sends nothing when they differ.
5. Before sending, U1 Control checks the printer again and refuses to overwrite a running print's file.
   A busy U1 can receive a file through the print host for later, without any setup commands or another
   print starting. On an idle U1, the normal print-host path sends the map and preferences before
   OrcaSlicer uploads the prepared G-code. See [Print setup](features.md#print-setup) for the agent
   and multiACE paths.

## Page protocol

The page and the plugin exchange JSON through `orca.postMessage` and `post_message`.

Page to plugin:

This table lists the main messages; `_handle` in `plugin.py` has the full set.

| type | fields | effect |
|---|---|---|
| `hello` | `id` | resolve the printer, connect, send `config`; with no usable U1 the error reply has `no_target: true` |
| `lease` | `camera`, `mse`, `screen`, `stock` | keep the monitor running; camera and remote screen on or off; `mse`: this page can play H.264 video itself; `stock`: the Spools tab or the Dashboard is on screen, so Spooler keeps its list fresh |
| `cmd` | `id`, `cmd`, `args`, `gen` | run `Service.cmd_<cmd>(**args)` for printer generation `gen`; `stock` and `stock_assign` (`head`, `spool_id`, `key`, `force`) are the Spools tab's |
| `frame_ack` | | the page has shown the last camera frame |
| `video_ack` | | the page took one payload of the camera's video |
| `video_reset` | | the page's player needs the video's init segment (again) |
| `video_error` | | the page's player can't play the video: pictures instead, until the camera is turned on anew |
| `camera_fps` | `value` | store the camera frame rate (2, 5, 10, 15 or 30) and use it at once |
| `save_settings` | `settings` | validate and store settings |
| `discover_add` | `id`, `ip`, `offer`, `use`, `api_key` | recheck the selected discovery result before probing and saving it. A typed key applies only to an offer asking for one. |
| `sync_project` | `auto` | put filament profiles into the project |

Plugin to page:

| type | fields |
|---|---|
| `reply` | `id`, `result` or `error` (`connect` also returns `limits`: the hotend/bed °C the plugin clamps to) |
| `status` | `data` (see `u1.summarize`; also `bindings` and `firmware`, which the page follows when the plugin learns more) |
| `frame` | `image` (JPEG data URL) |
| `video` | `codec` and `init` (a new stream's codec and init segment), or `data` and `key` (fragments; `key`: they begin with a keyframe), base64; only for the pages that show the camera |
| `camera_error` | `error` (retried by itself) |
| `screen` | `image` (PNG data URL), sent only when the touchscreen changed |
| `screen_error` | `error` (remote screen off or unreachable; retried every 5 s) |
| `rfid` | `heads` (changed indices), `tags` |
| `config` | settings, Automagic metadata, Spooler state, version, `pipeline` (`preset`, `on`: whether the selected U1 process preset runs U1 print setup; null without a U1 preset) |
| `notice` | `text` |
| `offline` | `error` |
| `selection_changed` | |

To add a command, write `cmd_<name>` in `service.py`, call it from the page with `run({cmd: "<name>", ...})` (`ui/src/app/store.ts`), then `npm run build` in `ui/`,
and add a test that drives it against the fake printer.
