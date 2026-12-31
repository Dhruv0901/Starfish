"""Step 3.5: time the app's own search code against the real server, and join every attempt to its own server trace.

    python Scripts/e2e_bench.py run --out .starfish-local/step-3.5/ab
    python Scripts/e2e_bench.py run --arms CDE --delays 0 --target 127.0.0.1/starfish_s0 --out .starfish-local/step-3.5/cde
    python Scripts/e2e_bench.py export --log device.log --out client.jsonl
    python Scripts/e2e_bench.py join --client client.jsonl --server B-server.jsonl --out joined.json

`run` starts tests/scripted_service.py and mobile/scripts/adapter-driver.mjs, so no phone and no paid call is involved. It
<<<<<<< HEAD
sends the frozen cases of data/e2e-cases.toml and exits with 1 if any answer, count or trace is wrong. `export` keeps only
=======
sends the frozen cases of .starfish-local/inputs/e2e-cases.toml and exits with 1 if any answer, count or trace is wrong. `export` keeps only
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
the known timing fields of a phone's log. `join` matches by request ID alone, never by time or query.

A stage that did not run is null. Phone and server clocks are never compared: only durations are.
"""
import argparse
import json
import platform
import subprocess
import sys
import tomllib
import uuid
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]
<<<<<<< HEAD
from shopping_assistant.retrieval_bench import percentile  # noqa: E402

CASES_PATH = ROOT / "data" / "e2e-cases.toml"
=======
from shopping_assistant import INPUTS  # noqa: E402
from shopping_assistant.retrieval_bench import percentile  # noqa: E402

CASES_PATH = INPUTS / "e2e-cases.toml"
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
MARK = "STARFISH_TIMING "
STAGES = ("submit", "dispatch", "response", "decoded", "mapped", "usable", "terminal", "pick", "list_visible",
          "save_complete", "save_failed", "cancelled", "superseded", "backgrounded")
FACTS = {"http_status": int, "source": ("model_suggestion", "catalogue"), "outcome": ("results", "empty", "needs_code", "error"),
         "request_bytes": int, "response_bytes": int}
SERVER = ("server_total_ms", "retrieval_ms", "provider_call_ms", "cache_lookup_ms", "cache_wait_ms", "cache_age_ms", "cache_status",
          "cache_kind", "cache_reason", "cache_catalogue", "cache_model", "attempt_count", "answer_source", "route_reason",
          "retrieval_mode", "retrieval_degraded", "http_write_ok", "cold_start", "status", "error_code", "input_tokens", "output_tokens")
FEW = 20  # below this a p95 is little more than the slowest sample
# Counts per round of the control, fixed before anything ran: (provider calls, model hits, catalogue hits, catalogue searches)
WANTED = {"A": (14, 0, 0, 0), "B": (11, 3, 0, 0), "C": (12, 0, 0, 14), "D": (10, 2, 1, 13), "E": (14, 0, 0, 14)}


# --- reading ---------------------------------------------------------------------------------------------------------

def read_events(lines):
    """The timing records in a phone's log or a clean export. Anything unknown is dropped, so no other text gets through."""
    events, bad = [], 0
    for line in lines:
        if MARK in line:
            line = line.split(MARK, 1)[1]
        elif not line.startswith("{"):
            continue
        try:
            e = json.JSONDecoder().raw_decode(line)[0]  # a logger may add a quote or colour code after it
            clean = {"v": 1, "build": str(e["build"])[:40], "run": str(e["run"])[:12], "attempt": int(e["attempt"]),
                     "stage": e["stage"], "ms": float(e["ms"])}
            if e["v"] != 1 or e["stage"] not in STAGES or not (clean["build"] + clean["run"]).replace(".", "").replace("-", "").replace("_", "").isalnum():
                raise ValueError
            for name, rule in FACTS.items():
                if e.get(name) is not None:
                    if type(e[name]) is not int if rule is int else e[name] not in rule:
                        raise ValueError
                    clean[name] = e[name]
            if e.get("request_id") is not None:
                clean["request_id"] = str(uuid.UUID(e["request_id"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            bad += 1
            continue
        events.append(clean)
    return events, bad


def attempts_of(events):
    """One record per attempt: the time of each stage since submit, and what was learned on the way."""
    out = {}
    for e in events:
        a = out.setdefault((e["run"], e["attempt"]), {"run": e["run"], "attempt": e["attempt"], "build": e["build"], "at": {}})
        a["at"].setdefault(e["stage"], e["ms"])
        a |= {k: e[k] for k in (*FACTS, "request_id") if k in e}
        out[e["run"], e["attempt"]] = a
    return list(out.values())


def read_traces(lines):
    records = []
    for line in lines:
        try:
            r = json.loads(line[line.index("{"):])
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("request_id") and "attempt_count" in r:
            records.append(r)
    return records


# --- joining ---------------------------------------------------------------------------------------------------------

def minus(a, b):
    return None if a is None or b is None else round(a - b, 3)


def outside_calls(t):
    """Server time apart from the shared or own Claude call. Unknown when the call's own time is."""
    if t["cache_status"] == "coalesced":
        return minus(t["server_total_ms"], t["cache_wait_ms"])
    return minus(t["server_total_ms"], t["provider_call_ms"]) if t["attempt_count"] else t["server_total_ms"]


def route(t):
    if t["status"] != "ok":
        return "error"
    if t["cache_status"] in ("hit", "coalesced"):
        return f"{t['cache_kind']} {t['cache_status']}"
    return "catalogue search" if t["answer_source"] == "catalogue" else "Claude call"


def contradictions(a, t):
    reused = t.get("cache_status") in ("hit", "coalesced")
    ok = a.get("http_status") == 200
    checks = {
        "an error is recorded as a reused answer": t["status"] != "ok" and t.get("cache_status") == "hit",
        "a reused answer also made a Claude call": reused and (t["attempt_count"] != 0 or t.get("provider_call_ms") is not None),
        "the phone and the server disagree on success": ok != (t["status"] == "ok"),
        "the phone and the server disagree on the source": a.get("source") is not None and a["source"] != t.get("answer_source"),
        "the server says that the answer was not delivered": t.get("http_write_ok") is not True,
        "a finished Claude answer has no call": ok and t.get("answer_source") == "model_suggestion" and not reused and t["attempt_count"] != 1,
    }
    return [why for why, wrong in checks.items() if wrong]


def join(attempts, traces, controlled=False):
    """(rows, problems). `controlled` also rejects server records that no attempt explains."""
    by_id, problems, rows = {}, [], []
    for t in traces:
        by_id.setdefault(t["request_id"], []).append(t)
    used = Counter(a["request_id"] for a in attempts if a.get("request_id"))
    for a in attempts:
        at, rid = a["at"], a.get("request_id")
        where = f"run {a['run']} attempt {a['attempt']}"
        stopped = next((s for s in ("superseded", "cancelled", "backgrounded") if s in at), None)
        found = by_id.get(rid, []) if rid else []
        t = found[0] if len(found) == 1 else None
        why = []
        if rid and used[rid] > 1:
            why.append("two attempts have the same request ID")
        if rid and not found:
            why.append("no server trace")
        if len(found) > 1:
            why.append(f"{len(found)} server traces for one request ID")
        if not rid and "mapped" in at:
            why.append("an answer without a request ID")
        if stopped in ("superseded", "cancelled") and at.keys() & {"usable", "terminal"}:
            why.append("a cancelled search still reached the screen")
        if t:
            why += contradictions(a, t)
        problems += [f"{where}: {w}" for w in why]
        exchange = minus(at.get("decoded"), at.get("dispatch"))
        outcome = stopped or a.get("outcome") or ("results" if "mapped" in at else "error" if rid else "no response")
        rows.append({
            **{k: a.get(k) for k in ("run", "attempt", "build", "request_id", "http_status", "source", "request_bytes", "response_bytes")},
            "outcome": outcome, "problems": why, "dispatched": "dispatch" in at,
            "submit_to_mapped_ms": at.get("mapped"), "submit_to_usable_ms": at.get("usable"), "submit_to_terminal_ms": at.get("terminal"),
            "prepare_ms": at.get("dispatch"), "fetch_to_decoded_ms": exchange, "map_ms": minus(at.get("mapped"), at.get("decoded")),
            "present_ms": minus(at.get("usable"), at.get("mapped")),
            "pick_to_list_ms": minus(at.get("list_visible"), at.get("pick")), # After a failed save, the shopper decides when to try again, so there is no storage time to report.
            "pick_to_saved_ms": None if "save_failed" in at else minus(at.get("save_complete"), at.get("pick")),
            "save_failed": "save_failed" in at,
            "server": {k: t.get(k) for k in SERVER} if t else None, "route": route(t) if t else None,
            "server_outside_calls_ms": outside_calls(t) if t else None,
            # Transport, hosting, scheduling and decoding together. Negative when the clocks' steps exceed it.
            "unattributed_ms": minus(exchange, t["server_total_ms"]) if t else None,
        })
    unexplained = [t["request_id"] for t in traces if t["request_id"] not in used]
    if controlled and unexplained:
        problems.append(f"{len(unexplained)} server traces that no attempt received")
    return rows, problems


def spread(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    out = {"n": len(values), "median": round(percentile(values, 50), 3), "p95": round(percentile(values, 95), 3), "range": [values[0], values[-1]]}
    return out if len(values) >= FEW else out | {"exploratory": True}


TIMES = ("submit_to_usable_ms", "submit_to_mapped_ms", "prepare_ms", "fetch_to_decoded_ms", "map_ms", "present_ms", "unattributed_ms",
         "server_outside_calls_ms", "pick_to_list_ms", "pick_to_saved_ms")


def times(rows):
    server = {k: spread([(r["server"] or {}).get(k) for r in rows]) for k in ("server_total_ms", "retrieval_ms", "provider_call_ms", "cache_wait_ms", "cache_lookup_ms")}
    return {k: v for k, v in ({k: spread([r[k] for r in rows]) for k in TIMES} | server).items() if v}


def summary(rows, traces):
    """Cold starts and unsuccessful searches are kept out of the warm timings and shown on their own."""
    good = [r for r in rows if r["outcome"] == "results" and r["server"] and not r["problems"]]
    warm = [r for r in good if not r["server"]["cold_start"]]
    residuals = [r["unattributed_ms"] for r in rows if r["unattributed_ms"] is not None]
    return {
        "submitted": len(rows), "dispatched": sum(r["dispatched"] for r in rows), "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "matched_traces": sum(r["server"] is not None for r in rows), "without_request_id": sum(not r["request_id"] for r in rows),
        "server_traces": len(traces), "provider_attempts": sum(t["attempt_count"] for t in traces),
        "provider_failures": sum(bool(t["attempt_count"]) and t["status"] != "ok" for t in traces),
        "server_errors": dict(Counter(t["error_code"] for t in traces if t["status"] != "ok")),
        "undelivered": sum(t.get("http_write_ok") is False for t in traces),
        "hits": {k: sum(r["route"] == f"{k} hit" for r in rows) for k in ("model", "catalogue")},
        "followers": sum(r["route"] == "model coalesced" for r in rows),
        "full_catalogue_searches": sum(full_search(t) for t in traces), "degraded": sum(bool(t.get("retrieval_degraded")) for t in traces),
        "cache_outcomes": dict(Counter(f"{t.get('cache_kind')} {t.get('cache_status')} {t.get('cache_reason')}" for t in traces)),
        "payload_bytes": {k: spread([r[k] for r in rows]) for k in ("request_bytes", "response_bytes")},
        "tokens": {k: sum(t.get(k) or 0 for t in traces) for k in ("input_tokens", "output_tokens")},
        "negative_residuals": f"{sum(v < 0 for v in residuals)} of {len(residuals)}",
        "cold": [{"route": r["route"], "submit_to_mapped_ms": r["submit_to_mapped_ms"], "submit_to_usable_ms": r["submit_to_usable_ms"],
                  "server_total_ms": r["server"]["server_total_ms"]} for r in good if r["server"]["cold_start"]],
        "warm": times(warm), "warm_by_route": {k: times([r for r in warm if r["route"] == k]) for k in sorted({r["route"] for r in warm})},
    }


def full_search(t):
    return bool(t.get("engine_route")) and not (t.get("cache_kind") == "catalogue" and t.get("cache_status") == "hit")


# --- running the control ---------------------------------------------------------------------------------------------

class Child:
    """A helper process that answers one JSON line per line it is sent, and stops when its input closes."""

    def __init__(self, *command):
        self.process = subprocess.Popen([str(c) for c in command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", cwd=ROOT)

    def read(self):
        line = self.process.stdout.readline()
        if not line:
            raise SystemExit(f"a helper process stopped with code {self.process.wait()}")
        return json.loads(line)

    def ask(self, command):
        self.process.stdin.write((command if isinstance(command, str) else json.dumps(command)) + "\n")
        self.process.stdin.flush()
        return self.read()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.stdin.close()  # a normal stop, so that the server finishes writing its traces
        self.process.stdout.close()
        self.process.wait(30)


def service(arms, folder, delay=0, **options):
    more = [x for k, v in options.items() for x in (f"--{k.replace('_', '-')}", v)]
    return Child(sys.executable, ROOT / "tests" / "scripted_service.py", "--arms", arms, "--traces", folder, "--delay-ms", delay, *more)


def driver(origin):
    return Child("node", "--disable-warning=MODULE_TYPELESS_PACKAGE_JSON", ROOT / "mobile" / "scripts" / "adapter-driver.mjs", origin)


def expected(case, arm):
    """(source, rows on the screen) for a case, from the manifest alone."""
    if arm in "CD":
        if "catalogue" in case:
            return "catalogue", case["catalogue"]
        return "model_suggestion", case.get("filtered", case["products"])
    return "model_suggestion", case["products"]


def check_answer(reply, case, arm):
    """What is wrong with what the app would show and save."""
    result = reply["result"]
    if not result["ok"]:
        return f"no result: {result['message']}"
    source, rows = expected(case, arm)
    if result["meta"]["source"] != source:
        return f"source {result['meta']['source']}, not {source}"
    if [[p["name"], p["meta"]] for p in result["products"]] != rows or any(p["meta"] != p["detail"] for p in result["products"]):
        return "other products or packs than expected"
    return None


def one_round(arms, order, manifest, variants):
    """Every arm gets the same searches in the same order, one after another. The arms take turns to go first."""
    out = {}
    clients = {arm["arm"]: driver(arm["origin"]) for arm in arms}
    try:
        for arm in order:
            queries = [q for q in manifest["control"] for _ in range(2)] + (manifest["variants"] if variants else [])
            out[arm] = [(q, clients[arm].ask({"query": q})) for q in queries]
    finally:
        for c in clients.values():
            c.__exit__()
    return out


def run(args):
    manifest = tomllib.loads(CASES_PATH.read_text(encoding="utf-8"))
    if args.target:
        import os

        from shopping_assistant import retrieval
        from shopping_assistant.retrieval_au_bench import verify_snapshot
        with retrieval.connect() as conn:
            actual = f"{conn.info.host}/{conn.info.dbname}"
            if actual != args.target or conn.info.host not in ("127.0.0.1", "localhost", "::1"):
                raise SystemExit(f"--target must name the local database in STARFISH_DATABASE_URL (it reaches {actual})")
            snapshot = verify_snapshot(conn, "s0", [])[0]["sha256"]
        budget = os.environ.get("STARFISH_RETRIEVAL_BUDGET_MS") or "500 (default)"
    else:
        snapshot = budget = None
    args.out.mkdir(parents=True)
    control, problems, report = 2 * len(manifest["control"]), [], {
        "layer": "node adapter over loopback HTTP, scripted Claude", "mobile_results": "unavailable: no device capture was supplied",
        "machine": {"platform": platform.platform(), "python": platform.python_version()}, "snapshot": snapshot, "retrieval_budget_ms": budget,
        "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip() or "not a checkout",
        "rounds": args.rounds, "delays": {}}
    serve = bool(set(args.arms) & set("CDE"))
    for delay in args.delays:
        samples, repeats = {arm: [] for arm in args.arms}, []
        traces = {arm: [] for arm in args.arms}

        def measure(ready, n):
            order = args.arms[n % len(args.arms):] + args.arms[:n % len(args.arms)]
            replies = one_round(ready["arms"], order, manifest, delay == args.delays[0])  # a delay adds nothing to them
            medians = {}
            for arm, pairs in replies.items():
                for i, (query, reply) in enumerate(pairs):
                    wrong = check_answer(reply, manifest["cases"][query], arm)
                    if wrong:
                        problems.append(f"{arm} {delay} ms round {n + 1} search {i + 1}: {wrong}")
                # The second of each pair on the reviewed list: the only searches that a stored answer can make faster.
                fast = [pairs[i][1]["events"][-1]["ms"] for i in (1, 3, 5)]
                medians[arm] = {"eligible_repeats_ms": percentile(fast, 50),
                                "whole_control_ms": sum(r["events"][-1]["ms"] for _, r in pairs[:control])}
            repeats.append(medians)
            return replies

        def collect(n, replies, files):
            for arm, pairs in replies.items():
                events = [e for _, r in pairs for e in r["events"]]
                (args.out / f"{delay}ms-{n + 1}-{arm}-client.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
                ids = [r["result"].get("meta", {}).get("requestId") for _, r in pairs]
                mine = [t for t in read_traces(files[arm].read_text(encoding="utf-8").splitlines()) if serve is False or t["request_id"] in ids]
                rows, bad = join(attempts_of(events), mine, controlled=True)
                problems.extend(f"{arm} {delay} ms round {n + 1} {b}" for b in bad)
                first = [t for t in mine if t["request_id"] in ids[:control]]
                got = (sum(t["attempt_count"] for t in first), *(sum(route(t) == f"{k} hit" for t in first) for k in ("model", "catalogue")),
                       sum(full_search(t) for t in first))
                if got != WANTED[arm]:
                    problems.append(f"{arm} {delay} ms round {n + 1}: calls, model hits, catalogue hits, searches {got}, not {WANTED[arm]}")
                late = [t for t in mine if t["request_id"] in ids[control:]]
                if any(t["cache_kind"] == "model" and t["cache_status"] in ("hit", "coalesced") for t in late):
                    problems.append(f"{arm} {delay} ms round {n + 1}: a request off the reviewed list reused a Claude answer")
                samples[arm] += [r | {"control": i < control, "round": n + 1} for i, r in enumerate(rows)]
                traces[arm] += mine

        if serve:  # one process: the model and connections are warmed once, and the result caches emptied before each round
            folder = args.out / f"{delay}ms"
            with service(args.arms, folder, delay, searches_per_minute=10**6) as helper:
                ready, done = helper.read(), []
                for n in range(args.rounds):
                    helper.ask("clear")
                    done.append(measure(ready, n))
            for n, replies in enumerate(done):
                collect(n, replies, {a["arm"]: Path(a["trace"]) for a in ready["arms"]})
        else:  # a fresh process per round, with the shipped limit of 30 searches a minute
            for n in range(args.rounds):
                folder = args.out / f"{delay}ms-{n + 1}"
                with service(args.arms, folder, delay) as helper:
                    ready = helper.read()
                    replies = measure(ready, n)
                collect(n, replies, {a["arm"]: Path(a["trace"]) for a in ready["arms"]})

        arms = {}
        for arm, rows in samples.items():
            mine = {r["request_id"] for r in rows if r["control"]}
            arms[arm] = {"control": summary([r for r in rows if r["control"]], [t for t in traces[arm] if t["request_id"] in mine]),
                         "variants": summary([r for r in rows if not r["control"]], [t for t in traces[arm] if t["request_id"] not in mine])}
        block = report["delays"][f"{delay} ms"] = {"arms": arms}
        for off, on in (("A", "B"), ("C", "D")):
            if {off, on} <= set(args.arms):
                a, b = ([r for r in samples[arm] if r["control"]] for arm in (off, on))
                paired = [(x["server"]["attempt_count"], y["server"]["attempt_count"]) for x, y in zip(a, b, strict=True)
                          if x["outcome"] == y["outcome"] == "results" and x["server"] and y["server"]]
                block[f"{off} against {on}"] = {
                    "paired_deliveries": len(paired), "attempts_avoided": sum(x - y for x, y in paired),
                    # One difference per round. Five are too few for an interval, so all of them are shown.
                    **{f"{k}_saved_per_round": [round(m[off][k] - m[on][k], 1) for m in repeats] for k in ("eligible_repeats_ms", "whole_control_ms")}}
    report["problems"] = problems
    report["gate"] = "FAIL" if problems else "pass"
    (args.out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 1 if problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("run", help="the scripted control, off the phone")
    p.add_argument("--arms", default="AB", help="AB, or letters of CDE with --target")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--delays", type=int, nargs="+", default=[0, 500], metavar="MS", help="of the scripted Claude")
    p.add_argument("--target", help="C to E: the disposable local HOST/DBNAME that STARFISH_DATABASE_URL reaches")
    p.add_argument("--out", type=Path, required=True, help="a new folder; keep it untracked")
    p = commands.add_parser("export", help="copy only the timing fields out of a phone's log")
    p.add_argument("--log", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p = commands.add_parser("join", help="match a phone's attempts to server traces")
    p.add_argument("--client", type=Path, required=True)
    p.add_argument("--server", type=Path, nargs="+", required=True, help="trace files or saved host logs")
    p.add_argument("--controlled", action="store_true", help="the server had no other traffic, so every trace must be explained")
    p.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists. Choose a new one")
    if args.command == "run":
        serve = set(args.arms) & set("CDE")
        if not args.arms or set(args.arms) - set("ABCDE") or (serve and set("AB") & set(args.arms)) or bool(serve) != bool(args.target):
            parser.error("--arms is AB, A or B without --target, or letters of CDE with it")
        if args.rounds < 1 or min(args.delays) < 0:
            parser.error("--rounds must be at least 1 and --delays not negative")
        return run(args)
    if args.command == "export":
        events, bad = read_events(args.log.read_text(encoding="utf-8", errors="replace").splitlines())
        args.out.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        print(f"{len(events)} records kept, {bad} malformed ones dropped")
        return 1 if bad or not events else 0
    events, bad = read_events(args.client.read_text(encoding="utf-8").splitlines())
    traces = read_traces([line for f in args.server for line in f.read_text(encoding="utf-8", errors="replace").splitlines()])
    rows, problems = join(attempts_of(events), traces, args.controlled)
    if bad:
        problems.append(f"{bad} malformed client records")
    if not rows:
        problems.append("no client attempts, so there are no mobile results")
    received = {r["request_id"] for r in rows}
    report = {"summary": summary(rows, traces if args.controlled else [t for t in traces if t["request_id"] in received]),
              "server_traces_of_others": sum(t["request_id"] not in received for t in traces), "problems": problems, "attempts": rows}
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "attempts"}, indent=1))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
