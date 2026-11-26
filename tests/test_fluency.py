"""Fluency-practice tests (FLUENCY.md): known material, the validation gate,
content generation, the speaking schedule, measurement, the session.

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


# ---------------------------------------------------------------- config

CONFIG_KEYS = {   # the defaults the plan and FLUENCY.md describe
    "word_min_stability_days": 21, "word_min_interval_days": 21, "word_max_lapses": 4,
    "word_min_retrievability": 0.9, "word_requires_anki_card": True, "grammar_min_days_since_chapter": 0,
    "max_repair_attempts": 3, "max_regenerations": 2, "pause_min_ms": 250, "stall_ms": 250,
    "warmup_s": 120, "plan_s": 60, "delivery_ratios": [1.0, 0.75, 0.5],
    "first_delivery_initial_s": 60, "first_delivery_min_s": 45, "first_delivery_max_s": 180,
    "first_delivery_step_s": 15, "calibration_clips_max": 20, "passages_in_stock": 7,
}


def test_config_has_every_key_with_its_default():
    for key, value in CONFIG_KEYS.items():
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


def test_a_lesson_counts_from_the_day_it_is_marked():
    today = date(2026, 11, 1)
    assert E.lesson_eligible(today, today, CFG)                    # no clock: taught when marked
    assert not E.lesson_eligible(today, today, {**CFG, "grammar_min_days_since_chapter": 7})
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
    lessons_only = {**CFG, "word_requires_anki_card": False,        # textbook words by lesson date
                    "grammar_min_days_since_chapter": 7}
    snap, report = E.eligible_snapshot(_snapshot(), lessons_only, dates,
                                       lambda lessons: grammar.known_concepts(lessons), now)
    assert [w["lemma"] for w in snap["words"]] == ["映画", "reading:あした"]
    assert snap["phrases"] == []                                   # lesson 11: only 4 days ago
    assert "verb.masu" in snap["grammar"] and "adj.past" not in snap["grammar"]   # lesson 6 yes, 11 no
    assert set(snap["kana_spellings"]) == {"あした"}
    assert report["lessons"] == {"jfbp-r4-kana": [6]}


def test_word_exceptions_count_as_known_without_a_card():
    rec = {"lemma": "reading:いい", "reading": "いい", "cards": [], "textbook_lessons": [["jfbp-r4-kana", 9]]}
    assert E.record_eligible(rec, CFG, NOW, {}, date.fromtimestamp(NOW))
    assert not E.record_eligible({**rec, "lemma": "reading:ふくろ", "reading": "ふくろ"}, CFG, NOW, {},
                                 date.fromtimestamp(NOW))


def test_textbook_only_words_need_anki_evidence_but_are_kept_in_the_list():
    now = NOW
    today = date.fromtimestamp(now)
    dates = {"jfbp-r4-kana": {6: today - timedelta(days=30), 11: today - timedelta(days=30)}}
    snap, report = E.eligible_snapshot(_snapshot(), CFG, dates,
                                       lambda lessons: grammar.known_concepts(lessons), now)
    assert [w["lemma"] for w in snap["words"]] == ["映画"]             # the default: Anki evidence only
    assert snap["phrases"] == [] and snap["kana_spellings"] == {}
    assert "adj.past" in snap["grammar"]                               # grammar still goes by lesson
    assert report["textbook_only"] == ["あした", "たのしい"]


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


def test_a_grammar_problem_doesnt_turn_allowed_names_into_problems():
    p = _scene_profile()
    for names in (None, {"田中"}):
        r = validator.validate("田中さんが本を読みました。", p, names=names)   # が: not learned
        assert [v.kind for v in r.violations] == ["grammar"], names


def test_kanji_homophones_of_known_words_fail():
    p = _scene_profile()
    assert validator.validate("やります。", p).ok
    assert not validator.validate("殺ります。", p).ok             # sounds like やる; another word


# ---------------------------------------------------------------- measurement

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
    m = M.delivery_metrics(vad, refined, None, CFG["pause_min_ms"])
    assert m["pause_count"] == 2 and m["mean_pause_ms"] == pytest.approx(656, abs=1)
    assert m["mid_clause_pauses_per_min"] == 0.0                               # after 、 and 。
    assert M.refine_with_vad(words, []) == words                               # no VAD: unchanged


# ---------------------------------------------------------------- hard time limit

import io                                                       # noqa: E402
import wave                                                     # noqa: E402

from server import stt                                          # noqa: E402


def _wav(seconds: float, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return out.getvalue()


def _duration(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / w.getframerate()


def test_recordings_are_cut_at_the_hard_limit():
    assert _duration(stt.clip(_wav(50), 45)) == 45
    assert _duration(stt.clip(_wav(30), 45)) == 30                # shorter ones are untouched


# ---------------------------------------------------------------- content: the gate (mocked LLM)

from server.fluency import content as C                         # noqa: E402


def _profile():
    words = [{"lemma": l, "reading": r, "meaning": m, "tier": "familiar", "source": "test", "lesson": None,
              "cards": [{"id": k}]}
             for k, (l, r, m) in enumerate([("友達", "ともだち", "friend"), ("映画", "えいが", "movie"),
                                            ("見る", "みる", "to see"), ("本", "ほん", "book"),
                                            ("読む", "よむ", "to read"), ("昨日", "きのう", "yesterday"),
                                            ("犬", "いぬ", "dog"), ("猫", "ねこ", "cat"),
                                            ("願う", "ねがう", "to wish")])]
    return Profile({"textbook": "jfbp-r4-kana", "lesson": 10, "phrases": [], "words": words,
                    "grammar": sorted(grammar.concepts_through(grammar.load_textbook("jfbp-r4-kana"), 10))})


W = lambda item: {"kind": "word", "item": item, "label": item, "meaning": ""}
G_MASHITA = {"kind": "grammar", "item": "verb.mashita", "label": "～ました", "meaning": "did"}
LINE = lambda j, e="It happened.": {"japanese": j, "reading": "", "english": e, "cue": "what happened"}
GOOD_P = {"title": "A film", "lines": [LINE("昨日、友達と映画を見ました。"), LINE("本も読みました。")]}
BAD_P = {"title": "A magazine", "lines": [LINE("雑誌を読みました。")]}
POOL = [W("映画"), W("友達"), W("犬")]


def _drafter(*outs):
    """A fake LLM returning the given drafts in turn (then the last one forever)."""
    calls = []

    def draft(messages):
        calls.append(list(messages))          # a copy: the loop extends its list
        return outs[min(len(calls) - 1, len(outs) - 1)]
    return draft, calls


def test_one_unknown_word_fails_the_gate_and_cast_names_pass():
    p = _profile()
    assert [v for v in C.check_lines(["雑誌を読みました。"], p, CONCEPTS).violations if "雑誌" in v]
    assert C.check_lines(["昨日、友達と映画を見ました。"], p, CONCEPTS).valid
    assert C.check_lines(["田中さんは本を読みました。"], p, CONCEPTS, names={"田中"}).valid


def test_lines_must_use_enough_of_the_pool():
    p = _profile()
    ok = C.check_lines(["昨日、友達と映画を見ました。"], p, CONCEPTS, POOL, need=2)
    assert not ok.short and [t["item"] for t in ok.used] == ["映画", "友達"]
    short = C.check_lines(["本を読みました。"], p, CONCEPTS, POOL, need=2)
    assert short.short == 2 and "2 more" in C.repair_request(short)


def test_a_grammar_pattern_is_not_its_word():
    p = _profile()
    assert not C.mentions(morph.tokenize("コーヒーをお願いします。"), W("願う"), p)
    assert C.mentions(morph.tokenize("映画を見ました。"), W("見る"), p)
    assert C.mentions(morph.tokenize("映画を見ました。"), G_MASHITA, p)


def test_affixes_and_fragments_are_not_items():
    assert not C._practicable({"lemma": "屋", "reading": "や", "meaning": "suffix for shop or restaurant"})
    assert not C._practicable({"lemma": "reading:すみすです", "reading": "すみすです", "meaning": "I am Smith"})
    assert C._practicable({"lemma": "店", "reading": "みせ", "meaning": "shop, store"})


def test_passage_repair_loop_is_bounded_and_sends_the_problems_back():
    draft, calls = _drafter(BAD_P, BAD_P, GOOD_P)
    logs = []
    out = C.generate_passage(draft, _profile(), POOL, {**CFG, "passage_items": 2}, CONCEPTS, log=logs.append)
    assert out["items"] == ["映画", "友達"] and out["status"] == "ok" and len(calls) == 3
    assert "雑誌" in calls[1][-1]["content"]                # the repair names the failing word
    assert logs[0]["drafts"] == 3 and not logs[0]["first_pass"]
    draft, calls = _drafter(BAD_P)
    assert C.generate_passage(draft, _profile(), POOL, CFG, CONCEPTS, log=logs.append) is None
    assert len(calls) == (CFG["max_repair_attempts"] + 1) * (CFG["max_regenerations"] + 1)
    assert logs[-1]["status"] == "failed"


def test_the_native_editor_check_sends_flagged_lines_back():
    draft, calls = _drafter(GOOD_P)
    verdicts = iter([{"bad": [{"index": 1, "why": "unnatural here"}]}, {"bad": []}])
    out = C.generate_passage(draft, _profile(), POOL, {**CFG, "passage_items": 2}, CONCEPTS,
                             judge=lambda messages: next(verdicts))
    assert out is not None and len(calls) == 2
    assert "unnatural here" in calls[1][-1]["content"]


def test_sentences_are_validated_judged_and_repaired_per_item():
    p = _profile()
    first = {"sentences": [
        {"item": "映画", "japanese": "映画を見ました。", "reading": "", "english": "I saw a movie."},
        {"item": "映画", "japanese": "雑誌を見ました。", "reading": "", "english": "I saw a magazine."},  # unknown word
        {"item": "犬", "japanese": "犬を見ました。", "reading": "", "english": "x"},                      # no real cue
        {"item": "猫", "japanese": "猫を見ました。", "reading": "", "english": "I saw a cat."}]}
    second = {"sentences": [
        {"item": "映画", "japanese": "友達と映画を見ました。", "reading": "", "english": "I saw a film with a friend."},
        {"item": "犬", "japanese": "犬を見ました。", "reading": "", "english": "I saw a dog."},
        {"item": "犬", "japanese": "犬の本を読みました。", "reading": "", "english": "I read a dog book."}]}
    draft, calls = _drafter(first, second)
    judge = lambda messages: {"bad": [{"index": k, "why": "odd"} for k, line in
                                       enumerate(messages[0]["content"].split("\n")[1:]) if "猫" in line]}
    rows = C.generate_sentences(draft, p, [W("映画"), W("犬"), W("猫")], {**CFG, "sentences_per_item": 2},
                                CONCEPTS, judge=judge)
    by = {}
    for r in rows:
        by.setdefault(r["item_id"], []).append(r["japanese"])
    assert by["映画"] == ["映画を見ました。", "友達と映画を見ました。"]
    assert by["犬"] == ["犬を見ました。", "犬の本を読みました。"]
    assert "猫" not in by                                       # flagged every time: left out
    assert "雑誌" in calls[1][-1]["content"] and "English cue" in calls[1][-1]["content"]


def test_deck_sentences_are_kept_only_when_fully_known():
    p = _profile()
    fields = {0: {"Expression": {"value": "<b>友達</b>と映画を見ました。"}, "Sentence-English": {"value": "I saw a film."}},
              1: {"Expression": {"value": "映画館で映画を見ました。"}, "Sentence-English": {"value": "At the cinema."}}}
    rows = C.deck_sentences(p, CONCEPTS, fields, "Expression", "Sentence-English")
    assert [(r["item_id"], r["japanese"], r["source"]) for r in rows] == [("友達", "友達と映画を見ました。", "deck")]


# ---------------------------------------------------------------- speaking schedule

from datetime import datetime, timezone                         # noqa: E402

from server.fluency import speaking as SP                       # noqa: E402


def test_warmup_results_become_fsrs_ratings():
    assert SP.rating(False, 600, 900, False) == "again"
    assert SP.rating(True, 1400, 900, False) == "hard"        # clearly slower than your own median
    assert SP.rating(True, 1200, 900, False) == "good"        # a little slower is normal variation
    assert SP.rating(True, 600, 900, True) == "hard"          # a stall inside the answer
    assert SP.rating(True, 600, 900, False) == "good"
    assert SP.rating(True, None, None, None) == "good"        # no timing (no mic): your mark decides


def test_stalls_are_pauses_inside_one_answer():
    assert SP.stalled([(0.5, 1.0), (1.4, 2.0)], 250) is True
    assert SP.stalled([(0.5, 1.0), (1.2, 2.0)], 250) is False
    assert SP.stalled([], 250) is None
    assert SP.stalled([(0.5, 1.0), (1.4, 2.0)], 250, allowed=1) is False     # the pause at 、 is planning
    assert SP.stalled([(0.5, 1.0), (1.4, 2.0), (2.4, 3.0)], 250, allowed=1) is True
    from server.fluency import metrics as M
    assert M.inner_boundaries("映画を見ました。") == 0
    assert M.inner_boundaries("昨日、友達と映画を見ました。") == 1
    assert M.inner_boundaries("映画を見て、本を読みました。") == 1


def test_median_onset_counts_only_answers_you_got():
    rs = [{"marked_ok": 1, "onset_ms": 800}, {"marked_ok": 1, "onset_ms": 1200},
          {"marked_ok": 0, "onset_ms": 100}, {"marked_ok": 1, "onset_ms": None}]
    assert SP.median_onset(rs) == 1000


def test_good_answers_space_further_than_hard_and_again():
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    dues = {r: SP.review(SP.review(None, "good", now)[0], r, datetime(2026, 11, 5, tzinfo=timezone.utc))[1]
            for r in ("again", "hard", "good")}
    assert dues["again"] < dues["hard"] < dues["good"]


def test_queue_serves_due_then_new_then_later():
    cards = {"a": {"due": 100}, "b": {"due": 50}, "c": {"due": 500}, "d": {"due": 300}}
    assert SP.queue(["a", "b", "c", "d", "e", "f"], cards, now=200) == ["b", "a", "e", "f", "d", "c"]


# ---------------------------------------------------------------- delivery metrics

def test_delivery_metrics_come_from_audio_timing():
    # three speech stretches: 0.5–2.5, 3.0–5.0, 6.0–7.0 s → pauses of 500 and 1000 ms
    vad = [(0.5, 2.5), (3.0, 5.0), (6.0, 7.0)]
    m = M.delivery_metrics(vad, [], 10, CFG["pause_min_ms"])
    assert m["speaking_time_s"] == 5.0 and m["span_s"] == 6.5 and m["filled"] == 0.7
    assert m["pause_count"] == 2 and m["mean_pause_ms"] == 750.0
    assert m["pauses_per_min"] == pytest.approx(2 / (6.5 / 60), abs=0.01)
    assert m["articulation_rate"] is None and m["mid_clause_pauses_per_min"] is None   # no transcript


def test_delivery_metrics_place_pauses_with_the_transcript():
    # 友達と | 映画を見ました。| 本を — the first pause is mid-clause, the second at a boundary
    vad = [(0.0, 1.0), (1.5, 3.0), (4.0, 5.0)]
    words = [{"word": "友達と", "start": 0.0, "end": 1.0}, {"word": "映画を見ました。", "start": 1.5, "end": 3.0},
             {"word": "本を", "start": 4.0, "end": 5.0}]
    m = M.delivery_metrics(vad, words, 60, CFG["pause_min_ms"])
    minutes = 5.0 / 60
    assert m["mid_clause_pauses_per_min"] == pytest.approx(1 / minutes, abs=0.01)
    assert m["boundary_pauses_per_min"] == pytest.approx(1 / minutes, abs=0.01)
    morae = M.text_morae("友達と映画を見ました。本を")
    assert m["morae"] == morae and m["articulation_rate"] == pytest.approx(morae / 3.5, abs=0.001)   # 1.0 + 1.5 + 1.0 s of speech
    assert m["mean_length_of_run"] == pytest.approx(morae / 3, abs=0.01)


def test_silence_measures_nothing():
    m = M.delivery_metrics([], [], 60, CFG["pause_min_ms"])
    assert m["speaking_time_s"] == 0.0 and m["pause_count"] == 0 and m["articulation_rate"] is None


# ---------------------------------------------------------------- session state machine

from server.fluency import session as SS                        # noqa: E402


def test_a_daily_session_runs_warmup_plan_and_three_deliveries_with_feedback_after_the_first():
    s, seen = SS.start(SS.PHASES, 3), []
    while not s.finished:
        seen.append(s.phase)
        s = SS.advance(s, "complete")
    assert seen == ["warmup", "plan", "deliver", "feedback", "deliver", "deliver"] and s.phase == "done"


def test_a_probe_is_plan_and_one_delivery():
    s = SS.start(("plan", "deliver"), 1)
    assert s.phase == "plan"
    s = SS.advance(SS.advance(s, "complete"), "complete")
    assert s.phase == "done"


@pytest.mark.parametrize("phase,after", [("warmup", "plan"), ("plan", "deliver"), ("deliver", "done")])
def test_skip_leaves_the_whole_phase(phase, after):
    s = SS.start(SS.PHASES, 3)
    while s.phase != phase:
        s = SS.advance(s, "complete")
    s = SS.advance(s, "skip")
    assert s.phase == after and s.skipped == [phase]


def test_skipping_feedback_goes_back_to_telling_it():
    s = SS.start(SS.PHASES, 3)
    while s.phase != "feedback":
        s = SS.advance(s, "complete")
    s = SS.advance(s, "skip")
    assert s.phase == "deliver" and s.delivered == 1 and s.skipped == ["feedback"]
    s = SS.advance(SS.advance(s, "complete"), "complete")
    assert s.phase == "done"                                      # feedback comes only once


def test_a_probe_has_no_feedback():
    assert "feedback" not in SS.start(("plan", "deliver", "feedback"), 1).available


def test_without_feedback_the_deliveries_run_straight_through():
    s = SS.start(("warmup", "plan", "deliver"), 3)
    while s.phase != "deliver":
        s = SS.advance(s, "complete")
    assert SS.advance(s, "complete").phase == "deliver"


@pytest.mark.parametrize("phase", ("warmup", "plan", "deliver", "feedback"))
def test_abort_from_any_phase(phase):
    s = SS.start(SS.PHASES, 3)
    while s.phase != phase:
        s = SS.advance(s, "complete")
    assert SS.advance(s, "abort").phase == "aborted"


def test_finished_sessions_and_unknown_actions_are_refused():
    with pytest.raises(ValueError):
        SS.advance(SS.start(SS.PHASES, 3), "jump")
    with pytest.raises(ValueError):
        SS.advance(SS.advance(SS.start(SS.PHASES, 3), "abort"), "complete")


def test_no_stock_leaves_the_warmup_only():
    s = SS.degrade(SS.start(SS.PHASES, 3), "content", "no message", drop=("plan", "deliver", "feedback"))
    assert s.phase == "warmup" and s.available == ["warmup"]
    assert SS.advance(s, "complete").phase == "done"
    assert s.degraded == [{"subsystem": "content", "phase": "warmup", "detail": "no message"}]


def test_each_delivery_gets_less_time():
    s = SS.advance(SS.advance(SS.start(SS.PHASES, 3), "complete"), "complete")
    limits = []
    while s.phase in ("deliver", "feedback"):
        if s.phase == "deliver":
            limits.append(SS.delivery_limit(s, 80, CFG))
        s = SS.advance(s, "complete")
    assert limits == [80, 60, 40]                                # 100%, 75%, 50%
    assert SS.delivery_limit(s, None, CFG) is None               # a probe: no clock


def test_the_first_delivery_follows_what_you_can_fill():
    up = [(60, 0.95), (60, 0.92), (60, 0.5), (60, 0.97)]
    assert SS.next_first_limit(60, up, CFG) == 75                # three of the last five at ≥ 90%
    assert SS.next_first_limit(75, up, CFG) == 75                # judged afresh at the new length
    assert SS.next_first_limit(75, [(75, 0.4)], CFG) == 60       # the latest under 60%
    assert SS.next_first_limit(45, [(45, 0.1)], CFG) == 45       # clamped at the minimum
    assert SS.next_first_limit(180, [(180, 1.0)] * 3, CFG) == 180   # and the maximum


# ---------------------------------------------------------------- database

import sqlite3                                                   # noqa: E402

from server import db                                            # noqa: E402


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kaiwa.db"))
    db.init()
    return tmp_path / "kaiwa.db"


def test_an_old_database_is_archived_and_the_profile_carried_over(tmp_path, monkeypatch):
    path = tmp_path / "kaiwa.db"
    with sqlite3.connect(path) as c:
        c.executescript("CREATE TABLE profile (id INTEGER PRIMARY KEY, name TEXT, interests TEXT, settings TEXT);"
                        "CREATE TABLE messages (id INTEGER PRIMARY KEY, text TEXT);")
        c.execute("INSERT INTO profile VALUES (1, 'Justin', '', '{\"voice\": \"vv:8\"}')")
    monkeypatch.setattr(db, "DB_PATH", str(path))
    db.init()
    archived = list(tmp_path.glob("kaiwa-archive-*.db"))
    assert len(archived) == 1
    with sqlite3.connect(archived[0]) as c:
        assert c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='messages'").fetchone()[0] == 1
    assert db.get_profile()["name"] == "Justin" and db.get_setting("voice") == "vv:8"
    assert db.sessions() == [] and db.cards() == {}
    db.init()                                                      # a second start changes nothing
    assert len(list(tmp_path.glob("kaiwa-archive-*.db"))) == 1


# ---------------------------------------------------------------- sessions end to end (mocked LLM, ASR)

from server.fluency import feedback as FB                       # noqa: E402
from server.fluency import service as SV                        # noqa: E402

SENTENCES = {"sentences": [
    {"item": i, "japanese": j, "reading": "", "english": e} for i, j, e in [
        ("友達", "友達と見ました。", "I saw it with a friend."), ("友達", "友達の本です。", "It's my friend's book."),
        ("映画", "映画を見ました。", "I saw a movie."), ("映画", "昨日、映画を見ました。", "I saw a movie yesterday."),
        ("見る", "犬を見ました。", "I saw a dog."), ("見る", "猫を見ました。", "I saw a cat."),
        ("本", "本を読みました。", "I read a book."), ("読む", "昨日、本を読みました。", "I read a book yesterday.")]]}


TURN = lambda partner, answer, cue: {"partner": partner, "reading": "", "english": "…", "cue": cue,
                                     "answer": answer, "answer_english": "…"}
SCENARIO = {"title": "Weekend", "setting": "a café", "partner": "a friend", "you": "yourself",
            "goal": "Say what you did yesterday: a film with a friend, then a book.",
            "turns": [TURN("昨日、何を見ましたか。", "映画を見ました。", "a film"),
                      TURN("誰と見ましたか。", "友達と見ました。", "with a friend"),
                      TURN("本も読みましたか。", "はい、本も読みました。", "yes, a book too"),
                      TURN("犬の本ですか。", "いいえ、猫の本です。", "no: a cat book")]}


@pytest.fixture
def env(temp_db, tmp_path, monkeypatch):
    from server.roleplay import probes as RP
    """The test profile, a fake LLM (stock, feedback), fake recognition (timing), no Anki."""
    p = _profile()
    monkeypatch.setattr(SV, "TMP", str(tmp_path / "tmp"))
    monkeypatch.setattr(SV.learner, "eligible", lambda: p)
    monkeypatch.setattr(SV.learner, "readable", lambda: p)
    monkeypatch.setattr(SV.learner, "prepare_session", lambda: {"warning": None})
    monkeypatch.setitem(SV.learner._cache, "concepts", CONCEPTS)
    monkeypatch.setattr(SV, "_deck_sentences", lambda profile, concepts: [])
    monkeypatch.setattr(SV.tts, "voicevox_up", lambda: False)
    monkeypatch.setattr(SV.tts, "engine_up", lambda prefix: False)
    llm = {"down": False, "feedback": {"targets": []}, "feedback_calls": 0}

    def fake_json(client, model, system, schema):
        def draft(messages):
            if llm["down"]:
                raise ConnectionError("credit balance is too low")
            if schema is C.JUDGE_SCHEMA:
                return {"bad": []}
            if schema is FB.SCHEMA:
                llm["feedback_calls"] += 1
                return llm["feedback"]
            if schema is C.SCENARIO_SCHEMA:
                return SCENARIO
            if schema is RP.QUESTIONS_SCHEMA:
                return {"questions": [{"question": f"Q{k}", "options": ["a", "b", "c", "d"], "answer": k}
                                      for k in range(3)]}
            return SENTENCES if schema is C.SENTENCES_SCHEMA else GOOD_P
        return draft
    monkeypatch.setattr(SV.content, "claude_json", fake_json)
    asr = {"down": False}
    speech = [(0.6, 2.0), (2.6, 4.0)]                               # two stretches, one 600 ms pause

    def transcribe(audio, pause_min_ms):
        if asr["down"]:
            raise RuntimeError("whisper crashed")
        return {"segments": speech, "words": [{"word": "昨日、友達と", "start": 0.6, "end": 2.0},
                                               {"word": "映画を見ました。", "start": 2.6, "end": 4.0}],
                "text": "昨日、友達と映画を見ました。", "confidence": -0.3}
    monkeypatch.setattr(SV.stt, "transcribe_delivery", transcribe)
    monkeypatch.setattr(SV.stt, "speech_segments", lambda audio, ms: speech)
    monkeypatch.setattr(SV.stt, "speech_onset", lambda audio: 0.6)
    monkeypatch.setattr(SV.stt, "available", lambda: True)
    return {"llm": llm, "asr": asr}


def test_refill_stocks_passages_and_sentences(env):
    done = SV.refill(None, "m")
    assert done["passages"] == CFG["passages_in_stock"] and done["sentences"] > 0 and "error" not in done
    assert SV.stock_status()["passages"] == CFG["passages_in_stock"] and SV.stock_status()["warning"] is None
    assert db.generation_stats("passage")["generations"] == (CFG["passages_in_stock"] + CFG["probe_passages_in_stock"]
                                                             + CFG["reading_probes_in_stock"])
    assert len(db.unused_passages("probe")) == CFG["probe_passages_in_stock"]     # kept apart for progress checks
    rp = db.unused_passages("reading_probe")                                    # and for reading checks
    assert len(rp) == CFG["reading_probes_in_stock"] and len(rp[0]["meta"]["questions"]) == 3


def test_refill_reports_an_llm_error_and_keeps_what_is_there(env):
    env["llm"]["down"] = True
    done = SV.refill(None, "m")
    assert "credit balance" in done["error"] and done["passages"] == 0
    assert "Only 0 stories" in SV.stock_status()["warning"]


def test_a_whole_session_from_stock(env):
    SV.refill(None, "m")
    v = SV.new_session()
    sid, plan = v["session_id"], v["plan"]
    assert v["state"]["phase"] == "warmup" and plan["passage"]["lines"][0]["tokens"]   # furigana
    assert len({w["answer"] for w in plan["warmup"]}) == len(plan["warmup"])          # no sentence twice
    r = SV.warmup_answer(sid, 0, 100.0, _wav(2), marked_ok=True)
    assert r == {"onset_ms": 600, "stalled": True, "rating": "hard"}                 # a 600 ms pause inside
    r = SV.warmup_answer(sid, 1, 100.0, None, marked_ok=False)
    assert r["rating"] == "again" and r["onset_ms"] is None
    assert len(db.cards()) == 2 and all(c["reviews"] == 1 for c in db.cards().values())
    v = SV.act(sid, "complete")
    v = SV.act(sid, "complete")                                                         # planned
    assert v["state"]["phase"] == "deliver" and v["delivery_limit"] == CFG["first_delivery_initial_s"]
    for n, limit in enumerate([60, 45, 30], 1):
        r = SV.delivery(sid, _wav(100))
        assert r["n"] == n and r["limit_s"] == limit and r["metrics"]["pause_count"] == 1
        assert (r["previous"] is None) == (n == 1)
        v = SV.act(sid, "complete")
        if n == 1:
            assert v["state"]["phase"] == "feedback"
            assert SV.feedback_view(sid, None, "m")["status"] == "none"
            v = SV.act(sid, "complete")
    assert v["state"]["phase"] == "done"
    assert not os.path.exists(SV._tmp_audio(sid))                              # the session's audio is gone
    s = v["summary"]
    assert [d["n"] for d in s["deliveries"]] == [1, 2, 3] and s["warmup"] == {"answers": 2, "got": 1,
                                                                             "median_onset_ms": 600}
    used = db.get_session(sid)["passage_id"]
    assert used not in {p["id"] for p in db.unused_passages("daily")}          # a message is used once


def test_audio_is_kept_only_for_calibration_when_asked(env, tmp_path, monkeypatch):
    monkeypatch.setattr(SV, "CLIPS", str(tmp_path / "clips"))
    SV.refill(None, "m")
    sid = SV.new_session()["session_id"]
    SV.act(sid, "complete"), SV.act(sid, "complete")
    SV.delivery(sid, _wav(5))
    assert db.kept_clips() == 0 and not (tmp_path / "clips").exists()
    db.set_settings({"keep_calibration_clips": True})
    SV.act(sid, "complete"), SV.act(sid, "complete")              # past the feedback
    SV.delivery(sid, _wav(5))
    assert db.kept_clips() == 1 and len(list((tmp_path / "clips").iterdir())) == 1


def test_no_stock_means_a_warmup_only_session(env):
    v = SV.new_session()
    assert v["state"]["phase"] == "done"                    # nothing to practise at all: ends at once
    db.add_sentences([{"item_id": "映画", "japanese": "映画を見ました。", "english": "I saw a movie.",
                       "source": "generated"}])
    v = SV.new_session()
    assert v["state"]["available"] == ["warmup"] and v["state"]["degraded"][0]["subsystem"] == "content"


def test_recognition_failure_keeps_the_timing(env):
    SV.refill(None, "m")
    sid = SV.new_session()["session_id"]
    SV.act(sid, "complete"), SV.act(sid, "complete")
    env["asr"]["down"] = True
    r = SV.delivery(sid, _wav(10))
    assert r["transcript"] == "" and r["metrics"]["pause_count"] == 1 and r["metrics"]["articulation_rate"] is None
    assert SV.view(sid)["state"]["degraded"][-1]["subsystem"] == "asr"


def test_sessions_finish_without_the_llm(env):
    SV.refill(None, "m")
    env["llm"]["down"] = True
    sid = SV.new_session()["session_id"]
    SV.act(sid, "complete"), SV.act(sid, "complete")                  # warm-up, plan
    SV.delivery(sid, _wav(5))
    SV.act(sid, "complete")
    assert SV.feedback_view(sid, None, "m")["status"] == "llm_down"      # timing only, no corrections
    for _ in range(3):
        v = SV.act(sid, "complete")
    assert v["state"]["phase"] == "done"


def test_the_first_delivery_length_adapts_across_sessions(env, monkeypatch):
    SV.refill(None, "m")
    speech = [(0.5, 30.0), (30.5, 58.0)]                     # speaking until 58 of 60 s: 97% used
    monkeypatch.setattr(SV.stt, "transcribe_delivery",
                        lambda audio, ms: {"segments": speech, "words": [], "text": "", "confidence": None})
    for _ in range(3):
        sid = SV.new_session()["session_id"]
        SV.act(sid, "complete"), SV.act(sid, "complete")
        SV.delivery(sid, _wav(100))
        SV.act(sid, "abort")
    assert SV.first_limit(CFG) == 75


# ---------------------------------------------------------------- feedback between deliveries

STORY = [LINE("昨日、友達と映画を見ました。", "Yesterday I saw a film with a friend."),
         LINE("本も読みました。", "I read a book too.")]
FCFG = {**CFG, "feedback_targets": 2, "feedback_min_confidence": -0.7}


def _fb(*targets):
    return lambda messages: {"targets": list(targets)}


def T(line, said, category, cue="Which word?"):
    return {"line": line, "said": said, "category": category, "cue": cue, "why": "because"}


def test_feedback_is_silent_when_recognition_is_unsure():
    draft = _fb(T(0, "友達で", "grammar"))
    assert FB.choose(draft, STORY, "昨日、友達で映画を見ました。", -1.2, FCFG) == {"status": "unsure", "targets": []}
    assert FB.choose(draft, STORY, "", -0.1, FCFG)["status"] == "unsure"
    assert FB.choose(draft, STORY, "昨日", None, FCFG)["status"] == "unsure"


def test_feedback_keeps_at_most_two_targets_ranked_by_what_matters():
    draft = _fb(T(1, "本も", "grammar"), T(0, "友達で", "grammar"), T(0, "映画", "word"),
                T(1, "読みました", "meaning"))
    out = FB.choose(draft, STORY, "昨日、友達で映画を見ました。本も読みました。", -0.3, FCFG)
    assert out["status"] == "ok"
    assert [(t["line"], t["category"]) for t in out["targets"]] == [(1, "grammar"), (0, "grammar")]  # one per line


def test_feedback_drops_targets_that_arent_in_the_transcript():
    draft = _fb(T(0, "雑誌", "word"), T(5, "本も", "word"), {"line": 1, "said": "本も", "category": "style",
                                                            "cue": "?", "why": ""})
    out = FB.choose(draft, STORY, "昨日、友達で映画を見ました。本も読みました。", -0.3, FCFG)
    assert out == {"status": "none", "targets": []}


def test_meaning_comes_before_word_comes_before_grammar():
    draft = _fb(T(0, "友達で", "grammar"), T(1, "本も読み", "meaning"))
    out = FB.choose(draft, STORY, "昨日、友達で映画を見ました。本も読みました。", -0.3, {**FCFG, "feedback_targets": 1})
    assert [t["category"] for t in out["targets"]] == ["meaning"]


def test_a_target_is_found_in_the_recording_by_its_words():
    words = [{"word": "昨日、", "start": 0.5, "end": 1.0}, {"word": "友達で", "start": 1.2, "end": 1.9},
             {"word": "映画を", "start": 2.4, "end": 3.0}, {"word": "見ました。", "start": 3.0, "end": 3.6}]
    assert FB.locate("友達で映画", words) == (1.2, 3.0)
    assert FB.locate("友達で、", words) == (1.2, 1.9)          # punctuation doesn't matter
    assert FB.locate("雑誌", words) is None


def test_pauses_carry_their_place_in_the_transcript():
    vad = [(0.0, 1.0), (1.5, 3.0)]
    words = [{"word": "友達と", "start": 0.0, "end": 1.0}, {"word": "映画を見ました。", "start": 1.5, "end": 3.0}]
    m = M.delivery_metrics(vad, words, 60, CFG["pause_min_ms"])
    assert m["pauses"] == [{"start": 1.0, "end": 1.5, "ms": 500, "after": 0, "location": "mid"}]


def test_a_clip_is_cut_from_the_recording():
    assert _duration(stt.cut(_wav(10), 2.0, 3.5)) == 1.5
    assert _duration(stt.cut(_wav(2), 1.5, 5.0)) == 0.5          # past the end: what there is


def _to_feedback(sid):
    SV.act(sid, "complete"), SV.act(sid, "complete")
    SV.delivery(sid, _wav(6))
    return SV.act(sid, "complete")


def test_feedback_after_the_first_telling_end_to_end(env):
    SV.refill(None, "m")
    sid = SV.new_session()["session_id"]
    env["llm"]["feedback"] = {"targets": [T(0, "友達と", "grammar", "Particle?")]}
    assert _to_feedback(sid)["state"]["phase"] == "feedback"
    f = SV.feedback_view(sid, None, "m")
    assert f["status"] == "ok" and f["words"] == ["昨日、友達と", "映画を見ました。"]
    assert f["pauses"] == [{"after": 0, "ms": 600, "location": "mid"}]
    t = f["targets"][0]
    assert t["cue"] == "Particle?" and t["model"] == "昨日、友達と映画を見ました。" and t["model_tokens"]
    assert t["clip"] == {"start": 0.6, "end": 2.0}
    assert _duration(SV.feedback_clip(sid, 0.6, 2.0)) == pytest.approx(1.4, abs=0.01)
    SV.feedback_view(sid, None, "m")
    assert env["llm"]["feedback_calls"] == 1                          # asked once, then stored
    SV.feedback_verdict(sid, 0, True)
    assert SV.feedback_stats() == {"feedback_steps": 1, "targets": 1, "judged": 1, "right": 1, "unsure": 0,
                                   "llm_down": 0}
    with pytest.raises(ValueError):
        SV.feedback_verdict(sid, 3, True)


def test_unsure_feedback_shows_timing_but_no_words(env, monkeypatch):
    SV.refill(None, "m")
    sid = SV.new_session()["session_id"]
    orig = SV.stt.transcribe_delivery
    monkeypatch.setattr(SV.stt, "transcribe_delivery", lambda a, ms: {**orig(a, ms), "confidence": -1.5})
    _to_feedback(sid)
    f = SV.feedback_view(sid, None, "m")
    assert f["status"] == "unsure" and f["words"] == [] and f["targets"] == [] and f["pause_count"] == 1
    assert env["llm"]["feedback_calls"] == 0                          # not even asked


# ---------------------------------------------------------------- story cues and the wider story set

def test_every_story_line_needs_a_short_cue():
    no_cue = {"title": "t", "lines": [{**LINE("昨日、友達と映画を見ました。"), "cue": ""}]}
    too_long = {"title": "t", "lines": [{**LINE("昨日、友達と映画を見ました。"),
                                         "cue": "yesterday I saw a film with my friend at home"}]}
    draft, calls = _drafter(no_cue, too_long, GOOD_P)
    out = C.generate_passage(draft, _profile(), POOL, {**CFG, "passage_items": 1}, CONCEPTS)
    assert out is not None and len(calls) == 3 and "needs a cue" in calls[1][-1]["content"]
    assert C.has_cues(out) and not C.has_cues(no_cue)


def test_stories_use_mature_words_unless_set_to_the_reading_set(env, monkeypatch):
    wider = _profile()
    wider.snapshot["words"].append({"lemma": "雑誌", "reading": "ざっし", "meaning": "magazine", "tier": "familiar",
                                    "source": "test", "lesson": None, "cards": [{"id": 99}]})
    wider = Profile(wider.snapshot)
    monkeypatch.setattr(SV.learner, "readable", lambda: wider)
    story = {"title": "Magazines", "lines": [{**LINE("昨日、友達と雑誌を読みました。"), "cue": "magazine with a friend"},
                                             LINE("映画も見ました。")]}
    db.add_passage("daily", {**story, "items": ["映画"]})
    db.add_sentences([{"item_id": "映画", "japanese": "映画を見ました。", "english": "I saw a movie.",
                       "source": "generated"}])
    real = SV.config.load
    monkeypatch.setattr(SV.learner.fluency_config, "load", lambda: {**real(), "story_words": "speaking"})
    assert SV.new_session()["plan"]["passage"] is None             # 雑誌 isn't a mature card: no story today
    monkeypatch.setattr(SV.learner.fluency_config, "load", lambda: {**real(), "story_words": "reading"})
    v = SV.new_session()
    assert v["plan"]["passage"]["title"] == "Magazines"           # the reading set allows it
    assert v["plan"]["passage"]["lines"][0]["cue"] == "magazine with a friend"


def test_refill_replaces_stories_without_cues(env):
    db.add_passage("daily", {"title": "Old", "lines": [{"japanese": "映画を見ました。", "reading": "", "english": "x"}],
                             "items": ["映画"]})
    SV.refill(None, "m")
    titles = [p["title"] for p in db.unused_passages("daily")]
    assert "Old" not in titles and len(titles) == CFG["passages_in_stock"]


def test_a_refill_that_keeps_failing_stops(env, monkeypatch):
    monkeypatch.setattr(SV.content, "generate_passage", lambda *a, **k: None)
    done = SV.refill(None, "m")
    assert done["passages"] == 0                                  # gave up instead of looping



# ---------------------------------------------------------------- progress checks, baseline, calibration

def test_a_progress_check_is_one_untimed_telling_then_the_english_baseline_once():
    s = SS.start(("plan", "deliver", "baseline"), 1)
    seen = []
    while not s.finished:
        seen.append(s.phase)
        s = SS.advance(s, "complete")
    assert seen == ["plan", "deliver", "baseline"]
    assert SS.delivery_limit(s, None, CFG) is None
    assert "baseline" not in SS.start(SS.PHASES, 3).available        # never in daily practice


def test_progress_comes_only_from_checks_on_unseen_stories(env, monkeypatch):
    SV.refill(None, "m")
    assert SV.probe_status()["due"] and not SV.probe_status()["baseline_done"]
    daily = SV.new_session()["session_id"]                         # practice: not a progress point
    SV.act(daily, "complete"), SV.act(daily, "complete")
    SV.delivery(daily, _wav(5))
    SV.act(daily, "abort")
    v = SV.new_session("probe")
    sid = v["session_id"]
    assert v["kind"] == "probe" and v["state"]["available"] == ["plan", "deliver", "baseline"]
    assert v["delivery_limit"] is None and v["state"]["deliveries"] == 1
    probe_title = v["plan"]["passage"]["title"]
    assert db.get_passage(db.get_session(sid)["passage_id"])["kind"] == "probe"   # from the unseen stock
    SV.act(sid, "complete")                                        # planned
    r = SV.delivery(sid, _wav(5))
    assert r["limit_s"] is None
    v = SV.act(sid, "complete")
    assert v["state"]["phase"] == "baseline"
    r = SV.delivery(sid, _wav(5))
    assert r["baseline"] and r["metrics"]["language"] == "en" and r["metrics"]["pause_count"] == 1
    v = SV.act(sid, "complete")
    assert v["state"]["phase"] == "done"
    pr = SV.progress()
    assert len(pr["probes"]) == 1 and pr["probes"][0]["title"] == probe_title
    assert pr["baseline"]["pauses_per_min"] is not None and pr["baseline"]["run_s"] == 1.4
    st = SV.probe_status()
    assert not st["due"] and st["baseline_done"] and st["count"] == 1
    v = SV.new_session("probe")                                    # the next one: no baseline again
    assert "baseline" not in v["state"]["available"]
    monkeypatch.setattr(SV.time, "time", lambda: st["due_at"] + 1)
    assert SV.probe_status()["due"]                                # due again after 14 days


def test_no_unseen_story_means_no_check(env):
    v = SV.new_session("probe")
    assert v["state"]["phase"] == "done" and "unseen story" in v["state"]["degraded"][0]["detail"]


def _clip_session(env, tmp_path, monkeypatch):
    monkeypatch.setattr(SV, "CLIPS", str(tmp_path / "clips"))
    monkeypatch.setattr(SV, "ROOT", str(tmp_path))
    db.set_settings({"keep_calibration_clips": True})
    SV.refill(None, "m")
    sid = SV.new_session()["session_id"]
    SV.act(sid, "complete"), SV.act(sid, "complete")
    SV.delivery(sid, _wav(6))
    return db.clip_deliveries()[0]["id"]


def test_a_kept_clip_can_be_hand_checked(env, tmp_path, monkeypatch):
    did = _clip_session(env, tmp_path, monkeypatch)
    clips = SV.calibration_clips()
    assert [(c["delivery_id"], c["checked"], c["pauses"]) for c in clips] == [(did, False, 1)]
    c = SV.calibration_clip(did)
    assert c["duration"] == 6.0 and len(c["envelope"]) == 300 and c["step_ms"] == 20
    assert c["pauses"] == [{"start": 2.0, "end": 2.6, "ms": 600, "location": "mid", "before": "昨日、友達と"}]   # the words leading up to it
    assert SV.calibration_audio(did)[:4] == b"RIFF"
    with pytest.raises(ValueError):
        SV.save_calibration(did, {"pauses": [], "missed": []})     # one mark per detected pause
    r = SV.save_calibration(did, {"pauses": [{"real": True, "location": "boundary"}], "missed": [{"at": 4.5}]})
    assert r["clips"] == 1 and r["precision"] == 1.0 and r["recall"] == 0.5 and r["location_agreement"] == 0.0
    assert not r["pauses_trusted"]                                 # one clip is not enough
    assert SV.calibration_clips()[0]["checked"] and SV.calibration_clip(did)["saved"]["missed"] == [{"at": 4.5}]


def test_calibration_report_scores_agreement():
    cfg = {**CFG, "calibration_clips_target": 2, "calibration_trust": 0.8, "calibration_match_ms": 150}
    det = [{"start": 1.0, "end": 1.5, "location": "mid"}, {"start": 3.0, "end": 3.4, "location": "boundary"}]
    rows = [{"delivery_id": 1, "detected": det, "marked": {"pauses": [{"real": True, "location": "mid"},
                                                                      {"real": True, "location": "boundary"}],
                                                           "missed": [{"at": 1.6}]}},     # within 150 ms: not missed
            {"delivery_id": 2, "detected": det, "marked": {"pauses": [{"real": True, "location": "mid"},
                                                                      {"real": False, "location": "boundary"}],
                                                           "missed": []}}]
    import unittest.mock as mock
    with mock.patch.object(SV.db, "calibrations", lambda: rows):
        r = SV.calibration_report(cfg)
    assert (r["precision"], r["recall"], r["location_agreement"]) == (0.75, 1.0, 1.0)
    assert not r["pauses_trusted"] and r["location_trusted"]       # precision 0.75 < 0.8


# ---------------------------------------------------------------- guided role-plays

def test_a_scenario_is_scripted_and_checked_like_a_story():
    import copy
    bad = copy.deepcopy(SCENARIO)
    bad["turns"][0]["partner"] = "昨日、何の雑誌を見ましたか。"        # unknown word in a partner line
    bad["turns"][1]["cue"] = ""                                        # no note for the learner
    draft, calls = _drafter(bad, SCENARIO)
    sc = C.generate_scenario(draft, _profile(), POOL, {**CFG, "passage_items": 2}, CONCEPTS)
    assert sc is not None and len(calls) == 2
    repair = calls[1][-1]["content"]
    assert "partner line 1" in repair and "雑誌" in repair and "turn 2: needs a cue" in repair
    assert sc["meta"]["goal"].startswith("Say what you did") and sc["items"] == ["映画", "友達"]
    assert [t["answer"] for t in sc["lines"]][0] == "映画を見ました。"


def test_a_scenario_needs_four_to_six_turns_and_a_goal():
    short = {**SCENARIO, "turns": SCENARIO["turns"][:2], "goal": ""}
    draft, calls = _drafter(short)
    assert C.generate_scenario(draft, _profile(), POOL, CFG, CONCEPTS) is None
    assert "needs 4 to 6 turns" in calls[1][-1]["content"] and "needs a goal" in calls[1][-1]["content"]


def test_the_native_editor_reads_a_scenario_as_one_conversation():
    seen = []

    def judge(messages):
        seen.append(messages[0]["content"])
        return {"bad": [{"index": 3, "why": "doesn't answer the question"}]} if len(seen) == 1 else {"bad": []}
    draft, calls = _drafter(SCENARIO)
    sc = C.generate_scenario(draft, _profile(), POOL, {**CFG, "passage_items": 2}, CONCEPTS, judge=judge)
    assert sc is not None and "answer 2 「友達と見ました。」: doesn't answer the question" in calls[1][-1]["content"]
    assert seen[0].index("昨日、何を見ましたか") < seen[0].index("映画を見ました") < seen[0].index("誰と見ましたか")


def test_task_types_alternate_in_two_week_blocks(temp_db, monkeypatch):
    assert SV.task_today()["task"] == "retell"                  # first: stories
    db.create_session("daily", None, 60, {}, {})
    start = db.sessions("daily")[0]["started_at"]
    monkeypatch.setattr(SV.time, "time", lambda: start + 15 * SV.DAY)
    t = SV.task_today()
    assert t["task"] == "roleplay" and t["days_left"] == 13 and t["auto"]
    monkeypatch.setattr(SV.time, "time", lambda: start + 29 * SV.DAY)
    assert SV.task_today()["task"] == "retell"
    db.set_settings({"task_type": "roleplay"})
    assert SV.task_today() == {"task": "roleplay", "auto": False, "days_left": None}


def _roleplay(env):
    db.set_settings({"task_type": "roleplay"})
    SV.refill(None, "m")
    return SV.new_session()


def test_a_whole_role_play_session(env):
    v = _roleplay(env)
    sid, plan = v["session_id"], v["plan"]
    assert plan["task"] == "roleplay" and plan["passage"]["meta"]["goal"] and v["delivery_limit"] is None
    assert plan["passage"]["turns"][0]["tokens"] and plan["passage"]["turns"][0]["answer_tokens"]
    SV.act(sid, "complete"), SV.act(sid, "complete")            # warm-up, goal card
    for run in (1, 2, 3):
        for k in range(4):
            r = SV.turn(sid, k, 100.0, _wav(4))
            assert r["run"] == run and r["latency_ms"] == 600   # speech starts 0.6 s in
        v = SV.act(sid, "complete")
        if run == 1:
            assert v["state"]["phase"] == "feedback"
            f = SV.feedback_view(sid, None, "m")
            assert len(f["turns"]) == 4 and f["turns"][0]["said"] == "昨日、友達と映画を見ました。"
            assert f["turns"][0]["latency_ms"] == 600 and f["median_latency_ms"] == 600
            v = SV.act(sid, "complete")
    assert v["state"]["phase"] == "done"
    runs = v["summary"]["deliveries"]
    assert [d["n"] for d in runs] == [1, 2, 3] and all(d["median_latency_ms"] == 600 for d in runs)
    d1 = db.deliveries(sid)[0]["metrics"]
    assert d1["answers"] == 4 and d1["pause_count"] == 4 and d1["speaking_time_s"] == 11.2
    assert not any(os.path.exists(SV._tmp_turn(sid, k)) for k in range(4))   # audio gone with the session


def test_role_play_feedback_points_at_one_answer_and_its_clip(env):
    v = _roleplay(env)
    sid = v["session_id"]
    SV.act(sid, "complete"), SV.act(sid, "complete")
    for k in range(4):
        SV.turn(sid, k, 100.0, _wav(4))
    SV.act(sid, "complete")
    env["llm"]["feedback"] = {"targets": [T(2, "映画を見ました", "meaning", "A book?")]}
    f = SV.feedback_view(sid, None, "m")
    t = f["targets"][0]
    assert t["turn"] == 2 and t["model"] == "はい、本も読みました。" and t["clip"] == {"start": 2.6, "end": 4.0}
    assert _duration(SV.feedback_clip(sid, 2.6, 4.0, turn=2)) == pytest.approx(1.4, abs=0.01)


def test_turns_only_in_a_role_play_run(env):
    SV.refill(None, "m")
    sid = SV.new_session()["session_id"]                        # a story day
    SV.act(sid, "complete"), SV.act(sid, "complete")
    with pytest.raises(ValueError):
        SV.turn(sid, 0, 1.0, _wav(2))


def test_no_role_play_in_stock_means_a_story_today(env, monkeypatch):
    db.set_settings({"task_type": "roleplay"})
    monkeypatch.setattr(SV.content, "generate_scenario", lambda *a, **k: None)
    SV.refill(None, "m")
    v = SV.new_session()
    assert v["plan"]["task"] == "retell" and "No role-play in stock" in v["plan"]["warning"]



def test_a_new_session_clears_audio_left_by_unfinished_ones(env):
    v = _roleplay(env)
    sid = v["session_id"]
    SV.act(sid, "complete"), SV.act(sid, "complete")
    SV.turn(sid, 0, 1.0, _wav(3))
    assert os.path.exists(SV._tmp_turn(sid, 0))                  # walked away mid-run…
    SV.new_session()
    assert not os.path.exists(SV._tmp_turn(sid, 0))              # …gone when the next one starts


# ---------------------------------------------------------------- extras: pitch accent (never graded)

from server.fluency import extras as X                          # noqa: E402


@pytest.mark.parametrize("kana,morae", [("キョウ", ["キョ", "ウ"]), ("コーヒー", ["コ", "ー", "ヒ", "ー"]),
                                        ("がっこう", ["ガ", "ッ", "コ", "ウ"]), ("シャシン", ["シャ", "シ", "ン"])])
def test_morae_split(kana, morae):
    assert X.split_morae(kana) == morae


@pytest.mark.parametrize("accent,morae,kind_,pat", [
    (0, 2, "heiban", "LHH"), (1, 2, "atamadaka", "HLL"), (2, 2, "odaka", "LHL"),
    (2, 3, "nakadaka", "LHLL"), (3, 4, "nakadaka", "LHHLL"), (0, 4, "heiban", "LHHHH")])
def test_accent_kinds_and_patterns(accent, morae, kind_, pat):
    assert X.kind(accent, morae) == kind_ and "".join(X.pattern(accent, morae)) == pat


def test_a_two_mora_word_has_no_drop_inside():
    assert X.possible_kinds(2) == ["heiban", "atamadaka", "odaka"]
    assert X.possible_kinds(3) == list(X.KINDS)


def test_an_accent_is_used_only_when_both_dictionaries_agree():
    assert X.verified((2, 2), (2, 3)) == 2                       # 橋: drop after the word
    assert X.verified((0, 2), (3, 3)) == 0                       # 端: VOICEVOX marks flat at the phrase's end
    assert X.verified((1, 2), (2, 3)) is None                    # disagree
    assert X.verified((1, 2), (1, 4)) is None                    # a different word split
    assert X.verified(None, (1, 3)) is None


def test_the_model_voice_must_fall_where_the_accent_says():
    st = lambda *xs: list(xs)
    assert X.falls_where_expected(st(0, 2, 2, 0), 2)              # falls right after mora 2
    assert X.falls_where_expected(st(2, 3, 0, 0), 1)              # peak delay: one mora late still counts
    assert not X.falls_where_expected(st(2, 3, 3, 0, 0), 1)       # two late: not this accent
    assert X.falls_where_expected(st(-1, 1, 1.2, 0.8), 0)         # flat: no fall of a semitone or more
    assert not X.falls_where_expected(st(-1, 1, 1, -1), 0)
    q = {"accent_phrases": [{"moras": [{"pitch": 5.8}, {"pitch": 0.0}, {"pitch": 5.7}]}]}
    sem = X.planned_semitones(q, 2)
    assert sem[1] is None and round(sem[0] - sem[2], 2) == round(12 * 0.1 / np.log(2), 2)


import numpy as np                                               # noqa: E402


def _tone(freqs, rate=16000, secs=1.0):
    t = np.arange(int(rate * secs)) / rate
    f = np.interp(t, np.linspace(0, secs, len(freqs)), freqs)
    x = (0.3 * np.sin(2 * np.pi * np.cumsum(f) / rate) * 32767).astype(np.int16)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(x.tobytes())
    return out.getvalue()


def test_pitch_tracking_finds_the_fundamental():
    hz = [f for _, f in X.pitch_track(_tone([220]))]
    assert hz and abs(np.median([f for f in hz if f]) - 220) < 2
    c = X.contour(_tone([150, 300]))                              # a rising glide
    assert c[0][0] == 0 and c[-1][1] > c[0][1] + 8                # an octave up ≈ 12 semitones
    assert X.contour(_wav(1)) == []                               # silence: nothing to draw


def test_sessions_hear_every_kind_and_keep_production_words_apart():
    import random as rnd
    words = {f"w{k}": (a, m) for k, (a, m) in enumerate([(0, 3), (1, 3), (2, 3), (3, 3)] * 5)}
    s = X.build_session(words, 8, 4, rnd.Random(1))
    kinds = [i["kind"] for i in s["perception"]]
    assert set(kinds) == set(X.KINDS) and len(kinds) == 8
    assert not {i["word"] for i in s["perception"]} & {i["word"] for i in s["production"]}
    assert all(o["kind"] in X.KINDS for o in s["perception"][0]["options"])


def test_the_accent_module_end_to_end(env, monkeypatch):
    monkeypatch.setattr(SV.tts, "voicevox_up", lambda: True)
    accents = {"映画": (0, 3), "友達": (0, 4), "本": (1, 2), "犬": (2, 2), "猫": (1, 2), "昨日": (2, 3)}
    monkeypatch.setattr(X, "unidic_accent", lambda w: accents.get(w))
    monkeypatch.setattr(X, "voicevox_accent", lambda w, sp: (lambda a: a and (a[1] + 1 if a[0] == 0 else a[0], a[1] + 1))(accents.get(w)))

    def synth(text, sp):
        a = accents[text.removesuffix(X.CARRIER)]
        flat = [0.0] * (a[1] + 1)
        pitch = flat if a[0] == 0 else [1.0 if k < a[0] else 0.0 for k in range(a[1] + 1)]
        return b"wav", {"accent_phrases": [{"moras": [{"pitch": 5.0 + p} for p in pitch]}]}
    monkeypatch.setattr(X, "synthesize", synth)
    s = SV.start_accent()
    assert s["perception"] and s["perception"][0]["tokens"]
    assert {w for w, (a, _) in db.accent_words(CFG["accent_voice"]).items() if a is not None} >= {"映画", "昨日"}
    item = s["perception"][0]
    r = SV.accent_answer(s["id"], 0, item["kind"])
    assert r == {"right": item["kind"], "correct": True}
    st = SV.accent_finish(s["id"])
    assert st["done"] == 1 and st["of"] == 6 and st["sessions"][0]["right"] == 1
    monkeypatch.setattr(SV.tts, "voicevox_up", lambda: False)
    with pytest.raises(ValueError):
        SV.start_accent()


def test_shadowing_uses_only_practised_stories(env):
    SV.refill(None, "m")
    assert SV.shadow_stories() == []
    SV.new_session()                                               # its story is now practised
    stories = SV.shadow_stories()
    assert len(stories) == 1 and stories[0]["lines"][0]["tokens"]


def test_a_story_read_in_the_reading_tool_is_the_next_one_retold(env):
    SV.refill(None, "m")
    stock = db.unused_passages("daily")
    last = stock[-1]["id"]
    db.set_passage_meta(last, {"read_at": 1.0})
    db.set_settings({"task_type": "retell"})
    v = SV.new_session()
    assert db.get_session(v["session_id"])["passage_id"] == last


def test_what_a_spoken_target_was_about_comes_back_in_the_warm_up(env):
    from server.fluency import feedback as FB
    p = SV.learner.eligible()
    missed = FB.missed_items("友達と映画を見ました。", "友達を映画を見ました", p)
    assert "particle.to.with" in missed and "友達" not in missed and "映画" not in missed
    SV.refill(None, "m")
    v = SV.new_session()
    sid = v["session_id"]
    line = v["plan"]["passage"]["lines"][0]["japanese"]
    want = FB.missed_items(line, "", p)
    did = db.add_delivery(sid, 1, "Aoi", 60, "", -0.1, {"words": []}, None)
    db.add_feedback(did, {"status": "ok", "targets": [{"line": 0, "said": "", "category": "word", "cue": "?",
                                                       "why": "", "verdict": True}]})
    assert SV._spoken_errors(p, 0)[:len(want)] == want
    db.add_feedback(did, {"status": "ok", "targets": [{"line": 0, "said": "", "category": "word", "cue": "?",
                                                       "why": "", "verdict": False}]})
    rows = db.feedback_rows()
    db.update_feedback(rows[0]["id"], {"status": "ok", "targets": []})
    assert SV._spoken_errors(p, 0) == []                          # marked "not a real mistake": left out


def test_a_refill_prunes_checks_and_role_plays_that_no_longer_pass(env):
    bad = {"title": "Magazines", "lines": [{**LINE("雑誌を読みました。"), "cue": "magazine"}], "items": ["映画"]}
    db.add_passage("probe", bad)
    db.add_passage("roleplay", {"title": "Bad", "lines": [{"partner": "雑誌ですか。", "answer": "はい。"}], "items": []})
    SV._prune(SV.learner.eligible(), CONCEPTS)
    assert not any(p["title"] in ("Magazines", "Bad") for k in ("probe", "roleplay") for p in db.unused_passages(k))
