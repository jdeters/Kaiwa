"""R2: scene generation with hard validation.

A scene is a short dialogue built from eligible material only (R1). Claude
drafts it; every line is checked mechanically (validator.validate: each content
word is an eligible word or a cast name, each grammar pattern an eligible grammar
point, plain forms count as grammar, so register is checked too), and the target
items must appear. A failing draft goes back with its specific problems for a
minimal rewrite (`max_repair_attempts`); after that the scene is regenerated
from scratch (`max_regenerations`); if every attempt fails, a previously
validated scene that still passes is reused. Every generation is logged.
"""
import json
import random
from dataclasses import dataclass, field

from ..jp import kata_to_hira
from ..learner import generate, grammar, morph, validator
from ..learner.profile import Profile

SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "lines": {"type": "array", "items": {
            "type": "object",
            "properties": {"speaker": {"type": "string"}, "japanese": {"type": "string"},
                           "reading": {"type": "string"}, "english": {"type": "string"}},
            "required": ["speaker", "japanese", "reading", "english"],
            "additionalProperties": False}},
    },
    "required": ["title", "lines"],
    "additionalProperties": False,
}


# ------------------------------------------------------------------ targets

def select_targets(profile: Profile, cfg: dict, rng: random.Random | None = None, events=(),
                   pool: bool = False) -> list:
    """`scene_target_words` words and `scene_target_grammar` grammar points from
    the R5 priority queue (speed and consistency), given the learner's R3 events.
    pool: `target_pool_factor` times as many, for the scene to choose from
    (whichever fit together naturally; see check_scene)."""
    from . import scheduler
    rng = rng or random.Random()
    concepts = grammar.load_concepts()
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    words, gram = candidates(profile, concepts)
    stats = scheduler.item_stats(events, {**{w: "word" for w in words}, **{g: "grammar" for g in gram}}, cfg)
    k = cfg["target_pool_factor"] if pool else 1
    out = []
    for item in scheduler.pick(words, stats, cfg["scene_target_words"] * k, cfg, rng):
        out.append({"kind": "word", "item": item, "label": item.removeprefix("reading:"),
                    "meaning": records.get(item, {}).get("meaning", ""),
                    "reason": scheduler.reason(stats[item], cfg)})
    for item in scheduler.pick(gram, stats, cfg["scene_target_grammar"] * k, cfg, rng):
        c = concepts[item]
        out.append({"kind": "grammar", "item": item, "label": c["name"], "meaning": c["gloss"],
                    "example": c.get("example", ""), "reason": scheduler.reason(stats[item], cfg)})
    return out


def candidates(profile: Profile, concepts: dict) -> tuple[list, list]:
    """(words, grammar points) that can be practice targets."""
    records = {w["lemma"]: w for w in profile.snapshot["words"]}
    words = [w for w in profile.word_list() if _practicable(records.get(w, {}))]
    gram = [g for g in sorted(profile.grammar)
            if concepts.get(g, {}).get("enforced_by") != "vocabulary" and g != "copula.desu"]
    return words, gram


_PHRASE_ENDINGS = ("です", "ます", "ません", "ました", "ませんでした", "でした")


def _practicable(rec: dict) -> bool:
    """A word that can be a target: not a phrase or a polite verb form from the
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


def mentions(toks: list, target: dict, profile: Profile) -> bool:
    """Do these tokens use the target item? Grammar by detection; a word by its
    tracked id, or, for a kana-only entry, by its reading on token boundaries."""
    if target["kind"] == "grammar":
        return any(target["item"] in h.options for h in grammar.detect(toks))
    if target["item"] in {w for *_, w in profile.word_spans(toks)}:
        return True
    kana = target["item"].removeprefix("reading:") if target["item"].startswith("reading:") else None
    return bool(kana) and _kana_present(kana, toks)


# ------------------------------------------------------------------ checking

@dataclass
class Check:
    violations: list = field(default_factory=list)   # "line N 「…」: problem"
    missing: list = field(default_factory=list)      # target items not used (that were needed)
    used: list = field(default_factory=list)         # target items the scene uses
    short: dict = field(default_factory=dict)        # {kind: how many more are needed} (a pool)

    @property
    def valid(self) -> bool:
        return not self.violations


def check_scene(scene: dict, profile: Profile, targets: list, names: set, concepts: dict,
                need: dict | None = None) -> Check:
    """need: {kind: n}: targets is a pool and the scene must use n of each
    kind (or all, if the pool has fewer). None: every target is needed."""
    out = Check()
    line_toks = []
    for n, line in enumerate(scene.get("lines") or [], 1):
        text = line.get("japanese", "")
        r = validator.validate(text, profile, concepts, names=names)
        out.violations += [f"line {n} 「{text}」: {v}" for v in r.violations]
        line_toks.append(morph.tokenize(text))
    if not scene.get("lines"):
        out.violations.append("the scene has no lines")
    out.used = [t for t in targets if any(mentions(toks, t, profile) for toks in line_toks)]
    unused = [t for t in targets if t not in out.used]
    if need is None:
        out.missing = unused
        return out
    for kind, n in need.items():
        have = sum(1 for t in out.used if t["kind"] == kind)
        want = min(n, sum(1 for t in targets if t["kind"] == kind))
        if have < want:
            out.short[kind] = want - have
            out.missing += [t for t in unused if t["kind"] == kind]
    return out


# ------------------------------------------------------------------ prompts

def scene_system_prompt(profile: Profile, concepts: dict) -> str:
    """Learner-specific and scene-independent, so it caches across scenes."""
    lines = [
        "You write short Japanese listening scenes for a learner's fluency practice. The learner "
        "must understand every word instantly, so the scene may use ONLY the vocabulary and "
        "grammar listed below. Every line is checked automatically; anything else is rejected.",
        "",
        "Rules:",
        "- A natural, everyday dialogue of 6–10 short lines, one or two sentences each.",
        "- It must be believable: two people with a real reason to talk in this place, who they are "
        "(coworkers, clerk and customer, friends…) consistent throughout. Every line answers or follows "
        "from the one before; no non-sequiturs, no topic jumps, nothing a real person wouldn't say "
        "there. Coherence comes first: leave out a practice item rather than force it in.",
        "- Every line carries the conversation forward: no filler questions about obvious things "
        "(\"Is that a receipt?\") just to fit a word in.",
        "- Polite です／ます style.",
        "- Standard Japanese spelling with kanji where normal; no romaji, no furigana.",
        "- Write numbers with Arabic digits: 3時, 2,000円.",
        "- Use only words from the vocabulary list, the always-allowed words and numbers. The only "
        "names allowed are the characters given; no other people's or places' names.",
        "- Conjugate only with the grammar listed. Say something simpler rather than reach beyond it.",
        "- \"reading\": the same Japanese entirely in hiragana (katakana words stay katakana, digits "
        "stay digits). \"english\": a natural translation.",
        "",
        "GRAMMAR (nothing else — no て-form, plain forms, ～たい … unless listed):",
    ]
    for cid in sorted(profile.grammar):
        c = concepts.get(cid)
        if c:
            lines.append(f"- {c['name']}: {c['gloss']} e.g. {c['example']}")
    lines += ["", "ALWAYS-ALLOWED WORDS: " + "、".join(generate._load_closed()), "",
              "VOCABULARY (dictionary form, reading in parentheses, meaning; use each word only in "
              "that meaning, never for a word that merely sounds the same; kana-only entries may be "
              "written in kanji if that's the normal spelling):",
              "; ".join(profile.vocab_for_prompt(meanings=True))]
    return "\n".join(lines)


def scene_request(targets: list, setting: str, cast: list, need: dict | None = None) -> str:
    """need: {kind: n}: targets is a pool to choose n of each kind from."""
    who = "\n".join(f"- {c['name']}" + (f" ({c['role']})" if c.get("role") else "") for c in cast) \
        or "- two people; refer to them only as A and B (speaker \"A\" / \"B\"), with no names"
    item = lambda t: f"- {t['label']}" + (f": {t['meaning']}" if t.get("meaning") else "")
    if need is None:
        want = ("Use each of these at least once, naturally (they're what this scene practices):\n"
                + "\n".join(item(t) for t in targets))
    else:
        parts = []
        for kind, label in (("word", "words"), ("grammar", "grammar points")):
            pool = [t for t in targets if t["kind"] == kind]
            if pool:
                parts.append(f"Choose {min(need.get(kind, 0), len(pool))} of these {label}, the ones that fit "
                             f"together and belong in this setting, and use each naturally:\n"
                             + "\n".join(item(t) for t in pool))
        want = "This scene practices some of these items.\n" + "\n\n".join(parts)
    return (f"Setting: {setting}\nCharacters:\n{who}\n\n{want}\n\n"
            "Return JSON: title (English), lines [{speaker, japanese, reading, english}].")


def repair_request(check: Check) -> str:
    lines = ["That scene was rejected."]
    if check.violations:
        lines.append("These lines use language the learner doesn't know:")
        lines += [f"- {v}" for v in check.violations]
    if check.short:
        lines.append("The scene needs more practice items: "
                     + "; ".join(f"{n} more {'word' if k == 'word' else 'grammar point'}{'s' if n > 1 else ''}"
                                 for k, n in check.short.items())
                     + ", chosen from: " + "、".join(t["label"] for t in check.missing)
                     + ". Pick ones that fit; keep the conversation believable.")
    elif check.missing:
        lines.append("These practice items are missing; work each in naturally: "
                     + "、".join(t["label"] for t in check.missing))
    lines.append("Rewrite minimally: change only what's needed, keep everything else. Same JSON.")
    return "\n".join(lines)


# ------------------------------------------------------------------ generation

def claude_drafter(client, model: str, system: str, effort: str = "low"):
    """draft(messages) -> scene dict, using Claude with the cached system prompt."""
    def draft(messages: list) -> dict:
        resp = generate.create_message(
            client, model, max_tokens=4000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCENE_SCHEMA}})
        text = next((b.text for b in resp.content if b.type == "text"), "{}")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"title": "", "lines": []}
    return draft


def generate_scene(draft, profile: Profile, targets: list, cfg: dict, *, setting: str,
                   cast: list = (), concepts: dict | None = None, cached: list = (),
                   log=None, pool: bool = False) -> dict | None:
    """draft(messages) -> scene: the LLM (mockable). cached: earlier validated
    scenes, newest first, for the fallback. log(entry): records the outcome.
    pool: targets is a pool; the scene uses scene_target_words words and
    scene_target_grammar grammar points of it, its choice. Returns the scene
    with "status" (ok / missed_targets / fallback) and the targets it covers,
    or None if nothing passes."""
    concepts = concepts or grammar.load_concepts()
    names = {c["name"] for c in cast} | {c.get("reading", "") for c in cast} - {""}
    need = {"word": cfg["scene_target_words"], "grammar": cfg["scene_target_grammar"]} if pool else None
    request = scene_request(targets, setting, list(cast), need)
    failures, drafts = [], 0
    for regen in range(cfg["max_regenerations"] + 1):
        messages = [{"role": "user", "content": request}]
        for attempt in range(cfg["max_repair_attempts"] + 1):
            scene = draft(messages)
            drafts += 1
            check = check_scene(scene, profile, targets, names, concepts, need)
            last = attempt == cfg["max_repair_attempts"]
            if check.valid and (not check.missing or last):
                status = "missed_targets" if check.missing else "ok"
                out = {**scene, "setting": setting, "cast": sorted(names),
                       "targets": [t["item"] for t in check.used],
                       "missed": [t["item"] for t in check.missing], "status": status}
                _log(log, "scene", drafts, regen, failures, status, out)
                return out
            failures.append({"regen": regen, "draft": attempt, "violations": check.violations,
                             "missing": [t["item"] for t in check.missing]})
            messages += [{"role": "assistant", "content": json.dumps(scene, ensure_ascii=False)},
                         {"role": "user", "content": repair_request(check)}]
    out = fallback_scene(profile, targets, cached, concepts)
    _log(log, "scene", drafts, cfg["max_regenerations"], failures, out["status"] if out else "failed", out)
    return out


def fallback_scene(profile: Profile, targets: list, cached: list, concepts: dict) -> dict | None:
    """Every attempt failed (or the LLM is unreachable): an earlier scene that
    still passes today's material, or None."""
    for old in cached:
        if check_scene(old, profile, [], set(old.get("cast", [])), concepts).valid:
            return {**old, "status": "fallback", "missed": [t["item"] for t in targets]}
    return None


def _log(log, kind, drafts, regen, failures, status, scene):
    if log:
        first_pass = not failures or not (failures[0]["regen"] == 0 and failures[0]["draft"] == 0
                                          and failures[0]["violations"])
        log({"kind": kind, "drafts": drafts, "regenerations": regen, "first_pass": first_pass,
             "status": status, "failures": failures, "scene": scene})
