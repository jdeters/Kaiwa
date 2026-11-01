"""Dev tools: python -m server.fluency scenes N  (generate N scenes and report),
python -m server.fluency stats  (generation health from the log)."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor

from .. import db, llm


def main():
    llm.load_env()
    ap = argparse.ArgumentParser(prog="python -m server.fluency")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scenes", help="generate scenes and print them")
    s.add_argument("n", type=int)
    s.add_argument("--workers", type=int, default=4)
    sub.add_parser("stats", help="generation health: first-pass rate, drafts, fallbacks")
    args = ap.parse_args()
    db.init()
    if args.cmd == "scenes":
        from . import service
        settings = db.get_profile()["settings"]
        client, model = llm.client(settings), llm.model(settings)
        with ThreadPoolExecutor(args.workers) as pool:
            for sc in pool.map(lambda _: service.make_scene(client, model), range(args.n)):
                if not sc:
                    print("\n✗ no scene")
                    continue
                print(f"\n# {sc.get('title')} [{sc['status']}] — {sc['setting']}; missed: {sc.get('missed')}")
                for line in sc["lines"]:
                    print(f"  {line['speaker']}: {line['japanese']}")
    for kind in ("scene", "tasks", "exchange"):    # scenes, their session tasks, exchange replies (R6)
        print("\n" + json.dumps(db.generation_stats(kind), indent=1))
    glosses = db.gloss_events()
    print(f"gloss lookups during practice (validation bug reports): {len(glosses)}"
          + "".join(f"\n  「{g['token']}」 session {g['session_id']}" for g in glosses[:10]))


if __name__ == "__main__":
    main()
