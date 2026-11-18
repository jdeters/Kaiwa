"""Feedback between deliveries: after the first telling (or the first run of a
role-play) only.

At most `feedback_targets` targets, chosen by Claude from the transcript of
telling 1 against the story, ranked: meaning changed, then a wrong word, then
grammar; minor inflection slips are left alone unless they change the meaning.
Each target is a prompt-style cue ("Which word?"), never an explanation up
front: the learner hears their own clip, tries again, and only then sees the
model (Lyster & Saito 2010: prompts before recasts). The model is the story's
own line, already validated, never newly generated Japanese.

Speech recognition is not a faithful record of what was said, so the
feedback is silent (timing only) when Whisper's confidence is below
`feedback_min_confidence`, and Claude is told to pass over anything that could
be a mishearing. A false correction is worse than a missed one.
"""
import re

CATEGORIES = ("meaning", "word", "grammar")      # in order of priority

SCHEMA = {
    "type": "object",
    "properties": {"targets": {"type": "array", "items": {
        "type": "object",
        "properties": {"line": {"type": "integer"}, "said": {"type": "string"},
                       "category": {"type": "string", "enum": list(CATEGORIES)},
                       "cue": {"type": "string"}, "why": {"type": "string"}},
        "required": ["line", "said", "category", "cue", "why"], "additionalProperties": False}}},
    "required": ["targets"],
    "additionalProperties": False,
}

SYSTEM = (
    "You are a Japanese teacher giving brief feedback to a beginner who just retold a short story aloud. "
    "You get the story and an automatic transcript of their retelling. The transcript comes from speech "
    "recognition and is often wrong: odd words that sound like the right ones (キス焼き for すき焼き) are "
    "almost always recognition errors, not the learner's. Flag only what you are confident the learner "
    "actually said wrong, in order of priority: (1) meaning: what they said changes what happened; (2) "
    "word: a wrong word that a native speaker would notice; (3) grammar: a wrong particle or form that a "
    "native speaker would notice. Leave alone: retelling in their own words, leaving things out, minor "
    "inflection slips that don't change the meaning, style, and anything that could be a mishearing. "
    "For each target: line = the index of the story line they were trying to say; said = their words, "
    "copied exactly from the transcript; cue = a 1–3 word English prompt that makes them think, not the "
    "answer (\"Which word?\", \"Particle?\", \"Verb form?\", \"Who?\"); why = one short English sentence "
    "for after they've tried again. Return JSON targets []: empty is a good answer.")


ROLEPLAY_SYSTEM = (
    "You are a Japanese teacher giving brief feedback to a beginner after a spoken role-play. You get each "
    "turn: what the partner said, a model answer, and an automatic transcript of what the learner answered "
    "(answers separated by ' / '). The transcript comes from speech recognition and is often wrong: odd "
    "words that sound like the right ones are almost always recognition errors, not the learner's. The "
    "learner may answer in their own words; that is fine. Flag only what you are confident the learner "
    "actually said wrong, in order of priority: (1) meaning: the answer doesn't do what the turn needed, or "
    "says something else; (2) word: a wrong word a native speaker would notice; (3) grammar: a wrong particle "
    "or form a native speaker would notice. Leave alone: different wording, minor inflection slips that "
    "don't change the meaning, style, and anything that could be a mishearing. For each target: line = the "
    "turn number; said = their words, copied exactly from the transcript; cue = a 1–3 word English prompt "
    "that makes them think, not the answer (\"How many?\", \"Particle?\", \"Ask the price?\"); why = one "
    "short English sentence for after they've tried again. Return JSON targets []: empty is a good answer.")


def request(lines: list, transcript: str, n: int, context: list | None = None) -> str:
    if context is not None:              # a role-play: each turn's partner line and model answer
        turns = "\n".join(f"{k}. Partner: {c}\n   Model answer: {l['japanese']}  —  {l.get('english', '')}"
                          for k, (c, l) in enumerate(zip(context, lines)))
        return (f"The turns:\n{turns}\n\nTranscript of the learner's answers, in turn order:\n{transcript}\n\n"
                f"At most {n} targets.")
    story = "\n".join(f"{k}. {l['japanese']}  —  {l.get('english', '')}" for k, l in enumerate(lines))
    return (f"The story:\n{story}\n\nTranscript of the retelling:\n{transcript}\n\n"
            f"At most {n} targets.")


_SKIP = re.compile(r"[\s、。，．,.!！?？「」『』・]")


def _plain(text: str) -> str:
    return _SKIP.sub("", text or "")


def choose(draft, lines: list, transcript: str, confidence: float | None, cfg: dict,
           context: list | None = None) -> dict:
    """draft(messages) -> {"targets": [...]} (the LLM, mockable). Returns
    {"status": ok | unsure | none, "targets": [...]}: unsure = the transcript
    isn't trusted (or there is none), so nothing is corrected. Exceptions from
    draft propagate (the caller shows timing only)."""
    if not _plain(transcript) or confidence is None or confidence < cfg["feedback_min_confidence"]:
        return {"status": "unsure", "targets": []}
    out = draft([{"role": "user", "content": request(lines, transcript, cfg["feedback_targets"], context)}])
    heard, seen, targets = _plain(transcript), set(), []
    for t in out.get("targets") or []:
        line, said = t.get("line"), t.get("said", "")
        if not isinstance(line, int) or not 0 <= line < len(lines) or line in seen:
            continue
        if t.get("category") not in CATEGORIES or not _plain(said) or _plain(said) not in heard:
            continue                              # not what the transcript says: not trusted
        seen.add(line)
        targets.append({"line": line, "said": said, "category": t["category"],
                        "cue": t.get("cue", "").strip() or "Try that again?", "why": t.get("why", "")})
    targets.sort(key=lambda t: CATEGORIES.index(t["category"]))
    targets = targets[:cfg["feedback_targets"]]
    return {"status": "ok" if targets else "none", "targets": targets}


def locate(said: str, words: list) -> tuple | None:
    """(start, end) seconds of the words that hold `said` in a delivery's
    words [{"word", "start", "end"}], for replaying the learner's own clip."""
    text, owner = "", []
    for k, w in enumerate(words):
        piece = _plain(w["word"])
        text += piece
        owner += [k] * len(piece)
    target = _plain(said)
    at = text.find(target) if target else -1
    if at < 0:
        return None
    first, last = owner[at], owner[at + len(target) - 1]
    return words[first]["start"], words[last]["end"]


def missed_items(model: str, said: str, profile) -> list:
    """The known words and grammar of the model line that what you said
    lacks: what a target was about (スーパーマーケットを行きました for 〜に行きました:
    particle.ni.destination). They come back in the next warm-up (the North
    Star: repeated errors become due items), in the model's order."""
    from ..roleplay import tracking
    have = set(tracking.words_in(said, profile)) | {g for _, _, g in tracking.grammar_spans(said, profile)}
    want = tracking.words_in(model, profile) + [g for _, _, g in tracking.grammar_spans(model, profile)]
    return [i for i in dict.fromkeys(want) if i not in have]
