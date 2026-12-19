"""Desligar o computador, sempre em dois passos: pedir e confirmar.

O pedido gera um código de uso único que vale `TTL_S` segundos e só serve para o
aparelho que pediu. Depois de confirmado há uma contagem de `DELAY_S` segundos em
que ainda dá para cancelar. Nada é forçado: programa com trabalho não salvo segura
o desligamento, como no menu Iniciar (por isso a contagem é feita aqui:
`shutdown /t` maior que zero implicaria `/f`).
"""
from __future__ import annotations

import os
import secrets
import subprocess
import sys
import threading
import time
from typing import Any, Callable

TTL_S = 45
DELAY_S = 10


def shutdown_now() -> None:
    """Desliga de verdade. Levanta OSError/RuntimeError se o sistema recusar."""
    if os.environ.get("JARVIS_POWER_DRY") == "1":  # testes: percorre tudo, menos o comando
        print("[POWER] simulação: o computador seria desligado agora", flush=True)
        return
    if sys.platform == "win32":
        args = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shutdown.exe"), "/s", "/t", "0"]
    elif sys.platform == "darwin":
        args = ["osascript", "-e", 'tell application "System Events" to shut down']
    else:
        args = ["systemctl", "poweroff"]
    p = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=20,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f"código {p.returncode}").strip()[:200])


class PowerOff:
    def __init__(self, publish: Callable[[dict[str, Any]], None] = lambda ev: None,
                 run: Callable[[], None] = shutdown_now, delay: float = DELAY_S, ttl: float = TTL_S) -> None:
        self.publish, self.run, self.delay, self.ttl = publish, run, delay, ttl
        self._lock = threading.Lock()
        self._ask: tuple[str, str, float] | None = None  # código, quem pediu, validade
        self._timer: threading.Timer | None = None

    def ask(self, who: str) -> dict[str, Any]:
        with self._lock:
            if self._timer is not None:
                return {"state": "countdown", "seconds": self.delay}
            code = secrets.token_urlsafe(16)
            self._ask = (code, who, time.monotonic() + self.ttl)
        return {"state": "ask", "confirm": code, "expires_in": self.ttl}

    def confirm(self, who: str, code: str) -> dict[str, Any] | None:
        """Começa a contagem. None = código errado, já usado, vencido ou de outro aparelho."""
        with self._lock:
            ask = self._ask
            if ask is None or ask[1] != who or not secrets.compare_digest(ask[0].encode(), code.encode()):
                return None
            self._ask = None  # uso único
            if time.monotonic() >= ask[2] or self._timer is not None:
                return None
            self._timer = threading.Timer(self.delay, self._fire)
            self._timer.daemon = True
            self._timer.start()
        ev = {"state": "countdown", "seconds": self.delay}
        self.publish(ev)
        return ev

    def cancel(self) -> bool:
        """Desfaz o pedido ou a contagem. False = não havia nada para cancelar."""
        with self._lock:
            had = self._ask is not None or self._timer is not None
            self._ask = None
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        if had:
            self.publish({"state": "cancelled"})
        return had

    def _fire(self) -> None:
        with self._lock:
            if self._timer is not threading.current_thread():
                return  # cancelado no último instante
            self._timer = None
        self.publish({"state": "off"})
        time.sleep(min(1.0, self.delay))  # deixa o aviso chegar ao celular antes de a rede cair
        try:
            self.run()
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            self.publish({"state": "failed", "message": str(e)})
