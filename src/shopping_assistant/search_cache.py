"""Step 3.4: reuse a recent validated answer inside one live server process. Off unless STARFISH_SEARCH_CACHE_MODE is set.

Two kinds of entry share one bounded store. "model" entries hold a Claude answer to a request on the reviewed list in
<<<<<<< HEAD
data/search-cache-policy.toml. "catalogue" entries hold a catalogue answer, keyed by the database state just read.
=======
.starfish-local/inputs/search-cache-policy.toml. "catalogue" entries hold a catalogue answer, keyed by the database state just read.
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
Only unranked answers are kept, as bytes, under a keyed digest: no request, envelope, ID, exception or credential.

Standard library only, so model reuse runs on requirements.txt alone. Nothing survives a restart.
"""

import hashlib
import hmac
import json
import secrets
import sys
import threading
import time
import tomllib
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

<<<<<<< HEAD
from . import ROOT
=======
from . import INPUTS
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from .errors import AppError
from .harness import PROMPT_VERSION, SCHEMA_VERSION
from .validation import MODEL_SCHEMA, check_output, strict_loads

MODES = ("off", "catalogue", "model", "both")
<<<<<<< HEAD
POLICY_PATH = ROOT / "data" / "search-cache-policy.toml"
=======
POLICY_PATH = INPUTS / "search-cache-policy.toml"
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
FORMAT = 1  # of a stored payload
APP_WAIT_SECONDS = 55  # the app gives up after 60
WAIT_MARGIN_SECONDS = 5  # a call that started just before this request may end just after its own timeout
# Environment setting -> (attribute, default, lowest, highest)
LIMITS = {
    "STARFISH_SEARCH_CACHE_MODEL_TTL_SECONDS": ("model_ttl", 60, 1, 3600),
    "STARFISH_SEARCH_CACHE_CATALOGUE_TTL_SECONDS": ("catalogue_ttl", 300, 1, 3600),
    "STARFISH_SEARCH_CACHE_MAX_ENTRIES": ("max_entries", 256, 1, 4096),
    "STARFISH_SEARCH_CACHE_MAX_BYTES": ("max_bytes", 2 * 1024 * 1024, 1024, 64 * 1024 * 1024),
    "STARFISH_SEARCH_CACHE_MAX_ENTRY_BYTES": ("max_entry_bytes", 32 * 1024, 1024, 1024 * 1024),
}
_SCHEMA = hashlib.sha256(json.dumps(MODEL_SCHEMA).encode("utf-8")).hexdigest()
_UNEXPECTED = ("INTERNAL_ERROR", "Unexpected application error.", False)


@dataclass(frozen=True)
class Entry:
    payload: bytes
    created: float
    expires: float


@dataclass
class Flight:
    """One provider call that several requests may be waiting for. `payload` or `error` is set before `done`."""
    epoch: int
    done: threading.Event = field(default_factory=threading.Event)
    payload: bytes | None = None
    error: tuple = _UNEXPECTED  # plain values: every follower raises its own exception


@dataclass(frozen=True)
class Found:
    status: str  # hit, miss or error
    epoch: int | None  # of the cache when it was read, so a late write is refused. None when it could not be read
    reason: str | None = None
    value: dict | None = None
    age_ms: float | None = None
    ms: float | None = None


def note(trace: dict, kind: str | None, status: str, reason: str | None = None, **more) -> None:
    """Record what one cache did for this request. The last cache consulted is the headline; each kind keeps its own."""
    trace.update(cache_status=status, cache_kind=kind, cache_reason=reason, **more)
    if kind:
        trace[f"cache_{kind}"] = status


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 3)


def encode(value: dict) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("ascii")


def _decode(payload: bytes, top_n: int) -> dict:
    """An independent copy, checked again by the rules every answer must pass."""
    value = strict_loads(payload.decode("ascii"))
    check_output(value["answer"], top_n)
    return value


def load_policy(path: Path = POLICY_PATH) -> tuple[frozenset[str], str]:
    """The reviewed requests and a fingerprint of the file. Raises if anything about it is unexpected."""
    raw = path.read_bytes()
    prompts = tomllib.loads(raw.decode("utf-8"))["prompts"]
    if not isinstance(prompts, list) or not prompts:
        raise ValueError("prompts must be a non-empty array")
    if not all(isinstance(p, str) and p and p == p.strip() for p in prompts) or len(set(prompts)) != len(prompts):
        raise ValueError("prompts must be distinct, trimmed text")
    return frozenset(prompts), hashlib.sha256(raw).hexdigest()


class SearchCache:
    def __init__(self, mode: str, *, model_ttl=60, catalogue_ttl=300, max_entries=256, max_bytes=2 * 1024 * 1024,
                 max_entry_bytes=32 * 1024, epoch="", provider_timeout=30, policy_path: Path = POLICY_PATH,
                 clock=time.monotonic):
        self.model, self.catalogue = mode in ("model", "both"), mode in ("catalogue", "both")
        self.mode, self.clock, self.runtime_epoch = mode, clock, epoch
        self.ttl = {"model": model_ttl, "catalogue": catalogue_ttl}
        self.max_entries, self.max_bytes, self.max_entry_bytes = max_entries, max_bytes, max_entry_bytes
        self.wait_seconds = min(provider_timeout + WAIT_MARGIN_SECONDS, APP_WAIT_SECONDS)
        self.secret = secrets.token_bytes(32)
        self.lock = threading.Lock()  # never held across a database, provider, model, socket or waiting step
        self.entries: OrderedDict[bytes, Entry] = OrderedDict()  # least recently used first
        self.flights: dict[tuple[int, bytes], Flight] = {}  # at most one per handler thread, so MAX_THREADS bounds it
        self.epoch = 0
        self.stats = dict.fromkeys(("bytes", "peak_bytes", "peak_entries", "writes", "evictions", "expired"), 0)
        try:
            self.prompts, self.policy = load_policy(policy_path)
        except Exception as exc:  # no list, no model reuse. Searches still work
            self.prompts, self.policy = frozenset(), None
            print(f"warning: search cache policy not loaded ({type(exc).__name__}); model reuse is off", file=sys.stderr)

    # --- keys and eligibility ---------------------------------------------------------------------------------------

    def key(self, kind: str, request: dict, *dimensions) -> bytes:
        """JSON arrays keep neighbouring values apart. The random secret means a digest says nothing outside this process."""
        parts = [kind, FORMAT, "live", self.runtime_epoch, self.policy, request["prompt"], request["top_n"], *dimensions]
        return hmac.digest(self.secret, json.dumps(parts).encode("ascii"), "sha256")

    def key_for_claude(self, request: dict, provider, system_prompt: str, routed, trace: dict) -> bytes | None:
        """The key when this request may reuse or share a Claude answer, else None with the reason on the trace.

        `routed` is None with retrieval off. Otherwise the catalogue must have looked at this request just now, on a
        healthy database, and what it saw is part of the key."""
        why = None
        if routed and trace["retrieval_mode"] != "serve":
            why = "shadow"
        elif not self.model:
            if not routed:  # else the catalogue cache has already recorded its own outcome
                note(trace, None, "bypass", "retrieval_off")
            return None
        elif self.policy is None:
            why = "policy_unavailable"
        elif request["prompt"] not in self.prompts:
            why = "ineligible"
        elif routed and not routed.evidence:
            why = routed.bypass
        if why:
            note(trace, "model" if self.model else None, "bypass", why)
            return None
        try:
            return self.key("model", request, SCHEMA_VERSION, provider.model_id, provider.max_tokens, PROMPT_VERSION,
                            hashlib.sha256(system_prompt.encode("utf-8")).hexdigest(), _SCHEMA,
                            routed.evidence if routed else None)
        except Exception:
            note(trace, "model", "error", "read_failed")
            return None

    def watches(self, prompt: str) -> bool:
        """Whether `serve` must read the database generation for this request."""
        return self.catalogue or (self.model and prompt in self.prompts)

    # --- the bounded store ------------------------------------------------------------------------------------------

    def _drop(self, key: bytes) -> None:
        self.stats["bytes"] -= len(self.entries.pop(key).payload)

    def _live(self, key: bytes) -> tuple[Entry | None, str | None]:
        entry = self.entries.get(key)
        if entry is None:
            return None, None
        if self.clock() >= entry.expires:
            self._drop(key)
            self.stats["expired"] += 1
            return None, "expired"
        self.entries.move_to_end(key)  # recency only: a hit never extends expiry
        return entry, None

    def evict(self, key: bytes) -> None:
        with self.lock:
            if key in self.entries:
                self._drop(key)

    def _open(self, key: bytes, entry: Entry, top_n: int, epoch: int | None, started: float) -> Found:
        try:
            value = _decode(entry.payload, top_n)
        except Exception:
            self.evict(key)
            return Found("error", epoch, "corrupt", ms=_ms(time.perf_counter() - started))
        return Found("hit", epoch, None, value, _ms(self.clock() - entry.created), _ms(time.perf_counter() - started))

    def find(self, key: bytes, top_n: int) -> Found:
        started = time.perf_counter()
        try:
            with self.lock:
                epoch = self.epoch
                entry, reason = self._live(key)
            if entry is None:
                return Found("miss", epoch, reason, ms=_ms(time.perf_counter() - started))
            return self._open(key, entry, top_n, epoch, started)
        except Exception:
            return Found("error", None, "read_failed", ms=_ms(time.perf_counter() - started))

    def put(self, kind: str, key: bytes, payload: bytes, epoch: int) -> tuple[bool, str | None]:
        """(stored, why not). Never raises: the caller already holds a valid answer."""
        try:
            with self.lock:
                if epoch != self.epoch:
                    return False, "invalidated"
                if len(payload) > min(self.max_entry_bytes, self.max_bytes):
                    return False, "oversized"
                now = self.clock()
                for old in [k for k, e in self.entries.items() if now >= e.expires]:
                    self._drop(old)
                    self.stats["expired"] += 1
                if key in self.entries:
                    self._drop(key)
                while len(self.entries) >= self.max_entries or self.stats["bytes"] + len(payload) > self.max_bytes:
                    self._drop(next(iter(self.entries)))
                    self.stats["evictions"] += 1
                self.entries[key] = Entry(payload, now, now + self.ttl[kind])
                self.stats["bytes"] += len(payload)
                self.stats["writes"] += 1
                self.stats["peak_entries"] = max(self.stats["peak_entries"], len(self.entries))
                self.stats["peak_bytes"] = max(self.stats["peak_bytes"], self.stats["bytes"])
                return True, None
        except Exception:
            return False, "write_failed"

    def offer(self, kind: str, key: bytes, payload: bytes, epoch: int, trace: dict) -> None:
        """put(), with the outcome on this request's trace."""
        trace["cache_stored"], reason = self.put(kind, key, payload, epoch)
        trace["cache_reason"] = reason or trace["cache_reason"]

    def clear(self) -> None:
        """Forget everything. Work already in progress may finish for its own callers but can no longer be stored or joined."""
        with self.lock:
            self.epoch += 1
            self.entries.clear()
            self.stats["bytes"] = 0

    def close(self) -> None:
        """On shutdown: clear, and release anyone still waiting for another request's call."""
        self.clear()
        with self.lock:
            flights, self.flights = list(self.flights.values()), {}
        for flight in flights:
            flight.done.set()

    # --- Claude answers ---------------------------------------------------------------------------------------------

    def _join(self, key: bytes, fresh: bool = False) -> tuple[Entry | None, Flight | None, bool, str | None]:
        """One atomic step: the stored answer, else the call in progress, else a new call that this request leads.
        `fresh` first drops the stored answer, because the caller found it unusable."""
        with self.lock:
            if fresh and key in self.entries:
                self._drop(key)
            entry, reason = self._live(key)
            if entry:
                return entry, None, False, None
            flight = self.flights.get((self.epoch, key))
            leads = flight is None
            if leads:
                flight = self.flights[self.epoch, key] = Flight(self.epoch)
            return None, flight, leads, reason

    def _lead(self, key: bytes, flight: Flight, ask, complete, trace: dict) -> dict:
        payload, error, keep = None, _UNEXPECTED, False
        try:
            answer = ask()
            envelope, unchanged = complete(answer)
            payload = encode({"answer": answer})
            keep = unchanged and bool(answer["products"])  # an empty answer is a decision, and decisions are not stored
            return envelope
        except AppError as exc:
            error = (exc.code, exc.message, exc.retryable)
            raise
        finally:  # every exit releases the followers, who wait on nothing else
            if keep:  # stored before the flight ends, so a later request finds one or the other
                self.offer("model", key, payload, flight.epoch, trace)
            elif payload:
                trace["cache_reason"] = "empty" if unchanged else "filtered"
            with self.lock:
                flight.payload, flight.error = payload, error
                self.flights.pop((flight.epoch, key), None)
            flight.done.set()

    def _follow(self, flight: Flight, top_n: int, complete, trace: dict, arrived: float) -> dict:
        started = time.perf_counter()  # the monotonic clock moves in 16 ms steps on Windows
        finished = flight.done.wait(max(0, arrived + self.wait_seconds - time.monotonic()))
        trace["cache_wait_ms"] = _ms(time.perf_counter() - started)
        if not finished:
            trace["cache_reason"] = "wait_timeout"
            raise AppError("UPSTREAM_ERROR", "The Claude API request timed out.", True)
        if flight.payload is None:
            trace["cache_reason"] = "leader_failed"
            raise AppError(*flight.error)
        return complete(_decode(flight.payload, top_n)["answer"])[0]

    def model_answer(self, key: bytes, top_n: int, ask, complete, trace: dict, arrived: float) -> dict:
        """The envelope for an eligible request that arrived at `arrived` (time.monotonic).

        `ask()` makes the one provider call and returns its validated answer. `complete(answer)` returns the envelope
        and whether this request's own constraint checks left the answer unchanged."""
        started = time.perf_counter()
        before = trace.get("cache_lookup_ms") or 0  # the catalogue lookup, if there was one
        status = "miss"
        try:
            entry, flight, leads, reason = self._join(key)
            if entry:
                found = self._open(key, entry, top_n, None, started)
                if found.status == "hit":
                    try:
                        envelope, unchanged = complete(found.value["answer"])
                    except Exception:
                        unchanged = False
                    if unchanged:
                        note(trace, "model", "hit", cache_age_ms=found.age_ms, cache_lookup_ms=round(before + found.ms, 3))
                        return envelope
                    reason = "filtered"
                else:
                    status, reason = "error", "corrupt"
                _, flight, leads, _ = self._join(key, fresh=True)
        except Exception:  # the cache itself failed, so this request goes alone. No provider call has been made yet
            note(trace, "model", "error", "read_failed")
            return complete(ask())[0]
        trace["cache_lookup_ms"] = round(before + _ms(time.perf_counter() - started), 3)
        if leads:
            note(trace, "model", status, reason)
            return self._lead(key, flight, ask, complete, trace)
        note(trace, "model", "coalesced")
        return self._follow(flight, top_n, complete, trace, arrived)


def make_cache(env, provider_timeout: float = 30) -> SearchCache | None:
    """None when the feature is off, whatever its other settings say."""
    mode = env.get("STARFISH_SEARCH_CACHE_MODE") or "off"
    if mode not in MODES:
        raise AppError("CONFIG_ERROR", f"STARFISH_SEARCH_CACHE_MODE must be one of {', '.join(MODES)}.")
    if mode == "off":
        return None
    options = {}
    for name, (option, default, lowest, highest) in LIMITS.items():
        try:
            options[option] = int(env.get(name) or default)
        except ValueError:
            options[option] = 0
        if not lowest <= options[option] <= highest:
            raise AppError("CONFIG_ERROR", f"{name} must be a whole number from {lowest} to {highest}.")
    epoch = env.get("STARFISH_SEARCH_CACHE_EPOCH") or ""
    if len(epoch) > 64:
        raise AppError("CONFIG_ERROR", "STARFISH_SEARCH_CACHE_EPOCH must be at most 64 characters.")
    return SearchCache(mode, epoch=epoch, provider_timeout=provider_timeout, **options)
