"""The partner's side of a typed roleplay: the scene, and each validated turn.

The scene is designed around a few known items the learner has a reason to
write (a goal that creates the need: Yanagisawa & Webb 2021). Every partner
line passes the same validation gate as the fluency content (each content word
known, each grammar pattern known) before the learner sees it; a failing draft
goes back with its problems, and if none passes, the sentences that do are kept.
Word targets the learner hasn't written yet are kept out of the partner's
lines, so they can't just be copied.
"""
import json
import random
import re

from ..fluency import content
from ..learner import morph, validator
from ..learner.profile import Profile

REPLY_SCHEMA = {
    "type": "object",
    "properties": {"japanese": {"type": "string"}, "reading": {"type": "string"},
                   "english": {"type": "string"}, "scene_over": {"type": "boolean"}},
    "required": ["japanese", "reading", "english", "scene_over"],
    "additionalProperties": False,
}

OPENER = "(The scene begins. Say your first line.)"

RULES = """You are a Japanese conversation partner for a beginner learner, in a typed chat. You play \
a role in a short everyday scene. The learner reads your lines and types replies, so this is reading \
and writing practice.

The learner can only understand the vocabulary and grammar listed below. Every reply you write is \
checked automatically; anything outside these lists is rejected and you will be asked to rewrite it.

How to reply:
- One to three short sentences.
- Be a person, not an interviewer, but share only what someone in your role would, the way it works \
in Japan:
  - A friend or language-exchange partner shares freely (work, family, likes, plans; make it up and \
keep it consistent). About half your turns end on a simple question, the rest on something about you \
the learner can respond to.
  - A coworker, neighbor, or someone just met: polite small talk, modest about yourself.
  - Staff at work (shop clerk, receptionist, station staff): professional and focused on helping; \
don't talk about your own life. いらっしゃいませ is only staff greeting customers.
- At most one question per turn. Follow up on what the learner just said.
- When the learner asks you something, answer properly, with a little detail.
- Polite です／ます style.
- Standard Japanese spelling with kanji where normal; the app adds furigana. No romaji, no English.
- Greetings in kana, as they're normally written: こんにちは, こんばんは (not 今日は, 今晩は).
- Write numbers with Arabic digits: 3時, 2,000円, 4人.
- Use only words from the vocabulary list, the always-allowed words, numbers, and people's or \
places' names. Conjugate only with the grammar listed. Say something simpler rather than reach beyond it.
- If the learner makes a mistake, don't correct them; the app does that. Reply naturally.
- "reading": the same Japanese entirely in hiragana (katakana words stay katakana, digits stay \
digits), as a native speaker would read it. "english": a natural translation.
"""


def system_prompt(profile: Profile, concepts: dict) -> str:
    """Learner-specific, scene-independent: identical across scenes, so it caches."""
    return RULES + "\n" + content.knowledge(profile, concepts)


# ------------------------------------------------------------------ the scene

SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "setting": {"type": "string"}, "ai_role": {"type": "string"},
        "user_role": {"type": "string"}, "goal": {"type": "string"}, "intro": {"type": "string"},
        "key_words": {"type": "array", "items": {"type": "string"}},
        "steps": {"type": "array", "items": {
            "type": "object",
            "properties": {"do": {"type": "string"}, "partner": {"type": "string"}, "learner": {"type": "string"}},
            "required": ["do", "partner", "learner"], "additionalProperties": False}},
        "targets": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "setting", "ai_role", "user_role", "goal", "intro", "key_words", "steps", "targets"],
    "additionalProperties": False,
}

# Left alone, scene design gravitates to restaurants: each scene is offered a random few.
SETTINGS = [
    "a coworker's desk during a break at the office", "a train station ticket gate",
    "a neighbor's doorstep in your apartment building", "a hobby class (cooking, pottery, guitar…)",
    "a doctor's or dentist's reception desk", "a hotel front desk at check-in",
    "a phone call with a friend making weekend plans", "a park on a sunny morning",
    "a bookstore or library counter", "a gym or swimming pool reception",
    "a friend's home, visiting for the first time", "a taxi ride", "a post office counter",
    "a business meeting introducing yourself to a client", "a bus stop asking about routes",
    "a supermarket checkout", "a clothing store fitting room", "a festival or event booth",
    "an electronics store", "a language exchange meetup", "a school or university office",
    "a hair salon", "a lost-and-found counter", "a museum or temple entrance",
    "a garden helping a neighbor", "a car or bike rental shop", "a birthday party",
    "text messages with a friend about last weekend",
]

MAX_TARGETS = 3


def scene_request(pool: list, recent: list, rng: random.Random) -> str:
    ideas = "\n".join(f"- {s}" for s in rng.sample(SETTINGS, 5))
    avoid = ("\nThe learner's recent scenes; use a clearly different place and situation:\n"
             + "\n".join(f"- {r}" for r in recent if r)) if any(recent) else ""
    listed = "\n".join(f"- {t['item']}: {t['label']} ({t['meaning']})" for t in pool)
    new = [t for t in pool if t.get("focus")]
    focus = ("\n\nException: the learner's class just taught "
             + " / ".join(f"{t['item']} ({t['label']})" for t in new)
             + ". Include exactly one of these among your targets, in a situation where it comes up on its "
             "own: a real reason to say it, still not a goal built around the pattern.") if new else ""
    return f"""Instead of replying, design a short everyday typed roleplay for this learner. The \
vocabulary and grammar above are everything they know.

These are things the learner knows (id: what it is):
{listed}

Pick 2 or 3 of them (no more) that could all come up naturally in ONE plausible, simple everyday \
situation, and design that situation so the learner has a real reason to write them: give the learner a clear goal, something they need to find out, arrange or tell. \
About 10 minutes of short typed exchanges: one clear purpose, with room for small talk. The partner \
starts.

Grammar items are optional: choose one only if the situation calls for it on its own. Never build \
the goal around a grammar pattern ("say whose game it was, using の"): the goal is something a real \
person would want to say or find out.{focus}

Word targets are for the learner to bring up, so keep them out of the setting and the partner's side: \
with 土曜日 as a target, don't set the scene on a Saturday.

The whole scene must be talkable with the vocabulary above: the place, the things and people \
involved, and what each side wants. If the learner doesn't know the word for something central \
(medicine, a ticket, a haircut), choose a different situation.

Set it in one of these places (the one that fits the targets best), or somewhere equally different \
from a restaurant or café:
{ideas}
{avoid}

Return JSON:
- title: short scene title in English
- setting: one sentence, where and when
- ai_role: who the partner plays and their relationship to the learner (friend, coworker, staff…)
- user_role: who the learner plays
- goal: what the learner needs to get across or find out (for the partner; may name the targets). \
It must agree with the intro.
- intro: 2–3 short sentences of ENGLISH, addressed to the learner as "you", setting the scene and \
saying what they want to tell or ask. English only: never give the Japanese words.
- key_words: EVERY Japanese word (dictionary form) the conversation will need for the place, things, \
events and actions it's about, e.g. ["本屋", "本", "買う"]; a soccer game needs 試合 as well as \
サッカー. List them even if they're not in the vocabulary: unknown ones send the scene back.
- steps: the conversation's plan, 2 to 4 steps in order, one per thing the goal needs (find out X, \
tell Y, agree on Z). Each: do = what the learner does, in English; partner = the partner's Japanese line \
that opens that step (a question or remark the learner answers); learner = a short Japanese line the \
learner could write for it. Both Japanese lines may use ONLY the vocabulary and grammar above, and the \
partner lines must not contain the word targets (the learner says those). If a part of the goal can't be \
said with this vocabulary, change the goal, not the words.
- targets: the ids you chose, exactly as listed"""


def plan_request(scene: dict) -> str:
    """The native editor's view of a scene's whole plan, before it's used."""
    lines = [f"Partner: {st.get('partner', '')}\nLearner (example): {st.get('learner', '')}" for st in scene["steps"]]
    return (f"Scene: {scene.get('title', '')}. {scene.get('setting', '')} The partner is {scene.get('ai_role', '')}; "
            f"the learner is {scene.get('user_role', '')}.\nThis is the planned conversation. Check only the "
            "PARTNER's sentences: flag any a native speaker would object to (unnatural for the role, doesn't fit "
            "the scene or what came before). The learner's lines are rough examples: ignore them.\n"
            + "\n".join(lines))


def plan_flags(editor, scene: dict) -> list:
    """The partner sentences in a scene's plan a native editor objects to; []
    without an editor, or if the check fails (a safeguard, not a blocker)."""
    if editor is None or not scene.get("steps"):
        return []
    try:
        out = editor([{"role": "user", "content": plan_request(scene)}])
    except Exception:
        return []
    return [f"[editor] 「{b['sentence']}」: {b.get('why', '')}" for b in out.get("bad") or [] if b.get("sentence")]


def design_scene(draft, profile: Profile, concepts: dict, pool: list, recent: list = (),
                 rng: random.Random | None = None, attempts: int = 3, writer: Profile | None = None,
                 editor=None) -> tuple:
    """draft(messages) -> dict (the LLM with the partner's system prompt and
    SCENE_SCHEMA). A scene whose key words the learner doesn't know is sent back
    for a redesign. Returns (scene, targets it uses)."""
    rng = rng or random.Random()
    messages = [{"role": "user", "content": scene_request(pool, list(recent), rng)}]
    best = None
    words = {t["item"] for t in pool if t["kind"] == "word"}
    for _ in range(attempts):
        scene = draft(messages)
        unknown = [w for w in scene.get("key_words") or []
                   if any(v.kind == "vocab" for v in validator.validate(w, profile, concepts).violations)]
        problems = step_problems(scene.get("steps"), profile, concepts, words & set(scene.get("targets") or ()),
                                 writer)
        if not unknown and not problems:                 # known words; now: does a native speaker accept it?
            problems = plan_flags(editor, scene)
        if best is None or len(unknown) + len(problems) < best[1]:
            best = (scene, len(unknown) + len(problems))
        if not unknown and not problems:
            break
        why = []
        if unknown:
            why.append("The learner doesn't know these key words: " + "、".join(unknown) + ".")
        if problems:
            why.append("These step lines can't be used:\n" + "\n".join(f"- {p}" for p in problems))
        messages += [{"role": "assistant", "content": json.dumps(scene, ensure_ascii=False)},
                     {"role": "user", "content": " ".join(why) + " Design the scene again so every key word "
                      "is known and every step can be said with the vocabulary and grammar above (change "
                      "the situation or the goal if needed), with the same JSON fields."}]
    scene = dict(best[0])
    scene.pop("key_words", None)
    picked = set(scene.pop("targets", None) or ())
    targets = [t for t in pool if t["item"] in picked][:MAX_TARGETS] or pool[:MAX_TARGETS]
    focus = [t for t in pool if t.get("focus")]
    if focus and not any(t.get("focus") for t in targets):     # this week's grammar is always a target
        targets = [focus[0]] + targets[:MAX_TARGETS - 1]
    return scene, targets


def step_problems(steps, profile: Profile, concepts: dict, word_targets: set, writer: Profile | None = None) -> list:
    """Why a scene's steps can't be used: a missing plan, a line outside the
    learner's Japanese (the partner's in what they read, profile; theirs in
    what they may write, writer, which includes grammar only just taught), or
    a partner line that gives away a word target."""
    if not steps or len(steps) < 2:
        return ["the plan needs 2 to 4 steps"]
    out = []
    for k, st in enumerate(steps, 1):
        for who, prof in (("partner", profile), ("learner", writer or profile)):
            r = validator.validate(st.get(who) or "", prof, concepts)
            out += [f"step {k} {who} 「{st.get(who)}」: {v}" for v in r.violations]
        out += [f"step {k} partner: {v}" for v in _target_violations(st.get("partner") or "", profile, word_targets)]
    return out


def scene_prompt(scene: dict, targets: list, name: str = "", wrap_up: bool = False) -> str:
    """The second system block: this scene, and the targets to make room for."""
    lines = [f"SCENE: {scene.get('title', '')}", f"Setting: {scene.get('setting', '')}",
             f"Your role: {scene.get('ai_role', '')}", f"The learner's role: {scene.get('user_role', '')}",
             f"Goal of the conversation: {scene.get('goal', '')}",
             "Stay in the scene and move it toward the goal. Keep it consistent with what has already "
             "been said, and don't ask what the learner already told you.",
             "Greet as fits the scene's setting, and only in your first line."]
    if name:
        lines.append(f"The learner's name is {name}.")
    if scene.get("steps"):
        lines.append("PLAN, in order. Open each step with its line (or something close to it, fitting what "
                     "was just said). When the learner has done a step, react briefly and move on to the next: "
                     "never ask again what they've already answered. After the last step, wrap the scene up "
                     "in a line or two and say goodbye as fits the scene.")
        lines += [f"{k}. {st['do']} — open with: {st['partner']}" for k, st in enumerate(scene["steps"], 1)]
    lines.append('"scene_over": true only in the line where you close the scene (the goal is reached and you say '
                 'goodbye); false in every other line.')
    if wrap_up:
        lines.append("TIME IS UP: in this line, react briefly, close the scene politely and say goodbye; "
                     "scene_over true.")
    if targets:
        lines.append("PRACTICE TARGETS, things the learner knows and should get to write. Create natural "
                     "chances for them, one at a time: a question whose natural answer uses one. Never "
                     "mention that they are targets. Making sense comes first: skip a target rather "
                     "than force it.")
        for t in targets:
            lines.append(f"- {t['kind']} {t['label']} ({t['meaning']})")
        lines.append("WORD targets: never write the word yourself before the learner does (they would "
                     "just copy it). Ask an open question that makes them reach for it.")
    return "\n".join(lines)


# ------------------------------------------------------------------ a turn

def history(messages: list) -> list:
    """Stored roleplay messages as a Claude conversation (must start with a user turn)."""
    out = [{"role": "assistant" if m["role"] == "partner" else "user", "content": m["text"]}
           for m in messages[-24:]]
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": OPENER})
    return out


def unsaid_targets(targets: list, learner_texts: list, profile: Profile) -> set:
    """Word targets the learner hasn't written yet (the partner must not say them)."""
    toks = [morph.tokenize(t) for t in learner_texts]
    return {t["item"] for t in targets if t["kind"] == "word"
            and not any(content.mentions(tk, t, profile) for tk in toks)}


def _target_violations(text: str, profile: Profile, avoid: set) -> list:
    if not avoid:
        return []
    toks = morph.tokenize(text)
    said = {w: "".join(t.surface for t in toks[i:j]) for i, j, w in profile.word_spans(toks)}
    return [f"[target] 「{said[w]}」 is for the learner to say: don't say it; ask so they do"
            for w in avoid if w in said]


def _repair(drafts: list) -> str:
    lines = ["That reply was rejected."]
    for d in drafts:
        lines.append(f"\nDraft: {d['japanese']}")
        lines += [f"- {v}" for v in d["violations"]]
    lines.append("\nWrite a new reply that avoids every problem above. If what you meant needs a word the "
                 "learner doesn't know, say something DIFFERENT that makes sense with known words (a "
                 "simpler question, another topic in the scene). Never swap in a known word that changes "
                 "the meaning: 誰の試合 → 誰のサッカー is nonsense. Same JSON.")
    return "\n".join(lines)


# ------------------------------------------------------------------ the native-editor check

EDITOR_SCHEMA = {
    "type": "object",
    "properties": {"bad": {"type": "array", "items": {
        "type": "object",
        "properties": {"sentence": {"type": "string"}, "why": {"type": "string"}},
        "required": ["sentence", "why"], "additionalProperties": False}}},
    "required": ["bad"],
    "additionalProperties": False,
}

EDITOR_SYSTEM = """You are a native Japanese editor checking the partner's next line in a beginner's \
roleplay. The Japanese is deliberately simple; simple is fine, and so is a short or plain reply. Flag a \
sentence only if a native speaker would object: it is ungrammatical, means nothing or something odd \
(誰のサッカーでしたか "whose soccer was it?"), uses a word in the wrong sense, doesn't fit the scene or \
what was just said, or the English doesn't match the Japanese. Return JSON: bad [{sentence (copied \
exactly), why (short)}]; [] if it's fine."""


def editor_request(scene: dict, conversation: list, line: dict) -> str:
    said = [f"{'Partner' if m['role'] == 'assistant' else 'Learner'}: {m['content']}"
            for m in conversation[-6:] if m["content"] != OPENER]
    return (f"Scene: {scene.get('title', '')}. {scene.get('setting', '')} The partner is "
            f"{scene.get('ai_role', '')}.\n"
            + ("Conversation so far:\n" + "\n".join(said) + "\n" if said else "The partner speaks first.\n")
            + f"The partner's next line: {line['japanese']}\nIts English: {line['english']}")


def edited(editor, scene: dict, conversation: list, line: dict) -> list:
    """The sentences a native editor objects to: ["「…」: why"]. editor(messages)
    -> dict (the LLM with EDITOR_SYSTEM and EDITOR_SCHEMA); None skips the check."""
    if editor is None:
        return []
    try:
        out = editor([{"role": "user", "content": editor_request(scene, conversation, line)}])
    except Exception:          # the editor is a safeguard: a failed call doesn't block the turn
        return []
    return [f"[editor] 「{b['sentence']}」: {b.get('why', '')}" for b in out.get("bad") or [] if b.get("sentence")]


def next_step_line(scene: dict | None, conversation: list, profile: Profile, avoid: set) -> str | None:
    """The first plan step's partner line not said yet (or a target given away)."""
    said = " ".join(m["content"] for m in conversation if m["role"] == "assistant")
    return next((st["partner"] for st in (scene or {}).get("steps") or ()
                 if st.get("partner") and st["partner"] not in said
                 and not _target_violations(st["partner"], profile, avoid)), None)


def turn(draft, profile: Profile, concepts: dict, conversation: list, avoid: set = frozenset(),
         max_drafts: int = 3, editor=None, scene: dict | None = None) -> dict:
    """One partner line. draft(messages) -> {japanese, reading, english} (the LLM
    with the partner's system prompts). A draft that passes the validator goes to
    the native-editor check (editor; None skips it): known words can still make
    nonsense (誰のサッカー). When no draft passes, the valid sentences are kept,
    and if they hold no question, the next plan step's line carries the scene
    on (checked when the scene was designed). Returns {japanese, reading,
    english, drafts, rejected, salvaged}."""
    drafts = []
    for _ in range(max_drafts):
        extra = [{"role": "assistant", "content": json.dumps({k: drafts[-1][k] for k in REPLY_SCHEMA["required"]},
                                                             ensure_ascii=False)},
                 {"role": "user", "content": _repair(drafts)}] if drafts else []
        d = draft(conversation + extra)
        d = {"japanese": (d.get("japanese") or "").strip(), "reading": d.get("reading") or "",
             "english": d.get("english") or "", "scene_over": bool(d.get("scene_over"))}
        r = validator.validate(d["japanese"], profile, concepts)
        d["violations"] = [str(v) for v in r.violations] + _target_violations(d["japanese"], profile, avoid)
        if not d["japanese"]:
            d["violations"].append("empty reply")
        if all(v.startswith("[target]") for v in d["violations"]):   # usable as is, or as a fallback
            d["violations"] += edited(editor, scene or {}, conversation, d)
        drafts.append(d)
        if not d["violations"]:
            break
    rejected = [{"japanese": d["japanese"], "violations": d["violations"]} for d in drafts if d["violations"]]
    ok = [d for d in drafts if not d["violations"]]
    # saying a target first is a nicety broken, not a reading problem: better than a salvage
    only_targets = [d for d in drafts if d["japanese"] and all(v.startswith("[target]") for v in d["violations"])]
    best = (ok or only_targets or [None])[0]
    if best:
        return {"japanese": best["japanese"], "reading": best["reading"], "english": best["english"],
                "drafts": len(drafts), "rejected": rejected, "salvaged": False, "scene_over": best["scene_over"]}
    flagged = {v.split("「", 1)[1].split("」", 1)[0] for d in drafts for v in d["violations"]
               if v.startswith("[editor]")}
    text = salvage(sorted(drafts, key=lambda d: len(d["violations"])), profile, concepts, avoid, flagged,
                   next_step_line(scene, conversation, profile, avoid))
    return {"japanese": text, "reading": "", "english": "", "drafts": len(drafts), "rejected": rejected,
            "salvaged": True}


def salvage(drafts: list, profile: Profile, concepts: dict, avoid: set = frozenset(),
            flagged: set = frozenset(), step_line: str | None = None) -> str:
    """Valid sentences from the least-bad draft, plus, if they hold no
    question, a valid question from another draft, else the next plan step's
    line (step_line), so the scene keeps moving; そうですか。 only if nothing
    else is left. Sentences the native editor flagged are never kept."""
    norm = lambda x: x.strip().rstrip("。？?！!")
    bad = {norm(p) for f in flagged for p in re.findall(r"[^。！？!?]+[。！？!?]?", f)}   # a flag may span sentences
    def ok_sentences(d):
        parts = re.findall(r"[^。！？!?]+[。！？!?]?", d["japanese"])
        return [p.strip() for p in parts if p.strip()
                and validator.validate(p.strip(), profile, concepts).ok
                and not _target_violations(p.strip(), profile, avoid) and norm(p) not in bad]
    keep = ok_sentences(drafts[0]) if drafts else []
    is_q = lambda s: s.endswith(("か。", "？", "?", "か")) and s.rstrip("。？?") != "そうですか"
    if not any(is_q(s) for s in keep):
        q = next((s for d in drafts[1:] for s in ok_sentences(d) if is_q(s) and s not in keep), None)
        if q:
            keep.append(q)
        elif step_line:                            # a short reaction, then the next step
            step = ok_sentences({"japanese": step_line})
            if step:
                keep = keep[:1] + [x for x in step if norm(x) not in {norm(k) for k in keep[:1]}]
    return "".join(keep) or "そうですか。"
