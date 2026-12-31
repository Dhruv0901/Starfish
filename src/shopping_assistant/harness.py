"""The fixed Step 1 sequence: validate, assemble, invoke once, validate, rank, serialize, trace."""

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import ROOT
from .errors import AppError
from .provider import Provider
from .trace import TRACE_PATH, append_trace
from .validation import MODEL_SCHEMA, normalize_request, validate_model_output, validate_public

PROMPT_PATH = ROOT / "prompts" / "recommend-products.system.md"
PROMPT_VERSION = "step-02-v1"
SCHEMA_VERSION = "1.0"

_STOP_REASON_ERRORS = {
    "refusal": ("MODEL_REFUSAL", "The model declined this request."),
    "max_tokens": ("INCOMPLETE_OUTPUT", "The model reached its output limit before finishing."),
}


def _new_meta(provider_mode: str | None) -> dict:
    return {
        "request_id": str(uuid.uuid4()),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "provider_mode": provider_mode,
        "status": None,
        "error_code": None,
        "requested_n": None,
        "returned_n": None,
        "attempt_count": 0,
        "model_id": None,
        "provider_request_id": None,
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "elapsed_ms": None,
        "provider_call_ms": None,
        "input_tokens": None,
        "output_tokens": None,
    }


def _error_envelope(request_id: str, error: AppError) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "request_id": request_id,
        "status": "error",
        "data": None,
        "error": {"code": error.code, "message": error.message, "retryable": error.retryable},
    }


def _ok_envelope(request_id: str, output: dict, top_n: int, provider_mode: str,
                 version: str = SCHEMA_VERSION, source: str = "model_suggestion") -> dict:
    # Keep the order given; ranks and counts come from Python.
    products = [{"rank": rank, **item} for rank, item in enumerate(output["products"], start=1)]
    envelope = {
        "schema_version": version,
        "request_id": request_id,
        "status": "ok",
        "data": {
            "interpreted_description": output["interpreted_description"],
            "assumptions": output["assumptions"],
            "requested_n": top_n,
            "returned_n": len(products),
            "provider_mode": provider_mode,
            "product_source": source,
            "products": products,
            "shortfall_reason": output["shortfall_reason"],
        },
        "error": None,
    }
    validate_public(envelope, top_n)
    return envelope


def _finish(envelope: dict, meta: dict, started: float) -> tuple[dict, dict]:
    meta["status"] = envelope["status"]
    meta["schema_version"] = envelope["schema_version"]
    if envelope["error"]:
        meta["error_code"] = envelope["error"]["code"]
    else:
        meta["returned_n"] = envelope["data"]["returned_n"]
    meta["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    return envelope, meta


def reject(error: AppError, provider_mode: str | None = None) -> tuple[dict, dict]:
    """Like error_response, but returns the trace record for the caller to finish and write."""
    started = time.monotonic()
    meta = _new_meta(provider_mode)
    return _finish(_error_envelope(meta["request_id"], error), meta, started)


def error_response(error: AppError, provider_mode: str | None = None, trace_path: Path = TRACE_PATH) -> dict:
    """For failures found before the harness can run (e.g. bad CLI arguments); still traced."""
    envelope, meta = reject(error, provider_mode)
    append_trace(meta, trace_path)
    return envelope


def run(raw_request, provider: Provider, provider_mode: str, *, trace_path: Path = TRACE_PATH) -> dict:
    envelope, meta = execute(raw_request, provider, provider_mode)
    append_trace(meta, trace_path)
    return envelope


def execute(raw_request, provider: Provider, provider_mode: str, router=None, cache=None,
            arrived: float | None = None, accepted=None) -> tuple[dict, dict]:
    """The harness without the trace write, so the HTTP server can add its own timings first.

    `router` (catalogue.CatalogueRouter, live server only) may answer from the catalogue before the one Claude call.
    `cache` (search_cache.SearchCache, live server only) may reuse or share an answer. `arrived` is when the HTTP
    request started, because the app's own time limit counts from there. `accepted(request_id, request)` hears about a
    request that passed validation (evaluation.Watch, live server only) and cannot change it."""
    started = time.monotonic()
    meta = _new_meta(provider_mode)
    routed = None
    try:
        request = normalize_request(raw_request)
        meta["requested_n"] = request["top_n"]
        if accepted:
            accepted(meta["request_id"], dict(request))

        if router:
            routed = router.route(request, lambda answer: _ok_envelope(
                meta["request_id"], answer, request["top_n"], provider_mode, "1.1", "catalogue"), cache)
            if router.mode == "serve" and routed.envelope:
                return _finish(routed.envelope, meta | routed.trace, started)

        # The shopping text travels as data in the user message, never in the system prompt.
        system_prompt = PROMPT_PATH.read_text(encoding="utf-8")

        def ask() -> dict:
            """The only provider call. Returns the validated answer, before any constraint checks."""
            user_payload = json.dumps({"request": request}, ensure_ascii=False)
            meta["attempt_count"] = 1
            call_started = time.monotonic()
            try:
                result = provider.generate(system_prompt, user_payload, MODEL_SCHEMA)
            finally:  # failed calls are timed too: a timeout still cost the user that wait
                meta["provider_call_ms"] = round((time.monotonic() - call_started) * 1000)
            meta.update(model_id=result.model_id, provider_request_id=result.provider_request_id,
                        input_tokens=result.input_tokens, output_tokens=result.output_tokens)
            if result.stop_reason != "end_turn":
                raise AppError(*_STOP_REASON_ERRORS.get(
                    result.stop_reason, ("INVALID_MODEL_OUTPUT", "The model stopped unexpectedly.")))
            return validate_model_output(result.text, request["top_n"])

        def complete(answer: dict) -> tuple[dict, bool]:
            """This request's own envelope for an answer, and whether its checks left the answer as it was."""
            output = router.enforce(answer, request, routed) if router and router.mode == "serve" else answer
            return _ok_envelope(meta["request_id"], output, request["top_n"], provider_mode), output == answer

        trace = routed.trace if routed else meta
        key = cache.key_for_claude(request, provider, system_prompt, routed, trace) if cache else None
        if key:
            envelope = cache.model_answer(key, request["top_n"], ask, complete, trace, arrived or started)
        else:
            envelope, _ = complete(ask())
    except AppError as exc:
        envelope = _error_envelope(meta["request_id"], exc)
    except Exception:
        envelope = _error_envelope(meta["request_id"], AppError("INTERNAL_ERROR", "Unexpected application error."))
    return _finish(envelope, meta | (routed.trace if routed else {}), started)
