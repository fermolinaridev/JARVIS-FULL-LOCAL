"""O que um dispositivo remoto pode fazer no PC.

Duas portas de entrada, ambas fechadas por padrão:

1. Ações diretas (POST /api/v1/actions/execute): só IDs desta allowlist, com
   parâmetros validados aqui. Nenhum texto livre vira comando.
2. Turnos do assistente vindos do celular: o LLM continua escolhendo as
   ferramentas, mas `remote_tool_policy` recusa no backend tudo que não está em
   REMOTE_TOOLS (shell, arquivos, teclado, clipboard, captura de tela, URLs
   livres, apagar notas...). Isso vale mesmo que o texto falado ou um conteúdo
   externo tente convencer o modelo (prompt injection).
"""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable

import tools

# Apps que um dispositivo pode abrir, pelo nome falado. Nada de shells/terminais:
# uma janela de terminal aberta é meio caminho para digitação simulada.
SAFE_APPS = {
    "bloco de notas", "notepad", "calculadora", "calc", "explorador", "explorer",
    "navegador", "edge", "chrome", "firefox", "spotify", "paint",
    "whatsapp",  # só abre a janela no PC; mensagens nunca passam por aqui
}

# Ferramentas que um turno remoto pode usar. Só leitura, mídia, volume e dados
# do próprio usuário (notas, agenda, fatos). Apagar fica para o PC.
REMOTE_TOOLS = {
    "get_system_status", "list_processes", "get_current_time", "hardware_status", "get_weather", "set_weather_city",
    "remember", "recall", "list_facts",
    "add_note", "list_notes", "search_notes", "add_event", "list_events",
    "youtube", "spotify", "open_app",
    "volume_up", "volume_down", "volume_mute", "volume_set",
    "media_play_pause", "media_next", "media_prev", "media_stop",
}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return " ".join(text.lower().split())


_SAFE_APPS_FOLDED = {_fold(a) for a in SAFE_APPS}


def remote_tool_policy(name: str, args: dict[str, Any]) -> str | None:
    if name not in REMOTE_TOOLS:
        return f"a ferramenta '{name}' só pode ser usada no próprio computador"
    if name == "open_app" and _fold(args.get("name", "")) not in _SAFE_APPS_FOLDED:
        return "este aplicativo não está liberado para dispositivos remotos"
    return None


# --- Ações diretas -------------------------------------------------------------

class InvalidParams(ValueError):
    pass


def _int_param(params: dict[str, Any], key: str, lo: int, hi: int, default: int | None = None) -> int:
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise InvalidParams(f"'{key}' deve ser inteiro entre {lo} e {hi}")
    return value


def _app_param(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or _fold(name) not in _SAFE_APPS_FOLDED:
        raise InvalidParams("'name' precisa ser um app liberado: " + ", ".join(sorted(SAFE_APPS)))
    return {"name": name}


@dataclass(frozen=True)
class Action:
    id: str
    tool: str
    description: str
    params: Callable[[dict[str, Any]], dict[str, Any]]
    schema: dict[str, Any]
    critical: bool = False  # reservado: exigirá /actions/confirm (fase 5: energia)


def _none(params: dict[str, Any]) -> dict[str, Any]:
    if params:
        raise InvalidParams("esta ação não aceita parâmetros")
    return {}


def _shot_path(params: dict[str, Any]) -> dict[str, Any]:
    """Captura só por ação explícita do usuário; o cliente não escolhe o caminho."""
    _none(params)
    import time
    from pathlib import Path
    folder = Path.home() / "Pictures" / "JARVIS"
    folder.mkdir(parents=True, exist_ok=True)
    return {"path": str(folder / time.strftime("captura_%Y%m%d_%H%M%S.png"))}


ACTIONS: dict[str, Action] = {a.id: a for a in (
    Action("media.play_pause", "media_play_pause", "Tocar/pausar", _none, {}),
    Action("media.next", "media_next", "Próxima faixa", _none, {}),
    Action("media.previous", "media_prev", "Faixa anterior", _none, {}),
    Action("media.stop", "media_stop", "Parar mídia", _none, {}),
    Action("volume.up", "volume_up", "Aumentar volume",
           lambda p: {"steps": _int_param(p, "steps", 1, 20, 4)}, {"steps": "int 1-20 (4)"}),
    Action("volume.down", "volume_down", "Diminuir volume",
           lambda p: {"steps": _int_param(p, "steps", 1, 20, 4)}, {"steps": "int 1-20 (4)"}),
    Action("volume.mute", "volume_mute", "Silenciar/desfazer", _none, {}),
    Action("volume.set", "volume_set", "Definir volume",
           lambda p: {"percent": _int_param(p, "percent", 0, 100)}, {"percent": "int 0-100"}),
    Action("screen.capture", "screenshot", "Capturar a tela do PC (Imagens/JARVIS)", _shot_path, {}),
    Action("app.open", "open_app", "Abrir aplicativo liberado", _app_param,
           {"name": "um de: " + ", ".join(sorted(SAFE_APPS))}),
)}


def catalog() -> list[dict[str, Any]]:
    return [{"id": a.id, "description": a.description, "params": a.schema, "critical": a.critical}
            for a in ACTIONS.values()]


def execute(action_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """Valida e executa. Levanta KeyError (ação desconhecida) ou InvalidParams."""
    action = ACTIONS[action_id]
    args = action.params(params or {})
    raw = tools.call_tool(action.tool, args)
    try:
        result = json.loads(raw)
    except ValueError:
        result = {"raw": raw}
    ok = isinstance(result, dict) and result.get("ok", True) is not False and "error" not in result
    return {"ok": ok, "result": result}
