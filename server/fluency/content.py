"""Content made and checked ahead of time: warm-up sentences and retell passages.

Every line passes the validation gate before it is stored: validator.validate
(each content word an eligible word, a cast name or a number; each grammar
pattern an eligible grammar point; plain forms count as grammar, so register
is checked too). A failing draft goes back with its specific problems for a
minimal rewrite (`max_repair_attempts`), then is regenerated from scratch
(`max_regenerations`), then dropped. Every generation is logged. Stored content
is checked again when it's used, since the known set can change.

Warm-up sentences come first from the learner's deck (the example sentence on
a word's own Anki card, when every word in it is known), then from Claude.
"""
import json
import re
from dataclasses import dataclass, field

from ..jp import kata_to_hira
from ..learner import anki, generate, grammar, morph, validator
from ..learner.profile import Profile

# ------------------------------------------------------------------ items

_PHRASE_ENDINGS = ("です", "ます", "ません", "ました", "ませんでした", "でした")


def _practicable(rec: dict) -> bool:
    """A word that can be practised: not a phrase or a polite verb form from the
    textbook (すみすです, かいます — the dictionary form かう is its own entry),
    not a fragment the deck marks as such ("the year...", "[I am] Smith."), and
    not an affix."""
    meaning = rec.get("meaning", "")
    if meaning.lower().startswith(("suffix", "prefix")):     # 屋 "suffix for shop": not said alone
        return False
    if rec.get("lemma", "").startswith("reading:"):
        if rec["reading"].endswith(_PHRASE_ENDINGS) or rec["reading"].startswith(("-", "ー", "～")):
            return False
        if "..." in meaning or "…" in meaning or meaning.startswith("["):
            return False
    return True


def items(profile: Profile, concepts: dict) -> list:
    """Every practicable eligible item: [{kind, item, label, meaning}], words first."""
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    out = [{"kind": "word", "item": w, "label": records[w].get("text") or w.removeprefix("reading:"),
            "meaning": records[w].get("meaning", "")}
           for w in profile.word_list() if w in records and _practicable(records[w])]
    out += [{"kind": "grammar", "item": g, "label": concepts[g]["name"], "meaning": concepts[g]["gloss"]}
            for g in sorted(profile.grammar)
            if g in concepts and concepts[g].get("enforced_by") != "vocabulary" and g != "copula.desu"]
    return out


def _kana_present(kana: str, toks: list) -> bool:
    """`kana` appears in the tokens' readings, starting and ending on token
    boundaries (はちがつ in 八月 or はちがつ, but not いま inside います)."""
    text, starts, ends, pos = "", set(), set(), 0
    for t in toks:
        k = kata_to_hira(t.kana)
        if k:
            starts.add(pos)
            pos += len(k)
            ends.add(pos)
            text += k
    at = text.find(kana)
    while at >= 0:
        if at in starts and at + len(kana) in ends:
            return True
        at = text.find(kana, at + 1)
    return False


def mentions(toks: list, item: dict, profile: Profile) -> bool:
    """Do these tokens use the item? Grammar by detection; a word by its tracked
    id (not where it's part of a grammar pattern), or, for a kana-only entry,
    by its reading on token boundaries."""
    hits = grammar.detect(toks)
    if item["kind"] == "grammar":
        return any(item["item"] in h.options for h in hits)
    function = {k for h in hits for k in h.function}   # お願いします is a pattern, not the word 願う
    if item["item"] in {w for i, j, w in profile.word_spans(toks) if not set(range(i, j)) <= function}:
        return True
    kana = item["item"].removeprefix("reading:") if item["item"].startswith("reading:") else None
    return bool(kana) and _kana_present(kana, toks)


# ------------------------------------------------------------------ checking

@dataclass
class Check:
    violations: list = field(default_factory=list)   # "line N 「…」: problem"
    missing: list = field(default_factory=list)      # pool items unused, when more were needed
    used: list = field(default_factory=list)         # pool items the lines use
    short: int = 0                                    # how many more pool items are needed

    @property
    def valid(self) -> bool:
        return not self.violations


def check_lines(lines: list, profile: Profile, concepts: dict, pool: list = (), need: int = 0,
                names: set = frozenset()) -> Check:
    """lines: Japanese strings. pool / need: the lines must use `need` items of
    the pool (all of it, if it has fewer)."""
    out = Check()
    toks = []
    for n, text in enumerate(lines, 1):
        r = validator.validate(text, profile, concepts, names=set(names))
        out.violations += [f"line {n} 「{text}」: {v}" for v in r.violations]
        toks.append(morph.tokenize(text))
    if not lines:
        out.violations.append("no lines")
    out.used = [t for t in pool if any(mentions(tk, t, profile) for tk in toks)]
    out.short = max(0, min(need, len(pool)) - len(out.used))
    if out.short:
        out.missing = [t for t in pool if t not in out.used]
    return out


# ------------------------------------------------------------------ prompts

def system_prompt(profile: Profile, concepts: dict) -> str:
    """Learner-specific and task-independent, so it caches across calls."""
    lines = [
        "You write short Japanese for a learner's speaking-fluency practice. The learner must "
        "understand and say every word without hesitation, so you may use ONLY the vocabulary and "
        "grammar listed below. Every line is checked automatically; anything else is rejected.",
        "",
        "Rules:",
        "- Polite です／ます style.",
        "- Standard Japanese spelling with kanji where normal; no romaji, no furigana.",
        "- Write numbers with Arabic digits: 3時, 2,000円.",
        "- Use only words from the vocabulary list, the always-allowed words and numbers. No names "
        "of people or places unless they are in the vocabulary.",
        "- Conjugate only with the grammar listed. Say something simpler rather than reach beyond it.",
        "- Natural and believable: what a real person would say. Coherence comes first: leave out a "
        "practice item rather than force it in.",
        "- \"reading\": the same Japanese entirely in hiragana (katakana words stay katakana, digits "
        "stay digits). \"english\": a natural translation.",
        "",
    ]
    return "\n".join(lines) + "\n" + knowledge(profile, concepts)


def knowledge(profile: Profile, concepts: dict) -> str:
    """The learner's grammar and vocabulary, for any prompt that writes Japanese for them."""
    lines = ["GRAMMAR (nothing else — no て-form, plain forms, ～たい … unless listed):"]
    for cid in sorted(profile.grammar):
        c = concepts.get(cid)
        if c:
            lines.append(f"- {c['name']}: {c['gloss']} e.g. {c['example']}")
    lines += ["", "ALWAYS-ALLOWED WORDS: " + "、".join(generate._load_closed()), "",
              "COUNTERS AND SUFFIXES, only right after a number or a name (3日, 2本, 田中さん); on "
              "their own they are other words (日 day, 本 book, 人 person) and need the vocabulary: "
              + "、".join(generate._load_suffixes()), "",
              "VOCABULARY (dictionary form, reading in parentheses, meaning; use each word only in "
              "that meaning, never for a word that merely sounds the same; kana-only entries may be "
              "written in kanji if that's the normal spelling):",
              "; ".join(profile.vocab_for_prompt(meanings=True))]
    return "\n".join(lines)


def _item_line(t: dict) -> str:
    return f"- {t['item']}: {t['label']}" + (f" ({t['meaning']})" if t.get("meaning") else "")


PASSAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "lines": {"type": "array", "items": {
            "type": "object",
            "properties": {"japanese": {"type": "string"}, "reading": {"type": "string"},
                           "english": {"type": "string"}, "cue": {"type": "string"}},
            "required": ["japanese", "reading", "english", "cue"], "additionalProperties": False}},
    },
    "required": ["title", "lines"],
    "additionalProperties": False,
}


def passage_request(pool: list, need: int, avoid_titles: list = ()) -> str:
    avoid = ("\nDon't repeat these recent topics: " + "; ".join(t for t in avoid_titles if t)) if avoid_titles else ""
    return (
        "Write a short spoken monologue for the learner to retell: one person telling a friend about "
        "one everyday thing they did or that happened to them. 4 to 6 short sentences that follow "
        "one another as a little story (what, when, with whom, how it went). No dialogue." + avoid + "\n\n"
        f"Choose {min(need, len(pool))} of these items, the ones that fit together in one story, and use "
        "each naturally:\n" + "\n".join(_item_line(t) for t in pool) + "\n\n"
        "Return JSON: title (English, a few words), lines [{japanese, reading, english, cue}], one sentence "
        "per line. cue: an outline note for the line in 2 to 5 English words, what it's about, not a "
        "translation (\"his house: nearby\", \"went there yesterday\", \"7 tangerines\"). The learner sees "
        "only the cues while retelling.")


SENTENCES_SCHEMA = {
    "type": "object",
    "properties": {"sentences": {"type": "array", "items": {
        "type": "object",
        "properties": {"item": {"type": "string"}, "japanese": {"type": "string"},
                       "reading": {"type": "string"}, "english": {"type": "string"}},
        "required": ["item", "japanese", "reading", "english"], "additionalProperties": False}}},
    "required": ["sentences"],
    "additionalProperties": False,
}


def sentences_request(pool: list, per_item: int) -> str:
    return (
        f"For each item below, write {per_item} different short, everyday sentences (one clause, "
        "3 to 8 words) that use it. The learner will see the English and say the Japanese aloud, so "
        "the English must point to one natural Japanese sentence.\n" + "\n".join(_item_line(t) for t in pool)
        + "\n\nReturn JSON: sentences [{item (the id before the colon), japanese, reading, english}].")


JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"bad": {"type": "array", "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, "why": {"type": "string"}},
        "required": ["index", "why"], "additionalProperties": False}}},
    "required": ["bad"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = (
    "You are a native Japanese editor checking practice material for a beginner. It is deliberately "
    "simple; simple is fine. Flag an item only if a native speaker would object: the Japanese is "
    "ungrammatical, unnatural (nobody would say it, or not in that situation), uses a word in the wrong "
    "sense (返る for 帰る), the lines don't make sense together, or the English doesn't match the "
    "Japanese. Return JSON: bad [{index, why}] with a short reason; [] if all are fine.")


def judge_request(rows: list) -> str:
    """rows: [(japanese, english)]."""
    return "Check these:\n" + "\n".join(f"{k}. {j}  —  {e}" for k, (j, e) in enumerate(rows))


def judged(judge, rows: list) -> dict:
    """{index: why} for the rows a native editor flags. judge(messages) -> dict
    (the LLM, mockable); None skips the check."""
    if judge is None or not rows:
        return {}
    out = judge([{"role": "user", "content": judge_request(rows)}])
    return {b["index"]: b.get("why", "") for b in out.get("bad") or [] if 0 <= b.get("index", -1) < len(rows)}


def _sensible_english(text: str) -> bool:
    return len(re.findall(r"[A-Za-z]+", text or "")) >= 2


def repair_request(check: Check) -> str:
    lines = ["That was rejected."]
    if check.violations:
        lines.append("These lines use language the learner doesn't know:")
        lines += [f"- {v}" for v in check.violations]
    if check.short:
        lines.append(f"It needs {check.short} more of the practice items, chosen from: "
                     + "、".join(t["label"] for t in check.missing) + ". Pick ones that fit naturally.")
    lines.append("Rewrite minimally: change only what's needed, keep everything else. Same JSON.")
    return "\n".join(lines)


# ------------------------------------------------------------------ generation

def claude_json(client, model: str, system: str, schema: dict, effort: str = "low", extra_system: str = ""):
    """draft(messages) -> dict, using Claude with the cached system prompt.
    extra_system: a second, uncached system block after it (a roleplay's scene)."""
    blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    if extra_system:
        blocks.append({"type": "text", "text": extra_system})

    def draft(messages: list) -> dict:
        resp = generate.create_message(
            client, model, max_tokens=4000,
            system=blocks,
            messages=messages,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        text = next((b.text for b in resp.content if b.type == "text"), "{}")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {}
    return draft


def _log(log, kind, drafts, regen, failures, status):
    if log:
        first_pass = not failures or not (failures[0]["regen"] == 0 and failures[0]["draft"] == 0
                                          and failures[0]["violations"])
        log({"kind": kind, "drafts": drafts, "regenerations": regen, "first_pass": first_pass,
             "status": status, "failures": failures})


CUE_MAX_WORDS = 6        # an outline note, not a translation


def cue_ok(cue: str) -> bool:
    return 0 < len((cue or "").split()) <= CUE_MAX_WORDS


def has_cues(passage: dict) -> bool:
    """Every line has its outline cue (stories made before cues existed don't)."""
    return all(cue_ok(l.get("cue", "")) for l in passage["lines"])


def generate_passage(draft, profile: Profile, pool: list, cfg: dict, concepts: dict,
                     avoid_titles: list = (), log=None, judge=None) -> dict | None:
    """draft(messages) -> {title, lines} (the LLM, mockable). A draft that passes
    the validator then goes to the native-editor check (judge; None skips it):
    flagged lines go back for repair like violations. Returns {title, lines,
    items: [ids used], status: ok | partial} or None if every attempt failed.
    Exceptions from draft or judge propagate."""
    need = cfg["passage_items"]
    request = passage_request(pool, need, avoid_titles)
    failures, drafts = [], 0
    for regen in range(cfg["max_regenerations"] + 1):
        messages = [{"role": "user", "content": request}]
        for attempt in range(cfg["max_repair_attempts"] + 1):
            out = draft(messages)
            drafts += 1
            lines = [l.get("japanese", "") for l in out.get("lines") or []]
            check = check_lines(lines, profile, concepts, pool, need)
            check.violations += [f"line {k + 1} 「{lines[k]}」: needs a cue of 2 to 5 English words"
                                 for k, l in enumerate(out.get("lines") or []) if not cue_ok(l.get("cue", ""))]
            if check.valid:
                bad = judged(judge, [(l.get("japanese", ""), l.get("english", "")) for l in out["lines"]])
                check.violations += [f"line {k + 1} 「{lines[k]}」: {why}" for k, why in sorted(bad.items())]
            last = attempt == cfg["max_repair_attempts"]
            if check.valid and (not check.short or last):
                status = "partial" if check.short else "ok"
                _log(log, "passage", drafts, regen, failures, status)
                return {"title": out.get("title", ""), "lines": out["lines"],
                        "items": [t["item"] for t in check.used], "status": status}
            failures.append({"regen": regen, "draft": attempt, "violations": check.violations,
                             "short": check.short})
            messages += [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                         {"role": "user", "content": repair_request(check)}]
    _log(log, "passage", drafts, cfg["max_regenerations"], failures, "failed")
    return None


# ------------------------------------------------------------------ guided role-plays

SCENARIO_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "setting": {"type": "string"}, "partner": {"type": "string"},
        "you": {"type": "string"}, "goal": {"type": "string"},
        "turns": {"type": "array", "items": {
            "type": "object",
            "properties": {"partner": {"type": "string"}, "reading": {"type": "string"},
                           "english": {"type": "string"}, "cue": {"type": "string"},
                           "answer": {"type": "string"}, "answer_english": {"type": "string"}},
            "required": ["partner", "reading", "english", "cue", "answer", "answer_english"],
            "additionalProperties": False}},
    },
    "required": ["title", "setting", "partner", "you", "goal", "turns"],
    "additionalProperties": False,
}

ROLEPLAY_TURNS = (4, 6)


def scenario_request(pool: list, need: int, avoid_titles: list = ()) -> str:
    avoid = ("\nDon't repeat these recent situations: " + "; ".join(t for t in avoid_titles if t)) if avoid_titles else ""
    return (
        "Write a short guided role-play for speaking practice: an everyday situation with a clear goal and a "
        "fixed outcome (ordering, buying, asking the way, making plans…). The partner speaks first and leads; "
        f"the learner answers each partner line with one short sentence. {ROLEPLAY_TURNS[0]} to "
        f"{ROLEPLAY_TURNS[1]} turns. The outcome is fixed by the goal, so the partner's lines make sense "
        "whatever exact words the learner uses." + avoid + "\n\n"
        f"Build the learner's answers around {min(need, len(pool))} of these items, the ones that fit one "
        "situation, used naturally:\n" + "\n".join(_item_line(t) for t in pool) + "\n\n"
        "Return JSON: title, setting, partner, you (English: the place, the partner's role, the learner's role); "
        "goal (English, one sentence: what the learner must get done, with the specifics, e.g. 'Order two "
        "coffees and a cake, and ask the total'); turns [{partner (the partner's Japanese line), reading, english, "
        "cue (2 to 5 English words: what the learner says next, not a translation: 'two coffees, one cake'), "
        "answer (a natural model answer in Japanese), answer_english}]. Polite です／ます style, no names.")


def generate_scenario(draft, profile: Profile, pool: list, cfg: dict, concepts: dict,
                      avoid_titles: list = (), log=None, judge=None) -> dict | None:
    """A guided role-play, scripted and checked ahead of time like a story:
    every partner line and model answer passes the validator, the answers use
    the pool's items, every turn has a cue, and the whole exchange passes the
    native-editor check (judge) read as a conversation. Returns
    {title, lines: turns, items, meta: goal card, status} or None."""
    need = cfg["passage_items"]
    request = scenario_request(pool, need, avoid_titles)
    failures, drafts = [], 0
    for regen in range(cfg["max_regenerations"] + 1):
        messages = [{"role": "user", "content": request}]
        for attempt in range(cfg["max_repair_attempts"] + 1):
            out = draft(messages)
            drafts += 1
            turns = out.get("turns") or []
            partner = [t.get("partner", "") for t in turns]
            answers = [t.get("answer", "") for t in turns]
            check = check_lines(answers, profile, concepts, pool, need)
            check.violations = [v.replace("line ", "answer ", 1) for v in check.violations]
            check.violations += [v.replace("line ", "partner line ", 1)
                                 for v in check_lines(partner, profile, concepts).violations]
            check.violations += [f"turn {k + 1}: needs a cue of 2 to 5 English words"
                                 for k, t in enumerate(turns) if not cue_ok(t.get("cue", ""))]
            if not ROLEPLAY_TURNS[0] <= len(turns) <= ROLEPLAY_TURNS[1]:
                check.violations.append(f"needs {ROLEPLAY_TURNS[0]} to {ROLEPLAY_TURNS[1]} turns, not {len(turns)}")
            if not out.get("goal", "").strip():
                check.violations.append("needs a goal")
            if check.valid:                      # read as one conversation: partner, answer, partner…
                rows = [r for t in turns for r in ((t["partner"], t.get("english", "")),
                                                   (t["answer"], t.get("answer_english", "")))]
                bad = judged(judge, rows)
                check.violations += [f"{'partner line' if k % 2 == 0 else 'answer'} {k // 2 + 1} "
                                     f"「{rows[k][0]}」: {why}" for k, why in sorted(bad.items())]
            last = attempt == cfg["max_repair_attempts"]
            if check.valid and (not check.short or last):
                status = "partial" if check.short else "ok"
                _log(log, "scenario", drafts, regen, failures, status)
                return {"title": out.get("title", ""), "lines": turns, "items": [t["item"] for t in check.used],
                        "meta": {k: out.get(k, "") for k in ("setting", "partner", "you", "goal")}, "status": status}
            failures.append({"regen": regen, "draft": attempt, "violations": check.violations,
                             "short": check.short})
            messages += [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                         {"role": "user", "content": repair_request(check)}]
    _log(log, "scenario", drafts, cfg["max_regenerations"], failures, "failed")
    return None


def generate_sentences(draft, profile: Profile, pool: list, cfg: dict, concepts: dict, log=None,
                       judge=None) -> list:
    """Warm-up sentences for the pool's items: [{item_id, japanese, reading,
    english, source}], each validated, using its item, and passed by the
    native-editor check (judge; None skips it). Items whose sentences keep
    failing go back for rewrites (`max_repair_attempts`); what never passes is
    left out."""
    by_id = {t["item"]: t for t in pool}
    per_item = cfg["sentences_per_item"]
    got: dict = {}
    messages = [{"role": "user", "content": sentences_request(pool, per_item)}]
    failures, drafts = [], 0
    for attempt in range(cfg["max_repair_attempts"] + 1):
        out = draft(messages)
        drafts += 1
        problems, passed = [], []
        for s in out.get("sentences") or []:
            t = by_id.get(s.get("item"))
            text = s.get("japanese", "")
            if not t or not text.strip():
                continue
            r = validator.validate(text, profile, concepts)
            if r.violations:
                problems += [f"{t['item']} 「{text}」: {v}" for v in r.violations]
            elif not mentions(morph.tokenize(text), t, profile):
                problems.append(f"{t['item']} 「{text}」: doesn't use {t['label']}")
            elif not _sensible_english(s.get("english", "")):
                problems.append(f"{t['item']} 「{text}」: the English cue is missing")
            elif text not in {x["japanese"] for x in got.get(t["item"], [])}:
                passed.append((t, s))
        bad = judged(judge, [(s["japanese"], s["english"]) for _, s in passed])
        for k, (t, s) in enumerate(passed):
            if k in bad:
                problems.append(f"{t['item']} 「{s['japanese']}」: {bad[k]}")
            else:
                got.setdefault(t["item"], []).append(
                    {"item_id": t["item"], "japanese": s["japanese"], "reading": s.get("reading", ""),
                     "english": s["english"], "source": "generated"})
        short = [t for t in pool if len(got.get(t["item"], [])) < per_item]
        if not short:
            break
        failures.append({"regen": 0, "draft": attempt, "violations": problems,
                         "short": len(short)})
        messages += [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                     {"role": "user", "content":
                         "Some were rejected:\n" + "\n".join(f"- {p}" for p in problems)
                         + "\nWrite new sentences only for these items, " + str(per_item)
                         + " each, keeping to the vocabulary and grammar:\n"
                         + "\n".join(_item_line(t) for t in short) + "\nSame JSON."}]
    rows = [s for t in pool for s in got.get(t["item"], [])[:per_item]]
    status = "ok" if len(rows) == per_item * len(pool) else ("partial" if rows else "failed")
    _log(log, "sentences", drafts, 0, failures, status)
    return rows


def deck_sentences(profile: Profile, concepts: dict, fields_by_card: dict, sentence_field: str,
                   english_field: str) -> list:
    """The example sentence on each eligible word's own Anki card, kept when it
    passes the validator and uses the word. fields_by_card: {card id: fields}."""
    rows = []
    pool = {t["item"]: t for t in items(profile, concepts) if t["kind"] == "word"}
    for w in profile.snapshot["words"]:
        t = pool.get(w["lemma"])
        if not t:
            continue
        for card in w.get("cards") or []:
            fields = fields_by_card.get(card["id"]) or {}
            text = anki.clean_field((fields.get(sentence_field) or {}).get("value", ""))
            english = anki.clean_field((fields.get(english_field) or {}).get("value", ""))
            if text and english and validator.validate(text, profile, concepts).ok \
                    and mentions(morph.tokenize(text), t, profile):
                rows.append({"item_id": t["item"], "japanese": text, "reading": "", "english": english,
                             "source": "deck"})
                break
    return rows
