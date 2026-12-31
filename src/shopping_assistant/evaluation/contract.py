"""The versioned event that the API writes and the review worker reads. Both sides call the two checks below.

Standard library only: the shopping server and the Django worker both import it. tests/fixtures/evaluation holds one
event of each kind that producer and consumer tests share."""

import hashlib
import re
import uuid
from datetime import datetime, timedelta, timezone

CONTRACT = "eval-event-v1"
NOTICES = {"v1": 14}  # notice version the app shows -> the most days it promises to keep shared text
MAX_PAYLOAD_BYTES = 24 * 1024
MAX_EVENT_BYTES = 4 * 1024
FUTURE = timedelta(minutes=5)

# Why an event has, or has not, a restricted snapshot. The dashboard shows each one as a different thing.
CONTENT = ("captured", "metadata_mode", "not_shared", "outside_sample", "policy_off", "not_eligible", "suppressed",
           "sanitiser_error", "oversize", "expired")

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,79}")
_CACHE = ("hit", "miss", "coalesced", "bypass", "error", "disabled")


def _uuid(value):
    return str(uuid.UUID(value)) if isinstance(value, str) and len(value) == 36 else _bad()


def _bad():
    raise ValueError


def _time(value):
    at = datetime.fromisoformat(value)
    return at.astimezone(timezone.utc).isoformat() if at.tzinfo else _bad()


def _word(value):
    return value if isinstance(value, str) and _WORD.fullmatch(value) else _bad()


def _flag(value):
    return value if isinstance(value, bool) else _bad()


def _whole(most):
    return lambda value: value if type(value) is int and 0 <= value <= most else _bad()


def _ms(value):
    return value if type(value) in (int, float) and 0 <= value <= 3_600_000 else _bad()


def _share(value):
    return value if type(value) in (int, float) and 0 <= value <= 1 else _bad()


def _one_of(*allowed):
    """A code this version does not know is recorded as "other", never as its own text."""
    return lambda value: value if value in allowed else "other"


REQUIRED = ("contract", "environment", "request_id", "occurred_at", "content")
FIELDS = {
    "contract": lambda v: v if v == CONTRACT else _bad(),
    "environment": _word, "request_id": _uuid, "occurred_at": _time, "release": _word, "prompt_version": _word,
    "schema_version": _one_of("1.0", "1.1"), "provider_mode": _one_of("live"),
    "http_status": _whole(599), "status": _one_of("ok", "error"),
    "error_code": _one_of("INVALID_INPUT", "UNAUTHORIZED", "RATE_LIMITED", "UPSTREAM_ERROR", "MODEL_REFUSAL",
                          "INCOMPLETE_OUTPUT", "INVALID_MODEL_OUTPUT", "INTERNAL_ERROR"),
    "retryable": _flag, "http_write_ok": _flag, "requested_n": _whole(10), "returned_n": _whole(10),
    "content": _one_of(*CONTENT), "product_source": _one_of("model_suggestion", "catalogue"),
    "retrieval_mode": _one_of("off", "shadow", "serve"),
    "retrieval_status": _one_of("exact", "candidates", "ambiguous", "no_match", "unsupported"),
    "route_reason": _one_of(
        "exact_identity", "line_pack", "line_exclusion", "line_variants", "keyword_fallback", "malformed_result",
        "use_clause", "alternatives", "descriptive_match", "unsupported_exclusion", "mixed_families",
        "unaccounted_terms", "identity_incomplete", "bare_brand", "bare_line", "ambiguous", "no_match", "unsupported",
        "model_loading", "model_unavailable", "pool_saturated", "budget_exhausted", "catalogue_changed",
        "index_incompatible", "dependency_missing", "database_error", "invalid_local_answer", "retrieval_error"),
    "retrieval_degraded": _flag, "would_serve": _flag, "suggestions_removed": _whole(10),
    "cache_status": _one_of(*_CACHE), "cache_kind": _one_of("model", "catalogue"),
    "cache_model": _one_of(*_CACHE), "cache_catalogue": _one_of(*_CACHE),
    "server_total_ms": _ms, "elapsed_ms": _ms, "provider_call_ms": _ms, "retrieval_ms": _ms, "cache_lookup_ms": _ms,
    "cache_wait_ms": _ms, "cold_start": _flag, "attempt_count": _whole(1), "model_id": _word,
    "input_tokens": _whole(10_000_000), "output_tokens": _whole(10_000_000),
    "opted_in": _flag, "capture_policy": _word, "capture_probability": _share,
}


def clean_event(raw: dict) -> dict:
    """Only the fields above, each with a bounded value. A field that breaks its rule becomes null. Raises ValueError
    when the event cannot be identified at all."""
    event = {}
    for name, check in FIELDS.items():
        value = raw.get(name)
        try:
            event[name] = None if value is None else check(value)
        except (ValueError, TypeError, AttributeError):
            event[name] = None
        if event[name] is None and name in REQUIRED:
            raise ValueError(f"invalid {name}")
    return event


_LIMITS = {"prompt": 2000, "interpreted_description": 600, "shortfall_reason": 240}
_PRODUCT = {"name": 120, "description": 240, "reason": 240}
_SLACK = 400  # a redaction mark can be longer than what it replaced


def _text(value, limit):
    return value if isinstance(value, str) and len(value) <= limit + _SLACK else _bad()


def clean_payload(raw: dict) -> dict:
    """The restricted snapshot, rebuilt field by field. Raises ValueError if any part is not what the contract says."""
    try:
        products = [{"rank": rank, **{k: _text(p[k], n) for k, n in _PRODUCT.items()}}
                    for rank, p in enumerate(raw["products"], start=1) if p["rank"] == rank or _bad()]
        if len(products) > 10 or len(raw["assumptions"]) > 5 or raw["notice_version"] not in NOTICES:
            _bad()
        return {
            "prompt": _text(raw["prompt"], _LIMITS["prompt"]), "top_n": _whole(10)(raw["top_n"]),
            "interpreted_description": _text(raw["interpreted_description"], _LIMITS["interpreted_description"]),
            "assumptions": [_text(a, 160) for a in raw["assumptions"]], "products": products,
            "shortfall_reason": None if raw["shortfall_reason"] is None
            else _text(raw["shortfall_reason"], _LIMITS["shortfall_reason"]),
            "notice_version": raw["notice_version"], "sanitiser_version": _word(raw["sanitiser_version"]),
            "redactions": {_word(k): _whole(1000)(n) for k, n in raw["redactions"].items()},
            "expires_at": _time(raw["expires_at"])}
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("invalid payload") from exc


def draw(purpose: str, policy: str, request_id: str) -> float:
    """A stable uniform number in [0, 1) from the server's own random UUID. Each purpose has its own, independent draw."""
    digest = hashlib.sha256(f"{purpose}|{policy}|{request_id}".encode()).digest()
    return int.from_bytes(digest[:6], "big") / 2 ** 48
