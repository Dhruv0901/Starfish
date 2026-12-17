"""Collect independent reviews without turning manufacturer evidence into retailer listings."""
import argparse
import datetime
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from .retrieval import _ID, load_catalogue
from .retrieval_au import load_batch, squash
from .retrieval_au_stage import LOCAL, OWNERS, _save, coverage, jsonl, sha


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def record_key(row):
    return row["worker"], row["row"]


def wave_rows(folder):
    """Verify immutable assignment and source links before joining the review by file and line."""
    inputs, assignments, blockers = {}, {}, {}
    expected = {c["id"]: c for c in load_catalogue()}
    for worker, categories in OWNERS.items():
        tasks = json.loads((folder / f"{worker}.assignment.json").read_text(encoding="utf-8"))
        assigned = [c["id"] for c in tasks]
        if sorted(assigned) != sorted(cid for cid, c in expected.items() if c["category"] in categories):
            raise ValueError(f"{worker} assignment mismatch")
        assignments[worker] = assigned
        summary = folder / f"{worker}.summary.json"
        blockers[worker] = json.loads(summary.read_text(encoding="utf-8")).get("blockers", []) if summary.exists() else []
        source = folder / f"{worker}.jsonl"
        if not source.exists():
            continue
        for line, row in enumerate(read(source), 1):
            if row["worker"] != worker or row["concept_id"] not in assigned:
                raise ValueError(f"ownership mismatch at {worker}:{line}")
            inputs[worker, line] = row
    decisions = {}
    review = folder / "review.jsonl"
    for r in read(review) if review.exists() else []:
        key = record_key(r)
        if key not in inputs or key in decisions or inputs[key]["source_url"] != r["source_url"]:
            raise ValueError(f"duplicate or mismatched review: {key}")
        if r["decision"] not in {"accepted", "needs-review", "duplicate", "rejected"} or not r["reason"].strip():
            raise ValueError(f"invalid decision: {key}")
        decisions[key] = r
    corrections = folder / "corrections.jsonl"
    for r in read(corrections) if corrections.exists() else []:
        key = record_key(r)
        prev = decisions[key]
        if (r["key"] != prev["key"] or r["source_url"] != prev.get("alternate_source_url")
                or not prev.get("eligible_for_acceptance")):
            raise ValueError(f"unreviewed correction: {key}")
        decisions[key] = r
    return inputs, decisions, assignments, blockers


def _identity(concept, brand, line, variant, name):
    # Some manufacturers name the product without a distinct line. Keep its observed title then.
    return concept, squash(brand), squash(line or name), squash(variant or "")


def collect(folders, retail):
    approved, held, waves = {}, [], []
    identities = {_identity(p["concept"], p["brand"], p["line"], p["variant"], p["name"]): p["id"] for p in retail}
    known = {p["id"] for p in retail}
    concepts = {p["concept"] for p in retail}
    for folder in folders:
        inputs, decisions, assignments, blockers = wave_rows(folder)
        counts, new, submitted, worker_yield = Counter(), set(), set(), Counter()
        previous = len(concepts)
        for ref, row in inputs.items():
            r = decisions.get(ref, {})
            key = r.get("key")
            worker, line = ref
            submitted.add(key or ref)
            decision = r.get("decision", "pending")
            reason = r.get("reason", "no independent review")
            if decision == "accepted":
                url = urlsplit(r["source_url"])
                observed = datetime.date.fromisoformat(row["observed_on"])
                identity = _identity(row["concept_id"], row["brand"], row["line"], row["variant"], row["title"])
                if (not key or not _ID.fullmatch(key) or not row["brand"] or not row["title"] or not reason
                        or url.scheme != "https" or not url.hostname or url.username or url.password
                        or observed > datetime.date.today() + datetime.timedelta(days=1)
                        or row["source_kind"] != "manufacturer" or row["retailer"] or row["retailer_item_id"]
                        or row.get("claims") or row.get("rechecked_on")
                        or row.get("gtin") is not None and not isinstance(row["gtin"], str)):
                    raise ValueError(f"invalid manufacturer review at {ref}")
                if key in known or identities.get(identity, key) != key:
                    decision, reason = "duplicate", "identity already present"
                elif key in approved and (approved[key]["concept_id"] != row["concept_id"]
                                          or any(squash(approved[key][k] or "") != squash(row[k] or "")
                                                 for k in ("brand", "line", "variant"))):
                    raise ValueError(f"conflicting reviewed key: {key}")
                else:
                    if key not in approved:
                        worker_yield[worker] += 1
                        new.add(key)
                        approved[key] = {"id": key, "brand": row["brand"], "concept_id": row["concept_id"],
                                         "line": row["line"], "variant": row["variant"], "observations": []}
                    identities[identity] = key
                    concepts.add(row["concept_id"])
                    approved[key]["observations"].append(
                        dict(title=row["title"], pack=row["pack"], url=r["source_url"], date=row["observed_on"],
                             wave=folder.name, worker=worker, row=line))
            counts[decision] += 1
            if decision != "accepted":
                held.append(dict(wave=folder.name, worker=worker, row=line, decision=decision, reason=reason))
        known.update(new)
        start = float((folder / "start").read_text()) if (folder / "start").exists() else None
        end = float((folder / "end").read_text()) if (folder / "end").exists() else None
        elapsed = round(end - start, 1) if start and end and end > start else None
        waves.append(dict(wave=folder.name, workers=len({ref[0] for ref in inputs}), mode="parallel",
                          scope="Australian manufacturer observations only", assigned=assignments, submitted=len(inputs),
                          candidates=len(submitted), decisions=counts, added=len(new), by_worker=worker_yield,
                          new_concepts=len(concepts) - previous, elapsed_seconds=elapsed, blockers=blockers,
                          per_hour=round(len(new) * 3600 / elapsed, 2) if elapsed else None,
                          accepted_per_row=round(len(new) / len(inputs), 4) if inputs else None,
                          remaining_workers=[w for w in OWNERS if not (folder / f"{w}.jsonl").exists()],
                          unreviewed=counts["pending"],
                          files={p.name: sha(p) for p in sorted(folder.iterdir()) if p.is_file()}))
    catalogue = load_catalogue()
    grouped = Counter(p["concept_id"] for p in approved.values())
    combined = coverage(retail, catalogue)
    categories = combined["by_category"]
    for category, entry in categories.items():
        ids = {c["id"] for c in catalogue if c["category"] == category}
        entry["manufacturer_only"] = sum(grouped[cid] for cid in ids)
        entry["all_variants"] = entry["variants"] + entry["manufacturer_only"]
        entry["all_covered"] = len(ids & concepts)
    return list(approved.values()), held, dict(
        version=1, waves=waves, retailer=coverage(retail, catalogue), by_category=categories,
        without_pack=sum(all(not o["pack"] for o in p["observations"]) for p in approved.values()),
        manufacturer_only=len(approved), observed_variants=len(known), total_concepts_covered=len(concepts),
        missing_concepts=sorted({c["id"] for c in load_catalogue()} - concepts),
        to_500=max(0, 500 - len(known)), to_750=max(0, 750 - len(known)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("waves", nargs="+", type=Path)
    parser.add_argument("--batch", type=Path, action="append", default=[])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.out.resolve().is_relative_to(LOCAL.resolve()):
        parser.error("keep evidence in .starfish-local")
    products = load_batch() + [p for f in args.batch for p in load_batch(f)]
    accepted, held, manifest = collect(args.waves, products)
    _save(args.out / "manufacturer-products.jsonl", jsonl(accepted))
    _save(args.out / "review-queue.jsonl", jsonl(held))
    _save(args.out / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({k: v for k, v in manifest.items() if k not in ("waves", "retailer", "by_category")}))


if __name__ == "__main__":
    main()
