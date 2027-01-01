import json
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import LoginView
from django.db import DatabaseError, connection
from django.db.models import Exists, OuterRef, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone as django_time
from django.views.decorators.http import require_GET, require_POST

from . import charts, forms, metrics, queue, rubric, worker
from .access import allow, audit, login_key, roles
from .models import Audit, Case, Event, Incident, LoginFailure, Membership, Payload, Policy, Regression, Rollup, WorkerState
from .queue import Conflict
from .rules import LANGUAGES, RULES

PAGE = 25
PERIODS = {"1": "Last 24 hours", "7": "Last 7 days", "30": "Last 30 days", "90": "Last 90 days"}
OUTCOMES = {"ok": "Answered", "problem": "Failed or not delivered", "error": "Error", "undelivered": "Not delivered",
            "empty": "Answered with nothing"}
CONTENT = {"captured": "Shared", "metadata_mode": "Not shared", "not_shared": "Not shared", "outside_sample": "Outside capture sample",
           "policy_off": "Unavailable", "not_eligible": "Unavailable", "suppressed": "Suppressed", "sanitiser_error": "Suppressed",
           "oversize": "Suppressed", "expired": "Expired"}
FILTERS = {"release": "release", "prompt": "prompt_version", "model": "model_id", "source": "product_source",
           "cache": "cache_status", "retrieval": "retrieval_mode", "language": "language", "policy": "capture_policy"}


# --- signing in and health -------------------------------------------------------------------------------------------

class SignIn(LoginView):
    template_name = "evals/login.html"

    def post(self, request, *args, **kwargs):
        """After too many failures for one name, further tries are refused for 15 minutes on every replica."""
        key = login_key(request.POST.get("username", ""))
        recent = LoginFailure.objects.filter(key=key, at__gt=django_time.now() - timedelta(minutes=15))
        if recent.count() >= settings.EVAL["login_failures"]:
            audit("anonymous", "login", "", "throttled")
            return render(request, "evals/login.html", {"form": self.get_form_class()(), "throttled": True}, status=429)
        response = super().post(request, *args, **kwargs)
        if request.user.is_authenticated:
            recent.delete()
            audit(request.user, "login")
        else:
            LoginFailure.objects.create(key=key)
            audit("anonymous", "login", "", "failed")
        return response


@require_GET
def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM evals_policy LIMIT 1")
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    beat = WorkerState.objects.filter(name="worker").values_list("beat_at", flat=True).first()
    fresh = bool(beat and (django_time.now() - beat).total_seconds() <= settings.EVAL["stale_seconds"])
    return JsonResponse({"status": "ok", "worker": "ok" if fresh else "stale"})


@allow("analyst", "reviewer", "lead", "operator")
def home(request):
    return redirect("review" if roles(request.user) == {"reviewer"} else "overview")


# --- choosing which searches a page is about ---------------------------------------------------------------------------

def chosen(request):
    """(events, what was asked for). Filters are fixed codes and IDs, so no address ever holds shopper text."""
    get = request.GET
    days = get.get("days") if get.get("days") in PERIODS else "7"
    picked = {"days": days, "environment": get.get("environment") or settings.ENVIRONMENT}
    events = Event.objects.filter(environment=picked["environment"], occurred_at__gte=django_time.now() - timedelta(days=int(days)))
    for name, column in FILTERS.items():
        if value := get.get(name, "")[:80]:
            events = events.filter(**{f"{column}__isnull": True} if value == "none" else {column: value})
            picked[name] = value
    outcome = get.get("outcome")
    if outcome in OUTCOMES:
        picked["outcome"] = outcome
        events = events.filter({"ok": Q(status="ok"), "error": ~Q(status="ok"), "undelivered": Q(http_write_ok=False),
                                "problem": ~Q(status="ok") | Q(http_write_ok=False),
                                "empty": Q(status="ok", returned_n=0)}[outcome])
    if re.fullmatch(r"\d{4}-\d\d-\d\d", get.get("day", "")):
        try:
            start = datetime.fromisoformat(get["day"]).replace(tzinfo=timezone.utc)
            events = events.filter(occurred_at__gte=start, occurred_at__lt=start + timedelta(days=1))
            picked["day"] = get["day"]
        except ValueError:
            pass
    return events, picked


def options(picked) -> dict:
    """What each filter can be set to, from the period's own events."""
    since = Event.objects.filter(environment=picked["environment"], occurred_at__gte=django_time.now() - timedelta(days=int(picked["days"])))
    seen = {name: set() for name in FILTERS}
    for row in since.order_by().values_list(*FILTERS.values()).distinct()[:2000]:
        for name, value in zip(FILTERS, row):
            seen[name].add("none" if value is None else value)
    environments = set(Event.objects.order_by().values_list("environment", flat=True).distinct()) | {picked["environment"]}
    titles = {"release": "Release", "prompt": "Prompt version", "model": "Model", "source": "Answer source", "cache": "Cache",
              "retrieval": "Catalogue mode", "language": "Language", "policy": "Capture policy"}
    lists = [("days", "Period", list(PERIODS.items())), ("environment", "Environment", [(e, e) for e in sorted(environments)]),
             ("outcome", "Outcome", [("", "All"), *OUTCOMES.items()])]
    lists += [(name, titles[name], [("", "All"), *((v, "Not recorded" if v == "none" else v.replace("_", " ")) for v in sorted(seen[name] - {""}))])
              for name in FILTERS]
    return {"filters": [{"name": n, "title": t, "options": [(v, label, picked.get(n, "") == v) for v, label in o]}
                        for n, t, o in lists if len(o) > 1 or n in picked], "day": picked.get("day")}


# --- overview --------------------------------------------------------------------------------------------------------

@allow("analyst", "reviewer", "lead", "operator")
@require_GET
def overview(request):
    events, picked = chosen(request)
    sample, triggers = metrics.baseline(events), metrics.targeted(events)
    can_open = bool(roles(request.user) & {"lead", "operator"})
    ops, kept = metrics.operations(events), Counter()
    for state, n in ops["content"]:
        kept[CONTENT[state]] += n

    def link(**more):
        return f"/searches/?{urlencode(picked | more)}" if can_open else ""

    return render(request, "evals/overview.html", options(picked) | {
        "health": metrics.health(picked["environment"]), "ops": ops, "sample": sample, "triggers": triggers,
        "agreement": metrics.agreement(events), "work": metrics.workload(), "define": metrics.DEFINITIONS, "days_shown": PERIODS[picked["days"]],
        "kept": kept.most_common(), "reviewers": worker.reviewers(), "overalls": [label for _, label in rubric.OVERALL],
        "quality_chart": charts.intervals(sample["days"], link), "volume_chart": charts.columns(metrics.volume(events), link),
        "defect_chart": charts.bars(metrics.defects(events)), "problems_link": link(outcome="problem"),
        "trigger_links": {t["code"]: link(trigger=t["code"]) for t in triggers} if "lead" in roles(request.user) else {},
        "older": Rollup.objects.filter(environment=picked["environment"], day__lt=(django_time.now() - timedelta(
            days=settings.EVAL["event_days"])).date()).order_by("-day")[:60]})


# --- searches ----------------------------------------------------------------------------------------------------------

def _state_of(event):
    """Shown to people who may still score the case, so it says nothing about any vote."""
    case = next(iter(event.case_set.all()), None)
    return {None: "Not selected", "resolved": "Reviewed", "expired": "Closed, text expired", "private": "On hold"}.get(
        case and case.state, "In review")


def rows_of(request):
    events, picked = chosen(request)
    wanted = request.GET.get("request_id", "").strip()
    if wanted:
        picked["request_id"] = wanted[:36]
        try:
            events = Event.objects.filter(environment=picked["environment"], request_id=uuid.UUID(wanted))
        except ValueError:
            events = Event.objects.none()
    trigger = request.GET.get("trigger")
    if trigger in RULES and "lead" in roles(request.user):  # an open case would tell its next scorer why it was picked
        picked["trigger"] = trigger
        events = events.filter(membership__in=Membership.objects.filter(lane="targeted", reasons__contains=[trigger]).filter(
            Q(case=None) | Q(case__state="resolved")))
    if m := re.fullmatch(r"(\d{1,20})\.(\d{1,20})", request.GET.get("before", "")):  # microseconds, then the row's own ID
        at = datetime.fromtimestamp(0, timezone.utc) + timedelta(microseconds=min(int(m[1]), 10 ** 16))
        events = events.filter(Q(occurred_at__lt=at) | Q(occurred_at=at, id__lt=int(m[2])))
    rows = list(events.order_by("-occurred_at", "-id").prefetch_related("case_set")[:PAGE + 1])
    more, rows = len(rows) > PAGE, rows[:PAGE]
    texts = {}
    if "lead" in roles(request.user) and Policy.objects.filter(id=1, review_access_enabled=True).exists():
        texts = {p.pk: p.body for p in Payload.objects.readable().filter(pk__in=[e.pk for e in rows])}
        if texts:
            audit(request.user, "list_viewed", f"{len(texts)} texts")
    for e in rows:
        body = texts.get(e.pk)
        e.excerpt = body and body["prompt"][:90]
        e.top = body and (body["products"][0]["name"] if body["products"] else "Nothing returned")
        e.hidden_because = "Restricted" if e.content == "captured" and not texts else (
            "Expired or withdrawn" if e.content == "captured" else CONTENT[e.content])
        e.review_state, e.origin = _state_of(e), origin(e)
    following = ""
    if more:
        last = rows[-1]
        micros = (last.occurred_at - datetime.fromtimestamp(0, timezone.utc)) // timedelta(microseconds=1)
        following = "?" + urlencode(picked | {"before": f"{micros}.{last.pk}"})
    return rows, picked, following


def origin(e) -> str:
    """Who wrote the answer and whether it was made for this search. A shadow result never counts as the answer."""
    if e.status != "ok":
        return "No answer"
    source = {"catalogue": "Catalogue", "model_suggestion": "Claude"}.get(e.product_source, "Not recorded")
    how = {"hit": "stored answer", "coalesced": "shared call"}.get(e.cache_status if e.cache_kind else None, "fresh")
    fallback = ", catalogue lookup failed" if e.retrieval_degraded and e.retrieval_mode == "serve" else ""
    return f"{source}, {how}{fallback}"


@allow("lead", "operator")
@require_GET
def searches(request):
    rows, picked, following = rows_of(request)
    return render(request, "evals/searches.html", options(picked) | {
        "rows": rows, "following": following, "first_page": "before" not in request.GET, "request_id": picked.get("request_id", ""),
        "health": metrics.health(picked["environment"]), "trigger": RULES.get(picked.get("trigger"), [""])[0],
        "refresh": "/searches/rows/?" + urlencode(picked)})


@allow("lead", "operator")
@require_GET
def search_rows(request):
    return render(request, "evals/_rows.html", {"rows": rows_of(request)[0]})


@allow("lead", "operator")
@require_GET
def search(request, pk):
    event = get_object_or_404(Event, pk=pk)
    is_lead = "lead" in roles(request.user)
    body, case = None, Case.objects.filter(event=event).first()
    if is_lead and Policy.objects.filter(id=1, review_access_enabled=True).exists():
        payload = Payload.objects.readable().filter(event=event).first()
        body = payload and payload.body
        if body:
            audit(request.user, "text_viewed", event.request_id)
    history = case if case and case.state == "resolved" and is_lead else None
    facts = [("Answer", origin(event)), ("Server time", ms(event.server_total_ms)), ("Provider call", ms(event.provider_call_ms)),
             ("Provider attempts", event.attempt_count), ("Model", event.model_id), ("Catalogue mode", event.retrieval_mode),
             ("Catalogue lookup", ms(event.retrieval_ms)), ("Catalogue result", event.retrieval_status), ("Route reason", event.route_reason),
             ("Catalogue would have answered", event.would_serve if event.retrieval_mode == "shadow" else None),
             ("Suggestions removed by checks", event.suggestions_removed), ("Cache", event.cache_status), ("Claude answer cache", event.cache_model),
             ("Catalogue answer cache", event.cache_catalogue), ("Cache wait", ms(event.cache_wait_ms)), ("First request after start", None if event.cold_start is None else "yes" if event.cold_start else "no"),
             ("Input / output tokens", f"{event.input_tokens} / {event.output_tokens}" if event.input_tokens is not None else None),
             ("Release", event.release), ("Prompt version", event.prompt_version), ("Response version", event.schema_version),
             ("Capture policy", event.capture_policy)]
    return render(request, "evals/search.html", {
        "e": event, "body": body, "facts": facts, "case": case, "state": _state_of(event), "history": history, "lead": is_lead,
        "why_hidden": "Your role does not include shopper text." if event.content == "captured" and not is_lead else
        "Expired" if event.content == "captured" else CONTENT[event.content],
        "outcome": history and history.resolutions.filter(active=True).select_related("review").first()})


def ms(value):
    return None if value is None else f"{value:,.0f} ms"


@allow("lead", content=True)
@require_POST
def flag(request, pk):
    event = get_object_or_404(Event, pk=pk)
    try:
        queue.flag(request.user, event)
        messages.success(request, "Added to the targeted queue.")
    except Conflict as exc:
        messages.error(request, str(exc))
    return redirect("search", pk)


@allow("lead", content=True)
@require_POST
def hide(request, pk):
    queue.hide(request.user, get_object_or_404(Event, pk=pk))
    messages.success(request, "The text is hidden from everyone. A lead can look into it under Disagreements.")
    return redirect("disagreements")


# --- scoring -----------------------------------------------------------------------------------------------------------

def _scoring_page(request, slot, post=None, error=None, status=200):
    payload = Payload.objects.readable().filter(event_id=slot.case.event_id).first()
    if payload is None:
        queue.release(request.user, slot.pk, slot.revision)
        messages.error(request, "The shared text of that case has expired or was withdrawn.")
        return redirect("review")
    lead = slot.slot == "adjudication"
    votes = list(slot.case.reviews.filter(slot__in=queue.VOTES, active=True).order_by("id").prefetch_related("labels")) if lead else []
    return render(request, "evals/score.html", {
        "slot": slot, "body": payload.body, "form": forms.choices_for(post, payload.body["products"]), "error": error, "lead": lead,
        "key": (post or {}).get("key") or uuid.uuid4(), "left": int((slot.lease_expires_at - django_time.now()).total_seconds()),
        "compare": compare(votes, payload.body) if votes else None, "corrections": rubric.CORRECTION, "skips": rubric.SKIP, "languages": LANGUAGES,
        "action": f"/review/{slot.pk}/submit/", "rubric": rubric.RUBRIC, "chosen_reason": (post or {}).get("resolution", "")}, status=status)


def compare(votes, body) -> dict:
    """Independent votes side by side, without names, and with every difference marked in words as well as colour."""
    def row(title, values):
        return {"title": title, "values": values, "differs": len(set(values)) > 1}

    names = {k: dict(c) for k, c in (("relevance", rubric.RELEVANCE), ("hard", rubric.HARD), ("evidence", rubric.EVIDENCE))}
    reasons = dict(rubric.REASONS)
    rows = [row("Overall", [v.get_overall_display() for v in votes]), row("Intent", [v.get_intent_display() for v in votes]),
            row("Best valid rank", [str(v.best_rank or "None") for v in votes]), row("Severity", [v.get_severity_display() for v in votes]),
            row("Defects", [", ".join(reasons[r] for r in v.reasons) or "None" for v in votes])]
    labels = [{x.rank: x for x in v.labels.all()} for v in votes]
    for p in body["products"]:
        for field in names:
            rows.append(row(f"{p['rank']}. {p['name']}: {forms.TITLES[field].lower()}",
                            [names[field][getattr(x[p["rank"]], field)] if p["rank"] in x else "None" for x in labels]))
    return {"heads": [f"Rating {chr(65 + i)}" for i in range(len(votes))], "rows": rows, "notes": [v.note for v in votes]}


@allow("reviewer", "lead", content=True)
@require_GET
def review(request):
    slot = queue.current(request.user)
    if slot:
        audit(request.user, "text_viewed", f"case {slot.case_id}")
        return _scoring_page(request, slot)
    waiting = queue.claimable(request.user)
    return render(request, "evals/queue.html", {
        "waiting": waiting.count(), "urgent": waiting.filter(priority__gte=queue.URGENT).count(), "work": metrics.workload(),
        "reviewers": worker.reviewers(), "minutes": settings.EVAL["lease_minutes"]})


@allow("reviewer", "lead", content=True)
@require_POST
def claim(request):
    if queue.claim_next(request.user) is None:
        messages.info(request, "Nothing is waiting for you right now.")
    return redirect("review")


def _act(request, pk, action):
    """Runs one step of the caller's own claim. A refusal keeps what was typed when the claim is still theirs."""
    revision = forms.whole(request.POST.get("revision"), -1)
    try:
        return action(revision)
    except Conflict as exc:
        audit(request.user, "refused", f"slot {pk}", exc.code)
        slot = queue.current(request.user)
        if slot and slot.pk == pk and slot.revision == revision:
            return _scoring_page(request, slot, request.POST, str(exc), 422 if exc.code == "invalid" else 409)
        return render(request, "evals/conflict.html", {"error": str(exc)}, status=409)


@allow("reviewer", "lead", content=True)
@require_POST
def submit(request, pk):
    def action(revision):
        slot = queue.Assignment.objects.select_related("case__event").filter(pk=pk).first()
        payload = slot and Payload.objects.readable().filter(event_id=slot.case.event_id).first()
        if payload is None:
            raise Conflict("gone", "This case is no longer available. Nothing was saved.")
        vote = forms.read_vote(request.POST, [p["rank"] for p in payload.body["products"]])
        queue.submit(request.user, pk, revision, forms.key_of(request.POST), vote, request.POST.get("resolution", ""))
        messages.success(request, "Saved.")
        if request.POST.get("then") != "stop":
            queue.claim_next(request.user)
        return redirect("review")
    return _act(request, pk, action)


@allow("reviewer", "lead", content=True)
@require_POST
def release(request, pk):
    def action(revision):
        skip, language = request.POST.get("skip", ""), request.POST.get("language", "")
        if skip and skip not in rubric.values(rubric.SKIP):
            raise Conflict("invalid", "Choose a reason for skipping.")
        if skip == "language" and language not in dict(LANGUAGES):
            raise Conflict("invalid", "Choose the language this case needs.")
        queue.release(request.user, pk, revision, skip, language)
        messages.info(request, "Skipped." if skip else "Released.")
        return redirect("review")
    return _act(request, pk, action)


@allow("reviewer", "lead", content=True)
@require_POST
def renew(request, pk):
    try:
        until = queue.renew(request.user, pk, forms.whole(request.POST.get("revision"), -1))
    except Conflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse({"left": int((until - django_time.now()).total_seconds())})


@allow("reviewer", "lead", content=True)
@require_POST
def report(request, pk):
    """The person scoring a case saw personal details in it."""
    def action(revision):
        slot = queue.current(request.user)
        if not slot or slot.pk != pk or slot.revision != revision:
            raise Conflict("stale", "This claim is no longer yours.")
        queue.hide(request.user, slot.case.event)
        messages.success(request, "The text is hidden from everyone, and a lead will look into it.")
        return redirect("review")
    return _act(request, pk, action)


# --- disagreements, outcomes and privacy holds -----------------------------------------------------------------------------

@allow("lead", content=True)
@require_GET
def disagreements(request):
    voted = Exists(queue.Review.objects.filter(case=OuterRef("pk"), reviewer=request.user))
    return render(request, "evals/disagreements.html", {
        "cases": Case.objects.filter(state="dispute").annotate(mine=voted).order_by("created_at")[:100],
        "incidents": Incident.objects.filter(state="open").select_related("event").order_by("at")[:100],
        "recent": Case.objects.filter(state="resolved").order_by("-id").prefetch_related("resolutions__review")[:25]})


@allow("lead", content=True)
def case(request, pk):
    """A finished case: its outcome, every vote behind it, and a form to correct it."""
    found = get_object_or_404(Case.objects.select_related("event"), pk=pk)
    if found.state != "resolved":
        return render(request, "evals/conflict.html", {"error": "This case is still being scored, so its ratings are hidden."}, status=409)
    payload = Payload.objects.readable().filter(event_id=found.event_id).first()
    error = None
    if request.method == "POST":
        try:
            if not payload:
                raise Conflict("no_text", "The shared text has expired, so this outcome can no longer be changed.")
            vote = forms.read_vote(request.POST, [p["rank"] for p in payload.body["products"]])
            queue.correct(request.user, pk, forms.key_of(request.POST), vote, request.POST.get("resolution", ""))
            messages.success(request, "Corrected. The day of the original search is updated.")
            return redirect("case", pk)
        except Conflict as exc:
            error = str(exc)
    audit(request.user, "outcome_viewed", f"case {pk}")
    votes = list(found.reviews.order_by("id").prefetch_related("labels"))
    return render(request, "evals/case.html", {
        "case": found, "body": payload and payload.body, "outcomes": found.resolutions.order_by("-id").select_related("review", "decided_by"),
        "compare": compare(votes, payload.body) if payload else None, "votes": votes, "error": error, "corrections": rubric.CORRECTION,
        "form": forms.choices_for(request.POST or None, payload.body["products"]) if payload else None,
        "key": request.POST.get("key") or uuid.uuid4(), "action": f"/cases/{pk}/", "correcting": True, "rubric": found.rubric,
        "chosen_reason": request.POST.get("resolution", "")}, status=409 if error else 200)


@allow("lead", content=True)
def incident(request, pk):
    found = get_object_or_404(Incident.objects.select_related("event"), pk=pk, state="open")
    if request.method == "POST":
        if request.POST.get("decision") not in ("delete", "clear"):
            raise Http404
        queue.end_incident(request.user, found, request.POST["decision"] == "delete")
        messages.success(request, "Text deleted." if request.POST["decision"] == "delete" else "Hold removed.")
        return redirect("disagreements")
    body = None
    if request.GET.get("show") == "1":
        payload = Payload.objects.filter(event=found.event, expires_at__gt=django_time.now()).first()
        body = payload and payload.body
        audit(request.user, "held_text_viewed", found.event.request_id)
    return render(request, "evals/incident.html", {"incident": found, "body": body, "shown": request.GET.get("show") == "1"})


# --- regression cases ------------------------------------------------------------------------------------------------------

@allow("lead")
@require_GET
def regressions(request):
    return render(request, "evals/regressions.html", {"rows": Regression.objects.order_by("-id")[:200]})


@allow("lead", content=True)
def new_regression(request):
    """Always starts blank. The source case is only a link, and it is dropped when the shopper's text expires."""
    source = Case.objects.filter(pk=forms.whole(request.GET.get("case") or request.POST.get("case"), 0), state="resolved").first()
    error, post = None, request.POST
    if request.method == "POST":
        try:
            payload = source and Payload.objects.filter(event_id=source.event_id).first()
            key = forms.key_of(post)
            if existing := Regression.objects.filter(key=key).first():
                return redirect("regression", existing.pk)
            made = Regression.objects.create(key=key, fixture=forms.read_regression(post, key, payload and payload.body),
                                             source_case=source, created_by=request.user)
            audit(request.user, "regression_drafted", made.key)
            return redirect("regression", made.pk)
        except Conflict as exc:
            error = str(exc)
    return render(request, "evals/regression_new.html", {
        "source": source, "error": error, "key": post.get("key") or uuid.uuid4(), "v": {f: post.get(f, "") for f in forms.REGRESSION_FIELDS},
        "allow_empty": post.get("allow_empty")}, status=422 if error else 200)


@allow("lead")
def regression(request, pk):
    found = get_object_or_404(Regression, pk=pk)
    if request.method == "POST":
        if request.POST.get("synthetic") != "1":
            messages.error(request, "Confirm that every word of the example is made up.")
        elif found.state == "draft":
            Regression.objects.filter(pk=pk, state="draft").update(state="approved", approved_by=request.user, approved_at=django_time.now())
            audit(request.user, "regression_approved", found.key)
            messages.success(request, "Approved. It can now be exported.")
        return redirect("regression", pk)
    return render(request, "evals/regression.html", {"r": found, "text": json.dumps(found.fixture, indent=2, ensure_ascii=False)})


@allow("lead")
@require_GET
def export_regression(request, pk):
    found = get_object_or_404(Regression, pk=pk, state="approved")
    audit(request.user, "regression_exported", found.key)
    response = HttpResponse(json.dumps(found.fixture, indent=2, ensure_ascii=False) + "\n", content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="regression-{str(found.key)[:8]}.json"'
    return response


# --- system ----------------------------------------------------------------------------------------------------------------

@allow("operator")
def system(request):
    policy, _ = Policy.objects.get_or_create(id=1)
    if request.method == "POST":
        name = {"content": "content_enabled", "access": "review_access_enabled"}.get(request.POST.get("switch"))
        if name and request.POST.get("to") in ("on", "off"):
            worker.switch(request.user, name, request.POST["to"] == "on")
        return redirect("system")
    return render(request, "evals/system.html", {
        "policy": policy, "health": metrics.health(settings.ENVIRONMENT), "due": dict(worker.expire(dry_run=True)), "limits": settings.EVAL,
        "audit": Audit.objects.order_by("-id")[:50], "actions": Counter(Audit.objects.filter(
            at__gte=django_time.now() - timedelta(days=1)).values_list("action", flat=True)).most_common()})


def denied(request, exception=None):
    return render(request, "evals/denied.html", {"suspended": str(exception) == "suspended"}, status=403)


def missing(request, exception=None):
    return render(request, "evals/conflict.html", {"error": "There is nothing at this address, or it has been deleted."}, status=404)


def csrf_failed(request, reason=""):
    return render(request, "evals/conflict.html", {
        "error": "Your session changed, so nothing was saved. Sign in again in another tab, then go back and resend."}, status=403)
