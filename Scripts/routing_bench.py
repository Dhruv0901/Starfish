"""Compare STARFISH_RETRIEVAL_MODE off, shadow and serve over real HTTP, with a fake Claude that answers at once.

    python Scripts/routing_bench.py --snapshot s0 --labels .starfish-local/inputs/routing-cases.jsonl --out .starfish-local/routing-s0.json

Reads STARFISH_DATABASE_URL, which must hold exactly that snapshot (Scripts/load_catalogue.py). Answers are scored from
the public response against labels frozen beforehand, once per unique request. No timing here says how long a paid
Claude call takes. Raw output holds queries, so keep it untracked; print-out holds aggregates and failures only.
"""
import argparse
import hashlib
import json
import os
import platform
import random
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from live_http import CODE, FakeClaude, LiveServer  # noqa: E402

from shopping_assistant import retrieval  # noqa: E402
from shopping_assistant.catalogue import make_router  # noqa: E402
from shopping_assistant.retrieval_au import load_index  # noqa: E402
from shopping_assistant.retrieval_au_bench import BENCHMARK_PATH, REGRESSIONS, load_cases, read_cases, verify_snapshot  # noqa: E402
from shopping_assistant.retrieval_au_query import _SIZE, fold, parse_pack  # noqa: E402
from shopping_assistant.retrieval_bench import percentile  # noqa: E402

MODES, TOP = ("off", "shadow", "serve"), 6


def labelled(paths, existing):
    """One label per unique request. The new files say exactly which products and packs a catalogue answer may hold."""
    cases = {}
    for path in paths:
        cases |= {c["query"]: {**c, "set": path.stem} for c in read_cases(path)}
    if existing:
        for group, rows in load_cases().items():
            for c in rows:
                cases.setdefault(c["query"], {**c, "set": f"existing/{group}"})
    return list(cases.values())


def sizes(text):
    return {parse_pack(m[0], whole=True) for m in _SIZE.finditer(fold(text))} - {None}


def verdict(case, products, stored):
    """None when a catalogue answer is right, else what is wrong with it."""
    ids = [stored["ids"].get(p["name"]) for p in products]
    allowed = set(case.get("ids", case.get("expected", [])))
    if not allowed:
        return "the catalogue has nothing for this request"
    if None in ids or not set(ids) <= allowed or set(ids) & set(case.get("forbidden", [])):
        return f"wrong products {ids}"
    if case.get("exact") and ids != [case["exact"]]:
        return f"expected only {case['exact']}"
    if ("ids" in case or case.get("require_all")) and len(ids) != min(TOP, len(allowed)):
        return f"incomplete {ids}"
    packs = case.get("packs") or ({case["exact"]: [case["listing"]]} if case.get("listing") else {})
    # Step 3.2 labels name products but no packs. There the pack written in the request is the one that must be shown.
    named = set() if "ids" in case or packs else sizes(case["query"])
    for pid, p in zip(ids, products):
        shown = sizes(p["description"])
        wanted = {stored["packs"][pid][item] for item in packs.get(pid, stored["packs"][pid])}
        wanted = wanted & named if named else wanted
        if {s for s in shown if s[1] != "each"} != {s for s in wanted if s[1] != "each"}:
            return f"wrong pack for {pid}: {sorted(shown)}"
    return None


def ms(values):
    return {"n": len(values), "median": round(statistics.median(values), 1), "p95": round(percentile(values, 95), 1)} if values else None


def paired_ci(pairs, seed=0, draws=2000):
    """Median of per-request differences, with a 95% bootstrap interval. The sampling unit is the unique request."""
    diffs = [b - a for a, b in pairs]
    if len(diffs) < 10:
        return {"n": len(diffs), "median_difference_ms": round(statistics.median(diffs), 1) if diffs else None, "ci95": None}
    rng = random.Random(seed)
    medians = sorted(statistics.median(rng.choices(diffs, k=len(diffs))) for _ in range(draws))
    return {"n": len(diffs), "median_difference_ms": round(statistics.median(diffs), 1),
            "ci95": [round(medians[int(draws * q)], 1) for q in (0.025, 0.975)]}


def concurrency(server, queries, clients):
    """Closed loop: `clients` shoppers searching back to back for the same set of requests."""
    before, waits, work = len(server.traces()), [], list(queries)

    def shopper():
        while work:
            try:
                query = work.pop()
            except IndexError:
                return
            t = time.perf_counter()
            server.send(json.dumps({"prompt": query, "top_n": TOP}).encode())
            waits.append((time.perf_counter() - t) * 1000)
    threads = [threading.Thread(target=shopper) for _ in range(clients)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    records = server.wait_for_traces(before + len(queries))[before:]
    return {"clients": clients, "wall_ms": ms(waits), "answer_source": dict(Counter(r["answer_source"] for r in records)),
            "degraded": dict(Counter(r["route_reason"] for r in records if r["retrieval_degraded"]))}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--snapshot", choices=("s0", "s1", "s2"), required=True)
    parser.add_argument("--batch", type=Path, action="append", default=[])
    parser.add_argument("--labels", type=Path, action="append", required=True)
    parser.add_argument("--no-existing", action="store_true", help="leave out the Step 3.2 sets, which are labelled for S0")
    parser.add_argument("--passes", type=int, default=5)
    parser.add_argument("--seed", type=int, default=33)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists. Choose a new file")
    with retrieval.connect() as conn:
        snapshot, _ = verify_snapshot(conn, args.snapshot, args.batch)
        products, _ = load_index(conn)
    stored = {"ids": {p["name"]: p["id"] for p in products},
              "packs": {p["id"]: {s["item_id"]: (s["quantity"], s["unit"]) for s in p["listings"]} for p in products}}
    cases = labelled(args.labels, not args.no_existing)
    files = [*args.labels, *([] if args.no_existing else [BENCHMARK_PATH, REGRESSIONS])]

    folder, servers, warm = Path(tempfile.mkdtemp()), {}, None
    for mode in MODES:
        router = None if mode == "off" else make_router(mode, os.environ)
        if router:
            t = time.perf_counter()
            router.start().join()
            warm = warm or round(time.perf_counter() - t, 2)
            if router.model != "ready":
                parser.error(f"the model did not load: {router.model}")
        servers[mode] = LiveServer(FakeClaude(), router, folder / f"{mode}.jsonl", searches_per_minute=10**9)

    rng, rows = random.Random(args.seed), {(c["query"], m): [] for c in cases for m in MODES}
    first = {}
    for n in range(args.passes + 1):  # pass 0 warms the pool and is not timed
        order = [(c["query"], m) for c in cases for m in MODES]
        rng.shuffle(order)
        for query, mode in order:
            t = time.perf_counter()
            status, envelope = servers[mode].send(json.dumps({"prompt": query, "top_n": TOP}).encode())
            wall = (time.perf_counter() - t) * 1000
            if n:
                rows[query, mode].append({"wall_ms": wall, "status": status, "request_id": envelope["request_id"]})
                first.setdefault((query, mode), envelope)
    expected = len(cases) * (args.passes + 1)
    traces = {m: {r["request_id"]: r for r in s.wait_for_traces(expected)} for m, s in servers.items()}
    if any(len(t) != expected for t in traces.values()):
        raise SystemExit("expected exactly one trace per request")
    for (_, mode), samples in rows.items():
        for s in samples:
            s["trace"] = traces[mode][s["request_id"]]

    report = {"snapshot": snapshot, "labels": [{"file": f.name, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()} for f in files],
              "requests": len(cases), "sets": dict(Counter(c["set"] for c in cases)), "passes": args.passes, "seed": args.seed,
              "machine": {"platform": platform.platform(), "cpus": os.cpu_count(), "python": platform.python_version()},
              "budget_ms": round(servers["serve"].router.budget * 1000), "model_warm_up_s": warm, "modes": {}}
    failures = []
    for mode in MODES:
        by_case = {c["query"]: rows[c["query"], mode] for c in cases}
        timed = [s for samples in by_case.values() for s in samples]
        t = [s["trace"] for s in timed]
        block = {"http_ok": sum(s["status"] == 200 for s in timed), "of": len(timed),
                 "claude_calls": sum(r["attempt_count"] for r in t), "one_call_baseline": len(timed),
                 "calls_per_request_varied": sum(len({s["trace"]["attempt_count"] for s in v}) > 1 for v in by_case.values()),
                 "wall_ms": ms([s["wall_ms"] for s in timed])}
        if mode != "off":
            block |= {"degraded": sum(r["retrieval_degraded"] for r in t),
                      "degraded_reasons": dict(Counter(r["route_reason"] for r in t if r["retrieval_degraded"])),
                      "retrieval_ms": {str(k): ms([r["retrieval_ms"] for r in t if r["engine_route"] == k])
                                       for k in sorted({r["engine_route"] for r in t}, key=str)},
                      "stages_ms": {k: ms([r[k] for r in t if r[k] is not None])
                                    for k in ("pool_ms", "sql_ms", "encode_ms", "fusion_ms", "format_ms")},
                      "would_serve_requests": sum(v[0]["trace"]["would_serve"] for v in by_case.values())}
        if mode == "serve":
            local = [c for c in cases if first[c["query"], mode]["data"]["product_source"] == "catalogue"]
            wrong = [(c, why) for c in local if (why := verdict(c, first[c["query"], mode]["data"]["products"], stored))]
            answerable = [c for c in cases if c.get("ids", c.get("expected"))]
            absent = [c for c in cases if c not in answerable]
            sources = {c["query"]: "catalogue" if c in local else "claude" for c in cases}
            block["quality"] = {
                "catalogue_answers": len(local), "correct": len(local) - len(wrong), "wrong": len(wrong),
                "wrong_on_absent": sum(c in absent for c, _ in wrong), "absent_requests": len(absent),
                "coverage": f"{len(local)}/{len(cases)}", "answerable_and_served": f"{len([c for c in answerable if c in local])}/{len(answerable)}",
                "by_set": {s: f"{sum(c['set'] == s for c in local)}/{sum(c['set'] == s for c in cases)}" for s in report["sets"]},
                "fallback_reasons": dict(Counter(rows[c["query"], mode][0]["trace"]["route_reason"] for c in cases if c not in local))}
            block["suggestions_removed_requests"] = sum(bool(v[0]["trace"]["suggestions_removed"]) for v in by_case.values())
            block["wall_ms_by_source"] = {k: ms([s["wall_ms"] for q, v in by_case.items() if sources[q] == k for s in v])
                                          for k in ("catalogue", "claude")}
            med = {(q, m): statistics.median(s["wall_ms"] for s in v) for (q, m), v in rows.items()}
            report["paired_vs_off"] = {f"{m}, {k} route": paired_ci([(med[q, "off"], med[q, m]) for q in sources if sources[q] == k])
                                       for m in ("shadow", "serve") for k in ("catalogue", "claude")}
            failures = [{"query": c["query"], "set": c["set"], "why": why} for c, why in wrong]
        report["modes"][mode] = block
    catalogue_queries = [q for q, s in sources.items() if s == "catalogue"]
    report["concurrency"] = [concurrency(servers["serve"], catalogue_queries * 4, n) for n in (1, 2, 4, 8)]
    for s in servers.values():
        s.close()
    raw = [{"query": q, "mode": m, "samples": v, "response": first[q, m]} for (q, m), v in rows.items()]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"report": report, "failures": failures, "raw": raw}, indent=1), encoding="utf-8")
    print(json.dumps(report | {"failures": failures}, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
