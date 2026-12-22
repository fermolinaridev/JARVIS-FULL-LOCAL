# Media Center (fase 8)

Estado em 2026-12-19. Código: `link/media.py`, `link/media_sessions.ps1`, `android/.../local/LocalPlayer.kt`, página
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
- **Capa**: a miniatura que o Windows já mostra, buscada pelo celular uma vez por faixa (`/api/v1/media/cover`). Só fica na memória.
- O que vem daqui **nunca vai para o LLM**.

## Tela "tocando agora"

- Capa grande com ela mesma desfocada ao fundo, título, artista, progresso e botões de toque. Vale para o PC, o Spotify do celular e o
  player local; se houver mais de um, aparece o que está tocando.
- Abre pela faixa no topo da tela inicial, por MÍDIA → TELA CHEIA, ou sozinha depois de 2 min parado com música tocando (no lugar do
  relógio). De 22h às 7h não abre sozinha. Menu → TROCAS AUTOMÁTICAS → MÚSICA TOCANDO desliga. 30 s depois de a música parar, volta.
- AMOLED: os botões somem após 10 s sem toque e o conteúdo se desloca alguns pixels por minuto.
- **Música do celular** (`local/PhoneMedia.kt`): o Android só entrega título e capa de outros apps a quem tem "acesso a notificações". O
  usuário liga em MÍDIA → MOSTRAR A CAPA DA MÚSICA. O serviço (`MediaAccess`) se desliga ao conectar e não trata nenhuma notificação.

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
- **Playlists no PC:** "abre a playlist X no Spotify" abre a própria playlist pelo link oficial (`spotify:playlist:ID`). Os links ficam em
  `link_data/playlists.json` (local). Para salvar outra: no Spotify, Compartilhar → Copiar link; no JARVIS **do PC**, "salva a playlist X".
  **O play é do usuário:** a política de desenvolvedor do Spotify (seção III.3) proíbe controlar o Spotify por voz, então não usamos a API dele.
- Nada de conteúdo de streaming vai para modelos de IA.

## Verificado

- 2026-12-19, A20: capa do Spotify do PC deitado e em pé, troca de capa junto com a faixa, abertura sozinha após 2 min e botões sumindo.
  Os botões da tela nova não foram tocados (o usuário estava ouvindo). **Não testado:** capa da música do próprio celular (falta o
  usuário entrar no Spotify do A20 e dar o acesso) e volta automática ao parar.

- 6 testes do Core (`tests/test_media.py`) com uma ponte falsa; leitura real da sessão do Spotify neste PC
  (0,41 s na primeira, depois instantânea).
- Playlists: só o reconhecimento da frase foi testado; tocar de verdade depende da permissão de músicas.
- No A20 (2026-12-18): página MÍDIA com a faixa do Spotify do PC, controles, botão do Spotify e o pedido de
  permissão do player local. Os controles **não** foram acionados (o usuário estava ouvindo música) e a
  permissão de ler músicas **não** foi concedida por mim: tocar no botão abre o pedido do Android.
