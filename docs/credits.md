# Credits

u1control is built from the public sources of Snapmaker's
[u1-klipper](https://github.com/Snapmaker/u1-klipper),
[u1-moonraker](https://github.com/Snapmaker/u1-moonraker),
[u1-fluidd](https://github.com/Snapmaker/u1-fluidd),
[Snapmaker/OrcaSlicer](https://github.com/Snapmaker/OrcaSlicer) and the
[U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware).
Ideas came from the SnapSend, U1 Sync & Send, Set & Send and
[orca-snapmaker-u1-camera-plugin](https://github.com/lanwen/orca-snapmaker-u1-camera-plugin) plugins.

The multiACE support talks to [multiACE](https://github.com/decay71/multiACE) only through its documented `ace`
status object, G-code commands (`multiace/docs/ENGINE_API.md`) and its page's slot labels
(`multiace/docs/LOADOUT_API.md`); no multiACE code is copied or run. The per-spool
pressure advance uses the `pressure_advance_matrix` Spoolman field and keys of pechex's SpoolLink pressure advance
(U1 Extended Firmware PR #649), which multiACE also uses. The Czech names of the Extended Firmware's settings are
Veisen's translation.

Snapmaker Cloud: the sign-in, account and cloud connection follow protocol facts read in Snapmaker/OrcaSlicer
(AGPL-3.0: its device page `resources/web/flutter_web` and `Gateway*.cpp`), u1-moonraker (GPL-3.0: its MQTT API)
and Snapmaker's public web sign-in page; no code from them is included. The MQTT client (`src/u1control/mqtt.py`) is
Kobra Control's (GPL-3.0, same author). The Amazon Root CA 1 certificate in `cloudlink.py` is Amazon Trust Services'
public root.

The experimental prime tower features (what the tower costs, SwapLess, the in-part prime and the strip test) follow the
work of [otisz22/u1-towerless](https://github.com/otisz22/u1-towerless) (MIT, Copyright (c) 2026 otisz22): its way to
read the tower from the G-code, its measured times on a U1 (13.8 s at the tower per tool change), its idle time curve
and its strip test. Printing several layers of one colour before the next tool change (interlayer tool clustering) was
described by Petsiuk et al., *Rapid Prototyping Journal* (2024). The licence text is in [NOTICE.md](../NOTICE.md).

u1control is an independent project. It is not made or supported by Snapmaker.

Printer photo: Snapmaker product image. The picture of the U1 on the Dashboard (`ui/src/assets/printer`) is cut out
from Snapmaker's product photo, with the spools' filament recoloured live; see [NOTICE.md](../NOTICE.md).

Fonts in `assets/fonts` (Outfit, JetBrains Mono) are under the SIL Open Font License.

The marketing images in `assets/orca-cloud`, `assets/readme` and `assets/social` are listed in
[`assets/marketing/asset-manifest.json`](../assets/marketing/asset-manifest.json). The screenshots inside them
are mock previews of the plugin's page with fake data, not captures from OrcaSlicer.

The toolhead in the print setup window (`ui/src/setup/HeadPicture.vue`) is an original drawing made for U1 Control,
not a copy of a Snapmaker or third-party image.

License: [GPL-3.0-only](../LICENSE).
