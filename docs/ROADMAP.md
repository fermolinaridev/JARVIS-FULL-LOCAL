# Roadmap — estado real

Roadmap consolidado (JARVIS OS + PhoneBox, 2026-12-17). Dispositivo principal: **Galaxy A20**.
Critérios completos: `CLAUDE.md`. Detalhes técnicos: `ARCHITECTURE.md`, `API_CONTRACT.md`.

| Fase | Estado |
|---|---|
| 0 — Voz (antiga fase 1) | **Concluída** para o JARVIS OS: XTTS-v2 em CPU por padrão, preservado. Pendências de voz abaixo não bloqueiam |
| 1 — Auditoria e referência | **Concluída**: `PROJECT_AUDIT.md`, `PHONEBOX_RESEARCH.md`, `ARCHITECTURE.md`, `API_CONTRACT.md` |
| 2 — JARVIS Link | **Concluído pelo USB** (Core + app no A20); falta o Wi-Fi real |
| 3 — Base Android | **MVP funcionando no A20** (pareamento, conversa, voz, ações); faltam itens abaixo |
| 4 — Assistant e Command Center | Pendente |
| 5 — System Monitor (NVML, telemetria central) | Pendente |
| 6 — Game Mode (PresentMon, FrameView, detecção de jogos) | Pendente |
| 7 — Development Center | Pendente |
| 8 — Media Center | Pendente |
| 9 — Night Mode, autonomia, Wake-on-LAN | Pendente |
| 10 — Widgets, templates, editor visual | Pendente |
| 11 — Launcher, quiosque, Device Owner | Pendente |
| 12 — Pesquisa, benchmarks, Kaggle | Pendente |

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

- [x] Projeto Kotlin `android/` (pacote `net.jarvis.os`), Gradle wrapper 9.4.1, AGP 9.2.1, minSdk 24, sem AndroidX
- [x] WebView só com `file:///android_asset/hud/` (CSP, navegação e rede bloqueadas); HUD Lite com a paleta do desktop
- [x] Porta do `link_client.py` para Kotlin (`link/LinkClient.kt`): estados, pin no handshake, failover, idempotência; SSE com retomada e backoff (`EventStream.kt`)
- [x] Ponte JS↔Kotlin estreita (`MainActivity.Bridge`): só comandos de alto nível; token e pin nunca vão para a WebView
- [x] Pareamento por código (lê o certificado pelo USB e o usuário confere o fingerprint) ou link `jarvis-link://pair` (sempre com confirmação); token cifrado com chave do Android Keystore, sem backup
- [x] Voz: o app pede `/assistant/speech` frase a frase e toca em ordem (fila cancelável, WAV não fica salvo)
- [x] Tela sempre acesa com o app aberto; modo imersivo
- [ ] Testes automatizados do lado Android (unitários do parser/cliente; instrumentados)
- [ ] Leitor de QR no app (hoje: código digitado ou link via adb/app de câmera)
- [ ] Entrada por voz (STT) e palavra de ativação; indicador de microfone
- [ ] Proteção contra burn-in do AMOLED (escurecer/deslocar o HUD ocioso)
- [ ] Funções locais offline (alarmes, timers, notas) e armazenamento local (Room/SQLite)
- [ ] Assinatura de release (hoje só APK de debug)

## Voz — pendências herdadas (não bloqueiam o JARVIS OS)

- [ ] Avaliação auditiva do usuário (CPU x GPU, original x int8)
- [ ] Streaming real em `/api/tts`; cancelamento no servidor; descarregar o modelo
- [ ] Biblioteca de respostas offline com a voz aprovada (para o Android)

## Documentos previstos

`TELEMETRY.md` (fase 5) e `GAME_MODE.md` (fase 6) serão criados quando essas fases começarem.
