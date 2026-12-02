"""Typed roleplay tests (ROLEPLAY.md): the partner's validated lines, the
mark-first correction, hints only after an attempt, and the turn flow.

Run: .venv/bin/python -m pytest tests/
"""
import pytest
from fastapi.responses import JSONResponse

from server import db
from server.fluency import config as fluency_config
from server.fluency import content
from server.learner import grammar
from server.learner import service as learner
from server.learner.profile import Profile
from server.roleplay import api, partner, tracking, writing


def _profile():
    words = [{"lemma": l, "reading": r, "meaning": m, "tier": "familiar", "source": "test", "lesson": None,
              "cards": [{"id": k}]}
             for k, (l, r, m) in enumerate([("友達", "ともだち", "friend"), ("映画", "えいが", "movie"),
                                            ("見る", "みる", "to see"), ("本", "ほん", "book"),
                                            ("読む", "よむ", "to read"), ("昨日", "きのう", "yesterday"),
                                            ("行く", "いく", "to go"), ("会う", "あう", "to meet"),
                                            ("土曜", "どよう", "Saturday"), ("する", "する", "to do"),
                                            ("良い", "よい", "good"), ("犬", "いぬ", "dog")])]
    return Profile({"textbook": "jfbp-r4-kana", "lesson": 10, "phrases": [], "words": words,
                    "grammar": sorted(grammar.concepts_through(grammar.load_textbook("jfbp-r4-kana"), 10))})


P = _profile()
CONCEPTS = grammar.load_concepts()
W = lambda item: {"kind": "word", "item": item, "label": item, "meaning": ""}


def _drafter(*outs):
    """A fake LLM returning the given outputs in turn (then the last one forever)."""
    calls = []

    def draft(messages):
        calls.append(list(messages))
        return outs[min(len(calls) - 1, len(outs) - 1)]
    return draft, calls


# ---------------------------------------------------------------- the partner

def test_partner_line_with_an_unknown_word_is_rewritten():
    draft, calls = _drafter({"japanese": "昨日、雑誌を読みました。", "reading": "", "english": "x"},
                            {"japanese": "昨日、本を読みました。", "reading": "", "english": "I read a book."})
    t = partner.turn(draft, P, CONCEPTS, partner.history([]))
    assert t["japanese"] == "昨日、本を読みました。" and t["drafts"] == 2 and not t["salvaged"]
    assert "雑誌" in calls[1][-1]["content"]                      # the repair names the problem
    assert calls[0][0] == {"role": "user", "content": partner.OPENER}


def test_partner_never_says_a_word_target_first():
    draft, _ = _drafter({"japanese": "映画を見ましたか。", "reading": "", "english": ""},
                        {"japanese": "昨日、何をしましたか。", "reading": "", "english": ""})
    avoid = partner.unsaid_targets([W("映画")], [], P)
    assert partner.turn(draft, P, CONCEPTS, partner.history([]), avoid)["japanese"] == "昨日、何をしましたか。"
    assert partner.unsaid_targets([W("映画")], ["映画を見ました。"], P) == set()   # once written, it's free


def test_partner_salvages_the_valid_sentences_when_no_draft_passes():
    draft, _ = _drafter({"japanese": "昨日、本を読みました。雑誌も読みました。", "reading": "", "english": ""})
    t = partner.turn(draft, P, CONCEPTS, partner.history([]), max_drafts=2)
    assert t["salvaged"] and t["japanese"] == "昨日、本を読みました。"


def test_known_words_that_make_nonsense_go_back_to_the_editor():
    draft, calls = _drafter({"japanese": "映画は誰の友達ですか。", "reading": "", "english": "Whose friend is the movie?"},
                            {"japanese": "昨日、何を見ましたか。", "reading": "", "english": "What did you watch yesterday?"})
    editor, ecalls = _drafter({"bad": [{"sentence": "映画は誰の友達ですか。", "why": "odd question"}]}, {"bad": []})
    t = partner.turn(draft, P, CONCEPTS, partner.history([]), editor=editor, scene={"title": "Weekend"})
    assert t["japanese"] == "昨日、何を見ましたか。" and t["drafts"] == 2
    assert "odd question" in calls[1][-1]["content"] and "Never swap" in calls[1][-1]["content"]
    assert "Weekend" in ecalls[0][0]["content"]


def test_a_flagged_sentence_is_never_salvaged_and_a_failed_editor_doesnt_block():
    draft, _ = _drafter({"japanese": "そうですか。映画は誰の友達ですか。", "reading": "", "english": ""})
    editor, _ = _drafter({"bad": [{"sentence": "映画は誰の友達ですか", "why": "odd"}]})
    t = partner.turn(draft, P, CONCEPTS, partner.history([]), max_drafts=2, editor=editor)
    assert t["salvaged"] and t["japanese"] == "そうですか。"

    draft, _ = _drafter({"japanese": "そうですか。映画は誰の友達ですか。", "reading": "", "english": ""})
    editor, _ = _drafter({"bad": [{"sentence": "そうですか。映画は誰の友達ですか。", "why": "spans both"}]})
    assert partner.turn(draft, P, CONCEPTS, partner.history([]), max_drafts=1, editor=editor)["japanese"] == "そうですか。"

    def broken(messages):
        raise RuntimeError("no network")
    draft, _ = _drafter({"japanese": "昨日、何を見ましたか。", "reading": "", "english": ""})
    assert partner.turn(draft, P, CONCEPTS, partner.history([]), editor=broken)["japanese"] == "昨日、何を見ましたか。"


def test_a_draft_that_only_says_a_target_still_needs_the_editor():
    draft, _ = _drafter({"japanese": "映画は誰の友達ですか。", "reading": "", "english": ""})
    editor, _ = _drafter({"bad": [{"sentence": "映画は誰の友達ですか。", "why": "nonsense"}]})
    t = partner.turn(draft, P, CONCEPTS, partner.history([]), {"映画"}, max_drafts=2, editor=editor)
    assert t["salvaged"] and t["japanese"] == "そうですか。"


def test_scene_with_unknown_key_words_is_redesigned():
    bad = {"title": "Pharmacy", "setting": "", "ai_role": "", "user_role": "", "goal": "", "intro": "",
           "key_words": ["薬"], "targets": ["映画"]}
    good = {**bad, "title": "Weekend", "key_words": ["映画", "見る"], "targets": ["映画", "友達"]}
    draft, calls = _drafter(bad, good)
    scene, targets = partner.design_scene(draft, P, CONCEPTS, [W("映画"), W("友達"), W("本")])
    assert scene["title"] == "Weekend" and [t["item"] for t in targets] == ["映画", "友達"]
    assert "薬" in calls[1][-1]["content"] and "key_words" not in scene


def test_history_maps_roles_and_starts_with_the_learner():
    h = partner.history([{"role": "partner", "text": "こんにちは。"}, {"role": "learner", "text": "はい。"}])
    assert [m["role"] for m in h] == ["user", "assistant", "user"]


# ---------------------------------------------------------------- the learner's writing

def test_marks_give_place_and_kind_but_not_the_answer():
    errors = [{"wrong": "を", "right": "に", "category": "particle", "explanation": "e"},
              {"wrong": "行きます", "right": "行きました", "category": "verb form", "explanation": "e"},
              {"wrong": "ないもの", "right": "x", "category": "other", "explanation": "e"}]
    m = writing.marks("昨日、映画館を行きます。", errors)
    assert [(x["start"], x["end"], x["category"]) for x in m] == [(6, 7, "particle"), (7, 11, "verb form"),
                                                                    (None, None, "other")]
    assert all("right" not in x and "explanation" not in x for x in m)


def test_repeated_fragments_mark_different_places():
    errors = [{"wrong": "を", "right": "に", "category": "particle", "explanation": ""}] * 2
    assert [x["start"] for x in writing.marks("本を友達を", errors)] == [1, 4]


def test_check_keeps_three_real_errors_and_a_known_category():
    draft, calls = _drafter({"errors": [{"wrong": "合い", "right": "会い", "category": "kanji", "explanation": "e"},
                                        {"wrong": "は", "right": "は", "category": "particle", "explanation": "same"},
                                        {"wrong": "a", "right": "b", "category": "nonsense", "explanation": ""},
                                        {"wrong": "c", "right": "d", "category": "other", "explanation": ""},
                                        {"wrong": "e", "right": "f", "category": "other", "explanation": ""}],
                             "corrected": "友達に会いました。"})
    r = writing.check(draft, "友達に合いました。", "昨日、何をしましたか。", {"ai_role": "friend"})
    assert [e["wrong"] for e in r["errors"]] == ["合い", "a", "c"]          # a non-change is dropped
    assert r["errors"][1]["category"] == "other"
    assert "昨日、何をしましたか。" in calls[0][0]["content"]
    assert writing.CATEGORIES["kanji"].startswith("kanji: same sound")


def test_hint_needs_an_attempt_and_is_one_known_word():
    assert not writing.has_attempt("") and not writing.has_attempt("um what")
    assert writing.has_attempt("きのう")
    draft, calls = _drafter({"word": "映画を見る", "pointer": "x"}, {"word": "雑誌", "pointer": "x"},
                            {"word": "映画", "pointer": "what you watched"})
    assert writing.hint(draft, P, CONCEPTS, "昨日", tries=3) == {"word": "映画", "pointer": "what you watched"}
    assert len(calls) == 3                                     # a phrase, then an unknown word, were refused
    draft, _ = _drafter({"word": "見ました。昨日", "pointer": ""})
    assert writing.hint(draft, P, CONCEPTS, "昨日") is None


# ---------------------------------------------------------------- the turn flow (mocked LLM)

@pytest.fixture
def flow(tmp_path, monkeypatch):
    """The API with a temp database, a test profile and a scripted LLM:
    script[schema name] = [outputs in order]."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kaiwa.db"))
    db.init()
    monkeypatch.setattr(learner, "profile", lambda: P)
    monkeypatch.setattr(learner, "readable", lambda: P)
    monkeypatch.setattr(learner, "writable", lambda: P)
    monkeypatch.setitem(learner._cache, "concepts", CONCEPTS)
    monkeypatch.setattr(learner, "tokens", lambda text, reading=None, tags=None: [{"surface": text, **t} for t in tags or [] if t])
    monkeypatch.setattr(learner, "show", lambda text: text)
    monkeypatch.setattr(api, "_llm", lambda: (None, "test-model"))
    monkeypatch.setattr(api, "_not_ready", lambda: None)
    monkeypatch.setattr(learner, "prepare_session", lambda: {"warning": None, "eligible": {}})
    monkeypatch.setattr(tracking, "pick_grammar", lambda items, events, cfg, rng=None, focus=(): [])
    monkeypatch.setattr(api, "_focus_grammar", lambda: [])
    monkeypatch.setattr(tracking, "pick_words", lambda items, profile, events, cfg, now=None, rng=None:
                        [W("映画"), W("友達")])
    names = {id(partner.SCENE_SCHEMA): "scene", id(partner.REPLY_SCHEMA): "reply",
             id(writing.CHECK_SCHEMA): "check", id(writing.HINT_SCHEMA): "hint",
             id(partner.EDITOR_SCHEMA): "editor"}
    script = {k: [] for k in names.values()}
    script["editor"] = [{"bad": []}] * 50
    seen = []

    def claude_json(client, model, system, schema, effort="low", extra_system=""):
        name = names[id(schema)]
        seen.append((name, system, extra_system))
        return lambda messages: script[name].pop(0)
    monkeypatch.setattr(content, "claude_json", claude_json)
    return script, seen


STEPS = [{"do": "Say what you did", "partner": "昨日、何をしましたか。", "learner": "映画を見ました。"},
         {"do": "Say what else", "partner": "本も読みましたか。", "learner": "はい、本も読みました。"}]
SCENE = {"title": "Weekend plans", "setting": "A phone call.", "ai_role": "a friend", "user_role": "you",
         "goal": "Tell them about the film.", "intro": "Tell your friend what you did.",
         "key_words": ["映画"], "targets": ["映画"], "steps": STEPS}
REPLY = lambda j: {"japanese": j, "reading": "", "english": "…"}
CLEAN = {"errors": [], "corrected": ""}
MARKED = {"errors": [{"wrong": "を", "right": "と", "category": "particle", "explanation": "with a friend: と"}],
          "corrected": "友達と映画を見ました。"}


def _ok(r):
    assert not isinstance(r, JSONResponse), r.body
    return r


def test_a_marked_reply_is_repaired_before_the_answer_and_the_partner_waits(flow):
    script, seen = flow
    script["scene"] += [SCENE]
    sid = _ok(api.start())["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。")]
    _ok(api.partner_turn(sid))
    assert any(name == "reply" and "Weekend plans" in extra for name, _, extra in seen)   # the scene's own block

    script["check"] += [MARKED]
    w = _ok(api.write(sid, {"text": "友達を映画を見ました。"}))
    assert not w["ok"] and w["marks"][0]["category"] == "particle"
    assert "と" not in str(w)                                       # no answer yet
    assert isinstance(api.partner_turn(sid), JSONResponse)        # the partner waits for the repair

    script["check"] += [CLEAN]
    r = _ok(api.retry(w["id"], {"text": "友達と映画を見ました。"}))
    assert r["fixed"] and r["first"][0]["right"] == "と"            # now the answer
    m = db.get_roleplay_message(w["id"])
    assert m["text"] == "友達と映画を見ました。" and len(m["meta"]["attempts"]) == 2
    assert isinstance(api.retry(w["id"], {"text": "x"}), JSONResponse)   # only once

    script["reply"] += [REPLY("いいですね。")]
    _ok(api.partner_turn(sid))
    convo = partner.history(db.roleplay_messages(sid))
    assert convo[-2]["content"] == "友達と映画を見ました。"           # the partner reads the repaired line
    assert _ok(api.end(sid)) == {"replies": 1, "clean_first_time": 0, "marked": 1, "fixed_on_retry": 1,
                                 "hints": 0, "looked_up": 0}


def test_reveal_without_a_retry_and_a_clean_reply_goes_straight_on(flow):
    script, _ = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。"), REPLY("そうですか。")]
    api.partner_turn(sid)
    script["check"] += [MARKED]
    w = api.write(sid, {"text": "友達を映画を見ました。"})
    r = _ok(api.reveal(w["id"]))
    assert r["first"][0]["right"] == "と" and r["corrected"] == "友達と映画を見ました。"
    assert db.get_roleplay_message(w["id"])["meta"]["revealed"]
    _ok(api.partner_turn(sid))
    script["check"] += [CLEAN]
    assert _ok(api.write(sid, {"text": "はい、そうです。"}))["ok"]


def test_hint_before_writing_anything_is_refused(flow):
    script, _ = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。")]
    api.partner_turn(sid)
    assert isinstance(api.hint(sid, {"attempt": ""}), JSONResponse)
    script["hint"] += [{"word": "映画", "pointer": "what you watched"}]
    assert _ok(api.hint(sid, {"attempt": "きのう"}))["word"] == "映画"


def test_an_unreachable_checker_lets_the_reply_through(flow, monkeypatch):
    script, _ = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。")]
    api.partner_turn(sid)
    r = _ok(api.write(sid, {"text": "映画を見ました。"}))             # script["check"] is empty: the call fails
    assert r["ok"] and r["unchecked"]


def test_words_are_logged_seen_looked_up_used_and_wrong(flow):
    script, _ = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    assert [(e["item_id"], e["kind"]) for e in db.roleplay_events(sid)] == [("映画", "target")]
    script["reply"] += [REPLY("昨日、友達と何を見ましたか。")]
    p = api.partner_turn(sid)
    assert {e["item_id"] for e in db.roleplay_events(sid, ("exposure",))} == {"昨日", "友達", "見る"}
    assert {t["item"] for t in p["tokens"]} == {"昨日", "友達", "見る"}          # their furigana starts hidden
    _ok(api.lookup(p["id"], {"kind": "reading", "item": "昨日"}))
    assert _ok(api.lookup(p["id"], {"kind": "meaning", "item": "昨日"}))["meaning"] == "yesterday"
    script["hint"] += [{"word": "本", "pointer": "what you read"}]
    api.hint(sid, {"attempt": "ほん"})
    script["check"] += [{"errors": [{"wrong": "友達を", "right": "友達と", "category": "particle",
                                     "explanation": ""}], "corrected": ""}]
    w = api.write(sid, {"text": "友達を本を読みました。"})
    assert not db.roleplay_events(sid, ("use", "error"))                    # not finished yet
    script["check"] += [CLEAN]
    api.retry(w["id"], {"text": "友達と本を読みました。"})
    got = {(e["item_id"], e["kind"], e["detail"]) for e in db.roleplay_events(sid, ("use", "error"))}
    words = {g for g in got if "." not in g[0]}
    assert words == {("友達", "use", "repaired"), ("本", "use", "hint"), ("読む", "use", "")}
    # grammar too, by concept: と was new in the fix; を was inside the first mark, so it counts as repaired
    assert {g for g in got if "." in g[0]} == {("particle.to.with", "use", ""),
                                               ("particle.wo.object", "use", "repaired"),
                                               ("verb.mashita", "use", "")}
    assert api.end(sid)["looked_up"] == 1


def test_a_mistake_that_stays_wrong_is_an_error():
    attempts = [{"text": "友達を本を読みました。", "errors": [{"wrong": "友達を"}]},
                {"text": "友達を本を読みました。", "errors": [{"wrong": "友達を"}]}]
    assert tracking.learner_events(attempts, set(), P) == [("友達", "error", ""), ("本", "use", ""),
                                                           ("読む", "use", ""),
                                                           ("particle.wo.object", "error", ""),
                                                           ("verb.mashita", "use", "")]


def test_grammar_is_credited_only_when_one_known_concept_fits():
    # 友達に…読む: a bare に with no time word or known verb could be several concepts, so it credits none
    assert [c for _, _, c in tracking.grammar_spans("友達に本を読みました。", P)] == \
        ["particle.wo.object", "verb.mashita"]
    assert [c for _, _, c in tracking.grammar_spans("土曜に行きました。", P)] == ["particle.ni.time", "verb.mashita"]


def test_this_weeks_grammar_leads_the_pool_even_after_the_last_scene_used_it():
    G = lambda item: {"kind": "grammar", "item": item, "label": item, "meaning": ""}
    items = [G("a"), G("b"), G("c"), G("new")]
    events = [{"item_id": "new", "kind": "target", "session_id": 5, "ts": 0}]
    pool = tracking.pick_grammar(items, events, {"roleplay_pool_grammar": 2}, focus=["new"])
    assert pool[0]["item"] == "new" and pool[0]["focus"] and len(pool) == 2 and "focus" not in pool[1]
    assert all(not t.get("focus") for t in tracking.pick_grammar(items, [], {"roleplay_pool_grammar": 2}))


def test_a_scene_always_includes_one_of_this_weeks_grammar():
    G = {"kind": "grammar", "item": "existence.arimasu_imasu", "label": "あります", "meaning": "", "focus": True}
    draft, calls = _drafter({**SCENE, "targets": ["映画"], "steps": STEPS})
    scene, targets = partner.design_scene(draft, P, CONCEPTS, [G, W("映画"), W("友達")])
    assert targets[0]["item"] == "existence.arimasu_imasu" and "class just taught" in calls[0][0]["content"]


def test_scene_words_looked_up_or_wrong_come_back_then_due_then_rest():
    now = 1_800_000_000.0
    day = 86400
    def word(lemma, due_in):
        return {"lemma": lemma, "reading": lemma, "meaning": "", "tier": "familiar", "source": "t", "lesson": None,
                "cards": [{"id": 1, "type": 2, "interval": 10, "last_review": now - 10 * day + due_in * day}]}
    p = Profile({"textbook": "jfbp-r4-kana", "lesson": 10, "phrases": [], "grammar": [],
                 "words": [word("本", 30), word("犬", 5), word("猫", -2), word("友達", 0.5), word("映画", 20)]})
    items = [W(w) for w in ("本", "犬", "猫", "友達", "映画")]
    cfg = {"roleplay_pool_words": 5, "roleplay_reuse_days": 7, "roleplay_due_window_days": 1,
           "roleplay_fresh_sessions": 3}
    ev = lambda item, kind, ts, sid=1, detail="": {"item_id": item, "kind": kind, "ts": ts, "session_id": sid,
                                                   "detail": detail}
    events = [ev("本", "meaning", now - day),                      # looked up: comes back first
              ev("映画", "error", now - 2 * day), ev("映画", "use", now - day),   # since written fine
              ev("犬", "target", now - day, sid=9)]               # a recent scene's word: rests
    order = [t["item"] for t in tracking.pick_words(items, p, events, cfg, now)]
    assert order == ["本", "猫", "友達", "映画", "犬"]          # reuse, overdue, due soon, later, resting


# ---------------------------------------------------------------- the known set

def test_roleplay_reads_with_a_wider_known_set_than_speaking():
    cfg = fluency_config.load()
    assert cfg["roleplay_word_min_interval_days"] == 1 and cfg["roleplay_word_min_retrievability"] == 0.0
    assert cfg["roleplay_word_min_interval_days"] < cfg["word_min_interval_days"]


# ---------------------------------------------------------------- the speaking warm-up

def test_roleplay_mistakes_move_up_in_the_warm_up_until_written_right():
    from server.fluency import speaking
    ev = lambda item, kind, ts, detail="": {"item_id": item, "kind": kind, "ts": ts, "detail": detail}
    events = [ev("本", "error", 10), ev("犬", "error", 20), ev("犬", "use", 30),     # 犬: fixed since
              ev("猫", "error", 40), ev("猫", "use", 50, "hint"),                    # with a hint: still open
              ev("鳥", "error", 1)]                                                  # too long ago
    assert tracking.unresolved_errors(events, since=5) == ["猫", "本"]
    cards = {"due": {"due": 0}, "later": {"due": 999}, "本": {"due": 999}}
    order = speaking.queue(["new", "later", "本", "due", "猫"], cards, now=100, boost=["猫", "本", "x"])
    assert order == ["due", "猫", "本", "new", "later"]            # due first; boosted before new


# ---------------------------------------------------------------- stories and checks (pure parts)

from server.roleplay import probes  # noqa: E402


def test_finished_stories_are_retold_first():
    ps = [{"id": 1, "meta": None}, {"id": 2, "meta": {"read_at": 20}}, {"id": 3, "meta": {"read_at": 10}}]
    assert [p["id"] for p in probes.read_first(ps)] == [3, 2, 1]


def test_kanji_sample_takes_known_kanji_words_and_checks_typed_readings():
    lines = [{"japanese": "昨日、友達と本を読みました。", "reading": "きのう、ともだちとほんをよみました。"}]
    sample = probes.kanji_sample(lines, P, 10)
    assert {k["word"]: k["reading"] for k in sample} == {"昨日": "きのう", "友達": "ともだち", "本": "ほん", "読む": "よむ"}
    assert len(probes.kanji_sample(lines, P, 10, skip={"本"})) == 3           # looked up during the check
    assert probes.reading_right("キノウ", "きのう") and not probes.reading_right("きの", "きのう")


def test_reading_and_writing_results():
    data = {"lines": [{"japanese": "昨日、本を読みました。"}],
            "questions": [{"answer": 1}, {"answer": 0}, {"answer": 3}],
            "kanji": [{"reading": "きのう"}, {"reading": "ほん"}], "lookups": [{"item": "本"}]}
    r = probes.reading_result(data, 30, [1, 0, 2], ["きのう", "もと"])
    assert r == {"seconds": 30, "chars": 9, "chars_per_min": 18.0, "comprehension": 0.67,
                 "kanji_readings": 0.5, "lookups": 1}
    w = probes.writing_result("昨日、友達と本を読みました。映画も見ました。", 120,
                              {"errors": [{}], "corrected": ""}, P)
    assert w["chars"] == 19 and w["sentences"] == 2 and w["errors"] == 1 and w["errors_per_100"] == 5.3
    assert w["known_words"] == 6 and w["kanji"] == 9
    assert probes.writing_result("映画", 60, None, P)["errors"] is None       # couldn't be checked


def test_checks_are_due_every_fourteen_days_and_prompts_rotate():
    cfg = fluency_config.load()
    now = __import__("time").time()
    rows = [{"kind": "reading", "ended_at": 1, "started_at": now - 3 * 86400, "data": {}},
            {"kind": "writing", "ended_at": 1, "started_at": now - 20 * 86400, "data": {"prompt": probes.prompts()[0]}}]
    st = probes.status(rows, cfg, 2)
    assert not st["reading"]["due"] and st["writing"]["due"] and st["stock"] == 2
    assert probes.next_prompt(rows[1:]) == probes.prompts()[1]
    assert probes.next_prompt([]) == probes.prompts()[0]


# ---------------------------------------------------------------- stories and checks (API)

def _story(lines=("昨日、友達と本を読みました。",)):
    return {"title": "A book", "items": [], "lines": [{"japanese": j, "reading": "", "english": "e", "cue": "a book"}
                                                       for j in lines]}


def test_a_read_story_is_marked_for_retelling_and_logged(flow):
    pid = db.add_passage("daily", _story())
    s = _ok(api.story())["story"]
    assert s["id"] == pid and s["lines"][0]["tokens"]
    assert _ok(api.story_lookup(pid, {"kind": "meaning", "item": "本", "surface": "本"}))["meaning"] == "book"
    assert _ok(api.story_done(pid))["read_waiting"] == 1
    assert db.get_passage(pid)["meta"]["read_at"]
    assert _ok(api.story())["story"] is None                                      # nothing unread left
    assert {e["item_id"] for e in db.roleplay_events(kinds=("exposure",))} >= {"友達", "本", "読む"}


def test_reading_check_times_asks_and_scores(flow):
    p = _story()
    db.add_passage("reading_probe", {**p, "meta": {"questions": [
        {"question": f"Q{k}", "options": ["a", "b", "c", "d"], "answer": k} for k in range(3)]}})
    r = _ok(api.start_reading())
    assert isinstance(api.reading_answers(r["probe_id"], {}), JSONResponse)      # read first
    api.probe_lookup(r["probe_id"], {"kind": "reading", "item": "本"})
    d = _ok(api.reading_done(r["probe_id"]))
    assert "answer" not in d["questions"][0] and "本" not in d["kanji"]           # no answers; looked-up word left out
    res = _ok(api.reading_answers(r["probe_id"], {"chosen": [0, 1, 0], "readings": ["きのう", "x", "y"]}))
    assert res["result"]["comprehension"] == 0.67 and res["result"]["lookups"] == 1
    assert isinstance(api.start_reading(), JSONResponse)                          # the stock is used up
    assert api.probe_overview()["results"][0]["kind"] == "reading"


def test_writing_check_is_scored_and_corrected_afterwards(flow):
    script, seen = flow
    r = _ok(api.start_writing())
    assert r["prompt"] == probes.prompts()[0] and r["seconds"] == 300
    script["check"] += [{"errors": [{"wrong": "を", "right": "と", "category": "particle", "explanation": "e"}],
                         "corrected": "友達と本を読みました。"}]
    res = _ok(api.finish_writing(r["probe_id"], {"text": "友達を本を読みました。"}))
    assert res["result"]["errors"] == 1 and res["answers"][0]["right"] == "と"
    assert "at most 10" in seen[-1][1]                                            # more marks than in a reply
    assert isinstance(api.finish_writing(r["probe_id"], {"text": "x"}), JSONResponse)


def test_correction_verdicts_and_stats(flow):
    script, _ = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。")]
    api.partner_turn(sid)
    script["check"] += [MARKED]
    w = api.write(sid, {"text": "友達を映画を見ました。"})
    ans = api.reveal(w["id"])["first"][0]
    _ok(api.verdict(w["id"], {"attempt": ans["attempt"], "index": ans["index"], "right": False}))
    st = api.stats()
    assert st["corrections_judged"] == 1 and st["corrections_right"] == 0 and st["marked_rate"] == 1.0
    assert isinstance(api.verdict(w["id"], {"attempt": 5, "index": 0, "right": True}), JSONResponse)


def test_saved_words_export_as_an_anki_import_file(flow):
    assert _ok(api.save({"word": "試合", "reading": "しあい", "meaning": "match", "sentence": "誰の試合"}))["saved"]
    assert not api.save({"word": "試合"})["saved"]                                 # already waiting
    out = api.export_saved()
    body = out.body.decode()
    assert body.startswith("#separator:tab") and "試合\tしあい\tmatch\t誰の試合" in body
    assert api.saved()["words"] == [] and api.save({"word": "試合"})["saved"]       # exported: can save again

def test_a_scene_whose_steps_cant_be_said_is_redesigned():
    bad = {**SCENE, "steps": [{"do": "Ask the season", "partner": "季節はいつですか。", "learner": "夏です。"},
                              {"do": "Say the film", "partner": "映画を見ましたか。", "learner": "はい。"}]}
    draft, calls = _drafter(bad, SCENE)
    scene, _ = partner.design_scene(draft, P, CONCEPTS, [W("映画"), W("友達")])
    assert scene["steps"] == STEPS and len(calls) == 2
    why = calls[1][-1]["content"]
    assert "季節" in why and "step 2 partner" in why                 # unknown word; gives the target 映画 away
    assert partner.step_problems([STEPS[0]], P, CONCEPTS, set()) == ["the plan needs 2 to 4 steps"]


def test_the_plan_reaches_the_partner_and_a_dead_end_turn_takes_the_next_step():
    assert "PLAN, in order" in partner.scene_prompt(SCENE, []) and "本も読みましたか。" in partner.scene_prompt(SCENE, [])
    draft, _ = _drafter({"japanese": "そうですか。季節はいつですか。", "reading": "", "english": ""})
    conv = [{"role": "user", "content": partner.OPENER}, {"role": "assistant", "content": "昨日、何をしましたか。"},
            {"role": "user", "content": "映画を見ました。"}]
    t = partner.turn(draft, P, CONCEPTS, conv, scene=SCENE)
    assert t["salvaged"] and t["japanese"] == "そうですか。本も読みましたか。"     # step 1 was said: step 2 next


def test_a_kana_word_the_tokenizer_splits_is_one_word():
    snap = {**P.snapshot, "words": P.snapshot["words"] + [
        {"lemma": "reading:れいんこーと", "reading": "れいんこーと", "text": "レインコート", "meaning": "raincoat",
         "tier": "familiar", "source": "t", "lesson": None, "cards": [{"id": 50}]}]}
    p = Profile(snap)
    assert tracking.words_in("レインコートはどうですか。", p) == ["reading:れいんこーと"]
    assert partner._target_violations("レインコートはどうですか。", p, {"reading:れいんこーと"})


def test_aru_and_iru_are_licensed_by_the_existence_point_not_as_words():
    from server.learner import validator
    words = P.snapshot["words"] + [{"lemma": "駅", "reading": "えき", "meaning": "station", "tier": "familiar",
                                     "source": "t", "lesson": None, "cards": [{"id": 60}]}]
    with_point = Profile({**P.snapshot, "words": words, "grammar": sorted(P.grammar | {"existence.arimasu_imasu",
                                                                                         "particle.ga.subject"})})
    without = Profile({**P.snapshot, "words": words})
    assert validator.validate("駅に犬がいます。", with_point, CONCEPTS).ok
    assert validator.validate("はい、あります。", with_point, CONCEPTS).ok
    v = validator.validate("はい、あります。", without, CONCEPTS).violations
    assert v and all(x.kind == "grammar" for x in v)             # unknown grammar, not an unknown word


def test_a_fallback_step_line_drops_flagged_and_repeated_sentences():
    scene = {**SCENE, "steps": [{"do": "a", "partner": "こんにちは。映画は誰の友達ですか。", "learner": "x"},
                                {"do": "b", "partner": "本も読みましたか。", "learner": "x"}]}
    draft, _ = _drafter({"japanese": "こんにちは。映画は誰の友達ですか。", "reading": "", "english": ""})
    editor, _ = _drafter({"bad": [{"sentence": "映画は誰の友達ですか。", "why": "nonsense"}]})
    t = partner.turn(draft, P, CONCEPTS, [{"role": "user", "content": partner.OPENER}], scene=scene, editor=editor)
    assert t["salvaged"] and t["japanese"] == "こんにちは。"        # never 「こんにちは。こんにちは。映画は…」


def test_a_plan_the_native_editor_rejects_is_redesigned():
    odd = {**SCENE, "steps": [{**STEPS[0], "partner": "昨日、何を見ましたか。"}, STEPS[1]]}
    draft, calls = _drafter(odd, SCENE)
    editor, ecalls = _drafter({"bad": [{"sentence": "昨日、何を見ましたか。", "why": "doesn't fit the scene"}]},
                              {"bad": []})
    scene, _ = partner.design_scene(draft, P, CONCEPTS, [W("映画"), W("友達")], editor=editor)
    assert scene["steps"] == STEPS and len(calls) == 2 and "doesn't fit the scene" in calls[1][-1]["content"]
    assert "planned conversation" in ecalls[0][0]["content"]


def test_a_failed_check_is_tried_once_more(flow, monkeypatch):
    script, _ = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。")]
    api.partner_turn(sid)
    calls = []
    def flaky(draft, text, partner_line="", scene=None, max_errors=3):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("overloaded")
        return {"errors": [], "corrected": text}
    monkeypatch.setattr(writing, "check", flaky)
    r = _ok(api.write(sid, {"text": "映画を見ました。"}))
    assert len(calls) == 2 and not r.get("unchecked")


def test_the_partner_closes_the_scene_and_a_long_scene_is_capped(flow, monkeypatch):
    script, seen = flow
    script["scene"] += [SCENE]
    sid = api.start()["session_id"]
    script["reply"] += [REPLY("昨日、何をしましたか。")]
    assert api.partner_turn(sid)["scene_over"] is False
    script["check"] += [CLEAN]
    api.write(sid, {"text": "映画を見ました。"})
    script["reply"] += [{**REPLY("そうですか。さようなら。"), "scene_over": True}]
    assert api.partner_turn(sid)["scene_over"] is True                     # the partner said goodbye
    real = fluency_config.load
    monkeypatch.setattr(api.config, "load", lambda: {**real(), "roleplay_max_replies": 2})
    script["check"] += [CLEAN]
    api.write(sid, {"text": "本を読みました。"})
    script["reply"] += [REPLY("そうですか。")]
    assert api.partner_turn(sid)["scene_over"] is True                     # two replies: time is up
    replies = [extra for name, _, extra in seen if name == "reply"]
    assert "TIME IS UP" in replies[-1] and "TIME IS UP" not in replies[0]  # the last one was told to wrap up
