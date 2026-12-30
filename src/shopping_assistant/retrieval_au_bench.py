"""Step 3.2 branded benchmark: .starfish-local/inputs/au-benchmark.toml through keyword, semantic and hybrid Australian search.

python -m shopping_assistant.retrieval_au_bench [--passes 5] [--out traces/au-bench.json]

The method comparison runs with the fast path off, so every mode computes all of its lists for every query.
The default search (hybrid, fast path on) is timed separately. Local only: no Claude calls and no result cache.
Prints a Markdown summary; the full report (every result, status, timing sample and version) goes to --out.
"""

import argparse
import json
import statistics
import sys
import time
import tomllib
from pathlib import Path

from . import ROOT
from .retrieval import MODES, connect, load_model
from .retrieval_au import BRANDED_VERSION, load_batch, search_au
from .retrieval_bench import environment, percentile

BENCHMARK_PATH = ROOT / ".starfish-local" / "inputs" / "au-benchmark.toml"
TOP = 6
SETS = ("cases", "holdout", "absent")
STAGES = ("index_ms", "keyword_db_ms", "encode_ms", "semantic_db_ms", "fusion_ms", "total_ms")


def load_cases(path: Path = BENCHMARK_PATH) -> dict[str, list[dict]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return {name: data[name] for name in SETS}


def score(case: dict, out: dict) -> dict:
    """Rank of the best acceptable product, exact-variant top 1, and whether the first result offers only the pack."""
    ids = [r["product_id"] for r in out["results"]]
    row = {"status": out["status"], "ids": ids,
           "rank": next((i for i, pid in enumerate(ids, start=1) if pid in case.get("expected", ())), None)}
    if "exact" in case:
        row["top1"] = bool(ids) and ids[0] == case["exact"]
    if "listing" in case:
        row["listing"] = bool(ids) and [x["retailer_item_id"] for x in out["results"][0]["listings"]] == [case["listing"]]
    return row


def summarise(rows: list[dict], absent: bool) -> dict:
    if absent:
        return {"requests": len(rows), "wrong_matches": sum(bool(r["ids"]) for r in rows),
                "claimed_exact": sum(r["status"] == "exact" for r in rows)}  # false certainty, the worst wrong match
    ranks = [r["rank"] for r in rows]
    exact = [r["top1"] for r in rows if "top1" in r]
    packs = [r["listing"] for r in rows if "listing" in r]
    return {"requests": len(rows), "top1_exact": sum(exact), "top1_exact_of": len(exact),
            "hit_at_6": sum(r is not None for r in ranks), "mrr_at_6": round(sum(1 / r for r in ranks if r) / len(ranks), 3),
            "pack_checks": sum(packs), "pack_checks_of": len(packs)}


def latency(values: list[float]) -> dict:
    return {"median": round(statistics.median(values), 2), "p95": round(percentile(values, 95), 2), "samples": len(values)}


def run(passes: int) -> dict:
    sets = load_cases()
    known = {p["id"] for p in load_batch()}
    unknown = {pid for c in sets["cases"] + sets["holdout"] for pid in c["expected"]} - known
    if unknown:
        raise ValueError(f"benchmark names unknown branded IDs: {sorted(unknown)}")
    queries = [(name, case) for name in SETS for case in sets[name]]

    with connect() as conn:
        started = time.perf_counter()
        load_model()
        startup_ms = round((time.perf_counter() - started) * 1000, 1)
        for _, case in queries:  # one untimed warm-up pass
            for mode in MODES:
                search_au(conn, case["query"], TOP, mode, fast=False)

        samples = {mode: {stage: [] for stage in STAGES} for mode in MODES}
        first: dict[tuple[str, str], dict] = {}
        unstable = set()
        for _ in range(passes):
            for mode in MODES:
                for _, case in queries:
                    out = search_au(conn, case["query"], TOP, mode, debug=True, fast=False)
                    seen = (out["status"], [(r["product_id"], [x["retailer_item_id"] for x in r["listings"]])
                                            for r in out["results"]])
                    if first.setdefault((mode, case["query"]), {"seen": seen, "out": out})["seen"] != seen:
                        unstable.add((mode, case["query"]))
                    for stage, ms in out["timings_ms"].items():
                        if stage in samples[mode]:
                            samples[mode][stage].append(ms)

        default = {"named": [], "described": []}  # normal use: hybrid with the fast path on
        for _ in range(passes):
            for _, case in queries:
                out = search_au(conn, case["query"], TOP, debug=True)
                default["named" if out["fast_path"] else "described"].append(out["timings_ms"]["total_ms"])
        env = environment(conn) | {"branded_version": BRANDED_VERSION}

    per_case = {name: [] for name in SETS}
    for name, case in queries:
        row = {"query": case["query"], "kind": case["kind"]}
        for mode in MODES:
            out = first[(mode, case["query"])]["out"]
            row[mode] = score(case, out) | {
                "debug": {k: out[k] for k in ("exact_matches", "named_concept", "filters", "concepts", "rejected")}}
        per_case[name].append(row)

    summary = {mode: {name: summarise([row[mode] for row in per_case[name]], name == "absent") for name in SETS}
               | {"latency_ms": {stage: latency(v) for stage, v in samples[mode].items() if v}} for mode in MODES}

    def worst(rank):
        return rank or TOP + 1

    hybrid_losses = [{"set": name, "query": row["query"], **{mode: row[mode]["rank"] for mode in MODES}}
                     for name in ("cases", "holdout") for row in per_case[name]
                     if worst(row["hybrid"]["rank"]) > min(worst(row["keyword"]["rank"]), worst(row["semantic"]["rank"]))]
    return {"passes": passes, "top_n": TOP, "model_startup_ms": startup_ms, "environment": env, "summary": summary,
            "default_search_ms": {k: latency(v) for k, v in default.items() if v}, "hybrid_losses": hybrid_losses,
            "nondeterministic": sorted(map(list, unstable)), "per_case": per_case}


def markdown(report: dict) -> str:
    lines = [f"## Branded benchmark: {report['passes']} timed passes, top {report['top_n']}, fast path off", "",
             f"Model startup (import and load cached weights): {report['model_startup_ms']} ms", "",
             "| Mode | Set | Exact-variant Top-1 | Hit@6 | MRR@6 | Pack checks | Wrong matches on absent |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for mode, s in report["summary"].items():
        for name in ("cases", "holdout"):
            m = s[name]
            lines.append(f"| {mode} | {name} | {m['top1_exact']}/{m['top1_exact_of']} | {m['hit_at_6']}/{m['requests']} "
                         f"| {m['mrr_at_6']} | {m['pack_checks']}/{m['pack_checks_of']} | |")
        a = s["absent"]
        lines.append(f"| {mode} | absent | | | | | {a['wrong_matches']}/{a['requests']} "
                     f"({a['claimed_exact']} claimed exact) |")
    lines += ["", "| Mode | Warm median ms | Warm p95 ms | Encode median ms | Index median ms | Samples |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for mode, s in report["summary"].items():
        lat = s["latency_ms"]
        lines.append(f"| {mode} | {lat['total_ms']['median']} | {lat['total_ms']['p95']} "
                     f"| {lat.get('encode_ms', {}).get('median', '-')} | {lat['index_ms']['median']} "
                     f"| {lat['total_ms']['samples']} |")
    lines += ["", "Default search (hybrid, fast path on): " + "; ".join(
        f"{k} {v['median']} ms median, {v['p95']} ms p95 ({v['samples']} samples)"
        for k, v in report["default_search_ms"].items()), "", "### Failures", ""]
    for name, rows in report["per_case"].items():
        for row in rows:
            for mode in MODES:
                r = row[mode]
                bad = ([f"wrong match {r['ids']}"] if name == "absent" and r["ids"] else
                       [] if name == "absent" else
                       (["miss"] if r["rank"] is None else []) + (["top1"] if r.get("top1") is False else [])
                       + (["pack"] if r.get("listing") is False else []))
                if bad:
                    lines.append(f"- {name}, {mode}: \"{row['query']}\" {', '.join(bad)}; status {r['status']}; "
                                 f"got {', '.join(r['ids'][:3]) or 'nothing'}")
    lines += ["", "### Where hybrid ranks an acceptable product lower than the better single method", ""]
    lines += [f"- {h['set']}: \"{h['query']}\": keyword {h['keyword']}, semantic {h['semantic']}, hybrid {h['hybrid']}"
              for h in report["hybrid_losses"]] or ["- none"]
    if report["nondeterministic"]:
        lines += ["", f"Nondeterministic results: {report['nondeterministic']}"]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m shopping_assistant.retrieval_au_bench")
    parser.add_argument("--passes", type=int, default=5, help="timed passes per mode, at least 5")
    parser.add_argument("--out", type=Path, default=ROOT / "traces" / "au-bench.json")
    args = parser.parse_args(argv)
    if args.passes < 5:
        parser.error("--passes must be at least 5")
    report = run(args.passes)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(markdown(report))
    print(f"\nFull report: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
