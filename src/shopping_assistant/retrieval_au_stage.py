"""Local AU staging. This module reads supplied files only. It never connects to a retailer or a DB."""
import argparse
import datetime
import hashlib
import json
import re
import tomllib
from collections import Counter
from pathlib import Path

from . import ROOT
from .retrieval import load_catalogue
from .retrieval_au import LISTINGS_PATH, load_batch, squash, validate_batch

LOCAL = ROOT / ".starfish-local"
OWNERS = {
    "A": {"Dairy & alternatives", "Fresh produce", "Bakery", "Meat, deli & seafood"},
    "B": {"Grains, pulses & tins", "Cooking & baking", "Sauces & seasonings", "Breakfast & spreads"},
    "C": {"Frozen", "Snacks & dips", "Drinks"},
    "D": {"Household", "Personal care", "Baby", "Pets"},
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _save(path, content):
    """A wave may resume, but earlier snapshots must remain reproducible."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            raise ValueError(f"existing file differs: {path.name}. Use a fresh output directory")
        return
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def jsonl(records):
    return "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in records)


def _table(lines):
    return [[s.strip() for s in line.strip("|").split("|")] for line in lines if line.startswith("|")][2:]


def pilot(path):
    """Parse observations as data, without ever executing code in the brief."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    begin, end = (lines.index(f"<!-- {mark} STARFISH AU 321 -->") for mark in ("BEGIN", "END"))
    rows = []
    for pid, concept, brand, line, variant, title, pack, item in _table(lines[begin + 1:end]):
        match = re.fullmatch(r"\[([0-9]+)\]\((https://www\.coles\.com\.au/product/[^)\s]+)\)", item)
        if not match:
            raise ValueError(f"invalid evidence link for {pid}")
        rows.append(dict(product_id=pid, concept_id=concept, brand=brand, title=title, pack=pack, gtin=None,
                         line=None if line == "-" else line, variant=None if variant == "-" else variant,
                         retailer="coles", retailer_item_id=match[1], source_url=match[2], source_kind="supplied",
                         observed_on="2026-12-14", rechecked_on=None, worker="pilot", mapping_inferred=True,
                         claims=["lactose free"] if "lactose free" in title.casefold() else [],
                         review_state="accepted"))
    held = [dict(concept_id=cid, title=title, pack=pack, source=source, review_state="needs-review",
                 reason="Appendix B lacks a confirmed page") for cid, title, pack, source in _table(lines[end + 1:])]
    if (len(rows), len(held)) != (41, 6):
        raise ValueError("expected 41 supplied rows and six quarantined leads")
    return rows, held


def _listing(r):
    if r["review_state"] != "accepted" or r["source_kind"] not in ("supplied", "authorised_export"):
        raise ValueError("requires reviewed retailer evidence")
    if r.get("gtin") is not None and not isinstance(r["gtin"], str):
        raise ValueError("gtin must be text")
    listing = dict(retailer=r["retailer"], item_id=r["retailer_item_id"], title=r["title"],
                   pack=r["pack"], url=r["source_url"], supplied_on=datetime.date.fromisoformat(r["observed_on"]))
    if r.get("rechecked_on"):
        # Require the reviewed record in addition to the date. It must cover this exact observation.
        facts = {k: listing[k] for k in ("retailer", "item_id", "title", "pack", "url")}
        if r.get("recheck_evidence") != facts:
            raise ValueError("recheck evidence differs from observation")
        listing["rechecked_on"] = datetime.date.fromisoformat(r["rechecked_on"])
    return listing


def prepare(rows, existing, concepts):
    """Group packs by stable variant. Keep every conflict out of the proposed file."""
    products, decisions = {}, []
    ids = {p["id"]: p for p in existing}
    keys = {tuple(squash(p.get(k) or "") for k in ("brand", "line", "variant")): p["id"] for p in existing}
    names = {squash(p["name"]): p["id"] for p in existing}
    items = {(s["retailer"], s["item_id"]): p["id"] for p in existing for s in p["listings"]}
    seen = {}
    for i, r in enumerate(rows, 1):
        result = {"row": i, "decision": "rejected"}
        decisions.append(result)
        try:
            if not isinstance(r, dict):
                raise ValueError("expected an object")
            result["key"] = r.get("retailer_item_id")
            if r.get("source_kind") == "manufacturer":
                result.update(decision="product-only", reason="no retailer evidence")
                continue
            s = _listing(r)
            pid = r["product_id"]
            p = dict(id=pid, concept=r["concept_id"], brand=r["brand"], line=r.get("line"),
                     variant=r.get("variant"), name=r.get("display_name", r["title"]),
                     aliases=r.get("aliases", []), claims=r["claims"])
            validate_batch([p | {"listings": [s]}])
            if p["concept"] not in concepts:
                raise ValueError("unknown concept")
            key = tuple(squash(p[k] or "") for k in ("brand", "line", "variant"))
            item = s["retailer"], s["item_id"]
            if item in seen:
                if seen[item] == (p, s):
                    result.update(decision="duplicate", reason="identical observation")
                    continue
                raise ValueError("conflict: different observations for one item")
            if keys.get(key, pid) != pid or names.get(squash(p["name"]), pid) != pid or items.get(item, pid) != pid:
                raise ValueError("conflict: existing identity, name or pack owner")
            if pid in ids and (ids[pid]["concept"] != p["concept"] or
                               tuple(squash(ids[pid].get(k) or "") for k in ("brand", "line", "variant")) != key):
                raise ValueError("conflict: changed identity or concept")
            if pid in products and any(products[pid][k] != p[k] for k in p):
                raise ValueError("conflict: inconsistent product metadata. Supply a common supported display_name")
            products.setdefault(pid, p | {"listings": []})["listings"].append(s)
            keys[key], names[squash(p["name"])], items[item], seen[item] = pid, pid, pid, (p, s)
            result.update(decision="update" if item in {(x["retailer"], x["item_id"])
                          for x in ids.get(pid, {}).get("listings", [])} else "insert", product_id=pid)
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            result.update(decision="conflict" if str(exc).startswith("conflict") else "rejected", reason=str(exc))
    return list(products.values()), decisions


def _toml(products):
    def fields(values):
        for k, v in values.items():
            if v is not None:
                value = v.isoformat() if type(v) is datetime.date else json.dumps(v, ensure_ascii=False)
                yield f"{k} = {value}"
    lines = ["# Starfish approved AU batch v1"]
    for p in products:
        lines += ["", "[[products]]", *fields({k: v for k, v in p.items() if k != "listings"})]
        for s in p["listings"]:
            lines += ["[[products.listings]]", *fields(s)]
    return "\n".join(lines) + "\n"


def coverage(products, concepts):
    categories = {p["id"]: p["category"] for p in concepts}
    counts = Counter(p["concept"] for p in products)
    by_category = {}
    for cat in sorted(set(categories.values())):
        cids = {cid for cid, category in categories.items() if category == cat}
        by_category[cat] = dict(covered=len(cids & counts.keys()), total=len(cids),
                                variants=sum(counts[cid] for cid in cids))
    packs = [s for p in products for s in p["listings"]]
    return dict(variants=len(products), listings=len(packs), concepts=len(counts), total_concepts=len(categories),
                own_brand=sum(squash(p["brand"]) == "coles" for p in products),
                rechecked=sum(bool(s.get("rechecked_on")) for s in packs), by_category=by_category)


def queue(path, products, concepts):
    """Every concept has exactly one worker, sorted by count then ID."""
    jobs = {key: [] for key in OWNERS}
    counts = Counter(p["concept"] for p in products)
    for c in concepts:
        (owner,) = [worker for worker, categories in OWNERS.items() if c["category"] in categories]
        jobs[owner].append({k: c[k] for k in ("id", "name", "aliases")} | {"count": counts[c["id"]]})
    if len(set(c["id"] for group in jobs.values() for c in group)) != 150:
        raise ValueError("expected 150 unique concept assignments")
    _save(path / "known.json", json.dumps(products, default=str))
    for worker, group in jobs.items():
        ordered = sorted(group, key=lambda c: (c["count"], c["id"]))
        _save(path / f"{worker}.assignment.json", json.dumps(ordered, indent=1))
    return {key: len(group) for key, group in jobs.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["pilot", "prepare", "queue"])
    parser.add_argument("--file", type=Path, action="append", default=[], help="brief, JSONL shard(s), or queue TOML")
    parser.add_argument("--out", type=Path, required=True, help="new private directory")
    args = parser.parse_args(argv)
    target = args.out.resolve()
    if not target.is_relative_to(LOCAL.resolve()):
        parser.error("use an output directory under .starfish-local")
    starter, concepts = load_batch(), load_catalogue()
    if args.action == "queue":
        more = [p for file in args.file for p in load_batch(file)]
        print(json.dumps(queue(target, starter + more, concepts)))
        return 0
    if not args.file:
        parser.error("--file is required")
    held = []
    if args.action == "pilot":
        if len(args.file) != 1:
            parser.error("pilot needs the supplied brief")
        rows, held = pilot(args.file[0])
    else:
        rows = [json.loads(line) for f in args.file for line in f.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    batch, decisions = prepare(rows, starter, {p["id"] for p in concepts})
    _save(target / "candidates.jsonl", jsonl(rows))
    _save(target / "decisions.jsonl", jsonl(decisions))
    _save(target / "held.jsonl", jsonl(held))
    counts = Counter(d["decision"] for d in decisions)
    report = dict(version=1, sources=[sha(f) for f in args.file], starter=sha(LISTINGS_PATH),
                  counts=counts, held=len(held), approved=False)
    if batch and not (counts["conflict"] or counts["rejected"]):
        text = _toml(batch)
        verified = validate_batch(tomllib.loads(text)["products"])
        if args.action == "pilot":
            combined = validate_batch(tomllib.loads(LISTINGS_PATH.read_text(encoding="utf-8"))["products"] + batch)
            report["coverage"] = coverage(combined, concepts)
            if tuple(report["coverage"][k] for k in ("variants", "listings", "concepts")) != (52, 53, 28):
                raise ValueError("unexpected pilot totals")
        _save(target / "approved.toml", text)
        report.update(batch=sha(target / "approved.toml"), variants_in_batch=len(verified), approved=True)
    _save(target / "manifest.json", json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    return 0 if report["approved"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
