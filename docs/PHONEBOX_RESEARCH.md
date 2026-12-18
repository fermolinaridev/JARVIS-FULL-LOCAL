# PhoneBox — pesquisa de referência

- Repositório: https://github.com/ersinkoc/phonebox
- Commit analisado: `7f3e7fb68594b8f4ac3b909d4b0c16508f14b5a2` (17/12/2026)
- Licença: MIT, © 2026 Ersin KOÇ. Dependências do agente: MIT (ASP.NET Core, QRCoder, MQTTnet, MailKitLite,
  NAudio, Microsoft.Data.Sqlite), Apache-2.0 (SQLitePCLRaw). App Android: `androidx.webkit` (Apache-2.0).
- Clonado fora do repositório do JARVIS (pasta temporária da sessão). **Nenhum arquivo do PhoneBox foi copiado**
  para o JARVIS até agora: foram reaproveitadas ideias de arquitetura, não código. Se algum trecho for copiado no
  futuro, ele deve manter o aviso MIT e entrar numa seção de terceiros.

## Arquitetura analisada

```
Android (Kotlin)                                  PC
 WebView (assets/www, ES modules)                  Agente .NET 10 (ASP.NET Core)
   └─ fetch /agent/*  → shouldInterceptRequest       ├─ porta local 127.0.0.1:8765 (HTTP, só este PC)
        └─ AgentLink (proxy nativo)                   ├─ porta USB: loopback própria, TLS + chave do app
             ├─ USB: https://127.0.0.1:8765 ──adb reverse──┘
             └─ Wi-Fi/Tailscale: https://<ip>:8766 (TLS pinado + token)
```

| Componente | Como funciona | Arquivo |
|---|---|---|
| WebView + assets | Painel servido do APK por `WebViewAssetLoader`; nada depende de HTML no PC | `MainActivity.kt` |
| Proxy nativo | `shouldInterceptRequest` intercepta `/agent/*` e repassa pelo `AgentLink`; exige um header do painel, nega frames | `MainActivity.kt` (`proxy`, `fromPanel`) |
| Ponte JS↔Kotlin | `addJavascriptInterface` com uma chave por chamada, entregue só ao frame principal (script de document-start com regra de origem) | `MainActivity.kt` (`Bridge`, `bridgeKey`) |
| USB | `adb reverse` para uma porta loopback **própria** do túnel; cada pedido leva a chave do app, que o agente lê via adb num content provider que só o shell (permissão DUMP) acessa; o agente grava o pin do certificado no mesmo provider | `UsbLink.cs`, `AdbReverse.cs`, `UsbKey.kt` |
| Wi-Fi | Pareamento via USB (ou QR + código): endereços, token e SHA-256 do certificado. Depois HTTPS só com aquele certificado | `Lan.cs`, `AgentLink.kt` |
| Failover | USB primeiro com sonda curta (~2 s); senão Wi-Fi por cada endereço salvo; busca opcional na sub-rede (só confia no endereço que mostra o certificado pinado, sem enviar token) | `AgentLink.kt` (`request`, `usbWorthTrying`, `runSearch`) |
| POST incerto | `transportUnknown`: pedido que pode ter chegado não é repetido no outro transporte | `AgentLink.kt` (`Reply`, `unknownPost`) |
| Eventos | Um SSE `/api/stream`; polling como reserva; `Last-Event-ID` no stream da ponte | `Program.cs` |
| Coleta seletiva | Processos e comandos só rodam enquanto um celular olha; NVIDIA só acordada se o widget está na tela (`NvidiaDemand`) | `SystemMonitor.cs`, `NvidiaDemand.cs` |
| Widgets | `{ needs, create(box, ctx) → { update(kind) } }` num registro `W`; catálogo em `widgets.json`; templates em `templates.json` | `assets/www/widgets/`, `docs/DEVELOPMENT.md` |
| Editor visual | Página de configurações servida pelo agente (`settings.html`), arrastar/redimensionar, retrato e paisagem | `settings.html` |
| Sessões de IA | Hooks do Claude Code, Codex, Cursor etc. postando no agente; transcrições; cotas | `ClaudeHook.cs`, `SessionMonitor*.cs`, `QuotaMonitor*.cs` |
| Wake-on-LAN | O celular guarda os MACs do PC e manda o pacote mágico só por redes que mostraram o certificado | `AgentLink.kt` (`wake`) |
| Robustez | Recria a WebView se o renderer morrer; "gráficos seguros" após crashes nativos | `MainActivity.kt` |

## O que o JARVIS adotou (reimplementado em Python)

| Ideia | No JARVIS |
|---|---|
| Porta própria do túnel USB, separada da local | HUD em `127.0.0.1:<dinâmica>`; Link em `127.0.0.1:8775` |
| TLS autoassinado + pin SHA-256 | `link/store.py::ensure_certificate`, `tests/link_client.py` |
| Token por dispositivo, comparação em tempo constante | `DeviceStore` (guarda só o hash; o PhoneBox guarda o token) |
| Rotas permitidas por porta | O Link tem só `/api/v1`; o HUD não é alcançável pelo Link |
| Não repetir POST incerto | `request_id` + `core_epoch` + `actions/status` (o PhoneBox não tem idempotência no servidor) |
| Stream novo substitui o anterior | `EventHub.open_stream` |
| Não brigar pela regra do adb | `ensure_reverse` com `--no-rebind` e detecção de conflito |
| Coleta sob demanda | Telemetria com cache de 1 s compartilhado; assinaturas por página na fase 5 |

## O que não serve para o JARVIS

| Componente | Motivo |
|---|---|
| Agente .NET inteiro | O Core é Python (LLM, voz, ferramentas); dois backends concorrendo pelo celular e pelo adb seria pior. |
| Porta local sem senha com página de configurações | O HUD do JARVIS controla ferramentas do PC; já tem checagem de origem e confirmação. |
| Command widgets (comandos arbitrários) | Contraria a política do JARVIS: dispositivos só executam IDs de ações permitidas. |
| Hooks que respondem a pedidos de permissão do Claude Code | Possível na fase 7, mas só com confirmação explícita no celular; nunca aprovação automática. |
| Integrações com APIs privadas/não documentadas | Fora da política do projeto. |
| Leitura da memória compartilhada do MSI Afterburner | Requer Afterburner/RTSS; avaliar só se PresentMon não cobrir temperatura de CPU. |
| Tudo o que é iOS, Discord, impressoras 3D, MQTT, câmeras | Fora do escopo. |

O PhoneBox **não mede FPS de jogos**. Para o Game Mode, o candidato continua sendo o PresentMon (fase 6).

## Pendências para o app Android (fase 3)

- `WebResourceRequest` não expõe o corpo de POST em `shouldInterceptRequest`. O PhoneBox contorna com query string
  e com métodos da ponte. Para o JARVIS: ponte `JarvisLink.post(key, path, json)` com chave por chamada, ou só
  operações tipadas na ponte. Nunca uma ponte genérica.
- Entregar o pin ao app por USB sem confiar no túnel (o PhoneBox usa content provider com permissão `DUMP`).
  Hoje o pin vem no QR do HUD.
- `minSdk`: o PhoneBox usa 21; o Galaxy A20 tem Android 11 (API 30, confirmado via adb em 2026-12-18).

## Riscos

- Copiar código do PhoneBox exigiria manter o aviso MIT; não há cópia hoje.
- Rodar o agente do PhoneBox junto com o JARVIS: as portas não colidem (8765/8766 contra 8775/8776). Mesmo assim,
  os dois não devem gerenciar o mesmo aparelho. Se houver conflito no `adb reverse`, o JARVIS só avisa.
- O PhoneBox evolui rápido (vários commits por dia); as referências acima valem para o commit indicado.
