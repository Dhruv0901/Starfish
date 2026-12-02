"""The daily report hides rows it has no data for and derives wrapper time."""

import importlib.util
from datetime import date

from shopping_assistant import ROOT

spec = importlib.util.spec_from_file_location("daily_report", ROOT / "Scripts" / "starfish_metrics" / "daily_report.py")
daily_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily_report)


def test_wrapper_is_server_total_minus_claude_call():
    result = daily_report.summarize(date(2026, 11, 26), daily_report.fixture())
    assert result["Claude call median ms"] == 7500
    assert result["Wrapper median ms"] == 100
    assert result["Cold starts"] == 1 and result["Failures"] == 1


def test_rows_without_data_are_left_out():
    old_style = [{"attempt_count": 1, "status": "ok", "elapsed_ms": 7497}]
    result = daily_report.summarize(date(2026, 11, 26), old_style)
    assert None not in result.values()
    assert "Claude call p95 ms" not in result and "Cold starts" not in result
