"""The Python texts of the experimental prime tower features (towerless_ops), in every language; the text in English is the
key, as in i18n_text.MESSAGES, which takes these in."""


def _t(pt, es, de, zh, pl, cs, ru):
    return {"pt-BR": pt, "es": es, "de": de, "zh-CN": zh, "pl": pl, "cs": cs, "ru": ru}


TOWERLESS = {
    "Swap times not reset: another OrcaSlicer window is saving them. Try again.": _t(
        "Tempos de troca não zerados: outra janela do OrcaSlicer está salvando. Tente de novo.",
        "Tiempos de cambio no restablecidos: otra ventana de OrcaSlicer los está guardando. Inténtelo de nuevo.",
        "Wechselzeiten nicht zurückgesetzt: Ein anderes OrcaSlicer-Fenster speichert sie gerade. Versuchen Sie es erneut.",
        "换头时间未重置：另一个 OrcaSlicer 窗口正在保存。请重试。",
        "Nie wyzerowano czasów zmian: zapisuje je inne okno OrcaSlicer. Spróbuj ponownie.",
        "Časy výměn se nevynulovaly: právě je ukládá jiné okno OrcaSliceru. Zkus to znovu.",
        "Время смен не сброшено: его сохраняет другое окно OrcaSlicer. Попробуйте ещё раз."),
    "this G-code was already changed by an experimental feature; slice it again. Nothing was sent": _t(
        "este G-code já foi alterado por um recurso experimental; fatie de novo. Nada foi enviado",
        "este G-code ya fue modificado por una función experimental; lamínelo de nuevo. No se envió nada",
        "dieser G-Code wurde schon von einer experimentellen Funktion geändert; slicen Sie erneut. Nichts wurde gesendet",
        "此 G-code 已被实验功能修改过；请重新切片。未发送任何内容",
        "ten G-code został już zmieniony przez funkcję eksperymentalną; potnij go ponownie. Nic nie wysłano",
        "tenhle G-code už změnila experimentální funkce; slicuj ho znovu. Nic se neposlalo",
        "этот G-code уже изменён экспериментальной функцией; нарежьте заново. Ничего не отправлено"),
    "multiACE routes the filaments now, and an experimental feature changed this G-code for a U1 without it; slice it again": _t(
        "o multiACE agora direciona os filamentos, e um recurso experimental alterou este G-code para uma U1 sem ele; fatie de novo",
        "multiACE dirige ahora los filamentos, y una función experimental modificó este G-code para una U1 sin él; lamínelo de nuevo",
        "multiACE verteilt jetzt die Filamente, und eine experimentelle Funktion hat diesen G-Code für einen U1 ohne multiACE geändert; "
        "slicen Sie erneut",
        "现在由 multiACE 分配耗材，而实验功能是按没有 multiACE 的 U1 修改此 G-code 的；请重新切片",
        "multiACE kieruje teraz filamentami, a funkcja eksperymentalna zmieniła ten G-code dla U1 bez niego; potnij go ponownie",
        "filamenty teď řídí multiACE a experimentální funkce upravila tenhle G-code pro U1 bez něj; slicuj ho znovu",
        "теперь филамент распределяет multiACE, а экспериментальная функция изменила этот G-code для U1 без него; нарежьте заново"),
    "confirm the strip test's warning first; nothing was written": _t(
        "confirme primeiro o aviso do teste de tiras; nada foi gravado",
        "confirme primero el aviso de la prueba de tiras; no se escribió nada",
        "bestätigen Sie zuerst die Warnung des Streifentests; nichts wurde geschrieben",
        "请先确认条纹测试的警告；未写入任何内容",
        "najpierw potwierdź ostrzeżenie testu pasków; nic nie zapisano",
        "nejdřív potvrď varování testu proužků; nic se nezapsalo",
        "сначала подтвердите предупреждение теста полос; ничего не записано"),
    "turn on tower diagnostics in Settings first": _t(
        "ative primeiro o diagnóstico da torre nas Configurações",
        "active primero el diagnóstico de la torre en Ajustes",
        "schalten Sie zuerst die Turm-Diagnose in den Einstellungen ein",
        "请先在设置中开启塔诊断",
        "najpierw włącz diagnostykę wieży w Ustawieniach",
        "nejdřív zapni diagnostiku věže v Nastavení",
        "сначала включите диагностику башни в настройках"),
    "strip test not created: %s": _t(
        "teste de tiras não criado: %s", "prueba de tiras no creada: %s", "Streifentest nicht erstellt: %s",
        "未创建条纹测试：%s", "nie utworzono testu pasków: %s", "test proužků se nevytvořil: %s", "тест полос не создан: %s"),
    "%s was left out: %s": _t(
        "%s ficou de fora: %s", "%s se omitió: %s", "%s wurde weggelassen: %s", "已跳过 %s：%s", "pominięto %s: %s",
        "%s se vynechalo: %s", "%s пропущено: %s"),
    "In-part prime": _t(
        "Purga dentro da peça", "Purga dentro de la pieza", "Priming im Bauteil", "件内预挤", "Podanie filamentu w modelu",
        "Doplnění filamentu v dílu", "Подача внутри детали"),
    "the G-code was not sliced for a Snapmaker U1": _t(
        "o G-code não foi fatiado para uma Snapmaker U1", "el G-code no se laminó para una Snapmaker U1",
        "der G-Code wurde nicht für einen Snapmaker U1 gesliced", "该 G-code 不是为 Snapmaker U1 切片的",
        "G-code nie został pocięty dla Snapmaker U1", "G-code nebyl slicovaný pro Snapmaker U1",
        "G-code нарезан не для Snapmaker U1"),
    "it is sliced by object; it needs the print sequence by layer": _t(
        "está fatiado por objeto; precisa da sequência de impressão por camada",
        "está laminado por objeto; necesita la secuencia de impresión por capa",
        "er ist nach Objekt gesliced; nötig ist die Druckreihenfolge nach Schicht",
        "它按对象切片；需要按层打印顺序",
        "jest pocięty według obiektów; potrzebna jest kolejność druku według warstw",
        "je slicovaný po objektech; potřebuje pořadí tisku po vrstvách",
        "он нарезан по объектам; нужен порядок печати по слоям"),
    "it has a prime tower; slice it again with the prime tower off": _t(
        "tem torre de purga; fatie de novo com a torre desligada",
        "tiene torre de purga; lamínelo de nuevo con la torre desactivada",
        "er hat einen Reinigungsturm; slicen Sie erneut ohne Reinigungsturm",
        "它带有擦拭塔；请关闭擦拭塔后重新切片",
        "ma wieżę czyszczącą; potnij go ponownie z wyłączoną wieżą",
        "má základní věž; slicuj ho znovu s vypnutou věží",
        "в нём есть черновая башня; нарежьте заново без неё"),
    "it uses absolute extrusion; it needs relative extrusion": _t(
        "usa extrusão absoluta; precisa de extrusão relativa", "usa extrusión absoluta; necesita extrusión relativa",
        "er nutzt absolute Extrusion; nötig ist relative Extrusion", "它使用绝对挤出；需要相对挤出",
        "używa ekstruzji absolutnej; potrzebna jest względna", "používá absolutní extruzi; potřebuje relativní",
        "в нём абсолютная экструзия; нужна относительная"),
    "it does not use toolheads the way this needs (strip test: a print with all 4)": _t(
        "não usa as cabeças do jeito necessário (teste de tiras: uma impressão com todas as 4)",
        "no usa los cabezales como hace falta (prueba de tiras: una impresión con los 4)",
        "er nutzt die Werkzeugköpfe nicht wie nötig (Streifentest: ein Druck mit allen 4)",
        "它使用工具头的方式不符合要求（条纹测试：需要用到全部 4 个的打印）",
        "nie używa głowic tak, jak trzeba (test pasków: wydruk ze wszystkimi 4)",
        "nepoužívá hlavy tak, jak je potřeba (test proužků: tisk se všemi 4)",
        "он использует головки не так, как нужно (тест полос: печать всеми 4)"),
    "it prints with one toolhead only": _t(
        "imprime com uma só cabeça", "imprime con un solo cabezal", "er druckt nur mit einem Werkzeugkopf", "它只用一个工具头打印",
        "drukuje tylko jedną głowicą", "tiskne jen jednou hlavou", "он печатает только одной головкой"),
    "this file was already changed by this feature": _t(
        "este arquivo já foi alterado por este recurso", "esta función ya modificó este archivo",
        "diese Datei wurde von dieser Funktion schon geändert", "此文件已被此功能修改过",
        "ta funkcja już zmieniła ten plik", "tahle funkce už soubor změnila", "эта функция уже изменила этот файл"),
    "it does not work together with multiACE": _t(
        "não funciona junto com o multiACE", "no funciona junto con multiACE", "es funktioniert nicht zusammen mit multiACE",
        "不能与 multiACE 一起使用", "nie działa razem z multiACE", "nefunguje společně s multiACE", "не работает вместе с multiACE"),
    "two filaments go to the same toolhead": _t(
        "dois filamentos vão para a mesma cabeça", "dos filamentos van al mismo cabezal",
        "zwei Filamente gehen an denselben Werkzeugkopf", "两种耗材分配到了同一个工具头",
        "dwa filamenty trafiają do tej samej głowicy", "dva filamenty míří do stejné hlavy",
        "два филамента назначены одной головке"),
    "it does not work with the smooth time-lapse": _t(
        "não funciona com o time-lapse suave", "no funciona con el timelapse suave",
        "es funktioniert nicht mit dem gleichmäßigen Zeitraffer", "不能与平滑延时摄影一起使用",
        "nie działa z płynnym timelapse", "nefunguje s plynulým časosběrem", "не работает с плавным таймлапсом"),
    "it has custom G-code, a pause or a manual change inside the print": _t(
        "tem G-code personalizado, uma pausa ou uma troca manual no meio da impressão",
        "tiene G-code personalizado, una pausa o un cambio manual dentro de la impresión",
        "er enthält eigenen G-Code, eine Pause oder einen manuellen Wechsel im Druck",
        "打印过程中有自定义 G-code、暂停或手动更换",
        "ma własny G-code, pauzę lub ręczną zmianę w trakcie druku",
        "má uvnitř tisku vlastní G-code, pauzu nebo ruční výměnu",
        "внутри печати есть свой G-code, пауза или ручная замена"),
    "it has a command this feature does not know": _t(
        "tem um comando que este recurso não conhece", "tiene un comando que esta función no conoce",
        "er enthält einen Befehl, den diese Funktion nicht kennt", "其中有此功能不认识的命令",
        "ma polecenie, którego ta funkcja nie zna", "má příkaz, který tahle funkce nezná",
        "в нём есть команда, которую эта функция не знает"),
    "it has lines that change height while printing": _t(
        "tem linhas que mudam de altura durante a impressão", "tiene líneas que cambian de altura al imprimir",
        "er enthält Linien, die beim Drucken die Höhe ändern", "其中有打印时改变高度的线条",
        "ma linie, które zmieniają wysokość podczas druku", "má čáry, které při tisku mění výšku",
        "в нём есть линии, меняющие высоту при печати"),
    "a move leaves the bed": _t(
        "um movimento sai da mesa", "un movimiento sale de la cama", "eine Bewegung verlässt das Druckbett", "有移动超出热床",
        "ruch wychodzi poza stół", "pohyb vyjíždí mimo podložku", "перемещение выходит за стол"),
    "it needs 0.4 mm nozzles on every toolhead": _t(
        "precisa de bicos de 0,4 mm em todas as cabeças", "necesita boquillas de 0,4 mm en todos los cabezales",
        "nötig sind 0,4-mm-Düsen an jedem Werkzeugkopf", "每个工具头都需要 0.4 mm 喷嘴",
        "potrzebne są dysze 0,4 mm na każdej głowicy", "potřebuje trysky 0,4 mm na všech hlavách",
        "нужны сопла 0,4 мм на всех головках"),
    "its layout is not one this feature knows": _t(
        "a estrutura dele não é uma que este recurso conhece", "su estructura no es una que esta función conozca",
        "seinen Aufbau kennt diese Funktion nicht", "此功能不认识它的结构",
        "ta funkcja nie zna jego układu", "jeho uspořádání tahle funkce nezná", "эта функция не знает его структуру"),
    "the result did not pass the safety check": _t(
        "o resultado não passou na verificação de segurança", "el resultado no pasó la comprobación de seguridad",
        "das Ergebnis hat die Sicherheitsprüfung nicht bestanden", "结果未通过安全检查",
        "wynik nie przeszedł kontroli bezpieczeństwa", "výsledek neprošel bezpečnostní kontrolou",
        "результат не прошёл проверку безопасности"),
}
