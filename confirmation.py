"""Confirmação de ações críticas pelo usuário, imposta no código.

O pedido guarda a operação exata (comando + timeout) no servidor. A thread que
pediu fica bloqueada até o usuário decidir no HUD ou o prazo vencer. O `id` só
vai pro HUD (SSE); nunca aparece no resultado da ferramenta, então o LLM não tem
como aprovar o próprio pedido.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

TTL_S = 60.0


@dataclass
class Pending:
    id: str
    command: str
    timeout: int
    dangerous: bool
    kind: str  # "shell" ou "keyboard"
    expires_at: float  # time.monotonic()
    decided: threading.Event = field(default_factory=threading.Event)
    approved: bool = False

    def event(self) -> dict[str, Any]:
        return {
            "type": "confirm_request",
            "id": self.id,
            "command": self.command,
            "timeout": self.timeout,
            "dangerous": self.dangerous,
            "kind": self.kind,
            "expires_in": round(max(0.0, self.expires_at - time.monotonic()), 1),
        }


class ConfirmationStore:
    def __init__(self, ttl: float = TTL_S) -> None:
        self.ttl = ttl
        self.notify: Callable[[dict[str, Any]], None] = lambda ev: None
        self._pending: dict[str, Pending] = {}
        self._lock = threading.Lock()

    def ask(self, command: str, timeout: int, dangerous: bool = False, kind: str = "shell") -> str:
        """Bloqueia até a decisão. Devolve 'approved', 'denied' ou 'expired'."""
        p = Pending(secrets.token_urlsafe(24), command, timeout, dangerous, kind,
                    time.monotonic() + self.ttl)
        with self._lock:
            self._pending[p.id] = p
        self.notify(p.event())
        p.decided.wait(self.ttl)
        with self._lock:
            # Se ainda está na fila ninguém decidiu a tempo: invalida o id.
            expired = self._pending.pop(p.id, None) is not None
        outcome = "expired" if expired else ("approved" if p.approved else "denied")
        self.notify({"type": "confirm_closed", "id": p.id, "outcome": outcome})
        return outcome

    def resolve(self, id_: str, command: str, approve: bool) -> bool:
        """Registra a decisão. False se o id não existe, já foi usado ou venceu,
        ou se o comando mostrado ao usuário não é exatamente o que está guardado."""
        with self._lock:
            p = self._pending.get(id_)
            if p is None or p.command != command or time.monotonic() >= p.expires_at:
                return False
            del self._pending[id_]  # uso único
            p.approved = approve is True
            p.decided.set()
            return True

    def pending(self) -> list[Pending]:
        now = time.monotonic()
        with self._lock:
            return [p for p in self._pending.values() if p.expires_at > now]
