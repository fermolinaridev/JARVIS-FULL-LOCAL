"""System Monitor (fase 5): coleta central e detalhada, compartilhada por todos os clientes.

Fontes, todas documentadas e sem drivers próprios:
- psutil: CPU total e por núcleo, RAM, discos (capacidade e leitura/escrita),
  rede e processos.
- nvidia-smi: GPU (link/gpu.py).
- LibreHardwareMonitor, OPCIONAL: o próprio LHM tem um "Remote Web Server" que
  serve `data.json`. Com JARVIS_LHM_URL=http://127.0.0.1:8085/data.json o JARVIS
  lê temperatura, potência e clock da CPU e a temperatura dos discos. Só aceita
  localhost. Sem ele, esses campos ficam nulos (nunca inventados).

Custos medidos neste PC: percorrer os processos leva ~0,4 s, então só acontece
quando alguém pede processos e no máximo a cada 5 s. O resto é barato e fica em
cache de 1 s para todos os consumidores.
"""
from __future__ import annotations

import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

Fetcher = Callable[[str], Any]


LHM_CONFIG = Path(__file__).resolve().parent.parent / "tools" / "lhm" / "LibreHardwareMonitor.config"
_lhm_auth: tuple[str, str] | None = None


def lhm_credentials(path: Path | None = None) -> tuple[str, str] | None:
    """Usuário e senha do servidor web do LHM em tools/lhm, ou None.

    A senha válida é o próprio texto do arquivo no momento em que o LHM abriu: ele
    aplica SHA-256 ao que lê e grava o hash ao fechar, então o valor muda a cada
    abertura. Por isso nunca é copiada para outro lugar, só relida (ver TELEMETRY.md).
    """
    try:
        kv = {e.get("key"): e.get("value") or "" for e in ET.parse(path or LHM_CONFIG).iter("add")}
    except (OSError, ET.ParseError):
        return None
    if kv.get("authenticationEnabled", "").lower() != "true" or not kv.get("authenticationPassword"):
        return None
    return kv.get("authenticationUserName", ""), kv["authenticationPassword"]


def _default_fetch(url: str) -> Any:
    """`url` já foi restrita a localhost por lhm_url(); a senha não sai do PC."""
    global _lhm_auth
    import requests
    r = requests.get(url, timeout=1.5, auth=_lhm_auth, allow_redirects=False)
    if r.status_code == 401:
        _lhm_auth = lhm_credentials()
        r = requests.get(url, timeout=1.5, auth=_lhm_auth, allow_redirects=False)
    r.raise_for_status()
    return r.json()


_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


def _value(text: Any) -> float | None:
    m = _NUM.search(str(text or ""))
    return float(m.group().replace(",", ".")) if m else None


def parse_lhm(tree: dict[str, Any]) -> dict[str, Any]:
    """Extrai do data.json do LibreHardwareMonitor só sensores de nome inequívoco.

    Folhas têm SensorId ("/intelcpu/0/temperature/0", "/nvme/0/temperature/0"),
    Type e Value ("45,0 °C"). O nome do disco é o do nó de hardware acima delas.
    """
    out: dict[str, Any] = {"cpu_temperature_c": None, "cpu_power_w": None, "cpu_clock_mhz": None,
                           "disk_temperatures": {}}
    core_clocks: list[float] = []

    def walk(node: dict[str, Any], hw_name: str) -> None:
        kids = node.get("Children") or []
        if str(node.get("ImageURL") or "").endswith(("cpu.png", "hdd.png", "nvme.png", "ssd.png")):
            hw_name = str(node.get("Text") or "")
        if kids:
            for k in kids:
                walk(k, hw_name)
            return
        sid = str(node.get("SensorId") or "")
        typ = str(node.get("Type") or "")
        text = str(node.get("Text") or "")
        v = _value(node.get("Value"))
        if v is None:
            return
        if sid.startswith(("/intelcpu/", "/amdcpu/")):
            if typ == "Temperature" and text in ("CPU Package", "Core (Tctl/Tdie)"):
                out["cpu_temperature_c"] = v
            elif typ == "Power" and text in ("CPU Package", "Package"):
                out["cpu_power_w"] = v
            elif typ == "Clock" and re.fullmatch(r"(CPU |P-)?Core #\d+", text):
                core_clocks.append(v)
        elif sid.startswith(("/nvme/", "/hdd/", "/ssd/")) and typ == "Temperature" and hw_name:
            out["disk_temperatures"].setdefault(hw_name, v)

    walk(tree, "")
    if core_clocks:
        out["cpu_clock_mhz"] = round(sum(core_clocks) / len(core_clocks))
    if not out["disk_temperatures"]:
        out["disk_temperatures"] = None
    return out


def win_process_table() -> list[tuple[int, str, int, float]] | None:
    """Todos os processos numa única chamada (NtQuerySystemInformation/SystemProcessInformation):
    (pid, nome, working set em bytes, tempo de CPU user+kernel em s). None fora do Windows x64 ou em erro.

    O psutil faz uma varredura completa do sistema para CADA processo protegido ao ler a memória
    (~3 ms cada, ~250 processos): isto custa ~1 ms no total.
    """
    import ctypes
    import struct
    import sys
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    ntdll = ctypes.WinDLL("ntdll")
    size = ctypes.c_ulong(1 << 20)
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        need = ctypes.c_ulong(0)
        st = ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(need)) & 0xFFFFFFFF
        if st == 0:
            break
        if st != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH: buffer pequeno, tenta maior
            return None
        size = ctypes.c_ulong(max(need.value, size.value) + (256 << 10))
    else:
        return None
    raw, out, off = buf.raw, [], 0
    while True:
        nxt, = struct.unpack_from("<I", raw, off)
        user, kernel = struct.unpack_from("<qq", raw, off + 40)
        name_len, _, name_ptr = struct.unpack_from("<HHxxxxQ", raw, off + 56)
        pid, = struct.unpack_from("<Q", raw, off + 80)
        ws, = struct.unpack_from("<Q", raw, off + 144)
        name = ctypes.wstring_at(name_ptr, name_len // 2) if name_ptr and name_len else ""
        out.append((pid, name, ws, (user + kernel) / 1e7))
        if not nxt:
            break
        off += nxt
    return out


class SystemSampler:
    def __init__(self, fetch: Fetcher | None = None) -> None:
        self.fetch = fetch or _default_fetch
        self._lock = threading.Lock()
        self._t = 0.0
        self._data: dict[str, Any] | None = None
        self._io_last: tuple[float, int, int] | None = None
        self._proc_t = 0.0
        self._procs: dict[str, list[dict[str, Any]]] | None = None
        self._procs_primed = False
        self._lhm_fail_until = 0.0

    @staticmethod
    def lhm_url() -> str | None:
        url = os.environ.get("JARVIS_LHM_URL", "").strip()
        if not url:
            return None
        u = urlparse(url)
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost"):
            return None  # nunca outro host: os dados são locais
        return url

    def _lhm(self) -> dict[str, Any] | None:
        url = self.lhm_url()
        if not url or time.monotonic() < self._lhm_fail_until:
            return None
        try:
            return parse_lhm(self.fetch(url))
        except Exception:  # noqa: BLE001
            self._lhm_fail_until = time.monotonic() + 30
            return None

    def _processes(self, psutil: Any) -> dict[str, list[dict[str, Any]]]:
        if self._procs is not None and time.monotonic() - self._proc_t < 5.0:
            return self._procs
        rows = []
        ncpu = psutil.cpu_count() or 1
        table = None
        try:
            table = win_process_table()
        except Exception:  # noqa: BLE001 - qualquer falha: volta ao psutil
            table = None
        if table is not None:
            now = time.monotonic()
            prev, prev_t = getattr(self, "_cpu_prev", {}), getattr(self, "_cpu_prev_t", 0.0)
            dt = now - prev_t if prev_t else 0.0
            cur = {}
            for pid, name, ws, cpu_s in table:
                if not pid or not name:
                    continue  # "System Idle Process"
                cur[(pid, name)] = cpu_s
                before = prev.get((pid, name))
                pct = 100.0 * (cpu_s - before) / dt / ncpu if dt > 0 and before is not None else 0.0
                rows.append({"pid": pid, "name": name[:40], "cpu_percent": round(max(pct, 0.0), 1),
                             "ram_mb": round(ws / 2**20)})
            self._cpu_prev, self._cpu_prev_t = cur, now
        for p in ([] if table is not None else psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"])):
            info = p.info
            if not info.get("pid") or not info.get("name"):
                continue  # "System Idle Process" e processos protegidos sem nome
            mem = info.get("memory_info")
            rows.append({"pid": info["pid"], "name": (info.get("name") or "?")[:40],
                         "cpu_percent": round((info.get("cpu_percent") or 0.0) / ncpu, 1),
                         "ram_mb": round(mem.rss / 2**20) if mem else None})
        self._procs = {
            "by_cpu": sorted(rows, key=lambda r: r["cpu_percent"], reverse=True)[:6],
            "by_ram": sorted(rows, key=lambda r: r["ram_mb"] or 0, reverse=True)[:6],
        }
        # A 1ª passada só prepara o cpu_percent de cada processo (sai tudo 0):
        # não guarda em cache, para a próxima já vir com valores reais.
        self._proc_t = time.monotonic() if self._procs_primed else 0.0
        self._procs_primed = True
        return self._procs

    def sample(self, processes: bool = False) -> dict[str, Any]:
        import psutil
        with self._lock:
            if self._data is None or time.monotonic() - self._t >= 1.0:
                self._data = self._collect(psutil)
                self._t = time.monotonic()
            data = dict(self._data)
            if processes:
                try:
                    data["processes"] = self._processes(psutil)
                except Exception:  # noqa: BLE001
                    data["processes"] = None
            return data

    def _collect(self, psutil: Any) -> dict[str, Any]:
        lhm = self._lhm() or {}
        per_core = psutil.cpu_percent(percpu=True)
        freq = psutil.cpu_freq()
        vm = psutil.virtual_memory()
        disks = []
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts or not part.fstype:
                continue
            try:
                u = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            disks.append({"mount": part.mountpoint, "fs": part.fstype, "total_gb": round(u.total / 1e9, 1),
                          "free_gb": round(u.free / 1e9, 1), "percent": u.percent})
        read_kbps = write_kbps = None
        try:
            io = psutil.disk_io_counters()
            now = time.monotonic()
            if io and self._io_last:
                dt = max(0.001, now - self._io_last[0])
                read_kbps = round(max(0, io.read_bytes - self._io_last[1]) / dt / 1024, 1)
                write_kbps = round(max(0, io.write_bytes - self._io_last[2]) / dt / 1024, 1)
            if io:
                self._io_last = (now, io.read_bytes, io.write_bytes)
        except Exception:  # noqa: BLE001
            pass
        return {
            "cpu": {
                "per_core_percent": [round(x) for x in per_core] if per_core else None,
                "physical_cores": psutil.cpu_count(logical=False),
                "base_mhz": round(freq.max) if freq and freq.max else None,
                # No Windows o psutil só sabe a frequência base: a atual vem do LHM.
                "clock_mhz": lhm.get("cpu_clock_mhz"),
                "temperature_c": lhm.get("cpu_temperature_c"),
                "power_w": lhm.get("cpu_power_w"),
            },
            "ram": {"available_gb": round(vm.available / 1e9, 1), "used_gb": round(vm.used / 1e9, 1),
                    "total_gb": round(vm.total / 1e9, 1), "percent": vm.percent},
            "disks": disks,
            "disk_io": {"read_kbps": read_kbps, "write_kbps": write_kbps,
                        "temperatures": lhm.get("disk_temperatures")},
            "sensors_provider": "librehardwaremonitor" if lhm else None,
        }
