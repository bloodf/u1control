<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/u1control-hero-dark-pt-BR.png">
    <img alt="U1 Control: controle a Snapmaker U1 pelo OrcaSlicer: cabeças, câmera, arquivos" src="assets/readme/u1control-hero-light-pt-BR.png" width="100%">
  </picture>
</p>

<h1 align="center">🔵 U1 Control</h1>
<p align="center"><b>Controle a Snapmaker U1 pelo OrcaSlicer: cabeças, câmera, arquivos.</b><br><sub>Um plugin para o OrcaSlicer · by bloodf</sub></p>

<p align="center">
  <a href="https://cloud.orcaslicer.com/p/55b8c347d443"><img alt="Instalar pelo Orca Cloud" src="https://img.shields.io/badge/Orca_Cloud-Install-2b55c5?style=for-the-badge"></a>
  <a href="https://github.com/bloodf/u1control/releases/latest"><img alt="Última versão" src="https://img.shields.io/github/v/release/bloodf/u1control?style=for-the-badge&color=2b55c5"></a>
  <img alt="OrcaSlicer 2.5+" src="https://img.shields.io/badge/OrcaSlicer-2.5%2B-555?style=for-the-badge">
  <a href="LICENSE"><img alt="Licença" src="https://img.shields.io/github/license/bloodf/u1control?style=for-the-badge&color=555"></a>
</p>

<p align="center">
  <a href="#-instalação">Instalação</a> · <a href="#-recursos">Recursos</a> · <a href="#-como-usar">Como usar</a> · <a href="#-perguntas-frequentes">Perguntas frequentes</a> · <a href="README.md">English</a>
</p>

## ✨ O que faz

O U1 Control é um plugin do OrcaSlicer 2.5 para a Snapmaker U1. Ele acrescenta uma aba da impressora com a câmera, as quatro cabeças, as etiquetas RFID, as bobinas do Spoolman, um gerenciador de arquivos e os ajustes do firmware. Quando você aperta **Imprimir**, ele relaciona cada filamento a uma cabeça e corrige o G-code da U1, como o Snapmaker Orca faz. Fica só na sua rede local e não precisa de pacotes Python extras.

O U1 Control funciona no firmware original da Snapmaker e no [U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware) do paxx12. Funciona melhor com o [ForgeU1](https://github.com/bloodf/ForgeU1) ([forgeu1.vercel.app](https://forgeu1.vercel.app)), que mantém a impressora e a aba em sincronia completa e acrescenta o agendador de impressão, o RFID Studio, a câmera USB, os dados de saúde e mais. O U1 Control descobre qual firmware a impressora usa e só usa o que esse firmware oferece.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/u1control-screenshot-dashboard-dark-pt-BR.png">
    <img alt="O Painel do U1 Control durante uma impressão: progresso e tempos, as quatro cabeças com suas bobinas, os controles, a câmera e a tela da impressora" src="assets/readme/u1control-screenshot-dashboard-light-pt-BR.png" width="100%">
  </picture>
</p>

## 📦 Instalação

Abra o [U1 Control no Orca Cloud](https://cloud.orcaslicer.com/p/55b8c347d443) e assine; depois marque **Activate** na janela **Plugins** do OrcaSlicer.

A janela **Plugins** do OrcaSlicer fica, no macOS, em **File > Plugins** na barra de menus no alto da tela. No Windows e no Linux, clique na pequena seta **▾** ao lado de **File**, no canto superior esquerdo da janela do OrcaSlicer, e depois em **Plugins** (não fica dentro do menu File).

A partir de um arquivo:

1. Baixe `u1control_any.whl` da [última versão](https://github.com/bloodf/u1control/releases/latest).
2. Na janela **Plugins** do OrcaSlicer, clique em **Install local plugin** e escolha o arquivo.
3. Marque **Activate** e permita a thread em segundo plano quando o OrcaSlicer perguntar.

| Requisito | Detalhe |
|---|---|
| OrcaSlicer | 2.5.0 ou mais novo |
| Impressora | Snapmaker U1 na mesma rede do computador |
| Firmware | Firmware original da Snapmaker, U1 Extended Firmware do paxx12 ou [ForgeU1](https://github.com/bloodf/ForgeU1) (recomendado) |
| Spoolman | Opcional |
| Pacotes Python | Nenhum |

## 🧰 Recursos

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-01-setup-pt-BR.png" alt="A janela Preparar impressão na U1: quatro filamentos, cada um relacionado a uma das cabeças T1 a T4" width="100%">
      <p><b>Preparo da impressão</b><br>Cada filamento é relacionado a uma cabeça por material e cor antes de o arquivo sair do OrcaSlicer.</p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-02-dashboard-pt-BR.png" alt="O Painel: a imagem da câmera com a temperatura da mesa logo abaixo" width="100%">
      <p><b>Painel</b><br>Status, temperaturas, câmera, pausar, retomar, cancelar e parada de emergência em uma página.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-03-filament-pt-BR.png" alt="As cabeças T1 a T4 com filamento, etiqueta RFID, bobina do Spoolman e gramas restantes" width="100%">
      <p><b>Cabeças e bobinas</b><br>Veja e edite o filamento de cada cabeça, leia a etiqueta RFID e vincule uma bobina do Spoolman por cabeça.</p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/orca-cloud/u1control-feature-04-files-pt-BR.png" alt="A página Arquivos: a árvore de pastas, arquivos de impressão com tamanho e data, e a lista de timelapses" width="100%">
      <p><b>Arquivos e timelapses</b><br>Imprima, renomeie, mova e apague arquivos da impressora e salve os vídeos de timelapse no computador.</p>
    </td>
  </tr>
</table>

| Recurso | O que você tem |
|---|---|
| [Espera](docs/features.md#standby) | Deixe a U1 ociosa e conectada, com as quatro cabeças estacionadas, aquecedores e luz da câmara desligados e motores liberados. Confira se o caminho está livre antes de confirmar. O Painel mostra o resfriamento e as etapas pendentes. |
| Timelapses | A página Arquivos lista todos os vídeos que a U1 gravou, do mais novo ao mais antigo, com a imagem de capa, o nome da impressão, a data e o tamanho. **Salvar** copia o vídeo para `Downloads/u1control`; **Excluir** pergunta antes e remove o vídeo e as capas da impressora. As duas funcionam durante a impressão. |
| Opções de impressão | Nivelamento automático da mesa, calibração de fluxo e timelapse, enviados com os comandos que o Snapmaker Orca usa. Reabastecimento automático, detecção de emaranhado, descarregar ao terminar e apagar a luz ao terminar quando o firmware oferece. |
| Correções de G-code | Sete correções em todo fatiamento para a U1: linha da tampa superior, espera da câmara, malha 11×11 da mesa inteira, ventilador da peça desligado na sondagem, elevação na troca de ferramenta ao imprimir por objeto, contagem real de camadas e cores do arquivo. Cada uma pode ser desligada no modo Especialista. |
| Agente de impressora | O U1 Control pode ser o agente de impressora da U1, e então a janela Imprimir e a aba Device do próprio OrcaSlicer funcionam com a U1. |
| Presets de filamento | Cada cartão de cabeça mostra o preset do OrcaSlicer que **Aplicar aos filamentos do projeto** dá a ela, pelo nome simples (sem `Spooler/` nem `@impressora`), com um ícone de aviso quando a escolha automática foi por pouco. **Alterar** escolhe outro e lembra dele para a bobina, a etiqueta ou o filamento (`matches.json`, compartilhado com o Spooler e o Kobra Control). |
| RFID | Etiquetas Snapmaker nos dois firmwares. OpenRFID, OpenSpool, NTAG e leitores externos com o Extended Firmware. |
| Spoolman | Uma lista de bobinas com cor, marca, material e gramas restantes. O consumo de filamento é registrado uma vez por impressão: pelo U1 Control no firmware original, pela impressora no Extended Firmware ([o que é coberto](docs/spooler-contract.md#filament-use)). |
| Tela remota | Com o Extended Firmware, a tela da impressora fica no Painel, ao vivo, e você pode tocar nela. |
| Recuperação após queda de energia | Retome ou descarte uma impressão interrompida por falta de energia e veja a lista de erros da impressora. |
| Console | Um widget do Painel: envie G-code e leia as respostas da impressora. `M112` aciona a parada de emergência. |
| Seu painel | **Editar layout** no Painel: arraste widgets para movê-los, arraste bordas ou cantos para redimensionar, remova, adicione da lista e ajuste os que têm configurações (formato da câmera, linhas do console, leituras mostradas). Guarde vários layouts com nome e alterne entre eles. Os layouts ficam salvos nas configurações do U1 Control. |
| Tema | Ajustes > Geral > Idioma e aparência > **Tema**: Automático (segue o OrcaSlicer), Claro ou Escuro. |
| Ajustes | Malha da mesa, input shaper e calibração de fluxo, os ajustes do Extended Firmware, reiniciar o Klipper, reiniciar o Moonraker e reiniciar a impressora. |
| Plugins > Run | **Check U1 connection**, **Sync U1 toolheads to project filaments** e **Apply Snapmaker Orca U1 process tuning**. |
| Assistentes de IA | Com o servidor MCP do OrcaSlicer 2.6 ligado, um assistente de IA (Claude, Codex, Cursor e outros) lê o status, as cabeças e os arquivos de cada U1. A câmera, pausar, iniciar impressões, aquecer e o resto do controle ficam desligados até você permitir por impressora em Ajustes > Assistentes de IA. [Como funciona e o que não impede](docs/mcp.md) (em inglês). |
| Bicos e pressure advance | O preparo avisa quando um filamento foi fatiado para um bico Padrão e vai para um de Alto fluxo, ou o contrário (firmware 1.6.0+). Salve o pressure advance de uma cabeça na bobina do Spoolman e aplique no início da impressão quando quiser. |
| multiACE | Com o [multiACE](https://github.com/decay71/multiACE), o U1 Control deixa o encaminhamento dos filamentos e o arquivo com ele, e um widget do Painel mostra as unidades ACE, os slots, a umidade e a secagem. |
| Spooler | Com o [Spooler](https://github.com/bloodf/spooler) instalado, cada cabeça recebe o perfil de filamento do Spooler e a aba **Bobinas** lista o estoque do Spooler. |
| Agendador de impressão (ForgeU1) | O início agendado no preparo da impressão fica guardado na própria impressora, com pré-aquecimento opcional da mesa, mesmo depois de reiniciar, e o arquivo não leva espera. O cartão do trabalho mostra o início armado, um início perdido e **Cancelar**. |
| RFID Studio (ForgeU1) | Veja a etiqueta de uma cabeça em detalhe e grave um registro OpenSpool preenchido a partir da bobina do Spoolman vinculada, com progresso, cancelamento e nova leitura no fim. |
| Câmera e controles ao vivo (ForgeU1) | Uma câmera USB ao lado da interna, controles da câmera e o SpoolLink, que vincula uma bobina do Spoolman a uma cabeça direto na impressora. |
| Câmara aquecida, pausa na camada, modo noturno (ForgeU1) | Inicie ou cancele o aquecimento da câmara e ligue o modo noturno ou defina o horário dele no widget Controles. Pause a impressão em andamento numa camada escolhida pelo cartão do trabalho. |
| Verificação de defeitos por IA (ForgeU1) | As verificações da câmera da impressora para espaguete, objetos estranhos na mesa e acúmulo no bico: estado do detector, cada verificação ligada ou desligada, sensibilidade e uma verificação na hora. |
| Reimpressão rápida com verificação (ForgeU1) | **Reimpressão rápida** roda o último arquivo de novo depois da verificação da própria impressora. Se a impressora encontrar diferenças, o U1 Control as lista e pergunta antes de **Iniciar mesmo assim**. |
| Saúde e calibração (ForgeU1) | Desgaste do armazenamento, memória, temperaturas da eletrônica, camada do firmware e trocas de ferramenta, com um alerta no Painel, e Smart Flow, gráficos do Input Shaper, Phase Stepping e varredura de Adaptive PA em Ajustes > Impressora. |

Quase tudo funciona no firmware original:

| Recurso | Firmware original | Extended Firmware do paxx12 | ForgeU1 |
|---|:---:|:---:|:---:|
| Preparo da impressão e escolha das cabeças | sim | sim | sim |
| Câmera | sim | sim | sim |
| Cabeças, carregar e descarregar | sim | sim | sim |
| RFID: etiquetas Snapmaker | sim | sim | sim |
| RFID: OpenRFID, OpenSpool, NTAG | não | sim | sim |
| Spoolman por cabeça | sim | sim | sim |
| Arquivos e timelapses | sim | sim | sim |
| Ajustes do firmware e tela remota | não | sim | sim |
| Retomar após queda de energia | sim | sim | sim |
| Agendador de impressão na impressora | não | não | sim |
| RFID Studio (gravar etiquetas OpenSpool) | não | não | sim |
| Câmera USB, controles da câmera, SpoolLink | não | não | sim |
| Câmara aquecida, pausa na camada, modo noturno | não | não | sim |
| Verificação de defeitos por IA | não | não | sim |
| Verificação antes da reimpressão rápida | não | não | sim |
| Dados de saúde e gráficos de calibração | não | não | sim |

**Snapmaker Cloud (experimental, desligado por padrão).** Mantenha o OrcaSlicer aberto. O Snapmaker Orca pode ficar fechado. Em Configurações > Snapmaker Cloud, entre com e-mail e senha ou com um código enviado por e-mail. Escolha sua U1. Se você já tinha escolhido a impressora numa versão anterior, confirme-a uma vez para associá-la à sua conta e região.

Se outra janela mudar a conexão, escolha a impressora novamente nesta janela. Se entrar na conta de novo, refaça a configuração de impressão antes de enviar um trabalho preparado na sessão anterior.

A aba mostra o estado da impressora, as temperaturas e os cabeçotes e permite gerenciar arquivos e enviar comandos remotamente. Para Imprimir e Enviar, use um perfil de usuário com a ponte de impressão do U1 Control. A transferência usa o armazenamento da Snapmaker e exige uma única URL de envio. A câmera, a tela, as prévias e o download de arquivos exigem rede local. O plugin salva os tokens na pasta de dados e nunca guarda a senha. Quando você sai da conta, pode ativar o acesso somente leitura pelo Snapmaker Orca aberto e conectado.

Os detalhes estão em [docs/features.md](docs/features.md) e todos os ajustes em [docs/settings.md](docs/settings.md) (em inglês).

<a id="-como-usar"></a>
## 🛠️ Como usar

1. No OrcaSlicer, selecione a sua Snapmaker U1. Abra a aba do U1 Control: ela lista as U1s da sua rede; escolha a sua com **Usar** (o OrcaSlicer pode perguntar uma vez se o U1 Control pode acessá-la). Você ainda pode informar o endereço IP (o ícone de Wi-Fi ao lado do nome da impressora). Sem endereço o OrcaSlicer só oferece **Exportar G-code**; no modo Automágico o U1 Control preenche com a U1 que você escolheu, num perfil de impressora que você salvou. O perfil "Snapmaker U1" do próprio OrcaSlicer nunca é alterado: o U1 Control mostra o endereço a digitar (ou salve uma cópia do perfil e selecione-a). Uma U1 que ganha outro endereço depois de reiniciar é seguida pelo número de série.
2. Abra a aba **U1 Control**, ao lado de Prepare, Preview e Device. O **Painel** mostra a impressão, a mesa e as quatro cabeças. **Ligar câmera** liga a imagem.
3. No modo Automágico o plugin acrescenta **U1 print setup** ao seu perfil de processo da U1. Salve o perfil para manter. No modo Especialista, acrescente você mesmo em **Process > Others > Slicing Pipeline Plugin**.
4. Fatie e aperte **Imprimir**. Por padrão, a janela **Preparar impressão na U1** abre a cada novo fatiamento enviado. Confira o **Mapeamento de filamentos** e as opções de impressão e aperte **Aplicar e continuar**.
5. Acompanhe a impressão no **Painel**, onde ficam **Pausar**, **Retomar**, **Cancelar impressão** e **Parada de emergência**. **Arquivos** lista o que está na impressora.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/u1control-screenshot-print-setup-dark-pt-BR.png">
    <img alt="A janela Preparar impressão na U1: quatro filamentos mapeados para as cabeças, as opções de impressão e o botão Aplicar e continuar" src="assets/readme/u1control-screenshot-print-setup-light-pt-BR.png" width="900">
  </picture>
</p>

O modo **Automágico** escolhe as cabeças e abre a janela de preparo mesmo quando todos os materiais coincidem. Para pular a janela, mude para **Especialista** e desligue **Mostrar o preparo antes de enviar**. Suas escolhas ficam guardadas enquanto o Automágico está ligado. Se o G-code já tiver a marca de preparo do U1 Control, reenviar o arquivo não abre outra janela.

Para usar a janela Imprimir do próprio OrcaSlicer, marque **Use printer agents instead of print hosts** em **Preferências > Developer > Experimental Features**, reinicie o OrcaSlicer e defina **Printer Agent** como `u1control` numa cópia do perfil de impressora da U1. **Ajustes > Sobre > Requisitos** na aba U1 Control mostra se o OrcaSlicer usa o agente. O preparo da impressão do U1 Control abre em seguida, já com os slots escolhidos lá. [Os passos e o que cada caixa faz](docs/features.md#printer-agent).

## 🔒 Privacidade e segurança

Por padrão, o U1 Control fala só com a sua impressora e, se você configurar, com o seu servidor Spoolman, na sua rede local. Por padrão não envia nada para a internet. Com o Snapmaker Cloud ligado (Configurações > Snapmaker Cloud, experimental) e a sua conta Snapmaker conectada, ele também fala com os servidores de login e de conta da Snapmaker e com a conexão de nuvem da sua U1, e envia os arquivos que você imprime assim para o armazenamento de arquivos da Snapmaker. A senha só vai para a Snapmaker como o código de mão única que o próprio login da Snapmaker usa e nunca é guardada; os tokens ficam na pasta de dados do U1 Control. Somente a opção de leitura pelo Snapmaker Orca acessa o arquivo de bloqueio e o serviço local desse aplicativo, e apenas quando não há uma sessão ativa no plugin.

| Ação | Detalhe |
|---|---|
| Lê | O status, os arquivos e a câmera da impressora pelo Moonraker. O G-code que o OrcaSlicer está exportando. Os arquivos `profiles.json`, `keep_slots.json` e de ajustes do Spooler, que ele nunca grava. O perfil de máquina Snapmaker U1 do OrcaSlicer, para o id de modelo da U1. |
| Envia | Comandos, arquivos e opções de impressão para a impressora por HTTP simples na sua rede, como o OrcaSlicer faz. Vínculos de bobina e consumo de filamento para o Spoolman. |
| Guarda | Os ajustes na pasta do próprio plugin. Uma chave de API, se você informar, fica ali e na memória; nunca vai para a página nem para os logs. Imagens e timelapses salvos vão para `Downloads/u1control`. Com a ponte de impressão, a última linha de um G-code fatiado (`; u1control: send to id:…`) indica a U1 escolhida por um id opaco, nunca pelo endereço ou pelo número de série. |
| Nunca | Inicia uma impressão enquanto a U1 está imprimindo, carregando, calibrando ou atualizando. Substitui um arquivo: renomear ou mover para um nome que já existe é recusado, e um download nunca sobrescreve. Sobrescreve uma bobina RFID sem a sua confirmação. |

Apagar arquivos, carregar ou descarregar filamento, calibrar, a parada de emergência e mudanças no Extended Firmware sempre perguntam antes. Durante uma impressão, os ajustes de firmware que reiniciam o Klipper ou a impressora esperam ela terminar. Use o plugin em uma rede em que você confia: a conexão com a impressora não é criptografada.

Todos os testes automáticos rodam contra uma impressora falsa. Veja [o que os testes cobrem](docs/release.md#what-the-tests-cover-and-what-they-do-not) e o [SECURITY.md](SECURITY.md) para relatar uma vulnerabilidade.

## ❓ Perguntas frequentes

<details>
<summary>Por que a aba Dispositivo parou de reconectar pelo proxy reverso?</summary>

O OrcaSlicer pode guardar apenas o servidor e a porta, sem o HTTPS e o trecho do endereço que identifica a impressora. Quando você usa HTTPS ou um caminho no proxy, o U1 Control guarda localmente os hashes do dispositivo e da rota. Eles não incluem a chave de API. Se não conseguir confirmar a rota salva, o plugin recusa a conexão para evitar a escolha de outra impressora.

Confira o endereço completo no preset selecionado e no U1 Control, incluindo protocolo, porta e caminho. Se duas impressoras usarem o mesmo proxy e o OrcaSlicer enviar apenas o endereço curto, use um servidor ou uma porta diferente para cada uma. Se a rota mudar em outra janela, reconecte usando o endereço completo antes de enviar um trabalho. Uma seleção salva em uma versão antiga pode ainda não ter esse registro.
</details>

<details>
<summary>Preciso do ForgeU1 ou do Extended Firmware?</summary>

Não. O preparo da impressão, a câmera, as cabeças, as etiquetas RFID da Snapmaker, o Spoolman, os arquivos, os timelapses e a retomada após queda de energia funcionam no firmware original. O U1 Extended Firmware do paxx12 acrescenta as etiquetas OpenRFID, OpenSpool e NTAG, os ajustes do firmware e a tela remota. O [ForgeU1](https://github.com/bloodf/ForgeU1) é o firmware recomendado: tem tudo isso e acrescenta o agendador de impressão, o RFID Studio, a câmera USB e os controles da câmera, o aquecimento da câmara, a pausa na camada, o modo noturno, a verificação de defeitos por IA, a verificação antes da reimpressão rápida, os dados de saúde e os gráficos de calibração. O U1 Control descobre sozinho qual firmware a impressora usa e não pede nada novo a uma impressora com firmware original ou do paxx12.
</details>

<details>
<summary>Tenho várias U1. Preciso de um perfil de impressora para cada uma?</summary>

Não. Adicione cada U1 em **Ajustes > Impressoras** na aba do U1 Control (**Procurar na rede** lista as U1s que respondem, ou informe um nome, o endereço e, se precisar, a chave de API). Uma escolha de impressora no topo da aba passa a trocar a impressora que todas as abas mostram, e a janela de preparo da impressão tem outra ao lado do botão de envio. Com duas ou mais salvas, o Automagic aponta o seu perfil de impressora U1 para o U1 Control (um endereço de envio no seu próprio computador, `127.0.0.1`), então **Imprimir** e **Enviar** do próprio OrcaSlicer vão para a U1 que você escolher, sem mensagem de erro. Salve o perfil quando o OrcaSlicer pedir. Os perfis de sistema do OrcaSlicer nunca são alterados: selecione uma cópia salva do perfil U1. Com uma U1 só, o perfil fica com o endereço dela. Os agentes de impressora do OrcaSlicer não são necessários. Com duas ou mais, a aba Dispositivo do OrcaSlicer também mostra a página do U1 Control. [Detalhes](docs/settings.md#several-printers-both-modes).
</details>

<details>
<summary>Por que aparecem duas janelas quando clico em Imprimir?</summary>

O OrcaSlicer abre primeiro a própria janela Imprimir. O preparo da impressão do U1 Control abre em seguida com as suas escolhas já preenchidas. Para pular a segunda janela, mude para Especialista e desligue **Mostrar o preparo antes de enviar**. Um material diferente ainda impede a impressão. Com a U1 ocupada, **Enviar** pelo host de impressão pode guardar o arquivo para depois, mas outra impressão não pode começar.
</details>

<details>
<summary>O Imprimir fica cinza e o OrcaSlicer só oferece Exportar G-code. O que falta?</summary>

O perfil de impressora da U1 não tem endereço. O OrcaSlicer só liga **Imprimir** quando o perfil de impressora selecionado tem um, não importa o que o U1 Control saiba. Clique no ícone de Wi-Fi ao lado do nome da impressora, informe o IP da U1 e salve o perfil. No modo Automágico o U1 Control preenche sozinho com o endereço dos **Ajustes** dele (salve o perfil de impressora para manter). Depois escolha **Imprimir** na pequena seta ao lado de **Exportar arquivo G-code**.
</details>

<details>
<summary>Por que o preparo não rodou na minha impressão?</summary>

Ele roda quando o OrcaSlicer envia a impressão pelo host de impressão da U1 (**Imprimir** ou **Enviar**). Não roda em **Exportar G-code**, em **Imprimir** na página Arquivos, nem com **Use printer agents instead of print hosts** ligado. **Ajustes > Impressão > Preparo da impressão** na aba U1 Control diz se o seu perfil de processo roda o preparo.
</details>

<details>
<summary>Por que o OrcaSlicer pede para o u1control ler uma pasta temporária?</summary>

O agente de impressora lê dali o trabalho fatiado: `<temp>/orcaslicer_<id do usuário>` no macOS e no Linux. No Windows o OrcaSlicer grava o trabalho direto em `%TEMP%`, então a permissão cobre toda a pasta `%TEMP%`, só para leitura. Sem ela o agente não consegue enviar. O caminho pelo host de impressão não precisa dela.
</details>

<details>
<summary>O OrcaSlicer diz "Capability collision" (ou "Capability conflict") para "U1 print setup". O que houve?</summary>

Confira se há uma segunda instalação em **Plugins** e em **U1 Control > Ajustes > Sobre > Requisitos**. Isso pode acontecer com uma instalação por arquivo e outra pelo Orca Cloud ou com um segundo download salvo como `u1control_any (1).whl`. Se encontrar duas cópias, mantenha uma, remova a outra em **Plugins** e reinicie o OrcaSlicer. Para atualizar por arquivo, mantenha o nome original.

Se você também usa o **Set & Send**, comece com esse plugin desativado. Em **U1 Control > Ajustes > Impressão**, ative **Usar outro plugin de preparação de impressão**, salve e reinicie todas as janelas do OrcaSlicer. [Confira o perfil de rede local e conclua a troca](docs/features.md#troubleshooting-a-capability-collision) antes de imprimir.
</details>

<details>
<summary>O agente de impressora foi testado em uma U1 de verdade?</summary>

Não todo. Falta confirmar em uma impressora real: que a janela do OrcaSlicer mostra Flow Dynamics Calibration e Timelapse para este agente, que os números dos slots chegam como as cabeças 1 a 4 e que a calibração de fluxo e o timelapse definidos assim têm efeito. O [changelog](CHANGELOG.md) tem os detalhes.
</details>

<details>
<summary>Também uso o Spooler. O consumo de filamento é registrado duas vezes?</summary>

Não. Os dois plugins concordam sobre qual bobina está em qual cabeça e registram o consumo uma vez. O U1 Control dá passagem enquanto o "Keep Slots Synced" do Spooler roda. O OrcaSlicer não consegue esconder a aba de um plugin, então a aba do Spooler continua, a menos que você desligue a página dele na janela Plugins. Veja [docs/spooler-contract.md](docs/spooler-contract.md).
</details>

<details>
<summary>Uma bobina pode usar o meu perfil de filamento ajustado?</summary>

Sim. Para uma bobina do Spoolman, coloque o nome do perfil no campo extra do Spoolman `orca_filament_preset` (na bobina, ou no filamento para todas as bobinas dele; o valor da bobina vence). **Aplicar aos filamentos do projeto** passa a escolher esse perfil para o cabeçote com a bobina. Ele precisa ser um perfil de usuário seu, compatível com a impressora selecionada; se não for encontrado, o U1 Control avisa uma vez e escolhe um perfil como antes. O **Sincronizar filamentos** da aba Dispositivo do OrcaSlicer só carrega esse perfil se ele for independente (sem perfil pai). Configuração e limites: [docs/features.md](docs/features.md#your-own-filament-preset-for-a-spoolman-spool).

Para fixar um perfil de filamento exato para uma etiqueta, use **Trocar** no cartão da cabeça; a escolha fica em `matches.json`. Um mapa `profile_overrides` no arquivo de ajustes (pelo UID da etiqueta, pelo SKU ou por marca e material) é importado para `matches.json` uma vez e não é lido de novo ([como](docs/settings.md#profile-overrides)).
</details>

<details>
<summary>Aplicar aos filamentos do projeto escolhe os perfis certos, mas não as cores. Como ter os dois?</summary>

O OrcaSlicer 2.5 não deixa plugins mudarem a cor dos filamentos, então **Aplicar aos filamentos do projeto** muda só os perfis e avisa. A sincronização do próprio OrcaSlicer faz as duas coisas. Use o u1control como agente de impressora da U1 ([passos](docs/features.md#printer-agent)) e clique no botão de **sincronizar** ao lado dos filamentos do projeto, na barra lateral (ou **Sync filaments** na aba Device). Cada slot recebe a cor da cabeça e o perfil do que ela tem: o perfil do Spooler (ou o seu perfil independente) da bobina ligada à cabeça, o perfil da própria Snapmaker para uma bobina Snapmaker, ou então o Generic. [Detalhes](docs/features.md#filament-colours-in-the-project).
</details>

<details>
<summary>O U1 Control é feito pela Snapmaker?</summary>

Não. É um projeto independente, não feito nem suportado pela Snapmaker, feito a partir dos códigos públicos da Snapmaker e do U1 Extended Firmware. [Créditos](docs/credits.md).
</details>

## 🌍 Idiomas

Inglês, português do Brasil, espanhol, alemão, chinês simplificado, polonês, tcheco e russo. A página segue o idioma do OrcaSlicer (chinês tradicional mostra o simplificado; outros idiomas, inglês), ou o que você escolher em **Ajustes > Geral > Idioma e aparência**. O polonês foi pedido na [issue #20](https://github.com/bloodf/u1control/issues/20).

## 🧩 Mais plugins do bloodf

| | Plugin | O que faz | |
|:-:|---|---|---|
| <img src="https://raw.githubusercontent.com/bloodf/orca_organizer/main/assets/orca-cloud/orca_organizer-tile.png" alt="Ícone do Organizer" width="40"> | 🧩 [Organizer](https://github.com/bloodf/orca_organizer) | Organize as peças pelo contorno real e encha a mesa com mais cópias. | [Instalar](https://cloud.orcaslicer.com/p/5bf381fd42d4) |
| <img src="https://raw.githubusercontent.com/bloodf/embedder/main/assets/orca-cloud/embedder-tile.png" alt="Ícone do Embedder" width="40"> | 🧲 [Embedder](https://github.com/bloodf/embedder) | Bolsos para ímãs e NFC, com a pausa na camada certa. | [Instalar](https://cloud.orcaslicer.com/p/58222d4f9e52) |
| <img src="https://raw.githubusercontent.com/bloodf/orca_print_calculator/main/assets/orca-cloud/orca_print_calculator-tile.png" alt="Ícone do Print Calculator" width="40"> | 💰 [Print Calculator](https://github.com/bloodf/orca_print_calculator) | Preço de cada mesa: filamento, energia, mão de obra, taxas e margem. | [Instalar](https://cloud.orcaslicer.com/p/521c07cf6de2) |
| <img src="https://raw.githubusercontent.com/bloodf/spooler/main/assets/orca-cloud/spooler-tile.png" alt="Ícone do Spooler" width="40"> | 🧵 [Spooler](https://github.com/bloodf/spooler) | Seu estoque do Spoolman dentro do OrcaSlicer, com o que resta em cada bobina. | [Instalar](https://cloud.orcaslicer.com/p/50c35dcbd6f3) |
| <img src="https://raw.githubusercontent.com/bloodf/kobracontrol/main/assets/orca-cloud/kobracontrol-tile.png" alt="Ícone do Kobra Control" width="40"> | 🟣 [Kobra Control](https://github.com/bloodf/kobracontrol) | Controle sua impressora Anycubic pelo OrcaSlicer, na rede local ou pela Anycubic Cloud. | [Instalar](https://cloud.orcaslicer.com/p/59c786285255) |
| <img src="assets/orca-cloud/u1control-tile.png" alt="Ícone do U1 Control" width="40"> | 🔵 **U1 Control** · você está aqui | Controle a Snapmaker U1 pelo OrcaSlicer: cabeças, câmera, arquivos. | |
| <img src="https://raw.githubusercontent.com/bloodf/flashforgecontrol/main/assets/orca-cloud/flashforgecontrol-tile.png" alt="Ícone do Flashforge Control" width="40"> | 🟠 [Flashforge Control](https://github.com/bloodf/flashforgecontrol) | Acompanhe impressões, temperaturas e filamentos de uma Flashforge pela rede local. | [Código](https://github.com/bloodf/flashforgecontrol/tree/main) |
| <img src="https://raw.githubusercontent.com/bloodf/crealitycontrol/main/assets/orca-cloud/crealitycontrol-tile.png" alt="Ícone do Creality Control" width="40"> | 🟢 [Creality Control](https://github.com/bloodf/crealitycontrol) | Acompanhe impressões na Creality e confira o CFS em firmwares compatíveis. | [Código](https://github.com/bloodf/crealitycontrol/tree/main) |

Cada plugin funciona sozinho. Flashforge Control e Creality Control estão disponíveis como código-fonte.

## 🤝 Contribuir

Relatos de problemas, logs da impressora e pull requests são bem-vindos: comece pelo [CONTRIBUTING.md](CONTRIBUTING.md). Perguntas e ideias vão para as [Discussions](https://github.com/bloodf/u1control/discussions), problemas para as [Issues](https://github.com/bloodf/u1control/issues). Os detalhes (em inglês) estão em [Features](docs/features.md), [Settings](docs/settings.md), [Architecture](docs/architecture.md), [Firmware](docs/firmware.md), [Spooler contract](docs/spooler-contract.md), [Definitions](docs/definitions.md), [Releasing](docs/release.md) e [Credits](docs/credits.md). O [Código de conduta](CODE_OF_CONDUCT.md) vale para todos que participam.

## 📄 Licença

GPL-3.0-only. Veja [LICENSE](LICENSE).

Ao redistribuir código, preserve os avisos exigidos pela licença. Identifique e date as alterações e forneça o código-fonte correspondente quando exigido. Isso também vale para adaptações com IA. Se a ideia inspirou um trabalho independente, agradeço o crédito “Inspirado no [U1 Control](https://github.com/bloodf/u1control), de bloodf”. O crédito por inspiração é voluntário. Veja [AGENTS.md](AGENTS.md).

O modo Snapmaker Cloud segue os fatos de protocolo do código aberto do [Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer) (AGPL-3.0: a página de dispositivo e a conexão local) e do [u1-moonraker](https://github.com/Snapmaker/u1-moonraker) (GPL-3.0: a conexão de nuvem e os objetos da impressora), e da página pública de login da Snapmaker. Obrigado à Snapmaker por publicá-los. Nenhum código deles está incluído; o código de nuvem do U1 Control é próprio. O cliente MQTT vem do [Kobra Control](https://github.com/bloodf/kobracontrol) (GPL-3.0, mesmo autor).

<p align="center"><sub>by bloodf</sub></p>
