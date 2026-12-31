"""Smoke-test a deployed API: python -m shopping_assistant.smoke https://ORIGIN [--prompt TEXT]

Reads STARFISH_TESTER_CODE from the environment or .env and never prints it. Checks /healthz, that a request
without the code is refused (no Claude call), then makes exactly one authorised live search.

--retrieval-mode shadow|serve (what the host is set to) also searches for an exact catalogue product and checks which
source answered. The response shows the source but not the number of Claude calls, so check the traces too: pass
--traces FILE for a local server, or save the host's logs and run again with --traces FILE --request-ids EXACT FALLBACK,
which sends nothing.

With STARFISH_SEARCH_CACHE_MODE on, an answer may be a stored one. The default prompt is never stored, so it still proves
that Claude is reachable. If you pass a --prompt that can be stored, add --allow-cached: the trace must then show a real
hit or shared call, and that run says nothing about Claude's health.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

from . import ROOT
from .trace import reused_model_answer

BISCUITS = "I remember two chocolate biscuits with a cream centre, all covered in chocolate. What might they be?"
<<<<<<< HEAD
EXACT = "Tim Tam Double Coat 200g"  # in the tracked starter batch, so in every snapshot
=======
EXACT = "Tim Tam Double Coat 200g"  # in the private starter batch, so in every snapshot
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
CLAUDE = "model_suggestion"


def problems(status: int, envelope: dict, source: str = CLAUDE) -> list[str]:
    """What is wrong with an authorised live response; empty when it is a valid answer from `source`."""
    data = envelope.get("data") or {}
    found = []
    if status != 200 or envelope.get("status") != "ok":
        found.append(f"expected HTTP 200 ok, got {status} {envelope.get('error')}")
    if data.get("provider_mode") != "live":
        found.append(f"provider_mode is {data.get('provider_mode')!r}, not 'live'")
    if (envelope.get("schema_version"), data.get("product_source")) != ("1.1" if source == "catalogue" else "1.0", source):
        found.append(f"answered by {data.get('product_source')!r} (contract {envelope.get('schema_version')}), not {source!r}")
    products = data.get("products") or []
    if [p.get("rank") for p in products] != list(range(1, len(products) + 1)):
        found.append("products are not ranked 1..n")
    if not products and not data.get("shortfall_reason"):
        found.append("no products and no shortfall_reason")
    return found


def trace_problems(lines, request_id: str, mode: str, prompt: str, source: str, allow_cached: bool = False) -> list[str]:
    """What the server's own record of that request contradicts. Log exports may prefix or mix in other lines."""
    record = None
    for line in lines:
        try:
            found = json.loads(line[line.index("{"):])
        except ValueError:
            continue
        if found.get("request_id") == request_id:
            record = found
    if record is None:
        return [f"no trace for request_id {request_id}"]
    free = source == "catalogue" or (allow_cached and reused_model_answer(record))
    expected = {"retrieval_mode": mode, "answer_source": source, "attempt_count": 0 if free else 1}
    if mode != "off":
        expected |= {"retrieval_degraded": False, "would_serve": prompt == EXACT}
    return [f"trace {k} is {record.get(k)!r}, not {v!r} (route_reason {record.get('route_reason')!r}, "
            f"cache_status {record.get('cache_status')!r})"
            for k, v in expected.items() if record.get(k) != v]


def _call(url: str, body: dict | None = None, code: str | None = None, timeout: float = 70) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"} | ({"X-Starfish-Tester-Code": code} if code else {})
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main(argv=None) -> int:
    load_dotenv(ROOT / ".env", override=False)
    parser = argparse.ArgumentParser(prog="python -m shopping_assistant.smoke")
    parser.add_argument("origin")
    parser.add_argument("--prompt", default=BISCUITS, help="a request Claude must answer")
    parser.add_argument("--retrieval-mode", choices=("off", "shadow", "serve"), default="off")
    parser.add_argument("--traces", type=Path, help="JSONL traces or a saved host log to check the requests against")
    parser.add_argument("--request-ids", nargs="+", help="check these earlier requests in --traces and send nothing")
    parser.add_argument("--allow-cached", action="store_true", help="accept a stored or shared Claude answer to --prompt")
    args = parser.parse_args(argv)
    mode = args.retrieval_mode
    searches = [] if mode == "off" else [(EXACT, "catalogue" if mode == "serve" else CLAUDE)]
    searches.append((args.prompt, CLAUDE))

    def check_traces(request_ids):
        lines = args.traces.read_text(encoding="utf-8", errors="replace").splitlines()
        return [p for rid, (prompt, source) in zip(request_ids, searches)
                for p in trace_problems(lines, rid, mode, prompt, source, args.allow_cached)]

    if args.request_ids:
        if not args.traces or len(args.request_ids) != len(searches):
            parser.error(f"--request-ids needs --traces and {len(searches)} IDs, in the order they were printed")
        found = check_traces(args.request_ids)
        print("\n".join(f"FAIL: {p}" for p in found) or "OK: the traces confirm each route and its number of Claude calls."
              + (" A stored answer does not show that Claude is reachable." if args.allow_cached else ""))
        return 1 if found else 0
    base = args.origin.rstrip("/")
    code = os.environ.get("STARFISH_TESTER_CODE", "").strip()
    if not code:
        print("Set STARFISH_TESTER_CODE in .env (the same value as on the host) first.")
        return 2

    print(f"This sends {len(searches)} authorised search(es), so at most {len(searches)} paid Claude call(s)"
          + (". The exact product should need none." if mode == "serve" else "."))
    status, body = _call(base + "/healthz")
    print(f"GET /healthz -> {status} {body}")
    status, body = _call(base + "/recommendations", {"prompt": "milk", "top_n": 6})
    print(f"POST without code -> {status} {body.get('error', {}).get('code')}")
    if status != 401:
        print("FAIL: the paid route answered without a tester code.")
        return 1

    found, request_ids = [], []
    for prompt, source in searches:
        status, envelope = _call(base + "/recommendations", {"prompt": prompt, "top_n": 6}, code)
        data = envelope.get("data") or {}
        request_ids.append(envelope.get("request_id"))
        print(f"POST with code -> {status} request_id={request_ids[-1]} provider_mode={data.get('provider_mode')} "
              f"product_source={data.get('product_source')}")
        for p in data.get("products") or []:
            print(f"  {p['rank']}. {p['name']} - {p['description']}")
        found += problems(status, envelope, source)
    if args.traces:
        time.sleep(1)  # the server writes its trace after the response
        found += check_traces(request_ids)
    for problem in found:
        print("FAIL:", problem)
    if not found:
        print("OK: live search verified; match request_id in the host logs."
              + (" A stored answer does not show that Claude is reachable." if args.allow_cached else ""))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
