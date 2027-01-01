import random
import uuid
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from evals import worker
from evals.models import Event, Inbox, Payload
from shopping_assistant.evaluation.contract import CONTRACT, draw
from shopping_assistant.evaluation.sanitise import VERSION

# (request, what came back). All invented.
SEARCHES = [
    ("Tim Tam Double Coat 200 g, no caramel", [("Tim Tam Chewy Caramel", "Chocolate biscuits with caramel, 175 g."), ("Tim Tam Double Coat", "Double coated chocolate biscuits, 200 g.")]),
    ("That black spread for toast with less salt", [("Vegemite 40% Less Salt", "Yeast spread with reduced salt, 235 g.")]),
    ("Full cream milk 1 L", [("Dairy Farmers Full Cream Milk", "Fresh full cream milk, 2 L.")]),
    ("Quick snacks for work", [("Arnott's Shapes Barbecue", "Baked savoury crackers, 175 g."), ("Carman's Muesli Bars", "Oat bars, 6 pack."), ("Carman's Muesli Bars 12 pack", "Oat bars, 12 pack.")]),
    ("मुझे बिना चीनी वाली चाय चाहिए", [("Sweet Masala Chai Mix", "Instant tea with sugar, 200 g.")]),
    ("Lactose-free doodh, 1 litre", [("Zymil Full Cream", "Lactose free milk, 1 L.")]),
    ("Something crunchy for soup", [("La Famiglia Croutons", "Garlic croutons, 125 g."), ("Vita-Weat Crackers", "Wholegrain crackers, 250 g.")]),
    ("Gluten-free pasta spirals", [("San Remo Gluten Free Spirals", "Gluten free pasta, 350 g.")]),
    ("A thing that does not exist", []),
]


def event(rng, at, environment="local", shared=0.2, release="demo-1"):
    """One synthetic event in the shape the API sends, with its snapshot when it was shared."""
    request_id = str(uuid.UUID(int=rng.getrandbits(128), version=4))
    ok = rng.random() > 0.04
    cached, catalogue, opted = rng.random() < 0.15, rng.random() < 0.2, rng.random() < shared
    prompt, products = rng.choice(SEARCHES)
    provider = None if cached or catalogue or not ok else round(rng.lognormvariate(8.6, 0.35))
    fields = {
        "contract": CONTRACT, "environment": environment, "request_id": request_id, "occurred_at": at.isoformat(), "release": release,
        "prompt_version": "step-02-v1", "schema_version": "1.1" if catalogue and ok else "1.0", "provider_mode": "live",
        "http_status": 200 if ok else 502, "status": "ok" if ok else "error", "error_code": None if ok else "UPSTREAM_ERROR",
        "retryable": None if ok else True, "http_write_ok": rng.random() > 0.01, "requested_n": 6, "returned_n": len(products) if ok else None,
        "product_source": ("catalogue" if catalogue else "model_suggestion") if ok else None, "retrieval_mode": "serve",
        "retrieval_status": "exact" if catalogue else "no_match", "route_reason": "exact_identity" if catalogue else "no_match",
        "retrieval_degraded": False, "retrieval_ms": round(rng.uniform(20, 90), 3), "cache_status": "hit" if cached else "miss",
        "cache_kind": "catalogue" if catalogue else "model", "server_total_ms": (provider or 0) + rng.randrange(5, 120),
        "provider_call_ms": provider, "attempt_count": int(provider is not None), "model_id": "scripted-demo" if provider else None,
        "cold_start": False, "opted_in": opted, "capture_policy": "capture-v1@1", "capture_probability": 1.0}
    keep = ok and opted and fields["http_write_ok"]
    fields["content"] = "captured" if keep else "not_eligible" if not (ok and fields["http_write_ok"]) else "not_shared"
    payload = {
        "prompt": prompt, "top_n": 6, "interpreted_description": "A grocery item matching the description.", "assumptions": [],
        "products": [{"rank": i, "name": n, "description": d, "reason": "It fits the request."} for i, (n, d) in enumerate(products, 1)],
        "shortfall_reason": "Few products fit.", "notice_version": "v1", "sanitiser_version": VERSION, "redactions": {},
        "expires_at": (at + timedelta(days=settings.EVAL["text_days"])).isoformat()} if keep else None
    return fields, payload


class Command(BaseCommand):
    help = "Loads invented searches into a local evaluation database. Refuses to run anywhere else."

    def add_arguments(self, parser):
        parser.add_argument("--events", type=int, default=200)
        parser.add_argument("--days", type=int, default=5)
        parser.add_argument("--shared", type=float, default=0.3)
        parser.add_argument("--bulk", action="store_true", help="for load tests: write events directly, not through the inbox")

    def handle(self, *args, events, days, shared, bulk, **options):
        if not settings.LOCAL:
            raise CommandError("Synthetic data is refused outside a local environment")
        rng, now, made = random.Random(7), datetime.now(timezone.utc), 0
        while made < events:
            batch = [event(rng, now - timedelta(seconds=rng.uniform(60, days * 86400)), settings.ENVIRONMENT, shared)
                     for _ in range(min(2000, events - made))]
            made += len(batch)
            if not bulk:
                Inbox.objects.bulk_create(Inbox(environment=f["environment"], request_id=f["request_id"], event=f, payload=p) for f, p in batch)
                continue
            rows = Event.objects.bulk_create(
                Event(**{k: v for k, v in f.items() if k != "contract"} | {"occurred_at": datetime.fromisoformat(f["occurred_at"])},
                      received_at=now, baseline_key=draw("baseline", worker.SAMPLE, f["request_id"])) for f, _ in batch)
            Payload.objects.bulk_create(Payload(event=e, expires_at=datetime.fromisoformat(p.pop("expires_at")), body=p)
                                        for e, (_, p) in zip(rows, batch) if p)
        self.stdout.write(f"{made} synthetic searches loaded")
