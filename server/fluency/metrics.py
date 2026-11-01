"""R4: fluency measurement.

Utterance-fluency measures (Segalowitz 2010; the pause-threshold literature),
computed from speech-recognition word timestamps and UniDic kana readings.

Speaking, from the words of one attempt [{"word", "start", "end"}] (seconds):
  speech_rate            morae ÷ total time, pauses included (morae/s)
  articulation_rate      morae ÷ time spent speaking, silent pauses excluded
  silent_pause_count     gaps between consecutive words ≥ pause_min_ms
  mean_pause_ms          mean length of those gaps
  mid_clause_pause_ratio share of silent pauses not at a clause boundary
  mean_length_of_run     mean morae per run (speech between two silent pauses)
  filled_pause_count     えーと, えっと, あの, その, まあ, うーん. UNRELIABLE:
                         Whisper often drops fillers, so this undercounts.

Receptive: reading_rate (morae ÷ seconds from display to "done") and
listening_rate_threshold (the fastest playback rate still understood).

Morae come from each token's kana reading, so they follow pronunciation, not
spelling: 今日 counts キョウ = 2, not the two kanji.
"""
from ..learner import morph

_SMALL = set("ャュョァィゥェォヮ")       # attach to the kana before: キャ = 1 mora
_FILLERS_ALWAYS = {"えーと", "えっと", "うーん", "まあ"}
_FILLERS_UNLESS_NOUN = {"あの", "その"}  # あの人 / その本 are demonstratives
_SENTENCE_PUNCT = set("。．.！!？?、，,")
_CONJUNCTIVE = {"て", "で", "が", "けど", "けれど", "けれども", "から", "ので", "し"}


def _kata(text: str) -> str:
    """Hiragana → katakana (other characters unchanged)."""
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


def count_morae(reading: str) -> int:
    """Morae in a kana reading (katakana or hiragana). Every kana is one mora,
    except the small ャュョァィゥェォヮ, which attach to the kana before them.
    ッ, ー and ン are one each. Anything that isn't kana counts zero."""
    n = 0
    for c in _kata(reading):
        if c in _SMALL:
            continue
        if "ァ" <= c <= "ヺ" or c == "ー":
            n += 1
    return n


def text_morae(text: str) -> int:
    """Morae in Japanese text, from the tokenizer's readings."""
    return sum(count_morae(t.kana) for t in morph.tokenize(text))


# ------------------------------------------------------------------ clause boundaries

def is_clause_boundary(toks: list, k: int) -> bool:
    """Is a pause after token k at a clause boundary? An approximation: true
    after sentence-final punctuation or 読点, a conjunctive particle (て, が, けど,
    から, ので, し), a sentence-final particle (か, ね, よ …), or a sentence-final
    です／ます／だ form (including ました, ません). Everything else — after a
    noun, a case particle, a filler — counts as mid-clause."""
    t = toks[k]
    if t.surface in _SENTENCE_PUNCT or t.pos2 in ("句点", "読点"):
        return True
    if t.pos1 == "助詞" and (t.pos2 == "終助詞" or (t.pos2 == "接続助詞" and t.surface in _CONJUNCTIVE)):
        return True
    if t.pos1 == "助動詞":
        if t.lemma in ("です", "ます", "だ"):
            return True
        # ました／ませんでした／でした end in た, ません in ん (ず)
        return t.lemma in ("た", "ず") and k > 0 and toks[k - 1].pos1 == "助動詞"
    return False


# ------------------------------------------------------------------ timing

def refine_with_vad(words: list, segments: list) -> list:
    """Snap Whisper's word timestamps to VAD speech stretches [(start, end)].
    Each word goes to the stretch it overlaps most (or the nearest); the first
    word of a stretch starts where the speech starts, the last ends where it
    ends, and none reaches outside its stretch. Gaps between stretches — the
    silences the VAD measured — become the gaps between words."""
    if not segments or not words:
        return [dict(w) for w in words]

    def seg_of(w):
        overlap = [max(0.0, min(w["end"], b) - max(w["start"], a)) for a, b in segments]
        if max(overlap) > 0:
            return overlap.index(max(overlap))
        mid = (w["start"] + w["end"]) / 2
        return min(range(len(segments)), key=lambda k: min(abs(mid - segments[k][0]), abs(mid - segments[k][1])))

    out = [{**w, "seg": seg_of(w)} for w in words]
    for k in range(1, len(out)):                       # keep segments in order
        out[k]["seg"] = max(out[k]["seg"], out[k - 1]["seg"])
    for k, w in enumerate(out):
        a, b = segments[w["seg"]]
        first = k == 0 or out[k - 1]["seg"] != w["seg"]
        last = k + 1 == len(out) or out[k + 1]["seg"] != w["seg"]
        w["start"] = a if first else min(max(w["start"], a), b)
        w["end"] = b if last else min(max(w["end"], w["start"]), b)
    return [{k: v for k, v in w.items() if k != "seg"} for w in out]


# ------------------------------------------------------------------ speaking

def _align(words: list) -> tuple[list, list]:
    """Tokenize the whole transcript once (fragments tokenize badly on their
    own) and give each token to the word its first character falls in.
    Returns (tokens, word index per token)."""
    text, bounds = "", []
    for w in words:
        start = len(text)
        text += w["word"].strip()
        bounds.append((start, len(text)))
    toks = morph.tokenize(text)
    owner = []
    for t in toks:
        owner.append(next((i for i, (a, b) in enumerate(bounds) if a <= t.start < b), len(words) - 1))
    return toks, owner


def speaking_metrics(words: list, pause_min_ms: int) -> dict:
    """Fluency measures of one spoken attempt. words: [{"word", "start", "end"}]
    in seconds, in order (faster-whisper word timestamps)."""
    words = [w for w in words if w.get("word", "").strip()]
    if not words:
        return {"morae": 0, "speaking_time_s": 0.0, "speech_rate": None, "articulation_rate": None,
                "silent_pause_count": 0, "mean_pause_ms": None, "mid_clause_pause_ratio": None,
                "mean_length_of_run": None, "filled_pause_count": 0, "filled_pauses_reliable": False}
    toks, owner = _align(words)
    morae_of = [0] * len(words)
    last_tok = [None] * len(words)                 # index of each word's last token
    fillers = 0
    for k, (t, i) in enumerate(zip(toks, owner)):
        morae_of[i] += count_morae(t.kana)
        last_tok[i] = k
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        if t.surface in _FILLERS_ALWAYS or (
                t.surface in _FILLERS_UNLESS_NOUN and not (nxt and nxt.pos1 in ("名詞", "代名詞"))):
            fillers += 1
    pauses, boundary_pauses, runs, run = [], 0, [], 0
    for i, w in enumerate(words):
        run += morae_of[i]
        if i + 1 == len(words):
            break
        gap_ms = (words[i + 1]["start"] - w["end"]) * 1000
        if gap_ms >= pause_min_ms:
            pauses.append(gap_ms)
            if last_tok[i] is not None and is_clause_boundary(toks, last_tok[i]):
                boundary_pauses += 1
            runs.append(run)
            run = 0
    runs.append(run)
    total = words[-1]["end"] - words[0]["start"]
    speaking = total - sum(pauses) / 1000
    morae = sum(morae_of)
    return {
        "morae": morae,
        "speaking_time_s": round(total, 3),
        "speech_rate": round(morae / total, 3) if total > 0 else None,
        "articulation_rate": round(morae / speaking, 3) if speaking > 0 else None,
        "silent_pause_count": len(pauses),
        "mean_pause_ms": round(sum(pauses) / len(pauses), 1) if pauses else None,
        "mid_clause_pause_ratio": round((len(pauses) - boundary_pauses) / len(pauses), 3) if pauses else None,
        "mean_length_of_run": round(sum(runs) / len(runs), 3),
        "filled_pause_count": fillers,
        "filled_pauses_reliable": False,          # Whisper often drops fillers
    }


# ------------------------------------------------------------------ receptive

def reading_rate(text: str, displayed_ts: float, done_ts: float) -> float | None:
    """Morae per second from showing the text to the learner marking "done"."""
    seconds = done_ts - displayed_ts
    return round(text_morae(text) / seconds, 3) if seconds > 0 else None


def listening_rate_threshold(trials, gate: float) -> float | None:
    """The fastest playback rate at which comprehension accuracy is ≥ gate.
    trials: [(playback_rate, correct: bool)]. None if no rate reaches the gate."""
    by_rate: dict = {}
    for rate, correct in trials:
        by_rate.setdefault(round(rate, 3), []).append(bool(correct))
    passing = [r for r, results in by_rate.items() if sum(results) / len(results) >= gate]
    return max(passing) if passing else None
