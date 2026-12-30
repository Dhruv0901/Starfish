"""The phone script against a simulated adb. This checks the script's own logic. It says nothing about a real phone."""

import re
import sys
from xml.sax.saxutils import quoteattr

import pytest

from shopping_assistant import ROOT

sys.path.insert(0, str(ROOT / "Scripts"))
import android_journey as aj  # noqa: E402

MILK = ("Full cream milk", "Full cream dairy milk, 1 L bottle.")


class FakePhone:
    """Just enough of the app: a list, a search screen, a code screen, and storage that survives a stop."""

    def __init__(self, saved=(), restored=None, code_needed=False):
        self.saved, self.restored, self.code_needed = list(saved), restored, code_needed
        self.at, self.typed, self.now, self.sent = "closed", "", 0.0, []

    def nodes(self):
        if self.at == "list":
            rows = [n for name, detail in self.saved for n in ((f"Picked: {name}", ""), ("", name), ("", detail), (f"Remove {name}", ""))]
            return [("", "Shopping list"), *(rows or [("", "Your list is empty")]), ("Add item", "")]
        if self.at == "code":
            return [("Back to list", ""), ("", "Search didn’t work"), ("Tester code", ""), ("Save code and search", "")]
        results = [("Add {}, {}, to your list".format(*MILK), "")] if self.at == "results" else []
        return [("Back to list", ""), ("Search for a product", self.typed), ("Search", ""), *results]

    def adb(self, *command):
        self.now += 0.5
        text = " ".join(command)
        if "uiautomator" in text:
            nodes = "".join(f'<node content-desc={quoteattr(d)} text={quoteattr(t)} enabled="true" bounds="[0,{i * 10}][10,{i * 10 + 10}]"/>'
                            for i, (d, t) in enumerate(self.nodes()))
            return f"<?xml version='1.0'?><hierarchy>{nodes}</hierarchy>UI hierarchy dumped to: /dev/tty"
        if "monkey" in text:
            self.at = "list"
        elif "force-stop" in text:
            self.at, self.saved = "closed", self.restored or self.saved
        elif "input text" in text:
            self.typed = command[-1].replace("%s", " ")
        elif "input tap" in text:
            label = self.nodes()[int(re.findall(r"\d+", text)[1]) // 10][0]
            if label == "Add item":
                self.at = "search"
            elif label == "Back to list":
                self.at = "list"
            elif label in ("Search", "Save code and search"):
                self.sent.append(self.typed)
                self.at = "code" if self.code_needed and label == "Search" else "results"
            elif label.startswith("Add "):
                self.saved.append(MILK)
                self.at = "list"
        return ""

    def sleep(self, seconds):
        self.now += seconds


def go(fake, searches=("milk",), **more):
    return aj.journey(aj.Phone(fake.adb, aj.PACKAGE, clock=lambda: fake.now, sleep=fake.sleep), list(searches), **more)


def test_searches_chooses_restarts_and_checks_the_pack():
    fake = FakePhone()
    report = go(fake, ("milk", "milk"), expected={"milk": MILK})
    assert fake.sent == ["milk", "milk"] and fake.saved == [MILK]
    assert [r["search"] for r in report] == [1, 2]
    low, high = report[0]["row_appeared_ms_between"]
    assert 0 <= low < high


def test_a_scripted_code_is_typed_but_a_real_one_is_left_to_the_shopper():
    fake = FakePhone(code_needed=True)
    go(fake, code="tester-code")
    assert fake.sent == ["milk", "tester-code"]
    with pytest.raises(aj.Stop, match="yourself"):
        go(FakePhone(code_needed=True))


@pytest.mark.parametrize("fake, more, why", [
    (FakePhone(saved=[("Bananas", "1 kg")]), {}, "not empty"),
    (FakePhone(restored=[(MILK[0], "2 L")]), {}, "after a restart"),
    (FakePhone(), {"expected": {"milk": (MILK[0], "2 L")}}, "another product or pack"),
])
def test_stops_on_a_real_list_a_changed_pack_or_an_unexpected_row(fake, more, why):
    with pytest.raises(aj.Stop, match=why):
        go(fake, **more)
    assert ("Bananas", "1 kg") not in fake.saved or len(fake.saved) == 1


def test_the_search_budget_holds(tmp_path):
    with pytest.raises(SystemExit):
        aj.main(["--searches", "a", "b", "c", "d", "--network", "usb", "--out", str(tmp_path / "x")])
