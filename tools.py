"""Módulo de Ação: ferramentas que JARVIS pode invocar via tool-calling."""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import psutil

from confirmation import ConfirmationStore

DANGEROUS_KEYWORDS = (
    "rm ", "rm -", "del ", "rmdir", "format ", "shutdown", "reboot",
    "mkfs", ":(){", "dd if=", "> /dev/", "diskpart", "fdisk",
    "taskkill", "kill -9",
)


# Memória e notas são injetadas pelo main.py via bind(). Antes as tools faziam
# `from main import MEMORY`: como o programa roda como __main__, isso executava
# o main.py de novo como um 2º módulo (~1 s na 1ª chamada) e criava uma SEGUNDA
# Memory — fatos salvos por `remember` não chegavam ao Brain até reiniciar.
_MEMORY: Any = None
_NOTES: Any = None


def bind(memory: Any, notes: Any) -> None:
    global _MEMORY, _NOTES
    _MEMORY, _NOTES = memory, notes


def _memory():
    if _MEMORY is None:
        raise RuntimeError("tools.bind() não foi chamado")
    return _MEMORY


def _notes():
    if _NOTES is None:
        raise RuntimeError("tools.bind() não foi chamado")
    return _NOTES


# Uso de CPU sem bloquear: média desde a amostra anterior, calculada aqui com
# psutil.cpu_times(). (psutil.cpu_percent(interval=None) guarda o estado POR
# THREAD e o servidor atende cada request numa thread nova — devolvia sempre 0.)
# Antes cada chamada dormia 0,4 s (interval=0.4). O HUD consulta a cada 2,5 s,
# então o valor está sempre fresco; amostras a menos de 0,5 s reusam a anterior.
_CPU_LOCK = threading.Lock()
_CPU: dict[str, float] = {"t": 0.0, "busy": 0.0, "total": 0.0, "value": 0.0}


def _cpu_percent() -> float:
    with _CPU_LOCK:
        now = time.monotonic()
        if now - _CPU["t"] >= 0.5:
            times = psutil.cpu_times()
            total = float(sum(times))
            busy = total - float(times.idle)
            if _CPU["total"] and total > _CPU["total"]:
                _CPU["value"] = round(100.0 * (busy - _CPU["busy"]) / (total - _CPU["total"]), 1)
            _CPU.update(t=now, busy=busy, total=total)
        return _CPU["value"]


_cpu_percent()  # primeira amostra só inicia a contagem


# --- Sistema -----------------------------------------------------------------

def get_system_status() -> dict[str, Any]:
    cpu_percent = _cpu_percent()
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    boot_time = datetime.fromtimestamp(psutil.boot_time())
    uptime = datetime.now() - boot_time
    return {
        "cpu_percent": cpu_percent,
        "cpu_count": psutil.cpu_count(),
        "ram_used_gb": round(mem.used / (1024 ** 3), 2),
        "ram_total_gb": round(mem.total / (1024 ** 3), 2),
        "ram_percent": mem.percent,
        "disk_used_gb": round(disk.used / (1024 ** 3), 2),
        "disk_total_gb": round(disk.total / (1024 ** 3), 2),
        "disk_percent": disk.percent,
        "uptime": str(uptime).split(".")[0],
        "platform": platform.system(),
        "platform_release": platform.release(),
    }


def list_processes(top_n: int = 10) -> list[dict[str, Any]]:
    procs: list[dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if not info.get("pid"):
            continue  # "System Idle Process" não é um processo de verdade
        # 2 casas bastam; os floats crus (4.818294872900608e-05) só gastam tokens
        info["cpu_percent"] = round(info.get("cpu_percent") or 0.0, 1)
        info["memory_percent"] = round(info.get("memory_percent") or 0.0, 2)
        procs.append(info)
    procs.sort(key=lambda x: x.get("cpu_percent") or 0, reverse=True)
    return procs[:max(1, min(top_n, 50))]


# Todo comando shell passa por confirmação do usuário no HUD, perigoso ou não:
# uma lista de palavras não pega `powershell -enc ...`, `ri -r`, etc. A lista
# acima só decide se o HUD mostra o aviso de "potencialmente destrutivo".
CONFIRMATIONS = ConfirmationStore()
MAX_COMMAND_CHARS = 2000


def execute_shell(command: str, timeout: int = 30) -> dict[str, Any]:
    if not isinstance(command, str) or not command.strip():
        return {"error": "comando vazio."}
    if len(command) > MAX_COMMAND_CHARS:
        return {"error": f"comando longo demais (máximo {MAX_COMMAND_CHARS} caracteres)."}
    try:
        timeout = max(1, min(int(timeout), 300))
    except (TypeError, ValueError):
        timeout = 30
    is_dangerous = any(kw in command.lower() for kw in DANGEROUS_KEYWORDS)

    outcome = CONFIRMATIONS.ask(command, timeout, is_dangerous)
    if outcome != "approved":
        reason = ("o usuário recusou este comando." if outcome == "denied"
                  else "o prazo de confirmação na tela venceu.")
        return {"command": command, "executed": False, "dangerous": is_dangerous,
                "error": f"NÃO executado: {reason}"}
    return _run_shell(command, timeout, is_dangerous)


def _run_shell(command: str, timeout: int, is_dangerous: bool) -> dict[str, Any]:
    """Executa de fato. Só execute_shell() chama, depois da confirmação."""
    try:
        result = subprocess.run(
            command, shell=True, capture_output=True, text=True, timeout=timeout,
        )
        return {
            "command": command,
            "exit_code": result.returncode,
            "stdout": (result.stdout or "")[-4000:],
            "stderr": (result.stderr or "")[-2000:],
            "dangerous": is_dangerous,
        }
    except subprocess.TimeoutExpired:
        return {"command": command, "error": f"timeout após {timeout}s.", "dangerous": is_dangerous}
    except Exception as e:
        return {"command": command, "error": str(e), "dangerous": is_dangerous}


def shutdown_pc() -> dict[str, Any]:
    """Desliga o computador, depois da confirmação do usuário na tela."""
    import power_off
    outcome = CONFIRMATIONS.ask("Desligar o computador", 0, kind="power")
    if outcome != "approved":
        return {"ok": False, "error": "NÃO desligado: " + (
            "o usuário recusou." if outcome == "denied" else "o prazo de confirmação na tela venceu.")}

    def run() -> None:
        try:
            power_off.shutdown_now()
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            print(f"[POWER] não desligou: {e}", flush=True)
    t = threading.Timer(6, run)  # tempo de o JARVIS responder
    t.daemon = True
    t.start()
    return {"ok": True}


def read_file(path: str, max_chars: int = 8000) -> dict[str, Any]:
    p = Path(path).expanduser()
    if p.resolve().is_relative_to(PLAYLISTS_FILE.parent.resolve()):
        return {"path": str(p), "error": "pasta com chaves e tokens do JARVIS: não pode ser lida por aqui."}
    if not p.exists():
        return {"path": str(p), "error": "arquivo não encontrado."}
    if not p.is_file():
        return {"path": str(p), "error": "caminho não é um arquivo."}
    try:
        content = p.read_text(encoding="utf-8", errors="replace")
        return {
            "path": str(p),
            "size_bytes": p.stat().st_size,
            "content": content[:max_chars],
            "truncated": len(content) > max_chars,
        }
    except Exception as e:
        return {"path": str(p), "error": str(e)}


def list_directory(path: str = ".") -> dict[str, Any]:
    p = Path(path).expanduser()
    if not p.exists():
        return {"path": str(p), "error": "caminho não existe."}
    if not p.is_dir():
        return {"path": str(p), "error": "caminho não é um diretório."}
    try:
        entries = []
        for child in sorted(p.iterdir()):
            try:
                entries.append({
                    "name": child.name,
                    "type": "dir" if child.is_dir() else "file",
                    "size": child.stat().st_size if child.is_file() else None,
                })
            except OSError:
                continue
        return {"path": str(p.resolve()), "count": len(entries), "entries": entries[:200]}
    except Exception as e:
        return {"path": str(p), "error": str(e)}


def get_current_time() -> dict[str, str]:
    now = datetime.now()
    weekdays = ["segunda-feira","terça-feira","quarta-feira","quinta-feira","sexta-feira","sábado","domingo"]
    return {
        "iso": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"),
        "weekday": weekdays[now.weekday()],
    }


# --- Clima ------------------------------------------------------------------

def get_weather(city: str = "", day: str = "") -> dict[str, Any]:
    from link.weather import shared
    return shared().spoken(str(city or ""), str(day or ""))


def hardware_status(measure: str, subject: str) -> dict[str, Any]:
    """Frase pronta dos sensores do PC. Só o atalho do brain chama: não está nos schemas do LLM."""
    from link.hardware import answer
    return answer(str(measure), str(subject))


def set_weather_city(city: str) -> dict[str, Any]:
    from link.weather import CityNotFound, shared
    try:
        p = shared().set_city(str(city))
    except CityNotFound:
        return {"ok": False, "text": f"Não encontrei a cidade {city}."}
    except Exception:  # noqa: BLE001
        return {"ok": False, "text": "Não consegui consultar o serviço de clima agora."}
    where = p["place"] + (f", {p['region']}" if p["region"] else "")
    return {"ok": True, "text": f"Clima definido para {where}.", **p}


# --- Memória ----------------------------------------------------------------

def remember(key: str, value: str) -> dict[str, Any]:
    _memory().remember(key, value)
    return {"ok": True, "key": key, "value": value}


def recall(key: str) -> dict[str, Any]:
    value = _memory().recall(key)
    if value is None:
        return {"found": False, "key": key}
    return {"found": True, "key": key, "value": value}


def list_facts() -> dict[str, Any]:
    return {"facts": _memory().all_facts()}


# --- Notas e agenda ---------------------------------------------------------

def add_note(text: str, title: str = "") -> dict[str, Any]:
    return _notes().add_note(text, title)


def list_notes(limit: int = 20) -> dict[str, Any]:
    return {"notes": _notes().list_notes(limit)}


def search_notes(query: str) -> dict[str, Any]:
    return {"matches": _notes().search_notes(query)}


def delete_note(note_id: str) -> dict[str, Any]:
    return {"ok": _notes().delete_note(note_id), "id": note_id}


def add_event(title: str, when: str, description: str = "") -> dict[str, Any]:
    return _notes().add_event(title, when, description)


def list_events(upcoming_only: bool = False) -> dict[str, Any]:
    return {"events": _notes().list_events(upcoming_only)}


def delete_event(event_id: str) -> dict[str, Any]:
    return {"ok": _notes().delete_event(event_id), "id": event_id}


# --- Apps, janelas, automação -----------------------------------------------

# Atalhos comuns no Windows. JARVIS tenta resolver pelo nome também.
WINDOWS_APP_ALIASES = {
    "bloco de notas": "notepad",
    "notepad": "notepad",
    "calculadora": "calc",
    "calc": "calc",
    "explorador": "explorer",
    "explorer": "explorer",
    "navegador": "msedge",
    "edge": "msedge",
    "chrome": "chrome",
    "firefox": "firefox",
    "terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "spotify": "spotify",
    "vscode": "code",
    "code": "code",
    "vs code": "code",
    "paint": "mspaint",
    "configurações": "ms-settings:",
    "settings": "ms-settings:",
}


# Caminho explícito só abre programas, pastas e documentos inertes. Scripts e
# instaladores (.bat, .ps1, .vbs, .msi, .reg...) equivalem a rodar um comando e
# têm de passar por execute_shell, que pede confirmação.
_OPENABLE_SUFFIXES = {
    ".exe", ".lnk", ".pdf", ".txt", ".md", ".png", ".jpg", ".jpeg", ".gif",
    ".mp3", ".wav", ".mp4", ".mkv", ".docx", ".xlsx", ".pptx",
}


def _fold(text: str) -> str:
    """Minúsculas e sem acento (o atalho de voz do brain.py já chega assim)."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).split())


def _app_paths_lookup(name: str) -> str | None:
    """Registro "App Paths": é onde o `start` do Windows acha chrome, firefox etc."""
    import winreg
    exe = name if name.lower().endswith(".exe") else name + ".exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            value = winreg.QueryValue(root, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}")
        except OSError:
            continue
        path = os.path.expandvars(value).strip().strip('"')
        if os.path.isfile(path):
            return path
    return None


_START_APPS: dict[str, Any] = {"t": 0.0, "apps": []}


def _start_menu_apps() -> list[tuple[str, str]]:
    """(nome, AppID) de tudo no menu Iniciar, inclusive apps da Store. Cache de 5 min."""
    if _START_APPS["apps"] and time.monotonic() - _START_APPS["t"] < 300:
        return _START_APPS["apps"]
    # Comando constante: nada do que o usuário/LLM escreveu entra aqui.
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name,AppID)")
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=15, creationflags=0x08000000,  # CREATE_NO_WINDOW
        ).stdout
        apps = [(a["Name"], a["AppID"]) for a in json.loads(out.decode("utf-8-sig"))]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return []
    _START_APPS.update(t=time.monotonic(), apps=apps)
    return apps


def _match_start_menu(name: str) -> str | None:
    wanted = _fold(name)
    apps = [(_fold(n), app_id) for n, app_id in _start_menu_apps()]
    for n, app_id in apps:
        if n == wanted:
            return app_id
    if len(wanted) < 3:
        return None
    words = wanted.split()
    partial = [
        (not n.startswith(wanted), len(n), app_id) for n, app_id in apps
        if all(re.search(rf"\b{re.escape(w)}", n) for w in words)
        and not re.search(r"\b(uninstall|desinstalar|remover)\b", n)
    ]
    return min(partial)[2] if partial else None


def _resolve_windows_app(name: str) -> str | None:
    """Traduz o pedido para um alvo que existe de verdade, ou None.

    Nenhum texto livre chega ao Windows: o retorno é sempre um arquivo
    existente, um AppID do menu Iniciar ou uma URI ms-settings validada."""
    if re.fullmatch(r"ms-settings:[a-zA-Z0-9-]*", name):
        return name
    if re.match(r"[a-zA-Z]:[\\/]", name):
        if ":" in name[2:]:
            return None  # fluxo alternativo do NTFS (arquivo.txt:outro.exe)
        p = Path(name)
        if p.is_dir() or (p.is_file() and p.suffix.lower() in _OPENABLE_SUFFIXES):
            return str(p)
        return None
    if re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        return None  # inválido em nome de programa; barra também UNC e outras URIs
    found = shutil.which(name) or _app_paths_lookup(name)
    if found:
        return os.path.abspath(found)
    app_id = _match_start_menu(name)
    return f"shell:AppsFolder\\{app_id}" if app_id else None


def _bring_to_front(name: str) -> None:
    """Traz a janela do app aberto. O Core roda em segundo plano e o Windows costuma segurar a troca de foco."""
    wanted = _fold(name)
    time.sleep(1.0)
    try:
        import pygetwindow as gw
        ours = [w for w in gw.getAllWindows() if w.visible and _fold(w.title).endswith(wanted)]
        current = _foreground_window()
        if not ours or (current and any(w._hWnd == current[0] for w in ours)):
            return
        win = min(ours, key=lambda w: len(w.title))
        # O Windows só aceita a troca de quem gerou a última entrada: VK_NONAME não digita nem aciona nada.
        u = _user32()
        u.keybd_event(0xFC, 0, 0, 0)
        u.keybd_event(0xFC, 0, _KEYEVENTF_KEYUP, 0)
        if win.isMinimized:
            win.restore()
        _restore_foreground(win._hWnd)
    except Exception:
        pass  # o app já foi aberto; a janela na frente é só conforto


def open_app(name: str) -> dict[str, Any]:
    """Abre um aplicativo pelo nome (alias, PATH ou menu Iniciar) ou caminho."""
    name = str(name).strip()
    if not name or len(name) > 260:
        return {"ok": False, "error": "nome de aplicativo inválido."}
    aliases = {_fold(k): v for k, v in WINDOWS_APP_ALIASES.items()}
    target = aliases.get(_fold(name), name)
    try:
        if platform.system() == "Windows":
            if target.lower().startswith(("http://", "https://")):
                return open_url(target)
            resolved = _resolve_windows_app(target)
            if resolved is None:
                return {"ok": False, "error": f"aplicativo '{name}' não encontrado.", "target": target}
            # ShellExecute, sem passar por cmd.exe: não há metacaractere a interpretar.
            os.startfile(resolved)
            _bring_to_front(name)
        else:
            subprocess.Popen([target])
        return {"ok": True, "opened": target}
    except Exception as e:
        return {"ok": False, "error": str(e), "target": target}


def list_windows() -> dict[str, Any]:
    """Lista janelas visíveis (título não-vazio)."""
    try:
        import pygetwindow as gw
    except ImportError:
        return {"error": "pygetwindow indisponível."}
    titles = [t for t in gw.getAllTitles() if t and t.strip()]
    return {"count": len(titles), "windows": titles[:60]}


def focus_window(title: str) -> dict[str, Any]:
    """Foca a primeira janela cujo título contém `title` (case-insensitive)."""
    try:
        import pygetwindow as gw
    except ImportError:
        return {"error": "pygetwindow indisponível."}
    matches = [w for w in gw.getAllWindows() if title.lower() in (w.title or "").lower() and w.title.strip()]
    if not matches:
        return {"ok": False, "error": f"nenhuma janela com '{title}' encontrada."}
    win = matches[0]
    try:
        if win.isMinimized:
            win.restore()
        win.activate()
        return {"ok": True, "title": win.title}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def close_window(title: str) -> dict[str, Any]:
    try:
        import pygetwindow as gw
    except ImportError:
        return {"error": "pygetwindow indisponível."}
    matches = [w for w in gw.getAllWindows() if title.lower() in (w.title or "").lower() and w.title.strip()]
    if not matches:
        return {"ok": False, "error": f"nenhuma janela com '{title}' encontrada."}
    try:
        matches[0].close()
        return {"ok": True, "title": matches[0].title}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def get_active_window() -> dict[str, Any]:
    try:
        import pygetwindow as gw
    except ImportError:
        return {"error": "pygetwindow indisponível."}
    try:
        win = gw.getActiveWindow()
        return {"title": win.title if win else None}
    except Exception as e:
        return {"error": str(e)}


# Teclado simulado consegue abrir um terminal (Win+R, menu Iniciar) e digitar um
# comando nele, o que contornaria a confirmação do execute_shell. Por isso tudo
# pede confirmação, menos estas teclas, que não escrevem, colam nem acionam nada.
_FREE_KEYS = {
    "esc", "escape", "space", "tab", "up", "down", "left", "right",
    "home", "end", "pageup", "pagedown", "pgup", "pgdn", "f11",
    "playpause", "nexttrack", "prevtrack", "volumeup", "volumedown", "volumemute",
}
_FREE_HOTKEYS = {
    ("alt", "tab"), ("ctrl", "tab"), ("ctrl", "c"), ("ctrl", "a"), ("win", "d"),
}


def _user32():
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = wintypes.HWND
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    return u


def _foreground_window() -> tuple[int, str] | None:
    """(handle, título) da janela em foco. None fora do Windows."""
    if platform.system() != "Windows":
        return None
    import ctypes
    u = _user32()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None
    buf = ctypes.create_unicode_buffer(200)
    u.GetWindowTextW(hwnd, buf, 200)
    return hwnd, buf.value


def _restore_foreground(hwnd: int) -> bool:
    """Devolve o foco a `hwnd` (o clique no HUD o tirou) e confere que voltou."""
    import ctypes
    u = _user32()
    current = u.GetForegroundWindow()
    if current != hwnd:
        # O Windows só deixa trocar o foco quem divide a fila de entrada com a
        # janela que o tem agora.
        me = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        other = u.GetWindowThreadProcessId(current, None) if current else 0
        attached = bool(other) and bool(u.AttachThreadInput(me, other, True))
        try:
            u.SetForegroundWindow(hwnd)
        finally:
            if attached:
                u.AttachThreadInput(me, other, False)
        time.sleep(0.2)
    return u.GetForegroundWindow() == hwnd


def _confirm_keyboard(what: str) -> str | None:
    """Pede confirmação pra digitar na janela em foco. Devolve o erro, ou None se pode."""
    window = _foreground_window()
    if window is None:
        return "NÃO executado: não foi possível identificar a janela em foco."
    hwnd, title = window
    title = " ".join(title.split()) or "(sem título)"
    outcome = CONFIRMATIONS.ask(f"Janela: {title}\n{what}", 0, kind="keyboard")
    if outcome == "denied":
        return "NÃO executado: o usuário recusou."
    if outcome != "approved":
        return "NÃO executado: o prazo de confirmação na tela venceu."
    if not _restore_foreground(hwnd):
        return "NÃO executado: a janela de destino perdeu o foco."
    return None


def type_text(text: str, interval: float = 0.02) -> dict[str, Any]:
    """Digita texto na janela ativa, depois da confirmação do usuário."""
    if not isinstance(text, str) or not text or len(text) > MAX_COMMAND_CHARS:
        return {"ok": False, "error": f"texto inválido (de 1 a {MAX_COMMAND_CHARS} caracteres)."}
    try:
        import pyautogui
    except ImportError:
        return {"error": "pyautogui indisponível."}
    error = _confirm_keyboard(f"Digitar: {text}")
    if error:
        return {"ok": False, "error": error}
    try:
        pyautogui.write(text, interval=interval)
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def press_key(key: str) -> dict[str, Any]:
    """Pressiona uma tecla (ex: 'enter', 'esc', 'win', 'space')."""
    return _press_keys([key])


def hotkey(*keys: str) -> dict[str, Any]:
    """Pressiona combinação de teclas (ex: hotkey('ctrl','c'))."""
    return _press_keys(list(keys))


def _press_keys(keys: list[str]) -> dict[str, Any]:
    if not keys or len(keys) > 5 or not all(isinstance(k, str) for k in keys):
        return {"ok": False, "error": "teclas inválidas."}
    # A partir daqui só vale o nome normalizado: é ele que se confere e se aperta.
    keys = [k.strip().lower() for k in keys]
    if not all(keys):
        return {"ok": False, "error": "teclas inválidas."}
    try:
        import pyautogui
    except ImportError:
        return {"error": "pyautogui indisponível."}
    free = keys[0] in _FREE_KEYS if len(keys) == 1 else tuple(keys) in _FREE_HOTKEYS
    if not free:
        error = _confirm_keyboard(f"Teclas: {' + '.join(keys)}")
        if error:
            return {"ok": False, "error": error}
    try:
        pyautogui.hotkey(*keys)
        return {"ok": True, "keys": keys}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def clipboard_get() -> dict[str, Any]:
    try:
        import pyperclip
        return {"text": pyperclip.paste()}
    except Exception as e:
        return {"error": str(e)}


def clipboard_set(text: str) -> dict[str, Any]:
    try:
        import pyperclip
        pyperclip.copy(text)
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def screenshot(path: str = "") -> dict[str, Any]:
    """Captura a tela. Salva em `path` (ou em ./screenshot_<ts>.png)."""
    try:
        import pyautogui
    except ImportError:
        return {"error": "pyautogui indisponível."}
    if not path:
        path = f"screenshot_{int(time.time())}.png"
    try:
        img = pyautogui.screenshot()
        img.save(path)
        return {"ok": True, "path": str(Path(path).resolve())}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# --- Web (URLs, YouTube, Spotify) -------------------------------------------

import webbrowser
import urllib.parse


def open_url(url: str) -> dict[str, Any]:
    """Abre uma URL no navegador padrão. Aceita 'youtube.com' sem protocolo."""
    if not url:
        return {"ok": False, "error": "url vazia"}
    u = url.strip()
    if not u.startswith(("http://", "https://", "spotify:", "mailto:", "ftp:")):
        u = "https://" + u
    try:
        webbrowser.open(u, new=2)
        return {"ok": True, "url": u}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def youtube(query: str = "") -> dict[str, Any]:
    """Abre o YouTube. Se `query` for dado, vai direto pra busca; senão abre a home."""
    if query:
        q = urllib.parse.quote_plus(query)
        url = f"https://www.youtube.com/results?search_query={q}"
    else:
        url = "https://www.youtube.com/"
    return open_url(url)


# Playlists do usuário: {"Nome falado": "ID do Spotify"}. Local e fora do Git.
PLAYLISTS_FILE = Path(os.environ.get("JARVIS_LINK_DATA") or Path(__file__).resolve().parent / "link_data") / "playlists.json"
_PLAYLIST_LINK = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z-]+/)?playlist/|spotify:playlist:)([A-Za-z0-9]{22})(?![A-Za-z0-9])")


def _load_playlists() -> dict[str, str]:
    try:
        data = json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9]{22}", v)}


def find_playlist(name: str) -> tuple[str, str] | None:
    """(nome, id) da playlist salva: nome igual ou, com duas palavras ou mais, a única que tenha todas elas."""
    wanted = _fold(name)
    saved = _load_playlists()
    for n, pid in saved.items():
        if _fold(n) == wanted:
            return n, pid
    words = set(wanted.split())
    hits = [(n, pid) for n, pid in saved.items() if len(words) > 1 and words <= set(_fold(n).split())]
    return hits[0] if len(hits) == 1 else None


def save_playlist(name: str) -> dict[str, Any]:
    """Guarda a playlist cujo link do Spotify está na área de transferência."""
    name = " ".join(str(name).split())[:80]
    m = _PLAYLIST_LINK.search(str(clipboard_get().get("text") or ""))
    if not name or not m:
        return {"ok": False, "error": "copie antes o link da playlist no Spotify (Compartilhar > Copiar link)."}
    data = {n: pid for n, pid in _load_playlists().items() if _fold(n) != _fold(name)}
    data[name] = m.group(1)
    try:
        PLAYLISTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PLAYLISTS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, PLAYLISTS_FILE)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "playlist": name}


def spotify(query: str = "") -> dict[str, Any]:
    """Abre o Spotify (app desktop via URI; web player se não houver).
    `query` com o nome de uma playlist salva abre a própria playlist; outro texto faz a busca; vazio abre a home.

    Só abre: o Spotify proíbe comandar a reprodução por voz pela API dele, então o play é do usuário."""
    found = find_playlist(query) if query else None
    if found:
        name, pid = found
        try:
            os.startfile(f"spotify:playlist:{pid}")
            return {"ok": True, "via": "app", "playlist": name, "playing": False}
        except (OSError, AttributeError):
            return {**open_url(f"https://open.spotify.com/playlist/{pid}"), "playlist": name, "playing": False}
    # 1) Tenta o app desktop via protocolo spotify:
    try:
        if query:
            # sem codificar, o Spotify só lê até o primeiro espaço
            os.startfile("spotify:search:" + urllib.parse.quote(query, safe=""))
        else:
            os.startfile("spotify:")
        return {"ok": True, "via": "app", "query": query or None}
    except (OSError, FileNotFoundError, AttributeError):
        pass
    # 2) Fallback: web player
    if query:
        q = urllib.parse.quote_plus(query)
        return open_url(f"https://open.spotify.com/search/{q}")
    return open_url("https://open.spotify.com/")


# --- Volume e mídia ---------------------------------------------------------

# VK codes do Windows pra teclas de mídia. Funcionam em qualquer player ativo.
_VK = {
    "vol_up":   0xAF,
    "vol_down": 0xAE,
    "vol_mute": 0xAD,
    "play":     0xB3,  # VK_MEDIA_PLAY_PAUSE
    "next":     0xB0,
    "prev":     0xB1,
    "stop":     0xB2,
}
_KEYEVENTF_KEYUP = 0x0002


def _press_media(key: str, presses: int = 1) -> bool:
    """Tenta enviar via Win32 API (mais confiável); fallback pyautogui."""
    if platform.system() == "Windows":
        try:
            import ctypes
            vk = _VK.get(key)
            if vk is None:
                return False
            for _ in range(max(1, int(presses))):
                ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                ctypes.windll.user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
                time.sleep(0.03)
            return True
        except Exception:
            pass
    # Fallback: pyautogui
    try:
        import pyautogui
        alias = {
            "vol_up": "volumeup", "vol_down": "volumedown", "vol_mute": "volumemute",
            "play": "playpause", "next": "nexttrack", "prev": "prevtrack", "stop": "stop",
        }.get(key)
        if not alias:
            return False
        pyautogui.press(alias, presses=max(1, int(presses)))
        return True
    except Exception:
        return False


def volume_up(steps: int = 4) -> dict[str, Any]:
    """Aumenta o volume do sistema. Cada step ≈ 2%."""
    steps = max(1, min(int(steps), 25))
    ok = _press_media("vol_up", steps)
    return {"ok": ok, "steps": steps}


def volume_down(steps: int = 4) -> dict[str, Any]:
    """Diminui o volume do sistema. Cada step ≈ 2%."""
    steps = max(1, min(int(steps), 25))
    ok = _press_media("vol_down", steps)
    return {"ok": ok, "steps": steps}


def volume_mute() -> dict[str, Any]:
    """Alterna mudo do sistema."""
    ok = _press_media("vol_mute", 1)
    return {"ok": ok}


def volume_set(percent: int) -> dict[str, Any]:
    """Define volume absoluto (0-100). Usa pycaw se disponível; senão aproxima por steps."""
    percent = max(0, min(int(percent), 100))
    from link.audio import set_volume
    if set_volume(percent) is not None:
        return {"ok": True, "percent": percent, "via": "core-audio"}
    # 1) Tenta pycaw (preciso)
    try:
        from ctypes import cast, POINTER
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume  # type: ignore
        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol = cast(interface, POINTER(IAudioEndpointVolume))
        vol.SetMasterVolumeLevelScalar(percent / 100.0, None)
        return {"ok": True, "percent": percent, "via": "pycaw"}
    except Exception:
        pass
    # 2) Fallback aproximado: zera e sobe N steps (~2% cada)
    _press_media("vol_down", 50)  # zera
    _press_media("vol_up", percent // 2)
    return {"ok": True, "percent_approx": percent, "via": "steps"}


def media_play_pause() -> dict[str, Any]:
    """Play/pause do player ativo (Spotify, YouTube, mídia do Windows)."""
    return {"ok": _press_media("play", 1)}


def media_next() -> dict[str, Any]:
    """Próxima faixa do player ativo."""
    return {"ok": _press_media("next", 1)}


def media_prev() -> dict[str, Any]:
    """Faixa anterior do player ativo."""
    return {"ok": _press_media("prev", 1)}


def media_stop() -> dict[str, Any]:
    """Para a reprodução."""
    return {"ok": _press_media("stop", 1)}


# --- Schemas para tool-calling ----------------------------------------------

def _fn(name: str, desc: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props or {},
                "required": required or [],
            },
        },
    }


TOOL_SCHEMAS: list[dict[str, Any]] = [
    _fn("get_system_status", "Status do sistema: CPU, RAM, disco, uptime."),
    _fn("list_processes", "Processos mais ativos por CPU.",
        {"top_n": {"type": "integer", "default": 10}}),
    _fn("execute_shell", "Executa um comando shell. O sistema pede a confirmação do usuário na tela antes de rodar.",
        {"command": {"type": "string"}, "timeout": {"type": "integer", "default": 30}}, ["command"]),
    _fn("shutdown_pc", "Desliga o computador. Só quando o usuário pedir. O sistema pede a confirmação dele na tela."),
    _fn("read_file", "Lê o conteúdo (texto) de um arquivo.",
        {"path": {"type": "string"}}, ["path"]),
    _fn("list_directory", "Lista o conteúdo de um diretório.",
        {"path": {"type": "string", "default": "."}}),
    _fn("get_current_time", "Data e hora atuais."),
    _fn("get_weather", "Clima atual e previsão de até 7 dias de qualquer cidade. Sem `city`, usa a cidade do usuário.",
        {"city": {"type": "string", "description": "Cidade, com estado ou país se souber (ex: 'Santos, SP')"},
         "day": {"type": "string", "description": "hoje, amanhã, depois de amanhã ou dia da semana"}}),
    _fn("set_weather_city", "Troca a cidade padrão do clima. Só quando o usuário pedir para mudar.",
        {"city": {"type": "string"}}, ["city"]),
    _fn("remember", "Armazena um fato persistente sobre o usuário.",
        {"key": {"type": "string"}, "value": {"type": "string"}}, ["key", "value"]),
    _fn("recall", "Recupera um fato pela chave.",
        {"key": {"type": "string"}}, ["key"]),
    _fn("list_facts", "Lista todos os fatos lembrados."),

    _fn("add_note", "Cria uma nota livre na agenda do usuário.",
        {"text": {"type": "string"}, "title": {"type": "string"}}, ["text"]),
    _fn("list_notes", "Lista as notas mais recentes.",
        {"limit": {"type": "integer", "default": 20}}),
    _fn("search_notes", "Busca notas por termo.",
        {"query": {"type": "string"}}, ["query"]),
    _fn("delete_note", "Apaga uma nota pelo id.",
        {"note_id": {"type": "string"}}, ["note_id"]),
    _fn("add_event", "Adiciona um compromisso à agenda. `when` em ISO (YYYY-MM-DDTHH:MM).",
        {"title": {"type": "string"}, "when": {"type": "string"}, "description": {"type": "string"}}, ["title", "when"]),
    _fn("list_events", "Lista compromissos.",
        {"upcoming_only": {"type": "boolean", "default": False}}),
    _fn("delete_event", "Apaga um compromisso pelo id.",
        {"event_id": {"type": "string"}}, ["event_id"]),

    _fn("open_app", "Abre um aplicativo pelo nome (notepad, calc, chrome, spotify, code, etc.) ou caminho.",
        {"name": {"type": "string"}}, ["name"]),
    _fn("list_windows", "Lista janelas abertas (títulos)."),
    _fn("focus_window", "Foca a primeira janela cujo título contenha o termo.",
        {"title": {"type": "string"}}, ["title"]),
    _fn("close_window", "Fecha a primeira janela cujo título contenha o termo.",
        {"title": {"type": "string"}}, ["title"]),
    _fn("get_active_window", "Retorna o título da janela em foco."),

    _fn("type_text", "Digita texto na janela ativa. O sistema pede a confirmação do usuário na tela.",
        {"text": {"type": "string"}, "interval": {"type": "number", "default": 0.02}}, ["text"]),
    _fn("press_key", "Pressiona uma tecla (enter, esc, space, win, f5, ...).",
        {"key": {"type": "string"}}, ["key"]),
    _fn("hotkey", "Combinação de teclas. Passe a lista em `keys`, ex: ['ctrl','c'].",
        {"keys": {"type": "array", "items": {"type": "string"}}}, ["keys"]),
    _fn("clipboard_get", "Lê o texto atual do clipboard."),
    _fn("clipboard_set", "Define o texto do clipboard.",
        {"text": {"type": "string"}}, ["text"]),
    _fn("screenshot", "Captura a tela atual.",
        {"path": {"type": "string", "default": ""}}),

    # Web
    _fn("open_url", "Abre uma URL no navegador padrão (aceita 'youtube.com' sem protocolo).",
        {"url": {"type": "string"}}, ["url"]),
    _fn("youtube", "Abre o YouTube. Use `query` pra buscar um vídeo (ex: 'AC/DC Thunderstruck'). Sem query, abre a home.",
        {"query": {"type": "string"}}),
    _fn("spotify", "Abre o Spotify; não começa a tocar. Use `query` com o nome completo da playlist, música, álbum ou artista. Sem query, abre o app.",
        {"query": {"type": "string"}}),

    # Volume e mídia
    _fn("volume_up", "Aumenta o volume do sistema. Cada step ≈ 2%. Padrão: 4 steps.",
        {"steps": {"type": "integer", "default": 4}}),
    _fn("volume_down", "Diminui o volume do sistema. Cada step ≈ 2%. Padrão: 4 steps.",
        {"steps": {"type": "integer", "default": 4}}),
    _fn("volume_mute", "Alterna mudo do sistema."),
    _fn("volume_set", "Define o volume absoluto, de 0 a 100.",
        {"percent": {"type": "integer"}}, ["percent"]),
    _fn("media_play_pause", "Play/pause da mídia ativa (Spotify, YouTube, qualquer player)."),
    _fn("media_next", "Próxima faixa da mídia ativa."),
    _fn("media_prev", "Faixa anterior da mídia ativa."),
    _fn("media_stop", "Para a reprodução da mídia ativa."),
]


def _hotkey_dispatch(keys=None, **rest):
    if keys is None:
        keys = list(rest.values())
    if isinstance(keys, str):
        keys = keys.split("+")  # "ctrl+c"
    return hotkey(*keys)


TOOL_REGISTRY: dict[str, Callable[..., Any]] = {
    "get_system_status": get_system_status,
    "list_processes": list_processes,
    "execute_shell": execute_shell,
    "shutdown_pc": shutdown_pc,
    "read_file": read_file,
    "list_directory": list_directory,
    "get_current_time": get_current_time,
    "get_weather": get_weather,
    "set_weather_city": set_weather_city,
    "hardware_status": hardware_status,
    "remember": remember,
    "recall": recall,
    "list_facts": list_facts,
    "add_note": add_note,
    "list_notes": list_notes,
    "search_notes": search_notes,
    "delete_note": delete_note,
    "add_event": add_event,
    "list_events": list_events,
    "delete_event": delete_event,
    "open_app": open_app,
    "list_windows": list_windows,
    "focus_window": focus_window,
    "close_window": close_window,
    "get_active_window": get_active_window,
    "type_text": type_text,
    "press_key": press_key,
    "hotkey": _hotkey_dispatch,
    "clipboard_get": clipboard_get,
    "clipboard_set": clipboard_set,
    "screenshot": screenshot,
    # Web
    "open_url": open_url,
    "youtube": youtube,
    "spotify": spotify,
    "save_playlist": save_playlist,
    # Volume e mídia
    "volume_up": volume_up,
    "volume_down": volume_down,
    "volume_mute": volume_mute,
    "volume_set": volume_set,
    "media_play_pause": media_play_pause,
    "media_next": media_next,
    "media_prev": media_prev,
    "media_stop": media_stop,
}


# Sinônimos de parâmetros — modelos pequenos (qwen3.5:4b) às vezes inventam.
# Mapeia 'nome inventado pelo modelo' -> 'nome real do parâmetro'.
PARAM_ALIASES: dict[str, list[str]] = {
    "name":     ["app", "application", "program", "alias", "target", "appname"],
    "title":    ["window", "window_title", "windowname", "name"],
    "path":     ["file", "filename", "filepath", "file_path"],
    "text":     ["message", "string", "content", "input"],
    "term":     ["query", "search", "keyword", "q"],
    "key":      ["keyname", "button"],
    "keys":     ["combo", "combination", "shortcut"],
    "command":  ["cmd", "shell", "exec"],
    "fact":     ["info", "value", "memory"],
    "title_substring": ["title", "name", "substring"],
    "id":       ["uuid", "note_id", "event_id"],
    "when":     ["date", "time", "datetime", "data"],
    "what":     ["title", "subject", "event"],
}


def _normalize_args(fn, args: dict[str, Any]) -> dict[str, Any]:
    """Reescreve args com nomes sinônimos pra os nomes reais do parâmetro,
    e descarta kwargs desconhecidos pra não quebrar."""
    import inspect
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return args or {}
    params = sig.parameters
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    valid_names = {n for n, p in params.items() if p.kind != inspect.Parameter.VAR_KEYWORD}

    out: dict[str, Any] = {}
    leftovers: dict[str, Any] = {}
    for k, v in (args or {}).items():
        if k in valid_names:
            out[k] = v
            continue
        # Tenta achar o parâmetro real cujo apelido bate com k
        remapped = None
        for real, aliases in PARAM_ALIASES.items():
            if real in valid_names and k in aliases:
                remapped = real
                break
        if remapped and remapped not in out:
            out[remapped] = v
        else:
            leftovers[k] = v

    # Se sobrou exatamente 1 valor leftover e exatamente 1 parâmetro obrigatório
    # ainda não preenchido, joga ele lá (último recurso)
    required_missing = [
        n for n, p in params.items()
        if n not in out
        and p.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
        and p.default is inspect.Parameter.empty
    ]
    if len(leftovers) == 1 and len(required_missing) == 1:
        out[required_missing[0]] = next(iter(leftovers.values()))
    elif accepts_kwargs:
        out.update(leftovers)
    # caso contrário, descarta silenciosamente os leftovers (vale mais executar
    # com defaults do que quebrar a turn inteira)

    return out


# Estas poderiam "apertar" o botão de confirmar no lugar do usuário.
_KEYBOARD_TOOLS = {"type_text", "press_key", "hotkey"}


# Política de ferramentas da origem do turno (ex.: um celular pareado pelo JARVIS
# Link). None = HUD local, sem restrição além das confirmações. É um ContextVar:
# vale só na thread do turno que a definiu, e o LLM não tem como alterá-la.
_TOOL_POLICY: contextvars.ContextVar[Callable[[str, dict[str, Any]], str | None] | None] = \
    contextvars.ContextVar("jarvis_tool_policy", default=None)


@contextlib.contextmanager
def tool_policy(policy: Callable[[str, dict[str, Any]], str | None]):
    """Restringe as ferramentas dentro do bloco. `policy(nome, args)` devolve o
    motivo da recusa, ou None para permitir."""
    token = _TOOL_POLICY.set(policy)
    try:
        yield
    finally:
        _TOOL_POLICY.reset(token)


def call_tool(name: str, args: dict[str, Any]) -> str:
    fn = TOOL_REGISTRY.get(name)
    if fn is None:
        return json.dumps({"error": f"ferramenta desconhecida: {name}"}, ensure_ascii=False)
    policy = _TOOL_POLICY.get()
    if policy is not None:
        # Decide sobre os argumentos já normalizados: são eles que a ferramenta recebe.
        refusal = policy(name, _normalize_args(fn, args or {}))
        if refusal:
            return json.dumps({"ok": False, "error": f"não permitido: {refusal}"}, ensure_ascii=False)
    if name in _KEYBOARD_TOOLS and CONFIRMATIONS.pending():
        return json.dumps(
            {"error": "teclado simulado bloqueado: há uma confirmação pendente na tela."},
            ensure_ascii=False,
        )
    norm_args = _normalize_args(fn, args or {})
    try:
        result = fn(**norm_args)
    except TypeError as e:
        return json.dumps(
            {"error": f"argumentos inválidos: {e}", "received": list((args or {}).keys()), "normalized": list(norm_args.keys())},
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False, default=str)
