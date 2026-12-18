# Auditoria da cópia local (2026-12-17, base `2aaeb6a`)

Feita por leitura de todo o código, do log e do ambiente instalado. Os itens marcados
como *leitura* não foram reproduzidos em execução.

## O que existe e funciona

| Área | Estado |
|---|---|
| Servidor (`main.py`) | HTTP stdlib em `127.0.0.1`, porta dinâmica ou `JARVIS_PORT`, SSE, prewarm de LLM e TTS |
| Cérebro (`brain.py`) | Ollama com streaming e tool calling; atalhos por regex para volume, mídia, apps, YouTube e Spotify |
| Ferramentas (`tools.py`) | 38 ferramentas: sistema, shell, arquivos, janelas, teclado, clipboard, notas, agenda, mídia |
| Voz (`tts_engine.py`) | XTTS-v2 com clonagem, cache de condicionamento em memória, seleção explícita CPU/GPU (novo) |
| Frontend | HUD, estados do orb, fala frase a frase enquanto o LLM escreve |
| STT | Web Speech API do navegador; pode usar serviço online |
| Testes | Não havia; agora `tests/test_tts_device.py` |

Não existe no repositório: Android, JARVIS Link, Wake-on-LAN, modos operacionais, autenticação.

## Ambiente encontrado

- Python 3.12.10 em `venv/`; torch 2.8.0+cu128, coqui-tts 0.28.0, transformers 4.57.6.
- `samples/jarvis_voice.wav` presente (17,4 s, mono, 22050 Hz). Não foi alterado.
- Pesos do XTTS em `~/.cache/huggingface/hub/models--tts-hub--XTTS-v2` (2 GB). A pasta
  `%LOCALAPPDATA%\tts\...xtts_v2` fica vazia; isso é normal nesta versão do coqui-tts.
- Também há cache de `k2-fsa/OmniVoice` e faster-whisper; a integridade não foi verificada.

## Segurança (bloqueia qualquer acesso por USB/LAN)

1. **Alta — `execute_shell` executa tudo.** `DANGEROUS_KEYWORDS` só marca o resultado;
   a confirmação depende apenas do prompt.
2. **Alta — API local sem autenticação nem checagem de `Origin`/`Host`** (*leitura*). O corpo é lido
   como JSON seja qual for o `Content-Type`, então uma página web aberta no PC pode, se descobrir a
   porta, enviar `POST /api/send_message` e alcançar as ferramentas. Vale mesmo só com localhost.
3. **Alta — `open_app` cai em `cmd /c start`** com texto vindo da voz ou do LLM (*leitura*).
4. **Média — `read_file` e `list_directory`** sem restrição de caminho.
5. **Média — `EventBus` global:** todo cliente SSE recebe todas as conversas.
6. **Média — `Content-Length` sem limite**; sem rate limiting.
7. **Baixa — `notes.json` e `screenshot_*.png` fora do `.gitignore`:** dados pessoais podem ir para o Git.
8. **Baixa — `.claude/settings.local.json` versionado**, com permissões amplas e caminhos de outra máquina.

## Problemas técnicos

- **Perda de dados** (*leitura*): `memory.json`/`notes.json` são gravados sem escrita atômica nem lock; se o JSON
  corromper, é lido como vazio e sobrescrito na gravação seguinte.
- **Atalhos gulosos** (*leitura*): qualquer frase com "próxima" vira `media_next` ("qual minha próxima reunião?");
  "mudo" silencia o som; "liga ..." abre um app.
- **Turnos concorrentes** (*leitura*): `process_turn` abre uma thread por mensagem sobre o mesmo histórico, sem lock.
- **Troca de voz até recarregar:** uma falha do TTS liga `_backendTTSDisabled` e a sessão segue na voz do navegador.
- **Cancelar não para a síntese:** o navegador aborta o fetch, mas o servidor termina a frase segurando o lock.
- **Sem descarregamento do TTS:** o modelo fica residente (~3 GB de RAM em CPU).
- `requirements.txt` não fixa versões nem inclui torch/coqui-tts.
- O README citava MPS para o TTS; o código nunca usou MPS (corrigido no README).

## Voz: pontos a confirmar

- O README descreve o timbre como clonado de Paul Bettany. O CLAUDE.md exige referência autorizada:
  confirmar origem e autorização da amostra, sobretudo antes de distribuir áudios (biblioteca offline).
- Conferir a licença dos pesos do XTTS-v2 (`LICENSE.txt` no cache) antes de qualquer uso não pessoal.
- A versão do VoiceStudio usada na preparação da amostra continua desconhecida; há uma instalação
  em `D:\Documentos\videos fase3\VoiceStudio` a inspecionar.
