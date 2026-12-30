"""Daily Starfish aggregates. Uses Python 3.11+ and only the standard library."""
import argparse
import json
import math
import os
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

UTC = timezone.utc


def utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


def numeric(v):
    return type(v) in (int, float) and math.isfinite(v) and v >= 0


def http_json(url, authorization):
    req = Request(url, headers={"Authorization": authorization, "Accept": "application/json"})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=25) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code not in (429, 502, 503, 504) or attempt == 2:
                raise
            delay = exc.headers.get("Retry-After", "")
            time.sleep(min(int(delay), 30) if delay.isdigit() else 2 ** attempt)


def render(path, query):
    return http_json("https://api.render.com/v1/" + path + "?" + urlencode(query),
                     "Bearer " + os.environ["RENDER_API_KEY"])


def read_logs(start, end):
    query = {"ownerId": os.environ["RENDER_OWNER_ID"], "resource": os.environ["RENDER_SERVICE_ID"],
             "type": "app", "direction": "forward", "limit": "100",
             "startTime": iso(start), "endTime": iso(end)}
    records = {}
    cursors = set()
    while True:
        page = render("logs", query)
        for entry in page["logs"]:
            if not start <= utc(entry["timestamp"]) < end:
                continue
            try:
                record = json.loads(entry["message"])
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(record, dict) or record.get("provider_mode") != "live":
                continue
            if record.get("status") not in ("ok", "error") or not record.get("request_id"):
                continue
            if "elapsed_ms" in record and "attempt_count" in record:
                records[record["request_id"]] = record
        if not page["hasMore"]:
            return list(records.values())
        pair = (page["nextStartTime"], page["nextEndTime"])
        if not all(pair) or pair in cursors:
            raise ValueError("Render log pagination stalled. Retry this date.")
        cursors.add(pair)
        query.update(startTime=pair[0], endTime=pair[1])


def percentile95(values):
    return round(sorted(values)[math.ceil(len(values) * .95) - 1], 3) if values else None


def summarize(day, records):
    """Rows with no measured value are left out, so the report only shows what was recorded."""
    ok = [r for r in records if r["status"] == "ok" and r.get("http_write_ok") is not False]
    for r in ok:  # time spent in our own code: request read, validation, JSON, response write
        claude_ms = 0 if r["attempt_count"] == 0 else r.get("provider_call_ms")  # a catalogue answer makes no call
        if numeric(r.get("cache_wait_ms")):  # waiting for another request's Claude call is not our own code either
            claude_ms = r["cache_wait_ms"]
        if numeric(r.get("server_total_ms")) and numeric(claude_ms):
            r["wrapper_ms"] = max(r["server_total_ms"] - claude_ms, 0)
    result = {"Day": day.isoformat(), "Requests": len(records), "Successes": len(ok),
              "Failures": len(records) - len(ok), "Live calls": sum(r["attempt_count"] for r in records),
              "Pre-call errors": sum(r["status"] == "error" and r["attempt_count"] == 0 for r in records),
              "Cold starts": sum(r.get("cold_start") is True for r in records)
              if any("cold_start" in r for r in records) else None}  # older traces never recorded it
    if any(r.get("cache_status") not in (None, "disabled") for r in records):  # only when the search cache is on
        reused = [(r["cache_status"], r.get("cache_kind")) for r in ok if r.get("cache_status") in ("hit", "coalesced")]
        result |= {"Cached Claude answers": reused.count(("hit", "model")),
                   "Shared Claude answers": reused.count(("coalesced", "model")),  # waited for another request's call
                   "Cached catalogue answers": reused.count(("hit", "catalogue")),  # each skipped one full search
                   "Failed cache writes": sum(r.get("cache_stored") is False for r in records)}
    for label, key in [("Server total", "server_total_ms"), ("Claude call", "provider_call_ms"),
                       ("Shared call wait", "cache_wait_ms"),
                       ("Wrapper", "wrapper_ms"), ("Output tokens", "output_tokens"),
                       ("Input tokens", "input_tokens")]:
        values = [r[key] for r in ok if numeric(r.get(key))]
        unit = "" if "tokens" in label else " ms"
        result[f"{label} median{unit}"] = round(statistics.median(values), 3) if values else None
        result[f"{label} p95{unit}"] = percentile95(values)
    return {k: v for k, v in result.items() if v is not None}


def fixture():
    rows = [{"attempt_count": 1, "status": "ok", "server_total_ms": total, "provider_call_ms": claude,
             "input_tokens": 900, "output_tokens": out, "cold_start": cold}
            for total, claude, out, cold in ((7600, 7500, 1500, True), (8300, 8200, 1700, False),
                                             (6100, 6000, 1200, False))]
    rows.append({"attempt_count": 0, "status": "error"})
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--date", default="")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    today = datetime.now(UTC).date()
    day = date.fromisoformat(args.date) if args.date else today - timedelta(days=1)
    if day >= today:
        parser.error("Choose a completed UTC day.")
    start = datetime.combine(day, datetime.min.time(), UTC)
    end = start + timedelta(days=1)
    if args.demo:
        rows = fixture()
    else:
        required = ["RENDER_API_KEY", "RENDER_OWNER_ID", "RENDER_SERVICE_ID"]
        missing = [key for key in required if not os.getenv(key)]
        if missing:
            parser.error("Missing configuration: " + ", ".join(missing))
        retention = int(os.getenv("RETENTION_DAYS") or "7")
        if start < datetime.now(UTC) - timedelta(days=retention):
            parser.error("Part of this UTC day is outside the configured Render log retention.")
        if not os.getenv("PROJECT_NUMBER_CONFIGURED") and os.getenv("GITHUB_ACTIONS") and os.getenv("SHOW_SUMMARY") != "true":
            parser.error("Set PROJECT_NUMBER for private output, or opt in to SHOW_PUBLIC_METRICS=true.")
        rows = read_logs(start, end)
    result = summarize(day, rows)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Synthetic example collected." if args.demo else "Daily aggregate collected.")
    if args.demo or os.getenv("SHOW_SUMMARY") == "true":
        md = ["### Starfish daily report" + (" (synthetic)" if args.demo else ""),
              "", "| Measurement | Value |", "| --- | --- |"]
        md.extend(f"| {key} | {value} |" for key, value in result.items())
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                print("\n".join(md), file=f)
        else:
            print("\n".join(md))


if __name__ == "__main__":
    try:
        main()
    except HTTPError as err:
        sys.exit(f"API returned HTTP {err.code} from {urlsplit(err.url).hostname}. Check access and configuration.")

