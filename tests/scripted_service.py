"""The real live HTTP handler on loopback with a scripted Claude, for tests, Scripts/e2e_bench.py and a phone on USB.

    python tests/scripted_service.py --arms B --port 8000 --traces .starfish-local/step-3.5/device

One server per arm: A off/off, B off/model, C serve/off, D serve/both, E shadow/both (retrieval/cache). C to E need
STARFISH_DATABASE_URL to name a local database with snapshot S0. Prints one JSON line when ready. Reads commands from
standard input: `clear` empties the result caches, and closing it (or Ctrl+C) stops the servers.

It cannot reach Claude: no Anthropic client is ever built, its settings are removed and Python sockets are loopback only.
It is not on the import path of the shipped server.
"""
import argparse
import hashlib
import json
import os
import socket
import sys
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from live_http import CODE, FakeClaude, LiveServer  # noqa: E402

from shopping_assistant import INPUTS  # noqa: E402
from shopping_assistant.errors import AppError  # noqa: E402
from shopping_assistant.evaluation import make_capture  # noqa: E402
from shopping_assistant.search_cache import SearchCache  # noqa: E402
from shopping_assistant.server import SEARCHES_PER_MINUTE  # noqa: E402

CASES_PATH = INPUTS / "e2e-cases.toml"
ARMS = {"A": ("off", "off"), "B": ("off", "model"), "C": ("serve", "off"), "D": ("serve", "both"), "E": ("shadow", "both")}
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class ScriptedClaude(FakeClaude):
    """Counts calls and answers each case with its own products, after a fixed delay."""

    def __init__(self, cases: dict, delay: float = 0.0):
        super().__init__()
        self.cases, self.delay = cases, delay

    def generate(self, system_prompt, user_payload, output_schema):
        request = json.loads(user_payload)["request"]
        self.payloads.append(request)
        time.sleep(self.delay)
        # An unknown request still gets an answer of its own, so that a replay for another request shows.
        mark = hashlib.sha256(request["prompt"].encode("utf-8")).hexdigest()[:8]
        case = self.cases.get(request["prompt"], {"products": [[f"Scripted item {mark}", "A grocery product."]]})
        fault = {"timeout": {"error": AppError("UPSTREAM_ERROR", "The Claude API request timed out.", True)},
                 "refusal": {"stop_reason": "refusal"}, "bad_json": {"text": "{not json"}}.get(case.get("fault"), {})
        products = [{"name": n, "description": d, "reason": "It fits the request."} for n, d in case.get("products", [])]
        return FakeClaude(products, **fault).generate(system_prompt, user_payload, output_schema)


def loopback_only():
    connect = socket.socket.connect

    def guarded(sock, address):
        if isinstance(address, tuple) and address[0] not in LOOPBACK:
            raise RuntimeError("the scripted service may only use loopback")
        return connect(sock, address)
    socket.socket.connect = guarded


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arms", default="B")
    parser.add_argument("--port", type=int, default=0, help="of the first arm; 0 picks a free one")
    parser.add_argument("--delay-ms", type=int, default=0, help="of every scripted Claude call")
    parser.add_argument("--searches-per-minute", type=int, default=SEARCHES_PER_MINUTE)
    parser.add_argument("--cases", type=Path, default=CASES_PATH, help="tests/fixtures/evaluation/cases.toml needs no private file")
    parser.add_argument("--traces", type=Path, required=True, help="a folder for one new trace file per arm")
    args = parser.parse_args(argv)
    if not args.arms or set(args.arms) - set(ARMS) or len(set(args.arms)) != len(args.arms):
        parser.error("--arms takes letters from A to E, once each")
    for name in [n for n in os.environ if n.startswith("ANTHROPIC")]:
        del os.environ[name]
    os.environ["HF_HUB_OFFLINE"] = "1"
    loopback_only()
    args.traces.mkdir(parents=True, exist_ok=True)
    cases = tomllib.loads(args.cases.read_text(encoding="utf-8"))["cases"]

    servers, ready = {}, []
    for arm in args.arms:
        retrieval, caching = ARMS[arm]
        trace = args.traces / f"{arm}-server.jsonl"
        if trace.exists():
            parser.error(f"{trace} exists. Choose a new folder")
        router = None
        if retrieval != "off":
            if urlsplit(os.environ.get("STARFISH_DATABASE_URL", "")).hostname not in LOOPBACK:
                parser.error("arms C to E need STARFISH_DATABASE_URL to name a local database")
            from shopping_assistant.catalogue import make_router
            router = make_router(retrieval, os.environ)
            router.start().join()
            if router.model != "ready":
                raise SystemExit(f"the model did not load: {router.model}")
        cache = SearchCache(caching) if caching != "off" else None
        capture = make_capture(os.environ)  # None unless STARFISH_EVAL_MODE is set, as in the shipped server
        servers[arm] = LiveServer(ScriptedClaude(cases, args.delay_ms / 1000), router, trace, cache=cache, capture=capture,
                                  searches_per_minute=args.searches_per_minute,
                                  port=args.port if not ready else 0)
        servers[arm].cache, servers[arm].capture = cache, capture
        ready.append({"arm": arm, "retrieval": retrieval, "cache": caching, "trace": str(trace),
                      "origin": f"http://127.0.0.1:{servers[arm].server.server_address[1]}"})
    print(json.dumps({"code": CODE, "delay_ms": args.delay_ms, "searches_per_minute": args.searches_per_minute,
                      "arms": ready}), flush=True)
    try:
        for line in sys.stdin:
            if line.strip() == "clear":
                for server in servers.values():
                    if server.cache:
                        server.cache.clear()
            print(json.dumps({"calls": {arm: s.provider.calls for arm, s in servers.items()}}), flush=True)
    except KeyboardInterrupt:
        pass
    for server in servers.values():
        server.close()
        if server.capture:
            server.capture.close()


if __name__ == "__main__":
    main()
