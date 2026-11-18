"""Optional supplements (the North Star: low-to-moderate evidence, never graded
during fluency work): shadowing, and a short pitch-accent module.

Pitch accent. Saito & Akiyama (2017) found pitch accent tracks how easy L2
Japanese is to understand, and it doesn't come from exposure alone; six short
sessions, perception first, improved perception and production in
Hirano-Cook (2011). Here:

- Perception: hear a known word with が, choose its pattern (heiban: flat;
  atamadaka: high start; nakadaka: a drop inside; odaka: a drop after the
  word, heard on the particle), then see the answer.
- Production: say the word; your pitch contour is drawn beside the model's.
  Never scored: automatic feedback on prosody is weakest exactly here.

The model voice is synthetic, so it's verified first (the North Star's
caution): a word is used only when UniDic's accent type and VOICEVOX's accent
agree.

Pitch tracking: YIN (de Cheveigné & Kawahara 2002), in numpy.
"""
import io
import wave

import numpy as np
import requests

from ..learner import morph
from . import metrics

KINDS = ("heiban", "atamadaka", "nakadaka", "odaka")
KIND_NAMES = {"heiban": "flat", "atamadaka": "high start", "nakadaka": "drop inside", "odaka": "drop after"}
_SMALL = set("ャュョァィゥェォヮ")
VOICEVOX = "http://localhost:50021"


def split_morae(kana: str) -> list:
    """キョウ → [キョ, ウ]; small ャュョァィゥェォヮ join the kana before them."""
    out = []
    for c in metrics._kata(kana):
        if c in _SMALL and out:
            out[-1] += c
        elif "ァ" <= c <= "ヺ" or c == "ー":
            out.append(c)
    return out


def kind(accent: int, morae: int) -> str:
    """Tokyo accent type → its kind: 0 flat, 1 high start, = length drop after, else a drop inside."""
    if accent == 0:
        return "heiban"
    if accent == 1:
        return "atamadaka"
    return "odaka" if accent == morae else "nakadaka"


def pattern(accent: int, morae: int) -> list:
    """High/low per mora, plus the particle after it: the dots drawn over a word.
    Heiban LHHH(H), atamadaka HLLL(L), nakadaka LHHL(L) (drop after mora n),
    odaka LHHH(L)."""
    if accent == 1:
        return ["H"] + ["L"] * morae
    marks = ["L"] + ["H"] * (morae - 1)
    if accent == 0:
        return marks + ["H"]
    return [("H" if 0 < k < accent else "L") for k in range(morae)] + ["L"]


def possible_kinds(morae: int) -> list:
    """The kinds a word of this length can have (a drop inside needs 3+ morae)."""
    return [k for k in KINDS if not (k == "nakadaka" and morae < 3) and not (k == "odaka" and morae < 2)]


def unidic_accent(text: str) -> tuple | None:
    """(accent type, morae) from UniDic, for a word that is one token."""
    toks = morph.tokenize(text)
    if len(toks) != 1:
        return None
    try:
        accent = int(toks[0].atype.split(",")[0])
    except (TypeError, ValueError):
        return None
    return accent, len(split_morae(toks[0].kana))


def voicevox_accent(text: str, speaker: int, url: str = VOICEVOX) -> tuple | None:
    """(accent position, morae of the phrase) for 'text + が' from VOICEVOX."""
    try:
        q = requests.post(f"{url}/audio_query", params={"text": text + "が", "speaker": speaker}, timeout=10).json()
    except Exception:
        return None
    aps = q.get("accent_phrases") or []
    if len(aps) != 1:
        return None
    return aps[0]["accent"], len(aps[0]["moras"])


def verified(uni: tuple | None, vv: tuple | None) -> int | None:
    """The accent type if both sources agree, else None. VOICEVOX marks a flat
    word's fall at the end of the phrase (after the particle)."""
    if not uni or not vv:
        return None
    accent, morae = uni
    position, phrase = vv
    if phrase != morae + 1:
        return None
    expected = phrase if accent == 0 else accent
    return accent if position == expected else None


CARRIER = "があります"        # the word in a phrase, so が isn't phrase-final (where everything falls)
STEP_ST = 1.0                # a fall between two morae counts from this many semitones
SILENCE_RMS = 1e-3           # frames quieter than this (about −60 dB) are silence


def synthesize(text: str, speaker: int, url: str = VOICEVOX) -> tuple[bytes, dict] | None:
    """(wav, audio query) for text, from VOICEVOX."""
    try:
        q = requests.post(f"{url}/audio_query", params={"text": text, "speaker": speaker}, timeout=10).json()
        wav = requests.post(f"{url}/synthesis", params={"speaker": speaker}, json=q, timeout=30).content
        return wav, q
    except Exception:
        return None


def planned_semitones(query: dict, morae: int) -> list:
    """The pitch VOICEVOX will synthesize for each mora of the word and its
    particle, in semitones (its pitch is log Hz; 0 = unvoiced → None). The
    rendered audio follows this plan closely: checked on 11 words, measured
    per-mora pitch had the same shape."""
    pitches = [m["pitch"] for ap in query.get("accent_phrases") or [] for m in ap["moras"]][:morae + 1]
    return [12 * p / np.log(2) if p > 0 else None for p in pitches]


def falls_where_expected(means: list, accent: int) -> bool:
    """A flat word (0) has no fall within the word and its particle; any
    other first falls right after mora `accent`, or one mora later: the pitch
    peak often lags into the next mora (peak delay), while the accent is
    still heard in its place."""
    falls = [k for k in range(1, len(means))
             if means[k - 1] is not None and means[k] is not None and means[k] < means[k - 1] - STEP_ST]
    if accent == 0:
        return not falls
    return bool(falls) and falls[0] in (accent, accent + 1)


def audio_verified(text: str, accent: int, morae: int, speaker: int) -> dict | None:
    """The model for a word, kept only if the pitch VOICEVOX synthesizes falls
    where the accent says (the dictionaries agreeing isn't enough: its
    intonation model can blur an accent). Returns {wav, query} or None."""
    got = synthesize(text + CARRIER, speaker)
    if not got:
        return None
    return {"wav": got[0], "query": got[1]} if falls_where_expected(planned_semitones(got[1], morae), accent) else None


# ------------------------------------------------------------------ pitch

def _pcm(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        rate, ch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, rate


def pitch_track(wav_bytes: bytes, fmin: float = 70.0, fmax: float = 450.0, hop_s: float = 0.01,
                threshold: float = 0.15) -> list:
    """[(seconds, Hz or None)] every hop_s: YIN's cumulative mean normalized
    difference, first dip under `threshold` with parabolic refinement; quiet
    or unvoiced frames are None."""
    x, rate = _pcm(wav_bytes)
    win = int(rate / fmin) * 2
    hop = max(1, int(rate * hop_s))
    tau_min, tau_max = int(rate / fmax), int(rate / fmin)
    # quiet frames are unvoiced: under a tenth of the recording's level, or near silence
    loud = max(0.1 * (np.sqrt(np.mean(x ** 2)) if len(x) else 0), SILENCE_RMS)
    out = []
    for start in range(0, max(0, len(x) - win - tau_max), hop):
        frame = x[start:start + win + tau_max]
        t = (start + win / 2) / rate
        if np.sqrt(np.mean(frame[:win] ** 2)) < loud:
            out.append((round(t, 3), None))
            continue
        d = np.array([np.sum((frame[:win] - frame[tau:tau + win]) ** 2) for tau in range(tau_max + 1)])
        cmnd = np.ones_like(d)
        cmnd[1:] = d[1:] * np.arange(1, len(d)) / np.maximum(np.cumsum(d[1:]), 1e-12)
        below = np.where(cmnd[tau_min:] < threshold)[0]
        if not len(below):
            out.append((round(t, 3), None))
            continue
        tau = tau_min + below[0]
        while tau + 1 < len(cmnd) and cmnd[tau + 1] < cmnd[tau]:
            tau += 1                                   # down to the bottom of the dip
        if 0 < tau < len(cmnd) - 1:
            a, b, c = cmnd[tau - 1], cmnd[tau], cmnd[tau + 1]
            tau = tau + 0.5 * (a - c) / max(a - 2 * b + c, 1e-12)
        out.append((round(t, 3), round(rate / tau, 1)))
    return out


def semitones(track: list) -> list:
    """The contour relative to the speaker's own median, in semitones: a man's
    and a synthetic voice's contours can then be drawn on one scale."""
    hz = [f for _, f in track if f]
    if not hz:
        return [(t, None) for t, _ in track]
    ref = float(np.median(hz))
    return [(t, round(12 * float(np.log2(f / ref)), 2) if f else None) for t, f in track]


# ------------------------------------------------------------------ the module

def verify_words(words: list, speaker: int, cache: dict, store, enough: int | None = None) -> dict:
    """{word: (accent, morae)} for the words whose accent is verified with
    this voice; each word is checked once per voice (cache / store(word,
    accent, morae) persist it). enough: stop once this many are verified."""
    out = {}
    for w in words:
        if enough is not None and len(out) >= enough and w not in cache:
            break
        if w not in cache:
            uni = unidic_accent(w)
            accent = verified(uni, voicevox_accent(w, speaker))
            if accent is not None:
                got = synthesize(w + CARRIER, speaker)
                if not got or not falls_where_expected(planned_semitones(got[1], uni[1]), accent):
                    accent = None
            cache[w] = (accent, uni[1] if uni else None)
            store(w, *cache[w])
        if cache[w][0] is not None:
            out[w] = cache[w]
    return out


def option(kind_: str, morae: int) -> dict:
    accent = {"heiban": 0, "atamadaka": 1, "odaka": morae}.get(kind_, 2)
    return {"kind": kind_, "name": KIND_NAMES[kind_], "pattern": pattern(accent, morae)}


def build_session(verified_words: dict, n_perception: int, n_production: int, rng) -> dict:
    """Perception items balanced across the kinds (each with the options a
    word of that length can have), then production items from the rest."""
    by_kind: dict = {}
    for w, (accent, morae) in verified_words.items():
        by_kind.setdefault(kind(accent, morae), []).append(w)
    for ws in by_kind.values():
        rng.shuffle(ws)
    order = []
    while any(by_kind.values()):
        for k in KINDS:                                   # round-robin: every kind gets heard
            if by_kind.get(k):
                order.append(by_kind[k].pop())
    item = lambda w: {"word": w, "morae": verified_words[w][1], "kind": kind(*verified_words[w]),
                      "pattern": pattern(*verified_words[w])}
    perception = [{**item(w), "options": [option(k, verified_words[w][1]) for k in possible_kinds(verified_words[w][1])]}
                  for w in order[:n_perception]]
    production = [item(w) for w in order[n_perception:n_perception + n_production]]
    return {"perception": perception, "production": production}


def contour(wav_bytes: bytes, step: int = 2) -> list:
    """A drawable pitch contour: [(seconds from the first voiced frame,
    semitones from the speaker's median)], voiced frames only."""
    track = semitones(pitch_track(wav_bytes, fmin=55.0, threshold=0.3))
    voiced = [(t, s) for t, s in track if s is not None]
    if not voiced:
        return []
    t0 = voiced[0][0]
    return [(round(t - t0, 3), s) for t, s in voiced[::step]]
