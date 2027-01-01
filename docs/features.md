# Features in detail

The [README](../README.md) has the short version. This page keeps every detail: what each part does, when it
runs and what it leaves alone.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/how-it-works-dark.png">
  <img src="../assets/diagrams/how-it-works-light.png" alt="OrcaSlicer sends to u1control, which talks to the U1, Spoolman and Spooler">
</picture>

u1control works with the stock Snapmaker firmware and with the
[U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware), and picks up the
extra features of the Extended Firmware by itself. By default everything stays on your local network (the opt-in
Snapmaker Cloud mode is the exception), and the plugin needs no extra Python packages.

## Print setup

When you press **Print** for a U1, u1control decides which toolhead prints each filament before the
file leaves OrcaSlicer, the way Snapmaker Orca does.

<img src="../assets/diagrams/toolhead-mapping.png" alt="Each filament colour mapped to a toolhead" width="800">

- Filaments are matched to the four toolheads by material, then material family, then nearest colour.
  Empty heads and material mismatches are flagged before anything is sent.
- The print options go to the printer with the same commands Snapmaker Orca uses: auto bed leveling,
  flow calibration and time-lapse, plus auto-refill, tangle detection, unload when done and light off
  when done, spaghetti detection and the foreign object check when the firmware offers them. "Refill from any
  colour" lets auto-refill use a spool of another colour.
- The top-cover mode follows Snapmaker's rule for the filaments in the print, or the mode you pick.
- Nothing is sent while the U1 is printing, loading, calibrating or updating.
- Nozzle check: on firmware 1.6.0 and newer each toolhead reports its nozzle (Standard or High Flow,
  `extruderN.nozzle_volume_type`). A filament sliced for the other nozzle type (the slice's
  `nozzle_volume_type` for that filament's extruder, `filament_map`) is a warning to confirm. Unknown on either
  side: no check.
- Pressure advance per spool: **Use the pressure advance stored on the spools** (shown when a linked Spoolman
  spool has a value for the nozzle its toolhead has) adds `SET_PRESSURE_ADVANCE` for those toolheads right after
  `PRINT_START`, so it wins over the start sequence's flow calibration. Values are saved with **Save to spool** on
  a toolhead card, from the pressure advance the head has at that moment, in the spool's
  `pressure_advance_matrix` extra field (`{"0.4_standard": 0.032}`, the schema of SpoolLink's pressure advance,
  paxx12 Extended Firmware PR #649, and of multiACE).

The window (**U1 Control — print setup**) opens for every newly sliced job while **Show print setup before
sending** is on, which is the default. It shows the print and the printer, one card per filament with the head
it prints from, a top view coloured by head, **Refresh**, **Auto mapping** and **Heads settings**, the print
options, **Print preferences** and the top-cover fans. Each option appears only when the printer's command
list (Moonraker `/printer/gcode/help`) has its command. Turning off the window in Expert keeps the
material and empty-toolhead checks. While the U1 is busy, **Send** through U1 Control's print bridge (two or more
saved printers), or to another saved printer picked in the window, stores the file for later without changing print
options or starting a second print. With the preset pointing straight at the U1, OrcaSlicer uploads the file itself
and does not tell the print setup which action you chose. U1 Control refuses both **Upload** and **Upload and
Print** when the U1 is busy because the latter could start the file if the U1 becomes free during the upload.
OrcaSlicer reports the refusal. Send the file again when the U1 is free. The printer agent distinguishes the two
actions. **Print** refuses a busy U1 and **Send** only stores the file. Exporting
the G-code to a file is not a send and is not affected. The window shows **Auto bed leveling**,
**Flow calibration** and **Time-lapse** unticked and locked: a busy U1 refuses them, and the stored file keeps
neither them nor the toolhead mapping for a later start. Your saved choices stay as they were and show again when
the U1 is idle. A setup confirmed while it showed the U1 busy never sends options or starts the file, even if the U1
is free by the time the file goes out. Through the print bridge or to another saved printer the file is stored
without options or a toolhead map and is never started. With multiACE head preflight enabled, this requires the
bridge, which skips preparation for these files. With the preset pointing straight at the U1, or with the printer
agent's **Print**, nothing is sent and you send it again. The same holds
for a setup confirmed on an idle U1 that is busy at the check right before the send.

Even on an idle U1, **Upload** through the bridge and forwarding to a different saved printer only store the file.
Neither applies a toolhead map or print options to the machine. For an immediate **Print**, the ordinary bridge
checks the printer again after uploading, applies the confirmed map and options, then checks what the U1 reports
before starting. A change in the heads, multiACE routing, map or settings can stop the start. MultiACE head
preflight has its own preparation and checks. For a direct upload to an idle U1, the plugin still applies the
options before handing control to OrcaSlicer, even for **Upload**. Printer checks are separate from the commands.
The printer can change between them or after the handoff to OrcaSlicer.

The ordinary print setup is for one upload. The bridge and printer agent check prepared G-code against a local
record of the file, printer, toolheads and choices. The record expires after ten minutes. A second attempt, a
different destination or a missing record requires slicing again for a new print setup. A file marked for storage
only stays that way on the bridge. Adding comments after the instructions does not change the destination or
allow a start. If the destination is missing from a prepared file or ambiguous, the bridge refuses the upload.
When the U1 reports which extruders are in use, the bridge and agent check that they match the map they sent.
A partial map that swaps heads blocks a start after a multiACE reset and cannot be confirmed in **Files** or
**Print again**.

**Start** chooses when this print begins: **Print now** (the default), **At date & time** or **After delay**,
from 1 minute to 72 hours. It turns off active heaters and writes the wait at the top of the G-code as short
dwells with a countdown on the U1's screen, before anything heats or homes, so the computer can be turned off
and stock firmware is enough. Cancel on the U1 or in the Dashboard at any time. Things to know:

- The wait begins when the print starts. With **Send** (nothing started), it begins when you start the stored
  file, and printing that file again waits the same time again.
- The choice applies to this print only and is never remembered. Slice again to send the job with another one.
- Not offered while the U1 is busy or with multiACE. No wait is added to a file that is only stored, because the
  U1 is busy or OrcaSlicer's preset points at another printer.

Print setup runs when OrcaSlicer sends the print through the U1's print host (**Print** or **Send**).
It does not run for **Export G-code** or for **Print** on the U1 Control Files page (when the U1 still holds a toolhead
map from an earlier print setup, that **Print** shows the map and asks first).

The print setup and the busy-U1 rules above apply only to plain G-code, which OrcaSlicer passes to U1 Control before
it uploads. Keep **Use 3MF instead of G-code** off in the U1 printer preset (OrcaSlicer's printer settings, Advanced
mode); U1 Control never changes that option for you. With it on, OrcaSlicer 2.5.3 and 2.5.4 skip U1 Control for a
send straight to the U1: the print setup does not open, the G-code is not adjusted, and nothing stops the upload or a
start request from OrcaSlicer. Whether the printer accepts it depends on the print host and firmware. U1 Control's
print bridge refuses the archive and asks you to turn the option off. The printer agent extracts the plate's
G-code and applies its own checks.

**Print** on the Files page and **Print again** on the job card start the file with the print options the U1 holds at
that moment. The U1 firmware turns auto bed leveling, flow calibration and time-lapse off whenever a print ends, so the
question says what the U1 reports for **Auto bed leveling** (on, off, or not reported). If the reading changes
or is unavailable, U1 Control refuses to start. Check the setting and open the confirmation again. To level a
file sent while the U1 was busy:

1. Wait until the U1 is idle.
2. Press **Print** on the Files page (or **Print again**), then **Printer print options** in the question. Nothing
   starts, and **Settings > Printing > Printer print options** opens.
3. Turn on **Auto bed leveling** there. U1 Control sends the change to the idle U1.
4. Press **Print** again, check the file, the printer and **The U1 reports Auto bed leveling: on.**, then press
   **Start print**.

You can also slice again and choose **Print** from OrcaSlicer while the U1 is idle.

With OrcaSlicer's
**Use printer agents instead of print hosts** preference on, the same window opens from the printer agent
(below). **Settings > Printing > Print setup** in the U1
Control tab says whether your process preset runs it.

### Experimental: less prime tower

Off by default, under **Settings > Printing > Experimental**. Print setup can show what the prime tower of a print costs in
filament and time, print several layers of one colour before the next tool change (SwapLess), and feed a little extra
filament inside the part after a tool change (in-part prime). SwapLess and the in-part prime are switched on for each print,
show a dry run first and need you to stay with the printer. See [settings.md](settings.md#experimental).

## Printer agent

Optional. Print, Send, several U1s, the project filament sync and Spoolman usage all work without it, through
U1 print setup. With OrcaSlicer's printer agents, u1control can be the U1's agent instead, so OrcaSlicer's own
Print dialog and Device tab work with the U1:

1. In OrcaSlicer, open **Preferences** (macOS: the OrcaSlicer menu; Windows and Linux: the small **▾** arrow next to **File** at the top left of the window),
   go to the **Developer** tab, and under **Experimental Features** tick **Use printer agents instead of
   print hosts**.
2. Restart OrcaSlicer.
3. In a copy of your U1 printer preset (system presets can't be changed), set **Printer Agent** to
   `u1control` and its host to the U1's IP address. Save the preset. The U1 then shows in the Device tab's
   printer list; it comes from the preset's host, or from the host in U1 Control's own settings when one is set.

OrcaSlicer doesn't let plugins read this preference. **Settings > About > Requirements** in the U1 Control tab
shows **On** once OrcaSlicer connects to the U1 through the u1control agent (or reports it as the
selected printer's agent), and **Not detected** before that, with these steps.

Then **Print** in OrcaSlicer opens its own print dialog:

- The four toolheads are the four slots, each with its filament and colour. Pick a slot for each
  filament; a filament you leave unpicked gets the toolhead u1control matches by material and colour.
- **Auto Bed Leveling**, **Flow Dynamics Calibration** and **Timelapse** start ticked in OrcaSlicer's
  dialog, so U1 Control's own print options decide what is used: an option runs only when its box is ticked
  **and** it is on in U1 Control (by default bed leveling and flow calibration are on, time-lapse is off).
  Unticking a box turns that option off. OrcaSlicer remembers the box; tick it again to go back to
  U1 Control's setting. Auto-refill, tangle detection, unload when done and
  light off when done come from the U1 Control settings (the options you last chose), or the printer's own.
- Then U1 Control's own **print setup** window opens on top, before anything is sent, while **Show print
  setup before sending** is on. It starts from the slots and options picked in OrcaSlicer's dialog. Change
  any head or option there; **Remember these options** keeps them for the next print. **Don't send**, or
  cancelling the job in OrcaSlicer, sends nothing; after 15 minutes the window gives up and nothing is sent.
- Two dialogs, one after the other: OrcaSlicer always opens its own Print dialog first (its
  SelectMachineDialog), and no plugin hook can replace or skip it. U1 Control's window is the second step,
  started from what you picked in the first.
- u1control applies the same G-code fixes as below, then uploads the file, sends the toolhead map and
  options, and starts the print.
- A busy U1 (printing, loading, calibrating, updating) stops the print before the window opens. An empty
  toolhead or another material in a picked slot needs the window's "send anyway" check (without the window,
  it stops the print) before anything is sent, with the reason in OrcaSlicer's dialog. Both are checked
  again after the upload; if something changed, the file stays on the U1 and the print isn't started.

**Send** uploads the fixed G-code without starting it, and refuses the name of the file the U1 is printing. The Device tab shows status, temperatures, the
toolheads and the light, with pause, resume, stop and the light switch.

The print-host path (U1 print setup) keeps working as before; use one or the other.

When the plugin loads, OrcaSlicer asks once to let u1control read the sliced job from its temp folder:
`<temp>/orcaslicer_<user id>` on macOS and Linux. On Windows OrcaSlicer writes the job straight into
`%TEMP%`, so the grant covers your whole `%TEMP%` folder (read only). Without it, the agent can't send.

<details>
<summary>Em português: usar o u1control como agente de impressora</summary>

Opcional: imprimir, enviar, várias U1, a sincronização dos filamentos do projeto e o consumo no Spoolman
funcionam sem isso, pelo preparo da impressão da U1.

1. No OrcaSlicer, abra **Preferências** (macOS: menu OrcaSlicer; Windows e Linux: o menu principal),
   vá à aba **Developer** e, em **Experimental Features**, marque **Use printer agents instead of print
   hosts**.
2. Reinicie o OrcaSlicer.
3. Numa cópia do perfil de impressora da U1 (perfis do sistema não podem ser alterados), defina
   **Printer Agent** como `u1control` e o host como o IP da U1. Salve o perfil. A U1 aparece então na lista de
   impressoras da aba Device, a partir do host do perfil ou do host nas configurações do próprio U1 Control, se
   houver um.

A janela **Imprimir** do próprio OrcaSlicer passa a mostrar as quatro cabeças como quatro slots, com
filamento e cor. As caixas **Auto Bed Leveling**, **Flow Dynamics Calibration** e **Timelapse** já vêm
marcadas, então as opções de impressão do U1 Control decidem: uma opção só roda com a caixa marcada **e**
ligada no U1 Control (por padrão nivelamento e calibração de fluxo ligados, time-lapse desligado); desmarcar
a caixa a desliga. O OrcaSlicer lembra a caixa; marque-a de novo para voltar ao ajuste do U1 Control. Reabastecimento automático, detecção de
emaranhado, descarregar ao terminar e apagar a luz ao terminar vêm dos ajustes do U1 Control. O u1control
abre em seguida a janela **Preparar impressão na U1** (mesma regra de **Ajustes > Janela de preparo**),
já com os slots e opções escolhidos, a impressora, o carretel do Spoolman de cada cabeça e um aviso quando a
cor é outra; **Lembrar estas opções** guarda as escolhas e **Não enviar** não envia nada. O u1control
aplica as mesmas correções de G-code, envia o arquivo, o mapa das cabeças e as opções, e inicia a
impressão. Uma U1 ocupada, uma cabeça vazia ou outro material no slot escolhido impedem o envio, com o
motivo na janela do OrcaSlicer. O caminho pelo host de impressão (preparo de impressão da U1) continua
funcionando.

</details>

Not yet confirmed on a real printer: that OrcaSlicer's dialog shows Flow Dynamics Calibration and
Timelapse for this agent, that its slot numbers arrive as the toolheads 1 to 4, and that flow calibration
and time-lapse set this way take effect. See the [changelog](../CHANGELOG.md).

## multiACE

[multiACE](https://github.com/decay71/multiACE) drives Anycubic ACE units on the U1. U1 Control reads its
`ace` status object ([ENGINE_API](https://github.com/decay71/multiACE/blob/main/multiace/docs/ENGINE_API.md),
`api_version` 1), plus the slot labels set by hand on multiACE's own page (`GET /multiace/api/state`,
[LOADOUT_API](https://github.com/decay71/multiACE/blob/main/multiace/docs/LOADOUT_API.md); same address as the
printer, no API key, read at most every 30 s and every 5 minutes after a failed answer). It never runs code the
printer serves.

- In **multi** or **head** mode multiACE routes the filaments. With head preflight off, U1 print setup and
  the printer agent leave the sliced print instructions intact and send neither `SET_PRINT_EXTRUDER_MAP` nor
  `SET_PRINT_USED_EXTRUDERS`. The bridge adds comments for routing and print setup. For a print, you can
  still choose print options. In **normal** mode, or without multiACE, nothing changes.
- **Filament units** (Dashboard widget list): units, slots with colour and material, which slot feeds which
  toolhead, temperature, humidity, drying and time left. **Dry** / **Stop drying** send `ACE_DRY ACE=n`
  (multiACE's own temperature and time for that unit) or `ACE_STOP_DRYING ACE=n`, after a confirmation, and are
  refused while the U1 is busy or multiACE swaps. Nothing is started or restarted automatically.
- **OrcaSlicer's filament view**: the printer agent shows each ACE unit as its own four-slot unit (with temperature
  and humidity, and the active slot), tray = multiACE's tool number (unit × 4 + slot). In head mode the toolheads on
  their side feeders follow as a **U1 Direct** unit. **Sync U1 toolheads to project filaments** fills the project's
  filaments from the ACE slots in the same order.

### Experimental automatic head-mode preflight

Settings > Printing > **multiACE preflight** is a separate, explicit opt-in. It stays off in both Automagic and
Expert mode. It implements the workflow proposed in #217 using multiACE's own preflight rather than independently
guessing a head or sending `ACE_LOAD_HEAD` / `ACE_SWAP_HEAD` commands. It works in multiACE's **head** and
**multi** modes. Thanks to @Veisen for the original contribution and for the engine, picker and multi-mode work
in #225.

- **Data-only preparation.** U1 Control uses multiACE's return-only HTTP preflight API on the printer. It
  never downloads or runs multiACE's Python engine inside OrcaSlicer. An installation that does not support
  this API is refused with a compatibility message; there is no local-engine fallback. The original exported
  file remains unchanged when preparation is refused.
- The result is accepted only when it has exactly the size multiACE's job status declared (at most 128 MiB),
  carries multiACE's `; multiACE processed:` marker in its first 512 KiB, and the live loadout hasn't changed.
  It replaces the private job copy in one step.
- The HTTP preflight requires the web service's version 1.94 or newer **and** its OpenAPI schema proving support
  for return-only delivery, job status and result retrieval, the requested mode and, in head mode,
  `head_plan`/`head_assignment`, in multi mode `remap`. An old API cannot silently fall back to its default
  print action or ignore the slot choice. Moonraker's API key is never forwarded to the multiACE web service.
  multiACE is reached on the printer's web address: Moonraker's own `:7125` port is dropped, a reverse proxy's
  path prefix is kept.
- Available through U1 Control's **printer agent** and **print bridge**. A bare direct slicing-pipeline upload
  cannot distinguish Print from Send, so the opted-in workflow stops with directions to use one of those entry
  points. The ace mode the U1 reports must match multiACE's own: a head-mode job is never prepared as multi or
  the other way round.
- **Spool selection** (Settings > Printing, both modes, *multiACE preflight: spool selection*): **Auto** (default) takes multiACE's
  match without asking; **On mismatch** opens a spool picker only when no spool matches, with the reason shown;
  **Manual** always opens the picker. Before any picker, the export's own materials, colours, nozzle diameters
  and used tools must be what multiACE's report describes; a report that disagrees stops the job and never
  opens the picker. The picker lists every filament with the spools multiACE offers (in head mode with the head
  each one feeds, and the plans multiACE proposes) and warns about a material or nozzle difference. A material
  or colour difference picked by hand is allowed. What isn't: a spool multiACE no longer reports live, a spool
  wired to another head than multiACE says, a nozzle diameter or known standard/high-flow type that doesn't fit
  the head, colour copies (`max_copies > 1`), or (head mode) no filament on an ACE slot. In multi mode the
  picked slot must exist live. Cancel or closing the picker starts nothing. It must open within a minute
  (OrcaSlicer's window thread can be busy) and is answered within 15 minutes. Through the print bridge
  OrcaSlicer waits at most **4 minutes** for an upload, picking included: a slower pick ends with "multiACE
  preflight failed: timeout (...)", a cancelled one with "spool picking was cancelled".
- **Colour tolerance** (Settings > Printing, both modes, *multiACE preflight: colour tolerance*): **Exact** (default) needs the same
  colour; **Near** accepts close shades (ΔE up to 25) and multiACE's fallback matches; **Material only** checks the
  material alone. An unknown value counts as Exact. In head mode the colour is checked twice: against multiACE's
  report and against the live slot or feeder itself.
- In **head** mode the automatic match takes multiACE's *loadout* plan and declines duplicate slot assignments,
  unknown/disconnected slots, mismatched head wiring, feeder-only jobs and colour-copy configurations. Distinct
  colours on distinct slots of the **same** head are supported: multiACE inserts the required swaps during the
  job. In **multi** mode the automatic match expects each filament T*n* in ACE slot *n* (slots counted across
  units) with the same material; any other order needs On mismatch or Manual. Slot *n* of every unit feeds
  head *n* there.
- **Nozzle check, both modes.** A filament was sliced for its own extruder's nozzle (`filament_map`, else its own
  index; a `nozzle_diameter` list longer than the U1's four extruders counts as one per filament). Before the job is
  prepared, that diameter must be the one fitted on the head the filament will print on, as multiACE reads it from the
  U1 (`head_nozzles`); a known standard/high-flow type must match too. Otherwise nothing is prepared or started, and
  the reason names the filament, the head, the sliced and the fitted nozzle ("Filament 1 → T2: sliced for a 0.4 mm
  nozzle, 0.6 mm fitted"). A head whose nozzle multiACE doesn't report is refused the same way.
- **Print** uploads under a new unique name and checks the created path and current loadout again. Before the
  start it sends the U1's own toolhead map (`SET_PRINT_EXTRUDER_MAP` T1-T4 each to itself, so multiACE's T0-T3
  are the heads), then the chosen print preferences. It checks the loadout, busy status, map, reported
  preferences and cancellation once more before starting. This replaces a map left over from a print that
  never started. If the U1 still reports another map, nothing is started. **Send** stores the file without
  multiACE preparation, map, preferences, loading, swapping or a start command. The bridge signs the chosen
  preferences together with the selected address, ACE mode, spool selection, colour tolerance and exact bytes
  read before confirmation. Changing the file during setup invalidates that confirmation. Slice again and confirm
  if you change preflight settings or ACE modes, or if the file has older metadata. Unlike ordinary print setup,
  the signed multiACE instructions do not expire after one upload. Each Print still requires a fresh preflight.
  A disconnected or expired bridge Print request cannot later start a print.
- U1 Control's stored pressure advance, explicit purifier/fan overrides and custom local G-code rewriting cannot
  be combined with this workflow: such a job is refused before anything is prepared. No chamber-wait,
  whole-bed-mesh, probing-fan, by-object-lift, layer-count or metadata-colour pass is applied after multiACE.
  Leave these to the original export/multiACE. The existing read-only slot hints remain hints, not a promise
  about the actual accepted assignment.
- **Every reason it stops, with nothing started:** the option is on but the job comes through a bare slicing
  upload; the U1's ace mode differs from multiACE's or changed since the print setup; the U1 is busy; stored
  pressure advance or a purifier/fan override is set; the file is empty or larger than 110 MiB; multiACE's live
  data or report is malformed or disagrees with the export or with itself; the HTTP preflight is too old or
  doesn't declare what is needed; no spool matches under the tolerance (Auto) or
  the picked answer fails a check above; the picker is cancelled, closed, never shows, times out, or is asked
  for on OrcaSlicer's window thread; preparation fails after a pick; multiACE's
  job reports an error, or its result is the wrong size or lacks the marker; the slots, wiring or nozzles
  change at any check; the 240-second preparation deadline (picking time not counted, except through the
  bridge's 4-minute limit) runs out, or OrcaSlicer cancels the job; the upload isn't stored under the expected
  name; or the U1 still reports a non-identity toolhead map after the reset.
- A saved prepared file represents the loadout **at preparation time**. If spools, wiring or nozzles change,
  prepare the original export again. U1 Control refuses later Files/SD-card starts of its `-u1ma-...` staged
  filenames without fresh preparation; another printer UI is outside this guard. Do not rename a staged file
  to bypass it. A stopped attempt may leave its uniquely named uploaded file on the printer, never a started job.

This integration is covered by fake-only transport, native job, bridge and UI tests; no physical printer was used.
The source contract was checked against `decay71/multiACE` commit `b0ee844a636f3753350fc454a21a611a1f10c161`.

## G-code fixes

On every U1 slice u1control also fixes the G-code. Each fix can be turned off in Expert mode.

| Fix | Why |
|---|---|
| Top-cover line set to the chosen mode | custom start G-codes lose it, and the profile's own line ignores the pop-up |
| Chamber wait after the bed heats up | some start G-codes leave it out |
| Whole-bed 11×11 mesh instead of adaptive | the U1 keeps one saved mesh, so a small patch would be reused by later prints |
| Part fan off while homing Z and probing | as Snapmaker Orca does |
| Absolute tool-change lift in print-by-object | Snapmaker Orca fix #958; the stock 2.5 profile can lift too little or too much |
| Real total layer count | the touchscreen's layer counter is right |
| File colours match the assigned toolheads | the printer's file list shows the real colours |

## U1 Control tab

- **Dashboard:** everything about the printer on one page.
  - Camera, status and progress, pause, resume, cancel and emergency stop, temperatures with each
    head's filament, speed, chamber light and top cover. **Save picture** keeps the camera picture on
    screen in `Downloads/u1control`.
  - [Standby](#standby) parks an attached head after confirmation and lets the U1 cool down while it stays online.
  - The four toolheads: filament and colour, RFID tag details (Snapmaker tags, and with the Extended
    Firmware OpenRFID, OpenSpool, NTAG and external readers), edit, load, unload and read the tag again.
  - Spoolman: one spool per toolhead, picked from a list that shows each spool's colour, brand,
    material and grams left. Pick a spool and, after you confirm, its filament is written to the head. Each
    filament write resets the head's pressure advance on the printer, so linking a spool and saving an edited
    head both ask first, and a head that already shows the spool is not written again. Saving an edit that changes
    nothing writes nothing. A head showing several colours keeps them all when you save its edit without picking a
    colour; picking a colour (even its main one) or another colour writes that one colour. Change the filament on the
    printer and the closest spool is linked in Spoolman only: the head is not written and keeps its pressure
    advance (the notice says so). Pick that spool on the head's card again to write it. Only complete readings of the
    heads count as a change: a status without the filament records, or with one missing, does not. For prints sent through the U1 print setup, each
    head's estimated filament use is recorded when the print finishes (stock firmware; see
    [the Spooler contract](spooler-contract.md#filament-use) for what is and isn't covered). A print that
    finished while OrcaSlicer was closed is listed under unconfirmed filament use; **Record in Spoolman** records
    it there once, after you confirm. A Spoolman call that failed is never sent again: check that spool by hand.
  - With the Extended Firmware: the printer's touchscreen (Remote Screen), live, and tappable with a mouse or touch
    (the keyboard can't operate it).
  - Resume or discard a print interrupted by a power cut, and see the printer's error list.
- **Spools:** Spooler's stock, when Spooler runs in the same OrcaSlicer. Choose a toolhead on the left
  (T1 to T4, each with the spool that is in it), then **Link to T1** on a spool's row. Search, filter
  by material or by the chosen toolhead's material. The tab shows how many spools there are.
- **Files:** the printer's folders as a tree, the open folder's files as a list, and the selected
  file's picture, details and actions (**Print**, **Save**, **Rename**) beside it. Select several
  files (click, Ctrl or Cmd-click, Shift-click, or the checkboxes), then **Move to…** a folder or
  drag them onto a folder in the tree, or **Delete** them: one question, with the names. Create a
  folder, and rename, move or delete the open one. Filter the list by name. U1 Control checks the active
  job before each change to a print file or folder. During a print or pause, the file marked **In use**
  and its parent folders cannot be renamed, moved or deleted. You can still download it and manage other
  files. If the U1 cannot report the job, try again when its status is available. A rename or move onto
  an existing name is refused. You can save files from the read-only camera folder.
  - **Time-lapses:** every video the U1 recorded, newest first, with its cover picture, the print's
    name, the date and the size. **Save** copies the video to `Downloads/u1control` on your computer;
    **Delete** asks first, then removes the video and its cover pictures from the printer. Both work
    while the U1 prints.
- **Console:** a Dashboard widget (no tab of its own): send G-code and see the printer's replies; `M112` runs the E-stop.
- **Printers:** with two or more saved printers, a tab shows them all at once: state, the file printing with its
  progress and time left, temperatures, and a camera picture renewed every few seconds. Pause, Resume and Cancel
  (asked first) work on each printing card; Open makes that printer the one in use. Nothing on this tab moves or
  heats.
- **Layout:** **Edit layout** on the Dashboard arranges its widgets (status, toolheads, controls,
  temperatures and fans, camera, printer screen, console, files shortcut, bed mesh and, with multiACE,
  filament units) on a grid: drag to move,
  drag an edge or corner to resize, remove, add from the list, and each widget's settings. Arrow keys
  move a focused widget and Shift with the arrows resizes it. Named layouts can be created, switched,
  renamed, deleted and reset to the default; they are kept in U1 Control's settings. Maximise shows the
  camera, the screen or the console alone. A narrow window shows the widgets in one column.
- **Settings:** Automagic or Expert, **Requirements** (OrcaSlicer's printer agents, the Extended
  Firmware and Spoolman: whether each is there, what needs it and how to get it; what needs a missing one
  stays off and says why), Spoolman, the printer's print options, bed mesh, input shaper
  and flow calibration, the Extended Firmware's settings (web UI, camera, RFID system, Spoolman, Remote
  Screen, SSH and more) with restart Klipper, restart Moonraker and reboot, Spooler, and the connection.
  The Extended Firmware card's texts (groups, settings, choices, descriptions and confirmations) are in Czech
  for Czech and stay in English in every other language.
  While a print runs, firmware settings that restart Klipper or reboot the printer, Restart Klipper and
  Reboot wait until it ends ([which ones](firmware.md#firmware-settings-during-a-print)).

### Standby

In **Dashboard > Controls > Machine**, use **Standby** after a job to leave the U1 online.
The printer must report that it is idle. Printing, pausing, calibration, feeding filament, a pending
power-loss recovery or incomplete status can block the action.

1. Check the printer name and the toolhead on the carriage. Remove the print and clear the path.
   **Park may home the machine.** Confirm only when it is safe to move. If all four heads report
   that they are docked, Standby skips the move.
2. The plugin switches off all nozzle and bed heaters and the chamber light. It checks that the
   heads are docked and waits for queued moves to finish before it releases enabled motors.
   Motor release clears the homing state. The firmware keeps control of the cooling fans.
3. Check the result. **Cooling** means a nozzle or the bed is still above 45 °C. **Ready** requires
   readings at or below 45 °C for all five. Parts may still be hot. If a step fails, the sequence
   stops. Check the printer before trying again. There is no automatic retry.

**Corner move (optional).** With **Settings > Printing > Standby > Offer the corner move in Standby** turned on, the
question also offers **Standby and move to X5 Y5**, the corner the stock print end uses. The empty carriage moves
even when all heads were already docked, so keep the path clear. Before the move the plugin reads the printer again
and requires all four heads docked, heaters and light off, X and Y homed and X5 Y5 inside the axis limits. After the
move it waits with `M400`, reads the printer again and checks the position before it releases the motors. The check
allows for the printer's G-code offset: the G-code position must be X5 Y5, and the machine position minus the offset
must agree with it within 0.05 mm. Anything it cannot read stops Standby with the corner move named as the failed step.

If X or Y is not homed, choosing **Standby and move to X5 Y5** asks a second question, **Home X and Y?**, with a
movement warning. **Home XY and park** homes X and Y (`G28 X Y`) after parking, heaters and light, waits with `M400`,
reads the printer again and checks the heads, homing, axis limits, heaters and light before it moves to X5 Y5.
**Cancel** sends nothing. Without that answer Standby sends no homing command and skips the move, even when parking
a head homed X and Y on its own, and **Put in standby** never homes for the corner. When the move is skipped, the
page says that Standby is on and that the corner move was skipped because X or Y was not homed when you confirmed.
If the printer is homed or unhomed between the question and the command, Standby stops before it changes anything.
If the printer does not report whether X and Y are homed, the question does not offer the corner move, and a corner
request stops Standby before it parks a head or changes heaters or light. **Put in standby** still works.

On a U1 without multiACE, Moonraker can report the ACE fields with every value empty. Standby treats that as no ACE
only when the printer's object list is valid and does not name `ace`; otherwise it stays unavailable.

See [firmware checks](firmware.md#standby). Standby has been tested with simulated printers only.

## Firmware support

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/firmware-support-dark.png">
  <img src="../assets/diagrams/firmware-support-light.png" alt="Features on stock firmware and on Extended Firmware">
</picture>

U1 Control works on three firmwares and finds out which one the printer runs on every connection:

| Firmware | How U1 Control tells | What it uses |
|---|---|---|
| Stock Snapmaker firmware | No Firmware Config API answer | Moonraker and Klipper only. Nothing below is asked. |
| [paxx12 U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware) | `-paxx12` in the version, or a Firmware Config API answer | The firmware settings, Remote Screen and the extra RFID tag formats. `GET /firmware-config/api/capabilities` answers 404, so nothing from ForgeU1 is asked. |
| [ForgeU1](https://github.com/bloodf/ForgeU1) (recommended) | `fork: "bloodf"` or `brand: "ForgeU1"` in `GET /firmware-config/api/capabilities`, `-forgeu1-` (older builds `-bloodf-`) in the version, or a `/bloodf/` project page | Everything paxx12's firmware offers, plus the parts below. |

ForgeU1 ([forgeu1.vercel.app](https://forgeu1.vercel.app)) is the recommended firmware: the printer and U1 Control stay in full sync, and the tab gets the features below. Nothing below is asked unless the printer answers `GET /firmware-config/api/capabilities`, and each part with a capability name is used only when the printer lists it in that answer's `features`. A printer without that answer (stock, paxx12, Snapmaker Cloud) shows none of them and is asked nothing new. A listed endpoint that answers 404 is shown as not supported, not as a fault. **Settings > About > Requirements** names ForgeU1 next to the version, and **Settings > Printer > Firmware** links the firmware's own project page.

| ForgeU1 feature | Capability | Where | What it does |
|---|---|---|---|
| Print scheduler | `print_schedule` | Print setup, job card | A scheduled start is handed to the printer, with an optional bed preheat a set number of minutes before. The printer keeps it through a restart, and the file holds no wait. The printer agent and the print bridge arm it too. The job card shows the armed start, a missed start and **Cancel the scheduled print**. Other printers keep the G-code wait. |
| RFID Studio | `rfid_api` | Toolhead card | **Inspect tag** shows the chip, whether it is writable, free space and what is on it. **Write tag** writes an OpenSpool record filled from the linked Spoolman spool (nozzle and bed limits too), with progress, **Stop writing the tag** and a re-read after. |
| SpoolLink | `GET /server/spoollink/status` (`assign_supported`) | Toolhead card | Assigns a Spoolman spool to a toolhead on the printer directly, with `SET_SPOOL_ID` as the fallback. The Spoolman location mirror is skipped when SpoolLink already does it. |
| USB camera and camera controls | `cameras` list, `camera_controls` | Camera widget | A second camera at `/webcam2/` next to the internal one, picked when both are there, and the camera's own controls. A 401 or 403 says the camera needs a sign-in. |
| Remote Screen view-only | `GET /screen/mode` | Printer screen widget | The picture stays; touches are not sent. |
| Chamber soak | `chamber_soak` | Controls widget | Start a soak with a chamber target and hold time, follow heating, holding and ready, or cancel it. |
| Night mode | `night_mode_schedule` | Controls widget | Turn night mode on or off, or set it on every night between two times, with the touchscreen dimmed to a chosen brightness. |
| Pause at layer | `pause_at_layer` | Job card | Pause the running print at a chosen layer, or cancel that pause. |
| AI defect checks | `ai_detection` | Settings > Printer, job card | Detector state, spaghetti, foreign object and nozzle clump checks on or off, sensitivity, and **Check bed now** or **Check for spaghetti** on demand. A 409 says the printer is busy. |
| Quick reprint preflight | `print_preflight`, `quick_reprint` | Job card | The printer's own check of the last file before a reprint. When it finds differences, U1 Control lists them and asks before **Start anyway**. |
| Hardware health | `u1_health` | Settings > Printer, Dashboard | eMMC wear, memory and swap, out-of-memory kills, electronics temperatures, the active and previous firmware layer, and tool changes with their errors. A problem shows an alert on the Dashboard. |
| Calibration and shaper graphs | `calibration_api` | Settings > Printer | Smart Flow state per toolhead (reset, mark valid, save K to the spool), Input Shaper results and graphs per axis, Phase Stepping state, and an Adaptive PA sweep for a chosen toolhead and nozzle temperature. |

ForgeU1 also sends the paxx12 firmware's data in a newer shape (nested status sections, settings and options that each say whether they may change during a print, optional inputs, its own actions and downloads, plain-text error bodies), the purifier exhaust lock with a way back to automatic, the mainboard temperature and gradient multi-colour spools. U1 Control reads both shapes.

## Automagic and Expert

| Mode | What happens when you send a freshly sliced job |
|---|---|
| Automagic (default) | U1 Control matches the toolheads and opens print setup even when every material matches. |
| Expert | Print setup opens by default. Turn off **Show print setup before sending** to skip it. |

U1 Control keeps your [Expert settings](settings.md) while Automagic is on.

## Troubleshooting a capability collision

OrcaSlicer registers plugins at startup. A collision for `U1 print setup` means that the name was
already registered. Saved process presets refer to that exact name. Renaming the entry in a preset
won't resolve a startup collision.

1. Check **Plugins** and **U1 Control > Settings > About > Requirements** for a local wheel alongside
   an Orca Cloud subscription, or a second download such as `u1control_any (1).whl`. Remove only a
   confirmed extra copy in **Plugins**, restart OrcaSlicer and check the startup log.
2. With one copy, disable the other slicing or sending plugin and restart. Confirm that the message
   disappears. If the other plugin is Set & Send, follow the steps below before activating it again.
3. If the collision persists, report the exact message, OrcaSlicer build, plugin versions, installation
   sources and process entries in order. Remove user names, paths, printer addresses, serial numbers,
   keys and tokens from log excerpts.

### Using Set & Send with U1 Control

[Set & Send](https://layerlab.store/pages/set-and-send) 1.0.12 registers both **U1 print setup**
and **Check U1 connection**. One plugin must own both names. This explains the collision reported
in [#266](https://github.com/bloodf/u1control/issues/266). The setting below is off by default.

1. With Set & Send **disabled**, open the U1 Control tab. Under **Settings > Printing** turn on
   **Use another print setup plugin** and save. The choice needs local settings storage.
2. Quit all OrcaSlicer windows and reopen OrcaSlicer. Check that **Printing** shows external setup
   as active. U1 Control leaves your saved presets untouched. It no longer adds the pipeline, changes
   the printer address or handles uploads through its print bridge or printer agent.
3. For Set & Send, use a U1 preset with a direct LAN connection and printer agents off. If your
   preset points to the local U1 Control bridge, use a separate saved copy with the printer's own
   address and credentials. Check **Process > Others > Slicing Pipeline Plugin** for a single
   **U1 print setup** entry. Activate Set & Send and follow its setup instructions before sending.
4. To go back, disable Set & Send first. Turn off **Use another print setup plugin**, save and
   restart all windows. Check the destination printer and process preset before printing.

You can still follow a print from the U1 Control tab. Sending a file for later stores it on the U1.
U1 Control doesn't schedule a timed start with the computer off.

## Filament colours in the project

OrcaSlicer 2.5 doesn't let plugins set a project filament's colour. **Apply to project filaments** in the
U1 Control tab sets each slot's preset and says that the colours weren't changed. To get presets and colours
in one click, you can optionally let OrcaSlicer sync them through the printer agent:

1. Make u1control the U1's printer agent ([Printer agent](#printer-agent), steps 1 to 3). Turning OrcaSlicer's developer
   mode off later keeps the agent in use.
2. With the U1 selected, press the **sync** button next to the project's filaments in the sidebar (or **Sync
   filaments** in the Device tab).

Each slot then gets its toolhead's colour and a preset, the first of:

- the preset of the spool linked to the toolhead: its standalone `orca_filament_preset`, else its Spooler
  preset (the link comes from the U1 on the Extended Firmware, so the U1 Control tab needn't be open);
- Snapmaker's own preset for a Snapmaker spool read from its tag (for example *Snapmaker PLA SnapSpeed @U1*);
- the Generic preset of the toolhead's material.

OrcaSlicer loads only a standalone preset (no parent) compatible with the selected printer; Spooler's
presets are. **Apply to project filaments** picks the same spool presets first; a preset picked by hand on
a toolhead card for a whole brand and material doesn't replace them, one picked for that spool does.

## Works with Spooler

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/integration/u1control-works-with-spooler-dark.png">
  <img src="../assets/integration/u1control-works-with-spooler-light.png" alt="u1control and Spooler share spools and filament profiles">
</picture>

[Spooler](https://github.com/bloodf/spooler) turns your Spoolman filaments into OrcaSlicer filament
profiles. With Spooler installed, u1control applies Spooler's profile for the spool in each toolhead
and steps aside while Spooler's "Keep Slots Synced" runs. Without it, u1control's own Spoolman tools
do the job. The two plugins agree on which spool is in which toolhead and record filament use only
once. While Spooler runs in the same OrcaSlicer, U1 Control's **Spools** tab lists Spooler's stock
(search, filters, low stock) and links a spool to a toolhead from there. OrcaSlicer can't hide a
plugin's tab, so Spooler's own tab stays unless you turn its page off in the Plugins dialog. The
details are in [spooler-contract.md](spooler-contract.md).

## Your own filament preset for a Spoolman spool

Name one of your own OrcaSlicer filament presets in Spoolman, and U1 Control uses it for that spool
instead of Spooler's preset or a Generic one, so tuned values (pressure advance, flow ratio, max
volumetric speed, temperatures, cooling) are kept.

1. In Spoolman, **Settings > Extra fields**, add a field to **Spool** and/or **Filament**: key
   `orca_filament_preset`, type **Text**. (Spooler adds both fields for you and lets you pick the preset
   in its spool editor; U1 Control only reads them.)
2. Fill it with the exact name of the filament preset, as OrcaSlicer shows it, for example
   `My PETG @Snapmaker U1`. A value on the spool beats the one on its filament; leave the spool's empty to
   use the filament's for all its spools.

**Apply to project filaments** (and **Sync U1 toolheads to project filaments**) then picks that preset
for the toolhead holding the spool. The name must match exactly (or, failing that, one preset regardless
of upper/lower case), and the preset must be your own user preset (not a system preset or one a
plugin made) compatible with the selected printer. If it isn't, or if several presets match it only
ignoring case, U1 Control picks a preset as it always did and says so once per name (in the Apply result,
or as an OrcaSlicer notification when the Device tab's sync finds it first). Colour and the spool link work as before, so Spoolman usage is
unaffected.

OrcaSlicer's **Sync filaments** (Device tab, printer agent) loads the preset whose `filament_id` the
toolhead reports, and only if that preset is its own base:

- **Works:** a standalone user preset (made without a parent, or detached: `"inherits": ""`) with a
  `filament_id` in its file. The toolhead reports that id, so sync loads your preset, unless another
  compatible standalone preset has the same id (a detached copy that kept a system preset's id): then
  the first of them in OrcaSlicer's list wins.
- **Doesn't work:** a user preset that inherits from a parent (the usual "Save as" result). It shares its
  parent's `filament_id`, and OrcaSlicer's sync always loads the parent, never the child. For such a link
  the toolhead reports what it would without it (Spooler's preset, else the Generic preset of its
  material); use **Apply to project filaments** to get your preset.
- **Every other toolhead** reports the preset its card shows (**OrcaSlicer preset**: picked with Change, Spooler's,
  or the best match for what it holds), with that preset's type. The id is read from the preset's file, following
  `inherits`; for a user preset that inherits, its parent's (the one sync loads). Only when no preset is known does
  a toolhead fall back to Snapmaker's own preset for a Snapmaker spool, else the Generic preset of its material.

## Plugins > Run

- **Check U1 connection**
- **Sync U1 toolheads to project filaments:** puts the right filament profile for each toolhead into
  the project, using the RFID tag first.
- **Set up U1 Control:** opens the setup guide (also in Settings > General > Setup guide).
- **Apply Snapmaker Orca U1 process tuning:** asks first, then changes the process preset to Snapmaker
  Orca's U1 values. It also fixes the 0.25 mm layer height in OrcaSlicer 2.5's
  `0.18 Standard @Snapmaker U1 (0.6 nozzle)`. The preset stays unsaved until you save it.

## Install, step by step

1. Subscribe to U1 Control on [Orca Cloud](https://cloud.orcaslicer.com/p/55b8c347d443), or download
   `u1control_any.whl` from the [latest release](https://github.com/bloodf/u1control/releases/latest) and use
   **Install local plugin** in OrcaSlicer's **Plugins** dialog (macOS: **File > Plugins** in the menu bar; Windows
   and Linux: the small **▾** arrow next to **File** at the top left of the window, then **Plugins**).
2. Tick **Activate** and allow the background thread when OrcaSlicer asks.
3. Select your Snapmaker U1 printer and enter its IP address (the Wi-Fi icon next to the printer name). Without it
   OrcaSlicer offers only **Export G-code**; in Automagic mode u1control fills it in from its own Settings in a
   preset you saved. OrcaSlicer's own U1 preset is never changed: u1control shows the address to enter instead.
4. In Automagic mode u1control adds **U1 print setup** to your U1 process preset. Save the preset to
   keep it. In Expert mode, add it yourself under **Process > Others > Slicing Pipeline Plugin**.

The **U1 Control** tab appears next to Prepare, Preview and Device.

Requirements: OrcaSlicer 2.5.0 or newer, and a Snapmaker U1 on the same network.
