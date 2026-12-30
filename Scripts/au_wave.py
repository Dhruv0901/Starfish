"""Start the next private wave from the starter, approved batches and reviewed product-only evidence."""
import argparse
import json
import re
import time

from shopping_assistant.retrieval import load_catalogue
from shopping_assistant.retrieval_au import load_batch
from shopping_assistant.retrieval_au_research import read
from shopping_assistant.retrieval_au_stage import LOCAL, _save, queue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wave", help="new short wave ID, e.g. w6")
    parser.add_argument("--batch", action="append", default=[], help="approved TOML under .starfish-local")
    parser.add_argument("--reviewed", help="previous product-only JSONL under .starfish-local")
    args = parser.parse_args()
    if not re.fullmatch(r"w[1-9][0-9]*", args.wave):
        parser.error("expected a wave ID like w6")
    out = LOCAL / "research" / args.wave
    if out.exists():
        parser.error("wave already exists. Resume its assignments in place or choose another ID")
    products = load_batch()
    for batch in args.batch:
        products.extend(load_batch(LOCAL / batch))
    if args.reviewed:
        for p in read(LOCAL / args.reviewed):
            products.append(dict(id=p["id"], brand=p["brand"], name=p["observations"][0]["title"],
                                 line=p["line"], variant=p["variant"], concept=p["concept_id"], listings=[]))
    if len({p["id"] for p in products}) != len(products):
        parser.error("duplicate identity in starting material")
    counts = queue(out, products, load_catalogue())
    _save(out / "start", str(time.time()))
    print(json.dumps({"wave": args.wave, "assigned": counts, "known": len(products)}))


if __name__ == "__main__":
    main()
