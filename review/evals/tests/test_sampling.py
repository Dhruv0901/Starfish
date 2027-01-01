"""Windows, budgets, lanes, expiry and every definition on the Overview."""

import io
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from django.conf import settings
from django.db import OperationalError, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils.timezone import override as in_zone

from evals import metrics, queue, rules, worker
from evals.models import (Assignment, Audit, Case, Event, Inbox, Label, Membership, Payload, Regression, Resolution, Review, Rollup,
                          Window)

from .base import CARAMEL, MISS, allow_content, decide, fixture, now, person, row, store, two_unlike_days, vote


def small(**changes):
    return override_settings(EVAL=settings.EVAL | changes)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        allow_content()
        cls.ann = person("ann", "reviewer")
        cls.day = (now() - timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)

    def events(self, n, at=None, **options):
        return store(*(row(prompt=f"Biscuits number {i}", at=(at or self.day) + timedelta(seconds=i), **options) for i in range(n)))

    def baseline(self):
        return metrics.baseline(Event.objects.all())


class SamplingTests(Base):
    def test_k_of_n_by_a_stable_draw_that_a_second_run_does_not_repeat(self):
        events = self.events(40)
        self.assertEqual(worker.close_windows(), 1 + self.empty_days())
        window = Window.objects.get(day=self.day.date())
        self.assertEqual((window.eligible, window.selected, window.probability), (40, 18, 18 / 40))
        expected = {e.pk for e in sorted(events, key=lambda e: (e.baseline_key, e.request_id))[:18]}
        self.assertEqual(set(Membership.objects.filter(lane="baseline").values_list("event_id", flat=True)), expected)
        self.assertEqual(worker.close_windows(), 0)
        self.assertEqual(Membership.objects.filter(lane="baseline").count(), 18)

    def empty_days(self):
        return (now().date() - self.day.date()).days - 1  # days since, which close with nothing in them

    def test_a_day_stays_open_until_midnight_utc_and_its_grace(self):
        day = date(2026, 12, 10)
        at = datetime(2026, 12, 10, 23, 59, 59, tzinfo=timezone.utc)
        with mock.patch.object(worker, "now_utc", return_value=at + timedelta(minutes=5)):
            store(row(at=at), row(at=at + timedelta(seconds=1)))  # the second one belongs to the next day
        midnight = at + timedelta(seconds=1)
        self.assertEqual(worker.close_windows(midnight + timedelta(minutes=29)), 0)
        self.assertEqual(worker.close_windows(midnight + timedelta(minutes=30)), 1)
        self.assertEqual(Window.objects.get().eligible, 1)
        self.assertEqual(Window.objects.get().day, day)

    def test_sydney_daylight_saving_moves_the_clock_and_not_the_sample(self):
        # Sydney goes from UTC+10 to UTC+11 at 16:00 UTC on 3 October 2026.
        before, after = datetime(2026, 10, 3, 15, 59, tzinfo=timezone.utc), datetime(2026, 10, 3, 16, 1, tzinfo=timezone.utc)
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Australia/Sydney")
        self.assertEqual([before.astimezone(zone).hour, after.astimezone(zone).hour], [1, 3])
        with mock.patch.object(worker, "now_utc", return_value=after), in_zone(zone):
            store(row(at=before), row(at=after))
            worker.close_windows(after + timedelta(days=1))
        self.assertEqual(Window.objects.get(day=date(2026, 10, 3)).eligible, 2)

    def test_an_empty_day_is_recorded_as_empty(self):
        self.events(3, shared=False)
        worker.close_windows()
        window = Window.objects.get(day=self.day.date())
        self.assertEqual((window.eligible, window.selected, window.probability), (0, 0, None))
        self.assertIsNone(self.baseline()["pass"]["rate"])

    def test_late_arrivals_are_counted_and_never_sampled(self):
        self.events(2)
        worker.close_windows()
        self.events(3)
        worker.close_windows()
        window = Window.objects.get(day=self.day.date())
        self.assertEqual((window.eligible, window.selected, window.late), (2, 2, 3))

    def test_only_shared_delivered_answers_are_eligible_repeats_and_reuse_included(self):
        self.events(2, cache_status="hit", cache_kind="model")
        self.events(1, shared=False)
        store(row(at=self.day, status="error", http_status=502, content="not_eligible"), row(at=self.day, http_write_ok=False, content="not_eligible"))
        worker.close_windows()
        self.assertEqual(Window.objects.get(day=self.day.date()).eligible, 2)

    def test_a_changed_capture_policy_is_its_own_cohort_with_a_fair_share(self):
        self.events(30, capture_policy="capture-v1@1")
        self.events(10, capture_policy="capture-v1@0.5", capture_probability=0.5)
        worker.close_windows()
        self.assertEqual(dict(Window.objects.filter(day=self.day.date()).values_list("policy", "selected")), {"capture-v1@1": 13, "capture-v1@0.5": 5})
        self.assertEqual(worker._share([("a", 1), ("b", 1), ("c", 1)], 2), [("a", (1, 1)), ("b", (1, 1)), ("c", (1, 0))])

    def test_a_backlog_cuts_the_budget_before_the_draw_and_says_so(self):
        for event in self.events(55, at=now() - timedelta(minutes=5)):
            queue.open_case(event, queue.NORMAL)
        self.events(20)
        worker.close_windows()
        window = Window.objects.get(day=self.day.date())
        self.assertEqual((window.budget, window.selected, window.budget_note), (5, 5, "backlog"))  # room for 60, 55 waiting

    def test_an_earlier_targeted_result_changes_no_selection_and_is_reused(self):
        events = self.events(30)
        chosen = sorted(events, key=lambda e: e.baseline_key)
        for event in (chosen[0], chosen[-1]):
            queue.flag(self.ann, event)
            decide(self.ann, event.case_set.get(), "fail")
        worker.close_windows()
        picked = set(Membership.objects.filter(lane="baseline").values_list("event_id", flat=True))
        self.assertEqual(picked, {e.pk for e in chosen[:18]})
        self.assertEqual(Case.objects.filter(event=chosen[0]).count(), 1)
        self.assertEqual(self.baseline()["tally"]["fail"], 1)  # the other targeted fail stays out

    def test_second_ratings_need_two_people_and_are_drawn_before_scoring(self):
        self.events(20)
        worker.close_windows()
        self.assertEqual((Window.objects.get(day=self.day.date()).second_note, Assignment.objects.filter(slot="second").count()), ("unavailable", 0))
        Event.objects.all().delete()
        Window.objects.all().delete()
        person("ben", "reviewer")
        self.events(20)
        worker.close_windows()
        self.assertEqual(Assignment.objects.filter(slot="second").count(), 2)
        self.assertEqual(Case.objects.filter(wants_second=True, membership__lane="baseline").count(), 2)

    def test_text_that_vanished_before_the_draw_is_drawn_anyway(self):
        gone, _ = self.events(2)
        Payload.objects.filter(event=gone).delete()
        worker.close_windows()
        self.assertEqual((self.baseline()["selected"], self.baseline()["expired"]), (2, 1))


class TargetedTests(Base):
    def reasons(self, prompt, products, **fields):
        event, = store(row(prompt=prompt, products=products, **fields))
        member = Membership.objects.filter(event=event, lane="targeted").first()
        return set(member.reasons) if member else set()

    def test_rules(self):
        self.assertEqual(self.reasons("Tim Tam Double Coat 200 g, no caramel", CARAMEL), {"exclusion", "pack"})
        self.assertEqual(self.reasons("Full cream milk 1 L", [("Full Cream Milk", "Fresh milk, 2 L.")]), {"pack"})
        self.assertEqual(self.reasons("Full cream milk 1 L", [("Full Cream Milk", "Fresh milk, 1 L.")]), set())
        self.assertEqual(self.reasons("odd thing", []), {"zero_result"})
        self.assertEqual(self.reasons("bars", [("Muesli Bars 6 pack", "Oats."), ("Muesli Bars 12 pack", "Oats.")]), {"duplicates"})
        self.assertEqual(self.reasons("bars", [("Muesli Bars", "Oats.")], top_n=6), {"shortfall"})
        self.assertEqual(self.reasons("bars", [("Muesli Bars", "Oats.")], retrieval_mode="serve", retrieval_degraded=True), {"degraded"})
        self.assertEqual([rules.language_of(t) for t in ("चाय", "chai", "绿茶", "crème")], ["hi", "", "zh", ""])

    def test_the_worst_go_first_and_one_rule_cannot_fill_the_day(self):
        for i in range(8):
            store(row(prompt=f"bars {i}", products=[("Muesli Bars", "Oats.")], top_n=6))
        store(*(row(prompt=f"biscuits {i}, no caramel", products=CARAMEL) for i in range(2)))
        self.assertEqual(worker.assign_targeted(), 5)  # two major, then three of the noisy rule
        opened = Membership.objects.filter(case__isnull=False)
        self.assertEqual(sorted(r for m in opened for r in m.reasons), ["exclusion"] * 2 + ["shortfall"] * 3)
        self.assertEqual(metrics.workload()["overflow"], 5)
        self.assertEqual(worker.assign_targeted(), 0)

    def test_a_person_can_always_flag_and_failures_have_no_case(self):
        plain, failed = store(row(), row(status="error", http_status=502, content="not_eligible", shared=False))
        with small(targeted=0):
            queue.flag(self.ann, plain)
            queue.flag(self.ann, plain)
        self.assertEqual(Membership.objects.get().reasons, ["manual"])
        with self.assertRaises(queue.Conflict):
            queue.flag(self.ann, failed)


class MetricTests(Base):
    def resolved(self, overalls):
        with small(baseline=20):
            self.events(20, products=CARAMEL)
            worker.close_windows()
        cases = list(Case.objects.order_by("id"))
        for case, overall in zip(cases, overalls):
            decide(self.ann, case, overall, **({"best_rank": 1} if overall == "partial" else {"best_rank": None} if overall == "unjudgeable" else {}))
        return cases

    def test_the_required_arithmetic(self):
        cases = self.resolved(["pass"] * 12 + ["partial"] * 3 + ["fail"] + ["unjudgeable"] * 2)

        def check(top=12):
            out = self.baseline()
            self.assertEqual((out["completion"]["top"], out["completion"]["bottom"], out["completion"]["rate"]), (18, 20, 0.9))
            self.assertEqual((out["pass"]["top"], out["pass"]["bottom"], out["pass"]["rate"]), (top, 16, top / 16))
            self.assertEqual((out["pending"], out["tally"]["unjudgeable"], out["provisional"]), (2, 2, True))
            return out
        self.assertEqual(check()["pass"]["rate"], 0.75)
        for event in self.events(10, products=CARAMEL):  # late, so never in the random sample
            queue.flag(self.ann, event)
            decide(self.ann, event.case_set.get(), "fail")
        check()
        ben, lee = person("ben", "reviewer"), person("lee", "lead")
        slot = Assignment.objects.create(case=cases[0], slot="second", state="done")
        extra = Review.objects.create(case=cases[0], reviewer=ben, slot=slot.slot, submission_key=uuid.uuid4(), digest="x",
                                      **{k: v for k, v in vote(2).items() if k != "labels"})
        Label.objects.create(review=extra, rank=1, relevance="2", hard="met", evidence="na")
        check()
        first = cases[0].event
        store(row(request_id=first.request_id, at=first.occurred_at))
        self.assertEqual(Event.objects.count(), 30)
        check()
        worker.refresh_rollups()
        queue.correct(lee, cases[0].pk, uuid.uuid4(), vote(2, "fail"), "misread")
        check(top=11)
        worker.refresh_rollups()
        worker.refresh_rollups()
        counts = Rollup.objects.get(day=self.day.date()).counts  # the day of the search, not of the correction
        self.assertEqual((counts["pass"], counts["fail"]), (11, 2))

    def test_ranking_measures(self):
        exact = {"top_n": 6}
        good, bad = ("Double Coat", "200 g."), ("Caramel", "175 g.")
        events = store(*(row(prompt=f"p{i}", products=p, at=self.day, **exact) for i, p in enumerate([[good], [bad, good], [bad], [], [], [good]])))
        worker.close_windows()

        def label(rank, relevance, hard, clue=""):
            return {"rank": rank, "relevance": relevance, "hard": hard, "clue": clue, "evidence": "na"}
        votes = [vote(1), vote(2, "fail"),
                 vote(1, "fail", best_rank=None, labels=[label(1, "0", "none")]),
                 vote(0, "fail", list_quality=["unjustified_empty"], best_rank=None), vote(0, "pass"),
                 vote(1, "partial", labels=[label(1, "2", "unknown")])]
        for event, v in zip(events, votes):
            overall = v.pop("overall")
            decide(self.ann, event.case_set.get(), overall, **v)
        out = self.baseline()
        self.assertEqual((out["hit6"]["top"], out["hit6"]["bottom"]), (2, 4))  # the justified empty and the unknown one are left out
        self.assertEqual(out["mrr6"], (1 + 0.5 + 0 + 0) / 4)
        self.assertEqual((out["top1"]["top"], out["top1"]["bottom"], out["empty"]), (1, 3, 2))
        self.assertEqual((out["hard"]["top"], out["hard"]["bottom"], out["hard_unknown"]), (1, 2, 1))

    def test_days_sampled_unlike_each_other_get_no_combined_rate(self):
        self.events(4)
        self.events(40, at=self.day - timedelta(days=1))
        worker.close_windows()
        out = self.baseline()
        self.assertFalse(out["pooled"])
        self.assertEqual([d["selected"] for d in out["days"]], [18, 4])

    WITHHELD = ("pass", "hard", "top1", "hit6")

    def rates(self, part):
        return [part[k]["rate"] for k in self.WITHHELD] + [part["mrr6"]]

    def test_every_measure_follows_the_sampling_rule(self):
        two_unlike_days(self.ann, self.day)
        out = self.baseline()
        self.assertEqual([self.rates(d) for d in out["days"]], [[1, 0, 1, 1, 1], [0, None, 0, 0, 0]])
        self.assertEqual([(d["window"].eligible, d["window"].selected, d["hit6"]["bottom"]) for d in out["days"]], [(18, 18, 18), (1800, 18, 18)])
        self.assertTrue(all(d["interval"] for d in out["days"]))
        self.assertEqual((out["pooled"], out["interval"], *self.rates(out)), (False, None, None, None, None, None, None))
        self.assertEqual([out[k]["bottom"] for k in self.WITHHELD], [None] * 4)
        self.assertEqual((out["completion"]["top"], out["completion"]["bottom"]), (36, 36))
        one = metrics.baseline(Event.objects.filter(occurred_at__lt=self.day))  # the first day alone
        self.assertEqual((one["pooled"], one["pass"]["rate"], len(one["days"])), (True, 1, 1))

    def test_equal_shares_are_combined_and_nearly_equal_ones_are_not(self):
        with small(baseline=2):
            self.events(6)
            self.events(6, at=self.day - timedelta(days=1))
            worker.close_windows()
        for case in Case.objects.all():
            decide(self.ann, case, "pass")
        out = self.baseline()
        self.assertEqual((out["pooled"], out["pass"]["top"], out["pass"]["rate"], out["single"]), (True, 4, 1, False))
        first, second = Window.objects.filter(eligible=6)
        Window.objects.filter(pk=first.pk).update(eligible=3_000_000, selected=1_000_000)
        self.assertTrue(self.baseline()["pooled"])  # one third, whatever the size
        Window.objects.filter(pk=first.pk).update(eligible=3_000_001)
        self.assertFalse(self.baseline()["pooled"])

    def test_two_capture_policies_on_one_day_are_two_rows_and_no_total(self):
        self.events(4)
        self.events(4, capture_policy="capture-v1@0.5", capture_probability=0.5)
        worker.close_windows()
        for case in Case.objects.all():
            decide(self.ann, case, "pass" if case.event.capture_probability == 1 else "fail")
        out = self.baseline()
        self.assertEqual([(d["policy"], d["pass"]["rate"]) for d in out["days"]], [("capture-v1@0.5", 0), ("capture-v1@1", 1)])
        self.assertEqual((out["pooled"], out["pass"]["rate"]), (False, None))  # although both were sampled whole

    def test_a_day_with_nothing_selected_is_missing_and_not_zero(self):
        self.events(2)
        worker.close_windows()
        with small(baseline=0):
            self.events(5, at=self.day - timedelta(days=1))
            worker.close_windows()
        out = self.baseline()
        self.assertEqual([(d["window"].eligible, d["selected"], d["pass"]["rate"], d["interval"]) for d in out["days"]], [(5, 0, None, None), (2, 2, None, None)])
        self.assertFalse(out["pooled"])
        alone = metrics.baseline(Event.objects.filter(occurred_at__lt=self.day))
        self.assertEqual((alone["pooled"], alone["selected"], alone["completion"]["rate"], alone["mrr6"]), (True, 0, None, None))

    def test_a_filter_keeps_the_windows_own_share(self):
        self.events(18, release="r1")
        self.events(18, at=self.day - timedelta(days=1), release="r1")
        self.events(18, at=self.day - timedelta(days=1, hours=1), release="r2")
        worker.close_windows()
        out = metrics.baseline(Event.objects.filter(release="r1"))  # 18 eligible in both days, yet drawn from 18 and from 36
        self.assertFalse(out["pooled"])
        self.assertEqual([(d["window"].eligible, d["window"].selected) for d in out["days"]], [(36, 18), (18, 18)])
        self.assertLess(out["days"][0]["selected"], 18)
        self.assertEqual(len(metrics.baseline(Event.objects.filter(release="r2"))["days"]), 1)

    def test_lanes_and_corrections_never_count_twice(self):
        events = self.events(3, products=CARAMEL, top_n=6)
        queue.flag(self.ann, events[0])  # in both lanes
        worker.close_windows()
        for event in events:
            decide(self.ann, event.case_set.get(), "pass")
        late, = self.events(1, products=CARAMEL, top_n=6)
        queue.flag(self.ann, late)  # targeted only
        decide(self.ann, late.case_set.get(), "fail", **MISS)
        out = self.baseline()
        self.assertEqual((out["selected"], out["pass"]["top"], out["pass"]["bottom"], out["hit6"]["bottom"]), (3, 3, 3, 3))
        queue.correct(person("lee", "lead"), events[0].case_set.get().pk, uuid.uuid4(), vote(2, "fail", **MISS), "misread")
        out = self.baseline()
        self.assertEqual((out["pass"]["top"], out["pass"]["bottom"], out["hit6"]["top"], out["mrr6"]), (2, 3, 2, 2 / 3))

    def test_empty_and_unknown_values_read_as_no_data(self):
        out = metrics.operations(Event.objects.none())
        self.assertEqual((out["requests"], out["server_total_ms_p50"], out["coverage"]["rate"]), (0, None, None))
        store(row(provider_call_ms=None, attempt_count=0), row(provider_call_ms=100), row(provider_call_ms=300))
        self.assertEqual(metrics.operations(Event.objects.all())["provider_call_ms_p50"], 200)
        self.assertIsNone(metrics.wilson(0, 0))
        low, high = metrics.wilson(12, 16)
        self.assertAlmostEqual(low, 0.505, 2)
        self.assertAlmostEqual(high, 0.898, 2)

    def test_missing_collection_is_a_warning_and_not_zero_traffic(self):
        self.assertIn("No collector has reported", " ".join(metrics.health("local")["warnings"]))


class ExpiryTests(Base):
    def test_text_goes_on_time_with_everything_made_from_it(self):
        event, = store(row(at=now() - timedelta(days=13)))
        case = queue.flag(self.ann, event)
        decide(self.ann, case, "pass", note="Fine")
        Regression.objects.create(fixture={}, source_case=case, created_by=self.ann)
        waiting, = store(row(at=now() - timedelta(days=13), prompt="other"))
        queue.flag(self.ann, waiting)
        self.assertEqual(sum(worker.expire(dry_run=True)[k] for k in ("texts", "notes")), 0)
        Payload.objects.update(expires_at=now() - timedelta(seconds=1))
        Review.objects.update(note_expires_at=now() - timedelta(seconds=1))
        self.assertIsNone(queue.claim_next(self.ann))  # refused before anything is purged
        self.assertEqual({k: worker.expire(dry_run=True)[k] for k in ("texts", "notes")}, {"texts": 2, "notes": 1})
        self.assertEqual(Payload.objects.count(), 2)
        worker.expire()
        self.assertEqual((Payload.objects.count(), Review.objects.get().note, Regression.objects.get().source_case), (0, "", None))
        self.assertEqual((Case.objects.get(event=waiting).state, Resolution.objects.count(), Event.objects.count()), ("expired", 1, 2))
        self.assertEqual(worker.expire()["texts"], 0)

    def test_a_late_retry_cannot_bring_expired_text_back(self):
        event, ancient = store(row(at=now() - timedelta(days=15)), row(at=now() - timedelta(days=91)))
        self.assertEqual((event.content, Payload.objects.count(), ancient), ("expired", 0, None))

    def test_events_leave_only_totals(self):
        self.events(3)
        worker.close_windows()
        with small(event_days=14):
            Event.objects.update(occurred_at=now() - timedelta(days=15))
            day = Event.objects.first().occurred_at.date()
            worker.expire()
            self.assertEqual((Event.objects.count(), Case.objects.count(), Rollup.objects.get(day=day).counts["requests"]), (0, 0, 3))
            worker.expire()
            worker.roll_up("local", day - timedelta(days=1))
        self.assertEqual(Rollup.objects.get(day=day).counts["requests"], 3)

    def clock(self, days, hour, minute=0):
        """The worker's clock, `days` after the day of the three searches."""
        at = worker.day_start(self.day.date()) + timedelta(days=days, hours=hour, minutes=minute)
        return mock.patch.object(worker, "now_utc", return_value=at)

    def three(self, environment="local", hours=(1, 6, 13)):
        start = worker.day_start(self.day.date())
        return store(*(row(at=start + timedelta(hours=h), environment=environment, server_total_ms=10 * h) for h in hours))

    def totals(self, environment="local"):
        return Rollup.objects.get(environment=environment, day=self.day.date()).counts

    def test_a_days_totals_stay_whole_while_its_events_leave_one_by_one(self):
        day = self.day.date()
        first, *_ = self.three()
        self.three("other", hours=(3, 20))
        worker.close_windows()
        for case in Case.objects.all():
            decide(self.ann, case, "pass")
        for environment in ("local", "other"):
            worker.roll_up(environment, day)  # an early summary, out of date after the correction below
        queue.correct(person("lee", "lead"), first.case_set.get().pk, uuid.uuid4(), vote(1, "fail"), "misread")
        whole = {e: metrics.day_totals(e, day) for e in ("local", "other")}
        self.assertEqual([whole["local"][k] for k in ("requests", "pass", "fail", "attempts", "eligible", "selected", "p95_ms")], [3, 2, 1, 3, 3, 3, 123])
        self.assertEqual(self.totals()["pass"], 3)

        def stored():
            return list(Rollup.objects.order_by("id").values()), Event.objects.count(), Audit.objects.count(), Window.objects.count()
        with small(event_days=30):
            for days, hour, left, other in ((30, 2, 2, 2), (30, 7, 1, 1), (30, 14, 0, 1), (31, 2, 0, 0)):
                with self.clock(days, hour):
                    before = stored()
                    worker.expire(dry_run=True)
                    self.assertEqual(stored(), before)
                    for _ in range(2):  # and once more, as after a restart
                        worker.expire()
                        worker.refresh_rollups()
                        worker.roll_up("local", day)
                self.assertEqual([Event.objects.filter(environment=e).count() for e in ("local", "other")], [left, other], (days, hour))
                self.assertEqual({e: self.totals(e) for e in whole}, whole)
        client = Client()
        client.force_login(person("ana", "analyst"))
        older = client.get("/overview/")
        self.assertEqual([(r.environment, r.counts["requests"]) for r in older.context["older"]], [("local", 3)])
        self.assertContains(older, "<td>3</td><td>3</td><td>2</td><td>0</td><td>1</td>")
        self.assertNotContains(older, "may be partial")

    def test_a_day_that_cannot_be_counted_is_not_deleted(self):
        self.three()
        with small(event_days=30), self.clock(30, 2):
            with mock.patch.object(metrics, "day_totals", side_effect=OperationalError), self.assertRaises(OperationalError):
                worker.expire()
            self.assertEqual((Event.objects.count(), Rollup.objects.exclude(finalized_at=None).count()), (3, 0))
            with mock.patch.object(Event.objects, "filter", side_effect=self.stop_at_delete()), self.assertRaises(OperationalError):
                worker.expire()  # counted, and stopped before the first deletion
            self.assertEqual((Event.objects.count(), self.totals()["requests"]), (3, 3))
            worker.expire()
        self.assertEqual((Event.objects.count(), self.totals()["requests"]), (2, 3))

    def stop_at_delete(self):
        real = Event.objects.filter

        def found(*args, **kwargs):
            if "pk__in" in kwargs:
                raise OperationalError
            return real(*args, **kwargs)
        return found

    def test_turning_content_off_discards_what_waits_and_what_arrives(self):
        Inbox.objects.bulk_create([row(prompt="waiting text")])
        worker.switch("test", "content_enabled", False)
        self.assertIsNone(Inbox.objects.get().payload)
        event, = store(row(prompt="arriving text"))
        self.assertEqual((event.content, Payload.objects.count()), ("policy_off", 0))

    def test_bad_rows_are_counted_and_good_ones_pass(self):
        good, bad, wrong_id, future = row(), row(), row(), row(at=now() + timedelta(hours=1))
        bad.event = {"nonsense": "private words"}
        wrong_id.event["request_id"] = str(uuid.uuid4())
        odd = row()
        odd.payload["products"][0]["rank"] = 7
        self.assertEqual([bool(e) for e in store(good, bad, wrong_id, future, odd)], [True, False, False, False, True])
        self.assertEqual(Payload.objects.count(), 1)
        self.assertNotIn("private words", str(list(Audit.objects.values())))

    def test_the_consumer_reads_the_producers_fixtures(self):
        f = fixture("events.json")
        at = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
        rows = [Inbox(environment="test", request_id=x["event"]["request_id"], event=x["event"], payload=x["payload"]) for x in f.values()]
        with mock.patch.object(worker, "now_utc", return_value=at):
            shared, failed = store(*rows)
        self.assertEqual((shared.model_id, shared.server_total_ms, shared.payload.body["prompt"]), ("fake-model", 31, "Black spread with less salt"))
        self.assertEqual((failed.error_code, hasattr(failed, "payload")), ("UPSTREAM_ERROR", False))


class IngestFailureTests(TransactionTestCase):
    """Real transactions: what is committed after each fault, and that nothing valid is ever thrown away."""

    def setUp(self):
        allow_content()

    def arrive(self, *rows):
        Inbox.objects.bulk_create(rows)
        return rows

    def attempt(self):
        """One pass as the worker's loop makes it. A database fault ends the pass and the loop waits."""
        try:
            return worker.ingest()
        except OperationalError:
            return {}

    def later(self, minutes=16):
        return mock.patch.object(worker, "now_utc", return_value=now() + timedelta(minutes=minutes))

    def kept(self):
        return (Inbox.objects.count(), Event.objects.count(), Payload.objects.count(), Membership.objects.count(),
                Audit.objects.filter(action="event_rejected").count())

    def test_a_timeout_everywhere_keeps_both_rows_and_recovery_stores_each_once(self):
        for fault in (TimeoutError("private words"), OperationalError("canceling statement due to statement timeout")):
            with self.subTest(type(fault).__name__):
                Event.objects.all().delete()
                rows = self.arrive(*(row(prompt=f"biscuits {i}, no caramel", products=CARAMEL) for i in range(2)))
                with mock.patch.object(worker, "suspicions", side_effect=fault):
                    for _ in range(3):
                        self.assertFalse(self.attempt().get("rejected"))
                self.assertEqual(self.kept(), (2, 0, 0, 0, 0))
                with self.later():
                    self.assertEqual(worker.ingest()["stored"], 2)
                self.arrive(*(row(request_id=r.request_id) for r in rows))
                worker.fast_pass()
                self.assertEqual(self.kept(), (0, 2, 2, 2, 0))
                self.assertNotIn("private words", str(list(Audit.objects.values())))

    def test_a_fault_before_the_inbox_row_is_cleared_rolls_everything_back(self):
        self.arrive(row(products=CARAMEL, prompt="biscuits, no caramel"))
        with mock.patch.object(worker.Membership.objects, "bulk_create", side_effect=RuntimeError):  # the event and its text exist by now
            self.attempt()
        self.assertEqual(self.kept(), (1, 0, 0, 0, 0))
        with self.later():
            worker.ingest()
        self.assertEqual(self.kept(), (0, 1, 1, 1, 0))

    def test_only_the_malformed_row_is_rejected(self):
        bad = row()
        bad.event = {"nonsense": "private words"}
        self.arrive(row(), bad, row())
        self.assertEqual((worker.ingest()["rejected"], *self.kept()), (1, 0, 2, 2, 0, 1))
        self.assertEqual(Audit.objects.get(action="event_rejected").outcome, "invalid_event")
        self.assertNotIn("private words", str(list(Audit.objects.values())))

    def test_one_row_that_always_fails_holds_nobody_up_and_is_not_retried_at_once(self):
        stuck, *_ = self.arrive(row(prompt="stuck"), row(), row())
        real, tries = worker.suspicions, []

        def broken(event, body):
            if body["prompt"] == "stuck":
                tries.append(1)
                raise ValueError("private words")
            return real(event, body)
        with mock.patch.object(worker, "suspicions", side_effect=broken):
            self.assertEqual(worker.fast_pass()["stored"], 2)
            self.arrive(row())
            self.assertEqual(worker.fast_pass()["stored"], 1)
            self.assertEqual((len(tries), Inbox.objects.get().request_id), (2, uuid.UUID(stuck.request_id)))  # with its batch, then alone
            for i in range(1, 15):
                with self.later(16 * i):
                    worker.fast_pass()
            waiting = Inbox.objects.get()
            self.assertEqual(waiting.attempts, 15)
            self.assertLessEqual(waiting.next_attempt_at, now() + timedelta(minutes=16 * 14 + 15, seconds=5))
        health = metrics.health("local")
        self.assertIn("could not be processed", " ".join(health["warnings"]))
        self.assertEqual((health["deferred"], health["lost"]), (1, {}))
        self.assertEqual(Audit.objects.filter(action="event_deferred").count(), 1)
        self.assertNotIn("private words", str(list(Audit.objects.values())))
        with self.later(1000):
            self.assertEqual(worker.fast_pass()["stored"], 1)

    def test_a_retry_cannot_restore_text_that_expired_was_switched_off_or_was_deleted(self):
        from evals.queue import delete_request
        for case in ("expired", "policy_off", "deleted"):
            with self.subTest(case):
                Event.objects.all().delete()
                waiting, = self.arrive(row(prompt="zebra", at=now() - timedelta(days=13)))
                with mock.patch.object(worker, "suspicions", side_effect=RuntimeError):
                    self.attempt()
                days = 2 if case == "expired" else 0
                if case == "policy_off":
                    worker.switch("test", "content_enabled", False)
                    allow_content()  # turning it on again does not bring the old text back
                elif case == "deleted":
                    delete_request("test", "local", uuid.UUID(waiting.request_id))
                    self.arrive(row(request_id=waiting.request_id))
                with self.later(days * 1440 + 16):
                    worker.expire()
                    self.assertNotIn("zebra", str(list(Inbox.objects.values())))
                    worker.fast_pass()
                self.assertEqual((Inbox.objects.count(), Payload.objects.count()), (0, 0))
                self.assertEqual([e.content for e in Event.objects.all()], [] if case == "deleted" else [case])

    def test_the_loop_outlives_a_fault_and_backs_off(self):
        from django.core.management import call_command
        from django.db import InterfaceError
        waits, err = [], io.StringIO()

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) > 7:
                raise KeyboardInterrupt
        faults = [InterfaceError("private words"), OperationalError("x"), TimeoutError("private words"), *[OperationalError("x")] * 9]
        with mock.patch.object(worker, "fast_pass", side_effect=faults), mock.patch("time.sleep", side_effect=sleep):
            call_command("eval_worker", stdout=io.StringIO(), stderr=err)
        self.assertEqual(waits[::2], [1, 2, 4, 8])
        self.assertIn("TimeoutError", err.getvalue())
        self.assertNotIn("private words", err.getvalue())


class OverlapTests(TransactionTestCase):
    def test_purges_and_refreshes_at_once_leave_the_whole_total(self):
        allow_content()
        start = worker.day_start((now() - timedelta(days=3)).date())
        store(*(row(at=start + timedelta(hours=h)) for h in (1, 6, 13)))
        real, problems = metrics.day_totals, []

        def slowly(environment, day):
            out = real(environment, day)
            time.sleep(0.05)  # long enough for the others to delete in between, if nothing stopped them
            return out

        def run(job):
            try:
                barrier.wait(10)
                job()
            except Exception as exc:
                problems.append(exc)
            finally:
                connection.close()
        with small(event_days=30), mock.patch.object(metrics, "day_totals", side_effect=slowly):
            for hour, left in ((2, 2), (7, 1), (14, 0)):
                jobs = [worker.expire, lambda: worker.roll_up("local", start.date())] * 3
                barrier = threading.Barrier(len(jobs))
                with mock.patch.object(worker, "now_utc", return_value=start + timedelta(days=30, hours=hour)):
                    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
                    [t.start() for t in threads]
                    [t.join(30) for t in threads]
                self.assertEqual((problems, Event.objects.count(), Rollup.objects.get().counts["requests"]), ([], left, 3))


class UpgradeTests(TransactionTestCase):
    def test_an_upgrade_keeps_every_row_and_marks_totals_it_cannot_vouch_for(self):
        from django.db.migrations.executor import MigrationExecutor

        def migrate(name):
            executor = MigrationExecutor(connection)
            executor.migrate([("evals", name)])
            return executor.loader.project_state([("evals", name)]).apps
        latest = max(name for app, name in MigrationExecutor(connection).loader.disk_migrations if app == "evals")
        self.addCleanup(migrate, latest)
        old = migrate("0001_initial")
        waiting = row()
        old.get_model("evals", "Inbox").objects.create(environment="local", request_id=waiting.request_id, event=waiting.event, payload=waiting.payload)
        today, kept = now().date(), settings.EVAL["event_days"]
        for age in (1, kept, kept + 5):
            old.get_model("evals", "Rollup").objects.create(environment="local", day=today - timedelta(days=age), counts={"requests": age})
        migrate(latest)
        self.assertEqual([(r.counts["requests"], r.incomplete, bool(r.finalized_at)) for r in Rollup.objects.order_by("-day")],
                         [(1, False, False), (kept, True, True), (kept + 5, True, True)])
        self.assertEqual((Inbox.objects.get().event, Inbox.objects.get().attempts), (waiting.event, 0))
        worker.roll_up("local", today - timedelta(days=kept), final=True)
        self.assertEqual(Rollup.objects.get(day=today - timedelta(days=kept)).counts, {"requests": kept})
        client = Client()
        client.force_login(person("ana", "analyst"))
        self.assertContains(client.get("/overview/"), "may be partial", count=2)
        migrate("0001_initial")  # the way back keeps them too
        with connection.cursor() as cursor:
            cursor.execute("SELECT (SELECT count(*) FROM evals_rollup), (SELECT count(*) FROM evals_inbox)")
            self.assertEqual(cursor.fetchone(), (3, 1))
