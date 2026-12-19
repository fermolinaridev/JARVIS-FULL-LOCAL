"""Modo jogo leve: voz em processo separado, ponte de mídia parada e Core sem bibliotecas pesadas.

    python -m unittest tests.test_light_mode
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import unittest
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tts_proxy  # noqa: E402
from audio_listener import ClapListener  # noqa: E402
from link.media import MediaSessions  # noqa: E402

FAKE = r'''
import json, sys, time
for line in sys.stdin:
    job = json.loads(line)
    if job.get("text") == "lento": time.sleep(60)
    err = "falhou" if job.get("text") == "erro" else None
    data = b"" if err or job["cmd"] == "warmup" else b"RIFF\n\x00" + job["text"].encode()
    sys.stdout.buffer.write(json.dumps({"error": err, "size": len(data), "status": {"loaded": True, "device": "x"}}).encode() + b"\n" + data)
    sys.stdout.buffer.flush()
'''


class VoiceProcessTest(unittest.TestCase):
    def setUp(self):
        self.procs = []
        self.voice = tts_proxy.VoiceProcess(spawn=self.spawn)
        self.addCleanup(self.clean)

    def spawn(self):
        p = subprocess.Popen([sys.executable, "-u", "-c", FAKE], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.procs.append(p)
        return p

    def clean(self):
        for p in self.procs:
            p.kill()
            p.wait()
            p.stdin.close()
            p.stdout.close()

    def test_speaks_unloads_and_comes_back(self):
        self.assertFalse(self.voice.loaded)
        self.assertEqual(self.voice.synthesize("olá"), b"RIFF\n\x00" + "olá".encode())
        self.assertTrue(self.voice.loaded)
        self.assertTrue(self.voice.unload())
        self.assertIsNotNone(self.procs[0].poll())     # o processo acabou: RAM e VRAM devolvidas
        self.assertFalse(self.voice.loaded)
        self.assertFalse(self.voice.unload())
        self.voice.warmup()
        self.assertEqual(len(self.procs), 2)

    def test_error_keeps_the_process(self):
        with self.assertRaisesRegex(RuntimeError, "falhou"):
            self.voice.synthesize("erro")
        self.voice.synthesize("ok")
        self.assertEqual(len(self.procs), 1)

    def test_game_mode_interrupts_and_blocks(self):
        errors = []

        def speak():
            try:
                self.voice.synthesize("lento")
            except RuntimeError as e:
                errors.append(str(e))
        t = threading.Thread(target=speak)
        t.start()
        while not self.procs:
            time.sleep(0.01)
        self.voice.block(True)                          # não espera a fala acabar
        t.join(5)
        self.assertEqual(errors, ["a voz foi interrompida"])
        with self.assertRaisesRegex(RuntimeError, "modo jogo"):
            self.voice.synthesize("oi")
        self.assertEqual(len(self.procs), 1)
        self.voice.block(False)
        self.voice.synthesize("oi")


class RealWorkerTest(unittest.TestCase):
    def test_protocol_with_the_real_worker(self):
        # provedor inválido: o tts_worker.py de verdade responde sem carregar o modelo
        with mock.patch.dict(os.environ, {"JARVIS_TTS_PROVIDER": "inexistente"}):
            voice = tts_proxy.VoiceProcess()
            self.addCleanup(voice.unload)
            with self.assertRaisesRegex(RuntimeError, "JARVIS_TTS_PROVIDER"):
                voice.warmup()
        self.assertFalse(voice.loaded)
        self.assertIsNotNone(voice.status["error"])


class LightCoreTest(unittest.TestCase):
    def test_core_does_not_import_heavy_libraries(self):
        code = "import main, sys; print([m for m in ('torch', 'numpy', 'TTS') if m in sys.modules])"
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "[]", out.stderr)

    def test_media_bridge_pauses(self):
        spawned = mock.Mock(side_effect=OSError)
        m = MediaSessions(spawn=spawned)
        m.available = True
        m.pause(True)
        self.assertIn("modo jogo", m.state()["error"])
        spawned.assert_not_called()

    def test_claps_without_numpy(self):
        hits = []
        c = ClapListener(lambda: hits.append(1))
        loud, quiet = bytes(array("f", [0.9, -0.9] * 512)), bytes(array("f", [0.001] * 1024))
        with mock.patch("audio_listener.time.monotonic", side_effect=[100.0, 100.4]):
            for block in (loud, quiet, loud):
                c._callback(block, 1024, None, None)
        self.assertEqual(hits, [1])


if __name__ == "__main__":
    unittest.main()
