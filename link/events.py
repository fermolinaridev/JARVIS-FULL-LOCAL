"""Eventos do Link: um canal por dispositivo, com retomada por Last-Event-ID.

Cada canal guarda os últimos eventos num buffer circular. Quem reconecta com o
último id recebido continua de onde parou; se esse id já saiu do buffer (ou é
de outra execução do Core), recebe `sync.required` e deve pedir um snapshot em
GET /api/v1/state. Nada aqui é global: a resposta de um dispositivo nunca vai
para o canal de outro.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

EVENT_VERSION = 1
RING_SIZE = 512


class Gap(Exception):
    """O id pedido não está mais no buffer: o cliente precisa de um snapshot."""


class _Channel:
    def __init__(self) -> None:
        self.ring: deque[dict[str, Any]] = deque(maxlen=RING_SIZE)
        self.seq = 0
        self.cond = threading.Condition()
        self.stream_gen = 0  # cada stream novo invalida o anterior (failover USB↔Wi-Fi)
        self.closed = False


class EventHub:
    def __init__(self, epoch: str) -> None:
        self.epoch = epoch
        self._lock = threading.Lock()
        self._channels: dict[str, _Channel] = {}

    def _channel(self, device_id: str) -> _Channel:
        with self._lock:
            ch = self._channels.get(device_id)
            if ch is None:
                ch = self._channels[device_id] = _Channel()
            return ch

    def publish(self, device_id: str, type_: str, payload: dict[str, Any] | None = None, *,
                request_id: str | None = None, session_id: str | None = None) -> dict[str, Any]:
        ch = self._channel(device_id)
        with ch.cond:
            ch.seq += 1
            ev = {
                "v": EVENT_VERSION,
                "id": f"{self.epoch}-{ch.seq}",
                "type": type_,
                "ts": round(time.time(), 3),
                "device_id": device_id,
                "session_id": session_id,
                "request_id": request_id,
                "payload": payload or {},
            }
            ch.ring.append(ev)
            ch.cond.notify_all()
        return ev

    def broadcast(self, type_: str, payload: dict[str, Any] | None = None) -> None:
        """Só para eventos sem dado privado (core.ready, mode.changed...)."""
        with self._lock:
            ids = list(self._channels)
        for device_id in ids:
            self.publish(device_id, type_, payload)

    def last_id(self, device_id: str) -> str:
        ch = self._channel(device_id)
        with ch.cond:
            return f"{self.epoch}-{ch.seq}"

    def cursor_for(self, device_id: str, last_event_id: str | None) -> int:
        """Posição a partir da qual mandar eventos. Levanta Gap se não der."""
        ch = self._channel(device_id)
        with ch.cond:
            if not last_event_id:
                return ch.seq  # stream novo: só o que vier daqui em diante
            epoch, _, num = last_event_id.rpartition("-")
            if epoch != self.epoch or not num.isdigit() or int(num) > ch.seq:
                raise Gap()
            n = int(num)
            oldest = ch.ring[0]["id"] if ch.ring else None
            oldest_n = int(oldest.rpartition("-")[2]) if oldest else ch.seq + 1
            if n < ch.seq and n + 1 < oldest_n:
                raise Gap()
            return n

    def open_stream(self, device_id: str) -> int:
        ch = self._channel(device_id)
        with ch.cond:
            ch.stream_gen += 1
            ch.closed = False
            ch.cond.notify_all()
            return ch.stream_gen

    def wait(self, device_id: str, cursor: int, gen: int, timeout: float) -> tuple[list[dict[str, Any]], int] | None:
        """Eventos depois de `cursor`. None = este stream foi substituído ou fechado."""
        ch = self._channel(device_id)
        with ch.cond:
            def ready() -> bool:
                return ch.seq > cursor or ch.stream_gen != gen or ch.closed
            ch.cond.wait_for(ready, timeout)
            if ch.stream_gen != gen or ch.closed:
                return None
            evs = [e for e in ch.ring if int(e["id"].rpartition("-")[2]) > cursor]
            return evs, ch.seq

    def close_device(self, device_id: str) -> None:
        """Revogação: derruba o stream e descarta os eventos guardados."""
        with self._lock:
            ch = self._channels.pop(device_id, None)
        if ch:
            with ch.cond:
                ch.closed = True
                ch.ring.clear()
                ch.cond.notify_all()

    def close_all(self) -> None:
        with self._lock:
            ids = list(self._channels)
        for device_id in ids:
            ch = self._channel(device_id)
            with ch.cond:
                ch.closed = True
                ch.cond.notify_all()


class DeltaCoalescer:
    """Junta tokens do LLM em pedaços (~80 ms) antes de publicar: evita centenas
    de eventos por resposta e que o buffer de retomada se esgote numa frase."""

    def __init__(self, emit, interval: float = 0.08, max_chars: int = 400) -> None:
        self.emit = emit
        self.interval = interval
        self.max_chars = max_chars
        self.buf: list[str] = []
        self.size = 0
        self.since = 0.0

    def add(self, text: str) -> None:
        if not self.buf:
            self.since = time.monotonic()
        self.buf.append(text)
        self.size += len(text)
        if self.size >= self.max_chars or time.monotonic() - self.since >= self.interval:
            self.flush()

    def flush(self) -> None:
        if self.buf:
            text = "".join(self.buf)
            self.buf, self.size = [], 0
            self.emit(text)
