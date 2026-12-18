# Widgets, templates e editor visual (fase 10)

Estado em 2026-12-18. Código: `link/layouts.py` (registro e validação), `frontend/editor.html` (editor no PC),
página personalizada do app (`page-custom` no HUD).

## Registro central

`link/layouts.py::WIDGETS` descreve cada widget: nome, categoria, tamanhos aceitos (colunas × linhas numa grade de
4 colunas), fonte de dados, se precisa do PC, frequência, cache e configurações. Widgets atuais:

| Categoria | Widgets | Fonte |
|---|---|---|
| tempo / aparelho | relógio, clima, bateria, timers | aparelho (clima: última leitura guardada) |
| hardware | CPU, GPU, VRAM, RAM, temperaturas | assinatura `monitor` (2 s) |
| jogo | FPS, frametime | assinatura `game` (1 s) |
| desenvolvimento | sessões Claude Code, sessões Codex | assinatura `dev` (5 s) + hooks |
| mídia | mídia do PC (toque = tocar/pausar) | assinatura `media` (2 s) |
| energia / sistema | Wake-on-LAN, modo | aparelho / estado do Core |
| atalhos | botão com **ação do catálogo autorizado** | `/api/v1/actions/execute` |

O app assina **só** o que a página visível mostra (ex.: uma página sem FPS não consulta o Game Mode); página
fechada ou tela em modo ambiente = nada é consultado. Widget que precisa do PC mostra "PC fora do ar" sem ele.

Templates: Essencial, Gamer, Desenvolvimento, Hardware.

## Editor no PC

Com o JARVIS aberto: `http://127.0.0.1:<porta>/editor` (a mesma porta do HUD desktop; fixe com `JARVIS_PORT`).
Criar páginas (vazias ou por modelo), escolher widgets, arrastar para reordenar, tamanho, cor da página, atalhos,
Night Mode (horário, apagar tela), Game Mode (métricas visíveis, abrir sozinho), prévia no formato do A20,
importar/exportar JSON e restaurar o padrão. **Salvar** valida no Core e avisa os aparelhos (`layout.changed`).

## Segurança e persistência

- Só tipos conhecidos, tamanhos permitidos, cores `#rrggbb`, nomes sem marcação, até 6 páginas × 16 widgets.
- Atalhos só com IDs do catálogo de ações e parâmetros validados pela própria ação; nunca shell ou caminho livre.
- O aparelho só **lê** o layout (`GET /api/v1/layout`); a gravação é do editor local (mesma proteção de origem do HUD).
- Layout inválido nunca substitui o último válido (`link_data/layout.json`). O celular guarda sua cópia e abre as
  páginas sem o PC.

## Verificado (2026-12-18)

- `tests/test_layouts.py` (6): templates válidos, recusas (tipo, tamanho, cor, id, ação fora do catálogo,
  parâmetro inválido), limpeza de campos, revisão, arquivo corrompido, rota e evento.
- Editor no navegador: página nova por modelo + atalho "Vol +" salvos (revisão 1); recusou `volume.set` 900 e um
  tipo `shell`.
- A20: atalhos das páginas na tela inicial; página Desenvolvimento com CPU/RAM reais, música do Spotify do PC e
  duas sessões do Claude Code (simuladas pelo script do hook), uma "PEDE PERMISSÃO".
