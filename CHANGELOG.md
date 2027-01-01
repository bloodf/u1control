# Changelog

## [0.51.0] - 2027-01-01

### Fixed
- **Standby's corner move no longer fails on a printer with a G-code offset.** The U1 reports the carriage's
  `toolhead.position` in machine coordinates, offset included, so after a correct `G0 X5 Y5` the check read, for
  example, X5.07204 Y4.98383 and stopped with **Standby failed: corner move**, leaving the motors enabled. The check now
  reads `gcode_move.homing_origin` and `gcode_position` as well: the G-code position must be X5 Y5 and the machine
  position minus the offset must agree with it on X and Y, within the same 0.05 mm, with X and Y homed. A missing or
  unreadable value still stops Standby. The axis-limit check before the move now tests the machine target, X5 Y5
  plus the offset, and the move also needs the chamber light still off. Thanks to @AliTavsan for the readings and the
  fix (#304).
- **A question still waiting to open is cancelled like an open one.** While the previous question was closing, a new one
  waited unseen, and a printer change or a changed file could not cancel it, so it could open afterwards, for the
  wrong printer. It is now cancelled too; a page's own check cancels only its own questions, never an unrelated one
  such as the emergency stop.

### Added
- **Home XY and park** for the corner move. If X or Y is not homed, choosing **Standby and move to X5 Y5** now asks a
  second question, **Home X and Y?**, with a movement warning. **Home XY and park** parks any attached head, turns
  off heaters and light, homes X and Y (`G28 X Y`), waits with `M400`, reads the printer again and checks every
  Standby guard, the homing, the axis limits, heaters and light before the move. **Cancel** sends nothing. Without that
  answer Standby sends no homing command and skips the corner move, even when parking a head homed X and Y on its
  own, and **Put in standby** is unchanged. The
  answer is tied to the one-use Standby confirmation of an unhomed printer, so an old or altered request cannot home,
  and a printer homed or unhomed between the question and the command stops Standby before anything is sent. A failed
  homing stops Standby with **homing** named and the motors left enabled. If the printer does not report whether X and
  Y are homed, Standby does not offer the corner move and refuses a corner request before it parks a head or changes
  heaters or light; **Put in standby** still works. It uses the existing **Offer the corner move
  in Standby** setting, still off by default. Suggested and tried by @AliTavsan (#304).

Hardware limits: our tests use simulated printers only. @AliTavsan tested an equivalent local change on a real U1.

## [0.50.0] - 2026-12-31

### Added
- **Apply toolheads to project filaments automatically** (Settings > Mode, Expert; `project_auto_sync`). When it's
  on, the toolheads go to the project's filaments by themselves, the same as **Apply to project filaments**: when a
  project opens (the U1 Control tab doesn't have to be open), when the tab first sees the toolheads, and whenever what
  a toolhead holds changes, with or without an RFID tag. Changes that come together, like a tag read followed by the
  spool written to the head, give one sync. It overwrites the project's filament presets and colours, so it's off by
  default, in Automagic too; the setting's help says so. From @xtronets (#310).

### Changed
- An automatic sync (this one, or **Apply RFID tags to project filaments**) only applies a complete reading of the
  toolheads; on a project's opening, one read from the selected U1 after it opened. A status without the toolheads' filament records
  (`print_task_config`) doesn't end the wait. After waiting for another preset update and for OrcaSlicer's answer
  about Spooler's "Keep Slots Synced", the opening's sync checks the project, the U1, the setting and the latest
  complete reading again. Every automatic sync checks its setting and the U1 (on an opening, the project too) once
  more after reading the presets and the project's filaments, just before the first write; otherwise it writes
  nothing. The tab's automatic syncs run only while their own setting is on in the plugin, so one sent with an older
  config writes nothing. An automatic sync asks again before every write and stops as soon as the project changes (or
  its setting, the U1 or the plugin changes), during its reads or between two filament slots. A change of project is
  OrcaSlicer's ProjectOpened, and also its ProjectClosed and NewProject, so a new project, a silent load or a
  published 3MF, which open no project event of their own, stop it as well. Every wait is bounded. (#310)
- **Apply to project filaments** (the header button) also stops once the project changes during its sync: if that
  happens before its first write it says nothing was set and to sync again, and nothing lands in the new project. Its
  other checks, its answer and its 120-second wait are unchanged; it still needs neither the setting nor the U1 check.
  The Plugins menu's **Sync U1 toolheads to project filaments** is unchanged. (#310)
- Remaining risk, stated plainly: OrcaSlicer offers plugins no way to tie a preset write to one project, so a write it
  had already been handed when the project changed (a check passed, then its UI thread replaced the project before it
  ran the write) can still land in the new project, and with a colour or slot add still queued from an earlier call
  (below) more than one write already handed over can land there or finish after the stop. U1 Control now asks again
  once OrcaSlicer has answered (or raised), writes nothing more, and names the filament it stopped at and asks to
  check all the project's filaments, starting with that one, on the page and as an OrcaSlicer notification so it is
  seen without the tab; it names the project's change as the
  cause only after a project event, never after the plugin unloaded (then nothing is said). Leaving an untitled
  project with no objects sends no ProjectClosed, so a load, a silent load or a published 3MF from it can replace the
  project with no event at all. For that, every sync of the tab or of an opening also reads the project's filaments
  (each slot's preset and colour, and how many) again on OrcaSlicer's UI thread before and after each write: a change
  its own writes don't make, or a read that fails (OrcaSlicer busy, for example), stops it the same way, and so does a
  filament changed by hand during the sync. Once a write has been handed to OrcaSlicer, such a stop, between two
  writes too, names the filament of the last write handed over: it may be partly set (its preset but not yet its
  colour, for example) or set in the project now open, so the warning says the project's filaments changed or
  couldn't be read again and to check all the filaments of the project now open, starting with that one, never that
  another project opened.
  U1 Control neither undoes that write nor tries again. Before the first write such a stop writes nothing and says
  nothing in an automatic sync; the header button says it couldn't confirm the project's filaments, changed nothing
  and to check them and sync again (that the project changed only after a project event). A project whose filaments
  are the same as the first one's at that moment can't be told apart, and a change before the sync reads the project
  is a sync of the new one. A colour or slot add OrcaSlicer answered "running" or "blocked_by_dialog" for (its reply
  time ran out and the sync doesn't wait for the job) counts as handed over until the sync ends: if the project, the
  setting or the U1 changes before a later call, a stop names it (the last one, if several are queued) the same way
  (the project's change as the cause only after a project event), never "nothing was set" or silence, and the
  filament check takes its change as the sync's own whenever it lands. A stop during a later call, or seen by the
  filament check after one, names that later call's filament instead, while the queued one can still finish, in the
  project now open too: the warning names one filament, not every write at risk, so it always asks to check them all.
  There is no atomicity: writes already handed over aren't grouped, undone or tied to one project.
  OrcaSlicer's public API has no thread-safe project identity to check instead (`project_path` is UI-thread only,
  empty until saved and set together with ProjectOpened). (#310)
- The French texts of the plugin ship in the wheel without a second copy of their English keys, as the Czech and
  Russian ones already did; every text stays the same.

Hardware limits: tested with simulated printers only.

## [0.49.2] - 2026-12-31

### Fixed
- **Saving an edited toolhead keeps every colour of a multi-colour spool.** After a coaxial spool's colours were
  written to a head, the Edit form on its card and the print setup's Heads settings sent only the main colour
  (`FILAMENT_COLOR_RGBA`), and the firmware then kept that one colour, so Save silently dropped the others, even when
  nothing or only the vendor, type or subtype changed (reproduced with a simulated printer). Now a head showing several
  colours keeps them all unless you pick a colour: the write carries no colour parameter, so the firmware leaves the
  colours as they are. Picking a colour, the main one included, or another colour still writes that one colour. (#313)
- **Saving an edit that changes nothing writes nothing,** so the head keeps its pressure advance; the page says there
  was nothing to change. An official head is still written after you confirm overwriting it, and the edit refuses
  to write after a reading without the heads' records. (#313)

Hardware limits: tested with simulated printers only.

## [0.49.1] - 2026-12-31

### Fixed
- **Automatic spool links no longer write a stock toolhead, so they never reset its pressure advance.** In 0.49.0 a
  status read without the toolheads' filament records (`print_task_config`) became the reference for the next one, so
  an unchanged complete read looked like a filament change: T2 and T4 were written with `SET_PRINT_FILAMENT_CONFIG`
  without a question, and the firmware reset their pressure advance (reproduced with a simulated printer). Now only a
  complete reading of all four heads counts as a reference; a partial, missing or malformed one keeps the last good
  one, and a head whose filament presence alone flickers is no change. A real change on the printer links the closest
  Spoolman spool in Spoolman only and says that the head was not written and keeps its pressure advance. To write
  it, pick that spool again on the head's card: the link question asks first, and a head that already shows the spool
  is still not written. A manual link refuses to write after a reading without the heads' records, since that
  reading cannot show that the head already holds the spool. **Bind a spool when a toolhead changes** can be turned
  on again. Extended Firmware links (`SET_SPOOL_ID`, no filament write) are unchanged. (#313)
- **Saving an edited toolhead asks before it resets pressure advance.** The Edit form on a toolhead card and the print
  setup's Heads settings write the same command, so an untagged head now asks first too (a tagged one already asked),
  and the plugin refuses an edit the page did not confirm. (#313)

Hardware limits: tested with simulated printers and Spoolman only.

## [0.49.0] - 2026-12-31

### Added
- **Standby can move the empty carriage to X5 Y5**, the corner the stock U1 print end uses. It is off by default:
  turn on **Settings > Printing > Standby > Offer the corner move in Standby**. Each Standby then offers
  **Standby and move to X5 Y5** beside **Put in standby**, with a movement warning. After parking and turning off the
  heaters and light, the plugin reads the printer again and moves only if all four heads are docked, the heaters are
  off, X and Y are already homed and X5 Y5 is inside the reported axis limits. It never homes for this move: unhomed
  X or Y skips it and says so. It waits for the move with `M400`, reads the printer again and checks the position
  before it releases the motors. Anything else it cannot read stops Standby and names the step (corner move).
  Thanks to @AliTavsan for the request and the hardware trace. (#311)
- **Multi-colour spools keep every colour on a stock U1.** Linking one coaxial multi-colour Spoolman spool (2 to 5
  colours, direction coaxial) to a toolhead writes all its colours side by side (`COLOR_NUMS`, `COLORS`,
  `MULTI_MODE=0`), so the touchscreen shows them all. Single-colour, longitudinal, forced (RFID or official) and
  Extended Firmware links are written as before. Thanks to @AliTavsan for the report and the tested command. (#313)

### Changed
- **Linking a spool asks before it resets pressure advance.** The firmware resets a toolhead's pressure advance on
  every filament write, so the link question now says so, and the plugin refuses a manual link the page did not
  confirm. A toolhead that already shows the spool (vendor, material, subtype and every colour) is not written again,
  so its pressure advance stays. Correction: this confirmation covers manual links only. Automatic links are not
  asked, and they can write a toolhead and reset its pressure advance after a partial status even without a filament
  change, so the earlier claim that such a change had already reset it was wrong. See the notice in #313
  (https://github.com/bloodf/u1control/issues/313#issuecomment-8244301299); 0.49.1 fixes it. (#313)

### Fixed
- **Standby is no longer "Unavailable: busy" on a U1 without multiACE.** Moonraker can answer the ACE fields with
  every value empty on a printer that has no ACE. The plugin now accepts that empty answer only when the printer's own
  object list is valid, names `print_stats` and does not name `ace`. The Dashboard reuses that answer for 30 seconds;
  the Standby command asks again at every step. A failed or unclear list, an ACE that is listed or reports any value,
  or an answer of another shape keeps Standby blocked. Thanks to @AliTavsan for the report and the object-list
  check, and to @mratulsingh09 for the first fix proposal. (#311, #312)

Hardware limits: the corner move, the ACE check and the multi-colour write have been tested with simulated printers
and Spoolman only. The commands follow the Snapmaker U1 firmware source (`print_task_config.py`, `toolhead`) and the
hardware results reported in #311 and #313.

## [0.48.0] - 2026-12-29

### Added
- **French.** The page, the print setup, OrcaSlicer's Print dialog messages, errors and notices are in French, with
  OrcaSlicer's French terms (tête d'impression, buse, plateau, profil, bobine, filament, timelapse). U1 Control follows
  OrcaSlicer's language when it is French (fr_FR, fr_CA and other French variants), or pick **Français** under
  **Settings > General > Language & appearance > Page language** (in French: **Paramètres > Général > Langue et
  apparence > Langue de la page**). Corrections from French speakers are welcome.
  Thanks to orca_a8506d6621 on Orca Cloud for asking.

### Changed
- Shared Orca UI foundation 6.2.1: French and Italian labels for its controls, overlays that stay usable when the
  window is resized, and the foundation's filament matching, plugin mesh and page message fixes.
- Filament preset matching: a plain spool no longer gets a filled (-CF, -GF, ESD) or Support preset, and takes the
  plain preset over a Translucent, Benchy or Galaxy one. A plain Snapmaker PLA or PLA+ spool gets Snapmaker PLA, a
  plain Snapmaker PETG spool gets Snapmaker PETG, and NYLON gets Generic PA.
- Numbers, dates and times use a no-break space where the language's format asks for a narrow one, which the page
  font does not have. Grams on a toolhead card follow the page language like every other number.

## [0.47.0] - 2026-12-28

### Added
- **Standby** on the Dashboard leaves an idle U1 online. Confirm a clear path before parking a toolhead.
  It turns off heaters and the chamber light, waits for motion after parking and before releasing enabled motors,
  and checks the release. It checks for an idle printer at each step. The Dashboard shows **Parking…**, **Cooling**
  or **Ready** and names any failed step (park, heaters, light, motors or state). (#304)

  Hardware limits: Standby has been tested with simulated printers only, not on a real U1. Parking can home the
  printer. The checks follow the Snapmaker 2.2.0 firmware source; another firmware build can report a reading
  differently, and a missing or inconsistent reading blocks Standby or stops it before every step is done. The
  firmware keeps control of the cooling fans, and parts can still be hot when the Dashboard shows Ready.

### Fixed
- Tower diagnostics time each tool change in one window per printer. Resetting the readings also discards a change
  in progress. The strip test checks the start and tool change commands, extrusion, feed rate, temperatures
  and the exact path of each strip before upload. (#289)
- SwapLess checks blind travel below printed parts and the full range of retraction on each toolhead. The in-part
  prime check rejects extra or misplaced primes. Print setup shows when a failed SwapLess check also rules out the
  in-part prime for that print. (#290)
- A file sent to a busy U1 no longer looks as if it will level the bed when it is started later. The print setup showed
  **Auto bed leveling** ticked but greyed out, yet a busy U1 refuses the print options and the file keeps neither them
  nor the toolhead mapping. The U1 firmware also turns them off when a print ends. On a busy U1 the print setup now
  shows them unticked, keeps your saved choices for when the U1 is idle, and says how to set leveling later. **Print**
  on the Files page and **Print again** no longer say the print options stay as last set: the question shows what the
  U1 reports for **Auto bed leveling** and offers **Printer print options**, which starts nothing and opens
  **Settings > Printing > Printer print options**. Turn on **Auto bed leveling** there, then start the file again.
  A print setup confirmed while it showed the U1 busy never sends the options or starts the file, even if the U1 is
  free by the time the file goes out: through the print bridge or to another saved printer the file is stored and
  never started. With multiACE head preflight enabled, this requires the bridge, which skips preparation. The same
  holds when the U1 is busy only at the check right before the send. The bridge also keeps busy resends stored.
- A busy U1 gets nothing when the printer preset points straight at it. OrcaSlicer uploads that file itself without
  telling U1 Control whether you chose **Upload** or **Upload and Print**. The latter could start the file if the U1
  became free during the upload, without the print setup's options or toolhead map. The window explains the refusal.
  OrcaSlicer asks you to send the file again when the U1 is free. With two or more saved
  printers, U1 Control's print bridge stores a file for a busy U1 and never starts it. The printer agent refuses
  **Print** on a busy U1. Its **Send** only stores the file. Exporting the G-code to a file is not affected.
  Keep **Use 3MF instead of G-code** off in the printer preset. With it on, OrcaSlicer skips U1 Control for a send
  straight to the U1. U1 Control does not change that option.
  Tested with simulated printers only. Thanks to hiimrobin on Orca Cloud for the report.
- **Print** in Files and **Print again** recheck **Auto bed leveling**. A changed or missing reading
  blocks the start. Check the setting and confirm again.
- Uploading through the bridge or forwarding to another saved printer leaves the machine's options and toolhead
  map alone. For immediate printing, the ordinary bridge applies the choices after upload and verifies them
  before starting. The ordinary print setup is valid for one upload and expires after ten minutes. Slice again
  for a fresh setup. A direct upload to an idle U1 still applies the options before OrcaSlicer takes over, even
  for **Upload**.
- Changing multiACE preflight or switching ACE modes after print setup requires a new setup. The bridge and
  printer agent check the reported print options before starting a prepared print, including bed leveling
  with preflight enabled. They verify which heads will unload filament. Deselecting all heads for flow
  calibration turns it off even if the U1 remembers a previous selection.
- The bridge keeps the confirmed destination and storage-only instruction even when later processing adds
  comments. It refuses ambiguous routes and reformatted setup markers, including changes to spaces or tabs.
  A file changed during multiACE setup needs a new confirmation. Changes to preflight settings saved in another
  OrcaSlicer window can also stop a print. The bridge and printer agent recheck these settings before sending
  commands and before starting. A partial map that swaps toolheads or a reported set of active extruders that
  disagrees with the applied map blocks the start.
- Snapmaker Cloud on Windows: a request the U1 leaves unanswered marks it offline even when its last message arrived
  on the same reading of Windows' coarse clock as the request.
- Camera on Windows: closing the camera of a U1 that has stopped sending pictures frees its connection at once. It
  was held for up to 10 s.
- The wheel now carries the MIT licence of Orca UI Foundation, which provides the plugin mesh, the setup guide, the
  filament matching module and the page's shared parts, as `Orca-UI-Foundation.txt` in its `.dist-info/licenses/`
  folder, next to `LICENSE`, `NOTICE.md` and the notices of the page's libraries. 0.46.0 shipped without it. The build
  stops when that licence or the page's notices are missing.

### Changed
- The plugin tab, store tile and release artwork use the new U1 Control icon. The integration diagrams
  also show the new Spooler icon.

## [0.46.0] - 2026-12-28

### Added
- Experimental, all off by default and never turned on by Automagic (Settings > Printing > Experimental). Supervise every
  print that uses them:
  - Print setup shows the filament and time the prime tower of a print takes, and whether a test without it is worth a
    try for the loaded filaments. (#288)
  - Tower diagnostics time the tool changes of your prints from the status the tab already reads, and create a strip
    test that shows what is missing after a tool change without a tower. The test is stored on the U1, never started.
    (#289)
  - SwapLess prints 2 to 4 layers of one colour before the next tool change where the parts stand far enough apart,
    and the in-part prime feeds a little extra filament after a tool change where infill or support hides it. Each is
    chosen per print after a dry run, and a file that does not pass the safety check is sent as sliced. (#290)

  The checks behind them are strict: every move of a changed file stays on the 270 x 270 mm bed and under the U1's height,
  arcs along their whole curve; what is printed stays an obstacle to the end of the print; nothing is fed through a nozzle
  that was not waited for; and only the tool changes of the U1's own profiles are copied. SwapLess leaves layers alone where
  a colour takes less time than its filament needs to cool. A changed G-code is printed once, by the print setup that
  changed it; the chosen U1 is asked again right before the upload and the start, and gets neither when multiACE routes its
  filaments by then.

  Based on [otisz22/u1-towerless](https://github.com/otisz22/u1-towerless) (MIT).

### Fixed
- With two or more U1 printer presets of different nozzle sizes (Spooler then labels its presets "Snapmaker U1 0.2",
  "Snapmaker U1 0.4"), **Apply to project filaments** and the printer agent's tray profiles now use the linked
  spool's own Spooler preset for the selected printer's nozzle. Before, the first nozzle label was taken; its preset
  doesn't suit the selected printer, so a colour guess took its place and could pick another preset of the same
  vendor, material and colour (a Sunlu PLA+ 2.0 HS spool came up as Sunlu PLA Matte). Thanks to @rando-calrissian
  for the report and the diagnosis. (#296)

## [0.45.0] - 2026-12-24

### Added
- Restart firmware: after an emergency stop the Dashboard's job card offers **Restart firmware**. It asks first, then
  brings Klipper back so the printer is ready again, without going to the printer's screen. It is refused while a
  print runs.

### Fixed
- An emergency stop during a print no longer leaves the job shown as printing or paused. Klipper's shutdown (or error)
  state now takes the place of the stale print state: the job card, the app bar and the Printers tab show
  **Shut down** with Klipper's message, Pause, Resume, Cancel and Print again are no longer offered, power-loss
  recovery is not offered while Klipper is shut down, and a Cancel that reaches a halted printer says to restart the
  firmware instead of failing. The Spoolman usage of a print stopped this way is recorded as failed. Thanks to
  @bugsybruno for the report.

## [0.44.1] - 2026-12-24

### Fixed
- AI assistants: the camera snapshot on the official firmware is a current picture. It could be the last picture of
  the camera's previous run, hours old.

## [0.44.0] - 2026-12-23

### Added
- ForgeU1 support. [ForgeU1](https://github.com/bloodf/ForgeU1) ([forgeu1.vercel.app](https://forgeu1.vercel.app))
  is the recommended U1 firmware for full sync between the printer and U1 Control. U1 Control recognises it by its
  capabilities answer (`brand`, `fork`), by `-forgeu1-` or `-bloodf-` in the version, or by its project page, and
  Settings > About > Requirements names it next to the version. Each part below is used only where the printer
  lists it:
  - Print scheduler: a scheduled start from print setup is kept by the printer, through a restart, with an optional
    bed preheat. The job card shows the armed start, a missed start and a way to cancel it.
  - RFID Studio: inspect a toolhead's tag and write an OpenSpool record filled from the linked Spoolman spool.
  - SpoolLink, which links a spool to a toolhead on the printer itself; a USB camera next to the internal one;
    camera controls; and a remote screen that may be view only.
  - Chamber soak and night mode (on, off or every night) in the Controls widget; pause at a chosen layer in the job
    card.
  - AI defect checks: detector state, spaghetti, foreign object and nozzle clump checks, sensitivity, and a check on
    demand.
  - Quick reprint with the printer's own check first; differences are listed before you start anyway.
  - Hardware health (storage wear, memory, electronics temperatures, firmware layer, tool changes) with a Dashboard
    alert, and calibration in Settings > Printer: Smart Flow, Input Shaper graphs, Phase Stepping and an Adaptive PA
    sweep.
  - The newer firmware data shape: nested status sections, per-setting print safety, optional inputs, the
    firmware's own actions and downloads, the purifier exhaust lock, the mainboard temperature and gradient spools.

### Changed
- The firmware link and setup steps now point to ForgeU1, and say that paxx12 U1 Extended Firmware and the stock
  firmware keep working.
- The stock firmware and paxx12 U1 Extended Firmware work as before: a printer that doesn't answer the capabilities
  request is asked nothing new.

## [0.43.0] - 2026-12-23

### Added
- When a print finishes while OrcaSlicer is closed, U1 Control can now record its filament use in Spoolman for you.
  Under **Unconfirmed filament use**, choose **Record in Spoolman** on the entry. If no spool was linked to that
  toolhead, pick the spool first; the one on that toolhead now is listed first. U1 Control asks you to confirm,
  sends the use once, and the entry moves to the recent list as recorded in Spoolman. Spooler's statistics show the
  print too.
- Uses whose Spoolman update was tried and may have gone through (Spoolman didn't answer, OrcaSlicer closed during
  the call) are still never sent again. Check them in Spoolman and mark them as checked, as before.

## [0.42.2] - 2026-12-21

### Fixed
- The Heads choice for dynamic flow calibration no longer stays hidden, and a print no longer calibrates every head
  instead of the ones you picked, on a U1 whose G-code help leaves out `SET_PRINT_PREFERENCES` (#279). U1 Control now
  also reads the printer's full command list, over the local network and Snapmaker Cloud. Thanks @AliTavsan.

## [0.42.1] - 2026-12-19

### Fixed
- On a new install, the setup guide finds your U1 and saves the address you type. Both failed with "'NoneType' object
  has no attribute 'save_config'", and Settings kept failing until OrcaSlicer was restarted.
- If the plugin's storage folder isn't available yet, settings are kept in memory and saved once the U1 Control tab
  has loaded.
- Searching the network or choosing a printer no longer fails when another OrcaSlicer window is saving settings at
  that moment and the address can't be remembered for the next start's network permission.

## [0.42.0] - 2026-12-18

### Added
- Live camera at up to 30 fps with Extended Firmware: the page plays the camera's H.264 video itself, at the rate the
  firmware is set to. For 30 fps choose `1080p30` under Settings > Printer > Firmware. Where the video can't
  play, you get the firmware's MJPEG stream, then single pictures. No ffmpeg is needed and OrcaSlicer asks for no
  new permission.
- The camera frame rate setting offers 30 fps again. It limits single pictures and MJPEG, not the video. The official
  firmware still renews its camera picture only about once a second, whatever you choose.

### Changed
- The camera no longer slows to 2 pictures a second while nothing prints, and it runs apart from the status updates.
- The internal camera's resolution can be changed during a print: it restarts only the camera service.
- OrcaSlicer's Device tab shows Extended Firmware's camera as a moving MJPEG stream instead of single pictures.

## [0.41.0] - 2026-12-16

### Changed
- The page now uses shared UI (`@orca-plugins/ui-foundation`) 6.0.0, built on Tailwind CSS 4 and Reka UI in place
  of PrimeVue. OrcaSlicer's web view must be **Chrome 111, Safari 16.4 or newer**.

### Fixed
- Use Snapmaker Cloud with Snapmaker Orca closed. The separate read-only view now needs an explicit opt-in.
  Choose your U1 once after upgrading to bind it to your account and region. The plugin blocks stale uploads
  and stops a cloud print setup that would send to a LAN preset. It checks storage addresses before transfer.
- Cloud transfers and print commands keep the printer and sign-in you selected. If another window
  changes the connection, choose the printer again. After signing in again, repeat print setup for queued jobs.
- Set & Send 1.0.12 and U1 Control register two identical names (#266). Under Settings > Printing,
  you can hand both to the other plugin. Save and restart all windows before activating it.
- A pending automatic setup change now checks the selected process and setup choice before writing.
- Switching printers stops a batch before the next file move or deletion. Print and Print again ask
  you to review a changed toolhead map before proceeding. Replaced files and time-lapses get fresh previews.
- Files protects a printing or paused job and its parent folders from deletion, moves and renames.
  You can still download the active file and manage other files.
- Switching printers clears pending spool reads, link changes and preset suggestions. A late response
  can no longer undo a newer choice or leave the new printer waiting.
- Printer search keeps a typed API key only for the same visible connection prompt. Screen readers
  identify each action by printer and address. Edits made while saving settings stay in the form.

### Added
- Scheduled start in print setup: **Print now**, **At date & time** or **After delay**, up to 72 hours. It turns
  off active heaters and writes the wait into the G-code, so this computer can be turned off and stock firmware is
  enough; nothing heats or homes before it ends, and you can cancel any time
  ([#266](https://github.com/bloodf/u1control/issues/266)).
- Confirmed stock-firmware filament deductions provide local receipts to compatible Spooler versions
  for Statistics without a second weight change ([#270](https://github.com/bloodf/u1control/issues/270)).

### Documentation
- Clarified when print setup opens and [how to check for a capability collision](docs/features.md#troubleshooting-a-capability-collision)
  without changing saved process presets ([#266](https://github.com/bloodf/u1control/issues/266)).

## [0.40.0] - 2026-12-14

**Please test**
- With Spooler installed: open the Spools tab. It shows Spooler's stock with its low-stock and use-first marks, and
  in a second OrcaSlicer window it no longer says Spooler runs "in another window". Link a spool to a toolhead in U1
  Control: Spooler's tab shows the change at once.
- Print through Snapmaker Cloud: a normal print still starts; if the U1 can't fetch the file, the upload fails within
  about 20 s with the U1's reason instead of waiting 15 minutes.
- Settings > Connection & Spoolman: the "Mirror loaded spools to Spoolman location" switch works in Automagic too.
- Files > Print on a U1 that still holds a toolhead map from an earlier print setup: the question shows the map.
- Rename the printer in Settings: its spools' Spoolman locations follow the new name.
- Several OrcaSlicer windows with several saved U1s: Print works from the second window too.

### Changed
- Shared UI (ui-foundation) 5.27.0; the bundled filament matcher no longer carries the unused Open Filament
  Database client (U1-078).
- **`profile_overrides` is documented as what it is: imported into `matches.json` once.** To pin a preset, use
  **Change** on the toolhead card (docs/settings.md, README, README.pt-BR; Fable review U1-022).
- **Docs match the product.** SECURITY.md, the README privacy text and the Orca Cloud description now say what the
  opt-in Snapmaker Cloud mode contacts, and list the print bridge, printer search, Snapmaker Orca's local helper and
  the AI assistant operations. README, features, settings and architecture docs use the page's current menu names,
  and describe the Printers tab, the setup guide, all print options and every setting. The Portuguese README has
  caught up with the English one (Fable review U1-018, U1-021, U1-065, U1-066, U1-073, U1-074). CONTRIBUTING, the release notes and the image
  manifest no longer carry stale statements (U1-092, U1-094). German, Spanish and Portuguese texts use one register
  and one word per thing (U1-067).
- **Every Python file in the plugin stays under Orca Cloud's 150 kB review limit.** `plugin.py` is split into
  `plugin.py`, `plugin_bridge.py` (print bridge and print setup), `plugin_agent.py` (printer agent) and
  `plugin_scripts.py` (scripts, Spooler reads, preset matches), and the multiACE texts left `i18n_text.py` for
  `i18n_text_multiace.py`. Same behaviour; the build and the tests now refuse any module over 150 kB (U1-003).
- **Snapmaker Cloud: a fetch the U1 gave up on is no longer taken for a finished upload.** Print through the cloud
  waited for the U1's download status to leave "downloading", so a fetch that failed half-way, with an older file of
  the same name on the U1, reported success and printed the old file. The upload now counts as done only when the U1
  says so or the file was written again; the U1's own failure notice ends the wait at once with its reason, and a U1
  that stopped without a notice is given up on after 20 s instead of 15 minutes (U1-002, U1-006).
- **Snapmaker Cloud: connection failures are said in your language.** The broker's and the network's errors (no
  internet, no answer, a refused or failed secure login) are short translated reasons; the raw text goes to the log
  only, and the log names the broker, not the printer (U1-051).
- **Snapmaker Cloud: smaller fixes.** Signed out with no Snapmaker Orca around, the chip points at the sign-in below
  (U1-019); Snapmaker Orca's connection file is asked for at load only while no account is signed in (U1-053); a
  topic map in the broker login is used (U1-054); OrcaSlicer shows upload progress during the cloud upload, and an
  answer asking for a multi-part upload says so plainly (U1-055); a damaged expiry in the account file renews the
  sign-in instead of failing every call (U1-088); the local Snapmaker Orca connection follows no redirect, storage
  addresses are cut out of the U1's error text, and the log no longer carries the serial number in a topic (U1-089).
- **Release workflow: the code that builds and tests the wheel no longer holds the release rights.** A read-only
  `build` job runs npm, the tests and the wheel build; a separate `publish` job downloads the wheel, checks
  `SHA256SUMS`, attests, attaches it to the release and posts it to Orca Cloud, running no npm, Node or Chrome. The
  GitHub token is set only on the steps that call `gh`. Every GitHub Action is pinned by commit, and Renovate keeps
  the pins current (it now also handles action updates alone; Dependabot is gone) (U1-020, U1-096).
- **CI, the release workflow and the local validation check every generated file after the page build**, not only
  the page: the vendored foundation modules and images may not drift either (U1-076).
- **Privacy check** also looks for Windows home paths, private keys, GitHub and JWT-like tokens and MAC addresses;
  given a commit range (`sh scripts/check-privacy.sh origin/main..HEAD`, as the Privacy workflow does) it reads the
  commit messages too and lists the binary files the range adds or changes for a look by hand (U1-057).
- The mesh entry names the ui-foundation version the plugin is built with; the page build writes it (U1-092).
- Ten unused Python texts are gone, and a test keeps every text in use (U1-091).
- Tests: none reaches the network beyond this machine (a guard fails any test that tries), no test runs twice, and
  the Device tab test that waited 106 s takes a few (U1-075, U1-095). The bug form lists Snapmaker Cloud, multiACE,
  several printers / print bridge, printer agent and AI assistants (U1-096).

- **Release: a GitHub release becomes "latest" only after its wheel is attached and Orca Cloud took it**, and a re-run
  of a publish that already reached Orca Cloud sends nothing again. Releases are created as pre-releases
  (docs/release.md; U1-077). The release checklist asks for the manual three-OS CI run when a release touches paths,
  locks, sockets or permissions (U1-024) and for the PrimeUI licence renewal before August 2027 (U1-090).
- **Settings > Printing: the print setup note says it is added again after OrcaSlicer's Discard** (U1-029).
- **Spooler contract: how peers compare printer addresses** (host and port when both give a port, else host only;
  several printers on one host publish their ports), as Spooler #215 does.
- **docs/roadmap.md lists the follow-ups chosen for later** (U1-011, U1-026, U1-064, U1-068, U1-072).

### Fixed
- **OrcaSlicer's own U1 printer preset with no address now gets a notice with the address to type.** U1 Control
  still never changes a system preset, but it no longer stays silent while Print is greyed out, and the setup guide's
  Print and Send row is no longer green for it (Fable review U1-008).
- **Changing Settings > Printer name moves the spools' Spoolman links**, as renaming a saved printer does. When the
  move fails (Spoolman away), either way, a notice says to link the spools again instead of only a log line (U1-028).
- **Print setup and the preset address are offered again after OrcaSlicer's Discard.** A written change is planned
  again on the next preset selection; only a failed write is not retried in the session (U1-029).
- **Expert mode no longer rewrites the printer preset when a U1 moves to a new address**: a notice gives the new
  address instead, as for a preset without one (U1-030).
- **A U1 known only from its printer preset joins the saved printers** (named after the preset) before the preset
  is pointed at the print bridge, so the print setup still offers it (U1-032).
- **The first cloud Print or Send while OrcaSlicer asks for the storage host says what to do**: "Allow the request
  OrcaSlicer shows, then send again" (U1-052).
- **Sliced G-code no longer carries the printer's address or the cloud U1's serial number.** The bridge's route line
  now holds an opaque id (an HMAC of the address under the bridge key) that the bridge resolves against the saved
  printers and the chosen cloud U1; an unknown id is refused as an unknown address was. Files made by earlier
  versions still route (U1-056).
- **Spoolman location mirror: its own switch in Settings > Connection & Spoolman, used in both modes.** It was an
  Expert-only automation, so in Automagic it never ran; a choice made earlier in Expert mode is kept (U1-021).
- **Spoolman location mirror: the first synchronization is retried when Spoolman does not answer at first** (still
  starting, asleep), instead of waiting for the next toolhead change (U1-045).
- **Several printers: a removed or renamed printer's spools no longer show as linked on every printer left.** With
  two or more known printers, only the plain names "U1" and "Snapmaker U1" link a spool to any of them (U1-011).
- **Files > Print and Print again: a toolhead map the U1 still holds from an earlier print setup is shown in the
  question** ("T1→T3, T3→T1") and the print starts only on that confirmed map, never silently (U1-039).
- **A saved printer that follows its serial number to a new address is always said** ("Garage is now at
  10.0.0.8"), also when the search ran from the setup guide or Print and Send (U1-044).
- **AI assistants: a camera picture needs AI control Pause and cancel or Full**, not Off. The picture comes back in
  the reply and is saved in `~/Downloads/u1control` only with `save: true` (U1-049).
- **Edit and print setup's Heads settings show and keep a head's filament type that is not one of the 14 offered**
  (PPS, PA-GF, a third-party tag's name) (U1-062).
- **Printer screen: the remote says it needs a mouse or touch** (U1-069). The features guide says the Extended
  Firmware card's texts stay in English except in Czech (U1-068).
- **Spooler's stock and link changes work again with both plugins on the plugin mesh.** U1 Control now reads
  Spooler's stock (low-stock and use-first marks included) and its Spoolman from Spooler's mesh entry, so the Spools
  tab no longer falls back to its own read, a second OrcaSlicer window no longer says Spooler runs "in another
  window", and Spooler sees a bind or unbind made in U1 Control at once. The joint tests now run against Spooler
  v0.42.0 and with both plugins on the mesh (U1-001, U1-004, U1-005).
- **Extended Firmware location mirror: manual Spoolman locations survive unrelated toolhead changes.** Changing the
  spool in one head no longer rewrites the location of a spool that stayed in another head, so a location you edited
  by hand stays. Duplicate spool ids on several heads are left alone instead of alternating, incomplete printer
  reports are not read as unloads, and retries after a Spoolman outage stay bounded and never undo a later manual
  edit (follow-up to GitHub #253, #254).
- **multiACE preflight: spool selection and colour tolerance now apply in Automagic mode.** They were Expert
  settings, so Automagic always used Auto and Exact even with the preflight turned on. Both now sit under the
  preflight switch in Settings > Printing and are used in both modes; a choice made earlier in Expert mode is kept
  (GitHub #259, thanks @Veisen).
- **Settings: a switch saved on its own keeps what is typed elsewhere.** Turning Snapmaker Cloud on or choosing its
  printer no longer resets an unsaved Spoolman address, printer name or automation draft (U1-013).
- **Switches and selects show the printer's value again when a change fails or is cancelled**: the light, printer
  options, AI assistant level, Snapmaker Cloud switch and printer, and the spool in Print setup > Heads settings
  (U1-014).
- **Print setup: Escape closes the "More settings" menu without cancelling the print setup** (U1-015).
- **Printers tab: a poll that fails after cards were shown says the cards are not updating, and since when** (U1-058).
- **Files: Print, its menu item and opening a file (double-click, Enter) follow one rule**: off while the U1 is busy,
  unreachable or read-only through Snapmaker Cloud, and opening a file then asks nothing (U1-059).
- **Dashboard: switching printers closes the several-heads picker and drops speed, cover and fan drafts**; the
  console marks where the other printer's lines start, only heads that can still go are sent, and the confirmation
  names the printer (U1-060).
- **"Finishes" and "last seen" times show the date when it is not today** (U1-061).
- **Extended Firmware card reads the settings again after Apply or an action**; a failed Apply shows the value in
  force again (U1-063).
- **Small page fixes**: the bed mesh is read again only after a mesh was probed or for another printer, a typed fan
  speed is kept within 0-100 %, the printer's input pattern is checked by the printer only, the Snapmaker Cloud
  fallback texts are translated, an e-mail address with "$" shows as typed, and the signed-out Snapmaker Cloud chip
  is neutral, not a warning (U1-093, U1-089, U1-019).
- **A second OrcaSlicer window prints through the first window's bridge.** It no longer says the bridge is not
  running and to restart OrcaSlicer; when another program holds port 8766 it says so (U1-007).
- **A second Print of the same G-code sends the toolhead map and print options again.** The U1 clears them when a
  print ends; the print setup now notes what it sent and sends it again on a second pass, never into a running
  print (U1-012).
- **A bridged Print stays stored when the U1 was busy at print setup.** If the U1 frees up before the upload, the job
  is not started on the U1's own map; print it from Files (U1-026).
- **The setup guide never sends the old API key to another printer.** Picking a different address clears the key,
  or uses the saved printer's own (U1-027).
- **Editing a saved printer's address moves the printer preset too** (U1-031).
- **multiACE switched on or off while the print setup is open** now changes the map the print uses, and the window
  is told even without saved printers (U1-033).
- **The bridge's multiACE work copy goes to the jobs folder,** which is cleaned at load (U1-034).
- **"Sync U1 toolheads to project filaments" says "Couldn't update the project filaments"** instead of a raw error
  (U1-035).
- **Resetting a remembered preset no longer creates a `spooler` folder** when Spooler is not installed (U1-048).
- **The multiACE preflight hint no longer says its settings are in Expert mode** (U1-071).
- **The deferred multiACE print setup no longer fails when another window holds the settings** (U1-079).
- **A refused printer-agent connect stops the previous printer's status updates** (U1-080).
- **A linked user preset that can't be read is read again** instead of being remembered as unreadable (U1-081).
- **U1 Control follows OrcaSlicer 2.5.3's language** (`app_info()["language"]`; ORG-001).
- **A printer saved as `ip:7125` (or that first answered on :7125) keeps its Extended camera, remote screen and
  Firmware tab.** Those pages are asked on the U1's web server (port 80), and a port the plugin settled on is tried
  again from the start once it stops answering (U1-009).
- **Pause, Resume and Cancel wait up to 60 s for the printer's macro** instead of 5 s (3 s from the Printers tab);
  when no answer comes, the message says the printer may still be doing it (U1-010).
- **The print ledger's lock is let go when the plugin unloads**, so a fresh load in the same OrcaSlicer can book
  prints again (U1-016).
- **multiACE preflight skips empty or unlabelled slots** instead of refusing every print, and compares colours on
  their first six hex digits, so an `#RRGGBBAA` project colour passes (U1-017).
- **One oddly shaped field in the printer's status no longer turns the tab "offline"**; a failing Spoolman follow,
  location mirror or ledger step is a notice and the status goes on (U1-036). The Device tab status takes a layer or
  multiACE number that is not a finite number as 0 (U1-084).
- **A dropped connection during a screen tap, swipe or Firmware setting gives the usual translated reason**, not
  urllib's own text (U1-037).
- **Printers tab: one printer's odd file metadata gives one offline card**, the others still show (U1-038); printers
  removed from the list are forgotten (client, API key, camera choice) (U1-085).
- **Settings survive a power cut during a save**: the file is on disk before it replaces the old one, and the last
  good file is kept as `settings.json.prev` and read when the live one is damaged (U1-040).
- **Saved printer addresses are checked when the list is saved** (an entry that is not an address is left out and
  logged), and `ip`, `ip:80` and `ip:7125` count as one printer (U1-041).
- **Automatic spool follow also runs when Spoolman is reached through the printer's Moonraker** (U1-042).
- **Sending a file again while its earlier copy prints keeps the running print's record**: it is booked with its own
  filament use, and the new copy is not tracked (a notice says so) (U1-046).
- **Printing a staged multiACE copy again says what it is** ("send the job again from OrcaSlicer") instead of
  claiming the slots changed (U1-047).
- Small fixes: backslashes and `#` are replaced in Spoolman names sent to Klipper (U1-082); the log keeps each
  repeating failure quiet even when two alternate (U1-083); the peer window's state detail is translated (U1-085);
  odd thumbnail metadata no longer fails a Files folder listing (U1-086).

## [0.39.1] - 2026-12-12

**Please test**
- Extended Firmware with Spoolman: switch Settings > General > Mode to Expert, then turn on "Mirror loaded spools to Spoolman location
  (Extended Firmware)" there (it is an Expert setting; Automagic keeps it off), then scan a spool into a head or change it on the touchscreen. Spoolman shows that spool at
  "<printer name> T<n>", the spool that left the head loses that location, and a spool you moved by hand stays put.

### Added
- **Extended Firmware: mirror loaded spools to Spoolman's location** (an Expert setting in Settings > General > Mode, off by default). Each
  toolhead's spool, as the printer reports it, also becomes the spool's Spoolman location `"<printer name> T<n>"`,
  so Spoolman shows where a spool is. It follows every change, including RFID/NFC scans and the touchscreen, and
  clears a location only while it still names that head. The printer's own link stays the one u1control uses;
  if Spoolman is down it is tried again later (GitHub #253, #254, thanks @Trentan).

## [0.39.0] - 2026-12-11

**Please test**
- Save a time-lapse or a printer file from Files: after one OrcaSlicer prompt at load for `Downloads/u1control/*`,
  no prompt per file, no "audit permission required" and no "Plugin operation denied" notice.
- Send to a U1 that is printing: the print setup lets you change the top cover mode and the stored pressure advance,
  and says why leveling, flow calibration and time-lapse are off. The file is stored and not started.
- Snapmaker Cloud with the U1 switched off: the app bar says Offline, with no error banner or toasts, and it comes
  back on its own.
- Print through the print bridge with a slow upload: change a spool on the touchscreen during the upload; nothing
  starts and OrcaSlicer says what changed.

### Changed
- Shared UI (ui-foundation) 5.26.1.
- **Snapmaker Cloud: a U1 that is off is a state, not an error.** The app bar says Offline and when it was last seen;
  no red banner, no toasts, and coming back online is silent. Commands to an offline U1 are refused at once instead
  of waiting 15 s (the emergency stop is still tried). A refused sign-in is said once, with the way to Settings.
- **Snapmaker Cloud connection.** The U1's own status and online/offline notices tell when it is online; a lost broker
  connection comes back on its own with growing, jittered pauses (5 s up to 5 min); a refused certificate is fetched
  again once, then reported instead of retried; answers are matched by id and late or repeated ones are ignored; only
  one OrcaSlicer window holds the account's broker session (a second one with the same client id would drop it).

### Fixed
- Saved files and time-lapses: the download folder is asked for as `~/Downloads/u1control/*`, so the permission
  covers every file saved in it. Background downloads no longer fail with "audit permission required" for the
  `.part` file or its final name. Nothing outside that folder is asked for. OrcaSlicer asks once, at the next
  load (GitHub #248, thanks @DDragicevic).
- Print setup on a busy U1 (Send stores the file for later): the top cover mode and the stored pressure advance,
  which go into the file, can be changed again. Leveling, flow calibration, time-lapse and the print preferences
  stay off, since the printer applies them only when a print starts, and a note now says so (GitHub #244, thanks @meowmix0315).
- Saving a printer file or camera picture no longer asks to create ~/Downloads/u1control when the folder is
  already there, so OrcaSlicer stops showing a "Plugin operation denied" notice on every download (GitHub #248, thanks @DDragicevic).
- Snapmaker Cloud (review round 6): an upload to a cloud U1 waits for this fetch, never a status left over from an
  earlier one, and never takes an older file of the same name for it. Sign-out waits for another window's token
  renewal, so that renewal can't bring the account back, and on Windows a file another window is reading is removed
  once it is free. A printer list asked for an earlier account never replaces the list of the account signed in now.
  A network permission still being asked is said as such instead of "the connection failed", and the details in
  cloud errors are translated. A file of the same name and size already on the U1 (the same print sent again) is
  never taken for the new fetch. A window whose Snapmaker Cloud connection is held by another OrcaSlicer window says
  so, instead of saying the U1 is offline.
- **Data-only multiACE preflight.** Experimental preparation uses multiACE's return-only API instead of
  downloading or executing printer-provided Python inside OrcaSlicer. Installations without that API stop
  before upload or start. Print prepares the job; Send continues to upload the file exactly as sliced.
- **multiACE multi mode checks.** When multiACE reports that no unit is connected, the job stops instead of
  treating every unit as connected. The spool picker shows each slot's own toolhead and nozzle, so a nozzle
  mismatch is visible before Apply. A nozzle size that isn't a real number never counts as a match.
- A Snapmaker Cloud U1 never takes the spools at another cloud U1's own Spoolman location, and a LAN U1 never takes
  them either. A cloud print sent before its tab was opened books by the U1's own location when a LAN U1 uses the
  shared printer name, and a booking prefers the exact location over a name that only ends in "U1".
- A Spoolman booking that keeps waiting (Spoolman unreachable, or another cloud U1 chosen) stops three days after
  its first wait, with a notice, instead of retrying forever.
- Automatic spool follow notices a spool of another colour again: since the colour match moved to CIEDE2000, nearly
  any colour swap of the same material looked like the same spool.
- Unlinking or relinking a toolhead re-reads the spool first and never clears a location another printer took.
- A print snapshots spool links only once they were read from Spoolman this session, not the list saved last time.
- A mistyped Spoolman address (an unclosed "[") is treated as no address instead of showing the U1 offline.
- Turning Snapmaker Cloud off and on again in one session points the printer preset at the print bridge again.
- A U1 known only from its printer preset gets its address back when Snapmaker Cloud is switched off. The address is
  kept for that preset alone, so another preset never takes it.
- Background threads no longer read OrcaSlicer's printer presets when telling Spooler the printers' locations.
- Snapmaker Cloud: a sign-out (a refused renewal, or another window) closes the broker session and drops its
  certificate; signing in again starts a new one. The Settings chip finds the chosen U1 right after a sign-in, and
  asks an offline U1 again every 30 s so it shows it back without the tab open.
- **Use** on a saved or found LAN U1 leaves Snapmaker Cloud instead of staying on the cloud U1.
- Another window's sign-in to the China mainland region asks OrcaSlicer for that region's address.
- Check U1 connection and Sync U1 toolheads use the cloud U1 when Snapmaker Cloud is on, whatever the preset says.
- Through Snapmaker Cloud, the Extended Firmware settings, file and time-lapse Save, and previews say they need the
  LAN instead of failing; the touchscreen card no longer offers Requirements under that reason.
- The Snapmaker Cloud switch and printer choice save only themselves, not what is typed elsewhere in Settings.
- The printer agent never opens a cloud session after the plugin is unloaded, and drops OrcaSlicer's callbacks.
- A Snapmaker sign-in file that couldn't be read at start is read once it can be.
- Print through the print bridge reads the U1 again once the upload finishes. If a toolhead's filament, colour, brand
  or spool changed, the toolhead map changed, or the U1 got busy during a slow upload, the file stays on the U1 and
  nothing starts. OrcaSlicer says what changed, so you can check the toolheads and press Print again.

## [0.38.0] - 2026-12-10

**Please test**
- Snapmaker Cloud sign-in (Settings > Snapmaker Cloud), with email and password or a code sent by email.
- One live print through Snapmaker Cloud: check that Spoolman usage is booked for the file name the cloud stores.

### Added
- **Russian translation.** The tab, the U1 print setup window, the setup guide and the messages in OrcaSlicer's
  Print dialog follow an OrcaSlicer set to Russian (ru_RU), or pick **Русский** under **Settings > Language**.
  Counts use Russian plural forms (1 катушка, 3 катушки, 5 катушек, 21 катушка).
- **Snapmaker Cloud without Snapmaker Orca.** Sign in to your Snapmaker account in Settings > Snapmaker Cloud (email
  and password, or a code sent by email; global or China mainland), choose your U1, and control it from anywhere:
  status, pause, resume, stop, emergency stop, G-code, files, and OrcaSlicer's Print and Send through Snapmaker's file
  storage. The password is never kept; the sign-in is kept readable only by you and renewed on its own. The camera,
  touchscreen view and file previews stay on your network. Not signed in, the read-only view through Snapmaker Orca
  stays as before.
- **multiACE preflight in head and multi mode, with spool picking.** The experimental multiACE preflight
  (Settings > Printing, off by default) now also works in multiACE's multi mode. When the printer offers it,
  U1 Control runs multiACE's own preflight engine inside OrcaSlicer, and uses multiACE's web preflight when the
  engine isn't offered or fails before any spool was picked by hand. Errors the engine raises are caught and shown
  as a stopped job; an engine that hangs can still hold up the job. Two new Expert settings:
  **multiACE preflight: spool selection** (Auto, the default, takes multiACE's match; On mismatch opens a spool
  picker only when no spool matches; Manual always opens it) and **multiACE preflight: colour tolerance** (Exact,
  the default; Near accepts close shades; Material only). Before a prepared print starts, U1 Control sends the
  U1's own toolhead map, so a map left over from a print that never started is replaced instead of stopping the
  print. A picked spool must still be loaded and wired as multiACE reports and fit the toolhead's nozzle; a
  different material or colour is your call. Through OrcaSlicer's print bridge the whole preparation, spool
  picking included, has 4 minutes; a slower pick ends with a timeout message, a cancelled one says so. The full
  list of reasons a preparation stops is in docs/features.md. Jobs with stored pressure advance or a changed top cover or fan setting are
  still refused, as multiACE's prepared file can't carry those changes. Based on #225, thanks to @Veisen.

### Fixed
- **Each Snapmaker Cloud U1 has its own Spoolman location.** Signed in, the chosen U1's spools are linked at
  "Snapmaker <serial> U1 T<n>" instead of the printer name every cloud U1 and the default LAN U1 shared, so one
  printer no longer shows or books another's spools. Once per U1, the spools it holds (the toolhead is loaded with
  that material and a close colour) move from the shared name to its own; a spool a LAN U1 links, or one that can't be
  told apart, stays where it is. A LAN U1 that uses the default name "Snapmaker U1" keeps its spools and nothing
  moves; the cloud U1's spools then need linking once in its tab.
- **Signing out of Snapmaker holds in every OrcaSlicer window.** Another open window no longer writes the account
  back when it renews its sign-in, and stops using it at once.
- Print jobs of a Snapmaker Cloud U1 that isn't the chosen one, or of a printer that doesn't answer, now stop being
  tracked after three days like the others.
- **multiACE nozzle check.** Before a multiACE job is prepared, each filament's nozzle (its own extruder's, from
  `filament_map`) must be the one fitted on the head it will print on, in head and in multi mode. A mismatch stops the
  job and names the filament, the head, the sliced and the fitted nozzle. Jobs with more filaments than nozzle entries
  are no longer refused as a broken multiACE answer.
- **One pre-print script.** G-code that already went through U1 print setup is printed without a second toolhead map
  and print options, and without refusing warnings the setup already showed.
- **Send uploads the file as sliced on a multiACE U1.** No multiACE preparation and no G-code changes; Print prepares.
- **multiACE prints no longer start on a left-over toolhead map.** When multiACE routes the filaments, U1 Control
  sends no toolhead map, so a map the U1 still held from a print that never started could send the job to the wrong
  toolheads. U1 Control now checks the U1's map before it starts such a print (OrcaSlicer's Print, a file from the
  Files tab or OrcaSlicer's printer files, and the AI assistants) and stops with a message if it isn't the U1's own.
  The file stays on the U1. The U1 clears the map itself when any print ends or is cancelled, and at a restart.
  Reported in #225, thanks to @Veisen.
- A multiACE preflight print through OrcaSlicer's Print that ran out of time now says "multiACE preflight failed:
  timeout; nothing was started" instead of a general sending error.
- The multiACE mode check during slicing no longer asks the printer on OrcaSlicer's slicing thread, and a print that
  finishes while U1 Control is being unloaded no longer tries to bring forward a tab that is closing.

## [0.37.2] - 2026-12-09

### Fixed
- In Snapmaker Cloud mode the emergency stop and the printer controls are off from the start, also before the first
  reading arrives or while Snapmaker Orca isn't answering. Nothing could be sent that way before either, but the button
  looked available.
- Settings > Snapmaker Cloud reads Snapmaker Orca's state again each time you open the page, so the chip no longer
  shows an old state, and a slow answer can't hold up OrcaSlicer's window any more.

## [0.37.1] - 2026-12-08

### Fixed
- **Snapmaker Cloud is steadier.** U1 Control now asks Snapmaker Orca far less often: one reading a second is shared
  by everything on the page, and the sign-in is checked every 30 seconds instead of every reading. A slow or failed
  answer no longer shows "Sign in" or "Select your U1" by mistake, and one or two missed readings keep the last one
  on screen instead of flashing the offline banner. The printer's data gets more time to arrive, an answer that is
  too big is an error rather than cut short, and a restarted Snapmaker Orca is found again on its new port.
- When OrcaSlicer blocks U1 Control from reading Snapmaker Orca's connection, the message now says so instead of
  "Snapmaker Orca isn't running".
- A sign-in answer that says "not signed in" is now read as that, and U1s named "Snapmaker-U1" or "Snapmaker_U1"
  are recognised.
- Snapmaker Cloud no longer adds "snapmaker-cloud" to the addresses OrcaSlicer is asked to allow at start.
- In Snapmaker Cloud mode nothing tries to reach the printer in the background any more: no automatic Spoolman
  spool writes, no job estimate request, no camera pictures. The camera, the console and the Files tab say they are
  not available through Snapmaker Cloud instead of showing errors.

## [0.37.0] - 2026-12-08

### Added
- **Switch to the U1 Control tab after a print starts** (Settings > Printing, off by default). When a print you sent
  to a U1 with OrcaSlicer's Print starts, OrcaSlicer shows the U1 Control tab instead of the tab you were on.
  Send without printing doesn't switch. The setting shows only on an OrcaSlicer version that lets a plugin bring its
  own tab forward; older versions work as before, without the setting. Asked for in #163.
- Experimental, off-by-default multiACE head-mode preparation through its documented return-only preflight API.
  Native and bridge Print/Send use the official complete loadout plan and immutable returned G-code; Send never
  loads filament or starts a job. Version/schema gates, exact source/slot/nozzle checks, signed bridge preferences,
  disconnect guards and unique upload verification prevent unsafe fallbacks. Unsupported configurations go to
  multiACE Preflight. Based on #217, thanks to @Veisen; extends the read-only hints from #218.

## [0.36.0] - 2026-12-07

### Added
- **Printers tab.** With two or more printers saved, a Printers tab shows them all at once: state, the file printing
  with its progress and time left, nozzle and bed temperatures, and a camera picture renewed every few seconds while
  the tab is open. A bar at the top counts printers by state, cards that need a look come first, and from five
  printers on the cards get smaller so more fit. Pause, Resume and Cancel (asked first) work on each printing card.
  Open (or a click on the picture) makes that printer the one in use and shows its Dashboard. Only the printers in
  the header's list are asked; nothing on this tab moves or heats.
- Print setup shows possible multiACE head-mode matches without writing routing or print files. Based on @Veisen’s matching work in #217.

## [0.35.0] - 2026-12-07

### Added
- **Snapmaker Cloud through Snapmaker Orca (experimental, off by default).** Settings > Snapmaker Cloud shows the U1
  selected in Snapmaker Orca, also away from your network: status, temperatures, progress, time left and toolheads.
  It's read-only. Printer controls, the emergency stop and the AI assistant stay off, with the reason. It needs
  Snapmaker Orca open and signed in on the same computer. U1 Control reads its local connection and never sees or
  keeps your Snapmaker sign-in. Built on the open interfaces of Snapmaker Orca (AGPL-3.0) and u1-moonraker (GPL-3.0).

## [0.34.5] - 2026-12-07

### Changed
- **The page loads its parts from the plugin.** Nothing looks different, but the page OrcaSlicer opens is now small,
  which leaves room for new features. If the page can't load, it tells you so and what to do, instead of staying blank.

### Fixed
- **The banner for a U1 found at a new address shows at once** when a search runs while U1 Control is open (for
  example during Print and Send), instead of the next time you open the tab.

## [0.34.4] - 2026-12-07

### Changed
- **A print sent to another saved U1 without the print bridge is uploaded, not started.** OrcaSlicer doesn't tell
  plugins whether you clicked Print or Send, so U1 Control no longer starts a print you may only have meant to send.
  Press Print next to it in Files in U1 Control to begin. With two or more U1s and the print bridge running, Print and Send work as before.

### Fixed
- **Your printer's API key stays with that printer.** A device that claims a saved U1's serial on the network search
  is no longer sent its key, the plugin's own computer is not offered as a U1, and a printer that redirects a request
  doesn't get the key sent on to another address. A saved U1 with an API key found at a new address waits for you to
  accept the move in a banner (Accept or Ignore) before its key goes there; U1s without a key still follow by themselves.
- **"Search again" and Allow ask OrcaSlicer again at once** instead of waiting out the pause after a refused dialog.
- **Printer addresses:** ports must be 1 to 65535, an address with `https://` can have a path (a reverse proxy), and
  spaces in the path are refused. Settings > Printers checks the same way.
- **G-code downloaded from elsewhere can't pick a printer.** Only a file U1 Control set up itself is sent to the U1
  it was set up for.
- **A print that started is no longer reported as failed** when another OrcaSlicer window was saving settings at the
  same moment, and its filament use is still recorded.
- **The print bridge starts once** when several things start it at the same moment, with no false "port in use".
- **Filament use is recorded with Spooler's Spoolman** too, when U1 Control has no Spoolman address of its own.
- **Usage tracking keeps running** after an unexpected error in one round.
- **The top cover fans can't be changed during a print** in the Temperatures card, as the U1 refuses it then.
- **The print setup only says "Check the warnings above to send" when there are warnings**, and its top view shows
  its loading shimmer at the normal window width.
- **A very long spool list is the one scroll area** in the Stock tab instead of collapsing to a thin strip.
- **Smaller fixes:** no time estimate is kept from the last print when nothing is printing; a screen error from the
  previous printer no longer shows after a switch; JPEG thumbnails show; toolhead numbers from T255 up are ignored in
  the preview; `max_print_height = .` no longer stops print setup; multiACE unit numbers outside 0 to 15 are ignored;
  very large plates in a .3mf are refused; a preset whose parent is a path outside its folder is not followed; an
  empty printer address never changes a system preset; the project sync keeps a toolhead's filament type; a
  downloaded file named like a Windows device (`CON.gcode`) is saved with a `_` in front; the tab icon is written
  safely; a spool without a name shows "a spool".
- **ui-foundation 5.22.5:** presets installed for filament matching stay in their folder and an unreadable preset is
  never removed; the setup guide checks a newly picked printer again, doesn't save its defaults when your settings
  can't be read, and an old answer never reaches a reopened guide.

## [0.34.3] - 2026-12-07

### Fixed
- **Permissions are asked where OrcaSlicer can show them.** Adding a second U1 from the network search, and the
  setup guide's printer and Print and Send checks, now ask for OrcaSlicer's network permission in OrcaSlicer's own
  window thread. Before, the print bridge and the guide's printer check could fail with no dialog shown.
- **Unloading or loading several toolheads ends cleanly after you switch printers.** If you pick another printer
  while a batch runs, the batch is still ended on the printer it started on, so no nozzle stays hot.
- **The print setup's Heads settings follow the printer you pick.** The previous printer's toolheads no longer stay
  in the form; it shows again once the picked printer's toolheads are read.
- **Deleting a printer also deletes its AI control level**, so a new U1 at the same address starts at Off.
- **Settings that can't be read are never overwritten.** If settings.json can't be read (for example its
  permissions changed), a save is refused with a message instead of replacing it with only the changed settings.
- **The settings file is private.** settings.json, its backup and the plugin's shared files with API keys are
  now readable by your user only.
- **The Device tab's G-code limits can't be bypassed** with `M104S500` or a line number (`N10 M104 S500`): lines are
  read the way Klipper reads them.
- **Only network addresses are used for the camera and Spoolman.** A `file://` or other non-network address is
  ignored, and a password in the Spoolman address no longer shows in the log.
- **Project filament colours with plugin tools not allowed.** When OrcaSlicer refuses the tools call, the colours
  are set through the filament slot instead of being left for you to set by hand (ui-foundation 5.22.4).
- **"Saved, but the printer didn't answer" is no longer shown as an error**: the settings were saved.
- **Settings > Printing shows when the print setup opens again** ("every print" or "never").

## [0.34.2] - 2026-12-07

### Fixed
- **Print setup remembers your Top cover mode.** With **Remember these options** on, the print setup kept every
  choice except the Top cover (purifier) mode in Automagic mode. It now remembers that one too, in both modes. If you
  pick Auto, it stays Auto and U1 Control works out the mode again for each print from the filaments' softening
  temperature, as before.
- **Time left matches the U1's screen.** U1 Control now works out the time left the way the U1's own screen does:
  the slicer's estimate times the part of the file still to print, rounded up to the minute. Before, it used the
  progress the slicer writes into the G-code, which could be off by half an hour or more on long prints. The U1
  doesn't report a time left of its own, so this is the closest match.
- **Another installed copy of U1 Control is shown.** OrcaSlicer runs only one copy of a plugin and refuses the
  other with "Capability collision" (or "conflict") for "U1 print setup". This happens after installing from a file
  and also subscribing on Orca Cloud, or after installing a second download saved as `u1control_any (1).whl`.
  **Settings > Requirements** now says where the other copy is installed, so you can remove it in OrcaSlicer's
  **Plugins** dialog. The FAQ explains it too.

## [0.34.1] - 2026-12-07

### Added
- **Each multiACE unit in OrcaSlicer's filament view.** With multiACE, the printer's filament view and the print
  dialog's slot picker show every ACE unit as its own unit with its four slots, temperature and humidity, and which
  slot is printing. In head mode, the toolheads on their side feeders show as a "U1 Direct" unit. Syncing toolheads to
  the project fills the project's filaments from the ACE slots, in multiACE's tool order. Slot labels you set by hand
  in multiACE's own page show too. Thanks to @Veisen (#207).

### Fixed
- **A U1 that asks for a login can be added from the network search.** If your U1's Moonraker needs an API key, the
  search used to skip it as if it weren't a U1. It now lists it with a box for its API key; type the key and press
  Use. A wrong or missing key says so. Saved U1s are checked with their own key on every search, so they're still
  followed to a new address. The key is never written to the log.

## [0.34.0] - 2026-12-06

### Added
- **AI assistants, through OrcaSlicer 2.6's MCP server** (Discussion #158). Turn on OrcaSlicer's MCP server in
  Preferences > General > AI features, and an AI assistant on your computer (Claude, Codex, Cursor and others) can ask
  U1 Control for each U1's status, toolheads, filament mapping, files and a camera picture.
- **Each printer has an AI control choice** in the new Settings > AI assistants: Off (the default), Pause and cancel,
  or Full. Full also lets the assistant resume, upload files, start prints on an idle U1, set temperatures on an idle
  U1, turn the light on or off, and send a few G-code commands that only read. Every call, allowed or refused, is
  listed there under AI activity and written to the plugin log.
- [docs/mcp.md](docs/mcp.md) explains every operation and, plainly, what these choices can't stop: OrcaSlicer's MCP
  server can press buttons in OrcaSlicer and on U1 Control's page, so with Full, whoever can reach it can start prints.

### Changed
- The Dashboard's printer photo is compressed a little more, so the page stays within the size OrcaSlicer can show on
  Windows. It looks the same.

On OrcaSlicer 2.5 nothing changes: it has no MCP server for plugins.

## [0.33.2] - 2026-12-06

### Fixed
- **A small safety fix in the colour matcher** (ui-foundation 5.22.3). A colour with a broken value can no longer
  count as a match. Nothing you can see changes.

## [0.33.1] - 2026-12-06

### Fixed
- **The setup guide's printer is the one the tab uses.** If you already had saved printers and chose a different one
  in the guide, the tab and the print setup kept using the old printer. They now switch to the one you chose.
- **The setup guide opens after a brand-new install.** On OrcaSlicer 2.5.3, a first install whose plugin folder did
  not exist yet never opened the guide by itself, and U1 Control did not show up to the other plugins until the next
  start. Both now work from the first start.
- **The guide's printer search asks properly and can search again.** The first search asked OrcaSlicer for network
  permission from a background thread, where OrcaSlicer turns the request down, so the first search often failed.
  It now asks in the guide window itself. If a search fails or finds nothing, a "Search again" button lets you try
  again without closing the guide (ui-foundation 5.22.2).

## [0.33.0] - 2026-12-06

### Added
- **A setup guide.** Right after a new install with no printer set up, a window walks you through it: welcome, find
  your U1 on the network (or type its address), check the connection (with its toolheads drawn in their filament
  colours), Print and Send (the printer preset and the print bridge), Spooler, done. Plugins > Run > Set up U1 Control
  and Settings > General > Setup guide open it again. It follows the system's light or dark theme and speaks every
  language U1 Control has. If you already use U1 Control, it never opens by itself.
- **U1 Control joins the plugin mesh** (ui-foundation 5.22.1) as `u1control`, with the U1s it knows, so the other
  plugins see it and can ask it to open its guide. The presence file Spooler reads keeps its fields and is written by
  one OrcaSlicer window only. OrcaSlicer's `.install_state.json` files are never read.

### Changed
- **Some automatic choices now go by how colours look (CIEDE2000).**
  - Binding a Spoolman spool to a toolhead takes the spool whose colour looks nearest, and a spool counts as the same
    colour only when it looks close (ΔE 15). A different spelling of the material or another vendor now weighs less
    against the colour than before; the material family must still match.
  - The Spooler preset picked for a spool is the one whose colour looks nearest, within the same ΔE 15.
  - The print setup's automatic toolhead choice takes the toolhead whose colour looks nearest. The material still
    always wins over the colour.
  - When two presets fit a toolhead equally well, the tie now goes by colour too. In U1 Control's recorded examples
    this changes 19 of 2,940 picks, all a pure red PLA toolhead choosing between a black and a white preset: it now
    gets the white one (Snapmaker PLA Matte instead of Panchroma PLA Matte, Polymaker PLA instead of Polymaker
    General PLA Family).
  - The colour warning mark in the print setup is unchanged.
- **OrcaSlicer asks for less when U1 Control loads** (discussion #198). The load no longer asks for OrcaSlicer's
  tools, the print bridge (127.0.0.1) or the network search (224.0.0.251), so saying no can no longer stop the plugin
  from loading. The load asks only for what your saved settings use. OrcaSlicer asks for the tools the first time a
  project filament sync needs them, for the print bridge when you save a second U1, and for the network search the
  first time you search (in the tab or in the setup guide). Saying no turns off only that feature, and the tab says
  why.
- A toolhead that changed after the print setup is named with what changed: "T2 changed after you chose the toolheads
  (PLA → PETG)", or the colour, brand or "empty".
- The print setup's busy notice says what the printer is doing ("Printer is busy: Leveling the bed").
- A toolhead whose colour differs from the project's gets the warning mark next to its name, as a wrong material does.
- ui-foundation 5.22.1.

### Fixed
- A U1 printer preset that sends through the print bridge keeps U1 Control as its printer agent instead of having it
  cleared. With no agent, OrcaSlicer connects no printer and hides the sidebar's filament sync button; keeping the
  agent is meant to keep that button (not yet confirmed in OrcaSlicer itself).

## [0.32.1] - 2026-12-05

### Fixed
- **The U1 is recognised on OrcaSlicer 2.6.** OrcaSlicer's main branch renamed the U1's model id from `797581801` to
  `snapmaker-snapmaker-u1`, so the Device tab showed "Unknown" and Print and Send refused the printer. U1 Control now
  reads the id from the Snapmaker profile OrcaSlicer loaded (then the bundled one, then by OrcaSlicer's version), so
  2.5 and 2.6 both work with nothing to set. Thanks to Desterly for finding it and proposing the fix (#193).

## [0.32.0] - 2026-12-05

### Added
- **U1 Control finds your U1s on the network**, as Kobra Control finds its printers: no address to type. With no
  printer set up, the tab lists every U1 that answers (its name and address); pick one and it is saved and used.
  Settings > Printers has the same search for adding more. A U1 is only offered, never used before you pick it, and
  OrcaSlicer asks once before U1 Control reaches an address it doesn't know yet ("Allow and use").
- **A saved U1 follows its new address after a reboot.** Each U1 is remembered by its serial, so when the router
  gives it another address the saved printer, the printer in use, Print and Send through the print bridge and the
  printer preset's address move to it (the preset change is unsaved, like a hand edit). Typing the address in the
  printer preset or in Settings still works as before.

### Changed
- The Dashboard's printer photo is re-encoded smaller (32 kB to 26 kB, the same picture), so the page keeps its room
  under the size OrcaSlicer's Windows page view can show.

## [0.31.2] - 2026-12-04

### Fixed
- **Print and Send through the print bridge no longer end in "Couldn't connect to server" on port 8766.** OrcaSlicer
  2.5.3 can't hand U1 Control its settings while it loads, so the saved printers and the bridge's 127.0.0.1 were never
  asked for and the bridge's port was refused. The settings are now read from the plugin's storage folder at load,
  and 127.0.0.1 is always asked for, so the bridge also starts when a second U1 is saved later.
- When the bridge still can't start, the U1 Control tab and the print setup say why, before anything is sent.

## [0.31.1] - 2026-12-04

### Fixed
- A PA6-CF or PA12-CF (or PA6, PA12) spool with no preset of its own reports Generic PA-CF (or PA) to OrcaSlicer's
  AMS sync, not an empty id that loaded Generic PLA.
- **Sending to a busy U1 under the name it is printing is refused** before anything is written or sent, on every
  path: OrcaSlicer's own upload would have replaced the running print's file.
- Sending straight to a busy U1 (no print bridge) no longer says "nothing is started": OrcaSlicer uploads the file
  itself, and with Print it asks the printer to start it, so the message says the printer decides.
- Settings another OrcaSlicer window is saving never fail a print that is already set up: the print goes ahead (and
  its Spoolman usage is followed); only the remembered options wait.
- A second OrcaSlicer window books no Spoolman use it can't record in the print ledger; it books once the window
  keeping the ledger closes, and then takes the ledger over without losing that window's prints.
- The print bridge starts on a fresh install whose storage folder doesn't exist yet.
- A damaged settings file is copied to `settings.json.bak` when settings are next saved, not while OrcaSlicer loads
  the plugin (it allows no writes then).
- A printer file whose name is only dots after shortening downloads as "download".
- Filament presets (ui-foundation 5.19.9): a PA6-CF or PA12-CF spool takes a PA-CF preset, and a preset without the
  spool's carbon or glass fibre ranks below one with it.
### Changed
- ui-foundation 5.19.9.

## [0.31.0] - 2026-12-04

### Added
- **Send files to a U1 while it prints, and print them later.** OrcaSlicer's Send, and Print through U1 print setup
  or the print bridge, now store the file on a busy U1 instead of refusing it. The G-code is still fixed for the
  toolheads, so the stored file is ready; nothing is run on the U1 and no print starts. OrcaSlicer says "<U1> is busy
  (printing): the file is sent and nothing is started; print it from Files when it is free". The print setup window
  allows Send while the U1 is busy (the toolheads can still be chosen; the pre-print options are locked, as they
  would run on the printer). A file with the name the U1 is printing now is still refused. Print from OrcaSlicer's
  own print dialog and Files > Print still wait until the U1 is free.

### Fixed
- **Settings are never written without the lock between OrcaSlicer windows.** If another window holds it for more
  than 2 seconds, the save is refused ("Settings not saved: another OrcaSlicer window is saving them. Try again.")
  instead of writing over that window's changes.
- A printer file whose name is close to 255 bytes downloads under a name that fits (it failed with "File name too
  long").
- The tab icon no longer asks Python for the temp folder, which wrote test files OrcaSlicer refuses before you allow
  them.
- Editing a printer reads OrcaSlicer's presets on its UI thread only.
- A print bridge key file that isn't plain text (a byte order mark an editor added) gets a new key instead of
  locking OrcaSlicer out.
- Filament presets follow the material more closely (ui-foundation 5.19.8): a PLA-CF, Silk PLA, PET or PA-CF spool
  picks a preset of that material instead of plain PLA or PETG; a PET-CF spool picks PET-CF.
### Changed
- ui-foundation 5.19.8.

### Fixed
- Two OrcaSlicer windows open at once:
  - Saving settings in one window while the other saves no longer loses either change: saves take turns through a
    lock file (`settings.json.lock`).
  - Only the first window keeps the print ledger, so filament use is never booked twice in Spoolman. A second
    window tracks its own prints until it closes and leaves the first window's ledger alone.
  - G-code fixed in place and the ledger use a temporary file of their own per window, so two windows never cut
    each other's file. A fixed G-code keeps its file permissions.

## [0.30.3] - 2026-12-04

### Fixed
- **Two OrcaSlicer windows.** A second window starting up no longer deletes the first window's upload in progress:
  an upload's temp file names the process writing it, and only files of a process that is gone, or older than an
  hour, are removed, and only by the window that runs the print bridge. Two windows starting at once agree on one
  bridge key: the first one saved is kept and no window replaces another's.
- Shared filament matches (`matches.json`) are written safely from several windows (ui-foundation 5.19.5).
### Changed
- ui-foundation 5.19.5. `ui/.npmrc` allows the ui-foundation git dependency for npm 12, so Renovate can update it.
### Fixed
- **"Failed to activate "U1 Control"" on a new install.** While OrcaSlicer registers a plugin, before you have
  allowed anything, it refuses any file the plugin writes. U1 Control looked up the temp folder there with Python's
  `tempfile.gettempdir()`, which writes a test file the first time, so registration failed at once. It now reads the
  temp folder from the environment, as OrcaSlicer itself does, and writes nothing before asking for permissions.
- **An upload whose size ended close to a 64 KiB boundary was refused** as "OrcaSlicer's upload was not understood"
  (about one file size in 65,536): the end of the upload could be split across two reads. Every size is accepted now.
- **Restarting the print bridge no longer deletes an upload still in progress.** Only temp files older than an hour,
  left by a crash, are removed.
- **A key file that can't be read for a moment** no longer counts as a wrong key (which could lock OrcaSlicer out
  for a minute) and no longer makes a new key: the bridge says so ("can't read the print bridge's key right now")
  and Automagic never writes an empty key into the preset. A new key is made only when there is none, or the file
  holds no valid key.
- A key that can't be saved is logged as that, not as a port that could not be opened.
### Changed
- ui-foundation 5.19.3: the Device tab's page host answers an unreadable key the same way, puts the script nonce on
  script tags only, and answers a message nested too deep with 400.

### Fixed
- Settings saved in one OrcaSlicer window are no longer overwritten by another: each save reads the file first, and
  every writer uses its own temporary file. A damaged settings file is kept as `settings.json.bak` and logged
  instead of being replaced by empty settings; the storage folder is created when missing.
- Starting OrcaSlicer no longer deletes a print job file another open window is still sending (only job files
  older than an hour are cleaned up).
- The printer agent's Spooler preset refresh keeps running when the computer's clock is set back.
- G-code: a bare `G28` gets the part fan off before probing, like `G28 Z`; a negative, NaN or infinite weight or
  softening temperature in the slicer settings is ignored.
- A detection section or print option the printer reports in an unexpected shape no longer breaks the status; a
  toggle sent as the text "false" means off; an infinite fan speed is dropped.
- A camera rate of 0 and a Device tab command with malformed arguments are refused instead of raising.
- A file name with line breaks can no longer break the upload request.
- A Spoolman vendor given as plain text shows its name.
- A broken Firmware Config answer says the API is not available instead of failing with a raw error.
- Page: "Apply to project filaments" stops waiting after 2 minutes without an answer and says the outcome is
  unknown, instead of staying busy forever.

## [0.30.2] - 2026-12-04

### Fixed
- The Device tab's print picture and time left are read again after a network blip; before, one failed read left
  OrcaSlicer's placeholder for the whole print.
- Thumbnails of printer files whose names have commas, brackets, `&`, `#` or other punctuation show again ("bad
  thumbnail path" before).
- Long Chinese, Japanese or emoji file names are cut to the printer's 255-byte limit, so the upload no longer fails.
- Pressure advance from the spool is added once when a print is set up again (it was added again on every resend).
- A G-code whose largest embedded thumbnail is empty or broken uses the next valid one instead of none.
- The chamber wait goes only after a bed wait in the start G-code, never after one in the print or end G-code.
- A spool's preset is picked by whole material words: a PET spool no longer takes a PETG preset.
- Firmware Config shows the current choice of on/off settings the firmware reports as true/false; a lowercase
  "success" ending counts as success.
- A full disk or a folder without permission while saving a printer file says so, instead of blaming the network.
- A filament slot named "ANONEX" (any name containing NONE) keeps its name.
- Malformed numbers no longer raise: a Device tab line like `M104 S200 Tnan` is refused, a `;WIDTH:inf` comment
  no longer breaks the print preview, a non-list `colours` in Spooler's stock list no longer hides the list, and a
  print setup answer with a non-ASCII digit is ignored.
- Page: a size just under 1 MB or 1 GB reads "1 MB" / "1 GB" (not "1,000 kB"); a negative time reads "0 min"; a
  heater target that rounds to 0 (like 0.4) is refused instead of turning the heater off; two confirmations asked
  while a dialog is closing no longer leave the first one waiting forever.

## [0.30.1] - 2026-12-04

### Fixed
- **"HTTP 429: too many uploads at once" after switching to the other U1.** OrcaSlicer's Moonraker printer agent
  polls the printer preset's address even with printer agents off; on U1 Control's print bridge each of its keyless
  polls counted as a wrong API key, so after five the bridge locked for a minute and refused OrcaSlicer's own upload.
  The bridge now answers paths it doesn't serve with 404 and a request without a key with 401, and counts neither;
  only a wrong key counts. When it does lock, it says so ("too many wrong API keys") instead of "too many uploads".
- **Automagic clears the Printer Agent of a U1 preset it points at the print bridge** (OrcaSlicer's "snapmaker" or
  "moonraker" agent), so OrcaSlicer stops polling the bridge as a Moonraker printer. A preset 0.30.0 already set up
  is fixed the next time it is selected; save the preset to keep it.

## [0.30.0] - 2026-12-03

### Added
- **The full U1 Control page in OrcaSlicer's Device tab.** With printer agents off and two or more saved U1s, the
  U1 printer preset points at U1 Control's print bridge, and OrcaSlicer's Device tab now shows the U1 Control page
  there (it showed nothing before). The Dashboard, camera, toolheads, files, controls and Settings work as in the
  tab. Apply to project filaments and editing the printer list say "Works only in the U1 Control tab."; the
  toolheads' preset lines show only when OrcaSlicer's printer agents are on. Outside OrcaSlicer, or without the
  bridge's key, the page says it only works in OrcaSlicer. With one U1 the preset keeps the U1's own address, and
  the Device tab shows the U1's own web page as before.
- The bridge serves the page on 127.0.0.1 only: the Host must be 127.0.0.1 or localhost on its port, the Origin and
  Referer the bridge itself, Sec-Fetch-Site same-origin; messages need the bridge's key, which OrcaSlicer's Device
  tab adds to the page's requests (the page itself never holds it); a strict Content-Security-Policy with a new
  script nonce on every load. At most 8 connections and one upload at a time, so a waiting page never holds up an
  upload.
### Changed
- ui-foundation 5.19.0: the page host for the Device tab, and the clearer colour note after Apply to project
  filaments (5.18.3).
- The page ships a translation that reads the same as English once, and the printer photo's transparency is stored
  smaller (same pixels).

## [0.29.1] - 2026-12-03

### Changed

- **Smaller download.** The build drops docstrings and trailing comments from the plugin's Python (every line keeps its
  number, so error reports still point at the source line): the wheel is about 664 kB, back under its 704 kB budget.
- **Page tests use the shared headless Chrome launcher** (ui-foundation 5.18.1): one browser per run, its workers as
  pages of it, at most 4 browsers on the machine, cleaned up on any exit.

## [0.29.0] - 2026-12-03

### Added

- **Several U1s without OrcaSlicer's printer agents.** With two or more printers under Settings > Printers, Automagic
  points the selected U1 printer preset at U1 Control's print bridge on your own computer (127.0.0.1, an
  OctoPrint-style upload address with its own key). OrcaSlicer's own **Print** and **Send** then upload to U1 Control,
  which sends the file to the U1 picked in the print setup window and starts it for **Print**: no more OrcaSlicer error
  message after printing on a printer other than the preset's. Spoolman usage is booked against the U1 that prints.
  The bridge only accepts its own key from OrcaSlicer on this computer, refuses web pages, refuses to start a print on
  a busy U1 and only sends to saved printers. OrcaSlicer's system presets are never changed (U1 Control says to save a
  copy); with one U1 the preset keeps, or gets back, that U1's own address and no bridge runs. Expert mode writes
  nothing.

### Changed

- **OrcaSlicer's printer agents are optional.** Settings > Requirements lists them last with a neutral **Optional**
  chip ("Not in use. Nothing to do") instead of a "Missing" warning with steps to turn them on; the print setup's agent
  section, the README and the docs say that Print, Send, several U1s, the project filament sync and Spoolman usage all
  work without them.
- Shared UI foundation 5.17.2.

## [0.28.0] - 2026-12-02

### Fixed

- **A printer that doesn't answer is said in words.** "U1 unreachable" and failed downloads and uploads now say what happened and what to check ("the connection timed out. Check that the printer is on and on the same network", "the connection was refused", "the printer address wasn't found on the network", "another device answers at the printer address") instead of the addresses, ports and system error numbers, which go to the log. Spoolman failures likewise ("Spoolman didn't answer in time", "Spoolman turned the request down").
- **Saved printers:** an unreachable printer is named by the printer picked in the header (not "U1"), in the page header, the banner and the Dashboard. Switching to another printer and back shows the first printer's spools and toolhead links at once again: the saved Spoolman list is kept per Spoolman and the links per printer (up to 32 of each), so a slow or stopped Spoolman no longer leaves a blank. A printer list edit that U1 Control changed is said: a name already used is saved as "Garage 2" with a message, and an address already in the list is not added, with a message.
- **Settings > Connection** with saved printers shows the default printer as one line ("Snapmaker U1, at the selected U1 preset's address"), its fields behind **Change the default printer**, so the two places that define a printer no longer read as competing settings. "Printer name (Spoolman location)" is now "Printer name"; the API key's hint is "only if the printer asks for one"; "Restart Moonraker" is "Restart connection service"; Spoolman through the printer is "Through the printer".
- **Unconfirmed filament use** names the spool (vendor and name) instead of its Spoolman number, and says why in the page's language (the reason is stored as a code, so it follows a language change). Link and unlink confirmations and their messages name the spool too.
- **Printer agent: "Synchronize AMS filament information" loads the right presets.** Colours came through, but every
  toolhead whose printer-side type was the default (no tag) synced as PLA with a Generic preset. Each tray now reports
  the `filament_id` and type of the preset its toolhead card shows (picked with Change, Spooler's, or the best match
  for its Spoolman spool), read from the preset's file; for a user preset that inherits, its parent's, which is the
  one OrcaSlicer's sync loads. Snapmaker's and the Generic ids remain the fallback.
- **One scroll per page.** The Spools list takes what is left of the window under the "Link to" toolheads, measured
  rather than guessed, so on a narrow window the page no longer scrolls around a list that scrolls too. On a narrow
  Files tab (folders, list and details stacked) the browser takes its content's height and the page is the one
  scroller, instead of three small panes each scrolling inside it. The page tests and the screenshot harness now
  fail on a scroll inside a scroll (1280x720, 1900x1000, 420x800).
- **Settings > Printers: Edit changes the address, not only the name.** Each saved printer's **Edit** opens its name,
  address and API key in place. The key survives an address change (it is kept unless a new one is typed), the printer in
  use stays in use and connects at its new address at once, and a renamed printer's Spoolman links follow its new name.
  A name or address another printer has, or an address that isn't one, is said under the field (Add checks the address
  too), and nothing is saved.
- **Project filaments** (**Apply to project filaments** and Plugins > Run > **Sync U1 toolheads to project filaments**)
  use the shared project sync: one short line in a success tone when it worked, a warning when something is left to do
  by hand (colours on OrcaSlicer 2.5, slots to add), an error only when a filament couldn't be set. No preset prefixes,
  printer suffixes or raw OrcaSlicer errors in it. Where OrcaSlicer offers plugin tools, colours are set and missing
  slots added too.
- **No Spoolman numbers on the page.** Spool choices, the Spools list, link labels, unconfirmed uses and the messages
  about linking a spool name it by vendor and name ("GTMax3D Speed+ Tan"), never "#57".
- The toolhead drawing in the print setup uses theme colours (a lighter body with an edge on a dark page).

### Changed

- The "more to read" sections (print setup in Settings, recently checked uses, the Spools tab's note) use the shared disclosure part.
- Shared Orca UI foundation 5.17.1: Edit in the printer list, the spool chooser's search chip clear of the material
  tabs, nested scroll fixes in the shared parts. The printer photo is stored smaller (no visible change).
- @vitejs/plugin-vue 6.1.1. README, store and listing images re-rendered from the current page.

## [0.27.2] - 2026-12-02

### Fixed

- **Saved printers keep their spools apart.** A spool located on another saved (or the preset's) printer's toolhead, such as "Garage U1 T3", no longer shows on this printer through the "ends in U1" rule, is never picked or moved by the automatic spool choice, never has its location cleared, and is never charged for this printer's print when its use is booked at the finish. Saved printer names are unique by their Spoolman location ("Garage" and "Garage U1" no longer share one: the second is saved as "Garage 2").
- **A printer picked in the print setup brings its own settings.** Its multiACE mode, firmware command list (the extra print options) and the pressure advance stored on its spools are read with its toolheads, so a print from a stock U1 to a multiACE one (or back) is mapped and fixed for the printer it goes to, and options its firmware lacks are not sent.
- **Printer agent:** a Multi-device job to a saved printer OrcaSlicer isn't connected to is booked under that printer's name and Spoolman links.
- Print jobs restored after a restart get the API key of every saved printer, not only the one in use, so their filament use is booked. A printer list the page sends that isn't valid is answered with an error instead of being dropped silently.

### Added

- **Spooler:** U1 Control's presence lists every U1 it knows with its Spoolman location name (`"locations"`), so Spooler can tell several U1s' links apart. See [docs/spooler-contract.md](docs/spooler-contract.md).

## [0.27.1] - 2026-12-02
### Changed
- Shared Orca UI foundation 5.15.3 (dependency update; no visible change on the page).

## [0.27.0] - 2026-12-01

### Added

- **Verifiable release wheels.** Each release wheel now carries a GitHub build provenance attestation, so you can check that a downloaded `u1control_any.whl` was built by this repository's release workflow: `gh attestation verify u1control_any.whl -R bloodf/u1control`.

### Changed

- **Settings > Printers and the printer choices use the shared Orca UI parts** (foundation 5.15.2), the same as Kobra Control: the printer in use is marked **In use**, the address field is **Printer address**, **Rename** edits the name in place (Enter saves, Escape cancels), **Remove** asks first, and an empty list says so.
- **The page is about 13 kB smaller,** leaving more room under the size OrcaSlicer's Windows WebView still shows: PrimeVue's built-in styles are stored without their indentation (nothing else in the page changes).

## [0.26.0] - 2026-12-01

### Added

- **Several U1s on one printer preset.** A new Settings page, **Printers**, lists your U1s: add each one with a name, its address and, if it needs one, its API key, then **Use**, **Rename** or **Remove** it. With two or more, a printer choice at the top of the U1 Control tab switches the printer every tab shows (Dashboard, camera, toolheads, files, controls), and the print setup window has the same choice next to the send button, starting on the printer in use. With OrcaSlicer's own print host, a print sent to a printer other than the preset's is uploaded and started by U1 Control, and OrcaSlicer reports its own upload as stopped. Each saved printer is its own Spoolman location (its name). With no printers saved, nothing changes. Requested by @XnIcRaM ([#109](https://github.com/bloodf/u1control/discussions/109)).

## [0.25.0] - 2026-12-01

### Changed

- **A clearer bed mesh view.** The rotatable bed mesh uses a flat build plate seen without perspective, a shallower height exaggeration and a limited tilt. The widget shows the mesh size, active profile, each measured point (hover for its height), the lowest and highest point and the height range. Thanks to @xtronets (#148).

## [0.24.0] - 2026-12-01

### Added

- Dashboard widget for the active bed mesh, with a rotatable 3D view aligned to the U1 build plate.

### Changed

- Shared UI foundation 5.14.3 (lucide icons 1.84). Settings pages use the foundation's `OuiSettingsPages` (its `home` option) instead of a local copy.
- The joint tests load Spooler's per-module layout (Spooler 0.32.2 and later) as well as the older single file; CI and releases test against Spooler `v0.36.0`.
- Page tests: every worker drives its own headless Chrome, so the parallel run no longer times out at random on typed input. `PAGE_STALL_MS` lengthens the wait for input on a slow machine.

## [0.23.1] - 2026-11-28
### Fixed

- **U1 Control no longer keeps macOS busy during a print.** The dot on the Printing status pulsed for ever, and on macOS a never-ending animation makes WindowServer redraw OrcaSlicer's window every frame, even while another OrcaSlicer tab is showing: about 30% of WindowServer's CPU and most of the Mac's GPU, plus about 20% GPU in OrcaSlicer's own graphics process. The dot now stays still while printing; "Printing" and the progress show the print is live.

## [0.23.0] - 2026-11-28

### Changed

- **Shared UI foundation 5.14.0.** Toasts appear bottom-right, a plain click on a file only looks at it (tick it, or Ctrl/Cmd-click, to select), the preset line shows a warning mark for an unsure pick instead of a score, and Requirements has one **Check again**.
- **Toolhead cards show the preset by its plain name.** The OrcaSlicer preset block shows only its name, without `Spooler/`, `_local/spooler/` or the `@printer` suffix, and **Change**. The score chip and the reasons line are gone; an automatic pick that was a close call gets one warning icon that says so in words. **Picked by hand** and **Automatic** work as before.
- **The part cooling and auxiliary fans sit side by side.** In **Temperatures & fans** the two fan setters are in two columns, with the top cover fan readings in two columns under them; a narrow widget still puts them in one column.
- **Spools are picked by colour first.** A toolhead's spool chooser is the shared colour picker: one swatch per colour, material chips that start at the head's material, a search, and **No spool** to unlink. A colour with several spools opens a short list of them, fullest first. 
- **Settings has five pages instead of nine.** General (mode, automations, language, theme, clock), Printing (print setup, printer print options), Connection & Spoolman, Printer (calibration, firmware settings, restarts) and About (version, links, requirements). Links and `#` addresses to the old pages open the page that holds them now. Save is off until something changed and the save bar shows only on General and Connection, or on any page while a change waits. Mode is one switch, automation choices read as words ("Auto"), the print setup texts sit behind **When it runs** and **With printer agents**, the requirements have one **Check again** and say Ready / Missing / Not checked, each calibration has its own icon and a line on what it does, and About links what's new, the documentation, issues and licences. The permanently off "Unload when done" row is gone (it is chosen per toolhead in the print setup pop-up).
- **Shorter toolhead cards.** The spool line names the spool and leaves the grams to the bar above it. The feeder line shows only when something is off ("Filament at the inlet, not loaded", "Waiting for filament at the inlet"); the pressure advance line reads "Pressure advance 0.02 · Standard nozzle" and keeps **Save to spool**. **Edit** and **Read tag** are labelled buttons. An empty head shows "No filament" in the middle with **Load** as its one main action, and no **Unload**. The Toolheads header only speaks up when the Spoolman list is retrying, failed or being refreshed. In **Unload several**, **Cancel** has a close icon.
- **The toolhead Edit form picks colours from your spools.** One swatch per colour of your Spoolman spools, then any other colour from the system picker or as a typed hex code.
- **The Stock tab is called Spools.** Its header says how many spools and when they were read, without plugin names or versions, and the "Spooler shares no stock list" banner is gone. **Link to T1** shows on the row under the pointer or with the keyboard focus (always on touch screens), and the whole row links too; **Linked** stays visible. Empty spools say **Empty** in red and sort last; **Use first** follows the name. No spools, and a failed read, are a centred message without the Link-to panel; a failure offers **Try again** and **Open Settings**. On a narrow page the four Link-to targets sit in one row. A list of more than 300 spools draws only the rows in view.
- **Files tab.** Print files no longer carry a G-code tag on every row; the tag appears only in a folder with more than one kind of file. Time-lapses are spelled the same in the folder tree and their card, the card's own Refresh is gone (the page's Refresh reads them again), and a time-lapse row shows the print's name, with the file name as its tooltip.

### Fixed

- **A temperature that is too high is refused, never lowered to the limit.** Typing 999 into a heater field and leaving it no longer turns it into 320 °C (110 °C for the bed) with Set still on: the number stays as typed, the field says it is out of range and Set stays off. The same holds for the speed field.

### Removed

- **Open Filament Database.** U1 Control no longer offers Open Filament Database presets on the toolhead cards and no longer asks for access to it; the setting is gone from Settings > Connection. Spooler's **Add spool** is where Open Filament Database lives now. A settings file that still has the old option loads as before, and a preset picked earlier, including one U1 Control installed from the Open Filament Database, keeps resolving offline.

## [0.22.1] - 2026-11-28

- Shared UI 5.13.3 with PrimeVue 5.0.6.

## [0.22.0] - 2026-11-28

### Added

- **Apply to project filaments sets the slot colours on an OrcaSlicer that allows it.** OrcaSlicer 2.5 doesn't let a plugin change a filament slot's colour, so the colours were left as they were. When OrcaSlicer has `orca.host.preset.filament.set_slot_color` (proposed in OrcaSlicer/OrcaSlicer#17114), each slot now gets its preset first and then the toolhead's colour, the way picking a colour in the sidebar does. Without it nothing changes: presets are applied and the message still says to set the colours by hand.
- **A slot's colour comes from its Spoolman spool first.** Apply to project filaments takes the colour of the spool bound to the toolhead, then the RFID tag's, then the one the printer reports, so a head whose colour was never set on the printer (reported as white) still gets its spool's colour, the same spool its Spooler preset was picked for.

### Fixed

- **A download from the printer can't fill the disk.** **Save** on the Files page stops at 4 GB (a time-lapse is tens of MB): a file the printer announces as bigger is refused before anything is written, and one that streams past the limit is stopped and its `.part` file removed. The message names the file and the limit ("big.mp4 is larger than 4 GB; nothing was saved"). Other printer answers were already capped.
- **A pasted API key with a line break works and stays one header.** Spaces, tabs, line breaks and other control characters are removed from the printer's API key before use. Before, the plain requests failed on such a key, and the websocket call (emergency stop, camera) wrote the part after the line break as a header of its own.
- **Filament sync reports PLA finishes as PLA.** SnapSpeed/High Speed, Matte, Silk and Wood keep the base material for OrcaSlicer's compatibility checks, following OrcaSlicer #16300. The original sub-type still chooses the Snapmaker or Generic preset, and a linked Spooler preset keeps its id. CF/GF remain distinct materials, including fibre loadings such as CF10, without repeating a suffix already in the material name.

### Changed

- **Choosing a spool for a toolhead is instant.** The spool list is kept (in memory and in the plugin's storage, `spool_cache.json`): a new tab or a restart shows the last list at once, marked "saved list, updating" until Spoolman answers, then the usual re-read replaces it. Linking a spool no longer reads the whole Spoolman list first when the spool is already in it (a restart used to make the first link wait for that read: 1.0 s became 0.4 s with a simulated slow Spoolman), and the page shows the new link at once, putting the old one back if the printer or Spoolman refuses. Spooler's **Assign** from the Stock tab skips its extra Spoolman read the same way.

## [0.21.1] - 2026-11-25

### Changed

- **Spooler presets read as Spooler/<preset>.** The matched preset, the Change list and the **Apply to project filaments** message show a Spooler preset as `Spooler/<preset>` instead of its OrcaSlicer name `_local/spooler/<preset>`; picking or applying it still uses the real preset. Long names in the Change list now wrap instead of being cut off.
- **The print setup opens in under a second.** It used to wait for the G-code, the printer's status, its command list, the stored pressure advance and the top view, one after the other (2.5-8 s on a real U1). Now the printer is asked while the G-code is read, the command list comes from the U1 Control tab when it follows this printer, and the top view is drawn after the window opened, behind a placeholder of the same size. Each step's time goes to the log.

### Fixed

- **The spool chooser no longer holds the page with a large Spoolman inventory.** With thousands of spools, opening a toolhead's spool list drew every spool (about a second each time, far longer in OrcaSlicer), and every status refresh rebuilt all four lists even while closed. The list now draws only the spools in view and is rebuilt only when the spools, the search or the head's material change: 2000 spools open in about 30 ms instead of 1 s. Shared UI foundation 5.12.0.
- **A toolhead's preset match reads the sub-type from its Spoolman spool.** When the printer reports only the material (PETG, with no sub-type or just Basic), the toolhead card and Apply to project filaments now take words such as Matte or Silk from the name of the spool bound to that toolhead: a spool named "Filament Hub PETG Matte White" gets its Matte preset (with "matte" counted as a word of the spool) instead of a plain one. A sub-type the printer or tag reports still wins, and presets picked by hand are remembered under the same keys as before.

## [0.21.0] - 2026-11-24

### Added

- **Load or unload several toolheads at once**, as on the printer's screen. **Load several…** and **Unload several…** on the Toolheads card let you tick the heads (for loading, those with filament waiting at the inlet) and do them with one confirmation. U1 Control sends the screen's own sequence (`AUTO_FEEDING_BATCH`, read from klippy.log): the heads go one after another, the next one preheats with the current one, and the batch is always ended so no nozzle is left hot. Firmware without that macro gets the single loads or unloads in turn. From @xtronets.

### Fixed

- **Dragging on the Printer screen scrolls the printer's screen.** The card only sent taps; a drag now scrolls lists on the touchscreen (it takes effect when you let go). Needs the Extended Firmware's Remote Screen.

## [0.20.0] - 2026-11-24

### Added

- **24-hour or 12-hour clock.** Settings > Language has a **Clock** choice: Automatic (the language's usual clock, as before), 24-hour or 12-hour. It sets how times of day read, such as **Finishes** on the Dashboard; English used to always show a 12-hour clock. Asked for by @BliXem.
- **Hide the matched preset on the toolhead cards.** Settings > Connection has **Show the matched preset on the toolhead cards** (on by default). Turned off, the cards no longer show the OrcaSlicer preset each head gets with its score and Change; Apply to project filaments still uses the same match. From @xtronets (#118).

### Changed

- **The print setup's preview is a real top view.** Instead of a few sampled outer walls drawn as thin lines (a tangle on busy plates), the window shows the print as seen from above: every filament filled in the colour of the toolhead it is mapped to, shaded by height with darker edges so parts and steps read at a glance. A filament printed under another one, like text or an inlay in the first layers, shows through faintly with its outline. The prime tower, skirt and brim are left out so the parts fill the view. Long prints are sampled (all of the top layers, the rest spread over the height), so preparing it stays around a second. From @xtronets (#119).

## [0.19.1] - 2026-11-23

### Added

- **Fuzzy search in the spool chooser.** Typing in a toolhead's spool list finds spools by brand or name with the letters in order ("prus", "creme", "cb" for Crème Brûlée); case and accents do not matter. Spools that fit the toolhead's material stay listed before the others, each group best match first. An ID finds only that spool (`12` or `#12`), never by its letters, and "No spool" is not offered while you search.

### Fixed

- **No more flashing notice and jumping page when you press a control on the Printer tab.** A command waiting for the printer used to open a banner above the content and remove it again, shifting everything down and back up. The wait is now announced to screen readers only, the pressed control shows its spinner, and the answer is still a toast.

## [0.19.0] - 2026-11-22

### Added

- **Bed, nozzle, fans and Home from OrcaSlicer's Device tab** (with u1control as the printer agent). The fan pop-up now offers the part fan and the aux fan and shows their speeds; the part fan used to do nothing, because OrcaSlicer sends it as a fan number the U1 doesn't have. The chamber fan OrcaSlicer also shows doesn't exist on the U1 and is refused. Bed and nozzle temperatures can be changed while the U1 prints or is paused, as on the Dashboard, always within the U1's limits (nozzle 320 °C, bed 110 °C); the nozzle setting is for the active toolhead. Home and the fans stay refused while the U1 prints, is paused, loads or calibrates. Nothing is sent unless you use the control. Builds on @Veisen's work in #72.
- **Light, dark or automatic theme.** Settings > Language has a **Theme** choice: Automatic (follows OrcaSlicer, as before), Light or Dark, for the tab and the print setup window. Headings stay readable when the page and OrcaSlicer use different themes. From @xtronets (#99).

## [0.18.0] - 2026-11-22

### Added

- **See and change the preset each toolhead gets.** Each toolhead card shows the OrcaSlicer preset **Apply to project filaments** gives it, with a score and the reasons (material, manufacturer, subtype words, made for the U1), and marks a close call so you can check it. **Change** picks another preset for that material and remembers it for what the toolhead holds (its Spoolman spool, else its RFID tag, else its manufacturer, material and subtype); **Automatic** forgets it. A preset linked in Spoolman still comes first, then your pick, then Spooler's. Picks are kept in `matches.json`, shared with Spooler and Kobra Control when Spooler is installed.
- **Open Filament Database presets (off by default).** Turn on **Open Filament Database** in Settings > Connection and a toolhead card's **Change** list also offers the community presets from the [Open Filament Database](https://openfilamentdatabase.org) for the head's manufacturer and material, marked "OFD, untuned". Picking one installs it: through Spooler when Spooler is installed and the toolhead has a Spoolman spool, otherwise into U1 Control's own preset bundle (`u1control_ofd`), never into your own presets. The list is read at most once a day and kept for offline use; while the option is off U1 Control never contacts OFD.

### Fixed

- **Time left matches the slicer's estimate.** The Dashboard and OrcaSlicer's Device tab worked out the time left from the time spent so far, so heating, calibration and purge made it hours too long early in a print. It now counts down the slicer's estimate with the print's progress. Thanks to @BliXem for reporting it.
- **The status no longer freezes after the U1 stops answering for a while.** An unexpected error could stop status updates until OrcaSlicer restarted; U1 Control now carries on, and OrcaSlicer's log (`log/python_*.log`) says when the U1 stopped answering, why, and when it came back. Reported by @Vito1973.

### Changed

- Shared Orca UI foundation 5.10.0; the page is 84 kB smaller, so it stays under the size OrcaSlicer on Windows can show.
- Internal: the filament matching code is now shared with Spooler and Kobra Control (presets are picked exactly as before), and the hand-written `profile_overrides` setting is moved into `matches.json` once, keeping the same picks.

## [0.17.1] - 2026-11-22

### Fixed

- **OrcaSlicer no longer asks for network permission once per file.** With a U1 (or Spoolman) first used since OrcaSlicer started, every G-code thumbnail, time-lapse picture and tap on the printer screen raised its own permission prompt, because OrcaSlicer saves a runtime approval for the exact address it saw. U1 Control now asks once for the whole printer (`http://<address>`), which covers every page and port on it, and waits for your answer before reaching the printer for anything else. Thanks to @rp86 for reporting it (#73).
- With u1control as the printer agent, the U1 shows in OrcaSlicer's **Device** tab printer list and connects on a fresh start. OrcaSlicer lists printers before it connects, and the agent announced the U1 only once connected, so it never appeared; it now announces the address from U1 Control's `host` setting or the selected U1 printer preset. The log says why when nothing is listed, and once when the U1 doesn't answer. From @rp86 (#92).
- A toolhead card no longer says "filament at inlet" when the filament is in the head. From @xtronets (#91).

## [0.17.0] - 2026-11-21

### Added

- **Nozzle check before sending.** Firmware 1.6.0 and newer report whether each toolhead has a Standard or a High Flow nozzle. The U1 print setup now compares it with the nozzle each filament was sliced for, and a filament headed for a toolhead with the other nozzle is a warning you confirm before sending, like another material. With the print setup turned off such a print is refused. On older firmware, or an OrcaSlicer that doesn't say, there is no check and no warning.
- **multiACE support.** When [multiACE](https://github.com/decay71/multiACE) runs on the U1 (multi or head mode), U1 Control steps aside: it sends no toolhead map and leaves the G-code as sliced, so multiACE routes the filaments and its own tools accept the file. The print setup says so and still sends the print options. U1 Control never runs code the printer serves.
- **Filament units widget** for multiACE, in the Dashboard's widget list (**Edit layout > Add**): each unit with its slots, colours and materials, which slot feeds which toolhead, temperature, humidity and drying with the time left. **Dry** and **Stop drying** ask first, use multiACE's own temperature and time for that unit, and are refused while the U1 prints or multiACE swaps. Nothing starts or restarts by itself.
- **Pressure advance per spool.** A toolhead card shows the pressure advance the head has now; **Save to spool** keeps it on the linked Spoolman spool, for the nozzle it has (`pressure_advance_matrix`, the same field and keys as SpoolLink's pressure advance and multiACE, so the value moves with the spool). In the print setup, **Use the pressure advance stored on the spools** applies the saved values at print start, after the start sequence, only when you tick it.

### Changed

- **A new default dashboard**, arranged by hand: the print over the toolheads on the left; the temperatures and the controls, then the camera and the printer screen, then the console on the right. A Default never arranged (0.16.0's included) gets it; layouts you saved stay exactly as saved. With multiACE running, the filament units join it under the toolheads.
- The page is smaller: 29 texts nothing showed any more are gone, in every language. The plugin file is about 7 kB smaller (comment lines left out of the shipped modules, line numbers kept, and tighter compression).

## [0.16.2] - 2026-11-21

### Fixed

- **OrcaSlicer's Print button works when the U1's address was typed only in U1 Control.** OrcaSlicer turns on **Print** only when the selected printer preset has an address; without one it offers only **Export G-code**, and U1 print setup never runs. In Automagic mode U1 Control now copies its printer address into a U1 printer preset that has none, as it adds U1 print setup to the process preset (save the printer preset to keep it); then pick **Print** from the arrow next to the export button. In Expert mode, with adding turned off, it says what to do instead. Thanks to @bluecobras09 for reporting it.
- **Install steps say where OrcaSlicer's Plugins dialog is.** On macOS it is **File > Plugins** in the menu bar; on Windows and Linux it is behind the small **▾** arrow next to **File** at the top left of the window, not inside the File menu. The README, the Orca Cloud page and the printer-agent steps say so. Thanks to @Robbosfx.
- The Extended Firmware's settings page is in Czech when U1 Control is: group, setting and option names and descriptions. Text the firmware adds later stays English. Translation by @Veisen.
- U1 Control's log lines now go to OrcaSlicer's `log/python_*.log` file. OrcaSlicer copies only a plugin's error output into that file, so they were missing from it. From @Veisen's fork.

## [0.16.1] - 2026-11-21

### Changed

- Shared UI 5.6.2.

### Fixed

- **The print setup window no longer gives up after 20 seconds while OrcaSlicer is still busy.** OrcaSlicer opens the window only once it is free (for example after loading the preview of a long print), and the send failed with "the print setup window didn't open" before it appeared. U1 Control now waits up to a minute for the window, and once the window is up it waits for its page however long it takes to load.
- **"Apply to project filaments" says when the colours were not changed.** OrcaSlicer 2.5 doesn't let plugins set a filament's colour, so the presets were applied and the colours stayed as they were without a word. The result now says so; set the colours by hand until OrcaSlicer allows it.
- **The print setup's plate preview shows the whole print, not a few lines.** A long print showed only its top layer (sometimes a single triangle). The preview now draws the outer walls of layers spread over the whole height, from the first layer up, and is built about ten times faster, so the window opens sooner.
- **Sending from the print setup is faster for long prints.** The G-code fixes after "Apply & continue" took about 6 seconds on a 13-hour print and now take about 2, with the same result. The printer is checked again after that work, right before anything is sent.
- **A printer address with https or a path (a reverse proxy, `https://example.com/u1`) works as the printer agent too.** Connecting from OrcaSlicer's Device tab, and a job sent to such an address from the Multi-device tab, dropped the https and the path and could not reach the U1.
- **Spoolman follow no longer changes a toolhead's filament while the U1 is printing or loading.** A filament change seen mid-print or mid-load now waits and is applied once the U1 is idle, like a manual link.
- The Device tab's heat-and-wait lines (`M109`, `M190`) get the same limits as setting a temperature: refused above the U1's maximum, for a toolhead that doesn't exist, or while the U1 is busy.
- Saving the print setup's changes to the G-code writes a new file and then swaps it in, so a failure halfway can't leave a cut-off G-code behind.
- Printing the G-code folder itself from the Files tab is refused with a clear message instead of an error from the printer.
- A file whose thumbnails have no size listed still shows its thumbnail.
- Names and settings with a trailing line break are refused like any other bad name.

## [0.16.0] - 2026-11-21

### Added

- **Your own dashboard.** **Edit layout** on the Dashboard: drag a widget to move it, drag its edges or corners to resize it (it snaps to the grid and keeps a sensible least size), remove it, or add one from the list of every widget: Status, Toolheads, Controls, Temperatures & fans, Camera, Printer screen, G-code console and a Files shortcut. Widgets with settings have a gear: the camera's picture shape, how many console lines are kept, which temperatures show. The keyboard works too: arrow keys move a widget, Shift and the arrow keys resize it, Delete removes it. **Save layout** keeps it. Make named layouts, switch between them, rename, delete or reset one to the default. They are saved in U1 Control's settings, so they come back after a restart. Each widget fits its content to its size: the camera keeps its shape, a taller console shows more lines, a small temperatures widget is compact. The camera, the screen and the console can be maximised. A narrow window shows the widgets in one column.
- **The default dashboard in two halves**, as arranged by hand: the print over the toolheads (two by two) on the left; the controls over the temperatures and fans beside the camera, then the printer screen, on the right; the console across the bottom. Denser cards: toolhead cards with a smaller spool beside the name, the heater reading and its field on one line where there is room, a smaller feeder line; the stepper drivers two to a row; shorter control rows. Rows now grow to fit their content, so nothing is cut off at any window width and both halves always end level; the print block is only as tall as it needs. A Default never arranged gets this layout; arranged layouts stay exactly as saved. Shared UI 5.6.0.

- Czech translation (thanks @Veisen, from #72). The tab, the U1 print setup window and the messages in OrcaSlicer's Print dialog follow an OrcaSlicer set to Czech (cs_CZ), or pick **Čeština** under **Settings > Language**. Counts use Czech plural forms (1 video, 3 videa, 5 videí).
- **Park** on the toolhead card of the head that is on the carriage puts it back in its dock (`PARK_EXTRUDER`, `PARK_EXTRUDER1`..`3`), for example after a manual bed mesh left it picked up. It asks first, is hidden while a print runs and, like Load and Unload, waits until the U1 is idle. The plugin checks the head is still on the carriage right before sending, so a card that is out of date can't make the printer home for nothing.
- **Temperatures & fans** on the Dashboard (thanks @Veisen, from #72): the chamber temperature, each stepper driver (temperature of the X and Y drivers, and OK, **Hot (warning)** or **Overheated** for every driver, a dash while its motor is off), and the speed of every fan: part cooling, auxiliary, and the top cover's exhaust and recirculation fans. The part cooling and auxiliary fans can be set there, only while the U1 is idle; the top-cover fans stay in **Controls**.

### Changed

- Shared UI 5.6.1.
- The G-code console is now a Dashboard widget, part of the default layout, instead of a tab of its own.
- Shared UI 5.4.0 (the dashboard grid).
- The print setup's path preview samples 1600 segments instead of 4000 (still more than its 160 px drawing shows), so a long plate keeps its preview under the page limit with the bigger page.
- A toolhead whose filament was unloaded but whose spool still sits in the feeder (feeder state `preload_finish`) now says **Not in the head** instead of looking loaded, and the feeder line reads in words (in the head, at the inlet, waiting for filament, unloaded) instead of the raw firmware state.

### Fixed

- **The Stock tab no longer waits for ever.** With Spooler not installed, not running or sharing no stock list, the tab said "Waiting for Spooler's stock list…" indefinitely. It now lists the spools straight from the Spoolman U1 Control uses (its own address, the printer's Spoolman link, or the one Spooler uses), says so, and linking a spool to a toolhead works as usual. With no Spoolman anywhere it says to set an address in **Settings > Connection & Spoolman**, with a button to get there.
- **Print-by-object tool changes can't send the head down into the print.** When the G-code had no `max_print_height`, the tool-change lift fix turned the profile's relative 1.5 mm hop into an absolute move to Z 1.5, which would drive the nozzle into objects already printed. That hop is now left as the relative lift it is.
- If the pre-print script couldn't reach the U1 (a timeout, the printer busy), the print setup had already marked the G-code as done, so sending it again skipped the toolhead map and print options. The G-code is marked only once the script went through.
- With OrcaSlicer's Print dialog, the slots picked there no longer get replaced by the automatic choice a few seconds after the U1 print setup opens; **Auto map** still re-picks every one.
- A download from the printer (a timelapse, for example) that the connection cut short is reported as incomplete instead of being saved as if it were the whole file.
- Opening the tab or switching printers no longer waits behind a long console command (a heat-and-wait, a homing): the connection is made at once.
- A printer address written with a login (`http://user:password@…`) works: the login is dropped instead of breaking every request and showing the password.
- While Klipper starts, shuts down or reports a state U1 Control doesn't know, OrcaSlicer's Device tab no longer shows a print running.
- **Discard** of a print interrupted by a power cut waits until the U1 is idle, like **Resume**.
- A printer that answers the connection check with an empty reply no longer makes connecting fail with an internal error.
- Building the plugin stops with a message when the shared UI's licence texts are missing (`npm ci` not run in `ui/`), instead of making a package without them.

- A job from OrcaSlicer goes to the U1 it names (the print's printer address, as OrcaSlicer's **Multi-device** tab sends it), not to the U1 the agent is connected to; the connected U1 still gets the jobs that name it.
- **Multi-colour spools show every colour.** A toolhead loaded with a multi-colour spool set up on the printer (`filament_color_multi`) showed only its first colour. Its card's strip and spool, the Stock tab, the printer photo and the print setup now show all of them, side by side, and OrcaSlicer's filament sync receives them too.
- **A loaded spool nobody has named is no longer called empty.** A toolhead whose spool has no tag and was never set up on the screen reports NONE for everything; its card said **Empty / No filament** while the feeder said the filament was in the head. It now reads **Unnamed filament** in its colour, the print setup says so instead of "empty", and **Apply to project filaments** keeps the project filament for that head, as OrcaSlicer's own U1 sync does.
- Toolhead cards are only as tall as their content: no blank band between the feeder line and Load / Unload when the dashboard row is taller.
- OrcaSlicer's **Device** tab and Print dialog, with u1control as the printer agent (thanks @Veisen, from #72):
  - The four toolheads now reach OrcaSlicer: the filament block is sent nested the way OrcaSlicer reads it (`print.ams.ams`), so the Device tab shows them and **Sync from AMS** gets each toolhead's preset, multicolour spools and material variants included.
  - On a stock OrcaSlicer 2.5.1 the U1 is now a Snapmaker U1, not an "Unknown" model: every status update carries the U1's model id. 2.5.1 names the printer after the preset's model name, which matches no model, so the Print and Send dialogs refused it ("not compatible with the print file configuration"), their filament list showed only **Ext**, and **Sync filament** and the sync badges in Prepare did nothing. Earlier the id went only into discovery, which 2.5.1 runs before the printer is connected.
  - The Device tab shows the picture of the file being printed (the largest thumbnail Moonraker has for it) instead of the placeholder, and the toolheads' unit is called U1 rather than after a Bambu AMS.
  - The Print dialog's **Flow calibration** box shows again: the status keeps the bit OrcaSlicer reads it from.
  - The Device tab shows the printer's camera (Moonraker's first webcam, read again at each connection). A webcam that streams MJPEG plays as a stream. On the stock firmware, which lists no webcam, it is the U1's own camera picture, kept current while the Device tab shows it (`camera.start_monitor`, as U1 Control's own camera does).
  - The Device tab's speed levels set the print speed (silent 50 %, standard 100 %, sport 124 %, ludicrous 166 %, `M220`), and show the U1's current speed factor.
  - The chamber temperature shows in the Device tab.
  - **Home**, the bed and nozzle temperatures and the fan from the Device tab are sent only while the U1 is idle (not printing, paused, loading or calibrating), temperatures from 0 up to the U1's limits (nozzle 320 °C, bed 110 °C), a toolhead from T1 to T4. Anything else is refused and logged, and nothing reaches the printer.

## [0.15.2] - 2026-11-20

### Fixed
- Deleting one file no longer says "They are removed from the printer". The confirmation now reads "Deleting from the printer can't be undone." in every language.
- Activating the plugin no longer makes OrcaSlicer ask for the Python audit event "open" with no file named. The tab icon module is now loaded with the plugin, so OrcaSlicer no longer sees a write to its Python cache without a path, which it can only show as a permission prompt with no target.

## [0.15.1] - 2026-11-20

### Changed
- The page ships in the plugin as a plain `u1control/app.html` file next to the code, instead of a compressed, base64-encoded block inside a Python file. Nothing changes in OrcaSlicer.

## [0.15.0] - 2026-11-19

### Changed

- The whole tab is redrawn on the shared interface 5.0: OrcaSlicer's own greys and teal on every page, with U1 Control's blue only on its mark and under the open tab. Colour is kept for what it tells you: icons, states, alerts, level bars (green, amber when low, red when almost empty) and the 4 px strip of a filament's colour on its toolhead card.
- **Dashboard**: one page header with the printer's name, address and firmware and **Apply to project filaments**; a compact status block with the small printer picture, the progress, the times and the print's own buttons (**Pause** only while it prints, **Resume** only while it is paused, **Cancel print** as a red outline); the four toolheads; one **Controls** module (Temperature, Machine); the camera in a box that keeps its size, with the frame rate and **Save picture** in its header.
- **Stock** is its own tab, with the number of spools on it: choose the toolhead on the left, then **Link to T1** on a spool's row. A spool already there says **Linked**. It is no longer on the Dashboard.
- **Files**: the printer's folders are a tree beside the list. Select several files, **Move to…** a folder or drag them onto one in the tree, or **Delete** them with one question that names them. The selected file's details, **Print**, **Save** and **Rename** are beside the list; a print file can now be saved to the computer too. The open folder can be renamed, moved or deleted, and the camera folder is marked read only.
- **Files** opens newest first again (any column can still be sorted). When the files can't be read, the list says so with **Try again** and keeps the folder tree. **New folder** and the open folder's rename, move and delete sit beside the folder's name.
- After files are deleted or moved, the keyboard stays in the list instead of going back to the top of the page.
- In a narrow tab, the file list keeps its rows in sight when a file's details are open under it: the details take a share of the height and scroll inside it.
- The file list's wording matches Kobra Control's: **Search by name**, "Showing 1 of 12 files" while a search is typed, "3 files deleted.", and a print file is tagged G-code.
- The camera picture is shown whole, with bars when it is not 16:9, instead of being cropped to the box.
- Explanations that sat under a module (the frame rate, how Spoolman is reached, what the project sync does) are behind an (i) next to its title.
- The print setup window shows each project filament's colour as the same thin strip.
- The print setup's plate preview is drawn from at most 6,000 moves (was 8,000), so a long plate still shows it now that the page is larger. It is 160 px wide: nothing visible is lost.
- The README and Orca Cloud pictures show the new look, in English and Brazilian Portuguese. The README's Dashboard picture shows the whole page, and the print setup one the whole window.

## [0.14.1] - 2026-11-19

### Fixed

- A spool assigned to a toolhead in Spooler now shows in U1 Control without reconnecting: the tab re-reads Spoolman every 30 s while it is visible (Settings > Connection > **Refresh Spoolman every**: 10 to 300 s, or off), and at once when Spooler says it changed a link. Hidden, it pauses; after failed reads it waits longer, up to 5 minutes, and says "Spoolman unreachable, retrying". A link made in U1 Control likewise shows in Spooler's open tab at once.
- On Windows, **U1 Control — print setup** could still stay blank for a G-code file with a very large embedded thumbnail: the page was too big for OrcaSlicer on Windows even without the path preview. Such a page now opens without the thumbnail, and shows the printer icon in its place.

## [0.14.0] - 2026-11-19

### Changed

- Settings is split into pages: a list of pages beside the open one, or in a narrow window the list first and one page at a time with a Back button. Settings opens on the page you used last, and a page that needs attention is marked in the list. "Open Settings" with no printer set up opens Connection, and the print setup's "Plugin settings" opens Print setup.
- A toolhead with filament loaded but no linked Spoolman spool (or a spool without a full weight) shows a full reel in its colour with a small "?" badge, because the amount is unknown. Before, it showed the bare reel, which looked just like a toolhead with nothing loaded; an empty toolhead still shows the bare reel.

### Fixed

- On Windows, **U1 Control — print setup** stayed blank and gave up with "the print setup window didn't open (OrcaSlicer was busy); nothing was sent". The plate's path preview made the page too big for OrcaSlicer on Windows. The preview is now smaller, and a page that would still be too big opens without it (the thumbnail stays). Thanks to @xtronets for the fix (#53).

## [0.13.0] - 2026-11-18

### Changed

- Spool pictures show how much filament is left, as Spoolman reports it: on the toolhead cards, in the Spoolman spool pickers on the Dashboard and in the print setup's Heads settings, and under each filament in the print setup. A toolhead with no linked Spoolman spool, or a spool without a full weight, shows an empty reel instead of a guessed amount. The printer itself doesn't report what's left: an RFID tag only carries the spool's full weight.

### Fixed

- Without Spoolman, the message "Spoolman usage for <file> waits for a retry: Spoolman not configured" kept coming back, even with **Report filament use to Spoolman** turned off. Prints are now only kept for Spoolman when a Spoolman address is set and reporting is on, and turning reporting off or clearing the address quietly drops the ones still waiting. Old waiting prints are cleared when U1 Control starts, so there is nothing to delete by hand. Thanks to @rehlers for reporting it (#47).
- With the camera on, OrcaSlicer asked for network permission again for every picture. Now it asks once for each printer and for Spoolman. Thanks to @rp86 for reporting it (#48).
- Printer addresses behind a reverse proxy work: `https://host`, `https://host:port` and addresses with a path such as `https://example.com/u1`. Plain IP addresses and bare hostnames work as before.
- **Sync heads to project** no longer fails on OrcaSlicer 2.5 because of filament colours. OrcaSlicer 2.5 doesn't let a plugin set a project filament's colour, so the sync applies the filament presets and leaves the colours as they are.

## [0.12.2] - 2026-11-17

### Fixed

- Publishing to Orca Cloud: the automated permission review of the 0.12.1 wheel ran for about five and a half minutes and timed out six times before it went through (0.12.0 took under a minute). The wheel carried the 1.2 MB page as readable text inside a Python file; it now carries it compressed (zlib + base64), as Spooler does, so the wheel holds about 1.1 MB of Python instead of 1.7 MB. The page, the icon and everything the plugin does are unchanged.

## [0.12.1] - 2026-11-17

### Added

- Polish (pl) translation. Thanks to @xtronets for asking (u1control#20). The tab, the U1 print setup window and the messages in OrcaSlicer's Print dialog follow an OrcaSlicer set to Polish (pl_PL), or pick **Polski** under **Settings > Language**. Counts use Polish plural forms (1 nagranie, 2 nagrania, 5 nagrań).
- **U1 Control — print setup**, redesigned. The window shows the print at the top: plate picture, name, time, weight, layers and tool changes, all read from the sliced G-code. Next to it are the printer's name, address and Ready/Busy state. Each filament has a card with its colour, material and grams, a U1 toolhead drawing whose filament strand takes the mapped spool's colour (Spoolman's colour first, then the printer's), the head it prints from, and that head's material and Spoolman spool. Click a card, or press Enter on it, to choose another head. A small top view of the print shows every filament in its head's colour.
- **Refresh** reads the toolheads again, **Auto mapping** matches every filament by material and colour again, and **Heads settings** edits each head's filament and Spoolman spool in place, with the same commands as the Dashboard.
- The options sit in one row: auto bed leveling, dynamic flow calibration (**…** picks the heads to calibrate), time-lapse, and the top cover (**…** holds the mode and the exhaust and recirculation fans, each Auto, Off or a set speed). The exhaust fan stays off while the cover keeps the chamber warm. **Print preferences** holds spaghetti detection and the foreign object check (low or high), air printing detection, which is the firmware's tangle detection (low, medium or high), auto-refill, refill from any colour, unload when done and light off when done. A control appears only when the printer's command list has its command.
- While the U1 is busy, the window says the settings can't change during a print and **Apply & continue** stays off.
- **Plugin settings** at the bottom opens the U1 Control tab on Settings, where you see it once the window is closed.
- Printing through OrcaSlicer's own Print dialog (printer agent `u1control`) opens this window too, after OrcaSlicer's dialog and before anything is sent. It starts from the slots and options picked there, and what you leave in the window is exactly what is sent. **Don't send**, or cancelling the job in OrcaSlicer, sends nothing, and after 15 minutes the window gives up. OrcaSlicer always opens its own Print dialog first: no plugin hook can replace it, so U1 Control's window is the second step.
- The setting is now **Show print setup before sending**, on or off and on by default. With it off, OrcaSlicer's choice is sent as is, but a different material, an empty toolhead or a busy U1 is still refused. An Expert setting stored as "never" reads as off.
- **Remember these options** decides whether the options chosen become the next print's defaults.
- A Spoolman spool can name your own OrcaSlicer filament preset in the extra field `orca_filament_preset` (on the spool, else on its filament): **Apply to project filaments** picks that preset for its toolhead, so tuned values are kept. It must be a user preset compatible with the selected printer; otherwise the usual preset is used and U1 Control says so once per name. OrcaSlicer's **Sync filaments** loads it too when it is a standalone preset with its own `filament_id`; a preset that inherits a parent can't be loaded that way (OrcaSlicer loads the parent), so those toolheads report what they did before. Thanks to @Fragmon for asking ([#11](https://github.com/bloodf/u1control/issues/11)).
- **Settings > Requirements** lists what some features need that U1 Control can't install by itself, whether each one is there, what it is for and how to get it, with **Check again**:
  - **Spoolman** and the **Spooler** plugin rows that 4.2 added under Settings > Spoolman now live here too, so there is one Requirements section.
  - **OrcaSlicer printer agents** (only for OrcaSlicer's own Print dialog and Device tab): **On** once OrcaSlicer connects to the U1 through the u1control agent or reports it as the selected printer's agent, else **Not detected** with the steps (Preferences > Developer > Experimental Features > Use printer agents instead of print hosts, restart, Printer Agent = u1control in a copy of the printer preset). Plugins can't read the preference itself, so nothing is turned off because of it.
  - **U1 Extended Firmware**: from the printer's firmware check, unknown until a U1 answers; when it is the official firmware, how to install it (project page, Advanced Mode, `firmware_config: true` under `[web]`).
  - **Spoolman**: set (an address in Settings, or the printer's own Moonraker `[spoolman]`), not set, or not known yet. No extra network check: it comes from the Spoolman link u1control already makes.
- The checks run only when the tab asks, never while OrcaSlicer loads the plugin.
- On the official firmware the printer screen card stays on the Dashboard, off, with "Needs the U1 Extended Firmware" instead of disappearing.
- With no Spoolman anywhere (the printer says it has none and no address is set), linking a spool from Spooler's stock is off with the reason. A printer that doesn't answer leaves Spoolman as not known yet, never "not set".
- When Spoolman can't be read, the automatic spool follow waits before trying again (30 s, doubling up to 5 min, back to normal once it works) and says so once, instead of retrying and warning on every filament change. The change it missed is tried again after the wait.
- Docs: the printer agent steps now name Preferences > Developer > Experimental Features, the restart and the copy of the printer preset.

### Changed
- The plugin icon is the new brand tile. The U1 Control tab in OrcaSlicer shows the blue tile instead of the old white line drawing.
- The Dashboard's status card now shows the U1 itself, as a photo, in place of the small printer icon. The four spools on its side holders (T1 and T2 on the left, T3 and T4 on the right) take the colour of the Spoolman spool linked to each toolhead (every colour of a multi-colour spool, side by side), else the colour the printer reports; an empty holder shows a faded grey reel. The wound strands and the light of the photo stay, only the colour changes. While printing, the active toolhead's spool is softly lit. Screen readers hear what each toolhead holds ("T1 orange PLA, T2 empty…"). Printer photo: Snapmaker product image (see NOTICE.md).
- Spools are drawn with the photo spool again.
- The page fills the whole tab at every height, also after the window is resized: no more grey under a short page.
- Settings are tabs: one section at a time, and the save bar stays on screen at any window height.
- Notifications appear bottom-left and each one can be closed; warnings and notices on the page can be dismissed.
- Notifications wait while OrcaSlicer is in another tab or app; errors stay until closed. A closed warning stays closed
  (also after a reload) until its problem goes away, and shows again when it comes back. The power-loss notice, which
  holds Resume and Discard, can no longer be closed. Check again for Spooler gives up after 10 s and says so.

### Fixed

- Spoolman preset links (`orca_filament_preset`): a name that matches several presets only ignoring case now says so instead of "not found"; the Device tab's sync gives the same once-per-name notice; a value that is JSON but not text (null, true, a number, a list) counts as empty; an unreadable preset list or preset file no longer stops the rest and is logged once.
- OrcaSlicer's "sync from AMS" no longer turns every toolhead into "Generic PLA". The Device tab sent an empty filament id for every tray, because OrcaSlicer's plugin API doesn't show a preset's `filament_id`, and OrcaSlicer reads an empty id as Generic PLA. A toolhead linked to a Spoolman spool now reports the id of that spool's Spooler preset (from Spooler's `profiles.json`; Spooler's presets are standalone copies now, which OrcaSlicer's sync can load), so sync loads that preset. Any other loaded toolhead reports the Generic preset of its real material, also for materials such as "PLA WOOD", "PETG-CF". The links are read from Spoolman when the printer connects, so this works without opening the tab.
- "Apply to project filaments" uses the spool's own Spooler preset when Spooler makes presets per spool, instead of the preset of the filament's lowest-numbered spool.
- OrcaSlicer could close by itself at start-up, or while the Device tab was open, if one of the status updates
  U1 Control hands to it failed. Such a failure is now written to the log and OrcaSlicer keeps running.
- U1 Control now reads OrcaSlicer's presets only on OrcaSlicer's own UI thread when it adds "U1 print setup" to a
  process preset, syncs the toolheads to the project filaments (from the tab or Plugins > Run), checks the U1
  connection, and applies Snapmaker Orca's U1 process tuning. Before, it read them from a thread of its own while
  OrcaSlicer might be changing them. The preset changes themselves are still made off the UI thread, as OrcaSlicer
  requires. If OrcaSlicer is too busy to answer within a few seconds, these actions say so and can be tried again.

## [0.12.0] - 2026-11-16

- U1 Control now speaks Spanish, German and Simplified Chinese as well as English and Portuguese: the U1 Control tab (Dashboard, Files with Time-lapses, Console, Settings), the U1 print setup window, confirmations, empty states, notices and errors, and the progress and error messages u1control shows in OrcaSlicer's Print dialog.
- The language follows OrcaSlicer's (Spanish, German, Simplified Chinese; Traditional Chinese shows Simplified Chinese; any language U1 Control doesn't have shows English). **Settings > Language** still lets you pick one by hand: Español, Deutsch or 简体中文 now join English and Português (Brasil).
- Words shared with OrcaSlicer (toolhead, nozzle, bed, preset, time-lapse…) are the ones OrcaSlicer uses in that language. German uses "Sie".
- Numbers, temperatures, sizes, dates and durations are written the way each language writes them (for example 1.234,5 g and 16.11.26 in German, 1 小时 5 分钟 in Chinese).
- Text that comes from the printer, Spoolman or the system (Klipper errors, file names, vendor names) is shown as it came, never translated.
- On a narrow tab, a panel's buttons now wrap under each other when their labels are long, instead of making the page scroll sideways.
- On a phone-narrow tab, the connection state and printer name get their own line under the bar and the tabs drop their icons, so a long Emergency stop label (Spanish, German) no longer cuts them.
- Temperature and speed fields take a decimal point as well as the language's own decimal sign: typing or pasting 2.5 in German, Spanish or Portuguese used to give 25. The value sent is still rounded to a whole number.
- Plugins > Run > Check U1 connection says "official firmware" or "Extended Firmware" in every language, and the top cover mode in the "U1 G-code prepared" notice is translated.

## [0.11.0] - 2026-11-16

- Files: a new **Time-lapses** section lists every video the U1 recorded, newest first, with its cover picture, the print's name, the date and the size. **Refresh** reads the list again. The length of a video is not shown, because the printer doesn't report it.
- **Save** copies a video to `Downloads/u1control` on your computer, never over a file that is already there, and says where it went.
- **Delete** asks first, then removes the video together with its cover and last-frame pictures from the printer. Deleting a time-lapse used to fail ("Path not available for DELETE"): the U1 shares the folder twice, and the "Timelapses & camera" folder of the file list is the read-only one. The new section uses the one that can be written. Deleting from "Timelapses & camera" itself still fails; use the Time-lapses section.
- Saving and deleting work while the U1 prints. In this section, a video can't be deleted while it is being saved, or saved while it is being deleted.
- A video without a cover shows an icon. A printer whose firmware has no time-lapse folder says so instead of showing an error.
- The section is in English and Portuguese, and on a narrow tab the date and size move under the name so Save and Delete stay on screen.
- Checked against a fake U1 only. The folder and file names come from a real U1 (2026-11-16), but listing, covers, Save and Delete of this version have not been run against a printer yet.

## [0.10.1] - 2026-11-16

- Printer agent: connecting to another U1 now switches the printer's id, address, key and status thread in one step. Before, for a moment while switching, the agent could pair the new printer's id with the old connection.

## [0.10.0] - 2026-11-16

- u1control is now also a printer agent, so OrcaSlicer's own Print dialog and Device tab work with the U1. To switch: in OrcaSlicer's **Preferences** turn on **Use printer agents instead of print hosts**, then in your U1 printer preset set **Printer Agent** to `u1control` and the host to the U1's IP, and save the preset. The print-host way (U1 print setup) keeps working as before.
- Print dialog: the four toolheads are the four slots, each with its filament and colour. The slot you pick for each filament is the toolhead that prints it; a filament you leave unpicked gets the toolhead u1control matches by material and colour.
- Print dialog: **Auto Bed Leveling**, **Flow Dynamics Calibration** and **Timelapse** start ticked in OrcaSlicer's dialog, so U1 Control's own print options decide what is used: each runs only when its box is ticked and it is on in U1 Control (by default bed leveling and flow calibration are on and time-lapse is off). Unticking a box turns that option off. OrcaSlicer remembers the box; tick it again to go back to U1 Control's setting. Auto-refill, refill from any colour, tangle detection, unload when done and light off when done come from U1 Control's settings (the options you last chose), or stay as the printer has them.
- Print from the dialog applies the same G-code fixes as U1 print setup, uploads the file, sends the toolhead map and options, then starts the print. A busy U1 (printing, loading, calibrating, updating), an empty toolhead or another material in a picked slot stops it before anything is sent, and the reason shows in OrcaSlicer's dialog. Filament use is booked in Spoolman as for prints sent through U1 print setup.
- The printer state and the picked toolheads are checked again after the upload; if the U1 became busy or a toolhead changed, the file stays on the U1 and the print isn't started. Cancelling in OrcaSlicer up to the moment the print starts starts nothing.
- **Send** uploads the fixed G-code without starting it, and refuses the name of the file the U1 is printing. A .gcode.3mf job is sent as its plate's G-code.
- Device tab: pause, resume and stop are sent at once. G-code lines and the light switch run one at a time, in the order you give them; a G-code line may take up to 10 minutes (homing, heating), as in the Console. Commands still waiting when OrcaSlicer disconnects from the U1 are dropped, never sent later.
- The printer preset's port and HTTPS setting are used as OrcaSlicer gives them. Work files left by a print interrupted when OrcaSlicer closed are removed the next time the plugin loads.
- Device tab: status, temperatures, progress, layers, the four toolheads and the chamber light, with pause, resume, stop, the light switch and the G-code lines OrcaSlicer sends.
- Settings > Print setup and the README say how to switch to the agent (English and Portuguese).
- OrcaSlicer asks once, when the plugin loads, to let u1control read the sliced job from its temp folder; the agent needs this to send a print. On Windows that folder is your whole `%TEMP%` (read only), because OrcaSlicer writes the job there directly.
- Untested on a real printer (built from Snapmaker's firmware 2.1.0 source and OrcaSlicer 2.5.0 source, checked against a fake U1 only):
  - that OrcaSlicer's dialog shows **Flow Dynamics Calibration** and **Timelapse** for this agent (`support_flow_calibration`, `support_timelapse` in the status push);
  - that the dialog's slot numbers arrive as toolheads 1 to 4 for this one-unit, four-slot push (`ams_mapping`);
  - that flow calibration (`FLOW_CALIBRATE`) and time-lapse (`TIME_LAPSE_CAMERA`) set by `SET_PRINT_PREFERENCES` right before the print starts take effect;
  - that OrcaSlicer's dialog shows the reason u1control gives when it stops a print;
  - the Device tab's light switch and G-code lines.
  Bed leveling, the toolhead map and the extended options use the same commands as U1 print setup.
- Not used: firmware 2.1.0's `SDCARD_PRINT_FILE_WITH_PARAMETERS`, which can't be detected safely on older firmware. Resonance compensation is not offered: OrcaSlicer never sends it, and the firmware's per-print setting has no effect that could be confirmed.

## [0.9.1] - 2026-11-15

- Screen readers: "U1 unreachable" and "doesn't answer" are announced at once again, as before 0.9.0; connecting, busy and the other reasons stay polite.
- Screen readers: the late-status notice is announced once. Its age, which changes every second, is shown but no longer read out again and again; the state in the top bar still says it.
- Tests: the stock Link buttons are off and point at the page's reason while the printer is offline or connecting.

## [0.9.0] - 2026-11-15

- New look, shared with the other Orca plugins: a cobalt bar at the top with the printer's name, address, firmware and connection state, the four tabs (Dashboard, Files, Console, Settings) and **Emergency stop**, which stays in the bar on every tab and still asks first. Panels have coloured headers and icons, the text uses the Manrope font, and light and dark follow OrcaSlicer.
- Dashboard: the print is the panel at the top left, with a drawing of the U1, the file, the percentage, the layer and elapsed, left and finish times. Pause, Resume and Cancel print sit under it; Cancel is red, at the far end and still asks.
- Toolheads: each toolhead is a card with its filament colour across the top, the spool drawn with what is left of the linked Spoolman spool, and its own nozzle temperature with Set and Off (these used to be in the status card). Load, Unload, Edit and Read RFID are at the bottom of each card. Bed, speed, top cover and chamber light are in a Bed and chamber panel.
- Why controls are off (no printer, offline, connecting, busy) is said once under the bar, on every tab, instead of next to each control.
- No printer chosen yet: the Dashboard shows the U1 with Open Settings and Try again, and the stock list stays below.
- Unconfirmed filament use is one warning line with **Review**; the list and "I checked it in Spoolman" open from there.
- The camera is one line while it is off; the frame rate choice is unchanged. Stock, Files, Console, the firmware card and Settings use the same panels; Settings has an index of its sections and one Save bar at the bottom.
- Every confirmation, every control that waits for the print to end and every message is unchanged. The page is smaller: the spool pictures are now drawn instead of embedded.
- The wheel also carries the licences of the Lucide icons (ISC) and the Manrope font (SIL OFL 1.1).

## [0.8.0] - 2026-11-15

- Stock (Spooler) on the Dashboard: in OrcaSlicer's web view each spool picture in the list grew to 40 × 160 px, squeezed out of shape, so a row was about 170 px tall, only two spools fitted and the last picture ran into the note under the list. The picture is now a fixed 40 px square (undistorted), rows keep their text height and the list scrolls inside its area.
- Stock (Spooler): "U1 Control reaches Spoolman through the printer…" is a plain line instead of a bordered box that looked like a text field.
- Toolheads: when the printer is busy, "The printer is busy (printing, loading or calibrating)" is shown once above the four toolheads instead of under each one. Edit, Load and Unload stay off and point to it for screen readers.
- Camera: choose the live view's frame rate on the camera card (5, 10, 15 or 30 fps; 5 stays the default). It is the most U1 Control asks for: the printer decides how often its camera picture changes (the official firmware renews it at its own pace) and each picture passes through OrcaSlicer one at a time, so the rate you see can be lower. When the picture hasn't changed, it is not sent to the page again and U1 Control asks less often, down to once a second, then speeds up again (never past the chosen rate) once the picture changes. At most the chosen rate of requests reaches the printer, and about one a second while the picture stands still. See docs/settings.md.
- Settings: a new Print setup card says whether the selected process preset runs U1 print setup (the toolhead choice), when its pop-up opens in Automagic, how to be asked every time (Expert, Print setup pop-up: always), and which ways of sending skip it (Export G-code, Print on the Files page, OrcaSlicer's "Use printer agents instead of print hosts"). When the step is missing it says how to add it, and only promises the automatic add while "Add U1 print setup to U1 process presets" is on. The README says the same.

## [0.7.0] - 2026-11-14

- Files: rename a file or folder (**Rename** on each row). A name the folder already has, a name with `/ \ : * ? " < > |` or control characters, a hidden name, and a print file losing its `.gcode` / `.gco` / `.g` extension are refused.
- Files: filter the list by name, and see each print file's filament in a new Filament column.
- Camera: **Save picture** saves the camera picture on screen to `~/Downloads/u1control` as `<printer> <date time>.jpg`, never replacing a file. It sends nothing to the printer.
- Moving a file into a folder that already has one with the same name is refused. Moonraker's move replaced the file there.
- The firmware (official or Extended) is checked again while the printer's answer was unclear, and after the printer was offline. An Extended printer whose Firmware Config API was slow on the first connect no longer stays in official-firmware mode until it is selected again. An unclear answer never switches an Extended printer back.
- Filament use of a print sent earlier waits while its printer's firmware can't be told, instead of guessing and possibly booking what SpoolLink also books.
- While a print runs or is paused, firmware settings that restart Klipper or reboot the printer are refused and their Apply buttons are off, as are Restart Klipper and Reboot. Settings that leave Klipper alone (Remote Screen, SSH, USB camera, web UI, VPN and a few more; see docs/firmware.md) still apply.
- The Files tab starts at the top folder of a newly selected printer instead of the previous printer's folder.
- A file list or Move dialog with a malformed entry from the printer no longer fails as a whole; the entry is skipped.
- The print setup no longer reads a `true` in the pop-up's answer as toolhead T2.

- A broken answer from the printer (not HTTP at all, or cut off) no longer stops the tab's monitor for good. It was not caught on the Remote Screen path, so status, camera and RFID follow stopped until OrcaSlicer restarted. It is now a normal printer error, and the Remote Screen keeps its own error and retry whatever goes wrong.
- Emergency stop falls back to `M112` also when the printer's websocket answers with an error given as plain text.
- An RFID tag with malformed fields (a colour count that is not a number, an odd UID) no longer fails every status poll and shows the printer offline; the bad field is ignored.
- A Spoolman address that answers with something other than JSON (a proxy's login page, another service) is reported as a Spoolman error. It used to fail the status poll during automatic spool follow and show the printer offline.
- Saving a printer file keeps it inside `~/Downloads/u1control` whatever the file is called on the printer: `\`, `:` and other characters Windows reads as folders or drives become `_`.
- Restart Klipper and Reboot (Settings > Firmware) are refused while a print runs or is paused, since both end it. Restart Moonraker still works, and a printer stuck in another state can still be restarted.
- Plugins > Run > Check U1 connection detects the Extended Firmware the same way the tab does, not from the version text alone.

## [0.6.0] - 2026-11-13

- The page now runs on PrimeVue 5.0.5 and @primeuix/themes 3.1.1 (shared Orca UI foundation 3.0.2, shared with Spooler, Organizer and the Print Calculator). No visible change is intended: same palette, sizes, fonts, focus rings and reduced-motion behaviour. The dialog close button is a few pixels smaller.
- PrimeVue 5 is under the PrimeUI License (Community tier); its key ships with the page and is checked offline, without any network access.
- Newer web view needed: PrimeVue 5 writes colours with CSS `light-dark()`, so OrcaSlicer's web view must be WebKit 17.5+ on macOS, WebView2 on Windows or WebKitGTK 2.44+ on Linux.

## [0.5.1] - 2026-11-13

- Dark theme: a style meant for the reel and the level bar was applied to the whole page (a faint glow filter and a different background). It now reaches only the reel and the bar.
- Near-black filament on the dark theme, and near-white on the light theme, get a clear edge on the level bar, so a full black spool no longer looks like an empty bar. Same as Spooler 0.22.2.

## [0.5.0] - 2026-11-13

- Toolhead cards show the loaded spool as a reel in its filament colour, drawn fuller or emptier from what is left of the linked Spoolman spool, with the grams, the percentage and a level bar in the filament's colours. An empty toolhead shows a bare reel.
- The stock list shows each spool's reel and a small level bar next to the grams left.
- Spoolman spools carry their full weight (the spool's initial weight, else the filament's) so the fill can be drawn; without it the reel is drawn full and no bar is shown.
- Same reel and bar as Spooler 0.22.0.

## [0.4.2] - 2026-11-12

- Fix the Spooler link (stock, profiles, Keep Slots) and the print ledger silently falling back when used from the tab or a worker thread. OrcaSlicer 2.5 answers `plugin.storage()` only inside plugin callbacks and raises "must be called from a plugin callback" elsewhere; the folder is now read while loading and kept.

## [0.4.1] - 2026-11-12

- Build tools only: shared Orca UI foundation 2.0.3 (Vite 8.3.8, @vitejs/plugin-vue 6.0.11). No change to printer control or the interface. Joint tests still run against Spooler `v0.21.0`.

## [0.4.0] - 2026-11-12

Checked with fakes only: a fake `orca` module, a fake U1 (Moonraker) and Spoolman server, the Spooler source in the same process, and the built page in headless Chrome with a scripted bridge. Nothing here has run inside a real OrcaSlicer or against a real printer, camera or Spoolman.

- The stock list and linking from the Dashboard need Spooler 0.21.0 or newer (its presence and stock-list API; the joint tests run against the `v0.21.0` release). Without Spooler, or with an older one, U1 Control works on its own as before.
- The wheel carries the licences of the bundled Vue, PrimeVue and PrimeUIX (MIT) and U1 Control's own LICENSE under `dist-info/licenses/`.
- Release workflow: the publish run now provisions Node and Chrome, rebuilds the Vue page and fails if the committed `app.html` differs, runs the page tests with `WORKERS=1` against Spooler `v0.21.0`, takes the changelog from this file, and attaches the wheel and `SHA256SUMS` to the GitHub release. `docs/release.md` has the steps.

- Temperature readings fit narrow windows, and the setup window reserves scroll space for its sticky footer so focused controls remain visible.
- Browser tests disable Chrome extensions that could leave child processes holding the runner open. `WORKERS=1` runs scenarios sequentially; CI uses this mode.

- The tab and the U1 print setup window are one Vue 3 + PrimeVue 4 page (shared Orca UI foundation 2.0.2),
  built from `ui/` into `src/u1control/ui/app.html` and still shipped inside the wheel; no CDN, no remote
  font, no eval. English and Brazilian Portuguese, following OrcaSlicer's language unless you choose one in
  Settings. Light and dark follow the host colour while the tab is open.
- Printer commands: one in flight per action (a double click sends once), a visible "waiting" state, and
  after 15–120 s without an answer an "outcome unknown" message that stays until dismissed; nothing is
  retried by itself. Errors stay until dismissed. The emergency stop never waits behind another command
  and stays available for a known printer that is offline; without a selected U1 every printer control is
  off with the reason shown.
- Cancel print and emergency stop name both answers ("Cancel print" / "Keep printing", "Stop now (E-stop)" /
  "Go back"); the E-stop sits apart from Cancel. A blank temperature field never sends 0, values above
  320 °C / 110 °C are refused before sending, and Off during a print asks first.
- Keyboard focus and typed values survive the 2 s status refresh; dialogs return focus to the control
  that opened them.
- Unconfirmed filament use is listed on the Dashboard with its print, toolhead, grams, spool and time, and
  can be marked as checked (a local note only).
- Stock card: "Stock (Spooler)", "Link to T1" buttons, the reason linking is off shown as text, notes by
  severity; the firmware badge reads "Official firmware", never "stock". A short note explains why
  Spooler and U1 Control stay two tabs (OrcaSlicer offers no way to hide a tab).
- Unconfirmed filament use now carries an id, time, printer, file, toolhead, spool and grams, and can be
  marked as checked after you looked in Spoolman. Marking is a local, dated note kept in the ledger
  file; it sends nothing to Spoolman. Unreadable entries in the ledger are reported instead of skipped
  silently.
- The print setup no longer sends with an empty toolhead or another material unless you tick the
  confirmation for those exact warnings; the plugin checks it again and sends nothing otherwise. The
  toolhead list keeps keyboard focus when you choose or when it refreshes.
- The tab can tell "no U1 selected" from "U1 unreachable", and the heater limits it shows come from the
  plugin (320 °C hotend, 110 °C bed).
- CI: the Spooler ref for the joint tests is explicit (run input, `SPOOLER_REF` variable, else the release `v0.21.0`).

- Stock from Spooler on the Dashboard: while Spooler runs in the same OrcaSlicer, its stock list
  (search, material filter, low stock, "use first") shows next to the camera, status and toolheads,
  and a spool links to a toolhead from there through U1 Control's own checks. Each plugin writes a
  presence file in OrcaSlicer's data folder; a file left by a closed, disabled or other OrcaSlicer is
  not taken for a running Spooler. Links from a list of an earlier Spooler run, another Spoolman or a
  printer no longer selected are refused before anything is written.
- Pending filament use is kept on disk (`usage_ledger.json`), so closing OrcaSlicer no longer forgets
  prints in progress. Use being recorded when OrcaSlicer closed, and prints that finished unseen, are
  listed as unconfirmed for you to check, never booked twice or blindly.

- Requests are tied to the printer that was selected: a queued command for one U1 no longer runs on
  another after you switch, and pictures, status and spool data of the old printer are dropped. When the
  selected printer isn't a usable U1, the tab lets go of the old one and clears what it showed,
  including open confirmations.
- Filament use: jobs are tracked per printer and file path (not just the file name), also when the tab
  is closed, and charged to the spools linked when the job was sent. A Spoolman call that fails is
  reported as unconfirmed and never repeated; toolheads not tried yet are tried again.
- Linking a spool writes the toolhead first and Spoolman after; a step that fails says what is left
  and reloads the links. An empty Spoolman inventory clears links; a failed read keeps them.
- Two downloads of the same file, or a file another program creates meanwhile, are never overwritten.
- A broken camera shows its own message and no longer stalls status ("Offline").
- Load, unload, edit, print options and spool writes check the printer is idle (also loading or
  calibrating) right before sending; the print setup checks again after its window closes. Editing
  or linking over an RFID tag asks first and only then sends FORCE=1. Heating asks first.
- Extended Firmware settings read the firmware's real format (groups, labels, confirmations, inputs,
  hidden options). A setting or action is "Applied" only when the firmware reports SUCCESS.
- Thumbnails load for visible rows, two at a time, on their own thread.
- Settings: unsaved Expert values survive switching modes, "Saved" waits for the answer, the API key
  is hidden. Unload when done is set in the print setup pop-up (shown read-only in Settings).
- Dialogs keep keyboard focus, close with Escape and give focus back; more controls have labels.
- Spooler files of another version or shape are ignored instead of breaking the sync.
- Console shows the printer's replies; M112 runs the E-stop.

## [0.3.1] - 2026-11-10

- The pages use OrcaSlicer's accent colour (teal by default) instead of yellow.
- README and store images re-rendered: the open spool picker, the Move dialog and the merged
  dashboard. The Orca Cloud description describes the new layout.

## [0.3.0] - 2026-11-10

- One Dashboard: camera, status, temperatures with each head's filament, and the four toolheads with
  their spools. The Toolheads and Firmware tabs are gone.
- Spoolman, the printer's print options, calibration and the Extended Firmware settings moved to
  Settings.
- With the Extended Firmware the Dashboard shows the printer's touchscreen (Remote Screen) and passes
  clicks on it to the printer as taps.
- New spool picker: a list with each spool's colour, brand, material, location and grams left,
  compatible materials first. It no longer closes on its own when the status refreshes, and works
  during a print.
- A temperature you are typing is no longer wiped by the status refresh.
- Files: create folders, and move files and folders into another folder with Move or by dragging a
  row onto a folder (or onto Up). Moves stay inside their own root.

## [0.2.3] - 2026-11-10

- Time-lapse downloads go to `<name>.part` and are renamed when complete. The plugin no longer
  deletes files on your computer; an interrupted download keeps its `.part` file and says where.

## [0.2.2] - 2026-11-10

- Ships as a standard Python wheel (`u1control_any.whl`) with no embedded or dynamically executed
  code, and declares its permissions up front.
- Spoolman locations bind the way Spooler does (#2): archived spools never bind, "<printer name> T<n>"
  beats other names ending in "U1", and when two spools claim one toolhead the one used last wins.

## [0.2.1] - 2026-11-10

- README, install and store images now show real screenshots of the plugin, and the Spooler image
  shows Spooler's logo. `scripts/render_images.py` regenerates them.
- The spool picker no longer overflows the toolhead cards, the firmware badge stays on one line and
  the temperature rows keep their buttons on one line.
- Open-source project setup: issue forms, pull request template, code of conduct, Dependabot and the
  Orca Cloud description text.

## [0.2.0] - 2026-11-10

- New look: brand symbol as the tab icon, icons across the U1 Control tab and the print setup pop-up,
  toolhead badges in the toolhead colours, and illustrations for empty states.
- Documentation: architecture, definitions, settings, firmware and Spooler contract references,
  contributing guide and security policy.
- README with diagrams and install steps.
- Temperature rows show readable toolhead badges.

## [0.1.0] - 2026-11-10

- U1 print setup (Slicing Pipeline plugin): filament to toolhead mapping, print options, top-cover mode,
  refuses to send while the U1 is busy.
- U1 G-code fixes: purifier line, chamber wait, whole-bed mesh, fan off while probing, by-object tool-change lift,
  real total layers, recoloured metadata.
- U1 Control tab: dashboard with camera, toolheads with RFID, files and time-lapses, Extended Firmware settings, console.
- Spoolman: one spool per toolhead, automatic binding, usage reporting, spool written to the toolhead.
- Plugins > Run: check connection, sync toolheads to project filaments, Snapmaker Orca U1 process tuning.
- Automagic and Expert modes with one shared settings store; the print pop-up only opens when a decision is needed.
- Adds "U1 print setup" to U1 process presets automatically.
- Spooler interop: uses Spooler's filament profiles, colour-aware profile choice, defers slot syncing to Spooler,
  suggests Spooler when it is missing.
- Works with Spooler 0.10.0+: shared toolhead/spool binding, Spooler presets via profiles.json, Keep Slots marker,
  single usage booking; joint integration tests run both plugins together.
- Safety: E-stop and pause/cancel bypass the command queue, automatic Spoolman binding never overwrites RFID spools,
  live-stream iframe removed, streaming downloads, prefixed module names.
