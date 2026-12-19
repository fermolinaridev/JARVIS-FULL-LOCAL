"""Game Mode (fase 6): detecção de jogos, FPS pelo PresentMon e telemetria padronizada.

Provedores avaliados (detalhes em docs/GAME_MODE.md):

| Provedor | Situação |
|---|---|
| PresentMon (Intel, MIT, ETW documentado) | **usado** para FPS/frametime, se instalado |
| NVIDIA FrameView | só grava logs ao fim da captura: sem leitura ao vivo documentada; não usado |
| Overlay da NVIDIA App | sem interface pública: não usado (nada de engenharia reversa) |
| NVML / nvidia-smi | GPU (uso, temperatura, potência, clock, VRAM); nunca FPS |
| psutil (+ LibreHardwareMonitor opcional) | CPU, RAM e temperatura da CPU |

Nada de injeção, leitura de memória de jogos ou OCR do overlay: o PresentMon lê
eventos ETW públicos do Windows, que é o que os próprios fabricantes usam.
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

# Executáveis que são jogos conhecidos. Lista curta e editável: o usuário
# acrescenta os seus em link_data/games.json (ou pelo app).
KNOWN_GAMES = {
    "cs2.exe": "Counter-Strike 2", "valorant-win64-shipping.exe": "VALORANT",
    "leagueoflegends.exe": "League of Legends", "league of legends.exe": "League of Legends",
    "fortnitebasewin64-shipping.exe": "Fortnite", "gta5.exe": "GTA V", "gta5_enhanced.exe": "GTA V",
    "rdr2.exe": "Red Dead Redemption 2", "eldenring.exe": "Elden Ring", "cyberpunk2077.exe": "Cyberpunk 2077",
    "r5apex.exe": "Apex Legends", "r5apex_dx12.exe": "Apex Legends", "overwatch.exe": "Overwatch 2",
    "rocketleague.exe": "Rocket League", "minecraft.windows.exe": "Minecraft",
    "dota2.exe": "Dota 2", "fc25.exe": "EA SPORTS FC 25", "fc26.exe": "EA SPORTS FC 26",
    "forzahorizon5.exe": "Forza Horizon 5", "witcher3.exe": "The Witcher 3", "bg3.exe": "Baldur's Gate 3",
    "bg3_dx11.exe": "Baldur's Gate 3", "helldivers2.exe": "Helldivers 2", "rainbowsix.exe": "Rainbow Six Siege",
    "pubg-win64-shipping.exe": "PUBG", "destiny2.exe": "Destiny 2", "starfield.exe": "Starfield",
}
# Nunca são jogos, mesmo usando muita GPU (renderização, edição, IA).
NOT_GAMES = {
    "blender.exe", "adobe premiere pro.exe", "afterfx.exe", "resolve.exe", "obs64.exe", "ollama.exe",
    "ollama_llama_server.exe", "python.exe", "pythonw.exe", "chrome.exe", "msedge.exe", "firefox.exe",
    "explorer.exe", "code.exe", "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "discord.exe",
    "nvidia app.exe", "nvcontainer.exe", "photoshop.exe", "unity.exe", "unrealeditor.exe",
}


# --- Estatística de quadros ---------------------------------------------------------------

class FrameStats:
    """Agrega quadros no PC (nunca manda quadro a quadro ao celular).

    Metodologia (documentada em GAME_MODE.md):
    - FPS atual: quadros do último 1 s até o quadro mais recente (o PresentMon entrega
      em blocos); sem quadro há mais de STALE_S, fica nulo.
    - FPS médio: quadros / tempo, na janela móvel (60 s).
    - 1% low e 0,1% low: FPS equivalente à MÉDIA dos 1% (0,1%) piores
      frametimes da janela: 1000 / média(piores). Pega engasgos que um
      percentil exato pode deixar de fora. 1% com 100+ quadros, 0,1% com 1000+.
    - Renderizados = FrameType "Application" (ou sem FrameType); exibidos =
      todos os quadros que chegaram à tela, inclusive gerados (DLSS FG/MFG).
    """

    WINDOW_S = 60.0
    STALE_S = 2.0
    MAX_FRAMES = 30000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frames: deque[tuple[float, float, bool, bool]] = deque(maxlen=self.MAX_FRAMES)
        self._graph: deque[float] = deque(maxlen=120)  # frametime médio a cada 0,5 s (gráfico)
        self._bucket: list[float] = []
        self._bucket_t = 0.0
        self._clock: tuple[float, float] | None = None  # (relógio da fonte, chegada) do último quadro
        self.latency_ms: float | None = None
        self.started = time.monotonic()

    def add(self, frame_ms: float | None, displayed: bool, generated: bool, now: float | None = None,
            latency_ms: float | None = None, source_s: float | None = None) -> None:
        """`source_s`: horário do quadro no relógio do PresentMon (ele entrega em blocos)."""
        if frame_ms is None or not (0 < frame_ms < 5000):
            return
        arrival = now = time.monotonic() if now is None else now
        if source_s is not None:
            now = source_s
        with self._lock:
            self._clock = (now, arrival)
            self._frames.append((now, frame_ms, displayed, generated))
            if latency_ms is not None:
                self.latency_ms = latency_ms
            if not generated:
                self._bucket.append(frame_ms)
            if now - self._bucket_t >= 0.5:
                if self._bucket:
                    self._graph.append(round(sum(self._bucket) / len(self._bucket), 2))
                self._bucket, self._bucket_t = [], now

    @staticmethod
    def _low(sorted_desc: list[float], fraction: float) -> float:
        worst = sorted_desc[:max(1, int(len(sorted_desc) * fraction))]
        return round(1000 / (sum(worst) / len(worst)), 1)

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._clock:
                now = self._clock[0] + (now - self._clock[1])
            win = [f for f in self._frames if now - f[0] <= self.WINDOW_S]
            graph = list(self._graph)
            latency = self.latency_ms
        rendered = [f for f in win if not f[3]]
        newest = max((f[0] for f in win), default=now)
        ref = newest if now - newest <= self.STALE_S else now
        last1 = [f for f in rendered if ref - f[0] < 1.0]
        disp1 = [f for f in win if f[2] and ref - f[0] < 1.0]
        out: dict[str, Any] = {
            "fps_current": None, "fps_average": None, "fps_1_percent_low": None, "fps_0_1_percent_low": None,
            "rendered_fps": None, "displayed_fps": None, "frame_time_ms": None, "frame_time_graph_ms": graph,
            "frames_in_window": len(rendered), "generated_frames_present": any(f[3] for f in win),
            "latency_ms": latency, "window_s": self.WINDOW_S,
        }
        if not rendered:
            return out
        span = max(0.001, min(self.WINDOW_S, rendered[-1][0] - rendered[0][0] + rendered[0][1] / 1000))
        out["fps_average"] = round(len(rendered) / span, 1)
        if last1:
            out["rendered_fps"] = out["fps_current"] = len(last1)
            out["frame_time_ms"] = round(sum(f[1] for f in last1) / len(last1), 2)
        if disp1:
            out["displayed_fps"] = len(disp1)
        ft = sorted((f[1] for f in rendered), reverse=True)
        if len(ft) >= 100:
            out["fps_1_percent_low"] = self._low(ft, 0.01)
        if len(ft) >= 1000:
            out["fps_0_1_percent_low"] = self._low(ft, 0.001)
        return out


# --- PresentMon ------------------------------------------------------------------------------

def _f(v: str | None) -> float | None:
    if v in (None, "", "NA", "nan"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


class CsvFrames:
    """Lê o CSV do PresentMon pelo NOME das colunas (o formato mudou entre a 1.x, 2.x e atual)."""

    def __init__(self, header: list[str]) -> None:
        self.idx = {h.strip(): i for i, h in enumerate(header)}

    def get(self, row: list[str], *names: str) -> str | None:
        for n in names:
            i = self.idx.get(n)
            if i is not None and i < len(row):
                return row[i]
        return None

    def num(self, row: list[str], *names: str) -> float | None:
        """Primeiro valor numérico entre as colunas (NA conta como ausente)."""
        for n in names:
            v = _f(self.get(row, n))
            if v is not None:
                return v
        return None

    def frame(self, row: list[str]) -> tuple[float | None, bool, bool, float | None, str | None, int | None]:
        """(frametime_ms, exibido, gerado, latência_ms, aplicação, pid)."""
        ftype = (self.get(row, "FrameType") or "").strip()
        generated = bool(ftype) and ftype not in ("Application", "NA", "Unknown")
        frame_ms = self.num(row, "MsBetweenPresents", "MsBetweenAppStart")
        if frame_ms is None:
            busy, wait = _f(self.get(row, "MsCPUBusy")), _f(self.get(row, "MsCPUWait"))
            frame_ms = busy + wait if busy is not None and wait is not None else None
        if "Dropped" in self.idx:                       # 1.x: coluna Dropped (0 = exibido)
            displayed = (self.get(row, "Dropped") or "").strip() == "0"
        else:                                           # 2.x e atual: tempo na tela, NA se não exibido
            d = _f(self.get(row, "DisplayedTime", "MsBetweenDisplayChange"))
            displayed = d is not None and d > 0
        latency = self.num(row, "MsPCLatency", "DisplayLatency", "MsUntilDisplayed")
        pid = self.get(row, "ProcessID")
        return frame_ms, displayed, generated, latency, self.get(row, "Application"), int(pid) if pid and pid.isdigit() else None


def find_presentmon() -> str | None:
    env = os.environ.get("JARVIS_PRESENTMON", "").strip()
    if env:
        return env if Path(env).is_file() else None
    for name in ("PresentMon.exe", "PresentMon-x64.exe"):
        p = shutil.which(name)
        if p:
            return p
    tools_dir = Path(__file__).resolve().parent.parent / "tools" / "presentmon"
    if tools_dir.is_dir():
        found = sorted(tools_dir.glob("PresentMon*.exe"))
        if found:
            return str(found[-1])
    return None


def _text_stream(raw: Any) -> Any:
    """PresentMon 2.6 escreve UTF-16 com BOM quando redirecionado; versões anteriores, UTF-8."""
    if isinstance(raw, io.TextIOBase):
        return raw
    utf16 = raw.peek(2)[:2] in (b"\xff\xfe", b"\xfe\xff")
    return io.TextIOWrapper(raw, encoding="utf-16" if utf16 else "utf-8-sig", errors="replace", newline="")


class PresentMonProvider:
    name = "presentmon"
    SESSION = "JARVIS_PresentMon"  # nome próprio: nunca derruba a sessão de outro programa

    def __init__(self, exe: str | None = None, popen: Callable[..., Any] = subprocess.Popen) -> None:
        self.exe = exe if exe is not None else find_presentmon()
        self.popen = popen
        self.proc: Any = None
        self.stats = FrameStats()
        self.error: str | None = None
        self._lock = threading.Lock()

    def capabilities(self) -> dict[str, Any]:
        return {"provider": self.name, "available": bool(self.exe),
                "metrics": ["fps", "frametime", "1%_low", "0.1%_low", "rendered_vs_displayed", "latency"] if self.exe else [],
                "note": None if self.exe else "PresentMon não encontrado (JARVIS_PRESENTMON ou tools/presentmon)"}

    def start(self, process_name: str, pid: int | None = None) -> bool:
        with self._lock:
            self.stop_locked()
            if not self.exe:
                self.error = "PresentMon não instalado"
                return False
            self.stats = FrameStats()
            args = [self.exe, "--output_stdout", "--no_console_stats", "--track_frame_type",
                    "--session_name", self.SESSION, "--stop_existing_session", "--terminate_on_proc_exit"]
            args += ["--process_id", str(pid)] if pid else ["--process_name", process_name]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
            try:
                self.proc = self.popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
            except OSError as e:
                self.error = f"PresentMon não iniciou: {e}"
                self.proc = None
                return False
            self.error = None
            threading.Thread(target=self._read, args=(self.proc, self.stats), daemon=True, name="PresentMon").start()
            return True

    def _read(self, proc: Any, stats: FrameStats) -> None:
        cols: CsvFrames | None = None
        try:
            reader = csv.reader(_text_stream(proc.stdout))
            for row in reader:
                if not row:
                    continue
                if cols is None:
                    if "Application" in row or "ProcessID" in row:
                        cols = CsvFrames(row)
                    continue
                ft, disp, gen, lat, _, _ = cols.frame(row)
                t_ms = cols.num(row, "TimeInMs")
                stats.add(ft, disp, gen, latency_ms=lat, source_s=None if t_ms is None else t_ms / 1000)
        except (OSError, ValueError):
            pass
        code = proc.poll()
        if code not in (None, 0) and self.proc is proc:
            err = ""
            try:
                err = (_text_stream(proc.stderr).read() or "")[-300:]
            except Exception:  # noqa: BLE001
                pass
            self.error = ("sem permissão para ETW: rode como administrador ou entre no grupo "
                          "'Performance Log Users'" if "access" in err.lower() or "acesso" in err.lower()
                          else f"PresentMon saiu ({code}) {err.strip()}")

    def stop_locked(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
            except OSError:
                pass
            self.proc = None

    def stop(self) -> None:
        with self._lock:
            self.stop_locked()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


# --- Detecção -------------------------------------------------------------------------------

def foreground_process() -> tuple[int, str] | None:
    """(pid, exe) da janela em primeiro plano. Só Windows (API pública user32)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    try:
        import psutil
        return pid.value, psutil.Process(pid.value).name()
    except Exception:  # noqa: BLE001
        return None


class GameLibrary:
    """Jogos conhecidos + cadastrados pelo usuário (link_data/games.json)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.custom: dict[str, str] = {}
        self.ignored: set[str] = set()
        if path and path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self.custom = {k.lower(): str(v)[:60] for k, v in (data.get("games") or {}).items()}
                self.ignored = {k.lower() for k in data.get("ignored") or []}
            except (OSError, ValueError, AttributeError):
                pass

    def save(self) -> None:
        if not self.path:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"games": self.custom, "ignored": sorted(self.ignored)}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def match(self, exe: str) -> str | None:
        e = exe.lower()
        if e in self.ignored or e in NOT_GAMES:
            return None
        if e in self.custom:
            return self.custom[e]
        name = KNOWN_GAMES.get(e)
        return name

    def add(self, exe: str, name: str = "") -> None:
        e = exe.strip().lower()
        if not e.endswith(".exe") or len(e) > 80 or any(c in e for c in "\\/:*?\"<>|"):
            raise ValueError("informe só o nome do executável, ex.: jogo.exe")
        self.custom[e] = (name.strip() or e[:-4])[:60]
        self.ignored.discard(e)
        self.save()

    def remove(self, exe: str) -> None:
        e = exe.strip().lower()
        self.custom.pop(e, None)
        if e in KNOWN_GAMES:
            self.ignored.add(e)
        self.save()

    def listing(self) -> list[dict[str, Any]]:
        out = [{"exe": k, "name": v, "custom": True} for k, v in sorted(self.custom.items())]
        out += [{"exe": k, "name": v, "custom": False} for k, v in sorted(KNOWN_GAMES.items())
                if v and k not in self.custom and k not in self.ignored]
        return out


class GameManager:
    """Detecta o jogo, liga a coleta de FPS e avisa os celulares.

    Fluxo: jogo em primeiro plano reconhecido → (se configurado) perfil Gaming →
    PresentMon → evento game.started. Jogo fechado → para a coleta → restaura o
    modo anterior → game.ended. A GPU alta sozinha nunca ativa o Game Mode.
    """

    POLL_S = 3.0  # alt-tab não encerra: só o processo do jogo fechar encerra

    def __init__(self, modes: Any, publish: Callable[[str, dict[str, Any]], None], data_dir: Path | None = None,
                 provider: PresentMonProvider | None = None,
                 foreground: Callable[[], tuple[int, str] | None] = foreground_process,
                 alive: Callable[[int], bool] | None = None, log: Callable[[str], None] = print) -> None:
        self.modes = modes
        self.publish = publish
        self.library = GameLibrary(data_dir / "games.json" if data_dir else None)
        self.provider = provider or PresentMonProvider()
        self.foreground = foreground
        self.alive = alive or _pid_alive
        self.log = log
        self.detect = os.environ.get("JARVIS_GAME_DETECT", "1") != "0"
        self.auto_mode = os.environ.get("JARVIS_GAME_AUTO_MODE", "1") != "0"
        self.current: dict[str, Any] | None = None
        self._lost_since: float | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="GameDetect")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.provider.stop()

    def _loop(self) -> None:
        while not self._stop.wait(self.POLL_S):
            if self.detect or self.current:
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001
                    self.log(f"detecção de jogo: {type(e).__name__}: {e}")

    def tick(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        fg = self.foreground() if self.detect else None
        with self._lock:
            cur = self.current
            if cur is None:
                if fg:
                    name = self.library.match(fg[1])
                    if name:
                        self._begin(fg[0], fg[1], name, by="auto")
                return
            if not self.alive(cur["pid"]):
                self._end("closed")
                return
            if fg and fg[0] == cur["pid"]:
                self._lost_since = None
            elif self._lost_since is None:
                self._lost_since = now

    def _begin(self, pid: int, exe: str, name: str, by: str) -> None:
        self.current = {"pid": pid, "exe": exe, "name": name, "started": time.time(), "by": by}
        self._lost_since = None
        if self.auto_mode and self.modes.mode != "gaming":
            self.modes.set("gaming", by="game:" + exe)
        fps = self.provider.start(exe, pid)
        self.log(f"jogo detectado: {name} ({exe}, pid {pid}); FPS {'pelo PresentMon' if fps else 'indisponível'}")
        self.publish("game.started", {"game_name": name, "executable_name": exe, "process_id": pid,
                                      "fps_provider": self.provider.name if fps else None,
                                      "fps_error": self.provider.error})

    def _end(self, reason: str) -> None:
        cur = self.current
        self.current = None
        self.provider.stop()
        if cur and self.auto_mode and self.modes.mode == "gaming":
            self.modes.restore(by="game-ended")
        if cur:
            self.log(f"jogo encerrado: {cur['name']} ({reason})")
            self.publish("game.ended", {"game_name": cur["name"], "executable_name": cur["exe"],
                                        "duration_s": round(time.time() - cur["started"]), "reason": reason})

    # -- controle manual (pelo app)
    def manual_start(self, exe: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self.current:
                return self.current
            fg = self.foreground()
            if exe is None and fg is None:
                raise ValueError("nenhuma janela em primeiro plano")
            pid, name_exe = fg if fg and (exe is None or fg[1].lower() == exe.lower()) else (None, exe)
            if pid is None:
                pid = _find_pid(name_exe)
            if pid is None:
                raise ValueError(f"{name_exe} não está aberto")
            self._begin(pid, name_exe, self.library.match(name_exe) or name_exe[:-4], by="manual")
            return self.current  # type: ignore[return-value]

    def manual_stop(self) -> None:
        with self._lock:
            if self.current:
                self._end("manual")

    def status(self) -> dict[str, Any]:
        return {"detect": self.detect, "auto_mode": self.auto_mode, "current": self.current,
                "fps": self.provider.capabilities(), "fps_running": self.provider.running,
                "fps_error": self.provider.error}


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001
        return False


def _find_pid(exe: str) -> int | None:
    try:
        import psutil
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == exe.lower():
                return p.pid
    except Exception:  # noqa: BLE001
        pass
    return None


def game_telemetry(gm: GameManager, gpu: dict[str, Any] | None, system: dict[str, Any]) -> dict[str, Any]:
    """Formato padronizado (spec §20). Ausente = null, nunca 0."""
    cur = gm.current
    st = gm.provider.stats.snapshot() if cur and gm.provider.running else FrameStats().snapshot()
    cpu = system.get("cpu") or {}
    ram = system.get("ram") or {}
    out = {
        "ok": True, "timestamp": round(time.time(), 3),
        "game_name": cur["name"] if cur else None, "process_id": cur["pid"] if cur else None,
        "executable_name": cur["exe"] if cur else None,
        "session_s": round(time.time() - cur["started"]) if cur else None,
        **{k: st[k] for k in ("fps_current", "fps_average", "fps_1_percent_low", "fps_0_1_percent_low",
                              "rendered_fps", "displayed_fps", "frame_time_ms", "frame_time_graph_ms",
                              "generated_frames_present", "latency_ms")},
        "window_s": st["window_s"],
        "gpu_usage_percent": (gpu or {}).get("usage_percent"), "gpu_temperature_c": (gpu or {}).get("temperature_c"),
        "gpu_clock_mhz": (gpu or {}).get("clock_mhz"), "gpu_power_w": (gpu or {}).get("power_w"),
        "vram_used_mb": (gpu or {}).get("vram_used_mb"), "vram_total_mb": (gpu or {}).get("vram_total_mb"),
        "cpu_usage_percent": cpu.get("usage_percent"), "cpu_temperature_c": cpu.get("temperature_c"),
        "ram_used_mb": round(ram["used_gb"] * 1000) if ram.get("used_gb") is not None else None,
        "ram_total_mb": round(ram["total_gb"] * 1000) if ram.get("total_gb") is not None else None,
        "provider": {"fps": gm.provider.name if gm.provider.running else None,
                     "gpu": "nvidia-smi" if gpu else None, "system": "psutil"},
        "fps_error": gm.provider.error if cur else None,
    }
    out["available_metrics"] = sorted(k for k, v in out.items() if v is not None and k not in (
        "ok", "timestamp", "provider", "available_metrics", "fps_error", "window_s"))
    return out
