"""A voz vista pelo Core: mesma interface do tts_engine, mas o modelo roda em tts_worker.py.

Descarregar = encerrar o processo. Devolve toda a RAM e a VRAM na hora, mesmo no meio de uma carga ou fala.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

import tts_engine  # leve: torch só é importado quando o modelo carrega, o que aqui nunca acontece

WORKER = Path(__file__).resolve().parent / "tts_worker.py"


def _spawn() -> Any:
    return subprocess.Popen([sys.executable, "-u", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            cwd=str(WORKER.parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class VoiceProcess:
    def __init__(self, spawn: Callable[[], Any] = _spawn) -> None:
        self._spawn = spawn
        self._lock = threading.Lock()   # uma fala por vez
        self._plock = threading.Lock()  # troca de processo
        self._proc: Any = None
        self._status: dict[str, Any] | None = None
        self._blocked = False

    @property
    def status(self) -> dict[str, Any]:
        st = self._status  # o unload pode zerar no meio
        return dict(st) if st else tts_engine.ENGINE.status

    @property
    def loaded(self) -> bool:
        return bool(self.status["loaded"])

    def block(self, on: bool) -> None:
        """Modo jogo: encerra a voz e não deixa nenhum pedido trazê-la de volta."""
        with self._plock:
            self._blocked = on
        if on:
            self.unload()

    def unload(self) -> bool:
        with self._plock:
            proc, self._proc, self._status = self._proc, None, None
        if proc is None:
            return False
        proc.kill()
        proc.wait(timeout=10)
        return True

    def warmup(self) -> None:
        self._request({"cmd": "warmup"})

    def synthesize(self, text: str, language: str = "pt") -> bytes:
        return self._request({"cmd": "synthesize", "text": text, "language": language})

    def _request(self, job: dict[str, Any]) -> bytes:
        with self._lock:
            with self._plock:
                if self._blocked:
                    raise RuntimeError("voz desligada no modo jogo")
                if self._proc is None or self._proc.poll() is not None:
                    self._proc, self._status = self._spawn(), None
                proc = self._proc
            try:
                proc.stdin.write(json.dumps(job).encode() + b"\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                head = json.loads(line) if line else None
                data = proc.stdout.read(head["size"]) if head else b""
            except (OSError, ValueError) as e:
                head, data, cause = None, b"", e
            else:
                cause = None
            if head is None or len(data) != head["size"]:
                with self._plock:
                    if self._proc is proc:
                        self._proc, self._status = None, None
                proc.kill()
                raise RuntimeError("a voz foi interrompida") from cause
            with self._plock:
                if self._proc is proc:
                    self._status = head["status"]
            if head["error"]:
                raise RuntimeError(head["error"])
            return data


ENGINE = VoiceProcess()


def synthesize(text: str, language: str = "pt") -> bytes:
    return ENGINE.synthesize(text, language=language)
