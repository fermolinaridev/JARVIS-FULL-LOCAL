"""Seleção de dispositivo do TTS. Rápido: usa torch/TTS falsos, não carrega o modelo.

    python -m unittest discover -s tests
"""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tts_engine  # noqa: E402


def _load(cuda: bool, **env: str):
    """Roda _ensure_loaded() com módulos falsos; devolve (engine, torch, TTS)."""
    torch = mock.MagicMock()
    torch.cuda.is_available.return_value = cuda
    api = types.ModuleType("TTS.api")
    api.TTS = mock.MagicMock()
    api.TTS.return_value.to.return_value.speakers = ["Damien Black"]
    clean = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_TTS_")}
    modules = {"torch": torch, "TTS": types.ModuleType("TTS"), "TTS.api": api}
    engine = tts_engine.TTSEngine()
    with mock.patch.dict(sys.modules, modules), mock.patch.dict(os.environ, {**clean, **env}, clear=True):
        try:
            engine._ensure_loaded()
        except RuntimeError:
            pass
    return engine, torch, api.TTS


class DeviceSelection(unittest.TestCase):
    def test_cpu_never_touches_cuda(self):
        engine, torch, tts = _load(True, JARVIS_TTS_DEVICE="cpu", JARVIS_TTS_CPU_THREADS="2")
        tts.return_value.to.assert_called_once_with("cpu")
        torch.cuda.is_available.assert_not_called()
        torch.set_num_threads.assert_called_once_with(2)
        self.assertTrue(engine.loaded)
        self.assertEqual((engine.status["device"], engine.status["cpu_threads"]), ("cpu", 2))

    def test_cuda_explicit(self):
        engine, torch, tts = _load(True, JARVIS_TTS_DEVICE="cuda")
        tts.return_value.to.assert_called_once_with("cuda")
        torch.set_num_threads.assert_not_called()
        self.assertTrue(engine.loaded)

    def test_cuda_missing_is_error_not_fallback(self):
        engine, _, tts = _load(False, JARVIS_TTS_DEVICE="cuda")
        tts.assert_not_called()
        self.assertFalse(engine.loaded)
        self.assertIn("CUDA", engine.status["error"])

    def test_default_is_cpu(self):
        engine, torch, _ = _load(True)
        torch.set_num_threads.assert_called_once_with(4)
        self.assertEqual(engine.status["device"], "cpu")

    def test_auto(self):
        self.assertEqual(_load(True, JARVIS_TTS_DEVICE="auto")[0].status["device"], "cuda")
        self.assertEqual(_load(False, JARVIS_TTS_DEVICE="auto")[0].status["device"], "cpu")

    def test_invalid_config_is_error(self):
        for env in ({"JARVIS_TTS_DEVICE": "gpu"}, {"JARVIS_TTS_CPU_THREADS": "0"},
                    {"JARVIS_TTS_CPU_THREADS": "x"}, {"JARVIS_TTS_PROVIDER": "outro"},
                    {"JARVIS_TTS_QUANT": "int4"}, {"JARVIS_TTS_QUANT": "int8", "JARVIS_TTS_DEVICE": "cuda"}):
            with self.subTest(env):
                engine, _, tts = _load(True, **env)
                tts.assert_not_called()
                self.assertIn(next(iter(env)), engine.status["error"])

    def test_int8_only_when_asked(self):
        with mock.patch.object(tts_engine, "_quantize_int8") as quantize:
            self.assertFalse(_load(True)[0].status["int8"])
            quantize.assert_not_called()
            self.assertTrue(_load(True, JARVIS_TTS_QUANT="int8")[0].status["int8"])
            quantize.assert_called_once()


class Unload(unittest.TestCase):
    def test_unload_frees_and_reports(self):
        engine, _, _ = _load(cuda=False, JARVIS_TTS_DEVICE="cpu")
        self.assertTrue(engine.loaded)
        self.assertIs(engine.unload(), True)
        self.assertFalse(engine.loaded)
        self.assertIsNone(engine._tts)
        self.assertIs(engine.unload(), False)

    def test_unload_during_speech_is_deferred_not_blocking(self):
        engine, _, _ = _load(cuda=False, JARVIS_TTS_DEVICE="cpu")
        engine._lock.acquire()          # simula uma fala em andamento
        try:
            self.assertEqual(engine.unload(), "pending")
            self.assertTrue(engine.loaded)
        finally:
            engine._lock.release()
        with mock.patch.object(engine, "_synthesize", return_value=b"wav"):
            engine.synthesize("oi")      # ao terminar a fala, descarrega
        self.assertFalse(engine.loaded)


if __name__ == "__main__":
    unittest.main()
