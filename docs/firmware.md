# Firmware

u1control talks to the U1 through Moonraker over HTTP: port 80 through the printer's web server, or
port 7125 directly. A few calls only exist over Moonraker's websocket. Everything below comes from
Snapmaker's open [u1-klipper](https://github.com/Snapmaker/u1-klipper) and
[u1-moonraker](https://github.com/Snapmaker/u1-moonraker) sources and from the
[U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware).

## Telling the firmwares apart

- `GET /printer/info` → `software_version` contains `-paxx12` on the Extended Firmware.
- `GET /firmware-config/api/status` answers with JSON on the Extended Firmware when Advanced Mode is
  on. On stock firmware the web server returns its HTML page instead.

Only a clear answer decides: JSON, the HTML page, or a 4xx. A timeout, a refused connection, a 5xx or a
broken answer leaves the kind as it was (stock on a first connect) and the tab asks again every 30 s, and
once more after the printer was offline, so a printer whose Firmware Config API was still starting, or
that was reflashed, is shown right without selecting it again. An unclear answer never turns an Extended
printer back into stock. Filament use of a print sent earlier is not booked while its printer's firmware
can't be told: SpoolLink books it on the Extended Firmware, so guessing could book it twice.

## Printer objects read

`print_stats`, `virtual_sdcard` (incl. `pl_env_valid` for power-loss recovery), `display_status`,
`print_task_config` (filament per head, mapping, print options, `filament_spool_id` on the Extended
Firmware), `filament_detect` (RFID tags), `filament_feed left|right` (feeder state per head),
`machine_state_manager` (idle, printing, loading, calibrating, ...), `exception_manager`, `purifier`,
`led cavity_led`, `heater_bed`, `extruder`…`extruder3`, `toolhead`, `gcode_move`, `fan`, `pause_resume`, `idle_timeout`.

The Bed mesh dashboard widget reads `bed_mesh` (`probed_matrix`, `mesh_min`, `mesh_max`) via
`GET /printer/objects/query` when opened or refreshed. The measured points are positioned by their printer coordinates over the U1’s 270 × 270 mm printable area.

## Commands sent

| Purpose | Command |
|---|---|
| Mapping before a print | `SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=<filament> MAP_EXTRUDER=<head>` |
| Heads in use | `SET_PRINT_USED_EXTRUDERS EXTRUDERS=<list>` |
| Print options | `SET_PRINT_PREFERENCES BED_LEVEL= FLOW_CALIBRATE= TIME_LAPSE_CAMERA= ...` |
| Filament in a head | `SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER= VENDOR= FILAMENT_TYPE= FILAMENT_SUBTYPE= FILAMENT_COLOR_RGBA=` (`COLOR_NUMS= COLORS= MULTI_MODE=0` for a coaxial multi-colour spool; `FORCE=1` only when you confirm overwriting an RFID spool). An edit that keeps a multi-colour head's colours sends no colour parameter, so the firmware keeps its `filament_color_multi`; `FILAMENT_COLOR_RGBA` alone leaves one colour. The firmware resets the head's pressure advance on each one, so it is sent only after you confirmed a link or an edit, never by the automatic link (#313) |
| Spool in a head (Extended Firmware) | `SET_SPOOL_ID CHANNEL=<head> SPOOL_ID=<id>` |
| Load / unload | `AUTO_FEEDING EXTRUDER=<head> LOAD=1` / `UNLOAD=1` |
| Unload several (as the screen) | `AUTO_FEEDING_BATCH ACTION=START`; per head `AUTO_FEEDING_BATCH ACTION=DOING STAGE=prepare EXTRUDER=<head> UNLOAD=1` (`NEXT_EXTRUDER=<next head>` but for the last) and `... STAGE=doing EXTRUDER=<head> UNLOAD=1`; then `AUTO_FEEDING_BATCH` to end it. Without the macro: `AUTO_FEEDING ... UNLOAD=1` per head |
| Load several (as the screen) | `AUTO_FEEDING_BATCH ACTION=START`; per head `AUTO_FEEDING_BATCH ACTION=DOING EXTRUDER=<head> LOAD=1` (`NEXT_EXTRUDER=<next head>` but for the last); then `AUTO_FEEDING_BATCH`. Without the macro: `AUTO_FEEDING ... LOAD=1` per head |
| Read the tag again | `FILAMENT_DT_UPDATE CHANNEL=<head>` |
| Top cover | `SET_PURIFIER_MODE MODE=...` |
| Chamber light | `SET_LED LED=cavity_led WHITE=0|1 SYNC=0` |
| Calibration | `AUTO_BED_MESH_CALIBRATE`, `SHAPER_CALIBRATE`, `FLOW_CALIBRATE` |
| Power-loss recovery | `SDCARD_PRINT_PL_RESTORE`, `SDCARD_PRINT_PL_CLEAR_ENV` |
| Temperatures, speed | `M104 T<head> S<t>`, `M140 S<t>`, `M220 S<percent>` |

Mapping, used heads and print options are refused by the firmware once a print runs, which is why
they are sent before the upload and not written into the G-code.

### Standby

The [Snapmaker 2.2.0 source](https://github.com/Snapmaker/u1-klipper/tree/ec74215dee209a47fcde0f5db42894fd1d4f2532)
defines the signals below. Exact firmware builds can differ. A missing or inconsistent reading can
prevent Standby or stop it before all steps complete.

- Check machine and action state, maintenance mode, pause, SD activity, power-loss recovery,
  filament channels and errors. At most one head may report `ACTIVATE`. Every other head must
  report `PARKED`. A single-use confirmation expires after 60 seconds and belongs to the selected printer, head and job.
- [Park](https://github.com/Snapmaker/u1-klipper/blob/ec74215dee209a47fcde0f5db42894fd1d4f2532/klippy/kinematics/extruder.py#L1435-L1454)
  can home the printer. Send the existing `PARK_EXTRUDER` or `PARK_EXTRUDER1` through
  `PARK_EXTRUDER3` command only for an attached head after confirmation. Check all four docks.
- Verify zero targets on the four nozzles and bed after `TURN_OFF_HEATERS`, and zero LED channels
  after `SET_LED LED=cavity_led WHITE=0 SYNC=0`.
- [Motor release](https://github.com/Snapmaker/u1-klipper/blob/ec74215dee209a47fcde0f5db42894fd1d4f2532/klippy/extras/stepper_enable.py#L89-L130)
  disables all steppers. Read `stepper_enable.steppers` and `gcode.commands`. Before sending
  `M84` or `M18`, wait with `M400` and recheck idle state, docking and the reported controls.
  Check that X, Y, Z and all four extruders report and that every reported motor is disabled.
  Klipper's [idle timer](https://github.com/Snapmaker/u1-klipper/blob/ec74215dee209a47fcde0f5db42894fd1d4f2532/klippy/extras/idle_timeout.py#L80-L105)
  may briefly report `Printing` during parking or motor release. During this transition the plugin
  only reads status. It stops if the timer stays busy or any other guard fails.
- multiACE: an `ace` answer whose fields are all `null` (or an empty object) counts as no ACE only when
  `GET /printer/objects/list` returns a list of names that contains `print_stats` and not `ace`. The Dashboard reuses
  that answer for 30 seconds; every read of the Standby command asks again. Any other `ace` answer must report
  `swap_in_progress: false`.
- Optional corner move: only after the user chose it and while `standby_corner` is on. The plugin reads
  `toolhead.homed_axes`, `axis_minimum`, `axis_maximum` and `position` and `gcode_move.homing_origin` and
  `gcode_position` again, requires all four heads `PARKED`, zero heater targets, the chamber light off, `x` and `y`
  homed, and checks that `G90`, `G0` and `M400` are registered. `toolhead.position` is in machine coordinates and
  includes the G-code offset (`homing_origin`, set by `SET_GCODE_OFFSET`); Klipper's `gcode_position` is
  `position - base_position`, where `base_position` equals `homing_origin` unless `G92` moved it. So before the move
  `toolhead.position - homing_origin` must agree with `gcode_position` on X and Y within 0.05 mm, and the machine
  target, X5 Y5 plus `homing_origin`, must lie inside `axis_minimum` and `axis_maximum`. It sends `G90`,
  `G0 X5 Y5 F3000` and `M400`, then reads the printer again and requires `gcode_position` within 0.05 mm of X5 Y5 and
  `toolhead.position - homing_origin` within 0.05 mm of `gcode_position`, before motor release. Any value missing,
  non-numeric or non-finite stops Standby. (#304)
- Homing for the corner move: only when the Dashboard's offer saw X or Y unhomed and the user confirmed
  **Home XY and park** in a second question; the one-use confirmation token is bound to that homing state, and the
  command's first read must find the same state. After the heads are parked, heaters and light off, and `G28`, `G90`,
  `G0` and `M400` registered, it sends `G28 X Y` and `M400`, reads again and checks every Standby guard, homing,
  limits, heaters and light before the move. Without that answer unhomed X or Y skips the move and no homing command
  is sent for it; an offer made with X or Y unhomed skips the move even when parking homed them (the U1's
  `PARK_EXTRUDERn` can). An offer made while `toolhead.homed_axes` is missing or not a string does not offer the
  corner move, and a corner request bound to it fails with `state` before the first write; plain Standby still runs.
  (#304)

## Printer agent (u1control as OrcaSlicer's agent)

| Purpose | Call |
|---|---|
| Status for the Device tab and the print dialog (every 2 s while connected) | `GET /printer/objects/query` with the objects above, `GET /printer/info` once |
| Upload the job | `POST /server/files/upload` (multipart, `root=gcodes`) |
| Toolhead map and print options | the three commands above, in one `POST /printer/gcode/script`, after the upload |
| Start | `POST /printer/print/start` (Moonraker sends `SDCARD_PRINT_FILE`) |
| Device tab | `POST /printer/print/pause`, `/resume`, `/cancel`; `SET_LED LED=cavity_led WHITE=0|1 SYNC=0`; G-code lines as sent |

The print dialog's boxes map to `SET_PRINT_PREFERENCES`: Auto Bed Leveling → `BED_LEVEL`, Flow Dynamics
Calibration → `FLOW_CALIBRATE`, Timelapse → `TIME_LAPSE_CAMERA`. Untested on a printer: that OrcaSlicer
shows the last two for `support_flow_calibration` / `support_timelapse` in the push, that the dialog's slot
ids arrive as toolheads 0-3, and that the two options take effect when set this way.

`SDCARD_PRINT_FILE_WITH_PARAMETERS` (firmware 2.1.0, `virtual_sdcard.py`) would set the map and options in
the start command itself, but there is no read-only way to tell whether older firmware has it, so it is
not used.

## Firmware settings during a print

Changing an Extended Firmware setting runs the option's command on the printer. Most of them restart
Klipper or reboot, which ends a running print, so while the U1 is printing or paused u1control refuses
them (the page disables their Apply button and says why), together with Restart Klipper and Reboot.

These stay available during a print, because their commands only restart nginx, Moonraker, SSH, the
cameras, the remote screen, VPN, cloud or metrics services, or the Firmware Config service itself:
`web-frontend`, `firmware-config`, `remote-screen`, `ssh`, `camera-internal-resolution`, `camera-usb`,
`camera-usb-resolution`, `camera-rtsp`, `vpn`, `cloud`, `object_processing`, `spoolman_tag_store`, `klipper-metrics`, and the
Restart connection service action (it restarts Moonraker). Every other setting waits, including any setting a newer firmware release adds.
The list (`extended.PRINT_SAFE`) comes from the option commands in the firmware's
`firmware-config/functions/*.yaml` (main branch of 2026-11-07).

## Endpoints

| Endpoint | Use |
|---|---|
| `GET /printer/objects/query` | status |
| `POST /printer/gcode/script` | the commands above |
| `POST /printer/print/start`, `/pause`, `/resume`, `/cancel` | print control |
| websocket `printer.emergency_stop` | emergency stop (U1 offers it over websocket only); `M112` as fallback |
| websocket `camera.start_monitor` | wakes the stock camera every 50 s |
| `GET /server/files/camera/monitor.jpg` | stock camera frame; the firmware renews it about once a second |
| `GET /webcam/stream.h264` | Extended Firmware camera video (H.264, Annex B), at the resolution and rate of its internal camera setting: 30 fps at `1080p30` |
| `GET /webcam/stream.mjpg` | Extended Firmware camera as MJPEG, where the page can't play H.264; also what OrcaSlicer's Device tab gets |
| `GET /webcam/snapshot.jpg` | one Extended Firmware camera frame: Save picture, and the live picture when neither stream is there |
| `GET /screen/snapshot` | Extended Firmware Remote Screen: the touchscreen as PNG (Settings > Firmware > Remote Screen must be on) |
| `POST /screen/touch?a=tap&x=&y=` | tap the touchscreen at a framebuffer pixel |
| `POST /screen/touch?a=down\|move&x=&y=`, `?a=up` | press, drag to, and release on the touchscreen (a drag is replayed in this order) |
| `GET /server/files/directory`, `/metadata`, `DELETE /server/files/...` | file manager (`gcodes` and `camera` roots) |
| `GET /server/files/roots`, `GET /server/files/list?root=timelapse`, `GET` and `DELETE /server/files/timelapse/...` | time-lapses: the videos (`<print>_<YYYYMMDDHHMMSS>.mp4`), their cover (`..._cover.jpg`) and last frame (`....jpg`). Seen on a U1 on 2026-11-16: `timelapse` and `camera` are the same folder (`/oem/printer_data/camera`), `timelapse` with `rw` and `camera` with `r`, so a `DELETE` under `camera` answers 405 (u1-moonraker `file_manager.py`, `delete_file`). The root is not registered in u1-moonraker's public source; a printer without it gets "This printer shares no time-lapse folder" |
| `POST /server/files/directory`, `POST /server/files/move` | new folder; move or rename a file or folder (same root only; the folder is listed first and a name it already has is refused) |
| `GET /server/spoolman/status`, `POST /server/spoolman/proxy` | the printer's own Spoolman link |
| `GET /server/gcode_store?count=` | console: the printer's replies logged since a command (u1-moonraker `data_store`) |
| `/firmware-config/api/status`, `/settings`, `/settings/<id>/<value>`, `/action/<id>` | Extended Firmware settings: groups of settings, each option with its label and, when the firmware sets them, a confirmation text, required inputs or `hidden`. Only a log ending in `SUCCESS` counts as applied; a log that ends without `SUCCESS` or `ERROR` is shown as unknown and is not retried |

## Not supported

- Toolhead XYZ offset calibration needs someone at the printer to clean the nozzles, so it stays on
  the touchscreen.
- Snapmaker's MQTT / cloud protocol isn't used for the Extended Firmware settings. The opt-in Snapmaker Cloud mode
  is described in [settings.md](settings.md#snapmaker-cloud-experimental).
