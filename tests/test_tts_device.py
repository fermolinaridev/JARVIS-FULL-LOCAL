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

    def test_default_uses_gpu_when_present(self):
        engine, torch, tts = _load(True)
        tts.return_value.to.assert_called_once_with("cuda")
        torch.set_num_threads.assert_not_called()
        self.assertEqual((engine.status["device"], engine.status["device_requested"]), ("cuda", "auto"))

    def test_default_without_gpu_is_cpu(self):
        engine, torch, _ = _load(False)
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
            self.assertFalse(_load(True, JARVIS_TTS_DEVICE="cpu")[0].status["int8"])
            quantize.assert_not_called()
            self.assertTrue(_load(True, JARVIS_TTS_DEVICE="cpu", JARVIS_TTS_QUANT="int8")[0].status["int8"])
            quantize.assert_called_once()


class SplitText(unittest.TestCase):
    def test_one_chunk_per_sentence_but_tiny_ones_join_the_next(self):
        self.assertEqual(tts_engine._split_text("Boa tarde, Senhor. Vai chover hoje."),
                         ["Boa tarde, Senhor.", "Vai chover hoje."])
        self.assertEqual(tts_engine._split_text("Claro. Abrindo o navegador."), ["Claro. Abrindo o navegador."])

    def test_long_text_fits_the_xtts_limit_and_loses_nothing(self):
        for text in ("Esta é uma frase de teste com algumas palavras. " * 12,
                     "uma lista, " * 60, "palavra " * 80, "a" * 700):
            with self.subTest(text[:12]):
                parts = tts_engine._split_text(text)
                self.assertGreater(len(parts), 1)
                self.assertTrue(all(0 < len(p) <= tts_engine.MAX_CHUNK_CHARS for p in parts))
                self.assertEqual("".join("".join(parts).split()), "".join(text.split()))


class PickCandidate(unittest.TestCase):
    def test_most_similar_wins_unless_stretched_or_cut(self):
        self.assertEqual(tts_engine._pick_candidate([.5, .7, .6, .4], [100, 105, 95, 110]), 1)
        self.assertEqual(tts_engine._pick_candidate([.5, .9, .6, .4], [100, 220, 95, 110]), 2)
        self.assertEqual(tts_engine._pick_candidate([.9, .5, .6, .4], [30, 100, 95, 110]), 2)


class Unload(unittest.TestCase):
    def test_unload_asked_during_warmup_happens_after_it(self):
        engine, _, _ = _load(cuda=False)
        with mock.patch.object(tts_engine, "_resolve_sample", return_value=Path("x.wav")), \
                mock.patch.object(engine, "_synth_clone", side_effect=lambda *a: engine.unload()) as synth:
            engine.warmup()
        synth.assert_called_once()
        self.assertFalse(engine.loaded)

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
