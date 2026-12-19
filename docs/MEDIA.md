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
- **Dispositivo de áudio, volume e mudo**: API oficial Core Audio (`link/audio.py`, sem dependência nova). "Volume em 40%" agora
  acerta o valor exato.
- **Capa**: não é lida (dados mínimos).
- O que vem daqui **nunca vai para o LLM**.

## No celular: player local

- Biblioteca pelo MediaStore (só leitura; o Android pede a permissão no primeiro uso), busca por título, artista e
  álbum, fila, anterior/próxima, foco de áudio (pausa numa ligação, abaixa com notificações).
- Voz (sem LLM, funciona offline): "tocar música (no celular)", "tocar músicas da Legião Urbana", "toca Pink Floyd no
  celular", "pausar música", "continuar música", "próxima música", "música anterior", "parar a música". Os comandos
  de controle só valem quando o player do aparelho tem algo na fila.
- Músicas: copie arquivos para a pasta `Music` do aparelho pelo cabo.
- **Playlists = pastas**: `Music/Churrasco` vira a playlist "Churrasco" (botão na página ou "toca a playlist churrasco").
- Música que começa no celular abre a página MÍDIA quando você está na tela inicial (Menu → TROCAS AUTOMÁTICAS desliga).

## Spotify e streaming

- **Spotify no celular** (atalho na tela inicial e cartão na página MÍDIA): abre o app oficial; anterior, tocar/pausar e próxima mandam a
  tecla de mídia do Android, como um fone, **só pelo toque**. Se "tocar" não acordar nenhum app em 4 s, o Spotify é aberto. Não usa a API do Spotify.
- Voz: "abre o Spotify" só abre o app (no celular se o PC estiver fora ou se disser "no celular"). "Toca música" sem arquivos no aparelho também o abre.
- Não há controle **por voz** do Spotify (nem de outros serviços): pedidos com "spotify", "youtube", "PC" ou
  "computador" nunca são tratados pelo player local, e o Media Center não ganhou comandos de voz para eles.
- Nada de conteúdo de streaming vai para modelos de IA.

## Verificado

- 5 testes do Core (`tests/test_media.py`) com uma ponte falsa; leitura real da sessão do Spotify neste PC
  (0,41 s na primeira, depois instantânea).
- Playlists: só o reconhecimento da frase foi testado; tocar de verdade depende da permissão de músicas.
- No A20 (2026-12-18): página MÍDIA com a faixa do Spotify do PC, controles, botão do Spotify e o pedido de
  permissão do player local. Os controles **não** foram acionados (o usuário estava ouvindo música) e a
  permissão de ler músicas **não** foi concedida por mim: tocar no botão abre o pedido do Android.
