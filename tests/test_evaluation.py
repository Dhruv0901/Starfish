"""Special step, API side: what is captured, what never is, and that searches behave the same with it on or off. No database."""

import json
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from live_http import CODE, FakeClaude, LiveServer, allow_loopback

from shopping_assistant.errors import AppError
from shopping_assistant.evaluation import capture as capture_module
from shopping_assistant.evaluation import regression, sanitise
from shopping_assistant.evaluation.capture import OPT_IN_HEADER, Capture, Settings, make_capture, read_settings
from shopping_assistant.evaluation.contract import clean_event, clean_payload, draw
from shopping_assistant.search_cache import SearchCache

FIXTURES = Path(__file__).parent / "fixtures" / "evaluation"
SHARE = [(OPT_IN_HEADER, "v1")]
URL = "postgresql://ingest@127.0.0.1/none"


class NoSender:
    def __init__(self):
        self.closed = False

    def close(self, seconds):
        self.closed = True


def collector(mode="review", allowed=True, **options):
    capture = Capture(Settings(mode, URL, environment="test", **options), sender=NoSender())
    if allowed:
        capture.allow_content(True)
    return capture


def queued(capture, count=1):
    """The captured events, once the handler thread has finished them."""
    deadline = time.monotonic() + 5
    while len(capture.queue) < count and time.monotonic() < deadline:
        time.sleep(0.005)
    return [(json.loads(e), json.loads(s) if s else None) for _, e, s in list(capture.queue)]


@pytest.fixture
def serve(tmp_path, monkeypatch):
    allow_loopback(monkeypatch)
    servers = []

    def start(provider=None, capture=None, router=None, **options):
        servers.append(LiveServer(provider or FakeClaude(), router, tmp_path / f"{len(servers)}.jsonl", capture=capture, **options))
        return servers[-1]
    yield start
    for server in servers:
        server.close()


# --- settings ----------------------------------------------------------------------------------------------------------

def test_off_is_the_default_and_starts_nothing():
    before = threading.active_count()
    assert make_capture({}) is None and make_capture({"STARFISH_EVAL_MODE": "off"}) is None
    assert threading.active_count() == before


@pytest.mark.parametrize("change", [
    {"STARFISH_EVAL_MODE": "on"}, {"STARFISH_EVAL_INGEST_URL": ""}, {"STARFISH_EVAL_INGEST_URL": "mysql://x"},
    {"STARFISH_EVAL_QUEUE_SIZE": "0"}, {"STARFISH_EVAL_BATCH_SIZE": "many"}, {"STARFISH_EVAL_ENVIRONMENT": "a b"}])
def test_a_bad_setting_turns_collection_off_and_says_so_without_its_value(change, capsys):
    env = {"STARFISH_EVAL_MODE": "review", "STARFISH_EVAL_INGEST_URL": URL, "STARFISH_DATABASE_URL": "postgresql://catalogue"} | change
    assert read_settings(env) is None
    assert "Collection is off" in capsys.readouterr().err


@pytest.mark.parametrize("change", [{"STARFISH_EVAL_CAPTURE_RATE": "1.5"}, {"STARFISH_EVAL_CAPTURE_RATE": "nan"},
                                    {"STARFISH_EVAL_TEXT_TTL_DAYS": "15"}])
def test_a_bad_content_setting_leaves_metadata_only(change, capsys):
    settings = read_settings({"STARFISH_EVAL_MODE": "review", "STARFISH_EVAL_INGEST_URL": URL} | change)
    assert settings.mode == "metadata" and "Only metadata" in capsys.readouterr().err


# --- parity ----------------------------------------------------------------------------------------------------------------

VOLATILE = {"request_id", "timestamp_utc", "server_total_ms", "elapsed_ms", "provider_call_ms", "cold_start", "cache_lookup_ms",
            "cache_age_ms", "cache_wait_ms"}


def same(answer):
    return {k: v for k, v in answer.items() if k not in VOLATILE}


def test_answers_statuses_traces_and_calls_are_identical_in_every_mode(serve, tmp_path):
    policy = tmp_path / "policy.toml"
    policy.write_text('prompts = ["coffee"]', encoding="utf-8")
    seen = []
    for capture in (None, collector("metadata"), collector("review")):
        cache = SearchCache("model", policy_path=policy)
        provider = FakeClaude()
        server = serve(provider, capture, cache=cache)
        results = [server.ask(p, n, SHARE) for p, n in (("coffee", 2), ("coffee", 2), ("tea", 6), ("  ", 6), ("tea", 11))]
        provider.error = AppError("UPSTREAM_ERROR", "The Claude API request timed out.", True)
        results.append(server.ask("milk", 3, SHARE))
        results.append((*server.send(b'{"prompt": "x"}', code="wrong"), {}))
        results.append((*server.send(b'{"prompt": "x", "opt_in": true}', headers=SHARE), {}))
        seen.append(([(status, same(answer), same(trace)) for status, answer, trace in results], provider.calls))
        if capture:
            events = queued(capture, 8)
            assert len(events) == len({e["request_id"] for e, _ in events}) == 8
            assert [e["cache_status"] for e, _ in events[:2]] == ["miss", "hit"]
            assert [e["attempt_count"] for e, _ in events[:2]] == [1, 0]  # a reused answer is a new search and no new call
            assert events[1][0]["model_id"] is None and events[1][0]["provider_call_ms"] is None
    assert seen[0] == seen[1] == seen[2]
    assert seen[0][1] == 3


class Router:
    """A stand-in with the real router's interface."""
    def __init__(self, mode, answers):
        self.mode, self.answers = mode, answers

    def route(self, request, respond, cache=None):
        from shopping_assistant.catalogue import Routed
        from shopping_assistant.trace import trace_fields
        answer = {"interpreted_description": "Catalogue wording.", "assumptions": [], "shortfall_reason": "Only one fits.",
                  "products": [{"name": "Catalogue Item", "description": "From the catalogue.", "reason": "Named."}]}
        envelope = respond(answer) if self.answers else None
        return Routed(trace_fields(self.mode) | {"would_serve": bool(envelope), "retrieval_degraded": not envelope,
                                                 "route_reason": "exact_identity" if envelope else "database_error",
                                                 "retrieval_ms": 4.0}, envelope, set())

    def enforce(self, output, request, routed):
        return output

    def close(self):
        pass


@pytest.mark.parametrize("mode, answers, source, version, calls", [
    ("serve", True, "catalogue", "1.1", 0), ("shadow", True, "model_suggestion", "1.0", 1), ("serve", False, "model_suggestion", "1.0", 1)])
def test_the_recorded_answer_is_the_one_returned(serve, mode, answers, source, version, calls):
    capture, provider = collector(), FakeClaude()
    status, answer, _ = serve(provider, capture, Router(mode, answers)).ask("picnic", 6, SHARE)
    (event, snapshot), = queued(capture)
    assert status == 200 and provider.calls == calls
    assert (event["product_source"], event["schema_version"], event["retrieval_mode"]) == (source, version, mode)
    assert event["would_serve"] is answers and event["retrieval_degraded"] is not answers
    assert snapshot["products"] == answer["data"]["products"] and snapshot["shortfall_reason"] == answer["data"]["shortfall_reason"]


# --- consent -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("headers", [[], [(OPT_IN_HEADER, "v0")], [(OPT_IN_HEADER, "V1")], [(OPT_IN_HEADER, "")], [(OPT_IN_HEADER, "true")],
                                     [(OPT_IN_HEADER, "v1"), (OPT_IN_HEADER, "v1")], [(OPT_IN_HEADER, "v1, v1")]])
def test_anything_but_one_current_signal_means_no_text(serve, headers):
    capture = collector()
    assert serve(capture=capture).ask("secret shopping", 2, headers)[0] == 200
    (event, snapshot), = queued(capture)
    assert snapshot is None and event["content"] == "not_shared" and not event["opted_in"]
    assert "secret shopping" not in json.dumps(event)


def test_rejected_failed_and_refused_requests_never_leave_text(serve):
    capture, provider = collector(), FakeClaude(stop_reason="refusal")
    server = serve(provider, capture, searches_per_minute=3)
    server.ask("marker-refused", 2, SHARE)
    server.ask_body(b'{"prompt": "marker-invalid", "extra": 1}', SHARE)
    server.send(b'{"prompt": "marker-code"}', code="no", headers=SHARE)
    queued(capture, 3)  # its trace is written before the next search counts lines
    provider.stop_reason, provider.text = "end_turn", "{not json marker-output"
    server.ask("marker-badjson", 2, SHARE)
    server.ask("marker-limited", 2, SHARE)
    events = queued(capture, 5)
    assert [e["error_code"] for e, _ in events] == ["MODEL_REFUSAL", "INVALID_INPUT", "UNAUTHORIZED", "INVALID_MODEL_OUTPUT", "RATE_LIMITED"]
    assert all(s is None and e["content"] == "not_eligible" for e, s in events) and "marker" not in json.dumps(events)


def test_a_disconnected_search_keeps_no_text():
    capture = collector()
    watch = capture_module.Watch(capture, ["v1"])
    watch.accepted("a", {"prompt": "left early", "top_n": 1})
    data = {"product_source": "model_suggestion"}
    capture.finished(watch, 200, {"data": data, "error": None}, meta() | {"http_write_ok": False})
    (event, snapshot), = queued(capture)
    assert snapshot is None and event["content"] == "not_eligible" and event["http_write_ok"] is False and watch.request is None


def test_a_shared_provider_call_keeps_each_callers_own_choice(serve, tmp_path):
    policy = tmp_path / "policy.toml"
    policy.write_text('prompts = ["coffee"]', encoding="utf-8")
    provider, capture = FakeClaude(), collector()
    answer, gate = provider.generate, threading.Event()
    provider.generate = lambda *a: (gate.wait(5), answer(*a))[1]
    server = serve(provider, capture, cache=SearchCache("model", policy_path=policy))
    replies, threads = {}, []
    for name, headers in (("leader", []), ("sharing", SHARE), ("private", [])):
        threads.append(threading.Thread(target=lambda n=name, h=headers: replies.update(
            {n: server.send(b'{"prompt": "coffee", "top_n": 2}', headers=h)[1]["request_id"]})))
        threads[-1].start()
        time.sleep(0.15)
    gate.set()
    [t.join(10) for t in threads]
    events = {e["request_id"]: (e, s) for e, s in queued(capture, 3)}
    assert provider.calls == 1 and events[replies["sharing"]][0]["cache_status"] == "coalesced"
    assert events[replies["sharing"]][1]["prompt"] == "coffee"
    assert events[replies["leader"]][1] is None and events[replies["private"]][1] is None


def test_the_signal_reaches_no_trace_cache_key_or_provider(serve, tmp_path):
    provider, capture = FakeClaude(), collector()
    server = serve(provider, capture)
    _, _, trace = server.ask("bread", 2, SHARE)
    assert "opt" not in json.dumps(trace).lower() and "bread" not in json.dumps(trace)
    assert provider.payloads == [{"prompt": "bread", "top_n": 2}]


def test_sampling_and_the_kill_switch_are_told_apart(serve):
    for capture, content in ((collector(capture_rate=0.0), "outside_sample"), (collector(allowed=False), "policy_off"),
                             (collector("metadata"), "metadata_mode")):
        serve(capture=capture).ask("eggs", 2, SHARE)
        (event, snapshot), = queued(capture)
        assert event["content"] == content and snapshot is None
    capture = collector()
    serve(capture=capture).ask("eggs", 2, SHARE)
    assert queued(capture)[0][1]
    capture.allow_content(False)  # what waits in the queue goes too
    assert queued(capture)[0][1] is None and queued(capture)[0][0]["content"] == "policy_off"


# --- failure ------------------------------------------------------------------------------------------------------------------

def meta():
    return {"request_id": "0b7a2f0e-8f1c-4a44-9a51-3a4f1f6b1c01", "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "http_write_ok": True, "status": "ok"}


def test_a_full_queue_drops_and_counts_and_the_search_still_works(serve):
    capture = collector(queue_size=2)
    server, provider = serve(capture=capture), None
    assert [server.ask("eggs", 2, SHARE)[0] for _ in range(4)] == [200] * 4
    deadline = time.monotonic() + 5
    while capture.counts["dropped_queue_full"] < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(capture.queue) == 2 and capture.health()["dropped_queue_full"] == 2 and provider is None


@pytest.mark.parametrize("fault, content", [(RuntimeError("private words"), "sanitiser_error"), (TimeoutError(), "sanitiser_error"),
                                            (sanitise.Suppressed(), "suppressed")])
def test_a_failing_sanitiser_keeps_metadata_only(serve, monkeypatch, capsys, fault, content):
    def broken(*_):
        raise fault
    monkeypatch.setattr(capture_module, "sanitise", broken)
    capture = collector()
    assert serve(capture=capture).ask("eggs", 2, SHARE)[0] == 200
    (event, snapshot), = queued(capture)
    assert event["content"] == content and snapshot is None and "private words" not in str(capsys.readouterr())


def test_a_broken_projection_never_reaches_the_shopper(serve, monkeypatch):
    monkeypatch.setattr(capture_module, "clean_event", lambda raw: 1 / 0)
    capture = collector()
    server = serve(capture=capture)
    assert server.ask("eggs", 2, SHARE)[0] == 200 and server.ask("eggs", 2, SHARE)[0] == 200
    assert not capture.queue


# --- redaction ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, kind", [
    ("milk, email me at zed.q@example.com", "email"), ("call 0412 345 678 about bread", "number"), ("card 4111 1111 1111 1111", "number"),
    ("ring +61 (2) 9876-5432", "number"), ("४११११११११११११११", "number"), ("０４１２３４５６７８ eggs", "number"), ("04\u200b12345678 eggs", "number"),
    ("password: hunter2!", "secret"), ("my key sk-test-abcdefghij1234567890", "secret"), ("tester code is AB12cd", "secret"),
    ("leave at 12 Smith Street Richmond", "address"), ("unit 4/19 Ocean View Rd", "address"), ("PO Box 1234", "address"), ("Carlton VIC 3053", "address"),
    ("my name is Zebulon Quark and I want tea", "name"), ("मेरा नाम ज़ेड है, चाय", "name"), ("see https://example.com/me?id=5", "link"),
    ("from 192.168.10.44", "ip_address"), ("medicare number 2123 45670", "number"), ("passport PA12345", "identifier"), ("born on 12/03/1980", "date")])
def test_personal_details_are_removed(text, kind):
    counts = {}
    clean = sanitise.redact(text, counts)
    assert counts.get(kind) and f"[{kind}]" in clean, (clean, counts)
    for secret in ("zed.q", "0412", "4111", "9876", "hunter2", "abcdefghij", "AB12", "Smith", "Ocean", "1234", "3053", "Zebulon", "ज़ेड", "id=5", "45670", "12345", "1980"):
        assert secret not in clean


@pytest.mark.parametrize("text", [
    "Tim Tam Double Coat 200 g, no caramel", "rice 1.2 kg", "milk 2 L", "less salt", "24 cans Dr Pepper", "6 x 250 ml juice boxes", "2 blocks of Rocky Road",
    "1 L milk close to expiry", "St Agnes 700 ml", "मुझे बिना चीनी वाली चाय चाहिए", "gluten free, lactose free doodh, 1 litre", "chai bina cheeni wali 500g",
    "Uncle Tobys Traditional Rolled Oats", "½ cup crème fraîche", "无糖 茶 200 克", "sugar ki jagah honey", "7 Up 1.25 L", "Vitamin B12 tablets 100 pack",
    "Sunflower oil 2 L", "pass me the milk", "password book A5", "silicone rolling pin", "Secret deodorant 73 g", "passionfruit, pineapple"])
def test_product_words_are_left_exactly_as_typed(text):
    counts = {}
    assert sanitise.redact(text, counts) == text and not counts
    assert sanitise.sanitise({"prompt": text, "top_n": 1}, DATA)["prompt"] == text


DATA = {"interpreted_description": "Food.", "assumptions": [], "products": [], "shortfall_reason": None}


@pytest.mark.parametrize("prompt", ["snacks, I have diabetes", "for my son's peanut allergy", "मुझे मधुमेह है", "pregnant wife wants pickles", "low salt for blood pressure"])
def test_health_disclosures_drop_the_whole_snapshot(prompt):
    with pytest.raises(sanitise.Suppressed):
        sanitise.sanitise({"prompt": prompt, "top_n": 1}, DATA)


def test_output_that_repeats_personal_details_is_redacted_or_dropped():
    echo = {**DATA, "interpreted_description": "For zed@example.com.", "assumptions": ["Call 0412345678."], "shortfall_reason": "Ask zed@example.com",
            "products": [{"rank": 1, "name": "Tea zed@example.com", "description": "at 9 Smith St", "reason": "password: hunter2!"}]}
    out = json.dumps(sanitise.sanitise({"prompt": "tea", "top_n": 6}, echo))
    assert not [s for s in ("zed", "0412", "Smith", "hunter2") if s in out]
    with pytest.raises(sanitise.Suppressed):
        sanitise.sanitise({"prompt": "tea", "top_n": 6}, {**DATA, "interpreted_description": "The shopper has diabetes."})
    kept = {**DATA, "products": [{"rank": 1, "name": "Glucose tablets", "description": "Often bought by diabetics.", "reason": "Fits."}]}
    assert sanitise.sanitise({"prompt": "glucose", "top_n": 6}, kept)["products"][0]["description"] == "Often bought by diabetics."


@pytest.mark.parametrize("text, gone", [
    ("Please get milk, my password is sunflower", "sunflower"), ("Tester code: ORCHID", "orchid"), ("API key=violet", "violet"),
    ('My passphrase is "blue garden gate"', "blue garden gate"), ("My passphrase is “blue garden gate”. Get milk", "blue garden gate"),
    ("PASSWORD : 'sunflower'", "sunflower"), ("my access-token = violet", "violet"), ("access_token: violet", "violet"), ('{"password": "violet"}', "violet"),
    ("password for the online shop is sunflower", "sunflower"), ("ｐａｓｓｗｏｒｄ： sunflower", "sunflower"), ("pass\u200bword: sunflower", "sunflower"),
    ("X-Starfish-Tester-Code: orchid\nmilk 2 L", "orchid"), ("my pin: violet", "violet"), ("password is zed@example.com", "zed"), ("password is [blue]", "blue")])
def test_a_declared_credential_of_letters_alone_is_removed(text, gone):
    counts = {}
    clean = sanitise.redact(text, counts)
    assert counts.get("secret") == 1 and "[secret]" in clean, clean
    assert not [word for word in gone.split() if word in clean.casefold()]


@pytest.mark.parametrize("text", [
    "my passphrase is blue garden gate", "my password is sunflower and get milk", "my password is sunflower, get milk", "password hunter2 gate",
    'my passphrase is "blue garden gate', "my passphrase is 'it's a blue gate'", "my password sunflower", "sunflower is my password", "use violet as the API key",
    "mera password sunflower hai", "sunflower mera password hai", "password is sunflower. Get sunflower oil", "password: " + "a" * 300])
def test_a_credential_without_a_clear_end_drops_the_text(text):
    with pytest.raises(sanitise.Suppressed):
        sanitise.redact(text, {})


@pytest.mark.parametrize("quotes", ['""', "''", "“”", "‘’", "``"])
@pytest.mark.parametrize("break_", ["\n", "\r\n", "\r", "\u2028", "\u2029"])
def test_multiline_credential_never_falls_back_to_a_bare_word(quotes, break_):
    phrase = f"my passphrase is {quotes[0]}blue{break_}garden gate{quotes[1]}"
    with pytest.raises(sanitise.Suppressed):
        sanitise.redact(phrase, {})
    with pytest.raises(sanitise.Suppressed):
        sanitise.sanitise({"prompt": phrase, "top_n": 1}, DATA)
    # A disclosure in an answer must suppress an otherwise harmless input too.
    product = {"rank": 1, "name": "Tea", "description": "Green tea.", "reason": phrase}
    with pytest.raises(sanitise.Suppressed):
        sanitise.sanitise({"prompt": "tea", "top_n": 1}, {**DATA, "products": [product]})


@pytest.mark.parametrize("value", ['"blue', "'blue\ngarden", '“blue”suffix', '`blue\ngarden`', '＂blue\ngarden＂'])
def test_ambiguous_quoted_credential_drops_the_snapshot(value):
    with pytest.raises(sanitise.Suppressed):
        sanitise.redact("access token: " + value, {})


@pytest.mark.parametrize("value", ["«blue\ngarden»", "„blue\ngarden“", "”blue\ngarden”", "「blue\ngarden」", "′blue\ngarden′", '("blue\ngarden")', '*"blue\ngarden"*', '\\"blue\ngarden\\"'])
def test_any_other_quote_mark_drops_the_snapshot_too(value):
    with pytest.raises(sanitise.Suppressed):
        sanitise.redact("access token: " + value, {})


@pytest.mark.parametrize("quotes", ['""', "''", "“”", "‘’", "``"])
def test_complete_quoted_credential_can_be_followed_by_a_shopping_list(quotes):
    prompt = f"password: {quotes[0]}blue garden gate{quotes[1]}\nmilk 2 L"
    assert sanitise.redact(prompt, {}) == "[secret]\nmilk 2 L"
    assert sanitise.redact("milk 2 L\nbread", {}) == "milk 2 L\nbread"


def test_multiline_credential_keeps_only_metadata_after_http_response(serve, capsys):
    capture, provider = collector(), FakeClaude()
    server = serve(provider, capture)
    prompt = 'Get milk, my passphrase is "blue\r\ngarden gate"'
    status, shared, trace = server.ask(prompt, 1, SHARE)
    (event, snapshot), = queued(capture)
    assert (status, event["content"], snapshot) == (200, "suppressed", None)
    assert event["request_id"] == shared["request_id"] == trace["request_id"]
    assert provider.calls == 1
    recorded = (json.dumps([event, snapshot, trace]) + str(capsys.readouterr())).casefold()
    assert all(word not in recorded for word in ("blue", "garden", "gate"))
    _, private, _ = server.ask(prompt, 1)
    assert same(shared) == same(private)
    _, (private_event, private_snapshot) = queued(capture, 2)
    assert (private_event["content"], private_snapshot, provider.calls) == ("not_shared", None, 2)


@pytest.mark.parametrize("field", ["interpreted_description", "assumptions", "shortfall_reason", "name", "description", "reason"])
@pytest.mark.parametrize("said, echo", [("my password is sunflower", "Chosen for SUNFLOWER."), ("my password is sunflower", "sun-flower"),
                                        ('passphrase: "blue garden gate"', "A garden item."), ("tester code: अनार", "अनार juice")])
def test_an_answer_that_repeats_only_the_value_drops_the_snapshot(field, said, echo):
    product = {"rank": 1, "name": "Milk", "description": "2 L.", "reason": "It fits."}
    answer = {**DATA, "products": [product | {field: echo}] if field in product else [product]}
    if field not in product:
        answer[field] = [echo] if field == "assumptions" else echo
    with pytest.raises(sanitise.Suppressed):
        sanitise.sanitise({"prompt": said, "top_n": 1}, answer)
    assert sanitise.sanitise({"prompt": "milk", "top_n": 1}, answer)  # nothing is remembered from the request before


def test_a_credential_in_a_real_search_reaches_neither_the_queue_nor_the_logs(serve, capsys):
    def answers(prompt, reason, headers):
        provider, capture = FakeClaude([{"name": "Full Cream Milk", "description": "Fresh milk, 2 L.", "reason": reason}]), collector()
        status, answer, trace = serve(provider, capture).ask(prompt, 1, headers)
        (event, snapshot), = queued(capture)
        assert status == 200 and "sunflower" not in (json.dumps([event, snapshot, trace]) + str(capsys.readouterr())).casefold()
        return answer["data"], event["content"], snapshot

    prompt = "Please get milk, my password is sunflower"
    shared, content, snapshot = answers(prompt, "It fits.", SHARE)
    assert content == "captured" and snapshot["prompt"] == "Please get milk, my [secret]" and snapshot["sanitiser_version"] == "sanitiser-v3"
    assert shared == answers(prompt, "It fits.", [])[0]
    repeated, content, snapshot = answers(prompt, "Matches sunflower.", SHARE)
    assert (content, snapshot) == ("suppressed", None) and repeated["products"][0]["reason"] == "Matches sunflower."


@pytest.mark.parametrize("hostile", ["1 " * 1000, "a@" * 1000, "12 " + "Aa " * 660, "a-" * 1000, "(" * 2000, "é" * 2000, "1a" * 1000, "password for a a a a " * 90,
                                     "my pin my pass " * 130, "password=a.\n" * 160, "password '" * 200])
def test_hostile_text_cannot_hold_the_thread(hostile):
    started = time.perf_counter()
    try:
        sanitise.sanitise({"prompt": hostile[:2000], "top_n": 1}, DATA)
    except (sanitise.Suppressed, TimeoutError):
        pass
    assert time.perf_counter() - started < 0.5


# --- contract -------------------------------------------------------------------------------------------------------------------

def test_shared_fixtures_are_what_the_producer_makes():
    fixtures = json.loads((FIXTURES / "events.json").read_text(encoding="utf-8"))
    assert clean_event(fixtures["shared"]["event"]) == fixtures["shared"]["event"]
    assert clean_payload(fixtures["shared"]["payload"]) == fixtures["shared"]["payload"]
    assert clean_event(fixtures["metadata_only"]["event"])["error_code"] == "UPSTREAM_ERROR"


def test_unknown_fields_and_codes_never_get_through():
    event = json.loads((FIXTURES / "events.json").read_text(encoding="utf-8"))["shared"]["event"]
    out = clean_event(event | {"prompt": "words", "route_reason": "secret words", "model_id": "two words", "server_total_ms": -1, "attempt_count": True})
    assert "words" not in json.dumps(out) and out["route_reason"] == "other"
    assert out["model_id"] is out["server_total_ms"] is out["attempt_count"] is None
    for broken in ({"request_id": "x"}, {"contract": "v9"}, {"occurred_at": "2026-12-01T00:00:00"}, {"environment": None}):
        with pytest.raises(ValueError):
            clean_event(event | broken)


def test_draws_are_stable_uniform_and_independent():
    import uuid
    ids = [str(uuid.UUID(int=i * 7919, version=4)) for i in range(20_000)]
    a, b = [draw("capture", "v1", i) for i in ids], [draw("baseline", "baseline-v1", i) for i in ids]
    assert a == [draw("capture", "v1", i) for i in ids] and all(0 <= x < 1 for x in a)
    assert abs(sum(x < 0.3 for x in a) / len(a) - 0.3) < 0.015
    assert abs(sum(y < 0.5 for x, y in zip(a, b) if x < 0.3) / sum(x < 0.3 for x in a) - 0.5) < 0.03


# --- regression cases -------------------------------------------------------------------------------------------------------------

def test_the_evaluator_fails_the_bad_answer_and_passes_the_corrected_one():
    case = regression.clean(json.loads((FIXTURES / "regression-caramel.json").read_text(encoding="utf-8")))
    assert regression.failures(case, case["answers"]["known_bad"]) == [
        "rank 1 has a prohibited attribute: caramel", "the first acceptable product is at rank 2, not in the first 1"]
    assert regression.failures(case, case["answers"]["corrected"]) == []
    assert regression.failures(case, []) == ["nothing was returned"]


@pytest.mark.parametrize("change, message", [
    (lambda c: c["answers"].update(known_bad=c["answers"]["corrected"]), "known_bad"), (lambda c: c["answers"].update(corrected=[]), "corrected"),
    (lambda c: c.update(reviewer="dana"), "fixture"), (lambda c: c["input"].update(top_n=0), "top_n"), (lambda c: c["expect"].pop("prohibited"), "prohibited")])
def test_a_case_that_proves_nothing_is_refused(change, message):
    case = json.loads((FIXTURES / "regression-caramel.json").read_text(encoding="utf-8"))
    change(case)
    with pytest.raises(ValueError, match=message):
        regression.clean(case)


def test_the_runner_exits_by_what_the_answers_do():
    import subprocess
    runner = [sys.executable, Path(__file__).parents[1] / "Scripts" / "eval_bench.py", "regressions", FIXTURES / "regression-caramel.json"]
    wanted = {"check": 0, "known_bad": 1, "corrected": 0, "constraints": 0}
    running = {a: subprocess.Popen([*runner, "--answers", a], stdout=subprocess.DEVNULL) for a in wanted}  # each spends seconds importing
    assert {a: p.wait(timeout=60) for a, p in running.items()} == wanted


@pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
def test_the_apps_own_search_code_shares_only_when_asked(serve):
    sys.path.insert(0, str(Path(__file__).parents[1] / "Scripts"))
    import e2e_bench
    capture = collector()
    server = serve(capture=capture)
    with e2e_bench.driver(f"http://127.0.0.1:{server.server.server_address[1]}") as app:
        for share in (True, False):
            assert app.ask({"query": "secret shopping", "code": CODE, "share": share})["result"]["ok"]
    assert [(e["opted_in"], s is not None) for e, s in queued(capture, 2)] == [(True, True), (False, False)]
