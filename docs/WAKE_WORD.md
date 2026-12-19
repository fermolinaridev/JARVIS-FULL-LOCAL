# Palavra de ativação "JARVIS" e voz local

Medido no Galaxy A20 (Android 11) em 2026-12-18.

## Como usar

- Menu → **ATENDER POR "JARVIS": SIM**. O aviso "● DIGA JARVIS" aparece enquanto o microfone espera o nome.
- Tudo numa frase: "Jarvis, que horas são?". O pedido é transcrito no próprio aparelho (Vosk).
- Ou em duas partes: "Jarvis", espere **OUVINDO** e fale. Aí o pedido vai para o reconhecedor do menu (Google por padrão),
  que erra menos: melhor para frases longas, nomes de músicas e cidades.
- Menu → **RECONHECER FALA**: *automático* (Google; sem internet usa o local) ou *só no aparelho*.

## Como funciona

- `VoiceService` roda no processo `:voice` com o Vosk 0.3.70 e o modelo `small-pt-0.3` (Apache 2.0). Ele só liga com o
  app visível, e para enquanto o JARVIS fala ou reconhece um pedido. O áudio da espera pelo nome fica na memória: não é
  gravado nem enviado. Só o pedido em duas partes, no modo automático, vai para o Google.
- "Jarvis" não existe no vocabulário do modelo. Uma gramática curta (`WakePhrase`) o ouve como "já vis/aves/avis"
  ("chaves" só se for a fala inteira) e tem frases-isca ("já vi isso", "já avisei"…).
- `WakeSession`: achado o nome, o áudio a partir do fim dele passa para o vocabulário livre. 0,8 s de silêncio encerram; se
  nada foi dito, abre o reconhecedor do menu. "Chaves" seguido de mais fala só vale se o resto começar como um pedido
  (`looksLikeRequest`). `LocalSpeech` corrige trocas previsíveis do Vosk ("time de dez minutos" → "timer…").
- `SoundGate` só decodifica quando há som acima do ruído da sala.
- O Kaldi aborta o processo com silêncio digital perfeito: `VoskModel.dither` soma ±3 ao áudio. Se mesmo assim cair, o
  HUD continua e a escuta volta sozinha em alguns segundos (testado encerrando o processo).

## Medidas

| Teste | Resultado |
|---|---|
| Chamadas sintéticas (XTTS, 14 vozes, ruído a 30/20/12 dB) | 118 de 126 atendidas (94%) |
| Nome e pedido na mesma frase (60 frases, 12 vozes, pouco ruído) | 58 atendidas; 55 com texto que leva à ação certa |
| Frases comuns, muitas escolhidas por serem parecidas | 3 alarmes falsos em 138 |
| Pelo ar, alto-falante do A20 → microfone do A20 | só o nome: 8 de 8; com pedido: 4 de 4 (vozes usadas no ajuste) |
| CPU do processo, sala quieta, 45 s | ~5% de um núcleo |
| Memória (PSS) | ~115 MB |
| Bateria | 35,2 °C, carregando, logo após os testes |

Vozes sintéticas, parte delas usada para ajustar a gramática: o acerto com pessoas pode ser diferente. **Não medidos:** voz
humana a distância, TV ou música ao fundo, alarmes falsos por dia e temperatura após horas ligado.

As trocas do `LocalSpeech` foram ajustadas nessas mesmas 60 frases. O ditado local leva ~0,9 s por segundo de áudio e erra mais que o Google ("qual o clima em Campinas amanhã" virou
"quem campina amanhã" pelo alto-falante).

## Compilar e reavaliar

```powershell
powershell -ExecutionPolicy Bypass -File scripts\get_vosk_model.ps1
```

Sem o modelo o APK compila e as duas opções somem do menu. No APK de debug, `WakeEvalReceiver` avalia WAVs de
`files/wake_eval` sem abrir o microfone.

Reverter: desligar no menu.
