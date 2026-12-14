# Roadmap notes

Follow-ups the owner chose to do later (from the 2026-12 review). Not promised for a given version.

- **Spools at a removed or renamed printer's location** (U1-011, second half): retry a Spoolman location move that
  failed while Spoolman was away, and offer to clear or move a removed printer's spool locations. The first half
  (only the plain names "U1" and "Snapmaker U1" link loosely when several printers are known) is done.
- **Extended Firmware texts in every language** (U1-068): the Firmware card's labels come from the printer and are
  translated for Czech only; translate the same texts for the other six languages.
- **Pause polling when U1 Control's tab is not showing** (U1-064): first measure on a real OrcaSlicer whether the
  page is told it is hidden when another OrcaSlicer tab shows; if not, add an idle rule (drop camera and screen
  leases, slow the polls after some minutes without input).
- **Toolhead map sent from the print bridge** (U1-026): sending the map and print options from the bridge right
  before the print starts would change what Send does; not planned for now. Today a bridged file without U1 print
  setup is stored, not started.
- **Smaller wheel without the Open Filament Database client** (U1-078): a slim `filmatch.py` from ui-foundation for
  plugins that don't use it.
- **More than four colours through a BMCU** (U1-072): mapping stops at T1-T4.
