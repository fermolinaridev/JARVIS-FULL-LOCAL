# Status (2026-12-22)

**Estado:** fases 1–12 do roadmap do JARVIS OS implementadas e testadas no Galaxy A20 pelo USB (detalhes e
lacunas em `ROADMAP.md`). Falta o que depende de decisão, download ou ação física do usuário (lista abaixo).
**Branch:** `main` (o PR #2 do JARVIS OS já foi mesclado); aviso de bateria em `feat/aviso-bateria`.

## Como usar

1. PC: `start.bat` (Link USB ligado). A20 no cabo com depuração USB; app **J.A.R.V.I.S.** já pareado.
2. Tela inicial (Command Center): relógio, clima, PC, bateria, timers, **modos** (normal, dev, jogo, standby,
   pesquisa), agenda e atalhos: ASSISTENTE, MONITOR, JOGO, DEV, MÍDIA, NOITE, NOTAS, MENU e as páginas
   personalizadas (Essencial, Gamer, …).
3. Voz/texto sem PC: timers, alarmes, notas, hora, "modo gamer", "tocar música no celular", "boa noite",
   "ligue meu computador".
4. Editor de painéis no PC: `http://127.0.0.1:<porta do HUD>/editor` (fixe a porta com `JARVIS_PORT=8765`).
   **Clima:** a cidade padrão fica só no PC (`link_data/weather.json`). Trocar: tocar no cartão do clima ou dizer "muda o
   clima para Santos". Perguntar: "qual o clima em Londres amanhã?" (até 7 dias, sem LLM, precisa do PC). O nome da
   cidade vai para o Open-Meteo.
   **Deitado:** o app gira sozinho; Menu → TELA fixa em pé ou deitado.
5. Menu (☰): voz, notas, modo noturno, **modo quiosque** (PIN), abrir ao ligar, tela inicial, configurações.

## Abrir WhatsApp e playlists do Spotify no PC (2026-12-22)

- **WhatsApp:** o pedido vinha do celular e o app não estava na lista liberada (`SAFE_APPS`). Agora está; "no PC", "por favor" etc. não atrapalham
  mais o nome, a janela vem para a frente, e app não liberado recebe uma resposta clara.
- **Spotify:** abre a playlist salva pelo link, sem busca; não começa a tocar sozinho (`MEDIA.md`). Acabou a tecla de play às cegas e o "Tocando" falso.
- **Hora e data** vêm direto do relógio: o 4b respondeu 14h38 às 15h38 sem consultar a ferramenta.
- **IA online grátis (`online_ai.py`):** perguntas gerais vão para a Groq (`openai/gpt-oss-120b`, com busca na web); comandos, notas, memória e
  arquivos ficam no modelo local, que também responde se faltar chave, internet ou cota. Aparece como ferramenta `pergunta_online`.
  Chave do usuário em `link_data/groq_key.txt` (lida a cada pergunta). Desligar: esvaziar o arquivo. No modo jogo continua bloqueado.
  Medido com a chave real (2026-12-22): cerca de 2 s por resposta, busca na web incluída no plano grátis; limite de 100 perguntas/dia e 8 mil
  tokens/min por modelo (uma pergunta com busca gasta de 3 a 5 mil). Quando o 120b espera a cota, o `gpt-oss-20b` responde; depois, o local.

## Aviso de pouca bateria ao desligar o PC, app 1.7.1 (2026-12-22)

- O PC desligou (Core fora do ar e celular sem energia por 20 s) com o celular abaixo de 30%: avisa por voz e na tela, uma vez. O aviso some
  ao pôr na tomada, no OK ou em 2 min. Reiniciar só o Core não avisa. Lógica em `LowBatteryWatch.kt`.
- Testado no A20 simulando 24% e a queda da conexão; falta ver num desligamento real do PC. O app precisa estar aberto.
- **Decisão do usuário:** não mexer na energia USB da BIOS; ele põe o celular no carregador.

## Desligar o PC e botão do microfone, app 1.7.0 (2026-12-19)

- **Desligar o PC:** tocar em COMPUTADOR, menu → DESLIGAR O COMPUTADOR, ou "Jarvis, desliga o computador". Pergunta, espera o "sim" (toque ou
  voz) e conta 10 s, ainda canceláveis. Sem `/f`: programa com trabalho não salvo segura o desligamento. No PC, o mesmo pedido abre a
  confirmação do HUD. `JARVIS_POWER_DRY=1` percorre tudo sem desligar. O comando real do Windows ainda não foi executado em teste.
- **Microfone:** botão ao lado do USB. Desligado, nem "JARVIS" nem o ditado abrem o microfone. O modo jogo desliga sozinho e devolve ao sair;
  religar à mão durante o jogo vale até o próximo jogo.
- Religar o PC pelo celular depende do Wake-on-LAN, ainda não habilitado na BIOS e no Windows (`WAKE_ON_LAN.md`).

## Modo jogo leve (2026-12-19)

Pedido do usuário: no modo jogo, no máximo 100 MB e nada na placa; a volta pode demorar. A voz foi para um processo próprio, encerrado no
modo jogo. Medido: 9 a 22 MB de RAM e 55 a 60 MB reservados; a voz volta em 26 s. Detalhes em `GAME_MODE.md` e `PERFORMANCE.md`.
Corrigido junto: abrir o atalho com o JARVIS já aberto não fazia nada (o `jarvis.log` ficava preso) e a porta agora é 8765 sempre que
estiver livre. Falta testar com um jogo real.

## Tela "tocando agora" com a capa, app 1.6.0 (2026-12-19)

Capa grande, título, progresso e botões, para a música do PC e a do celular; abre sozinha com o aparelho parado. Detalhes e o que falta
testar em `MEDIA.md`. Depende do usuário: entrar no Spotify do A20 e ligar o acesso em MÍDIA → MOSTRAR A CAPA DA MÚSICA.

## Clima e Spotify sem o PC, app 1.5.0 (2026-12-19)

Com o Core fora, o A20 consulta o Open-Meteo direto pelo Wi-Fi (`local/LocalWeather.kt`): cartão, previsão, perguntas de qualquer cidade
e troca da cidade padrão, que vai para o Core quando ele volta. A resposta é falada com frases guardadas na voz do JARVIS (177 no
total); o nome da cidade só aparece no texto. Spotify: atalho na tela inicial, "abre o Spotify" e botões de toque que mandam a tecla de mídia do
Android; sem o PC, as teclas de mídia da tela inicial e do assistente passam a ser do celular. A música abaixa enquanto o JARVIS fala.
`minSdk` passou de 24 para 26.
Testado no A20 com o Core parado: clima (duas cidades), troca de cidade, abrir o Spotify, volume. **Não testado:** tocar/pausar/pular no
Spotify e a música abaixando, porque o app do celular ainda está sem login.

## Voz na placa de vídeo, app 1.4.0 (2026-12-19)

O usuário achou a voz em CPU pior e lenta. Agora: `JARVIS_TTS_DEVICE=auto` (CUDA se houver); o Core carrega a voz ao
iniciar, também com o Windows; o modo jogo/standby a descarrega e ela volta ao sair. O app fala cada frase assim que o LLM a
escreve (`SentenceFeeder`) e busca a próxima enquanto toca. Textos longos não caem mais no caminho lento por falta do
spaCy (`_split_text`). As frases guardadas no aparelho são regravadas (`VoiceLibrary.REVISION`). Números em `PERFORMANCE.md`.
Reverter para CPU: `JARVIS_TTS_DEVICE=cpu`. 
**1.4.1:** a voz soava robótica; o usuário ouviu variações e aprovou. Cada frase agora é gerada separada (antes os pontos viravam
vírgulas e grudavam as frases), com parâmetros mais soltos (`TEMPERATURE` etc. em `tts_engine.py`). O usuário não disse a letra da
versão preferida; foi aplicada a C.
**1.4.2:** na placa, cada frase é gerada em 4 versões e só a mais parecida com a amostra é falada (`CANDIDATES`). Próximo ganho
de semelhança depende de amostra mais longa e limpa ou de outro motor (ver `PERFORMANCE.md`).

## App 1.3.0 (2026-12-18)

Auditoria da especificação contra o código: estes itens faltavam, embora as fases constassem como concluídas. Feitos agora:
perguntas de hardware sem LLM; lembretes com texto; conversa guardada no aparelho (últimas mensagens, Menu → LIMPAR CONVERSA); clima e
agenda offline com a hora da leitura; TRAVAR PÁGINA e TROCAS AUTOMÁTICAS; QR no HUD do PC; endereço do Wi-Fi aprendido pelo
cabo; playlists por pasta; volume e saída de áudio do PC; cota do Claude Code; script de início com o Windows.

Decidido não fazer: aprovar permissões de agentes pelo celular, Antigravity e FrameView (sem interface pública), refazer a voz.

## Feito nesta rodada (fases 4–12)

| Fase | Commit | Doc |
|---|---|---|
| 4 Command Center, modos, clima, agenda, sync de notas | 22c050c | `API_CONTRACT.md` |
| 5 System Monitor detalhado | 07d5a05 | `TELEMETRY.md` |
| 6 Game Mode (detecção de jogos, PresentMon) | eaec121 | `GAME_MODE.md` |
| 7 Development Center (git, gh, hooks) | f4a811d | `DEV_CENTER.md` |
| 8 Media Center (GSMTC no PC, player local) | 0e425dc | `MEDIA.md` |
| 9 Night Mode e Wake-on-LAN | e038ce0 | `WAKE_ON_LAN.md` |
| 10 Widgets, templates, editor visual | 3010ad6 | `WIDGETS.md` |
| 11 Quiosque, PIN, Device Owner opcional, boot | e6a94b4 | `KIOSK.md` |
| 12 AI Lab: benchmark do Core, tool calling, Kaggle | a2a0c06 | `PERFORMANCE.md` |

## Testes

```powershell
venv\Scripts\python.exe -m unittest discover -s tests
powershell -ExecutionPolicy Bypass -File scripts\get_vosk_model.ps1   # uma vez, antes de compilar o APK
cd android; .\gradlew.bat testDebugUnitTest
```

Python: 160 testes OK. Android: testes JVM OK (comandos locais, WoL, pin, failover, parsers).
Cada fase foi conferida no A20 com capturas de tela; o que **não** foi testado está no doc de cada fase.

## Precisa de você

1. **Girar o A20 de verdade:** as telas deitadas foram conferidas forçando a posição pelo menu, não virando o aparelho.
2. **Sensores:** FPS e temperatura/clock/potência da CPU funcionando no A20 (2026-12-18). Falta rodar o atalho
   "JARVIS - liberar sensores" mais uma vez para ligar a **senha do LHM** (`TELEMETRY.md`), e de novo após
   cada reinício do PC. Falta também testar o FPS com um jogo real.
3. **Hooks e linha de status do Claude Code/Codex** nas suas configs (`DEV_CENTER.md` tem o trecho pronto).
4. **Wake-on-LAN:** BIOS (Power On by PCI-E, ErP desligado) e driver Realtek; hoje o Windows não tem nenhum
   dispositivo armado para acordar (`WAKE_ON_LAN.md`).
5. **Wi-Fi do A20:** regra de firewall só para rede privada.
6. **Músicas:** conceder a permissão no app. O microfone já funciona (2026-12-18), com internet.
   **Palavra de ativação:** ligada no A20; testar com a sua voz, de perto e de longe, e dizer se erra ou dispara à toa (`WAKE_WORD.md`).
7. **Quiosque completo:** `adb shell dpm set-device-owner …` só se quiser (aparelho sem contas; `KIOSK.md`).
8. **Modelo:** o `qwen3:8b` acertou mais ferramentas (96% x 85%) e é mais lento; decidir se usa no modo dev.

## Limitações conhecidas

- Diálogos nativos do HUD conferidos no A20 (2026-12-18): PIN oculto e avisos visíveis sobre o menu. Não há PIN de
  quiosque gravado no aparelho.
- FPS conferido com uma janela animada, não com um jogo; impacto em FPS com protocolo pronto, não executado.
- Modo jogo: sem LLM e sem voz sintetizada; clima, hora, volume e mídia respondem (só em texto, fora as frases guardadas).
- Notebook do Kaggle não executado (precisa da sua conta).
- `adb shell svc power stayon usb` ligado no A20 para desenvolvimento (desfazer: `svc power stayon false`).
- APK de release assinado no A20 (1.7.1). Falta o usuário copiar a chave para um lugar seguro (`RELEASE.md`).

## Reverter

- Link: `set JARVIS_LINK=off`. Layout: apagar `link_data/layout.json` (volta ao padrão).
- App: `adb uninstall net.jarvis.os` apaga token, notas, timers, layout, PIN e a voz offline.
- Código: `main` intacta; tudo em `feat/jarvis-os` (PR #2).

## Próximo passo

Itens 1–7 acima (cada um destrava uma parte já pronta), incluindo ler o QR com a câmera e decidir se o Core inicia com o Windows.
