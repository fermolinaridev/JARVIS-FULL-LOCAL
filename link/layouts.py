"""Widgets, templates e layout das páginas personalizadas (fase 10).

- WIDGETS é o registro central: o que cada widget mostra, de onde vêm os dados,
  se precisa do PC, frequência, cache e configurações aceitas. O app Android
  tem o renderizador de cada tipo; o editor do PC usa este registro.
- O layout é validado aqui (tipos conhecidos, limites, cores, ações liberadas).
  Atalhos só usam IDs do catálogo de ações autorizadas: nunca shell.
- O último layout válido fica em link_data/layout.json; o celular guarda uma
  cópia e continua funcionando sem o PC.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

VERSION = 1
GRID_COLS = 4
MAX_PAGES = 6
MAX_WIDGETS = 16
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_PAGE_ID = re.compile(r"^[a-z0-9-]{1,24}$")
_HM = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")

# fonte "local" = só o aparelho; "watch:<x>" = assinatura do app enquanto a página está visível
WIDGETS: dict[str, dict[str, Any]] = {
    "clock": {"name": "Relógio", "category": "tempo", "sizes": [[2, 1], [4, 1], [4, 2]], "source": "local",
              "needs_pc": False, "refresh_ms": 1000, "cache": "nenhum", "config": {"seconds": "bool"}},
    "weather": {"name": "Clima", "category": "tempo", "sizes": [[2, 1], [4, 1]], "source": "core:/weather",
                "needs_pc": False, "refresh_ms": 1200000, "cache": "última leitura no aparelho", "config": {}},
    "battery": {"name": "Bateria do aparelho", "category": "aparelho", "sizes": [[2, 1]], "source": "local",
                "needs_pc": False, "refresh_ms": 0, "cache": "nenhum", "config": {}},
    "timers": {"name": "Timers e alarmes", "category": "tempo", "sizes": [[2, 1], [4, 1]], "source": "local",
               "needs_pc": False, "refresh_ms": 1000, "cache": "nenhum", "config": {}},
    "cpu": {"name": "CPU", "category": "hardware", "sizes": [[2, 1], [4, 1]], "source": "watch:monitor",
            "needs_pc": True, "refresh_ms": 2000, "cache": "nenhum", "config": {}},
    "gpu": {"name": "GPU", "category": "hardware", "sizes": [[2, 1], [4, 1]], "source": "watch:monitor",
            "needs_pc": True, "refresh_ms": 2000, "cache": "nenhum", "config": {}},
    "vram": {"name": "VRAM", "category": "hardware", "sizes": [[2, 1]], "source": "watch:monitor",
             "needs_pc": True, "refresh_ms": 2000, "cache": "nenhum", "config": {}},
    "ram": {"name": "RAM", "category": "hardware", "sizes": [[2, 1]], "source": "watch:monitor",
            "needs_pc": True, "refresh_ms": 2000, "cache": "nenhum", "config": {}},
    "temps": {"name": "Temperaturas", "category": "hardware", "sizes": [[2, 1], [4, 1]], "source": "watch:monitor",
              "needs_pc": True, "refresh_ms": 2000, "cache": "nenhum", "config": {}},
    "fps": {"name": "FPS", "category": "jogo", "sizes": [[2, 1], [2, 2], [4, 1]], "source": "watch:game",
            "needs_pc": True, "refresh_ms": 1000, "cache": "nenhum", "config": {}},
    "frametime": {"name": "Frametime", "category": "jogo", "sizes": [[4, 1], [4, 2]], "source": "watch:game",
                  "needs_pc": True, "refresh_ms": 1000, "cache": "buffer limitado no PC", "config": {}},
    "claude": {"name": "Sessões Claude Code", "category": "desenvolvimento", "sizes": [[4, 1], [4, 2]],
               "source": "watch:dev", "needs_pc": True, "refresh_ms": 5000, "cache": "nenhum", "config": {}},
    "codex": {"name": "Sessões Codex", "category": "desenvolvimento", "sizes": [[4, 1], [4, 2]],
              "source": "watch:dev", "needs_pc": True, "refresh_ms": 5000, "cache": "nenhum", "config": {}},
    "media": {"name": "Mídia do PC", "category": "mídia", "sizes": [[4, 1]], "source": "watch:media",
              "needs_pc": True, "refresh_ms": 2000, "cache": "nenhum", "config": {}},
    "wol": {"name": "Ligar o PC (Wake-on-LAN)", "category": "energia", "sizes": [[2, 1]], "source": "local",
            "needs_pc": False, "refresh_ms": 0, "cache": "MAC guardado no aparelho", "config": {}},
    "mode": {"name": "Modo operacional", "category": "sistema", "sizes": [[2, 1], [4, 1]], "source": "core:/state",
             "needs_pc": True, "refresh_ms": 0, "cache": "nenhum", "config": {}},
    "action": {"name": "Atalho (ação autorizada)", "category": "atalhos", "sizes": [[1, 1], [2, 1]],
               "source": "core:/actions", "needs_pc": True, "refresh_ms": 0, "cache": "nenhum",
               "config": {"action": "id do catálogo", "label": "texto (até 14)", "params": "objeto"}},
}

TEMPLATES: dict[str, dict[str, Any]] = {
    "essencial": {"name": "Essencial", "accent": "#29e0e0", "widgets": [
        {"type": "clock", "w": 4, "h": 2}, {"type": "weather", "w": 2, "h": 1}, {"type": "battery", "w": 2, "h": 1},
        {"type": "timers", "w": 4, "h": 1}, {"type": "media", "w": 4, "h": 1}, {"type": "wol", "w": 2, "h": 1},
        {"type": "mode", "w": 2, "h": 1}]},
    "gamer": {"name": "Gamer", "accent": "#ff4d5e", "widgets": [
        {"type": "fps", "w": 2, "h": 2}, {"type": "temps", "w": 2, "h": 1}, {"type": "vram", "w": 2, "h": 1},
        {"type": "frametime", "w": 4, "h": 1}, {"type": "cpu", "w": 2, "h": 1}, {"type": "gpu", "w": 2, "h": 1},
        {"type": "media", "w": 4, "h": 1}]},
    "dev": {"name": "Desenvolvimento", "accent": "#4dff9a", "widgets": [
        {"type": "claude", "w": 4, "h": 2}, {"type": "codex", "w": 4, "h": 1}, {"type": "cpu", "w": 2, "h": 1},
        {"type": "ram", "w": 2, "h": 1}, {"type": "media", "w": 4, "h": 1}]},
    "hardware": {"name": "Hardware", "accent": "#4da6ff", "widgets": [
        {"type": "cpu", "w": 4, "h": 1}, {"type": "gpu", "w": 4, "h": 1}, {"type": "ram", "w": 2, "h": 1},
        {"type": "vram", "w": 2, "h": 1}, {"type": "temps", "w": 4, "h": 1}]},
}


class LayoutError(ValueError):
    pass


def _page_from_template(key: str, page_id: str | None = None) -> dict[str, Any]:
    t = TEMPLATES[key]
    return {"id": page_id or key, "name": t["name"], "accent": t["accent"],
            "widgets": copy.deepcopy(t["widgets"])}


def default_layout() -> dict[str, Any]:
    return {"version": VERSION, "revision": 0, "updated_at": None,
            "pages": [_page_from_template("essencial"), _page_from_template("gamer")],
            "night": {"auto": True, "start": "22:00", "end": "07:00", "off_min": 10},
            "game": {"hidden": ["latency_ms", "displayed_fps"], "auto_open": True}}


GAME_METRICS = ("fps_average", "fps_1_percent_low", "fps_0_1_percent_low", "frame_time_ms", "gpu_usage_percent",
                "gpu_temperature_c", "gpu_clock_mhz", "gpu_power_w", "vram_used_mb", "cpu_usage_percent",
                "cpu_temperature_c", "ram_used_mb", "latency_ms", "displayed_fps", "link_ms")


def _text(v: Any, field: str, limit: int) -> str:
    if not isinstance(v, str) or not v.strip():
        raise LayoutError(f"{field}: texto obrigatório")
    v = re.sub(r"[\x00-\x1f<>]", "", v).strip()
    return v[:limit]


def validate(raw: Any, action_check: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None) -> dict[str, Any]:
    """Devolve uma cópia limpa do layout ou levanta LayoutError. Campos desconhecidos são descartados."""
    if not isinstance(raw, dict):
        raise LayoutError("layout precisa ser um objeto")
    pages = raw.get("pages")
    if not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES:
        raise LayoutError(f"de 1 a {MAX_PAGES} páginas")
    out_pages, seen = [], set()
    for i, p in enumerate(pages):
        if not isinstance(p, dict):
            raise LayoutError(f"página {i + 1} inválida")
        pid = p.get("id")
        if not isinstance(pid, str) or not _PAGE_ID.match(pid) or pid in seen:
            raise LayoutError(f"página {i + 1}: id inválido ou repetido (a-z, 0-9, -)")
        seen.add(pid)
        accent = p.get("accent", "#29e0e0")
        if not isinstance(accent, str) or not _COLOR.match(accent):
            raise LayoutError(f"página {pid}: cor deve ser #rrggbb")
        widgets = p.get("widgets")
        if not isinstance(widgets, list) or len(widgets) > MAX_WIDGETS:
            raise LayoutError(f"página {pid}: até {MAX_WIDGETS} widgets")
        out_w = []
        for j, w in enumerate(widgets):
            where = f"página {pid}, widget {j + 1}"
            if not isinstance(w, dict) or w.get("type") not in WIDGETS:
                raise LayoutError(f"{where}: tipo desconhecido")
            spec = WIDGETS[w["type"]]
            size = [w.get("w"), w.get("h")]
            if size not in spec["sizes"]:
                raise LayoutError(f"{where}: tamanho {size} não suportado por {w['type']} ({spec['sizes']})")
            cfg_in = w.get("config") or {}
            if not isinstance(cfg_in, dict):
                raise LayoutError(f"{where}: config inválida")
            cfg: dict[str, Any] = {}
            if w["type"] == "clock":
                cfg["seconds"] = bool(cfg_in.get("seconds", False))
            if w["type"] == "action":
                aid = cfg_in.get("action")
                params = cfg_in.get("params") or {}
                if not isinstance(aid, str) or not isinstance(params, dict):
                    raise LayoutError(f"{where}: atalho precisa de 'action' e 'params'")
                if action_check is None:
                    raise LayoutError(f"{where}: catálogo de ações indisponível")
                try:
                    cfg["params"] = action_check(aid, params)
                except Exception as e:  # ação fora do catálogo ou parâmetro inválido
                    raise LayoutError(f"{where}: ação não permitida ({e})") from None
                cfg["action"] = aid
                cfg["label"] = _text(cfg_in.get("label") or aid, f"{where} label", 14)
            out_w.append({"type": w["type"], "w": size[0], "h": size[1], "config": cfg})
        out_pages.append({"id": pid, "name": _text(p.get("name"), f"página {pid} nome", 18), "accent": accent.lower(),
                          "widgets": out_w})
    night_in = raw.get("night") or {}
    if not isinstance(night_in, dict):
        raise LayoutError("night inválido")
    night = {"auto": bool(night_in.get("auto", True)), "start": night_in.get("start", "22:00"),
             "end": night_in.get("end", "07:00"), "off_min": night_in.get("off_min", 10)}
    if not (isinstance(night["start"], str) and _HM.match(night["start"]) and isinstance(night["end"], str)
            and _HM.match(night["end"])):
        raise LayoutError("night: horários no formato HH:MM")
    if not isinstance(night["off_min"], int) or isinstance(night["off_min"], bool) or not 0 <= night["off_min"] <= 240:
        raise LayoutError("night: off_min de 0 a 240")
    game_in = raw.get("game") or {}
    if not isinstance(game_in, dict) or not isinstance(game_in.get("hidden", []), list):
        raise LayoutError("game inválido")
    game = {"hidden": sorted({m for m in game_in.get("hidden", []) if m in GAME_METRICS}),
            "auto_open": bool(game_in.get("auto_open", True))}
    return {"version": VERSION, "pages": out_pages, "night": night, "game": game}


class LayoutStore:
    def __init__(self, data_dir: Path, action_check: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
                 on_change: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.path = Path(data_dir) / "layout.json"
        self.action_check = action_check
        self.on_change = on_change
        self._lock = threading.Lock()
        self._layout: dict[str, Any] | None = None

    def get(self) -> dict[str, Any]:
        with self._lock:
            if self._layout is None:
                self._layout = self._load()
            return copy.deepcopy(self._layout)

    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            clean = validate(raw, self.action_check)
            clean["revision"] = int(raw.get("revision", 0))
            clean["updated_at"] = raw.get("updated_at")
            return clean
        except (OSError, ValueError, TypeError):
            return default_layout()   # arquivo ausente ou inválido: padrão (o arquivo não é apagado)

    def save(self, raw: Any) -> dict[str, Any]:
        clean = validate(raw, self.action_check)
        with self._lock:
            cur = self._layout if self._layout is not None else self._load()
            clean["revision"] = int(cur.get("revision", 0)) + 1
            clean["updated_at"] = int(time.time() * 1000)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            self._layout = clean
            out = copy.deepcopy(clean)
        if self.on_change:
            self.on_change(out)
        return out

    def reset(self) -> dict[str, Any]:
        return self.save(default_layout())


def registry() -> dict[str, Any]:
    return {"grid_cols": GRID_COLS, "max_pages": MAX_PAGES, "max_widgets": MAX_WIDGETS, "widgets": WIDGETS,
            "templates": {k: {"name": v["name"], "accent": v["accent"], "widgets": v["widgets"]}
                          for k, v in TEMPLATES.items()},
            "game_metrics": list(GAME_METRICS)}
