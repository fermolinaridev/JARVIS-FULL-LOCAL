# Game Mode (fase 6)

Estado em 2026-12-18. Código: `link/game.py` (Core) e página **JOGO** do app.

## O que funciona

- **Detecção** (`GameManager`): a cada 3 s olha o processo da janela em primeiro plano (API pública `user32`) e compara
  com a lista de jogos conhecidos + os cadastrados pelo usuário (`link_data/games.json`). GPU alta sozinha **nunca**
  ativa o Game Mode; Blender, Premiere, OBS, Ollama, Python, navegadores e afins estão numa lista de exclusão.
  Alt-tab não encerra a sessão: só o processo do jogo fechar.
- **Fluxo**: jogo reconhecido → perfil **Jogo** (descarrega só o LLM e a voz do JARVIS) → coleta de FPS → evento
  `game.started` → o app abre a página JOGO. Jogo fechado → para a coleta → volta ao modo anterior → `game.ended`
  → o app volta à página anterior (se ele mesmo abriu a página).
- **Telemetria padronizada** em `GET /api/v1/telemetry/game` (campos da spec §20). Ausente = `null`, nunca 0;
  `available_metrics` lista o que veio de verdade.
- **App**: FPS grande, média, 1% e 0,1% low, gráfico de frametime (últimos 60 s, ponto a cada 0,5 s), GPU (uso,
  temperatura, clock, potência, VRAM), CPU, RAM, latência, quadros exibidos, latência do Link. Controles de volume,
  mudo, play/pause, **captura de tela do PC** (só com confirmação; salva em `Imagens/JARVIS`), escolha de métricas
  visíveis (guardada no aparelho), iniciar/encerrar sessão no jogo aberto e voltar ao Assistente.
- Variáveis: `JARVIS_GAME_DETECT=0` desliga a detecção; `JARVIS_GAME_AUTO_MODE=0` não troca o modo sozinho;
  `JARVIS_PRESENTMON=C:\caminho\PresentMon.exe`.

Verificado no A20 (2026-12-18), com o Bloco de Notas fazendo papel de jogo pelo botão "iniciar no jogo aberto":
perfil Jogo ativado, página vermelha com GPU/CPU/RAM reais, "SEM FPS — PresentMon não instalado" mostrado
honestamente, e ao fechar o processo o Core voltou ao modo Normal sozinho.

## FPS: provedores avaliados

| Provedor | Decisão |
|---|---|
| **Overlay da NVIDIA App** | Não há interface pública documentada para ler os dados do overlay. Não usado (nada de engenharia reversa, leitura de memória ou OCR). O overlay continua funcionando normalmente: o JARVIS não o desliga. |
| **NVIDIA FrameView** | Grava CSV durante a captura acionada por tecla e o resumo ao fim. Não há API de leitura ao vivo documentada; ler o CSV enquanto ele é escrito seria contornar a ferramenta. Não usado. |
| **Intel PresentMon** (MIT) | **Usado.** Lê eventos ETW públicos do Windows (DXGI/D3D/Vulkan), funciona com qualquer GPU (NVIDIA inclusive), separa quadros da aplicação de quadros gerados (`FrameType`, DLSS Frame Generation/MFG) e escreve CSV na saída padrão (`--output_stdout`). Custo de CPU baixo; o JARVIS roda o processo com prioridade abaixo do normal. |
| **NVML / nvidia-smi** | GPU (uso, temperatura, clock, potência, VRAM). Nunca usado como fonte de FPS. |

### Como instalar o PresentMon

1. Baixe o `PresentMon-…-x64.exe` (aplicação de console) em
   <https://github.com/GameTechDev/PresentMon/releases> — licença MIT.
2. Coloque em `tools\presentmon\` dentro do projeto (ou aponte `JARVIS_PRESENTMON`).
3. Permissão para ETW: rode o JARVIS como administrador **ou** adicione seu usuário ao grupo
   *Performance Log Users* (`lusrmgr.msc` → Grupos) e saia/entre na sessão. Sem isso o app mostra o motivo.

O JARVIS usa uma sessão ETW com nome próprio (`JARVIS_PresentMon`): nunca encerra a sessão de outro programa.

## Metodologia (`FrameStats`)

- **Janela**: últimos 60 s, no máximo 30 000 quadros (buffer circular). Nada cresce sem limite.
- **FPS atual**: quadros renderizados no último 1 s, pelo horário do próprio quadro (`TimeInMs`). **Frametime**: média do último 1 s.
- **FPS médio**: quadros renderizados / duração da janela.
- **1% low / 0,1% low**: `1000 / média dos 1% (0,1%) piores frametimes` da janela. O 1% exige 100+ quadros e o
  0,1% exige 1000+; antes disso o valor é `null`. (Um percentil exato pode deixar de fora engasgos que somam
  exatamente 1% dos quadros; a média dos piores não.)
- **Renderizados x exibidos**: renderizados = `FrameType` "Application" (ou sem a coluna); exibidos = quadros que
  chegaram à tela, inclusive gerados. Com Frame Generation o app escreve **FPS RENDERIZADOS** e mostra os exibidos
  à parte: FPS gerado nunca é apresentado como renderizado.
- **Latência**: `MsPCLatency` (com Reflex/PCL), senão `DisplayLatency`, senão `MsUntilDisplayed` (1.x).
- O PC agrega tudo; o celular recebe um resumo por segundo, nunca quadro a quadro.
- O CSV é lido pelo **nome** das colunas: funciona com o formato atual, o 2.x e o 1.x (`Dropped`, `MsBetweenPresents`).

## Impacto no jogo

- Coleta só com a página JOGO visível (1 s) ou MONITOR (2 s); nada no modo ambiente.
- **Core leve**: ao entrar no modo jogo, o processo da voz (`tts_worker.py`) é encerrado, a ponte de mídia e o detector de palmas param
  e a janela do HUD no PC se fecha (ela é animada e usa a placa). Sobra o servidor que manda os dados ao celular. Ficam de fora durante o
  jogo: nome e capa da música do PC (os botões seguem, pela tecla de mídia). Abrir o atalho do JARVIS mostra uma página parada com
  "Sair do modo jogo". Números em `PERFORMANCE.md`.
- **Microfone do celular**: desliga ao entrar no modo jogo e volta ao sair, se estava ligado. O botão ao lado do USB liga e desliga a qualquer hora.
- No perfil Jogo o Core recusa LLM e síntese de voz; as respostas do celular saem da biblioteca de voz guardada.
- A detecção custa uma chamada `GetForegroundWindow` a cada 3 s.

## Ainda não medido

Os benchmarks pedidos (JARVIS desligado × ativo × Game Mode; frequências de coleta; provedores) precisam de um
jogo real e do PresentMon instalado. **Nenhum número de impacto em FPS foi medido ainda**; quando for, entra em
`PERFORMANCE.md` com o jogo, a cena e o método.

## PresentMon instalado (2026-12-18)

- `tools/presentmon/PresentMon-2.6.1-x64.exe` (console, release oficial GameTechDev/PresentMon v2.6.1),
  SHA-256 `809c3396…142845a` igual ao publicado, assinatura Authenticode da Intel válida. Detectado sozinho.
- Sem elevação ele falha com "access denied" (ETW). O Game Mode mostra "sem permissão para ETW". Para liberar sem
  rodar o JARVIS como administrador: pôr o usuário no grupo **Performance Log Users** (SID `S-1-5-32-559`;
  no Windows em português, "Usuários do log de desempenho") e sair/entrar na conta:
  `Add-LocalGroupMember -SID S-1-5-32-559 -Member $env:USERNAME` (PowerShell como administrador).
  Atalho: `scripts/setup_sensors_admin.ps1` faz isso e abre o LibreHardwareMonitor com **um** UAC
  (não mexe em firewall, serviços nem inicialização; o próprio arquivo diz como desfazer).
- **Conferido em 2026-12-18**, sem administrador: janela WPF animada no PC → A20 com 165 FPS, 6,1 ms, 1% low 143,
  0,1% low 108, e sessão encerrada sozinha ao fechar. Ainda **não** conferido com um jogo real nem com anti-cheat.
- A 2.6.1 escreve UTF-16 quando redirecionada e entrega os quadros em blocos; o Core trata os dois casos.
- Apps que desenham em outro processo (Electron, navegadores) mostram "SEM FPS". Jogos não costumam fazer isso.
