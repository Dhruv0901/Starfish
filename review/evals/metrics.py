"""Every number on the dashboard, with the sentence that defines it. One search counts once, however many people scored it."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from math import sqrt

from django.conf import settings
from django.db import connection
from django.db.models import Count, F, FloatField, Func, Max, Min, Prefetch, Q, Sum

from . import rubric
from .models import Assignment, Case, Event, Inbox, Membership, Payload, Resolution, Review, SenderReport, Window, WorkerState
from .rules import RULES

DEFINITIONS = {
    "coverage": "Searches with text kept at ingestion, out of successful searches whose answer was written to the app.",
    "completion": "Random-sample cases with an outcome, unjudgeable included, out of all random-sample cases.",
    "pass": "Passes out of passes, partials and fails in the random sample. Unjudgeable cases are shown beside it.",
    "hard": "Cases with a confirmed violation, out of cases where at least one stated requirement could be checked.",
    "top1": "Answers whose first product is a strong match that breaks no requirement, out of answers whose first product could be judged.",
    "hit6": "Exact-item searches for six products where a strong, valid match is in ranks 1 to 6. A known miss counts as zero.",
    "mrr6": "The same searches as Hit@6: the average of 1 / rank of the first strong, valid match. Judged by people, so not comparable with the catalogue benchmarks.",
    "yield": "Confirmed fails out of judgeable targeted cases with this trigger. One case can have several triggers.",
    "agreement": "Pairs of independent votes with the same overall result, out of all completed pairs, before any lead decided.",
    "latency": "Percentiles over single searches in the period. Searches where the stage did not run are left out.",
    "reuse": "Successful searches answered from a stored or shared answer, out of all successful searches.",
}


class Percentile(Func):
    function, template, output_field = "PERCENTILE_CONT", "%(function)s(%(at)s) WITHIN GROUP (ORDER BY %(expressions)s)", FloatField()
    contains_aggregate = True

    def get_group_by_cols(self):
        return []


def ratio(top, bottom) -> dict:
    """A share with its two counts. `rate` is None, shown as "No data", when nothing was counted."""
    return {"top": top, "bottom": bottom, "rate": top / bottom if bottom else None}


def wilson(top, bottom, z=1.96):
    """Approximate 95% interval for one simple random sample. It knows nothing of opt-in bias or missing events."""
    if not bottom:
        return None
    p, d = top / bottom, 1 + z * z / bottom
    middle, half = (p + z * z / (2 * bottom)) / d, z * sqrt(p * (1 - p) / bottom + z * z / (4 * bottom * bottom)) / d
    return max(0.0, middle - half), min(1.0, middle + half)


# --- quality -----------------------------------------------------------------------------------------------------------

def _strong(label) -> bool:
    return label.relevance == "2" and label.hard in ("met", "none")


def _unsure(label) -> bool:
    """It could still turn out to be the strong, valid match."""
    return label.hard != "violated" and (label.relevance == "unknown" or (label.relevance == "2" and label.hard == "unknown"))


def members(events, lane: str):
    outcome = Resolution.objects.filter(active=True).select_related("review").prefetch_related("review__labels")
    return (Membership.objects.filter(lane=lane, event__in=events).select_related("event", "case", "window")
            .prefetch_related(Prefetch("case__resolutions", outcome, to_attr="outcome")))


def quality(rows) -> dict:
    """The random-sample measures over `rows` of members(..., "baseline"), or of any other set of memberships."""
    votes, tally, states = [], Counter(), Counter()
    for m in rows:
        done = m.case and m.case.outcome
        states["resolved" if done else m.case.state if m.case else "waiting"] += 1
        if done:
            votes.append((m.event, done[0].review, list(done[0].review.labels.all())))
            tally[done[0].review.overall] += 1
    judged = tally["pass"] + tally["partial"] + tally["fail"]
    hard = [{label.hard for label in labels} for _, _, labels in votes]
    first = [labels[0] for _, _, labels in votes if labels]
    top1 = [x for x in first if not _unsure(x)]
    ranks = []
    for event, vote, labels in votes:
        if vote.intent != "exact" or event.requested_n != 6 or vote.overall == "unjudgeable":
            continue
        hit = next((x.rank for x in labels if _strong(x)), None)
        if hit is None and (any(_unsure(x) for x in labels) or "justified_empty" in vote.list_quality):
            continue  # the target could not be judged, or there was none to find
        ranks.append(1 / hit if hit else 0)
    total = sum(states.values())
    pending = total - states["resolved"] - states["expired"] - states["private"]
    return {
        "selected": total, "tally": {o: tally[o] for o, _ in rubric.OVERALL}, "pending": pending,
        "expired": states["expired"], "private": states["private"], "provisional": bool(pending),
        "completion": ratio(states["resolved"], total), "pass": ratio(tally["pass"], judged),
        "interval": wilson(tally["pass"], judged), "small": judged < 30,
        "hard": ratio(sum("violated" in h for h in hard), sum(bool(h & {"met", "violated"}) for h in hard)),
        "hard_unknown": sum("unknown" in h and not h & {"met", "violated"} for h in hard),
        "top1": ratio(sum(_strong(x) for x in top1), len(top1)), "empty": len(votes) - len(first),
        "hit6": ratio(sum(r > 0 for r in ranks), len(ranks)), "mrr6": sum(ranks) / len(ranks) if ranks else None,
    }


WITHHELD = {k: {"top": None, "bottom": None, "rate": None} for k in ("pass", "hard", "top1", "hit6")} | {"mrr6": None, "interval": None}


def _windows(events):
    """The closed windows that these searches were eligible for, whether or not any of them was selected."""
    asked = set(events.filter(content="captured", status="ok", http_write_ok=True).order_by()
                .values_list("environment", "occurred_at__date", "capture_policy").distinct())
    return [w for w in Window.objects.filter(eligible__gt=0, environment__in={e for e, _, _ in asked}, day__in={d for _, d, _ in asked})
            if (w.environment, w.day, w.policy) in asked]


def baseline(events) -> dict:
    """The random sample, whole and by window: one UTC day of one capture policy. The quality measures of the whole are given
    only if every window has the same policy and was sampled at the same rate. Otherwise they are withheld, here and nowhere else."""
    rows = list(members(events, "baseline"))
    of = defaultdict(list)
    for m in rows:
        of[m.window_id].append(m)
    windows = sorted(({w.pk: w for w in _windows(events)} | {m.window_id: m.window for m in rows}).values(), key=lambda w: (w.day, w.policy))
    alike = all(w.policy == windows[0].policy and w.selected * windows[0].eligible == windows[0].selected * w.eligible for w in windows)
    return quality(rows) | ({} if alike else WITHHELD) | {
        "pooled": alike, "single": len(windows) == 1,
        "days": [{"day": w.day, "policy": w.policy, "window": w, **quality(of[w.pk])} for w in windows]}


def targeted(events) -> list[dict]:
    """One line per trigger. Never mixed with the random sample."""
    lines = defaultdict(Counter)
    for m in members(events, "targeted"):
        done = m.case and m.case.outcome
        for reason in m.reasons:
            lines[reason]["flagged"] += 1
            lines[reason][done[0].review.overall if done else "waiting" if m.case else "overflow"] += 1
    return [{"code": code, "label": RULES[code][0], "flagged": c["flagged"], "waiting": c["waiting"], "overflow": c["overflow"],
             "yield": ratio(c["fail"], c["fail"] + c["pass"] + c["partial"])}
            for code, c in sorted(lines.items(), key=lambda x: -x[1]["flagged"]) if code in RULES]


def defects(events) -> list[tuple[str, int]]:
    """Confirmed reasons in targeted cases, most frequent first."""
    names = dict(rubric.REASONS)
    found = Counter(r for m in members(events, "targeted") if m.case and m.case.outcome
                    for r in m.case.outcome[0].review.reasons)
    return [(names[code], n) for code, n in found.most_common() if code in names]


def agreement(events) -> dict:
    """First votes only: what each person thought before a lead or a correction."""
    pairs = defaultdict(dict)
    for case, slot, overall in Review.objects.filter(case__event__in=events, slot__in=("primary", "second"), revision=1).values_list(
            "case", "slot", "overall"):
        pairs[case][slot] = overall
    matrix = Counter((p["primary"], p["second"]) for p in pairs.values() if len(p) == 2)
    names = [o for o, _ in rubric.OVERALL]
    return ratio(sum(n for (a, b), n in matrix.items() if a == b), sum(matrix.values())) | {
        "matrix": [(dict(rubric.OVERALL)[a], [matrix[a, b] for b in names]) for a in names]}


# --- operations -------------------------------------------------------------------------------------------------------

def operations(events) -> dict:
    ok, stages = Q(status="ok"), ("server_total_ms", "provider_call_ms", "retrieval_ms")
    n = events.aggregate(
        requests=Count("id"), ok=Count("id", filter=ok), written=Count("id", filter=ok & Q(http_write_ok=True)),
        write_failures=Count("id", filter=Q(http_write_ok=False)), attempts=Sum("attempt_count"),
        catalogue=Count("id", filter=ok & Q(product_source="catalogue")), captured=Count("id", filter=Q(content="captured")),
        reused_model=Count("id", filter=ok & Q(cache_kind="model", cache_status__in=("hit", "coalesced"))),
        reused_catalogue=Count("id", filter=ok & Q(cache_kind="catalogue", cache_status="hit")),
        **{f"{s}_{p}": Percentile(F(s), at=q) for s in stages for p, q in (("p50", 0.5), ("p95", 0.95))})
    return n | {
        "coverage": ratio(n["captured"], n["written"]), "catalogue_share": ratio(n["catalogue"], n["ok"]),
        "model_reuse": ratio(n["reused_model"], n["ok"]), "catalogue_reuse": ratio(n["reused_catalogue"], n["ok"]),
        "stages": [(label, n[f"{s}_p50"], n[f"{s}_p95"]) for label, s in zip(("Server total", "Provider call", "Catalogue lookup"), stages)],
        "outcomes": list(events.exclude(ok).order_by().values("http_status", "error_code").annotate(n=Count("id")).order_by("-n")),
        "content": list(events.filter(ok, http_write_ok=True).order_by().values_list("content").annotate(n=Count("id")).order_by("-n"))}


def volume(events) -> list[dict]:
    return list(events.order_by().values(day=F("occurred_at__date")).annotate(
        n=Count("id"), failed=Count("id", filter=~Q(status="ok") | Q(http_write_ok=False))).order_by("day"))


def health(environment: str) -> dict:
    """Whether the numbers are current. Silence is reported as silence, never as zero searches."""
    now = datetime.now(timezone.utc)
    worker = WorkerState.objects.filter(name="worker").first()
    reports = SenderReport.objects.filter(environment=environment)
    seen = reports.aggregate(last=Max("at"))["last"]
    counts = Counter()
    for report in reports.filter(at__gte=now - timedelta(days=7)).values_list("counts", flat=True):
        counts.update({k: v for k, v in report.items() if isinstance(v, int) and k not in ("depth", "peak_depth")})
    lost = {k: n for k, n in counts.items() if k.startswith(("dropped", "failed")) and n}
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*), extract(epoch FROM now() - min(received_at)) FROM evals_inbox")
        waiting, oldest = cursor.fetchone()
    recent = Event.objects.filter(environment=environment, ingested_at__gte=now - timedelta(hours=1)).order_by("-ingested_at")[:500]
    lags = sorted((e.ingested_at - e.occurred_at).total_seconds() for e in recent.only("ingested_at", "occurred_at"))
    limit, warnings = settings.EVAL["stale_seconds"], []
    if not worker or (now - worker.beat_at).total_seconds() > limit:
        warnings.append("The worker is not running, so new searches and reviews are not being processed.")
    if not seen:
        warnings.append("No collector has reported for this environment. Searches may be happening that are not recorded here.")
    elif (now - seen).total_seconds() > limit:
        warnings.append(f"The collector last reported at {seen:%Y-%m-%d %H:%M} UTC. Later searches may be missing.")
    if lost:
        warnings.append(f"{sum(lost.values())} searches were lost before storage in the last 7 days, so counts are too low.")
    if oldest and oldest > limit:
        warnings.append(f"{waiting} stored searches are still waiting to be processed.")
    if deferred := Inbox.objects.filter(attempts__gt=0).count():
        warnings.append(f"{deferred} stored searches could not be processed yet. Nothing is lost: the worker tries them again by itself.")
    return {"warnings": warnings, "deferred": deferred, "worker_at": worker and worker.beat_at, "sender_at": seen, "waiting": waiting, "lost": lost,
            "retries": counts["retries"], "lag": lags[len(lags) // 2] if lags else None,
            "newest": Event.objects.filter(environment=environment).aggregate(at=Max("occurred_at"))["at"]}


def workload() -> dict:
    now = datetime.now(timezone.utc)
    slots = Assignment.objects.filter(state__in=("queued", "claimed"))
    done = Review.objects.filter(submitted_at__gte=now - timedelta(days=7))
    each = done.exclude(seconds=None).aggregate(m=Percentile(F("seconds"), at=0.5))["m"]
    waiting, week = slots.count(), done.count()
    seconds = each or settings.EVAL["seconds_each"]
    today = Review.objects.filter(submitted_at__gte=datetime.combine(now.date(), time.min, timezone.utc)).count()
    return {"waiting": waiting, "oldest": slots.aggregate(at=Min("queued_at"))["at"], "week": week, "today": today,
            "urgent": slots.filter(priority__gte=100).count(), "disputes": Case.objects.filter(state="dispute").count(),
            "median_seconds": each, "minutes_left": round(waiting * seconds / 60),
            "days_left": round(waiting / (week / 7), 1) if week else None,
            "daily": settings.EVAL["minutes"] * 60 // settings.EVAL["seconds_each"],
            "overflow": Membership.objects.filter(lane="targeted", case=None, event__payload__in=Payload.objects.readable()).count()}


def day_totals(environment: str, day) -> dict:
    """What a Rollup keeps: counts only."""
    start = datetime.combine(day, time.min, timezone.utc)
    events = Event.objects.filter(environment=environment, occurred_at__gte=start, occurred_at__lt=start + timedelta(days=1))
    n, q = operations(events), quality(list(members(events, "baseline")))
    windows = Window.objects.filter(environment=environment, day=day).aggregate(eligible=Sum("eligible"), selected=Sum("selected"))
    return {k: n[k] or 0 for k in ("requests", "ok", "write_failures", "attempts", "captured", "catalogue")} | {
        "p95_ms": n["server_total_ms_p95"], "eligible": windows["eligible"] or 0, "selected": windows["selected"] or 0, **q["tally"]}
