"""Perguntas sobre o hardware do PC respondidas sem LLM: "qual a temperatura da placa de vídeo?".

A frase sai pronta dos sensores: o modelo não tem como inventar um número.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from .weather import fold

_SUBJECTS = (
    ("vram", r"\bvram\b|\bmemoria da (placa|gpu)"),
    ("gpu", r"\bgpu\b|\bplaca (de video|grafica)\b|\brtx\b|\bgeforce\b"),
    ("cpu", r"\bcpu\b|\bprocessador\b"),
    ("ram", r"\b(memoria )?ram\b|\bmemoria (do|de|no) (pc|computador)\b"),
    ("disk", r"\b(disco|hd|ssd|armazenamento)\b"),
    ("pc", r"\b(pc|computador|maquina)\b"),
)
_ASK = re.compile(r"^(e )?(a |o )?(qual|quais|quanto|quanta|quantos|como|a quantos|a quantas|(me )?(diga|diz|fala|mostra)|"
                  r"temperatura|uso|consumo|fps|status)\b")
# Pergunta de conhecimento ou de compra: continua com o LLM.
_GENERAL = re.compile(r"\b(ideal|normal|maxim[ao]|minim[ao]|segur[ao]|recomendad[ao]s?|melhor|pior|deveria|comprar|custa|preco|"
                      r"limite|baixar|diminuir|reduzir|aumentar|de uma?|funciona|serve|significa|diferenca|por ?que|celular|"
                      r"cidade)\b")


def parse(text: str) -> tuple[str, str] | None:
    """(medida, assunto): medida = temp, use, free, fps. None = não é pergunta de hardware."""
    t = re.sub(r"^jarvis\s*[,!.:]?\s*", "", fold(text)).rstrip(" ?!.")
    if len(t) > 90 or not _ASK.search(t) or _GENERAL.search(t):
        return None
    if re.search(r"\bfps\b", t):
        return "fps", "game"
    subject = next((s for s, rx in _SUBJECTS if re.search(rx, t)), None)
    if subject is None:
        return ("free", "disk") if re.search(r"\bquanto (de )?espaco\b", t) else None
    if re.search(r"\b(temperatura|temperaturas|graus|quente|esquentando)\b", t):
        return ("temp", subject) if subject in ("gpu", "cpu", "pc") else None
    if re.search(r"\b(livre|sobra|sobrando|disponivel|espaco)\b", t) and subject in ("ram", "disk", "vram", "pc"):
        return "free", "disk" if subject == "pc" else subject
    if re.search(r"\b(uso|usando|utilizacao|usada|usado|ocupad[ao]|carga|consumo|consumindo|gastando|status)\b", t) \
            or re.match(r"^como (esta|ta|anda)\b", t):
        return "use", subject
    return None


def _n(v: Any, digits: int = 0) -> str:
    return f"{float(v):.{digits}f}".replace(".", ",")


def say(measure: str, subject: str, tele: dict[str, Any], game: dict[str, Any] | None = None) -> str:
    gpu, cpu, ram = tele.get("gpu") or {}, tele.get("cpu") or {}, tele.get("ram") or {}
    gt, ct = gpu.get("temperature_c"), cpu.get("temperature_c")
    if measure == "fps":
        g = game or {}
        fps = g.get("fps_current")
        if fps is None:
            return "Não há medição de FPS agora, senhor."
        low = g.get("fps_1_percent_low")
        return f"{_n(fps)} FPS agora" + (f", com 1% low de {_n(low)}" if low is not None else "") + ", senhor."
    if measure == "temp":
        parts = []
        if subject in ("gpu", "pc") and gt is not None:
            parts.append(f"a placa de vídeo está a {_n(gt)} graus")
        if subject in ("cpu", "pc") and ct is not None:
            parts.append(f"o processador está a {_n(ct)} graus")
        if not parts:
            which = {"gpu": "da placa de vídeo", "cpu": "do processador"}.get(subject, "do computador")
            return f"O sensor de temperatura {which} não está disponível agora, senhor."
        s = " e ".join(parts)
        return s[0].upper() + s[1:] + ", senhor."
    if subject == "disk":
        disks = [d for d in tele.get("disks") or [] if d.get("free_gb") is not None]
        if not disks:
            return "Não consegui ler os discos agora, senhor."
        key = "free_gb" if measure == "free" else "percent"
        unit = " gigas livres" if measure == "free" else "% ocupado"
        return "; ".join(f"Disco {str(d['mount'])[:1]}: {_n(d[key])}{unit}" for d in disks[:4]) + ", senhor."
    if subject == "ram":
        if ram.get("percent") is None:
            return "Não consegui ler a memória agora, senhor."
        if measure == "free" and ram.get("available_gb") is not None:
            return f"Há {_n(ram['available_gb'], 1)} gigas de memória livres, senhor."
        return f"A memória está em {_n(ram['percent'])}%: {_n(ram['used_gb'], 1)} de {_n(ram['total_gb'], 1)} gigas, senhor."
    if subject == "vram":
        used, total = gpu.get("vram_used_mb"), gpu.get("vram_total_mb")
        if used is None or not total:
            return "Não consegui ler a memória da placa de vídeo agora, senhor."
        if measure == "free":
            return f"Há {_n((total - used) / 1024, 1)} gigas livres na placa de vídeo, senhor."
        return f"A placa de vídeo usa {_n(used / 1024, 1)} de {_n(total / 1024, 1)} gigas de memória, senhor."
    parts = []
    if subject in ("cpu", "pc") and cpu.get("usage_percent") is not None:
        parts.append(f"processador em {_n(cpu['usage_percent'])}%" + (f" a {_n(ct)} graus" if ct is not None else ""))
    if subject in ("gpu", "pc") and gpu.get("usage_percent") is not None:
        parts.append(f"placa de vídeo em {_n(gpu['usage_percent'])}%" + (f" a {_n(gt)} graus" if gt is not None else ""))
    if subject == "pc" and ram.get("percent") is not None:
        parts.append(f"memória em {_n(ram['percent'])}%")
    if not parts:
        return "Não consegui ler isso agora, senhor."
    s = ", ".join(parts)
    return s[0].upper() + s[1:] + ", senhor."


_source: Callable[[], dict[str, Any]] | None = None
_game: Callable[[], dict[str, Any]] | None = None


def use_source(telemetry: Callable[[], dict[str, Any]], game: Callable[[], dict[str, Any]]) -> None:
    """O Core liga aqui a coleta central (mesmo cache do System Monitor)."""
    global _source, _game
    _source, _game = telemetry, game


def answer(measure: str, subject: str) -> dict[str, Any]:
    if _source is None:
        return {"ok": False, "text": "Os sensores ainda não estão prontos, senhor."}
    game = _game() if measure == "fps" and _game else None
    return {"ok": True, "text": say(measure, subject, {} if measure == "fps" else _source(), game)}
