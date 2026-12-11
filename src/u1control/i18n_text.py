"""Translations of the texts Python writes (see i18n.py). Key: the English text, exactly as in the source.

Every entry has every language and the same placeholders in the same order as its key (Polish, Czech and Russian are kept
apart, in i18n_text_pl.py, i18n_text_cs.py and i18n_text_ru.py, and joined in below). Words for shared terms are OrcaSlicer's own (toolhead, nozzle, bed, preset,
time-lapse). German is formal ("Sie"), Spanish neutral, Chinese uses its own punctuation, Polish and Czech informal ("ty"), Russian formal ("вы"). Text from the printer, Spoolman or the system fills the placeholders as it came.
"""

from i18n_text_cs import CS
from i18n_text_pl import PL
from i18n_text_ru import RU


def _m(pt, es, de, zh):
    return {"pt-BR": pt, "es": es, "de": de, "zh-CN": zh}


MESSAGES = {
    "U1 print setup already done for this G-code; nothing sent again": _m(
        "o preparo da impressão na U1 já foi feito para este G-code; nada foi enviado de novo",
        "la preparación de impresión de la U1 ya se hizo para este G-Code; no se envió nada de nuevo",
        "die U1-Druckvorbereitung wurde für diesen G-Code bereits ausgeführt; es wurde nichts erneut gesendet",
        "此 G-code 已完成 U1 打印准备；未再次发送任何内容"),
    "unknown top-cover fan %r": _m("ventilador da tampa superior desconhecido: %r", "ventilador de la tapa superior desconocido: %r",
                                   "unbekannter Lüfter der oberen Abdeckung: %r", "未知的顶盖风扇：%r"),
    "not supported by this firmware": _m("não é compatível com este firmware", "no es compatible con este firmware",
                                         "wird von dieser Firmware nicht unterstützt", "此固件不支持"),
    # ------------------------------------------------------------ print setup after OrcaSlicer's Print
    "U1 Control — print setup": _m("U1 Control — preparo da impressão", "U1 Control — preparación de la impresión",
                                   "U1 Control — Druckvorbereitung", "U1 Control — 打印准备"),
    '%s. Turn on "Show print setup before sending" to choose toolheads.': _m(
        '%s. Ligue "Mostrar o preparo antes de enviar" para escolher as cabeças.',
        '%s. Active "Mostrar la preparación antes de enviar" para elegir los cabezales.',
        '%s. Schalten Sie „Druckvorbereitung vor dem Senden zeigen“ ein, um die Werkzeugköpfe zu wählen.',
        '%s。请打开“发送前显示打印准备”以选择工具头。'),
    "unknown command": _m("comando desconhecido", "comando desconocido", "unbekannter Befehl", "未知命令"),
    "no such toolhead": _m("essa cabeça não existe", "ese cabezal no existe", "diesen Werkzeugkopf gibt es nicht", "没有这个工具头"),
    "that preset doesn't fit what T%d holds": _m("esse perfil não serve para o que está no T%d", "ese perfil no sirve para lo que tiene el T%d",
                                                 "dieses Profil passt nicht zu dem, was T%d hat", "该预设不适合 T%d 中的耗材丝"),
    "open the U1 Control tab for this printer to change its toolheads": _m(
        "abra a aba U1 Control desta impressora para alterar as cabeças",
        "abra la pestaña U1 Control de esta impresora para cambiar sus cabezales",
        "öffnen Sie den Tab U1 Control für diesen Drucker, um seine Werkzeugköpfe zu ändern",
        "请打开此打印机的 U1 Control 标签页以更改工具头"),
    # ------------------------------------------------------------ printer agent (OrcaSlicer's Print dialog)
    "Preparing...": _m("Preparando...", "Preparando...", "Wird vorbereitet...", "正在准备..."),
    "Uploading G-code...": _m("Enviando o G-code...", "Subiendo el G-Code...", "G-Code wird hochgeladen...", "正在上传 G-code..."),
    "Starting print...": _m("Iniciando a impressão...", "Iniciando la impresión...", "Druck wird gestartet...", "正在开始打印..."),
    "File uploaded": _m("Arquivo enviado", "Archivo subido", "Datei hochgeladen", "文件已上传"),
    "Print started": _m("Impressão iniciada", "Impresión iniciada", "Druck gestartet", "打印已开始"),
    "Snapmaker U1 over Moonraker, by u1control": _m(
        "Snapmaker U1 via Moonraker, pelo u1control", "Snapmaker U1 mediante Moonraker, con u1control",
        "Snapmaker U1 über Moonraker, von u1control", "通过 Moonraker 连接 Snapmaker U1（u1control）"),
    "no G-code for plate %s in %s": _m(
        "não há G-code da placa %s em %s", "no hay G-Code de la cama %s en %s",
        "kein G-Code für Platte %s in %s", "找不到第 %s 盘的 G-code（文件 %s）"),
    "plate %s in %s is too large": _m(
        "a placa %s em %s é grande demais", "la cama %s en %s es demasiado grande",
        "Platte %s in %s ist zu groß", "第 %s 盘的 G-code 太大（文件 %s）"),
    "this G-code was not sliced for a Snapmaker U1": _m(
        "este G-code não foi fatiado para uma Snapmaker U1", "este G-Code no se laminó para una Snapmaker U1",
        "dieser G-Code wurde nicht für einen Snapmaker U1 gesliced", "此 G-code 不是为 Snapmaker U1 切片的"),
    "%s. Pick other slots in the print dialog, or load the filament.": _m(
        "%s. Escolha outros slots na janela de impressão ou carregue o filamento.",
        "%s. Elija otras ranuras en el diálogo de impresión o cargue el filamento.",
        "%s. Wählen Sie im Druckdialog andere Plätze oder laden Sie das Filament.",
        "%s。请在打印对话框中选择其他槽位，或先进料。"),
    "the U1 is busy (%s); wait for it to finish first": _m(
        "a U1 está ocupada (%s); espere ela terminar", "la U1 está ocupada (%s); espere a que termine",
        "der U1 ist beschäftigt (%s); warten Sie, bis er fertig ist", "U1 正忙（%s）；请等待其完成"),
    "the U1 is busy; wait for it to finish first": _m(
        "a U1 está ocupada; espere ela terminar", "la U1 está ocupada; espere a que termine",
        "der U1 ist beschäftigt; warten Sie, bis er fertig ist", "U1 正忙；请等待其完成"),
    "the U1 is printing %s now; send it under another name or wait": _m(
        "a U1 está imprimindo %s agora; envie com outro nome ou espere",
        "la U1 está imprimiendo %s ahora; envíelo con otro nombre o espere",
        "der U1 druckt gerade %s; senden Sie die Datei unter einem anderen Namen oder warten Sie",
        "U1 正在打印 %s；请换一个名称发送，或等待完成"),
    "%s; the file is on the U1, nothing was started": _m(
        "%s; o arquivo está na U1, nada foi iniciado", "%s; el archivo está en la U1, no se inició nada",
        "%s; die Datei liegt auf dem U1, es wurde nichts gestartet", "%s；文件已在 U1 上，未开始任何打印"),
    "the U1's toolhead map changed during the upload; the file is on the U1, nothing was started. Check the toolheads, then print again": _m(
        "o mapa de cabeças da U1 mudou durante o envio; o arquivo está na U1, nada foi iniciado. Confira as cabeças e "
        "imprima de novo",
        "el mapa de cabezales de la U1 cambió durante la subida; el archivo está en la U1, no se inició nada. Revise los "
        "cabezales y vuelva a imprimir",
        "die Druckkopf-Zuordnung des U1 hat sich während des Hochladens geändert; die Datei liegt auf dem U1, es wurde "
        "nichts gestartet. Prüfen Sie die Druckköpfe und drucken Sie erneut",
        "U1 的打印头映射在上传期间发生了变化；文件已在 U1 上，未开始任何打印。请检查打印头后重新打印"),
    "T%d changed during the upload (%s); the file is on the U1, nothing was started. Print again.": _m(
        "T%d mudou durante o envio (%s); o arquivo está na U1, nada foi iniciado. Imprima de novo.",
        "T%d cambió durante la subida (%s); el archivo está en la U1, no se inició nada. Imprima de nuevo.",
        "T%d hat sich während des Hochladens geändert (%s); die Datei liegt auf dem U1, es wurde nichts gestartet. "
        "Drucken Sie erneut.",
        "T%d 在上传期间发生了变化（%s）；文件已在 U1 上，未开始任何打印。请重新打印。"),
    "no U1 address set: set the printer preset's host to the U1's IP": _m(
        "nenhum endereço da U1: defina o host do perfil de impressora com o IP da U1",
        "no hay dirección de la U1: ponga la IP de la U1 como host del perfil de impresora",
        "keine U1-Adresse festgelegt: tragen Sie die IP des U1 als Host im Druckerprofil ein",
        "未设置 U1 地址：请把打印机预设的主机设为 U1 的 IP"),

    # ------------------------------------------------------------ U1 print setup (slicing pipeline)
    "U1 print setup": _m("Preparar impressão na U1", "Preparación de impresión de la U1", "U1-Druckvorbereitung", "U1 打印准备"),
    "U1 print setup: cancelled, nothing was sent.": _m(
        "Preparo da impressão na U1: cancelado, nada foi enviado.",
        "Preparación de impresión de la U1: cancelada, no se envió nada.",
        "U1-Druckvorbereitung: abgebrochen, es wurde nichts gesendet.",
        "U1 打印准备：已取消，未发送任何内容。"),
    "U1 print setup: %s": _m("Preparo da impressão na U1: %s", "Preparación de impresión de la U1: %s",
                             "U1-Druckvorbereitung: %s", "U1 打印准备：%s"),
    "U1 print setup added to %s; save the preset to keep it": _m(
        "“U1 print setup” adicionado a %s; salve o perfil para manter",
        "«U1 print setup» añadido a %s; guarde el perfil para conservarlo",
        "„U1 print setup“ wurde zu %s hinzugefügt; speichern Sie das Profil, um es zu behalten",
        "已将“U1 print setup”添加到 %s；请保存预设以保留"),
    "not a Snapmaker U1 print; skipped": _m(
        "não é uma impressão para a Snapmaker U1; ignorado", "no es una impresión para la Snapmaker U1; omitido",
        "kein Druck für den Snapmaker U1; übersprungen", "不是 Snapmaker U1 的打印；已跳过"),
    "U1 G-code prepared (top cover: %s)": _m(
        "G-code da U1 preparado (tampa superior: %s)", "G-Code de la U1 preparado (cubierta superior: %s)",
        "U1-G-Code vorbereitet (obere Abdeckung: %s)", "U1 G-code 已准备好（顶盖：%s）"),
    "left as sliced": _m("como fatiado", "como se laminó", "wie beim Slicen festgelegt", "保持切片时的设置"),
    "keep warm": _m("manter aquecido", "mantener caliente", "warm halten", "保温"),
    "weak cooling": _m("resfriamento fraco", "enfriamiento suave", "schwache Kühlung", "弱冷却"),
    "strong cooling": _m("resfriamento forte", "enfriamiento fuerte", "starke Kühlung", "强冷却"),
    "sent to %s: %s": _m("enviado para %s: %s", "enviado a %s: %s", "an %s gesendet: %s", "已发送到 %s：%s"),
    "no U1 address set: click the Wi-Fi icon next to the printer and enter its IP": _m(
        "nenhum endereço da U1: clique no ícone de Wi-Fi ao lado da impressora e informe o IP",
        "no hay dirección de la U1: haga clic en el icono de Wi-Fi junto a la impresora e introduzca su IP",
        "keine U1-Adresse festgelegt: klicken Sie auf das WLAN-Symbol neben dem Drucker und geben Sie die IP ein",
        "未设置 U1 地址：请点击打印机旁的 Wi-Fi 图标并输入其 IP"),
    "print setup timed out; nothing was sent": _m(
        "o preparo da impressão expirou; nada foi enviado", "se agotó el tiempo de la preparación de la impresión; no se envió nada",
        "Zeitüberschreitung bei der Druckvorbereitung; es wurde nichts gesendet", "打印准备已超时；未发送任何内容"),
    "the print setup window didn't open (OrcaSlicer was busy); nothing was sent": _m(
        "a janela de preparo da impressão não abriu (o OrcaSlicer estava ocupado); nada foi enviado",
        "la ventana de preparación de la impresión no se abrió (OrcaSlicer estaba ocupado); no se envió nada",
        "das Fenster der Druckvorbereitung wurde nicht geöffnet (OrcaSlicer war beschäftigt); es wurde nichts gesendet",
        "打印准备窗口未能打开（OrcaSlicer 正忙）；未发送任何内容"),
    "the print setup has warnings (%s) that weren't confirmed for these toolheads; nothing was sent": _m(
        "o preparo da impressão tem avisos (%s) que não foram confirmados para estas cabeças; nada foi enviado",
        "la preparación de la impresión tiene advertencias (%s) sin confirmar para estos cabezales; no se envió nada",
        "die Druckvorbereitung hat Warnungen (%s), die für diese Werkzeugköpfe nicht bestätigt wurden; "
        "es wurde nichts gesendet",
        "打印准备中有警告（%s）尚未针对这些工具头确认；未发送任何内容"),
    "the printer address changed while the print setup was open; nothing was sent": _m(
        "o endereço da impressora mudou com o preparo da impressão aberto; nada foi enviado",
        "la dirección de la impresora cambió con la preparación de la impresión abierta; no se envió nada",
        "die Druckeradresse hat sich geändert, während die Druckvorbereitung geöffnet war; es wurde nichts gesendet",
        "打印准备窗口打开期间打印机地址发生了变化；未发送任何内容"),
    "Another copy of U1 Control is installed at %s. OrcaSlicer runs only one copy (the other fails with \"Capability collision\"): remove one in OrcaSlicer's Plugins window, then restart OrcaSlicer.": _m(
        "Outra cópia do U1 Control está instalada em %s. O OrcaSlicer roda só uma cópia (a outra falha com \"Capability collision\"): remova uma na janela Plugins do OrcaSlicer e reinicie o OrcaSlicer.",
        "Hay otra copia de U1 Control instalada en %s. OrcaSlicer ejecuta solo una copia (la otra falla con \"Capability collision\"): quita una en la ventana Plugins de OrcaSlicer y reinicia OrcaSlicer.",
        "Eine weitere Kopie von U1 Control ist unter %s installiert. OrcaSlicer führt nur eine Kopie aus (die andere scheitert mit \"Capability collision\"): Entferne eine im Plugins-Fenster von OrcaSlicer und starte OrcaSlicer neu.",
        "另一个 U1 Control 副本安装在 %s。OrcaSlicer 只运行一个副本（另一个会报错 \"Capability collision\"）：请在 OrcaSlicer 的插件窗口中移除其中一个，然后重启 OrcaSlicer。"),
    "Not available through Snapmaker Orca's connection": _m(
        "Indisponível pela conexão do Snapmaker Orca",
        "No disponible a través de la conexión de Snapmaker Orca",
        "Über die Verbindung von Snapmaker Orca nicht verfügbar",
        "通过 Snapmaker Orca 的连接不可用"),
    "Snapmaker Orca isn't running. Open it to see your U1 through Snapmaker Cloud.": _m(
        "O Snapmaker Orca não está aberto. Abra-o para ver sua U1 pelo Snapmaker Cloud.",
        "Snapmaker Orca no está abierto. Ábrelo para ver tu U1 a través de Snapmaker Cloud.",
        "Snapmaker Orca läuft nicht. Öffne es, um deinen U1 über Snapmaker Cloud zu sehen.",
        "Snapmaker Orca 未运行。请打开它，通过 Snapmaker Cloud 查看你的 U1。"),
    "Sign in to Snapmaker Orca to see your U1 through Snapmaker Cloud.": _m(
        "Entre no Snapmaker Orca para ver sua U1 pelo Snapmaker Cloud.",
        "Inicia sesión en Snapmaker Orca para ver tu U1 a través de Snapmaker Cloud.",
        "Melde dich in Snapmaker Orca an, um deinen U1 über Snapmaker Cloud zu sehen.",
        "登录 Snapmaker Orca，即可通过 Snapmaker Cloud 查看你的 U1。"),
    "Select your U1 in Snapmaker Orca's Device tab.": _m(
        "Selecione sua U1 na aba Dispositivo do Snapmaker Orca.",
        "Selecciona tu U1 en la pestaña Dispositivo de Snapmaker Orca.",
        "Wähle deinen U1 im Geräte-Tab von Snapmaker Orca aus.",
        "在 Snapmaker Orca 的设备页中选择你的 U1。"),
    "Snapmaker Orca isn't answering. U1 Control keeps trying.": _m(
        "O Snapmaker Orca não está respondendo. O U1 Control continua tentando.",
        "Snapmaker Orca no responde. U1 Control sigue intentándolo.",
        "Snapmaker Orca antwortet nicht. U1 Control versucht es weiter.",
        "Snapmaker Orca 没有响应。U1 Control 会继续尝试。"),
    "OrcaSlicer didn't let U1 Control read Snapmaker Orca's connection. Restart OrcaSlicer and allow it.": _m(
        "O OrcaSlicer não deixou o U1 Control ler a conexão do Snapmaker Orca. Reinicie o OrcaSlicer e permita o acesso.",
        "OrcaSlicer no permitió que U1 Control leyera la conexión de Snapmaker Orca. Reinicia OrcaSlicer y permítelo.",
        "OrcaSlicer hat U1 Control nicht erlaubt, die Verbindung von Snapmaker Orca zu lesen. Starte OrcaSlicer neu und erlaube es.",
        "OrcaSlicer 未允许 U1 Control 读取 Snapmaker Orca 的连接。请重启 OrcaSlicer 并允许访问。"),
    "Connected to %s": _m(
        "Conectado a %s",
        "Conectado a %s",
        "Verbunden mit %s",
        "已连接到 %s"),
    "Snapmaker Cloud (experimental)": _m(
        "Snapmaker Cloud (experimental)",
        "Snapmaker Cloud (experimental)",
        "Snapmaker Cloud (experimentell)",
        "Snapmaker Cloud（实验性）"),
    "See the U1 selected in Snapmaker Orca through Snapmaker Cloud, also away from your network. Read-only: status, temperatures, progress, time left and toolheads.": _m(
        "Veja a U1 selecionada no Snapmaker Orca pelo Snapmaker Cloud, também fora da sua rede. Somente leitura: estado, temperaturas, progresso, tempo restante e cabeçotes.",
        "Ve la U1 seleccionada en Snapmaker Orca a través de Snapmaker Cloud, también fuera de tu red. Solo lectura: estado, temperaturas, progreso, tiempo restante y cabezales.",
        "Zeigt den in Snapmaker Orca ausgewählten U1 über Snapmaker Cloud, auch außerhalb deines Netzwerks. Nur lesen: Status, Temperaturen, Fortschritt, Restzeit und Werkzeugköpfe.",
        "通过 Snapmaker Cloud 查看在 Snapmaker Orca 中选择的 U1，不在同一网络时也可以。只读：状态、温度、进度、剩余时间和工具头。"),
    "Use Snapmaker Orca's connection": _m(
        "Usar a conexão do Snapmaker Orca",
        "Usar la conexión de Snapmaker Orca",
        "Verbindung von Snapmaker Orca verwenden",
        "使用 Snapmaker Orca 的连接"),
    "Snapmaker Orca must be open on this computer and signed in. Printer controls stay off, and U1 Control never sees or keeps your Snapmaker sign-in.": _m(
        "O Snapmaker Orca precisa estar aberto neste computador e com login feito. Os controles da impressora ficam desligados, e o U1 Control nunca vê nem guarda seu login da Snapmaker.",
        "Snapmaker Orca debe estar abierto en este equipo y con la sesión iniciada. Los controles de la impresora quedan desactivados, y U1 Control nunca ve ni guarda tu sesión de Snapmaker.",
        "Snapmaker Orca muss auf diesem Computer geöffnet und angemeldet sein. Die Druckersteuerung bleibt aus, und U1 Control sieht oder speichert deine Snapmaker-Anmeldung nie.",
        "Snapmaker Orca 必须在这台电脑上打开并已登录。打印机控制保持关闭，U1 Control 从不查看或保存你的 Snapmaker 登录信息。"),
    "Settings not saved: %s can't be read. Check its permissions and try again.": _m(
        "Configurações não salvas: não foi possível ler %s. Verifique as permissões do arquivo e tente de novo.",
        "Ajustes no guardados: no se puede leer %s. Revisa sus permisos y vuelve a intentarlo.",
        "Einstellungen nicht gespeichert: %s kann nicht gelesen werden. Prüfe die Dateirechte und versuche es erneut.",
        "设置未保存：无法读取 %s。请检查文件权限后重试。"),
    "AI control was not changed": _m(
        "o controle por IA não foi alterado",
        "el control por IA no se cambió",
        "die KI-Steuerung wurde nicht geändert",
        "AI 控制未更改"),
    "the printer list was not saved: it is not a valid list of printers": _m(
        "a lista de impressoras não foi salva: não é uma lista de impressoras válida",
        "la lista de impresoras no se guardó: no es una lista de impresoras válida",
        "die Druckerliste wurde nicht gespeichert: sie ist keine gültige Liste von Druckern",
        "打印机列表未保存：不是有效的打印机列表"),
    "the picked printer's toolheads weren't read yet; nothing was sent": _m(
        "as cabeças da impressora escolhida ainda não foram lidas; nada foi enviado",
        "aún no se leyeron los cabezales de la impresora elegida; no se envió nada",
        "die Werkzeugköpfe des gewählten Druckers wurden noch nicht gelesen; es wurde nichts gesendet",
        "尚未读取所选打印机的工具头；未发送任何内容"),
    "sent to %s, not started: OrcaSlicer doesn't say whether you chose Print or Send. Press Print next to it in "
    "U1 Control's Files. OrcaSlicer's own upload was stopped, so it reports this as an error.": _m(
        "enviado para %s, não iniciado: o OrcaSlicer não informa se você escolheu Imprimir ou Enviar. Clique em Imprimir ao "
        "lado dele em Arquivos no U1 Control. O envio do próprio OrcaSlicer foi interrompido, por isso ele mostra isto como erro.",
        "enviado a %s, sin iniciar: OrcaSlicer no indica si eligió Imprimir o Enviar. Pulse Imprimir junto a él "
        "en Archivos de U1 Control. Se detuvo la subida propia de OrcaSlicer, por eso lo muestra como un error.",
        "an %s gesendet, nicht gestartet: OrcaSlicer teilt nicht mit, ob Sie Drucken oder Senden gewählt haben. "
        "Klicken Sie daneben auf Drucken unter Dateien in U1 Control. Der eigene Upload von OrcaSlicer wurde gestoppt, daher meldet "
        "er dies als Fehler.",
        "已发送到 %s，未开始打印：OrcaSlicer 不会告知你选择的是打印还是发送。请在 U1 Control 的文件中点击它旁边的打印。"
        "OrcaSlicer 自身的上传已被停止，因此它将此显示为错误。"),
    "T%d changed after you chose the toolheads (%s); nothing was sent. Send again.": _m(
        "T%d mudou depois que você escolheu as cabeças (%s); nada foi enviado. Envie de novo.",
        "T%d cambió después de elegir los cabezales (%s); no se envió nada. Envíe de nuevo.",
        "T%d hat sich geändert, nachdem Sie die Werkzeugköpfe gewählt haben (%s); es wurde nichts gesendet. "
        "Senden Sie erneut.",
        "选择工具头之后 T%d 发生了变化（%s）；未发送任何内容。请重新发送。"),
    "Filament %d → T%d: toolhead is empty": _m(
        "Filamento %d → T%d: a cabeça está vazia", "Filamento %d → T%d: el cabezal está vacío",
        "Filament %d → T%d: Der Werkzeugkopf ist leer", "耗材丝 %d → T%d：工具头为空"),
    "Filament %d → T%d: the filament there is not named": _m(
        "Filamento %d → T%d: o filamento dessa cabeça não tem nome", "Filamento %d → T%d: el filamento de ese cabezal no tiene nombre",
        "Filament %d → T%d: Das Filament dort hat keinen Namen", "耗材丝 %d → T%d：该工具头中的耗材丝未命名"),
    "Filament %d (%s) → T%d loaded with %s": _m(
        "Filamento %d (%s) → T%d carregada com %s", "Filamento %d (%s) → T%d cargado con %s",
        "Filament %d (%s) → T%d ist mit %s geladen", "耗材丝 %d（%s）→ T%d 装的是 %s"),

    # ------------------------------------------------------------ U1 Control tab: selection and notices
    "the U1 did not answer in %d s": _m("a U1 não respondeu em %d s", "la U1 no respondió en %d s",
                                        "der U1 hat nicht innerhalb von %d s geantwortet", "U1 在 %d 秒内没有应答"),
    "Select a Snapmaker U1 printer, or set \"host\" in U1 Control's plugin config.": _m(
        "Selecione uma impressora Snapmaker U1 ou defina \"host\" na configuração do plugin U1 Control.",
        "Seleccione una impresora Snapmaker U1 o defina «host» en la configuración del plugin U1 Control.",
        "Wählen Sie einen Snapmaker-U1-Drucker oder legen Sie „host“ in der Plugin-Konfiguration von U1 Control fest.",
        "请选择一台 Snapmaker U1 打印机，或在 U1 Control 的插件配置中设置“host”。"),
    "The selected U1 has no address: click the Wi-Fi icon next to the printer and enter its IP.": _m(
        "A U1 selecionada não tem endereço: clique no ícone de Wi-Fi ao lado da impressora e informe o IP.",
        "La U1 seleccionada no tiene dirección: haga clic en el icono de Wi-Fi junto a la impresora e introduzca su IP.",
        "Der gewählte U1 hat keine Adresse: Klicken Sie auf das WLAN-Symbol neben dem Drucker und geben Sie die IP ein.",
        "所选的 U1 没有地址：请点击打印机旁的 Wi-Fi 图标并输入其 IP。"),
    "U1 Control's printer address added to %s, so OrcaSlicer's Print button can send to the U1; save the preset to keep it": _m(
        "Endereço da impressora do U1 Control adicionado a %s, para o botão Imprimir do OrcaSlicer enviar à U1; salve o perfil para manter",
        "Dirección de la impresora de U1 Control añadida a %s, para que el botón Imprimir de OrcaSlicer envíe a la U1; guarde el perfil para conservarla",
        "Die Druckeradresse aus U1 Control wurde zu %s hinzugefügt, damit die Drucken-Schaltfläche von OrcaSlicer an den U1 senden kann; speichern Sie das Profil, um sie zu behalten",
        "已将 U1 Control 的打印机地址添加到 %s，OrcaSlicer 的“打印”按钮即可发送到 U1；请保存预设以保留"),
    "OrcaSlicer's Print button stays greyed out (only Export G-code) until the U1 printer preset has an address: click the Wi-Fi icon next to the printer and enter %s": _m(
        "O botão Imprimir do OrcaSlicer fica cinza (só Exportar G-code) até o perfil da impressora U1 ter um endereço: clique no ícone de Wi-Fi ao lado da impressora e informe %s",
        "El botón Imprimir de OrcaSlicer queda en gris (solo Exportar G-code) hasta que el perfil de la impresora U1 tenga dirección: haga clic en el icono de Wi-Fi junto a la impresora e introduzca %s",
        "Die Drucken-Schaltfläche von OrcaSlicer bleibt grau (nur G-Code exportieren), bis das U1-Druckerprofil eine Adresse hat: Klicken Sie auf das WLAN-Symbol neben dem Drucker und geben Sie %s ein",
        "在 U1 打印机预设有地址之前，OrcaSlicer 的“打印”按钮保持灰色（只能导出 G-code）：请点击打印机旁的 Wi-Fi 图标并输入 %s"),
    'Filament %d was sliced for a %s nozzle; T%d has a %s nozzle': _m('O filamento %d foi fatiado para um bico %s; T%d tem um bico %s', 'El filamento %d se laminó para una boquilla %s; T%d tiene una boquilla %s', 'Filament %d wurde für eine %s-Düse geslict; T%d hat eine %s-Düse', '耗材 %d 按 %s 喷嘴切片；T%d 装的是 %s 喷嘴'),
    'Standard': _m('Padrão', 'Estándar', 'Standard', '标准'),
    'High Flow': _m('Alto fluxo', 'Alto flujo', 'High Flow', '高流量'),
    'T%d has no Spoolman spool': _m('T%d não tem bobina do Spoolman', 'T%d no tiene bobina de Spoolman', 'T%d hat keine Spoolman-Spule', 'T%d 没有绑定 Spoolman 耗材盘'),
    "the U1 didn't report T%d's pressure advance or nozzle": _m('a U1 não informou o pressure advance ou o bico de T%d', 'la U1 no informó el pressure advance o la boquilla de T%d', 'der U1 hat Pressure Advance oder Düse von T%d nicht gemeldet', 'U1 未报告 T%d 的压力提前或喷嘴'),
    "multiACE isn't ready (off, or swapping filament)": _m('o multiACE não está pronto (desligado ou trocando filamento)', 'multiACE no está listo (apagado o cambiando filamento)', 'multiACE ist nicht bereit (aus oder beim Filamentwechsel)', 'multiACE 未就绪（未启用或正在换料）'),
    "that filament unit can't dry": _m('essa unidade de filamento não seca', 'esa unidad de filamento no puede secar', 'diese Filament-Einheit kann nicht trocknen', '该耗材单元无法烘干'),
    "Spooler is keeping slots synced": _m(
        "O Spooler está mantendo os slots sincronizados", "Spooler mantiene las ranuras sincronizadas",
        "Spooler hält die Plätze synchron", "Spooler 正在保持槽位同步"),
    "No printer status yet; try again in a moment.": _m(
        "Ainda não há status da impressora; tente de novo em instantes.",
        "Aún no hay estado de la impresora; inténtelo de nuevo en un momento.",
        "Noch kein Druckerstatus; versuchen Sie es gleich noch einmal.", "尚无打印机状态；请稍后再试。"),
    "Couldn't update the project filaments": _m(
        "Não foi possível atualizar os filamentos do projeto",
        "No se pudieron actualizar los filamentos del proyecto",
        "Die Filamente des Projekts konnten nicht aktualisiert werden", "无法更新项目耗材丝"),
    "Another preset update is running; try again in a moment.": _m(
        "Outra atualização de perfil está em andamento; tente de novo em instantes.",
        "Hay otra actualización de perfil en curso; inténtelo de nuevo en un momento.",
        "Eine andere Profiländerung läuft noch; versuchen Sie es gleich noch einmal.",
        "另一项预设更新正在进行；请稍后再试。"),
    "T%d: no compatible user preset \"%s\" in OrcaSlicer, so the usual preset is used": _m(
        "T%d: não há perfil de usuário compatível “%s” no OrcaSlicer, então foi usado o perfil de sempre",
        "T%d: no hay ningún perfil de usuario compatible «%s» en OrcaSlicer, así que se usa el perfil habitual",
        "T%d: kein kompatibles Benutzerprofil „%s“ in OrcaSlicer, daher wird das übliche Profil verwendet",
        "T%d：OrcaSlicer 中没有兼容的用户预设“%s”，因此使用常规预设"),
    "T%d: several user presets match \"%s\" ignoring case; write the exact name. The usual preset is used": _m(
        "T%d: vários perfis de usuário correspondem a “%s” sem diferenciar maiúsculas; escreva o nome exato. Foi usado o perfil de sempre",
        "T%d: varios perfiles de usuario coinciden con «%s» sin distinguir mayúsculas; escriba el nombre exacto. Se usa el perfil habitual",
        "T%d: mehrere Benutzerprofile passen zu „%s“, wenn man Groß-/Kleinschreibung ignoriert; geben Sie den genauen Namen ein. Das übliche Profil wird verwendet",
        "T%d：有多个用户预设在忽略大小写时与“%s”匹配；请填写准确名称。将使用常规预设"),

    # ------------------------------------------------------------ helper scripts
    "Select your Snapmaker U1 printer and set its IP (Wi-Fi icon next to the printer).": _m(
        "Selecione sua impressora Snapmaker U1 e defina o IP (ícone de Wi-Fi ao lado da impressora).",
        "Seleccione su impresora Snapmaker U1 y defina su IP (icono de Wi-Fi junto a la impresora).",
        "Wählen Sie Ihren Snapmaker-U1-Drucker und legen Sie seine IP fest (WLAN-Symbol neben dem Drucker).",
        "请选择您的 Snapmaker U1 打印机并设置其 IP（打印机旁的 Wi-Fi 图标）。"),
    "Couldn't reach the U1: %s": _m("Não foi possível alcançar a U1: %s", "No se pudo conectar con la U1: %s",
                                    "Der U1 ist nicht erreichbar: %s", "无法连接 U1：%s"),
    "OrcaSlicer did not answer in time; try again": _m("O OrcaSlicer não respondeu a tempo; tente de novo",
                                                       "OrcaSlicer no respondió a tiempo; inténtelo de nuevo",
                                                       "OrcaSlicer hat nicht rechtzeitig geantwortet; versuchen Sie es erneut",
                                                       "OrcaSlicer 未及时响应；请重试"),
    "Works only in the U1 Control tab.": _m("Funciona só na aba U1 Control.", "Solo funciona en la pestaña U1 Control.",
                                            "Funktioniert nur im Tab U1 Control.", "仅在 U1 Control 标签页中可用。"),
    "U1 at %s (official firmware %s)": _m("U1 em %s (firmware oficial %s)", "U1 en %s (firmware oficial %s)",
                                          "U1 unter %s (offizielle Firmware %s)", "U1 位于 %s（官方固件 %s）"),
    "U1 at %s (Extended Firmware %s)": _m("U1 em %s (Extended Firmware %s)", "U1 en %s (Extended Firmware %s)",
                                          "U1 unter %s (Extended Firmware %s)", "U1 位于 %s（Extended Firmware %s）"),
    "empty": _m("vazia", "vacío", "leer", "空"),
    "not named": _m("sem nome", "sin nombre", "ohne Namen", "未命名"),
    "Select a Snapmaker U1 printer first.": _m(
        "Selecione primeiro uma impressora Snapmaker U1.", "Seleccione primero una impresora Snapmaker U1.",
        "Wählen Sie zuerst einen Snapmaker-U1-Drucker.", "请先选择一台 Snapmaker U1 打印机。"),
    "\"%s\" already matches Snapmaker Orca.": _m(
        "\"%s\" já corresponde ao Snapmaker Orca.", "«%s» ya coincide con Snapmaker Orca.",
        "„%s“ entspricht bereits Snapmaker Orca.", "“%s”已与 Snapmaker Orca 一致。"),
    "Change the process preset \"%s\" to Snapmaker Orca's U1 values?\n\n%s\n\n"
    "The preset stays unsaved until you save it.": _m(
        "Alterar o perfil de processo \"%s\" para os valores do Snapmaker Orca para a U1?\n\n%s\n\n"
        "O perfil fica sem salvar até você salvá-lo.",
        "¿Cambiar el perfil de proceso «%s» a los valores de Snapmaker Orca para la U1?\n\n%s\n\n"
        "El perfil queda sin guardar hasta que lo guarde.",
        "Das Prozessprofil „%s“ auf die U1-Werte von Snapmaker Orca umstellen?\n\n%s\n\n"
        "Das Profil bleibt ungespeichert, bis Sie es speichern.",
        "把工艺预设“%s”改为 Snapmaker Orca 的 U1 数值？\n\n%s\n\n在您保存之前，预设保持未保存状态。"),
    "No changes made.": _m("Nada foi alterado.", "No se hicieron cambios.", "Es wurde nichts geändert.", "未做任何更改。"),
    "Updated %d setting(s); save the preset to keep them.": _m(
        "%d ajuste(s) atualizado(s); salve o perfil para manter.",
        "%d ajuste(s) actualizado(s); guarde el perfil para conservarlos.",
        "%d Einstellung(en) geändert; speichern Sie das Profil, um sie zu behalten.",
        "已更新 %d 项设置；请保存预设以保留。"),

    # ------------------------------------------------------------ commands from the tab (service)
    "the selected printer changed; nothing was sent to it": _m(
        "a impressora selecionada mudou; nada foi enviado a ela",
        "la impresora seleccionada cambió; no se le envió nada",
        "der gewählte Drucker hat gewechselt; es wurde nichts an ihn gesendet", "所选打印机已更改；未向其发送任何内容"),
    "no U1 selected: choose a Snapmaker U1 printer with an address": _m(
        "nenhuma U1 selecionada: escolha uma impressora Snapmaker U1 com endereço",
        "ninguna U1 seleccionada: elija una impresora Snapmaker U1 con dirección",
        "kein U1 gewählt: Wählen Sie einen Snapmaker-U1-Drucker mit Adresse",
        "未选择 U1：请选择一台带地址的 Snapmaker U1 打印机"),
    "too many thumbnails waiting": _m("há miniaturas demais na fila", "hay demasiadas miniaturas en espera",
                                      "zu viele Vorschaubilder in der Warteschlange", "等待中的缩略图过多"),
    "that printer is not in the list": _m("essa impressora não está na lista", "esa impresora no está en la lista", "dieser Drucker ist nicht in der Liste",
                                            "该打印机不在列表中"),
    "unknown command %s": _m("comando desconhecido %s", "comando desconocido %s", "unbekannter Befehl %s", "未知命令 %s"),
    "%s failed: %s": _m("%s falhou: %s", "%s falló: %s", "%s fehlgeschlagen: %s", "%s 失败：%s"),
    "camera returned no image": _m("a câmera não devolveu imagem", "la cámara no devolvió ninguna imagen",
                                   "die Kamera hat kein Bild geliefert", "摄像头没有返回图像"),
    "no recent camera picture: start the camera first": _m(
        "não há imagem recente da câmera: inicie a câmera primeiro",
        "no hay imagen reciente de la cámara: inicie primero la cámara",
        "kein aktuelles Kamerabild: Starten Sie zuerst die Kamera", "没有最近的摄像头画面：请先启动摄像头"),
    "remote screen is off: turn on Remote Screen in Settings > Firmware": _m(
        "a tela remota está desligada: ligue Remote Screen em Ajustes > Firmware",
        "la pantalla remota está apagada: active Remote Screen en Ajustes > Firmware",
        "der Remote-Bildschirm ist aus: Schalten Sie Remote Screen unter Einstellungen > Firmware ein",
        "远程屏幕已关闭：请在 设置 > 固件 中开启 Remote Screen"),
    "T%d now uses Spoolman spool %s": _m(
        "T%d agora usa a bobina %s do Spoolman", "T%d usa ahora la bobina %s de Spoolman",
        "T%d verwendet jetzt die Spoolman-Spule %s", "T%d 现在使用 Spoolman 料盘 %s"),
    "T%d now shows that filament, but Spoolman did not record spool %s on T%d (%s); links reloaded from Spoolman": _m(
        "T%d já mostra esse filamento, mas o Spoolman não registrou a bobina %s em T%d (%s); vínculos recarregados "
        "do Spoolman",
        "T%d ya muestra ese filamento, pero Spoolman no registró la bobina %s en T%d (%s); asignaciones recargadas "
        "desde Spoolman",
        "T%d zeigt dieses Filament jetzt an, aber Spoolman hat die Spule %s an T%d nicht eingetragen (%s); "
        "Zuweisungen wurden aus Spoolman neu geladen",
        "T%d 已显示该耗材丝，但 Spoolman 未记录料盘 %s 在 T%d 上（%s）；已从 Spoolman 重新加载绑定"),
    "Spoolman did not record spool %s on T%d (%s); links reloaded from Spoolman": _m(
        "O Spoolman não registrou a bobina %s em T%d (%s); vínculos recarregados do Spoolman",
        "Spoolman no registró la bobina %s en T%d (%s); asignaciones recargadas desde Spoolman",
        "Spoolman hat die Spule %s an T%d nicht eingetragen (%s); Zuweisungen wurden aus Spoolman neu geladen",
        "Spoolman 未记录料盘 %s 在 T%d 上（%s）；已从 Spoolman 重新加载绑定"),
    "spool %s is linked to T%d, but spool %s still lists T%d in Spoolman (%s); clear its location there": _m(
        "a bobina %s está vinculada a T%d, mas a bobina %s ainda aparece em T%d no Spoolman (%s); "
        "limpe a localização dela lá",
        "la bobina %s está asignada a T%d, pero la bobina %s sigue figurando en T%d en Spoolman (%s); "
        "borre allí su ubicación",
        "Spule %s ist T%d zugewiesen, aber Spule %s steht in Spoolman noch auf T%d (%s); "
        "löschen Sie dort ihren Lagerort",
        "料盘 %s 已绑定到 T%d，但料盘 %s 在 Spoolman 中仍显示在 T%d（%s）；请在那里清除它的位置"),
    "empty command": _m("comando vazio", "comando vacío", "leerer Befehl", "命令为空"),
    "printer replies unavailable (%s)": _m(
        "respostas da impressora indisponíveis (%s)", "respuestas de la impresora no disponibles (%s)",
        "Antworten des Druckers nicht verfügbar (%s)", "无法获取打印机的回复（%s）"),
    "replies the printer logged since this command; other clients' messages can show up too": _m(
        "respostas que a impressora registrou desde este comando; mensagens de outros clientes também podem aparecer",
        "respuestas que la impresora registró desde este comando; también pueden aparecer mensajes de otros clientes",
        "Antworten, die der Drucker seit diesem Befehl protokolliert hat; Meldungen anderer Clients können auch erscheinen",
        "打印机自此命令以来记录的回复；也可能出现其他客户端的消息"),
    "unexpected gcode store answer": _m(
        "resposta inesperada do registro de G-code", "respuesta inesperada del registro de G-Code",
        "unerwartete Antwort des G-Code-Speichers", "G-code 记录返回了意外的应答"),
    "bad purifier mode": _m("modo de tampa superior inválido", "modo de cubierta superior no válido",
                            "ungültiger Modus der oberen Abdeckung", "顶盖模式无效"),
    "Unload when done is chosen for each print, per toolhead, in the U1 print setup pop-up": _m(
        "Descarregar ao terminar é escolhido a cada impressão, por cabeça, na janela de preparo da impressão na U1",
        "Descargar al terminar se elige en cada impresión, por cabezal, en la ventana de preparación de impresión de la U1",
        "Entladen nach dem Druck wird für jeden Druck je Werkzeugkopf im Fenster der U1-Druckvorbereitung gewählt",
        "“完成后退料”需在 U1 打印准备窗口中按每次打印、每个工具头选择"),
    "The exhaust fan stays off while the top cover recirculates (keep warm)": _m(
        "O exaustor fica desligado enquanto a tampa superior recircula o ar (manter aquecido)",
        "El extractor se queda apagado mientras la cubierta superior recircula el aire (mantener caliente)",
        "Der Abluftlüfter bleibt aus, solange die obere Abdeckung die Luft umwälzt (warm halten)",
        "顶盖内循环（保温）时排风扇保持关闭"),
    "nothing to change": _m("nada a alterar", "nada que cambiar", "nichts zu ändern", "没有可更改的内容"),
    "touch outside the screen": _m("toque fora da tela", "el toque está fuera de la pantalla",
                                   "Berührung außerhalb des Bildschirms", "点击位置超出屏幕"),
    "T%d is not on the carriage": _m("T%d não está no carro", "T%d no está en el carro", "T%d ist nicht auf dem Schlitten", "T%d 不在滑车上"),
    "the U1 is busy (%s)": _m("a U1 está ocupada (%s)", "la U1 está ocupada (%s)", "der U1 ist beschäftigt (%s)", "U1 正忙（%s）"),
    "unknown calibration": _m("calibração desconhecida", "calibración desconocida", "unbekannte Kalibrierung", "未知的校准"),
    "bad action": _m("ação inválida", "acción no válida", "ungültige Aktion", "操作无效"),
    "bad toolhead": _m("cabeça inválida", "cabezal no válido", "ungültiger Werkzeugkopf", "工具头无效"),
    "no toolhead chosen": _m("nenhuma cabeça escolhida", "ningún cabezal elegido", "kein Werkzeugkopf gewählt", "未选择工具头"),
    "%s out of range (0 to %d)": _m("%s fora do intervalo (0 a %d)", "%s fuera de rango (0 a %d)",
                                    "%s außerhalb des Bereichs (0 bis %d)", "%s 超出范围（0 至 %d）"),
    "the U1 has no such fan (%s)": _m("a U1 não tem esse ventilador (%s)", "la U1 no tiene ese ventilador (%s)",
                                      "der U1 hat diesen Lüfter nicht (%s)", "U1 没有这个风扇（%s）"),
    "unknown fan %r": _m("ventilador desconhecido: %r", "ventilador desconocido: %r", "unbekannter Lüfter: %r", "未知的风扇：%r"),
    "spool not found": _m("bobina não encontrada", "no se encontró la bobina",
                              "Spule nicht gefunden", "找不到料盘"),
    "this needs the U1 Extended Firmware (with Advanced Mode on)": _m(
        "isto precisa do U1 Extended Firmware (com o Advanced Mode ligado)",
        "esto requiere el U1 Extended Firmware (con Advanced Mode activado)",
        "dafür wird die U1 Extended Firmware benötigt (mit eingeschaltetem Advanced Mode)",
        "这需要 U1 Extended Firmware（并开启 Advanced Mode）"),
    "the U1 is busy (%s); changing %s restarts Klipper or reboots the printer, which would end the print. "
    "Try again once it has finished.": _m(
        "a U1 está ocupada (%s); alterar %s reinicia o Klipper ou a impressora, o que encerraria a impressão. "
        "Tente de novo quando ela terminar.",
        "la U1 está ocupada (%s); cambiar %s reinicia Klipper o la impresora, lo que terminaría la impresión. "
        "Inténtelo de nuevo cuando haya terminado.",
        "der U1 ist beschäftigt (%s); das Ändern von %s startet Klipper oder den Drucker neu und würde den Druck "
        "beenden. Versuchen Sie es erneut, wenn er fertig ist.",
        "U1 正忙（%s）；更改 %s 会重启 Klipper 或打印机，这将终止打印。请在打印完成后重试。"),
    "the U1 is busy (%s); %s would end the print. Try again once it has finished.": _m(
        "a U1 está ocupada (%s); %s encerraria a impressão. Tente de novo quando ela terminar.",
        "la U1 está ocupada (%s); %s terminaría la impresión. Inténtelo de nuevo cuando haya terminado.",
        "der U1 ist beschäftigt (%s); %s würde den Druck beenden. Versuchen Sie es erneut, wenn er fertig ist.",
        "U1 正忙（%s）；%s 将终止打印。请在打印完成后重试。"),
    "T%d holds an RFID-tagged spool; confirm overwriting its tag data first": _m(
        "T%d tem uma bobina com etiqueta RFID; confirme antes a substituição dos dados da etiqueta",
        "T%d tiene una bobina con etiqueta RFID; confirme antes que se sobrescriban los datos de la etiqueta",
        "T%d enthält eine Spule mit RFID-Tag; bestätigen Sie zuerst das Überschreiben der Tag-Daten",
        "T%d 装有带 RFID 标签的料盘；请先确认覆盖其标签数据"),
    "… (more in the printer's console)": _m("… (mais no console da impressora)", "… (más en la consola de la impresora)",
                                            "… (mehr in der Konsole des Druckers)", "…（更多内容见打印机的控制台）"),

    # ------------------------------------------------------------ printer connection (Moonraker)
    "no printer address configured": _m("nenhum endereço de impressora configurado", "no hay dirección de impresora configurada",
                                        "keine Druckeradresse eingerichtet", "未配置打印机地址"),
    "can't read printer address %r": _m("não foi possível ler o endereço da impressora %r",
                                        "no se puede leer la dirección de la impresora %r",
                                        "die Druckeradresse %r ist nicht lesbar", "无法识别打印机地址 %r"),
    "printer response too large": _m("resposta da impressora grande demais", "respuesta de la impresora demasiado grande",
                                     "Antwort des Druckers zu groß", "打印机的应答过大"),
    "%s is larger than %s; nothing was saved": _m("%s é maior que %s; nada foi salvo", "%s supera los %s; no se guardó nada",
                                                  "%s ist größer als %s; nichts wurde gespeichert", "%s 大于 %s；未保存任何内容"),
    "the printer sent a broken answer (%s)": _m(
        "a impressora enviou uma resposta corrompida (%s)", "la impresora envió una respuesta dañada (%s)",
        "der Drucker hat eine fehlerhafte Antwort gesendet (%s)", "打印机发来的应答已损坏（%s）"),
    "download incomplete: %d of %s bytes": _m("download incompleto: %d de %s bytes", "descarga incompleta: %d de %s bytes",
                                              "Download unvollständig: %d von %s Bytes", "下载不完整：%d / %s 字节"),
    "Saved as %s: another printer already uses the name %s": _m(
        "Salva como %s: outra impressora já usa o nome %s", "Guardada como %s: otra impresora ya usa el nombre %s",
        "Als %s gespeichert: ein anderer Drucker verwendet bereits den Namen %s", "已保存为 %s：另一台打印机已在使用名称 %s"),
    "%s wasn't added: that address is already in the list": _m(
        "%s não foi adicionada: esse endereço já está na lista", "%s no se añadió: esa dirección ya está en la lista",
        "%s wurde nicht hinzugefügt: diese Adresse ist bereits in der Liste", "%s 未添加：该地址已在列表中"),
    "That printer is no longer in the list. Reopen Settings and try again": _m(
        "Essa impressora não está mais na lista. Reabra as Configurações e tente de novo", "Esa impresora ya no está en la lista. Vuelva a abrir Ajustes e inténtelo de nuevo",
        "Dieser Drucker ist nicht mehr in der Liste. Öffnen Sie die Einstellungen erneut und versuchen Sie es noch einmal", "该打印机已不在列表中。请重新打开设置后再试"),
    "Type the printer's IP address or network name": _m(
        "Digite o endereço IP ou o nome de rede da impressora", "Escriba la dirección IP o el nombre de red de la impresora",
        "Geben Sie die IP-Adresse oder den Netzwerknamen des Druckers ein", "请输入打印机的 IP 地址或网络名称"),
    "Another saved printer already has that address": _m(
        "Outra impressora salva já tem esse endereço", "Otra impresora guardada ya tiene esa dirección",
        "Ein anderer gespeicherter Drucker hat bereits diese Adresse", "另一台已保存的打印机已使用该地址"),
    "Another saved printer already has that name": _m(
        "Outra impressora salva já tem esse nome", "Otra impresora guardada ya tiene ese nombre",
        "Ein anderer gespeicherter Drucker hat bereits diesen Namen", "另一台已保存的打印机已使用该名称"),
    "the spool": _m("a bobina", "la bobina", "die Spule", "料盘"),
    "download failed: %s": _m("o download falhou: %s", "la descarga falló: %s", "Herunterladen fehlgeschlagen: %s", "下载失败：%s"),
    "upload failed: %s": _m("o envio falhou: %s", "la subida falló: %s", "Hochladen fehlgeschlagen: %s", "上传失败：%s"),
    "another device answers at the printer address. Check the address": _m(
        "outro aparelho responde no endereço da impressora. Confira o endereço",
        "otro dispositivo responde en la dirección de la impresora. Revise la dirección",
        "unter der Druckeradresse antwortet ein anderes Gerät. Prüfen Sie die Adresse",
        "打印机地址上应答的是另一台设备。请检查地址"),
    "the printer address wasn't found on the network. Check the address": _m(
        "o endereço da impressora não foi encontrado na rede. Confira o endereço",
        "la dirección de la impresora no se encontró en la red. Revise la dirección",
        "die Druckeradresse wurde im Netzwerk nicht gefunden. Prüfen Sie die Adresse",
        "在网络中找不到打印机地址。请检查地址"),
    "the connection was refused. Check the address, or wait until the printer has started": _m(
        "a conexão foi recusada. Confira o endereço ou espere a impressora terminar de ligar",
        "se rechazó la conexión. Revise la dirección o espere a que la impresora termine de arrancar",
        "die Verbindung wurde abgelehnt. Prüfen Sie die Adresse oder warten Sie, bis der Drucker gestartet ist",
        "连接被拒绝。请检查地址，或等待打印机启动完成"),
    "the connection timed out. Check that the printer is on and on the same network": _m(
        "a conexão expirou. Confira se a impressora está ligada e na mesma rede",
        "se agotó el tiempo de conexión. Compruebe que la impresora esté encendida y en la misma red",
        "die Verbindung hat das Zeitlimit überschritten. Prüfen Sie, ob der Drucker eingeschaltet und im selben Netzwerk ist",
        "连接超时。请确认打印机已开机并在同一网络中"),
    "the connection failed. Check that the printer is on and on the same network": _m(
        "a conexão falhou. Confira se a impressora está ligada e na mesma rede",
        "la conexión falló. Compruebe que la impresora esté encendida y en la misma red",
        "die Verbindung ist fehlgeschlagen. Prüfen Sie, ob der Drucker eingeschaltet und im selben Netzwerk ist",
        "连接失败。请确认打印机已开机并在同一网络中"),
    "waiting for your answer to OrcaSlicer's network permission for %s": _m("aguardando sua resposta ao pedido de permissão de rede do OrcaSlicer para %s",
             "esperando tu respuesta al permiso de red de OrcaSlicer para %s",
             "warte auf deine Antwort zur Netzwerkberechtigung von OrcaSlicer für %s",
             "正在等待你对 OrcaSlicer 网络权限（%s）的答复"),
    "websocket calls need plain http": _m(
        "chamadas por websocket precisam de http simples", "las llamadas por websocket necesitan http sin cifrar",
        "WebSocket-Aufrufe benötigen unverschlüsseltes http", "WebSocket 调用需要使用普通 http"),
    "printer refused the websocket": _m("a impressora recusou o websocket", "la impresora rechazó el websocket",
                                        "der Drucker hat den WebSocket abgelehnt", "打印机拒绝了 WebSocket 连接"),
    "bad websocket handshake": _m("handshake de websocket inválido", "negociación de websocket no válida",
                                  "fehlerhafter WebSocket-Handshake", "WebSocket 握手无效"),
    "websocket closed": _m("websocket fechado", "websocket cerrado", "WebSocket geschlossen", "WebSocket 已关闭"),
    "websocket message too large": _m("mensagem de websocket grande demais", "mensaje de websocket demasiado grande",
                                      "WebSocket-Nachricht zu groß", "WebSocket 消息过大"),
    "printer said: %s": _m("a impressora respondeu: %s", "la impresora respondió: %s", "Der Drucker meldet: %s", "打印机返回：%s"),
    "printer didn't answer %s": _m("a impressora não respondeu a %s", "la impresora no respondió a %s",
                                   "der Drucker hat auf %s nicht geantwortet", "打印机没有应答 %s"),
    "access denied (%s); set the API key in the printer connection settings": _m(
        "acesso negado (%s); defina a chave de API nos ajustes de conexão da impressora",
        "acceso denegado (%s); defina la clave API en los ajustes de conexión de la impresora",
        "Zugriff verweigert (%s); tragen Sie den API-Schlüssel in den Verbindungseinstellungen des Druckers ein",
        "访问被拒绝（%s）；请在打印机连接设置中填写 API 密钥"),

    # ------------------------------------------------------------ files and time-lapses
    "bad thumbnail path": _m("caminho de miniatura inválido", "ruta de miniatura no válida",
                             "ungültiger Pfad für das Vorschaubild", "缩略图路径无效"),
    "bad path %r": _m("caminho inválido %r", "ruta no válida %r", "ungültiger Pfad %r", "路径无效 %r"),
    "refusing to delete a file root": _m("uma pasta raiz não pode ser excluída", "una carpeta raíz no se puede borrar",
                                         "ein Stammordner kann nicht gelöscht werden", "不能删除根文件夹"),
    "refusing to move a file root": _m("uma pasta raiz não pode ser movida", "una carpeta raíz no se puede mover",
                                       "ein Stammordner kann nicht verschoben werden", "不能移动根文件夹"),
    "refusing to rename a file root": _m("uma pasta raiz não pode ser renomeada", "una carpeta raíz no se puede renombrar",
                                         "ein Stammordner kann nicht umbenannt werden", "不能重命名根文件夹"),
    "folder names use letters, digits, spaces, '-', '_' and '.'": _m(
        "nomes de pasta usam letras, dígitos, espaços, '-', '_' e '.'",
        "los nombres de carpeta usan letras, dígitos, espacios, '-', '_' y '.'",
        "Ordnernamen bestehen aus Buchstaben, Ziffern, Leerzeichen, '-', '_' und '.'",
        "文件夹名称只能使用字母、数字、空格、'-'、'_' 和 '.'"),
    "folders are listed from a file root": _m(
        "as pastas são listadas a partir de uma pasta raiz", "las carpetas se listan desde una carpeta raíz",
        "Ordner werden von einem Stammordner aus aufgelistet", "文件夹只能从根文件夹开始列出"),
    "files stay in their own root": _m("os arquivos ficam na própria pasta raiz", "los archivos se quedan en su propia carpeta raíz",
                                       "Dateien bleiben in ihrem eigenen Stammordner", "文件只能留在各自的根文件夹内"),
    "can't move a folder into itself": _m("uma pasta não pode ser movida para dentro dela mesma",
                                          "una carpeta no se puede mover dentro de sí misma",
                                          "ein Ordner kann nicht in sich selbst verschoben werden", "不能把文件夹移动到它自身之内"),
    "a name can't be empty, start with '.', be longer than %d characters or hold / \\ : * ? \" < > | "
    "or control characters": _m(
        "um nome não pode ser vazio, começar com '.', ter mais de %d caracteres nem conter / \\ : * ? \" < > | "
        "ou caracteres de controle",
        "un nombre no puede estar vacío, empezar por '.', tener más de %d caracteres ni contener / \\ : * ? \" < > | "
        "o caracteres de control",
        "ein Name darf nicht leer sein, nicht mit '.' beginnen, nicht länger als %d Zeichen sein und weder "
        "/ \\ : * ? \" < > | noch Steuerzeichen enthalten",
        "名称不能为空、不能以 '.' 开头、不能超过 %d 个字符，也不能包含 / \\ : * ? \" < > | 或控制字符"),
    "%s is no longer in %s; nothing was renamed": _m(
        "%s não está mais em %s; nada foi renomeado", "%s ya no está en %s; no se renombró nada",
        "%s ist nicht mehr in %s; es wurde nichts umbenannt", "%s 已不在 %s 中；未重命名任何内容"),
    "%s already has something named %s; nothing was renamed": _m(
        "%s já tem algo chamado %s; nada foi renomeado", "%s ya tiene algo llamado %s; no se renombró nada",
        "%s enthält bereits etwas mit dem Namen %s; es wurde nichts umbenannt", "%s 中已有名为 %s 的项目；未重命名任何内容"),
    "%s already has something named %s; nothing was moved": _m(
        "%s já tem algo chamado %s; nada foi movido", "%s ya tiene algo llamado %s; no se movió nada",
        "%s enthält bereits etwas mit dem Namen %s; es wurde nichts verschoben", "%s 中已有名为 %s 的项目；未移动任何内容"),
    "a print file keeps a G-code extension (.gcode, .gco or .g)": _m(
        "um arquivo de impressão mantém a extensão de G-code (.gcode, .gco ou .g)",
        "un archivo de impresión conserva una extensión de G-Code (.gcode, .gco o .g)",
        "eine Druckdatei behält eine G-Code-Endung (.gcode, .gco oder .g)",
        "打印文件必须保留 G-code 扩展名（.gcode、.gco 或 .g）"),
    "not a time-lapse picture: %r": _m("não é uma imagem de timelapse: %r", "no es una imagen de timelapse: %r",
                                       "kein Zeitraffer-Bild: %r", "不是延时摄影图片：%r"),
    "%s is not a JPEG picture": _m("%s não é uma imagem JPEG", "%s no es una imagen JPEG", "%s ist kein JPEG-Bild", "%s 不是 JPEG 图片"),
    "%s is not a time-lapse on the printer; nothing was deleted": _m(
        "%s não é um timelapse na impressora; nada foi excluído", "%s no es un timelapse de la impresora; no se borró nada",
        "%s ist kein Zeitraffer auf dem Drucker; es wurde nichts gelöscht", "%s 不是打印机上的延时摄影；未删除任何内容"),
    "download interrupted, partial file kept at %s (%s)": _m(
        "download interrompido, arquivo parcial mantido em %s (%s)",
        "descarga interrumpida, archivo parcial conservado en %s (%s)",
        "Herunterladen unterbrochen, die unvollständige Datei liegt unter %s (%s)",
        "下载中断，未完成的文件保留在 %s（%s）"),
    "download kept at %s: couldn't give it its final name (%s)": _m(
        "download mantido em %s: não foi possível dar o nome final (%s)",
        "descarga conservada en %s: no se le pudo dar su nombre final (%s)",
        "Download liegt unter %s: Der endgültige Name konnte nicht vergeben werden (%s)",
        "下载的文件保留在 %s：无法改为最终名称（%s）"),
    "too many files named %s in %s": _m("há arquivos demais chamados %s em %s", "hay demasiados archivos llamados %s en %s",
                                        "zu viele Dateien mit dem Namen %s in %s", "名为 %s 的文件过多（位于 %s）"),

    # ------------------------------------------------------------ Spoolman and Spooler's stock
    "Spoolman not configured: set its URL in u1control settings": _m(
        "Spoolman não configurado: defina a URL nos ajustes do u1control",
        "Spoolman no está configurado: defina su URL en los ajustes de u1control",
        "Spoolman ist nicht eingerichtet: Tragen Sie die URL in den Einstellungen von u1control ein",
        "未配置 Spoolman：请在 u1control 的设置中填写其 URL"),
    "another service answers at Spoolman's address": _m(
        "outro serviço responde no endereço do Spoolman", "otro servicio responde en la dirección de Spoolman",
        "unter der Adresse von Spoolman antwortet ein anderer Dienst", "Spoolman 的地址上应答的是另一个服务"),
    "Spoolman's address wasn't found on the network": _m(
        "o endereço do Spoolman não foi encontrado na rede", "la dirección de Spoolman no se encontró en la red",
        "die Adresse von Spoolman wurde im Netzwerk nicht gefunden", "在网络中找不到 Spoolman 的地址"),
    "Spoolman refused the connection": _m("o Spoolman recusou a conexão", "Spoolman rechazó la conexión",
                                          "Spoolman hat die Verbindung abgelehnt", "Spoolman 拒绝了连接"),
    "Spoolman didn't answer in time": _m("o Spoolman não respondeu a tempo", "Spoolman no respondió a tiempo",
                                         "Spoolman hat nicht rechtzeitig geantwortet", "Spoolman 未及时应答"),
    "Spoolman turned the request down": _m("o Spoolman recusou o pedido", "Spoolman rechazó la solicitud",
                                           "Spoolman hat die Anfrage abgelehnt", "Spoolman 拒绝了该请求"),
    "can't reach Spoolman": _m("não foi possível alcançar o Spoolman", "no se puede conectar con Spoolman",
                               "Spoolman ist nicht erreichbar", "无法连接 Spoolman"),
    "Spooler's stock list changed since this one was shown; nothing was written. Pick the spool again.": _m(
        "A lista de estoque do Spooler mudou desde que esta foi mostrada; nada foi gravado. Escolha a bobina de novo.",
        "La lista de inventario de Spooler cambió desde que se mostró esta; no se escribió nada. Elija la bobina de nuevo.",
        "Die Bestandsliste von Spooler hat sich geändert, seit diese angezeigt wurde; es wurde nichts geschrieben. "
        "Wählen Sie die Spule erneut.",
        "此列表显示之后 Spooler 的库存列表已更改；未写入任何内容。请重新选择料盘。"),
    "no spool chosen": _m("nenhuma bobina escolhida", "no se eligió ninguna bobina", "keine Spule gewählt", "未选择料盘"),
    "That spool is no longer in Spooler's stock list; nothing was written.": _m(
        "Essa bobina não está mais na lista de estoque do Spooler; nada foi gravado.",
        "Esa bobina ya no está en la lista de inventario de Spooler; no se escribió nada.",
        "Diese Spule steht nicht mehr in der Bestandsliste von Spooler; es wurde nichts geschrieben.",
        "该料盘已不在 Spooler 的库存列表中；未写入任何内容。"),
    "U1 Control's Spoolman (%s) isn't the one Spooler uses (%s); nothing was written. "
    "Set the same Spoolman address in both.": _m(
        "O Spoolman do U1 Control (%s) não é o que o Spooler usa (%s); nada foi gravado. "
        "Defina o mesmo endereço do Spoolman nos dois.",
        "El Spoolman de U1 Control (%s) no es el que usa Spooler (%s); no se escribió nada. "
        "Defina la misma dirección de Spoolman en ambos.",
        "Das Spoolman von U1 Control (%s) ist nicht das von Spooler (%s); es wurde nichts geschrieben. "
        "Tragen Sie in beiden dieselbe Spoolman-Adresse ein.",
        "U1 Control 使用的 Spoolman（%s）与 Spooler 使用的（%s）不同；未写入任何内容。请在两者中设置相同的 Spoolman 地址。"),
    "Spool %s isn't in the Spoolman U1 Control reaches; nothing was written. "
    "Do both plugins use the same Spoolman?": _m(
        "A bobina %s não está no Spoolman que o U1 Control alcança; nada foi gravado. "
        "Os dois plugins usam o mesmo Spoolman?",
        "La bobina %s no está en el Spoolman al que llega U1 Control; no se escribió nada. "
        "¿Usan ambos plugins el mismo Spoolman?",
        "Spule %s ist nicht in dem Spoolman, das U1 Control erreicht; es wurde nichts geschrieben. "
        "Verwenden beide Plugins dasselbe Spoolman?",
        "U1 Control 连接的 Spoolman 中没有料盘 %s；未写入任何内容。两个插件使用的是同一个 Spoolman 吗？"),
    "Spool %s holds another filament in the Spoolman U1 Control reaches than in Spooler's list; nothing was "
    "written. Do both plugins use the same Spoolman?": _m(
        "A bobina %s tem outro filamento no Spoolman que o U1 Control alcança do que na lista do Spooler; nada foi "
        "gravado. Os dois plugins usam o mesmo Spoolman?",
        "La bobina %s tiene otro filamento en el Spoolman al que llega U1 Control que en la lista de Spooler; no se "
        "escribió nada. ¿Usan ambos plugins el mismo Spoolman?",
        "Spule %s hat in dem Spoolman, das U1 Control erreicht, ein anderes Filament als in der Liste von Spooler; "
        "es wurde nichts geschrieben. Verwenden beide Plugins dasselbe Spoolman?",
        "料盘 %s 在 U1 Control 连接的 Spoolman 中的耗材丝与 Spooler 列表中的不同；未写入任何内容。"
        "两个插件使用的是同一个 Spoolman 吗？"),
    "Spooler is running in this OrcaSlicer.": _m(
        "O Spooler está em execução neste OrcaSlicer.", "Spooler se está ejecutando en este OrcaSlicer.",
        "Spooler läuft in diesem OrcaSlicer.", "Spooler 正在此 OrcaSlicer 中运行。"),
    "Spooler isn't running in this OrcaSlicer.": _m(
        "O Spooler não está em execução neste OrcaSlicer.", "Spooler no se está ejecutando en este OrcaSlicer.",
        "Spooler läuft nicht in diesem OrcaSlicer.", "Spooler 未在此 OrcaSlicer 中运行。"),
    "Spooler was unloaded or disabled.": _m(
        "O Spooler foi descarregado ou desativado.", "Spooler se descargó o se desactivó.",
        "Spooler wurde entladen oder deaktiviert.", "Spooler 已被卸载或禁用。"),
    "Spooler stopped answering.": _m("O Spooler parou de responder.", "Spooler dejó de responder.",
                                     "Spooler antwortet nicht mehr.", "Spooler 已停止应答。"),
    "Spooler is running in another OrcaSlicer window, not this one.": _m(
        "O Spooler está em execução em outra janela do OrcaSlicer, não nesta.",
        "Spooler se está ejecutando en otra ventana de OrcaSlicer, no en esta.",
        "Spooler läuft in einem anderen OrcaSlicer-Fenster, nicht in diesem.",
        "Spooler 正在另一个 OrcaSlicer 窗口中运行，而不是此窗口。"),
    "This Spooler version can't share its stock with U1 Control.": _m(
        "Esta versão do Spooler não consegue compartilhar o estoque com o U1 Control.",
        "Esta versión de Spooler no puede compartir su inventario con U1 Control.",
        "Diese Spooler-Version kann ihren Bestand nicht mit U1 Control teilen.",
        "此版本的 Spooler 无法与 U1 Control 共享库存。"),
    "not a presence file": _m("não é um arquivo de presença", "no es un archivo de presencia",
                              "keine Präsenzdatei", "不是在线状态文件"),
    "presence version %r": _m("versão de presença %r", "versión de presencia %r", "Präsenzversion %r", "在线状态版本 %r"),
    "presence without ts or session": _m("presença sem ts ou sessão", "presencia sin ts ni sesión",
                                         "Präsenz ohne ts oder Sitzung", "在线状态缺少 ts 或会话"),
    "last seen %d s ago": _m("visto pela última vez há %d s", "visto por última vez hace %d s",
                             "zuletzt vor %d s gesehen", "上次出现在 %d 秒前"),
    "stock list version %r": _m("versão da lista de estoque %r", "versión de la lista de inventario %r",
                                "Version der Bestandsliste %r", "库存列表版本 %r"),

    # ------------------------------------------------------------ Extended Firmware settings
    "Firmware Config API not available": _m(
        "API do Firmware Config indisponível", "la API de Firmware Config no está disponible",
        "Firmware-Config-API nicht verfügbar", "Firmware Config API 不可用"),
    "invalid setting %r=%r": _m("ajuste inválido %r=%r", "ajuste no válido %r=%r", "ungültige Einstellung %r=%r", "设置无效 %r=%r"),
    "invalid inputs for %s": _m("entradas inválidas para %s", "entradas no válidas para %s",
                                "ungültige Eingaben für %s", "%s 的输入无效"),
    "unsupported action %r": _m("ação não suportada %r", "acción no compatible %r", "nicht unterstützte Aktion %r", "不支持的操作 %r"),
    "the printer didn't report how this ended; reload the settings to see what applied": _m(
        "a impressora não informou como isto terminou; recarregue os ajustes para ver o que foi aplicado",
        "la impresora no informó de cómo terminó esto; recargue los ajustes para ver qué se aplicó",
        "der Drucker hat nicht gemeldet, wie dies ausging; laden Sie die Einstellungen neu, um zu sehen, was gilt",
        "打印机没有报告此操作的结果；请重新加载设置查看已生效的内容"),
    "Apply this change?": _m("Aplicar esta alteração?", "¿Aplicar este cambio?", "Diese Änderung anwenden?", "应用此更改？"),
    "Firmware Config sent settings u1control can't read (%s)": _m(
        "o Firmware Config enviou ajustes que o u1control não consegue ler (%s)",
        "Firmware Config envió ajustes que u1control no puede leer (%s)",
        "Firmware Config hat Einstellungen gesendet, die u1control nicht lesen kann (%s)",
        "Firmware Config 发来的设置 u1control 无法读取（%s）"),

    # ------------------------------------------------------------ filament use (Spoolman ledger)
    "unreadable (%s)": _m("ilegível (%s)", "ilegible (%s)", "unlesbar (%s)", "无法读取（%s）"),
    "of an unknown format": _m("de um formato desconhecido", "de un formato desconocido",
                               "in einem unbekannten Format", "格式未知"),
    "%d unreadable job(s) in %s were skipped": _m(
        "%d impressão(ões) ilegível(is) em %s foi(ram) ignorada(s)", "se omitieron %d trabajo(s) ilegible(s) en %s",
        "%d unlesbare(r) Auftrag/Aufträge in %s wurde(n) übersprungen", "已跳过 %d 个无法读取的任务（位于 %s）"),
    "%d unreadable unconfirmed entry in %s were skipped; check Spoolman for prints that finished meanwhile": _m(
        "%d lançamento não confirmado ilegível em %s foi ignorado; confira no Spoolman as impressões que terminaram "
        "nesse meio-tempo",
        "se omitió %d entrada sin confirmar ilegible en %s; compruebe en Spoolman las impresiones que terminaron "
        "mientras tanto",
        "%d unlesbarer unbestätigter Eintrag in %s wurde übersprungen; prüfen Sie in Spoolman die Drucke, die "
        "inzwischen fertig wurden",
        "已跳过 %d 条无法读取的未确认记录（位于 %s）；请在 Spoolman 中检查此期间完成的打印"),
    "%d unreadable unconfirmed entries in %s were skipped; check Spoolman for prints that finished meanwhile": _m(
        "%d lançamentos não confirmados ilegíveis em %s foram ignorados; confira no Spoolman as impressões que "
        "terminaram nesse meio-tempo",
        "se omitieron %d entradas sin confirmar ilegibles en %s; compruebe en Spoolman las impresiones que "
        "terminaron mientras tanto",
        "%d unlesbare unbestätigte Einträge in %s wurden übersprungen; prüfen Sie in Spoolman die Drucke, die "
        "inzwischen fertig wurden",
        "已跳过 %d 条无法读取的未确认记录（位于 %s）；请在 Spoolman 中检查此期间完成的打印"),
    "the print ledger %s is %s and could not be moved aside (%s); it was not used": _m(
        "o registro de impressões %s é %s e não pôde ser posto de lado (%s); não foi usado",
        "el registro de impresiones %s es %s y no se pudo apartar (%s); no se usó",
        "das Druckprotokoll %s ist %s und konnte nicht beiseitegelegt werden (%s); es wurde nicht verwendet",
        "打印记录 %s %s，且无法移走（%s）；未使用该文件"),
    "the print ledger was %s; it was kept as %s and not used. Check Spoolman for prints that finished meanwhile.": _m(
        "o registro de impressões era %s; foi guardado como %s e não foi usado. Confira no Spoolman as impressões "
        "que terminaram nesse meio-tempo.",
        "el registro de impresiones era %s; se conservó como %s y no se usó. Compruebe en Spoolman las impresiones "
        "que terminaron mientras tanto.",
        "das Druckprotokoll war %s; es wurde als %s aufbewahrt und nicht verwendet. Prüfen Sie in Spoolman die "
        "Drucke, die inzwischen fertig wurden.",
        "打印记录%s；已另存为 %s，未使用。请在 Spoolman 中检查此期间完成的打印。"),
    "can't save the print ledger (%s); pending prints won't survive a restart": _m(
        "não consegue salvar o registro de impressões (%s); as impressões pendentes não sobrevivem a um reinício",
        "no se puede guardar el registro de impresiones (%s); las impresiones pendientes no sobrevivirán a un reinicio",
        "das Druckprotokoll kann nicht gespeichert werden (%s); ausstehende Drucke überstehen keinen Neustart",
        "无法保存打印记录（%s）；待处理的打印在重启后会丢失"),
    "That unconfirmed entry is no longer listed; nothing was changed.": _m(
        "Esse lançamento não confirmado não está mais na lista; nada foi alterado.",
        "Esa entrada sin confirmar ya no está en la lista; no se cambió nada.",
        "Dieser unbestätigte Eintrag steht nicht mehr in der Liste; es wurde nichts geändert.",
        "该未确认记录已不在列表中；未做任何更改。"),
    "U1 Control %s.": _m("O U1 Control %s.", "U1 Control %s.", "U1 Control %s.", "U1 Control %s。"),
    "Spoolman usage for %s not recorded: %s": _m(
        "Consumo de %s não lançado no Spoolman: %s", "Uso de %s no registrado en Spoolman: %s",
        "Verbrauch für %s nicht in Spoolman eingetragen: %s", "%s 的用量未记入 Spoolman：%s"),
    "%s was printing before OrcaSlicer closed and u1control didn't see how it ended, so its filament use was not "
    "recorded. Check Spoolman.": _m(
        "%s estava imprimindo antes de o OrcaSlicer fechar e o u1control não viu como terminou, então o consumo de "
        "filamento não foi lançado. Confira o Spoolman.",
        "%s se estaba imprimiendo antes de cerrarse OrcaSlicer y u1control no vio cómo terminó, así que su uso de "
        "filamento no se registró. Compruebe Spoolman.",
        "%s wurde noch gedruckt, als OrcaSlicer geschlossen wurde, und u1control hat das Ende nicht beobachtet; der "
        "Filamentverbrauch wurde daher nicht eingetragen. Prüfen Sie Spoolman.",
        "OrcaSlicer 关闭前 %s 正在打印，u1control 未看到其结果，因此未记录它的耗材丝用量。请检查 Spoolman。"),
    "%s finished, but u1control never saw it printing, so its filament use was not recorded. Check Spoolman.": _m(
        "%s terminou, mas o u1control nunca a viu imprimindo, então o consumo de filamento não foi lançado. "
        "Confira o Spoolman.",
        "%s terminó, pero u1control nunca la vio imprimiéndose, así que su uso de filamento no se registró. "
        "Compruebe Spoolman.",
        "%s wurde fertig, aber u1control hat den Druck nie beobachtet; der Filamentverbrauch wurde daher nicht "
        "eingetragen. Prüfen Sie Spoolman.",
        "%s 已完成，但 u1control 从未看到它在打印，因此未记录它的耗材丝用量。请检查 Spoolman。"),
    "%s was cancelled or failed; its filament use was not recorded.": _m(
        "%s foi cancelada ou falhou; o consumo de filamento não foi lançado.",
        "%s se canceló o falló; su uso de filamento no se registró.",
        "%s wurde abgebrochen oder ist fehlgeschlagen; der Filamentverbrauch wurde nicht eingetragen.",
        "%s 已取消或失败；未记录它的耗材丝用量。"),
    "This U1's spools now have their own Spoolman location: %s": _m(
        "As bobinas desta U1 agora têm a própria localização no Spoolman: %s",
        "Las bobinas de esta U1 ahora tienen su propia ubicación en Spoolman: %s",
        "Die Spulen dieses U1 haben jetzt einen eigenen Spoolman-Ort: %s",
        "这台 U1 的料盘现在有自己的 Spoolman 位置：%s"),
    "Spoolman usage for %s was not recorded: it waited three days for Spoolman or for that U1 to be chosen again. Check Spoolman.": _m(
        "O consumo de %s não foi lançado no Spoolman: esperou três dias pelo Spoolman ou que essa U1 fosse escolhida "
        "de novo. Confira o Spoolman.",
        "El uso de %s no se registró en Spoolman: esperó tres días a Spoolman o a que se volviera a elegir esa U1. "
        "Revisa Spoolman.",
        "Der Verbrauch für %s wurde nicht in Spoolman eingetragen: Er wartete drei Tage auf Spoolman oder darauf, dass "
        "dieser U1 wieder gewählt wird. Prüfe Spoolman.",
        "%s 的用量未记入 Spoolman：已等待 Spoolman 或重新选择该 U1 三天。请检查 Spoolman。"),
    "u1control stopped waiting for %s to finish; its filament use was not recorded.": _m(
        "o u1control parou de esperar %s terminar; o consumo de filamento não foi lançado.",
        "u1control dejó de esperar a que %s terminara; su uso de filamento no se registró.",
        "u1control wartet nicht länger auf das Ende von %s; der Filamentverbrauch wurde nicht eingetragen.",
        "u1control 已停止等待 %s 完成；未记录它的耗材丝用量。"),
    "Spoolman usage for %s waits for a retry: %s": _m(
        "O lançamento de %s no Spoolman aguarda nova tentativa: %s",
        "El registro de %s en Spoolman espera un reintento: %s",
        "Der Spoolman-Eintrag für %s wartet auf einen neuen Versuch: %s", "%s 的 Spoolman 用量等待重试：%s"),
    "Spoolman usage for %s waits: %s.": _m(
        "O lançamento de %s no Spoolman aguarda: %s.", "El registro de %s en Spoolman espera: %s.",
        "Der Spoolman-Eintrag für %s wartet: %s.", "%s 的 Spoolman 用量正在等待：%s。"),
    "Spoolman may not have recorded %s g on %s (T%d): %s. Check that spool before adding it by hand; "
    "u1control won't repeat it.": _m(
        "O Spoolman pode não ter lançado %s g em %s (T%d): %s. Confira essa bobina antes de lançar à mão; "
        "o u1control não vai repetir.",
        "Puede que Spoolman no haya registrado %s g en %s (T%d): %s. Compruebe esa bobina antes de "
        "añadirlo a mano; u1control no lo repetirá.",
        "Spoolman hat %s g auf %s (T%d) möglicherweise nicht eingetragen: %s. Prüfen Sie diese Spule, bevor "
        "Sie es von Hand nachtragen; u1control wiederholt es nicht.",
        "Spoolman 可能没有记录这 %s g（%s，T%d）：%s。手动补记前请先检查这个料盘；u1control 不会重复记录。"),
    "Spoolman updated with this print's filament use": _m(
        "Spoolman atualizado com o consumo de filamento desta impressão",
        "Spoolman actualizado con el uso de filamento de esta impresión",
        "Der Filamentverbrauch dieses Drucks wurde in Spoolman eingetragen", "已把本次打印的耗材丝用量更新到 Spoolman"),
    "No Spoolman spool was linked to %s; that filament use was not recorded.": _m(
        "Nenhuma bobina do Spoolman estava vinculada a %s; esse consumo de filamento não foi lançado.",
        "No había ninguna bobina de Spoolman asignada a %s; ese uso de filamento no se registró.",
        "%s war keine Spoolman-Spule zugewiesen; dieser Filamentverbrauch wurde nicht eingetragen.",
        "%s 未绑定 Spoolman 料盘；未记录这部分耗材丝用量。"),
    "can't tell yet whether the printer runs the Extended Firmware": _m(
        "ainda não dá para saber se a impressora usa o Extended Firmware",
        "aún no se puede saber si la impresora usa el Extended Firmware",
        "noch ist unklar, ob auf dem Drucker die Extended Firmware läuft", "尚无法判断打印机是否运行 Extended Firmware"),
    "can't tell yet whether the printer books Spoolman use itself": _m(
        "ainda não dá para saber se a própria impressora registra o consumo no Spoolman",
        "aún no se puede saber si la propia impresora registra el consumo en Spoolman",
        "noch ist unklar, ob der Drucker den Verbrauch selbst in Spoolman einträgt", "尚无法判断打印机是否会自行向 Spoolman 记录用量"),
    # ------------------------------------------------------------ print bridge (several U1s without printer agents)
    "OrcaSlicer's upload was not understood; send it again": _m(
        'o envio do OrcaSlicer não foi entendido; envie de novo',
        'no se entendió el envío de OrcaSlicer; envíelo de nuevo',
        'der Upload von OrcaSlicer wurde nicht verstanden; senden Sie erneut',
        '无法识别 OrcaSlicer 的上传；请重新发送'),
    'the U1 printer preset does not point at U1 Control: select the U1 printer again, then send again': _m(
        'o perfil de impressora da U1 não aponta para o U1 Control: selecione a impressora U1 de novo e envie outra vez',
        'el perfil de impresora de la U1 no apunta a U1 Control: vuelva a seleccionar la impresora U1 y envíe de nuevo',
        'das U1-Druckerprofil verweist nicht auf U1 Control: wählen Sie den U1-Drucker erneut und senden Sie noch einmal',
        'U1 打印机预设未指向 U1 Control：请重新选择 U1 打印机，然后再次发送'),
    'the file is too large to send': _m(
        'o arquivo é grande demais para enviar',
        'el archivo es demasiado grande para enviarlo',
        'die Datei ist zu groß zum Senden',
        '文件太大，无法发送'),
    'requests from web pages are not accepted': _m(
        'pedidos de páginas web não são aceitos',
        'no se aceptan peticiones de páginas web',
        'Anfragen von Webseiten werden nicht angenommen',
        '不接受来自网页的请求'),
    "U1 Control can't read the print bridge's key right now; send again in a moment": _m(
        "o U1 Control não consegue ler a chave da ponte de impressão agora; envie de novo daqui a pouco",
        "U1 Control no puede leer ahora la clave del puente de impresión; envíe de nuevo en un momento",
        "U1 Control kann den Schlüssel der Druckbrücke gerade nicht lesen; senden Sie gleich erneut",
        "U1 Control 暂时无法读取打印桥的密钥；请稍后再次发送"),
    "too many wrong API keys; U1 Control waits a minute: select the U1 printer again, then send again": _m(
        "chaves de API erradas demais; o U1 Control espera um minuto: escolha a impressora U1 de novo e envie de novo",
        "demasiadas claves de API incorrectas; U1 Control espera un minuto: vuelva a elegir la impresora U1 y envíe de nuevo",
        "zu viele falsche API-Schlüssel; U1 Control wartet eine Minute: wählen Sie den U1-Drucker erneut und senden Sie erneut",
        "错误的 API 密钥过多；U1 Control 将等待一分钟：请重新选择 U1 打印机，然后再次发送"),
    'too many uploads at once; wait a minute and send again': _m(
        'envios demais de uma vez; espere um minuto e envie de novo',
        'demasiados envíos a la vez; espere un minuto y envíe de nuevo',
        'zu viele Uploads auf einmal; warten Sie eine Minute und senden Sie erneut',
        '同时上传过多；请等一分钟再发送'),
    "U1 Control's print bridge is not running (%s), so Print and Send can't reach the U1; restart OrcaSlicer and allow its network access": _m(
        "a ponte de impressão do U1 Control não está rodando (%s), então Imprimir e Enviar não chegam à U1; reinicie o OrcaSlicer e permita o acesso à rede",
        "el puente de impresión de U1 Control no está funcionando (%s), así que Imprimir y Enviar no llegan a la U1; reinicie OrcaSlicer y permita el acceso a la red",
        "die Druckbrücke von U1 Control läuft nicht (%s), daher erreichen Drucken und Senden den U1 nicht; starten Sie OrcaSlicer neu und erlauben Sie den Netzwerkzugriff",
        "U1 Control 的打印桥未运行（%s），打印和发送无法到达 U1；请重启 OrcaSlicer 并允许其网络访问"),
    'sending failed; the OrcaSlicer log says why': _m(
        'o envio falhou; o log do OrcaSlicer diz por quê',
        'el envío falló; el registro de OrcaSlicer dice por qué',
        'das Senden ist fehlgeschlagen; das OrcaSlicer-Protokoll nennt den Grund',
        '发送失败；原因见 OrcaSlicer 日志'),
    '%s now sends through U1 Control, so Print and Send go to the U1 you pick in the print setup; save the preset to keep it': _m(
        '%s agora envia pelo U1 Control, então Imprimir e Enviar vão para a U1 que você escolher no preparo da impressão; salve o perfil para manter',
        '%s ahora envía a través de U1 Control, así que Imprimir y Enviar van a la U1 que elija en la preparación de la impresión; guarde el perfil para conservarlo',
        '%s sendet jetzt über U1 Control, daher gehen Drucken und Senden an den U1, den Sie in der Druckvorbereitung wählen; speichern Sie das Profil, um es zu behalten',
        '%s 现在通过 U1 Control 发送，打印和发送会送到您在打印准备中选择的 U1；保存预设以保留此设置'),
    '%s sends straight to your U1 again; save the preset to keep it': _m(
        '%s volta a enviar direto para a sua U1; salve o perfil para manter',
        '%s vuelve a enviar directamente a su U1; guarde el perfil para conservarlo',
        '%s sendet wieder direkt an Ihren U1; speichern Sie das Profil, um es zu behalten',
        '%s 重新直接发送到您的 U1；保存预设以保留此设置'),
    "To send to any of your U1s from OrcaSlicer, save a copy of the U1 printer preset and select it: U1 Control leaves OrcaSlicer's own presets as they are": _m(
        'Para enviar a qualquer uma das suas U1 pelo OrcaSlicer, salve uma cópia do perfil de impressora da U1 e selecione-a: o U1 Control não altera os perfis do próprio OrcaSlicer',
        'Para enviar a cualquiera de sus U1 desde OrcaSlicer, guarde una copia del perfil de impresora de la U1 y selecciónela: U1 Control no cambia los perfiles propios de OrcaSlicer',
        'Um aus OrcaSlicer an jeden Ihrer U1 zu senden, speichern Sie eine Kopie des U1-Druckerprofils und wählen Sie sie aus: U1 Control lässt die eigenen Profile von OrcaSlicer unverändert',
        '要从 OrcaSlicer 发送到任意一台 U1，请保存 U1 打印机预设的副本并选择它：U1 Control 不会改动 OrcaSlicer 自带的预设'),
    'the U1 picked in the print setup is no longer in Settings > Printers; send again': _m(
        'a U1 escolhida no preparo da impressão não está mais em Configurações > Impressoras; envie de novo',
        'la U1 elegida en la preparación de la impresión ya no está en Ajustes > Impresoras; envíe de nuevo',
        'der in der Druckvorbereitung gewählte U1 ist nicht mehr unter Einstellungen > Drucker; senden Sie erneut',
        '打印准备中选择的 U1 已不在 设置 > 打印机 中；请重新发送'),
    "%s is busy (%s): the file is sent and nothing is started; print it from Files when it is free": _m(
        "%s está ocupada (%s): o arquivo foi enviado e nada foi iniciado; imprima-o em Arquivos quando ela estiver livre",
        "%s está ocupada (%s): el archivo se envió y no se inició nada; imprímalo desde Archivos cuando esté libre",
        "%s ist beschäftigt (%s): Die Datei wurde gesendet, nichts wurde gestartet; drucken Sie sie unter Dateien, sobald er frei ist",
        "%s 正忙（%s）：文件已发送，未开始任何打印；空闲后可在“文件”中打印"),
    '%s did not answer; check that it is on, then send again': _m(
        '%s não respondeu; confira se está ligada e envie de novo',
        '%s no respondió; compruebe que esté encendida y envíe de nuevo',
        '%s hat nicht geantwortet; prüfen Sie, ob er eingeschaltet ist, und senden Sie erneut',
        '%s 没有响应；请确认它已开机，然后再发送'),
    "Settings not saved: another OrcaSlicer window is saving them. Try again.": _m(
        "Configurações não salvas: outra janela do OrcaSlicer está salvando-as. Tente de novo.",
        "Ajustes no guardados: otra ventana de OrcaSlicer los está guardando. Inténtalo de nuevo.",
        "Einstellungen nicht gespeichert: Ein anderes OrcaSlicer-Fenster speichert sie gerade. Bitte erneut versuchen.",
        "设置未保存：另一个 OrcaSlicer 窗口正在保存设置。请重试。"),
    '%s is busy (%s): OrcaSlicer sends the file now. If you chose Print, the printer decides whether it starts it; check Files when it is free': _m(
        '%s está ocupada (%s): o OrcaSlicer envia o arquivo agora. Se você escolheu Imprimir, a impressora decide se o inicia; confira Arquivos quando ela estiver livre',
        '%s está ocupada (%s): OrcaSlicer envía el archivo ahora. Si eligió Imprimir, la impresora decide si lo inicia; revise Archivos cuando esté libre',
        '%s ist beschäftigt (%s): OrcaSlicer sendet die Datei jetzt. Wenn Sie Drucken gewählt haben, entscheidet der Drucker, ob er sie startet; prüfen Sie Dateien, sobald er frei ist',
        '%s 正忙（%s）：OrcaSlicer 现在发送文件。如果您选择了打印，是否开始由打印机决定；空闲后请查看“文件”'),
    'another OrcaSlicer window keeps it': _m(
        'outra janela do OrcaSlicer o mantém',
        'otra ventana de OrcaSlicer lo mantiene',
        'ein anderes OrcaSlicer-Fenster verwaltet es',
        '另一个 OrcaSlicer 窗口正在使用它'),
    # ------------------------------------------------------------ finding U1s on the network
    'that U1 was not among the ones found; search again': _m(
        'essa U1 não estava entre as encontradas; procure de novo',
        'esa U1 no estaba entre las encontradas; busque de nuevo',
        'dieser U1 war nicht unter den gefundenen; suchen Sie erneut',
        '该 U1 不在找到的打印机中；请重新搜索'),
    ("%s answers at %s, not at its saved address %s. Move it there? It has an API key, so U1 Control sends the key to the "
     "new address only after you accept."): _m(
        "%s responde em %s, não no endereço salvo %s. Mudar para lá? Ela tem uma chave de API, então o U1 Control só "
        "envia a chave ao novo endereço depois que você aceitar.",
        "%s responde en %s, no en su dirección guardada %s. ¿Cambiarla allí? Tiene una clave de API, así que U1 Control "
        "solo envía la clave a la dirección nueva después de que usted acepte.",
        "%s antwortet unter %s, nicht unter der gespeicherten Adresse %s. Dorthin umstellen? Er hat einen API-Schlüssel, "
        "daher sendet U1 Control den Schlüssel erst an die neue Adresse, nachdem Sie zugestimmt haben.",
        "%s 在 %s 响应，而不是在已保存的地址 %s。要改用新地址吗？它设有 API 密钥，因此 U1 Control 只会在你接受后才把密钥发送到新地址。"),
    "Accept": _m("Aceitar", "Aceptar", "Übernehmen", "接受"),
    "Ignore": _m("Ignorar", "Ignorar", "Ignorieren", "忽略"),
    'OrcaSlicer did not allow U1 Control to reach %s': _m(
        'o OrcaSlicer não permitiu que o U1 Control acesse %s',
        'OrcaSlicer no permitió que U1 Control acceda a %s',
        'OrcaSlicer hat U1 Control den Zugriff auf %s nicht erlaubt',
        'OrcaSlicer 未允许 U1 Control 访问 %s'),
    "OrcaSlicer did not allow U1 Control to search the network; search again to be asked again, or type the U1's address": _m(
        'o OrcaSlicer não permitiu que o U1 Control procure na rede; procure de novo para ser perguntado outra vez, ou digite o endereço da U1',
        'OrcaSlicer no permitió que U1 Control busque en la red; busque de nuevo para que se lo pregunte otra vez, o escriba la dirección de la U1',
        'OrcaSlicer hat U1 Control die Suche im Netzwerk nicht erlaubt; suchen Sie erneut, um wieder gefragt zu werden, oder geben Sie die Adresse des U1 ein',
        'OrcaSlicer 未允许 U1 Control 搜索网络；再次搜索可重新询问，或输入 U1 的地址'),
    "the U1 at %s asks for a login: type its API key (Moonraker's API key) and try again": _m(
        "a U1 em %s pede login: digite a chave de API dela (a chave de API do Moonraker) e tente de novo",
        "la U1 en %s pide inicio de sesión: escribe su clave de API (la clave de API de Moonraker) y vuelve a intentarlo",
        "der U1 unter %s verlangt eine Anmeldung: Geben Sie seinen API-Schlüssel (den API-Schlüssel von Moonraker) ein und versuchen Sie es erneut",
        "%s 上的 U1 需要登录：请输入它的 API 密钥（Moonraker 的 API 密钥）后重试"),
    'the device at %s is not a Snapmaker U1': _m(
        'o dispositivo em %s não é uma Snapmaker U1',
        'el dispositivo en %s no es una Snapmaker U1',
        'das Gerät unter %s ist kein Snapmaker U1',
        '%s 处的设备不是 Snapmaker U1'),
    "%s now sends to the U1's new network address; save the preset to keep it": _m(
        '%s agora envia para o novo endereço de rede da U1; salve o perfil para manter',
        '%s ahora envía a la nueva dirección de red de la U1; guarde el perfil para conservarlo',
        '%s sendet jetzt an die neue Netzwerkadresse des U1; speichern Sie das Profil, um das beizubehalten',
        '%s 现在发送到 U1 的新网络地址；保存预设以保留此更改'),
    # ------------------------------------------------------------ the setup guide (guide.py, wizard window)
    "Set up U1 Control": _m(
        "Configurar o U1 Control",
        "Configurar U1 Control",
        "U1 Control einrichten",
        "设置 U1 Control"),
    "Welcome": _m(
        "Boas-vindas",
        "Bienvenida",
        "Willkommen",
        "欢迎"),
    "U1 Control runs your Snapmaker U1 from OrcaSlicer over your local network: its status, camera, toolheads and files, and Print and Send from OrcaSlicer.": _m(
        "O U1 Control opera sua Snapmaker U1 pelo OrcaSlicer na sua rede local: status, câmera, cabeças e arquivos, e Imprimir e Enviar pelo OrcaSlicer.",
        "U1 Control maneja tu Snapmaker U1 desde OrcaSlicer por tu red local: su estado, cámara, cabezales y archivos, e Imprimir y Enviar desde OrcaSlicer.",
        "U1 Control steuert Ihren Snapmaker U1 aus OrcaSlicer über Ihr lokales Netzwerk: Status, Kamera, Druckköpfe und Dateien, dazu Drucken und Senden aus OrcaSlicer.",
        "U1 Control 通过局域网在 OrcaSlicer 中控制您的 Snapmaker U1：状态、摄像头、打印头和文件，以及从 OrcaSlicer 打印和发送。"),
    "Turn the U1 on and connect it to the same network as this computer first. This takes a minute.": _m(
        "Primeiro ligue a U1 e conecte-a à mesma rede deste computador. Leva um minuto.",
        "Primero enciende la U1 y conéctala a la misma red que este ordenador. Lleva un minuto.",
        "Schalten Sie den U1 zuerst ein und verbinden Sie ihn mit demselben Netzwerk wie diesen Computer. Das dauert eine Minute.",
        "请先打开 U1，并将其连接到与这台电脑相同的网络。只需一分钟。"),
    "Find your U1": _m(
        "Encontre sua U1",
        "Encuentra tu U1",
        "Ihren U1 finden",
        "查找您的 U1"),
    "The U1s on this network are listed. Pick yours, or type its address.": _m(
        "As U1 desta rede aparecem na lista. Escolha a sua ou digite o endereço dela.",
        "Se listan las U1 de esta red. Elige la tuya o escribe su dirección.",
        "Die U1 in diesem Netzwerk sind aufgelistet. Wählen Sie Ihren aus oder geben Sie seine Adresse ein.",
        "下面列出了此网络中的 U1。选择您的打印机，或输入其地址。"),
    "Printer address": _m(
        "Endereço da impressora",
        "Dirección de la impresora",
        "Druckeradresse",
        "打印机地址"),
    "Connection": _m(
        "Conexão",
        "Conexión",
        "Verbindung",
        "连接"),
    "U1 Control reads the U1's status and toolheads. Nothing on the printer changes.": _m(
        "O U1 Control lê o status e as cabeças da U1. Nada muda na impressora.",
        "U1 Control lee el estado y los cabezales de la U1. No cambia nada en la impresora.",
        "U1 Control liest Status und Druckköpfe des U1. Am Drucker ändert sich nichts.",
        "U1 Control 读取 U1 的状态和打印头。打印机上不会有任何更改。"),
    "Print and Send": _m(
        "Imprimir e Enviar",
        "Imprimir y Enviar",
        "Drucken und Senden",
        "打印和发送"),
    "OrcaSlicer's Print and Send reach the U1 through the U1 printer preset. When you select it, U1 Control fills in its address; with several U1s it sends through its print bridge, so you pick the U1 in the print setup. Save the preset then.": _m(
        "Imprimir e Enviar do OrcaSlicer chegam à U1 pelo perfil de impressora da U1. Ao selecioná-lo, o U1 Control preenche o endereço; com várias U1, envia pela sua ponte de impressão, e você escolhe a U1 no preparo da impressão. Depois salve o perfil.",
        "Imprimir y Enviar de OrcaSlicer llegan a la U1 a través del perfil de impresora de la U1. Al seleccionarlo, U1 Control rellena su dirección; con varias U1 envía por su puente de impresión, y eliges la U1 en la preparación de la impresión. Después guarda el perfil.",
        "Drucken und Senden von OrcaSlicer erreichen den U1 über das U1-Druckerprofil. Wenn Sie es auswählen, trägt U1 Control seine Adresse ein; bei mehreren U1 sendet es über seine Druckbrücke, und Sie wählen den U1 in der Druckvorbereitung. Speichern Sie dann das Profil.",
        "OrcaSlicer 的打印和发送通过 U1 打印机预设到达 U1。选择该预设时，U1 Control 会填入其地址；有多台 U1 时，它通过自己的打印桥发送，您可以在打印准备中选择 U1。然后保存预设。"),
    "Spools": _m(
        "Carretéis",
        "Bobinas",
        "Spulen",
        "料盘"),
    "Spooler shows your Spoolman spools and links them to the toolheads. To use Spoolman without it, set its address in U1 Control's Settings.": _m(
        "O Spooler mostra seus carretéis do Spoolman e os vincula às cabeças. Para usar o Spoolman sem ele, defina o endereço nas Configurações do U1 Control.",
        "Spooler muestra tus bobinas de Spoolman y las vincula a los cabezales. Para usar Spoolman sin él, pon su dirección en los Ajustes de U1 Control.",
        "Spooler zeigt Ihre Spoolman-Spulen und verknüpft sie mit den Druckköpfen. Um Spoolman ohne ihn zu nutzen, tragen Sie seine Adresse in den Einstellungen von U1 Control ein.",
        "Spooler 显示您的 Spoolman 料盘并将其关联到打印头。若不使用它而直接使用 Spoolman，请在 U1 Control 的设置中填写其地址。"),
    "All set": _m(
        "Tudo pronto",
        "Todo listo",
        "Alles bereit",
        "全部完成"),
    "Open the U1 Control tab to see your printer. You can change all of this later in Settings, and open this guide again there or from Plugins > Run.": _m(
        "Abra a aba U1 Control para ver sua impressora. Você pode mudar tudo isso depois nas Configurações e abrir este guia de novo ali ou em Plugins > Executar.",
        "Abre la pestaña U1 Control para ver tu impresora. Puedes cambiar todo esto luego en Ajustes y volver a abrir esta guía allí o desde Plugins > Ejecutar.",
        "Öffnen Sie den Tab U1 Control, um Ihren Drucker zu sehen. All das können Sie später in den Einstellungen ändern und diesen Assistenten dort oder über Plugins > Ausführen erneut öffnen.",
        "打开 U1 Control 标签页即可查看您的打印机。以后可以在设置中更改这些内容，并可在那里或通过 插件 > 运行 再次打开本向导。"),
    "No U1 answered. Check that it is on and on this network, or type its address.": _m(
        "Nenhuma U1 respondeu. Confira se ela está ligada e nesta rede, ou digite o endereço dela.",
        "Ninguna U1 respondió. Comprueba que esté encendida y en esta red, o escribe su dirección.",
        "Kein U1 hat geantwortet. Prüfen Sie, ob er eingeschaltet und in diesem Netzwerk ist, oder geben Sie seine Adresse ein.",
        "没有 U1 响应。请检查它是否已开机并在此网络中，或输入其地址。"),
    "No printer chosen yet.": _m(
        "Nenhuma impressora escolhida ainda.",
        "Aún no se eligió ninguna impresora.",
        "Noch kein Drucker gewählt.",
        "尚未选择打印机。"),
    "Printer": _m(
        "Impressora",
        "Impresora",
        "Drucker",
        "打印机"),
    "U1 at %s": _m(
        "U1 em %s",
        "U1 en %s",
        "U1 unter %s",
        "位于 %s 的 U1"),
    "Toolheads": _m(
        "Cabeças",
        "Cabezales",
        "Druckköpfe",
        "打印头"),
    "U1 printer preset": _m(
        "Perfil de impressora da U1",
        "Perfil de impresora de la U1",
        "U1-Druckerprofil",
        "U1 打印机预设"),
    "U1 Control fills in its address when you select it.": _m(
        "O U1 Control preenche o endereço quando você o seleciona.",
        "U1 Control rellena su dirección cuando lo seleccionas.",
        "U1 Control trägt seine Adresse ein, wenn Sie es auswählen.",
        "选择该预设时，U1 Control 会填入其地址。"),
    "Expert mode: set the preset's address yourself, or turn on its automation in Settings.": _m(
        "Modo Especialista: defina você mesmo o endereço do perfil, ou ligue a automação dele nas Configurações.",
        "Modo Experto: pon tú la dirección del perfil, o activa su automatización en Ajustes.",
        "Expertenmodus: Tragen Sie die Adresse des Profils selbst ein oder schalten Sie seine Automatik in den Einstellungen ein.",
        "专家模式：请自行设置预设的地址，或在设置中开启相应的自动化。"),
    "Print bridge": _m(
        "Ponte de impressão",
        "Puente de impresión",
        "Druckbrücke",
        "打印桥"),
    "Running: you pick the U1 in the print setup.": _m(
        "Em execução: você escolhe a U1 no preparo da impressão.",
        "En marcha: eliges la U1 en la preparación de la impresión.",
        "Läuft: Sie wählen den U1 in der Druckvorbereitung.",
        "运行中：您可以在打印准备中选择 U1。"),
    "Not needed with one U1: Print and Send go straight to it.": _m(
        "Não é necessária com uma U1: Imprimir e Enviar vão direto para ela.",
        "No hace falta con una U1: Imprimir y Enviar van directo a ella.",
        "Bei einem U1 nicht nötig: Drucken und Senden gehen direkt an ihn.",
        "只有一台 U1 时不需要：打印和发送直接发往该打印机。"),
    "The setup guide is open.": _m(
        "O guia de configuração está aberto.",
        "La guía de configuración está abierta.",
        "Der Einrichtungsassistent ist offen.",
        "设置向导已打开。"),
    "the U1 still holds a toolhead map from a print that didn't start; restart the U1 (or start and cancel any print on it), then print again": _m(
        'a U1 ainda tem um mapa de cabeças de uma impressão que não começou; reinicie a U1 (ou inicie e cancele qualquer impressão nela) e imprima de novo',
        'la U1 aún tiene un mapa de cabezales de una impresión que no empezó; reinicie la U1 (o inicie y cancele cualquier impresión en ella) y vuelva a imprimir',
        'die U1 hat noch eine Druckkopf-Zuordnung von einem Druck, der nicht gestartet wurde; starten Sie die U1 neu (oder starten Sie einen beliebigen Druck darauf und brechen Sie ihn ab) und drucken Sie dann erneut',
        'U1 仍保留着一个未开始的打印的打印头映射；请重启 U1（或在其上启动并取消任意一次打印），然后再次打印'),
    "The setup guide is already open.": _m(
        "O guia de configuração já está aberto.",
        "La guía de configuración ya está abierta.",
        "Der Einrichtungsassistent ist schon offen.",
        "设置向导已经打开。"),
    # ------------------------------------------------------------ multiACE preflight (#225)
    'multiACE could not build a feasible loadout plan for all filaments': _m(
        'o multiACE não conseguiu montar um plano de carga viável para todos os filamentos',
        'multiACE no pudo armar un plan de carga viable para todos los filamentos',
        'multiACE konnte keinen machbaren Ladeplan für alle Filamente erstellen',
        'multiACE 无法为所有耗材丝生成可行的装载方案'),
    '%s: no unique spool available': _m(
        '%s: não há um carretel exclusivo disponível',
        '%s: no hay una bobina única disponible',
        '%s: keine eindeutige Spule verfügbar',
        '%s：没有可用的唯一料卷'),
    '%s (%s %s): %s match': _m(
        '%s (%s %s): correspondência %s',
        '%s (%s %s): coincidencia %s',
        '%s (%s %s): Übereinstimmung %s',
        '%s（%s %s）：%s 匹配'),
    '%s (%s): material mismatch with %s': _m(
        '%s (%s): material diferente de %s',
        '%s (%s): el material no coincide con %s',
        '%s (%s): Material passt nicht zu %s',
        '%s（%s）：材料与 %s 不符'),
    '%s (%s %s): colour mismatch with %s (ΔE %.1f)': _m(
        '%s (%s %s): cor diferente de %s (ΔE %.1f)',
        '%s (%s %s): el color no coincide con %s (ΔE %.1f)',
        '%s (%s %s): Farbe passt nicht zu %s (ΔE %.1f)',
        '%s（%s %s）：颜色与 %s 不符（ΔE %.1f）'),
    '%s: nozzle type %s ≠ %s on T%d': _m(
        '%s: tipo de bico %s ≠ %s no T%d',
        '%s: tipo de boquilla %s ≠ %s en el T%d',
        '%s: Düsentyp %s ≠ %s an T%d',
        '%s：喷嘴类型 %s ≠ %s（T%d）'),
    'Filament %d → T%d: sliced for a %s mm nozzle, %s mm fitted': _m(
        'Filamento %d → T%d: fatiado para um bico de %s mm, instalado um de %s mm',
        'Filamento %d → T%d: laminado para una boquilla de %s mm, montada una de %s mm',
        'Filament %d → T%d: für eine %s-mm-Düse geslict, eingebaut ist eine %s-mm-Düse',
        '耗材 %d → T%d：按 %s mm 喷嘴切片，实际安装的是 %s mm 喷嘴'),
    'not all filaments could be assigned to loaded spools': _m(
        'nem todos os filamentos puderam ser atribuídos a carretéis carregados',
        'no se pudieron asignar todos los filamentos a bobinas cargadas',
        'nicht alle Filamente konnten geladenen Spulen zugeordnet werden',
        '并非所有耗材丝都能分配到已装载的料卷'),
    'no filament assigned to an ACE slot': _m(
        'nenhum filamento atribuído a um slot do ACE',
        'ningún filamento asignado a una ranura del ACE',
        'kein Filament einem ACE-Steckplatz zugeordnet',
        '没有耗材丝分配到 ACE 槽位'),
    '%s (%s): ACE slot %d is empty': _m(
        '%s (%s): o slot %d do ACE está vazio',
        '%s (%s): la ranura %d del ACE está vacía',
        '%s (%s): ACE-Steckplatz %d ist leer',
        '%s（%s）：ACE 槽位 %d 为空'),
    '%s (%s): material mismatch with slot %d (%s)': _m(
        '%s (%s): material diferente do slot %d (%s)',
        '%s (%s): el material no coincide con la ranura %d (%s)',
        '%s (%s): Material passt nicht zu Steckplatz %d (%s)',
        '%s（%s）：材料与槽位 %d（%s）不符'),
    '%s (%s %s): colour mismatch with slot %d (%s, ΔE %.1f)': _m(
        '%s (%s %s): cor diferente do slot %d (%s, ΔE %.1f)',
        '%s (%s %s): el color no coincide con la ranura %d (%s, ΔE %.1f)',
        '%s (%s %s): Farbe passt nicht zu Steckplatz %d (%s, ΔE %.1f)',
        '%s（%s %s）：颜色与槽位 %d（%s，ΔE %.1f）不符'),
    'multiACE preflight: pick the spools': _m(
        'Preparo do multiACE: escolha os carretéis',
        'Preparación de multiACE: elija las bobinas',
        'multiACE-Vorbereitung: Spulen wählen',
        'multiACE 预检：选择料卷'),
    'spool picking was cancelled; nothing was started': _m(
        'a escolha dos carretéis foi cancelada; nada foi iniciado',
        'se canceló la elección de bobinas; no se inició nada',
        'die Spulenauswahl wurde abgebrochen; es wurde nichts gestartet',
        '已取消选择料卷；未启动任何操作'),
    'Cancel': _m(
        'Cancelar',
        'Cancelar',
        'Abbrechen',
        '取消'),
    'Apply': _m(
        'Aplicar',
        'Aplicar',
        'Übernehmen',
        '应用'),
    '-- pick a spool --': _m(
        '-- escolha um carretel --',
        '-- elija una bobina --',
        '-- Spule wählen --',
        '-- 选择料卷 --'),
    'Feeder': _m(
        'Alimentador',
        'Alimentador',
        'Zuführung',
        '送料器'),
    'material': _m(
        'material',
        'material',
        'Material',
        '材料'),
    'nozzle': _m(
        'bico',
        'boquilla',
        'Düse',
        '喷嘴'),
    'As loaded': _m(
        'Como carregado',
        'Como está cargado',
        'Wie geladen',
        '按当前装载'),
    'Optimize': _m(
        'Otimizar',
        'Optimizar',
        'Optimieren',
        '优化'),
    'Layer': _m(
        'Camada',
        'Capa',
        'Schicht',
        '按层'),
    'Color': _m(
        'Cor',
        'Color',
        'Farbe',
        '按颜色'),
    'Slicer': _m(
        'Fatiador',
        'Laminador',
        'Slicer',
        '切片设置'),
    "the spools weren't picked in time; nothing was started": _m(
        'os carretéis não foram escolhidos a tempo; nada foi iniciado',
        'las bobinas no se eligieron a tiempo; no se inició nada',
        'die Spulen wurden nicht rechtzeitig gewählt; es wurde nichts gestartet',
        '未及时选择料卷；未启动任何操作'),
    "the multiACE spool picker didn't open (OrcaSlicer was busy); nothing was started": _m(
        'o seletor de carretéis do multiACE não abriu (o OrcaSlicer estava ocupado); nada foi iniciado',
        'el selector de bobinas de multiACE no se abrió (OrcaSlicer estaba ocupado); no se inició nada',
        'die multiACE-Spulenauswahl hat sich nicht geöffnet (OrcaSlicer war beschäftigt); es wurde nichts gestartet',
        'multiACE 料卷选择窗口未打开（OrcaSlicer 正忙）；未启动任何操作'),
    'timeout (an upload from OrcaSlicer waits at most 4 minutes, spool picking included)': _m(
        'tempo esgotado (um envio do OrcaSlicer espera no máximo 4 minutos, incluindo a escolha dos carretéis)',
        'tiempo agotado (una subida desde OrcaSlicer espera como máximo 4 minutos, incluida la elección de bobinas)',
        'Zeitüberschreitung (ein Upload aus OrcaSlicer wartet höchstens 4 Minuten, die Spulenauswahl eingeschlossen)',
        '超时（OrcaSlicer 的上传最多等待 4 分钟，包括选择料卷的时间）'),
    'multiACE has no matching spool for every filament under the current tolerance; use manual selection or multiACE Preflight': _m(
        'o multiACE não tem um carretel correspondente para cada filamento com a tolerância atual; use a seleção manual ou o Preflight do multiACE',
        'multiACE no tiene una bobina que coincida con cada filamento con la tolerancia actual; use la selección manual o multiACE Preflight',
        'multiACE hat bei der aktuellen Toleranz nicht für jedes Filament eine passende Spule; nutzen Sie die manuelle Auswahl oder multiACE Preflight',
        '在当前容差下，multiACE 没有与每种耗材丝匹配的料卷；请使用手动选择或 multiACE Preflight'),
    'multiACE preflight': _m(
        'Preparo do multiACE',
        'Preparación de multiACE',
        'multiACE-Vorbereitung',
        'multiACE 预检'),
    'Prepare multiACE jobs automatically (experimental)': _m(
        'Preparar trabalhos do multiACE automaticamente (experimental)',
        'Preparar trabajos de multiACE automáticamente (experimental)',
        'multiACE-Aufträge automatisch vorbereiten (experimentell)',
        '自动准备 multiACE 任务（实验性）'),
    'Off by default. Supports head and multi modes. Requires multiACE 1.94+ with the return-only API.': _m(
        'Desativado por padrão. Funciona nos modos head e multi. Exige multiACE 1.94+ com a API de preparo sem início.',
        'Desactivado por defecto. Funciona en los modos head y multi. Requiere multiACE 1.94+ con la API de solo devolución.',
        'Standardmäßig aus. Unterstützt die Modi head und multi. Erfordert multiACE 1.94+ mit der Return-only-API.',
        '默认关闭。支持 head 和 multi 模式。需要带有仅返回 API 的 multiACE 1.94+。'),
    "Print prepares then starts; Send uploads the file as sliced. multiACE prepares the file through its return-only API. No printer-provided code runs in U1 Control. No U1 Control G-code edits are applied. Spool selection and colour tolerance are in Expert mode.": _m(
        'Imprimir prepara e depois inicia; Enviar envia o arquivo como foi fatiado. O multiACE prepara o arquivo pela API somente de retorno. Nenhum código fornecido pela impressora é executado no U1 Control. Nenhuma alteração de G-code do U1 Control é aplicada. A escolha dos carretéis e a tolerância de cor ficam no modo Especialista.',
        'Imprimir prepara y luego inicia; Enviar sube el archivo tal como se laminó. multiACE prepara el archivo mediante su API de solo devolución. U1 Control no ejecuta código proporcionado por la impresora. No se aplica ningún cambio de G-Code de U1 Control. La elección de bobinas y la tolerancia de color están en el modo Experto.',
        'Drucken bereitet vor und startet dann; Senden lädt die Datei unverändert aus dem Slicer hoch. multiACE bereitet die Datei über seine Return-only-API vor. In U1 Control wird kein vom Drucker gelieferter Code ausgeführt. Es werden keine G-Code-Änderungen von U1 Control angewendet. Spulenauswahl und Farbtoleranz finden Sie im Modus Experte.',
        '打印会先准备再开始；发送会上传原始切片文件。multiACE 通过仅返回 API 准备文件。U1 Control 不运行打印机提供的代码。不会应用 U1 Control 的 G-code 修改。料卷选择和颜色容差在专家模式中设置。'),
}

MESSAGES = {key: {**langs, **({"pl": PL[key]} if key in PL else {}), **({"cs": CS[key]} if key in CS else {})}
            for key, langs in MESSAGES.items()}

# Remote multiACE preflight texts.
MESSAGES.update({'multiACE 1.94 or newer with the return-only preflight API is required; nothing was started': {'pt-BR': 'É '
                                                                                                         'necessário '
                                                                                                         'multiACE '
                                                                                                         '1.94+ '
                                                                                                         'com '
                                                                                                         'API '
                                                                                                         'de '
                                                                                                         'preparo '
                                                                                                         'sem '
                                                                                                         'início; '
                                                                                                         'nada '
                                                                                                         'foi '
                                                                                                         'iniciado',
                                                                                                'es': 'Se '
                                                                                                      'requiere '
                                                                                                      'multiACE '
                                                                                                      '1.94+ '
                                                                                                      'con '
                                                                                                      'API '
                                                                                                      'sin '
                                                                                                      'inicio; '
                                                                                                      'no se '
                                                                                                      'inició '
                                                                                                      'nada',
                                                                                                'de': 'multiACE '
                                                                                                      '1.94+ '
                                                                                                      'mit '
                                                                                                      'Nur-Rückgabe-API '
                                                                                                      'erforderlich; '
                                                                                                      'nichts '
                                                                                                      'gestartet',
                                                                                                'zh-CN': '需要 '
                                                                                                         'multiACE '
                                                                                                         '1.94+ '
                                                                                                         '和仅返回预检 '
                                                                                                         'API；未启动任何操作',
                                                                                                'pl': 'Wymagany '
                                                                                                      'multiACE '
                                                                                                      '1.94+ '
                                                                                                      'z API '
                                                                                                      'bez '
                                                                                                      'startu; '
                                                                                                      'nic '
                                                                                                      'nie '
                                                                                                      'uruchomiono',
                                                                                                'cs': 'Je '
                                                                                                      'nutný '
                                                                                                      'multiACE '
                                                                                                      '1.94+ '
                                                                                                      's API '
                                                                                                      'bez '
                                                                                                      'spuštění; '
                                                                                                      'nic '
                                                                                                      'nebylo '
                                                                                                      'spuštěno'},
 'multiACE returned an incomplete or unsafe preflight answer; nothing was started': {'pt-BR': 'O multiACE '
                                                                                              'retornou um '
                                                                                              'preparo '
                                                                                              'incompleto ou '
                                                                                              'inseguro; '
                                                                                              'nada foi '
                                                                                              'iniciado',
                                                                                     'es': 'multiACE '
                                                                                           'devolvió una '
                                                                                           'preparación '
                                                                                           'incompleta o '
                                                                                           'insegura; no se '
                                                                                           'inició nada',
                                                                                     'de': 'multiACE meldet '
                                                                                           'unvollständige '
                                                                                           'oder unsichere '
                                                                                           'Vorbereitung; '
                                                                                           'nichts gestartet',
                                                                                     'zh-CN': 'multiACE '
                                                                                              '预检不完整或不安全；未启动任何操作',
                                                                                     'pl': 'multiACE zwrócił '
                                                                                           'niepełny lub '
                                                                                           'niebezpieczny '
                                                                                           'wynik; nic nie '
                                                                                           'uruchomiono',
                                                                                     'cs': 'multiACE vrátil '
                                                                                           'neúplný nebo '
                                                                                           'nebezpečný '
                                                                                           'výsledek; nic '
                                                                                           'nebylo spuštěno'},
 "multiACE's slots, wiring or nozzles changed; run print setup again; nothing was started": {'pt-BR': 'Os '
                                                                                                      'slots, '
                                                                                                      'conexões '
                                                                                                      'ou '
                                                                                                      'bicos '
                                                                                                      'mudaram; '
                                                                                                      'refaça '
                                                                                                      'o '
                                                                                                      'preparo; '
                                                                                                      'nada '
                                                                                                      'foi '
                                                                                                      'iniciado',
                                                                                             'es': 'Cambiaron '
                                                                                                   'las '
                                                                                                   'ranuras, '
                                                                                                   'conexiones '
                                                                                                   'o '
                                                                                                   'boquillas; '
                                                                                                   'repita '
                                                                                                   'la '
                                                                                                   'preparación; '
                                                                                                   'no se '
                                                                                                   'inició '
                                                                                                   'nada',
                                                                                             'de': 'Slots, '
                                                                                                   'Verkabelung '
                                                                                                   'oder '
                                                                                                   'Düsen '
                                                                                                   'geändert; '
                                                                                                   'Vorbereitung '
                                                                                                   'wiederholen; '
                                                                                                   'nichts '
                                                                                                   'gestartet',
                                                                                             'zh-CN': '槽位、接线或喷嘴已更改；请重新准备；未启动任何操作',
                                                                                             'pl': 'Zmieniły '
                                                                                                   'się '
                                                                                                   'sloty, '
                                                                                                   'przewody '
                                                                                                   'lub '
                                                                                                   'dysze; '
                                                                                                   'powtórz '
                                                                                                   'przygotowanie; '
                                                                                                   'nic nie '
                                                                                                   'uruchomiono',
                                                                                             'cs': 'Změnily '
                                                                                                   'se '
                                                                                                   'sloty, '
                                                                                                   'zapojení '
                                                                                                   'nebo '
                                                                                                   'trysky; '
                                                                                                   'zopakuj '
                                                                                                   'přípravu; '
                                                                                                   'nic '
                                                                                                   'nebylo '
                                                                                                   'spuštěno'},
 'multiACE has no exact material and colour match for every filament; use multiACE Preflight': {'pt-BR': 'Material '
                                                                                                         'e '
                                                                                                         'cor '
                                                                                                         'não '
                                                                                                         'correspondem '
                                                                                                         'exatamente '
                                                                                                         'a '
                                                                                                         'cada '
                                                                                                         'filamento; '
                                                                                                         'use '
                                                                                                         'o '
                                                                                                         'Preflight '
                                                                                                         'do '
                                                                                                         'multiACE',
                                                                                                'es': 'No '
                                                                                                      'hay '
                                                                                                      'material '
                                                                                                      'y '
                                                                                                      'color '
                                                                                                      'exactos '
                                                                                                      'para '
                                                                                                      'cada '
                                                                                                      'filamento; '
                                                                                                      'use '
                                                                                                      'multiACE '
                                                                                                      'Preflight',
                                                                                                'de': 'Nicht '
                                                                                                      'jedes '
                                                                                                      'Filament '
                                                                                                      'hat '
                                                                                                      'exaktes '
                                                                                                      'Material '
                                                                                                      'und '
                                                                                                      'Farbe; '
                                                                                                      'multiACE '
                                                                                                      'Preflight '
                                                                                                      'nutzen',
                                                                                                'zh-CN': '无法精确匹配每种耗材的材料和颜色；请使用 '
                                                                                                         'multiACE '
                                                                                                         'Preflight',
                                                                                                'pl': 'Brak '
                                                                                                      'dokładnego '
                                                                                                      'materiału '
                                                                                                      'i '
                                                                                                      'koloru '
                                                                                                      'dla '
                                                                                                      'każdego '
                                                                                                      'filamentu; '
                                                                                                      'użyj '
                                                                                                      'multiACE '
                                                                                                      'Preflight',
                                                                                                'cs': 'Chybí '
                                                                                                      'přesný '
                                                                                                      'materiál '
                                                                                                      'a '
                                                                                                      'barva '
                                                                                                      'pro '
                                                                                                      'každý '
                                                                                                      'filament; '
                                                                                                      'použij '
                                                                                                      'multiACE '
                                                                                                      'Preflight'},
 'multiACE preflight failed: %s; nothing was started': {'pt-BR': 'O preparo do multiACE falhou: %s; nada foi '
                                                                 'iniciado',
                                                        'es': 'Falló la preparación de multiACE: %s; no se '
                                                              'inició nada',
                                                        'de': 'multiACE-Vorbereitung fehlgeschlagen: %s; '
                                                              'nichts gestartet',
                                                        'zh-CN': 'multiACE 预检失败：%s；未启动任何操作',
                                                        'pl': 'Przygotowanie multiACE nie powiodło się: %s; '
                                                              'nic nie uruchomiono',
                                                        'cs': 'Příprava multiACE selhala: %s; nic nebylo '
                                                              'spuštěno'},
 "multiACE preflight cannot apply U1 Control's stored pressure advance or custom G-code changes": {'pt-BR': 'O '
                                                                                                            'preparo '
                                                                                                            'do '
                                                                                                            'multiACE '
                                                                                                            'não '
                                                                                                            'aplica '
                                                                                                            'pressure '
                                                                                                            'advance '
                                                                                                            'salvo '
                                                                                                            'nem '
                                                                                                            'G-code '
                                                                                                            'personalizado '
                                                                                                            'do '
                                                                                                            'U1 '
                                                                                                            'Control',
                                                                                                   'es': 'La '
                                                                                                         'preparación '
                                                                                                         'de '
                                                                                                         'multiACE '
                                                                                                         'no '
                                                                                                         'aplica '
                                                                                                         'pressure '
                                                                                                         'advance '
                                                                                                         'guardado '
                                                                                                         'ni '
                                                                                                         'G-code '
                                                                                                         'personalizado '
                                                                                                         'de '
                                                                                                         'U1 '
                                                                                                         'Control',
                                                                                                   'de': 'multiACE-Vorbereitung '
                                                                                                         'kann '
                                                                                                         'gespeichertes '
                                                                                                         'Pressure '
                                                                                                         'Advance '
                                                                                                         'oder '
                                                                                                         'eigenes '
                                                                                                         'U1-Control-G-Code '
                                                                                                         'nicht '
                                                                                                         'anwenden',
                                                                                                   'zh-CN': 'multiACE '
                                                                                                            '预检无法应用 '
                                                                                                            'U1 '
                                                                                                            'Control '
                                                                                                            '保存的压力提前或自定义 '
                                                                                                            'G-code',
                                                                                                   'pl': 'Przygotowanie '
                                                                                                         'multiACE '
                                                                                                         'nie '
                                                                                                         'stosuje '
                                                                                                         'zapisanego '
                                                                                                         'pressure '
                                                                                                         'advance '
                                                                                                         'ani '
                                                                                                         'własnego '
                                                                                                         'G-code '
                                                                                                         'U1 '
                                                                                                         'Control',
                                                                                                   'cs': 'Příprava '
                                                                                                         'multiACE '
                                                                                                         'nepoužije '
                                                                                                         'uložený '
                                                                                                         'pressure '
                                                                                                         'advance '
                                                                                                         'ani '
                                                                                                         'vlastní '
                                                                                                         'G-code '
                                                                                                         'U1 '
                                                                                                         'Control'},
 'multiACE head-mode preflight': {'pt-BR': 'Preparo do multiACE no modo head',
                                  'es': 'Preparación multiACE en modo head',
                                  'de': 'multiACE-Vorbereitung im Head-Modus',
                                  'zh-CN': 'multiACE head 模式预检',
                                  'pl': 'Przygotowanie multiACE w trybie head',
                                  'cs': 'Příprava multiACE v režimu head'},
 'Prepare head-mode jobs with multiACE (experimental)': {'pt-BR': 'Preparar trabalhos head com multiACE '
                                                                  '(experimental)',
                                                         'es': 'Preparar trabajos head con multiACE '
                                                               '(experimental)',
                                                         'de': 'Head-Aufträge mit multiACE vorbereiten '
                                                               '(experimentell)',
                                                         'zh-CN': '使用 multiACE 准备 head 任务（实验性）',
                                                         'pl': 'Przygotuj zadania head przez multiACE '
                                                               '(eksperymentalnie)',
                                                         'cs': 'Připrav úlohy head pomocí multiACE '
                                                               '(experimentální)'},
 'Off by default. Requires multiACE 1.94+ with the return-only API. Matching, initial loads and swaps stay with multiACE.': {'pt-BR': 'Desativado '
                                                                                                                                      'por '
                                                                                                                                      'padrão. '
                                                                                                                                      'Exige '
                                                                                                                                      'multiACE '
                                                                                                                                      '1.94+ '
                                                                                                                                      'com '
                                                                                                                                      'API '
                                                                                                                                      'sem '
                                                                                                                                      'início. '
                                                                                                                                      'O '
                                                                                                                                      'multiACE '
                                                                                                                                      'controla '
                                                                                                                                      'escolha, '
                                                                                                                                      'carga '
                                                                                                                                      'inicial '
                                                                                                                                      'e '
                                                                                                                                      'trocas.',
                                                                                                                             'es': 'Desactivado '
                                                                                                                                   'por '
                                                                                                                                   'defecto. '
                                                                                                                                   'Requiere '
                                                                                                                                   'multiACE '
                                                                                                                                   '1.94+ '
                                                                                                                                   'con '
                                                                                                                                   'API '
                                                                                                                                   'sin '
                                                                                                                                   'inicio. '
                                                                                                                                   'multiACE '
                                                                                                                                   'controla '
                                                                                                                                   'selección, '
                                                                                                                                   'carga '
                                                                                                                                   'y '
                                                                                                                                   'cambios.',
                                                                                                                             'de': 'Standardmäßig '
                                                                                                                                   'aus. '
                                                                                                                                   'Erfordert '
                                                                                                                                   'multiACE '
                                                                                                                                   '1.94+ '
                                                                                                                                   'mit '
                                                                                                                                   'Nur-Rückgabe-API. '
                                                                                                                                   'Zuordnung, '
                                                                                                                                   'Erstladung '
                                                                                                                                   'und '
                                                                                                                                   'Wechsel '
                                                                                                                                   'steuert '
                                                                                                                                   'multiACE.',
                                                                                                                             'zh-CN': '默认关闭。需要 '
                                                                                                                                      'multiACE '
                                                                                                                                      '1.94+ '
                                                                                                                                      '及仅返回 '
                                                                                                                                      'API。匹配、首次加载和切换由 '
                                                                                                                                      'multiACE '
                                                                                                                                      '控制。',
                                                                                                                             'pl': 'Domyślnie '
                                                                                                                                   'wyłączone. '
                                                                                                                                   'Wymaga '
                                                                                                                                   'multiACE '
                                                                                                                                   '1.94+ '
                                                                                                                                   'z '
                                                                                                                                   'API '
                                                                                                                                   'bez '
                                                                                                                                   'startu. '
                                                                                                                                   'Dobór, '
                                                                                                                                   'ładowanie '
                                                                                                                                   'i '
                                                                                                                                   'zmiany '
                                                                                                                                   'kontroluje '
                                                                                                                                   'multiACE.',
                                                                                                                             'cs': 'Ve '
                                                                                                                                   'výchozím '
                                                                                                                                   'stavu '
                                                                                                                                   'vypnuto. '
                                                                                                                                   'Vyžaduje '
                                                                                                                                   'multiACE '
                                                                                                                                   '1.94+ '
                                                                                                                                   's '
                                                                                                                                   'API '
                                                                                                                                   'bez '
                                                                                                                                   'spuštění. '
                                                                                                                                   'Přiřazení, '
                                                                                                                                   'načtení '
                                                                                                                                   'i '
                                                                                                                                   'výměny '
                                                                                                                                   'řídí '
                                                                                                                                   'multiACE.'},
 'Print prepares then starts; Send only stores the prepared file. If slots change later, run multiACE Preflight again. Exact material and colour matches only. No U1 Control G-code edits are applied.': {'pt-BR': 'Imprimir '
                                                                                                                                                                                                                   'prepara '
                                                                                                                                                                                                                   'e '
                                                                                                                                                                                                                   'inicia; '
                                                                                                                                                                                                                   'Enviar '
                                                                                                                                                                                                                   'só '
                                                                                                                                                                                                                   'salva '
                                                                                                                                                                                                                   'o '
                                                                                                                                                                                                                   'arquivo '
                                                                                                                                                                                                                   'preparado. '
                                                                                                                                                                                                                   'Se '
                                                                                                                                                                                                                   'os '
                                                                                                                                                                                                                   'slots '
                                                                                                                                                                                                                   'mudarem, '
                                                                                                                                                                                                                   'refaça '
                                                                                                                                                                                                                   'o '
                                                                                                                                                                                                                   'Preflight. '
                                                                                                                                                                                                                   'Apenas '
                                                                                                                                                                                                                   'material '
                                                                                                                                                                                                                   'e '
                                                                                                                                                                                                                   'cor '
                                                                                                                                                                                                                   'exatos. '
                                                                                                                                                                                                                   'Sem '
                                                                                                                                                                                                                   'edições '
                                                                                                                                                                                                                   'de '
                                                                                                                                                                                                                   'G-code '
                                                                                                                                                                                                                   'do '
                                                                                                                                                                                                                   'U1 '
                                                                                                                                                                                                                   'Control.',
                                                                                                                                                                                                          'es': 'Imprimir '
                                                                                                                                                                                                                'prepara '
                                                                                                                                                                                                                'e '
                                                                                                                                                                                                                'inicia; '
                                                                                                                                                                                                                'Enviar '
                                                                                                                                                                                                                'solo '
                                                                                                                                                                                                                'guarda '
                                                                                                                                                                                                                'el '
                                                                                                                                                                                                                'archivo. '
                                                                                                                                                                                                                'Si '
                                                                                                                                                                                                                'cambian '
                                                                                                                                                                                                                'las '
                                                                                                                                                                                                                'ranuras, '
                                                                                                                                                                                                                'repita '
                                                                                                                                                                                                                'el '
                                                                                                                                                                                                                'Preflight. '
                                                                                                                                                                                                                'Solo '
                                                                                                                                                                                                                'material '
                                                                                                                                                                                                                'y '
                                                                                                                                                                                                                'color '
                                                                                                                                                                                                                'exactos. '
                                                                                                                                                                                                                'Sin '
                                                                                                                                                                                                                'ediciones '
                                                                                                                                                                                                                'de '
                                                                                                                                                                                                                'G-code '
                                                                                                                                                                                                                'de '
                                                                                                                                                                                                                'U1 '
                                                                                                                                                                                                                'Control.',
                                                                                                                                                                                                          'de': 'Drucken '
                                                                                                                                                                                                                'bereitet '
                                                                                                                                                                                                                'vor '
                                                                                                                                                                                                                'und '
                                                                                                                                                                                                                'startet; '
                                                                                                                                                                                                                'Senden '
                                                                                                                                                                                                                'speichert '
                                                                                                                                                                                                                'nur. '
                                                                                                                                                                                                                'Nach '
                                                                                                                                                                                                                'Slotwechsel '
                                                                                                                                                                                                                'Preflight '
                                                                                                                                                                                                                'wiederholen. '
                                                                                                                                                                                                                'Nur '
                                                                                                                                                                                                                'exaktes '
                                                                                                                                                                                                                'Material '
                                                                                                                                                                                                                'und '
                                                                                                                                                                                                                'Farbe. '
                                                                                                                                                                                                                'Keine '
                                                                                                                                                                                                                'G-Code-Änderungen '
                                                                                                                                                                                                                'von '
                                                                                                                                                                                                                'U1 '
                                                                                                                                                                                                                'Control.',
                                                                                                                                                                                                          'zh-CN': '打印将准备并启动；发送仅保存准备好的文件。槽位更改后请重新预检。仅精确匹配材料和颜色。不应用 '
                                                                                                                                                                                                                   'U1 '
                                                                                                                                                                                                                   'Control '
                                                                                                                                                                                                                   '的 '
                                                                                                                                                                                                                   'G-code '
                                                                                                                                                                                                                   '修改。',
                                                                                                                                                                                                          'pl': 'Drukuj '
                                                                                                                                                                                                                'przygotowuje '
                                                                                                                                                                                                                'i '
                                                                                                                                                                                                                'uruchamia; '
                                                                                                                                                                                                                'Wyślij '
                                                                                                                                                                                                                'tylko '
                                                                                                                                                                                                                'zapisuje '
                                                                                                                                                                                                                'plik. '
                                                                                                                                                                                                                'Po '
                                                                                                                                                                                                                'zmianie '
                                                                                                                                                                                                                'slotów '
                                                                                                                                                                                                                'powtórz '
                                                                                                                                                                                                                'Preflight. '
                                                                                                                                                                                                                'Tylko '
                                                                                                                                                                                                                'dokładny '
                                                                                                                                                                                                                'materiał '
                                                                                                                                                                                                                'i '
                                                                                                                                                                                                                'kolor. '
                                                                                                                                                                                                                'Bez '
                                                                                                                                                                                                                'zmian '
                                                                                                                                                                                                                'G-code '
                                                                                                                                                                                                                'U1 '
                                                                                                                                                                                                                'Control.',
                                                                                                                                                                                                          'cs': 'Tisk '
                                                                                                                                                                                                                'připraví '
                                                                                                                                                                                                                'a '
                                                                                                                                                                                                                'spustí; '
                                                                                                                                                                                                                'Odeslat '
                                                                                                                                                                                                                'jen '
                                                                                                                                                                                                                'uloží '
                                                                                                                                                                                                                'soubor. '
                                                                                                                                                                                                                'Po '
                                                                                                                                                                                                                'změně '
                                                                                                                                                                                                                'slotů '
                                                                                                                                                                                                                'zopakuj '
                                                                                                                                                                                                                'Preflight. '
                                                                                                                                                                                                                'Jen '
                                                                                                                                                                                                                'přesný '
                                                                                                                                                                                                                'materiál '
                                                                                                                                                                                                                'a '
                                                                                                                                                                                                                'barva. '
                                                                                                                                                                                                                'Bez '
                                                                                                                                                                                                                'úprav '
                                                                                                                                                                                                                'G-code '
                                                                                                                                                                                                                'U1 '
                                                                                                                                                                                                                'Control.'},
 'For multiACE head preflight use the U1 Control print bridge or printer agent, then send again': {'pt-BR': 'Para '
                                                                                                            'preparar '
                                                                                                            'o '
                                                                                                            'modo '
                                                                                                            'head, '
                                                                                                            'use '
                                                                                                            'a '
                                                                                                            'ponte '
                                                                                                            'de '
                                                                                                            'impressão '
                                                                                                            'ou '
                                                                                                            'o '
                                                                                                            'agente '
                                                                                                            'do '
                                                                                                            'U1 '
                                                                                                            'Control '
                                                                                                            'e '
                                                                                                            'envie '
                                                                                                            'novamente',
                                                                                                   'es': 'Para '
                                                                                                         'preparar '
                                                                                                         'el '
                                                                                                         'modo '
                                                                                                         'head, '
                                                                                                         'use '
                                                                                                         'el '
                                                                                                         'puente '
                                                                                                         'o '
                                                                                                         'agente '
                                                                                                         'de '
                                                                                                         'U1 '
                                                                                                         'Control '
                                                                                                         'y '
                                                                                                         'reenvíe',
                                                                                                   'de': 'Für '
                                                                                                         'Head-Vorbereitung '
                                                                                                         'Druckbrücke '
                                                                                                         'oder '
                                                                                                         'Druckeragent '
                                                                                                         'von '
                                                                                                         'U1 '
                                                                                                         'Control '
                                                                                                         'nutzen '
                                                                                                         'und '
                                                                                                         'erneut '
                                                                                                         'senden',
                                                                                                   'zh-CN': '请使用 '
                                                                                                            'U1 '
                                                                                                            'Control '
                                                                                                            '打印桥接或打印机代理运行 '
                                                                                                            'head '
                                                                                                            '预检，然后重新发送',
                                                                                                   'pl': 'Do '
                                                                                                         'przygotowania '
                                                                                                         'head '
                                                                                                         'użyj '
                                                                                                         'mostka '
                                                                                                         'lub '
                                                                                                         'agenta '
                                                                                                         'U1 '
                                                                                                         'Control '
                                                                                                         'i '
                                                                                                         'wyślij '
                                                                                                         'ponownie',
                                                                                                   'cs': 'Pro '
                                                                                                         'přípravu '
                                                                                                         'head '
                                                                                                         'použij '
                                                                                                         'tiskový '
                                                                                                         'most '
                                                                                                         'nebo '
                                                                                                         'agenta '
                                                                                                         'U1 '
                                                                                                         'Control '
                                                                                                         'a '
                                                                                                         'odešli '
                                                                                                         'znovu'},
 'multiACE preflight is deferred to the upload; no filament was loaded and nothing started': {'pt-BR': 'O '
                                                                                                       'preparo '
                                                                                                       'do '
                                                                                                       'multiACE '
                                                                                                       'será '
                                                                                                       'feito '
                                                                                                       'no '
                                                                                                       'upload; '
                                                                                                       'nenhum '
                                                                                                       'filamento '
                                                                                                       'foi '
                                                                                                       'carregado '
                                                                                                       'e '
                                                                                                       'nada '
                                                                                                       'iniciou',
                                                                                              'es': 'La '
                                                                                                    'preparación '
                                                                                                    'de '
                                                                                                    'multiACE '
                                                                                                    'se hará '
                                                                                                    'al '
                                                                                                    'subir; '
                                                                                                    'no se '
                                                                                                    'cargó '
                                                                                                    'filamento '
                                                                                                    'ni se '
                                                                                                    'inició '
                                                                                                    'nada',
                                                                                              'de': 'multiACE-Vorbereitung '
                                                                                                    'erfolgt '
                                                                                                    'beim '
                                                                                                    'Hochladen; '
                                                                                                    'kein '
                                                                                                    'Filament '
                                                                                                    'geladen, '
                                                                                                    'nichts '
                                                                                                    'gestartet',
                                                                                              'zh-CN': 'multiACE '
                                                                                                       '预检将在上传时执行；未加载耗材或启动任何操作',
                                                                                              'pl': 'Przygotowanie '
                                                                                                    'multiACE '
                                                                                                    'nastąpi '
                                                                                                    'przy '
                                                                                                    'wysyłaniu; '
                                                                                                    'nie '
                                                                                                    'załadowano '
                                                                                                    'filamentu '
                                                                                                    'ani nic '
                                                                                                    'nie '
                                                                                                    'uruchomiono',
                                                                                              'cs': 'Příprava '
                                                                                                    'multiACE '
                                                                                                    'proběhne '
                                                                                                    'při '
                                                                                                    'nahrání; '
                                                                                                    'filament '
                                                                                                    'nebyl '
                                                                                                    'načten '
                                                                                                    'a nic '
                                                                                                    'nebylo '
                                                                                                    'spuštěno'}})

MESSAGES["invalid multiACE preparation metadata"] = {'pt-BR': 'metadados de preparo multiACE inválidos', 'es': 'metadatos de preparación multiACE no válidos', 'de': 'ungültige multiACE-Vorbereitungsmetadaten', 'zh-CN': 'multiACE preflight 元数据无效', 'pl': 'nieprawidłowe metadane przygotowania multiACE', 'cs': 'neplatná metadata přípravy multiACE'}

from i18n_text_cloud import CLOUD  # noqa: E402  (Snapmaker Cloud's own texts, kept apart)

MESSAGES.update({k: v for k, v in CLOUD.items() if k not in MESSAGES})

# Russian joins last, over every text above.
MESSAGES = {key: {**langs, **({"ru": RU[key]} if key in RU else {})} for key, langs in MESSAGES.items()}
