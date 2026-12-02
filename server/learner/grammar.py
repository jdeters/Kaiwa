"""Grammar concepts, textbook mappings, and deterministic detection.

detect() walks UniDic tokens and reports which grammar constructions a
sentence uses. Each Hit lists the concept ids that would license it (any one
being known is enough — e.g. a bare に can be destination, time or target).
A Hit with no concept ids is a construction we don't model; the validator
rejects it so unknown grammar never slips through silently.
"""
import glob
import os
from dataclasses import dataclass, field

import yaml


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONTENT = os.path.join(ROOT, "content")


# ------------------------------------------------------------------ catalogs

def load_concepts() -> dict:
    with open(os.path.join(CONTENT, "grammar", "concepts.yaml"), encoding="utf-8") as f:
        return {c["id"]: c for c in yaml.safe_load(f)["concepts"]}


def load_categories() -> dict:
    """{category id: display name}, in display order."""
    with open(os.path.join(CONTENT, "grammar", "concepts.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)["categories"]


def list_textbooks() -> list:
    """Every textbook mapping in content/textbooks/: [{id, title, short, lessons_total}]."""
    out = []
    for path in sorted(glob.glob(os.path.join(CONTENT, "textbooks", "*.yaml"))):
        with open(path, encoding="utf-8") as f:
            book = yaml.safe_load(f)["textbook"]
        out.append({"id": book["id"], "title": book["title"], "short": book.get("short", book["id"]),
                    "lessons_total": book.get("lessons_total")})
    return out


def known_concepts(selection: dict, on=(), off=()) -> set:
    """Grammar the learner knows: what their studied lessons teach in every book
    they use ({textbook id: [lessons]}), adjusted by hand — `on` adds points learned
    elsewhere, `off` removes ones not yet solid."""
    known = set()
    for book_id, lessons in selection.items():
        if _has_textbook(book_id):   # a mapping removed since: nothing to unlock
            known |= concepts_for(load_textbook(book_id), lessons)
    return (known | set(on)) - set(off)


def taught_in(book_ids) -> dict:
    """{concept id: [(textbook id, lesson)]} — where each book teaches each point."""
    out: dict = {}
    for book_id in filter(_has_textbook, book_ids):
        for n, ids in load_textbook(book_id)["lessons"].items():
            for cid in ids:
                out.setdefault(cid, []).append((book_id, int(n)))
    return out


def _has_textbook(textbook_id: str) -> bool:
    return os.path.exists(os.path.join(CONTENT, "textbooks", f"{textbook_id}.yaml"))


def load_textbook(textbook_id: str) -> dict:
    with open(os.path.join(CONTENT, "textbooks", f"{textbook_id}.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def concepts_for(textbook: dict, lessons) -> set:
    """What a set of one textbook's lessons teaches."""
    lessons = {int(n) for n in lessons}
    return {cid for n, ids in textbook["lessons"].items() if int(n) in lessons for cid in ids}


def concepts_through(textbook: dict, lesson: int) -> set:
    known = set()
    for n, ids in textbook["lessons"].items():
        if int(n) <= lesson:
            known.update(ids)
    return known


# ----------------------------------------------------------------- detection

@dataclass
class Hit:
    options: tuple          # concept ids that license this; () = unmodeled
    label: str              # human-readable, used in repair feedback
    i: int                  # token span [i, j)
    j: int
    function: list = field(default_factory=list)  # token indices that are grammar, not vocabulary


NI = ("particle.ni.destination", "particle.ni.time", "particle.ni.target")
DE = ("particle.de.location", "particle.de.means")
NO = ("no.affiliation", "no.possession", "no.modifier")

_PARTICLES = {
    # (pos2, surface) → concept options
    ("係助詞", "は"): ("copula.desu",),
    ("係助詞", "も"): ("particle.mo",),
    ("格助詞", "を"): ("particle.wo.object",),
    ("格助詞", "に"): NI,
    ("格助詞", "で"): DE,
    ("格助詞", "と"): ("particle.to.and", "particle.to.with"),
    ("格助詞", "から"): ("particle.kara.origin", "kara.made.time"),
    ("格助詞", "の"): NO,
    ("格助詞", "が"): ("particle.ga.subject",),
    ("副助詞", "まで"): ("kara.made.time",),
    ("副助詞", "か"): ("copula.desu.question",),   # なにか／どこか-style indefinites
    ("終助詞", "か"): ("copula.desu.question",),
    ("終助詞", "ね"): ("copula.desu",),
    ("終助詞", "よ"): ("copula.desu",),
    ("接続助詞", "が"): ("conj.ga.but",),
    ("接続助詞", "から"): ("conj.kara.because",),
    ("準体助詞", "の"): ("nominalizer.no",),
    ("副助詞", "や"): ("particle.ya",),
    ("格助詞", "や"): ("particle.ya",),
}


# Cues that narrow a particle's meaning, from POS and lemma (never surface regex).
# Without a cue, a particle keeps all its meanings (any one known licenses it).
_TIME_COUNTERS = {"時", "分", "秒", "日", "月", "年", "週"}            # 3時, 五日, 四月
_NOT_TIME = {"前", "後", "上", "下", "中", "間", "隣", "横", "外", "内", "後ろ", "近く", "辺"}
_PEOPLE = {"友達", "母", "父", "家族", "先生", "人", "方", "彼", "彼女", "妻", "夫", "主人", "家内",
           "子供", "子ども", "兄", "姉", "弟", "妹", "社長", "皆", "皆さん", "私", "貴方", "僕", "同僚"}
_HONORIFICS = {"さん", "様", "君", "ちゃん", "先生"}
_ORGS = {"会社", "銀行", "大学", "学校", "支社", "大使館", "病院", "ホテル", "店", "デパート"}
_VEHICLES = {"電車", "バス", "車", "タクシー", "自転車", "飛行機", "地下鉄", "新幹線", "船", "バイク", "自動車"}
_MOTION = {"行く", "来る", "帰る", "入る", "着く", "出かける", "戻る", "登る", "上る", "乗る", "寄る", "引っ越す"}
_TO_PERSON = {"会う", "電話", "上げる", "あげる", "聞く", "言う", "送る", "教える", "見せる", "貸す",
              "返す", "渡す", "尋ねる", "書く", "話す"}


def _is_time(toks, k) -> bool:
    """toks[k] ends a time expression: 七時, 日曜日, 朝, 来週."""
    if k < 0:
        return False
    t = toks[k]
    if t.pos3 == "助数詞可能" and t.lemma in _TIME_COUNTERS:
        return k > 0 and toks[k - 1].pos2 == "数詞"
    return t.pos3 == "副詞可能" and t.lemma not in _NOT_TIME


def _is_person(toks, k) -> bool:
    if k < 0:
        return False
    t = toks[k]
    return t.pos3 == "人名" or t.lemma in _PEOPLE or (t.pos1 == "接尾辞" and t.lemma in _HONORIFICS)


def _next_verb(toks, i) -> str | None:
    """The verb a particle at i depends on (電話 for 電話します), up to the clause end."""
    for k in range(i + 1, len(toks)):
        t = toks[k]
        if t.pos1 == "補助記号" or (t.pos1 == "助詞" and t.pos2 == "接続助詞"):
            return None
        if t.pos1 == "動詞":
            return toks[k - 1].lemma if t.lemma == "為る" and k > i + 1 else t.lemma
    return None


def _particle_options(toks, i, opts: tuple) -> tuple:
    t = toks[i]
    prev, nxt = i - 1, toks[i + 1] if i + 1 < len(toks) else None
    if opts == NI:
        if _is_time(toks, prev):
            return ("particle.ni.time",)
        verb = _next_verb(toks, i)
        if verb in _MOTION:
            return ("particle.ni.destination",)
        if verb in _TO_PERSON:
            return ("particle.ni.target",)
        if verb in ("有る", "居る"):               # 庭に犬がいます: place of existence
            return ("existence.arimasu_imasu",)
        return opts
    if opts == DE:
        return ("particle.de.means",) if prev >= 0 and toks[prev].lemma in _VEHICLES else ("particle.de.location",)
    if t.surface == "から" and t.pos2 == "格助詞":
        return ("kara.made.time",) if _is_time(toks, prev) else ("particle.kara.origin",)
    if t.surface == "と" and t.pos2 == "格助詞":
        if _is_person(toks, prev):
            return ("particle.to.and", "particle.to.with") if nxt and _is_person(toks, i + 1) \
                else ("particle.to.with",)
        return ("particle.to.and",)
    if opts == NO:
        if prev >= 0 and (toks[prev].pos3 == "組織名" or toks[prev].lemma in _ORGS) \
                and _is_person(toks, i + 1):
            return ("no.affiliation",)                   # ABC銀行の鈴木さん
        if _is_person(toks, prev) or (prev >= 0 and toks[prev].pos1 == "代名詞"):
            return ("no.possession",)                    # 私の傘, 友達の家
        return ("no.modifier",)                          # 日本の車
    return opts


def _lemmas(toks, i, n):
    return [t.lemma for t in toks[i:i + n]]


def _verb_form(toks: list, i: int) -> Hit:
    """Classify the inflection that follows the verb at i."""
    v = toks[i]
    nxt = toks[i + 1] if i + 1 < len(toks) else None
    seq = _lemmas(toks, i + 1, 4)

    if seq[:4] == ["ます", "ず", "です", "た"]:
        return Hit(("verb.masendeshita",), "～ませんでした", i, i + 5, list(range(i + 1, i + 5)))
    if seq[:2] == ["ます", "ず"]:
        return Hit(("verb.masen",), "～ません", i, i + 3, [i + 1, i + 2])
    if seq[:2] == ["ます", "た"]:
        return Hit(("verb.mashita",), "～ました", i, i + 3, [i + 1, i + 2])
    if seq[:1] == ["ます"]:
        if nxt.cform.startswith("意志推量形"):
            return Hit(("verb.mashou",), "～ましょう", i, i + 2, [i + 1])
        return Hit(("verb.masu",), "～ます", i, i + 2, [i + 1])
    if seq[:1] == ["たい"]:
        return Hit(("verb.tai",), "～たい", i, i + 2, [i + 1])
    if seq[:1] == ["ない"] and nxt.pos1 == "助動詞":
        after = toks[i + 2] if i + 2 < len(toks) else None
        if after and after.pos2 == "接続助詞" and after.surface == "で":  # ～ないでください
            return Hit(("verb.nai",), "～ないで", i, i + 3, [i + 1, i + 2])
        return Hit(("verb.nai",), "ない-form", i, i + 2, [i + 1])
    if nxt and nxt.pos1 == "助詞" and nxt.pos2 == "接続助詞" and nxt.surface in ("て", "で"):
        return Hit(("verb.te",), "て-form", i, i + 2, [i + 1])
    if seq[:1] == ["た"]:
        return Hit(("casual.verb_past",), "plain past ～た", i, i + 2, [i + 1])
    if nxt and nxt.pos1 == "助動詞":
        return Hit((), f"verb + {nxt.surface} ({nxt.lemma})", i, i + 2, [i + 1])
    if v.cform.startswith(("終止形", "連体形")):
        return Hit(("verb.dictionary",), "dictionary form", i, i + 1)
    if v.cform.startswith("命令形"):
        return Hit((), f"imperative {v.surface}", i, i + 1)
    return Hit((), f"verb form {v.surface} ({v.cform})", i, i + 1)


def _copula_negative(toks: list, k: int) -> int:
    """If じゃ/では ありません starts at k, return its length, else 0."""
    t = toks[k]
    # じゃ／で as the copula, or で tagged as a particle (先生ではありません)
    if not ((t.lemma == "だ" and t.surface in ("じゃ", "で")) or (t.pos1 == "助詞" and t.surface == "で")):
        return 0
    j = k + 1
    if j < len(toks) and toks[j].surface == "は":  # では
        j += 1
    if _lemmas(toks, j, 3) == ["有る", "ます", "ず"]:
        return j + 3 - k
    return 0


def detect(toks: list) -> list:
    hits, used = [], set()

    def add(h: Hit):
        hits.append(h)
        used.update(h.function)

    for i, t in enumerate(toks):
        if i in used:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else None

        if t.pos1 == "動詞":
            if t.lemma == "下さる" and t.cform.startswith("命令形"):
                add(Hit(("request.kudasai",), "～ください", i, i + 1, [i]))
                continue
            # お + stem + します: お願いします is lesson-4 vocabulary; other
            # humble お～します forms are unmodeled
            if (i > 0 and toks[i - 1].pos1 == "接頭辞" and t.cform.startswith("連用形")
                    and nxt and nxt.lemma == "為る"):
                opts = ("request.onegaishimasu",) if t.lemma == "願う" else ()
                form = _verb_form(toks, i + 1)
                # お願いします is one learned phrase: 願い is grammar here, not the word 願う
                core = [i - 1, i, i + 1] if opts else [i - 1, i + 1]
                add(Hit(opts, f"お{t.surface}します", i - 1, form.j, core + form.function))
                continue
            if t.lemma in ("有る", "居る"):     # the verb is the grammar point: licensed by it, like ください
                add(Hit(("existence.arimasu_imasu",), "あります／います", i, i + 1, [i]))
            add(_verb_form(toks, i))

        elif t.pos1 == "形容詞" and t.lemma != "無い":
            seq = _lemmas(toks, i + 1, 3)
            if t.cform.startswith("語幹"):  # 美味しそう, 高すぎる
                tail = nxt.surface if nxt else ""
                add(Hit((), f"adjective stem + {tail}", i, i + 2, [i + 1] if nxt else []))
            elif t.cform == "連用形-促音便" and seq[:1] == ["た"]:
                add(Hit(("adj.past",), "adjective past ～かった", i, i + 2, [i + 1]))
            elif seq[:1] == ["無い"]:
                func = [i + 1]
                if _lemmas(toks, i + 2, 1) == ["た"]:
                    add(Hit(("adj.past",), "～くなかった", i, i + 3, [i + 1, i + 2]))
                    continue
                add(Hit(("adj.i.negative",), "～くないです", i, i + 2, func))
            elif nxt and nxt.surface in ("て",) and nxt.pos1 == "助詞":
                add(Hit(("verb.te",), "adjective て-form", i, i + 2, [i + 1]))
            elif nxt and nxt.pos1 in ("名詞", "代名詞"):
                add(Hit(("adj.i.attributive",), "い-adjective + noun", i, i + 1))
            else:
                add(Hit(("adj.i.predicate",), "い-adjective predicate", i, i + 1))

        elif t.pos1 == "形状詞" and t.pos2 == "助動詞語幹":  # ～そう／～よう／～みたい
            add(Hit((), f"～{t.surface}", i, i + 1, [i]))

        elif t.pos1 == "形状詞" and nxt:
            n = _copula_negative(toks, i + 1)
            if n:
                add(Hit(("adj.na.negative",), "な-adjective じゃありません", i, i + 1 + n,
                        list(range(i + 1, i + 1 + n))))
            elif nxt.lemma == "だ" and nxt.surface == "な":
                add(Hit(("adj.na.attributive",), "な-adjective + な + noun", i, i + 2, [i + 1]))
            elif _lemmas(toks, i + 1, 2) == ["です", "た"]:
                add(Hit(("adj.past",), "な-adjective でした", i, i + 3, [i + 1, i + 2]))
            elif nxt.lemma == "です":
                add(Hit(("adj.na.predicate",), "な-adjective です", i, i + 2, [i + 1]))
            elif nxt.lemma == "だ":
                add(Hit(("casual.copula",), "plain だ", i, i + 2, [i + 1]))

        elif t.pos1 == "助動詞":
            n = _copula_negative(toks, i)
            if n:
                add(Hit(("copula.desu.negative",), "N じゃありません", i, i + n, list(range(i, i + n))))
            elif t.lemma == "です" and _lemmas(toks, i + 1, 1) == ["た"]:
                add(Hit(("copula.past",), "N でした", i, i + 2, [i, i + 1]))
            elif t.lemma == "です" and t.cform.startswith("意志推量形"):
                add(Hit((), "でしょう", i, i + 1, [i]))
            elif t.lemma == "です":
                add(Hit(("copula.desu",), "N です", i, i + 1, [i]))
            elif t.lemma == "だ" and t.surface == "な" and i > 0 and toks[i - 1].pos3 == "形状詞可能":
                # 便利なかばん: UniDic tags 便利 as a noun usable as a な-adjective
                add(Hit(("adj.na.attributive",), "な-adjective + な + noun", i - 1, i + 1, [i]))
            elif t.lemma == "だ":
                add(Hit(("casual.copula",), "plain だ", i, i + 1, [i]))
            else:
                add(Hit((), f"auxiliary {t.surface} ({t.lemma})", i, i + 1, [i]))

        elif t.pos1 == "助詞" and _copula_negative(toks, i):   # N では ありません
            n = _copula_negative(toks, i)
            add(Hit(("copula.desu.negative",), "N ではありません", i, i + n, list(range(i, i + n))))

        elif t.pos1 == "助詞":
            opts = _PARTICLES.get((t.pos2, t.surface))
            if opts is None:
                add(Hit((), f"particle {t.surface}", i, i + 1, [i]))
            else:
                add(Hit(_particle_options(toks, i, opts), f"particle {t.surface}", i, i + 1, [i]))
    return hits
