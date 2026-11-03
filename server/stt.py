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


def speech_end(wav_bytes: bytes) -> dict:
    """Where speech stops in a recent stretch of audio, by Silero VAD (bundled
    with faster-whisper). A volume threshold can't tell a pause from background
    noise that the browser's auto-gain has lifted; this can. ~1 ms per second of audio."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    audio = _pcm16k(wav_bytes)
    ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=0))
    return {"duration": len(audio) / 16000,
            "last_speech_end": ts[-1]["end"] / 16000 if ts else None}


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


def transcribe_words(wav_bytes: bytes, language: str = "ja", context: str = "",
                     pause_min_ms: int = 250) -> tuple[str, list]:
    """Like transcribe(), plus word timestamps for fluency metrics (R4):
    (text, [{"word", "start", "end"}]) in seconds from the start of the recording.
    Whisper's word timestamps drift by 100–200 ms (a measured 850 ms pause came
    out as 360 ms), so each word is snapped to the VAD speech stretch it falls in
    (fluency.metrics.refine_with_vad): pauses then match the real silences."""
    from .fluency.metrics import refine_with_vad
    segments, _ = load().transcribe(
        _pcm16k(wav_bytes), language=language, beam_size=5, vad_filter=True,
        condition_on_previous_text=False, initial_prompt=context or None, word_timestamps=True)
    words = [{"word": w.word, "start": float(w.start), "end": float(w.end)}
             for s in segments for w in (s.words or [])]
    words = refine_with_vad(words, speech_segments(wav_bytes, pause_min_ms))
    text = re.sub(r"[\[(（【][^\])）】]*[\])）】]", "", "".join(w["word"] for w in words)).strip()
    return text, words


def transcribe(wav_bytes: bytes, language: str = "ja", context: str = "", hotwords: str = "") -> str:
    """context: the conversation so far (the partner's last line). Passed as
    Whisper's prompt, it steers ambiguous sounds toward words that fit.
    hotwords: words the speaker is expected to say (a drill's answer)."""
    segments, _ = load().transcribe(
        _pcm16k(wav_bytes), language=language, beam_size=5,
        vad_filter=True,                   # skip silence: whisper hallucinates on it
        condition_on_previous_text=False,
        initial_prompt=context or None,
        hotwords=hotwords or None,
    )
    text = "".join(s.text for s in segments).strip()
    # strip bracketed non-speech artifacts like [音楽], (笑い)
    return re.sub(r"[\[(（【][^\])）】]*[\])）】]", "", text).strip()
