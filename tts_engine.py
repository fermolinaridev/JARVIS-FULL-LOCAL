"""
JARVIS — engine de TTS local com clonagem de voz via Coqui XTTS-v2.

Estratégia (ordem de preferência por fala):
  1. CLONE: se existir um .wav em samples/ (canônico: jarvis_voice.wav),
     usa ele como timbre de referência (clonagem zero-shot).
  2. BUILT-IN: senão, usa um speaker que vem de fábrica no XTTS-v2
     (default "Damien Black" — masculino grave). Override por
     JARVIS_TTS_SPEAKER (ex.: "Viktor Eka", "Royston Min").
  3. ERRO: se também não tiver torch/TTS, o /api/tts devolve 503 e o
     frontend cai pra Web Speech API.

Modelo:
  tts_models/multilingual/multi-dataset/xtts_v2
  - Multilíngue (en, es, fr, de, it, pt, pl, tr, ru, nl, cs, ar,
    zh-cn, hu, ko, ja, hi)
  - 30 speakers built-in (16 femininos, 14 masculinos)
  - Clonagem zero-shot a partir de ~6s de áudio de referência
  - Medido: RTF ~0,45 na RTX 5060 e ~1,9 em CPU (docs/PERFORMANCE.md)
"""
from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("jarvis.tts")

# Aceita o ToS do Coqui automaticamente (evita prompt interativo)
os.environ.setdefault("COQUI_TOS_AGREED", "1")


# Caminhos / constantes
ROOT = Path(__file__).resolve().parent
SAMPLES_DIR = ROOT / "samples"
DEFAULT_SAMPLE_NAME = "jarvis_voice.wav"
MODEL_NAME = "tts_models/multilingual/multi-dataset/xtts_v2"

# Speaker built-in default — masculino grave, sotaque britânico levinho,
# é o mais "JARVIS-ish" dos 30 disponíveis no XTTS-v2.
DEFAULT_SPEAKER = os.environ.get("JARVIS_TTS_SPEAKER", "Damien Black")

# Vozes masculinas conhecidas no XTTS-v2 (pra `/api/tts/voices`)
MALE_SPEAKERS = (
    "Damien Black", "Viktor Eka", "Royston Min", "Baldur Sanjin",
    "Craig Gutsy", "Andrew Chipper", "Ludvig Milivoj", "Abrahan Mack",
    "Adde Michal", "Badr Odhiambo", "Dionisio Schuyler", "Gilberto Mathias",
    "Ilkin Urbano", "Kazuhiko Atallah", "Suad Qasim",
)


def _clean_for_tts(text: str) -> str:
    """
    O XTTS-v2 em PT costuma LER o ponto final em voz alta ("graus ponto").
    Troca ponto de fim de frase por vírgula e tira o do final (testado:
    "ponto" falado em 4/9 falas -> 0/9). Não mexe em decimais ("3.5"),
    só em pontos seguidos de espaço ou fim do texto.
    """
    # Markdown e emojis que o LLM solta às vezes ("*CPU*", "😊") viram ruído falado.
    text = re.sub(r"[*_`#]+", "", text)
    text = re.sub(r"(?m)^\s*[-•]\s+", "", text)   # marcador de lista
    text = re.sub(r"[🀀-🫿☀-➿️]", "", text)
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    return re.sub(r"\.+(\s+|$)", lambda m: "," + m.group(1) if m.group(1) else "", text).strip(" ,")


# O XTTS em português aceita ~200 caracteres por vez (char_limits["pt"] = 203).
MAX_CHUNK_CHARS = 190
# Frase menor que isto é gerada junto com a seguinte: sozinha, o XTTS fica instável.
MIN_CHUNK_CHARS = 15
# Escolhidos de ouvido pelo usuário (2026-12-19): mais soltos que o padrão do modelo (0,75 / 5,0 / 0,85),
# que soava robótico.
TEMPERATURE, REPETITION_PENALTY, TOP_P = 0.9, 3.0, 0.92
SENTENCE_PAUSE_S = 0.25
# Na placa, cada frase é gerada em 4 versões de uma vez e só a mais parecida com a amostra é falada
# (8 quase não melhora e gasta mais VRAM; docs/PERFORMANCE.md). Em CPU é sempre 1.
CANDIDATES = 4


def _pick_candidate(scores: list[float], lengths: list[int]) -> int:
    """Índice da versão mais parecida com a amostra, fora as esticadas ou engolidas."""
    median = sorted(lengths)[len(lengths) // 2]
    ok = [i for i, n in enumerate(lengths) if 0.65 * median <= n <= 1.35 * median]
    return max(ok, key=lambda i: scores[i])


def _split_text(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Um bloco por frase (cada uma ganha entonação de fim); as longas demais, por vírgula ou palavra.
    O divisor do próprio XTTS exige o spaCy; sem ele, todo texto longo caía no caminho lento."""
    chunks: list[str] = []
    cur = ""
    for piece in re.split(r"(?<=[.!?…])\s+|\n+", text):
        piece = piece.strip()
        while len(piece) > limit:
            cut = max(piece.rfind(sep, 0, limit) for sep in (", ", "; ", ": "))
            if cut < limit // 3:
                cut = piece.rfind(" ", 0, limit)
            cut = cut + 1 if cut > 0 else limit
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        if not piece:
            continue
        if cur and (len(cur) >= MIN_CHUNK_CHARS or len(cur) + 1 + len(piece) > limit):
            chunks.append(cur)
            cur = ""
        cur = f"{cur} {piece}" if cur else piece
    if cur:
        chunks.append(cur)
    return chunks


def _requested_device() -> str:
    """JARVIS_TTS_DEVICE validado: auto (padrão: CUDA se houver) | cuda | cpu."""
    device = os.environ.get("JARVIS_TTS_DEVICE", "auto").strip().lower() or "auto"
    if device not in ("auto", "cpu", "cuda"):
        raise ValueError(f"JARVIS_TTS_DEVICE inválido: '{device}' (use auto, cpu ou cuda)")
    return device


def _cpu_threads() -> int:
    """JARVIS_TTS_CPU_THREADS validado (só vale quando o TTS roda em CPU)."""
    raw = os.environ.get("JARVIS_TTS_CPU_THREADS", "4").strip() or "4"
    if not raw.isdigit() or int(raw) < 1:
        raise ValueError(f"JARVIS_TTS_CPU_THREADS inválido: '{raw}' (use um inteiro >= 1)")
    return int(raw)


def _quant(device: str) -> bool:
    """JARVIS_TTS_QUANT validado: off (padrão) | int8 (só em CPU)."""
    quant = os.environ.get("JARVIS_TTS_QUANT", "off").strip().lower() or "off"
    if quant not in ("off", "int8"):
        raise ValueError(f"JARVIS_TTS_QUANT inválido: '{quant}' (use off ou int8)")
    if quant == "int8" and device != "cpu":
        raise ValueError("JARVIS_TTS_QUANT=int8 só funciona com JARVIS_TTS_DEVICE=cpu")
    return quant == "int8"


def _quantize_int8(gpt2) -> None:
    """Converte o GPT-2 do XTTS para int8, no lugar. É ele que lê ~1,5 GB de pesos
    por token. O codificador do timbre e o vocoder continuam em fp32."""
    import torch
    from torch.ao.quantization import per_channel_dynamic_qconfig, quantize_dynamic

    def to_linear(module) -> None:
        # O GPT-2 usa Conv1D (Linear com peso transposto), que o PyTorch não quantiza.
        for name, child in list(module.named_children()):
            if type(child).__name__ != "Conv1D":
                to_linear(child)
                continue
            linear = torch.nn.Linear(*child.weight.shape, device="meta")
            linear.weight = torch.nn.Parameter(child.weight.data.t().contiguous(), False)
            linear.bias = torch.nn.Parameter(child.bias.data, False)
            setattr(module, name, linear.eval())

    to_linear(gpt2)
    quantize_dynamic(gpt2, {torch.nn.Linear: per_channel_dynamic_qconfig}, inplace=True)


def _check_provider() -> None:
    """Só existe o XTTS por enquanto; outro valor é erro, nunca troca de voz calada."""
    provider = os.environ.get("JARVIS_TTS_PROVIDER", "xtts").strip().lower() or "xtts"
    if provider != "xtts":
        raise ValueError(f"JARVIS_TTS_PROVIDER inválido: '{provider}' (disponível: xtts)")


def _select_device(requested: str, cuda_available: Callable[[], bool]) -> str:
    """Resolve o dispositivo. Pedido explícito nunca vira outro em silêncio:
    "cpu" nem consulta a CUDA, e "cuda" sem GPU é erro."""
    if requested == "cpu":
        return "cpu"
    if cuda_available():
        return "cuda"
    if requested == "cuda":
        raise RuntimeError("JARVIS_TTS_DEVICE=cuda, mas a CUDA não está disponível")
    return "cpu"


def _silence_wav(seconds: float = 0.05, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


def _resolve_sample() -> Optional[Path]:
    """
    Resolve a amostra de voz pra clonagem.
    Procura:
      1. samples/jarvis_voice.wav (canônico)
      2. Qualquer .wav em samples/ (primeiro alfabético)
    """
    canonical = SAMPLES_DIR / DEFAULT_SAMPLE_NAME
    if canonical.is_file():
        return canonical
    if SAMPLES_DIR.is_dir():
        wavs = sorted(SAMPLES_DIR.glob("*.wav"))
        if wavs:
            return wavs[0]
    return None


class TTSEngine:
    """Wrapper preguiçoso em volta do Coqui XTTS-v2."""

    def __init__(self) -> None:
        self._tts = None              # instância da classe TTS do Coqui
        self._device = "cpu"
        self._threads: Optional[int] = None  # threads do PyTorch, só em CPU
        self._int8 = False
        self._lock = threading.Lock() # XTTS não é thread-safe
        self._load_error: Optional[str] = None
        self._loaded = False
        self._sample_path: Optional[Path] = None
        self._speaker: str = DEFAULT_SPEAKER
        self._available_speakers: list[str] = []
        # Cache do timbre clonado: (caminho, mtime) -> latentes do XTTS.
        self._latents_key: Optional[tuple] = None
        self._latents: Optional[tuple] = None
        self._unload_pending = False

    @property
    def available(self) -> bool:
        """True se ainda dá pra tentar carregar (não falhou definitivamente)."""
        return self._load_error is None

    @property
    def loaded(self) -> bool:
        return self._loaded

    @property
    def status(self) -> dict:
        sample = _resolve_sample()
        return {
            "loaded": self._loaded,
            "device": self._device if self._loaded else None,
            "device_requested": os.environ.get("JARVIS_TTS_DEVICE", "auto"),
            "cpu_threads": self._threads,
            "int8": self._int8,
            "error": self._load_error,
            "sample": str(sample) if sample else None,
            "mode": "clone" if sample else ("builtin" if self._speaker else "none"),
            "speaker": self._speaker,
            "available_speakers": self._available_speakers,
            "model": MODEL_NAME,
        }

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        if self._load_error:
            raise RuntimeError(self._load_error)

        # Configuração antes dos imports pesados: valor errado falha na hora.
        try:
            _check_provider()
            requested = _requested_device()
            threads = _cpu_threads()
            int8 = _quant(requested)
        except ValueError as e:
            self._load_error = str(e)
            log.error("TTS: %s", e)
            raise RuntimeError(self._load_error) from e

        # imports pesados — só agora
        try:
            import torch
            from TTS.api import TTS  # type: ignore
        except Exception as e:
            self._load_error = f"dependências de TTS indisponíveis: {e}"
            log.warning(self._load_error)
            raise RuntimeError(self._load_error) from e

        try:
            self._device = _select_device(requested, torch.cuda.is_available)
        except RuntimeError as e:
            self._load_error = str(e)
            log.error("TTS: %s", e)
            raise
        if self._device == "cpu":
            torch.set_num_threads(threads)
            self._threads = threads
        log.info("TTS: dispositivo %s (pedido: %s, threads: %s)",
                 self._device, requested, self._threads)

        # Carrega o modelo (pode demorar 30-60s na 1ª vez por causa do download)
        t0 = time.time()
        log.info("TTS: carregando %s em %s ...", MODEL_NAME, self._device)
        try:
            self._tts = TTS(model_name=MODEL_NAME, progress_bar=False).to(self._device)
            if int8:
                _quantize_int8(self._tts.synthesizer.tts_model.gpt.gpt)
                self._int8 = True
        except Exception as e:
            self._load_error = f"falha ao carregar XTTS-v2: {e}"
            log.exception("TTS: falha ao carregar modelo")
            raise RuntimeError(self._load_error) from e

        # Lista de speakers built-in
        try:
            speakers = list(getattr(self._tts, "speakers", []) or [])
            self._available_speakers = speakers
        except Exception:
            self._available_speakers = []

        # Valida o speaker default — se não existir nessa versão do modelo,
        # cai pro primeiro masculino disponível.
        if self._available_speakers and self._speaker not in self._available_speakers:
            fallback = next(
                (s for s in MALE_SPEAKERS if s in self._available_speakers),
                self._available_speakers[0],
            )
            log.warning(
                "TTS: speaker '%s' não existe nesse modelo — usando '%s'",
                self._speaker, fallback,
            )
            self._speaker = fallback

        self._loaded = True
        log.info(
            "TTS: pronto em %.1fs (sample=%s, speaker=%s)",
            time.time() - t0,
            _resolve_sample(),
            self._speaker,
        )

    def unload(self) -> bool | str:
        """Solta os pesos do XTTS (CPU ou GPU). Volta a carregar na próxima fala.
        Devolve True se descarregou, False se não havia modelo, ou "pending" se
        uma fala está em andamento: aí descarrega assim que ela terminar (nunca
        prende quem pediu, por exemplo a troca para o modo jogo)."""
        if not self._lock.acquire(blocking=False):
            self._unload_pending = True
            log.info("TTS: descarregar depois da fala em andamento")
            return "pending"
        try:
            self._unload_pending = False
            if not self._loaded:
                return False
            device = self._device
            self._tts = None
            self._latents = None
            self._latents_key = None
            self._loaded = False
            self._int8 = False
        finally:
            self._lock.release()
        import gc
        gc.collect()
        if device == "cuda":
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
        log.info("TTS: modelo descarregado")
        return True

    def _clone_latents(self, sample: Path) -> tuple:
        """Latentes da voz de referência — calculados 1x e reusados (antes eram
        recalculados a cada fala, ~0,5 s jogados fora por frase)."""
        key = (str(sample), sample.stat().st_mtime_ns)
        if self._latents_key != key:
            model = self._tts.synthesizer.tts_model  # type: ignore[union-attr]
            cfg = model.config
            self._latents = model.get_conditioning_latents(
                audio_path=[str(sample)],
                gpt_cond_len=cfg.gpt_cond_len,
                gpt_cond_chunk_len=cfg.gpt_cond_chunk_len,
                max_ref_length=cfg.max_ref_len,
                sound_norm_refs=cfg.sound_norm_refs,
            )
            self._latents_key = key
        return self._latents  # type: ignore[return-value]

    def _best_take(self, model, text: str, language: str, gpt_cond, speaker_emb):
        """Gera CANDIDATES versões em lote e devolve a de timbre mais próximo da amostra."""
        import torch
        import torch.nn.functional as F

        gpt = model.gpt
        tokens = torch.IntTensor(model.tokenizer.encode(text.strip().lower(), lang=language)).unsqueeze(0).to(model.device)
        text_len = torch.tensor([tokens.shape[-1]], device=model.device)
        target = F.normalize(speaker_emb.flatten(), dim=0)
        takes, scores = [], []
        with torch.inference_mode():
            batch = gpt.generate(
                cond_latents=gpt_cond, text_inputs=tokens, do_sample=True, num_beams=1,
                num_return_sequences=CANDIDATES, temperature=TEMPERATURE, top_k=model.config.top_k, top_p=TOP_P,
                repetition_penalty=REPETITION_PENALTY, length_penalty=model.config.length_penalty,
                output_attentions=False,
            )
            for codes in batch:
                end = (codes == gpt.stop_audio_token).nonzero()  # o lote é preenchido até a mais longa
                codes = codes[: int(end[0]) + 1 if len(end) else len(codes)].unsqueeze(0)
                latents = gpt(
                    tokens, text_len, codes,
                    torch.tensor([codes.shape[-1] * gpt.code_stride_len], device=model.device),
                    cond_latents=gpt_cond, return_attentions=False, return_latent=True,
                )
                wav = model.hifigan_decoder(latents, g=speaker_emb).flatten()
                emb = model.get_speaker_embedding(wav.unsqueeze(0), int(model.config.audio.output_sample_rate))
                takes.append(wav)
                scores.append(float(F.normalize(emb.flatten(), dim=0) @ target))
        return takes[_pick_candidate(scores, [len(t) for t in takes])].cpu().numpy()

    def _synth_clone(self, text: str, language: str, sample: Path) -> bytes:
        """Clone direto pelo modelo XTTS (latentes em cache, WAV em memória)."""
        import numpy as np

        model = self._tts.synthesizer.tts_model  # type: ignore[union-attr]
        cfg = model.config
        rate = int(cfg.audio.output_sample_rate)
        gpt_cond, speaker_emb = self._clone_latents(sample)
        parts = []
        for chunk in _split_text(text):
            chunk = _clean_for_tts(chunk)
            if not re.search(r"\w", chunk):
                continue
            if self._device == "cuda":
                take = self._best_take(model, chunk, language, gpt_cond, speaker_emb)
            else:
                take = model.inference(
                    chunk, language, gpt_cond, speaker_emb,
                    temperature=TEMPERATURE,
                    length_penalty=cfg.length_penalty,
                    repetition_penalty=REPETITION_PENALTY,
                    top_k=cfg.top_k,
                    top_p=TOP_P,
                    enable_text_splitting=False,
                )["wav"]
            if parts:
                parts.append(np.zeros(int(rate * SENTENCE_PAUSE_S), dtype=np.float32))
            parts.append(np.asarray(take, dtype=np.float32))
        if not parts:
            return _silence_wav()
        wav = np.clip(np.concatenate(parts), -1.0, 1.0)
        # Devolve o cache do PyTorch pra GPU: sem isso o processo cresce de
        # ~2,4 pra ~2,9 GB e empurra o LLM pra memória compartilhada (lento).
        if self._device == "cuda":
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((wav * 32767.0).astype("<i2").tobytes())
        return buf.getvalue()

    def warmup(self) -> None:
        """Carrega o modelo, calcula o timbre e roda uma fala curta descartável,
        pra primeira fala de verdade não pagar a inicialização da GPU (~3 s)."""
        sample = _resolve_sample()
        with self._lock:
            self._ensure_loaded()
            if sample:
                try:
                    self._synth_clone("Pronto, Senhor", "pt", sample)
                except Exception:  # noqa: BLE001
                    log.exception("TTS: warmup falhou (segue sem)")
        if self._unload_pending:  # pediram para descarregar (modo jogo) durante a carga
            self.unload()

    def synthesize(self, text: str, language: str = "pt") -> bytes:
        try:
            return self._synthesize(text, language)
        finally:
            if self._unload_pending:
                self.unload()

    def _synthesize(self, text: str, language: str = "pt") -> bytes:
        """
        Sintetiza `text` em `language` (default pt) e devolve WAV bytes.
        Preferência:
          1. clone da amostra em samples/
          2. speaker built-in (DEFAULT_SPEAKER)
        Levanta RuntimeError se nenhum dos dois for utilizável.
        """
        text = (text or "").strip()
        if not text:
            raise ValueError("texto vazio")

        # 800 chars (~45 s de áudio) é o teto de uma única request.
        if len(text) > 800:
            text = text[:797] + "..."
        if not re.search(r"\w", text):
            # Só emoji/pontuação (ex.: "😊" no fim da resposta): nada a falar.
            return _silence_wav()

        sample = _resolve_sample()
        # Não tem nem sample nem speaker built-in => sem o que cantar.
        if not sample and not self._speaker:
            raise RuntimeError(
                "TTS sem voz: ponha um .wav em samples/jarvis_voice.wav "
                "ou defina JARVIS_TTS_SPEAKER"
            )

        with self._lock:
            self._sample_path = sample
            self._ensure_loaded()

            t0 = time.time()
            if sample:
                try:
                    data = self._synth_clone(text, language, sample)
                    log.info(
                        "TTS[clone]: %d chars → %d KB em %.2fs",
                        len(text), len(data) // 1024, time.time() - t0,
                    )
                    return data
                except Exception:  # noqa: BLE001
                    # API interna mudou? Cai pro caminho público (mais lento).
                    log.exception("TTS: clone direto falhou — usando tts_to_file")

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                out_path = Path(tmp.name)
            try:
                kwargs = {
                    "text": _clean_for_tts(text),
                    "language": language,
                    "file_path": str(out_path),
                }
                if sample:
                    kwargs["speaker_wav"] = str(sample)
                    mode = "clone"
                else:
                    kwargs["speaker"] = self._speaker
                    mode = f"builtin:{self._speaker}"

                self._tts.tts_to_file(**kwargs)  # type: ignore[union-attr]
                data = out_path.read_bytes()
                log.info(
                    "TTS[%s]: %d chars → %d KB em %.2fs",
                    mode, len(text), len(data) // 1024, time.time() - t0,
                )
                return data
            finally:
                try:
                    out_path.unlink(missing_ok=True)
                except Exception:
                    pass


# Instância única do processo
ENGINE = TTSEngine()


def synthesize(text: str, language: str = "pt") -> bytes:
    """Atalho para ENGINE.synthesize."""
    return ENGINE.synthesize(text, language=language)
