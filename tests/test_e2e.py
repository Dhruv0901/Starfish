"""Step 3.5: the app's real createSearch() against the real live handler, each in its own process, over loopback HTTP.

Needs Node 22.18 or newer, which runs the app's TypeScript directly, and no npm packages. Claude is scripted.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest

<<<<<<< HEAD
=======
from private_inputs import needs_inputs

>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant import ROOT

sys.path.insert(0, str(ROOT / "Scripts"))
import e2e_bench as bench  # noqa: E402

needs_node = pytest.mark.skipif(not shutil.which("node") and not os.environ.get("CI"), reason="Node is not installed")


@pytest.fixture
def start(tmp_path):
    """start(arm, delay) -> (driver, traces). Everything stops with the test."""
    running = []

    def run(arm="B", delay=0, **options):
        helper = bench.service(arm, tmp_path / f"{len(running)}", delay, **options)
        running.append(helper)
        [info] = helper.read()["arms"]
        client = bench.driver(info["origin"])
        running.append(client)

        def traces():
            """All of them: the server is stopped first, because it writes each one after responding."""
            client.__exit__()
            helper.__exit__()
            return bench.read_traces((ROOT / info["trace"]).read_text(encoding="utf-8").splitlines())
        return client, traces, helper
    yield run
    for child in running:
        if child.process.poll() is None:
            child.process.kill()


def joined(replies, traces, controlled=True):
    return bench.join(bench.attempts_of([e for r in replies for e in r["events"]]), traces, controlled)


@needs_node
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_the_control_counts_answers_and_traces(tmp_path):
    """14 searches: 14 calls without the cache, 11 with it. Also packs, filters off, allergy bypass and one trace each."""
    out = tmp_path / "out"
    done = subprocess.run([sys.executable, ROOT / "Scripts" / "e2e_bench.py", "run", "--rounds", "1", "--delays", "0", "--out", out],
                          capture_output=True, text=True, env=os.environ | {"PYTHONPATH": str(ROOT / "src")}, timeout=120)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    arms = {k: v["control"] for k, v in report["delays"]["0 ms"]["arms"].items()}
    assert [(arms[a]["provider_attempts"], arms[a]["hits"]["model"], arms[a]["matched_traces"]) for a in "AB"] == [(14, 0, 14), (11, 3, 14)]
    assert arms["B"]["cache_outcomes"] == {"model miss None": 3, "model hit None": 3, "model bypass ineligible": 8}
    assert report["mobile_results"].startswith("unavailable")
    assert subprocess.run([sys.executable, ROOT / "Scripts" / "e2e_bench.py", "run", "--out", out], capture_output=True).returncode == 2  # never overwritten


@needs_node
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_request_header_metadata_and_a_hit_with_its_own_id(start):
    client, traces, _ = start("B")
    wrong = client.ask({"query": "milk", "code": "guess"})
    first, second = client.ask({"query": "milk"}), client.ask({"query": "milk"})
    records = traces()
    assert wrong["result"]["needsCode"] is True and not wrong["result"]["ok"]
    # The server accepts only the exact header value, and only the fields prompt and top_n, so success proves both.
    assert first["result"]["products"] == second["result"]["products"] and len(first["result"]["products"]) == 2
    ids = [r["result"]["meta"]["requestId"] for r in (wrong, first, second)]
    assert [t["request_id"] for t in records] == ids and len(set(ids)) == 3
    assert [(t["cache_status"], t["attempt_count"], t["requested_n"]) for t in records] == [("bypass", 0, None), ("miss", 1, 6), ("hit", 0, 6)]
    assert first["events"][1]["request_bytes"] == len(b'{"prompt":"milk","top_n":6}')
    assert [e["stage"] for e in first["events"]] == ["submit", "dispatch", "response", "decoded", "mapped"]
    rows, problems = joined([wrong, first, second], records)
    assert problems == [] and [r["route"] for r in rows] == ["error", "Claude call", "model hit"]


@needs_node
@pytest.mark.parametrize("query, message, calls", [
    ("scripted timeout", "The Claude API request timed out.", 1),
    ("scripted refusal", "The model declined this request.", 1),
    ("scripted bad json", "Model output was not strict JSON.", 1),
])
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_a_provider_failure_is_one_call_and_one_error(start, query, message, calls):
    client, traces, _ = start("B")
    reply = client.ask({"query": query})
    [record] = traces()
    assert reply["result"]["message"] == message and not reply["result"]["ok"] and record["attempt_count"] == calls
    rows, problems = joined([reply], [record])
    assert problems == [] and rows[0]["outcome"] == "error" and rows[0]["submit_to_mapped_ms"] is None


@needs_node
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_empty_rate_limited_and_offline(start):
    client, traces, helper = start("A", searches_per_minute=1)
    empty, limited = client.ask({"query": "scripted empty"}), client.ask({"query": "milk"})
    records = traces()
    assert empty["result"] | {"meta": None} == {"ok": True, "products": [], "meta": None}
    assert limited["result"]["retryable"] and records[1]["error_code"] == "RATE_LIMITED" and records[1]["attempt_count"] == 0
    with bench.driver("http://127.0.0.1:9") as nobody:
        assert nobody.ask({"query": "milk"})["result"]["message"].startswith("Couldn’t reach Starfish")


@needs_node
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_cancelling_before_dispatch_sends_nothing_and_after_it_still_costs_a_call(start):
    client, traces, _ = start("A", 600)
    early = [client.ask({"query": "milk", "cancel": when}) for when in ("before", "reading_code")]
    late = client.ask({"query": "milk", "cancel": "after_dispatch"})
    impatient = client.ask({"query": "Milk", "timeoutMs": 200})
    client.ask({"query": "Milk for my coffee"})  # outlasts both abandoned calls, so their traces are written
    records = traces()
    assert [r["result"]["message"] for r in [*early, late]] == ["Search cancelled."] * 3
    assert impatient["result"]["message"] == "Starfish took too long to answer."
    assert all([e["stage"] for e in r["events"]] == ["submit"] for r in early)
    assert [t["attempt_count"] for t in records] == [1, 1, 1]  # the abandoned searches reached Claude and would be billed
    rows, problems = joined([*early, late, impatient], records)
    assert [r["outcome"] for r in rows] == ["no response", "no response", "cancelled", "no response"]
    assert not any(r["server"] for r in rows) and problems == ["3 server traces that no attempt received"]


@needs_node
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_two_phones_share_one_call_and_a_restart_forgets_it(start):
    client, traces, _ = start("B", 400)
    replies = client.ask([{"query": "milk"}, {"query": "milk"}]), client.read()
    records = traces()
    assert sorted((t["cache_status"], t["attempt_count"]) for t in records) == [("coalesced", 0), ("miss", 1)]
    rows, problems = joined(replies, records)
    assert problems == [] and len({r["request_id"] for r in rows}) == 2
    follower = next(r for r in rows if r["route"] == "model coalesced")
    assert follower["server"]["provider_call_ms"] is None and follower["server_outside_calls_ms"] == round(
        follower["server"]["server_total_ms"] - follower["server"]["cache_wait_ms"], 3)
    client, traces, _ = start("B")
    client.ask({"query": "milk"})
    assert [t["cache_status"] for t in traces()] == ["miss"]


def test_the_service_cannot_reach_claude():
    code = ("import sys, socket; sys.path.insert(0, 'tests'); import scripted_service as s; s.loopback_only()\n"
            "try: socket.create_connection(('192.0.2.1', 443), 1)\n"
            "except RuntimeError as e: print(e)")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "the scripted service may only use loopback"
    assert "scripted" not in (ROOT / "render.yaml").read_text(encoding="utf-8")


# --- the report must notice a broken measurement ----------------------------------------------------------------------

ID = "35f3ab97-ecd6-4637-95fa-9a3b7249d93b"


def attempt(n=1, rid=ID, **at):
    stages = {"submit": 0.0, "dispatch": 2.0, "response": 50.0, "decoded": 52.0, "mapped": 53.0, "usable": 70.0} | at
    out = {"run": "r", "attempt": n, "build": "b", "http_status": 200, "source": "model_suggestion",
           "at": {k: v for k, v in stages.items() if v is not None}}
    return out | ({"request_id": rid} if rid else {})


def trace(rid=ID, **more):
    return dict.fromkeys(bench.SERVER) | {"request_id": rid, "status": "ok", "cache_status": "disabled", "attempt_count": 1, "http_write_ok": True,
                                          "answer_source": "model_suggestion", "server_total_ms": 45, "provider_call_ms": 40, "cold_start": False} | more


def test_the_join_derives_each_part_from_its_own_attempt():
    rows, problems = bench.join([attempt()], [trace()], controlled=True)
    [r] = rows
    assert problems == []
    assert (r["submit_to_usable_ms"], r["prepare_ms"], r["fetch_to_decoded_ms"], r["map_ms"], r["present_ms"]) == (70.0, 2.0, 50.0, 1.0, 17.0)
    assert (r["unattributed_ms"], r["server_outside_calls_ms"]) == (5.0, 5)
    assert bench.join([attempt()], [trace(server_total_ms=60)])[0][0]["unattributed_ms"] == -10.0  # shown, not hidden
    assert bench.join([attempt()], [trace(provider_call_ms=None)])[0][0]["server_outside_calls_ms"] is None  # unknown is not zero


@pytest.mark.parametrize("attempts, traces, why", [
    ([attempt()], [], "no server trace"),
    ([attempt()], [trace(), trace()], "2 server traces for one request ID"),
    ([attempt(1), attempt(2)], [trace()], "two attempts have the same request ID"),
    ([attempt()], [trace(status="error", cache_status="hit", attempt_count=0, provider_call_ms=None)], "an error is recorded as a reused answer"),
    ([attempt()], [trace(cache_status="hit")], "a reused answer also made a Claude call"),
    ([attempt()], [trace(attempt_count=0, provider_call_ms=None)], "a finished Claude answer has no call"),
    ([attempt()], [trace(answer_source="catalogue")], "disagree on the source"),
    ([attempt()], [trace(http_write_ok=False)], "not delivered"),
    ([attempt(cancelled=30.0)], [trace()], "a cancelled search still reached the screen"),
    ([attempt(rid=None)], [], "an answer without a request ID"),
    ([], [trace()], "1 server traces that no attempt received"),
])
def test_the_join_rejects_a_broken_measurement(attempts, traces, why):
    rows, problems = bench.join(attempts, traces, controlled=True)
    assert any(why in p for p in problems)
    assert not bench.summary(rows, traces)["warm"]  # and none of its times are used


def test_a_late_answer_to_a_cancelled_search_is_matched_but_never_timed():
    late = attempt(cancelled=30.0, usable=None, mapped=None)
    rows, problems = bench.join([late], [trace()], controlled=True)
    assert problems == [] and rows[0]["outcome"] == "cancelled" and rows[0]["server"]
    assert bench.summary(rows, [trace()])["warm"] == {}


def test_a_save_repeated_by_hand_has_no_storage_time():
    done = {"pick": 100.0, "list_visible": 120.0, "save_complete": 9000.0}
    [failed], _ = bench.join([attempt(save_failed=130.0, **done)], [trace()])
    [clean], _ = bench.join([attempt(**done)], [trace()])
    assert (failed["pick_to_saved_ms"], failed["pick_to_list_ms"], failed["save_failed"]) == (None, 20.0, True)
    assert clean["pick_to_saved_ms"] == 8900.0


def test_cold_starts_errors_and_small_groups_are_kept_apart():
    rows, _ = bench.join([attempt()], [trace(cold_start=True)])
    report = bench.summary(rows, [trace(cold_start=True)])
    assert len(report["cold"]) == 1 and report["warm"] == {}
    rows, _ = bench.join([attempt()], [trace()])
    assert bench.summary(rows, [trace()])["warm"]["submit_to_usable_ms"]["exploratory"] is True


def test_an_export_keeps_only_known_fields(tmp_path):
    good = {"v": 1, "build": "0.2.6-x", "run": "abc", "attempt": 1, "stage": "decoded", "ms": 5.5, "http_status": 200, "request_id": ID,
            "query": "secret words"}
    log = tmp_path / "device.log"
    log.write_text("\n".join(["12-23 10:00:00 I ReactNativeJS: 'secret words'", f"12-23 I ReactNativeJS: {bench.MARK}{json.dumps(good)}"]), encoding="utf-8")
    assert bench.main(["export", "--log", str(log), "--out", str(tmp_path / "clean.jsonl")]) == 0
    text = (tmp_path / "clean.jsonl").read_text(encoding="utf-8")
    assert "secret" not in text and json.loads(text)["request_id"] == ID
    for change in ({"stage": "secret words"}, {"run": "secret words"}, {"source": "secret words"}, {"request_id": "secret words"}, {"ms": "secret"}):
        assert bench.read_events([json.dumps(good | change)]) == ([], 1)
    server = tmp_path / "server.jsonl"
    server.write_text(json.dumps(trace()) + "\n", encoding="utf-8")
    joined_ = ["join", "--client", str(tmp_path / "clean.jsonl"), "--server", str(server), "--out"]
    assert bench.main([*joined_, str(tmp_path / "one.json")]) == 0
    server.write_text("", encoding="utf-8")
    assert bench.main([*joined_, str(tmp_path / "two.json")]) == 1  # the trace is missing
