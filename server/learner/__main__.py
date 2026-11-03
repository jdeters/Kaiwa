"""Learner-model command line.

  python -m server.learner build                 import from Anki → data/learner_profile.json
  python -m server.learner export-deck NAME      save a deck to data/decks/
  python -m server.learner check "文"            validate a sentence against the profile
"""
import argparse
import os
import re
import sys

from .. import llm


def cmd_build(args):
    from . import anki, profile
    try:
        snap = profile.build(profile.load_config())
    except anki.AnkiError as e:
        sys.exit(f"error: {e}")
    profile.save(snap)
    words = [w for w in snap["words"] if not w["lemma"].startswith("reading:")]
    from .service import _lesson_ranges
    books = ", ".join(f"{book} lessons {_lesson_ranges(ls)}" for book, ls in snap["textbooks"].items() if ls)
    print(f"{books or 'no textbook lessons'} · {len(snap['grammar'])} grammar concepts · "
          f"{len(words)} words · {len(snap['phrases'])} phrases · notes per deck {snap['stats']}")
    print(f"→ {profile.SNAPSHOT_PATH}")
    from . import service
    for gap in service.reading_gaps(profile.Profile(snap)):
        print(f"  reading check: {gap}")


def cmd_export_deck(args):
    """Save a deck's cards to data/decks/, so the deck can be deleted from Anki."""
    from . import anki, profile
    name = re.sub(r"[^a-z0-9]+", "-", args.deck.lower()).strip("-")
    path = os.path.join(profile.DATA, "decks", f"{name}.json")
    try:
        n = profile.export_deck(args.deck, path)
    except anki.AnkiError as e:
        sys.exit(f"error: {e}")
    print(f"{n} notes → {path}")
    print(f'In data/learner.yaml, add to the "{args.deck}" source:  file: {os.path.relpath(path, profile.ROOT)}')


def cmd_check(args):
    from . import display, validator
    from .profile import Profile
    p = Profile.load()
    for text in args.text:
        r = validator.validate(text, p)
        print(("✓ " if r.ok else "✗ ") + text + "   →  " + display.render(text, p).display)
        for v in r.violations:
            print(f"    {v}")
        if r.proper_nouns:
            print(f"    names: {', '.join(r.proper_nouns)}")


def main():
    llm.load_env()
    ap = argparse.ArgumentParser(prog="python -m server.learner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(fn=cmd_build)
    x = sub.add_parser("export-deck", help="save a deck to data/decks/ (to read it without Anki)")
    x.add_argument("deck")
    x.set_defaults(fn=cmd_export_deck)
    c = sub.add_parser("check")
    c.add_argument("text", nargs="+")
    c.set_defaults(fn=cmd_check)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
