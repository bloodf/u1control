"""Texts for the bloodf Extended Firmware's additions (wave7.py, service.py), every language, joined into
i18n_text.MESSAGES and i18n_text_ru.RU. Same rules as i18n_text.py: German formal, Polish and Czech informal,
placeholders in the same order."""

WAVE7 = {
    "this camera is not on the printer": {
        "pt-BR": "esta câmera não está na impressora", "es": "esta cámara no está en la impresora",
        "de": "diese Kamera ist nicht am Drucker", "zh-CN": "打印机上没有这个摄像头",
        "pl": "tej kamery nie ma w drukarce", "cs": "tahle kamera na tiskárně není", "ru": "этой камеры нет на принтере"},
    "the printer's remote screen is set to view only; turn touches on in Settings > Firmware": {
        "pt-BR": "a tela remota da impressora está só para visualização; ative o toque em Configurações > Firmware",
        "es": "la pantalla remota de la impresora es solo de visualización; active el toque en Ajustes > Firmware",
        "de": "der Fernbildschirm des Druckers ist nur zum Ansehen eingestellt; schalten Sie Berührungen unter Einstellungen > Firmware ein",
        "zh-CN": "打印机的远程屏幕设为仅查看；请在 设置 > 固件 中开启触控",
        "pl": "zdalny ekran drukarki jest tylko do podglądu; włącz dotyk w Ustawienia > Firmware",
        "cs": "vzdálená obrazovka tiskárny je jen pro prohlížení; zapni dotyk v Nastavení > Firmware",
        "ru": "удалённый экран принтера настроен только на просмотр; включите касания в разделе «Настройки > Прошивка»"},
    "unknown check %s": {
        "pt-BR": "verificação desconhecida %s", "es": "comprobación desconocida %s", "de": "unbekannte Prüfung %s",
        "zh-CN": "未知的检查 %s", "pl": "nieznane sprawdzenie %s", "cs": "neznámá kontrola %s", "ru": "неизвестная проверка %s"},
    "the printer sent no picture": {
        "pt-BR": "a impressora não enviou nenhuma imagem", "es": "la impresora no envió ninguna imagen",
        "de": "der Drucker hat kein Bild gesendet", "zh-CN": "打印机没有发送图片", "pl": "drukarka nie przysłała obrazu",
        "cs": "tiskárna neposlala žádný obrázek", "ru": "принтер не прислал изображение"},
    "this printer no longer keeps a scheduled start; the file is on the U1, nothing was started. Slice again to schedule it": {
        "pt-BR": "esta impressora não guarda mais um início agendado; o arquivo está na U1, nada foi iniciado. Fatie de novo para agendar",
        "es": "esta impresora ya no guarda un inicio programado; el archivo está en la U1, no se inició nada. Lamine de nuevo para programarlo",
        "de": "dieser Drucker hält keinen geplanten Start mehr; die Datei ist auf dem U1, nichts wurde gestartet. Slicen Sie erneut, um ihn zu planen",
        "zh-CN": "这台打印机不再保存计划开始；文件已在 U1 上，未开始任何打印。请重新切片来安排",
        "pl": "ta drukarka nie przechowuje już zaplanowanego startu; plik jest na U1, nic nie uruchomiono. Pokrój ponownie, aby go zaplanować",
        "cs": "tahle tiskárna už plánovaný start neuchovává; soubor je na U1, nic se nespustilo. Znovu slicuj, abys ho naplánoval",
        "ru": "этот принтер больше не хранит запланированный запуск; файл на U1, ничего не запущено. Нарежьте заново, чтобы запланировать"},
    "the scheduled start time has passed; the file is on the U1, nothing was started. Slice again to schedule it": {
        "pt-BR": "o horário de início agendado já passou; o arquivo está na U1, nada foi iniciado. Fatie de novo para agendar",
        "es": "la hora de inicio programada ya pasó; el archivo está en la U1, no se inició nada. Lamine de nuevo para programarlo",
        "de": "die geplante Startzeit ist vorbei; die Datei ist auf dem U1, nichts wurde gestartet. Slicen Sie erneut, um ihn zu planen",
        "zh-CN": "计划的开始时间已过；文件已在 U1 上，未开始任何打印。请重新切片来安排",
        "pl": "zaplanowana godzina startu już minęła; plik jest na U1, nic nie uruchomiono. Pokrój ponownie, aby go zaplanować",
        "cs": "naplánovaný čas startu už uplynul; soubor je na U1, nic se nespustilo. Znovu slicuj, abys ho naplánoval",
        "ru": "запланированное время запуска уже прошло; файл на U1, ничего не запущено. Нарежьте заново, чтобы запланировать"},
}
