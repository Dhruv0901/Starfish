<<<<<<< HEAD
"""Step 3.1 benchmark: the fixed cases in data/retrieval-benchmark.toml through keyword, semantic and hybrid.
=======
"""Step 3.1 benchmark: the fixed cases in .starfish-local/inputs/retrieval-benchmark.toml through keyword, semantic and hybrid.
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3

python -m shopping_assistant.retrieval_bench [--passes 5] [--out traces/retrieval-bench.json]

Local retrieval only. No Claude calls and no result cache: every timed pass re-encodes and re-queries.
Prints a Markdown summary; the full report (every top six, check, timing sample and version) goes to --out.
"""

import argparse
import json
import math
import os
import platform
import statistics
import sys
import time
import tomllib
from importlib.metadata import version
from pathlib import Path

<<<<<<< HEAD
from . import ROOT
from .retrieval import MODEL_ID, MODEL_REVISION, MODES, TEXT_FORMAT, connect, load_catalogue, load_model, search

BENCHMARK_PATH = ROOT / "data" / "retrieval-benchmark.toml"
=======
from . import INPUTS, ROOT
from .retrieval import MODEL_ID, MODEL_REVISION, MODES, TEXT_FORMAT, connect, load_catalogue, load_model, search

BENCHMARK_PATH = INPUTS / "retrieval-benchmark.toml"
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
TOP = 6
STAGES = ("encode_ms", "keyword_db_ms", "semantic_db_ms", "fusion_ms", "total_ms")


def load_cases(path: Path = BENCHMARK_PATH) -> tuple[list[dict], list[str]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return data["cases"], data["out_of_catalogue"]


def score_case(case: dict, ids: list[str]) -> tuple[int | None, dict, list[str]]:
    """Rank of the best expected ID in `ids` (None if absent), each check's outcome, and flagged IDs present."""
    rank = next((i for i, pid in enumerate(ids, start=1) if pid in case["expected"]), None)
    checks = {}
    if "first" in case:
        checks["first"] = bool(ids) and ids[0] in case["first"]
    if "before" in case:
        a, b = case["before"]
        checks["before"] = a in ids and (b not in ids or ids.index(a) < ids.index(b))
    return rank, checks, [pid for pid in ids if pid in case.get("flag", ())]


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def environment(conn) -> dict:
    import torch
    return {
        "platform": platform.platform(), "processor": platform.processor(), "logical_cpus": os.cpu_count(),
        "torch_threads": torch.get_num_threads(), "python": platform.python_version(),
        **{pkg: version(pkg) for pkg in ("torch", "sentence-transformers", "transformers", "psycopg")},
        "postgresql": conn.execute("SHOW server_version").fetchone()[0],
        "pgvector": conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()[0],
        "model": f"{MODEL_ID}@{MODEL_REVISION}", "text_format": TEXT_FORMAT,
    }


def run(passes: int) -> dict:
    cases, out_of_catalogue = load_cases()
    known = {p["id"] for p in load_catalogue()}
    unknown = {pid for c in cases for key in ("expected", "first", "before", "flag") for pid in c.get(key, ())} - known
    if unknown:
        raise ValueError(f"benchmark names unknown product IDs: {sorted(unknown)}")

    with connect() as conn:
        started = time.perf_counter()
        load_model()
        startup_ms = round((time.perf_counter() - started) * 1000, 1)
        for case in cases:  # one untimed warm-up pass
            for mode in MODES:
                search(conn, case["query"], TOP, mode)

        samples = {mode: {stage: [] for stage in STAGES} for mode in MODES}
        top6: dict[tuple[str, str], list[str]] = {}
        unstable = set()
        for _ in range(passes):
            for mode in MODES:
                for case in cases:
                    result = search(conn, case["query"], TOP, mode, debug=True)
                    ids = [r["id"] for r in result["results"]]
                    if top6.setdefault((mode, case["query"]), ids) != ids:
                        unstable.add((mode, case["query"]))
                    for stage, ms in result["timings_ms"].items():
                        if stage in samples[mode]:
                            samples[mode][stage].append(ms)
        ooc = {q: {mode: search(conn, q, 3, mode, debug=True)["results"] for mode in MODES} for q in out_of_catalogue}
        env = environment(conn)

    per_case = []
    for case in cases:
        row = {"query": case["query"], "kind": case["kind"], "expected": case["expected"]}
        for mode in MODES:
            ids = top6[(mode, case["query"])]
            rank, checks, flagged = score_case(case, ids)
            row[mode] = {"rank": rank, "top6": ids, "checks": checks, "flagged": flagged}
        per_case.append(row)

    summary = {}
    for mode in MODES:
        ranks = [row[mode]["rank"] for row in per_case]
        checks = [ok for row in per_case for ok in row[mode]["checks"].values()]
        summary[mode] = {
            "hit_at_6_pct": round(100 * sum(r is not None for r in ranks) / len(ranks), 1),
            "mrr_at_6": round(sum(1 / r for r in ranks if r) / len(ranks), 3),
            "checks_passed": sum(checks), "checks_total": len(checks),
            "cases_with_flagged_items": sum(bool(row[mode]["flagged"]) for row in per_case),
            "latency_ms": {stage: {"median": round(statistics.median(v), 2), "p95": round(percentile(v, 95), 2),
                                   "samples": len(v)} for stage, v in samples[mode].items() if v},
        }

    def worst(rank):
        return rank or TOP + 1

    hybrid_losses = [{"query": row["query"], **{mode: row[mode]["rank"] for mode in MODES}} for row in per_case
                     if worst(row["hybrid"]["rank"]) > min(worst(row["keyword"]["rank"]), worst(row["semantic"]["rank"]))]
    return {"cases": len(cases), "passes": passes, "top_n": TOP, "model_startup_ms": startup_ms,
            "environment": env, "summary": summary, "hybrid_losses": hybrid_losses,
            "nondeterministic": sorted(map(list, unstable)), "per_case": per_case, "out_of_catalogue": ooc}


def markdown(report: dict) -> str:
    lines = [f"## Retrieval benchmark: {report['cases']} cases x {report['passes']} timed passes, top {report['top_n']}",
             "", f"Model startup (import sentence-transformers and torch, load cached weights): {report['model_startup_ms']} ms", "",
             "| Mode | Hit@6 | MRR@6 | Checks passed | Cases with flagged items | Warm median ms | Warm p95 ms "
             "| Encode median ms | DB median ms | Fusion median ms | Samples |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for mode, s in report["summary"].items():
        lat = s["latency_ms"]
        db = sum(lat[k]["median"] for k in ("keyword_db_ms", "semantic_db_ms") if k in lat)
        encode = lat.get("encode_ms", {}).get("median", "-")
        lines.append(f"| {mode} | {s['hit_at_6_pct']}% | {s['mrr_at_6']} | {s['checks_passed']}/{s['checks_total']} "
                     f"| {s['cases_with_flagged_items']} | {lat['total_ms']['median']} | {lat['total_ms']['p95']} "
                     f"| {encode} | {round(db, 2)} | {lat['fusion_ms']['median']} | {lat['total_ms']['samples']} |")
    lines += ["", "### Misses and failed checks", ""]
    for row in report["per_case"]:
        for mode in MODES:
            r = row[mode]
            failed = [name for name, ok in r["checks"].items() if not ok]
            if r["rank"] is None or failed or r["flagged"]:
                lines.append(f"- {mode}: \"{row['query']}\" expected {', '.join(row['expected'])}; rank {r['rank']}"
                             f"{'; failed ' + ', '.join(failed) if failed else ''}"
                             f"{'; flagged ' + ', '.join(r['flagged']) if r['flagged'] else ''}; top: {', '.join(r['top6'][:3])}")
    lines += ["", "### Where hybrid ranks the expected item lower than the better single method", ""]
    lines += [f"- \"{h['query']}\": keyword {h['keyword']}, semantic {h['semantic']}, hybrid {h['hybrid']}"
              for h in report["hybrid_losses"]] or ["- none"]
    lines += ["", "### Out-of-catalogue searches (top 3; keyword ts_rank, semantic cosine similarity)", ""]
    for query, modes in report["out_of_catalogue"].items():
        shown = []
        for mode, results in modes.items():
            items = [f"{r['id']} ({r.get('keyword_score') if mode == 'keyword' else r.get('semantic_score')})"
                     if mode != "hybrid" else r["id"] for r in results]
            shown.append(f"{mode}: {', '.join(items) or 'nothing'}")
        lines.append(f"- \"{query}\" -> " + "; ".join(shown))
    if report["nondeterministic"]:
        lines += ["", f"Nondeterministic results: {report['nondeterministic']}"]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m shopping_assistant.retrieval_bench")
    parser.add_argument("--passes", type=int, default=5, help="timed passes per mode, at least 5")
    parser.add_argument("--out", type=Path, default=ROOT / "traces" / "retrieval-bench.json")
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
