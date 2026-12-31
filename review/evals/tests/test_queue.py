"""Claims, leases, votes and outcomes, with real threads and real PostgreSQL locks."""

import threading
import uuid
from datetime import timedelta

from django.db import connection
from django.db.models import F
from django.test import TransactionTestCase

from evals import metrics, queue, rubric, worker
from evals.models import Assignment, Case, Event, Incident, Label, Membership, Payload, Resolution, Review, Tombstone

from .base import CARAMEL, allow_content, now, person, row, store, vote


def together(*jobs):
    """Runs every job at once, each on its own connection. Returns results or exceptions in order."""
    out, gate = [None] * len(jobs), threading.Barrier(len(jobs))

    def run(i, job):
        try:
            gate.wait(10)
            out[i] = job()
        except Exception as exc:
            out[i] = exc
        finally:
            connection.close()
    threads = [threading.Thread(target=run, args=(i, j)) for i, j in enumerate(jobs)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    return out


class QueueTests(TransactionTestCase):
    def setUp(self):
        allow_content()
        self.ann, self.ben = person("ann", "reviewer"), person("ben", "reviewer")
        self.lee, self.kim = person("lee", "lead", "reviewer"), person("kim", "lead")

    def cases(self, n, second=False, **options):
        out = []
        for event in store(*(row(**options) for _ in range(n))):
            case, _ = queue.open_case(event, queue.NORMAL)
            if second:
                Case.objects.filter(pk=case.pk).update(wants_second=True)
                Assignment.objects.create(case=case, slot="second")
            out.append(case)
        return out

    def score(self, user, overall="pass", key=None, **changes):
        slot = queue.claim_next(user)
        return queue.submit(user, slot.pk, slot.revision, key or uuid.uuid4(), vote(slot.case.event, overall, **changes),
                            "adjudication" if slot.slot == "adjudication" else "")

    def refused(self, code, job, *args):
        with self.assertRaises(queue.Conflict) as caught:
            job(*args)
        self.assertEqual(caught.exception.code, code)

    def test_twelve_people_racing_for_eight_cases_get_one_each(self):
        self.cases(8)
        people = [person(f"p{i}", "reviewer") for i in range(12)]
        slots = [s for s in together(*(lambda u=u: queue.claim_next(u) for u in people)) if s]
        self.assertEqual((len(slots), len({s.pk for s in slots})), (8, 8))

    def test_one_person_in_two_tabs_holds_one_case(self):
        self.cases(3)
        for _ in range(5):
            slots = together(*[lambda: queue.claim_next(self.ann)] * 6)
            self.assertEqual({(s.pk, s.revision) for s in slots}, {(slots[0].pk, slots[0].revision)})
            self.assertEqual(Assignment.objects.filter(state="claimed").count(), 1)
            queue.release(self.ann, slots[0].pk, slots[0].revision)

    def test_a_double_click_makes_one_vote_and_returns_it_twice(self):
        case, = self.cases(1)
        slot, key = queue.claim_next(self.ann), uuid.uuid4()
        out = together(*[lambda: queue.submit(self.ann, slot.pk, slot.revision, key, vote())] * 5)
        self.assertEqual(len({r.pk for r in out}), 1)
        self.assertEqual((Review.objects.count(), Resolution.objects.count(), Label.objects.count()), (1, 1, 1))
        self.refused("changed", queue.submit, self.ann, slot.pk, slot.revision, key, vote(overall="unjudgeable"))
        case.refresh_from_db()
        self.assertEqual(case.state, "resolved")

    def test_an_expired_claim_is_free_at_once_and_its_late_submit_changes_nothing(self):
        self.cases(1)
        slot = queue.claim_next(self.ann)
        Assignment.objects.update(lease_expires_at=now() - timedelta(seconds=1))
        self.refused("expired", queue.submit, self.ann, slot.pk, slot.revision, uuid.uuid4(), vote())
        taken = queue.claim_next(self.ben)
        self.assertEqual(taken.pk, slot.pk)
        self.refused("stale", queue.submit, self.ann, slot.pk, slot.revision, uuid.uuid4(), vote())
        queue.submit(self.ben, taken.pk, taken.revision, uuid.uuid4(), vote())
        self.assertEqual(Review.objects.get().reviewer, self.ben)

    def test_a_lease_can_be_renewed_released_and_recovered(self):
        self.cases(1)
        slot = queue.claim_next(self.ann)
        Assignment.objects.update(lease_expires_at=F("lease_expires_at") - timedelta(minutes=8))
        self.assertGreater(queue.renew(self.ann, slot.pk, slot.revision), now() + timedelta(minutes=9))
        queue.release(self.ann, slot.pk, slot.revision)
        self.refused("stale", queue.renew, self.ann, slot.pk, slot.revision)
        queue.claim_next(self.ann)
        Assignment.objects.update(lease_expires_at=now() - timedelta(seconds=1))
        self.assertEqual(together(queue.recover, queue.recover).count(1), 1)
        self.assertEqual(Assignment.objects.get().state, "queued")

    def test_a_skipped_case_goes_to_someone_else_first(self):
        self.cases(1)
        slot = queue.claim_next(self.ann)
        queue.release(self.ann, slot.pk, slot.revision, "unclear")
        self.assertIsNone(queue.claim_next(self.ann))
        type(self.ann).objects.exclude(pk=self.ann.pk).update(is_active=False)
        self.assertEqual(queue.claim_next(self.ann).pk, slot.pk)  # nobody else is left

    def test_language_cases_wait_for_someone_who_reads_it(self):
        self.cases(1, prompt="मुझे चाय चाहिए")
        self.assertIsNone(queue.claim_next(self.ann))
        self.assertIsNotNone(queue.claim_next(person("hema", "reviewer", languages=["hi"])))

    def test_a_hinglish_case_can_be_passed_to_a_language_reviewer(self):
        self.cases(1, prompt="chai bina cheeni")
        slot = queue.claim_next(self.ann)
        queue.release(self.ann, slot.pk, slot.revision, "language", "hi")
        self.assertIsNone(queue.claim_next(self.ben))
        self.assertIsNotNone(queue.claim_next(person("hema", "reviewer", languages=["hi"])))

    def test_two_independent_votes_that_agree_settle_the_case(self):
        case, = self.cases(1, second=True)
        self.score(self.ann)
        case.refresh_from_db()
        self.assertEqual(case.state, "second")
        self.assertIsNone(queue.claim_next(self.ann))  # never both slots
        self.score(self.ben)
        self.assertEqual(Resolution.objects.get().source, "agreement")
        self.assertEqual(metrics.agreement(Event.objects.all())["rate"], 1)

    def test_both_blind_votes_sent_at_once_still_give_one_outcome(self):
        self.cases(1, second=True)
        a, b = queue.claim_next(self.ann), queue.claim_next(self.ben)
        out = together(lambda: queue.submit(self.ann, a.pk, a.revision, uuid.uuid4(), vote()),
                       lambda: queue.submit(self.ben, b.pk, b.revision, uuid.uuid4(), vote()))
        self.assertFalse([x for x in out if isinstance(x, Exception)], out)
        self.assertEqual(Resolution.objects.filter(active=True).count(), 1)

    def test_a_disagreement_needs_a_lead_who_rated_neither(self):
        case, = self.cases(1, second=True, products=CARAMEL)
        self.score(self.ann, "fail")
        self.score(self.lee, "pass")
        case.refresh_from_db()
        self.assertEqual((case.state, Resolution.objects.count()), ("dispute", 0))
        self.assertIsNone(queue.claim_next(self.lee))
        self.assertIsNone(queue.claim_next(self.ann))
        slot = queue.claim_next(self.kim)
        self.refused("invalid", queue.submit, self.kim, slot.pk, slot.revision, uuid.uuid4(), vote(2, "fail"))
        queue.submit(self.kim, slot.pk, slot.revision, uuid.uuid4(), vote(2, "fail"), "adjudication")
        done = Resolution.objects.get()
        self.assertEqual((done.source, done.review.overall, len(done.votes)), ("adjudication", "fail", 2))
        self.assertEqual(Review.objects.filter(active=True).count(), 3)
        self.assertEqual(metrics.agreement(Event.objects.all())["bottom"], 1)  # the lead's decision is not a third opinion
        self.assertEqual(metrics.agreement(Event.objects.all())["top"], 0)

    def test_same_overall_but_another_violation_is_still_a_disagreement(self):
        self.cases(1, second=True, products=CARAMEL)
        self.score(self.ann, "fail")
        other = vote(2, "fail")
        other["labels"][0] |= {"hard": "none", "clue": ""}
        other["labels"][1] |= {"hard": "violated", "clue": "pack"}
        self.score(self.ben, "fail", labels=other["labels"], best_rank=1)
        self.assertEqual(Case.objects.get().state, "dispute")

    def test_urgent_and_escalated_cases_go_to_a_lead_first(self):
        first, second = self.cases(2)
        self.score(self.ann, "fail", severity="urgent")
        self.assertEqual(queue.claim_next(self.lee).case_id, first.pk)  # ahead of the ordinary case
        self.assertEqual(Assignment.objects.get(case=first, slot="adjudication").priority, queue.URGENT)
        self.score(self.ben, "pass", escalate=True, reasons=["other"])
        second.refresh_from_db()
        self.assertEqual(second.state, "dispute")

    def test_a_correction_replaces_the_outcome_once_and_keeps_the_history(self):
        case, = self.cases(1)
        self.score(self.ann)
        key = uuid.uuid4()
        out = together(*[lambda: queue.correct(self.kim, case.pk, key, vote(1, "fail"), "misread")] * 4)
        self.assertEqual(len({r.pk for r in out}), 1)
        self.assertEqual(list(Resolution.objects.order_by("id").values_list("active", flat=True)), [False, True])
        self.assertEqual(Resolution.objects.get(active=True).supersedes.source, "single")
        self.assertEqual(Review.objects.count(), 2)

    def test_deleting_a_search_while_someone_scores_it(self):
        case, = self.cases(1)
        slot, event = queue.claim_next(self.ann), case.event
        self.assertTrue(queue.delete_request("test", "local", event.request_id))
        self.refused("gone", queue.submit, self.ann, slot.pk, slot.revision, uuid.uuid4(), vote())
        self.assertEqual(store(row(request_id=event.request_id)), [None])  # a replay, or a restored backup
        self.assertEqual((Event.objects.count(), Payload.objects.count(), Tombstone.objects.count()), (0, 0, 1))

    def test_a_delete_racing_a_submit_leaves_nothing_behind(self):
        for _ in range(5):
            case, = self.cases(1)
            slot, request_id = queue.claim_next(self.ann), case.event.request_id
            together(lambda: queue.submit(self.ann, slot.pk, slot.revision, uuid.uuid4(), vote()),
                     lambda: queue.delete_request("test", "local", request_id))
            if Event.objects.exists():  # PostgreSQL may refuse one side of a deadlock; asking again is safe
                queue.delete_request("test", "local", request_id)
            self.assertEqual((Event.objects.count(), Review.objects.count(), Assignment.objects.count()), (0, 0, 0))

    def test_a_privacy_report_takes_the_text_from_the_person_reading_it(self):
        case, = self.cases(1)
        slot = queue.claim_next(self.ann)
        incident = queue.hide(self.ann, case.event)
        self.refused("stale", queue.submit, self.ann, slot.pk, slot.revision, uuid.uuid4(), vote())
        self.assertIsNone(queue.claim_next(self.ben))
        queue.end_incident(self.kim, incident, delete=False)
        self.assertIsNotNone(queue.claim_next(self.ben))
        incident = queue.hide(self.ben, case.event)
        queue.end_incident(self.kim, incident, delete=True)
        self.assertEqual((Payload.objects.count(), Incident.objects.filter(state="open").count()), (0, 0))

    def test_votes_must_match_the_answer_and_make_sense(self):
        case, = self.cases(1, products=CARAMEL)
        slot = queue.claim_next(self.ann)
        for bad, code in ((vote(1), "ranks"), (vote(3), "ranks"), (vote(2, "pass", best_rank=5), "invalid"), (vote(2, "fail", overall="pass"), "invalid"),
                          (vote(2, "fail", reasons=[]), "invalid"), (vote(2, "fail", best_rank=1), "invalid"), (vote(2, "fail", overall="partial"), "invalid"),
                          (vote(2, list_quality=["justified_empty"]), "invalid")):
            self.refused(code, queue.submit, self.ann, slot.pk, slot.revision, uuid.uuid4(), bad)
        self.assertEqual(Review.objects.count(), 0)
        self.assertEqual(rubric.problems(vote(0, "pass")), [])

    def test_two_workers_never_store_or_open_anything_twice(self):
        day = now() - timedelta(days=2)
        from evals.models import Inbox
        Inbox.objects.bulk_create([row(prompt=f"Biscuits number {i}", at=day) for i in range(60)])
        together(*[lambda: [worker.ingest(10) for _ in range(8)]] * 3)
        self.assertEqual((Event.objects.count(), Inbox.objects.count()), (60, 0))
        out = together(worker.slow_pass, worker.slow_pass, worker.close_windows)
        self.assertFalse([x for x in out if isinstance(x, Exception)], out)
        self.assertEqual(Membership.objects.filter(lane="baseline").count(), 18)
        self.assertEqual(Case.objects.count(), Case.objects.values("event").distinct().count())

    def test_a_role_removed_during_a_claim_stops_the_vote(self):
        self.cases(1)
        slot = queue.claim_next(self.ann)
        self.ann.groups.clear()
        fresh = type(self.ann).objects.get(pk=self.ann.pk)
        self.refused("role", queue.submit, fresh, slot.pk, slot.revision, uuid.uuid4(), vote())
