"""Snapmaker Cloud texts (snapid.py, cloudlink.py, snapcloud.TEXT), every language, joined into i18n_text.MESSAGES.
Same rules as i18n_text.py: German formal, Polish and Czech informal, placeholders in the same order."""


def _c(pt, es, de, zh, pl, cs):
    return {"pt-BR": pt, "es": es, "de": de, "zh-CN": zh, "pl": pl, "cs": cs}


CLOUD = {
    "Snapmaker didn't accept the sign-in: %s": _c(
        "A Snapmaker não aceitou o login: %s", "Snapmaker no aceptó el inicio de sesión: %s",
        "Snapmaker hat die Anmeldung nicht angenommen: %s", "Snapmaker 未接受登录：%s",
        "Snapmaker nie przyjął logowania: %s", "Snapmaker nepřijal přihlášení: %s"),
    "Signed out of Snapmaker: sign in again in Settings > Snapmaker Cloud.": _c(
        "Você saiu da conta Snapmaker: entre de novo em Configurações > Snapmaker Cloud.",
        "Se cerró la sesión de Snapmaker: vuelve a iniciarla en Ajustes > Snapmaker Cloud.",
        "Von Snapmaker abgemeldet: Melden Sie sich unter Einstellungen > Snapmaker Cloud erneut an.",
        "已退出 Snapmaker：请在 设置 > Snapmaker Cloud 中重新登录。",
        "Wylogowano z Snapmaker: zaloguj się ponownie w Ustawienia > Snapmaker Cloud.",
        "Odhlášeno ze Snapmakeru: přihlas se znovu v Nastavení > Snapmaker Cloud."),
    "Snapmaker Cloud is busy. Try again in a minute.": _c(
        "O Snapmaker Cloud está ocupado. Tente de novo em um minuto.",
        "Snapmaker Cloud está ocupado. Inténtalo de nuevo en un minuto.",
        "Snapmaker Cloud ist ausgelastet. Versuchen Sie es in einer Minute erneut.",
        "Snapmaker Cloud 繁忙。请一分钟后重试。",
        "Snapmaker Cloud jest zajęty. Spróbuj ponownie za minutę.",
        "Snapmaker Cloud je vytížený. Zkus to znovu za minutu."),
    "Snapmaker Cloud didn't answer (%s).": _c(
        "O Snapmaker Cloud não respondeu (%s).", "Snapmaker Cloud no respondió (%s).",
        "Snapmaker Cloud hat nicht geantwortet (%s).", "Snapmaker Cloud 没有响应（%s）。",
        "Snapmaker Cloud nie odpowiedział (%s).", "Snapmaker Cloud neodpověděl (%s)."),
    "Snapmaker Cloud refused the request: %s": _c(
        "O Snapmaker Cloud recusou o pedido: %s", "Snapmaker Cloud rechazó la solicitud: %s",
        "Snapmaker Cloud hat die Anfrage abgelehnt: %s", "Snapmaker Cloud 拒绝了请求：%s",
        "Snapmaker Cloud odrzucił żądanie: %s", "Snapmaker Cloud požadavek odmítl: %s"),
    "enter your email and password": _c(
        "digite seu e-mail e senha", "escribe tu correo y contraseña", "geben Sie E-Mail und Passwort ein",
        "请输入邮箱和密码", "wpisz e-mail i hasło", "zadej e-mail a heslo"),
    "enter your email": _c("digite seu e-mail", "escribe tu correo", "geben Sie Ihre E-Mail ein", "请输入邮箱",
                           "wpisz e-mail", "zadej e-mail"),
    "enter your email and the code": _c(
        "digite seu e-mail e o código", "escribe tu correo y el código", "geben Sie E-Mail und Code ein",
        "请输入邮箱和验证码", "wpisz e-mail i kod", "zadej e-mail a kód"),
    "no storage folder": _c("sem pasta de dados", "sin carpeta de datos", "kein Datenordner", "没有数据文件夹",
                            "brak folderu danych", "chybí složka dat"),
    "The U1 didn't answer through Snapmaker Cloud. Check that it is on and online.": _c(
        "A U1 não respondeu pelo Snapmaker Cloud. Verifique se ela está ligada e on-line.",
        "La U1 no respondió a través de Snapmaker Cloud. Comprueba que esté encendida y en línea.",
        "Der U1 hat über Snapmaker Cloud nicht geantwortet. Prüfen Sie, ob er eingeschaltet und online ist.",
        "U1 没有通过 Snapmaker Cloud 响应。请检查它是否已开机并联网。",
        "U1 nie odpowiedziała przez Snapmaker Cloud. Sprawdź, czy jest włączona i online.",
        "U1 neodpověděla přes Snapmaker Cloud. Zkontroluj, že je zapnutá a online."),
    "Snapmaker Cloud's connection failed (%s). U1 Control keeps trying.": _c(
        "A conexão com o Snapmaker Cloud falhou (%s). O U1 Control continua tentando.",
        "La conexión con Snapmaker Cloud falló (%s). U1 Control sigue intentándolo.",
        "Die Verbindung zu Snapmaker Cloud ist fehlgeschlagen (%s). U1 Control versucht es weiter.",
        "Snapmaker Cloud 连接失败（%s）。U1 Control 会继续尝试。",
        "Połączenie ze Snapmaker Cloud nie powiodło się (%s). U1 Control próbuje dalej.",
        "Připojení ke Snapmaker Cloud selhalo (%s). U1 Control to zkouší dál."),
    "The U1 is offline in Snapmaker Cloud. It works again here once it is back online.": _c(
        "A U1 está off-line no Snapmaker Cloud. Ela volta a funcionar aqui assim que ficar on-line.",
        "La U1 está desconectada en Snapmaker Cloud. Vuelve a funcionar aquí en cuanto esté en línea.",
        "Der U1 ist in Snapmaker Cloud offline. Er funktioniert hier wieder, sobald er online ist.",
        "U1 在 Snapmaker Cloud 中离线。它重新联网后即可在这里继续使用。",
        "U1 jest offline w Snapmaker Cloud. Zadziała tu znowu, gdy wróci do sieci.",
        "U1 je ve Snapmaker Cloud offline. Až bude zase online, bude tu znovu fungovat."),
    "%s is offline": _c("%s está off-line", "%s está desconectada", "%s ist offline", "%s 离线",
                        "%s jest offline", "%s je offline"),
    "Snapmaker Cloud is connected in another OrcaSlicer window. This one connects once that window closes.": _c(
        "O Snapmaker Cloud está conectado em outra janela do OrcaSlicer. Esta conecta quando aquela janela fechar.",
        "Snapmaker Cloud está conectado en otra ventana de OrcaSlicer. Esta se conecta cuando esa ventana se cierre.",
        "Snapmaker Cloud ist in einem anderen OrcaSlicer-Fenster verbunden. Dieses verbindet sich, sobald jenes "
        "Fenster geschlossen ist.",
        "Snapmaker Cloud 已在另一个 OrcaSlicer 窗口中连接。那个窗口关闭后，此窗口会自动连接。",
        "Snapmaker Cloud jest połączony w innym oknie OrcaSlicer. To okno połączy się, gdy tamto zostanie zamknięte.",
        "Snapmaker Cloud je připojený v jiném okně OrcaSlicer. Toto okno se připojí, až se to druhé zavře."),
    "Snapmaker Cloud refused this account's printer connection. Sign out and in again in Settings > Snapmaker Cloud.": _c(
        "O Snapmaker Cloud recusou a conexão de impressora desta conta. Saia e entre de novo em Configurações > "
        "Snapmaker Cloud.",
        "Snapmaker Cloud rechazó la conexión de impresora de esta cuenta. Cierra sesión y vuelve a iniciarla en "
        "Ajustes > Snapmaker Cloud.",
        "Snapmaker Cloud hat die Druckerverbindung dieses Kontos abgelehnt. Melden Sie sich unter Einstellungen > "
        "Snapmaker Cloud ab und wieder an.",
        "Snapmaker Cloud 拒绝了此账户的打印机连接。请在 设置 > Snapmaker Cloud 中退出并重新登录。",
        "Snapmaker Cloud odrzucił połączenie drukarki tego konta. Wyloguj się i zaloguj ponownie w Ustawienia > "
        "Snapmaker Cloud.",
        "Snapmaker Cloud odmítl připojení tiskárny tohoto účtu. Odhlas se a znovu přihlas v Nastavení > "
        "Snapmaker Cloud."),
    "Not available through Snapmaker Cloud: connect to the U1 on your network for this.": _c(
        "Não disponível pelo Snapmaker Cloud: conecte-se à U1 na sua rede para isso.",
        "No disponible a través de Snapmaker Cloud: conéctate a la U1 en tu red para esto.",
        "Über Snapmaker Cloud nicht verfügbar: Verbinden Sie sich dafür im eigenen Netzwerk mit dem U1.",
        "无法通过 Snapmaker Cloud 使用：请在你的网络中连接 U1。",
        "Niedostępne przez Snapmaker Cloud: połącz się z U1 w swojej sieci.",
        "Přes Snapmaker Cloud není dostupné: připoj se k U1 ve své síti."),
    "The U1 couldn't fetch the file from Snapmaker Cloud (%s).": _c(
        "A U1 não conseguiu baixar o arquivo do Snapmaker Cloud (%s).",
        "La U1 no pudo descargar el archivo de Snapmaker Cloud (%s).",
        "Der U1 konnte die Datei nicht von Snapmaker Cloud laden (%s).",
        "U1 无法从 Snapmaker Cloud 获取文件（%s）。",
        "U1 nie mogła pobrać pliku ze Snapmaker Cloud (%s).",
        "U1 nemohla stáhnout soubor ze Snapmaker Cloud (%s)."),
    "Signed in. Choose your U1 below.": _c(
        "Conectado. Escolha sua U1 abaixo.", "Sesión iniciada. Elige tu U1 abajo.",
        "Angemeldet. Wählen Sie unten Ihren U1.", "已登录。请在下方选择你的 U1。",
        "Zalogowano. Wybierz swoją U1 poniżej.", "Přihlášeno. Vyber svou U1 níže."),
    # Settings > Snapmaker Cloud (snapcloud.TEXT)
    "See and control your U1 through your Snapmaker account, also away from your network.": _c(
        "Veja e controle sua U1 pela sua conta Snapmaker, também fora da sua rede.",
        "Mira y controla tu U1 con tu cuenta Snapmaker, también fuera de tu red.",
        "Sehen und steuern Sie Ihren U1 über Ihr Snapmaker-Konto, auch außerhalb Ihres Netzwerks.",
        "通过你的 Snapmaker 账号查看和控制 U1，离开本地网络也可以。",
        "Oglądaj i steruj swoją U1 przez konto Snapmaker, także poza swoją siecią.",
        "Sleduj a ovládej svou U1 přes účet Snapmaker, i mimo svou síť."),
    "Use Snapmaker Cloud": _c("Usar o Snapmaker Cloud", "Usar Snapmaker Cloud", "Snapmaker Cloud verwenden",
                              "使用 Snapmaker Cloud", "Używaj Snapmaker Cloud", "Používat Snapmaker Cloud"),
    "Sign in here and choose your U1. Snapmaker Orca can stay closed. The camera and touchscreen need LAN.": _c(
        "Entre aqui e escolha sua U1. O Snapmaker Orca pode ficar fechado. A câmera e a tela sensível ao toque exigem rede local.",
        "Inicia sesión aquí y elige tu U1. Snapmaker Orca puede permanecer cerrado. La cámara y la pantalla táctil necesitan la red local.",
        "Melden Sie sich hier an und wählen Sie Ihren U1. Snapmaker Orca kann geschlossen bleiben. Kamera und Touchscreen benötigen das lokale Netzwerk.",
        "在此登录并选择您的 U1。无需打开 Snapmaker Orca。摄像头和触摸屏需要局域网。",
        "Zaloguj się tutaj i wybierz swoją U1. Snapmaker Orca może pozostać zamknięty. Kamera i ekran dotykowy wymagają sieci lokalnej.",
        "Přihlas se tady a vyber svou U1. Snapmaker Orca může zůstat zavřený. Kamera a dotyková obrazovka vyžadují místní síť."),
    "Select a user preset with the U1 Control print bridge to print through Snapmaker Cloud.": _c(
        "Selecione um perfil de usuário com a ponte de impressão do U1 Control para imprimir pelo Snapmaker Cloud.",
        "Elige un perfil de usuario con el puente de impresión de U1 Control para imprimir mediante Snapmaker Cloud.",
        "Wählen Sie zum Drucken über Snapmaker Cloud ein Benutzerprofil mit der Druckbrücke von U1 Control.",
        "请选择使用 U1 Control 打印桥接的用户预设，以通过 Snapmaker Cloud 打印。",
        "Aby drukować przez Snapmaker Cloud, wybierz profil użytkownika z mostkiem druku U1 Control.",
        "Pro tisk přes Snapmaker Cloud vyber uživatelský profil s tiskovým mostem U1 Control."),
    "Allow read-only access through Snapmaker Orca": _c(
        "Permitir acesso somente leitura pelo Snapmaker Orca",
        "Permitir acceso de solo lectura a través de Snapmaker Orca",
        "Schreibgeschützten Zugriff über Snapmaker Orca zulassen",
        "允许通过 Snapmaker Orca 进行只读访问",
        "Zezwól na dostęp tylko do odczytu przez Snapmaker Orca",
        "Povolit přístup jen pro čtení přes Snapmaker Orca"),
    "Only while signed out here. This option requires Snapmaker Orca to be open and signed in.": _c(
        "Só funciona quando você não está conectado aqui. Abra o Snapmaker Orca e entre na sua conta nele.",
        "Solo mientras no hayas iniciado sesión aquí. Requiere que Snapmaker Orca esté abierto y con la sesión iniciada.",
        "Nur wenn Sie hier abgemeldet sind. Dazu muss Snapmaker Orca geöffnet sein und Sie müssen dort angemeldet sein.",
        "仅在此处未登录时可用。需要打开 Snapmaker Orca 并登录。",
        "Tylko po wylogowaniu tutaj. Otwórz Snapmaker Orca i zaloguj się w nim.",
        "Jen po odhlášení tady. Otevři Snapmaker Orca a přihlas se v něm."),
    "Snapmaker account": _c("Conta Snapmaker", "Cuenta Snapmaker", "Snapmaker-Konto", "Snapmaker 账号",
                            "Konto Snapmaker", "Účet Snapmaker"),
    "U1 Control sends your password to Snapmaker only as a one-way code and never keeps it; it keeps the sign-in on "
    "this computer.": _c(
        "O U1 Control envia sua senha à Snapmaker só como um código de mão única e nunca a guarda; o login fica neste "
        "computador.",
        "U1 Control envía tu contraseña a Snapmaker solo como un código de un solo sentido y nunca la guarda; la sesión "
        "queda en este equipo.",
        "U1 Control sendet Ihr Passwort nur als Einweg-Code an Snapmaker und speichert es nie; die Anmeldung bleibt auf "
        "diesem Computer.",
        "U1 Control 只把密码的单向编码发送给 Snapmaker，从不保存密码；登录状态保存在这台电脑上。",
        "U1 Control wysyła hasło do Snapmaker tylko jako jednokierunkowy kod i nigdy go nie zapisuje; logowanie zostaje "
        "na tym komputerze.",
        "U1 Control posílá heslo Snapmakeru jen jako jednosměrný kód a nikdy ho neukládá; přihlášení zůstává na tomto "
        "počítači."),
    "Email": _c("E-mail", "Correo", "E-Mail", "邮箱", "E-mail", "E-mail"),
    "Password": _c("Senha", "Contraseña", "Passwort", "密码", "Hasło", "Heslo"),
    "Code from the email": _c("Código do e-mail", "Código del correo", "Code aus der E-Mail", "邮件中的验证码",
                              "Kod z e-maila", "Kód z e-mailu"),
    "Region": _c("Região", "Región", "Region", "地区", "Region", "Oblast"),
    "Global": _c("Global", "Global", "Global", "全球", "Globalny", "Globální"),
    "China mainland": _c("China continental", "China continental", "Festlandchina", "中国大陆", "Chiny kontynentalne",
                         "Pevninská Čína"),
    "Sign in": _c("Entrar", "Iniciar sesión", "Anmelden", "登录", "Zaloguj się", "Přihlásit se"),
    "Email me a code": _c("Enviar um código por e-mail", "Enviarme un código por correo", "Code per E-Mail senden",
                          "通过邮件发送验证码", "Wyślij mi kod e-mailem", "Pošli mi kód e-mailem"),
    "Code sent. Check your email.": _c(
        "Código enviado. Confira seu e-mail.", "Código enviado. Revisa tu correo.",
        "Code gesendet. Prüfen Sie Ihre E-Mails.", "验证码已发送。请查看邮箱。",
        "Kod wysłany. Sprawdź e-mail.", "Kód odeslán. Zkontroluj e-mail."),
    "Use my password": _c("Usar minha senha", "Usar mi contraseña", "Mein Passwort verwenden", "使用密码",
                          "Użyj hasła", "Použít heslo"),
    "Signed in as %s": _c("Conectado como %s", "Sesión iniciada como %s", "Angemeldet als %s", "已登录：%s",
                          "Zalogowano jako %s", "Přihlášeno jako %s"),
    "Sign out": _c("Sair", "Cerrar sesión", "Abmelden", "退出登录", "Wyloguj się", "Odhlásit se"),
    "Choose your U1": _c("Escolha sua U1", "Elige tu U1", "Wählen Sie Ihren U1", "选择你的 U1", "Wybierz swoją U1",
                         "Vyber svou U1"),
    "No printer on this account. Add your U1 in the Snapmaker app first.": _c(
        "Nenhuma impressora nesta conta. Adicione sua U1 no app da Snapmaker primeiro.",
        "No hay impresoras en esta cuenta. Añade primero tu U1 en la app de Snapmaker.",
        "Kein Drucker in diesem Konto. Fügen Sie Ihren U1 zuerst in der Snapmaker-App hinzu.",
        "此账号下没有打印机。请先在 Snapmaker App 中添加你的 U1。",
        "Brak drukarek na tym koncie. Najpierw dodaj U1 w aplikacji Snapmaker.",
        "Na tomto účtu není žádná tiskárna. Nejdřív přidej U1 v aplikaci Snapmaker."),
    "Reload": _c("Recarregar", "Recargar", "Neu laden", "重新加载", "Odśwież", "Načíst znovu"),
    "the U1 picked in the print setup is no longer the one chosen in Settings > Snapmaker Cloud; send again": _c(
        "a U1 escolhida no preparo da impressão não é mais a selecionada em Configurações > Snapmaker Cloud; envie de novo",
        "la U1 elegida en la preparación de la impresión ya no es la seleccionada en Ajustes > Snapmaker Cloud; envíala de nuevo",
        "der in der Druckvorbereitung gewählte U1 ist nicht mehr der unter Einstellungen > Snapmaker Cloud gewählte; senden Sie erneut",
        "打印准备中选择的 U1 已不是 设置 > Snapmaker Cloud 中选定的那台；请重新发送",
        "U1 wybrana w ustawieniach druku nie jest już tą wybraną w Ustawienia > Snapmaker Cloud; wyślij ponownie",
        "U1 vybraná v přípravě tisku už není ta zvolená v Nastavení > Snapmaker Cloud; pošli znovu"),
    "the U1 it went to isn't the one chosen in Settings > Snapmaker Cloud now": _c(
        "a U1 para a qual foi enviada não é a selecionada agora em Configurações > Snapmaker Cloud",
        "la U1 a la que se envió no es la seleccionada ahora en Ajustes > Snapmaker Cloud",
        "der U1, an den er ging, ist jetzt nicht der unter Einstellungen > Snapmaker Cloud gewählte",
        "它所发送到的 U1 现在不是 设置 > Snapmaker Cloud 中选定的那台",
        "U1, do której trafił, nie jest teraz tą wybraną w Ustawienia > Snapmaker Cloud",
        "U1, na kterou šel, teď není ta zvolená v Nastavení > Snapmaker Cloud"),
    'too large': _c('grande demais', 'demasiado grande', 'zu groß', '过大', 'za duże', 'příliš velké'),
    'no broker login': _c('sem login do broker', 'sin acceso al broker', 'keine Broker-Anmeldung', '没有代理服务器登录信息', 'brak logowania do brokera', 'chybí přihlášení k brokeru'),
    'incomplete broker login': _c('login do broker incompleto', 'acceso al broker incompleto', 'unvollständige Broker-Anmeldung', '代理服务器登录信息不完整', 'niepełne logowanie do brokera', 'neúplné přihlášení k brokeru'),
    'no upload address': _c('sem endereço de envio', 'sin dirección de subida', 'keine Upload-Adresse', '没有上传地址', 'brak adresu wysyłania', 'chybí adresa pro nahrání'),
    'no file address': _c('sem endereço do arquivo', 'sin dirección del archivo', 'keine Dateiadresse', '没有文件地址', 'brak adresu pliku', 'chybí adresa souboru'),
    'connection lost': _c('conexão perdida', 'conexión perdida', 'Verbindung verloren', '连接已断开', 'utracono połączenie', 'spojení ztraceno'),
    'signed in again': _c('nova sessão iniciada', 'sesión iniciada de nuevo', 'erneut angemeldet', '已重新登录', 'zalogowano ponownie', 'znovu přihlášeno'),
    'timeout': _c('tempo esgotado', 'tiempo agotado', 'Zeitüberschreitung', '超时', 'przekroczono czas', 'vypršel čas'),
    "Another file transfer is in progress. Wait for it to finish and try again.": _c(
        "Há outra transferência de arquivo em andamento. Aguarde a conclusão e tente de novo.",
        "Hay otra transferencia de archivo en curso. Espera a que termine y vuelve a intentarlo.",
        "Eine andere Dateiübertragung läuft. Warten Sie, bis sie abgeschlossen ist, und versuchen Sie es erneut.",
        "另一个文件正在传输。请等待传输完成后重试。",
        "Trwa przesyłanie innego pliku. Poczekaj na zakończenie i spróbuj ponownie.",
        "Právě se přenáší jiný soubor. Počkej na dokončení přenosu a zkus to znovu."),
    "the U1 stopped without saving the file": _c(
        "a U1 parou sem salvar o arquivo", "la U1 se detuvo sin guardar el archivo",
        "der U1 hat aufgehört, ohne die Datei zu speichern", "U1 已停止，未保存文件",
        "U1 przerwała bez zapisania pliku", "U1 skončila bez uložení souboru"),
    "no internet connection": _c("sem conexão com a internet", "sin conexión a internet", "keine Internetverbindung",
                                 "没有互联网连接", "brak połączenia z internetem", "chybí připojení k internetu"),
    "no answer": _c("sem resposta", "sin respuesta", "keine Antwort", "无响应", "brak odpowiedzi", "žádná odpověď"),
    "secure connection failed": _c("a conexão segura falhou", "falló la conexión segura",
                                   "sichere Verbindung fehlgeschlagen", "安全连接失败",
                                   "bezpieczne połączenie nie powiodło się", "zabezpečené spojení selhalo"),
    "the broker refused the login": _c("o broker recusou o login", "el broker rechazó el acceso",
                                       "der Broker hat die Anmeldung abgelehnt", "代理服务器拒绝了登录",
                                       "broker odrzucił logowanie", "broker odmítl přihlášení"),
    "connection refused": _c("conexão recusada", "conexión rechazada", "Verbindung abgelehnt", "连接被拒绝",
                             "połączenie odrzucone", "spojení odmítnuto"),
    "Snapmaker Cloud asked for this file in parts, which U1 Control can't send yet.": _c(
        "O Snapmaker Cloud pediu este arquivo em partes, o que o U1 Control ainda não sabe enviar.",
        "Snapmaker Cloud pidió este archivo por partes, algo que U1 Control aún no puede enviar.",
        "Snapmaker Cloud wollte diese Datei in Teilen, die U1 Control noch nicht senden kann.",
        "Snapmaker Cloud 要求分段上传此文件，U1 Control 目前还不支持。",
        "Snapmaker Cloud poprosił o ten plik w częściach, czego U1 Control jeszcze nie potrafi wysłać.",
        "Snapmaker Cloud požádal o tento soubor po částech, což U1 Control zatím neumí odeslat."),
    "Sign in below to use your Snapmaker account.": _c(
        "Entre abaixo para usar sua conta Snapmaker.", "Inicia sesión abajo para usar tu cuenta de Snapmaker.",
        "Melden Sie sich unten an, um Ihr Snapmaker-Konto zu verwenden.", "请在下方登录以使用您的 Snapmaker 账户。",
        "Zaloguj się poniżej, aby używać konta Snapmaker.", "Přihlas se níže a používej svůj účet Snapmaker."),
}

