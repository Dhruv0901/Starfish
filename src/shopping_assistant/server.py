"""Thin HTTP wrapper: POST /recommendations runs the same harness as the CLI and returns its envelope.

python -m shopping_assistant.server [--host 127.0.0.1] [--port 8000] [--mode mock|live] [--trace-file PATH]
Serve plain HTTP behind an HTTPS proxy or host; the Anthropic key stays in this process's environment.
GET /healthz answers without touching the provider. If STARFISH_TESTER_CODE is set (required in live mode),
POST /recommendations needs a matching X-Starfish-Tester-Code header before the harness runs.
STARFISH_RETRIEVAL_MODE=shadow|serve (live mode only) tries the Australian catalogue before Claude; the default is off.
STARFISH_SEARCH_CACHE_MODE=catalogue|model|both (live mode only) reuses recent answers in memory; the default is off.
STARFISH_EVAL_MODE=metadata|review (live mode only) copies finished searches for later review; the default is off.
"""

import argparse
import hmac
import json
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv

from . import ROOT
from .errors import AppError
from .evaluation import make_capture
from .harness import execute, reject
from .provider import CannedMockProvider, Provider, make_live_provider
from .search_cache import make_cache
from .trace import TRACE_PATH, append_trace, trace_fields
from .validation import strict_loads

MAX_BODY_BYTES = 16 * 1024
BODY_DEADLINE_SECONDS = 15  # whole body, not per read: a client trickling bytes cannot hold a thread for hours
MAX_THREADS = 32  # each live search holds a thread for up to the 30 s Claude timeout; plenty for a tester group
SEARCHES_PER_MINUTE = 30
RETRIEVAL_MODES = ("off", "shadow", "serve")
CODE_HEADER = "X-Starfish-Tester-Code"
_STATUS = {"INVALID_INPUT": 400, "UNAUTHORIZED": 401, "RATE_LIMITED": 429, "UPSTREAM_ERROR": 502,
           "MODEL_REFUSAL": 422, "INCOMPLETE_OUTPUT": 502, "INVALID_MODEL_OUTPUT": 502}


class TokenBucket:
    """Allows `per_minute` takes a minute, refilled continuously; safe across handler threads."""

    def __init__(self, per_minute: int, clock=time.monotonic):
        self.capacity = self.tokens = float(per_minute)
        self.rate = per_minute / 60
        self.clock = clock
        self.updated = clock()
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            now = self.clock()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
            self.updated = now
            if self.tokens < 1:
                return False
            self.tokens -= 1
            return True


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """A connection over `max_threads` is closed at once instead of getting another thread."""

    def __init__(self, *args, max_threads: int = MAX_THREADS, **kwargs):
        super().__init__(*args, **kwargs)
        self.slots = threading.BoundedSemaphore(max_threads)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def make_handler(provider: Provider, mode: str, trace_path: Path = TRACE_PATH, tester_code: str | None = None,
                 searches_per_minute: int = SEARCHES_PER_MINUTE, router=None, cache=None, capture=None):
    expected = tester_code.encode("utf-8") if tester_code else None
    cold = [True]  # make_handler runs once per process, so the first traced POST is the one that woke it
    # shortcut: one bucket for all clients, because Render's X-Forwarded-For can be set by the client, so a
    # per-IP key could be spoofed. Key by client once the edge's client-IP header is verified on the deploy.
    searches = TokenBucket(searches_per_minute)
    router, cache, capture = (router, cache, capture) if mode == "live" else (None, None, None)

    class Handler(BaseHTTPRequestHandler):
        timeout = 35  # seconds per socket read/write: a stalled client frees its thread; above the 30 s Claude timeout

        def do_GET(self):
            if self.path == "/healthz":
                return self._send(200, {"status": "ok", "mode": mode})
            self._send(404, {"detail": "Not found."})

        def do_POST(self):
            if self.path != "/recommendations":
                return self._send(404, {"detail": "Not found."})
            started = time.monotonic()
            watch = capture.watch(self.headers) if capture else None  # this request's own, never shared
            given = (self.headers.get(CODE_HEADER) or "").strip().encode("utf-8")
            if expected and not hmac.compare_digest(given, expected):
                envelope, meta = reject(AppError("UNAUTHORIZED", "This tester code is missing or no longer valid."), mode)
            elif not searches.take():  # after the code check, so wrong codes cannot use up the testers' searches
                envelope, meta = reject(AppError("RATE_LIMITED", "Starfish is busy. Try again in a minute.", True), mode)
            else:
                envelope, meta = self._handle(mode, started, watch.accepted if watch else None)
            status = 200 if envelope["status"] == "ok" else _STATUS.get(envelope["error"]["code"], 500)
            try:
                self._send(status, envelope)
                meta["http_write_ok"] = True
            except OSError:  # client hung up (e.g. app timeout); keep the trace, it explains the failure
                meta["http_write_ok"] = False
            meta["server_total_ms"] = round((time.monotonic() - started) * 1000)
            meta["cold_start"], cold[0] = cold[0], False
            if mode == "live":
                meta = trace_fields(router.mode if router else "off", cache is not None) | meta
                meta["answer_source"] = envelope["data"]["product_source"] if envelope["data"] else None
            append_trace(meta, trace_path)
            if capture:  # after the answer has gone out and its trace is written; it never raises or waits
                capture.finished(watch, status, envelope, meta)

        def _handle(self, mode: str, arrived: float, accepted=None) -> tuple[dict, dict]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY_BYTES:
                return reject(AppError("INVALID_INPUT", "Send a JSON body of at most 16 KB."), mode)
            try:
                body = self._read_body(length)
            except TimeoutError:
                self.close_connection = True
                return reject(AppError("INVALID_INPUT", "The request body arrived too slowly."), mode)
            try:
                raw = strict_loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return reject(AppError("INVALID_INPUT", "The request body was not strict JSON."), mode)
            return execute(raw, provider, mode, router, cache, arrived, accepted)

        def _read_body(self, length: int) -> bytes:
            deadline = time.monotonic() + BODY_DEADLINE_SECONDS
            data = bytearray()
            try:
                while len(data) < length:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    self.connection.settimeout(remaining)
                    chunk = self.rfile.read1(length - len(data))
                    if not chunk:  # client closed early; the short body then fails as JSON
                        break
                    data += chunk
            finally:
                self.connection.settimeout(self.timeout)
            return bytes(data)

        def _send(self, status: int, body: dict):
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):  # keep shopping text out of server logs
            pass

    return Handler


def main(argv=None) -> None:
    load_dotenv(ROOT / ".env", override=False)
    parser = argparse.ArgumentParser(prog="python -m shopping_assistant.server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--mode", choices=["mock", "live"], default=os.environ.get("PROVIDER_MODE") or "mock")
    parser.add_argument("--trace-file", type=Path, default=TRACE_PATH, help="e.g. /dev/stdout on a host with logs")
    args = parser.parse_args(argv)
    if args.mode not in ("mock", "live"):  # argparse never checks a default (here PROVIDER_MODE) against choices
        raise AppError("CONFIG_ERROR", "PROVIDER_MODE must be mock or live.")
    retrieval_mode = os.environ.get("STARFISH_RETRIEVAL_MODE") or "off"
    if retrieval_mode not in RETRIEVAL_MODES:
        raise AppError("CONFIG_ERROR", "STARFISH_RETRIEVAL_MODE must be off, shadow or serve.")
    tester_code = os.environ.get("STARFISH_TESTER_CODE", "").strip() or None
    if args.mode == "live" and not tester_code:
        raise AppError("CONFIG_ERROR", "Live mode needs STARFISH_TESTER_CODE so the paid route is not open.")
    # Fails fast with CONFIG_ERROR if live mode has no key or model.
    provider = CannedMockProvider() if args.mode == "mock" else make_live_provider(os.environ)
    cache = make_cache(os.environ, provider.timeout) if args.mode == "live" else None
    router = None
    if args.mode == "live" and retrieval_mode != "off":
        from .catalogue import make_router  # off never loads any retrieval code
        router = make_router(retrieval_mode, os.environ)
        router.start()
    capture = make_capture(os.environ) if args.mode == "live" else None
    handler = make_handler(provider, args.mode, trace_path=args.trace_file, tester_code=tester_code, router=router,
                           cache=cache, capture=capture)
    server = BoundedThreadingHTTPServer((args.host, args.port), handler)
    print(f"Serving POST http://{args.host}:{args.port}/recommendations ({args.mode} mode, "
          f"retrieval {router.mode if router else 'off'}, search cache {cache.mode if cache else 'off'}, evaluation {capture.settings.mode if capture else 'off'})", flush=True)
    if capture:  # a host stops a service with SIGTERM, which would otherwise skip the last flush below
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        server.serve_forever()
    finally:
        if cache:
            cache.close()
        if capture:
            capture.close()


if __name__ == "__main__":
    main()
