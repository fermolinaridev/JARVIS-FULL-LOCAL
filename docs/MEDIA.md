# Media Center (fase 8)

Estado em 2026-12-18. Código: `link/media.py`, `link/media_sessions.ps1`, `android/.../local/LocalPlayer.kt`, página
**MÍDIA** do app (tema violeta).

## No PC: sessões globais de mídia do Windows

- API oficial **GSMTC** (`Windows.Media.Control`), a mesma do painel de mídia do Windows, acessada por um PowerShell
  auxiliar que fica aberto (sobe no primeiro pedido, ~0,4 s; depois responde em milissegundos). Nenhuma dependência
  nova e nenhuma API privada de aplicativo.
- Mostra app (Spotify, Chrome, Edge, players), título, artista, álbum, status, posição e duração. A posição é
  calculada com a hora do PC (`now_ms`), então o relógio do celular não atrapalha.
- Controles: anterior, tocar/pausar, próxima (na sessão atual, como as teclas de mídia) e volume do sistema.
- **Capa**: não é lida (dados mínimos). **Dispositivo de áudio** e nível atual do volume: sem leitura por enquanto
  (exigiria Core Audio por COM).
- O que vem daqui **nunca vai para o LLM**.

## No celular: player local

- Biblioteca pelo MediaStore (só leitura; o Android pede a permissão no primeiro uso), busca por título, artista e
  álbum, fila, anterior/próxima, foco de áudio (pausa numa ligação, abaixa com notificações).
- Voz (sem LLM, funciona offline): "tocar música (no celular)", "tocar músicas da Legião Urbana", "toca Pink Floyd no
  celular", "pausar música", "continuar música", "próxima música", "música anterior", "parar a música". Os comandos
  de controle só valem quando o player do aparelho tem algo na fila.
- Músicas: copie arquivos para a pasta `Music` do aparelho pelo cabo.

## Spotify e streaming

- Botão **ABRIR SPOTIFY** só abre o app oficial instalado no aparelho.
- Não há controle **por voz** do Spotify (nem de outros serviços): pedidos com "spotify", "youtube", "PC" ou
  "computador" nunca são tratados pelo player local, e o Media Center não ganhou comandos de voz para eles.
- Nada de conteúdo de streaming vai para modelos de IA.

## Verificado

- 5 testes do Core (`tests/test_media.py`) com uma ponte falsa; leitura real da sessão do Spotify neste PC
  (0,41 s na primeira, depois instantânea).
- No A20 (2026-12-18): página MÍDIA com a faixa do Spotify do PC, controles, botão do Spotify e o pedido de
  permissão do player local. Os controles **não** foram acionados (o usuário estava ouvindo música) e a
  permissão de ler músicas **não** foi concedida por mim: tocar no botão abre o pedido do Android.
