"""Speech-to-text with faster-whisper (CTranslate2, int8 on CPU).

The model (medium by default: on a laptop CPU, small is ~2x faster but drifts
badly on noisy or accented speech, and large-v3-turbo is ~1.7x slower without
being more accurate here; KAIWA_WHISPER_MODEL overrides) is
downloaded into models/whisper by setup.sh and loaded once, on first use or
by warm() at server start. Input is a 16-bit PCM WAV (the browser sends 16 kHz mono).
"""
import glob
import importlib.util
import io
import os
import re
import threading
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(ROOT, "models", "whisper")
MODEL_NAME = os.environ.get("KAIWA_WHISPER_MODEL", "medium")

_model = None
_lock = threading.Lock()


def available() -> bool:
    """faster-whisper installed and the model already downloaded."""
    if importlib.util.find_spec("faster_whisper") is None:
        return False
    return bool(glob.glob(os.path.join(MODEL_DIR, "**", "model.bin"), recursive=True))


def load():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel
            _model = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8",
                                  download_root=MODEL_DIR)
        return _model


def warm():
    """Load the model ahead of the first utterance (call from a background thread)."""
    if available():
        load()


def _pcm16k(wav_bytes: bytes) -> np.ndarray:
    """16-bit PCM WAV → mono float32 at 16 kHz. Decoded here rather than by
    faster-whisper's PyAV path, which breaks across PyAV versions."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        rate, channels = w.getframerate(), w.getnchannels()
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        n = int(len(audio) * 16000 / rate)
        audio = np.interp(np.linspace(0, len(audio), n, endpoint=False), np.arange(len(audio)), audio)
    return audio.astype(np.float32)


def speech_onset(wav_bytes: bytes) -> float | None:
    """Seconds from the start of a recording to the first speech (voice onset,
    for response latency, R4). Silero VAD on 16 kHz audio with speech_pad_ms=0.
    Known error: VAD decides per 32 ms window, so onset is quantized to ~32 ms,
    and a soft or breathy start can be detected one or two windows late (up to
    ~60–100 ms). Fillers before the answer (えーと) count as onset."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    ts = get_speech_timestamps(_pcm16k(wav_bytes), VadOptions(speech_pad_ms=0))
    return ts[0]["start"] / 16000 if ts else None


def clip(wav_bytes: bytes, seconds: float) -> bytes:
    """The first `seconds` of a 16-bit PCM WAV: the hard time limit on a
    recording (R6), enforced here as well as by the client stopping."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        params = w.getparams()
        frames = w.readframes(min(w.getnframes(), int(seconds * w.getframerate())))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(frames)
    return out.getvalue()


def cut(wav_bytes: bytes, start: float, end: float) -> bytes:
    """The stretch [start, end] seconds of a 16-bit PCM WAV (a learner's own
    clip, replayed in feedback)."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        params, rate = w.getparams(), w.getframerate()
        w.setpos(min(w.getnframes(), max(0, int(start * rate))))
        frames = w.readframes(max(0, int((end - start) * rate)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(frames)
    return out.getvalue()


def envelope(wav_bytes: bytes, step_ms: int = 20) -> tuple[float, list]:
    """(duration in seconds, loudness per step_ms window from 0 to 1): the
    waveform outline the calibration page draws."""
    audio = _pcm16k(wav_bytes)
    step = max(1, int(16000 * step_ms / 1000))
    rms = [float(np.sqrt(np.mean(audio[k:k + step] ** 2))) for k in range(0, len(audio), step)] or [0.0]
    top = max(rms) or 1.0
    return len(audio) / 16000, [round(r / top, 3) for r in rms]


def audio_check(wav_bytes: bytes) -> dict:
    """What a recording holds: length, peak and RMS level (dBFS) and seconds of
    speech by Silero VAD. Tells a silent or too-quiet microphone apart from
    an answer recognition got wrong."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    audio = _pcm16k(wav_bytes)
    if not len(audio):
        return {"duration_s": 0.0, "peak_db": None, "rms_db": None, "speech_s": 0.0}
    db = lambda x: round(20 * float(np.log10(max(x, 1e-9))), 1)
    speech = sum(t["end"] - t["start"] for t in get_speech_timestamps(audio, VadOptions(speech_pad_ms=0)))
    return {"duration_s": round(len(audio) / 16000, 2), "peak_db": db(np.abs(audio).max()),
            "rms_db": db(float(np.sqrt(np.mean(audio ** 2)))), "speech_s": round(speech / 16000, 2)}


def speech_segments(wav_bytes: bytes, min_silence_ms: int) -> list:
    """[(start, end)] seconds of speech, split at every silence ≥ min_silence_ms
    (Silero VAD, no padding): the reference for where pauses really are."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    ts = get_speech_timestamps(_pcm16k(wav_bytes),
                               VadOptions(speech_pad_ms=0, min_silence_duration_ms=min_silence_ms))
    return [(t["start"] / 16000, t["end"] / 16000) for t in ts]


def transcribe_delivery(wav_bytes: bytes, pause_min_ms: int, language: str = "ja") -> dict:
    """Everything a delivery is measured from:
      segments    VAD speech stretches [(start, end)] split at every silence of
                  at least pause_min_ms: the timing, from audio alone
      words       Whisper's words [{"word", "start", "end"}], snapped to those
                  stretches (its own timestamps drift 100–200 ms: a measured
                  850 ms pause came out as 360 ms)
      text        the transcript
      confidence  Whisper's mean log-probability over the transcript (higher
                  is surer), for deciding whether to trust it at all
    No prompt and no hotwords: a transcript used to judge speech must not be
    told what the speaker meant to say."""
    from .fluency.metrics import refine_with_vad
    segments = speech_segments(wav_bytes, pause_min_ms)
    if not segments:
        return {"segments": [], "words": [], "text": "", "confidence": None}
    out, _ = load().transcribe(_pcm16k(wav_bytes), language=language, beam_size=5, vad_filter=True,
                               condition_on_previous_text=False, word_timestamps=True)
    out = list(out)
    words = [{"word": w.word, "start": float(w.start), "end": float(w.end)} for s in out for w in (s.words or [])]
    words = refine_with_vad(words, segments)
    text = re.sub(r"[\[(（【][^\])）】]*[\])）】]", "", "".join(w["word"] for w in words)).strip()
    conf = round(sum(s.avg_logprob for s in out) / len(out), 3) if out else None
    return {"segments": segments, "words": words, "text": text, "confidence": conf}
