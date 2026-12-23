import json
import sys
import threading
from pathlib import Path

from . import ROOT

TRACE_PATH = ROOT / "traces" / "runs.jsonl"
_WRITING = threading.Lock()  # Windows appends are not atomic: two requests finishing together lost a line


def append_trace(record: dict, path: Path = TRACE_PATH) -> None:
    """Append one metadata line. Failure is reported on stderr and never replaces the response."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _WRITING, path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError as exc:
        print(f"warning: trace write failed ({type(exc).__name__})", file=sys.stderr)


TIMINGS = ("retrieval_ms", "pool_ms", "sql_ms", "encode_ms", "fusion_ms", "format_ms")


def trace_fields(mode: str, caching: bool = False) -> dict:
    """What every live HTTP trace carries. null means the work did not run; it is never a measured zero."""
    return {"retrieval_mode": mode, "answer_source": None, "route_reason": None, "retrieval_status": None,
            "engine_route": None, "retrieval_degraded": None, "would_serve": None, "model_ready": None,
            "suggestions_removed": None, **dict.fromkeys(TIMINGS),
            # How this request got its answer, apart from which source wrote it. A request the cache never sees was
            # rejected first. cache_status is the last cache consulted; cache_catalogue and cache_model keep each one's.
            "cache_status": "bypass" if caching else "disabled", "cache_reason": "rejected" if caching else None,
            **dict.fromkeys(("cache_kind", "cache_catalogue", "cache_model", "cache_lookup_ms", "cache_wait_ms",
                             "cache_age_ms", "cache_stored"))}


def reused_model_answer(record: dict) -> bool:
    """True when the trace shows a Claude answer that this request did not pay for: a stored one or a shared call."""
    return record.get("cache_kind") == "model" and record.get("cache_status") in ("hit", "coalesced")
