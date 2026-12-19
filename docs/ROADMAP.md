# Roadmap — estado real

Roadmap consolidado (JARVIS OS + PhoneBox, 2026-12-17). Dispositivo principal: **Galaxy A20**.
Critérios completos: `CLAUDE.md`. Detalhes técnicos: `ARCHITECTURE.md`, `API_CONTRACT.md`.

| Fase | Estado |
|---|---|
| 0 — Voz (antiga fase 1) | **Concluída** para o JARVIS OS: XTTS-v2 preservado; na placa de vídeo por padrão desde 2026-12-19 (pedido do usuário). Pendências de voz abaixo não bloqueiam |
| 1 — Auditoria e referência | **Concluída**: `PROJECT_AUDIT.md`, `PHONEBOX_RESEARCH.md`, `ARCHITECTURE.md`, `API_CONTRACT.md` |
| 2 — JARVIS Link | **Concluído pelo USB** (Core + app no A20); falta o Wi-Fi real |
| 3 — Base Android | **Em uso no A20**; QR no HUD do PC, lido pela câmera do celular (leitura real não testada) |
| 4 — Assistant e Command Center | **Concluída** (1.3.0): lembretes, conversa guardada, última leitura offline, trava e trocas de página, modos com estado real, clima de qualquer cidade, agenda, sync de notas |
| 5 — System Monitor | **Concluída** (07d5a05; coleta de processos 100× mais barata na fase 12). CPU temp só com LibreHardwareMonitor |
| 6 — Game Mode | **Concluída** (eaec121, 287c0e4): FPS pelo PresentMon no A20; falta conferir com um jogo real; FrameView não integrado |
| 7 — Development Center | **Concluída** (1.3.0: cota do Claude Code); hooks e linha de status não instalados nas suas configs |
| 8 — Media Center | **Concluída** (1.3.0: playlists por pasta, volume e saída do PC); permissão de músicas e controles do PC não acionados no teste |
| 9 — Night Mode, Wake-on-LAN | **Concluída** (e038ce0); despertar físico depende de BIOS/driver |
| 10 — Widgets, templates, editor visual | **Concluída** (3010ad6) |
| 11 — Launcher, quiosque, Device Owner | **Concluída sem Device Owner** (e6a94b4): fixação + PIN testados; Lock Task completo não testado |
| 12 — Pesquisa, benchmarks, Kaggle | **Concluída em parte** (a2a0c06): custo do Core e tool calling medidos; Kaggle e FPS não executados |

## Fase 2 — JARVIS Link

- [x] API v1 versionada, REST + SSE (`link/server.py`)
- [x] TLS com certificado autoassinado e pin; token por dispositivo (hash), escopos, revogação
- [x] Pareamento por código no HUD + URI para QR
- [x] Listener USB (127.0.0.1:8775) e Wi-Fi opcional (:8776, só IPs privados)
- [x] Eventos por dispositivo com `Last-Event-ID`, `sync.required`, stream novo substitui o antigo
- [x] Idempotência (`request_id`, `core_epoch`, `/actions/status`)
- [x] Conversa por dispositivo; política de ferramentas para turnos remotos
- [x] Ações por ID (mídia, volume, apps seguros)
- [x] adb: `track-devices`, `reverse --no-rebind`, conflito detectado; scripts de setup/conexão/instalação/diagnóstico
- [x] Cliente de referência com failover USB → Wi-Fi (`tests/link_client.py`); 33 testes
- [x] Teste ponta a ponta com o Core real e o Ollama (pareamento, pergunta, recusa de shell, revogação)
- [x] Túnel `adb reverse` real com o A20 e medida de latência pelo celular (2026-12-18, ~8–15 ms de rede)
- [ ] Wi-Fi a partir do A20 (firewall do Windows, rede real)
- [ ] Avaliar Android Open Accessory / tethering só se o adb se mostrar instável no uso real

## Fase 3 — Base Android (MVP em 2026-12-18)

- [x] Projeto Kotlin `android/` (pacote `net.jarvis.os`), Gradle wrapper 9.4.1, AGP 9.2.1, minSdk 26, sem AndroidX
- [x] WebView só com `file:///android_asset/hud/` (CSP, navegação e rede bloqueadas); HUD Lite com a paleta do desktop
- [x] Porta do `link_client.py` para Kotlin (`link/LinkClient.kt`): estados, pin no handshake, failover, idempotência; SSE com retomada e backoff (`EventStream.kt`)
- [x] Ponte JS↔Kotlin estreita (`MainActivity.Bridge`): só comandos de alto nível; token e pin nunca vão para a WebView
- [x] Pareamento por código (lê o certificado pelo USB e o usuário confere o fingerprint) ou link `jarvis-link://pair` (sempre com confirmação); token cifrado com chave do Android Keystore, sem backup
- [x] Voz: o app pede `/assistant/speech` frase a frase e toca em ordem (fila cancelável, WAV não fica salvo)
- [x] Tela sempre acesa com o app aberto; modo imersivo
- [x] Testes unitários JVM do lado Android (23: pin, failover, recuperação de ação, parsers) — instrumentados ainda não
- [x] QR do pareamento no HUD do PC (`link/qr.py`); a câmera do celular abre o link no app. Falta ler com uma câmera real
- [x] Endereço do Wi-Fi aprendido pelo cabo ou digitado
- [x] Início do Core com o Windows (`scripts/autostart.ps1`), desligado até você decidir
- [x] **Requisito: voz pelo microfone do celular.** Push-to-talk com o reconhecedor do sistema e indicador de microfone. Fala real
  transcrita no A20 (2026-12-18). Sem o pacote PT-BR offline (caso do A20, erro 13) o app repete online: precisa de internet e o áudio vai para o Google
- [x] Reconhecimento de voz local (Vosk): reserva quando não há internet, ou fixo pelo menu (`WAKE_WORD.md`). Queda de rede real não testada
- [x] Palavra de ativação "JARVIS" no aparelho (`WAKE_WORD.md`); falta validar com voz humana no dia a dia
- [x] Nome e pedido na mesma frase ("Jarvis, que horas são?"), transcrito no aparelho
- [x] Modo ambiente anti burn-in (preto puro, deslocamento, brilho baixo) e modo noturno (22h–7h)
- [x] Funções offline: timers, alarmes (som de alarme do aparelho), notas e hora; fallback local quando o Core cai
- [x] Biblioteca de voz offline: frases fixas sintetizadas pelo Core e guardadas no aparelho
- [x] Painel do PC (CPU, RAM, GPU via nvidia-smi, disco, rede, uptime)
- [x] Sincronização de notas com o Core (fase 4, idempotente)
- [x] Alarmes e timers tocam com o app fechado ou a tela bloqueada (`AlarmBell`, `RELEASE.md`)
- [x] Notas, timers e alarmes em SQLite (`LocalStore`), com migração do formato antigo
- [x] Assinatura de release, instalada no A20 (`RELEASE.md`)

## Voz — pendências herdadas (não bloqueiam o JARVIS OS)

- [x] Avaliação auditiva CPU x GPU: o usuário preferiu a GPU (2026-12-19). int8 não avaliado
- [ ] Streaming real em `/api/tts`; cancelamento no servidor; descarregar o modelo
- [x] Biblioteca de respostas offline com a voz atual (no Android, `VoiceLibrary`) — a voz definitiva ainda depende da avaliação auditiva

## Documentos por fase

`TELEMETRY.md` (5), `GAME_MODE.md` (6), `DEV_CENTER.md` (7), `MEDIA.md` (8), `WAKE_ON_LAN.md` (9), `WIDGETS.md` (10),
`KIOSK.md` (11), `PERFORMANCE.md` seção "Fase 12". Estado curto: `STATUS.md`.
