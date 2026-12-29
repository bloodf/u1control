"""Project filament sync shared by U1 Control and Kobra Control: the printer's loaded slots into the project's
filament list, without OrcaSlicer's printer-agent mode.

Standard library and filmatch only, no `orca` import: `apply` takes the `orca` module as an argument, so tests pass a
fake. It ships in @orca-plugins/ui-foundation as python/projectsync.py next to filmatch.py; each plugin's build copies
both into its own package. Edit it here, release a tag, then bump the plugins.

What the host offers decides what is synced (feature-detected on every call):
- preset per slot: always, through orca.host.preset.filament.begin_update(slot, name).commit() (OrcaSlicer 2.5).
- colour: orca.host.tools "filament_set_colour" (OrcaSlicer with plugin tools, needs the tools permission), else
  orca.host.preset.filament.set_slot_color (OrcaSlicer#17114), else filament_colour inside the preset transaction
  (OrcaSlicer#17780, and OrcaSlicer before 2.5); none of them -> one "set them by hand" note.
- slot count: orca.host.tools "filament_add", else one "add N slots" note. Extra project slots are never deleted.
A slot that fails never stops the others. Problems are [code, value] pairs; `text` words them in the page's language.
"""

import re
import filmatch

# --- Planning (pure) -----------------------------------------------------------------------------


def generic_preset(material, available=None):
    """'Generic <family>' for a material, or one of `available` that is that preset ('Generic PLA @System'), or None."""
    family = filmatch.generic_family(material)
    if not family:
        return None
    name = "Generic " + family
    if available is None or name in available:
        return name
    return next((n for n in available if n.startswith(name + " @")), None)


def plan(printer, project, available=None, keep_positions=False):
    """What syncing the printer's slots into the project changes.

    printer: the printer's slots in its order, each {"type", "colour", "preset" (matched name or ""), "loaded"}.
    project: the project's filaments now, slot 1 first, each {"preset", "colour"}.
    available: preset names the slot selector offers, or None to take the matched names as they are.
    keep_positions: a printer that prints by tool number (U1): empty slot n leaves project slot n alone. Otherwise
      empty slots are skipped and project slot i is the i-th loaded slot (Kobra, matching its no-mapping print).
    Returns {"steps": [{"slot", "type", "preset", "colour", "current"}], "count": project slots, "add": slots to add}.
    In a step, preset and colour are None when there is nothing to change; a preset the selector doesn't offer, or
    none at all, falls back to Generic <type>, else the slot keeps its preset."""
    steps = []
    for index, slot in enumerate(printer):
        if not slot.get("loaded", True):
            continue
        number = index + 1 if keep_positions else len(steps) + 1
        now = project[number - 1] if number <= len(project) else {}
        wanted = slot.get("preset") or ""
        if not wanted or (available is not None and wanted not in available):
            wanted = generic_preset(slot.get("type"), available)
        colour = filmatch.norm_colour(slot.get("colour"))
        steps.append({
            "slot": number, "type": slot.get("type") or "", "current": now.get("preset") or "",
            "preset": wanted if wanted and wanted != now.get("preset") else None,
            "colour": colour if colour and colour != filmatch.norm_colour(now.get("colour")) else None,
        })
    needed = max((s["slot"] for s in steps), default=0)
    return {"steps": steps, "count": len(project), "add": max(0, needed - len(project))}


# --- Applying (host calls) -----------------------------------------------------------------------


def _colour_route(host):
    """A function (slot, '#RRGGBB') that sets a slot's colour on this host, or None (try the transaction)."""
    tools = getattr(host, "tools", None)
    if tools is not None and hasattr(tools, "call"):
        return lambda n, c: tools.call("filament_set_colour", {"filament_slot": n, "colour": c})
    return _slot_colour_route(host)


def _slot_colour_route(host):
    """orca.host.preset.filament.set_slot_color as a colour route, or None."""
    api = getattr(getattr(getattr(host, "preset", None), "filament", None), "set_slot_color", None)
    return (lambda n, c: api(n, [c])) if api else None


def _set_preset(host, slot, name, colour):
    tx = host.preset.filament.begin_update(slot, name)
    if colour:
        tx.set("filament_colour", colour)
    tx.commit()


def _add_slots(host, wanted, log):
    """Slots added through orca.host.tools (0 without it, or when OrcaSlicer refuses)."""
    tools = getattr(host, "tools", None)
    added = 0
    if tools is not None and hasattr(tools, "call"):
        try:
            for _ in range(wanted):
                tools.call("filament_add")
                added += 1
        except Exception as e:
            log("projectsync: filament_add refused: %s" % e)
    return added


def apply(planned, orca, log=print):
    """Apply a plan through `orca` (the module, or a fake with .host). Call it on a plugin worker thread, never the UI
    thread. Returns (done, problems): done = [[slot, preset name]] of the slots changed, problems = [code, value] pairs
    for `text`. Raw host errors go to `log` only."""
    host = orca.host
    done, problems = [], []
    added = _add_slots(host, planned["add"], log)
    if added < planned["add"]:
        problems.append(["add_slots", planned["add"] - added])
    count = planned["count"] + added
    route, tx_colour, missed = _colour_route(host), True, False
    via_tools = hasattr(getattr(host, "tools", None), "call")   # route is tools.call, with set_slot_color behind it
    for step in (s for s in planned["steps"] if s["slot"] <= count):
        n, preset, colour = step["slot"], step["preset"], step["colour"]
        name = preset or step["current"]
        try:
            if route is None and colour and tx_colour and name:
                try:
                    _set_preset(host, n, name, colour)
                except Exception as e:
                    if "filament_colour" not in str(e):
                        raise
                    log("projectsync: filament_colour refused in a transaction: %s" % e)
                    tx_colour, colour = False, None
                    if preset:
                        _set_preset(host, n, preset, None)
            else:
                if preset:
                    _set_preset(host, n, preset, None)
                if colour and route is not None:
                    try:
                        route(n, colour)
                    except Exception as e:
                        log("projectsync: colour of filament %d refused: %s" % (n, e))
                        # tools refused (not allowed): set_slot_color, if any, tried once; set_slot_color refused: nothing
                        route, via_tools = _slot_colour_route(host) if via_tools else None, False
                        try:
                            if route is None:
                                raise LookupError("no other colour route")
                            route(n, colour)
                        except Exception as e2:
                            if route is not None:
                                log("projectsync: colour of filament %d refused: %s" % (n, e2))
                            route, colour = None, None
                            tx_colour = False   # a host with a colour route refuses filament_colour in transactions
                elif colour:
                    colour = None
            missed = missed or bool(step["colour"] and not colour)
            if preset or colour:
                done.append([n, name or step["type"]])
        except Exception as e:
            log("projectsync: filament %d (%r): %s" % (n, preset, e))
            problems.append(["slot_failed", n])
    if missed:
        problems.append(["colour_by_hand", None])
    return done, problems


# --- Text ----------------------------------------------------------------------------------------

LANGUAGES = {"en": "en", "pt": "pt-BR", "es": "es", "de": "de", "zh": "zh-CN", "pl": "pl", "cs": "cs", "ru": "ru", "it": "it", "fr": "fr"}

TEXT = {
    "en": {
        "done": "Project filaments set from the printer.",
        "same": "Project filaments already match the printer.",
        "add_slots": {"one": "Add {value} filament slot with + above the filament list, then sync again.",
                      "other": "Add {value} filament slots with + above the filament list, then sync again."},
        "colour_by_hand": "Only the colours are left to you: click each filament's colour to match, as this OrcaSlicer doesn't let plugins set colours.",
        "slot_failed": "Not changed: filament {value}.",
    },
    "pt-BR": {
        "done": "Filamentos do projeto definidos pela impressora.",
        "same": "Os filamentos do projeto já correspondem à impressora.",
        "add_slots": {"one": "Adicione {value} slot de filamento com + acima da lista de filamentos e sincronize de novo.",
                      "other": "Adicione {value} slots de filamento com + acima da lista de filamentos e sincronize de novo."},
        "colour_by_hand": "Só faltam as cores: clique na cor de cada filamento para combinar, pois este OrcaSlicer não deixa plugins definir cores.",
        "slot_failed": "Não alterado: filamento {value}.",
    },
    "es": {
        "done": "Filamentos del proyecto definidos desde la impresora.",
        "same": "Los filamentos del proyecto ya coinciden con la impresora.",
        "add_slots": {"one": "Añade {value} ranura de filamento con + sobre la lista de filamentos y sincroniza de nuevo.",
                      "other": "Añade {value} ranuras de filamento con + sobre la lista de filamentos y sincroniza de nuevo."},
        "colour_by_hand": "Solo quedan los colores: haz clic en el color de cada filamento para igualarlo, porque este OrcaSlicer no deja que los plugins pongan colores.",
        "slot_failed": "Sin cambiar: filamento {value}.",
    },
    "de": {
        "done": "Projektfilamente vom Drucker übernommen.",
        "same": "Die Projektfilamente passen schon zum Drucker.",
        "add_slots": {"one": "Füge mit + über der Filamentliste {value} Filamentplatz hinzu und synchronisiere erneut.",
                      "other": "Füge mit + über der Filamentliste {value} Filamentplätze hinzu und synchronisiere erneut."},
        "colour_by_hand": "Nur die Farben bleiben dir: Klicke auf die Farbe jedes Filaments, um sie anzupassen, denn dieses OrcaSlicer lässt Plugins keine Farben setzen.",
        "slot_failed": "Nicht geändert: Filament {value}.",
    },
    "zh-CN": {
        "done": "已按打印机设置项目耗材。",
        "same": "项目耗材已与打印机一致。",
        "add_slots": "请用耗材列表上方的 + 添加 {value} 个耗材槽，然后再次同步。",
        "colour_by_hand": "只剩颜色需要你来设置：点击每个耗材的颜色进行匹配，因为此版本的 OrcaSlicer 不允许插件设置颜色。",
        "slot_failed": "未更改的耗材：{value}。",
    },
    "pl": {
        "done": "Ustawiono filamenty projektu według drukarki.",
        "same": "Filamenty projektu już pasują do drukarki.",
        "add_slots": {"one": "Dodaj {value} miejsce na filament przyciskiem + nad listą filamentów i zsynchronizuj ponownie.",
                      "few": "Dodaj {value} miejsca na filament przyciskiem + nad listą filamentów i zsynchronizuj ponownie.",
                      "many": "Dodaj {value} miejsc na filament przyciskiem + nad listą filamentów i zsynchronizuj ponownie."},
        "colour_by_hand": "Zostały tylko kolory: kliknij kolor każdego filamentu, aby go dopasować, bo ten OrcaSlicer nie pozwala wtyczkom ustawiać kolorów.",
        "slot_failed": "Nie zmieniono: filament {value}.",
    },
    "cs": {
        "done": "Filamenty projektu nastaveny podle tiskárny.",
        "same": "Filamenty projektu už odpovídají tiskárně.",
        "add_slots": {"one": "Přidejte {value} pozici filamentu tlačítkem + nad seznamem filamentů a synchronizujte znovu.",
                      "few": "Přidejte {value} pozice filamentu tlačítkem + nad seznamem filamentů a synchronizujte znovu.",
                      "many": "Přidejte {value} pozic filamentu tlačítkem + nad seznamem filamentů a synchronizujte znovu."},
        "colour_by_hand": "Zbývají jen barvy: klikněte na barvu každého filamentu a sjednoťte ji, protože tento OrcaSlicer nedovoluje pluginům barvy nastavit.",
        "slot_failed": "Nezměněno: filament {value}.",
    },
    "ru": {
        "done": "Филаменты проекта взяты из принтера.",
        "same": "Филаменты проекта уже совпадают с принтером.",
        "add_slots": {"one": "Добавьте {value} слот для филамента кнопкой + над списком филаментов и синхронизируйте снова.",
                      "few": "Добавьте {value} слота для филамента кнопкой + над списком филаментов и синхронизируйте снова.",
                      "many": "Добавьте {value} слотов для филамента кнопкой + над списком филаментов и синхронизируйте снова."},
        "colour_by_hand": "Осталось задать только цвета: нажмите на цвет каждого филамента и подберите такой же, так как этот OrcaSlicer не позволяет плагинам задавать цвета.",
        "slot_failed": "Не изменено: филамент {value}.",
    },
    "it": {
        "done": "Filamenti del progetto impostati dalla stampante.",
        "same": "I filamenti del progetto corrispondono già alla stampante.",
        "add_slots": {"one": "Aggiungi {value} posizione per il filamento con + sopra l'elenco dei filamenti, poi sincronizza di nuovo.",
                      "other": "Aggiungi {value} posizioni per i filamenti con + sopra l'elenco dei filamenti, poi sincronizza di nuovo."},
        "colour_by_hand": "Restano solo i colori: fai clic sul colore di ogni filamento per abbinarlo, perché questo OrcaSlicer non permette ai plugin di impostare i colori.",
        "slot_failed": "Non modificato: filamento {value}.",
    },
    "fr": {
        "done": "Filaments du projet définis d'après l'imprimante.",
        "same": "Les filaments du projet correspondent déjà à l'imprimante.",
        "add_slots": {"one": "Ajoutez {value} emplacement de filament avec + au-dessus de la liste des filaments, puis synchronisez à nouveau.",
                      "other": "Ajoutez {value} emplacements de filament avec + au-dessus de la liste des filaments, puis synchronisez à nouveau."},
        "colour_by_hand": "Il ne reste que les couleurs\u00a0: cliquez sur la couleur de chaque filament pour l'accorder, car cet OrcaSlicer ne permet pas aux plugins de définir les couleurs.",
        "slot_failed": "Non modifié\u00a0: filament {value}.",
    },
}


def language(tag):
    """The family language a tag names ('pt_BR' -> 'pt-BR', 'de-AT' -> 'de'), else 'en'."""
    return LANGUAGES.get(str(tag or "").strip().lower().replace("_", "-").split("-")[0], "en")


def plural(lang, n):
    """The CLDR plural category of a whole number n: one/few/many in ru, pl and cs, one for 0 and 1 in fr, one/other
    elsewhere (other in zh)."""
    n = abs(int(n))
    if lang == "zh-CN":
        return "other"
    if lang in ("ru", "pl", "cs"):
        one = n % 10 == 1 and n % 100 != 11 if lang == "ru" else n == 1
        few = 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 if lang != "cs" else 2 <= n <= 4
        return "one" if one else "few" if few else "many"
    if lang == "fr":
        return "one" if n <= 1 else "other"
    return "one" if n == 1 else "other"


def problem_text(problem, lang="en"):
    """One [code, value] problem in the language `lang` (a loose tag). A text given as {category: text} is chosen by
    the plural of the value (a missing category reads as "other", then "many")."""
    code, value = problem
    lang = language(lang)
    words = TEXT[lang][code]
    if isinstance(words, dict):
        form = plural(lang, value)
        words = words.get(form) or words.get("other") or words["many"]
    return words.format(value=value)


_INTERNAL = re.compile(r"^(?:_local/[^/]+/|Spooler/)+", re.I)


def preset_label(name, keep_printer=False):
    """A preset's name as people know it, without where a plugin keeps it ("Spooler/", "_local/spooler/") or the printer
    it is made for (" @Snapmaker U1"); the Python twin of the foundation's presetDisplayName."""
    full = str(name or "").strip()
    own = _INTERNAL.sub("", full).strip()
    short = own if keep_printer else re.sub(r"\s+@[^@]*$", "", own).strip()
    return short or own or full


def summary(done, problems, lang="en"):
    """What a sync did, for a notification or the tab: {"severity": "ok" | "warn" | "error", "text": one short line}.
    "ok": done, nothing to add; "warn": done, with a note for the user (add slots, colours by hand); "error": a slot
    failed. Nothing changed and nothing left to do reads "already match"; nothing changed with a note or a failed slot
    reads the note or the failure alone. The line never lists the presets (the project shows them); slots that failed are named in one sentence.
    Show "ok" and "warn" as success / info, never in an error's tone."""
    words = TEXT[language(lang)]
    failed = [str(v) for c, v in problems if c == "slot_failed"]
    notes = []
    for p in problems:
        if p[0] != "slot_failed" and p not in notes:
            notes.append(p)
    # "Already match" only when nothing is left to do: next to a note or a failed slot it would not be true.
    first = [words["done"]] if done else [] if notes or failed else [words["same"]]
    parts = first + [problem_text(p, lang) for p in notes]
    if failed:
        parts.append(words["slot_failed"].format(value=", ".join(dict.fromkeys(failed))))
    return {"severity": "error" if failed else "warn" if notes else "ok", "text": " ".join(parts)}


def text(done, problems, lang="en"):
    """The line of summary(): kept for plugins written for 5.17.0."""
    return summary(done, problems, lang)["text"]
