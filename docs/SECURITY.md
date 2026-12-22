# Segurança

## Modelo de ameaças

| Atacante | Pode | Proteção |
|---|---|---|
| Página web aberta no PC | Fazer requisições a `127.0.0.1` | HUD: checagem de `Host`/`Origin`/`Sec-Fetch-Site` (PR #1). Link: recusa qualquer pedido com `Origin` ou `Sec-Fetch-Site`, e exige token |
| Outro app no celular | Abrir `127.0.0.1:8775` no celular (ponta do `adb reverse`) | Token por dispositivo; o app confere o pin antes de enviar o token, então um app que ocupe a porta antes do túnel não recebe nada |
| Outro processo no PC | Abrir `127.0.0.1:8775` | Token. No Windows, `SO_EXCLUSIVEADDRUSE` impede outro processo de ocupar a mesma porta |
| Alguém na mesma rede Wi-Fi | Conectar em `:8776`, escutar o tráfego | Wi-Fi desligado por padrão; TLS com pin; token; só IPs privados; limite de tentativas |
| Alguém na internet | — | Nada é exposto: sem UPnP, sem porta no roteador, Ollama continua em 127.0.0.1 |
| Celular perdido/roubado | Usar o token salvo | Revogação no HUD (botão LINK) derruba o token e o stream na hora |
| Texto malicioso (prompt injection) falado ou vindo de uma ferramenta | Convencer o LLM a usar shell/arquivos | Política de ferramentas por origem, aplicada no backend (`tools.tool_policy`) |
| O próprio LLM | Aprovar a própria confirmação | Confirmações do HUD só pelo clique; o id nunca aparece no resultado da ferramenta (PR #1) |

## Garantias implementadas (verificadas por `tests/test_link.py` e `tests/test_security.py`)

- **TLS 1.2+** com certificado ECDSA P-256 autoassinado; o cliente confere o SHA-256 (pin) antes do token.
- **Pareamento:** código de 8 dígitos aberto no HUD, válido por 2 min, uso único, cancelado após 5 erros. Limite
  por IP no endpoint. O QR traz o pin, então o código sozinho não basta para se passar pelo PC.
- **Tokens:** 256 bits, guardados como SHA-256, comparados em tempo constante, revogáveis. Revogar fecha o stream
  de eventos e descarta o histórico daquele dispositivo.
- **Escopos** por dispositivo: `assistant`, `actions`, `telemetry`.
- **Ações por ID** de uma allowlist, com parâmetros validados; `app.open` só com apps sem shell.
- **Turnos remotos** não podem usar: `execute_shell`, `read_file`, `list_directory`, teclado simulado, clipboard,
  `screenshot`, `open_url`, `focus_window`/`close_window`, `delete_note`/`delete_event`, nem abrir apps fora da lista.
- **Isolamento:** eventos e conversa por dispositivo; nada é transmitido a todos. Argumentos e resultados de
  ferramentas não vão nos eventos (só o nome).
- **Idempotência:** `request_id` por pedido, `core_epoch` nas ações; nenhum pedido é executado duas vezes por reenvio.
- **Limites:** corpo ≤ 16 KiB; mensagem ≤ 2000 caracteres; fala ≤ 600; 10 req/s por dispositivo; 32 conexões por listener;
  handshake TLS com prazo de 10 s, ociosidade 30 s.
- **Auditoria** (`link_data/audit.log`): início, pareamento, falhas, revogação e ações. Sem tokens nem conteúdo de conversa.
- **Arquivos:** `link_data/` com ACL só do usuário e do SYSTEM (Windows) ou `0700`; fora do Git, assim como
  `notes.json`, `memory.json` e capturas de tela.

## Não implementado (ainda)

- Confirmação de ações críticas pelo celular (`/actions/confirm`): não há ação crítica no catálogo; as de energia (fase 5) vão exigir.
- Pin entregue por USB sem depender do QR (o PhoneBox usa um content provider com permissão `DUMP`).
- Rotação do certificado sem novo pareamento.
- TLS mútuo (certificado do cliente). O token + pin cobre o caso atual.
- Restrição de caminhos em `read_file`/`list_directory` para o HUD local (já não alcançáveis pelo Link).

## Operação

- Ligar só USB: `$env:JARVIS_LINK = "usb"` (o `start.bat` já faz isso; `main.py` direto continua `off`). Wi-Fi: `"lan"` (o Windows vai perguntar sobre o firewall: permita só em rede **privada**).
- Revogar: HUD → LINK → Revogar. Revogar tudo e trocar o certificado: fechar o JARVIS e apagar `link_data/`.
- Nunca colocar um proxy na frente do HUD (`127.0.0.1:<porta>`) para acessá-lo de outro aparelho: use o Link.

## App Android (JARVIS OS, 2026-12-18)

- **Pin antes de tudo:** o `X509TrustManager` do app compara o SHA-256 do certificado com o pin no próprio
  handshake; se não confere, a conexão cai antes de o pedido (e o token) sair. Sem CA e sem checagem de nome:
  a identidade do Core é o pin.
- **Pareamento com confirmação:** por código, o app lê o certificado pelo USB (sonda que aborta o handshake,
  sem enviar nada) e mostra o fingerprint para o usuário comparar com o HUD. Pelo link `jarvis-link://pair`,
  que qualquer app ou página pode disparar, o app também só pareia depois da confirmação; hosts do link
  precisam ser IPv4 privados (mesma regra do Core).
- **Token:** cifrado com AES-GCM cuja chave fica no Android Keystore; `allowBackup=false` e regras de extração
  excluem tudo de backup e transferência. O token nunca vai para a WebView nem para logs.
- **WebView:** carrega só `file:///android_asset/hud/`; CSP `default-src 'none'`; navegação bloqueada e
  qualquer outra requisição recebe 403; sem acesso a arquivos/conteúdo. A ponte JS expõe só comandos
  (`send`, `cancel`, `action`, pareamento), sem acesso genérico à rede ou a credenciais.
- **Áudio:** o WAV da fala é apagado logo após tocar; só as frases fixas da biblioteca offline ficam em
  `files/voice/` (apagadas ao desparear).
- **Microfone:** só push-to-talk, permissão pedida no primeiro uso, fechado quando o app sai da tela,
  indicador "● MIC" enquanto aberto. O app não grava áudio: recebe só o texto do reconhecedor do sistema
  (Google no A20), que pode usar a rede se o pacote PT-BR offline não estiver instalado.
- **Dados locais:** notas, timers e alarmes em SharedPreferences privadas, fora de backup.
- **Limitações:** APK de debug (assinatura de desenvolvimento); sem testes automatizados no Android ainda.

## Superfícies novas das fases 4–12 (2026-12-18)

| Superfície | Proteção |
|---|---|
| `POST /api/v1/dev/hook` (agentes de código) | só no listener 127.0.0.1, chave local `link_data/dev_hook.key`, limite de taxa; o script fixa o certificado do Core; só metadados (sem prompt, comando, caminho ou token — testado) |
| Pedidos de permissão dos agentes | só avisam no celular; nunca aprovam nada |
| Modos operacionais | `POST /modes/set` exige escopo `actions` e é idempotente; só descarrega o modelo do próprio JARVIS |
| Layout (`/api/v1/layout`) | aparelho só lê; gravação só pelo editor local (Host/Origin do HUD); tipos e tamanhos fechados, cores `#rrggbb`, nomes sem marcação; atalhos só com IDs do catálogo de ações e parâmetros validados |
| IA online (Groq, opcional) | Só com a chave do usuário em `link_data/groq_key.txt`. Sai apenas a pergunta geral (e até 3 trocas anteriores que já foram online); frase que cita o usuário, notas, agenda, arquivos ou o PC fica no modelo local. O filtro é por palavras, não é garantia: não dite segredos. `read_file` recusa a pasta `link_data` |
| Mídia do PC | API oficial GSMTC; nada vai para o LLM; sem controle por voz do Spotify (só abre o app oficial) |
| Wake-on-LAN | só broadcast na rede local; o Core apenas informa o MAC a aparelhos pareados; nada exposto à internet; diagnóstico do Windows só de leitura |
| Desligar o PC | escopo `actions` + código de uso único, 45 s, só do aparelho que pediu; contagem de 10 s cancelável; auditado; nunca forçado; o LLM de um turno remoto não tem essa ferramenta |
| Quiosque | PIN PBKDF2 com sal e espera crescente após 3 erros; configurações, tela inicial e despareamento pedem PIN; menu de energia sempre disponível; Device Owner só por ação manual do usuário, com botão para devolver o aparelho |
| Coleta nativa de processos | só leitura (`NtQuerySystemInformation`); sem abrir processos, sem ler memória de outros programas |
| Avaliação de modelos (`research/`) | dados sintéticos; nenhum dado pessoal no Kaggle |
