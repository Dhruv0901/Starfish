"""Background work on the evaluation database. Each step is one transaction that can be repeated or interrupted."""

from collections import Counter
from datetime import datetime, time, timedelta, timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import InterfaceError, OperationalError, connection, transaction
from django.db.models import Case as When_
from django.db.models import Count, F, IntegerField, Q, Value, When

from shopping_assistant.evaluation.contract import FUTURE, clean_event, clean_payload, draw

from . import metrics, queue
from .models import (Assignment, Audit, Case, Event, Inbox, LoginFailure, Membership, Payload, Policy, Regression, Resolution,
                     Review, Rollup, SenderReport, Tombstone, Window, WorkerState)
from .rules import POLICY, language_of, suspicions, worst

BATCH = 200
SAMPLE = "baseline-v1"


def now_utc():
    return datetime.now(timezone.utc)


def day_start(day):
    return datetime.combine(day, time.min, timezone.utc)


def _lock(name: str) -> None:
    """One worker at a time for a step, held until its transaction ends."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"starfish-eval-{name}"])


# --- from the inbox to events ----------------------------------------------------------------------------------------

def ingest(limit: int = BATCH) -> Counter:
    """Moves one batch. Rows leave the inbox in the same transaction that stores them, so none is lost or doubled.
    Only a malformed row is thrown away. Any other failure leaves it waiting, and a database fault also reaches the caller."""
    due = Inbox.objects.filter(Q(next_attempt_at=None) | Q(next_attempt_at__lte=now_utc())).order_by("attempts", "id")
    try:
        return _ingest(due, limit)
    except Exception:  # find the row at fault, set it aside for a while, and let the others through
        total = Counter()
        for pk, attempts in list(due.values_list("pk", "attempts")[:limit]):
            try:
                total += _ingest(Inbox.objects.filter(pk=pk), 1)
            except Exception as exc:
                _defer(pk, attempts, exc)
                if isinstance(exc, (OperationalError, InterfaceError)):
                    raise
                total["deferred"] += 1
        return total


def _defer(pk, attempts, exc) -> None:
    """Tries again after 5 s, 10 s and so on, up to 15 minutes, for as long as an event may be kept."""
    wait = timedelta(seconds=min(900, 5 * 2 ** min(attempts, 8)))
    Inbox.objects.filter(pk=pk).update(attempts=F("attempts") + 1, next_attempt_at=now_utc() + wait)
    if not attempts:
        queue.audit("system", "event_deferred", pk, type(exc).__name__)  # the type only: a message could quote the text


def _ingest(rows, limit) -> Counter:
    done, now = Counter(), now_utc()
    with transaction.atomic():
        rows = list(rows.select_for_update(skip_locked=True)[:limit])
        if not rows:
            return done
        text_allowed = Policy.objects.filter(id=1, content_enabled=True).exists()
        ids = [r.request_id for r in rows]
        known = {(m.environment, m.request_id) for model in (Event, Tombstone)
                 for m in model.objects.filter(request_id__in=ids).only("environment", "request_id")}
        events, bodies = [], []
        for row in rows:
            if (row.environment, row.request_id) in known:
                done["duplicate_or_deleted"] += 1
                continue
            try:
                fields = clean_event(row.event)
                at = datetime.fromisoformat(fields["occurred_at"])
                if (fields["environment"], fields["request_id"]) != (row.environment, str(row.request_id)) or at > now + FUTURE:
                    raise ValueError
            except (ValueError, AttributeError):
                done["rejected"] += 1
                queue.audit("system", "event_rejected", row.pk, "invalid_event")
                continue
            if at <= now - timedelta(days=settings.EVAL["event_days"]):
                done["too_old"] += 1
                continue
            body = None
            if fields["content"] == "captured" and row.payload is None:  # removed while it waited, by expiry or by the switch
                fields["content"] = "expired" if at <= now - timedelta(days=settings.EVAL["text_days"]) else "policy_off"
            elif fields["content"] == "captured":
                try:
                    body = clean_payload(row.payload)
                except (ValueError, TypeError):
                    fields["content"] = "sanitiser_error"
                else:
                    expires = min(datetime.fromisoformat(body["expires_at"]), at + timedelta(days=settings.EVAL["text_days"]))
                    fields["content"] = "expired" if expires <= now else "captured" if text_allowed else "policy_off"
                    body = {**body, "expires_at": expires} if fields["content"] == "captured" else None
            fields.pop("contract")
            events.append(Event(**fields | {"occurred_at": at}, received_at=row.received_at,
                                language=language_of(body["prompt"]) if body else "",
                                baseline_key=draw("baseline", SAMPLE, fields["request_id"])))
            bodies.append(body)
        Event.objects.bulk_create(events)
        kept = [(e, b) for e, b in zip(events, bodies) if b]
        Payload.objects.bulk_create(Payload(event=e, expires_at=b.pop("expires_at"), body=b) for e, b in kept)
        members = []
        for event, body in kept:
            if reasons := suspicions(event, body):
                members.append(Membership(event=event, lane="targeted", reasons=reasons, severity=worst(reasons), policy=POLICY))
            _count_late(event)
        Membership.objects.bulk_create(members)
        Inbox.objects.filter(pk__in=[r.pk for r in rows]).delete()
        done.update(stored=len(events), with_text=len(kept), suspected=len(members))
    return done


def _count_late(event) -> None:
    """An eligible event for a day that has closed is reported, and never sampled after the fact."""
    closed = Window.objects.filter(environment=event.environment, day=event.occurred_at.date())
    if window := closed.filter(policy=event.capture_policy).first() or closed.first():
        Window.objects.filter(pk=window.pk).update(late=F("late") + 1)


# --- choosing what people look at --------------------------------------------------------------------------------------

def reviewers() -> int:
    return get_user_model().objects.filter(is_active=True, groups__name="reviewer").distinct().count()


def capacity() -> int:
    """Judgements a day for the whole team."""
    return settings.EVAL["minutes"] * 60 // settings.EVAL["seconds_each"] * max(1, reviewers())


def outstanding() -> int:
    return Assignment.objects.filter(state__in=["queued", "claimed"]).count()


def assign_targeted() -> int:
    """Opens the worst, then oldest, suspicions up to the day's allowance. The rest stay visible as overflow."""
    with transaction.atomic():
        _lock("targeted")
        today = day_start(now_utc().date())
        given = list(Membership.objects.filter(lane="targeted", case__isnull=False, case__created_at__gte=today)
                     .exclude(reasons__contains=["manual"]).values_list("reasons", "severity"))
        by_rule = Counter(r for reasons, _ in given for r in reasons)
        rank = When_(When(severity="urgent", then=Value(2)), When(severity="major", then=Value(1)), default=Value(0),
                     output_field=IntegerField())
        waiting = (Membership.objects.filter(lane="targeted", case=None, event__payload__in=Payload.objects.readable())
                   .select_related("event").order_by(rank.desc(), "created_at", "id")[:BATCH])
        opened = 0
        for member in waiting:
            urgent = member.severity == "urgent"
            allowance = settings.EVAL["targeted"] + (settings.EVAL["reserve"] if urgent else 0)
            if len(given) + opened >= allowance:
                break
            if not urgent and any(by_rule[r] >= settings.EVAL["per_rule"] for r in member.reasons):
                continue  # one noisy rule must not fill the lane
            by_rule.update(member.reasons)
            priority = queue.URGENT if urgent else queue.NORMAL + 5 if member.severity == "major" else queue.ROUTINE
            member.case, _ = queue.open_case(member.event, priority)
            member.save(update_fields=["case"])
            opened += 1
        return opened


def close_windows(clock: datetime | None = None) -> int:
    """Draws the random sample for each finished UTC day. `clock` lets a local test pretend that the day is over."""
    clock = clock or now_utc()
    last = (clock - timedelta(minutes=settings.EVAL["grace_minutes"])).date()  # days before this one are complete
    first = last - timedelta(days=settings.EVAL["text_days"])
    closed = 0
    for environment in Event.objects.order_by().values_list("environment", flat=True).distinct():
        started = Event.objects.filter(environment=environment).order_by("occurred_at").values_list("occurred_at", flat=True).first()
        day = max(first, started.date())
        while day < last:
            closed += close_day(environment, day)
            day += timedelta(days=1)
    return closed


def close_day(environment: str, day) -> int:
    with transaction.atomic():
        _lock("windows")
        if Window.objects.filter(environment=environment, day=day).exists():
            return 0
        pool = Event.objects.filter(environment=environment, content="captured", status="ok", http_write_ok=True,
                                    occurred_at__gte=day_start(day), occurred_at__lt=day_start(day) + timedelta(days=1))
        cohorts = list(pool.order_by("capture_policy").values_list("capture_policy").annotate(n=Count("id")))
        total = sum(n for _, n in cohorts)
        wanted = settings.EVAL["baseline"]
        room = max(0, capacity() * settings.EVAL["backlog_days"] - outstanding())
        budget = min(wanted, room)
        fresh = []
        for policy, n in _share(cohorts, min(budget, total)) or [("none", (0, 0))]:
            eligible, k = n
            window = Window.objects.create(
                environment=environment, day=day, policy=policy, eligible=eligible, selected=k, budget=budget,
                probability=k / eligible if eligible else None, budget_note="full" if budget == wanted else "backlog",
                second_note="selected" if reviewers() > 1 else "unavailable")
            for event in pool.filter(capture_policy=policy).order_by("baseline_key", "request_id")[:k]:
                case, made = queue.open_case(event, queue.NORMAL)
                Membership.objects.create(event=event, lane="baseline", window=window, case=case, policy=SAMPLE)
                if not Payload.objects.readable().filter(event=event).exists() and case.state == "open":
                    queue._close_cases([event.pk], "expired")  # drawn anyway: replacing it would bias the sample
                elif made or not case.reviews.exists():
                    fresh.append(case)
        if reviewers() > 1:  # before anyone has scored them, and by a draw of its own
            fresh.sort(key=lambda c: draw("second", SAMPLE, str(c.event.request_id)))
            for case in fresh[:settings.EVAL["second"]]:
                Case.objects.filter(pk=case.pk).update(wants_second=True)
                Assignment.objects.get_or_create(case=case, slot="second", defaults={"priority": queue.NORMAL})
        queue.audit("system", "window_closed", f"{environment}/{day}")
        return 1


def _share(cohorts, budget) -> list[tuple[str, tuple[int, int]]]:
    """(policy, (N, k)) for each, with k in proportion to N and every whole case of the budget used."""
    total = sum(n for _, n in cohorts)
    if not total:
        return []
    exact = {policy: budget * n / total for policy, n in cohorts}
    share = {policy: int(v) for policy, v in exact.items()}
    for policy in sorted(exact, key=lambda p: share[p] - exact[p])[:budget - sum(share.values())]:
        share[policy] += 1
    return [(policy, (n, share[policy])) for policy, n in cohorts]


# --- expiry -----------------------------------------------------------------------------------------------------------

def expire(dry_run: bool = False) -> Counter:
    """Removes text at its expiry and events at theirs. Readers were refused from the moment of expiry, not from now."""
    now, done = now_utc(), Counter()
    old = now - timedelta(days=settings.EVAL["event_days"])
    stale = {
        "audit": Audit.objects.filter(at__lte=now - timedelta(days=settings.EVAL["audit_days"])),
        "sender_reports": SenderReport.objects.filter(at__lte=old),
        "inbox": Inbox.objects.filter(received_at__lte=old),
        "login_failures": LoginFailure.objects.filter(at__lte=now - timedelta(days=1)),
        "tombstones": Tombstone.objects.filter(at__lte=old - timedelta(days=30)),  # by then the event is refused by age
    }
    texts, notes = Payload.objects.filter(expires_at__lte=now), Review.objects.filter(note_expires_at__lte=now)
    waiting = Inbox.objects.filter(payload__isnull=False).filter(  # the text goes on time, and the search itself can still be filed
        Q(payload__expires_at__lte=now.isoformat()) | Q(received_at__lte=now - timedelta(days=settings.EVAL["text_days"])))
    events = Event.objects.filter(occurred_at__lte=old)
    if dry_run:
        return Counter({"texts": texts.count(), "notes": notes.count(), "inbox_texts": waiting.count(), "events": events.count(),
                        **{k: q.count() for k, q in stale.items()}})
    while ids := list(texts.values_list("pk", flat=True)[:1000]):
        with transaction.atomic():
            queue._close_cases(ids, "expired")
            Regression.objects.filter(source_case__event__in=ids).update(source_case=None)
            done["texts"] += Payload.objects.filter(pk__in=ids).delete()[0]
    done["notes"] = notes.update(note="", note_expires_at=None)
    done["inbox_texts"] = waiting.update(payload=None)
    for environment, day in sorted(set(events.values_list("environment", "occurred_at__date").distinct())):
        roll_up(environment, day, final=True)  # committed first: if this fails, nothing of that day is deleted
        aged = events.filter(environment=environment, occurred_at__gte=day_start(day), occurred_at__lt=day_start(day) + timedelta(days=1))
        while ids := list(aged.values_list("pk", flat=True)[:1000]):
            with transaction.atomic():
                done["events"] += Event.objects.filter(pk__in=ids).delete()[1].get("evals.Event", 0)
    Window.objects.filter(day__lt=old.date(), membership=None).delete()
    for name, rows in stale.items():
        done[name] = rows.delete()[0]
    if sum(done.values()):
        queue.audit("system", "purged", "", str(sum(done.values())))
    return done


def roll_up(environment: str, day, final: bool = False) -> None:
    """Stores a day's totals. `final` is for the moment before its first event is deleted: they never change after that."""
    with transaction.atomic():
        _lock("rollup")
        if not Rollup.objects.filter(environment=environment, day=day, finalized_at__isnull=False).exists():
            Rollup.objects.update_or_create(environment=environment, day=day, defaults={
                "counts": metrics.day_totals(environment, day), "finalized_at": now_utc() if final else None})


def refresh_rollups() -> None:
    """Yesterday, today, and any day whose outcome changed lately, so a correction reaches the day of the search."""
    now = now_utc()
    days = {(e, (now - timedelta(days=d)).date()) for e in Event.objects.order_by().values_list("environment", flat=True).distinct()
            for d in (0, 1)}
    changed = Resolution.objects.filter(at__gte=now - timedelta(minutes=30))
    days |= set(changed.values_list("case__event__environment", "case__event__occurred_at__date"))
    for environment, day in days:
        roll_up(environment, day)


# --- one pass ---------------------------------------------------------------------------------------------------------

def beat(detail) -> None:
    WorkerState.objects.update_or_create(name="worker", defaults={"beat_at": now_utc(), "detail": detail})


def fast_pass() -> Counter:
    """Every second or so: new events, and claims that ran out."""
    total = Counter()
    while batch := ingest():
        total += batch
    if total["suspected"]:
        total["opened"] = assign_targeted()
    total["recovered"] = queue.recover()
    return +total


def slow_pass(clock: datetime | None = None) -> Counter:
    """Every minute: samples, allowances, expiry and totals."""
    total = Counter(windows=close_windows(clock), opened=assign_targeted())
    total += expire()
    refresh_rollups()
    return +total


def switch(user, name: str, on: bool) -> None:
    """One of the two central switches. Turning content off also discards every snapshot that is not yet stored."""
    with transaction.atomic():
        Policy.objects.update_or_create(id=1, defaults={name: on})
        if name == "content_enabled" and not on:
            Inbox.objects.exclude(payload=None).update(payload=None)
        queue.audit(user, name, "", "on" if on else "off")
