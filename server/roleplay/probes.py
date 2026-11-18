"""Reading stories, and the reading and writing checks (ROLEPLAY.md).

Stories: the speaking loop's stories (validated ahead of time in the wider
reading set) can be read here first. A story you've finished reading is the
next one you retell in the speaking session: read it, then tell it.

Checks, every `rw_probe_every_days`: progress in reading and writing is judged
on these alone, not on minutes or message counts.
- Reading: an unseen story from a stock kept apart (never shown anywhere
  else), at the same coverage as everything else (every word known). Timed
  from showing it to "done", then comprehension questions in English (checked
  against the answers written with the story) and a sample of its known kanji
  words, whose readings you type.
- Writing: an English prompt and `writing_probe_s` of unaided writing (no
  hints). The checker marks up to `writing_probe_max_errors` problems.
"""
import os
import random
import re
import time

import yaml

from ..jp import has_kanji, kata_to_hira
from ..learner import display, morph
from ..learner.grammar import CONTENT
from ..learner.profile import Profile
from . import tracking

DAY = 86400
_JA = re.compile(r"[぀-ヿ㐀-鿿々ー]")


def ja_chars(text: str) -> int:
    """Japanese characters (kana and kanji), punctuation and spaces left out."""
    return len(_JA.findall(text or ""))


# ------------------------------------------------------------------ comprehension questions

QUESTIONS_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object",
        "properties": {"question": {"type": "string"},
                       "options": {"type": "array", "items": {"type": "string"}},
                       "answer": {"type": "integer"}},
        "required": ["question", "options", "answer"], "additionalProperties": False}}},
    "required": ["questions"],
    "additionalProperties": False,
}

QUESTIONS_SYSTEM = """You write reading-comprehension questions for a beginner's Japanese reading \
check. Given a short Japanese story, write exactly 3 multiple-choice questions in ENGLISH about what \
the story says (who, what, where, when, how it went). Each has 4 short English options, exactly one \
correct, and must be answerable only by understanding the Japanese: not by general knowledge or \
by guessing from the other options. Spread the questions over the story. Return JSON: questions \
[{question, options (4), answer (index of the correct option, 0-3)}]."""


def questions_ok(qs: list) -> bool:
    return (len(qs) == 3 and all(len(q.get("options") or []) == 4 and 0 <= q.get("answer", -1) < 4
                                 and q.get("question") for q in qs))


def make_questions(draft, passage: dict, tries: int = 2) -> list | None:
    """draft(messages) -> dict (the LLM with QUESTIONS_SYSTEM and QUESTIONS_SCHEMA)."""
    text = "\n".join(l["japanese"] for l in passage["lines"])
    for _ in range(tries):
        qs = draft([{"role": "user", "content": f"The story:\n{text}"}]).get("questions") or []
        if questions_ok(qs):
            return qs
    return None


# ------------------------------------------------------------------ the kanji sample

def kanji_sample(lines: list, profile: Profile, n: int, rng: random.Random | None = None,
                 skip: set = frozenset()) -> list:
    """Up to n known kanji words from the story, once each, as whole words:
    [{word, reading, item}]. A conjugated verb or adjective is asked in its
    dictionary form (行き → 行く), a split compound whole (土曜 + 日 → 土曜日).
    Readings: the card's, else the story's own hiragana reading where it fixes
    UniDic's. skip: word ids the reader looked up during the check."""
    rng = rng or random.Random()
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    seen, out = set(), []
    for line in lines:
        rendered = display.render(line["japanese"], profile, line.get("reading") or None, all_kanji=True)
        tags = tracking.tag_tokens(line["japanese"], profile)
        words: dict = {}
        for seg, tag in zip(rendered.segments, tags):
            if tag.get("item"):
                w = words.setdefault(tag["w"], {"item": tag["item"], "surface": "", "reading": "", "pos": seg.pos})
                w["surface"] += seg.source
                w["reading"] += kata_to_hira(seg.reading)
        for w in words.values():
            item, rec = w["item"], records.get(w["item"]) or {}
            inflected = w["pos"] in ("動詞", "形容詞")
            word = item if inflected and has_kanji(item) else w["surface"]
            reading = kata_to_hira(rec.get("reading") or "") if inflected or rec.get("reading") else w["reading"]
            if item in seen or item in skip or not has_kanji(word) or not reading:
                continue
            seen.add(item)
            out.append({"word": word, "reading": reading, "item": item})
    return rng.sample(out, min(n, len(out)))


def reading_right(typed: str, answer: str) -> bool:
    norm = lambda s: kata_to_hira(re.sub(r"[\s・ー]", "", s or ""))
    return bool(typed) and norm(typed) == norm(answer)


# ------------------------------------------------------------------ results

def reading_result(data: dict, seconds: float, chosen: list, readings: list) -> dict:
    """data: the probe ({lines, questions, kanji}); chosen: the option picked
    per question; readings: what was typed per kanji word."""
    chars = sum(ja_chars(l["japanese"]) for l in data["lines"])
    qs, kanji = data["questions"], data["kanji"]
    right_q = sum(1 for q, c in zip(qs, chosen) if c == q["answer"])
    right_k = sum(1 for k, r in zip(kanji, readings) if reading_right(r, k["reading"]))
    return {"seconds": round(seconds, 1), "chars": chars,
            "chars_per_min": round(chars / (seconds / 60), 1) if seconds > 0 else None,
            "comprehension": round(right_q / len(qs), 2) if qs else None,
            "kanji_readings": round(right_k / len(kanji), 2) if kanji else None,
            "lookups": len(data.get("lookups") or [])}


def writing_result(text: str, seconds: float, check: dict | None, profile: Profile) -> dict:
    """check: {errors, corrected} from the checker, or None if it couldn't run."""
    chars = ja_chars(text)
    errors = None if check is None else len(check["errors"])
    return {"seconds": round(seconds, 1), "chars": chars,
            "chars_per_min": round(chars / (seconds / 60), 1) if seconds > 0 else None,
            "sentences": len([s for s in re.split(r"[。！？!?\n]+", text) if ja_chars(s)]),
            "errors": errors,
            "errors_per_100": round(100 * errors / chars, 1) if errors is not None and chars else None,
            "known_words": len(tracking.words_in(text, profile)),
            "kanji": sum(1 for c in text if has_kanji(c))}


# ------------------------------------------------------------------ when

def status(probes: list, cfg: dict, stock: int) -> dict:
    """Per kind: due (every rw_probe_every_days; now if never), last, count."""
    out = {"stock": stock}
    for kind in ("reading", "writing"):
        done = [p for p in probes if p["kind"] == kind and p["ended_at"]]
        last = done[-1]["started_at"] if done else None
        out[kind] = {"due": last is None or time.time() >= last + cfg["rw_probe_every_days"] * DAY,
                     "last": last, "count": len(done),
                     "due_at": last + cfg["rw_probe_every_days"] * DAY if last else None}
    return out


def prompts() -> list:
    with open(os.path.join(CONTENT, "writing_prompts.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)["prompts"]


def next_prompt(done: list) -> str:
    """The prompt used longest ago (or never)."""
    ps = prompts()
    used = [p["data"].get("prompt") for p in done]
    return min(ps, key=lambda p: (max((k for k, u in enumerate(used) if u == p), default=-1), ps.index(p)))


def read_first(passages: list) -> list:
    """Stories in retelling order: ones you've finished reading come first
    (the soonest-read first), then the rest in their order."""
    read = sorted((p for p in passages if (p.get("meta") or {}).get("read_at")), key=lambda p: p["meta"]["read_at"])
    return read + [p for p in passages if not (p.get("meta") or {}).get("read_at")]
