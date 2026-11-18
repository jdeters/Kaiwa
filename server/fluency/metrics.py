"""Fluency measurement, from audio timing first.

Utterance-fluency measures (Segalowitz 2010; Suzuki, Kormos & Uchihara 2021):
mid-clause pause rate and articulation rate are the primary ones. Pauses and
speaking time come from Silero VAD speech stretches, never from the
transcript (speech recognition is not trusted as a record of what was said).
The transcript adds morae (from UniDic kana readings, so they follow
pronunciation: 今日 is キョウ, 2 morae) and where each pause falls.

Filled pauses (えーと, あの…) are counted when recognized but never scored:
Whisper drops most of them.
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


def inner_boundaries(text: str) -> int:
    """Clause boundaries inside a sentence (not at its end): where a pause is
    planning, not a stall. 「昨日、友達と映画を見ました。」 has one; a boundary
    counts only with a word after it (ました。 ends the sentence), and a run of
    boundaries (見て、) is one."""
    toks = morph.tokenize(text)
    word = [t.pos1 not in ("補助記号", "記号", "空白", "助動詞", "助詞") for t in toks]
    n, prev = 0, False
    for k in range(len(toks)):
        b = is_clause_boundary(toks, k) and any(word[k + 1:])
        n += b and not prev
        prev = b or (prev and not word[k])
    return n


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


# ------------------------------------------------------------------ deliveries

def delivery_metrics(segments: list, words: list, limit_s: float | None, pause_min_ms: int) -> dict:
    """Fluency measures of one delivery. Timing comes from the audio alone:
    segments = VAD speech stretches [(start, end)] split at every silence of at
    least pause_min_ms, so every gap between them is a silent pause. The
    transcript (words, snapped to those stretches) adds only what audio can't:
    morae, and where each pause falls (inside a clause or at its boundary).
    Without a transcript those are None.

      speaking_time_s         phonation time: the stretches added up
      span_s                  first speech to last
      filled                  last speech ÷ the time limit (how much of it was used)
      pauses_per_min          silent pauses per minute of span
      mid_clause_pauses_per_min    pauses not at a clause boundary (primary)
      boundary_pauses_per_min      pauses at a clause boundary (planning; secondary)
      articulation_rate       morae ÷ phonation time (primary)
      speech_rate             morae ÷ span
      mean_length_of_run      morae per run between pauses
      pauses                  each pause: {start, end, ms, after (index of the
                              word before it), location: mid | boundary | None}
    """
    out = {"speaking_time_s": 0.0, "span_s": 0.0, "filled": 0.0, "pause_count": 0, "pauses_per_min": None,
           "mean_pause_ms": None, "mid_clause_pauses_per_min": None, "boundary_pauses_per_min": None,
           "morae": None, "articulation_rate": None, "speech_rate": None, "mean_length_of_run": None,
           "filled_pause_count": None, "pauses": []}
    if not segments:
        return out
    gaps = [(a[1], b[0]) for a, b in zip(segments, segments[1:])]
    out["pauses"] = [{"start": round(a, 3), "end": round(b, 3), "ms": round((b - a) * 1000), "after": None,
                      "location": None} for a, b in gaps]
    phon = sum(e - s for s, e in segments)
    span = segments[-1][1] - segments[0][0]
    minutes = span / 60 if span > 0 else None
    out.update(speaking_time_s=round(phon, 3), span_s=round(span, 3),
               filled=round(min(segments[-1][1] / limit_s, 1.0), 3) if limit_s else None,
               pause_count=len(gaps),
               pauses_per_min=round(len(gaps) / minutes, 2) if minutes else None,
               mean_pause_ms=round(sum(b - a for a, b in gaps) / len(gaps) * 1000, 1) if gaps else None)
    words = [w for w in words if w.get("word", "").strip()]
    if not words:
        return out
    toks, owner = _align(words)
    morae_of, last_tok = [0] * len(words), [None] * len(words)
    fillers = 0
    for k, (t, i) in enumerate(zip(toks, owner)):
        morae_of[i] += count_morae(t.kana)
        last_tok[i] = k
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        if t.surface in _FILLERS_ALWAYS or (
                t.surface in _FILLERS_UNLESS_NOUN and not (nxt and nxt.pos1 in ("名詞", "代名詞"))):
            fillers += 1
    boundary = 0
    for pause in out["pauses"]:
        # the word that ends where this pause starts (words are snapped to the stretches)
        i = max((j for j, w in enumerate(words) if w["end"] <= pause["start"] + 0.05), default=None)
        at_boundary = i is not None and last_tok[i] is not None and is_clause_boundary(toks, last_tok[i])
        pause.update(after=i, location="boundary" if at_boundary else "mid")
        boundary += at_boundary
    morae = sum(morae_of)
    out.update(morae=morae,
               articulation_rate=round(morae / phon, 3) if phon > 0 else None,
               speech_rate=round(morae / span, 3) if span > 0 else None,
               mean_length_of_run=round(morae / (len(gaps) + 1), 2),
               mid_clause_pauses_per_min=round((len(gaps) - boundary) / minutes, 2) if minutes else None,
               boundary_pauses_per_min=round(boundary / minutes, 2) if minutes else None,
               filled_pause_count=fillers)
    return out
