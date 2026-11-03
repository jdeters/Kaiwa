"""R6: the session's tasks around a scene, generated and validated like scenes (R2).

From one validated scene the LLM drafts:
- comprehension questions, each hinging on a target item: the item is in the
  question or in the right answer, and the scene uses it;
- one warm-up drill per grammar target: an English cue whose Japanese answer
  uses that grammar;
- the exchange opener: a scene character's question the learner can answer
  with what they know.

Every Japanese string goes through the R2 validator; a draft with problems goes
back for a minimal rewrite, at most `max_repair_attempts` times. Pieces that
still fail are dropped, never shown: missing questions are made mechanically
(fallback_questions), and grammar drills or the exchange are left out.

Exchange replies are drafted the same way, with a validated backchannel as the
last resort (BACKCHANNELS).
"""
import json

from ..jp import kata_to_hira
from ..learner import generate, morph, validator
from ..learner.profile import Profile
from .scene import _practicable, mentions

TASKS_SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {"type": "array", "items": {
            "type": "object",
            "properties": {"item": {"type": "string"}, "question": {"type": "string"},
                           "options": {"type": "array", "items": {"type": "string"}},
                           "answer": {"type": "integer"}},
            "required": ["item", "question", "options", "answer"], "additionalProperties": False}},
        "drills": {"type": "array", "items": {
            "type": "object",
            "properties": {"item": {"type": "string"}, "cue": {"type": "string"},
                           "answer": {"type": "string"}},
            "required": ["item", "cue", "answer"], "additionalProperties": False}},
        "exchange": {"type": "object",
                     "properties": {"speaker": {"type": "string"}, "question": {"type": "string"}},
                     "required": ["speaker", "question"], "additionalProperties": False},
    },
    "required": ["questions", "drills", "exchange"],
    "additionalProperties": False,
}

REPLY_SCHEMA = {
    "type": "object",
    "properties": {"reply": {"type": "string"}, "english": {"type": "string"}},
    "required": ["reply", "english"],
    "additionalProperties": False,
}

# the exchange's last resort when no drafted reply validates
BACKCHANNELS = ["そうですか。", "そうですね。", "はい、わかりました。"]


def _scene_text(scene: dict) -> str:
    return "\n".join(f"{l['speaker']}: {l['japanese']}" for l in scene.get("lines", []))


def tasks_request(scene: dict, targets: list, n_questions: int) -> str:
    items = "\n".join(f"- {t['item']} ({t['label']}{': ' + t['meaning'] if t.get('meaning') else ''})"
                      for t in targets)
    gram = [t for t in targets if t["kind"] == "grammar"]
    speakers = sorted({l["speaker"] for l in scene.get("lines", [])})
    return (
        f"The learner just listened to this scene:\n{_scene_text(scene)}\n\n"
        f"Its practice items (use these ids in \"item\"):\n{items}\n\n"
        f"1. questions: {n_questions} comprehension questions in Japanese about what happened, each "
        "hinging on a different practice item: the item is in the question or in the right answer, so "
        "answering needs it understood. Three short options each (Japanese); \"answer\" is the index "
        "(0–2) of the right one. Only one option may be true of the scene.\n"
        "2. drills: for each grammar item"
        + (f" ({', '.join(t['item'] for t in gram)})" if gram else " (none here: return [])")
        + ", a short English sentence (\"cue\") and its Japanese translation (\"answer\") using that "
        "grammar. The learner says the Japanese aloud; keep it to a few words.\n"
        f"3. exchange: one of the scene's characters ({' / '.join(speakers)}) turns to the learner "
        "and asks them a simple personal question related to the scene, one they can answer with the "
        "vocabulary and grammar above. \"speaker\": who asks; \"question\": the Japanese.\n"
        "All Japanese follows the same rules as the scene. Return JSON.")


def check_tasks(tasks: dict, scene: dict, profile: Profile, targets: list, names: set,
                concepts: dict, n_questions: int) -> tuple[dict, list]:
    """(the valid pieces, the problems with the rest)."""
    by_id = {t["item"]: t for t in targets}
    speakers = {l["speaker"] for l in scene.get("lines", [])}
    names = set(names) | speakers               # "Bさんは…": the scene's speakers, named or not
    scene_toks = [morph.tokenize(l["japanese"]) for l in scene.get("lines", [])]
    ok = {"questions": [], "drills": [], "exchange": None}
    problems = []

    def japanese_problems(label, text):
        r = validator.validate(text, profile, concepts, names=names)
        return [f"{label} 「{text}」: {v}" for v in r.violations]

    used = set()
    for n, q in enumerate(tasks.get("questions") or [], 1):
        label = f"question {n}"
        t = by_id.get(q.get("item"))
        opts = q.get("options") or []
        errs = []
        if not t:
            errs.append(f"{label}: \"{q.get('item')}\" is not one of the practice items")
        elif t["item"] in used:
            errs.append(f"{label}: another question already hinges on {t['item']}")
        elif not any(mentions(toks, t, profile) for toks in scene_toks):
            errs.append(f"{label}: the scene doesn't use {t['item']}")
        if len(opts) != 3 or len(set(opts)) != 3:
            errs.append(f"{label}: needs three different options")
        elif not 0 <= q.get("answer", -1) < 3:
            errs.append(f"{label}: \"answer\" must be 0, 1 or 2")
        elif t and not (mentions(morph.tokenize(q.get("question", "")), t, profile)
                        or mentions(morph.tokenize(opts[q["answer"]]), t, profile)):
            errs.append(f"{label}: neither the question nor the right answer uses {t['label']}")
        errs += japanese_problems(label, q.get("question", ""))
        for o in opts:
            errs += japanese_problems(f"{label} option", o)
        if errs:
            problems += errs
        elif len(ok["questions"]) < n_questions:
            ok["questions"].append({"item": t["item"], "kind": t["kind"], "question": q["question"],
                                    "options": opts, "answer": q["answer"]})
            used.add(t["item"])
    if len(ok["questions"]) < min(n_questions, len(targets)):
        problems.append(f"only {len(ok['questions'])} valid questions; {n_questions} are needed, "
                        "each on a different practice item")

    for d in tasks.get("drills") or []:
        t = by_id.get(d.get("item"))
        if not t or t["kind"] != "grammar":
            problems.append(f"drill: \"{d.get('item')}\" is not one of the grammar items")
            continue
        errs = japanese_problems(f"drill {t['item']}", d.get("answer", ""))
        if not mentions(morph.tokenize(d.get("answer", "")), t, profile):
            errs.append(f"drill {t['item']}: the answer doesn't use {t['label']}")
        if not d.get("cue", "").strip():
            errs.append(f"drill {t['item']}: no English cue")
        if errs:
            problems += errs
        elif t["item"] not in {x["item"] for x in ok["drills"]}:
            ok["drills"].append({"item": t["item"], "kind": "grammar", "cue": d["cue"], "answer": d["answer"],
                                 "label": t["label"]})

    ex = tasks.get("exchange") or {}
    errs = japanese_problems("exchange question", ex.get("question", ""))
    if ex.get("speaker") not in speakers:
        errs.append(f"exchange: \"{ex.get('speaker')}\" is not one of the scene's characters")
    if not ex.get("question", "").strip():
        errs.append("exchange: no question")
    if errs:
        problems += errs
    else:
        ok["exchange"] = {"speaker": ex["speaker"], "question": ex["question"]}
    return ok, problems


def generate_tasks(draft, scene: dict, profile: Profile, targets: list, cfg: dict, *,
                   names: set, concepts: dict, log=None) -> dict:
    """draft(messages) -> tasks dict (the LLM, mockable). Returns the valid
    pieces after at most max_repair_attempts rewrites. Exceptions from draft
    propagate: the caller degrades."""
    n = cfg["comprehension_questions"]
    messages = [{"role": "user", "content": tasks_request(scene, targets, n)}]
    failures = []
    for attempt in range(cfg["max_repair_attempts"] + 1):
        tasks = draft(messages)
        ok, problems = check_tasks(tasks, scene, profile, targets, names, concepts, n)
        if not problems or attempt == cfg["max_repair_attempts"]:
            break
        failures.append({"draft": attempt, "violations": problems})
        messages += [{"role": "assistant", "content": json.dumps(tasks, ensure_ascii=False)},
                     {"role": "user", "content": "Some of that was rejected:\n"
                      + "\n".join(f"- {p}" for p in problems)
                      + "\nRewrite minimally: fix only these, keep everything else. Same JSON."}]
    if log:
        log({"kind": "tasks", "drafts": attempt + 1, "regenerations": 0, "first_pass": not failures,
             "status": "ok" if not problems else "partial", "failures": failures + (
                 [{"draft": attempt, "violations": problems}] if problems else [])})
    return ok


def _display(rec: dict) -> str:
    """How a word is shown: its normal spelling (furigana come with the display tokens)."""
    if rec["lemma"].startswith("reading:"):
        return rec.get("text") or rec["reading"]
    return rec["lemma"]


def fallback_questions(scene: dict, profile: Profile, targets: list, n: int, have: list, rng) -> list:
    """Questions made without the LLM: "which of these came up?" with a word
    target the scene used and two eligible words it didn't. They still hinge
    on one item each."""
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    scene_toks = [morph.tokenize(l["japanese"]) for l in scene.get("lines", [])]
    in_scene = {w for toks in scene_toks for *_, w in profile.word_spans(toks)}
    taken = {q["item"] for q in have}
    pool = [w for w in profile.word_list() if w not in in_scene and w in records and _practicable(records[w])]
    out = []
    for t in targets:
        if len(have) + len(out) >= n or len(pool) < 2:
            break
        if t["kind"] != "word" or t["item"] in taken or t["item"] not in records \
                or not any(mentions(toks, t, profile) for toks in scene_toks):
            continue
        options = [_display(records[t["item"]])] + [_display(records[w]) for w in rng.sample(pool, 2)]
        order = list(range(len(options)))
        rng.shuffle(order)
        out.append({"item": t["item"], "kind": "word", "question": "Which of these came up in the conversation?",
                    "options": [options[i] for i in order], "answer": order.index(0), "fallback": True})
    return out


def word_drills(items: list, profile: Profile) -> list:
    """Warm-up prompts for words: the English meaning; the learner says the word."""
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    return [{"item": w, "kind": "word", "cue": records[w]["meaning"], "answer": _display(records[w]),
             "reading": records[w].get("reading", ""), "label": w.removeprefix("reading:")}
            for w in items if w in records and records[w].get("meaning")]


def _sound(kana: str) -> str:
    """Kana as heard, for comparing: hiragana, without ー and っ (speech
    recognition stretches and clips them: エッキー for えき) or punctuation."""
    return "".join(c for c in kata_to_hira(kana) if "ぁ" <= c <= "ゖ" and c != "っ")


def _edits(a: str, b: str) -> int:
    """Levenshtein distance."""
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def drill_correct(drill: dict, transcript: str, profile: Profile, cfg: dict, readings=()) -> bool:
    """Did the spoken answer say the drilled item? Grammar: the pattern is
    detected. A word: it's recognized as that word, or it sounds like it: the
    transcript's kana (its own, and the tokenizer's reading of any kanji)
    contains one of the word's readings or is within drill_match_max_edits of
    it; a reading shorter than drill_match_min_kana must match exactly. Recognition often has the right syllables in the wrong spelling
    (よっか, エッキー, ダーメン); a fluency drill is about saying the word."""
    toks = morph.tokenize(transcript)
    if mentions(toks, drill, profile):
        return True
    if drill["kind"] != "word":
        return False
    heard = {_sound(transcript), _sound("".join(t.kana for t in toks))} - {""}
    # word length counts every kana (かっぷ is 3), before ー and っ are dropped
    wanted = {(_sound(r), len(kata_to_hira(r))) for r in [drill.get("reading", ""), *readings] if _sound(r)}
    for w, length in wanted:
        for h in heard:
            if length < cfg["drill_match_min_kana"]:       # short readings: exactly (みな is not みなさん)
                if w == h:
                    return True
            elif w in h or _edits(w, h) <= cfg["drill_match_max_edits"]:
                return True
    return False


# ------------------------------------------------------------------ exchange replies

def reply_request(scene: dict, speaker: str, history: list, said: str, last: bool) -> str:
    turns = "\n".join(f"{who}: {text}" for who, text in history)
    end = ("This is the last turn: respond briefly and close the exchange naturally, without a new question."
           if last else "Respond briefly, then ask one simple follow-up question the learner can answer.")
    return (f"The scene:\n{_scene_text(scene)}\n\nAfterwards {speaker} talks with the learner:\n{turns}\n"
            f"Learner: {said or '(no answer)'}\n\nAs {speaker}, reply in one or two short sentences. {end} "
            "Same rules as the scene. If the learner's answer wasn't clear, react simply. "
            "Return JSON: reply (Japanese), english.")


def generate_reply(draft, scene: dict, speaker: str, history: list, said: str, last: bool,
                   profile: Profile, cfg: dict, *, names: set, concepts: dict, log=None) -> dict:
    """{"reply", "english", "status"}: a validated reply (ok), or a validated
    backchannel (fallback) if no draft passes or the LLM fails."""
    messages = [{"role": "user", "content": reply_request(scene, speaker, history, said, last)}]
    failures = []
    try:
        for attempt in range(cfg["max_repair_attempts"] + 1):
            out = draft(messages)
            r = validator.validate(out.get("reply", ""), profile, concepts, names=names)
            if out.get("reply", "").strip() and r.ok:
                _reply_log(log, attempt + 1, failures, "ok")
                return {"reply": out["reply"], "english": out.get("english", ""), "status": "ok"}
            problems = [str(v) for v in r.violations] or ["empty reply"]
            failures.append({"draft": attempt, "violations": problems})
            messages += [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                         {"role": "user", "content": "Rejected:\n" + "\n".join(f"- {p}" for p in problems)
                          + "\nRewrite minimally. Same JSON."}]
    except Exception as e:                      # the LLM is down: still answer
        failures.append({"draft": len(failures), "violations": [f"llm error: {e}"]})
    for text in BACKCHANNELS:
        if validator.validate(text, profile, concepts, names=names).ok:
            _reply_log(log, len(failures), failures, "fallback")
            return {"reply": text, "english": "", "status": "fallback"}
    _reply_log(log, len(failures), failures, "failed")
    return {"reply": "", "english": "", "status": "failed"}


def _reply_log(log, drafts, failures, status):
    if log:
        log({"kind": "exchange", "drafts": drafts, "regenerations": 0, "first_pass": not failures,
             "status": status, "failures": failures})


def claude_json(client, model: str, system: str, schema: dict, effort: str = "low"):
    """draft(messages) -> dict, using Claude with the cached scene system prompt."""
    def draft(messages: list) -> dict:
        resp = generate.create_message(
            client, model, max_tokens=3000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        text = next((b.text for b in resp.content if b.type == "text"), "{}")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {}
    return draft
