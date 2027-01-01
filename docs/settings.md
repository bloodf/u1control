# Settings

All settings live in one file, `settings.json`, in the plugin's storage folder. Every part of the
plugin uses the same file. Change them on the **Settings** page of the U1 Control tab.

## Mode

- **Automagic** (default): every setting below uses its Automagic value.
- **Expert**: you set each one. Your Expert values are kept while Automagic is on.

## Automations

| Setting | Key | Automagic value | Choices | What it does |
|---|---|---|---|---|
| Add "U1 print setup" to U1 process presets | `auto_add_pipeline` | on | on / off | Adds it to the Slicing Pipeline Plugin setting of your U1 process preset, and gives a U1 printer preset with no address U1 Control's printer address so OrcaSlicer's Print button works (save the presets to keep them). |
| Show print setup before sending | `print_dialog` | on | on / off | Review toolheads and options for each newly sliced job. Turn off in Expert to skip the window. A material mismatch still blocks the print, and a busy U1 cannot start a second print. G-code with a print setup marker skips the window. A stored "never" reads as off. |
| Top cover (purifier) mode | `purifier` | auto | auto / keep-warm / weak / strong / off | auto follows Snapmaker's softening-temperature rule. |
| Wait for chamber temperature | `chamber_wait` | on | on / off | Adds WAIT_CHAMBER_TEMP after bed heat-up when missing. |
| Whole-bed bed mesh | `whole_bed_mesh` | on | on / off | 11x11 mesh instead of adaptive (the U1 keeps one mesh). |
| Part fan off while probing | `fan_off_probing` | on | on / off | As Snapmaker Orca. |
| Print-by-object tool-change lift fix | `by_object_lift_fix` | on | on / off | Snapmaker Orca fix #958. |
| Real total layer count | `real_total_layers` | on | on / off | For the touchscreen's layer counter. |
| Recolour file metadata | `recolour_metadata` | on | on / off | Shows the assigned heads' colours in the printer's file list. |
| Remember print options | `remember_print_options` | on | on / off | Reuse the options chosen in the pop-up. |
| Apply RFID tags to project filaments | `rfid_auto_sync` | on | on / off | When a toolhead reads a new tag. |
| Apply toolheads to project filaments automatically | `project_auto_sync` | off | on / off | As Apply to project filaments, by itself: when a project opens, when the tab first sees the toolheads and when what a toolhead holds changes (changes that come together give one sync). Overwrites the project's filament presets and colours, so it is off in Automagic too. Steps aside while Spooler keeps slots synced, and applies only a complete reading of the toolheads. Stops when the project changes (opened, closed or new) or the setting or U1 changes, and when the project's filaments, read again around each write, change in a way its own writes don't (another project with no event, a hand edit) or can't be read. If a filament write was already handed to OrcaSlicer then, it names one filament and asks to check all the project's filaments, starting with that one, also as an OrcaSlicer notification: that filament may be partly set or set in the project now open; nothing is undone or retried. A colour or slot add OrcaSlicer answered "running" or "blocked_by_dialog" for counts as handed over until the sync ends and may still finish after a stop, so more than one write already handed over can end in the project now open while the warning names only one of them. It can't tell two projects with the same filaments apart, and is not atomic. |
| Bind a spool when a toolhead changes | `spoolman_auto` | on | on / off | Picks the closest Spoolman spool. On stock firmware the link is made in Spoolman only and the head is not written, so it keeps its pressure advance; pick the spool on the head's card to write it. A status that misses a head's filament record, or a head whose filament presence alone changes, is not a filament change. |
| Report filament use to Spoolman | `spoolman_report_usage` | on | on / off | Deducts each head's grams when a print finishes. |
| Write the bound spool to the toolhead | `spoolman_write_printer` | on | on / off | Sends the spool's vendor, material and colour to the head. A coaxial multi-colour spool (2 to 5 colours) gets every colour on stock firmware unless the link is forced. The firmware resets the head's pressure advance on each write, so a manual link asks first, and a head that already shows the spool is not written again. Automatic links never write a stock head. |
| Print option: auto bed leveling | `bed_level` | on | on / off | Default for the print setup. |
| Print option: flow calibration | `flow_calibrate` | on | on / off | Default for the print setup. |
| Print option: time-lapse | `time_lapse_camera` | off | on / off | Default for the print setup. |

## Settings in both modes

These settings are the same in Automagic and Expert mode.

| Setting | Key | Default | Choices | What it does |
|---|---|---|---|---|
| Use another print setup plugin | `external_print_setup` | off | on / off | Under Printing, give the other plugin both **U1 print setup** and **Check U1 connection**. Save and restart all windows. This suspends automatic preset edits and U1 Control uploads. [Switch safely](features.md#troubleshooting-a-capability-collision). |
| Language | `ui_language` | auto | auto or a language | The page language (Settings > General > Language & appearance). Auto follows OrcaSlicer. |
| Theme | `ui_theme` | auto | auto / light / dark | The page colours. Auto follows OrcaSlicer. |
| Clock | `ui_clock` | auto | auto / 24 / 12 | How times are shown. |
| Camera frame rate | `camera_fps` | 5 | 2 / 5 / 10 / 15 / 30 | The most single pictures per second while the camera is on. Each Dashboard camera widget can have its own. The official firmware renews its picture about once a second, whatever you choose. With Extended Firmware the page plays the camera's H.264 video instead, at the rate the firmware is set to (Settings > Printer > Firmware; up to 30 fps at `1080p30`); this setting then applies only where the page can't play that video. |
| Spoolman refresh | `spoolman_refresh_s` | 30 | 0 (off), 10 to 300 s | How often the page re-reads Spoolman while it shows spools. |
| Show matched preset | `show_preset_match` | on | on / off | The toolhead cards show the OrcaSlicer preset each head gets. Off hides it; it is still used. |
| multiACE preflight | `multiace_preflight` | off | on / off | Opt-in check of the heads before a multiACE print. Never turned on by Automagic. |
| Spool selection | `multiace_select` | auto | auto / on mismatch / manual | How the preflight picks spools. Same in both modes. |
| Colour tolerance | `multiace_tolerance` | exact | exact / near / material only | How close a colour must be (near: up to a colour difference of 25). Same in both modes. |
| Mirror loaded spools to Spoolman location (Extended Firmware) | `spoolman_mirror_location` | off | on / off | Settings > Connection & Spoolman. Synchronizes unique ids on the first complete snapshot (retried until Spoolman answers once), then mirrors confirmed head changes to the spool's Spoolman location, `"<printer name> T<n>"`, whenever the printer reports a change (this page, an RFID scan, the touchscreen). A failed write is retried only while the printer still reports the same ids (at most four assignments and four clears); a change seen while Spoolman is down is not replayed, and an abandoned clear can leave a stale location. See [Spooler contract](spooler-contract.md). A choice made earlier in Expert mode is kept. |
| Offer the corner move in Standby | `standby_corner` | off | on / off | Settings > Printing > Standby. Standby also offers to move the empty carriage to X5 Y5 after parking. Each Standby asks again. If X or Y is not homed, it homes them only after a separate **Home XY and park** confirmation. Never turned on by Automagic. |
| AI control | `ai_control` | off per printer | off / pause and cancel / full | What an AI assistant may do per printer. See [mcp.md](mcp.md). |
| Dashboard layouts | `dashboard` | page default | | Your named Dashboard layouts, saved by **Edit layout**. |
| Stored pressure advance | `stored_pa` | off | on / off | Remembers whether you ticked the stored pressure advance in the print setup, so it starts on that choice next time. |

## Connection (both modes)

| Key | Default | Meaning |
|---|---|---|
| `host` | `""` | Printer address. Blank uses the address of the selected U1 printer preset. |
| `api_key` | `""` | Moonraker API key, only when the printer requires one. Never sent to the page. |
| `printer_name` | `Snapmaker U1` | Prefix of the Spoolman location that links a spool to a toolhead. Always ends in "U1". Changing it moves the spools linked under the old name; if Spoolman can't be reached, a notice says to link them again. |
| `spoolman_url` | `""` | Spoolman address. Blank uses the printer's own Spoolman link when it has one. |
| `profile_overrides` | `{}` | Map from a tag to an exact OrcaSlicer filament preset, imported into `matches.json` once, see below. |
| `printers` | `[]` | Saved U1s (`name`, `host`, `api_key`), see below. Empty: everything works as above. |
| `active_printer` | `""` | Address of the printer in use; the tab and the next print setup start on it. |

## Several printers (both modes)

One printer preset can print on any of several U1s. Add each one on **Settings > Printers**: a name, its printer address
and the API key only when it needs one (keys are never sent back to the page). Each row has **Use**, **Edit** and
**Remove**, which asks first; the printer in use is marked **In use**. **Edit** opens the printer's name, address and API
key in its row (Enter saves, Escape cancels): the key stays unless you type a new one (empty it to remove it), the printer
in use stays in use at its new address, and a new name moves its Spoolman links ("Garage U1 T2" becomes "Shed U1 T2").
A name or address another saved printer has, or an address that isn't one, is said under the field and nothing is saved. When the preset's own address (or `host`) isn't in the list, it
is offered too, first, under the printer name.

- **The printer in use.** With two or more printers, a printer choice at the top of the U1 Control tab switches it.
  Every tab follows: status, Dashboard, camera, toolheads and spools, files, controls and calibration.
- **Print setup.** The window has a printer choice next to the send button, starting on the printer in use.
  Picking another reads its toolheads, spools and state, maps the filaments again, and reads that printer's own
  firmware command list (the extra print options offered), multiACE mode and the pressure advance stored on its
  spools (offered when the U1 Control tab follows that printer). The printer a print went to becomes the printer
  in use. With **Show print setup before sending** off, prints go to the printer in use.
- **Print host (the default, no printer agents needed):** with two or more saved printers, Automagic points the
  selected U1 printer preset at U1 Control's upload address on your own computer (`127.0.0.1`, OctoPrint-style,
  with its own key). OrcaSlicer's **Print** and **Send** then upload to U1 Control, which sends the file to the
  printer picked in the print setup (and starts it for **Print**), with no error message. The preset change is
  unsaved until you save it. OrcaSlicer's own system presets are never changed: U1 Control says to save a copy and
  select it. With one saved printer the preset keeps (or gets back) that printer's own address. In Expert mode, or
  on a system preset, a print to a printer other than the preset's is sent by U1 Control itself and OrcaSlicer
  shows an error message saying where it went. Before removing or turning off U1 Control, set the preset's address
  back to the U1's own (the Wi-Fi icon next to the printer), or delete all but one saved printer first and let
  Automagic do it.
- **OrcaSlicer's Device tab (print host):** with the preset on U1 Control's upload address, OrcaSlicer's Device tab
  shows the U1 Control page, served by U1 Control on your own computer. Dashboard, camera, toolheads, files,
  controls and Settings work as in the U1 Control tab and follow the same printer in use. **Apply to project
  filaments** and editing the printer list say "Works only in the U1 Control tab." (OrcaSlicer only lets the tab
  change the project's presets, and the printer list decides where the preset sends); the toolheads' preset lines
  show only with printer agents on. With one saved printer the preset keeps the U1's own address, and the Device
  tab shows the U1's own web page. The page only works inside OrcaSlicer: OrcaSlicer adds U1 Control's key to its
  requests, and another browser or web page is refused.
- **Printer agent:** the print goes to the printer picked, with no message. A job OrcaSlicer's Multi-device tab
  sends to a given printer goes there, without the choice, and is booked under that printer's name. **Send**
  (upload only) and the Device tab stay on OrcaSlicer's own printer. If the target changes between
  OrcaSlicer's connection check and delivery, the plugin stops the job before uploading. Check the
  selection and try again.
- Each saved printer is its own Spoolman location, named after it (`<name> U1 T<n>`). Names are unique by that
  location: a second "Garage" is saved as "Garage 2", and the page says so (as it does for an address already in the
  list, which is not added again). A printer never shows, moves, clears or charges a spool
  located on another known printer's toolhead.

## Switch to the U1 Control tab after a print starts

Key `show_tab_after_print`, off by default; Automagic never turns it on. On, the U1 Control tab comes to the front once
a print starts on a U1 after OrcaSlicer's **Print**: through U1 Control's print bridge (two or more saved printers),
or through the printer agent (also when it prints a file already on the U1). **Send** without printing, a busy U1
that only stores the file or refuses it, and a print that fails to start leave the tabs as they are. A U1 printer preset that points straight at the printer (one U1, no printer
agent) never switches: OrcaSlicer uploads and starts that print itself, and U1 Control isn't told whether Print or
Send was pressed.

It needs an OrcaSlicer that lets a plugin page show its own tab
([OrcaSlicer#18131](https://github.com/OrcaSlicer/OrcaSlicer/pull/18131)). On older versions the setting is not shown
and nothing changes. It's under **Settings > Printing**.

## Experimental

**Settings > Printing > Experimental: less prime tower.** Everything here is off by default, in both modes, and Automagic
never turns it on. With all of it off, print setup, the status reading and the G-code are exactly as without it.

| Setting | Key | Default | Choices | What it does |
|---|---|---|---|---|
| Show what the prime tower costs | `tower_savings_hint` | off | on / off | Print setup shows the grams and time the tower of this print takes. |
| SwapLess: fewer tool changes | `experimental_swapless` | off | on / off | Offers SwapLess in print setup, off for each print. |
| Layers per colour at most | `swapless_batch` | 2 | 2 to 4 | How many layers of one colour are printed before the next tool change. |
| Clear distance between colours | `swapless_clear_radius_mm` | 35 mm | 25 to 120 | Layers where two colours stand closer than this keep their order. |
| Largest height difference | `swapless_max_dz_mm` | 1.2 mm | 0.1 to 2 | How much higher one colour may stand while another is printed. |
| Lift above the parts | `swapless_z_hop_mm` | 1 mm | 0.5 to 3 | How far above everything printed the toolhead travels between colours. |
| In-part prime | `experimental_inpart_prime` | off | on / off | Offers the in-part prime in print setup, off for each print. |
| Most extra filament per change | `inpart_prime_max_mm` | 3 mm | 0 to 3 | The limit of one prime, whatever the rest time. |
| Tower diagnostics | `towerless_diagnostics` | off | on / off | Times tool changes and offers the strip test. |

A number outside its limits is not saved.

### What the prime tower costs

The tower's filament is read from the G-code (Snapmaker Orca 2.4 and OrcaSlicer 2.5 or later). Its time is the number of
tool changes times a typical 13.8 s, or times the average measured on this printer once **Tower diagnostics** has timed
10 changes with a tower visit. When every filament of the print is plain PLA, print setup says that a test with the tower
off is worth a try. With Silk PLA, PETG, TPU or a similar filament it says to keep the tower. For anything it does not know
it shows the numbers only. The G-code is not changed.

### SwapLess

SwapLess prints 2 to 4 layers of one colour before the next tool change, where the parts of different colours stand far
enough apart for the toolhead to pass beside the taller one. Print setup shows a dry run of the file first: tool changes
before and after, merged groups of layers, and layers kept as sliced because parts are too close or a colour is too quick
there. It runs only when you turn it on for that print, and when you send it from the print setup window. Picking another
toolhead or printer makes the dry run again and turns both switches off.

**Layer time.** Printed colour by colour, a part's next layer starts as soon as its own toolhead is done with this one. The
slicer slows a layer down until it takes at least the filament's **Layer time** (`slow_down_layer_time`; 5 s when the
file does not say). So a group of layers is merged only when every colour in it takes at least that long on each of its
layers by itself, from its first to its last line, without the tool changes. This holds with the slicer's own slowing down
switched off as well. Small parts are often not merged at all for this reason.

The print needs the print sequence **by layer**, relative extrusion and the prime tower off. It is refused with
multiACE, with the smooth time-lapse, with pauses or custom G-code inside the print, when two filaments go to one
toolhead, for a tool change that is not the one of the U1 profiles (the purge macro at most once, right after the
change), for a filament setting it cannot read, and for any number or line break the printer could read differently. Any
other command the plugin does not know is refused too. The new file is then read back and compared with the original:
every printed line must be there once, unchanged, in the same order for its colour and in the same state (speed, fans,
temperature, retraction). No move may pass closer than the clear distance to anything higher that is already printed,
leave the 270 x 270 mm bed or go above the printer's height, lifts included. Nothing may be fed through a nozzle that
was not waited for. Each toolhead's retraction stays within the range of the original file throughout the print.
If the starting position of a move across the bed below the top of a printed part is unknown, the check refuses it.
Every heater and every toolhead's retraction ends as the slicer left it. A heater the slicer
switches off in standby is switched off, not kept warm. If anything is wrong the file is sent as sliced and the U1
Control tab says so; the in-part prime is left out too when both were on.

A changed G-code is printed once, by the print setup that changed it and within 10 minutes. A second print setup or a later
print of the same file is refused, also when the first upload failed: slice it again. The chosen U1 is asked again right
before the upload and right before the start, and gets neither when multiACE routes its filaments by then.

### In-part prime

After a tool change the first line of a filament that rested can be thin. The in-part prime feeds a little extra
filament at that spot, only when the first line is **sparse infill, internal solid infill or support**, never in front
of a wall or a visible surface. How much depends on how long the toolhead rested: 0.5 mm after 30 s, 1.5 mm after 2
minutes, 3 mm after 5 minutes, which is also the most the setting allows. The nozzle must stand still between the
change's own de-retraction and that first line; a change with anything else there is left alone, and so is one where a
macro leaves the nozzle's place unknown. Slice with **Print infill first** on, or few changes start inside the part.
With SwapLess on too, it runs after SwapLess. Print setup shows the filament fed per toolhead before and after. It has
the same needs as SwapLess. The check reads back each prime and its feed rate change. It expects a returning
toolhead that has just finished de-retracting and a hidden line immediately afterwards.

### Tower diagnostics

While the tab is open, tool changes of multicolour prints are timed from the status it reads every 2 seconds anyway.
Nothing extra is asked from the printer. The number of changes, median and average are kept for each printer and can be
cleared, for every OrcaSlicer window at once. Only one window times a given printer at a time. Resetting the readings
discards the change in progress too. One value can be 2 seconds off either way; the average over many changes
is what counts. A visit to the tower counts only behind a change that was timed; visits kept by an earlier test version,
which did not record that, are left out.

The **strip test** is one layer of short strips that shows how much of a line is missing after a tool change without a
tower, for each toolhead and rest time. It copies the start, the end and the tool changes from a print on the U1 that
uses all 4 toolheads with 0.4 mm nozzles and was sliced without a prime tower. The start, the end and the tool changes
must be those of the U1 profiles: a print with other commands there is refused, and so is a start that feeds filament
through a nozzle it did not wait for. No strip is printed hotter than that print's own setting for the same toolhead.
Before upload the plugin compares the start commands with the source print, allowing for the single layer and full
bed mesh. It checks the tool changes against the template, each extrusion and feed rate against the strip layout,
and the timing and temperatures of preheating and standby against the plan. The plugin reads the file directly
from the U1, so the strip test needs a LAN connection.

| Test | Strips compare | Time |
|---|---|---|
| Quick | the normal change and 2 mm extra filament | about 15 min |
| Second round | the normal change, 5 mm retraction, a later preheat, and both | about 30 min |
| Ooze | the normal change and toolheads parked 60, 30 and 0 °C below the printing temperature | about 50 min |

The file is stored on the U1 under a new name after a warning you must confirm. **It is never started.** Start it yourself on
an empty, clean bed and stay with the printer.

**Supervise every print that uses one of these features.** They change G-code in a way that is still being tested.

## Snapmaker Cloud (experimental)

Keep OrcaSlicer open. You can leave Snapmaker Orca closed or uninstalled. Turn on **Use Snapmaker Cloud**
(off by default) to reach your U1 outside your local network. Choose a printer after you sign in. If you upgrade
from a version that saved the printer without an account, choose it again once. Switching accounts or regions
requires a matching choice. Signing back in to the same account can reuse that choice.

**Your Snapmaker account.** Sign in with your email and password, or ask for a code by email and enter it. Pick
*China mainland* if your account is on Snapmaker's Chinese server. Then choose your U1 from the printers on the
account. The tab shows and controls that U1: status, temperatures, toolheads, pause, resume, stop, the emergency
stop, G-code, fans and lights, the Files tab's list, folders, renames and deletes, and printing a file on the U1.
Use a user preset with the U1 Control print bridge for OrcaSlicer's Print and Send. With automatic setup on, the
plugin can set up the bridge on an editable U1 preset. A preset still pointing at a LAN address cannot send a
cloud print through the print setup. The bridge uploads the file to Snapmaker's storage and the U1 fetches it.
If the server requests a multipart transfer, the plugin stops the upload. Use LAN for that file. The camera,
touchscreen view, file previews and file downloads also require a LAN connection.

- The password is sent to Snapmaker only as the one-way code Snapmaker's own sign-in uses, and never kept.
- The sign-in (access and refresh tokens) is kept in `snapmaker_account.json` in U1 Control's data folder, in your
  user profile (on macOS and Linux readable only by you). It is renewed on its own; when Snapmaker refuses it, U1 Control signs out and asks you to sign in again.
  **Sign out** deletes it.
- Tokens are never shown on the page or written to the log.
- Connections use TLS with certificate checks: Snapmaker's servers by the system's certificates, the cloud
  connection (AWS IoT, MQTT on port 8883) by Amazon's root certificate and the account's own client certificate.
- OrcaSlicer asks for permission to reach Snapmaker's servers the first time.

The status chip says whether the U1 answers through the cloud, or what's missing.

**While signed out**, the tab directs you back to sign-in. It does not look for Snapmaker Orca unless you turn on
**Allow read-only access through Snapmaker Orca**. This optional mode needs Snapmaker Orca open and signed in
on this computer. It shows status, temperatures, progress, time left and toolheads for the U1 selected in
Snapmaker Orca's Device tab. Every command
is refused with "Not available through Snapmaker Orca's connection". U1 Control reads Snapmaker Orca's local helper
on 127.0.0.1 (its lock file `snapmaker_control/data/snapmaker_control.lock`, `/api/health`, `/api/account`,
`/api/cache/all`), as described by [Snapmaker Orca's open source](https://github.com/Snapmaker/OrcaSlicer)
(AGPL-3.0). Snapmaker Orca's sign-in token is in that answer but is never kept or shown.

To use your LAN printer, switch off Snapmaker Cloud. The tab never falls back to another printer automatically.

## Profile overrides

To pin an exact filament preset for a tag, use **Change** on the toolhead card: the choice is kept in
`matches.json` and wins over the automatic one. `profile_overrides` is read once: U1 Control imports it into
`matches.json` the first time it matches presets and sets `overrides_migrated`; a key added or changed afterwards
is ignored. Keys are checked in this order and are not case sensitive; a key only counts when the preset exists.

```json
{
  "UID:04A1B2C3D4E5F6": "My PLA Black @Snapmaker U1",
  "SKU:10001": "Snapmaker PLA SnapSpeed @U1",
  "Polymaker|PLA|Matte": "Polymaker PLA Matte @Snapmaker U1",
  "Polymaker|PETG|": "Polymaker PETG @Snapmaker U1"
}
```

