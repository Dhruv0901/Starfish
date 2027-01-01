"""The site through its own URLs: roles, privacy, the scoring journey, regression cases, commands and the API's writer."""

import io
import json
import re
import sys
import tempfile
import time
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import get_resolver

from evals import queue, worker
from evals.models import (Assignment, Audit, Case, Event, Inbox, Incident, Membership, Payload, Policy, Regression, Resolution, Review,
                          SenderReport)

from .base import CARAMEL, PASSWORD, allow_content, form, now, person, row, store, two_unlike_days, vote

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tests")]
HOSTILE = "<script>alert('x')</script><img src=x onerror=alert(1)>"


class SiteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        allow_content()
        for name, roles in (("ann", ["reviewer"]), ("ben", ["reviewer"]), ("lee", ["lead"]), ("solo", ["lead", "reviewer"]), ("ana", ["analyst"]),
                            ("ops", ["operator"]), ("nobody", [])):
            setattr(cls, name, person(name, *roles))

    def as_(self, user):
        client = Client()
        client.force_login(user)
        return client

    def scored(self, user, event, v=None):
        case = queue.flag(self.lee, event)
        client = self.as_(user)
        client.post("/review/claim/")
        slot = queue.current(user)
        client.post(f"/review/{slot.pk}/submit/", form(v or vote(event), slot, then="stop"))
        case.refresh_from_db()
        return case

    # --- access ----------------------------------------------------------------------------------------------------------

    def test_every_page_names_its_roles_and_refuses_everyone_else(self):
        event, = store(row())
        case = self.scored(self.ann, event)
        incident = Incident.objects.create(event=store(row())[0], opened_by=self.ann)
        made = Regression.objects.create(fixture={"title": "t"}, created_by=self.lee, state="approved")
        ids = {"search": event.pk, "flag": event.pk, "hide": event.pk, "case": case.pk, "incident": incident.pk, "regression": made.pk,
               "export_regression": made.pk, "submit": 1, "release": 1, "renew": 1, "report": 1}
        users = [self.ann, self.lee, self.ana, self.ops, self.nobody]
        pages = [p for p in get_resolver().url_patterns if p.name not in ("healthz", "login", "logout")]
        self.assertGreater(len(pages), 18)
        for page in pages:
            allowed = page.callback.allowed  # fails for a view without the decorator
            url = "/" + re.sub(r"<int:pk>", str(ids.get(page.name)), str(page.pattern))
            self.assertRedirects(Client().get(url), f"/login/?next={url}", fetch_redirect_response=False)
            for user in users:
                if not set(user.groups.values_list("name", flat=True)) & set(allowed):
                    self.assertEqual((self.as_(user).get(url).status_code, self.as_(user).post(url).status_code), (403, 403), (user, url))

    def test_text_reaches_only_the_roles_that_may_read_it(self):
        event, = store(row(prompt="zebra crackers", products=[("Quokka Crisps", "Crunchy, 90 g.")]))
        queue.flag(self.lee, event)
        for user, sees in ((self.ops, False), (self.lee, True)):
            for url in ("/searches/", "/searches/rows/", f"/searches/{event.pk}/", f"/searches/?request_id={event.request_id}"):
                page = self.as_(user).get(url)
                self.assertEqual(("zebra" in page.content.decode(), "Quokka" in page.content.decode()), (sees, sees), (user, url))
        for user in (self.ana, self.ann, self.ops, self.lee):
            self.assertNotContains(self.as_(user).get("/overview/"), "zebra")
        self.assertTrue(Audit.objects.filter(actor="lee", action="text_viewed", target=str(event.request_id)).exists())

    def test_what_was_not_shared_is_nowhere(self):
        event, = store(row(prompt="zebra crackers", shared=False))
        self.assertFalse(Payload.objects.exists())
        page = self.as_(self.lee).get(f"/searches/{event.pk}/")
        self.assertContains(page, "Not shared")
        self.assertContains(page, "40 ms")
        self.assertNotContains(page, "Send to targeted review")
        self.assertEqual(Payload.objects.count() + Inbox.objects.count(), 0)

    def test_suspending_access_hides_text_at_once_and_totals_stay(self):
        event, = store(row(prompt="zebra crackers"))
        client = self.as_(self.solo)
        self.as_(self.ops).post("/system/", {"switch": "access", "to": "off"})
        self.assertEqual([client.get(u).status_code for u in ("/review/", "/disagreements/", "/overview/")], [403, 403, 200])
        self.assertNotContains(client.get("/searches/"), "zebra")
        self.assertNotContains(client.get(f"/searches/{event.pk}/"), "zebra")

    def test_expired_text_is_gone_from_every_page_before_the_purge(self):
        event, = store(row(prompt="zebra crackers"))
        case = self.scored(self.ann, event)
        Payload.objects.update(expires_at=now() - timedelta(seconds=1))
        client = self.as_(self.lee)
        for url in ("/searches/", f"/searches/{event.pk}/", f"/cases/{case.pk}/"):
            self.assertNotContains(client.get(url), "zebra")
        self.assertContains(client.get(f"/searches/{event.pk}/"), "Expired")

    def test_hostile_text_is_shown_as_text(self):
        event, = store(row(prompt=HOSTILE, products=[(HOSTILE[:100], HOSTILE)]))
        queue.flag(self.lee, event)
        client = self.as_(self.solo)
        client.post("/review/claim/")
        for url in ("/searches/", f"/searches/{event.pk}/", "/review/"):
            page = client.get(url)
            self.assertContains(page, "&lt;script&gt;")
            self.assertNotContains(page, "<script>alert")
            self.assertNotContains(page, "<img")

    def test_responses_are_private(self):
        page = self.as_(self.lee).get("/searches/")
        self.assertEqual(page["Cache-Control"], "no-store, private")
        self.assertIn("default-src 'none'", page["Content-Security-Policy"])
        self.assertNotIn("unsafe", page["Content-Security-Policy"])
        self.assertEqual((page["X-Frame-Options"], page["Referrer-Policy"]), ("DENY", "same-origin"))
        self.assertNotRegex(page.content.decode(), r"\sstyle=|\son\w+=|https?://")

    def test_a_form_without_its_token_changes_nothing(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.ops)
        self.assertEqual(client.post("/system/", {"switch": "content", "to": "off"}).status_code, 403)
        self.assertTrue(Policy.objects.get().content_enabled)

    def test_sign_in_is_throttled_by_name_and_recorded_without_it(self):
        client = Client()
        for _ in range(settings.EVAL["login_failures"]):
            self.assertEqual(client.post("/login/", {"username": "ann", "password": "wrong"}).status_code, 200)
        self.assertEqual(client.post("/login/", {"username": "Ann", "password": PASSWORD}).status_code, 429)
        self.assertEqual(client.post("/login/", {"username": "ben", "password": PASSWORD}).status_code, 302)
        client.post("/logout/")
        self.assertEqual(client.get("/overview/").status_code, 302)
        self.assertNotIn("wrong", str(list(Audit.objects.values())))

    # --- the journey ------------------------------------------------------------------------------------------------------

    def test_from_a_search_to_a_regression_case(self):
        event, = store(row(prompt="Tim Tam Double Coat 200 g, no caramel", products=CARAMEL, at=now() - timedelta(days=1)))
        solo = self.as_(self.solo)
        self.assertContains(solo.post(f"/searches/{event.pk}/flag/", follow=True), "Added to the targeted queue")
        self.assertRedirects(solo.post("/review/claim/"), "/review/")
        slot = queue.current(self.solo)
        page = solo.get("/review/")
        self.assertContains(page, "Tim Tam Chewy Caramel")
        for secret in ("model_suggestion", "Trigger", "ruled out", str(event.request_id)):
            self.assertNotContains(page, secret)
        self.assertNotRegex(re.sub(r"<input type=\"hidden\"[^>]*>", "", page.content.decode()), r"<input[^>]*\schecked")

        detail = solo.get(f"/searches/{event.pk}/")
        self.assertContains(detail, "stay hidden until scoring is finished")
        data, url = form(vote(2, "fail"), slot, then="stop"), f"/review/{slot.pk}/submit/"
        partial = solo.post(url, data | {"reasons": []})
        self.assertContains(partial, "Choose at least one reason", status_code=422)
        self.assertRegex(partial.content.decode(), r'name="overall" value="fail" checked')  # nothing typed is lost
        self.assertEqual([solo.post(url, data).status_code for _ in range(2)], [302, 302])
        self.assertEqual((Review.objects.count(), Resolution.objects.get().review.best_rank), (1, 2))
        self.assertContains(solo.post(url, data | {"severity": "routine"}), "different choices", status_code=409)

        overview = solo.get("/overview/")
        self.assertContains(overview, "Ignored an exclusion")
        self.assertContains(overview, "<td>1 of 1</td>")
        call_command("eval_worker", once=True, clock=(now() + timedelta(days=1)).isoformat(), stdout=io.StringIO())
        self.assertEqual(Membership.objects.filter(event=event).count(), 2)
        self.assertContains(solo.get("/overview/"), "0 of 1")

        case = Case.objects.get()
        draft = {"key": str(uuid.uuid4()), "case": case.pk, "title": "No ruled-out flavour", "prompt": "Double coated choc biscuits, 200 g, without caramel",
                 "top_n": 6, "max_rank": 1, "acceptable": "tim tam double coat", "prohibited": "caramel",
                 "known_bad": "Tim Tam Chewy Caramel | Caramel biscuits, 175 g.\nTim Tam Double Coat | Double coated chocolate biscuits, 200 g.",
                 "corrected": "Tim Tam Double Coat | Double coated chocolate biscuits, 200 g."}
        blank = solo.get(f"/regressions/new/?case={case.pk}").content.decode()
        self.assertNotIn("Tim Tam", blank)
        for wrong, message in (({"prompt": "tim tam double coat 200g no caramel"}, None), ({"prompt": "Tim Tam Double Coat 200 g - no caramel!"}, "own words"),
                               ({"corrected": draft["known_bad"]}, "still fails"), ({"title": "mail zed@example.com"}, "personal details"),
                               ({"title": "my password is sunflower"}, "personal details")):
            if message:
                self.assertContains(solo.post("/regressions/new/", draft | wrong), message, status_code=422)
        solo.post("/regressions/new/", draft)
        solo.post("/regressions/new/", draft)
        made = Regression.objects.get()
        self.assertEqual(solo.get(f"/regressions/{made.pk}/export/").status_code, 404)  # not approved yet
        solo.post(f"/regressions/{made.pk}/", {})
        made.refresh_from_db()
        self.assertEqual(made.state, "draft")
        solo.post(f"/regressions/{made.pk}/", {"synthetic": "1"})
        text = solo.get(f"/regressions/{made.pk}/export/").content.decode()
        for private in ("solo", str(event.request_id), "Double Coat 200 g, no caramel"):
            self.assertNotIn(private, text)
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "regression-x.json"
            file.write_text(text, encoding="utf-8")
            for answers, code in (("check", 0), ("known_bad", 1), ("corrected", 0)):
                run = subprocess.run([sys.executable, str(ROOT / "Scripts" / "eval_bench.py"), "regressions", str(file), "--answers", answers], capture_output=True)
                self.assertEqual(run.returncode, code, run.stdout)

    def test_a_blind_scorer_cannot_look_up_the_first_vote(self):
        event, = store(row(products=CARAMEL))
        case = queue.flag(self.lee, event)
        Case.objects.update(wants_second=True)
        Assignment.objects.create(case=case, slot="second")
        ann = self.as_(self.ann)
        ann.post("/review/claim/")
        slot = queue.current(self.ann)
        ann.post(f"/review/{slot.pk}/submit/", form(vote(2, "fail", note="zebra note"), slot))
        solo = self.as_(self.solo)
        for url in ("/searches/", f"/searches/{event.pk}/", "/disagreements/", "/searches/?trigger=manual"):
            self.assertNotContains(solo.get(url), ">Fail<")
        self.assertNotContains(solo.get("/searches/?trigger=manual"), str(event.request_id)[:8])
        self.assertContains(solo.get(f"/cases/{case.pk}/"), "still being scored", status_code=409)
        solo.post("/review/claim/")
        self.assertNotContains(solo.get("/review/"), "zebra note")
        slot = queue.current(self.solo)
        solo.post(f"/review/{slot.pk}/submit/", form(vote(2), slot, then="stop"))
        lee = self.as_(self.lee)
        lee.post("/review/claim/")
        page = lee.get("/review/")
        for text in ("Rating A", "Rating B", "Differs", "zebra note"):
            self.assertContains(page, text)
        self.assertNotContains(page, "solo")  # votes are compared without names
        slot = queue.current(self.lee)
        lee.post(f"/review/{slot.pk}/submit/", form(vote(2, "fail"), slot, resolution="adjudication", then="stop"))
        self.assertEqual(Resolution.objects.get().source, "adjudication")
        self.assertContains(self.as_(self.lee).post(f"/cases/{case.pk}/", form(vote(2), None, resolution="misread"), follow=True), "Corrected")

    def test_a_stale_tab_gets_a_clear_refusal(self):
        store(row())
        queue.flag(self.lee, Event.objects.get())
        ann = self.as_(self.ann)
        ann.post("/review/claim/")
        slot = queue.current(self.ann)
        Assignment.objects.update(lease_expires_at=now() - timedelta(seconds=1))
        self.assertContains(ann.post(f"/review/{slot.pk}/submit/", form(vote(1), slot)), "ran out", status_code=409)
        self.assertEqual(ann.post(f"/review/{slot.pk}/renew/", {"revision": slot.revision}).status_code, 409)
        self.assertEqual(self.as_(self.ben).post(f"/review/{slot.pk}/submit/", form(vote(1), slot)).status_code, 409)
        self.assertEqual(Review.objects.count(), 0)

    def test_notes_are_redacted_and_health_is_refused(self):
        event, = store(row())
        case = self.scored(self.ann, event, vote(event, note="Ask zed@example.com"))
        self.assertEqual(case.reviews.get().note, "Ask [email]")
        event, = store(row())
        queue.flag(self.lee, event)
        ben = self.as_(self.ben)
        ben.post("/review/claim/")
        slot = queue.current(self.ben)
        for note in ("She has diabetes", "The prompt said my password is sunflower and milk"):
            answer = ben.post(f"/review/{slot.pk}/submit/", form(vote(1, note=note), slot))
            self.assertContains(answer, "personal details", status_code=422)
        ben.post(f"/review/{slot.pk}/submit/", form(vote(1, note="It repeats my password: sunflower"), slot, then="stop"))
        self.assertEqual(Review.objects.get(case__event=event).note, "It repeats my [secret]")
        with connection.cursor() as cursor:
            cursor.execute("SELECT (SELECT string_agg(r::text, ' ') FROM evals_review r) || (SELECT string_agg(a::text, ' ') FROM evals_audit a)")
            self.assertNotIn("sunflower", cursor.fetchone()[0])

    def test_a_privacy_report_and_its_end(self):
        event, = store(row(prompt="zebra crackers"))
        lee = self.as_(self.lee)
        lee.post(f"/searches/{event.pk}/hide/")
        self.assertNotContains(lee.get(f"/searches/{event.pk}/"), "zebra")
        found = Incident.objects.get()
        self.assertNotContains(lee.get(f"/incidents/{found.pk}/"), "zebra")
        self.assertContains(lee.get(f"/incidents/{found.pk}/?show=1"), "zebra")
        self.assertTrue(Audit.objects.filter(action="held_text_viewed").exists())
        lee.post(f"/incidents/{found.pk}/", {"decision": "delete"})
        self.assertFalse(Payload.objects.exists())

    def test_unlike_days_are_shown_apart_and_never_averaged(self):
        two_unlike_days(self.ann, (now() - timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0))
        page = self.as_(self.lee).get("/overview/")
        text = " ".join(re.sub(r"<[^>]+>", " ", page.content.decode().split("Quality")[1].split("Targeted investigations")[0]).split())
        self.assertFalse(page.context["sample"]["pooled"])
        self.assertEqual(text.count("See daily samples"), 5)
        self.assertEqual(text.count("50%"), 1)  # the chart's own scale
        for wrong in ("0.50", "18 of 36"):
            self.assertNotIn(wrong, text)
        self.assertIn("36 of 36", text)
        rows = re.findall(r"capture-v1@1 (\d+) (\d+) .*?18 of 18 (\d+%) \(\d+ of 18\) (\d+% to \d+%) .*?(\d+%) \(\d+ of 18\) (\d+%) \(\d+ of 18\) (\d\.\d\d) \(18 searches\)", text)
        self.assertEqual(rows, [("18", "18", "100%", "82% to 100%", "100%", "100%", "1.00"), ("1800", "18", "0%", "0% to 18%", "0%", "0%", "0.00")])
        self.assertEqual(page.content.decode().count('class="whisker"'), 2)
        link = re.search(r'href="(/searches/[^"]*day=[^"]*policy=capture-v1%401[^"]*)"', page.content.decode().split("Pass rate by UTC day")[1])
        self.assertEqual(self.as_(self.lee).get(link[1].replace("&amp;", "&")).status_code, 200)
        day = (now() - timedelta(days=3)).date().isoformat()
        alone = self.as_(self.lee).get(f"/overview/?day={day}")
        self.assertNotContains(alone, "See daily samples")
        self.assertContains(alone, "18 of 18")

    def test_filters_and_pages(self):
        store(*(row(at=now() - timedelta(minutes=i % 7), prompt=f"p{i}", release="r1" if i % 2 else "r2") for i in range(60)))
        client, url, seen = self.as_(self.lee), "/searches/?release=r1", []
        while url:
            page = client.get(url).content.decode()
            seen += re.findall(r'data-row="(\d+)"', page)
            more = re.search(r'href="(\?[^"]*before=[^"]*)"', page)
            url = more and "/searches/" + more[1].replace("&amp;", "&")
        self.assertEqual((len(seen), len(set(seen))), (30, 30))
        self.assertNotIn("data-row", client.get("/searches/?request_id=not-an-id").content.decode())
        for odd in ("?days=x&outcome=x&before=1.x&day=2026-99-99", "?before=99999999999999999999.1", "?trigger=x&source=%00"):
            self.assertIn(client.get("/searches/" + odd.replace("%00", "zz")).status_code, (200,))

    # --- commands ---------------------------------------------------------------------------------------------------------

    def test_accounts_and_deletion_by_command(self):
        out = io.StringIO()
        call_command("eval_admin", "user", "newlead", "--roles", "lead", "--generate", stdout=out)
        self.assertTrue(Client().login(username="newlead", password=out.getvalue().splitlines()[0].split(": ")[1]))
        call_command("eval_admin", "user", "newlead", "--disable", stdout=out)
        self.assertFalse(get_user_model().objects.get(username="newlead").is_active)
        event, = store(row())
        call_command("eval_admin", "delete", str(event.request_id), stdout=out)
        self.assertIn("deleted", out.getvalue())
        self.assertFalse(Event.objects.exists())

    def test_health_says_when_the_worker_is_stale(self):
        self.assertEqual(Client().get("/healthz").json(), {"status": "ok", "worker": "stale"})
        call_command("eval_worker", once=True, stdout=io.StringIO())
        self.assertEqual(Client().get("/healthz").json(), {"status": "ok", "worker": "ok"})


class StartupTests(TestCase):
    def start(self, **env):
        import os
        import subprocess
        base = {k: v for k, v in os.environ.items() if not k.startswith("STARFISH_REVIEW")}
        url = "postgresql://nobody@127.0.0.1:1/none"
        return subprocess.run([sys.executable, str(ROOT / "review" / "manage.py"), *env.pop("run", ["check"])], capture_output=True, text=True,
                              env=base | {"STARFISH_REVIEW_DATABASE_URL": url} | env)

    def test_an_unprotected_deployment_does_not_start(self):
        safe = {"STARFISH_REVIEW_ENVIRONMENT": "production", "STARFISH_REVIEW_SECRET_KEY": "k" * 60, "STARFISH_REVIEW_ALLOWED_HOSTS": "review.example.com",
                "STARFISH_REVIEW_TRUSTED_ORIGINS": "https://review.example.com", "STARFISH_REVIEW_GATEWAY": "identity-proxy"}
        self.assertEqual(self.start(**safe).returncode, 0)
        for change in ({"STARFISH_REVIEW_SECRET_KEY": "short"}, {"STARFISH_REVIEW_ALLOWED_HOSTS": "*"}, {"STARFISH_REVIEW_GATEWAY": ""}):
            self.assertIn("not safe to start", self.start(**safe | change).stderr)
        self.assertIn("refused", self.start(**safe, run=["seed_demo"]).stderr)
        self.assertIn("local test aid", self.start(**safe, run=["eval_worker", "--once", "--clock", "2026-01-01"]).stderr)


class SenderTests(TransactionTestCase):
    """The API's own writer against this database, with a user that has only the ingest permissions."""

    def setUp(self):
        allow_content()
        with connection.cursor() as cursor:
            cursor.execute("DO $$ BEGIN CREATE ROLE eval_ingest_test LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        call_command("eval_admin", "grants", "--ingest", "eval_ingest_test", stdout=io.StringIO())
        s = connection.settings_dict
        self.url = f"postgresql://eval_ingest_test@{s['HOST']}:{s['PORT']}/{s['NAME']}"

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP OWNED BY eval_ingest_test")

    def capture(self, **options):
        from shopping_assistant.evaluation.capture import Capture, Settings
        made = Capture(Settings("review", options.pop("url", self.url), **{"policy_seconds": 1} | options))
        self.addCleanup(made.close, 2)
        return made

    def until(self, check, seconds=15):
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline, "waited too long")
            time.sleep(0.02)

    def offer(self, capture, *rows):
        for r in rows:
            capture._offer(json.dumps(r.event), json.dumps(r.payload) if r.payload else None)

    def test_a_live_search_is_on_the_site_in_seconds(self):
        from live_http import FakeClaude, LiveServer
        capture = self.capture()
        self.until(lambda: capture.allowed_until)
        with tempfile.TemporaryDirectory() as folder:
            server = LiveServer(FakeClaude(), None, Path(folder) / "t.jsonl", capture=capture)
            began = time.monotonic()
            shared = server.ask("zebra picnic", 2, [("X-Starfish-Eval-Opt-In", "v1")])[1]["request_id"]
            private = server.ask("walrus picnic", 2)[1]["request_id"]
            self.until(lambda: Inbox.objects.count() == 2)
            worker.fast_pass()
            took = time.monotonic() - began
            server.close()
        self.assertLess(took, 15)
        self.assertEqual(Payload.objects.get().event.request_id, uuid.UUID(shared))
        self.assertEqual(Event.objects.get(request_id=private).content, "not_shared")
        with connection.cursor() as cursor:
            cursor.execute("SELECT string_agg(t::text, ' ') FROM evals_event t")
            self.assertNotIn("walrus", cursor.fetchone()[0])

    def test_a_credential_in_a_search_is_nowhere_on_the_site(self):
        from live_http import FakeClaude, LiveServer
        capture = self.capture()
        self.until(lambda: capture.allowed_until)
        provider = FakeClaude([{"name": "Milk", "description": "2 L.", "reason": "It fits."}])
        with tempfile.TemporaryDirectory() as folder:
            server = LiveServer(provider, None, Path(folder) / "t.jsonl", capture=capture)
            server.ask("Please get milk, my password is sunflower", 1, [("X-Starfish-Eval-Opt-In", "v1")])
            provider.products = [{"name": "Milk", "description": "2 L.", "reason": "Fits sunflower."}]
            answer = server.ask("my password is sunflower", 1, [("X-Starfish-Eval-Opt-In", "v1")])[1]
            self.until(lambda: Inbox.objects.count() == 2)
            server.close()
        self.assertEqual(answer["data"]["products"][0]["reason"], "Fits sunflower.")
        self.assertNotIn("sunflower", str(list(Inbox.objects.values())))
        worker.fast_pass()
        kept = Payload.objects.get()
        self.assertEqual((kept.body["prompt"], Event.objects.exclude(pk=kept.pk).get().content), ("Please get milk, my [secret]", "suppressed"))
        client = Client()
        client.force_login(person("lee", "lead"))
        self.assertContains(client.get(f"/searches/{kept.pk}/"), "[secret]")
        for page in ("/searches/", f"/searches/{kept.pk}/"):
            self.assertNotContains(client.get(page), "sunflower")

    def test_multiline_credential_stays_out_of_storage_and_dashboard(self):
        from live_http import FakeClaude, LiveServer
        capture = self.capture()
        self.until(lambda: capture.allowed_until)
        with tempfile.TemporaryDirectory() as folder:
            server = LiveServer(FakeClaude(), None, Path(folder) / "t.jsonl", capture=capture)
            try:
                prompt = 'Milk, my passphrase is "orchid\ngardenia tulip"'
                status, answer, _ = server.ask(prompt, 1, [("X-Starfish-Eval-Opt-In", "v1")])
                self.assertEqual(status, 200)
                self.until(lambda: Inbox.objects.count() == 1)
            finally:
                server.close()
        inbox = Inbox.objects.get(request_id=answer["request_id"])
        self.assertIsNone(inbox.payload)
        self.assertEqual(inbox.event["content"], "suppressed")
        fragments = ("orchid", "gardenia", "tulip")
        for fragment in fragments:
            self.assertNotIn(fragment, str(inbox.event).casefold())
        worker.fast_pass()
        event = Event.objects.get(request_id=answer["request_id"])
        self.assertEqual(event.content, "suppressed")
        self.assertFalse(Payload.objects.filter(event=event).exists())
        client = Client()
        client.force_login(person("lee", "lead"))
        for url in ("/searches/", f"/searches/{event.pk}/"):
            response = client.get(url)
            for fragment in fragments:
                self.assertNotContains(response, fragment)

    def test_the_ingest_user_can_do_nothing_else(self):
        import psycopg
        with psycopg.connect(self.url, autocommit=True) as conn:
            for sql in ("SELECT * FROM evals_inbox", "SELECT * FROM evals_payload", "SELECT * FROM auth_user", "UPDATE evals_policy SET content_enabled = true",
                        "DELETE FROM evals_inbox", "INSERT INTO evals_event (environment) VALUES ('x')", "CREATE TABLE x (y int)"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql):
                    conn.execute(sql)

    def test_the_same_event_twice_keeps_the_first(self):
        capture, first = self.capture(), row(prompt="first")
        again = row(prompt="second", request_id=first.request_id)
        self.offer(capture, first, again)
        self.until(lambda: capture.counts["sent"] == 2)
        self.assertEqual(Inbox.objects.get().payload["prompt"], "first")

    def test_a_lost_acknowledgement_is_sent_again_and_stored_once(self):
        import psycopg
        from shopping_assistant.evaluation.sender import Sender
        capture, lost = self.capture(), []
        original = Sender._sent

        def lose_first(sender, rows):
            if not lost:
                lost.append(rows)
                raise psycopg.OperationalError("connection lost after commit")
            original(sender, rows)
        capture.sender._sent = lose_first.__get__(capture.sender)
        self.offer(capture, row(), row())
        self.until(lambda: capture.counts["sent"] >= 2)
        self.assertEqual((Inbox.objects.count(), capture.counts["retries"]), (2, 1))

    def test_one_bad_row_does_not_hold_back_the_rest(self):
        capture = self.capture()
        bad = row()
        bad.event["environment"] = "x" * 60  # longer than the column
        self.offer(capture, row(), bad, row())
        self.until(lambda: capture.counts["sent"] == 2)
        self.assertEqual((Inbox.objects.count(), capture.counts["dropped_invalid"]), (2, 1))

    def test_the_switch_stops_text_already_on_its_way(self):
        capture = self.capture(policy_seconds=300)  # this process will not notice the switch by itself
        self.until(lambda: capture.allowed_until)
        worker.switch("test", "content_enabled", False)
        self.offer(capture, row(prompt="zebra"))
        self.until(lambda: Inbox.objects.count() == 1)
        self.assertIsNone(Inbox.objects.get().payload)
        self.assertEqual(Inbox.objects.get().event["content"], "policy_off")

    def test_a_process_notices_the_switch_and_a_lost_database_ends_permission(self):
        capture = self.capture()
        self.until(lambda: capture.allowed_until)
        worker.switch("test", "content_enabled", False)
        self.until(lambda: not capture.allowed_until, 5)
        worker.switch("test", "content_enabled", True)
        self.until(lambda: capture.allowed_until, 5)
        capture.sender.connect = lambda: (_ for _ in ()).throw(OSError())
        capture.sender._drop_connection()
        self.until(lambda: time.monotonic() > capture.allowed_until, 8)
        self.assertEqual(capture.content_rule("a", True), "policy_off")

    def test_an_unreachable_database_costs_searches_nothing(self):
        from live_http import FakeClaude, LiveServer
        capture, provider = self.capture(url="postgresql://x@127.0.0.1:1/none", queue_size=3), FakeClaude()
        with tempfile.TemporaryDirectory() as folder:
            server = LiveServer(provider, None, Path(folder) / "t.jsonl", capture=capture)
            began = time.monotonic()
            self.assertEqual([server.ask("eggs", 2)[0] for _ in range(8)], [200] * 8)
            self.assertLess(time.monotonic() - began, 5)
            server.close()
        self.assertEqual(provider.calls, 8)
        began = time.monotonic()
        capture.close(1)
        self.assertLess(time.monotonic() - began, 6)
        lost = capture.health()
        self.assertEqual(lost["queued"] + lost.get("dropped_queue_full", 0), 8)

    def test_it_recovers_by_itself_and_reports_its_losses(self):
        capture = self.capture()
        self.until(lambda: capture.allowed_until)  # it has connected once
        real, down = capture.sender.connect, [True]
        capture.sender.connect = lambda: (_ for _ in ()).throw(OSError()) if down[0] else real()
        capture.sender._drop_connection()
        self.offer(capture, row(), row())
        self.until(lambda: capture.counts["retries"] >= 1)
        down[0] = False
        self.until(lambda: Inbox.objects.count() == 2)
        capture.close(3)
        self.assertGreaterEqual(sum(r.counts.get("retries", 0) for r in SenderReport.objects.all()), 1)
        self.assertEqual(sum(r.counts.get("sent", 0) for r in SenderReport.objects.all()), 2)

    def test_the_site_and_worker_users_are_enough_and_no_more(self):
        with connection.cursor() as cursor:
            cursor.execute("DO $$ BEGIN CREATE ROLE eval_web_test LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        call_command("eval_admin", "grants", "--web", "eval_web_test", stdout=io.StringIO())
        solo = person("solo", "lead", "reviewer", "operator")
        event, = store(row(products=CARAMEL))
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET ROLE eval_web_test")
            client = Client()
            self.assertEqual(client.post("/login/", {"username": "solo", "password": PASSWORD}).status_code, 302)
            client.post(f"/searches/{event.pk}/flag/")
            client.post("/review/claim/")
            slot = queue.current(solo)
            self.assertEqual(client.post(f"/review/{slot.pk}/submit/", form(vote(2, "fail"), slot, then="stop")).status_code, 302)
            for url in ("/overview/", "/searches/", "/system/", "/disagreements/"):
                self.assertEqual(client.get(url).status_code, 200)
            client.post(f"/searches/{event.pk}/hide/")
            client.post(f"/incidents/{Incident.objects.get().pk}/", {"decision": "delete"})
            client.post("/system/", {"switch": "content", "to": "off"})
            self.assertFalse(Payload.objects.exists() or Policy.objects.get().content_enabled)
            from django.db import ProgrammingError
            with self.assertRaises(ProgrammingError):
                Event.objects.all()._raw_delete("default")
        finally:
            with connection.cursor() as cursor:
                cursor.execute("RESET ROLE")
                cursor.execute("DROP OWNED BY eval_web_test")
