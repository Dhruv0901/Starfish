"""Compare default AU search with three forced modes on a verified frozen local snapshot.

Use absolute imports so the same driver can also be run with the original checkout on PYTHONPATH.
"""
import argparse
import hashlib
import json
import statistics
import subprocess
import time
import tomllib
from collections import defaultdict
from pathlib import Path

<<<<<<< HEAD
from shopping_assistant import ROOT
=======
from shopping_assistant import INPUTS, ROOT
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant.retrieval import CATALOGUE_PATH, MODES, connect, load_catalogue, load_model
from shopping_assistant.retrieval_au import BRANDED_VERSION, LISTINGS_PATH, search_au, validate_batch
from shopping_assistant.retrieval_bench import environment, percentile

<<<<<<< HEAD
BENCHMARK_PATH = ROOT / "data" / "au-benchmark.toml"
REGRESSIONS = Path(__file__).resolve().parents[2] / "data" / "au-regressions.jsonl"
=======
BENCHMARK_PATH = INPUTS / "au-benchmark.toml"
REGRESSIONS = INPUTS / "au-regressions.jsonl"
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
TOP = 6
METHODS = ("default", *MODES)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def read_cases(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def load_cases(path=BENCHMARK_PATH, *, extra=(), blind=None):
    """Overrides only apply to the chosen snapshot. Preserve the original labels on disk."""
    sets = tomllib.loads(path.read_text(encoding="utf-8"))
    sets["regressions"] = read_cases(REGRESSIONS)
    for i, labels in enumerate(extra, 1):
        cases = read_cases(labels)
        overrides = {c["query"] for c in cases}
        sets = {k: [c for c in v if c["query"] not in overrides] for k, v in sets.items()}
        sets[f"extension_{i}"] = cases
    if blind:
        sets["synthetic"] = read_cases(blind)
    return sets


def snapshot_rows(name, products, catalogue, has_extra):
    """The complete, normalised snapshot. Shared by dry run, load and scoring."""
    if ((name == "s0" and has_extra) or (name == "s1" and len(products) != 52)
            or (name == "s2" and not has_extra)):
        raise ValueError(f"incorrect batch selection for {name}")
    if missing := {p["concept"] for p in products} - {c["id"] for c in catalogue}:
        raise ValueError(f"unknown concept IDs: {sorted(missing)}")
    branded = sorted((p["id"], p["concept"], p["brand"], p["line"], p["variant"], p["name"], p["aliases"], p["claims"])
                     for p in products)
    packs = sorted((s["retailer"], s["item_id"], p["id"], s["title"], s["quantity"], s["unit"], s["url"],
                    s["supplied_on"], s["rechecked_on"]) for p in products for s in p["listings"])
    concepts = sorted((p["id"], p["name"], p["category"], p["subcategory"], p["description"], p["aliases"],
                       p["uses"], p.get("attributes", {}), p["pack_size"]) for p in catalogue)
    return concepts, branded, packs


def stored_rows(conn):
    return [conn.execute(sql).fetchall() for sql in (
        "SELECT id,name,category,subcategory,description,aliases,uses,attributes,pack_size FROM products ORDER BY id",
        "SELECT id,concept_id,brand,line,variant,name,aliases,claims FROM branded_products ORDER BY id",
        "SELECT retailer,retailer_item_id,product_id,title,pack_quantity,pack_unit,source_url,supplied_on,rechecked_on "
        "FROM listings ORDER BY 1,2")]


def verify_snapshot(conn, name, batches):
    """Check the complete database against the selected batches. Reject extra rows left by previous imports."""
    files = [LISTINGS_PATH, *batches]
    products = validate_batch([p for f in files for p in tomllib.loads(f.read_text(encoding="utf-8"))["products"]])
    expected = snapshot_rows(name, products, load_catalogue(), bool(batches))
    actual = stored_rows(conn)
    if any(sorted(a) != e for a, e in zip(actual, expected)):
        raise ValueError(f"database differs from {name}. Use a separate database for each frozen snapshot")
    return {"name": name, "sha256": digest(expected), "variants": len(products), "listings": len(expected[2]),
            "covered_concepts": len({p["concept"] for p in products}),
            "files": [{"name": f.name, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()} for f in [CATALOGUE_PATH, *files]]}, {
                p["id"]: {s["item_id"] for s in p["listings"]} for p in products}


def check_labels(sets, known):
    for group, cases in sets.items():
        if len({c["query"] for c in cases}) != len(cases):
            raise ValueError(f"duplicate query in {group}")
        for c in cases:
            allowed, denied = set(c.get("expected", [])), set(c.get("forbidden", []))
            if (allowed & denied or (allowed | denied) - known.keys()
                    or (c.get("exact") and c["exact"] not in allowed)
                    or (c.get("listing") and c["listing"] not in known.get(c.get("exact"), set()))):
                raise ValueError(f"inconsistent labels in {group}: {c['query']!r}")


def signature(out):
    return [out["status"], out["concept"], [
        [r["rank"], r["product_id"], [s["retailer_item_id"] for s in r["listings"]]] for r in out["results"]]]


def score(case, out):
    status, concept, results = signature(out)
    ids = [r[1] for r in results]
    allowed = set(case.get("expected", []))
    absent = not allowed and not case.get("broad")
    packs = {pid: items for _, pid, items in results}
    listing = case.get("listing")
    exact = case.get("exact")
    rank = next((i for i, pid in enumerate(ids, 1) if pid in allowed), None)
    top = ids[:1] == [exact] if exact else None
    pack = bool(ids and results[0][2] == [listing]) if listing else None
    duplicate = len(ids) != len(packs) or any(len(set(pack_ids)) != len(pack_ids) for pack_ids in packs.values())
    wrong = [] if case.get("broad") else sorted(set(ids) - allowed)
    forbidden = sorted(set(ids) & set(case.get("forbidden", [])))
    exclusion = ("exclusion" in case.get("tags", []) or
                 ("tags" not in case and bool(case.get("forbidden")) and
                  any(t in case["query"].casefold() for t in ("without", "not ", "anything but", "except"))))
    status_ok = not case.get("statuses") or status in case["statuses"]
    false_exact = status == "exact" and (not top or len(ids) != 1 or pack is False or bool(wrong) or not status_ok)
    missing = bool(case.get("require_all") and allowed - set(ids))
    grouped = all(packs.get(pid) == values for pid, values in case.get("groups", {}).items())
    ok = (status_ok and not wrong and not forbidden and not false_exact and not duplicate and not missing and grouped
          and (not allowed or rank is not None) and top is not False and pack is not False
          and (not case.get("concept") or (concept or {}).get("id") == case["concept"]))
    return dict(ok=ok, ids=ids, packs=packs, rank=rank, top1=top, correct_pack=pack, answerable=bool(allowed),
                wrong_extras=wrong if allowed else [], excluded=forbidden, exclusion=exclusion, absent=bool(absent),
                false_positive=bool(absent and ids), exact_claim=status == "exact", false_exact=false_exact,
                duplicate=duplicate, status_ok=status_ok, group_ok=grouped)


def summarise(rows):
    positive = [r for r in rows if r["answerable"]]
    return dict(requests=len(rows), passed=sum(bool(r["ok"]) for r in rows),
                top1=sum(r["top1"] is True for r in rows), top1_of=sum(r["top1"] is not None for r in rows),
                hits=sum(bool(r["rank"]) for r in positive), answerable=len(positive),
                mrr_at_6=round(sum(1 / r["rank"] for r in positive if r["rank"]) / len(positive), 4) if positive else None,
                exact_claims=sum(r["exact_claim"] for r in rows), false_exact=sum(r["false_exact"] for r in rows),
                false_positives=sum(r["false_positive"] for r in rows), absent=sum(r["absent"] for r in rows),
                absent_exact=sum(r["false_exact"] and r["absent"] for r in rows),
                exclusions=sum(r["exclusion"] for r in rows),
                violations=sum(bool(r["excluded"]) and r["exclusion"] for r in rows),
                bad_extras=sum(len(r["wrong_extras"]) for r in rows),
                pack_ok=sum(r["correct_pack"] is True for r in rows), pack_of=sum(r["correct_pack"] is not None for r in rows),
                duplicates=sum(r["duplicate"] for r in rows))


def latency(values):
    return {"median": round(statistics.median(values), 3), "p95": round(percentile(values, 95), 3), "samples": len(values)}


def _measure(conn, queries, method, passes):
    kwargs = {} if method == "default" else {"mode": method, "fast": False}
    rows = []
    samples = defaultdict(lambda: defaultdict(list))
    for group, case in queries:
        t = time.perf_counter()
        result = search_au(conn, case["query"], **kwargs)
        wall_ms = (time.perf_counter() - t) * 1000
        rows.append(dict(group=group, case=case, public=signature(result), first_ms=round(wall_ms, 3),
                         score=score(case, result), samples=[]))
    for _ in range(passes):
        for row in rows:
            out = search_au(conn, row["case"]["query"], debug=True, **kwargs)
            if signature(out) != row["public"]:
                raise RuntimeError(f"unstable IDs, packs, ranks or status in {method}: {row['case']['query']}")
            route = out.get("route", "direct" if out["fast_path"] else out["mode"])
            if row.setdefault("route", route) != route:
                raise RuntimeError("unstable route")
            timings = out.pop("timings_ms")
            row["samples"].append(timings)
            row.setdefault("debug", out)
            for key, value in timings.items():
                samples[route][key].append(value)
                samples["all"][key].append(value)
    groups = {group: summarise([r["score"] for r in rows if r["group"] == group])
              for group in dict.fromkeys(g for g, _ in queries)}
    groups["regression_total"] = summarise([r["score"] for r in rows if r["group"] != "synthetic"])
    groups["all"] = summarise([r["score"] for r in rows])
    return {"quality": groups, "first_request_ms": rows[0]["first_ms"], "rows": rows,
            "timings_ms": {k: {stage: latency(v) for stage, v in stages.items()} for k, stages in samples.items()}}


def run(passes=5, *, snapshot="s0", batches=(), extra=(), blind=None):
    if passes < 5:
        raise ValueError("at least five timed passes required")
    groups = load_cases(extra=extra, blind=blind)
    queries = [(g, c) for g, cases in groups.items() for c in cases]
    with connect() as conn:
        manifest, known = verify_snapshot(conn, snapshot, batches)
        check_labels(groups, known)
        t = time.perf_counter()
        load_model()
        startup_ms = round((time.perf_counter() - t) * 1000, 2)
        methods = {method: _measure(conn, queries, method, passes) for method in METHODS}
        if verify_snapshot(conn, snapshot, batches)[0] != manifest:
            raise RuntimeError("snapshot changed during evaluation")
        env = environment(conn) | {"branded_version": BRANDED_VERSION}
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True)
    files = sorted((ROOT / "src" / "shopping_assistant").glob("retrieval*.py"))
    return {"snapshot": manifest, "labels_sha256": digest(groups), "passes": passes, "top_n": TOP,
            "commit": revision.stdout.strip() or None, "source_sha256": digest({p.name: p.read_text(encoding="utf-8") for p in files}),
            "environment": env, "model_startup_ms": startup_ms, "methods": methods}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--passes", type=int, default=5)
    parser.add_argument("--snapshot", choices=("s0", "s1", "s2"), default="s0")
    parser.add_argument("--batch", type=Path, action="append", default=[], help="additional approved TOML, repeatable")
    parser.add_argument("--labels", type=Path, action="append", default=[], help="additional or replacement JSONL cases")
    parser.add_argument("--blind", type=Path, help="separate synthetic evaluation JSONL")
    parser.add_argument("--out", type=Path, default=ROOT / ".starfish-local" / "au-bench.json")
    args = parser.parse_args(argv)
    if args.snapshot != "s0" and not args.labels:
        parser.error("provide snapshot-specific --labels")
    try:
        report = run(args.passes, snapshot=args.snapshot, batches=args.batch, extra=args.labels, blind=args.blind)
    except ValueError as exc:
        parser.error(str(exc))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, method in report["methods"].items():
        print(name, method["quality"]["all"], method["timings_ms"]["all"]["total_ms"])
    print(f"Results saved to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
