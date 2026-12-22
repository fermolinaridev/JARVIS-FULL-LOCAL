# JARVIS Link — contrato da API v1

Implementação: `link/server.py`. Cliente de referência: `tests/link_client.py`.
Testes: `tests/test_link.py`. Estado: **implementado no Core e no app Android** (`android/app/src/main/java/net/jarvis/os/link/`).

## Transporte

| Listener | Endereço | Quando |
|---|---|---|
| USB | `https://127.0.0.1:8775` no PC; no celular, o mesmo endereço via `adb reverse tcp:8775 tcp:8775` | `JARVIS_LINK=usb` ou `lan` |
| Wi-Fi | `https://<ip-privado-do-pc>:8776` | só `JARVIS_LINK=lan`; aceita apenas IPs privados (RFC 1918, loopback, 100.64/10) |

- Portas configuráveis (`JARVIS_LINK_USB_PORT`, `JARVIS_LINK_LAN_PORT`). Escolhidas fora das do PhoneBox (8765/8766).
- TLS 1.2+ com certificado autoassinado ECDSA P-256. O cliente confere o **SHA-256 do certificado (DER)**
  antes de enviar qualquer coisa; não há validação por CA nem por nome.
- HTTP/1.1 com keep-alive. REST para pedidos, SSE para eventos. Sem WebSocket (nenhuma necessidade bidirecional contínua ainda).
- O HUD desktop **não** usa esta API: continua em `http://127.0.0.1:<porta>/api/*` (ver `main.py`).

## Autenticação

- `Authorization: Bearer <token>` em todas as rotas, exceto `GET /health` e `POST /devices/pair`.
- Token de 256 bits, gerado no pareamento, guardado no Core só como SHA-256. Revogável.
- Pedidos com `Origin` ou `Sec-Fetch-Site` são recusados (403 `browser_forbidden`): só o app nativo fala com o Link.
- Escopos por dispositivo: `assistant`, `actions`, `telemetry` (padrão: os três).

## Erros

Corpo de erro: `{"ok": false, "error": {"code": "...", "message": "..."}}`.

| HTTP | code | Significado |
|---|---|---|
| 400 | `bad_json`, `bad_field`, `bad_request_id`, `bad_params`, `bad_length` | Pedido malformado |
| 401 | `unauthorized` | Token ausente, inválido ou revogado → estado `AUTH_REQUIRED` |
| 403 | `forbidden_scope`, `browser_forbidden`, `pairing_refused` | Sem permissão |
| 404 | `not_found`, `unknown_action`, `unknown_request` | |
| 409 | `assistant_busy`, `request_id_reused`, `core_restarted`, `link_off` | Conflito de estado |
| 413 | `too_large` | Corpo > 16 KiB |
| 415 | `bad_content_type` | Corpo sem `application/json` |
| 429 | `rate_limited` | 10 req/s por dispositivo (rajada 40); falhas de auth: 10 e depois 1 a cada 5 s por IP |
| 503 | `tts_unavailable` | Voz indisponível |

## Idempotência

- `request_id`: 8–64 caracteres `[A-Za-z0-9_-]`, gerado pelo cliente, **obrigatório** em `assistant/message` e `actions/execute`.
- O Core guarda os últimos 256 por dispositivo, **em memória**. Repetir o id devolve o registro (`duplicate: true`)
  sem executar de novo; o mesmo id com outro conteúdo é `409 request_id_reused`.
- `core_epoch` identifica a execução do Core. `actions/execute` exige o epoch atual; se o Core reiniciou, `409 core_restarted`.
- **Regra do cliente:** um POST que falhou depois de enviado tem resultado desconhecido. Não reenviar às cegas:
  consultar `*/status?request_id=`. Se o registro existe, usar o resultado. Se não existe e o epoch é o mesmo,
  repetir com o **mesmo** id é seguro. Se o epoch mudou, perguntar ao usuário.

## Rotas

### Conectividade

`GET /api/v1/health` — público.
```json
{"ok": true, "service": "jarvis-core", "api": "v1", "core_id": "9c799ce0e527a7b6", "core_epoch": "eca2f13b", "time": 1797546230.7}
```

`POST /api/v1/devices/pair` — público, limitado por IP. Corpo `{"code": "12345678", "name": "Galaxy A20"}`.
Resposta `{"ok": true, "device_id": "dev_…", "token": "…", "scopes": [...], "core_id": "…", "core_epoch": "…"}`.
O código vem do HUD (botão LINK): 8 dígitos, 2 minutos, uso único, morre após 5 erros.
O HUD também mostra `jarvis-link://pair?v=1&fp=<sha256>&code=<código>&usb=8775[&lan=8776&hosts=ip1,ip2]` e o QR do mesmo link.
`GET /state` traz `lan: {port, hosts}` quando o Wi-Fi está ligado (senão `null`): o aparelho já pareado aprende o caminho pelo cabo.

`POST /api/v1/devices/revoke` — o próprio dispositivo se desvincula. Corpo `{}`.

`GET /api/v1/capabilities` — o que este Core oferece agora: `features` (booleans), `actions` (catálogo, se tiver o escopo), `limits`.

`GET /api/v1/state` — snapshot para reconstruir a interface após reconectar:
```json
{"ok": true, "api": "v1", "core_epoch": "…", "time": 0, "last_event_id": "eca2f13b-7",
 "device": {"id": "…", "name": "…", "scopes": [...], "last_seen": 0, "last_transport": "usb"},
 "transport": "usb", "assistant": {"busy": false, "request_id": null},
 "llm": {"ok": true, "model": "qwen3:4b-instruct-2507-q4_K_M", "detail": "…"},
 "tts": {"loaded": true, "device": "cpu", "device_requested": "cpu", "error": null}, "mode": null}
```

`GET /api/v1/events` — SSE (ver abaixo). Header `Last-Event-ID` ou `?last_event_id=` para retomar.

### Assistente (escopo `assistant`)

`POST /api/v1/assistant/message` — `{"request_id": "…", "text": "…"}` (até 2000 caracteres). `202` com o registro.
O andamento chega por eventos. Um turno por dispositivo (`409 assistant_busy`). Cada dispositivo tem conversa própria;
os fatos lembrados (`remember`) são compartilhados.

`POST /api/v1/assistant/cancel` — `{"request_id": "…"}`. Interrompe na próxima etapa; o histórico fica coerente.

`GET /api/v1/assistant/status[?request_id=…]` — registro (`status`: `accepted|running|completed|failed|cancelled`,
`result.text`) ou `{"busy", "request_id"}`.

`POST /api/v1/assistant/speech` — `{"text": "…", "language": "pt"}` (até 600 caracteres) → `audio/wav` com a voz
atual do Core (XTTS-v2, a mesma do HUD). O app pede frase a frase e toca em ordem.

`POST /api/v1/assistant/audio` (envio de áudio para STT) — **não existe ainda** (`features.assistant_audio_upload=false`).

### Telemetria (escopo `telemetry`)

`GET /api/v1/telemetry/system[?processes=1][&detail=1]` — coleta compartilhada, no máximo 1 vez por segundo para todos os clientes.
Métrica indisponível é `null` e aparece em `unavailable`; nunca 0. Com `detail=1` (System Monitor) vêm também uso por
núcleo, clock/temperatura/potência da CPU (só com LibreHardwareMonitor), RAM disponível, discos, leitura/escrita,
processos por CPU e por RAM (`processes=1`) e o bloco `ai` (modo, Ollama, modelo carregado e VRAM, voz, STT).
Ver `TELEMETRY.md`.

### Game Mode (fase 6)

| Rota | Escopo | Corpo / resposta |
|---|---|---|
| `GET /api/v1/telemetry/game` | `telemetry` | formato padronizado (`game_name`, `fps_current`, `fps_average`, `fps_1_percent_low`, `fps_0_1_percent_low`, `rendered_fps`, `displayed_fps`, `frame_time_ms`, `frame_time_graph_ms`, GPU/CPU/RAM, `provider`, `available_metrics`, `window_s`) |
| `GET /api/v1/game/status` | `telemetry` | detecção, sessão atual, provedor de FPS e biblioteca de jogos |
| `POST /api/v1/game/control` | `actions` | `{"op": "start"\|"stop"\|"add"\|"remove"\|"detect", "exe"?, "name"?, "enabled"?}` |

Ação `screen.capture` (catálogo): captura a tela do PC em `Imagens/JARVIS`; o cliente não escolhe o caminho.
Eventos `game.started` `{game_name, executable_name, process_id, fps_provider, fps_error}` e
`game.ended` `{game_name, executable_name, duration_s, reason}`. Detalhes: `GAME_MODE.md`.

### Layout e widgets (fase 10)

| Rota | Escopo | Resposta |
|---|---|---|
| `GET /api/v1/layout` | `assistant` | `{version, revision, updated_at, pages:[{id, name, accent, widgets:[{type, w, h, config}]}], night, game}` |
| `GET /api/v1/widgets` | `assistant` | registro: `{grid_cols, widgets, templates, game_metrics}` |

Evento `layout.changed` `{revision}`. Edição só pelo editor local do PC (`/api/layout` no servidor desktop).
Detalhes: `WIDGETS.md`.

### Energia (fase 9)

| Rota | Escopo | Corpo / resposta |
|---|---|---|
| `GET /api/v1/power/info` | `telemetry` | `{hostname, lan:{interface, mac, ip, broadcast, wired, speed_mbps}, wol:{port, windows:{wake_armed, wake_programmable, fast_startup, ready, problems}}}` |
| `POST /api/v1/power/off` | `actions` | `{"op": "ask"}` → `{state: "ask", confirm, expires_in}`; `{"op": "confirm", "confirm"}` → `{state: "countdown", seconds}` (409 `confirm_invalid` se vencido, usado ou de outro aparelho); `{"op": "cancel"}`. Evento `power.off`: `countdown`, `cancelled`, `off`, `failed` |

O Magic Packet é enviado pelo próprio celular (o Core está desligado nessa hora). Detalhes: `WAKE_ON_LAN.md`.

### Media Center (fase 8)

| Rota | Escopo | Corpo / resposta |
|---|---|---|
| `GET /api/v1/media` | `telemetry` | `{provider:"windows-gsmtc", now_ms, session:{app, title, artist, album, status, position_s, duration_s, updated_ms, can, cover}, sessions}` (`cover` = id da capa, muda com a faixa) |
| `GET /api/v1/media/cover` | `telemetry` | `{ok, id, data}`: `data` é um data URI PNG/JPEG (até 2 MB) ou `null` se o Windows ainda não a entregou |
| `POST /api/v1/media/control` | `actions` | `{"cmd": "toggle"\|"play"\|"pause"\|"next"\|"prev"}` |

Detalhes: `MEDIA.md`.

### Development Center (fase 7)

| Rota | Escopo | Corpo / resposta |
|---|---|---|
| `GET /api/v1/dev` | `telemetry` | `{repos:[{name, branch, upstream, ahead, behind, changed_files, commits, ci:{pr, run}}], agents:[{id, tool, project, model, title, state, runtime_s}], sources, quotas:null}` |
| `POST /api/v1/dev/hook` | sem token de aparelho | só no listener 127.0.0.1, cabeçalho `X-JARVIS-Hook` com a chave local; usado por `scripts/jarvis_dev_hook.py` |

Eventos `dev.agent` (estado de uma sessão) e `dev.attention` `{agent, reason}` (pede permissão ou resposta).
Detalhes: `DEV_CENTER.md`.

### Command Center (fase 4)

| Rota | Escopo | Corpo / resposta |
|---|---|---|
| `GET /api/v1/modes` | qualquer | `{mode, label, previous, available, llm_allowed, speech_allowed, real:{llm_loaded, ollama_models, tts_loaded}}` |
| `POST /api/v1/modes/set` | `actions` | `{"request_id", "mode"}` → idem + `effects`; repetir o `request_id` não reaplica |
| `GET /api/v1/weather` | qualquer | Open-Meteo, 7 dias, da cidade padrão; `{configured:false}` sem cidade |
| `POST /api/v1/weather/city` | `assistant` | `{city:"Jundiaí, São Paulo"}` troca a cidade padrão; 404 `city_not_found`; evento `weather.changed` |
| `GET /api/v1/agenda` | `assistant` | próximos compromissos e últimas notas do Core |
| `POST /api/v1/notes/sync` | `assistant` | `{"notes":[{id, text, ts}]}` (até 50) → `{accepted, created}`; deduplica pelo `id` |

Modos: `normal`, `standby` (descarrega LLM e voz agora), `developer` (LLM residente por `JARVIS_DEV_KEEP_ALIVE`,
padrão 2h, carregado em segundo plano), `gaming` (descarrega LLM e voz, `GET /media` responde "pausado no modo jogo"; `assistant/message` e `assistant/speech`
respondem `409 mode_blocks_llm`, exceto frases resolvidas sem LLM como clima, volume e mídia, / `mode_blocks_speech`), `research` (sem efeito automático). Só o modelo do JARVIS
é descarregado: outros modelos do Ollama ficam. O modo é salvo (o `gaming` não sobrevive a um reinício).

### Ações (escopo `actions`)

`POST /api/v1/actions/execute` — `{"request_id", "action", "params", "core_epoch"}`. Só IDs do catálogo:

| action | params |
|---|---|
| `media.play_pause`, `media.next`, `media.previous`, `media.stop`, `volume.mute` | nenhum |
| `volume.up`, `volume.down` | `steps` 1–20 (4) |
| `volume.set` | `percent` 0–100 |
| `app.open` | `name` ∈ bloco de notas, calculadora, explorador, navegador/edge, chrome, firefox, spotify, paint, whatsapp |

`GET /api/v1/actions/status?request_id=…` — registro, ou `404 {"status": "unknown", "core_epoch"}`.

`POST /api/v1/actions/confirm` — **reservado**: nenhuma ação do catálogo é crítica hoje. Ações de energia (fase 5)
vão exigir confirmação explícita vinculada ao `request_id`.

### Previstas, não implementadas

`/dashboard/config`, `/telemetry/subscriptions`, `/sync` geral (só notas existem).
Aparecem em `capabilities.features` como `false` até existirem.

## Eventos (SSE)

Cada mensagem SSE tem `id:`, `event:` (o tipo) e `data:` com o envelope:
```json
{"v": 1, "id": "eca2f13b-12", "type": "assistant.response.delta", "ts": 1797546235.1,
 "device_id": "dev_…", "session_id": null, "request_id": "rq_…", "payload": {"text": "São 19h24"}}
```

- **Um canal por dispositivo.** Nada é transmitido a todos; um dispositivo nunca vê a conversa de outro.
- Buffer dos últimos 512 eventos. Retomada com `Last-Event-ID`. Se o id é de outra execução do Core ou já saiu
  do buffer, o primeiro evento é `sync.required` → buscar `GET /state`.
- Um stream novo do mesmo dispositivo fecha o anterior (failover USB↔Wi-Fi sem stream duplicado).
- Comentário `: ping` a cada 15 s sem eventos; `retry: 3000`.

| Tipo | payload |
|---|---|
| `assistant.thinking` | `{}` |
| `assistant.tool` | `{name}` (sem argumentos: podem ser privados) |
| `assistant.tool.completed` | `{name, ok}` |
| `assistant.response.delta` | `{text}` (pedaços de ~80 ms) |
| `assistant.response.completed` | `{text}` |
| `assistant.cancelled` | `{}` |
| `assistant.error` | `{message}` |
| `action.completed` / `action.failed` | `{action, ok}` |
| `mode.changed` | `{mode, previous, by, effects, state}` (de novo quando a pré-carga do modo dev termina) |
| `sync.required` | `{reason, core_epoch}` (sem id) |

Previstos para fases seguintes: `core.ready`, `core.unavailable`, `telemetry.*`, `game.*`, `mode.changed`,
`dashboard.updated`, `development.*`, `media.updated`, `notification.created`. `assistant.listening` é estado local do app.
`connection.changed` também é local: só o celular sabe qual transporte está ativo.

## Sequência de reconexão (cliente)

1. Conectar pelo transporte de maior prioridade disponível (USB → Wi-Fi), conferindo o pin.
2. `GET /state` (autentica e dá o snapshot e o `core_epoch`).
3. Abrir `/events` com o último id recebido; em `sync.required`, voltar ao passo 2.
4. Enviar pendências locais (fase 7: `/sync`).
5. Atualizar widgets e mostrar o transporte ativo.

Tentativas com backoff exponencial e jitter (o app Android usa 1 s → 15 s: no cabo cada tentativa é só uma conexão local).

## Compatibilidade

- `/api/v1` é versionado: mudanças incompatíveis vão para `/api/v2`; campos novos podem aparecer a qualquer momento
  (clientes devem ignorar o que não conhecem).
- A API do HUD (`/api/send_message`, `/api/tts`, `/api/events`…) não muda e não é acessível pelo Link.
