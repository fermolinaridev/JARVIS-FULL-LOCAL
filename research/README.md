# JARVIS AI Lab

Experimentos reproduzíveis (fase 12). Nada aqui roda em produção.

- `tool_eval.py` + `tool_eval_dataset.jsonl` + `tool_schemas.json`: tool calling em PT-BR contra qualquer Ollama.
  `python research/tool_eval.py --model <modelo> [--model <outro>] --keep-alive 10m --unload [--no-think]`.
  Regenerar o esquema após mudar ferramentas:
  `venv\Scripts\python.exe -c "import json,tools; json.dump(tools.TOOL_SCHEMAS, open('research/tool_schemas.json','w',encoding='utf-8'), ensure_ascii=False, indent=1)"`.
- `kaggle/jarvis_ai_lab.ipynb`: a mesma avaliação na GPU do Kaggle (laboratório, nunca servidor).
- `results/`: saídas medidas (JSON por modelo, `bench_core.json`).
- `../scripts/bench_core.py`: custo de cada coleta do Core.

Resultados e leitura: `docs/PERFORMANCE.md`, seção "Fase 12".
