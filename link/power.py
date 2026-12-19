"""Energia (fase 9): dados para o Wake-on-LAN feito pelo celular.

O Core não liga a si mesmo: ele informa ao aparelho pareado o MAC e a rede da
placa que está na LAN, e o celular guarda isso para mandar o Magic Packet pelo
Wi-Fi quando o PC estiver dormindo ou desligado. Requisitos de BIOS, placa de
rede e Windows estão em docs/WAKE_ON_LAN.md. Nada é exposto à internet.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any

_MAC = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_SKIP = ("loopback", "bluetooth", "vethernet", "virtual", "vmware", "virtualbox", "hyper-v", "tailscale", "zerotier",
         "wsl", "docker", "vpn", "tap", "tun")


def normalize_mac(mac: str) -> str | None:
    if not _MAC.match(mac or ""):
        return None
    norm = mac.replace("-", ":").upper()
    if norm in ("00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"):
        return None
    return norm


def lan_interface(addrs: dict[str, list[Any]] | None = None, stats: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Placa física ligada, com IPv4 privado (não link-local); Ethernet antes de Wi-Fi."""
    import psutil
    addrs = addrs if addrs is not None else psutil.net_if_addrs()
    stats = stats if stats is not None else psutil.net_if_stats()
    found = []
    for name, items in addrs.items():
        low = name.lower()
        st = stats.get(name)
        if any(k in low for k in _SKIP) or (st is not None and not st.isup):
            continue
        mac = next((normalize_mac(a.address) for a in items if a.family == psutil.AF_LINK), None)
        for a in items:
            if a.family != socket.AF_INET or not mac:
                continue
            try:
                ip = ipaddress.IPv4Address(a.address)
            except ValueError:
                continue
            if not ip.is_private or ip.is_link_local or ip.is_loopback:
                continue
            net = ipaddress.IPv4Network(f"{a.address}/{a.netmask}", strict=False) if a.netmask else None
            wired = "ethernet" in low or low.startswith(("eth", "en", "lan"))
            found.append({"interface": name, "mac": mac, "ip": a.address,
                          "broadcast": str(net.broadcast_address) if net else None,
                          "wired": wired, "speed_mbps": getattr(st, "speed", None) or None})
    found.sort(key=lambda x: (not x["wired"], x["interface"]))
    return found[0] if found else None


def _run(args: list[str], timeout: float = 6) -> tuple[int, str]:
    import subprocess
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=flags)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def _devices(out: str) -> list[str]:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return [] if not lines or lines[0].upper() in ("NONE", "NENHUM") else lines[:10]


_CACHE: dict[str, Any] = {"t": 0.0, "v": None}


def windows_wake_check(runner: Any = _run) -> dict[str, Any] | None:
    """Diagnóstico SÓ DE LEITURA do que o Windows permite (powercfg, registro). Cache de 10 min."""
    import sys
    import time
    if sys.platform != "win32":
        return None
    if _CACHE["v"] is not None and time.monotonic() - _CACHE["t"] < 600:
        return _CACHE["v"]
    _, armed = runner(["powercfg", "/devicequery", "wake_armed"])
    _, prog = runner(["powercfg", "/devicequery", "wake_programmable"])
    code, reg = runner(["reg", "query", r"HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Power",
                        "/v", "HiberbootEnabled"])
    fast = None
    m = re.search(r"HiberbootEnabled\s+REG_DWORD\s+0x([0-9a-fA-F]+)", reg) if code == 0 else None
    if m:
        fast = int(m.group(1), 16) != 0
    armed_l, prog_l = _devices(armed), _devices(prog)
    problems = []
    if not armed_l:
        problems.append("nenhum dispositivo está armado para acordar o PC (Gerenciador de Dispositivos → placa de "
                        "rede → Gerenciamento de energia → 'Permitir que este dispositivo ative o computador')")
    if not prog_l:
        problems.append("o driver atual da placa não oferece despertar: instale o driver do fabricante")
    if fast:
        problems.append("a inicialização rápida está ligada: o desligamento completo pode não acordar pela rede")
    v = {"wake_armed": armed_l, "wake_programmable": prog_l, "fast_startup": fast,
         "ready": bool(armed_l) and not fast, "problems": problems}
    _CACHE.update(t=time.monotonic(), v=v)
    return v


def power_info(check: bool = True) -> dict[str, Any]:
    lan = lan_interface()
    return {
        "ok": lan is not None, "hostname": socket.gethostname()[:40],
        "lan": lan,
        "wol": {"port": 9, "windows": windows_wake_check() if check else None,
                "notes": "a BIOS também precisa permitir (Power On by PCI-E, ErP desligado); ver docs/WAKE_ON_LAN.md"},
        "message": None if lan else "nenhuma placa de rede local ativa encontrada",
    }
