"""Dev tools for the content stock:
  python -m server.fluency refill   generate and validate content now, and report
  python -m server.fluency stock    what's in stock: passages and warm-up sentences
  python -m server.fluency stats    generation health from the log"""
import argparse
import json

from .. import db, llm


def main():
    llm.load_env()
    ap = argparse.ArgumentParser(prog="python -m server.fluency")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("refill", help="top up the stock now (calls Claude)")
    sub.add_parser("stock", help="list the passages and sentences in stock")
    sub.add_parser("stats", help="generation health: first-pass rate, drafts, failures")
    args = ap.parse_args()
    db.init()
    from . import service
    if args.cmd == "refill":
        settings = db.get_profile()["settings"]
        print(json.dumps(service.refill(llm.client(settings), llm.model(settings)), ensure_ascii=False, indent=1))
    if args.cmd in ("refill", "stock"):
        for p in db.unused_passages("daily"):
            print(f"\n# {p['title']}  ({', '.join(p['items'])})")
            for line in p["lines"]:
                print(f"  {line['japanese']}   {line['english']}")
        rows = db.sentences()
        print(f"\n{len(rows)} warm-up sentences for {len({r['item_id'] for r in rows})} items "
              f"({sum(1 for r in rows if r['source'] == 'deck')} from your deck)")
        for r in rows[:12]:
            print(f"  [{r['item_id']}] {r['japanese']}   {r['english']}")
    for kind in ("passage", "sentences"):
        print("\n" + json.dumps(db.generation_stats(kind)))


if __name__ == "__main__":
    main()
