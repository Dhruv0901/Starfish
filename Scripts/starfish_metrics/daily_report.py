"""Daily Starfish aggregates. Uses Python 3.11+ and only the standard library."""
import argparse
import base64
import json
import math
import os
import re
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

UTC = timezone.utc
BYTE_FACTORS = {"B": 1, "By": 1, "bytes": 1, "byte": 1, "kB": 1000, "KB": 1000,
                "MB": 10**6, "GB": 10**9, "TB": 10**12, "KiB": 2**10, "MiB": 2**20,
                "GiB": 2**30, "TiB": 2**40,
                "mb": 10**6}  # Render's /metrics/bandwidth reports lowercase "mb"; assumed decimal like "MB"
BYTE_FIELDS = {"App request MB": "client_request_body_bytes_read",
               "App response MB": "client_response_body_bytes_written",
               "Claude request MB": "provider_request_body_bytes_prepared",
               "Claude response MB": "provider_response_body_bytes_encoded"}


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


def bandwidth(series, start, end):
    # Single Starfish service, total bandwidth endpoint. Values cover the preceding hour.
    # Ignore adjacent buckets explicitly. Empty, sparse and multi-series replies stay unknown.
    if not series:
        return None, 0
    if len(series) != 1:
        raise ValueError("Unexpected number of service bandwidth series. Check the Render service filter.")
    item = series[0]
    multiplier = BYTE_FACTORS.get(item["unit"])
    if multiplier is None:
        raise ValueError(f"Unrecognised bandwidth unit {item['unit']!r}. Inspect the Render API unit before conversion.")
    hours = {}
    for point in item["values"]:
        instant = utc(point["timestamp"])
        if start < instant <= end:
            if instant.minute or instant.second or instant.microsecond or not numeric(point["value"]):
                raise ValueError(f"Unexpected bandwidth bucket {point['timestamp']!r} value {point['value']!r}. Check Render's timestamps and unit.")
            value = point["value"] * multiplier
            if instant in hours and hours[instant] != value:
                raise ValueError("Conflicting bandwidth points for the same hour.")
            hours[instant] = value
    return (round(sum(hours.values()) / 10**6, 6) if len(hours) == 24 else None), len(hours)


def model_ms(data):
    groups = data.get("batches", data.get("resourceSpans"))
    if groups is None:
        raise ValueError("Unexpected Tempo trace format. Expected OTLP JSON.")
    spans = [s for group in groups for scope in group.get("scopeSpans", group.get("instrumentationLibrarySpans", []))
             for s in scope.get("spans", [])]
    parents = [s for s in spans if s.get("name") == "anthropic.messages.create"
               and s.get("kind") in (2, "SPAN_KIND_SERVER", "SERVER")]
    if len(parents) != 1 or not parents[0].get("spanId"):
        return None
    children = [s for s in spans if s.get("parentSpanId") == parents[0]["spanId"]
                and s.get("name") == "anthropic.model_request"
                and s.get("kind") in (1, "SPAN_KIND_INTERNAL", "INTERNAL")]
    if len(children) != 1:
        return None
    duration = int(children[0]["endTimeUnixNano"]) - int(children[0]["startTimeUnixNano"])
    return duration / 1_000_000 if duration >= 0 else None


def enrich(records):
    base = os.getenv("TEMPO_QUERY_URL", "").rstrip("/")
    if not base:
        return
    parts = urlsplit(base)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(".grafana.net") or parts.username or parts.query:
        raise ValueError("Use the HTTPS Tempo query URL shown in Grafana Cloud Traces details.")
    credentials = os.environ["TEMPO_USER"] + ":" + os.environ["TEMPO_READ_TOKEN"]
    auth = "Basic " + base64.b64encode(credentials.encode()).decode()
    for row in records:
        tid = row.get("trace_id") or ""
        if row["status"] != "ok" or not re.fullmatch("[0-9a-fA-F]{32}", tid):
            continue
        try:
            trace = http_json(base + "/api/traces/" + tid, auth)
        except HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        row["observed_model_ms"] = model_ms(trace)


def percentile95(values):
    return round(sorted(values)[math.ceil(len(values) * .95) - 1], 3) if values else None


def summarize(day, records, mb, hours):
    ok = [r for r in records if r["status"] == "ok" and r.get("http_write_ok") is not False]
    attempts = [r for r in records if r["attempt_count"] > 0]
    result = {"Day": day.isoformat(), "Requests": len(records), "Successes": len(ok),
              "Failures": len(records) - len(ok), "Live calls": sum(r["attempt_count"] for r in attempts),
              "Pre-call errors": sum(r["status"] == "error" and r["attempt_count"] == 0 for r in records),
              "Outbound MB": mb, "Bandwidth hours": hours}
    for label, key in [("Harness", "elapsed_ms"), ("Handler", "server_total_ms"), ("SDK", "provider_call_ms"),
                       ("Wrapper", "wrapper_exclusive_ms"), ("Model", "observed_model_ms")]:
        values = [r[key] for r in ok if numeric(r.get(key))]
        result[label + " samples"] = len(values)
        if label == "Harness":
            result["Harness median ms"] = round(statistics.median(values), 3) if values else None
        result[label + " p95 ms"] = percentile95(values)
    for label, field in BYTE_FIELDS.items():
        population = attempts if label.startswith("Claude") else records
        vals = [r[field] for r in population if numeric(r.get(field))]
        result[label + " samples"] = len(vals)
        result[label] = round(sum(vals) / 10**6, 6) if vals else None
    return result


def fixture():
    rows = [{"attempt_count": 1, "status": "ok", "elapsed_ms": n}
            for n in (100, 200, 300)]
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
        rows, mb, hours = fixture(), 12.0, 24
    else:
        required = ["RENDER_API_KEY", "RENDER_OWNER_ID", "RENDER_SERVICE_ID"]
        if os.getenv("TEMPO_QUERY_URL"):
            required.extend(["TEMPO_USER", "TEMPO_READ_TOKEN"])
        missing = [key for key in required if not os.getenv(key)]
        if missing:
            parser.error("Missing configuration: " + ", ".join(missing))
        retention = int(os.getenv("RETENTION_DAYS") or "7")
        if start < datetime.now(UTC) - timedelta(days=retention):
            parser.error("Part of this UTC day is outside the configured Render log retention.")
        if not os.getenv("PROJECT_NUMBER_CONFIGURED") and os.getenv("GITHUB_ACTIONS") and os.getenv("SHOW_SUMMARY") != "true":
            parser.error("Set PROJECT_NUMBER for private output, or opt in to SHOW_PUBLIC_METRICS=true.")
        rows = read_logs(start, end)
        enrich(rows)
        series = render("metrics/bandwidth", {"resource": os.environ["RENDER_SERVICE_ID"],
                        "startTime": iso(start), "endTime": iso(end + timedelta(seconds=1))})
        mb, hours = bandwidth(series, start, end)
    result = summarize(day, rows, mb, hours)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Synthetic example collected." if args.demo else "Daily aggregate collected.")
    if args.demo or os.getenv("SHOW_SUMMARY") == "true":
        md = ["### Starfish daily report" + (" (synthetic)" if args.demo else ""),
              "", "| Measurement | Value |", "| --- | --- |"]
        md.extend(f"| {key} | {value if value is not None else 'unavailable'} |" for key, value in result.items())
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

