"""Cliente de referência do JARVIS Link (Python). Especificação executável do
que o app Android (Kotlin) deve fazer; usado pelos testes e para diagnóstico.

Regras que ele demonstra:
- Pin do certificado conferido ANTES de enviar o token.
- Prioridade USB → Wi-Fi; falha antes de enviar = tenta o próximo transporte.
- Falha DEPOIS de enviar um POST com efeito = resultado desconhecido: não
  reenvia às cegas; consulta o status pelo request_id (o Core deduplica) e, se o
  Core reiniciou (core_epoch mudou), devolve a decisão ao usuário.
- Eventos com Last-Event-ID; `sync.required` → buscar snapshot em /state.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import secrets
import socket
import ssl
from typing import Any, Iterator

# Estados da máquina de conectividade (mesmos nomes do app Android).
DISCONNECTED, USB_CONNECTING, USB_CONNECTED = "DISCONNECTED", "USB_CONNECTING", "USB_CONNECTED"
WIFI_CONNECTING, WIFI_CONNECTED, RECONNECTING = "WIFI_CONNECTING", "WIFI_CONNECTED", "RECONNECTING"
AUTH_REQUIRED, CORE_UNAVAILABLE, OFFLINE, ERROR = "AUTH_REQUIRED", "CORE_UNAVAILABLE", "OFFLINE", "ERROR"


class PinMismatch(Exception):
    """O servidor apresentou outro certificado: nada foi enviado."""


class Unreachable(Exception):
    """Nenhum byte do pedido saiu: pode tentar outro transporte."""


class TransportUnknown(Exception):
    """O pedido pode ter chegado ao Core; o resultado é desconhecido."""


class NeedsUserConfirmation(Exception):
    """O Core reiniciou com uma ação em aberto: só o usuário decide repetir."""


def new_request_id() -> str:
    return "rq_" + secrets.token_hex(10)


class LinkClient:
    def __init__(self, transports: list[tuple[str, str, int]], pin: str, token: str | None = None,
                 timeout: float = 5.0) -> None:
        self.transports = transports  # [("usb", "127.0.0.1", 8775), ("wifi", "192.168.0.10", 8776)]
        self.pin = pin
        self.token = token
        self.timeout = timeout
        self.state = DISCONNECTED
        self.transport: str | None = None
        self.core_epoch: str | None = None

    # -- conexão
    def _ctx(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # a confiança vem do pin, conferido logo abaixo
        return ctx

    def _open(self, host: str, port: int, timeout: float) -> http.client.HTTPSConnection:
        conn = http.client.HTTPSConnection(host, port, context=self._ctx(), timeout=timeout)
        try:
            conn.connect()
        except (OSError, ssl.SSLError) as e:
            conn.close()
            raise Unreachable(str(e)) from None
        der = conn.sock.getpeercert(binary_form=True)
        if hashlib.sha256(der).hexdigest() != self.pin:
            conn.close()
            raise PinMismatch(f"{host}:{port}")
        return conn

    def _headers(self, body: bytes | None) -> dict[str, str]:
        h = {"Accept": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            h["Content-Type"] = "application/json"
        return h

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None, *,
                retry_safe: bool = True, timeout: float | None = None) -> tuple[int, Any]:
        body = json.dumps(payload).encode() if payload is not None else None
        for name, host, port in self.transports:
            self.state = USB_CONNECTING if name == "usb" else WIFI_CONNECTING
            try:
                conn = self._open(host, port, timeout or self.timeout)
            except Unreachable:
                continue
            except PinMismatch:
                self.state = ERROR
                continue  # outro processo na porta: nunca manda o token para ele
            try:
                conn.request(method, path, body=body, headers=self._headers(body))
                resp = conn.getresponse()
                raw = resp.read()
            except (OSError, ssl.SSLError, http.client.HTTPException) as e:
                conn.close()
                if retry_safe:
                    continue
                self.state = RECONNECTING
                raise TransportUnknown(str(e)) from None
            conn.close()
            self.transport = name
            self.state = USB_CONNECTED if name == "usb" else WIFI_CONNECTED
            if resp.status == 401:
                self.state = AUTH_REQUIRED
            ctype = resp.getheader("Content-Type", "")
            return resp.status, (json.loads(raw) if "json" in ctype and raw else raw)
        self.transport = None
        self.state = OFFLINE
        raise Unreachable("nenhum transporte respondeu")

    # -- fluxo
    def pair(self, code: str, name: str) -> dict[str, Any]:
        status, data = self.request("POST", "/api/v1/devices/pair", {"code": code, "name": name}, retry_safe=False)
        if status != 200:
            raise RuntimeError(data)
        self.token = data["token"]
        self.core_epoch = data["core_epoch"]
        return data

    def refresh_state(self) -> dict[str, Any]:
        status, data = self.request("GET", "/api/v1/state")
        if status == 200:
            self.core_epoch = data["core_epoch"]
        return data

    def execute_action(self, action: str, params: dict[str, Any] | None = None,
                       request_id: str | None = None) -> dict[str, Any]:
        if self.core_epoch is None:
            self.refresh_state()
        rid = request_id or new_request_id()
        payload = {"request_id": rid, "action": action, "params": params or {}, "core_epoch": self.core_epoch}
        try:
            status, data = self.request("POST", "/api/v1/actions/execute", payload, retry_safe=False)
        except TransportUnknown:
            return self._recover_action(rid, payload)
        if status == 409 and isinstance(data, dict) and data.get("error", {}).get("code") == "core_restarted":
            raise NeedsUserConfirmation(rid)
        return data

    def _recover_action(self, rid: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Resultado desconhecido: consulta antes de qualquer repetição."""
        status, data = self.request("GET", f"/api/v1/actions/status?request_id={rid}")
        if status == 200:
            return {**data, "recovered": True}
        if data.get("core_epoch") != payload["core_epoch"]:
            # O Core reiniciou: a ação pode ou não ter rodado. Decisão do usuário.
            self.core_epoch = data.get("core_epoch")
            raise NeedsUserConfirmation(rid)
        # Mesmo Core e nenhum registro: o pedido não chegou. Repetir com o MESMO id é seguro.
        status, data = self.request("POST", "/api/v1/actions/execute", payload, retry_safe=False)
        return {**data, "recovered": True}

    def events(self, last_event_id: str | None = None, timeout: float = 20.0) -> Iterator[dict[str, Any]]:
        """Lê o SSE do transporte preferido. Gera dicts de evento (inclui sync.required)."""
        for name, host, port in self.transports:
            try:
                conn = self._open(host, port, timeout)
            except (Unreachable, PinMismatch):
                continue
            headers = self._headers(None)
            if last_event_id:
                headers["Last-Event-ID"] = last_event_id
            conn.request("GET", "/api/v1/events", headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                conn.close()
                raise RuntimeError(f"events: HTTP {resp.status}")
            self.transport = name
            try:
                data_lines: list[str] = []
                while True:
                    try:
                        line = resp.fp.readline()
                    except (socket.timeout, OSError, ssl.SSLError):
                        return
                    if not line:
                        return
                    text = line.decode("utf-8").rstrip("\r\n")
                    if text.startswith("data: "):
                        data_lines.append(text[6:])
                    elif text == "" and data_lines:
                        yield json.loads("\n".join(data_lines))
                        data_lines = []
            finally:
                conn.close()
        raise Unreachable("nenhum transporte para eventos")
