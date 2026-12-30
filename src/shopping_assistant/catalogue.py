"""Step 3.3: run catalogue search inside a live request without ever holding it up for long.

At most WORKERS searches run at once, each on its own read-only connection. One deadline covers waiting, SQL, encoding
and wording the answer. The request stops waiting at the deadline; the worker stops at its next stage (or at the
statement timeout), gives its connection back and discards the result. Workers never call Claude or write traces.

psycopg and sentence-transformers are imported only when used, so nothing here loads while retrieval is off.
"""

import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

from . import retrieval
from .errors import AppError
from .retrieval_au import BRANDED_VERSION, DeadlineExceeded, search_au
from .routing import POLICY, build_answer, decide_route, keep_constraints, named_terms, shareable
from .search_cache import encode, note
from .trace import trace_fields

WORKERS = 2
QUEUE_SECONDS = 0.05  # a full pool sends the request on to Claude almost at once
CONNECT_SECONDS = 2
# Vectors must match this code's model and text formats, and every product must have one.
_READY_SQL = """
SELECT (SELECT (model_id, model_revision, text_format, dims) = (%s, %s, %s, %s) FROM embedding_version)
   AND EXISTS (SELECT 1 FROM listings)
   AND NOT EXISTS (SELECT 1 FROM products p LEFT JOIN product_embeddings e ON e.product_id = p.id
                   WHERE e.product_id IS NULL)
   AND NOT EXISTS (SELECT 1 FROM branded_products b LEFT JOIN branded_embeddings e ON e.product_id = b.id
                   WHERE e.version IS DISTINCT FROM %s)
"""
_READY_ARGS = (retrieval.MODEL_ID, retrieval.MODEL_REVISION, retrieval.TEXT_FORMAT, retrieval.DIMS, BRANDED_VERSION)
# Step 3.4 reads readiness and the committed generation in one statement, so they describe one moment. to_jsonb keeps it
# valid on a database without migration 004: the namespace is then null, and nothing from that database is reused.
_STATE_SQL = f"SELECT ({_READY_SQL}), s.generation, to_jsonb(s) ->> 'cache_namespace' FROM au_index_state s"
_ROUTE = ("reason", "retrieval_status", "engine_route")  # stored with an answer, for the trace of a later hit
_VERSIONS = (POLICY, retrieval.MODEL_REVISION, BRANDED_VERSION)


class IndexIncompatible(Exception):
    pass


class CatalogueChanged(Exception):
    """A commit landed during the search, so its reads may not belong together."""


@dataclass
class Routed:
    """One request's outcome. `envelope` is a complete, validated response the catalogue could give."""
    trace: dict
    envelope: dict | None = None
    named: set = field(default_factory=set)  # what the request named, for keep_constraints
    evidence: tuple | None = None  # everything about the catalogue that a reused Claude answer depends on
    bypass: str | None = None  # or why no answer may be reused


def connect_reader(url: str, budget_ms: int):
    import psycopg
    return psycopg.connect(
        url, autocommit=True, application_name="starfish-api", connect_timeout=CONNECT_SECONDS,
        options=f"-c default_transaction_read_only=on -c statement_timeout={budget_ms}",
        # A database that vanishes mid-query would otherwise hold a worker for minutes.
        keepalives_idle=5, keepalives_interval=2, keepalives_count=2, tcp_user_timeout=5000)


def _failure(exc: Exception) -> str:
    """A fixed code. The exception text can hold a host, a query or shopper words, so it goes no further."""
    state = getattr(exc, "sqlstate", None) or ""
    if isinstance(exc, DeadlineExceeded) or state == "57014":  # query_canceled: the statement timeout
        return "budget_exhausted"
    if isinstance(exc, CatalogueChanged):
        return "catalogue_changed"
    if isinstance(exc, IndexIncompatible) or state.startswith("42"):  # e.g. a table that was never migrated
        return "index_incompatible"
    if isinstance(exc, ImportError):
        return "dependency_missing"
    if state or type(exc).__module__.startswith("psycopg") or isinstance(exc, OSError):
        return "database_error"
    if isinstance(exc, AppError):
        return "invalid_local_answer"
    return "malformed_result" if isinstance(exc, (KeyError, TypeError, IndexError, AttributeError)) else "retrieval_error"


class CatalogueRouter:
    def __init__(self, mode: str, connect, budget_ms: int = 500, workers: int = WORKERS):
        self.mode, self.connect, self.budget = mode, connect, budget_ms / 1000
        self.model = "model_loading"  # then "ready" or "model_unavailable"
        self.idle = queue.LifoQueue()  # most recently used first: it has the warm index
        self.slots = threading.BoundedSemaphore(workers)
        self.size = workers
        self.workers = ThreadPoolExecutor(workers, thread_name_prefix="catalogue")

    def start(self) -> threading.Thread:
        """Load the model once and open warm connections, off the request path. Until then every request goes to Claude."""
        retrieval.ALLOW_DOWNLOAD = False
        thread = threading.Thread(target=self._warm, name="catalogue-warm", daemon=True)
        thread.start()
        return thread

    def _warm(self):
        try:
            retrieval.encode(["warm up"])
        except Exception:
            self.model = "model_unavailable"
            return
        # Loading the driver, connecting and building the index can take longer than one request may wait.
        warm = []
        try:
            for _ in range(self.size):
                warm.append(self.connect())
                search_au(warm[-1], "warm up")
        except Exception:
            pass  # requests report the fixed reason themselves, and reconnect once the database is back
        for conn in warm:
            self._checkin(conn)
        self.model = "ready"

    def close(self):
        self.workers.shutdown(wait=True)
        while not self.idle.empty():
            self.idle.get_nowait().close()

    def route(self, request: dict, respond, cache=None) -> Routed:
        """Never raises. `respond(answer)` turns a catalogue answer into a validated envelope, inside the budget.

        `cache` (search_cache.SearchCache) is only consulted in serve, on database state read for this request."""
        started = time.perf_counter()
        deadline = started + self.budget
        watched = cache if cache and self.mode == "serve" and cache.watches(request["prompt"]) else None
        trace = trace_fields(self.mode, cache is not None) | {"model_ready": self.model == "ready", "would_serve": False}
        if cache:  # what is true if no cache is consulted below, or later for Claude's answer
            note(trace, None, "bypass", "shadow" if self.mode != "serve" else "catalogue_answer")
        signals, timings, result = {}, {}, {}
        if self.model != "ready":
            reason = self.model
        elif not self.slots.acquire(timeout=min(QUEUE_SECONDS, self.budget)):
            reason = "pool_saturated"
        else:
            job = self.workers.submit(self._work, request, respond, started, deadline, signals, timings, watched)
            job.add_done_callback(lambda _: self.slots.release())  # when the work ends, not when we stop waiting
            try:
                result = job.result(timeout=max(0, deadline - time.perf_counter()))
                reason = result["reason"]
            except TimeoutError:
                job.cancel()
                reason = "budget_exhausted"
        stages = {**signals.get("timings", {}), **timings}  # copied: an abandoned worker may still be adding to them
        sql = [stages[k] for k in ("ready_ms", "index_ms", "keyword_db_ms", "semantic_db_ms", "recheck_ms")
               if k in stages]
        trace |= {k: result.get(k) for k in ("retrieval_status", "engine_route")}
        trace |= {k: stages.get(k) for k in ("pool_ms", "encode_ms", "fusion_ms", "format_ms")}
        trace |= {"route_reason": reason, "retrieval_degraded": result.get("degraded", True),
                  "would_serve": "envelope" in result, "sql_ms": round(sum(sql), 3) if sql else None,
                  "retrieval_ms": round((time.perf_counter() - started) * 1000, 3)}
        routed = Routed(trace, result.get("envelope"), result.get("named", set()))
        if watched:
            self._record(watched, routed, result)
        return routed

    def _record(self, cache, routed: Routed, result: dict) -> None:
        """Runs in the request's own thread, and only on a result it accepted in time. An abandoned worker never gets here."""
        trace, found, state = routed.trace, result.get("found"), result.get("state")
        if trace["retrieval_degraded"]:
            routed.bypass = "invalidated" if trace["route_reason"] == "catalogue_changed" else "degraded"
        elif not state:
            routed.bypass = "migration_missing"
        else:
            routed.evidence = (*_VERSIONS, *state, *(trace[k] for k in ("route_reason", "retrieval_status", "engine_route")),
                               sorted(routed.named))
        if not cache.catalogue:
            return
        if not found or (found.status == "hit" and routed.bypass):  # a hit that missed the deadline answered nothing
            return note(trace, "catalogue", "bypass", routed.bypass)
        note(trace, "catalogue", found.status, found.reason or routed.bypass, cache_lookup_ms=found.ms, cache_age_ms=found.age_ms)
        if offer := result.get("offer"):
            cache.offer("catalogue", *offer, found.epoch, trace)
        elif found.status == "miss" and not routed.bypass:
            trace["cache_reason"] = found.reason or ("ineligible" if trace["would_serve"] else "no_catalogue_answer")

    def enforce(self, output: dict, request: dict, routed: Routed) -> dict:
        output, routed.trace["suggestions_removed"] = keep_constraints(
            output, request["prompt"], request["top_n"], routed.named)
        return output

    def _state(self, conn, timings, stage) -> tuple:
        """(namespace, generation) of a ready database."""
        t = time.perf_counter()
        ready, generation, namespace = conn.execute(_STATE_SQL, _READY_ARGS).fetchone()
        timings[stage] = round((time.perf_counter() - t) * 1000, 3)
        if not ready:
            raise IndexIncompatible
        return namespace, generation

    def _work(self, request, respond, started, deadline, signals, timings, cache=None) -> dict:
        conn = found = state = hit = None
        result = {"degraded": True}
        try:
            try:
                conn = self._checkout()
                timings["pool_ms"] = round((time.perf_counter() - started) * 1000, 3)
                if time.perf_counter() >= deadline:
                    raise DeadlineExceeded
                if cache:
                    state = self._state(conn, timings, "ready_ms")
                    state = state if state[0] else None  # a database without migration 004
                else:
                    t = time.perf_counter()
                    if not conn.execute(_READY_SQL, _READY_ARGS).fetchone()[0]:
                        raise IndexIncompatible
                    timings["ready_ms"] = round((time.perf_counter() - t) * 1000, 3)
                if state and cache.catalogue:
                    if time.perf_counter() >= deadline:
                        raise DeadlineExceeded
                    key = cache.key("catalogue", request, "1.1", *_VERSIONS, *state)
                    found = cache.find(key, request["top_n"])
                    if found.value:
                        t = time.perf_counter()
                        try:
                            hit = {**{k: found.value["route"][k] for k in _ROUTE}, "envelope": respond(found.value["answer"])}
                        except Exception:  # it no longer makes a valid response: drop it and search as usual
                            cache.evict(key)
                            found = replace(found, status="error", reason="corrupt", value=None, age_ms=None)
                        timings["format_ms"] = round((time.perf_counter() - t) * 1000, 3)
                    result["found"] = found
                if not hit:
                    out = search_au(conn, request["prompt"], top_n=request["top_n"], mode="hybrid", fast=True,
                                    signals=signals, deadline=deadline)
                    if state:
                        if time.perf_counter() >= deadline:
                            raise DeadlineExceeded
                        if self._state(conn, timings, "recheck_ms") != state:
                            raise CatalogueChanged
            finally:  # the connection is free again before any wording, and long before Claude
                self._checkin(conn)
            t = time.perf_counter()
            result["state"] = state
            if hit:
                if time.perf_counter() >= deadline:
                    raise DeadlineExceeded
                return result | hit | {"degraded": False}
            result |= {"retrieval_status": out["status"], "engine_route": signals["route"],
                       "named": named_terms(signals)}
            decision = decide_route(out, signals)
            result |= {"reason": decision.reason, "degraded": decision.reason in ("keyword_fallback", "malformed_result")}
            if decision.serve:
                answer = build_answer(out, signals, decision)
                envelope = respond(answer)
                if time.perf_counter() >= deadline:
                    raise DeadlineExceeded
                result["envelope"] = envelope
                if found and found.epoch is not None and shareable(request["prompt"], signals):
                    result["offer"] = (key, encode({"answer": answer, "route": {k: result[k] for k in _ROUTE}}))
            timings["format_ms"] = round((time.perf_counter() - t) * 1000, 3)
        except Exception as exc:
            result |= {"reason": _failure(exc), "degraded": True}
        return result

    def _checkout(self):
        while True:
            try:
                conn = self.idle.get_nowait()
            except queue.Empty:
                return self.connect()
            if not conn.closed:
                return conn

    def _checkin(self, conn):
        """Only an open connection with nothing in progress is reused. The next request replaces any other."""
        if conn is None:
            return
        if not conn.closed and not conn.info.transaction_status:  # 0 is IDLE
            self.idle.put(conn)
        else:
            conn.close()


def make_router(mode: str, env) -> CatalogueRouter:
    url = env.get("STARFISH_DATABASE_URL", "").strip()
    if not url:
        raise AppError("CONFIG_ERROR", "STARFISH_RETRIEVAL_MODE needs STARFISH_DATABASE_URL, or set it to off.")
    try:
        budget_ms = int(env.get("STARFISH_RETRIEVAL_BUDGET_MS") or 500)
    except ValueError:
        budget_ms = 0
    if not 50 <= budget_ms <= 5000:
        raise AppError("CONFIG_ERROR", "STARFISH_RETRIEVAL_BUDGET_MS must be a whole number from 50 to 5000.")
    return CatalogueRouter(mode, lambda: connect_reader(url, budget_ms), budget_ms)
