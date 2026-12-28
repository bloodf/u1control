<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/u1control-hero-dark-en.png">
    <img alt="U1 Control: run the Snapmaker U1 from OrcaSlicer: toolheads, camera, files" src="assets/readme/u1control-hero-light-en.png" width="100%">
  </picture>
</p>

<h1 align="center">🔵 U1 Control</h1>
<p align="center"><b>Run the Snapmaker U1 from OrcaSlicer: toolheads, camera, files.</b><br><sub>An OrcaSlicer plugin · by bloodf</sub></p>

<p align="center">
  <a href="https://cloud.orcaslicer.com/p/55b8c347d443"><img alt="Install from Orca Cloud" src="https://img.shields.io/badge/Orca_Cloud-Install-2b55c5?style=for-the-badge"></a>
  <a href="https://github.com/bloodf/u1control/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/bloodf/u1control?style=for-the-badge&color=2b55c5"></a>
  <img alt="OrcaSlicer 2.5+" src="https://img.shields.io/badge/OrcaSlicer-2.5%2B-555?style=for-the-badge">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/bloodf/u1control?style=for-the-badge&color=555"></a>
</p>

<p align="center">
  <a href="#-install">Install</a> · <a href="#-features">Features</a> · <a href="#-how-to-use">How to use</a> · <a href="#-faq">FAQ</a> · <a href="README.pt-BR.md">Português</a>
</p>

## ✨ What it does

U1 Control is an OrcaSlicer 2.5 plugin for the Snapmaker U1. It adds a printer tab with the camera, the four toolheads, RFID tags, Spoolman spools, a file manager and the firmware settings. When you press **Print**, it matches every filament to a toolhead and fixes the U1 G-code, the way Snapmaker Orca does. It stays on your local network by default (Snapmaker Cloud is opt-in) and needs no extra Python packages.

U1 Control works on the stock Snapmaker firmware and on paxx12's [U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware). It works best with [ForgeU1](https://github.com/bloodf/ForgeU1) ([forgeu1.vercel.app](https://forgeu1.vercel.app)), which keeps the printer and the tab in full sync and adds the print scheduler, RFID Studio, a USB camera, health data and more. U1 Control finds out which firmware the printer runs and only uses what that firmware offers.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/u1control-screenshot-dashboard-dark-en.png">
    <img alt="The U1 Control Dashboard during a print, with the printer choice in the app bar: progress and times, the four toolheads with their spools, the controls, the camera and the printer screen" src="assets/readme/u1control-screenshot-dashboard-light-en.png" width="100%">
  </picture>
</p>

## 📦 Install

Open [U1 Control on Orca Cloud](https://cloud.orcaslicer.com/p/55b8c347d443) and subscribe, then tick **Activate** in OrcaSlicer's **Plugins** dialog.

OrcaSlicer's **Plugins** dialog is on macOS under **File > Plugins** in the menu bar at the top of the screen. On Windows and Linux, click the small **▾** arrow next to **File** at the top left of the OrcaSlicer window, then **Plugins** (it is not inside the File menu).

From a file:

1. Download `u1control_any.whl` from the [latest release](https://github.com/bloodf/u1control/releases/latest).
2. In OrcaSlicer's **Plugins** dialog, click **Install local plugin** and pick the file.
3. Tick **Activate** and allow the background thread when OrcaSlicer asks.

| Requirement | Detail |
|---|---|
| OrcaSlicer | 2.5.0 or newer |
| Printer | Snapmaker U1 on the same network as the computer |
| Firmware | Stock Snapmaker firmware, paxx12 U1 Extended Firmware, or [ForgeU1](https://github.com/bloodf/ForgeU1) (recommended) |
| Spoolman | Optional |
| Python packages | None |

## 🧰 Features

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-01-setup-en.png" alt="The U1 print setup window: four filaments, each matched to one of the toolheads T1 to T4" width="100%">
      <p><b>Print setup</b><br>Each filament is matched to a toolhead by material and colour before the file leaves OrcaSlicer.</p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-02-dashboard-en.png" alt="The Dashboard in its default layout: the print and toolheads, temperatures and fans, controls, camera and printer screen" width="100%">
      <p><b>Dashboard</b><br>Status, temperatures and fans, controls, camera, printer screen, pause, resume, cancel and emergency stop, in a layout you can rearrange.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-03-filament-en.png" alt="The toolheads T1 to T4 with their filament, RFID tag, Spoolman spool and grams left" width="100%">
      <p><b>Toolheads and spools</b><br>See and edit the filament in each head, read its RFID tag and link one Spoolman spool per head.</p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-04-files-en.png" alt="The Files page: the folder tree, print files with size and date, and the time-lapse list" width="100%">
      <p><b>Files and time-lapses</b><br>Print, rename, move and delete files on the printer, and save its time-lapse videos to your computer.</p>
    </td>
  </tr>
</table>

| Feature | What you get |
|---|---|
| [Standby](docs/features.md#standby) | Leave an idle U1 online with all four heads docked, heaters and chamber light off and motors released. Check the path before confirming. The Dashboard reports cooling and any incomplete steps. |
| Time-lapses | The Files page lists every video the U1 recorded, newest first, with its cover picture, the print name, date and size. **Save** copies a video to `Downloads/u1control`; **Delete** asks first, then removes the video and its covers from the printer. Both work while it prints. |
| Print options | Auto bed levelling, flow calibration and time-lapse, sent with the commands Snapmaker Orca uses. Auto-refill, tangle detection, unload when done and light off when done when the firmware offers them. |
| G-code fixes | Seven fixes on every U1 slice: top-cover line, chamber wait, whole-bed 11×11 mesh, part fan off while probing, tool-change lift in print-by-object, real layer count and file colours. Each one can be turned off in Expert mode. |
| Printer agent | U1 Control can be the U1's printer agent, so OrcaSlicer's own Print dialog and Device tab work with the U1. From the Device tab you can also set the bed and nozzle temperatures, the part and aux fans, and Home (Home and fans only while the U1 is idle). |
| Filament presets | Each toolhead card shows the OrcaSlicer preset **Apply to project filaments** gives it, by its plain name (no `Spooler/` or `@printer`), with a warning icon when the automatic pick is a close call. **Change** picks another one and remembers it for that spool, tag or filament (`matches.json`, shared with Spooler and Kobra Control). |
| RFID | Snapmaker tags on both firmwares. OpenRFID, OpenSpool, NTAG and external readers with the Extended Firmware. |
| Spoolman | A spool list with colour, brand, material and grams left. Filament use is recorded once per print: by U1 Control on the stock firmware, by the printer on the Extended Firmware ([what is covered](docs/spooler-contract.md#filament-use)). |
| Remote Screen | With the Extended Firmware, the printer's touchscreen is on the Dashboard, live, and you can tap it. |
| Power-loss recovery | Resume or discard a print interrupted by a power cut, and see the printer's error list. |
| Console | A Dashboard widget: send G-code and read the printer's replies. `M112` runs the emergency stop. |
| Your dashboard | **Edit layout** on the Dashboard: drag widgets to move them, drag their edges or corners to resize them, remove them, add them from the list, and set the ones that have settings (camera shape, console lines, which readings show). Keep several named layouts and switch between them. Layouts are saved in U1 Control's settings. |
| Theme | Settings > General > Language & appearance > **Theme**: Automatic (follows OrcaSlicer), Light or Dark. |
| Settings | Bed mesh, input shaper and flow calibration, the Extended Firmware's settings, restart Klipper, restart Moonraker and reboot. |
| Plugins > Run | **Check U1 connection**, **Sync U1 toolheads to project filaments**, **Apply Snapmaker Orca U1 process tuning** and **Set up U1 Control** (the setup guide, also in Settings > General > Setup guide). |
| AI assistants | With OrcaSlicer 2.6's MCP server on, an AI assistant (Claude, Codex, Cursor and others) can read each U1's status, toolheads and files. The camera, pausing, starting prints, heating and other control are off until you allow them per printer in Settings > AI assistants. [How it works and what it can't stop](docs/mcp.md). |
| Nozzles and pressure advance | The print setup warns when a filament was sliced for a Standard nozzle and goes to a High Flow one, or the other way round (firmware 1.6.0+). Save a toolhead's pressure advance to its Spoolman spool and apply it at print start when you choose to. The chosen value also takes the place of OrcaSlicer's fixed per-filament default (`SET_PRESSURE_ADVANCE ADVANCE=..; Override pressure advance value` after each tool change) on the toolhead each filament is mapped to, so those lines no longer undo it. Only a line placed where the slicer places it, with PA on, adaptive PA off and the filament's own value in the file's settings, is changed (and can be changed back); manual commands, adaptive PA and calibration (PA tower) stay as they are. A hand-written line with the same text in the same place cannot be told apart and is changed too. |
| multiACE | With [multiACE](https://github.com/decay71/multiACE), U1 Control leaves the toolhead routing and the file to it, and a Dashboard widget shows the ACE units, slots, humidity and drying. |
| Spooler | With [Spooler](https://github.com/bloodf/spooler) installed, each toolhead gets Spooler's filament profile and the **Spools** tab lists Spooler's stock. |
| Print scheduler (ForgeU1) | A scheduled start from print setup is kept by the printer itself, with an optional bed preheat, even through a restart, and the file holds no wait. The job card shows the armed start, a missed start and **Cancel**. |
| RFID Studio (ForgeU1) | Read a toolhead's tag in detail and write an OpenSpool record filled from the linked Spoolman spool, with progress, cancel and a re-read after. |
| Camera and live controls (ForgeU1) | A USB camera next to the internal one, camera controls, and SpoolLink, which assigns a Spoolman spool to a toolhead directly on the printer. |
| Chamber soak, pause at layer, night mode (ForgeU1) | Start or cancel a chamber soak and turn night mode on or set its schedule from the Controls widget. Pause the running print at a chosen layer from the job card. |
| AI defect checks (ForgeU1) | The printer's camera checks for spaghetti, foreign objects on the bed and nozzle clumps: detector state, each check on or off, sensitivity, and a check on demand. |
| Quick reprint and preflight (ForgeU1) | **Quick reprint** runs the last file again after the printer's own check. If the printer finds differences, U1 Control lists them and asks before **Start anyway**. |
| Health and calibration (ForgeU1) | Storage wear, memory, electronics temperatures, firmware layer and tool changes, with an alert on the Dashboard, and Smart Flow, Input Shaper graphs, Phase Stepping and an Adaptive PA sweep in Settings > Printer. |

Most of it works on the stock firmware:

| Feature | Stock firmware | paxx12 Extended Firmware | ForgeU1 |
|---|:---:|:---:|:---:|
| Print setup and toolhead mapping | yes | yes | yes |
| Camera | yes | yes | yes |
| Toolheads, load and unload | yes | yes | yes |
| RFID: Snapmaker tags | yes | yes | yes |
| RFID: OpenRFID, OpenSpool, NTAG | no | yes | yes |
| Spoolman per toolhead | yes | yes | yes |
| Files and time-lapses | yes | yes | yes |
| Firmware settings and Remote Screen | no | yes | yes |
| Power-loss resume | yes | yes | yes |
| Print scheduler on the printer | no | no | yes |
| RFID Studio (write OpenSpool tags) | no | no | yes |
| USB camera, camera controls, SpoolLink | no | no | yes |
| Chamber soak, pause at layer, night mode | no | no | yes |
| AI defect checks | no | no | yes |
| Quick reprint preflight | no | no | yes |
| Health data and calibration graphs | no | no | yes |

**Snapmaker Cloud (experimental, off by default).** Keep OrcaSlicer open. Snapmaker Orca can stay closed.
In Settings > Snapmaker Cloud, sign in with your email and password or an emailed code. Choose your U1.
If you chose it in an older version, confirm it once so the plugin can match it to your account and region.

If another window changes the connection, choose the printer again in this window. After a new sign-in,
run print setup again before sending a job that was prepared in the previous session.

The tab can show status, temperatures and toolheads, manage files and send controls remotely.
For Print and Send, use a user preset with the U1 Control print bridge. Cloud transfers use Snapmaker's
storage and require a single upload URL. Camera, touchscreen, file previews and downloads need the local network.
The plugin keeps the sign-in tokens in its data folder and never saves the password.
While signed out, you can enable read-only access through an open, signed-in Snapmaker Orca.

Every detail is in [docs/features.md](docs/features.md), and every setting in [docs/settings.md](docs/settings.md).

<a id="-how-to-use"></a>
## 🛠️ How to use

1. In OrcaSlicer, select your Snapmaker U1 printer. Open the U1 Control tab: it lists the U1s on your network; pick yours with **Use** (OrcaSlicer may ask once whether U1 Control can reach it). You can still enter the IP address yourself (the Wi-Fi icon next to the printer name). Without an address OrcaSlicer offers only **Export G-code**; in Automagic mode U1 Control fills it in from the U1 you picked, in a printer preset you saved yourself. OrcaSlicer's own "Snapmaker U1" preset is never changed: U1 Control shows the address to enter instead (or save a copy of the preset and select it). A U1 that gets a new address after a reboot is followed by its serial.
2. Open the **U1 Control** tab next to Prepare, Preview and Device. The **Dashboard** shows the print, the bed and the four toolheads. **Start camera** turns the picture on.
3. In Automagic mode the plugin adds **U1 print setup** to your U1 process preset. Save the preset to keep it. In Expert mode, add it yourself under **Process > Others > Slicing Pipeline Plugin**.
4. Slice and press **Print**. By default, **U1 print setup** opens for each newly sliced job. Check **Filament mapping** and the print options, then press **Apply & continue**.
5. Follow the print on the **Dashboard**, where **Pause**, **Resume**, **Cancel print** and **Emergency stop** are. **Files** lists what is on the printer.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/u1control-screenshot-print-setup-dark-en.png">
    <img alt="The U1 print setup window: four filaments mapped to the toolheads, the print options, and the Apply &amp; continue button" src="assets/readme/u1control-screenshot-print-setup-light-en.png" width="900">
  </picture>
</p>

**Automagic** matches the toolheads for you and opens print setup even when every material matches. To skip the window, switch to **Expert** and turn off **Show print setup before sending**. Your Expert choices are saved while Automagic is on. If the G-code already carries U1 Control's print setup marker, sending it again skips the second window.

Everything above works with OrcaSlicer as it comes: you don't need OrcaSlicer's printer agents. They are optional. To use OrcaSlicer's own Print dialog instead, tick **Use printer agents instead of print hosts** in **Preferences > Developer > Experimental Features**, restart OrcaSlicer, then set **Printer Agent** to `u1control` in a copy of your U1 printer preset. **Settings > About > Requirements** in the U1 Control tab shows whether OrcaSlicer uses the agent. The U1 Control print setup window then opens after OrcaSlicer's dialog, starting from the slots you picked there. [The steps and what each box does](docs/features.md#printer-agent).

## 🔒 Privacy and safety

By default, U1 Control talks only to your printer and, if you set one up, to your Spoolman server, on your local network, and sends nothing to the internet. With Snapmaker Cloud turned on and your Snapmaker account signed in, it talks to Snapmaker's sign-in and account servers and the Snapmaker Cloud connection of your U1, and uploads the files you print that way to Snapmaker's file storage. Only the optional read-only setting accesses Snapmaker Orca's lock file and local helper on this computer (127.0.0.1), and only while signed out here.

| Action | Detail |
|---|---|
| Reads | The printer's status, files and camera through Moonraker. The G-code OrcaSlicer is exporting. Spooler's `profiles.json`, `keep_slots.json` and settings file, which it never writes. OrcaSlicer's Snapmaker U1 machine profile, for the U1's model id. |
| Sends | Commands, files and print options to the printer over plain HTTP on your network, the way OrcaSlicer does. Spool links and filament use to Spoolman. |
| Stores | Its settings in the plugin's own folder. An API key, if you enter one, stays there and in memory; it is never sent to the page or written to logs. Saved pictures and time-lapses go to `Downloads/u1control`. With the print bridge, the last line of a sliced G-code (`; u1control: send to id:…`) names the U1 you picked by an opaque id, never its address or serial number. |
| Never | Starts a print while the U1 is printing, loading, calibrating or updating. Replaces a file: a rename or move onto an existing name is refused, and a download never overwrites. Overwrites an RFID spool without your confirmation. |

Deleting files, loading or unloading filament, calibration, emergency stop and Extended Firmware changes all ask first. While a print runs, the firmware settings that restart Klipper or reboot the printer wait until it ends. Use the plugin on a network you trust: the connection to the printer is not encrypted.

Every automated test runs against a fake printer. See [what the tests cover](docs/release.md#what-the-tests-cover-and-what-they-do-not) and [SECURITY.md](SECURITY.md) to report a vulnerability.

## ❓ FAQ

<details>
<summary>Why did the Device tab stop reconnecting through my reverse proxy?</summary>

OrcaSlicer can save just the host and port, leaving out HTTPS and the part of the address that identifies a particular printer. U1 Control keeps local hashes of the device and route when you connect through HTTPS or a proxy path. Those hashes contain no API key. If it cannot match the saved route, it refuses the connection to avoid selecting another printer.

Check the complete address in the selected preset and U1 Control, including the protocol, port and path. When two printers share a proxy and OrcaSlicer sends only a short address, give each printer a distinct host or port. After a route change in another window, reconnect using the complete address before sending a job. A saved selection from an older version may have no matching record yet.
</details>

<details>
<summary>Do I need ForgeU1 or Extended Firmware?</summary>

No. Print setup, the camera, toolheads, Snapmaker RFID tags, Spoolman, files, time-lapses and power-loss resume work on the stock firmware. paxx12's U1 Extended Firmware adds OpenRFID, OpenSpool and NTAG tags, the firmware settings and the Remote Screen. [ForgeU1](https://github.com/bloodf/ForgeU1) is the recommended firmware: it has all of that and adds the print scheduler, RFID Studio, the USB camera and camera controls, chamber soak, pause at layer, night mode, AI defect checks, quick reprint preflight, health data and calibration graphs. U1 Control finds out which firmware the printer runs by itself and asks a stock or paxx12 printer nothing new.
</details>

<details>
<summary>OrcaSlicer says "Capability collision" (or "Capability conflict") for "U1 print setup". What is wrong?</summary>

Check **Plugins** and **U1 Control > Settings > About > Requirements** for a second installation. A local wheel and an Orca Cloud subscription, or a second download named `u1control_any (1).whl`, can register the same capability twice. If you find two copies, keep one, remove the extra copy in **Plugins** and restart OrcaSlicer. For local updates, keep the original file name.

If you also use **Set & Send**, start with that plugin disabled. In **U1 Control > Settings > Printing**, turn on **Use another print setup plugin**, save and restart all OrcaSlicer windows. [Check your LAN preset and finish switching](docs/features.md#troubleshooting-a-capability-collision) before printing.
</details>

<details>
<summary>Why do I see two windows when I press Print?</summary>

OrcaSlicer opens its Print dialog first. U1 Control's print setup opens next with your choices filled in. To skip the second window, switch to Expert and turn off **Show print setup before sending**. A material mismatch still blocks the print. While the U1 is busy, **Send** through the print host can store the file for later, but a second print cannot start.
</details>

<details>
<summary>Print is greyed out and OrcaSlicer only offers Export G-code. What is missing?</summary>

The U1 printer preset has no address. OrcaSlicer turns on **Print** only when the selected printer preset has one, whatever U1 Control knows. Click the Wi-Fi icon next to the printer name, enter the U1's IP and save the preset. In Automagic mode U1 Control fills it in by itself from the address in its **Settings** (save the printer preset to keep it). Then pick **Print** from the small arrow next to **Export G-code file**.
</details>

<details>
<summary>Why did print setup not run for my print?</summary>

It runs when OrcaSlicer sends the print through the U1's print host (**Print** or **Send**). It does not run for **Export G-code**, for **Print** on the Files page, or when **Use printer agents instead of print hosts** is on. **Settings > Printing > Print setup** in the U1 Control tab says whether your process preset runs it.
</details>

<details>
<summary>Why does OrcaSlicer ask to let u1control read a temp folder?</summary>

The printer agent reads the sliced job from there: `<temp>/orcaslicer_<user id>` on macOS and Linux. On Windows OrcaSlicer writes the job straight into `%TEMP%`, so the grant covers your whole `%TEMP%` folder, read only. Without it the agent can't send. The print-host path does not need it.
</details>

<details>
<summary>Is the printer agent tested on a real U1?</summary>

Not all of it. Still to be confirmed on a real printer: that OrcaSlicer's dialog shows Flow Dynamics Calibration and Timelapse for this agent, that its slot numbers arrive as toolheads 1 to 4, and that flow calibration and time-lapse set this way take effect. The [changelog](CHANGELOG.md) has the details.
</details>

<details>
<summary>I have several U1s. Do I need a printer preset for each one?</summary>

No. Add each U1 under **Settings > Printers** in the U1 Control tab (**Search the network** lists the U1s that answer, or type a name, its address and, if it needs one, its API key). A printer choice at the top of the tab then switches the printer every tab shows, and the print setup window has one next to the send button. With two or more saved, Automagic points your U1 printer preset at U1 Control (an upload address on your own computer, `127.0.0.1`), so OrcaSlicer's own **Print** and **Send** go to the U1 you pick, with no error message. Save the preset when OrcaSlicer asks. It never changes OrcaSlicer's own system presets: select a saved copy of the U1 preset. With one U1 the preset keeps its own address. OrcaSlicer's printer agents are not needed. With two or more, OrcaSlicer's Device tab shows the U1 Control page too. [Details](docs/settings.md#several-printers-both-modes).
</details>

<details>
<summary>I use Spooler too. Is filament use recorded twice?</summary>

No. The two plugins agree on which spool is in which toolhead and record filament use once. U1 Control steps aside while Spooler's "Keep Slots Synced" runs. OrcaSlicer can't hide a plugin's tab, so Spooler's own tab stays unless you turn its page off in the Plugins dialog. See [docs/spooler-contract.md](docs/spooler-contract.md).
</details>

<details>
<summary>Can a spool use my own tuned filament preset?</summary>

Yes. For a Spoolman spool, put the preset's name in the Spoolman extra field `orca_filament_preset` (on the spool, or on its filament for all its spools; the spool's value wins). **Apply to project filaments** then picks that preset for the toolhead holding the spool. It must be your own user preset, compatible with the selected printer; if it isn't found, U1 Control says so once and picks a preset as before. OrcaSlicer's **Sync filaments** from the Device tab loads it only if it is a standalone preset (no parent). Setup and limits: [docs/features.md](docs/features.md#your-own-filament-preset-for-a-spoolman-spool).

To pin an exact filament preset for a tag, use **Change** on the toolhead card; the choice is kept in `matches.json`. A `profile_overrides` map in the settings file (by tag UID, SKU, or brand and material) is imported into `matches.json` once and not read again ([how](docs/settings.md#profile-overrides)).
</details>

<details>
<summary>Apply to project filaments picks the right presets but not the colours. How do I get both?</summary>

OrcaSlicer 2.5 doesn't let plugins set filament colours, so **Apply to project filaments** changes the presets only and says so. Set the colours by hand, or, optionally, let OrcaSlicer's own sync do both: make u1control the U1's printer agent ([steps](docs/features.md#printer-agent)), then press the **sync** button next to the project's filaments in the sidebar (or **Sync filaments** in the Device tab). Each slot gets the toolhead's colour and the preset of what it holds: the Spooler (or your own standalone) preset of the spool linked to the toolhead, Snapmaker's own preset for a Snapmaker spool, or else the Generic one. [Details](docs/features.md#filament-colours-in-the-project).
</details>

<details>
<summary>Does it work with OrcaSlicer's Add Mixed Filament?</summary>

Yes, for the physical filaments. A mixed colour is a virtual slot after the physical ones: the G-code only prints with the filaments it is made of, so print setup lists those (with the grams OrcaSlicer reports for each, purge included) and never the mix itself. **Apply to project filaments** sets only the physical slots and leaves the mixed ones as they are; if the U1 has more toolheads than the project has physical slots, it asks you to add slots. A G-code that does select a mixed filament as a tool is refused, so slice it again.
</details>

<details>
<summary>Is U1 Control made by Snapmaker?</summary>

No. It is an independent project, not made or supported by Snapmaker, built from Snapmaker's public sources and the U1 Extended Firmware. [Credits](docs/credits.md). Printer photo: Snapmaker product image ([NOTICE.md](NOTICE.md)).
</details>

## 🌍 Languages

English, Brazilian Portuguese, Spanish, German, Simplified Chinese, Polish, Czech and Russian. The page follows OrcaSlicer's language (Traditional Chinese shows Simplified Chinese, any other language English), or the one you pick under **Settings > General > Language & appearance**. Polish was asked for in [issue #20](https://github.com/bloodf/u1control/issues/20).

## 🧩 More plugins by bloodf

| | Plugin | What it does | |
|:-:|---|---|---|
| <img src="https://raw.githubusercontent.com/bloodf/orca_organizer/main/assets/orca-cloud/orca_organizer-tile.png" alt="Organizer icon" width="40"> | 🧩 [Organizer](https://github.com/bloodf/orca_organizer) | Arrange parts by their real outline and fill a plate with more copies. | [Install](https://cloud.orcaslicer.com/p/5bf381fd42d4) |
| <img src="https://raw.githubusercontent.com/bloodf/embedder/main/assets/orca-cloud/embedder-tile.png" alt="Embedder icon" width="40"> | 🧲 [Embedder](https://github.com/bloodf/embedder) | Magnet and NFC pockets, with the pause at the right layer. | [Install](https://cloud.orcaslicer.com/p/58222d4f9e52) |
| <img src="https://raw.githubusercontent.com/bloodf/orca_print_calculator/main/assets/orca-cloud/orca_print_calculator-tile.png" alt="Print Calculator icon" width="40"> | 💰 [Print Calculator](https://github.com/bloodf/orca_print_calculator) | Price every plate: filament, energy, labour, fees and margin. | [Install](https://cloud.orcaslicer.com/p/521c07cf6de2) |
| <img src="https://raw.githubusercontent.com/bloodf/spooler/main/assets/orca-cloud/spooler-tile.png" alt="Spooler icon" width="40"> | 🧵 [Spooler](https://github.com/bloodf/spooler) | Your Spoolman stock inside OrcaSlicer, with what is left on each spool. | [Install](https://cloud.orcaslicer.com/p/50c35dcbd6f3) |
| <img src="https://raw.githubusercontent.com/bloodf/kobracontrol/main/assets/orca-cloud/kobracontrol-tile.png" alt="Kobra Control icon" width="40"> | 🟣 [Kobra Control](https://github.com/bloodf/kobracontrol) | Run your Anycubic printer from OrcaSlicer, over your LAN or Anycubic Cloud. | [Install](https://cloud.orcaslicer.com/p/59c786285255) |
| <img src="assets/orca-cloud/u1control-tile.png" alt="U1 Control icon" width="40"> | 🔵 **U1 Control** · you are here | Run the Snapmaker U1 from OrcaSlicer: toolheads, camera, files. | |
| <img src="https://raw.githubusercontent.com/bloodf/flashforgecontrol/main/assets/orca-cloud/flashforgecontrol-tile.png" alt="Flashforge Control icon" width="40"> | 🟠 [Flashforge Control](https://github.com/bloodf/flashforgecontrol) | Monitor Flashforge prints, temperatures and filament slots over LAN. | [Source](https://github.com/bloodf/flashforgecontrol/tree/main) |
| <img src="https://raw.githubusercontent.com/bloodf/crealitycontrol/main/assets/orca-cloud/crealitycontrol-tile.png" alt="Creality Control icon" width="40"> | 🟢 [Creality Control](https://github.com/bloodf/crealitycontrol) | Follow Creality prints and check CFS slots on supported firmware. | [Source](https://github.com/bloodf/crealitycontrol/tree/main) |

Each plugin works independently. Flashforge Control and Creality Control are available as source code.

## 🤝 Contributing

Bug reports, printer logs and pull requests are welcome: start with [CONTRIBUTING.md](CONTRIBUTING.md). Questions and ideas go to [Discussions](https://github.com/bloodf/u1control/discussions), bugs to [Issues](https://github.com/bloodf/u1control/issues). The details are in [Features](docs/features.md), [Settings](docs/settings.md), [Architecture](docs/architecture.md), [Firmware](docs/firmware.md), [Spooler contract](docs/spooler-contract.md), [Definitions](docs/definitions.md), [Releasing](docs/release.md) and [Credits](docs/credits.md). The [Code of conduct](CODE_OF_CONDUCT.md) applies to everyone taking part.

## 📄 License

GPL-3.0-only. See [LICENSE](LICENSE).

When distributing code, preserve the required notices. Mark and date changes and provide corresponding source when required. This also applies to AI-assisted adaptations. For independent work inspired by the project, I appreciate the optional credit “Inspired by [U1 Control](https://github.com/bloodf/u1control) by bloodf”. See [AGENTS.md](AGENTS.md).

Snapmaker Cloud mode follows the protocol facts in the open source of
[Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer) (AGPL-3.0: its device page and local connection) and
[u1-moonraker](https://github.com/Snapmaker/u1-moonraker) (GPL-3.0: the printer's cloud connection and objects), and
in Snapmaker's public web sign-in page. Thanks to Snapmaker for publishing them. No code from them is included; U1
Control's cloud code is its own. The MQTT client comes from [Kobra Control](https://github.com/bloodf/kobracontrol)
(GPL-3.0, same author).

<p align="center"><sub>by bloodf</sub></p>
