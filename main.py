"""
JARVIS — janela "desktop" via Edge em modo app + servidor HTTP local com SSE.

Arquitetura:
  - Servidor HTTP stdlib (ThreadingHTTPServer) serve frontend/ e expõe /api/*
  - SSE (text/event-stream) empurra eventos do backend pro frontend
  - JS chama /api/send_message via fetch
  - Edge é aberto com --app=URL pra parecer um app desktop (sem barra/abas)
"""
from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from audio_listener import ClapListener
from brain import Brain
from config import (
    ASSISTANT_NAME,
    CLAP_ENABLED,
    FRONTEND_DIR,
    MODEL_NAME,
    NUM_CTX,
    OLLAMA_HOST,
    SYSTEM_PROMPT,
    USER_TITLE,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
)
from link.server import ApiError, LinkService
from memory import Memory
from notes import NotesStore
import tools
from tools import get_system_status, list_processes

try:
    import tts_proxy as tts_engine  # a voz roda em processo próprio (tts_worker.py), iniciado sob demanda
except Exception as _tts_imp_err:  # noqa: BLE001
    tts_engine = None  # type: ignore[assignment]
    print(f"[JARVIS] TTS local indisponível ({_tts_imp_err}); usando Web Speech.")

MEMORY = Memory()
NOTES = NotesStore()
tools.bind(MEMORY, NOTES)
BRAIN = Brain(MEMORY)


def _greeting() -> str:
    h = datetime.now().hour
    if h < 12:
        period = "Bom dia"
    elif h < 18:
        period = "Boa tarde"
    else:
        period = "Boa noite"
    return f"{period}, {USER_TITLE}. Em que posso lhe ser útil?"


# --- Bus de eventos pra SSE -----------------------------------------------

class EventBus:
    """Distribui eventos pra todos os clientes SSE conectados."""

    def __init__(self) -> None:
        self._clients: list[queue.Queue] = []
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=200)
        with self._lock:
            self._clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass


BUS = EventBus()


_LAST_NET = {"t": 0.0, "rx": 0, "tx": 0}

# Lista de processos do HUD. psutil.process_iter() leva ~0,8 s de Python puro
# (segurando o GIL); o frontend consulta /api/stats a cada 2,5 s, e isso deixava
# a síntese de voz ~75% mais lenta. Então: cache de 15 s, e nunca atualiza
# enquanto o JARVIS está pensando ou falando.
_PROC_CACHE: dict[str, Any] = {"t": 0.0, "procs": []}
_PROC_REFRESH_S = 15.0
_TURNS_RUNNING = 0


def _busy() -> bool:
    if _TURNS_RUNNING > 0:
        return True
    try:
        return tts_engine is not None and tts_engine.ENGINE._lock.locked()  # type: ignore[attr-defined]
    except Exception:
        return False


def _top_processes() -> list[dict[str, Any]]:
    now = time.time()
    if now - _PROC_CACHE["t"] >= _PROC_REFRESH_S and not _busy():
        _PROC_CACHE["t"] = now
        try:
            _PROC_CACHE["procs"] = list_processes(top_n=6)
        except Exception:
            pass
    return _PROC_CACHE["procs"]


def _collect_stats() -> dict[str, Any]:
    """Snapshot ao vivo de CPU/RAM/disco/processos pra alimentar o HUD."""
    import psutil  # local pra reduzir latência de import na primeira req

    try:
        sysinfo = get_system_status()
    except Exception as e:
        sysinfo = {"error": str(e)}

    # taxa de rede (KB/s) — diff entre chamadas
    rx_kbps = tx_kbps = 0.0
    try:
        net = psutil.net_io_counters()
        now = time.time()
        last = _LAST_NET.copy()
        if last["t"] > 0:
            dt = max(0.001, now - last["t"])
            rx_kbps = max(0.0, (net.bytes_recv - last["rx"]) / dt / 1024.0)
            tx_kbps = max(0.0, (net.bytes_sent - last["tx"]) / dt / 1024.0)
        _LAST_NET["t"] = now
        _LAST_NET["rx"] = net.bytes_recv
        _LAST_NET["tx"] = net.bytes_sent
    except Exception:
        pass

    # temperaturas: tenta sensores; se não, devolve None
    temps: dict[str, float] = {}
    try:
        sensors = getattr(psutil, "sensors_temperatures", lambda: {})() or {}
        for label, entries in sensors.items():
            for i, e in enumerate(entries[:4]):
                if e.current:
                    temps[f"{label}-{i}"] = round(float(e.current), 1)
    except Exception:
        pass

    # top processos
    procs = _top_processes()

    return {
        "system": sysinfo,
        "net": {"rx_kbps": round(rx_kbps, 1), "tx_kbps": round(tx_kbps, 1)},
        "temps": temps,
        "processes": [
            {
                "pid": p.get("pid"),
                "name": p.get("name") or "—",
                "cpu": round(float(p.get("cpu_percent") or 0.0), 1),
                "mem": round(float(p.get("memory_percent") or 0.0), 1),
            }
            for p in procs
        ],
        "model": MODEL_NAME,
        "ts": time.time(),
    }


_TURNS_LOCK = threading.Lock()


@contextlib.contextmanager
def _turn_running():
    """Marca um turno em andamento (HUD ou JARVIS Link): pausa a coleta pesada de processos."""
    global _TURNS_RUNNING
    with _TURNS_LOCK:
        _TURNS_RUNNING += 1
    try:
        yield
    finally:
        with _TURNS_LOCK:
            _TURNS_RUNNING -= 1


def process_turn(text: str) -> None:
    """Roda em background; despeja eventos no bus."""
    with _turn_running():
        try:
            for ev in BRAIN.think(text):
                BUS.publish(ev)
        except Exception as e:
            BUS.publish({"type": "error", "message": f"falha: {e}"})


# --- JARVIS Link ---------------------------------------------------------

class _CoreAdapter:
    """O que o JARVIS Link enxerga do Core. O Link não importa main.py."""

    model = MODEL_NAME

    def __init__(self) -> None:
        self._health: dict[str, Any] = {"t": 0.0, "v": (False, "não verificado")}

    def new_brain(self) -> Brain:
        return Brain(MEMORY.session())  # conversa própria, mesmos fatos

    def turn(self):
        return _turn_running()

    def llm_health(self) -> tuple[bool, str]:
        if time.monotonic() - self._health["t"] > 10:
            self._health.update(t=time.monotonic(), v=BRAIN.health_check())
        return self._health["v"]

    def stats(self) -> dict[str, Any]:
        return _collect_stats()

    def tts_status(self) -> dict[str, Any] | None:
        return tts_engine.ENGINE.status if tts_engine else None

    def synthesize(self, text: str, language: str) -> bytes:
        if tts_engine is None:
            raise RuntimeError("TTS local indisponível")
        return tts_engine.synthesize(text, language=language)

    # -- modos operacionais (link/modes.py): só o modelo do JARVIS, nunca outros
    def llm_models(self) -> list[dict[str, Any]] | None:
        try:
            r = requests.get(f"{OLLAMA_HOST}/api/ps", timeout=2)
            r.raise_for_status()
        except Exception:  # noqa: BLE001
            return None
        return [{"name": m.get("name"), "size_vram_mb": round((m.get("size_vram") or 0) / 2**20),
                 "expires_at": m.get("expires_at")} for m in r.json().get("models", [])]

    def llm_unload(self) -> str:
        import brain as brain_mod
        brain_mod.KEEP_ALIVE_OVERRIDE = None
        r = requests.post(f"{OLLAMA_HOST}/api/generate", json={"model": MODEL_NAME, "keep_alive": 0}, timeout=15)
        r.raise_for_status()
        return r.json().get("done_reason") or "ok"

    def llm_preload(self, keep_alive: str) -> str:
        import brain as brain_mod
        brain_mod.KEEP_ALIVE_OVERRIDE = keep_alive
        r = requests.post(f"{OLLAMA_HOST}/api/generate", json={"model": MODEL_NAME, "keep_alive": keep_alive,
                                 # mesmo contexto do chat: senão o Ollama recarrega o modelo na 1ª pergunta
                                 "options": {"num_ctx": NUM_CTX}}, timeout=120)
        r.raise_for_status()
        return "carregado"

    def tts_warm(self) -> str:
        """Recarrega a voz em segundo plano (depois do modo jogo ou standby)."""
        if tts_engine is None or tts_engine.ENGINE.loaded or os.environ.get("JARVIS_TTS_PREWARM", "1") == "0":
            return "nada a fazer"
        threading.Thread(target=_prewarm_tts, daemon=True, name="TTSWarm").start()
        return "carregando"

    def tts_unload(self) -> bool:
        return tts_engine.ENGINE.unload() if tts_engine else False

    def light(self, on: bool) -> str:
        """Modo jogo: o Core vira só um repassador de dados. Sem voz, sem palmas e com a RAM devolvida."""
        if tts_engine:
            tts_engine.ENGINE.block(on)
        _set_clap(not on)
        if on:
            import gc
            gc.collect()
            threading.Timer(5, _trim_memory).start()  # depois que o resto da troca de modo terminar
        return "ligado" if on else "desligado"

    def notes_store(self) -> Any:
        return NOTES


LINK = LinkService(_CoreAdapter(), notify_desktop=BUS.publish)

_CLAP: ClapListener | None = None
_CLAP_WANTED = False  # ligado em main(): testes e importação não abrem o microfone


def _set_clap(on: bool) -> None:
    global _CLAP
    if _CLAP and not on:
        _CLAP.stop()
        _CLAP = None
    elif on and _CLAP_WANTED and _CLAP is None:
        listener = ClapListener(on_double_clap=lambda: BUS.publish({"type": "wake", "message": _greeting()}))
        if listener.start():
            _CLAP = listener


def _trim_memory() -> None:
    """Devolve ao Windows as páginas que o Core não está usando."""
    if sys.platform != "win32":
        return
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
    k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value)


# --- Handler HTTP --------------------------------------------------------

MAX_BODY_BYTES = 64 * 1024  # maior corpo legítimo: uma mensagem de texto

# Pedidos de confirmação do execute_shell vão pro HUD pelo mesmo SSE.
tools.CONFIRMATIONS.notify = BUS.publish


class Handler(BaseHTTPRequestHandler):
    server_version = "JARVIS/1.0"
    timeout = 30  # cliente parado no meio da requisição não prende a thread

    def end_headers(self) -> None:
        # O HUD não pode ser embutido em outra página (clickjacking no botão de
        # confirmar) nem ter suas respostas carregadas por outra origem.
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _origin_allowed(self) -> bool:
        """Só o próprio HUD. Host estranho = DNS rebinding; Origin estranha =
        outra página aberta no navegador (CSRF)."""
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed |= {"127.0.0.1", "localhost"}
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in allowed:
            return False
        origins = self.headers.get_all("Origin") or []
        if any(o.strip().lower() != f"http://{hosts[0].strip().lower()}" for o in origins):
            return False
        # GET de outra página via <img>/<script> não manda Origin, mas manda isto.
        site = self.headers.get("Sec-Fetch-Site", "same-origin").lower()
        if self.path.startswith("/api/") and site not in ("same-origin", "none"):
            return False
        return True

    def _reject(self, code: int, error: str) -> None:
        """Recusa sem processar o corpo. Descarta o que já veio (até 1 MB): fechar
        com dados por ler faz o Windows derrubar a conexão antes da resposta."""
        raw = (self.headers.get("Content-Length") or "").strip()
        if raw.isascii() and raw.isdigit() and len(raw) <= 12:
            left = min(int(raw), 1024 * 1024)
            try:
                while left > 0 and (chunk := self.rfile.read(min(left, 65536))):
                    left -= len(chunk)
            except OSError:
                pass
        self._send_json(code, {"ok": False, "error": error})

    def _read_json(self) -> dict[str, Any] | None:
        """Lê o corpo. Em erro, já responde e devolve None."""
        raw_length = (self.headers.get("Content-Length") or "0").strip()
        if self.headers.get("Transfer-Encoding") or not (raw_length.isascii() and raw_length.isdigit()):
            self._reject(400, "Content-Length inválido")
            return None
        if len(raw_length) > 12 or int(raw_length) > MAX_BODY_BYTES:
            self._reject(413, "corpo grande demais")
            return None
        length = int(raw_length)
        if not length:
            return {}
        if self.headers.get_content_type() != "application/json":
            self._reject(415, "use Content-Type: application/json")
            return None
        try:
            body = self.rfile.read(length)
            # errors=replace: cliente que manda latin-1/cp1252 (curl bash no Windows)
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except OSError:
            self.close_connection = True
            return None
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            self._send_json(400, {"ok": False, "error": "JSON inválido"})
            return None
        return payload

    # Silencia logs ruidosos do http.server
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_text(self, code: int, body: str, content_type: str = "text/plain; charset=utf-8") -> None:
        data = body.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass  # cliente desconectou — sem drama

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False)
        self._send_text(code, body, "application/json; charset=utf-8")

    def _serve_static(self, rel: str) -> None:
        # Resolve seguro contra path traversal
        rel = rel.lstrip("/")
        if not rel or rel.endswith("/"):
            rel = (rel + "index.html").lstrip("/")
        target = (FRONTEND_DIR / rel).resolve()
        try:
            target.relative_to(FRONTEND_DIR.resolve())
        except ValueError:
            self._send_text(403, "forbidden")
            return
        if not target.is_file():
            self._send_text(404, "not found")
            return
        ext = target.suffix.lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css":  "text/css; charset=utf-8",
            ".js":   "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".png":  "image/png",
            ".jpg":  "image/jpeg",
            ".svg":  "image/svg+xml",
            ".ico":  "image/x-icon",
        }.get(ext, "application/octet-stream")
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _serve_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        q = BUS.subscribe()
        try:
            # Hello inicial pra garantir abertura imediata
            self.wfile.write(b": connected\n\n")
            # HUD recarregado no meio de uma confirmação: mostra de novo
            for p in tools.CONFIRMATIONS.pending():
                line = "data: " + json.dumps(p.event(), ensure_ascii=False) + "\n\n"
                self.wfile.write(line.encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=15)
                except queue.Empty:
                    # heartbeat de keep-alive
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                payload = "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
                self.wfile.write(payload.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            BUS.unsubscribe(q)

    def do_GET(self) -> None:
        if not self._origin_allowed():
            self._reject(403, "origem não permitida")
            return
        url = urlparse(self.path)
        if url.path == "/api/events":
            self._serve_sse()
            return
        if url.path == "/api/health":
            ok, detail = BRAIN.health_check()
            self._send_json(200, {"ok": ok, "message": detail})
            return
        if url.path == "/api/stats":
            self._send_json(200, _collect_stats())
            return
        if url.path == "/api/link/status":
            self._send_json(200, LINK.status())
            return
        if url.path == "/api/layout":
            # editor visual (frontend/editor.html): layout atual, registro de widgets e ações liberadas
            from link import actions as link_actions
            from link.layouts import registry
            self._send_json(200, {"ok": True, "layout": LINK.layouts.get(), "registry": registry(),
                                  "actions": link_actions.catalog()})
            return
        if url.path == "/editor":
            self._serve_static("/editor.html")
            return
        if url.path == "/api/tts/status":
            self._send_json(
                200,
                tts_engine.ENGINE.status if tts_engine else {"loaded": False, "error": "module not imported"},
            )
            return
        # Estáticos
        home = "/jogo.html" if LINK.modes.mode == "gaming" else "/index.html"  # o HUD animado usa a placa
        rel = url.path if url.path != "/" else home
        self._serve_static(rel)

    def do_POST(self) -> None:
        if not self._origin_allowed():
            self._reject(403, "origem não permitida")
            return
        url = urlparse(self.path)
        payload = self._read_json()
        if payload is None:
            return
        if not all(isinstance(payload.get(k, ""), str) for k in ("text", "language", "id", "command")):
            self._send_json(400, {"ok": False, "error": "campo com tipo inválido"})
            return

        if url.path in ("/api/layout", "/api/layout/reset"):
            from link.layouts import LayoutError
            try:
                saved = LINK.layouts.reset() if url.path.endswith("reset") else LINK.layouts.save(payload.get("layout"))
            except LayoutError as e:
                self._send_json(400, {"ok": False, "error": str(e)})
                return
            self._send_json(200, {"ok": True, "layout": saved})
            return

        if url.path == "/api/link/pair":
            try:
                self._send_json(200, {"ok": True, **LINK.start_pairing()})
            except ApiError as e:
                self._send_json(e.status, {"ok": False, "error": e.message})
            return

        if url.path == "/api/link/revoke":
            if not LINK.enabled:
                self._send_json(409, {"ok": False, "error": "JARVIS Link desligado"})
                return
            ok = LINK.revoke(payload.get("id", ""))
            self._send_json(200 if ok else 404, {"ok": ok})
            return

        if url.path == "/api/confirm":
            ok = tools.CONFIRMATIONS.resolve(
                payload.get("id", ""), payload.get("command", ""), payload.get("approve") is True
            )
            self._send_json(200 if ok else 409, {"ok": ok} if ok else {
                "ok": False, "error": "confirmação inexistente, já usada ou vencida"})
            return

        if url.path == "/api/mode":
            try:
                self._send_json(200, LINK.modes.set(payload.get("text", ""), by="desktop"))
            except ValueError as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        if url.path == "/api/send_message":
            text = (payload.get("text") or "").strip()
            if not text:
                self._send_json(400, {"ok": False, "error": "vazio"})
                return
            if not LINK.modes.llm_allowed() and not BRAIN.is_shortcut(text):
                self._send_json(409, {"ok": False, "error": "modo jogo: o LLM está descarregado"})
                return
            threading.Thread(target=process_turn, args=(text,), daemon=True).start()
            self._send_json(200, {"ok": True})
            return

        if url.path == "/api/greet":
            msg = _greeting()
            BUS.publish({"type": "wake", "message": msg})
            self._send_json(200, {"ok": True, "message": msg})
            return

        if url.path == "/api/tts":
            if tts_engine is None:
                self._send_json(503, {"ok": False, "error": "TTS local indisponível"})
                return
            tts_text = (payload.get("text") or "").strip()
            language = (payload.get("language") or "pt").strip() or "pt"
            if not tts_text:
                self._send_json(400, {"ok": False, "error": "texto vazio"})
                return
            try:
                wav = tts_engine.synthesize(tts_text, language=language)
            except Exception as e:  # noqa: BLE001
                self._send_json(503, {"ok": False, "error": str(e)})
                return
            try:
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass
            return

        self._send_text(404, "not found")


def _ollama_alive(timeout: float = 1.5) -> bool:
    try:
        r = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=timeout)
        return r.ok
    except Exception:
        return False


def _ollama_executable() -> str | None:
    """Localiza ollama.exe no Windows ou ollama no PATH."""
    exe = shutil.which("ollama")
    if exe:
        return exe
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            rf"{local}\Programs\Ollama\ollama.exe",
            r"C:\Program Files\Ollama\ollama.exe",
            r"C:\Program Files (x86)\Ollama\ollama.exe",
        ]
        for p in candidates:
            if os.path.isfile(p):
                return p
    return None


def _ensure_ollama_running(wait_s: float = 12.0) -> bool:
    """Se Ollama não estiver rodando, tenta subir 'ollama serve' em background."""
    if _ollama_alive():
        return True
    exe = _ollama_executable()
    if not exe:
        print(f"[{ASSISTANT_NAME}] Ollama não encontrado no sistema. Instale: https://ollama.com/download")
        return False
    print(f"[{ASSISTANT_NAME}] Ollama offline — subindo 'ollama serve'...")
    try:
        creationflags = 0
        if sys.platform == "win32":
            # CREATE_NO_WINDOW = 0x08000000 — não abre prompt extra no Windows
            creationflags = 0x08000000
        subprocess.Popen(
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
    except Exception as e:
        print(f"[{ASSISTANT_NAME}] falha ao iniciar Ollama: {e}")
        return False

    # Espera ficar online
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if _ollama_alive(timeout=1.0):
            print(f"[{ASSISTANT_NAME}] Ollama online.")
            return True
        time.sleep(0.5)
    print(f"[{ASSISTANT_NAME}] Ollama não respondeu em {wait_s}s — seguindo mesmo assim.")
    return False


def _free_port() -> int:
    forced = os.environ.get("JARVIS_PORT")
    if forced:
        return int(forced)
    # Porta conhecida sempre que der: é por ela que abrir o atalho de novo acha o JARVIS que já está rodando.
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", BACKGROUND_PORT))
            return BACKGROUND_PORT
        except OSError:
            pass
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


BACKGROUND_PORT = 8765


def _background_url() -> str | None:
    import urllib.request
    url = f"http://127.0.0.1:{BACKGROUND_PORT}/"
    try:
        with urllib.request.urlopen(url + "api/link/status", timeout=1) as r:
            return url if "enabled" in json.loads(r.read(100_000)) else None
    except (OSError, ValueError, TypeError):
        return None


def _open_in_app_window(url: str) -> bool:
    """Tenta abrir no Edge/Chrome em modo --app (sem chrome do navegador).

    No macOS prefere Safari: usa STT local da Apple (Opera/Firefox não suportam
    SpeechRecognition; Chrome/Edge dependem do serviço cloud do Google).
    """
    candidates: list[list[str]] = []

    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        edge_paths = [
            rf"{program_files}\Microsoft\Edge\Application\msedge.exe",
            rf"{program_files_x86}\Microsoft\Edge\Application\msedge.exe",
        ]
        chrome_paths = [
            rf"{program_files}\Google\Chrome\Application\chrome.exe",
            rf"{program_files_x86}\Google\Chrome\Application\chrome.exe",
            rf"{local}\Google\Chrome\Application\chrome.exe",
        ]
        for p in edge_paths + chrome_paths:
            if os.path.isfile(p):
                candidates.append([p, f"--app={url}", f"--window-size={WINDOW_WIDTH},{WINDOW_HEIGHT}"])
                break

    elif sys.platform == "darwin":
        # Override explícito tem prioridade
        preferred = os.environ.get("JARVIS_BROWSER", "").strip()
        order = [preferred] if preferred else ["Safari", "Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"]
        for app_name in order:
            if not app_name:
                continue
            app_path = f"/Applications/{app_name}.app"
            if os.path.isdir(app_path):
                candidates.append(["open", "-a", app_name, url])
                break

    # Fallback genérico (Linux ou tudo falhou)
    for browser in ("msedge", "chrome", "google-chrome", "chromium"):
        which = shutil.which(browser)
        if which:
            candidates.append([which, f"--app={url}", f"--window-size={WINDOW_WIDTH},{WINDOW_HEIGHT}"])
            break

    for cmd in candidates:
        try:
            subprocess.Popen(cmd)
            return True
        except Exception:
            continue
    return False


def _prewarm_tts() -> None:
    """Aquece o XTTS-v2 em background — modelo carrega na 1ª request sem isso.

    Sem prewarm, a primeira síntese trava o frontend por ~30s (carregando
    1.8 GB de pesos) e o usuário acha que JARVIS ficou mudo.
    """
    if tts_engine is None:
        return
    try:
        t0 = time.time()
        print(f"[{ASSISTANT_NAME}] aquecendo XTTS-v2 em background ...")
        tts_engine.ENGINE.warmup()
        print(f"[{ASSISTANT_NAME}] XTTS-v2 pronto em {time.time() - t0:.1f}s "
              f"(device={tts_engine.ENGINE.status['device']}).")
    except Exception as e:  # noqa: BLE001
        print(f"[{ASSISTANT_NAME}] prewarm TTS falhou: {e}")


def _prewarm_llm() -> None:
    """Carrega o modelo do Ollama na VRAM já na abertura e deixa o prompt de
    sistema + tools em cache — sem isso a primeira pergunta espera ~8 s."""
    try:
        t0 = time.time()
        warm = MEMORY.messages_for_model(SYSTEM_PROMPT) + [{"role": "user", "content": "ok"}]
        for _ in BRAIN._stream_chat(warm):  # mesmas opções das perguntas reais
            pass
        print(f"[{ASSISTANT_NAME}] modelo {BRAIN.model} carregado em {time.time() - t0:.1f}s.")
        if not LINK.modes.llm_allowed():  # entrou no modo jogo durante a carga
            LINK.core.llm_unload()
    except Exception as e:  # noqa: BLE001
        print(f"[{ASSISTANT_NAME}] prewarm do LLM falhou: {e}")


def main() -> int:
    # Já há um JARVIS em segundo plano (início com o Windows)? Abre a janela dele: um segundo
    # Core ficaria sem as portas do celular.
    if not os.environ.get("JARVIS_PORT"):
        running = _background_url()
        if running:
            print(f"[{ASSISTANT_NAME}] já está rodando em {running}")
            return 0 if _open_in_app_window(running) else 1

    # Garante que o Ollama está no ar antes de qualquer coisa
    _ensure_ollama_running()

    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True

    server_thread = threading.Thread(target=server.serve_forever, daemon=True, name="HttpServer")
    server_thread.start()

    # Aquece o TTS em paralelo — não bloqueia o boot do servidor.
    if os.environ.get("JARVIS_TTS_PREWARM", "1") != "0":
        threading.Thread(target=_prewarm_tts, daemon=True, name="TTSPrewarm").start()
    if os.environ.get("JARVIS_LLM_PREWARM", "1") != "0":
        threading.Thread(target=_prewarm_llm, daemon=True, name="LLMPrewarm").start()

    try:
        LINK.start()  # desligado por padrão; JARVIS_LINK=usb ou lan
    except Exception as e:  # noqa: BLE001 — o HUD desktop sobe mesmo se o Link falhar
        print(f"[{ASSISTANT_NAME}] JARVIS Link não iniciou: {e}")

    url = f"http://127.0.0.1:{port}/"
    print(f"[{ASSISTANT_NAME}] servidor iniciado em {url}")

    global _CLAP_WANTED
    if CLAP_ENABLED:
        _CLAP_WANTED = True
        _set_clap(LINK.modes.mode != "gaming")
        if _CLAP:
            print(f"[{ASSISTANT_NAME}] clap detector ativo (bata 2 palmas pra cumprimentar).")
        else:
            print(f"[{ASSISTANT_NAME}] sounddevice indisponível — clap detector desativado.")

    if os.environ.get("JARVIS_NO_BROWSER") == "1":
        print(f"[{ASSISTANT_NAME}] navegador desativado (JARVIS_NO_BROWSER=1).")
    elif not _open_in_app_window(url):
        # Último recurso: abre no navegador padrão
        import webbrowser
        webbrowser.open(url)
        print(f"[{ASSISTANT_NAME}] abriu no navegador padrão (Edge/Chrome em modo app indisponível).")

    print(f"[{ASSISTANT_NAME}] online. Ctrl+C pra encerrar.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n[{ASSISTANT_NAME}] encerrando...")
    finally:
        _set_clap(False)
        LINK.stop()
        if tts_engine:
            tts_engine.ENGINE.unload()
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
