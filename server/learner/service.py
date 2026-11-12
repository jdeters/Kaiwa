"""Glue between the web app and the learner model: the profile (what's
known, from Anki and the textbook lessons), its fluency-eligible cut, the
grammar settings, and furigana display tokens."""
import os
import threading
from datetime import date

from ..fluency import config as fluency_config
from ..fluency import eligibility
from . import anki, display, grammar, ime, morph, validator
from . import profile as profile_store
from .profile import SNAPSHOT_PATH, Profile

NO_PROFILE = "No learner profile yet — with Anki open, run: .venv/bin/python -m server.learner build"

_lock = threading.Lock()
_cache = {"mtime": None, "profile": None, "concepts": None, "ime": None,
          "eligible_key": None, "eligible": None, "eligible_report": None,
          "readable_key": None, "readable": None}


def profile() -> Profile | None:
    """The learner profile, reloaded whenever the snapshot is rebuilt."""
    try:
        mtime = os.path.getmtime(SNAPSHOT_PATH)
    except OSError:
        return None
    with _lock:
        if _cache["mtime"] != mtime:
            _cache.update(mtime=mtime, profile=Profile.load(), concepts=grammar.load_concepts(), ime=None)
        return _cache["profile"]


def _cut(p: Profile, cfg: dict, which: str) -> tuple:
    """The profile cut by the entry gate with `cfg`'s thresholds, cached per
    snapshot, lesson choices and day. Returns (Profile, report)."""
    lcfg = profile_store.load_config()
    key = (_cache["mtime"], repr(lcfg.get("textbooks")), repr(lcfg.get("grammar_on")),
           repr(lcfg.get("grammar_off")), date.today(), repr(sorted(cfg.items())))
    with _lock:
        if _cache[f"{which}_key"] != key:
            snap, report = eligibility.eligible_snapshot(
                p.snapshot, cfg, profile_store.config_lesson_dates(lcfg),
                lambda lessons: grammar.known_concepts(lessons, lcfg.get("grammar_on") or (),
                                                       lcfg.get("grammar_off") or ()))
            _cache.update({f"{which}_key": key, which: Profile(snap), f"{which}_report": report})
        return _cache[which], _cache[f"{which}_report"]


def eligible() -> Profile | None:
    """The profile cut down to fluency material (R1, server/fluency/eligibility.py):
    what generated Japanese may use. Recomputed when the snapshot, the lesson
    choices or the day change; prepare_session() refreshes it at session start.
    A snapshot built before R1 has no evidence to judge by: the whole profile
    is used until the next import."""
    p = profile()
    if p is None:
        return None
    if not p.snapshot.get("evidence"):
        _cache["eligible_report"] = {"stale": True}
        return p
    return _cut(p, fluency_config.load(), "eligible")[0]


def readable() -> Profile | None:
    """The known set for typed roleplay (reading and writing): words whose Anki
    card has graduated to review, without the fluency gate's stability and
    recall-now thresholds (`roleplay_word_*` in content/fluency.yaml). Reading
    needs recognition, not the instant retrieval speaking does, so this is
    wider than eligible(); grammar is the same 14-day rule."""
    p = profile()
    if p is None:
        return None
    if not p.snapshot.get("evidence"):
        return p
    cfg = fluency_config.load()
    cfg = {**cfg, "word_min_interval_days": cfg["roleplay_word_min_interval_days"],
           "word_min_stability_days": cfg["roleplay_word_min_interval_days"],
           "word_min_retrievability": cfg["roleplay_word_min_retrievability"]}
    return _cut(p, cfg, "readable")[0]


def prepare_session() -> dict:
    """At session start: refresh the profile from Anki (read-only) so eligibility
    reflects today's reviews. If Anki isn't reachable, the last snapshot is used
    and the session goes ahead with a warning. Returns {"warning", "eligible"}."""
    warning = None
    try:
        profile_store.save(profile_store.build(profile_store.load_config()))
    except anki.AnkiError:
        warning = "Anki isn't reachable, so this session uses your last imported cards."
    except Exception as e:   # a broken import must not block practice
        warning = f"Couldn't refresh from Anki ({e}); using your last imported cards."
    eligible()
    report = _cache.get("eligible_report") or {}
    if report.get("stale"):
        warning = (warning + " " if warning else "") + "Update from Anki once to apply the fluency rules."
    return {"warning": warning, "eligible": report}


def status() -> dict:
    p = profile()
    if p is None:
        return {"available": False, "reason": NO_PROFILE}
    snap = p.snapshot
    books = {b["id"]: b for b in grammar.list_textbooks()}
    return {
        "available": True,
        "textbooks": [{**books.get(book, {"id": book, "title": book, "short": book}), "lessons": lessons}
                      for book, lessons in p.textbooks.items() if lessons],
        "built_at": snap.get("built_at"),
        "words": len(p.lemmas) + sum(1 for w in snap["words"] if w["lemma"].startswith("reading:")),
        "kanji": len(p.kanji),
        "grammar": len(p.grammar),
    }


def rebuild() -> dict:
    """Re-import from Anki. Raises anki.AnkiError if Anki isn't reachable."""
    profile_store.save(profile_store.build(profile_store.load_config()))
    return {**status(), "reading_gaps": reading_gaps()}   # profile() notices the new snapshot by its mtime


def grammar_settings() -> dict:
    """For Settings: every textbook with the lessons studied in it, and the app's
    grammar points by category — each with where the books teach it and whether
    the learner has it."""
    cfg = profile_store.load_config()
    selection = profile_store.config_textbooks(cfg)
    on, off = set(cfg.get("grammar_on") or ()), set(cfg.get("grammar_off") or ())
    books = grammar.list_textbooks()
    known = grammar.known_concepts(selection, on, off)
    taught = grammar.taught_in([b["id"] for b in books])
    short = {b["id"]: b["short"] for b in books}
    concepts, categories = grammar.load_concepts(), grammar.load_categories()
    groups = {cat: [] for cat in categories}
    for cid, c in concepts.items():
        groups.setdefault(c.get("category", "other"), []).append({
            "id": cid, "name": c["name"], "gloss": c["gloss"], "example": show(c.get("example", "")),
            "known": cid in known,
            "taught": [{"book": b, "short": short[b], "lesson": n} for b, n in taught.get(cid, [])]})
    return {"books": [{**b, "lessons": selection.get(b["id"], [])} for b in books],
            "on": sorted(on), "off": sorted(off),
            "categories": [{"id": cat, "name": categories.get(cat, cat.title()), "concepts": items}
                           for cat, items in groups.items() if items]}


def set_grammar(textbooks: dict, on: list, off: list) -> dict:
    """Save the lessons studied in each book and the grammar adjustments. Grammar
    applies at once; the lessons' textbook words need a re-import, done now if
    Anki is reachable."""
    textbooks = {book: sorted({int(n) for n in lessons}) for book, lessons in textbooks.items() if lessons}
    cfg = profile_store.load_config()
    lessons_changed = profile_store.config_textbooks(cfg) != textbooks
    profile_store.save_config_grammar(textbooks, on, off)
    words_updated = False
    if lessons_changed:
        try:
            rebuild()
            words_updated = True
        except anki.AnkiError:
            pass
    p = profile()
    if p is not None and not words_updated:   # grammar only, in the existing profile
        snap = {k: v for k, v in p.snapshot.items() if k not in ("textbook", "lesson", "lessons")}
        snap.update(textbooks=textbooks, grammar=sorted(grammar.known_concepts(textbooks, on, off)))
        profile_store.save(snap)
    return {**status(), "words_stale": lessons_changed and not words_updated}


def _lesson_ranges(lessons: list) -> str:
    """[1, 2, 3, 5, 7, 8] → "1–3, 5, 7–8"."""
    out, run = [], []
    for n in sorted(lessons):
        if run and n != run[-1] + 1:
            out.append(f"{run[0]}–{run[-1]}" if len(run) > 1 else str(run[0]))
            run = []
        run.append(n)
    if run:
        out.append(f"{run[0]}–{run[-1]}" if len(run) > 1 else str(run[0]))
    return ", ".join(out)


def reading_gaps(p: Profile | None = None) -> list:
    """Learned kanji words the app handles differently from their card's reading
    (UniDic reads 私 わたくし, the card わたし). Checked after every import, so a
    new mismatch shows up there instead of mid-practice:
    - the kanji and kana spellings are tracked as two different words;
    - the word is a practice target but can't be tracked when written in kanji."""
    p = p or profile()
    out = []
    targets = set(p.word_list())

    def whole(text, sound=None):
        """The word id when text parses as one tracked word (and, for kana, as
        that same sound: いれる read as a form of いる is the tokenizer guessing
        between words, not a tracking mismatch)."""
        toks = morph.tokenize(text)
        spans = p.word_spans(toks)
        if len(spans) != 1 or spans[0][:2] != (0, len(toks)):
            return None
        if sound and "".join(t.lform for t in toks) != sound:
            return None
        return spans[0][2]

    for orth, reading in sorted(p.kanji_readings.items()):
        as_kanji, as_kana = whole(orth), whole(reading, reading)
        if as_kanji and as_kana and as_kanji != as_kana:
            out.append(f"{orth} and {reading} are tracked as different words ({as_kanji} / {as_kana})")
        elif as_kana in targets and not as_kanji and orth in p.lemmas:
            out.append(f"{orth} ({reading}) is a practice target but isn't tracked when written in kanji")
    return out


def tokens(text: str, reading: str | None = None, tags: list | None = None) -> list:
    """Chat-UI tokens for a partner message (also used when a session is reloaded):
    every kanji kept, with furigana from the model's reading where it fixes UniDic's.
    tags: per-token extras (roleplay.tracking.tag_tokens)."""
    return display.kaiwa_tokens(display.render(text, profile(), reading or None, all_kanji=True), tags)


def show(text: str) -> str:
    """Japanese as the learner should see it (unknown kanji → kana)."""
    return display.render(text, profile()).display if text and profile() else text


def check(text: str) -> validator.Result:
    return validator.validate(text, eligible(), _cache["concepts"])


def ime_table() -> dict:
    """Kana → learned-kanji suggestions for typing (built once per profile)."""
    p = profile()
    if p is None:
        return {}
    if _cache["ime"] is None:
        _cache["ime"] = ime.table(p)
    return _cache["ime"]
