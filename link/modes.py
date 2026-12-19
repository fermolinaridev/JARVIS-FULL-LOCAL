"""Modos operacionais do JARVIS (CLAUDE.md §7).

| Modo | Efeito real |
|---|---|
| normal | LLM sob demanda e voz carregada (padrão); ao sair de jogo/standby, recarrega a voz |
| standby | descarrega o LLM e o TTS do JARVIS agora; voltam sob demanda |
| developer | carrega o LLM e o mantém residente (`JARVIS_DEV_KEEP_ALIVE`, padrão 2h) |
| gaming | descarrega o LLM, encerra o processo da voz, para a ponte de mídia e as palmas (o Core só repassa dados) e recusa turnos de LLM e síntese pelo Link (só comandos diretos e voz pré-gerada no celular) |
| research | sem efeito automático (benchmarks e experimentos) |

Só mexe nos modelos do próprio JARVIS: nunca em outros modelos do Ollama nem em
outros processos. O estado devolvido é o REAL (consultado no Ollama e no TTS),
não só o que foi pedido.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

MODES = ("normal", "standby", "developer", "gaming", "research")
LABELS = {"normal": "Normal", "standby": "Standby", "developer": "Desenvolvedor",
          "gaming": "Jogo", "research": "Pesquisa"}


class ModeManager:
    def __init__(self, core: Any, data_dir: Path | None = None,
                 on_change: Callable[[dict[str, Any]], None] | None = None,
                 log: Callable[[str], None] = print) -> None:
        self.core = core
        self.path = (data_dir / "mode.json") if data_dir else None
        self.on_change = on_change or (lambda ev: None)
        self.log = log
        self.mode = "normal"
        self.previous: str | None = None
        self.since = time.time()
        self.by = "start"
        self._lock = threading.Lock()
        self._load()

    # -- persistência (o modo jogo não sobrevive a reinício: o jogo pode ter acabado)
    def _load(self) -> None:
        if not self.path or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        mode = data.get("mode")
        if mode in MODES and mode != "gaming":
            self.mode = mode

    def _save(self) -> None:
        if not self.path:
            return
        try:
            tmp = self.path.with_suffix(".tmp")
            keep = self.mode if self.mode != "gaming" else (self.previous or "normal")
            tmp.write_text(json.dumps({"mode": keep, "since": self.since}), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    # -- regras usadas pelo resto do Link
    def llm_allowed(self) -> bool:
        if self.mode != "gaming":
            return True
        return os.environ.get("JARVIS_GAMING_LLM", "0") == "1"

    def speech_allowed(self) -> bool:
        return self.mode != "gaming"

    # -- efeitos
    def _call(self, name: str, *args: Any) -> Any:
        fn = getattr(self.core, name, None)
        if fn is None:
            return None
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001 - efeito falho vira item do relatório
            return f"erro: {e}"

    def _apply(self, mode: str) -> list[dict[str, Any]]:
        effects: list[dict[str, Any]] = []
        if mode in ("gaming", "standby"):
            effects.append({"effect": "llm_unload", "result": self._call("llm_unload")})
            effects.append({"effect": "tts_unload", "result": self._call("tts_unload")})
        if (mode == "gaming") != (self.mode == "gaming"):
            effects.append({"effect": "light", "result": self._call("light", mode == "gaming")})
        if mode == "developer":
            ka = os.environ.get("JARVIS_DEV_KEEP_ALIVE", "2h")
            effects.append({"effect": "llm_preload", "keep_alive": ka, "result": "carregando"})
            threading.Thread(target=self._preload, args=(ka,), daemon=True, name="mode-preload").start()
        if mode in ("normal", "developer") and self.mode in ("gaming", "standby"):
            # a voz foi descarregada ao entrar no jogo: volta já, sem esperar a próxima fala
            effects.append({"effect": "tts_warm", "result": self._call("tts_warm")})
        return effects

    def _preload(self, keep_alive: str) -> None:
        """Carregar o LLM pode levar dezenas de segundos: fora da requisição.
        Ao terminar, publica o estado real de novo."""
        result = self._call("llm_preload", keep_alive)
        if self.mode != "developer":
            return
        self.on_change({"mode": self.mode, "previous": self.previous, "by": "preload",
                        "effects": [{"effect": "llm_preload", "keep_alive": keep_alive, "result": result}],
                        "state": self.state()})

    def set(self, mode: str, by: str = "device") -> dict[str, Any]:
        if mode not in MODES:
            raise ValueError(f"modo desconhecido: {mode}")
        with self._lock:
            prev = self.mode
            effects = self._apply(mode)
            self.previous, self.mode, self.since, self.by = prev, mode, time.time(), by
            self._save()
        state = self.state()
        self.log(f"modo: {prev} -> {mode} ({by})")
        self.on_change({"mode": mode, "previous": prev, "by": by, "effects": effects, "state": state})
        return {"ok": True, "mode": mode, "previous": prev, "effects": effects, "state": state}

    def resume(self) -> None:
        """Na inicialização: reaplica o efeito do modo salvo (o estado precisa ser real)."""
        if self.mode == "developer":
            self._apply("developer")

    def restore(self, by: str = "auto") -> dict[str, Any] | None:
        """Volta ao modo anterior (fim de jogo). Sem anterior, normal."""
        if self.mode != "gaming":
            return None
        return self.set(self.previous if self.previous and self.previous != "gaming" else "normal", by=by)

    def state(self) -> dict[str, Any]:
        models = self._call("llm_models")
        own = getattr(self.core, "model", None)
        llm_loaded = None
        if isinstance(models, list):
            llm_loaded = any(m.get("name") == own for m in models)
        tts = self._call("tts_status") or {}
        return {
            "mode": self.mode, "label": LABELS[self.mode], "previous": self.previous,
            "since": round(self.since, 1), "by": self.by,
            "available": [{"id": m, "label": LABELS[m]} for m in MODES],
            "llm_allowed": self.llm_allowed(), "speech_allowed": self.speech_allowed(),
            "real": {
                "llm_model": own,
                "llm_loaded": llm_loaded,  # None = Ollama não respondeu
                "ollama_models": models if isinstance(models, list) else None,
                "tts_loaded": tts.get("loaded") if isinstance(tts, dict) else None,
            },
        }
