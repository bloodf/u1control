# Orca Cloud description

The text of the [U1 Control listing](https://cloud.orcaslicer.com/p/55b8c347d443), in English only: paste the block into the listing's description. It stays well under Orca Cloud's 4000 characters and links to the README for everything else. The images it embeds are served from `main`, so they show once this file's commit is merged. The listing's own images (tile, main, gallery) are in [release.md](release.md#orca-cloud-listing). Keep the plugin list in step with the README's "More plugins by bloodf" table.

```markdown
Set up a Snapmaker U1 print in OrcaSlicer, check the toolheads and follow the job in one window.

[Read the full guide](https://github.com/bloodf/u1control/blob/main/README.md)

## Firmware

U1 Control works on stock Snapmaker firmware and paxx12 U1 Extended Firmware. It works best with [ForgeU1](https://github.com/bloodf/ForgeU1) ([forgeu1.vercel.app](https://forgeu1.vercel.app)) for full sync: a printer-side print scheduler, RFID Studio, USB camera and live controls, chamber soak, pause at layer, scheduled night mode, AI defect detection, quick reprint preflight, hardware health data, and calibration and shaper graphs. Each part shows only where the firmware has it.

## First print

1. In OrcaSlicer 2.5.0 or newer, subscribe, activate U1 Control under Plugins and allow the background thread.
2. Select a saved copy of the Snapmaker U1 printer preset, then choose **Use** beside your printer in the U1 Control tab.
3. In Automagic mode, save the process preset with **U1 print setup**. Slice and use **Print** or **Send** with the print host.

For **Set & Send**, turn on **Use another print setup plugin** in **U1 Control > Settings > Printing**, restart all windows, use a direct LAN preset with printer agents off, then activate it.

![U1 print setup: four filaments matched to toolheads T1 to T4](https://raw.githubusercontent.com/bloodf/u1control/main/assets/orca-cloud/u1control-feature-01-setup-en.png){align=center}

Review the destination, filament matches and nozzle warnings before sending. Pick **Print now**, **At date & time** or **After delay** (up to 72 h) to start.

![Dashboard: print, toolheads, temperatures, controls, camera and printer screen](https://raw.githubusercontent.com/bloodf/u1control/main/assets/orca-cloud/u1control-feature-02-dashboard-en.png){align=center}

**Dashboard.** Rearrange the camera, temperatures, fans, controls and console. Extended firmware adds live camera up to 30 fps, Remote Screen and extra tag formats.

![Toolheads T1 to T4 with filament, RFID tag, Spoolman spool and grams left](https://raw.githubusercontent.com/bloodf/u1control/main/assets/orca-cloud/u1control-feature-03-filament-en.png){align=center}

**Toolheads.** Check RFID tags, change a preset, load or unload filament and save pressure advance per spool. With [multiACE](https://github.com/decay71/multiACE), multiACE handles routing.

![Files: folders, print files and time-lapses](https://raw.githubusercontent.com/bloodf/u1control/main/assets/orca-cloud/u1control-feature-04-files-en.png){align=center}

**Files.** Print, rename, move or delete files and save time-lapses.

## Connections and privacy

Local network by default. Spoolman is optional. For prints that finished with OrcaSlicer closed, use **Record in Spoolman** under **Unconfirmed filament use**. Spooler's Statistics read confirmed use from local plugin storage.

**Snapmaker Cloud** is experimental and off by default. Keep OrcaSlicer open; Snapmaker Orca can stay closed. In **Settings > Snapmaker Cloud**, sign in with your email and password or an emailed code, then choose your U1. For **Print** and **Send**, select a user preset with the U1 Control print bridge. Remote prints use Snapmaker's storage. Sign-in tokens stay in the plugin data folder. Camera, touchscreen, file previews and downloads need LAN.

No telemetry. Independent project, not made or supported by Snapmaker. English, Português, Español, Deutsch, 简体中文, Polski, Čeština, Русский.

[Credits and contributors](https://github.com/bloodf/u1control/blob/main/docs/credits.md)

## More plugins by bloodf

[Organizer](https://cloud.orcaslicer.com/p/5bf381fd42d4) · [Embedder](https://cloud.orcaslicer.com/p/58222d4f9e52) · [Print Calculator](https://cloud.orcaslicer.com/p/521c07cf6de2) · [Spooler](https://cloud.orcaslicer.com/p/50c35dcbd6f3) · [Kobra Control](https://cloud.orcaslicer.com/p/59c786285255)

[Source code](https://github.com/bloodf/u1control) · GPL-3.0-only
```
