"""POST /recommendations over a real loopback socket, with the canned mock and scripted failures."""

import _socket
import json
import os
import subprocess
import sys
import socket
import threading
import time
from http.client import HTTPConnection

import pytest

from shopping_assistant import ROOT
from shopping_assistant.errors import AppError
from shopping_assistant.provider import CannedMockProvider
from shopping_assistant.server import BoundedThreadingHTTPServer, TokenBucket, make_handler
from shopping_assistant.validation import validate_public

REQUEST_BODY = (ROOT / "examples" / "request.json").read_bytes()
PUBLIC_EXAMPLE = json.loads((ROOT / "examples" / "public-response.json").read_text(encoding="utf-8"))


class FailingProvider:
    def __init__(self, error):
        self.error = error

    def generate(self, *args):
        raise self.error


@pytest.fixture
def serve(tmp_path, monkeypatch):
    def loopback_only(sock, address):  # conftest blocks all connects; allow just this test server
        assert address[0] == "127.0.0.1"
        return _socket.socket.connect(sock, address)
    monkeypatch.setattr(socket.socket, "connect", loopback_only)
    servers = []

    def start(provider=None, tester_code=None, max_threads=32, **handler_options):
        server = BoundedThreadingHTTPServer(("127.0.0.1", 0), make_handler(
            provider or CannedMockProvider(), "mock", trace_path=tmp_path / "runs.jsonl", tester_code=tester_code,
            **handler_options), max_threads=max_threads)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)

        def post(body: bytes, path="/recommendations", headers=None, method="POST"):
            conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request(method, path, body=body, headers={"Content-Type": "application/json", **(headers or {})})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        post.port = server.server_address[1]
        return post

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_example_request_returns_the_mock_envelope(serve):
    status, envelope = serve()(REQUEST_BODY)
    assert status == 200
    validate_public(envelope, 3)
    assert envelope["data"] == PUBLIC_EXAMPLE["data"]
    assert [p["name"] for p in envelope["data"]["products"]][2] == "Oatly Oat Milk Barista Edition"


@pytest.mark.parametrize("body", [b"not json", b'{"prompt": "x", "top_n": 11}', b'{"prompt": "x", "prompt": "y"}',
                                  b"[" * 16000])  # nested deeper than Python's stack
def test_bad_requests_return_an_error_envelope(serve, body):
    status, envelope = serve()(body)
    assert status == 400
    validate_public(envelope)
    assert envelope["error"]["code"] == "INVALID_INPUT" and envelope["error"]["retryable"] is False


def test_retryable_provider_error_is_502_with_envelope(serve):
    post = serve(FailingProvider(AppError("UPSTREAM_ERROR", "Could not connect to the Claude API.", True)))
    status, envelope = post(b'{"prompt": "Milk for my coffee", "top_n": 6}')
    assert status == 502
    validate_public(envelope)
    assert envelope["error"] == {"code": "UPSTREAM_ERROR", "message": "Could not connect to the Claude API.",
                                 "retryable": True}


def test_unknown_path_is_404(serve):
    status, body = serve()(REQUEST_BODY, path="/other")
    assert status == 404 and body == {"detail": "Not found."}


class CountingProvider(CannedMockProvider):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def generate(self, *args):
        self.calls += 1
        return super().generate(*args)


@pytest.mark.parametrize("headers", [{}, {"X-Starfish-Tester-Code": "wrong"}, {"X-Starfish-Tester-Code": ""}])
def test_missing_or_wrong_tester_code_is_401_with_no_provider_call(serve, headers):
    provider = CountingProvider()
    status, envelope = serve(provider, tester_code="s3cret-code")(REQUEST_BODY, headers=headers)
    assert status == 401
    validate_public(envelope)
    assert envelope["error"]["code"] == "UNAUTHORIZED" and envelope["error"]["retryable"] is False
    assert provider.calls == 0


def test_correct_tester_code_runs_the_harness_once(serve):
    provider = CountingProvider()
    status, envelope = serve(provider, tester_code="s3cret-code")(
        REQUEST_BODY, headers={"X-Starfish-Tester-Code": "s3cret-code"})
    assert status == 200 and envelope["status"] == "ok" and provider.calls == 1


def test_healthz_makes_no_provider_call(serve):
    provider = CountingProvider()
    status, body = serve(provider, tester_code="s3cret-code")(None, path="/healthz", method="GET")
    assert status == 200 and body == {"status": "ok", "mode": "mock"} and provider.calls == 0


def test_live_server_refuses_to_start_without_a_tester_code(monkeypatch):
    from shopping_assistant import server
    monkeypatch.setattr(server, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("STARFISH_TESTER_CODE", raising=False)
    with pytest.raises(AppError) as exc:
        server.main(["--mode", "live", "--port", "0"])
    assert exc.value.code == "CONFIG_ERROR"


@pytest.mark.parametrize("env_mode", ["LIVE", "live ", "Mock"])
def test_server_refuses_an_unknown_provider_mode(monkeypatch, env_mode):
    from shopping_assistant import server
    monkeypatch.setattr(server, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("PROVIDER_MODE", env_mode)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")  # so only the mode check can stop it
    monkeypatch.setenv("ANTHROPIC_MODEL", "test-model")
    monkeypatch.delenv("STARFISH_TESTER_CODE", raising=False)

    def started(*args):
        raise AssertionError("server started without a valid mode")
    monkeypatch.setattr(server, "BoundedThreadingHTTPServer", started)
    with pytest.raises(AppError) as exc:
        server.main(["--port", "0"])
    assert exc.value.code == "CONFIG_ERROR"


def test_searches_over_the_limit_get_429_and_wrong_codes_use_none(serve):
    provider = CountingProvider()
    post = serve(provider, tester_code="s3cret-code", searches_per_minute=2)
    for _ in range(5):
        assert post(REQUEST_BODY, headers={"X-Starfish-Tester-Code": "wrong"})[0] == 401
    good = {"X-Starfish-Tester-Code": "s3cret-code"}
    assert [post(REQUEST_BODY, headers=good)[0] for _ in range(2)] == [200, 200]
    status, envelope = post(REQUEST_BODY, headers=good)
    assert status == 429 and provider.calls == 2
    validate_public(envelope)
    assert envelope["error"]["code"] == "RATE_LIMITED" and envelope["error"]["retryable"] is True


def test_token_bucket_refills_over_time():
    now = [0.0]
    bucket = TokenBucket(60, clock=lambda: now[0])  # one a second
    assert sum(bucket.take() for _ in range(61)) == 60
    now[0] = 1.0
    assert bucket.take() and not bucket.take()


def _raw_request(port, data: bytes) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.sendall(data)
    return sock


def _read_until_closed(sock) -> bytes:
    reply = b""
    try:
        while chunk := sock.recv(4096):
            reply += chunk
    except ConnectionError:  # Windows may reset instead of closing cleanly
        pass
    return reply


def test_a_body_that_never_finishes_is_cut_off_at_the_deadline(serve, monkeypatch):
    from shopping_assistant import server
    monkeypatch.setattr(server, "BODY_DEADLINE_SECONDS", 0.5)
    post = serve()
    started = time.monotonic()
    with _raw_request(post.port, b"POST /recommendations HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n\r\n{\"pro") as sock:
        reply = _read_until_closed(sock)
    assert reply.startswith(b"HTTP/1.0 400") and b"arrived too slowly" in reply
    assert time.monotonic() - started < 5  # not the 35 s per-read timeout


def test_connections_over_the_thread_cap_are_closed_without_a_handler(serve):
    post = serve(max_threads=1)
    with _raw_request(post.port, b"POST /recommendations HTTP/1.1\r\n"):  # half a request line holds the only slot
        with _raw_request(post.port, b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n") as extra:
            assert _read_until_closed(extra) == b""


def test_trace_splits_server_time_from_claude_time_and_flags_cold_start(serve, tmp_path):
    port = serve().port
    request = (
        "POST /recommendations HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(REQUEST_BODY)}\r\n\r\n"
    ).encode("ascii") + REQUEST_BODY
    # The handler appends the trace after sending the body and before closing the connection.
    # Wait for each close so the first trace is complete before starting the second request.
    for _ in range(2):
        with _raw_request(port, request) as sock:
            assert _read_until_closed(sock).startswith(b"HTTP/1.0 200")

    first, second = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
    for record in (first, second):
        assert record["server_total_ms"] >= record["provider_call_ms"] >= 0
        assert record["http_write_ok"] is True
    assert (first["cold_start"], second["cold_start"]) == (True, False)


def test_no_retrieval_code_loads_unless_the_live_server_enables_it():
    code = """
import os, sys
from shopping_assistant import server
server.load_dotenv = lambda *a, **k: None
class Stop:
    def __init__(self, *a): pass
    def serve_forever(self): pass
server.BoundedThreadingHTTPServer = Stop
for mode, retrieval_mode in (("mock", "serve"), ("live", "off"), ("live", "")):
    os.environ["STARFISH_RETRIEVAL_MODE"] = retrieval_mode
    server.main(["--mode", mode])
print([m for m in sys.modules if "retrieval" in m or "catalogue" in m or m in ("psycopg", "torch")])
"""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m",
           "STARFISH_TESTER_CODE": "c"}
    done = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, timeout=120)
    assert done.stdout.splitlines()[-1] == "[]", done.stderr


def test_model_caching_with_retrieval_off_loads_no_retrieval_code():
    code = """
import sys
from shopping_assistant import server
server.load_dotenv = lambda *a, **k: None
class Stop:
    def __init__(self, *a): pass
    def serve_forever(self): pass
server.BoundedThreadingHTTPServer = Stop
made = []
real = server.make_handler
server.make_handler = lambda *a, **k: made.append(k["cache"]) or real(*a, **k)
server.main(["--mode", "live"]); server.main(["--mode", "mock"])
print(made[0].mode, made[0].wait_seconds, made[1], made[0].epoch)
print([m for m in sys.modules if "retrieval" in m or "catalogue" in m or m in ("psycopg", "torch")])
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("STARFISH")} | {
        "PYTHONPATH": str(ROOT / "src"), "ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m", "STARFISH_TESTER_CODE": "c",
        "STARFISH_SEARCH_CACHE_MODE": "both", "MODEL_TIMEOUT_SECONDS": "12"}
    done = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, timeout=120)
    assert done.stdout.splitlines()[-2:] == ["both 17.0 None 1", "[]"], done.stderr  # epoch 1: closed on the way out


def test_live_search_without_a_policy_uses_provider_and_never_reuses(tmp_path, monkeypatch):
    from live_http import FakeClaude, LiveServer, allow_loopback
    from shopping_assistant.search_cache import SearchCache

    allow_loopback(monkeypatch)
    provider = FakeClaude()
    cache = SearchCache("model", policy_path=tmp_path / "absent.toml")
    server = LiveServer(provider, None, tmp_path / "trace.jsonl", cache=cache)
    try:
        for _ in range(2):
            status, answer, trace = server.ask("coffee", 2)
            assert status == 200 and answer["status"] == "ok"
            assert trace["attempt_count"] == 1
        assert provider.calls == 2 and not cache.entries
    finally:
        server.close()
        cache.close()
