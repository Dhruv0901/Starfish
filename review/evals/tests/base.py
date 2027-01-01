"""Invented searches and people for the PostgreSQL tests. Django makes and drops its own test_... database."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from evals import queue, worker
from evals.models import Assignment, Case, Event, Inbox, Policy, Profile
from shopping_assistant.evaluation.contract import CONTRACT

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "evaluation"
PASSWORD = "local-test-only-9182"
CARAMEL = [("Tim Tam Chewy Caramel", "Chocolate biscuits with caramel, 175 g."), ("Tim Tam Double Coat", "Double coated biscuits, 200 g.")]


def now():
    return datetime.now(timezone.utc)


def person(name, *roles, languages=()):
    user = get_user_model().objects.create_user(name, password=PASSWORD)
    user.groups.set([Group.objects.get_or_create(name=r)[0] for r in roles])
    Profile.objects.create(user=user, languages=list(languages))
    return user


def allow_content(on=True):
    Policy.objects.update_or_create(id=1, defaults={"content_enabled": on, "review_access_enabled": True})


def row(prompt="Something crunchy for soup", products=(("Croutons", "Garlic croutons, 125 g."),), at=None, top_n=None, shared=True,
        request_id=None, **fields):
    """One inbox row as the API writes it."""
    at = at or now()
    top_n = top_n or max(1, len(products))
    request_id = str(request_id or uuid.uuid4())
    event = {"contract": CONTRACT, "environment": "local", "request_id": request_id, "occurred_at": at.isoformat(), "http_status": 200,
             "status": "ok", "http_write_ok": True, "requested_n": top_n, "returned_n": len(products), "content": "captured" if shared else "not_shared",
             "product_source": "model_suggestion", "retrieval_mode": "off", "cache_status": "disabled", "server_total_ms": 40, "attempt_count": 1,
             "provider_call_ms": 30, "opted_in": shared, "capture_policy": "capture-v1@1", "capture_probability": 1.0} | fields
    payload = {"prompt": prompt, "top_n": top_n, "interpreted_description": "A grocery item.", "assumptions": [],
               "products": [{"rank": i, "name": n, "description": d, "reason": "It fits."} for i, (n, d) in enumerate(products, 1)],
               "shortfall_reason": None, "notice_version": "v1", "sanitiser_version": "sanitiser-v1", "redactions": {},
               "expires_at": (at + timedelta(days=14)).isoformat()} if shared else None
    return Inbox(environment=event["environment"], request_id=request_id, event=event, payload=payload)


def store(*rows) -> list[Event]:
    Inbox.objects.bulk_create(rows)
    while worker.ingest():
        pass
    found = {str(e.request_id): e for e in Event.objects.filter(request_id__in=[r.request_id for r in rows])}
    return [found.get(r.request_id) for r in rows]


def vote(event_or_ranks=1, kind="pass", **changes):
    """A consistent vote. A fail marks rank 1 as violating an exclusion."""
    ranks = event_or_ranks if isinstance(event_or_ranks, int) else event_or_ranks.returned_n
    bad = kind == "fail"
    labels = [{"rank": r, "relevance": "2", "hard": "violated" if bad and r == 1 else "met" if r == 1 else "none",
               "clue": "exclusion" if bad and r == 1 else "", "evidence": "na"} for r in range(1, ranks + 1)]
    return {"intent": "exact", "interpretation": "correct", "list_quality": ["order"] if bad else ["appropriate"] if ranks else ["justified_empty"],
            "overall": kind, "severity": "major" if bad else "routine", "best_rank": (2 if ranks > 1 else None) if bad else 1 if ranks else None,
            "reasons": ["negation"] if bad else [] if kind == "pass" else ["other"], "cause": "", "escalate": False, "note": "", "labels": labels} | changes


def decide(user, case, overall, **changes):
    """An outcome without going through a claim."""
    slot = case.assignment_set.get(slot="primary")
    Assignment.objects.filter(pk=slot.pk).update(state="claimed", owner=user, claimed_at=now(), lease_expires_at=now() + timedelta(minutes=5))
    return queue.submit(user, slot.pk, slot.revision, uuid.uuid4(), vote(case.event, overall, **changes))


# A confirmed miss of both products: nothing relevant and no requirement to check.
MISS = {"best_rank": None, "labels": [{"rank": r, "relevance": "0", "hard": "none", "clue": "", "evidence": "na"} for r in (1, 2)]}


def two_unlike_days(user, day):
    """18 of 18 searches scored right the day before, and 18 of 1,800 scored wrong on `day`. A plain average would say 50%."""
    store(*(row(prompt=f"a{i}", products=CARAMEL, top_n=6, at=day - timedelta(days=1, seconds=i)) for i in range(18)))
    store(*(row(prompt=f"b{i}", products=CARAMEL, top_n=6, at=day + timedelta(seconds=i)) for i in range(1800)))
    worker.close_windows()
    Case.objects.update(wants_second=False)  # one vote settles each of them, however many reviewers the test has
    for case in Case.objects.filter(membership__lane="baseline").select_related("event"):
        early = case.event.occurred_at < day
        decide(user, case, "pass" if early else "fail", **({} if early else MISS))


def form(v, slot, key=None, **more):
    """The same vote as a browser would post it."""
    data = {k: v[k] for k in ("intent", "interpretation", "overall", "severity", "list_quality", "reasons", "cause", "note")}
    data |= {"key": str(key or uuid.uuid4()), "revision": slot.revision if slot else "", "best_rank": v["best_rank"] or ""} | more
    for label in v["labels"]:
        data |= {f"{k}_{label['rank']}": label[k] for k in ("relevance", "hard", "clue", "evidence")}
    if v["escalate"]:
        data["escalate"] = "1"
    return data


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
