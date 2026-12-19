# Arquitetura — JARVIS OS

Estado em 2026-12-17. O que está marcado como *previsto* ainda não existe no código.

## Componentes

| Componente | Onde | Estado |
|---|---|---|
| **JARVIS Core** | Python, este repositório (`main.py`, `brain.py`, `tools.py`, `tts_engine.py` em processo próprio via `tts_proxy.py`/`tts_worker.py`…) | Existe: HUD desktop, LLM (Ollama), ferramentas, memória, voz XTTS-v2 |
| **JARVIS Link** (lado PC) | `link/` | **Implementado**: API v1 autenticada, USB e Wi-Fi, eventos por dispositivo, adb |
| **JARVIS Link** (lado Android) | `android/` (*previsto*, fase 3) | Especificado pelo cliente de referência `tests/link_client.py` |
| **JARVIS OS** | App Kotlin no Galaxy A20 (`android/`) | MVP: pareamento, conversa, voz, ações, funções offline e painel do PC |
| **JARVIS Telemetry** | `telemetry/` (*previsto*, fases 5–6) | Hoje só psutil (`/api/v1/telemetry/system`) |
| **JARVIS AI Lab** | Kaggle/notebooks (*previsto*, fase 12) | Não iniciado |

## Princípio central

O celular fala **só** com a API do Core. Ollama, motor de voz, provedores de telemetria, arquivos e
processos ficam atrás dela:

```
Galaxy A20 ──(USB: adb reverse | Wi-Fi)──► Link /api/v1 (TLS + token) ──► Core ──► Ollama, TTS, tools, psutil
     │                                                                        ▲
     └─ funciona sozinho sem o PC (relógio, alarmes, WoL, áudios prontos)     └─ HUD desktop (127.0.0.1, HTTP)
```

O transporte muda sem mudar o comportamento: as mesmas rotas existem nos dois listeners, e o cliente escolhe.

## Core: processos e threads

Um processo (`main.py`):

- `HttpServer` — HUD desktop em `127.0.0.1:<porta dinâmica ou JARVIS_PORT>`. Inalterado; ganhou `/api/link/status`,
  `/api/link/pair` e `/api/link/revoke` (protegidos pela checagem de origem já existente).
- `Link-usb` / `Link-lan` — `ThreadingHTTPServer` + TLS, uma thread por conexão, no máximo 32 conexões por listener.
- `AdbWatcher` — `adb track-devices` (bloqueia esperando mudanças; não há polling) e refaz o `adb reverse`.
- `LinkTurn-<dispositivo>` — um turno do assistente por dispositivo.

`LinkService` recebe um adaptador (`_CoreAdapter` em `main.py`): `new_brain()`, `turn()`, `llm_health()`, `stats()`,
`tts_status()`, `synthesize()`. O pacote `link/` não importa `main.py`; trocar o LLM ou o motor de voz não mexe no Link.

## Conversas e memória

- HUD: um `Brain` com a `Memory` principal (como antes).
- Cada dispositivo pareado: `Brain(MEMORY.session())` — histórico próprio, mesmos fatos lembrados.
  O LLM é o mesmo modelo no Ollama, que serializa as gerações.

## Ferramentas por origem

`tools.tool_policy(policy)` (ContextVar) vale só na thread do turno. Turnos do Link usam
`link.actions.remote_tool_policy`: leitura, mídia, volume, notas/agenda/fatos e apps seguros. Shell, arquivos,
teclado, clipboard, captura de tela, URLs livres e apagar dados ficam só no PC. A recusa acontece em `call_tool`,
depois da normalização de argumentos; o LLM não tem como desligá-la.

## Conectividade (cliente)

Estados: `DISCONNECTED`, `DISCOVERING`, `USB_CONNECTING`, `USB_CONNECTED`, `WIFI_CONNECTING`, `WIFI_CONNECTED`,
`RECONNECTING`, `AUTH_REQUIRED`, `CORE_UNAVAILABLE`, `OFFLINE`, `ERROR`. Prioridade USB → Wi-Fi → autônomo.
Detalhes de retomada e idempotência: `API_CONTRACT.md`.

Separação de conceitos (para as fases seguintes): **modo operacional** (STANDBY, NORMAL, DEVELOPER, GAMING,
RESEARCH), **estado de energia do PC** (ligado, suspenso, desligado, desconhecido), **transporte ativo** (USB,
Wi-Fi, nenhum) e **página visível** no app são quatro estados independentes.

## Decisões

| Decisão | Motivo |
|---|---|
| Listeners do Link separados do HUD | O HUD é HTTP sem token e tem ferramentas poderosas; o Link nunca o expõe. |
| Portas 8775/8776 | Não colidem com o PhoneBox (8765/8766) se os dois estiverem instalados. |
| `JARVIS_LINK=off` por padrão | O desktop atual não muda até o usuário ligar. Wi-Fi exige `lan` explícito. |
| Certificado autoassinado + pin | Sem CA nem domínio; o QR leva o pin. O PhoneBox usa o mesmo modelo. |
| Token só como hash no disco | Roubar `devices.json` não dá acesso. |
| Idempotência no servidor (`request_id`, `core_epoch`) | Failover sem executar ação duas vezes. |
| SSE em vez de WebSocket | Fluxo é servidor→cliente; pedidos vão por REST. Menos código e mais fácil de retomar. |
| Ações por ID, sem texto livre | Widget ou atalho nunca vira comando shell. |
| `cryptography` como dependência | Gerar o certificado sem depender de `openssl` externo (Windows e Mac). |
| Cliente de referência em Python antes do Kotlin | Testa failover e idempotência hoje, sem Android SDK; vira especificação do app. |
| Pacote Android previsto: `net.jarvis.os` | Usado pelo diagnóstico para detectar o app instalado. |

## Dados no disco

| Arquivo | Conteúdo | Git |
|---|---|---|
| `link_data/link-cert.pem`, `link-key.pem` | Certificado e chave privada do Link | ignorado; pasta com ACL só do usuário + SYSTEM |
| `link_data/devices.json` | Dispositivos, escopos, hash do token | ignorado |
| `link_data/audit.log` | Pareamentos, revogações, falhas de auth, ações (sem tokens nem conversas) | ignorado; gira em 1 MB |

Apagar `link_data/` revoga todos os dispositivos e troca o certificado (todos precisam parear de novo).
