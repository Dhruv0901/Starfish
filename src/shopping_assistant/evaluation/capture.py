"""Hands a sanitised copy of each finished live search to a background sender.

The HTTP thread only reads the finished answer, redacts it and appends to a bounded queue. It never opens a connection,
waits for space or retries. Everything here is best effort until the sender's commit: a crash loses what was queued."""

import json
import os
import re
import sys
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .contract import CONTRACT, MAX_EVENT_BYTES, MAX_PAYLOAD_BYTES, NOTICES, clean_event, clean_payload, draw
from .sanitise import Suppressed, sanitise

OPT_IN_HEADER = "X-Starfish-Eval-Opt-In"
MODES = ("off", "metadata", "review")
MAX_QUEUE_BYTES = 4 * 1024 * 1024
FLUSH_SECONDS = 1.0


@dataclass(frozen=True)
class Settings:
    mode: str
    url: str
    environment: str = "local"
    release: str = "unknown"
    capture_rate: float = 1.0
    queue_size: int = 256
    batch_size: int = 32
    ttl_days: int = 14
    policy_seconds: int = 10  # how often the kill switch is read. Text stops at most three of these after a lost link


def _warn(message: str) -> None:
    print(f"warning: evaluation: {message}", file=sys.stderr, flush=True)


def _number(env, name, default, kind, lowest, highest):
    try:
        value = kind(env.get(name) or default)
    except ValueError:
        value = None
    if value is None or not lowest <= value <= highest:  # also refuses NaN
        raise ValueError(f"{name} must be from {lowest} to {highest}")
    return value


def read_settings(env) -> Settings | None:
    """None when collection is off. A bad setting turns off what it controls, says so once, and never stops the server."""
    mode = (env.get("STARFISH_EVAL_MODE") or "off").strip()
    if mode == "off":
        return None
    try:
        if mode not in MODES:
            raise ValueError("STARFISH_EVAL_MODE must be off, metadata or review")
        url = (env.get("STARFISH_EVAL_INGEST_URL") or "").strip()
        if not re.match(r"postgres(?:ql)?://", url):
            raise ValueError("STARFISH_EVAL_INGEST_URL must be a postgresql:// address")  # never the retrieval address
        names = {"environment": env.get("STARFISH_EVAL_ENVIRONMENT") or "local",
                 "release": (env.get("STARFISH_EVAL_RELEASE") or env.get("RENDER_GIT_COMMIT") or "unknown")[:40]}
        if not all(re.fullmatch(r"[A-Za-z0-9][\w.-]{0,39}", v) for v in names.values()):
            raise ValueError("STARFISH_EVAL_ENVIRONMENT and STARFISH_EVAL_RELEASE take letters, digits, dot, dash, underscore")
        sizes = {"queue_size": _number(env, "STARFISH_EVAL_QUEUE_SIZE", 256, int, 1, 10_000),
                 "batch_size": _number(env, "STARFISH_EVAL_BATCH_SIZE", 32, int, 1, 500),
                 "policy_seconds": _number(env, "STARFISH_EVAL_POLICY_SECONDS", 10, int, 1, 300)}
    except ValueError as exc:
        _warn(f"{exc}. Collection is off; searches are not affected")
        return None
    content = {}
    try:
        content = {"capture_rate": _number(env, "STARFISH_EVAL_CAPTURE_RATE", 1.0, float, 0, 1),
                   "ttl_days": _number(env, "STARFISH_EVAL_TEXT_TTL_DAYS", 14, int, 1, max(NOTICES.values()))}
    except ValueError as exc:
        if mode == "review":
            _warn(f"{exc}. Only metadata is collected")
            mode = "metadata"
    return Settings(mode, url, **names, **sizes, **content)


class Watch:
    """One request's own context: whether it asked to share, and its text only if that text may be kept."""
    __slots__ = ("opted_in", "content", "request", "_capture")

    def __init__(self, capture, signals):
        self._capture = capture
        # Exactly one header with a current notice version. Anything else is the same as saying nothing.
        self.opted_in = len(signals) == 1 and signals[0] in NOTICES
        self.content, self.request = "not_shared", None

    def accepted(self, request_id: str, request: dict) -> None:
        """Called by the harness once, after the request has passed validation."""
        try:
            self.content = self._capture.content_rule(request_id, self.opted_in)
        except Exception:  # inside the harness an exception would fail the search itself
            self.content = "policy_off"
        if self.content == "captured":
            self.request = {"prompt": request["prompt"], "top_n": request["top_n"]}


class Capture:
    def __init__(self, settings: Settings, sender=None):
        self.settings = settings
        self.policy = f"capture-v1@{settings.capture_rate:g}"
        self.lock = threading.Lock()  # held for a few appends and never across I/O
        self.wake = threading.Event()
        self.queue: deque[tuple[float, str, str | None]] = deque()  # (queued at, event JSON, snapshot JSON)
        self.bytes = 0
        self.counts = Counter()
        self.allowed_until = 0.0  # snapshots may be taken until then. Only a fresh read of the kill switch moves it
        self.closed = False
        if sender is None:
            from .sender import Sender  # the database driver stays out of the process until collection is on
            sender = Sender(self)
        self.sender = sender

    # --- on the HTTP thread ------------------------------------------------------------------------------------------

    def watch(self, headers) -> Watch:
        return Watch(self, headers.get_all(OPT_IN_HEADER) or [])

    def content_rule(self, request_id: str, opted_in: bool) -> str:
        if self.settings.mode != "review":
            return "metadata_mode"
        if not opted_in:
            return "not_shared"
        if time.monotonic() >= self.allowed_until:
            return "policy_off"
        return "captured" if draw("capture", "v1", request_id) < self.settings.capture_rate else "outside_sample"

    def finished(self, watch: Watch, status: int, envelope: dict, meta: dict) -> None:
        """Records one finished response, once. Never raises and never waits."""
        try:
            self._offer(*self._project(watch, status, envelope, meta))
        except Exception as exc:  # the type only: a message could quote the text
            self._count(f"failed_{type(exc).__name__}"[:40])
        finally:
            watch.request = None

    def _project(self, watch, status, envelope, meta):
        settings, data, error = self.settings, envelope["data"], envelope["error"]
        shared = settings.mode == "review"
        content, snapshot = watch.content, None
        if data is None or not meta["http_write_ok"]:
            content = "not_eligible" if shared else "metadata_mode"
        elif content == "captured":
            try:
                snapshot = sanitise(watch.request, data)
            except Suppressed:
                content = "suppressed"
            except Exception:  # a broken or slow sanitiser means no text, never unchecked text
                content = "sanitiser_error"
        if snapshot:
            expires = datetime.fromisoformat(meta["timestamp_utc"]) + timedelta(days=settings.ttl_days)
            snapshot = json.dumps(clean_payload(snapshot | {"notice_version": "v1", "expires_at": expires.isoformat()}))
            if len(snapshot) > MAX_PAYLOAD_BYTES:
                content, snapshot = "oversize", None
        event = clean_event({
            **{k: meta.get(k) for k in (
                "request_id", "prompt_version", "schema_version", "provider_mode", "status", "error_code",
                "http_write_ok", "requested_n", "returned_n", "retrieval_mode", "retrieval_status", "route_reason",
                "retrieval_degraded", "would_serve", "suggestions_removed", "cache_status", "cache_kind", "cache_model",
                "cache_catalogue", "server_total_ms", "elapsed_ms", "provider_call_ms", "retrieval_ms",
                "cache_lookup_ms", "cache_wait_ms", "cold_start", "attempt_count", "model_id", "input_tokens",
                "output_tokens")},
            "contract": CONTRACT, "environment": settings.environment, "release": settings.release,
            "occurred_at": meta["timestamp_utc"], "http_status": status,
            "retryable": error["retryable"] if error else None, "content": content,
            "product_source": data["product_source"] if data else None, "opted_in": watch.opted_in,
            "capture_policy": self.policy if shared else None,
            "capture_probability": settings.capture_rate if shared else None})
        return json.dumps(event), snapshot

    def _offer(self, event: str, snapshot: str | None) -> None:
        size = len(event) + len(snapshot or "")
        with self.lock:
            if self.closed or len(self.queue) >= self.settings.queue_size or self.bytes + size > MAX_QUEUE_BYTES:
                self.counts["dropped_closed" if self.closed else "dropped_queue_full"] += 1
                return
            self.queue.append((time.monotonic(), event, snapshot))
            self.bytes += size
            self.counts["queued"] += 1
            self.counts["peak_depth"] = max(self.counts["peak_depth"], len(self.queue))
            full = len(self.queue) >= self.settings.batch_size
        if full:
            self.wake.set()

    def _count(self, name: str, by: int = 1) -> None:
        with self.lock:
            self.counts[name] += by

    # --- for the sender ----------------------------------------------------------------------------------------------

    def take(self) -> list[tuple[float, str, str | None]]:
        with self.lock:
            batch = [self.queue.popleft() for _ in range(min(len(self.queue), self.settings.batch_size))]
            self.bytes -= sum(len(e) + len(s or "") for _, e, s in batch)
            return batch

    def allow_content(self, allowed: bool) -> None:
        """What the kill switch said just now. "No" also strips every snapshot that is still waiting."""
        if allowed:
            self.allowed_until = time.monotonic() + 3 * self.settings.policy_seconds
            return
        self.allowed_until = 0.0
        with self.lock:
            waiting = sum(1 for _, _, s in self.queue if s)
            self.queue = deque((at, without_content(e) if s else e, None) for at, e, s in self.queue)
            self.bytes = sum(len(e) for _, e, _ in self.queue)
            self.counts["snapshots_discarded"] += waiting

    def health(self) -> dict:
        with self.lock:
            return dict(self.counts) | {"depth": len(self.queue)}

    def close(self, seconds: float = 3.0) -> None:
        """Stop taking events, give the sender a bounded time to finish, then let go."""
        with self.lock:
            self.closed = True
        self.sender.close(seconds)


def without_content(event: str, content: str = "policy_off") -> str:
    return json.dumps(json.loads(event) | {"content": content})


def make_capture(env=os.environ) -> Capture | None:
    try:
        settings = read_settings(env)
        return Capture(settings) if settings else None
    except Exception as exc:  # for example, no psycopg in this install
        _warn(f"not started ({type(exc).__name__}). Searches are not affected")
        return None
