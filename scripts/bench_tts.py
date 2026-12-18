"""Benchmark do TTS: uma configuração por processo, pra RAM/VRAM não se misturarem.

    python scripts/bench_tts.py --device cpu --threads 4
    python scripts/bench_tts.py --device cuda --out samples/testes/bench

Imprime um JSON. Com --out salva os WAVs pra comparação auditiva.
"""
import argparse
import io
import json
import os
import statistics
import sys
import threading
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PHRASES = {
    "curta": "Às suas ordens, Senhor.",
    "media": "Boa tarde, Senhor. Todos os sistemas estão operacionais.",
    "longa": ("O processador está em vinte por cento de uso e a memória tem espaço de sobra, "
              "então podemos continuar o trabalho sem nenhuma preocupação."),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", choices=("cpu", "cuda"), required=True)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--quant", choices=("off", "int8"), default="off")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--stream", action="store_true", help="mede também o 1º bloco de inference_stream")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    os.environ["JARVIS_TTS_DEVICE"] = args.device
    os.environ["JARVIS_TTS_CPU_THREADS"] = str(args.threads)

    os.environ["JARVIS_TTS_QUANT"] = args.quant

    import psutil
    import torch
    import tts_engine

    proc = psutil.Process()
    engine = tts_engine.ENGINE
    peak_rss = 0
    done = threading.Event()

    def watch() -> None:
        nonlocal peak_rss
        while not done.wait(0.1):
            peak_rss = max(peak_rss, proc.memory_info().rss)

    threading.Thread(target=watch, daemon=True).start()

    def speak(text: str) -> tuple[float, float, float, bytes]:
        """(segundos de geração, segundos de áudio, núcleos ocupados, wav)"""
        c0, t0 = proc.cpu_times(), time.perf_counter()
        data = engine.synthesize(text)
        dt = time.perf_counter() - t0
        c1 = proc.cpu_times()
        with wave.open(io.BytesIO(data)) as w:
            audio = w.getnframes() / w.getframerate()
        return dt, audio, (c1.user + c1.system - c0.user - c0.system) / dt, data

    t0 = time.perf_counter()
    with engine._lock:
        engine._ensure_loaded()
    result: dict = {"device": engine.status["device"], "threads": engine.status["cpu_threads"], "int8": engine.status["int8"],
                    "load_s": round(time.perf_counter() - t0, 1)}

    torch.manual_seed(0)
    result["first_after_load_s"] = round(speak(PHRASES["curta"])[0], 2)

    for name, text in PHRASES.items():
        runs = []
        for i in range(args.repeat):
            torch.manual_seed(i)  # amostragem do XTTS é aleatória; mesma semente por repetição
            runs.append(speak(text))
            if args.out:
                args.out.mkdir(parents=True, exist_ok=True)
                tag = f"{args.device}{args.threads if args.device == 'cpu' else ''}{'_int8' if args.quant == 'int8' else ''}"
                (args.out / f"{tag}_{name}_{i}.wav").write_bytes(runs[-1][3])
        result[name] = {
            "gen_s": [round(r[0], 2) for r in runs],
            "audio_s": [round(r[1], 2) for r in runs],
            "rtf": round(statistics.median(r[0] / r[1] for r in runs), 2),
            "cores": round(statistics.mean(r[2] for r in runs), 1),
        }

    if args.stream:
        model = engine._tts.synthesizer.tts_model
        latents = engine._clone_latents(tts_engine._resolve_sample())
        torch.manual_seed(0)
        t0 = time.perf_counter()
        try:
            with torch.inference_mode():
                chunks = model.inference_stream(tts_engine._clean_for_tts(PHRASES["longa"]), "pt", *latents)
                next(chunks)
            result["stream_first_chunk_s"] = round(time.perf_counter() - t0, 2)
        except Exception as e:  # noqa: BLE001
            result["stream_error"] = f"{type(e).__name__}: {e}"

    done.set()
    result["ram_gb"] = round(proc.memory_info().rss / 1024**3, 2)
    result["ram_peak_gb"] = round(peak_rss / 1024**3, 2)
    # Em CPU a CUDA nem deve ser inicializada neste processo.
    result["cuda_initialized"] = torch.cuda.is_initialized()
    result["vram_reserved_peak_gb"] = (
        round(torch.cuda.max_memory_reserved() / 1024**3, 2) if torch.cuda.is_initialized() else 0.0
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
