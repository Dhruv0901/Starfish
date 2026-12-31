"""Compare the live server with the search cache off and on, over real HTTP, with a scripted Claude. No paid calls.

    python Scripts/cache_bench.py --retrieval off --out .starfish-local/cache-off.json
    python Scripts/cache_bench.py --retrieval serve --target 127.0.0.1/starfish_s0 --out .starfish-local/cache-serve.json

`off` needs requirements.txt only. `serve` needs a local database holding snapshot S0 in STARFISH_DATABASE_URL, and moves
its generation with an UPDATE that matches no row. Both sides get the same requests in the same order. Every answer is
compared with the uncached one, and every count comes from that request's own trace, matched by request ID.
The repeat rates are chosen here. They say nothing about how often real shoppers repeat a search.
"""
import argparse
import hashlib
import json
import os
import platform
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from itertools import batched
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "Scripts")]
from live_http import FakeClaude, LiveServer  # noqa: E402
from routing_bench import labelled, paired_ci  # noqa: E402

<<<<<<< HEAD
=======
from shopping_assistant import INPUTS  # noqa: E402
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant.retrieval_bench import percentile  # noqa: E402
from shopping_assistant.search_cache import SearchCache, load_policy  # noqa: E402

TOP, SEED, OVERHEAD_BUDGET_MS = 6, 34, 5.0
RATES = (0, 25, 50, 90)


class Scripted(FakeClaude):
    """A different, repeatable answer for every request, after a fixed delay. A wrong replay cannot go unnoticed."""

    def __init__(self, delay=0.0):
        super().__init__()
        self.delay = delay

    def generate(self, system_prompt, user_payload, output_schema):
        time.sleep(self.delay)
        mark = hashlib.sha256(user_payload.encode("utf-8")).hexdigest().translate(str.maketrans("0123456789", "ghijklmnop"))
        self.products = [{"name": f"Item {mark[:12]} {'abcdefghij'[n]}", "description": "A grocery product.", "reason": "It fits."}
                         for n in range(TOP)]
        return super().generate(system_prompt, user_payload, output_schema)


class Clock:
    """Real time that can also be moved forward, or frozen."""

    def __init__(self, frozen=False):
        self.offset, self.frozen = 0.0, time.monotonic() if frozen else None

    def __call__(self):
        return (self.frozen if self.frozen is not None else time.monotonic()) + self.offset


class Side:
    """One server. `ask` times the whole request and the handler alone."""

    def __init__(self, folder, name, retrieval, cache_mode, delay=0.0, **options):
        self.clock = options.pop("clock", None) or Clock()
        self.cache = SearchCache(cache_mode, clock=self.clock, **options) if cache_mode != "off" else None
        self.provider, self.router, self.freshness = Scripted(delay), None, 0
        if retrieval == "serve":
            from shopping_assistant.catalogue import make_router
            self.router = make_router("serve", os.environ)
            state = self.router._state

            def counted(*args):
                self.freshness += 1
                return state(*args)
            self.router._state = counted
            self.router.start().join()
            if self.router.model != "ready":
                raise SystemExit(f"the model did not load: {self.router.model}")
        self.server = LiveServer(self.provider, self.router, folder / f"{name}.jsonl", searches_per_minute=10**9, cache=self.cache)
        self.handler_ms, handler = {}, self.server.server.RequestHandlerClass
        post, send = handler.do_POST, handler._send

        def timed_send(this, status, body):
            this.request_id = body.get("request_id")
            send(this, status, body)

        def timed_post(this):
            started = time.perf_counter()
            post(this)
            self.handler_ms[this.request_id] = (time.perf_counter() - started) * 1000
        handler._send, handler.do_POST = timed_send, timed_post

    def reset(self):
        if self.cache:
            self.cache.clear()
            self.cache.stats.update(dict.fromkeys(self.cache.stats, 0))

    def ask(self, prompt, top_n=TOP):
        body = json.dumps({"prompt": prompt, "top_n": top_n}).encode()
        started = time.perf_counter()
        status, envelope = self.server.send(body)
        return {"prompt": prompt, "wall_ms": (time.perf_counter() - started) * 1000, "status": status,
                "id": envelope["request_id"], "version": envelope["schema_version"], "data": envelope["data"]}

    def attach(self, samples):
        """Give each sample its own trace, by request ID."""
        wanted, deadline = {s["id"] for s in samples}, time.monotonic() + 10
        while True:
            records = [r for r in self.server.traces() if r["request_id"] in wanted]
            if len(records) >= len(wanted) and wanted <= self.handler_ms.keys() or time.monotonic() > deadline:
                break
            time.sleep(0.01)
        if len(records) != len(samples) or len(wanted) != len(samples):
            raise SystemExit("expected exactly one trace and one ID per request")
        by_id = {r["request_id"]: r for r in records}
        for s in samples:
            s["trace"], s["server_ms"] = by_id[s["id"]], self.handler_ms[s["id"]]
        return samples


# --- workloads, frozen by the seed before anything is timed ----------------------------------------------------------

def pools(retrieval):
    """Requests by how the cache should treat them. Free-form ones come from the public label files."""
    listed = sorted(load_policy()[0])
<<<<<<< HEAD
    cases = labelled([ROOT / "data" / "routing-cases.jsonl"], True)
=======
    cases = labelled([INPUTS / "routing-cases.jsonl"], True)
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
    free = sorted({c["query"] for c in cases} - set(listed))
    if retrieval == "off":
        return {"eligible": listed, "free": free}
    named = [c["query"] for c in cases if c.get("exact") and c["query"] in free]
    return {"eligible": listed, "named": named, "free": [q for q in free if q not in named]}


def schedule(pool, rate, count, rng, mix):
    """`count` requests of which `rate`% repeat an earlier one. New ones are drawn from the pools in proportion to `mix`."""
    unique = count - round(count * rate / 100)
    fresh = []
    for kind, share in mix.items():
        fresh += rng.sample(pool[kind], min(len(pool[kind]), round(unique * share)))
    rng.shuffle(fresh)
    repeats = [False] * len(fresh) + [True] * (count - len(fresh))
    head, tail = repeats[:1], repeats[1:]
    rng.shuffle(tail)
    out = []
    for again in head + tail:
        # From the distinct requests so far, not from the history, where a few early ones would crowd out the rest.
        out.append(rng.choice(list(dict.fromkeys(out))) if again else fresh.pop())
    return out


# --- checking and counting -------------------------------------------------------------------------------------------

def good(s):
    return s["status"] == 200 and s["trace"]["http_write_ok"] and bool(s["data"])


def compare(off, on, failures, label):
    """Every cached-side answer must equal the uncached one, and every free Claude answer needs its evidence."""
    for a, b in zip(off, on, strict=True):
        t = b["trace"]
        reused = t["cache_status"] in ("hit", "coalesced") and t["cache_kind"] == "model"
        problems = []
        if not (good(a) and good(b)):
            problems.append(f"unsuccessful ({a['status']}, {b['status']})")
        elif (a["data"], a["version"]) != (b["data"], b["version"]):
            problems.append("the answer differs from the uncached one")
        if a["trace"]["cache_status"] != "disabled":
            problems.append("the baseline used a cache")
        if good(b) and t["attempt_count"] != int(t["answer_source"] == "model_suggestion" and not reused):
            problems.append("the provider call count disagrees with the trace")
        if not t["attempt_count"] and any(t[k] is not None for k in ("model_id", "provider_request_id", "input_tokens", "provider_call_ms")):
            problems.append("provider details on a request that made no call")
        failures += [{"where": label, "prompt": b["prompt"], "why": why} for why in problems]


def spread(values):
    values = [v for v in values if v is not None]
    return {"n": len(values), "median": round(percentile(values, 50), 3), "p95": round(percentile(values, 95), 3)} if values else None


def route(t):
    if t["cache_status"] in ("hit", "coalesced"):
        return f"{t['cache_kind']} {t['cache_status']}"
    return {"catalogue": "catalogue search", "model_suggestion": "Claude call"}.get(t["answer_source"], "error")


def timings(samples):
    groups = {}
    for s in samples:
        groups.setdefault(route(s["trace"]), []).append(s)
    fields = {"retrieval_ms": "retrieval_ms", "provider_ms": "provider_call_ms", "lookup_ms": "cache_lookup_ms", "wait_ms": "cache_wait_ms"}
    return {name: {"wall_ms": spread([s["wall_ms"] for s in rows]), "server_ms": spread([s["server_ms"] for s in rows]),
                   **{k: spread([s["trace"][f] for s in rows]) for k, f in fields.items()}} for name, rows in sorted(groups.items())}


def tally(off, on, side, listed):
    """Incremental calls avoided compares the two sides request by request, on answers that both delivered."""
    pairs = [(a["trace"]["attempt_count"], b["trace"]["attempt_count"]) for a, b in zip(off, on) if good(a) and good(b)]
    base, now = sum(a for a, _ in pairs), sum(b for _, b in pairs)
    t, seen, offered, eligible = [s["trace"] for s in on], set(), 0, 0
    for s in on:
        offered += s["prompt"] in seen
        eligible += s["prompt"] in seen and s["prompt"] in listed
        seen.add(s["prompt"])
    searched = [r for r in t if r["engine_route"] and r["cache_kind"] != "catalogue" or r["cache_catalogue"] == "miss"]
    return {
        "requests": len(on), "unique": len(seen), "successes": sum(map(good, on)), "errors": sum(not good(s) for s in on),
        "offered_repeats": offered, "repeats_on_the_model_list": eligible, "requests_on_the_model_list": sum(s["prompt"] in listed for s in on),
        "model_hits": sum(route(r) == "model hit" for r in t), "followers": sum(r["cache_status"] == "coalesced" for r in t),
        "catalogue_hits": sum(route(r) == "catalogue hit" for r in t),
        "outcomes": dict(Counter(f"{r['cache_kind']} {r['cache_status']} {r['cache_reason']}" for r in t)),
        "provider_calls": {"off": sum(s["trace"]["attempt_count"] for s in off), "on": sum(r["attempt_count"] for r in t)},
        "calls_avoided": base - now, "matched_baseline_calls": base,
        "calls_avoided_share": f"{(base - now) / base:.0%}" if base else "not applicable",
        "full_searches": {"off": sum(bool(s["trace"]["engine_route"]) for s in off), "on": len(searched)} if side.router else None,
        "freshness_queries": side.freshness if side.router else None,
        "store": dict(side.cache.stats),
    }


def add(total, part):
    """Sum the runs. Peaks are maxima; the share is worked out again at the end."""
    for k, v in part.items():
        if isinstance(v, dict):
            total[k] = add(total.get(k) or {}, v)
        elif k.startswith("peak"):
            total[k] = max(total.get(k, 0), v)
        elif isinstance(v, int):
            total[k] = total.get(k, 0) + v
        else:
            total.setdefault(k, v)
    return total


# --- what is measured ------------------------------------------------------------------------------------------------

def replay(off, on, runs, rng, failures, label, listed):
    """Each run starts with an empty cache. The two sides alternate per request, in random order, so drift hits both."""
    total, a_all, b_all = {}, [], []
    for prompts in runs:
        on.reset()
        on.freshness = 0
        a, b = [], []
        for prompt in prompts:
            for side, out in rng.sample([(off, a), (on, b)], 2):
                out.append(side.ask(prompt))
        off.attach(a), on.attach(b)
        compare(a, b, failures, label)
        add(total, tally(a, b, on, listed))
        a_all += a
        b_all += b
    if total["matched_baseline_calls"]:
        total["calls_avoided_share"] = f"{total['calls_avoided'] / total['matched_baseline_calls']:.0%}"
    first = {}
    for a, b in zip(a_all, b_all):
        first.setdefault((a["prompt"], route(b["trace"])), (a["wall_ms"], b["wall_ms"]))
    total["runs"] = len(runs)
    total["timings"] = {"off": timings(a_all), "on": timings(b_all)}
    total["all_requests_server_ms"] = {"off": spread([s["server_ms"] for s in a_all]), "on": spread([s["server_ms"] for s in b_all])}
    total["all_requests_wall_ms"] = {"off": spread([s["wall_ms"] for s in a_all]), "on": spread([s["wall_ms"] for s in b_all])}
    return total, a_all, b_all


def overhead(off, on, pool, rng, failures, listed, runs):
    """Unique requests only, so nothing can be saved. What does looking, keying and storing cost?"""
    count = min(len(pool["eligible"]), 50)
    prompts = [rng.sample(pool["eligible"], count) + rng.sample(pool["free"], count) for _ in range(runs)]
    [rng.shuffle(p) for p in prompts]
    total, a, b = replay(off, on, prompts, rng, failures, "unique", listed)
    if total["model_hits"] + total["catalogue_hits"] + total["followers"]:
        failures.append({"where": "unique", "prompt": None, "why": "a unique request was answered from the cache"})
    p95 = [percentile([s["server_ms"] for s in side], 95) for side in (a, b)]
    pairs = [(x["server_ms"], y["server_ms"]) for x, y in zip(a, b)]
    boot, resampled = random.Random(SEED), []
    for _ in range(2000):
        chosen = boot.choices(pairs, k=len(pairs))
        resampled.append(percentile([y for _, y in chosen], 95) - percentile([x for x, _ in chosen], 95))
    resampled.sort()
    return total | {"added_p95_server_ms": round(p95[1] - p95[0], 3), "added_p95_ci95": [round(resampled[50], 3), round(resampled[1949], 3)],
                    "added_median_server_ms": paired_ci(pairs), "budget_ms": OVERHEAD_BUDGET_MS}


def together(off, on, failures, rounds, clients=8):
    """The same request from several shoppers at once. In `serve`, more shoppers than catalogue workers means some find the
    pool busy. Those go to Claude on their own by design, so what must be true is one shared call per round."""
    out = {"clients": clients, "rounds": rounds, "configured_delay_ms": on.provider.delay * 1000}
    sides = {}
    for name, side in (("off", off), ("on", on)):
        samples = []
        for _ in range(rounds):
            side.reset()
            barrier, answers = threading.Barrier(clients), []

            def shopper():
                barrier.wait()
                answers.append(side.ask("milk"))
            threads = [threading.Thread(target=shopper) for _ in range(clients)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            samples += answers
        sides[name] = side.attach(samples)
        out[name] = {"provider_calls": sum(s["trace"]["attempt_count"] for s in samples), "wall_ms": spread([s["wall_ms"] for s in samples]),
                     "timings": timings(samples)}
    compare(sides["off"], sides["on"], failures, "simultaneous")
    traces = [s["trace"] for s in sides["on"]]
    out |= {"leaders": sum(t["cache_status"] == "miss" for t in traces), "followers": sum(t["cache_status"] == "coalesced" for t in traces),
            "hits": sum(t["cache_status"] == "hit" for t in traces),
            "went_alone": dict(Counter(t["route_reason"] for t in traces if t["cache_status"] == "bypass"))}
    if out["leaders"] != rounds or out["on"]["provider_calls"] != rounds + sum(out["went_alone"].values()):
        failures.append({"where": "simultaneous", "prompt": "milk", "why": f"{out['leaders']} shared calls in {rounds} rounds"})
    return out


def lifecycle(on, retrieval, move_generation, failures, rounds):
    """One stored answer through each event. The outcome after every step is fixed in advance."""
    prompt, kind, lifetime = ("Tim Tam Double Coat 200g", "catalogue", 300) if retrieval == "serve" else ("milk", "model", 60)
    steps = {}

    def step(name, wanted):
        s = on.attach([on.ask(prompt)])[0]
        got = (s["trace"]["cache_status"], s["trace"]["cache_reason"])
        steps.setdefault(name, []).append(s)
        if got != wanted:
            failures.append({"where": f"lifecycle {name}", "prompt": prompt, "why": f"{got}, not {wanted}"})
    for _ in range(rounds):
        on.reset()
        step("first miss", ("miss", None))
        step("warm hit", ("hit", None))
        on.clock.offset += lifetime
        step("after expiry", ("miss", "expired"))
        step("hit again", ("hit", None))
        move_generation() if retrieval == "serve" else on.cache.clear()
        step("after invalidation", ("miss", None))
        if retrieval == "serve":  # the database goes away with a good answer in store
            router, connect = on.router, on.router.connect

            def down():
                raise OSError
            while not router.idle.empty():
                router.idle.get_nowait().close()
            router.connect = down
            step("during an outage", ("bypass", "degraded" if prompt in on.cache.prompts else "ineligible"))
            router.connect = connect
            step("after recovery", ("hit", None))
    return {name: {"route": sorted({route(s["trace"]) for s in rows}), "wall_ms": spread([s["wall_ms"] for s in rows]),
                   "retrieval_ms": spread([s["trace"]["retrieval_ms"] for s in rows]), "sql_ms": spread([s["trace"]["sql_ms"] for s in rows])}
            for name, rows in steps.items()}


def arithmetic(folder, failures):
    """Retrieval off, an invented list of 100 requests and a frozen clock, so every count is known in advance."""
    def run(side, prompts):
        # This control checks counts only. Let each group finish logging before slow writes fill the 32 HTTP slots.
        samples = []
        for group in batched(prompts, 20):
            samples.extend(side.attach([side.ask(p) for p in group]))
        return samples

    names_ = [f"synthetic item {n}" for n in range(100)]
    policy = folder / "synthetic-policy.toml"
    policy.write_text(f"prompts = {json.dumps(names_)}\n", encoding="utf-8")
    out = {}
    for label, prompts, wanted in (("20 requests, 5 times each", names_[:20] * 5, (100, 20, 80)), ("100 different requests", names_, (100, 100, 0))):
        off = Side(folder, f"arith-off-{len(out)}", "off", "off")
        on = Side(folder, f"arith-on-{len(out)}", "off", "model", policy_path=policy, clock=Clock(frozen=True))
        a, b = run(off, prompts), run(on, prompts)
        compare(a, b, failures, label)
        got = off.provider.calls, on.provider.calls, sum(s["trace"]["cache_status"] == "hit" for s in b)
        out[label] = dict(zip(("calls_off", "calls_on", "hits"), got))
        if got != wanted:
            failures.append({"where": label, "prompt": None, "why": f"{got}, not {wanted}"})
        off.server.close(), on.server.close()
    return out


def peak_mb(pid):
    """Peak resident memory of a process, from the operating system."""
    if sys.platform != "win32":
        text = Path(f"/proc/{pid}/status").read_text()
        return round(int(text.split("VmHWM:")[1].split()[0]) / 1024, 1)
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
            "peak_set", "set", "pp", "p", "pn", "n", "pagefile", "peak_pagefile")]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle, c = k.OpenProcess(0x1000, False, pid), Counters(cb=ctypes.sizeof(Counters))
    try:
        if not k.K32GetProcessMemoryInfo(handle, ctypes.byref(c), c.cb):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k.CloseHandle(handle)
    return round(c.peak_set / 1024 / 1024, 1)


# Each prints its own process ID first: on Windows a virtual environment's python.exe is only a launcher.
SERVE = "import os, sys; print(os.getpid(), flush=True); from shopping_assistant.server import main; main(sys.argv[1:])"
FILL = """
import os, sys
print(os.getpid(), flush=True)
from shopping_assistant import server
from shopping_assistant.search_cache import SearchCache
if sys.argv[1] == "full":
    cache = SearchCache("model")
    for n in range(2000):
        cache.put("model", n.to_bytes(32, "big"), os.urandom(8192), 0)
    print(len(cache.entries), cache.stats["bytes"], flush=True)
else:
    print(0, 0, flush=True)
sys.stdin.read()
"""


def processes(rounds):
    """Real server processes, retrieval off: time to answer /healthz, and memory. Then one with a full store."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STARFISH", "ANTHROPIC", "MODEL_"))} | {
        "PYTHONPATH": str(ROOT / "src"), "ANTHROPIC_API_KEY": "unused", "ANTHROPIC_MODEL": "unused", "STARFISH_TESTER_CODE": "unused"}
    ready, memory = {"off": [], "model": []}, {"off": 0, "model": 0}
    for _ in range(rounds):
        for mode in ready:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            started = time.perf_counter()
            child = subprocess.Popen([sys.executable, "-c", SERVE, "--mode", "live", "--port", str(port)], text=True,
                                     env=env | {"STARFISH_SEARCH_CACHE_MODE": mode}, stdout=subprocess.PIPE, cwd=ROOT)
            try:
                pid = int(child.stdout.readline())
                while True:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1).read()
                        break
                    except OSError:
                        if time.perf_counter() - started > 60 or child.poll() is not None:
                            raise SystemExit("the server process did not start") from None
                        time.sleep(0.02)
                ready[mode].append(round((time.perf_counter() - started) * 1000))
                memory[mode] = max(memory[mode], peak_mb(pid))
            finally:
                child.kill()
                child.wait()
    out = {mode: {"ready_ms": sorted(ready[mode]), "peak_memory_mb": memory[mode]} for mode in ready}
    for state in ("empty", "full"):
        child = subprocess.Popen([sys.executable, "-c", FILL, state], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT)
        pid = int(child.stdout.readline())
        entries, stored = map(int, child.stdout.readline().split())
        out[f"store {state}"] = {"entries": entries, "stored_bytes": stored, "peak_memory_mb": peak_mb(pid)}
        child.communicate("")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--retrieval", choices=("off", "serve"), default="off")
    parser.add_argument("--target", help="serve only: the disposable local HOST/DBNAME that STARFISH_DATABASE_URL reaches")
    parser.add_argument("--requests", type=int, default=40, help="per run of each repeat rate")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--delay-ms", type=int, default=50, help="of the second scripted Claude")
    parser.add_argument("--out", type=Path, required=True, help="raw samples hold queries, so keep this untracked")
    args = parser.parse_args(argv)
    if args.runs < 1 or args.requests < 10:
        parser.error("--runs must be at least 1 and --requests at least 10")
    if args.out.exists():
        parser.error(f"{args.out} exists. Choose a new file")
    snapshot, writer = None, None
    if args.retrieval == "serve":
        from shopping_assistant import retrieval
        from shopping_assistant.retrieval_au_bench import verify_snapshot
        writer = retrieval.connect()
        actual = f"{writer.info.host}/{writer.info.dbname}"
        if actual != args.target or writer.info.host not in ("127.0.0.1", "localhost", "::1"):
            parser.error(f"--target must name the local database in STARFISH_DATABASE_URL (it reaches {actual})")
        snapshot = verify_snapshot(writer, "s0", [])[0]["sha256"]

    def move_generation():
        writer.execute("UPDATE listings SET title = title WHERE false")

    folder, rng, failures = Path(tempfile.mkdtemp()), random.Random(SEED), []
    pool, listed, mode = pools(args.retrieval), load_policy()[0], "model" if args.retrieval == "off" else "both"
    half = {"eligible": 0.5, "free": 0.5} if args.retrieval == "off" else {"eligible": 0.34, "named": 0.33, "free": 0.33}
    work = {f"{rate}% repeats": [schedule(pool, rate, args.requests, rng, half) for _ in range(args.runs)] for rate in RATES}
    work["50% repeats, mostly free-form"] = [schedule(pool, 50, args.requests, rng, {"eligible": 0.1, "free": 0.9}) for _ in range(args.runs)]
<<<<<<< HEAD
    public = [c["query"] for c in labelled([ROOT / "data" / "routing-cases.jsonl"], True)]
=======
    public = [c["query"] for c in labelled([INPUTS / "routing-cases.jsonl"], True)]
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
    report = {
        "retrieval": args.retrieval, "cache_mode": mode, "snapshot": snapshot, "seed": SEED, "runs": args.runs,
        "workload_sha256": hashlib.sha256(json.dumps(work).encode("utf-8")).hexdigest(),
        "machine": {"platform": platform.platform(), "cpus": os.cpu_count(), "python": platform.python_version()},
        "policy": {"requests_listed": len(listed), "public_prompts_listed": f"{sum(q in listed for q in public)}/{len(public)}"}}

    off, on = Side(folder, "off", args.retrieval, "off"), Side(folder, "on", args.retrieval, mode)
    for side in (off, on):
        side.attach([side.ask(p) for p in ("milk", "Tim Tam Double Coat 200g", "something for a picnic")])  # warm sockets and pools
    report["unique_requests"] = overhead(off, on, pool, rng, failures, listed, args.runs)
    raw = {}
    report["repeats"] = {}
    for name, runs in work.items():
        report["repeats"][name], a, b = replay(off, on, runs, rng, failures, name, listed)
        raw[name] = {"off": a, "on": b}
    report["lifecycle"] = lifecycle(on, args.retrieval, move_generation, failures, args.runs)
    off.server.close(), on.server.close()

    slow = [Side(folder, f"slow-{m}", args.retrieval, m, delay=args.delay_ms / 1000) for m in ("off", mode)]
    report["fixed_delay"] = {"configured_delay_ms": args.delay_ms,
                             "50% repeats": replay(*slow, work["50% repeats"], rng, failures, "fixed delay", listed)[0]}
    report["simultaneous"] = together(*slow, failures, args.runs)
    [s.server.close() for s in slow]
    if args.retrieval == "off":
        report["arithmetic"] = arithmetic(folder, failures)
        report["processes"] = processes(3)
        report["overhead_gate"] = "pass" if report["unique_requests"]["added_p95_server_ms"] <= OVERHEAD_BUDGET_MS else "FAIL"
    report["wrong_or_failed"] = len(failures)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"report": report, "failures": failures, "raw": raw}, indent=1), encoding="utf-8")
    print(json.dumps(report | {"failures": failures[:20]}, indent=1))
    return 1 if failures or report.get("overhead_gate") == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
