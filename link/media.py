"""Media Center (fase 8): sessões globais de mídia do Windows (GSMTC).

API oficial `Windows.Media.Control` (o mesmo painel de mídia do Windows), acessada
por um PowerShell auxiliar (`media_sessions.ps1`) que fica aberto e responde em
JSON: nenhuma dependência nova. Controles agem sobre a sessão atual (Spotify,
navegador, players), como as teclas de mídia, sem APIs privadas de nenhum app.

O que vem daqui fica no Core e no celular: nunca vai para o LLM.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

SCRIPT = Path(__file__).resolve().parent / "media_sessions.ps1"
COMMANDS = ("get", "toggle", "play", "pause", "next", "prev")

APP_NAMES = {"spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox",
             "zunemusic": "Media Player", "microsoft.media.player": "Media Player", "vlc": "VLC"}


def app_label(aumid: str | None) -> str | None:
    if not aumid:
        return None
    low = aumid.lower()
    for k, v in APP_NAMES.items():
        if k in low:
            return v
    return aumid.split("!")[-1].removesuffix(".exe")[:30]


def cover_id(s: dict[str, Any]) -> str:
    """Muda quando a faixa muda: o celular só busca a capa de novo quando precisa."""
    return hashlib.sha1("|".join(str(s.get(k) or "") for k in ("title", "artist", "album")).encode()).hexdigest()[:16]


def image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    return None


class MediaSessions:
    def __init__(self, spawn: Callable[[], Any] | None = None) -> None:
        self.available = sys.platform == "win32" and SCRIPT.is_file()
        self._spawn = spawn or self._default_spawn
        self._proc: Any = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._fail_until = 0.0
        self.paused = False  # modo jogo: a ponte (PowerShell, ~65 MB) fica fechada
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._cover: dict[str, Any] | None = None  # só a última, só na memória

    @staticmethod
    def _default_spawn() -> Any:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        return subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            encoding="utf-8", errors="replace", creationflags=flags, bufsize=1)

    def _ensure(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if time.monotonic() < self._fail_until:
            return False
        try:
            self._proc = self._spawn()
        except OSError:
            self._fail_until = time.monotonic() + 60
            return False
        self._lines = queue.Queue()
        threading.Thread(target=self._reader, args=(self._proc, self._lines), daemon=True, name="MediaReader").start()
        try:
            first = self._lines.get(timeout=8)
        except queue.Empty:
            first = None
        if not first or "ready" not in first:
            self._kill(fail=True)
            return False
        return True

    @staticmethod
    def _reader(proc: Any, lines: "queue.Queue[str | None]") -> None:
        try:
            for line in proc.stdout:
                lines.put(line.strip())
        except (OSError, ValueError):
            pass
        lines.put(None)

    def _kill(self, fail: bool = False) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except OSError:
                pass
        self._proc = None
        if fail:
            self._fail_until = time.monotonic() + 30

    def _ask(self, cmd: str) -> dict[str, Any]:
        if not self.available:
            return {"ok": False, "error": "sessões de mídia só no Windows"}
        with self._lock:
            if self.paused:
                return {"ok": False, "error": "pausado no modo jogo"}
            if not self._ensure():
                return {"ok": False, "error": "ponte de mídia indisponível"}
            try:
                self._proc.stdin.write(cmd + "\n")
                self._proc.stdin.flush()
                line = self._lines.get(timeout=5)
            except (OSError, ValueError, queue.Empty):
                line = None
            if not line:
                self._kill(fail=True)
                return {"ok": False, "error": "ponte de mídia não respondeu"}
            try:
                return json.loads(line)
            except ValueError:
                return {"ok": False, "error": "resposta inválida"}

    def state(self) -> dict[str, Any]:
        if self._cache and time.monotonic() - self._cache[0] < 1.0:
            return self._cache[1]
        raw = self._ask("get")
        out: dict[str, Any] = {"ok": raw.get("ok", False), "provider": "windows-gsmtc", "session": None,
                               # hora do PC: o celular calcula o progresso sem depender do relógio dele
                               "now_ms": int(time.time() * 1000),
                               "sessions": [], "error": raw.get("error")}
        s = raw.get("session")
        if isinstance(s, dict):
            dur = s.get("duration_s") or None
            out["session"] = {
                "app": app_label(s.get("app")), "title": s.get("title") or None, "artist": s.get("artist") or None,
                "album": s.get("album") or None, "status": (s.get("status") or "").lower() or None,
                "position_s": s.get("position_s") if dur else None, "duration_s": dur,
                "updated_ms": s.get("updated"), "can": s.get("can") or {},
                "cover": cover_id(s) if s.get("title") else None,  # a imagem vem de /media/cover
            }
        sess = raw.get("sessions") or []
        out["sessions"] = [app_label(a) for a in (sess if isinstance(sess, list) else [sess])]
        self._cache = (time.monotonic(), out)
        return out

    def cover(self) -> dict[str, Any]:
        """Capa da faixa atual. `data` nulo = ainda não há (o Windows às vezes a entrega depois do título)."""
        raw = self._ask("cover")
        if not raw.get("ok"):
            return {"ok": False, "error": raw.get("error")}
        cid = cover_id(raw)
        if self._cover and self._cover["id"] == cid:
            return self._cover
        try:
            img = base64.b64decode(raw.get("data") or "", validate=True)
        except (binascii.Error, ValueError):
            img = b""
        mime = image_mime(img)
        out = {"ok": True, "id": cid, "data": f"data:{mime};base64,{raw['data']}" if mime else None}
        if mime:
            self._cover = out
        return out

    def control(self, cmd: str) -> dict[str, Any]:
        if cmd not in COMMANDS[1:]:
            raise ValueError("comando de mídia desconhecido")
        self._cache = None
        return self._ask(cmd)

    def pause(self, on: bool) -> None:
        self.paused = on
        self._cache = None
        if on:
            self._cover = None
            self.stop()

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    self._proc.stdin.write("quit\n")
                    self._proc.stdin.flush()
                except (OSError, ValueError):
                    pass
            self._kill()
