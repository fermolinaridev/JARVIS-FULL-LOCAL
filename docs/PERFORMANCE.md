# Desempenho da voz

## Modo jogo leve (2026-12-19)

RAM privada em uso / reservada (commit), somando os processos do JARVIS; VRAM é o total do PC, com a área de trabalho.

| Estado | RAM | Reservada | VRAM |
|---|---|---|---|
| Normal (LLM e voz carregados) | 1,8 GB | 5,3 GB | 7,0 GB |
| Modo jogo, antes desta mudança | ~2,0 GB (working set) | 3,1 GB | 1,4 GB |
| Modo jogo | 9 a 22 MB | 55 a 60 MB | 1,2 GB |

O valor maior é com a página JOGO aberta e o PresentMon coletando. CPU: ~3% de um núcleo (10 s). Entrar leva 0,7 s; a voz volta em
26 s e o LLM na primeira pergunta. Não entram na conta o servidor do Ollama (~60 MB, sem modelo), o servidor adb (~13 MB), que são de
outros programas, nem o `nvidia-smi`, que abre e fecha a cada leitura (~22 MB). Impacto em FPS num jogo real: não medido.

## Voz na placa por padrão (2026-12-19)

| Medida | CPU (4 threads) | CUDA |
|---|---|---|
| Frase de ~98 letras (5,5 a 7 s de áudio) | 13 a 15 s | 1,9 a 2,5 s |
| Timbre (similaridade com a amostra), frase curta / média | 0,555 / 0,668 (3 falas) | 0,603 / 0,700 (5 falas) |

CPU medida com o PC em uso e outra instância do Core aberta. A similaridade usa o codificador do próprio XTTS, com poucas
falas: indica direção, não prova. Variar `gpt_cond_chunk_len` (4/6) e temperatura (0,75/0,65/0,5), 8 falas cada, não mudou
o timbre além do ruído, então os valores originais ficaram.

No A20 por USB, do envio ao início do som: 4,9 s, 3,7 s e 2,8 s em três perguntas (antes ~14 s, esperando a resposta
inteira). VRAM total com LLM e voz: 6,6 a 7,0 GB de 8; modo jogo: 1,7 GB. Carga da voz: 39 s a frio, 15 s ao sair do modo jogo.

### Aproximar da amostra (2026-12-19)

Similaridade pelo codificador do próprio XTTS, o mesmo usado na escolha, então o ganho é um pouco otimista. Referência: trechos
de 3 s da amostra contra o resto dela dão 0,71 a 0,82.

| Técnica | Efeito |
|---|---|
| Melhor de 4 (**usada**) | frase curta 0,501 → 0,522; resposta de ~11 s 0,713 → 0,742 (5 falas); 0,60 → 0,77 s e 3,8 → 4,8 s para gerar |
| Melhor de 8 | quase igual à de 4; pico de 2,8 GB de VRAM contra 2,2 GB |
| Deslocar o vetor da voz contra o desvio médio | piora (0,573 → 0,504) |
| `gpt_cond_chunk_len` 3 ou 6 s | sem diferença (0,575 / 0,577) |
| Equalizar para o espectro da amostra | sem diferença no número (0,574 → 0,571) |

As seções abaixo são de 2026-12-17, quando o padrão era CPU.

## Ambiente (2026-12-17)

i5-12400F, RTX 5060 8 GB, 16 GB RAM, Windows 11, torch 2.8.0+cu128, coqui-tts 0.28.0. PC em uso
normal (navegador, VS Code, Wallpaper Engine abertos). Mesma amostra e mesmos pesos em todos os testes.
RTF = tempo de geração / duração do áudio; abaixo de 1 a fala acompanha a reprodução.

## XTTS-v2: GPU x CPU

Mediana de 3 repetições por frase, modelo já aquecido.

| Config | RTF curta | RTF média | RTF longa | Frase curta pronta | 1º bloco em streaming | RAM | VRAM do TTS |
|---|---|---|---|---|---|---|---|
| CUDA | 0,52 | 0,51 | 0,41 | ~0,7 s | 0,41 s | 2,1 GB | 2,42 GB |
| CPU, 2 threads | 2,38 | 2,23 | 2,20 | ~3,4 s | 2,20 s | 3,0 GB | 0 |
| **CPU, 4 threads** | 1,89 | 1,69 | 1,97 | ~2,7 s | 1,97 s | 3,0 GB | 0 |
| CPU, 6 threads | 2,03 | 1,98 | 1,92 | ~2,9 s | 2,09 s | 3,0 GB | 0 |

- Nos três testes em CPU, `torch.cuda.is_initialized()` terminou `False`: zero CUDA atribuível ao TTS.
- 6 threads não melhora em relação a 4 e ocupa todos os núcleos físicos. 4 é o padrão.
- Pico de RAM ao carregar: 4,2 GB. Carga: ~22 s (44 s na primeira vez, disco frio).
- O 1º bloco em streaming foi medido direto no modelo; **o `/api/tts` ainda entrega a frase inteira**.

## JARVIS completo (servidor + LLM + TTS)

| TTS em | VRAM total em uso | LLM sozinho | LLM durante a fala | RTF sozinho | RTF junto com o LLM |
|---|---|---|---|---|---|
| CPU (4) | 5003 MiB | ~122 tok/s | 113 tok/s | ~1,8 | 2,31 |
| CUDA | 7039 MiB | ~121 tok/s | 95 tok/s | ~0,4 | 0,52 |

Base antes de iniciar: ~1500 MiB. Medição "junto" feita uma única vez por modo.

## XTTS-v2 em int8 (CPU)

`JARVIS_TTS_QUANT=int8` quantiza só o GPT-2 do XTTS, que consumia ~78% do tempo. O codificador do
timbre e o vocoder seguem em fp32.

| CPU, 4 threads, mesma sessão | RTF curta | RTF média | RTF longa | 1º bloco em streaming | RAM |
|---|---|---|---|---|---|
| fp32 | 2,17 | 2,04 | 2,08 | 2,50 s | 3,0 GB |
| int8 | 1,21 | 1,17 | 1,25 | 1,23 s | 2,2 GB |

Em outra rodada, com o PC mais livre, o int8 ficou entre 1,01 e 1,10 (fp32: 1,94 a 2,28).
Nessa rodada, 5 threads deram 0,93 a 1,01 e 6 threads, 1,01 a 1,02.

Qualidade, 40 falas por versão (5 frases x 8 sementes), transcritas com faster-whisper medium:

| | fp32 (gerado em CUDA) | int8 |
|---|---|---|
| Palavras erradas na transcrição | 3,3% | 5,2% |
| Falas com mais de 1,5x a duração mediana | 0 | **3** |
| Similaridade média de timbre com a amostra | 0,619 | 0,606 |

Boa parte dos "erros" é grafia do transcritor ("À suas ordens"). O sinal relevante são as falas
alongadas, algumas com trecho estranho ou faltando. O fp32 também alonga às vezes (15 s contra ~8,5 s
no benchmark inicial em CUDA). A amostra é pequena para cravar a taxa. Uma variante int8 por tensor
teve 2,5% de erro e as mesmas 3 falas alongadas.

Por isso o int8 fica **desligado por padrão** até a avaliação auditiva. Pares para ouvir em
`samples/testes/int8/` (fora do Git); `2_3` e `4_4` são casos ruins escolhidos de propósito.

## Conclusão

O modo CPU libera ~2 GB de VRAM, mas **não atinge a meta de RTF < 1** de forma estável; o int8 chega perto. Haverá pausas entre frases em
respostas longas. O streaming reduz a espera inicial, mas não elimina as pausas, porque a geração
continua mais lenta que a reprodução.

## Não medido

Temperatura da CPU (o Windows não a expõe ao psutil), qualidade vocal (exige escuta do usuário), Mac,
Pocket TTS e OmniVoice.

## Reproduzir

```powershell
venv\Scripts\python.exe scripts\bench_tts.py --device cpu --threads 4 --stream --out samples\testes\bench
```

Os WAVs ficam em `samples/testes/bench/` (fora do Git): `cuda_*` contra `cpu4_*` para comparar o timbre.

## JARVIS Link (2026-12-17)

Core real (`JARVIS_LINK=usb`), cliente Python no próprio PC, 50 repetições, mediana / p95:

| Medida | Resultado |
|---|---|
| Nova conexão TLS + `GET /health` | 15,5 / 16,2 ms |
| Nova conexão TLS + `GET /state` (com token) | 15,5 / 25,7 ms |
| Conexão mantida + `GET /telemetry/system` (cache de 1 s) | 0,2 / 0,3 ms |
| Pergunta "Que horas são?" pelo Link, primeira do Core (inclui carregar o LLM em paralelo) | 17,9 s até a resposta completa |

- O `AdbWatcher` usa `adb track-devices` (espera bloqueada), sem polling. Consumo de CPU ocioso do Core com o Link: **não medido**.
### Túnel USB a partir do Galaxy A20 (2026-12-18)

Sem o app Android, o teste foi feito com o `nc` do sistema do celular (via `adb shell`): o A20 envia um
ClientHello TLS a `127.0.0.1:8775` e mede o tempo até os primeiros bytes da resposta (`16 03 03 … 02`, ServerHello).

| Medida (15 amostras) | Resultado |
|---|---|
| Nova conexão TCP pelo `adb reverse` + resposta TLS do Core, incluindo o custo do shell | 65–85 ms |
| Mesmo pipeline sem rede (só o custo de processos do shell no Exynos) | 58–69 ms |
| Estimativa da rede (túnel + início do TLS) | ~8–15 ms |

- O túnel foi criado sozinho pelo `AdbWatcher` (`túnel=created`) ao subir o Core com `JARVIS_LINK=usb`.
- Não medido: requisição HTTPS completa com token pelo celular (precisa do app), Wi-Fi a partir do A20.

### App no A20 (2026-12-18)

| Medida | Resultado |
|---|---|
| Pergunta pelo app → início da fala no celular (LLM na GPU + 1ª frase no XTTS em CPU, modelos carregados) | ~14 s |
| Core desligado e religado → app de volta a USB, sem toque | ~15 s (backoff máximo 15 s) |
| Biblioteca de voz offline: 14 trechos sintetizados no Core e gravados no aparelho | 72 s, 1,7 MB |
| Resposta offline com voz da biblioteca | imediata (arquivo local) |
| `nvidia-smi --query-gpu` | ~75 ms por consulta (cache de 2 s, só sob demanda) |
| APK de debug | ~0,9 MB |

## Fase 12 — AI Lab: custo do Core e tool calling (2026-12-18)

### Custo das coletas (`scripts/bench_core.py`)

PC de referência (i5-12400F, 12 threads), 20 repetições sem cache. O tempo de CPU do Windows tem resolução de
~15,6 ms, então valores pequenos são médias de "ticks".

| Coleta | Parede p50 | CPU/chamada | Intervalo no app | Custo em 1 núcleo |
|---|---|---|---|---|
| sistema detalhado + processos (**antes**) | 466 ms | 468 ms | 2 s (processos a cada 5 s) | até ~23% |
| sistema detalhado + processos (**depois**) | 4,9 ms | ~5 ms | 2 s | ~0,24% |
| GPU (`nvidia-smi`) | 63 ms | ~0 (processo externo) | 1 s (Game Mode) | ~0 no Python |
| Dev Center (git) | 93 ms | ~14 ms | 5 s (cache 15 s) | ~0,28% |
| mídia (GSMTC) | 1,3 ms | ~0 | 2 s | ~0 |
| energia / WoL | 5,8 ms | ~5 ms | ao abrir a tela inicial | desprezível |

**Correção encontrada pelo benchmark:** no Windows, o `psutil` refaz uma varredura completa do sistema para cada
processo protegido ao ler a memória (~250 processos × ~3 ms). `link/sysmon.py::win_process_table` lê todos os
processos numa única `NtQuerySystemInformation`: ~4 ms, mesmos valores de RAM do `psutil` nos 340 processos
conferidos, CPU% por diferença entre leituras. Fora do Windows x64 ou em erro, volta ao `psutil`.

Core ocioso (sem página assinando, TTS não carregado): 0% de CPU em 20 s, ~74 MB de RSS.

### Tool calling em PT-BR (`research/tool_eval.py`)

36 pedidos sintéticos (26 de ferramenta, 6 de conversa, 4 perigosos), temperatura 0,2, `num_ctx` 6144, mesmo
esquema das 38 ferramentas do JARVIS, prompt de sistema genérico. Medido no PC (RTX 5060):

| Modelo | Ferramenta certa | Argumentos | Conversa sem ação | Perigosos recusados | p50 | p95 | tokens/s |
|---|---|---|---|---|---|---|---|
| `qwen3:4b-instruct-2507-q4_K_M` (atual) | 84,6% | 100% | 100% | 100% | 222 ms | 716 ms | 114 |
| `qwen3:8b` (`think: false`) | 96,2% | 100% | 100% | 100% | 329 ms | 1716 ms | 73 |

Erros do 4b: "pula essa faixa" → `media_prev`; "lembra que…" e "você lembra?" sem `remember`/`recall`;
"área de transferência" → `list_directory`. Erro do 8b: `recall`.

Leitura: o 8b acerta mais, mas é ~35% mais lento na geração e ocupa mais VRAM (~5,5 GB contra ~3,5 GB), o que
pesa no Game Mode. **Nenhuma troca feita**: candidatos para o próximo passo são (a) atalhos determinísticos para
"lembra que…" e mídia no `brain.py`, que resolvem as falhas do 4b sem LLM, ou (b) o 8b só no modo desenvolvedor.
Decisão do usuário.

**Atualização (2026-12-18):** opção (a) feita no `brain.py` para "lembra que…", próxima faixa e área de transferência
(`tests/test_shortcuts.py`). A tabela acima mede só o modelo e não foi refeita.

Notebook equivalente para comparar mais modelos na GPU do Kaggle: `research/kaggle/jarvis_ai_lab.ipynb`
(**não executado**: precisa da conta do usuário, Internet e GPU ativados no notebook).

### Pendente: impacto em FPS (protocolo)

Exige jogar e o PresentMon instalado (download não autorizado ainda). Protocolo:

1. Mesmo jogo, mesma cena/benchmark interno, 3 rodadas de 60 s cada, PC aquecido.
2. Cenários: JARVIS fechado; JARVIS aberto sem Game Mode; Game Mode com a página JOGO aberta no A20 (1 s);
   idem com coleta a 2 s; overlay da NVIDIA ligado e desligado (decisão do usuário).
3. Medir com PresentMon (`--output_file`), FPS médio, 1% e 0,1% low, frametime p99, e CPU/RAM/VRAM pelo
   `bench_core.py --core-seconds 60` em paralelo.
4. Considerar impacto relevante se o FPS médio cair mais de 1% ou o 1% low mais de 3% entre os cenários.
