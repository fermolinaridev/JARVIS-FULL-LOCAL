"""Listeners HTTPS do JARVIS Link e as rotas /api/v1.

Dois listeners, o mesmo certificado e as mesmas rotas:
  usb  127.0.0.1:8775  destino do `adb reverse` (o celular abre 127.0.0.1:8775)
  lan  0.0.0.0:8776    só com JARVIS_LINK=lan; aceita apenas IPs privados

Localhost não é tratado como confiável: no celular, qualquer app alcança a ponta
do túnel, e no PC qualquer processo alcança a porta. Por isso TLS (com pin do
certificado no cliente) e token por dispositivo em toda rota, exceto /health e
/devices/pair. O HUD desktop continua no servidor HTTP próprio, em main.py.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse

import tools

from . import API_VERSION, actions
from .events import DeltaCoalescer, EventHub, Gap
from .gpu import GpuSampler
from .devcenter import DevCenter
from power_off import PowerOff
from .game import GameManager
from .media import MediaSessions
from .layouts import LayoutStore
from .modes import ModeManager
from .hardware import use_source
from .qr import svg as qr_svg
from .sysmon import SystemSampler
from .weather import WeatherService, use_shared
from .store import AuditLog, Device, DeviceStore, Pairing, TokenBucket, ensure_certificate, restrict_dir

ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 16 * 1024
MAX_MESSAGE_CHARS = 2000
MAX_SPEECH_CHARS = 600
MAX_CONNECTIONS = 32
_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
_SKIP_ADAPTERS = re.compile(r"vethernet|virtual|vmware|virtualbox|wsl|hyper-v|bluetooth|loopback|docker", re.I)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# --- Idempotência --------------------------------------------------------------

@dataclass
class Record:
    request_id: str
    kind: str
    fingerprint: str
    status: str = "accepted"  # accepted, running, completed, failed, cancelled
    result: Any = None
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)

    def public(self) -> dict[str, Any]:
        return {"request_id": self.request_id, "kind": self.kind, "status": self.status,
                "result": self.result, "created": round(self.created, 3), "updated": round(self.updated, 3)}


class RequestRegistry:
    """Últimos 256 request_id por dispositivo. Repetir um id devolve o registro
    existente em vez de executar de novo; o mesmo id com outro conteúdo é 409."""

    MAX_PER_DEVICE = 256

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_device: dict[str, OrderedDict[str, Record]] = {}

    def begin(self, device_id: str, request_id: str, kind: str, fingerprint: str) -> tuple[Record, bool]:
        with self._lock:
            recs = self._by_device.setdefault(device_id, OrderedDict())
            rec = recs.get(request_id)
            if rec is not None:
                if rec.kind != kind or rec.fingerprint != fingerprint:
                    raise ApiError(409, "request_id_reused", "request_id já usado com outro conteúdo")
                return rec, False
            rec = recs[request_id] = Record(request_id, kind, fingerprint)
            while len(recs) > self.MAX_PER_DEVICE:
                recs.popitem(last=False)
            return rec, True

    def get(self, device_id: str, request_id: str) -> Record | None:
        with self._lock:
            return self._by_device.get(device_id, {}).get(request_id)

    def update(self, rec: Record, status: str, result: Any = None) -> None:
        with self._lock:
            rec.status, rec.updated = status, time.time()
            if result is not None:
                rec.result = result

    def drop_device(self, device_id: str) -> None:
        with self._lock:
            self._by_device.pop(device_id, None)


def _fingerprint(obj: Any) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


# --- Assistente por dispositivo -------------------------------------------------

class _DeviceAssistant:
    def __init__(self, brain: Any) -> None:
        self.brain = brain
        self.lock = threading.Lock()
        self.current: Record | None = None
        self.cancel = threading.Event()


class AssistantManager:
    """Uma conversa e no máximo um turno em andamento por dispositivo."""

    def __init__(self, service: "LinkService") -> None:
        self.svc = service
        self._lock = threading.Lock()
        self._devices: dict[str, _DeviceAssistant] = {}

    def _get(self, device_id: str) -> _DeviceAssistant:
        with self._lock:
            da = self._devices.get(device_id)
            if da is None:
                da = self._devices[device_id] = _DeviceAssistant(self.svc.core.new_brain())
            return da

    def busy(self, device_id: str) -> Record | None:
        da = self._get(device_id)
        with da.lock:
            return da.current

    def is_shortcut(self, device_id: str, text: str) -> bool:
        check = getattr(self._get(device_id).brain, "is_shortcut", None)
        return bool(check and check(text))

    def submit(self, dev: Device, request_id: str, text: str) -> tuple[Record, bool]:
        da = self._get(dev.id)
        with da.lock:
            rec, new = self.svc.registry.begin(dev.id, request_id, "assistant.message", _fingerprint(text))
            if not new:
                return rec, False
            if da.current is not None:
                self.svc.registry.update(rec, "failed", {"error": "busy"})
                raise ApiError(409, "assistant_busy", "já há um turno em andamento neste dispositivo")
            da.current = rec
            da.cancel.clear()
        threading.Thread(target=self._run, args=(dev.id, da, rec, text), daemon=True,
                         name=f"LinkTurn-{dev.id}").start()
        return rec, True

    def cancel(self, device_id: str, request_id: str) -> Record | None:
        rec = self.svc.registry.get(device_id, request_id)
        if rec is None or rec.kind != "assistant.message":
            return None
        da = self._get(device_id)
        with da.lock:
            if da.current is rec:
                da.cancel.set()
        return rec

    def forget(self, device_id: str) -> None:
        with self._lock:
            da = self._devices.pop(device_id, None)
        if da:
            da.cancel.set()

    def _run(self, device_id: str, da: _DeviceAssistant, rec: Record, text: str) -> None:
        hub, reg, rid = self.svc.hub, self.svc.registry, rec.request_id

        def pub(type_: str, payload: dict[str, Any] | None = None) -> None:
            hub.publish(device_id, type_, payload, request_id=rid)

        reg.update(rec, "running")
        pub("assistant.thinking")
        deltas = DeltaCoalescer(lambda t: pub("assistant.response.delta", {"text": t}))
        memory = da.brain.memory
        snapshot = list(memory.history)
        full_text, failed, cancelled = "", None, False
        gen = da.brain.think(text)
        try:
            with tools.tool_policy(actions.remote_tool_policy), self.svc.core.turn():
                for ev in gen:
                    if da.cancel.is_set():
                        cancelled = True
                        break
                    kind = ev.get("type")
                    if kind == "token":
                        deltas.add(ev.get("text", ""))
                    elif kind == "tool_call":
                        deltas.flush()
                        pub("assistant.tool", {"name": ev.get("name")})  # sem argumentos: podem ser privados
                    elif kind == "tool_result":
                        try:
                            ok = json.loads(ev.get("result") or "{}").get("ok", True) is not False
                        except (ValueError, AttributeError):
                            ok = True
                        pub("assistant.tool.completed", {"name": ev.get("name"), "ok": ok})
                    elif kind == "assistant_end":
                        deltas.flush()
                        full_text = ev.get("full_text", "")
                    elif kind == "error":
                        failed = ev.get("message") or "erro"
        except Exception as e:  # noqa: BLE001
            failed = f"falha interna: {type(e).__name__}"
        finally:
            gen.close()  # fecha o stream do Ollama se foi interrompido no meio
            deltas.flush()
        if cancelled:
            # Turno interrompido: não deixa tool_call sem resposta no histórico.
            memory.history[:] = snapshot + [{"role": "user", "content": text},
                                            {"role": "assistant", "content": "[interrompido pelo usuário]"}]
            reg.update(rec, "cancelled", {"text": full_text})
            pub("assistant.cancelled")
        elif failed:
            reg.update(rec, "failed", {"error": failed})
            pub("assistant.error", {"message": failed})
        else:
            reg.update(rec, "completed", {"text": full_text})
            pub("assistant.response.completed", {"text": full_text})
        with da.lock:
            if da.current is rec:
                da.current = None


# --- Servidores TLS ---------------------------------------------------------------

class _LinkHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # No Windows, SO_REUSEADDR deixa OUTRO processo ocupar a mesma porta: proibido.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, addr: tuple[str, int], service: "LinkService", transport: str, ctx: ssl.SSLContext) -> None:
        self.service, self.transport, self.ctx = service, transport, ctx
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(addr, LinkHandler)

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request: Any, client_address: Any) -> bool:
        if self.transport == "lan" and not _lan_client_allowed(client_address[0]):
            return False
        return True

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def finish_request(self, request: Any, client_address: Any) -> None:
        # O handshake roda na thread da conexão: um cliente lento não trava o accept.
        request.settimeout(10)
        try:
            tls = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        try:
            tls.settimeout(30)
            self.RequestHandlerClass(tls, client_address, self)
        finally:
            try:
                tls.close()
            except OSError:
                pass


def _lan_client_allowed(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return addr.is_private or addr.is_loopback or addr in ipaddress.ip_network("100.64.0.0/10")


def lan_addresses() -> list[str]:
    """IPv4 privados das placas físicas, para o QR de pareamento."""
    try:
        import psutil
        stats = psutil.net_if_stats()
        out: list[str] = []
        for name, addrs in psutil.net_if_addrs().items():
            if _SKIP_ADAPTERS.search(name) or not getattr(stats.get(name), "isup", False):
                continue
            for a in addrs:
                if a.family == socket.AF_INET and _lan_client_allowed(a.address) \
                        and not ipaddress.ip_address(a.address).is_loopback:
                    out.append(a.address)
        return out[:8]
    except Exception:
        return []


# --- Handler ------------------------------------------------------------------------

class LinkHandler(BaseHTTPRequestHandler):
    server_version = "JARVIS-Link/1"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    server: _LinkHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    # -- resposta
    def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        except (OSError, ssl.SSLError):
            self.close_connection = True

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, err: ApiError) -> None:
        self._json(err.status, {"ok": False, "error": {"code": err.code, "message": err.message}})

    # -- entrada
    def _drain(self) -> None:
        """Lê e descarta um corpo pequeno antes de recusar o pedido (401/403/404).
        Fechar com dados por ler faz o Windows mandar RST e a resposta se perde:
        o cliente veria 'inalcançável' em vez de 'token revogado'."""
        raw = (self.headers.get("Content-Length") or "0").strip()
        if self.headers.get("Transfer-Encoding") or not (raw.isascii() and raw.isdigit()) or len(raw) > 9:
            return
        left = min(int(raw), MAX_BODY)
        try:
            while left > 0 and (chunk := self.rfile.read(min(left, 65536))):
                left -= len(chunk)
        except (OSError, ssl.SSLError):
            pass
        self._body_read = True

    def _body(self) -> dict[str, Any]:
        raw = (self.headers.get("Content-Length") or "0").strip()
        if self.headers.get("Transfer-Encoding") or not (raw.isascii() and raw.isdigit()) or len(raw) > 9:
            self.close_connection = True
            raise ApiError(400, "bad_length", "Content-Length inválido")
        length = int(raw)
        if length > MAX_BODY:
            # Descarta o que veio (até 1 MB) antes de responder: fechar com dados
            # por ler faz o Windows derrubar a conexão e o 413 não chega.
            left = min(length, 1024 * 1024)
            while left > 0 and (chunk := self.rfile.read(min(left, 65536))):
                left -= len(chunk)
            self._body_read = True  # já descartado: _drain não deve esperar mais nada
            self.close_connection = True
            raise ApiError(413, "too_large", "corpo grande demais")
        if not length:
            self._body_read = True
            return {}
        data = self.rfile.read(length)
        self._body_read = True
        if self.headers.get_content_type() != "application/json":
            raise ApiError(415, "bad_content_type", "use Content-Type: application/json")
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise ApiError(400, "bad_json", "JSON inválido") from None
        if not isinstance(payload, dict):
            raise ApiError(400, "bad_json", "o corpo precisa ser um objeto JSON")
        return payload

    def _device(self, scope: str | None) -> Device:
        svc = self.server.service
        auth = self.headers.get("Authorization") or ""
        dev = svc.store.authenticate(auth[7:].strip() if auth.startswith("Bearer ") else None)
        if dev is None:
            ip = self.client_address[0]
            svc.audit.write("auth_failed", transport=self.server.transport, ip=ip, path=self.path[:80])
            if not svc.fail_bucket(ip).take():
                raise ApiError(429, "rate_limited", "tentativas demais")
            raise ApiError(401, "unauthorized", "token ausente, inválido ou revogado")
        if scope and scope not in dev.scopes:
            raise ApiError(403, "forbidden_scope", f"este dispositivo não tem a permissão '{scope}'")
        if not svc.device_bucket(dev.id).take():
            raise ApiError(429, "rate_limited", "requisições demais")
        svc.store.touch(dev, self.server.transport)
        return dev

    def _handle(self, method: str) -> None:
        svc = self.server.service
        self._body_read = False
        try:
            # Navegador nenhum fala com o Link: só o app nativo, que não manda estes cabeçalhos.
            if self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"):
                self.close_connection = True
                raise ApiError(403, "browser_forbidden", "acesso por navegador não é permitido")
            url = urlparse(self.path)
            route = ROUTES.get((method, url.path))
            if route is None:
                if method == "POST":
                    self.close_connection = True
                raise ApiError(404, "not_found", "rota inexistente")
            handler, scope, needs_auth = route
            dev = self._device(scope) if needs_auth else None
            body = self._body() if method == "POST" else {}
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            handler(self, svc, dev, body, query)
        except ApiError as e:
            if method == "POST" and not self._body_read:
                self.close_connection = True  # corpo não lido: a conexão não serve para a próxima
                self._drain()
            self._error(e)
        except (OSError, ssl.SSLError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001
            svc.log(f"erro em {method} {self.path[:60]}: {type(e).__name__}: {e}")
            self._error(ApiError(500, "internal", "erro interno"))

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")


def _require_request_id(body: dict[str, Any]) -> str:
    rid = body.get("request_id")
    if not isinstance(rid, str) or not _REQUEST_ID.fullmatch(rid):
        raise ApiError(400, "bad_request_id", "request_id obrigatório: 8 a 64 caracteres [A-Za-z0-9_-]")
    return rid


def _str_field(body: dict[str, Any], key: str, limit: int, required: bool = True) -> str:
    value = body.get(key, "")
    if not isinstance(value, str):
        raise ApiError(400, "bad_field", f"'{key}' precisa ser texto")
    value = value.strip()
    if required and not value:
        raise ApiError(400, "bad_field", f"'{key}' vazio")
    if len(value) > limit:
        raise ApiError(400, "bad_field", f"'{key}' longo demais (máximo {limit})")
    return value


# --- Rotas ------------------------------------------------------------------------------

def r_health(h: LinkHandler, svc: "LinkService", dev: Any, body: Any, q: Any) -> None:
    h._json(200, {"ok": True, "service": "jarvis-core", "api": API_VERSION,
                  "core_id": svc.fingerprint[:16], "core_epoch": svc.epoch, "time": round(time.time(), 3)})


def r_pair(h: LinkHandler, svc: "LinkService", dev: Any, body: dict[str, Any], q: Any) -> None:
    ip = h.client_address[0]
    if not svc.fail_bucket("pair:" + ip).take():
        raise ApiError(429, "rate_limited", "tentativas demais")
    code = _str_field(body, "code", 16)
    name = _str_field(body, "name", 60, required=False) or "Android"
    result = svc.pairing.claim(code, name)
    if isinstance(result, str):
        svc.audit.write("pair_failed", transport=h.server.transport, ip=ip, reason=result)
        raise ApiError(403, "pairing_refused", result)
    new_dev, token = result
    svc.audit.write("paired", device=new_dev.id, name=new_dev.name, scopes=new_dev.scopes,
                    transport=h.server.transport, ip=ip)
    svc.log(f"dispositivo pareado: {new_dev.name} ({new_dev.id}) via {h.server.transport}")
    svc.notify_desktop({"type": "link_paired", "device": new_dev.public()})
    h._json(200, {"ok": True, "device_id": new_dev.id, "token": token, "scopes": new_dev.scopes,
                  "core_id": svc.fingerprint[:16], "core_epoch": svc.epoch})


def r_revoke_self(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: Any) -> None:
    svc.revoke(dev.id, by="device")
    h._json(200, {"ok": True})


def r_capabilities(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: Any) -> None:
    h._json(200, svc.capabilities(dev))


def r_state(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: Any) -> None:
    h._json(200, svc.snapshot(dev, h.server.transport))


def r_events(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: dict[str, str]) -> None:
    last = h.headers.get("Last-Event-ID") or q.get("last_event_id")
    gap = False
    try:
        cursor = svc.hub.cursor_for(dev.id, last)
    except Gap:
        gap, cursor = True, int(svc.hub.last_id(dev.id).rpartition("-")[2])
    gen = svc.hub.open_stream(dev.id)
    h.close_connection = True
    try:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream; charset=utf-8")
        h.send_header("Cache-Control", "no-store")
        h.send_header("Connection", "close")
        h.end_headers()
        h.wfile.write(b"retry: 3000\n\n")
        if gap:
            h.wfile.write(("event: sync.required\ndata: " + json.dumps(
                {"type": "sync.required", "reason": "eventos perdidos ou Core reiniciado",
                 "core_epoch": svc.epoch}) + "\n\n").encode())
        h.wfile.flush()
        while not svc.stopping.is_set():
            got = svc.hub.wait(dev.id, cursor, gen, timeout=15.0)
            if got is None:
                break  # outro stream assumiu, ou o dispositivo foi revogado
            evs, _ = got
            if not evs:
                h.wfile.write(b": ping\n\n")
            for ev in evs:
                cursor = int(ev["id"].rpartition("-")[2])
                h.wfile.write(f"id: {ev['id']}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                              .encode("utf-8"))
            h.wfile.flush()
    except (OSError, ssl.SSLError):
        pass


def r_message(h: LinkHandler, svc: "LinkService", dev: Device, body: dict[str, Any], q: Any) -> None:
    rid = _require_request_id(body)
    text = _str_field(body, "text", MAX_MESSAGE_CHARS)
    # No modo jogo o LLM fica fora da GPU, mas clima, volume e mídia não precisam dele.
    if not svc.modes.llm_allowed() and not svc.assistant.is_shortcut(dev.id, text):
        raise ApiError(409, "mode_blocks_llm", "modo jogo: o LLM está descarregado para não pesar no jogo")
    rec, new = svc.assistant.submit(dev, rid, text)
    h._json(202 if new else 200, {"ok": True, "duplicate": not new, **rec.public()})


def r_cancel(h: LinkHandler, svc: "LinkService", dev: Device, body: dict[str, Any], q: Any) -> None:
    rid = _require_request_id(body)
    rec = svc.assistant.cancel(dev.id, rid)
    if rec is None:
        raise ApiError(404, "unknown_request", "request_id desconhecido")
    h._json(200, {"ok": True, **rec.public()})


def r_assistant_status(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: dict[str, str]) -> None:
    rid = q.get("request_id")
    if rid:
        rec = svc.registry.get(dev.id, rid)
        if rec is None or rec.kind != "assistant.message":
            raise ApiError(404, "unknown_request", "request_id desconhecido (ou de antes de reiniciar o Core)")
        h._json(200, {"ok": True, **rec.public()})
        return
    cur = svc.assistant.busy(dev.id)
    h._json(200, {"ok": True, "busy": cur is not None, "request_id": cur.request_id if cur else None})


def r_speech(h: LinkHandler, svc: "LinkService", dev: Device, body: dict[str, Any], q: Any) -> None:
    text = _str_field(body, "text", MAX_SPEECH_CHARS)
    if not svc.modes.speech_allowed():
        raise ApiError(409, "mode_blocks_speech", "modo jogo: síntese de voz suspensa (use as frases guardadas)")
    language = _str_field(body, "language", 8, required=False) or "pt"
    if not re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", language):
        raise ApiError(400, "bad_field", "language inválido")
    try:
        wav = svc.core.synthesize(text, language)
    except Exception as e:  # noqa: BLE001
        raise ApiError(503, "tts_unavailable", f"voz indisponível: {e}") from None
    h._send(200, wav, "audio/wav")


def r_telemetry(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: dict[str, str]) -> None:
    h._json(200, svc.telemetry(processes=q.get("processes") == "1", detail=q.get("detail") == "1"))


def r_action_execute(h: LinkHandler, svc: "LinkService", dev: Device, body: dict[str, Any], q: Any) -> None:
    rid = _require_request_id(body)
    if body.get("core_epoch") != svc.epoch:
        # O Core reiniciou depois que o cliente montou o pedido: um resultado
        # anterior pode ter se perdido. O cliente deve consultar e confirmar com o usuário.
        raise ApiError(409, "core_restarted", "core_epoch diferente: consulte /state antes de repetir")
    action_id = body.get("action")
    params = body.get("params") or {}
    if not isinstance(action_id, str) or action_id not in actions.ACTIONS:
        raise ApiError(404, "unknown_action", "ação desconhecida; veja /capabilities")
    if not isinstance(params, dict):
        raise ApiError(400, "bad_field", "'params' precisa ser objeto")
    rec, new = svc.registry.begin(dev.id, rid, "action:" + action_id, _fingerprint(params))
    if not new:
        h._json(200, {"ok": True, "duplicate": True, **rec.public()})
        return
    svc.registry.update(rec, "running")
    try:
        with svc.action_lock:
            out = actions.execute(action_id, params)
    except actions.InvalidParams as e:
        svc.registry.update(rec, "failed", {"error": str(e)})
        raise ApiError(400, "bad_params", str(e)) from None
    status = "completed" if out["ok"] else "failed"
    svc.registry.update(rec, status, out)
    svc.audit.write("action", device=dev.id, action=action_id, status=status, transport=h.server.transport)
    svc.hub.publish(dev.id, "action.completed" if out["ok"] else "action.failed",
                    {"action": action_id, "ok": out["ok"]}, request_id=rid)
    h._json(200, {"ok": True, "duplicate": False, **rec.public()})


def r_action_status(h: LinkHandler, svc: "LinkService", dev: Device, body: Any, q: dict[str, str]) -> None:
    rid = q.get("request_id") or ""
    rec = svc.registry.get(dev.id, rid)
    if rec is None or not rec.kind.startswith("action:"):
        h._json(404, {"ok": False, "status": "unknown", "core_epoch": svc.epoch,
                      "error": {"code": "unknown_request", "message": "não registrado nesta execução do Core"}})
        return
    h._json(200, {"ok": True, "core_epoch": svc.epoch, **rec.public()})


Route = tuple[Callable[..., None], str | None, bool]
def _action_check(action_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """Atalhos do layout: só ações do catálogo autorizado, com parâmetros válidos."""
    if action_id not in actions.ACTIONS:
        raise KeyError(action_id)
    actions.ACTIONS[action_id].params(params)   # valida; levanta InvalidParams
    return params


ROUTES: dict[tuple[str, str], Route] = {
    ("GET", "/api/v1/health"): (r_health, None, False),
    ("POST", "/api/v1/devices/pair"): (r_pair, None, False),
    ("POST", "/api/v1/devices/revoke"): (r_revoke_self, None, True),
    ("GET", "/api/v1/capabilities"): (r_capabilities, None, True),
    ("GET", "/api/v1/state"): (r_state, None, True),
    ("GET", "/api/v1/events"): (r_events, None, True),
    ("POST", "/api/v1/assistant/message"): (r_message, "assistant", True),
    ("POST", "/api/v1/assistant/cancel"): (r_cancel, "assistant", True),
    ("GET", "/api/v1/assistant/status"): (r_assistant_status, "assistant", True),
    ("POST", "/api/v1/assistant/speech"): (r_speech, "assistant", True),
    ("GET", "/api/v1/telemetry/system"): (r_telemetry, "telemetry", True),
    ("POST", "/api/v1/actions/execute"): (r_action_execute, "actions", True),
    ("GET", "/api/v1/actions/status"): (r_action_status, "actions", True),
}


# --- Serviço --------------------------------------------------------------------------------

class LinkService:
    """Dono de tudo do Link. `core` é o adaptador de main.py (ver _CoreAdapter)."""

    def __init__(self, core: Any, mode: str | None = None, data_dir: Path | None = None,
                 usb_port: int | None = None, lan_port: int | None = None,
                 lan_host: str = "0.0.0.0", adb: bool | None = None,
                 notify_desktop: Callable[[dict[str, Any]], None] | None = None) -> None:
        env = os.environ
        self.core = core
        self.mode = (mode or env.get("JARVIS_LINK", "off")).strip().lower()
        if self.mode not in ("off", "usb", "lan"):
            raise ValueError("JARVIS_LINK deve ser off, usb ou lan")
        self.usb_port = usb_port if usb_port is not None else int(env.get("JARVIS_LINK_USB_PORT", "8775"))
        self.lan_port = lan_port if lan_port is not None else int(env.get("JARVIS_LINK_LAN_PORT", "8776"))
        self.lan_host = lan_host
        self.data_dir = data_dir or Path(env.get("JARVIS_LINK_DATA", str(ROOT / "link_data")))
        self.use_adb = (env.get("JARVIS_LINK_ADB", "auto") != "off") if adb is None else adb
        self.notify_desktop = notify_desktop or (lambda ev: None)
        self.epoch = secrets.token_hex(4)
        self.stopping = threading.Event()
        self.action_lock = threading.Lock()
        self.servers: dict[str, dict[str, Any]] = {}
        self.adb_watcher: Any = None
        self.fingerprint = ""
        self._buckets: dict[str, TokenBucket] = {}
        self._buckets_lock = threading.Lock()
        self._tele: dict[str, Any] = {"t": 0.0, "data": None}
        self._tele_lock = threading.Lock()
        self._gpu = GpuSampler()  # nvidia-smi sob demanda; None sem NVIDIA
        self._sys = SystemSampler()  # detalhes do System Monitor (fase 5)
        self.hub = EventHub(self.epoch)
        self.registry = RequestRegistry()
        self.assistant = AssistantManager(self)
        self.weather = WeatherService(path=self.data_dir / "weather.json",
                                      on_change=lambda p: self.publish_all("weather.changed", {"place": p["place"]}))
        use_shared(self.weather)  # as ferramentas do assistente usam a mesma cidade e o mesmo cache
        self.modes = ModeManager(core, data_dir=self.data_dir, on_change=self._mode_changed, log=self.log)
        self.game = GameManager(self.modes, publish=self.publish_all, data_dir=self.data_dir, log=self.log)
        self.dev = DevCenter(self.data_dir, publish=self.publish_all, log=self.log)
        use_source(lambda: self.telemetry(detail=True), self.game.status)
        self.power = PowerOff(publish=lambda ev: self.publish_all("power.off", ev))
        self.media = MediaSessions()  # ponte GSMTC: só sobe quando alguém pede
        self.layouts = LayoutStore(self.data_dir, action_check=_action_check,
                                   on_change=lambda l: self.publish_all("layout.changed", {"revision": l["revision"]}))

    def publish_all(self, type_: str, payload: dict[str, Any]) -> None:
        """Evento para todos os aparelhos pareados (ex.: game.started)."""
        if self.enabled and hasattr(self, "store"):
            for d in self.store.list():
                self.hub.publish(d["id"], type_, payload)
        self.notify_desktop({"type": type_.replace(".", "_"), **payload})

    def _mode_changed(self, ev: dict[str, Any]) -> None:
        self.media.pause(ev["mode"] == "gaming")
        payload = {"mode": ev["mode"], "previous": ev["previous"], "by": ev["by"],
                   "effects": ev["effects"], "state": ev["state"]}
        if self.enabled and hasattr(self, "store"):
            for d in self.store.list():
                self.hub.publish(d["id"], "mode.changed", payload)
        self.notify_desktop({"type": "mode_changed", **payload})

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    def log(self, msg: str) -> None:
        print(f"[LINK] {msg}", flush=True)

    # -- ciclo de vida
    def start(self) -> None:
        if not self.enabled:
            return
        restrict_dir(self.data_dir)
        cert, key, self.fingerprint = ensure_certificate(self.data_dir)
        self.store = DeviceStore(self.data_dir / "devices.json")
        self.pairing = Pairing(self.store)
        self.audit = AuditLog(self.data_dir / "audit.log")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(cert), str(key))
        listeners = [("usb", "127.0.0.1", self.usb_port)]
        if self.mode == "lan":
            listeners.append(("lan", self.lan_host, self.lan_port))
        for transport, host, port in listeners:
            entry: dict[str, Any] = {"host": host, "port": port, "listening": False, "error": None}
            try:
                srv = _LinkHTTPServer((host, port), self, transport, ctx)
            except OSError as e:
                entry["error"] = f"porta {port} indisponível ({e.strerror or e})"
                self.log(f"{transport}: {entry['error']}")
            else:
                entry.update(server=srv, listening=True, port=srv.server_address[1])
                threading.Thread(target=srv.serve_forever, daemon=True, name=f"Link-{transport}").start()
                self.log(f"{transport}: https://{host}:{entry['port']} (pin {self.fingerprint[:16]}…)")
            self.servers[transport] = entry
        if self.use_adb and self.servers.get("usb", {}).get("listening"):
            from .usb import AdbWatcher
            self.adb_watcher = AdbWatcher(pc_port=self.servers["usb"]["port"],
                                          phone_port=int(os.environ.get("JARVIS_LINK_PHONE_PORT", self.usb_port)),
                                          serial=os.environ.get("JARVIS_LINK_SERIAL") or None, log=self.log)
            self.adb_watcher.start()
        self.audit.write("core_started", epoch=self.epoch, mode=self.mode)
        self.modes.resume()
        self.game.start()
        self.dev.ensure_hook_key()

    def stop(self) -> None:
        self.stopping.set()
        self.game.stop()
        self.media.stop()
        self.hub.close_all()
        if self.adb_watcher:
            self.adb_watcher.stop()
        for entry in self.servers.values():
            srv = entry.get("server")
            if srv:
                srv.shutdown()
                srv.server_close()

    # -- limites
    def _bucket(self, key: str, rate: float, burst: float) -> TokenBucket:
        with self._buckets_lock:
            b = self._buckets.get(key)
            if b is None:
                if len(self._buckets) > 2048:
                    self._buckets.clear()
                b = self._buckets[key] = TokenBucket(rate, burst)
            return b

    def device_bucket(self, device_id: str) -> TokenBucket:
        return self._bucket("dev:" + device_id, rate=10, burst=40)

    def fail_bucket(self, ip: str) -> TokenBucket:
        return self._bucket("fail:" + ip, rate=0.2, burst=10)

    # -- dispositivos (também usados pelo HUD desktop)
    def revoke(self, device_id: str, by: str = "desktop") -> bool:
        ok = self.store.revoke(device_id)
        if ok:
            self.assistant.forget(device_id)
            self.registry.drop_device(device_id)
            self.hub.close_device(device_id)
            self.audit.write("revoked", device=device_id, by=by)
            self.log(f"dispositivo revogado: {device_id}")
        return ok

    def start_pairing(self, scopes: list[str] | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise ApiError(409, "link_off", "JARVIS Link desligado (JARVIS_LINK=usb ou lan)")
        info = self.pairing.start(scopes)
        hosts = lan_addresses() if "lan" in self.servers and self.servers["lan"]["listening"] else []
        params = {"v": "1", "fp": self.fingerprint, "code": info["code"],
                  "usb": str(self.servers.get("usb", {}).get("port", self.usb_port))}
        if hosts:
            params.update(lan=str(self.servers["lan"]["port"]), hosts=",".join(hosts))
        uri = "jarvis-link://pair?" + urlencode(params)
        self.audit.write("pairing_opened", scopes=info["scopes"])
        return {**info, "fingerprint": self.fingerprint, "hosts": hosts,
                "uri": uri, "qr_svg": qr_svg(uri)}

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"enabled": self.enabled, "mode": self.mode, "api": API_VERSION}
        if not self.enabled:
            return out
        out.update(
            fingerprint=self.fingerprint, core_epoch=self.epoch,
            listeners={t: {k: v for k, v in e.items() if k != "server"} for t, e in self.servers.items()},
            devices=self.store.list(), pairing=self.pairing.active(),
            adb=self.adb_watcher.status() if self.adb_watcher else {"enabled": False},
        )
        return out

    # -- conteúdo
    def capabilities(self, dev: Device) -> dict[str, Any]:
        tts = self.core.tts_status() or {}
        return {
            "ok": True, "api": API_VERSION, "core_epoch": self.epoch, "scopes": dev.scopes,
            "features": {
                "assistant_text": True,
                "assistant_audio_upload": False,  # STT no Core ainda não existe
                "speech": bool(tts) and not tts.get("error"),
                "telemetry_system": True, "telemetry_gpu": True,
                "modes": True, "weather": self.weather.config() is not None,
                "agenda": True, "notes_sync": True, "telemetry_game": True, "development": True, "media_sessions": self.media.available, "layouts": True, "dashboard_sync": False, "sync": False,
            },
            "actions": actions.catalog() if "actions" in dev.scopes else [],
            "limits": {"message_chars": MAX_MESSAGE_CHARS, "speech_chars": MAX_SPEECH_CHARS, "body_bytes": MAX_BODY},
        }

    def snapshot(self, dev: Device, transport: str) -> dict[str, Any]:
        ok, detail = self.core.llm_health()
        cur = self.assistant.busy(dev.id)
        tts = self.core.tts_status() or {}
        return {
            "ok": True, "api": API_VERSION, "core_epoch": self.epoch, "time": round(time.time(), 3),
            "last_event_id": self.hub.last_id(dev.id),
            "device": dev.public(), "transport": transport,
            "assistant": {"busy": cur is not None, "request_id": cur.request_id if cur else None},
            "llm": {"ok": ok, "model": self.core.model, "detail": detail},
            "tts": {k: tts.get(k) for k in ("loaded", "device", "device_requested", "error") if k in tts},
            "mode": self.modes.mode,
            # Caminho reserva: o aparelho já pareado aprende os endereços do Wi-Fi pelo cabo.
            "lan": self.lan_info(),
        }

    def lan_info(self) -> dict[str, Any] | None:
        e = self.servers.get("lan") or {}
        return {"port": e["port"], "hosts": lan_addresses()} if e.get("listening") else None

    def telemetry(self, processes: bool = False, detail: bool = False) -> dict[str, Any]:
        with self._tele_lock:  # um coletor para todos os consumidores, no máximo 1x/s
            if self._tele["data"] is None or time.monotonic() - self._tele["t"] >= 1.0:
                self._tele.update(t=time.monotonic(), data=self.core.stats())
            raw = self._tele["data"]
        sysinfo = raw.get("system") or {}
        temps = raw.get("temps") or {}
        out: dict[str, Any] = {
            "ok": True, "timestamp": round(raw.get("ts", time.time()), 3), "provider": "psutil",
            "cpu": {"usage_percent": sysinfo.get("cpu_percent"), "cores": sysinfo.get("cpu_count"),
                    "temperature_c": None},
            "ram": {"used_gb": sysinfo.get("ram_used_gb"), "total_gb": sysinfo.get("ram_total_gb"),
                    "percent": sysinfo.get("ram_percent")},
            "disk": {"used_gb": sysinfo.get("disk_used_gb"), "total_gb": sysinfo.get("disk_total_gb"),
                     "percent": sysinfo.get("disk_percent")},
            "net": {"rx_kbps": raw.get("net", {}).get("rx_kbps"), "tx_kbps": raw.get("net", {}).get("tx_kbps")},
            "temperatures": temps or None,
            "gpu": None,
            "uptime": sysinfo.get("uptime"),
            "unavailable": ["cpu.temperature_c"] + ([] if temps else ["temperatures"]),
        }
        gpus = self._gpu.sample()
        if gpus:
            out["gpu"] = gpus[0]
            if len(gpus) > 1:
                out["gpus"] = gpus
            out["provider"] = "psutil+nvidia-smi"
            out["unavailable"] += [f"gpu.{k}" for k, v in gpus[0].items() if v is None]
        else:
            out["unavailable"].append("gpu")
        if processes and not detail:
            out["processes"] = raw.get("processes")
        if detail:
            self._detail(out, processes)
        return out

    def _detail(self, out: dict[str, Any], processes: bool) -> None:
        """System Monitor: acrescenta ao resumo os campos detalhados (mesmo cache central)."""
        try:
            d = self._sys.sample(processes=processes)
        except Exception as e:  # noqa: BLE001
            out["detail_error"] = f"{type(e).__name__}"
            return
        out["cpu"].update(d["cpu"])
        if d["cpu"].get("temperature_c") is not None and "cpu.temperature_c" in out["unavailable"]:
            out["unavailable"].remove("cpu.temperature_c")
        out["ram"].update(d["ram"])
        out["disks"] = d["disks"]
        out["disk_io"] = d["disk_io"]
        if processes:
            out["processes"] = d.get("processes")
        for k in ("clock_mhz", "power_w"):
            if d["cpu"].get(k) is None:
                out["unavailable"].append("cpu." + k)
        if d.get("sensors_provider"):
            out["provider"] += "+" + d["sensors_provider"]
        ok, detail = self.core.llm_health()
        models = None
        getter = getattr(self.core, "llm_models", None)
        if getter:
            try:
                models = getter()
            except Exception:  # noqa: BLE001
                models = None
        own = next((m for m in models or [] if m.get("name") == self.core.model), None)
        tts = self.core.tts_status() or {}
        out["ai"] = {
            "mode": self.modes.mode,
            "ollama_ok": ok, "ollama_detail": detail,
            "model": self.core.model,
            "model_loaded": (own is not None) if models is not None else None,
            "model_vram_mb": own.get("size_vram_mb") if own else None,
            "other_models_loaded": [m.get("name") for m in models or [] if m.get("name") != self.core.model] if models is not None else None,
            "tts": {k: tts.get(k) for k in ("loaded", "device", "device_requested", "error", "model") if k in tts},
            "stt": {"core": None, "note": "o Core não tem STT; o celular usa o reconhecedor do Android"},
        }


from .features import ROUTES as _FEATURE_ROUTES  # noqa: E402

ROUTES.update(_FEATURE_ROUTES)
