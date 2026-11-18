"""What happens to known words in typed roleplay, and which ones a scene uses.

A separate log, never an Anki grade (ROLEPLAY.md): Anki stays the only source
of grades. Reading a word isn't recall, and no study shows whether in-context
evidence should move a spaced-repetition schedule. Events, by lemma (the
word ids of the learner profile, so 見ました and みる are both 見る):

  exposure  the partner wrote it (you read it)
  reading   you tapped it for its furigana
  meaning   you tapped it again for its English
  hint      a hint gave it to you
  use       you wrote it, and it wasn't part of a marked mistake
            (detail: "repaired" after your fix, "hint" if a hint gave it)
  error     you wrote it inside a marked mistake that stayed wrong

What the log is used for: a word you looked up or got wrong comes back soon
in a new scene; a word a recent scene was built around is left for a while,
so it meets new frames rather than the same one.
"""
import random
import time

from ..fluency.eligibility import DAY
from ..learner import morph
from ..learner.profile import Profile


# ------------------------------------------------------------------ words in a text

def word_spans(text: str, profile: Profile) -> list:
    """[(start char, end char, word id)] of the known words in text."""
    toks = morph.tokenize(text)
    return [(toks[i].start, toks[j - 1].end, w) for i, j, w in profile.word_spans(toks)]


def words_in(text: str, profile: Profile) -> list:
    """The known word ids in text, once each, in order."""
    return list(dict.fromkeys(w for _, _, w in word_spans(text, profile)))


def learner_events(attempts: list, hinted: set, profile: Profile) -> list:
    """[(word id, kind, detail)] for a finished learner reply. attempts: the
    versions sent ({text, errors}), first to last. A word inside a mark in the
    final version is an error; one marked in the first but fine in the final
    is a repaired use."""
    def marked(att):
        spans = []
        for e in att.get("errors") or ():
            at = att["text"].find(e["wrong"]) if e.get("wrong") else -1
            if at >= 0:
                spans.append((at, at + len(e["wrong"])))
        return {w for a, b, w in word_spans(att["text"], profile) if any(a < y and x < b for x, y in spans)}

    first, last = attempts[0], attempts[-1]
    wrong_first, wrong_last = marked(first), marked(last)
    out = []
    for w in words_in(last["text"], profile):
        if w in wrong_last:
            out.append((w, "error", ""))
        else:
            out.append((w, "use", "hint" if w in hinted else "repaired" if w in wrong_first else ""))
    return out


def unresolved_errors(events: list, since: float) -> list:
    """Words you got wrong in roleplay since `since`, and haven't written
    correctly (without a hint) after: most recent mistake first."""
    last_error, last_fine = {}, {}
    for e in events:
        if e["ts"] < since:
            continue
        if e["kind"] == "error":
            last_error[e["item_id"]] = max(last_error.get(e["item_id"], 0), e["ts"])
        elif e["kind"] == "use" and e.get("detail") != "hint":
            last_fine[e["item_id"]] = max(last_fine.get(e["item_id"], 0), e["ts"])
    return [w for w, ts in sorted(last_error.items(), key=lambda kv: -kv[1]) if last_fine.get(w, 0) < ts]


# ------------------------------------------------------------------ the scene's words

def due_at(record: dict) -> float | None:
    """When Anki next schedules the word: the soonest of its cards' last review
    + interval. None without review data."""
    dues = [c["last_review"] + c.get("interval", 0) * DAY for c in record.get("cards") or ()
            if c.get("last_review") and c.get("type") == 2]
    return min(dues) if dues else None


def pick_words(items: list, profile: Profile, events: list, cfg: dict, now: float | None = None,
               rng: random.Random | None = None) -> list:
    """The word pool a scene chooses from, best first (`roleplay_pool_words`):
    1. looked up or got wrong in roleplay lately (`roleplay_reuse_days`), and
       not written correctly since;
    2. due in Anki now or soon (`roleplay_due_window_days`), most overdue first;
    3. the rest, by how soon they're due.
    A word a scene was built around in the last `roleplay_fresh_sessions`
    sessions goes to the back. events: [{item_id, kind, ts, session_id}] (all
    roleplay events); targeted words are logged as kind "target"."""
    now = time.time() if now is None else now
    rng = rng or random.Random()
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    recent_sessions = sorted({e["session_id"] for e in events if e["kind"] == "target"})[-cfg["roleplay_fresh_sessions"]:]
    stale = {e["item_id"] for e in events if e["kind"] == "target" and e["session_id"] in recent_sessions}
    since = now - cfg["roleplay_reuse_days"] * DAY
    trouble, fine = {}, {}
    for e in events:
        if e["ts"] < since:
            continue
        if e["kind"] in ("reading", "meaning", "error"):
            trouble[e["item_id"]] = max(trouble.get(e["item_id"], 0), e["ts"])
        elif e["kind"] == "use" and e.get("detail") != "hint":
            fine[e["item_id"]] = max(fine.get(e["item_id"], 0), e["ts"])
    reuse = {w for w, ts in trouble.items() if fine.get(w, 0) < ts}

    def key(t):
        due = due_at(records.get(t["item"], {}))
        soon = due is not None and due <= now + cfg["roleplay_due_window_days"] * DAY
        tier = 0 if t["item"] in reuse else 1 if soon else 2
        return (t["item"] in stale, tier, due if due is not None else float("inf"), rng.random())

    words = [t for t in items if t["kind"] == "word"]
    return sorted(words, key=key)[:cfg["roleplay_pool_words"]]


def pick_grammar(items: list, events: list, cfg: dict, rng: random.Random | None = None) -> list:
    """Grammar for the pool: random, but not what the last scene was built around."""
    rng = rng or random.Random()
    last = max((e["session_id"] for e in events if e["kind"] == "target"), default=None)
    recent = {e["item_id"] for e in events if e["kind"] == "target" and e["session_id"] == last}
    gram = [t for t in items if t["kind"] == "grammar"]
    fresh = [t for t in gram if t["item"] not in recent] or gram
    return rng.sample(fresh, min(cfg["roleplay_pool_grammar"], len(fresh)))


# ------------------------------------------------------------------ reading

def tag_tokens(text: str, profile: Profile) -> list:
    """Per display segment of text (one per token, in order): {"item", "w"} for
    tokens of a known word (w numbers the word, so 土曜 + 日 reveal together),
    {} otherwise. Known words' furigana starts hidden."""
    toks = morph.tokenize(text)
    out = [{} for _ in toks]
    for n, (i, j, w) in enumerate(profile.word_spans(toks)):
        for k in range(i, j):
            out[k] = {"item": w, "w": n}
    return out
