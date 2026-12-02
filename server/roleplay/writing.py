"""The learner's side of a typed roleplay: their writing, protected.

Two rules from the typed-roleplay research (ROLEPLAY.md):

- **Mark first, answer after a retry.** A reply with errors comes back with
  each problem's place and kind only (particle, verb form, kanji…). The learner
  repairs it; only then is the answer shown. Prompting a repair beats showing
  the fix (Lyster & Saito 2010), and typed chat has no speech timing to
  protect, so it happens right away.
- **No help before an attempt, and never a whole reply.** A hint needs
  something the learner has written first, and is one known word with a short
  English pointer: AI help that writes for the learner cut retention even
  though most preferred it (Peng et al. 2023).
"""
import re

from ..learner import morph, validator
from ..learner.profile import Profile

CATEGORIES = {
    "particle": "particle",
    "verb form": "verb form",
    "word choice": "word choice",
    "kanji": "kanji: same sound, different word",
    "word order": "word order",
    "politeness": "politeness",
    "spelling": "spelling",
    "other": "other",
}

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "errors": {"type": "array", "items": {
            "type": "object",
            "properties": {"wrong": {"type": "string"}, "right": {"type": "string"},
                           "category": {"type": "string", "enum": list(CATEGORIES)},
                           "explanation": {"type": "string"}},
            "required": ["wrong", "right", "category", "explanation"], "additionalProperties": False}},
        "corrected": {"type": "string"},
    },
    "required": ["errors", "corrected"],
    "additionalProperties": False,
}

_CHECK_TEMPLATE = """You check a beginner's typed Japanese inside a language app. They are writing \
replies in a roleplay, in polite です／ます style. Find real errors only, not style.

Return JSON:
- errors: at most {max_errors}, most important first. Each:
  - wrong: the incorrect fragment, copied EXACTLY as the student typed it (same characters, so the app \
can find it in their text); as short as possible: the particle, the verb, the word.
  - right: the corrected fragment.
  - category: particle | verb form | word choice | kanji | word order | politeness | spelling | other.
    "kanji": a word typed with kanji that has the right sound but is a different word (会う for 合う, \
聞く for 効く, 早い for 速い, 熱い for 暑い): the kana would be fine, the kanji means something else.
    "spelling": a kana slip (long vowel, small っ, voicing).
  - explanation: ONE short English sentence on why. Japanese you quote in it in kana only.
- corrected: the whole message, corrected toward what the student meant, keeping their words where \
possible; the original if there are no errors.

Rules:
- Writing a word in kana instead of kanji (or the reverse) is NEVER an error.
- Read every kana word as a word: one that isn't a real word, or isn't the word they meant, is an \
error even when the sentence is odd or doesn't fit (ぎんこ for ぎんこう: "spelling").
- Work out what the student meant from the partner's line; correct toward that meaning, with the \
simplest fix. A reply that doesn't answer the partner, or changes the subject, is not an error: \
check it as written all the same.
- Check every kanji word against what the sentence itself means, whatever the conversation: \
友達に合いました is a "kanji" error (会い) even in a reply that doesn't fit.
- A word that isn't Japanese (a made-up word, English in katakana that Japanese doesn't use) is an \
error (word choice).
- If the message is English or not Japanese, return no errors."""


def check_system(max_errors: int = 3) -> str:
    """The checker's instructions, marking up to max_errors problems (3 in a
    roleplay reply, more in a writing check)."""
    return _CHECK_TEMPLATE.replace("{max_errors}", str(max_errors))


CHECK_SYSTEM = check_system(3)


def check_request(text: str, partner_line: str, scene: dict) -> str:
    who = f"{scene.get('ai_role', '')} ({scene.get('setting', '')})" if scene else "a friend"
    return (f"They are talking to: {who}\n"
            + (f"The partner just said: {partner_line}\n" if partner_line else "")
            + f"The student's message: {text}")


def check(draft, text: str, partner_line: str = "", scene: dict | None = None, max_errors: int = 3) -> dict:
    """draft(messages) -> dict (the LLM with check_system(max_errors) and CHECK_SCHEMA).
    Returns {errors: [{wrong, right, category, explanation}], corrected}."""
    out = draft([{"role": "user", "content": check_request(text, partner_line, scene or {})}])
    errors = [e for e in out.get("errors") or []
              if e.get("wrong") and e.get("right") != e.get("wrong")][:max_errors]
    for e in errors:
        if e.get("category") not in CATEGORIES:
            e["category"] = "other"
    return {"errors": errors, "corrected": out.get("corrected") or text}


def marks(text: str, errors: list) -> list:
    """Where each error is and what kind, without the answer: [{start, end,
    category, label}]. start/end None when the fragment can't be found (then
    only its kind is shown). Overlapping fragments take the next occurrence."""
    out, taken = [], set()
    for e in errors:
        wrong = e["wrong"].strip()
        start, at = None, text.find(wrong) if wrong else -1
        while at >= 0:
            if not taken & set(range(at, at + len(wrong))):
                start = at
                break
            at = text.find(wrong, at + 1)
        if start is not None:
            taken |= set(range(start, start + len(wrong)))
        out.append({"start": start, "end": None if start is None else start + len(wrong),
                    "category": e["category"], "label": CATEGORIES[e["category"]]})
    return out


def answers(errors: list, show=lambda s: s, attempt: int = 0) -> list:
    """The revealed answers: [{wrong, right, label, explanation, attempt,
    index}] (attempt/index: which correction, for the learner's verdict on
    it). show() puts Japanese into the learner's script (unknown kanji → kana)."""
    return [{"wrong": e["wrong"], "right": show(e["right"]), "label": CATEGORIES[e["category"]],
             "attempt": attempt, "index": k, "verdict": e.get("verdict"),
             "explanation": e.get("explanation", "")} for k, e in enumerate(errors)]


# ------------------------------------------------------------------ hints

HINT_SCHEMA = {
    "type": "object",
    "properties": {"word": {"type": "string"}, "pointer": {"type": "string"}},
    "required": ["word", "pointer"],
    "additionalProperties": False,
}

HINT_SYSTEM = """You help a beginner who is writing a reply in a Japanese roleplay and is stuck. \
Never write the reply for them, not even part of a sentence. Give ONE word they could use next, in \
dictionary form, from the vocabulary they know (listed below), and a pointer: at most 10 English words \
on what it's for ("to say when it happened", "the polite way to ask"), without giving any other Japanese.

Return JSON: word (one Japanese word, dictionary form), pointer (English).

"""

_JAPANESE = re.compile(r"[぀-ヿ㐀-鿿]")


def has_attempt(text: str) -> bool:
    """Something the learner wrote themselves, in Japanese."""
    return bool(text and _JAPANESE.search(text))


def hint_request(attempt: str, partner_line: str, scene: dict) -> str:
    return (f"Scene: {scene.get('title', '')}. The learner wants to: {scene.get('goal', '')}\n"
            + (f"The partner just said: {partner_line}\n" if partner_line else "")
            + f"What the learner has written so far: {attempt}\n"
            "One word that would help them go on (not one they've already used).")


def hint(draft, profile: Profile, concepts: dict, attempt: str, partner_line: str = "",
         scene: dict | None = None, tries: int = 2) -> dict | None:
    """One known word and a pointer, or None. draft(messages) -> dict (the LLM
    with HINT_SYSTEM + the learner's vocabulary and HINT_SCHEMA). A word that
    isn't a single known word (a phrase, an unknown word) is asked again."""
    messages = [{"role": "user", "content": hint_request(attempt, partner_line, scene or {})}]
    for _ in range(tries):
        out = draft(messages)
        word = (out.get("word") or "").strip().rstrip("。")
        toks = morph.tokenize(word)
        spans = profile.word_spans(toks)    # 土曜日 is one word in two tokens
        if word and len(spans) == 1 and spans[0][:2] == (0, len(toks)) \
                and validator.validate(word, profile, concepts).ok:
            return {"word": word, "pointer": (out.get("pointer") or "").strip()}
        messages += [{"role": "assistant", "content": f'{{"word": "{word}"}}'},
                     {"role": "user", "content": "That isn't one word from the learner's vocabulary. "
                      "One known word only, dictionary form. Same JSON."}]
    return None
