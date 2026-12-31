"""Step 3.5: drive the installed app on one Android phone or emulator through adb. Search, choose, restart, check the pack.

    python Scripts/android_journey.py --arm B --network usb --searches milk milk "Milk for my coffee" --out .starfish-local/step-3.5/phone-B

Every search but the last goes Back from its results. The last one adds its first product, checks the list row against the
result row, stops the app without clearing storage, opens it again and checks the row once more. It starts only on an empty
list, so it cannot touch a real one, and it leaves its one test item there.

`--arm A` or `B` is for tests/scripted_service.py: the first product must be the scripted one, and the made-up tester code is
typed when asked for. Without --arm the server is a real one, each search may be a paid call, and a missing code stops the
run: type it on the phone yourself. --max-searches is the budget either way.

Screen times come from this PC's clock and are intervals: the row appeared between two looks at the screen, about a second
apart. Use them to check the app's own `usable` estimate, which the app logs when it was built with timing on.
"""
import argparse
import json
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "Scripts")]
from e2e_bench import CASES_PATH, read_events  # noqa: E402

PACKAGE = "io.github.dhruv0901.starfish"
SCRIPTED_CODE = "tester-code"  # tests/live_http.py; opens nothing but the scripted service
ROW = re.compile(r"Add (.+), to your list", re.S)


class Stop(Exception):
    pass


class Phone:
    def __init__(self, adb, package, url=None, clock=time.monotonic, sleep=time.sleep):
        self.adb, self.package, self.url, self.clock, self.sleep = adb, package, url, clock, sleep

    def screen(self):
        """What is on screen, in order: (label, text, centre, enabled). Empty while the screen is changing."""
        raw = self.adb("exec-out", "uiautomator", "dump", "/dev/tty")
        end = raw.rfind("</hierarchy>")
        if end < 0:
            return []
        nodes = []
        for n in ElementTree.fromstring(raw[raw.index("<hierarchy"):end + len("</hierarchy>")]).iter("node"):
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            nodes.append((n.get("content-desc") or "", n.get("text") or "", ((x1 + x2) // 2, (y1 + y2) // 2), n.get("enabled") == "true"))
        return nodes

    def wait(self, what, find, seconds=75):
        """(found, last look without it, first look with it), the looks in seconds on this PC's clock."""
        before = started = self.clock()
        while self.clock() - started < seconds:
            looked = self.clock()
            found = find(self.screen())
            if found:
                return found, before, self.clock()
            before = looked
            self.sleep(0.05)
        raise Stop(f"{what} did not appear within {seconds} s")

    def node(self, label):
        return lambda nodes: next((n for n in nodes if label in n[:2] and n[3]), None)

    def tap(self, node):
        self.adb("shell", "input", "tap", *map(str, node[2]))

    def type(self, text):
        if not re.fullmatch(r"[A-Za-z0-9 .-]+", text):
            raise Stop("adb can only type plain letters, digits, spaces, dots and hyphens")
        self.adb("shell", "input", "text", text.replace(" ", "%s"))

    def open(self):
        if self.url:
            self.adb("shell", "am", "start", "-W", "-a", "android.intent.action.VIEW", "-d", self.url)
        else:
            self.adb("shell", "monkey", "-p", self.package, "-c", "android.intent.category.LAUNCHER", "1")
        self.wait("the shopping list", self.node("Add item"))

    def rows(self, nodes):
        """The list as the shopper sees it: (name, detail)."""
        out = []
        for i, n in enumerate(nodes):
            if n[0].startswith("Picked: "):
                texts = [m[1] for m in nodes[i + 1:] if m[1]][:2]
                out.append(tuple(texts))
        return out


def search(phone, query, code):
    """Submit one search. Returns the first result row and when it appeared, as an interval since the tap."""
    phone.tap(phone.wait("the search field", phone.node("Search for a product"))[0])
    phone.type(query)
    button = phone.wait("the Search button", phone.node("Search"))[0]

    def submit(node):
        sent = phone.clock()
        phone.tap(node)
        return sent, phone.clock()

    def settled(nodes):
        shown = [n for n in nodes if n[3] and (ROW.fullmatch(n[0]) or "Tester code" in n[:2])]
        failed = [n for n in nodes if n[1] == "Search didn’t work" or n[1].startswith("No close matches")]
        return (shown or failed or [None])[0]
    sent, tapped = submit(button)
    node, before, seen = phone.wait("a result", settled)
    if "Tester code" in node[:2]:
        if not code:
            raise Stop("the app asks for a tester code. Type it on the phone yourself, then run this again")
        phone.tap(node)
        phone.type(code)
        sent, tapped = submit(phone.wait("the save button", phone.node("Save code and search"))[0])
        node, before, seen = phone.wait("a result", lambda nodes: settled([n for n in nodes if "Tester code" not in n[:2]]))
    if not ROW.fullmatch(node[0]):
        raise Stop(f"the search ended without a product: {node[1]}")
    return node, [round(max(0, before - tapped) * 1000), round((seen - sent) * 1000)]


def journey(phone, searches, expected=None, code=None):
    """`expected` maps a query to its first product's [name, description]. Raises Stop on anything wrong."""
    phone.open()
    if not phone.node("Your list is empty")(phone.screen()):
        raise Stop("the list is not empty. Use a test install, or empty the list yourself first")
    report = []
    for i, query in enumerate(searches):
        phone.tap(phone.wait("the Add button", phone.node("Add item"))[0])
        node, appeared = search(phone, query, code)
        if expected and node[0] != "Add {}, {}, to your list".format(*expected[query]):
            raise Stop(f"search {i + 1} shows another product or pack than expected")
        report.append({"search": i + 1, "row_appeared_ms_between": appeared})
        if i + 1 < len(searches):
            phone.tap(phone.wait("the Back button", phone.node("Back to list"))[0])
    phone.tap(node)
    nodes = phone.wait("the new list row", lambda seen: seen if phone.rows(seen) else None)[0]

    def check(rows, when):
        if len(rows) != 1 or len(rows[0]) != 2 or node[0] != "Add {}, {}, to your list".format(*rows[0]):
            raise Stop(f"the list {when} does not show the product and pack that was chosen")
    check(phone.rows(nodes), "after adding")
    phone.sleep(1)
    phone.adb("shell", "am", "force-stop", phone.package)
    phone.open()
    check(phone.rows(phone.wait("the saved row", lambda seen: seen if phone.rows(seen) else None)[0]), "after a restart")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--searches", nargs="+", required=True)
    parser.add_argument("--arm", choices=("A", "B"), help="the scripted service's arm; leave out for a real server")
    parser.add_argument("--network", choices=("usb", "emulator", "wifi", "mobile-data"), required=True, help="what the traffic crosses")
    parser.add_argument("--max-searches", type=int, default=3)
    parser.add_argument("--package", default=PACKAGE)
    parser.add_argument("--url", help="for Expo Go: exp://127.0.0.1:8081, with --package host.exp.exponent")
    parser.add_argument("--out", type=Path, required=True, help="a new folder; keep it untracked")
    args = parser.parse_args(argv)
    if len(args.searches) > args.max_searches:
        parser.error(f"{len(args.searches)} searches are over the budget of {args.max_searches}")
    if args.out.exists():
        parser.error(f"{args.out} exists. Choose a new one")
    expected = None
    if args.arm:
        cases = tomllib.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
        if not all(cases.get(q, {}).get("products") for q in args.searches):
<<<<<<< HEAD
            parser.error("with --arm, every search must be a case with products in data/e2e-cases.toml")
=======
            parser.error("with --arm, every search must be a case with products in .starfish-local/inputs/e2e-cases.toml")
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
        expected = {q: cases[q]["products"][0] for q in args.searches}

    def adb(*command):
        return subprocess.run(["adb", *command], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout
    try:
        state = adb("get-state").strip()
    except FileNotFoundError:
        state = "adb is not installed"
    if state != "device":
        print(f"No phone is ready ({state or 'none attached'}). Mobile results remain unavailable.")
        return 2
    since = adb("shell", "date", "+'%m-%d %H:%M:%S.000'").strip()  # so the phone's log is read from here, never cleared
    about = {k: adb("shell", "getprop", p).strip() for k, p in (("model", "ro.product.model"), ("android", "ro.build.version.release"))}
    version = re.findall(r"version(?:Name|Code)=\S+", adb("shell", "dumpsys", "package", args.package))[:2]
    try:
        report = {"searches": journey(Phone(adb, args.package, args.url), args.searches, expected, args.arm and SCRIPTED_CODE)}
        problem = None
    except Stop as exc:
        report, problem = {}, str(exc)
    events, _ = read_events(adb("logcat", "-d", "-v", "raw", "-s", "ReactNativeJS:V", "-T", since).splitlines())
    args.out.mkdir(parents=True)
    (args.out / "client.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    report |= {"device": about, "installed": version, "network": args.network, "arm": args.arm, "timing_records": len(events), "problem": problem}
    (args.out / "journey.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
