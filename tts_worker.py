"""Processo separado da voz (XTTS-v2). Quem o controla é tts_proxy.py.

Torch e Coqui ocupam cerca de 2 GB de RAM e mantêm um contexto CUDA que só some quando o
processo termina. Por isso eles vivem aqui, fora do Core: no modo jogo basta encerrar este processo.

Protocolo: uma linha JSON por pedido no stdin; no stdout, uma linha JSON e, se `size` > 0, os bytes do WAV.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading


def main() -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # o Coqui escreve no stdout: vai para o log, não para o protocolo
    # A leitura fica num descritor próprio e o stdin vira NUL. No Windows, uma leitura pendente no stdin
    # trava qualquer DLL que consulte esse handle ao carregar (o torch parava no import, para sempre).
    inp = os.fdopen(os.dup(0), "rb")
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        k32 = ctypes.WinDLL("kernel32")
        k32.SetStdHandle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
        k32.SetStdHandle(ctypes.c_ulong(-10).value, msvcrt.get_osfhandle(0))
    jobs: "queue.Queue[dict]" = queue.Queue()

    def reader() -> None:
        for line in inp:
            jobs.put(json.loads(line))
        os._exit(0)  # o Core fechou (ou caiu): não sobra processo com a placa ocupada

    threading.Thread(target=reader, daemon=True).start()
    import tts_engine
    while True:
        job = jobs.get()
        data, error = b"", None
        try:
            if job["cmd"] == "synthesize":
                data = tts_engine.ENGINE.synthesize(job["text"], language=job["language"])
            else:
                tts_engine.ENGINE.warmup()
        except Exception as e:  # noqa: BLE001 - o erro volta para quem pediu
            error = str(e) or type(e).__name__
        head = {"error": error, "size": len(data), "status": tts_engine.ENGINE.status}
        out.write(json.dumps(head).encode() + b"\n" + data)
        out.flush()


if __name__ == "__main__":
    main()
