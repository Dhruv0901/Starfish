import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Count
from django.test import Client
from django.test.utils import CaptureQueriesContext

from evals import queue, worker
from evals.models import Assignment, Event, Inbox, Payload, Profile, Resolution, Review

from .seed_demo import event as invented


def percentiles(values):
    values = sorted(values)
    return "  ".join(f"p{p} {values[min(len(values) - 1, int(len(values) * p / 100))]:7.1f} ms" for p in (50, 95, 99))


def vote(event):
    """A valid pass for any answer."""
    labels = [{"rank": r, "relevance": "2", "hard": "met", "clue": "", "evidence": "na"} for r in range(1, event.returned_n + 1)]
    return {"intent": "exact", "interpretation": "correct", "list_quality": ["appropriate" if labels else "justified_empty"], "overall": "pass",
            "severity": "routine", "best_rank": 1 if labels else None, "reasons": [], "cause": "", "escalate": False, "note": "", "labels": labels}


class Command(BaseCommand):
    help = "Measures the queue and the pages on a throwaway local database, after seed_demo --events 100000 --bulk."

    def add_arguments(self, parser):
        parser.add_argument("--reviewers", type=int, default=12)
        parser.add_argument("--cases", type=int, default=600)
        parser.add_argument("--rounds", type=int, default=40, help="requests for each page")
        parser.add_argument("--plans", action="store_true", help="print the plan of each page's slowest query")

    def handle(self, *args, reviewers, cases, rounds, plans, **options):
        if not settings.LOCAL:
            raise CommandError("This writes invented reviews, so it is refused outside a local environment")
        self.stdout.write(f"{Event.objects.count()} searches, {Payload.objects.count()} with text")
        people = [self.person(f"load-{i}", "reviewer") for i in range(reviewers)]
        for e in Event.objects.filter(payload__isnull=False, case__isnull=True).order_by("-occurred_at")[:cases]:
            queue.open_case(e, queue.NORMAL)
        worker.switch("load_check", "review_access_enabled", True)
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE")
        self.race(people)
        self.pages(rounds, plans)

    def person(self, name, *roles):
        user, _ = get_user_model().objects.get_or_create(username=name)
        user.groups.set([Group.objects.get_or_create(name=r)[0] for r in roles])
        Profile.objects.get_or_create(user=user)
        return user

    def race(self, people):
        """Everyone takes from one queue and submits each vote twice, while new searches keep arriving."""
        claims, submits, errors, arrived, delays, done = [], [], [], [], [], threading.Event()

        def arrive():
            import random
            rng = random.Random(uuid.uuid4().int)
            while not done.is_set():
                rows = [invented(rng, datetime.now(timezone.utc), settings.ENVIRONMENT, 0.3) for _ in range(20)]
                began = time.perf_counter()
                Inbox.objects.bulk_create(Inbox(environment=f["environment"], request_id=f["request_id"], event=f, payload=p) for f, p in rows)
                while worker.ingest():
                    pass
                delays.append((time.perf_counter() - began) * 1000)
                arrived.append(len(rows))
                done.wait(0.2)
            connection.close()

        def review(user):
            try:
                while True:
                    began = time.perf_counter()
                    slot = queue.claim_next(user)
                    if slot is None:
                        return
                    claims.append((time.perf_counter() - began) * 1000)
                    key, scored = uuid.uuid4(), vote(slot.case.event)
                    began = time.perf_counter()
                    queue.submit(user, slot.pk, slot.revision, key, scored)
                    submits.append((time.perf_counter() - began) * 1000)
                    queue.submit(user, slot.pk, slot.revision, key, scored)
            except Exception as exc:
                errors.append(type(exc).__name__)
            finally:
                connection.close()

        before, resolved, began = Review.objects.count(), Resolution.objects.count(), time.perf_counter()
        feeder = threading.Thread(target=arrive)
        feeder.start()
        with ThreadPoolExecutor(len(people)) as pool:
            list(pool.map(review, people))
        seconds = time.perf_counter() - began
        done.set()
        feeder.join()
        twice = (Resolution.objects.filter(active=True).values("case").annotate(n=Count("id")).filter(n__gt=1).count()
                 + Review.objects.values("case", "slot").annotate(n=Count("id")).filter(n__gt=1, slot="primary").count())
        self.stdout.write(f"{len(people)} reviewers finished {len(submits)} cases in {seconds:.1f} s while {sum(arrived)} searches arrived; errors {errors or 0}")
        self.stdout.write(f"  new votes {Review.objects.count() - before}, new outcomes {Resolution.objects.count() - resolved}, "
                          f"cases with two outcomes or two first votes: {twice}, left claimed: {Assignment.objects.filter(state='claimed').count()}")
        for name, values in (("claim", claims), ("submit", submits), ("store 20 arrivals", delays)):
            self.stdout.write(f"  {name:<20}{percentiles(values)}")

    def pages(self, rounds, plans):
        client = Client(headers={"host": "localhost"})
        client.force_login(self.person("load-lead", "lead", "reviewer", "operator"))
        some = Event.objects.order_by("-occurred_at")[500]
        old = Event.objects.order_by("-occurred_at")[Event.objects.count() // 2].occurred_at + timedelta(seconds=1)
        for url in ("/searches/", "/searches/?days=30", "/searches/?outcome=problem", "/searches/?cache=hit&retrieval=serve", "/searches/?outcome=empty&days=30",
                    f"/searches/?days=90&before={int(old.timestamp() * 1_000_000)}.1", f"/searches/?request_id={some.request_id}", f"/searches/{some.pk}/", "/searches/rows/",
                    "/overview/", "/overview/?days=30", "/review/", "/disagreements/"):
            times = []
            for _ in range(rounds):
                began = time.perf_counter()
                status = client.get(url).status_code
                times.append((time.perf_counter() - began) * 1000)
            self.stdout.write(f"  {url.replace(str(some.request_id), 'ID'):<42}{status}  {percentiles(times)}")
            if plans:
                with CaptureQueriesContext(connection) as seen:
                    client.get(url)
                slowest = max((q for q in seen if q["sql"].startswith("SELECT")), key=lambda q: float(q["time"]))
                with connection.cursor() as cursor:
                    cursor.execute("EXPLAIN (ANALYZE, BUFFERS OFF, COSTS OFF) " + slowest["sql"])
                    self.stdout.write("\n".join("      " + line for line, in cursor.fetchall()[:14]))
