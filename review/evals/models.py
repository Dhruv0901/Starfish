"""The evaluation tables. Django owns them; the catalogue's migrations and database user never touch them.

Three privacy levels: `Payload` (and free text on reviews) is restricted and short-lived, event rows are metadata, and
`Rollup` holds only counts. Deleting an Event removes everything about it, and its Tombstone stops it from coming back."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Now

from . import rubric

User = settings.AUTH_USER_MODEL


def codes(most=16, **options):
    return models.CharField(max_length=most, **options)


def optional(most=40):
    return models.CharField(max_length=most, null=True)


class Policy(models.Model):
    """One row. The API reads `content_enabled`, and both switches start in the safe position for their job."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    content_enabled = models.BooleanField(default=False, db_default=False)
    review_access_enabled = models.BooleanField(default=True, db_default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="one_policy")]


class Inbox(models.Model):
    """What the API wrote and the worker has not processed yet. The API's database user can only add rows."""
    environment = models.CharField(max_length=40)
    request_id = models.UUIDField()
    event = models.JSONField()
    payload = models.JSONField(null=True)
    received_at = models.DateTimeField(db_default=Now())
    attempts = models.PositiveSmallIntegerField(default=0, db_default=0)  # times the worker failed on it. The API never sets these two
    next_attempt_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "request_id"], name="inbox_once")]


class SenderReport(models.Model):
    environment = models.CharField(max_length=40)
    instance = models.CharField(max_length=32)
    seq = models.PositiveIntegerField()
    counts = models.JSONField()  # what changed since the previous report
    at = models.DateTimeField(db_default=Now(), db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["instance", "seq"], name="report_once")]


class Event(models.Model):
    environment = models.CharField(max_length=40)
    request_id = models.UUIDField()
    occurred_at = models.DateTimeField()
    received_at = models.DateTimeField()
    ingested_at = models.DateTimeField(db_default=Now())
    release, prompt_version = optional(), optional(80)
    schema_version, provider_mode = optional(8), optional(8)
    http_status = models.PositiveSmallIntegerField(null=True)
    status, error_code = optional(8), optional()
    retryable = models.BooleanField(null=True)
    http_write_ok = models.BooleanField(null=True)
    requested_n = models.PositiveSmallIntegerField(null=True)
    returned_n = models.PositiveSmallIntegerField(null=True)
    content = codes(20)  # evaluation.contract.CONTENT as it was at ingestion. Never updated
    product_source, retrieval_mode = optional(20), optional(8)
    retrieval_status, route_reason = optional(), optional()
    retrieval_degraded = models.BooleanField(null=True)
    would_serve = models.BooleanField(null=True)
    suggestions_removed = models.PositiveSmallIntegerField(null=True)
    cache_status, cache_kind, cache_model, cache_catalogue = optional(12), optional(12), optional(12), optional(12)
    server_total_ms = models.FloatField(null=True)  # null means the stage did not run
    elapsed_ms = models.FloatField(null=True)
    provider_call_ms = models.FloatField(null=True)
    retrieval_ms = models.FloatField(null=True)
    cache_lookup_ms = models.FloatField(null=True)
    cache_wait_ms = models.FloatField(null=True)
    cold_start = models.BooleanField(null=True)
    attempt_count = models.PositiveSmallIntegerField(null=True)
    model_id = optional(80)
    input_tokens = models.PositiveIntegerField(null=True)
    output_tokens = models.PositiveIntegerField(null=True)
    opted_in = models.BooleanField(null=True)
    capture_policy = optional(80)
    capture_probability = models.FloatField(null=True)
    language = models.CharField(max_length=8, default="")  # guessed from the script alone; empty when unknown
    baseline_key = models.FloatField()  # the stable draw that orders the random sample

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "request_id"], name="event_once")]
        indexes = [
            models.Index(fields=["environment", "-occurred_at", "-id"], name="event_recent"),
            models.Index(fields=["environment", "content", "occurred_at"], name="event_content"),
            models.Index(fields=["environment", "occurred_at", "baseline_key"], name="event_sample",
                         condition=Q(content="captured")),
            models.Index(fields=["environment", "-occurred_at"], name="event_problems",
                         condition=~Q(status="ok") | Q(http_write_ok=False)),
            models.Index(fields=["occurred_at"], name="event_age"),
        ]


class PayloadQuery(models.QuerySet):
    def readable(self):
        """Expiry hides text at once, whenever the purge runs."""
        return self.filter(expires_at__gt=Now(), hidden_at=None)


class Payload(models.Model):
    event = models.OneToOneField(Event, models.CASCADE, primary_key=True)
    body = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)
    hidden_at = models.DateTimeField(null=True)  # a privacy hold: only its incident page can show it
    objects = PayloadQuery.as_manager()


class Tombstone(models.Model):
    """A deleted event. No link to why or by whom: that is in the audit trail."""
    environment = models.CharField(max_length=40)
    request_id = models.UUIDField()
    at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "request_id"], name="deleted_once")]


class Window(models.Model):
    """One closed UTC day of one capture policy. The counts are fixed when it closes."""
    environment = models.CharField(max_length=40)
    day = models.DateField()
    policy = models.CharField(max_length=80)
    stratum = models.CharField(max_length=20, default="all")
    eligible = models.PositiveIntegerField()  # N
    selected = models.PositiveIntegerField()  # k
    probability = models.FloatField(null=True)  # k / N, null when N is 0
    budget = models.PositiveIntegerField()
    budget_note = codes(20, default="full")  # full, or why it was cut before the draw
    second_note = codes(20, default="selected")  # or unavailable: fewer than two reviewers
    late = models.PositiveIntegerField(default=0)  # eligible events that arrived after closing. Never sampled
    closed_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "day", "policy", "stratum"], name="window_once"),
                       models.CheckConstraint(condition=Q(selected__lte=models.F("eligible")), name="window_k_le_n")]


class Case(models.Model):
    event = models.ForeignKey(Event, models.CASCADE)
    rubric = codes(20, default=rubric.RUBRIC)
    state = codes(12, default="open")  # open, second, dispute, resolved, expired, private
    language = models.CharField(max_length=8, default="")  # a reviewer must list it to be given this case
    wants_second = models.BooleanField(default=False)  # chosen at random before any score exists
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "rubric"], name="case_once")]
        indexes = [models.Index(fields=["state", "created_at"], name="case_state")]


class Membership(models.Model):
    event = models.ForeignKey(Event, models.CASCADE)
    lane = codes(10)  # baseline or targeted
    window = models.ForeignKey(Window, models.PROTECT, null=True)
    case = models.ForeignKey(Case, models.SET_NULL, null=True)  # null: noted, but over the day's budget
    reasons = models.JSONField(default=list)
    severity = codes(8, default="routine")
    policy = codes(20, default="targeted-v1")
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "lane"], name="member_once"),
                       models.CheckConstraint(condition=~Q(lane="baseline") | Q(window__isnull=False), name="baseline_window")]
        indexes = [models.Index(fields=["lane", "created_at"], name="member_lane")]


class Assignment(models.Model):
    """One slot of a case. At most one owner at a time, and one live claim per reviewer."""
    case = models.ForeignKey(Case, models.CASCADE)
    slot = codes(12)  # primary, second or adjudication
    state = codes(8, default="queued")  # queued, claimed, done, closed
    priority = models.PositiveSmallIntegerField(default=50)
    owner = models.ForeignKey(User, models.SET_NULL, null=True)
    claimed_at = models.DateTimeField(null=True)
    lease_expires_at = models.DateTimeField(null=True)
    revision = models.PositiveIntegerField(default=0)
    queued_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case", "slot"], name="slot_once"),
            models.UniqueConstraint(fields=["owner"], condition=Q(state="claimed"), name="one_claim_each"),
            models.CheckConstraint(condition=~Q(state="claimed") | Q(owner__isnull=False, lease_expires_at__isnull=False),
                                   name="claim_has_owner")]
        indexes = [
            models.Index(fields=["-priority", "queued_at", "id"], name="queue_order", condition=Q(state__in=["queued", "claimed"])),
            models.Index(fields=["lease_expires_at"], name="queue_leases", condition=Q(state="claimed"))]


class Skip(models.Model):
    assignment = models.ForeignKey(Assignment, models.CASCADE)
    user = models.ForeignKey(User, models.CASCADE)
    reason = codes(12)
    at = models.DateTimeField(db_default=Now())


class Review(models.Model):
    """A submitted vote. Rows are only added: a correction adds the next revision and retires this one."""
    case = models.ForeignKey(Case, models.CASCADE, related_name="reviews")
    reviewer = models.ForeignKey(User, models.PROTECT)
    slot = codes(12)  # primary, second, adjudication or correction
    revision = models.PositiveSmallIntegerField(default=1)
    active = models.BooleanField(default=True)
    submission_key = models.UUIDField()
    digest = models.CharField(max_length=64)  # of the submitted choices, to tell a retry from a different answer
    intent = codes(choices=rubric.INTENT)
    interpretation = codes(choices=rubric.INTERPRETATION)
    list_quality = models.JSONField()
    overall = codes(choices=rubric.OVERALL)
    severity = codes(choices=rubric.SEVERITY)
    best_rank = models.PositiveSmallIntegerField(null=True)
    reasons = models.JSONField()
    cause = codes(choices=rubric.CAUSE, blank=True, default="")
    escalate = models.BooleanField(default=False)
    note = models.CharField(max_length=500, blank=True, default="")
    note_expires_at = models.DateTimeField(null=True)  # the same day as the shopper's own text
    seconds = models.PositiveIntegerField(null=True)  # from claim to submission
    submitted_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case", "reviewer"], condition=Q(active=True), name="one_active_vote"),
            models.UniqueConstraint(fields=["case", "reviewer", "revision"], name="vote_revision"),
            models.UniqueConstraint(fields=["reviewer", "submission_key"], name="submit_once")]
        indexes = [models.Index(fields=["submitted_at"], name="review_day")]


class Label(models.Model):
    review = models.ForeignKey(Review, models.CASCADE, related_name="labels")
    rank = models.PositiveSmallIntegerField()
    relevance = codes(choices=rubric.RELEVANCE)
    hard = codes(choices=rubric.HARD)
    clue = codes(choices=rubric.CLUE, blank=True, default="")
    evidence = codes(choices=rubric.EVIDENCE)

    class Meta:
        ordering = ["rank"]
        constraints = [models.UniqueConstraint(fields=["review", "rank"], name="rank_once"),
                       models.CheckConstraint(condition=Q(rank__gte=1, rank__lte=10), name="rank_range")]


class Resolution(models.Model):
    """The one authoritative outcome of a case. A correction retires it and points back to it."""
    case = models.ForeignKey(Case, models.CASCADE, related_name="resolutions")
    review = models.ForeignKey(Review, models.CASCADE)
    votes = models.JSONField(default=list)  # the IDs of the reviews it rests on
    source = codes(12)  # single, agreement, adjudication or correction
    reason = codes(12, blank=True, default="")
    supersedes = models.OneToOneField("self", models.CASCADE, null=True)
    active = models.BooleanField(default=True)
    decided_by = models.ForeignKey(User, models.PROTECT)
    at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [models.UniqueConstraint(fields=["case"], condition=Q(active=True), name="one_outcome")]


class Incident(models.Model):
    """A privacy concern. Opening one hides the text from every other page."""
    event = models.ForeignKey(Event, models.CASCADE)
    opened_by = models.ForeignKey(User, models.PROTECT, related_name="+")
    state = codes(10, default="open")  # open, cleared or deleted
    at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event"], condition=Q(state="open"), name="one_open_incident")]


class Audit(models.Model):
    """Who did what to which record. Codes and IDs only, never content."""
    at = models.DateTimeField(db_default=Now(), db_index=True)
    actor = models.CharField(max_length=150)  # a name, not a link: the record outlives the account
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=80, blank=True, default="")
    outcome = models.CharField(max_length=40, default="ok")


class WorkerState(models.Model):
    name = models.CharField(max_length=40, primary_key=True)
    beat_at = models.DateTimeField()
    detail = models.JSONField(default=dict)


class Rollup(models.Model):
    """What is left of a day after its events are deleted: counts that identify nobody."""
    environment = models.CharField(max_length=40)
    day = models.DateField()
    counts = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)
    finalized_at = models.DateTimeField(null=True)  # set before the day's first event is deleted. Never recomputed after that
    incomplete = models.BooleanField(default=False, db_default=False)  # from before finalized_at existed: some events may be missing

    class Meta:
        constraints = [models.UniqueConstraint(fields=["environment", "day"], name="rollup_once")]


class Regression(models.Model):
    """A new example written by a lead. It never holds a shopper's words, so it can be kept and exported."""
    key = models.UUIDField(default=uuid.uuid4, unique=True)
    fixture = models.JSONField()  # regressions.SCHEMA
    state = codes(10, default="draft")  # draft or approved
    source_case = models.ForeignKey(Case, models.SET_NULL, null=True)  # goes away with the case
    created_by = models.ForeignKey(User, models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(User, models.PROTECT, null=True, related_name="+")
    created_at = models.DateTimeField(db_default=Now())
    approved_at = models.DateTimeField(null=True)


class Profile(models.Model):
    user = models.OneToOneField(User, models.CASCADE, related_name="profile")
    languages = models.JSONField(default=list)  # codes such as "hi", from Case.language


class LoginFailure(models.Model):
    key = models.CharField(max_length=64, db_index=True)  # a keyed hash of the name typed, never the name itself
    at = models.DateTimeField(db_default=Now())
