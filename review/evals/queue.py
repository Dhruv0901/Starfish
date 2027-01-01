"""The shared review queue. Every rule about ownership, leases, blindness and single outcomes is enforced here.

A claim is one short transaction that ends before the page is shown. All times come from the database clock."""

import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import DateTimeField, Exists, F, Func, OuterRef, Q
from django.utils import timezone

from . import rubric
from .access import audit, roles
from .models import (Assignment, Case, Event, Inbox, Incident, Label, Membership, Payload, Regression, Resolution, Review, Skip,
                     Tombstone)
from .rules import POLICY

URGENT, DISPUTE, MANUAL, NORMAL, ROUTINE = 100, 80, 70, 50, 40
SKIP_MINUTES = 60
VOTES = ("primary", "second")


class Conflict(Exception):
    """Nothing was changed. The message is safe to show, and `code` is safe to log."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Clock(Func):
    """The time now, not when the transaction began: a submit may have waited for a lock while its lease ran out."""
    template, output_field = "clock_timestamp()", DateTimeField()


def lease():
    return Clock() + timedelta(minutes=settings.EVAL["lease_minutes"])


# --- opening work ----------------------------------------------------------------------------------------------------

def open_case(event: Event, priority: int) -> tuple[Case, bool]:
    """The event's one case under this rubric, made if needed. An existing case keeps its state, and may move up."""
    case, made = Case.objects.get_or_create(event=event, rubric=rubric.RUBRIC, defaults={"language": event.language})
    if made:
        Assignment.objects.create(case=case, slot="primary", priority=priority)
    else:
        case.assignment_set.filter(slot="primary", state="queued", priority__lt=priority).update(priority=priority)
    return case, made


def flag(user, event: Event) -> Case:
    """A person asks for a review. It uses the reserved part of the day's budget, so it is never refused."""
    with transaction.atomic():
        if not Payload.objects.readable().filter(event=event).exists():
            raise Conflict("no_text", "There is no shared text to review for this search.")
        case, _ = open_case(event, MANUAL)
        member, made = Membership.objects.select_for_update().get_or_create(
            event=event, lane="targeted", defaults={"reasons": ["manual"], "severity": "major", "policy": POLICY})
        if "manual" not in member.reasons:
            member.reasons = [*member.reasons, "manual"]
        member.case, member.severity = case, max(member.severity, "major", key=("routine", "major", "urgent").index)
        member.save()
        audit(user, "flagged", event.request_id)
    return case


# --- claims ----------------------------------------------------------------------------------------------------------

def _open_to(user):
    """The slots this person may take now or later. Blindness and independence are decided here."""
    mine = roles(user)
    slots = [*(VOTES if "reviewer" in mine else ()), *(("adjudication",) if "lead" in mine else ())]
    profile = getattr(user, "profile", None)
    return (Assignment.objects.filter(slot__in=slots, case__language__in=["", *(profile.languages if profile else [])])
            .exclude(Exists(Review.objects.filter(case=OuterRef("case"), reviewer=user)))
            .filter(Exists(Payload.objects.readable().filter(event=OuterRef("case__event")))))


def _waiting():
    return Q(state="queued") | Q(state="claimed", lease_expires_at__lte=Clock())


def claimable(user):
    return _open_to(user).filter(_waiting())


def _others_like(user) -> bool:
    """Whether another active reviewer could take a case that this one has just skipped."""
    return get_user_model().objects.filter(is_active=True, groups__name="reviewer").exclude(pk=user.pk).exists()


def current(user) -> Assignment | None:
    return (Assignment.objects.filter(owner=user, state="claimed", lease_expires_at__gt=Clock())
            .select_related("case__event").first())


def claim_next(user) -> Assignment | None:
    """The most urgent, then oldest, waiting slot. Two reviewers asking at once get two different ones."""
    with transaction.atomic():
        get_user_model().objects.select_for_update(no_key=True).get(pk=user.pk)  # one person's tabs take turns, and get the same case
        if held := current(user):
            return held
        Assignment.objects.filter(owner=user, state="claimed").update(  # their own claim that ran out
            state="queued", owner=None, lease_expires_at=None, revision=F("revision") + 1)
        skipped = Skip.objects.filter(assignment=OuterRef("pk"), user=user, at__gt=Clock() - timedelta(minutes=SKIP_MINUTES))
        waiting = claimable(user).annotate(skipped=Exists(skipped))
        if _others_like(user):
            waiting = waiting.filter(skipped=False)
        slot = (waiting.select_for_update(skip_locked=True, of=("self",))
                .order_by("skipped", "-priority", "queued_at", "id").first())
        if slot is None:
            return None
        Assignment.objects.filter(pk=slot.pk).update(state="claimed", owner=user, claimed_at=Clock(),
                                                     lease_expires_at=lease(), revision=F("revision") + 1)
        audit(user, "claimed", f"{slot.case_id}/{slot.slot}")
        return Assignment.objects.select_related("case__event").get(pk=slot.pk)


def _held(user, pk, revision) -> Assignment:
    """The caller's live claim, locked. Raises Conflict for anything else."""
    slot = Assignment.objects.select_for_update().filter(pk=pk).first()
    if slot is None:
        raise Conflict("gone", "This case has been deleted. Nothing was saved.")
    if slot.owner_id != user.pk or slot.state != "claimed" or slot.revision != revision:
        raise Conflict("stale", "This claim is no longer yours, or it was changed in another tab. Nothing was overwritten.")
    if not Assignment.objects.filter(pk=pk, lease_expires_at__gt=Clock()).exists():
        raise Conflict("expired", "Your time on this case ran out before this was sent. Claim it again to continue.")
    return slot


def renew(user, pk, revision):
    with transaction.atomic():
        _held(user, pk, revision)
        Assignment.objects.filter(pk=pk).update(lease_expires_at=lease())
    return Assignment.objects.get(pk=pk).lease_expires_at


def release(user, pk, revision, skip="", language=""):
    with transaction.atomic():
        slot = _held(user, pk, revision)
        if skip:
            Skip.objects.create(assignment=slot, user=user, reason=skip)
            if skip == "language" and language:
                Case.objects.filter(pk=slot.case_id).update(language=language)
        Assignment.objects.filter(pk=pk).update(state="queued", owner=None, lease_expires_at=None, revision=F("revision") + 1)
        audit(user, "skipped" if skip else "released", f"{slot.case_id}/{slot.slot}", skip or "ok")


def recover() -> int:
    """Puts abandoned claims back. A claim is also free to take the moment it runs out, whether or not this has run."""
    return Assignment.objects.filter(state="claimed", lease_expires_at__lte=Clock()).update(
        state="queued", owner=None, lease_expires_at=None, revision=F("revision") + 1)


# --- votes and outcomes ----------------------------------------------------------------------------------------------

def _digest(vote: dict, extra="") -> str:
    return hashlib.sha256(json.dumps([vote, extra], sort_keys=True, default=str).encode()).hexdigest()


def _repeat(user, key, digest) -> Review | None:
    """The review this key already made. The same key with other choices is refused, not merged."""
    earlier = Review.objects.filter(reviewer=user, submission_key=key).first()
    if earlier and earlier.digest != digest:
        raise Conflict("changed", "This form was already submitted with different choices. The first submission stands.")
    return earlier


def _store(user, case, slot, key, digest, vote, seconds) -> Review:
    payload = Payload.objects.readable().filter(event_id=case.event_id).first()
    if payload is None:
        raise Conflict("no_text", "The shared text has expired or was withdrawn, so this case is closed.")
    returned = {p["rank"] for p in payload.body["products"]}
    if {label["rank"] for label in vote["labels"]} != returned or len(vote["labels"]) != len(returned):
        raise Conflict("ranks", "The ratings do not match the products that were returned.")
    if errors := rubric.problems(vote):
        raise Conflict("invalid", " ".join(errors))
    mine = Review.objects.filter(case=case, reviewer=user)
    revision = mine.count() + 1
    mine.filter(active=True).update(active=False)
    fields = {k: v for k, v in vote.items() if k != "labels"}
    review = Review.objects.create(case=case, reviewer=user, slot=slot, revision=revision, submission_key=key, digest=digest,
                                   seconds=seconds, note_expires_at=payload.expires_at if vote["note"] else None, **fields)
    Label.objects.bulk_create(Label(review=review, **label) for label in vote["labels"])
    return review


def _resolve(case, review, source, votes, user, reason="") -> Resolution:
    old = case.resolutions.filter(active=True).first()
    if old:
        case.resolutions.filter(pk=old.pk).update(active=False)
    made = Resolution.objects.create(case=case, review=review, votes=[v.pk for v in votes], source=source, reason=reason,
                                     supersedes=old, decided_by=user)
    Case.objects.filter(pk=case.pk).update(state="resolved")
    case.assignment_set.exclude(state="done").update(state="closed", owner=None, lease_expires_at=None, revision=F("revision") + 1)
    return made


def _settle(case, user) -> None:
    votes = list(case.reviews.filter(active=True, slot__in=VOTES).order_by("submitted_at").prefetch_related("labels"))
    urgent = any(v.severity == "urgent" for v in votes)
    why = [*(["escalated"] if any(v.escalate or "privacy" in v.reasons for v in votes) else []), *(["urgent"] if urgent else [])]
    if not why and case.wants_second:
        if len(votes) < 2:
            Case.objects.filter(pk=case.pk).update(state="second")
            return
        why = rubric.disagree(*votes[:2])
    if not why:
        _resolve(case, votes[0], "agreement" if len(votes) > 1 else "single", votes, user)
        return
    Case.objects.filter(pk=case.pk).update(state="dispute")
    slot, _ = Assignment.objects.get_or_create(case=case, slot="adjudication",
                                               defaults={"priority": URGENT if urgent else DISPUTE})
    if urgent and slot.priority < URGENT:
        Assignment.objects.filter(pk=slot.pk).update(priority=URGENT)
    audit("system", "dispute", case.pk, "+".join(why))


def submit(user, pk, revision, key, vote: dict, reason="") -> Review:
    """Stores one vote and moves the case on. Sending the same form again returns the first result."""
    digest = _digest(vote, reason)
    with transaction.atomic():
        Assignment.objects.select_for_update().filter(pk=pk).first()  # a double click waits here for the first one
        if earlier := _repeat(user, key, digest):
            return earlier
        slot = _held(user, pk, revision)
        case = Case.objects.select_for_update().get(pk=slot.case_id)
        lead = slot.slot == "adjudication"
        if ("lead" if lead else "reviewer") not in roles(user):
            raise Conflict("role", "Your role changed. This case was not saved.")
        if case.reviews.filter(reviewer=user).exists():
            raise Conflict("not_independent", "You have already scored this case, so someone else must do this one.")
        if lead and reason not in rubric.values(rubric.CORRECTION):
            raise Conflict("invalid", "Choose why this is the final outcome.")
        review = _store(user, case, slot.slot, key, digest, vote, round((timezone.now() - slot.claimed_at).total_seconds()))
        Assignment.objects.filter(pk=pk).update(state="done", lease_expires_at=None, revision=F("revision") + 1)
        if lead:
            _resolve(case, review, "adjudication", case.reviews.filter(slot__in=VOTES, active=True), user, reason)
        else:
            _settle(case, user)
        audit(user, "submitted", f"{case.pk}/{slot.slot}", vote["overall"])
    return review


def correct(user, case_id, key, vote: dict, reason: str) -> Review:
    """A lead replaces a finished outcome. The old one, and every vote, stays in the history."""
    digest = _digest(vote, reason)
    with transaction.atomic():
        case = Case.objects.select_for_update().filter(pk=case_id).first()
        if case is None:
            raise Conflict("gone", "This case has been deleted. Nothing was saved.")
        if earlier := _repeat(user, key, digest):
            return earlier
        if case.state != "resolved":
            raise Conflict("open", "Only a finished case can be corrected.")
        if reason not in rubric.values(rubric.CORRECTION):
            raise Conflict("invalid", "Choose a reason for the correction.")
        review = _store(user, case, "correction", key, digest, vote, None)
        _resolve(case, review, "correction", [review], user, reason)
        audit(user, "corrected", case.pk, vote["overall"])
    return review


# --- privacy ---------------------------------------------------------------------------------------------------------

def _close_cases(event_ids, state) -> None:
    Assignment.objects.filter(case__event__in=event_ids).exclude(state="done").update(
        state="closed", owner=None, lease_expires_at=None, revision=F("revision") + 1)
    Case.objects.filter(event__in=event_ids).exclude(state="resolved").update(state=state)


def hide(user, event: Event) -> Incident:
    """Takes the text away from everyone at once, including whoever has it open, and leaves a lead to look into it."""
    with transaction.atomic():
        Payload.objects.filter(event=event, hidden_at=None).update(hidden_at=Clock())
        incident, made = Incident.objects.get_or_create(event=event, state="open", defaults={"opened_by": user})
        _close_cases([event.pk], "private")
        if made:
            audit(user, "hidden", event.request_id)
    return incident


def end_incident(user, incident: Incident, delete: bool) -> None:
    with transaction.atomic():
        event = incident.event
        if delete:
            Payload.objects.filter(event=event).delete()
            Review.objects.filter(case__event=event).update(note="", note_expires_at=None)
            Regression.objects.filter(source_case__event=event).update(source_case=None)
        else:
            Payload.objects.filter(event=event).update(hidden_at=None)
            for case in Case.objects.filter(event=event, state="private"):
                case.assignment_set.filter(state="closed").update(state="queued")
                adjudicating = case.assignment_set.filter(slot="adjudication", state="queued").exists()
                Case.objects.filter(pk=case.pk).update(state="dispute" if adjudicating else "open")
        Incident.objects.filter(pk=incident.pk).update(state="deleted" if delete else "cleared")
        audit(user, "text_deleted" if delete else "hold_cleared", event.request_id)


def delete_request(user, environment: str, request_id) -> bool:
    """Removes every trace of one search and refuses it for good if the API or a restored backup sends it again."""
    with transaction.atomic():
        Tombstone.objects.get_or_create(environment=environment, request_id=request_id)
        waiting = Inbox.objects.filter(environment=environment, request_id=request_id).delete()[0]
        gone = Event.objects.filter(environment=environment, request_id=request_id).delete()[0]
        audit(user, "request_deleted", request_id, "deleted" if gone or waiting else "not_found")
    return bool(gone or waiting)
