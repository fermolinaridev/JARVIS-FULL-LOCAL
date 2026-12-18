# Development Center (fase 7)

Estado em 2026-12-18. Código: `link/devcenter.py`, `scripts/jarvis_dev_hook.py`, página **DEV** do app.

## O que mostra

| Bloco | Fonte | Observações |
|---|---|---|
| Repositórios: branch, upstream, ↑/↓, arquivos alterados, últimos commits | `git` (só leitura) | `JARVIS_DEV_REPOS="C:\proj1;D:\proj2"` (até 8); padrão: este projeto. Cache de 15 s |
| PR do branch e último workflow (CI) | GitHub CLI oficial (`gh pr view`, `gh run list`) | só se o `gh` estiver instalado e autenticado por você; o token fica no `gh`. Em segundo plano, a cada 60 s |
| Sessões do Claude Code | **hooks oficiais** do Claude Code | estado (trabalhando, aguardando você, pede permissão, pede resposta, encerrada), pasta, modelo, título, tempo |
| Sessões do Codex CLI | opção **`notify`** do Codex | fim de cada turno ("aguardando você") |
| Antigravity | — | sem interface pública conhecida para isso: não integrado |
| Cotas, tokens, renovação | — | sem interface pública local: o app escreve isso em vez de inventar números |

Regras: o JARVIS **não aprova nada** pelos agentes. Pedido de permissão vira aviso no celular (página DEV abre
sozinha, a voz fala "Um agente precisa da sua atenção no computador") e a decisão continua no PC. Botão
**OCULTAR DETALHES** borra nomes de pastas, branches e mensagens de commit (guardado no aparelho).

Ativar o **modo desenvolvedor** (pelo app ou "JARVIS, modo desenvolvedor") abre a página DEV, com o LLM residente.

## O que o hook manda

`scripts/jarvis_dev_hook.py` lê o evento do agente e envia ao Core, pelo HTTPS local com pin do certificado e a chave
`link_data/dev_hook.key`, **apenas**: ferramenta, id da sessão (o Core guarda só um resumo SHA-256 de 10 caracteres),
nome da pasta (não o caminho), evento, tipo de notificação, modelo, título e origem. **Nunca** prompt, resposta,
comando, caminho do transcript ou tokens — há teste automatizado verificando isso. Se o JARVIS estiver desligado, o
script sai em silêncio em até 2 s: o agente nunca trava.

A rota `/api/v1/dev/hook` só aceita conexões no listener local (127.0.0.1), com a chave, e tem limite de taxa.

## Como ativar (você decide; o JARVIS não altera suas configurações)

**Claude Code** — em `~/.claude/settings.json` (ou `.claude/settings.json` de um projeto), acrescente:

```json
{
  "hooks": {
    "SessionStart": [{ "hooks": [{ "type": "command", "command": "D:\\Documentos\\JARVIS-FULL-LOCAL\\venv\\Scripts\\python.exe D:\\Documentos\\JARVIS-FULL-LOCAL\\scripts\\jarvis_dev_hook.py claude" }] }],
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "D:\\Documentos\\JARVIS-FULL-LOCAL\\venv\\Scripts\\python.exe D:\\Documentos\\JARVIS-FULL-LOCAL\\scripts\\jarvis_dev_hook.py claude" }] }],
    "Notification": [{ "hooks": [{ "type": "command", "command": "D:\\Documentos\\JARVIS-FULL-LOCAL\\venv\\Scripts\\python.exe D:\\Documentos\\JARVIS-FULL-LOCAL\\scripts\\jarvis_dev_hook.py claude" }] }],
    "Stop": [{ "hooks": [{ "type": "command", "command": "D:\\Documentos\\JARVIS-FULL-LOCAL\\venv\\Scripts\\python.exe D:\\Documentos\\JARVIS-FULL-LOCAL\\scripts\\jarvis_dev_hook.py claude" }] }],
    "SessionEnd": [{ "hooks": [{ "type": "command", "command": "D:\\Documentos\\JARVIS-FULL-LOCAL\\venv\\Scripts\\python.exe D:\\Documentos\\JARVIS-FULL-LOCAL\\scripts\\jarvis_dev_hook.py claude" }] }]
  }
}
```

**Codex CLI** — em `~/.codex/config.toml`:

```toml
notify = ["D:\\Documentos\\JARVIS-FULL-LOCAL\\venv\\Scripts\\python.exe", "D:\\Documentos\\JARVIS-FULL-LOCAL\\scripts\\jarvis_dev_hook.py", "codex"]
```

## Verificado

- 7 testes (`tests/test_devcenter.py`), incluindo o script real contra um Core de teste.
- No A20 (2026-12-18), com eventos simulados pelo script: a página DEV abriu sozinha com "PEDE PERMISSÃO" em
  vermelho, o repositório mostrou branch, ↑3, commits e o PR #2 lido pelo `gh`.
- Os hooks **não** foram instalados na configuração do Claude Code/Codex do usuário.
