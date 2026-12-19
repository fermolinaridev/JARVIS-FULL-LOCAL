"""Rotas do Command Center (fase 4): modos, clima, agenda e sincronização de notas.

Registradas em server.ROUTES no fim de server.py. Mesmas regras das outras rotas:
token por dispositivo, escopo exigido, corpo limitado, idempotência onde há escrita.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from . import actions
from .modes import MODES

if TYPE_CHECKING:  # pragma: no cover
    from .server import LinkHandler, LinkService
    from .store import Device

MAX_SYNC_NOTES = 50
MAX_NOTE_CHARS = 2000
_ORIGIN_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")


def r_modes(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    h._json(200, {"ok": True, **svc.modes.state()})


def r_modes_set(h: "LinkHandler", svc: "LinkService", dev: "Device", body: dict[str, Any], q: Any) -> None:
    from .server import ApiError, _require_request_id
    rid = _require_request_id(body)
    mode = body.get("mode")
    if mode not in MODES:
        raise ApiError(400, "bad_field", "modo desconhecido; use " + ", ".join(MODES))
    rec, new = svc.registry.begin(dev.id, rid, "mode:set", mode)
    if not new:
        h._json(200, {"ok": True, "duplicate": True, **rec.public()})
        return
    svc.registry.update(rec, "running")
    out = svc.modes.set(mode, by=f"device:{dev.id}")
    svc.registry.update(rec, "completed", {"mode": out["mode"], "previous": out["previous"]})
    svc.audit.write("mode", device=dev.id, mode=mode, previous=out["previous"])
    h._json(200, {"ok": True, "duplicate": False, **out})


def r_weather(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    h._json(200, svc.weather.get())


def r_weather_city(h: "LinkHandler", svc: "LinkService", dev: "Device", body: dict[str, Any], q: Any) -> None:
    """Troca a cidade padrão do clima. Repetir o mesmo pedido não muda nada: dispensa request_id."""
    from .server import ApiError
    from .weather import MAX_CITY, CityNotFound
    city = body.get("city")
    if not isinstance(city, str) or not 2 <= len(city.strip()) <= MAX_CITY:
        raise ApiError(400, "bad_field", "'city' precisa ser o nome de uma cidade")
    try:
        place = svc.weather.set_city(city)
    except CityNotFound:
        raise ApiError(404, "city_not_found", f"não encontrei a cidade '{city.strip()}'") from None
    except Exception:  # noqa: BLE001
        raise ApiError(502, "weather_unavailable", "não consegui consultar o serviço de clima") from None
    h._json(200, {"ok": True, **place, "weather": svc.weather.get()})


def _store(svc: "LinkService") -> Any:
    from .server import ApiError
    getter = getattr(svc.core, "notes_store", None)
    store = getter() if getter else None
    if store is None:
        raise ApiError(503, "notes_unavailable", "notas do Core indisponíveis")
    return store


def r_agenda(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    store = _store(svc)
    events = store.list_events(upcoming_only=True)[:20]
    notes = store.list_notes(limit=20)
    h._json(200, {
        "ok": True, "now": datetime.now().isoformat(timespec="seconds"),
        "events": [{k: e.get(k) for k in ("id", "title", "when", "description")} for e in events],
        "notes": [{k: n.get(k) for k in ("id", "text", "created_at", "origin")} for n in reversed(notes)],
    })


def r_notes_sync(h: "LinkHandler", svc: "LinkService", dev: "Device", body: dict[str, Any], q: Any) -> None:
    """O celular manda as notas feitas offline. Cada uma tem um id estável
    (origin_id): reenviar não duplica. Responde quais ids o Core já tem."""
    from .server import ApiError
    items = body.get("notes")
    if not isinstance(items, list) or len(items) > MAX_SYNC_NOTES:
        raise ApiError(400, "bad_field", f"'notes' precisa ser lista de até {MAX_SYNC_NOTES}")
    store = _store(svc)
    accepted, created = [], 0
    for it in items:
        if not isinstance(it, dict):
            raise ApiError(400, "bad_field", "nota inválida")
        oid, text, ts = it.get("id"), it.get("text"), it.get("ts")
        if not isinstance(oid, str) or not _ORIGIN_ID.fullmatch(oid):
            raise ApiError(400, "bad_field", "id de nota inválido")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_NOTE_CHARS:
            raise ApiError(400, "bad_field", "texto de nota inválido")
        when = datetime.fromtimestamp(ts / 1000).isoformat(timespec="seconds") \
            if isinstance(ts, (int, float)) and 0 < ts < 4e12 else datetime.now().isoformat(timespec="seconds")
        _, new = store.import_note(text.strip(), oid, when, origin=dev.name)
        created += int(new)
        accepted.append(oid)
    if created:
        svc.audit.write("notes_sync", device=dev.id, created=created)
        svc.notify_desktop({"type": "notes_changed", "source": "link"})
    h._json(200, {"ok": True, "accepted": accepted, "created": created, "time": round(time.time(), 3)})


ROUTES = {
    ("GET", "/api/v1/modes"): (r_modes, None, True),
    ("POST", "/api/v1/modes/set"): (r_modes_set, "actions", True),
    ("GET", "/api/v1/weather"): (r_weather, None, True),
    ("POST", "/api/v1/weather/city"): (r_weather_city, "assistant", True),
    ("GET", "/api/v1/agenda"): (r_agenda, "assistant", True),
    ("POST", "/api/v1/notes/sync"): (r_notes_sync, "assistant", True),
}


# --- Game Mode (fase 6) ------------------------------------------------------------------

def r_game_telemetry(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    from .game import game_telemetry
    base = svc.telemetry(detail=True)  # inclui a temperatura da CPU (LHM)
    h._json(200, game_telemetry(svc.game, base.get("gpu"), base))


def r_game_status(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    h._json(200, {"ok": True, **svc.game.status(), "library": svc.game.library.listing()})


def r_game_control(h: "LinkHandler", svc: "LinkService", dev: "Device", body: dict[str, Any], q: Any) -> None:
    """{"op": "start"|"stop"|"add"|"remove"|"detect", "exe"?, "name"?, "enabled"?}"""
    from .server import ApiError
    op = body.get("op")
    exe = body.get("exe")
    if exe is not None and not isinstance(exe, str):
        raise ApiError(400, "bad_field", "'exe' precisa ser texto")
    try:
        if op == "start":
            svc.game.manual_start(exe or None)
        elif op == "stop":
            svc.game.manual_stop()
        elif op == "add":
            svc.game.library.add(exe or "", str(body.get("name") or ""))
        elif op == "remove":
            svc.game.library.remove(exe or "")
        elif op == "detect":
            svc.game.detect = bool(body.get("enabled"))
        else:
            raise ApiError(400, "bad_field", "op deve ser start, stop, add, remove ou detect")
    except ValueError as e:
        raise ApiError(400, "bad_params", str(e)) from None
    svc.audit.write("game", device=dev.id, op=op, exe=exe)
    h._json(200, {"ok": True, **svc.game.status()})


ROUTES.update({
    ("GET", "/api/v1/telemetry/game"): (r_game_telemetry, "telemetry", True),
    ("GET", "/api/v1/game/status"): (r_game_status, "telemetry", True),
    ("POST", "/api/v1/game/control"): (r_game_control, "actions", True),
})


# --- Development Center (fase 7) -------------------------------------------------------------

MAX_HOOK_FIELDS = ("tool", "session_id", "event", "notification_type", "project", "model", "title", "source")


def r_dev(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    h._json(200, svc.dev.snapshot())


def r_dev_hook(h: "LinkHandler", svc: "LinkService", dev: Any, body: dict[str, Any], q: Any) -> None:
    """Chamado por scripts/jarvis_dev_hook.py no próprio PC (hooks do Claude Code / notify do Codex).
    Sem token de aparelho: usa a chave local link_data/dev_hook.key e só no listener 127.0.0.1."""
    from .server import ApiError
    if not svc._bucket("dev-hook", rate=20, burst=60).take():
        raise ApiError(429, "rate_limited", "eventos demais")
    if h.server.transport != "usb" or not svc.dev.hook_ok(h.headers.get("X-JARVIS-Hook")):
        raise ApiError(401, "unauthorized", "chave do hook inválida")
    clean = {k: body.get(k) for k in MAX_HOOK_FIELDS if isinstance(body.get(k), str)}
    if isinstance(body.get("usage"), dict):
        clean["usage"] = body["usage"]
    try:
        svc.dev.hook(clean)
    except ValueError as e:
        raise ApiError(400, "bad_params", str(e)) from None
    h._json(200, {"ok": True})


ROUTES.update({
    ("GET", "/api/v1/dev"): (r_dev, "telemetry", True),
    ("POST", "/api/v1/dev/hook"): (r_dev_hook, None, False),
})


# --- Media Center (fase 8) -----------------------------------------------------------------

def r_media(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    from .audio import output
    h._json(200, {**svc.media.state(), "output": output()})


def r_media_control(h: "LinkHandler", svc: "LinkService", dev: "Device", body: dict[str, Any], q: Any) -> None:
    from .server import ApiError
    cmd = body.get("cmd")
    if not isinstance(cmd, str):
        raise ApiError(400, "bad_field", "'cmd' precisa ser texto")
    keys = {"toggle": "media.play_pause", "next": "media.next", "prev": "media.previous"}
    try:
        if svc.media.paused and cmd in keys:  # modo jogo: sem a ponte, vai pela tecla de mídia
            out = actions.execute(keys[cmd], {})
        else:
            out = svc.media.control(cmd)
    except ValueError as e:
        raise ApiError(400, "bad_params", str(e)) from None
    h._json(200, {"ok": bool(out.get("ok")), "error": out.get("error")})


ROUTES.update({
    ("GET", "/api/v1/media"): (r_media, "telemetry", True),
    ("GET", "/api/v1/media/cover"): (lambda h, svc, dev, body, q: h._json(200, svc.media.cover()), "telemetry", True),
    ("POST", "/api/v1/media/control"): (r_media_control, "actions", True),
})


# --- Energia / Wake-on-LAN (fase 9) ---------------------------------------------------------

def r_power_info(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    from .power import power_info
    h._json(200, power_info())


def r_power_off(h: "LinkHandler", svc: "LinkService", dev: "Device", body: dict[str, Any], q: Any) -> None:
    """Desligar o PC: `ask` devolve um código, `confirm` com esse código inicia a contagem, `cancel` desfaz."""
    from .server import ApiError
    op = body.get("op")
    if op == "ask":
        out: dict[str, Any] | None = svc.power.ask(dev.id)
    elif op == "confirm":
        code = body.get("confirm")
        out = svc.power.confirm(dev.id, code) if isinstance(code, str) else None
        if out is None:
            raise ApiError(409, "confirm_invalid", "confirmação vencida ou já usada: peça de novo")
    elif op == "cancel":
        out = {"state": "cancelled", "had": svc.power.cancel()}
    else:
        raise ApiError(400, "bad_field", "'op' precisa ser ask, confirm ou cancel")
    svc.audit.write("power_off", device=dev.id, op=op, transport=h.server.transport)
    h._json(200, {"ok": True, **out})


ROUTES.update({
    ("POST", "/api/v1/power/off"): (r_power_off, "actions", True),
    ("GET", "/api/v1/power/info"): (r_power_info, "telemetry", True),
})


# --- Widgets e layout (fase 10) --------------------------------------------------------------

def r_layout(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    h._json(200, svc.layouts.get())


def r_widgets(h: "LinkHandler", svc: "LinkService", dev: "Device", body: Any, q: Any) -> None:
    from .layouts import registry
    h._json(200, registry())


ROUTES.update({
    # o aparelho só lê; quem edita é o editor local do PC (main.py, /api/layout)
    ("GET", "/api/v1/layout"): (r_layout, "assistant", True),
    ("GET", "/api/v1/widgets"): (r_widgets, "assistant", True),
})
