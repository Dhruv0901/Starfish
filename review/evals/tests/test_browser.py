"""The site in a real browser. Skipped without playwright and an installed Chrome or Edge: pip install playwright==1.66.1"""

import os
import re
import unittest
from datetime import timedelta

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

from evals import queue
from evals.models import Assignment, Case, Event, Payload, Regression, Resolution, Review

from .base import CARAMEL, PASSWORD, allow_content, now, person, row, store, vote

try:
    from playwright.sync_api import Error, sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "playwright is not installed")
class BrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "1"  # playwright runs its own loop in this thread
        super().setUpClass()
        cls.play = sync_playwright().start()
        cls.addClassCleanup(cls.play.stop)
        for channel in ("chrome", "msedge"):
            try:
                cls.browser = cls.play.chromium.launch(channel=channel)
                break
            except Error:
                continue
        else:
            raise unittest.SkipTest("neither Chrome nor Edge is installed")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        allow_content()
        self.solo = person("solo", "lead", "reviewer")

    def sign_in(self, name="solo"):
        context = self.browser.new_context(viewport={"width": 1366, "height": 768}, base_url=self.live_server_url)
        self.addCleanup(context.close)
        page = context.new_page()
        page.problems = []
        page.on("console", lambda m: page.problems.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page.problems.append(str(e)))
        page.set_default_timeout(10_000)
        page.goto("/")
        page.get_by_label("Name").fill(name)
        page.get_by_label("Password").fill(PASSWORD)
        page.keyboard.press("Enter")
        page.wait_for_url("**/overview/")
        return page

    def test_flag_score_by_keyboard_and_make_a_regression_case(self):
        event, = store(row(prompt="Tim Tam Double Coat 200 g, no caramel <img src=x onerror=alert(1)>", products=CARAMEL))
        page = self.sign_in()
        page.get_by_role("link", name="Searches", exact=True).click()
        page.locator("[data-row] a").first.click()
        page.get_by_text("Tim Tam Chewy Caramel").first.wait_for()
        self.assertEqual(page.locator("img").count(), 0)
        page.get_by_role("button", name="Send to targeted review").click()
        page.get_by_role("link", name="Review", exact=True).click()
        page.get_by_role("button", name=re.compile("next case|Start", re.I)).first.click()
        page.locator("#score").wait_for()
        self.assertEqual(page.locator("#score input[type=radio]:checked").count(), 0)
        self.assertRegex(page.locator("#left").inner_text(), r"^(9|10):\d\d left$")

        page.keyboard.press("?")
        page.locator("#help[open]").wait_for()
        page.keyboard.press("Escape")
        note = page.get_by_label(re.compile("Note, optional"))
        note.focus()
        page.keyboard.type("jF")  # typing never scores
        page.keyboard.press("Enter")
        self.assertEqual(page.locator("#score input[type=radio]:checked").count(), 0)
        note.fill("")
        note.blur()
        for key in ("j", "2", "v", "j", "2", "m", "b", "Shift+F"):
            page.keyboard.press(key)
        for name, value in (("intent", "exact"), ("interpretation", "correct"), ("evidence_1", "na"), ("evidence_2", "na"), ("severity", "major")):
            page.locator(f'[name="{name}"][value="{value}"]').check()
        page.locator('[name="clue_1"]').select_option("exclusion")
        page.locator('[name="list_quality"][value="order"]').check()
        page.keyboard.press("Control+Enter")
        page.locator("#error").wait_for()  # a fail needs a reason, and what was chosen is kept
        self.assertTrue(page.locator('[name="overall"][value="fail"]').is_checked())
        page.locator('[name="reasons"][value="negation"]').check()
        page.keyboard.press("Control+Enter")
        page.get_by_text(re.compile("saved|nothing waiting|no case|queue is empty", re.I)).first.wait_for()
        review = Review.objects.get()
        self.assertEqual((review.overall, review.best_rank, review.labels.get(rank=1).hard), ("fail", 2, "violated"))

        page.goto(f"/regressions/new/?case={Case.objects.get().pk}")
        self.assertEqual(page.locator('[name="prompt"]').input_value(), "")
        good = "Tim Tam Double Coat | Double coated chocolate biscuits, 200 g."
        for name, value in (("title", "No ruled-out flavour"), ("prompt", "Double coated choc biscuits, 200 g, without caramel"), ("top_n", "6"),
                            ("max_rank", "1"), ("acceptable", "tim tam double coat"), ("prohibited", "caramel"),
                            ("known_bad", "Tim Tam Chewy Caramel | Caramel biscuits, 175 g.\n" + good), ("corrected", good)):
            page.locator(f'[name="{name}"]').fill(value)
        page.locator("#draft button.primary, #draft button[type=submit], #draft button").last.click()
        page.locator('[name="synthetic"]').check()
        page.get_by_role("button", name=re.compile("Approve")).click()
        with page.expect_download() as download:
            page.get_by_role("link", name=re.compile("Export|Download")).click()
        self.assertRegex(download.value.suggested_filename, r"^regression-.*\.json$")
        self.assertEqual(Regression.objects.get().state, "approved")
        self.assertEqual([p for p in page.problems if "422" not in p], [])

    def test_a_disagreement_is_settled_side_by_side(self):
        store(row(products=CARAMEL))
        ann, ben = person("ann", "reviewer"), person("ben", "reviewer")
        case = queue.flag(self.solo, Event.objects.get())
        Case.objects.update(wants_second=True)
        Assignment.objects.create(case=case, slot="second")
        import uuid
        for user, v in ((ann, vote(2, "fail")), (ben, vote(2))):
            slot = queue.claim_next(user)
            queue.submit(user, slot.pk, slot.revision, uuid.uuid4(), v)
        page = self.sign_in()
        page.get_by_role("link", name="Disagreements", exact=True).click()
        page.get_by_role("button", name=re.compile("Settle|next|Take|Start", re.I)).first.click()
        page.get_by_text("Rating A").first.wait_for()
        self.assertNotIn("ann", page.locator("main").inner_text().split())
        for name, value in (("intent", "exact"), ("interpretation", "correct"), ("relevance_1", "2"), ("hard_1", "met"), ("evidence_1", "na"), ("relevance_2", "2"),
                            ("hard_2", "none"), ("evidence_2", "na"), ("list_quality", "appropriate"), ("overall", "pass"), ("severity", "routine"), ("best_rank", "1")):
            page.locator(f'[name="{name}"][value="{value}"]').check()
        page.locator('[name="resolution"]').select_option("adjudication")
        page.get_by_role("button", name="Submit and stop").click()
        page.wait_for_load_state()
        self.assertEqual(Resolution.objects.get().source, "adjudication")
        self.assertEqual(page.problems, [])

    def test_ran_out_offline_and_expired(self):
        event, = store(row(products=CARAMEL))
        queue.flag(self.solo, event)
        page = self.sign_in()
        page.goto("/review/")
        page.get_by_role("button", name=re.compile("next case|Start", re.I)).first.click()
        page.locator("#score").wait_for()
        page.context.set_offline(True)
        page.locator("#offline:not([hidden])").wait_for()
        page.locator('[name="overall"][value="pass"]').check()
        page.keyboard.press("Control+Enter")
        self.assertTrue(page.locator('[name="overall"][value="pass"]').is_checked())
        page.context.set_offline(False)
        page.locator("#offline").wait_for(state="hidden")
        Assignment.objects.update(lease_expires_at=now() - timedelta(seconds=1))
        page.get_by_role("button", name="More time").click()
        page.locator("#lease-warning:not([hidden])").wait_for()
        Payload.objects.update(expires_at=now() - timedelta(seconds=1))
        page.once("dialog", lambda d: d.accept())  # leaving with unsaved choices asks first
        page.goto(f"/searches/{event.pk}/")
        page.get_by_text("Expired").first.wait_for()
        self.assertNotIn("Tim Tam", page.locator("main").inner_text())

    def test_updates_wait_for_a_reader(self):
        store(*(row(at=now() - timedelta(minutes=i + 1), prompt=f"p{i}") for i in range(40)))
        page = self.sign_in()
        page.goto("/searches/")
        page.evaluate("scrollTo(0, 600)")
        before = page.locator("[data-row]").first.get_attribute("data-row")
        store(row(prompt="newest"))
        page.locator("#show-new:not([hidden])").wait_for(timeout=15_000)
        self.assertEqual(page.locator("[data-row]").first.get_attribute("data-row"), before)
        page.get_by_role("button", name="Show new searches").click()
        self.assertNotEqual(page.locator("[data-row]").first.get_attribute("data-row"), before)
        page.get_by_role("button", name="Pause updates").click()
        self.assertEqual(page.locator("#live-state").inner_text(), "Paused")
