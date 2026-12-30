"""The daily report hides rows it has no data for and derives wrapper time."""

import importlib.util
import json
from datetime import date, datetime, timezone

import pytest

from shopping_assistant import ROOT

spec = importlib.util.spec_from_file_location("daily_report", ROOT / "Scripts" / "starfish_metrics" / "daily_report.py")
daily_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily_report)


def test_wrapper_is_server_total_minus_claude_call():
    result = daily_report.summarize(date(2026, 11, 26), daily_report.fixture())
    assert result["Claude call median ms"] == 7500
    assert result["Wrapper median ms"] == 100
    assert result["Cold starts"] == 1 and result["Failures"] == 1


def test_a_catalogue_answer_is_all_wrapper_time_and_no_live_call():
    rows = [{"attempt_count": 0, "status": "ok", "server_total_ms": 40, "provider_call_ms": None}]
    result = daily_report.summarize(date(2026, 12, 21), rows)
    assert result["Wrapper median ms"] == 40 and result["Live calls"] == 0 and result["Successes"] == 1
    assert "Claude call median ms" not in result


def test_reused_answers_are_counted_once_and_waiting_is_not_our_own_time():
    def row(cache_status, kind, **extra):
        return {"attempt_count": 0, "status": "ok", "server_total_ms": 40, "provider_call_ms": None, "cache_wait_ms": None,
                "cache_status": cache_status, "cache_kind": kind, "cache_stored": None} | extra
    rows = [row("miss", "model", attempt_count=1, server_total_ms=5010, provider_call_ms=5000, cache_stored=False),
            row("coalesced", "model", server_total_ms=4010, cache_wait_ms=4000.4), row("hit", "model"), row("hit", "catalogue"),
            row("hit", "model", http_write_ok=False), row("coalesced", "model", status="error", cache_wait_ms=9.0)]
    result = daily_report.summarize(date(2026, 12, 23), rows)
    assert (result["Requests"], result["Successes"], result["Live calls"]) == (6, 4, 1)
    assert [result[k] for k in ("Cached Claude answers", "Shared Claude answers", "Cached catalogue answers", "Failed cache writes")] \
        == [1, 1, 1, 1]  # not the reply that never arrived, nor the shared failure
    assert result["Shared call wait median ms"] == 4000.4 and result["Wrapper p95 ms"] == 40
    assert not [k for k in daily_report.summarize(date(2026, 12, 23), daily_report.fixture()) if "ache" in k or "hared" in k]


def test_rows_without_data_are_left_out():
    old_style = [{"attempt_count": 1, "status": "ok", "elapsed_ms": 7497}]
    result = daily_report.summarize(date(2026, 11, 26), old_style)
    assert None not in result.values()
    assert "Claude call p95 ms" not in result and "Cold starts" not in result


START = datetime(2026, 11, 26, tzinfo=timezone.utc)
END = datetime(2026, 11, 27, tzinfo=timezone.utc)


def log(message, timestamp="2026-11-26T10:00:00Z"):
    return {"timestamp": timestamp, "message": message if isinstance(message, str) else json.dumps(message)}


def trace(request_id, **extra):
    return {"request_id": request_id, "provider_mode": "live", "status": "ok", "elapsed_ms": 1, "attempt_count": 1} | extra


def fake_render(monkeypatch, pages):
    monkeypatch.setenv("RENDER_OWNER_ID", "owner")
    monkeypatch.setenv("RENDER_SERVICE_ID", "service")
    queries = []

    def render(path, query):
        queries.append(dict(query))
        return pages[len(queries) - 1]
    monkeypatch.setattr(daily_report, "render", render)
    return queries


def test_read_logs_keeps_only_live_traces_of_the_day_once_each_across_pages(monkeypatch):
    queries = fake_render(monkeypatch, [
        {"logs": [log(trace("a", elapsed_ms=5)),
                  log(trace("a", elapsed_ms=7)),  # the same request logged twice counts once
                  log(trace("m", provider_mode="mock")),
                  log("Serving POST http://0.0.0.0:10000/recommendations (live mode)"),
                  log(trace("late"), timestamp="2026-11-27T00:00:00Z"),  # end of the day is exclusive
                  log({"request_id": "x", "provider_mode": "live", "status": "ok"}),  # not a trace record
                  log(trace("e", status="weird"))],
         "hasMore": True, "nextStartTime": "2026-11-26T10:00:00Z", "nextEndTime": "2026-11-27T00:00:00Z"},
        {"logs": [log(trace("b", status="error", attempt_count=0))], "hasMore": False},
    ])
    records = daily_report.read_logs(START, END)
    assert sorted(r["request_id"] for r in records) == ["a", "b"]
    assert next(r for r in records if r["request_id"] == "a")["elapsed_ms"] == 7
    assert queries[1]["startTime"] == "2026-11-26T10:00:00Z"


def test_read_logs_stops_when_pagination_repeats(monkeypatch):
    page = {"logs": [], "hasMore": True, "nextStartTime": "s", "nextEndTime": "e"}
    fake_render(monkeypatch, [page, page])
    with pytest.raises(ValueError, match="stalled"):
        daily_report.read_logs(START, END)
