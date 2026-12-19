"""JARVIS AI Lab: custo das coletas do Core (fase 12).

Mede, no próprio PC, quanto cada coletor custa por chamada (tempo de parede e CPU
do processo) e quanto isso representa nas frequências usadas pelo app. Também
pode amostrar o processo do Core em execução (CPU e RAM) por alguns segundos.

    venv\\Scripts\\python.exe scripts\\bench_core.py
    venv\\Scripts\\python.exe scripts\\bench_core.py --iterations 30 --core-seconds 30

Os caches são desligados (ttl 0) para medir o custo real de cada coleta.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402

# frequência com que o app consulta cada coisa enquanto a página está visível (JarvisController.WATCH)
APP_INTERVAL_S = {"sistema detalhado + processos": 2.0, "GPU (nvidia-smi)": 1.0, "Dev Center (git)": 5.0,
                  "mídia (GSMTC)": 2.0, "energia / WoL": 600.0}


def measure(fn, n: int) -> dict:
    proc = psutil.Process()
    walls, cpus = [], []
    fn()  # aquecimento (primeira leitura de psutil, subida do PowerShell da mídia etc.)
    for _ in range(n):
        c0, w0 = proc.cpu_times(), time.perf_counter()
        fn()
        w1, c1 = time.perf_counter(), proc.cpu_times()
        walls.append((w1 - w0) * 1000)
        cpus.append(((c1.user - c0.user) + (c1.system - c0.system)) * 1000)
    walls.sort()
    return {"wall_ms_p50": round(statistics.median(walls), 1), "wall_ms_p95": round(walls[int(0.95 * (n - 1))], 1),
            "cpu_ms_mean": round(statistics.mean(cpus), 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iterations", type=int, default=20)
    ap.add_argument("--core-seconds", type=int, default=0, help="amostrar o processo do Core em execução")
    ap.add_argument("--out", default=str(ROOT / "research" / "results" / "bench_core.json"))
    a = ap.parse_args()

    from link.devcenter import DevCenter
    from link.gpu import GpuSampler
    from link.media import MediaSessions
    from link.power import power_info
    from link.sysmon import SystemSampler

    sampler = SystemSampler()
    gpu = GpuSampler(ttl=0)
    dev = DevCenter(None, publish=lambda *_: None)
    media = MediaSessions()

    def sysmon():
        sampler._data, sampler._proc_t = None, 0.0  # sem cache (1 s sistema, 5 s processos)
        sampler.sample(processes=True)

    def devc():
        dev._repos_t = 0.0
        dev.repos()

    def med():
        media._cache = None
        media.state()

    collectors = {"sistema detalhado + processos": sysmon, "GPU (nvidia-smi)": gpu.sample,
                  "Dev Center (git)": devc, "mídia (GSMTC)": med, "energia / WoL": lambda: power_info(check=False)}
    threads = psutil.cpu_count() or 1
    results = {}
    for name, fn in collectors.items():
        try:
            r = measure(fn, a.iterations)
        except Exception as e:  # noqa: BLE001
            results[name] = {"error": str(e)[:200]}
            continue
        every = APP_INTERVAL_S[name]
        # custo em segundo plano no intervalo do app: CPU do JARVIS / tempo, em % de UM núcleo e da CPU toda
        r["interval_s"] = every
        r["cpu_pct_one_core"] = round(100 * r["cpu_ms_mean"] / (every * 1000), 3)
        r["cpu_pct_total"] = round(r["cpu_pct_one_core"] / threads, 4)
        results[name] = r
        print(f"{name:32s} p50 {r['wall_ms_p50']:7.1f} ms  p95 {r['wall_ms_p95']:7.1f} ms  CPU {r['cpu_ms_mean']:6.2f} ms/chamada"
              f"  → a cada {every:g} s: {r['cpu_pct_one_core']:.3f}% de 1 núcleo")
    media.stop()

    core = None
    if a.core_seconds:
        cands = [p for p in psutil.process_iter(["name", "cmdline"])
                 if p.info["cmdline"] and any(x.endswith("main.py") for x in p.info["cmdline"]) and p.pid != os.getpid()]
        if cands:
            p = max(cands, key=lambda x: x.memory_info().rss)
            p.cpu_percent(None)
            samples = []
            for _ in range(a.core_seconds):
                time.sleep(1)
                samples.append(p.cpu_percent(None))
            core = {"pid": p.pid, "seconds": a.core_seconds, "cpu_pct_mean_one_core": round(statistics.mean(samples), 2),
                    "cpu_pct_max_one_core": round(max(samples), 1), "rss_mb": round(p.memory_info().rss / 1e6),
                    "threads": p.num_threads()}
            print("Core em execução:", json.dumps(core))
        else:
            print("Core em execução: não encontrado")

    out = {"when": time.strftime("%Y-%m-%d %H:%M"), "cpu_threads": threads, "iterations": a.iterations,
           "collectors": results, "core_process": core}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
