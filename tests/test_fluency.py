"""Fluency-practice tests (FLUENCY.md), by requirement.

Run: .venv/bin/python -m pytest tests/
"""
import os
import re
from datetime import date, timedelta

import pytest

from server.fluency import config as fluency_config
from server.fluency import eligibility as E
from server.learner import grammar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = fluency_config.load()
NOW = 1_800_000_000.0                       # a fixed "now", epoch seconds
DAY = E.DAY


def card(**kw):
    """A reviewed card at the threshold, reviewed just now; override any field."""
    return {"id": 1, "type": E.REVIEW, "interval": 21, "lapses": 0, "leech": False,
            "last_review": NOW, **kw}


# ---------------------------------------------------------------- R1 config

SPEC_KEYS = {   # §5 of the spec, plus word_min_retrievability (R1 threshold basis)
    "word_min_stability_days": 21, "word_min_interval_days": 21, "word_max_lapses": 4,
    "grammar_min_days_since_chapter": 14, "scene_target_words": 5, "scene_target_grammar": 2,
    "max_repair_attempts": 3, "max_regenerations": 2, "pause_min_ms": 250, "comprehension_gate": 0.8,
    "latency_window": 10, "cv_min_obs": 5, "slowness_cap": 2.0, "staleness_days": 7,
    "w_slow": 1.0, "w_var": 1.0, "w_stale": 0.5, "w_new": 1.5, "w_error": 1.0,
    "automatized_cv": 0.2, "automatized_damping": 0.25, "retell_limits_s": [90, 60, 45],
    "playback_rate_initial": 0.9, "playback_rate_step": 0.05, "playback_rate_min": 0.8,
    "playback_rate_max": 1.3, "setting_repeat_prob": 0.6, "max_corrections_per_turn": 1,
    "word_min_retrievability": 0.9,
}


def test_config_has_every_spec_key_with_its_default():
    for key, value in SPEC_KEYS.items():
        assert CFG[key] == value, key


def test_config_overrides_reject_unknown_keys(tmp_path):
    (tmp_path / "fluency.yaml").write_text("word_max_lapses: 2\n", encoding="utf-8")
    assert fluency_config.load(str(tmp_path / "fluency.yaml"))["word_max_lapses"] == 2
    (tmp_path / "fluency.yaml").write_text("word_max_lapse: 2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        fluency_config.load(str(tmp_path / "fluency.yaml"))


# ---------------------------------------------------------------- R1 eligibility

def test_retrievability_is_ninety_percent_at_stability():
    assert E.retrievability(21, 21) == pytest.approx(0.9)
    assert E.retrievability(0, 21) == 1.0
    assert E.retrievability(60, 21) < 0.9 < E.retrievability(10, 21)


def test_new_card_is_ineligible():
    assert E.card_eligible(card(type=0), CFG, NOW) == (False, "not in review")


def test_learning_and_relearning_cards_are_ineligible():
    for t in (1, 3):
        assert not E.card_eligible(card(type=t), CFG, NOW)[0]


def test_card_below_threshold_is_ineligible():
    assert E.card_eligible(card(interval=20), CFG, NOW) == (False, "interval below threshold")
    assert E.card_eligible(card(stability=20.5), CFG, NOW) == (False, "stability below threshold")


def test_leech_is_ineligible():
    assert E.card_eligible(card(leech=True), CFG, NOW) == (False, "leech")
    assert E.card_eligible(card(lapses=5), CFG, NOW) == (False, "too many lapses")
    assert E.card_eligible(card(lapses=4), CFG, NOW)[0]


def test_card_at_or_above_threshold_is_eligible():
    assert E.card_eligible(card(), CFG, NOW) == (True, "eligible")
    assert E.card_eligible(card(interval=200), CFG, NOW)[0]
    assert E.card_eligible(card(interval=5, stability=30), CFG, NOW)[0]   # FSRS stability wins


def test_overdue_card_whose_recall_has_decayed_is_ineligible():
    # interval 21, last reviewed 60 days ago: R = (1 + 19/81·60/21)^-0.5 ≈ 0.77
    assert E.card_eligible(card(last_review=NOW - 60 * DAY), CFG, NOW) == \
        (False, "predicted recall now below threshold")
    assert E.card_eligible(card(last_review=NOW - 20 * DAY), CFG, NOW)[0]


def test_grammar_chapter_needs_fourteen_days():
    today = date(2026, 11, 1)
    assert not E.lesson_eligible(today - timedelta(days=13), today, CFG)
    assert E.lesson_eligible(today - timedelta(days=14), today, CFG)
    assert not E.lesson_eligible(None, today, CFG)              # no completion date


def _snapshot():
    return {
        "words": [
            {"lemma": "映画", "reading": "えいが", "cards": [card(id=1)]},
            {"lemma": "財布", "reading": "さいふ", "cards": [card(id=2, interval=3)]},
            {"lemma": "reading:あした", "reading": "あした", "textbook_lessons": [["jfbp-r4-kana", 6]]},
            {"lemma": "reading:たのしい", "reading": "たのしい", "textbook_lessons": [["jfbp-r4-kana", 11]]},
        ],
        "phrases": [{"kana": "いってきます", "textbook_lessons": [["jfbp-r4-kana", 11]]}],
        "grammar": ["verb.masu", "adj.past"],
        "kana_spellings": {"あした": [["明日", True]], "たのしい": [["楽しい", True]]},
        "evidence": True,
    }


def test_eligible_snapshot_keeps_only_well_known_material():
    now = NOW
    today = date.fromtimestamp(now)
    dates = {"jfbp-r4-kana": {6: today - timedelta(days=30), 11: today - timedelta(days=4)}}
    snap, report = E.eligible_snapshot(_snapshot(), CFG, dates,
                                       lambda lessons: grammar.known_concepts(lessons), now)
    assert [w["lemma"] for w in snap["words"]] == ["映画", "reading:あした"]
    assert snap["phrases"] == []                                   # lesson 11: only 4 days ago
    assert "verb.masu" in snap["grammar"] and "adj.past" not in snap["grammar"]   # lesson 6 yes, 11 no
    assert set(snap["kana_spellings"]) == {"あした"}
    assert report["lessons"] == {"jfbp-r4-kana": [6]}


# ---------------------------------------------------------------- R1 integration

def _core_deck(note, kanji, kana, meaning, **kw):
    c = {"note": note, "cardId": 100 + note, "deckName": "Core 2000", "type": E.REVIEW,
         "interval": 30, "lapses": 0, "mod": int(NOW),
         "fields": {"W": {"value": kanji}, "R": {"value": kana}, "M": {"value": meaning}}}
    c.update(kw)
    return c


CORE_CFG = {"textbooks": {"jfbp-r4-kana": {"6": "2026-09-01"}}, "sources": [
    {"deck": "Core 2000", "word_field": "W", "reading_field": "R", "meaning_field": "M",
     "include": "studied", "kanji": True}]}


def test_build_with_mocked_ankiconnect_feeds_eligibility(mock_anki):
    from server.learner import profile as P
    mock_anki({"Core 2000": [
        _core_deck(1, "映画", "えいが", "movie"),
        _core_deck(2, "財布", "さいふ", "wallet", interval=4),               # too young
        _core_deck(3, "鍵", "かぎ", "key"),                                  # a leech
        _core_deck(4, "傘", "かさ", "umbrella", type=0, interval=0)]},       # new: not imported
        leeches={103})
    snap = P.build(CORE_CFG)
    assert snap["evidence"] and {"映画", "財布", "鍵"} <= {w["lemma"] for w in snap["words"]}
    eligible, _ = E.eligible_snapshot(snap, CFG, P.config_lesson_dates(CORE_CFG),
                                      lambda lessons: grammar.known_concepts(lessons), NOW)
    lemmas = {w["lemma"] for w in eligible["words"]}
    assert "映画" in lemmas and "財布" not in lemmas and "鍵" not in lemmas


def test_unreachable_anki_uses_last_snapshot_with_a_warning(mock_anki, monkeypatch):
    from server.learner import profile as P, service
    mock_anki(unreachable=True)
    saved = []
    monkeypatch.setattr(P, "save", lambda snap, path=None: saved.append(snap))
    monkeypatch.setattr(P, "load_config", lambda path=None: CORE_CFG)
    result = service.prepare_session()          # must not raise
    assert "Anki isn't reachable" in result["warning"] and saved == []


# ---------------------------------------------------------------- R1 read-only Anki

WRITE_ACTIONS = ("answerCards", "addNote", "addNotes", "updateNoteFields", "updateNote", "addTags",
                 "removeTags", "setEaseFactors", "setSpecificValueOfCard", "suspend", "unsuspend",
                 "forgetCards", "relearnCards", "setDueDate", "changeDeck", "deleteNotes",
                 "deleteDecks", "createDeck", "storeMediaFile", "importPackage", "guiAnswerCard")


def test_no_ankiconnect_write_actions_anywhere():
    used = set()
    for folder in ("server", "web"):
        for dirpath, _, files in os.walk(os.path.join(ROOT, folder)):
            for name in files:
                if name.endswith((".py", ".js")):
                    with open(os.path.join(dirpath, name), encoding="utf-8") as f:
                        used |= set(re.findall(r'call\(\s*"(\w+)"', f.read()))
    assert used and not used & set(WRITE_ACTIONS), used
    assert used <= {"findCards", "cardsInfo", "deckNames", "getReviewsOfCards", "version"}, used


# ---------------------------------------------------------------- R1 lesson dates

def test_lesson_dates_kept_and_new_lessons_dated_today(tmp_path):
    from server.learner import profile as P
    cfg = tmp_path / "learner.yaml"
    cfg.write_text('textbooks: {"jfbp-r4-kana": {"1": "2026-10-10"}}\nsources: []\n', encoding="utf-8")
    P.save_config_grammar({"jfbp-r4-kana": [1, 2]}, path=str(cfg), today=date(2026, 11, 1))
    dates = P.config_lesson_dates(P.load_config(str(cfg)))["jfbp-r4-kana"]
    assert dates == {1: date(2026, 10, 10), 2: date(2026, 11, 1)}
    assert P.config_lesson_dates({"textbooks": {"b": [3]}}) == {"b": {3: None}}   # older list form


# ---------------------------------------------------------------- R2 grammar detectors

from server.learner import morph, validator                      # noqa: E402
from server.learner.profile import Profile                       # noqa: E402

CONCEPTS = grammar.load_concepts()
DETECTED = [cid for cid, c in CONCEPTS.items() if c.get("enforced_by") != "vocabulary"]


def _detected(text: str, cid: str) -> bool:
    return any(cid in h.options for h in grammar.detect(morph.tokenize(text)))


def test_every_grammar_point_has_a_pattern_and_examples():
    for cid, c in CONCEPTS.items():
        assert c.get("pattern"), cid
        assert len(c["positive_examples"]) >= 3 and len(c["negative_examples"]) >= 3, cid


@pytest.mark.parametrize("cid", DETECTED)
def test_detector_matches_its_positive_examples(cid):
    for text in CONCEPTS[cid]["positive_examples"]:
        assert _detected(text, cid), f"{cid}: {text}"


@pytest.mark.parametrize("cid", DETECTED)
def test_detector_rejects_its_negative_examples(cid):
    for text in CONCEPTS[cid]["negative_examples"]:
        assert not _detected(text, cid), f"{cid}: {text}"


# ---------------------------------------------------------------- R2 lemma matching

@pytest.mark.parametrize("text,lemma,reading", [
    ("食べませんでした", "食べる", "たべる"),
    ("飲みました", "飲む", "のむ"),
    ("行きます", "行く", "いく"),
    ("来ません", "来る", "くる"),
    ("見ました", "見る", "みる"),
    ("寒くないです", "寒い", "さむい"),
    ("高かった", "高い", "たかい"),
    ("分かります", "分かる", "わかる"),
    ("わかります", "分かる", "わかる"),           # kana spelling → the same lemma
    ("書いて", "書く", "かく"),
    ("待って", "待つ", "まつ"),
    ("勉強しました", "勉強", "べんきょう"),
])
def test_conjugated_and_variant_forms_map_to_their_lemma(text, lemma, reading):
    t = morph.tokenize(text)[0]
    assert (t.lemma, t.lform) == (lemma, reading)


# ---------------------------------------------------------------- R2 coverage

def _scene_profile():
    words = [{"lemma": l, "reading": r, "meaning": "", "tier": "familiar", "source": "test", "lesson": None}
             for l, r in [("友達", "ともだち"), ("映画", "えいが"), ("見る", "みる"), ("本", "ほん"),
                          ("読む", "よむ"), ("昨日", "きのう"), ("やる", "やる")]]
    return Profile({"textbook": "jfbp-r4-kana", "lesson": 10, "phrases": [], "words": words,
                    "grammar": sorted(grammar.concepts_through(grammar.load_textbook("jfbp-r4-kana"), 10))})


def test_one_unknown_word_fails_and_the_swap_passes():
    p = _scene_profile()
    bad = validator.validate("昨日、友達と映画を見ました。雑誌を読みました。", p)
    assert [v.text for v in bad.violations] == ["雑誌"]
    assert validator.validate("昨日、友達と映画を見ました。本を読みました。", p).ok


def test_cast_names_and_numerals_pass_other_names_fail():
    p = _scene_profile()
    names = {"田中", "ジャスティン"}
    assert validator.validate("田中さんは3時に本を読みました。", p, names=names).ok
    assert validator.validate("ジャスティンさんと映画を見ました。", p, names=names).ok
    r = validator.validate("鈴木さんと映画を見ました。", p, names=names)
    assert [v.text for v in r.violations] == ["鈴木"]


def test_kanji_homophones_of_known_words_fail():
    p = _scene_profile()
    assert validator.validate("やります。", p).ok
    assert not validator.validate("殺ります。", p).ok             # sounds like やる; another word


# ---------------------------------------------------------------- R2 repair loop (mocked LLM)

from server.fluency import scene as S                         # noqa: E402

GOOD = {"title": "t", "lines": [{"speaker": "A", "japanese": "昨日、友達と映画を見ました。", "reading": "", "english": ""},
                                {"speaker": "B", "japanese": "本を読みました。", "reading": "", "english": ""}]}
BAD = {"title": "t", "lines": [{"speaker": "A", "japanese": "雑誌を読みました。", "reading": "", "english": ""}]}
NO_TARGET = {"title": "t", "lines": [{"speaker": "A", "japanese": "本を読みました。", "reading": "", "english": ""}]}
TARGETS = [{"kind": "word", "item": "映画", "label": "映画"}]


def _drafter(*scenes):
    """A fake LLM returning the given scenes in turn (then the last one forever)."""
    calls = []
    def draft(messages):
        calls.append(list(messages))   # a copy: the loop extends its list
        return scenes[min(len(calls) - 1, len(scenes) - 1)]
    return draft, calls


def _run(draft, cached=()):
    logs = []
    out = S.generate_scene(draft, _scene_profile(), TARGETS, CFG, setting="a café", concepts=CONCEPTS,
                           cached=list(cached), log=logs.append)
    return out, logs


def test_repair_loop_passes_after_n_failures_and_sends_the_failures_back():
    draft, calls = _drafter(BAD, BAD, GOOD)
    out, logs = _run(draft)
    assert out["status"] == "ok" and len(calls) == 3
    assert "雑誌" in calls[1][-1]["content"]                 # the repair names the failing word
    assert logs[0]["drafts"] == 3 and not logs[0]["first_pass"] and logs[0]["status"] == "ok"


def test_repair_loop_is_bounded_then_falls_back_to_a_cached_scene():
    draft, calls = _drafter(BAD)
    out, logs = _run(draft, cached=[{**GOOD, "id": 7, "cast": []}])
    bound = (CFG["max_repair_attempts"] + 1) * (CFG["max_regenerations"] + 1)
    assert len(calls) == bound
    assert sum(1 for m in calls if len(m) == 1) == CFG["max_regenerations"] + 1   # fresh starts
    assert out["status"] == "fallback" and out["id"] == 7 and logs[0]["status"] == "fallback"


def test_all_attempts_failing_without_cache_returns_none_and_logs_failure():
    draft, calls = _drafter(BAD)
    out, logs = _run(draft)
    assert out is None and logs[0]["status"] == "failed" and len(logs[0]["failures"]) == len(calls)


def test_missing_target_is_retried_then_accepted_and_logged():
    draft, calls = _drafter(NO_TARGET)
    out, logs = _run(draft)
    assert len(calls) == CFG["max_repair_attempts"] + 1
    assert out["status"] == "missed_targets" and out["missed"] == ["映画"]
    assert logs[0]["first_pass"]                              # it validated; only the target was missing


def test_first_draft_passing_is_first_pass():
    draft, calls = _drafter(GOOD)
    out, logs = _run(draft)
    assert out["status"] == "ok" and out["targets"] == ["映画"] and len(calls) == 1
    assert logs[0]["first_pass"] and logs[0]["drafts"] == 1


# ---------------------------------------------------------------- R3 events

import sqlite3                                                   # noqa: E402

from server import db                                            # noqa: E402
from server.fluency import events as EV                          # noqa: E402


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kaiwa.db"))
    db.init()
    return tmp_path / "kaiwa.db"


def _tables(path) -> set:
    with sqlite3.connect(path) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_schema_migration_adds_event_tables_to_an_old_database(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as c:      # a database from before R3
        c.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, mode TEXT, scenario_id TEXT, scenario TEXT,"
                  " started_at REAL, ended_at REAL, summary TEXT)")
        c.execute("INSERT INTO sessions (mode, started_at) VALUES ('free_chat', 1)")
    monkeypatch.setattr(db, "DB_PATH", str(path))
    db.init()
    assert {"exposure_events", "response_events", "gloss_events"} <= _tables(path)
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1     # data kept


def test_presenting_a_scene_creates_exposures_and_zero_responses(temp_db):
    events = EV.present_scene(1, {**GOOD, "id": 5}, _scene_profile(), db.add_exposures, now=NOW)
    stored = db.fluency_events()
    assert stored and all(isinstance(e, EV.ExposureEvent) for e in stored)
    assert not [e for e in stored if isinstance(e, EV.ResponseEvent)]
    items = {e.item_id for e in stored}
    assert {"映画", "友達", "verb.mashita", "particle.to.with"} <= items      # words and grammar
    assert all(e.scene_id == 5 and e.timestamp == NOW for e in events)


def test_response_event_latency_and_task_type(temp_db):
    r = EV.response(1, "warmup_drill", prompt_end_ts=100.0, response_onset_ts=100.85,
                    item_id="映画", correct=True, playback_rate=0.9)
    assert r.latency_ms == 850
    db.add_response(r)
    assert db.fluency_events() == [r]
    with pytest.raises(ValueError):
        EV.response(1, "flashcard", 0.0, 1.0)


def test_latency_stats_ignore_exposures_and_unusable_responses():
    events = [
        EV.ExposureEvent(1, 5, "映画", 50.0),
        EV.response(1, "warmup_drill", 100.0, 100.9, item_id="映画", correct=True),
        EV.response(1, "warmup_drill", 200.0, 200.7, item_id="映画", correct=True),
        EV.response(1, "warmup_drill", 300.0, 303.0, item_id="映画", correct=False),   # wrong: no latency
        EV.response(1, "retell", 400.0, 401.0),                                        # no item
        EV.response(1, "comprehension_q", 500.0, 501.2, item_id="本", correct=None),   # not judged
    ]
    assert EV.latency_samples(events, window=10) == {"映画": [900, 700]}
    assert EV.latency_samples(events, window=1) == {"映画": [700]}
    seen = EV.last_seen(events + [EV.ExposureEvent(2, 6, "本", 900.0)])
    assert seen["映画"] == 303.0 and seen["本"] == 900.0      # exposures count for recency only


def test_gloss_lookups_are_stored_as_bug_reports(temp_db):
    db.add_gloss(EV.GlossEvent(1, 5, "雑誌", NOW))
    assert [(g["token"], g["scene_id"]) for g in db.gloss_events()] == [("雑誌", 5)]


# ---------------------------------------------------------------- R4 metrics

from server.fluency import metrics as M                          # noqa: E402


@pytest.mark.parametrize("reading,morae", [
    ("キャ", 1), ("キッテ", 3), ("コーヒー", 4), ("シンブン", 4), ("トウキョウ", 4),   # the spec's five
    ("ガッコウ", 4), ("シャシン", 3), ("チョット", 3), ("ニッポン", 4), ("ジュウ", 2),
    ("キョウ", 2), ("ビール", 3), ("ラーメン", 4), ("ワタシ", 3), ("ヴァイオリン", 5),
    ("きょう", 2), ("がっこう", 4), ("ン", 1), ("ッ", 1), ("3", 0),
])
def test_mora_counter(reading, morae):
    assert M.count_morae(reading) == morae


def test_text_morae_follow_pronunciation_not_spelling():
    assert M.text_morae("今日は会社に行きました。") == 12      # キョウ ワ カイシャ ニ イキマシタ


@pytest.mark.parametrize("text,k,boundary", [
    ("行きましたが", -1, True),        # conjunctive が
    ("待って", -1, True),              # て
    ("高いですから", -1, True),        # から (because)
    ("そうですね", -1, True),          # sentence-final ね
    ("行きます", -1, True),            # ます
    ("行きました", -1, True),          # ました
    ("学生です", -1, True),            # です
    ("今日は。", -1, True),            # punctuation
    ("友達と", -1, False),             # case particle
    ("本を", -1, False),
    ("会社", -1, False),               # bare noun
    ("えーと", -1, False),             # filler
])
def test_clause_boundary_heuristic(text, k, boundary):
    toks = morph.tokenize(text)
    assert M.is_clause_boundary(toks, len(toks) + k) is boundary


FIXTURE_WORDS = [   # hand-timed; expected values worked out by hand in the comments
    {"word": "今日は", "start": 0.00, "end": 0.50},      # キョウワ 3
    {"word": "会社に", "start": 0.55, "end": 1.10},      # カイシャニ 4   (50 ms gap: not a pause)
    {"word": "行きました。", "start": 1.10, "end": 1.90},  # イキマシタ 5
    {"word": "えーと", "start": 2.40, "end": 2.80},      # エート 3, filler (500 ms pause, at a boundary)
    {"word": "電車で", "start": 3.10, "end": 3.60},      # デンシャデ 4  (300 ms pause, mid-clause)
    {"word": "行きます。", "start": 3.60, "end": 4.20},    # イキマス 4
]


def test_speaking_metrics_on_a_hand_verified_fixture():
    m = M.speaking_metrics(FIXTURE_WORDS, CFG["pause_min_ms"])
    assert m["morae"] == 23
    assert m["speaking_time_s"] == 4.2
    assert m["speech_rate"] == pytest.approx(23 / 4.2, abs=1e-3)            # 5.476
    assert m["articulation_rate"] == pytest.approx(23 / 3.4, abs=1e-3)      # 6.765
    assert m["silent_pause_count"] == 2
    assert m["mean_pause_ms"] == 400.0
    assert m["mid_clause_pause_ratio"] == 0.5
    assert m["mean_length_of_run"] == pytest.approx(23 / 3, abs=1e-3)       # runs 12, 3, 8
    assert m["filled_pause_count"] == 1 and m["filled_pauses_reliable"] is False


def test_speaking_metrics_of_silence_and_fillers():
    assert M.speaking_metrics([], 250)["speech_rate"] is None
    words = [{"word": "あの人は", "start": 0.0, "end": 0.6}, {"word": "その", "start": 1.0, "end": 1.3},
             {"word": "えっと", "start": 1.3, "end": 1.6}]
    assert M.speaking_metrics(words, 250)["filled_pause_count"] == 2      # その, えっと; not あの人


def test_receptive_metrics():
    assert M.reading_rate("今日は会社に行きました。", 10.0, 14.0) == 3.0
    trials = [(0.9, True), (0.9, True), (1.0, True), (1.0, False), (1.0, True), (1.1, False)]
    assert M.listening_rate_threshold(trials, CFG["comprehension_gate"]) == 0.9   # 1.0 is 2/3 < 0.8
    assert M.listening_rate_threshold([(1.0, False)], 0.8) is None


def test_metrics_are_stored_per_attempt(temp_db):
    for n, rate in enumerate([3.1, 3.4, 3.6], 1):
        db.add_attempt(1, "retell", n, {"speech_rate": rate}, scene_id=5, transcript="…")
    got = db.attempts(session_id=1, task_type="retell")
    assert [(a["attempt"], a["metrics"]["speech_rate"]) for a in got] == [(1, 3.1), (2, 3.4), (3, 3.6)]


def test_vad_refinement_recovers_real_pauses():
    # Whisper's own timestamps from a synthesized recording (fixture): the true
    # pause after 見ました。 ran 2.88→3.73 s, but Whisper stretched the word to
    # 3.50 and started the next at 3.86 (a 360 ms gap). Silero VAD found the
    # speech stretches below.
    whisper = [("昨", 0.14, 0.68), ("日、", 0.68, 1.36), ("友", 1.64, 1.64), ("達", 1.64, 1.84),
               ("と", 1.84, 2.02), ("映", 2.02, 2.2), ("画", 2.2, 2.32), ("を", 2.32, 2.42),
               ("見", 2.42, 2.56), ("ました。", 2.56, 3.5), ("と", 3.86, 3.92), ("て", 3.92, 4.04),
               ("も", 4.04, 4.16), ("面", 4.16, 4.36), ("白", 4.36, 4.54), ("かった", 4.54, 4.8),
               ("です。", 4.8, 5.08)]
    words = [{"word": w, "start": a, "end": b} for w, a, b in whisper]
    vad = [(0.544, 0.896), (1.408, 2.944), (3.744, 5.088)]
    refined = M.refine_with_vad(words, vad)
    assert refined[0]["start"] == 0.544 and refined[-1]["end"] == 5.088       # speech, not silence
    assert (refined[9]["end"], refined[10]["start"]) == (2.944, 3.744)        # the real pause
    m = M.speaking_metrics(refined, CFG["pause_min_ms"])
    assert m["silent_pause_count"] == 2 and m["mean_pause_ms"] == pytest.approx(656, abs=1)
    assert m["mid_clause_pause_ratio"] == 0.0                                  # after 、 and 。
    assert M.refine_with_vad(words, []) == words                               # no VAD: unchanged


# ---------------------------------------------------------------- R5 scheduler

import random as _random                                        # noqa: E402

from server.fluency import scheduler as R                        # noqa: E402


def stats(**kw):
    return R.ItemStats(**{"item_id": "x", "kind": "word", **kw})


def test_priority_terms_one_at_a_time():
    base = dict(n=4, mean_lat=1000.0, cv=0.0, baseline=1000.0, days_since=0.0)   # n<5: not automatized
    assert R.priority(stats(**base), CFG) == 0.0                                   # nothing to gain
    assert R.priority(stats(**{**base, "mean_lat": 1500.0}), CFG) == pytest.approx(0.5)   # slowness 0.5
    assert R.priority(stats(**{**base, "mean_lat": 9000.0}), CFG) == pytest.approx(2.0)   # capped
    assert R.priority(stats(**{**base, "mean_lat": 500.0}), CFG) == 0.0            # faster: no credit
    assert R.priority(stats(**{**base, "cv": 0.3}), CFG) == pytest.approx(0.3)     # variability
    assert R.priority(stats(**{**base, "days_since": 3.5}), CFG) == pytest.approx(0.25)   # 0.5 × 3.5/7
    assert R.priority(stats(**{**base, "days_since": 30}), CFG) == pytest.approx(0.5)     # staleness ≤ 1
    assert R.priority(stats(**{**base, "error": True}), CFG) == pytest.approx(1.0)        # w_error


def test_new_item_priority_is_novelty_plus_staleness_plus_typical_cv():
    assert R.priority(stats(n=0, cv=0.2, days_since=None), CFG) == pytest.approx(1.5 + 0.5 + 0.2)


def test_automatized_items_are_damped_not_dropped():
    s = stats(n=8, mean_lat=900.0, cv=0.15, baseline=1000.0, days_since=7)
    assert R.automatized(s, CFG)
    assert R.priority(s, CFG) == pytest.approx((0.15 + 0.5) * 0.25)
    assert not R.automatized(stats(n=8, mean_lat=900.0, cv=0.25, baseline=1000.0), CFG)   # too variable
    assert not R.automatized(stats(n=4, mean_lat=900.0, cv=0.1, baseline=1000.0), CFG)    # too few


def _drills(item, lats, t0, correct=True, task="warmup_drill"):
    return [EV.response(1, task, t0 + k, t0 + k + lat / 1000, item_id=item, correct=correct)
            for k, lat in enumerate(lats)]


def test_item_stats_fallback_cv_for_few_observations():
    events = (_drills("a", [800, 1000, 1200, 900, 1100], 0) + _drills("b", [600, 600, 600, 600, 900], 100)
              + _drills("c", [700, 2000], 200))
    s = R.item_stats(events, {"a": "word", "b": "word", "c": "word", "d": "word"}, CFG, now=1000)
    own_a, own_b = s["a"].cv, s["b"].cv
    assert s["c"].n == 2 and s["c"].cv == pytest.approx((own_a + own_b) / 2)   # median of a and b
    assert s["d"].n == 0 and s["d"].cv == pytest.approx((own_a + own_b) / 2)
    assert s["a"].baseline == pytest.approx(statistics_median([1000, 660, 1350]))


def statistics_median(xs):
    import statistics
    return statistics.median(xs)


def test_exposures_feed_recency_only_and_errors_flag_until_corrected():
    events = [EV.ExposureEvent(1, 5, "a", 0.0)] + _drills("b", [800], 0.0, correct=False)
    s = R.item_stats(events, {"a": "word", "b": "word"}, CFG, now=2 * R.DAY)
    assert s["a"].n == 0 and s["a"].days_since == pytest.approx(2.0)
    assert s["b"].error and s["b"].n == 0
    s = R.item_stats(events + _drills("b", [700], 10.0), {"b": "word"}, CFG, now=2 * R.DAY)
    assert not s["b"].error and s["b"].n == 1


def test_ties_are_ordered_by_item_id():
    same = {k: stats(item_id=k, n=0, cv=0.0) for k in ("c", "a", "b")}
    assert R.rank(same, CFG) == ["a", "b", "c"]


def test_pick_samples_the_top_of_the_queue_in_rank_order():
    st = {f"w{k:02}": stats(item_id=f"w{k:02}", n=5, mean_lat=1000.0 + k * 100, cv=0.0,
                            baseline=1000.0, days_since=0.0) for k in range(30)}
    picked = R.pick(list(st), st, 3, CFG, _random.Random(1))
    top = R.rank(st, CFG)[:3 * CFG["target_pool_factor"]]
    assert len(picked) == 3 and set(picked) <= set(top) and picked == [x for x in top if x in picked]


def test_simulated_power_law_practice_lowers_priority():
    """Item 'p' is drilled daily; its latency follows the power law of practice
    (L = 600 + 1800·k^-0.7, ±5% noise). Four background items sit at ~700 ms;
    'u' is never practiced. p's priority should fall and stay below u's."""
    rng = _random.Random(7)
    events, k, history = [], 0, []
    items = {"p": "word", "u": "word", **{f"bg{i}": "word" for i in range(4)}}
    for day in range(12):
        t0 = day * R.DAY
        lats = []
        for _ in range(5):
            k += 1
            lats.append((600 + 1800 * k ** -0.7) * rng.uniform(0.95, 1.05))
        events += _drills("p", lats, t0)
        for i in range(4):
            events += _drills(f"bg{i}", [700 * rng.uniform(0.97, 1.03) for _ in range(5)], t0 + 100)
        s = R.item_stats(events, items, CFG, now=t0 + 3600)
        history.append(R.priority(s["p"], CFG))
        assert R.priority(s["u"], CFG) > history[-1]
    assert history[0] > history[5] > history[-1]
    assert history[-1] < 0.5 * history[0]
