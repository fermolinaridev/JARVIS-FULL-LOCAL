# Status (2026-12-17)

**Fase atual:** 3 — Base Android. O app JARVIS OS roda no Galaxy A20: pareia, conversa, fala e executa ações
pelo USB (2026-12-18). O Wi-Fi real ainda não foi testado.
**Branch:** `feat/jarvis-os` (a partir de `origin/main`, que tem o PR #1 de segurança). Nada commitado nesta sessão.

## Feito

- `link/` — JARVIS Link no Core:
  - `store.py`: certificado TLS (ECDSA P-256, pin SHA-256), dispositivos (token só como hash), pareamento, auditoria.
  - `events.py`: eventos por dispositivo, retomada por `Last-Event-ID`, `sync.required`, agregação de deltas.
  - `actions.py`: ações por ID e `remote_tool_policy` (turnos do celular sem shell/arquivos/teclado/clipboard).
  - `server.py`: listeners HTTPS USB (8775) e Wi-Fi (8776, opt-in), rotas `/api/v1`, idempotência, assistente por dispositivo.
  - `usb.py`: adb (`track-devices`, `reverse --no-rebind`, conflito), CLI `python -m link.usb`.
- `tools.py`: `tool_policy()` — restrição de ferramentas por origem, aplicada em `call_tool`.
- `memory.py`: `Memory.session()` — conversa própria por dispositivo, fatos compartilhados.
- `main.py`: `_CoreAdapter`, `LINK`, rotas do HUD `/api/link/status|pair|revoke`, contador de turnos com lock.
- `android/` — app JARVIS OS (Kotlin, AGP 9.2.1, Gradle 9.4.1 via wrapper, sem AndroidX, APK de debug ~0,9 MB):
  - `link/`: `PinnedTls` (pin no handshake, sonda de fingerprint), `LinkClient` (porta do cliente Python),
    `EventStream` (SSE com retomada/backoff), `CredentialStore` (token cifrado no Android Keystore), `PairingUri`.
  - `JarvisController` (cola Link ↔ interface), `Speaker` (voz do Core frase a frase), `MainActivity`
    (WebView travada nos assets, ponte JS estreita, imersivo, tela sempre acesa).
  - `assets/hud/index.html`: HUD Lite (relógio local, reator com estados, conversa, mídia/volume, pareamento, menu).
- HUD: botão **LINK** (status, pareamento com código e URI, lista e revogação de dispositivos).
- Scripts: `setup_android.ps1/.sh`, `connect_android.ps1`, `install_apk.ps1`, `android_diagnostics.ps1`.
- `requirements.txt`: `cryptography>=42` (instalado no venv: 51.0.1). `.gitignore`: `link_data/`, `notes.json`, `screenshot_*.png`.
- Docs: `API_CONTRACT.md`, `PHONEBOX_RESEARCH.md`, `ARCHITECTURE.md`, `SECURITY.md`, `DEVICE_SETUP.md`,
  `ROADMAP.md` (consolidado), `PERFORMANCE.md` (seção Link), `README.md`, `CLAUDE.md` (A20 como principal).

## Testes

```powershell
venv\Scripts\python.exe -m unittest discover -s tests
```

- 67 testes, todos passando (33 novos do Link: autenticação, pareamento, escopos, revogação, isolamento,
  idempotência, cancelamento, recusa de shell, retomada de eventos, failover USB→Wi-Fi→offline, adb).
- Ponta a ponta com o Core real e o Ollama: pareamento pelo HUD, "Que horas são?" pelo Link (17,9 s com o
  modelo carregando), pedido de shell recusado, revogação → 401.
- A20 (SM-A205G, Android 11/API 30, arm64-v8a): o Core criou o túnel `adb reverse` sozinho; o celular
  recebeu a resposta TLS do Link em ~8–15 ms de rede (medido com `nc` no próprio aparelho).
- App no A20 (2026-12-18): pareamento por código com confirmação do fingerprint; "Que horas são?" respondido
  com `get_current_time`; voz do Core tocando no celular ~14 s após o envio (LLM + 1ª frase no XTTS em CPU,
  TTS já carregado); reinstalar o APK mantém o pareamento e reconecta sozinho.
- **Não testado:** Wi-Fi real; ações de mídia/volume pelo app (cobertas só pelos testes Python); falha do cabo
  no meio de um pedido; Android sem testes automatizados ainda.

## Reverter

- Desligar o Link: `set JARVIS_LINK=off` antes do `start.bat` (que liga `usb` por padrão desde 2026-12-18); rodando `main.py` direto o padrão continua `off`. O HUD funciona como antes.
- Revogar tudo e trocar o certificado: fechar o JARVIS e apagar `link_data/`.
- Código: o branch `feat/jarvis-os` não foi mesclado; `main` continua intacta.

## Próximo passo

1. Testar o Wi-Fi a partir do A20 (`JARVIS_LINK=lan`, regra de firewall só para a rede privada).
2. Fase 3 restante: testes Android, leitor de QR, proteção contra burn-in, entrada por voz (ver `ROADMAP.md`).
