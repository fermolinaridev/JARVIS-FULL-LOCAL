# JARVIS AI Lab

Experimentos reproduzíveis (fase 12). Nada aqui roda em produção.

- `tool_eval.py` + `tool_eval_dataset.jsonl` + `tool_schemas.json`: tool calling em PT-BR contra qualquer Ollama.
  `python research/tool_eval.py --model <modelo> [--model <outro>] --keep-alive 10m --unload [--no-think]`.
  Regenerar o esquema após mudar ferramentas: ver o cabeçalho de `tools.py::TOOL_SCHEMAS`.
- `kaggle/jarvis_ai_lab.ipynb`: a mesma avaliação na GPU do Kaggle (laboratório, nunca servidor).
- `results/`: saídas medidas (JSON por modelo, `bench_core.json`).
- `../scripts/bench_core.py`: custo de cada coleta do Core.

Resultados e leitura: `docs/PERFORMANCE.md`, seção "Fase 12".
