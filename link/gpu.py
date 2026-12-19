"""Telemetria da GPU NVIDIA pelo `nvidia-smi` (vem com o driver; nada a instalar).

- Só amostra quando alguém pede telemetria (amostragem sob demanda, como o
  NvidiaDemand do PhoneBox) e guarda a leitura por 2 s para todos os clientes.
- Sem NVIDIA, sem driver ou com erro: devolve None (a métrica aparece em
  `unavailable`, nunca como 0).
- Só leitura de contadores públicos do driver: nada de memória de processos,
  injeção ou APIs privadas.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

FIELDS = ("name", "utilization.gpu", "memory.used", "memory.total", "temperature.gpu",
          "power.draw", "fan.speed", "clocks.sm")
KEYS = ("name", "usage_percent", "vram_used_mb", "vram_total_mb", "temperature_c",
        "power_w", "fan_percent", "clock_mhz")

Runner = Callable[[list[str]], str]


def find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    if sys.platform == "win32":
        cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        if os.path.isfile(cand):
            return cand
    return None


def _default_runner(cmd: list[str]) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=True,
                          creationflags=flags).stdout


def _num(v: str) -> float | int | None:
    v = v.strip()
    if not v or v.startswith("[") or v.lower() in ("n/a", "not supported"):
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return int(f) if f.is_integer() else round(f, 1)


def parse(output: str) -> list[dict[str, Any]]:
    gpus = []
    for line in output.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != len(FIELDS):
            continue
        g: dict[str, Any] = {"name": parts[0] or None}
        for key, raw in zip(KEYS[1:], parts[1:]):
            g[key] = _num(raw)
        gpus.append(g)
    return gpus


class GpuSampler:
    def __init__(self, exe: str | None = None, runner: Runner | None = None, ttl: float = 2.0) -> None:
        self.exe = exe if exe is not None else find_nvidia_smi()
        self.runner = runner or _default_runner
        self.ttl = ttl
        self._lock = threading.Lock()
        self._t = 0.0
        self._data: list[dict[str, Any]] | None = None
        self._fails = 0

    def sample(self) -> list[dict[str, Any]] | None:
        if not self.exe:
            return None
        with self._lock:
            # após falhas seguidas, espera mais antes de tentar de novo (driver ausente, GPU dormindo)
            wait = self.ttl if self._fails < 3 else 30.0
            if time.monotonic() - self._t < wait:
                return self._data
            self._t = time.monotonic()
            try:
                out = self.runner([self.exe, "--query-gpu=" + ",".join(FIELDS), "--format=csv,noheader,nounits"])
                self._data = parse(out) or None
                self._fails = 0 if self._data else self._fails + 1
            except (OSError, subprocess.SubprocessError, ValueError):
                self._data = None
                self._fails += 1
            return self._data
