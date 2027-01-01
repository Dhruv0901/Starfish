"""Special step: run regression cases offline, and measure what collection costs a search.

    python Scripts/eval_bench.py regressions FILE_OR_FOLDER [--answers check|known_bad|corrected|constraints]
    python Scripts/eval_bench.py capture [--url postgresql://...] [--requests 400] [--out report.json]

`regressions` sends each made-up request through the real harness with a scripted provider that gives a controlled answer.
This tests the checks and our own handling, never how well Claude searches. `check` wants every known-bad answer to fail and
every corrected one to pass. `constraints` puts the known-bad answer through the product's own constraint rules, as the
live `serve` mode does, and wants it to pass afterwards. Exit code 1 means a case failed.

`capture` compares three matched rounds with collection off and on, on loopback. It lifts the test server's search limit,
which the shipped server keeps. It never calls Claude."""

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
sys.stdout.reconfigure(encoding="utf-8")

from shopping_assistant.evaluation import regression  # noqa: E402
from shopping_assistant.harness import execute  # noqa: E402
from shopping_assistant.provider import ProviderResult  # noqa: E402


# --- regression cases --------------------------------------------------------------------------------------------------

class Scripted:
    def __init__(self, products):
        self.products = products

    def generate(self, system_prompt, user_payload, output_schema):
        short = len(self.products) < json.loads(user_payload)["request"]["top_n"]
        return ProviderResult(json.dumps({
            "interpreted_description": "A made-up request.", "assumptions": [], "shortfall_reason": "Few products fit." if short else None,
            "products": [{**p, "reason": "Scripted."} for p in self.products]}), "end_turn")


class Constraints:
    """The live router's last step on a Claude answer, with no catalogue behind it."""
    mode = "serve"

    def route(self, request, respond, cache=None):
        from types import SimpleNamespace
        return SimpleNamespace(envelope=None, trace={})

    def enforce(self, answer, request, routed):
        from shopping_assistant.routing import keep_constraints
        return keep_constraints(answer, request["prompt"], request["top_n"])[0]


def answer(case, name, router=None):
    envelope, _ = execute(case["input"], Scripted(case["answers"][name]), "mock", router)
    if envelope["status"] != "ok":
        return [envelope["error"]["message"]]
    return regression.failures(case, envelope["data"]["products"])


def regressions(args):
    files = sorted(args.path.glob("regression-*.json")) if args.path.is_dir() else [args.path]
    bad = not files
    for file in files:
        try:
            case = regression.clean(json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            print(f"INVALID  {file.name}: {exc}")
            bad = True
            continue
        if args.answers == "check":
            broken, fixed = answer(case, "known_bad"), answer(case, "corrected")
            why = ([] if broken else ["the known-bad answer passed"]) + fixed
        else:
            why = answer(case, "known_bad", Constraints()) if args.answers == "constraints" else answer(case, args.answers)
        bad |= bool(why)
        print(f"{'FAIL' if why else 'PASS'}     {case['title']}" + "".join(f"\n         {w}" for w in why))
    print(f"{len(files)} case{'' if len(files) == 1 else 's'}, answers: {args.answers}")
    return int(bad)


# --- cost of collection -----------------------------------------------------------------------------------------------------

def percentiles(values):
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return {"p50": round(cuts[49], 3), "p95": round(cuts[94], 3), "p99": round(cuts[98], 3), "n": len(values)}


def round_of(url, delay, requests, clients, limit):
    """One round: client wall time, and the whole time the handler held its thread, with the work after the response."""
    from live_http import FakeClaude, LiveServer
    from http.client import RemoteDisconnected
    from shopping_assistant import server as live
    from shopping_assistant.evaluation import make_capture
    capture = url and make_capture({"STARFISH_EVAL_MODE": "review", "STARFISH_EVAL_INGEST_URL": url, "STARFISH_EVAL_ENVIRONMENT": "bench",
                                    "STARFISH_EVAL_QUEUE_SIZE": "2000"})
    if capture:
        deadline = time.monotonic() + 10
        while not capture.allowed_until and time.monotonic() < deadline:
            time.sleep(0.05)
        if not capture.allowed_until:
            raise SystemExit("New shared text is off in that database, or it cannot be reached")
    products = [{"name": f"Brand {i} Crunchy Oat Biscuits", "description": f"Oat biscuits with honey, {200 + i} g pack.",
                 "reason": "They are crunchy and made with oats, as described."} for i in range(6)]

    class Slow(FakeClaude):
        def generate(self, *a):
            time.sleep(delay)
            return super().generate(*a)

    held, make = [], live.make_handler

    def timed(*a, **k):
        class Timed(make(*a, **k)):
            def do_POST(self):
                began = time.perf_counter()
                super().do_POST()
                held.append((time.perf_counter() - began) * 1000)
        return Timed

    import live_http
    live_http.make_handler = timed
    try:
        with tempfile.TemporaryDirectory() as folder:
            service = LiveServer(Slow(products), None, Path(folder) / "t.jsonl", capture=capture, searches_per_minute=limit)
            wall, refused = [], []

            def ask(i):
                began = time.perf_counter()
                body = json.dumps({"prompt": f"Crunchy oat biscuits for the office, 200 g, number {i}", "top_n": 6}).encode()
                while True:
                    try:
                        status, _ = service.send(body, headers=[("X-Starfish-Eval-Opt-In", "v1")])
                        break
                    except (RemoteDisconnected, ConnectionError):  # the server closes connections past its 32 threads
                        refused.append(i)
                        time.sleep(0.005)
                wall.append((time.perf_counter() - began) * 1000)
                assert status == 200
            for i in range(5):
                ask(i)
            wall.clear(), held.clear(), refused.clear()
            cpu, began = time.process_time(), time.perf_counter()
            with ThreadPoolExecutor(clients) as pool:
                list(pool.map(ask, range(requests)))
            seconds = time.perf_counter() - began
            cpu = time.process_time() - cpu
            deadline = time.monotonic() + 5
            while len(held) < requests and time.monotonic() < deadline:
                time.sleep(0.01)
            service.close()
    finally:
        live_http.make_handler = make
        if capture:
            capture.close(10)
    return {"client_ms": wall, "handler_ms": held, "per_second": requests / seconds, "cpu_ms_each": cpu * 1000 / requests, "refused": len(refused),
            "health": capture.health() if capture else None}


def capture(args):
    report = {"machine": {"system": platform.platform(), "cpu": platform.processor(), "cores": os.cpu_count(), "python": platform.python_version()},
              "rounds": 3, "workloads": {}}
    for name, delay, clients, requests, limit in (
            ("pilot: the shipped limit of 30 a minute, provider 100 ms", 0.1, 1, 25, 30), ("limiter bypassed, instant provider", 0.0, 1, args.requests, 10 ** 9),
            ("limiter bypassed, instant provider, 8 clients", 0.0, 8, args.requests, 10 ** 9),
            ("limiter bypassed, provider 100 ms, 8 clients", 0.1, 8, args.requests, 10 ** 9)):
        rounds = {"off": [], "on": []}
        for i in range(3):
            for side in (("off", "on") if i % 2 == 0 else ("on", "off")):  # alternate, so drift falls on both
                rounds[side].append(round_of(args.url if side == "on" else None, delay, requests, clients, limit))
        out = {"requests_per_round": requests}
        for side, results in rounds.items():
            out[side] = {k: percentiles([v for r in results for v in r[k]]) for k in ("client_ms", "handler_ms")} | {
                k: round(statistics.median(r[k] for r in results), 2) for k in ("per_second", "cpu_ms_each")} | {"refused": sum(r["refused"] for r in results)}
        out["added_handler_p95_ms"] = [round(percentiles(b["handler_ms"])["p95"] - percentiles(a["handler_ms"])["p95"], 3)
                                       for a, b in zip(rounds["off"], rounds["on"])]
        out["queue"] = {k: sum(r["health"].get(k, 0) for r in rounds["on"]) for k in ("queued", "sent", "retries", "dropped_queue_full", "dropped_unreachable")}
        out["queue"]["peak_depth"] = max(r["health"]["peak_depth"] for r in rounds["on"])
        report["workloads"][name] = out
    try:
        import psutil
        report["process_mb"] = round(psutil.Process().memory_info().rss / 2 ** 20)
    except ImportError:
        pass
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    jobs = parser.add_subparsers(dest="job", required=True)
    run = jobs.add_parser("regressions")
    run.add_argument("path", type=Path)
    run.add_argument("--answers", choices=["check", "known_bad", "corrected", "constraints"], default="check")
    cost = jobs.add_parser("capture")
    cost.add_argument("--url", default=os.environ.get("STARFISH_EVAL_INGEST_URL"))
    cost.add_argument("--requests", type=int, default=400)
    cost.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.job == "capture" and not args.url:
        parser.error("capture needs --url, a throwaway evaluation database")
    return regressions(args) if args.job == "regressions" else capture(args)


if __name__ == "__main__":
    sys.exit(main())
