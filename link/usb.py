"""adb: encontrar o celular, manter o `adb reverse`, instalar o APK e diagnosticar.

O túnel faz 127.0.0.1:<phone_port> no celular chegar em 127.0.0.1:<pc_port> no PC.
Nunca sobrescreve uma regra que outro programa (ex.: PhoneBox) criou para a mesma
porta do celular: informa o conflito e deixa como está.

Uso como CLI (os scripts scripts/*android* chamam isto):
    python -m link.usb devices | connect | disconnect | diagnose | install APK
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_adb() -> str | None:
    env = os.environ.get("JARVIS_ADB")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("adb")
    if found:
        return found
    home = Path.home()
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(local, "Android", "Sdk", "platform-tools", "adb.exe"),
        r"C:\Program Files (x86)\Android\android-sdk\platform-tools\adb.exe",
        r"C:\Program Files\Android\android-sdk\platform-tools\adb.exe",
        str(home / "Library" / "Android" / "sdk" / "platform-tools" / "adb"),
        str(home / "Android" / "Sdk" / "platform-tools" / "adb"),
        "/opt/homebrew/bin/adb",
    ]
    candidates += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages",
                                         "Google.PlatformTools*", "platform-tools", "adb.exe"))
    return next((c for c in candidates if c and os.path.isfile(c)), None)


Runner = Callable[..., subprocess.CompletedProcess]


def _default_run(args: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          creationflags=_NO_WINDOW, encoding="utf-8", errors="replace")


class Adb:
    def __init__(self, path: str, run: Runner = _default_run) -> None:
        self.path, self._run = path, run

    def run(self, *args: str, serial: str | None = None, timeout: float = 15) -> subprocess.CompletedProcess:
        cmd = [self.path] + (["-s", serial] if serial else []) + list(args)
        return self._run(cmd, timeout=timeout)

    def devices(self) -> list[dict[str, Any]]:
        return parse_devices(self.run("devices", "-l").stdout)

    def reverse_list(self, serial: str) -> list[tuple[str, str]]:
        return parse_reverse_list(self.run("reverse", "--list", serial=serial).stdout)

    def getprop(self, serial: str, prop: str) -> str:
        return self.run("shell", "getprop", prop, serial=serial, timeout=10).stdout.strip()


def parse_devices(text: str) -> list[dict[str, Any]]:
    """Saída de `adb devices -l` → [{serial, state, model, ...}]."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("List of devices", "*")):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        dev: dict[str, Any] = {"serial": parts[0], "state": parts[1]}
        for kv in parts[2:]:
            if ":" in kv:
                k, v = kv.split(":", 1)
                dev[k] = v
        out.append(dev)
    return out


def parse_reverse_list(text: str) -> list[tuple[str, str]]:
    """Saída de `adb reverse --list` → [(remoto no celular, local no PC)]."""
    rules = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-2].startswith("tcp:") and parts[-1].startswith("tcp:"):
            rules.append((parts[-2], parts[-1]))
    return rules


def ensure_reverse(adb: Adb, serial: str, phone_port: int, pc_port: int) -> str:
    """'ok' (já estava), 'created', 'conflict:<destino>' ou 'error:<msg>'."""
    remote, local = f"tcp:{phone_port}", f"tcp:{pc_port}"
    try:
        for r, l in adb.reverse_list(serial):
            if r == remote:
                return "ok" if l == local else f"conflict:{l}"
        # --no-rebind: se outro programa criou a regra entre a leitura e agora, falha em vez de roubar.
        res = adb.run("reverse", "--no-rebind", remote, local, serial=serial)
        if res.returncode != 0:
            return "error:" + (res.stderr or res.stdout).strip()[:200]
        return "created"
    except (OSError, subprocess.SubprocessError) as e:
        return f"error:{e}"


def remove_reverse(adb: Adb, serial: str, phone_port: int, pc_port: int) -> bool:
    """Só remove a regra se for a nossa (mesmo destino)."""
    if (f"tcp:{phone_port}", f"tcp:{pc_port}") not in adb.reverse_list(serial):
        return False
    return adb.run("reverse", "--remove", f"tcp:{phone_port}", serial=serial).returncode == 0


def choose_device(devices: list[dict[str, Any]], serial: str | None) -> tuple[str | None, str]:
    """(serial escolhido, motivo). Com vários aparelhos e nenhum configurado, não escolhe."""
    ready = [d["serial"] for d in devices if d["state"] == "device"]
    if serial:
        return (serial, "configurado") if serial in ready else (None, f"{serial} não está pronto")
    if len(ready) == 1:
        return ready[0], "único aparelho"
    if not ready:
        unauthorized = [d["serial"] for d in devices if d["state"] == "unauthorized"]
        if unauthorized:
            return None, "aparelho aguardando 'Permitir depuração USB' na tela do celular"
        return None, "nenhum aparelho com depuração USB"
    return None, "vários aparelhos: defina JARVIS_LINK_SERIAL"


class AdbWatcher:
    """Reage a `adb track-devices` (sem polling): a cada mudança, refaz o túnel."""

    def __init__(self, pc_port: int, phone_port: int, serial: str | None = None,
                 log: Callable[[str], None] = print, adb_path: str | None = None) -> None:
        self.pc_port, self.phone_port, self.serial, self.log = pc_port, phone_port, serial, log
        self.adb_path = adb_path or find_adb()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"enabled": True, "adb": self.adb_path, "devices": [],
                                       "selected": None, "reverse": None, "reason": None, "error": None}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def _set(self, **kw: Any) -> None:
        with self._lock:
            changed = any(self._state.get(k) != v for k, v in kw.items())
            self._state.update(kw)
        if changed and ("reverse" in kw or "reason" in kw):
            s = self.status()
            self.log(f"usb: {s['selected'] or '-'} túnel={s['reverse']} ({s['reason']})")

    def start(self) -> None:
        if not self.adb_path:
            self._set(error="adb não encontrado (instale platform-tools ou defina JARVIS_ADB)")
            return
        threading.Thread(target=self._loop, daemon=True, name="AdbWatcher").start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def reconcile(self) -> None:
        adb = Adb(self.adb_path)  # type: ignore[arg-type]
        try:
            devices = adb.devices()
        except (OSError, subprocess.SubprocessError) as e:
            self._set(error=str(e))
            return
        chosen, reason = choose_device(devices, self.serial)
        state: dict[str, Any] = {"devices": [{"serial": d["serial"], "state": d["state"], "model": d.get("model")}
                                             for d in devices],
                                 "selected": chosen, "reason": reason, "error": None}
        state["reverse"] = ensure_reverse(adb, chosen, self.phone_port, self.pc_port) if chosen else None
        self._set(**state)

    def _loop(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            try:
                self._proc = subprocess.Popen([self.adb_path, "track-devices"], stdout=subprocess.PIPE,  # type: ignore[list-item]
                                              stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
                assert self._proc.stdout is not None
                while not self._stop.is_set():
                    chunk = self._proc.stdout.read1(4096)  # type: ignore[attr-defined]
                    if not chunk:
                        break
                    backoff = 2.0
                    time.sleep(0.5)  # o aparelho recém-conectado leva um instante para aceitar comandos
                    self.reconcile()
            except OSError as e:
                self._set(error=str(e))
            if self._stop.wait(backoff):
                break
            backoff = min(backoff * 2, 60.0)


# --- CLI ------------------------------------------------------------------------------

def _pin() -> str | None:
    root = Path(__file__).resolve().parent.parent
    cert = Path(os.environ.get("JARVIS_LINK_DATA", str(root / "link_data"))) / "link-cert.pem"
    if not cert.is_file():
        return None
    from .store import fingerprint_of
    return fingerprint_of(cert)


def _core_health(port: int, pin: str | None) -> str:
    """Testa o Core do lado do PC, com o mesmo pin que o celular usa."""
    import hashlib
    import http.client
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # a verificação é o pin abaixo, antes de enviar qualquer coisa
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=4)
    try:
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True)
        if pin and hashlib.sha256(der).hexdigest() != pin:
            return "ERRO: o certificado na porta não é o do JARVIS (pin diferente)"
        conn.request("GET", "/api/v1/health")
        r = conn.getresponse()
        return f"{r.status} {r.read().decode('utf-8', 'replace')}"
    except OSError as e:
        return f"sem resposta ({e})"
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m link.usb", description="JARVIS Link por USB (adb)")
    ap.add_argument("command", choices=["devices", "connect", "disconnect", "diagnose", "install"])
    ap.add_argument("apk", nargs="?", help="APK para 'install'")
    ap.add_argument("--serial", default=os.environ.get("JARVIS_LINK_SERIAL"))
    ap.add_argument("--pc-port", type=int, default=int(os.environ.get("JARVIS_LINK_USB_PORT", "8775")))
    ap.add_argument("--phone-port", type=int, default=None)
    a = ap.parse_args(argv)
    phone_port = a.phone_port or a.pc_port
    path = find_adb()
    if not path:
        print("adb não encontrado. Instale: winget install Google.PlatformTools  (ou defina JARVIS_ADB)")
        return 2
    adb = Adb(path)
    devices = adb.devices()
    if a.command == "devices":
        print(f"adb: {path}")
        for d in devices:
            print(f"  {d['serial']:<20} {d['state']:<13} {d.get('model', '')}")
        if not devices:
            print("  (nenhum) — ative Opções do desenvolvedor > Depuração USB no celular")
        return 0
    serial, reason = choose_device(devices, a.serial)
    if a.command == "diagnose":
        print(f"adb        : {path}")
        print(f"versão     : {adb.run('version').stdout.splitlines()[0] if devices is not None else '?'}")
        print(f"aparelhos  : {[(d['serial'], d['state'], d.get('model')) for d in devices] or 'nenhum'}")
        print(f"escolhido  : {serial or '-'} ({reason})")
        if serial:
            print(f"modelo     : {adb.getprop(serial, 'ro.product.model')}")
            print(f"android    : {adb.getprop(serial, 'ro.build.version.release')} "
                  f"(API {adb.getprop(serial, 'ro.build.version.sdk')})")
            print(f"abi        : {adb.getprop(serial, 'ro.product.cpu.abi')}")
            print(f"túneis     : {adb.reverse_list(serial) or 'nenhum'}")
            installed = adb.run("shell", "pm", "list", "packages", "net.jarvis.os", serial=serial).stdout.strip()
            print(f"app JARVIS : {'instalado' if installed else 'não instalado'}")
        pin = _pin()
        print(f"pin do PC  : {pin[:16] + '…' if pin else 'ainda não gerado (inicie com JARVIS_LINK=usb)'}")
        print(f"Core (PC)  : {_core_health(a.pc_port, pin)}")
        return 0
    if not serial:
        print(f"nenhum aparelho escolhido: {reason}")
        return 1
    if a.command == "connect":
        result = ensure_reverse(adb, serial, phone_port, a.pc_port)
        print(f"{serial}: celular 127.0.0.1:{phone_port} → PC 127.0.0.1:{a.pc_port}: {result}")
        return 0 if result in ("ok", "created") else 1
    if a.command == "disconnect":
        removed = remove_reverse(adb, serial, phone_port, a.pc_port)
        print("túnel removido" if removed else "nenhum túnel do JARVIS para remover")
        return 0
    if a.command == "install":
        if not a.apk or not os.path.isfile(a.apk):
            print("informe o caminho do APK")
            return 2
        # -r atualiza mantendo os dados; nunca desinstala nem faz downgrade.
        res = adb.run("install", "-r", a.apk, serial=serial, timeout=180)
        print((res.stdout + res.stderr).strip())
        return res.returncode
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
