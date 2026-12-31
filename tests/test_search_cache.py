"""Step 3.4 through the real live HTTP handler, offline and on requirements.txt alone.

The cache, routing, wording and validation are real. Claude, SQL rows and the encoder are faked, clocks are stepped by
hand and every overlap is arranged with events. tests/test_search_cache_db.py repeats the database cases on PostgreSQL.
"""

import copy
import json
<<<<<<< HEAD
import os
import re
import subprocess
import sys
=======
import re
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
import threading
from types import SimpleNamespace

import pytest

from live_http import FakeClaude, LiveServer, allow_loopback, names
from shopping_assistant import ROOT, catalogue, harness, retrieval, retrieval_au, server as server_module
from shopping_assistant.errors import AppError
from shopping_assistant.provider import CannedMockProvider
from shopping_assistant.retrieval_au_query import Index
from shopping_assistant.routing import _ALLERGY, _DIET
from shopping_assistant.search_cache import POLICY_PATH, Entry, SearchCache, encode, load_policy, make_cache
from shopping_assistant.trace import reused_model_answer
from shopping_assistant.validation import normalize_request
from test_routing import CARAMEL, DOUBLE, INDEX, MULTIGRAIN, ORIGINAL, WEETBIX, FakeConn, item, no_model, start  # noqa: F401

EXACT = "Tim Tam Double Coat 200g"
PROVIDER_FIELDS = ("model_id", "provider_request_id", "provider_call_ms", "input_tokens", "output_tokens")
SIX = [item(f"Product {n}") for n in range(6)]


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Db:
    """One fake database. Every connection reads its current state, as separate PostgreSQL readers would."""

    def __init__(self):
        self.ready, self.generation, self.namespace, self.index = True, 1, "db-a", INDEX
        self.searches = self.checks = 0
        self.before = self.on_search = lambda: None

    def connect(self):
        return Conn(self)

    def commit(self, index=None):
        self.generation, self.index = self.generation + 1, index or self.index


class Conn(FakeConn):
    def __init__(self, db):
        super().__init__(before=lambda: db.before())
        self.db = db

    def execute(self, sql, params=None):
        db = self.db
        if sql == catalogue._STATE_SQL:
            self.before()
            db.checks += 1
            row = (db.ready, db.generation, db.namespace)
            return SimpleNamespace(fetchone=lambda: row)
        if sql == "SELECT generation FROM au_index_state":
            self._starfish_au = (db.generation, db.index)
            return SimpleNamespace(fetchone=lambda: (db.generation,))
        if sql == retrieval._KEYWORD_SQL:
            db.searches += 1
            db.on_search()
        return super().execute(sql, params)


class GatedClaude(FakeClaude):
    """Holds each call until its prompt's gate opens."""

    def __init__(self, *args, held=("milk",), **kwargs):
        super().__init__(*args, **kwargs)
        self.gates, self.entered = {p: threading.Event() for p in held}, threading.Semaphore(0)

    def generate(self, system_prompt, user_payload, output_schema):
        gate = self.gates.get(json.loads(user_payload)["request"]["prompt"])
        self.entered.release()
        assert gate is None or gate.wait(10)
        return super().generate(system_prompt, user_payload, output_schema)


def joins(cache):
    """A semaphore released each time a request has read the cache, joined a call or started one."""
    seen, join = threading.Semaphore(0), cache._join

    def counted(*args, **kwargs):
        try:
            return join(*args, **kwargs)
        finally:
            seen.release()
    cache._join = counted
    return seen


def take(semaphore, count):
    for _ in range(count):
        assert semaphore.acquire(timeout=10)


class Shoppers:
    """Requests in flight at the same time. results() joins them and waits for their own traces."""

    def __init__(self, server):
        self.server, self.threads, self.answers = server, [], []

    def ask(self, prompt, count=1, top_n=6):
        body = json.dumps({"prompt": prompt, "top_n": top_n}).encode()
        for _ in range(count):
            t = threading.Thread(target=lambda: self.answers.append(self.server.send(body)))
            t.start()
            self.threads.append(t)

    def results(self):
        for t in self.threads:
            t.join(15)
            assert not t.is_alive()
        request_ids = {envelope["request_id"] for _, envelope in self.answers}
        assert len(request_ids) == len(self.threads)
        records = self.server.wait_for_traces(len(request_ids), request_ids=request_ids)
        assert len(records) == len(request_ids) and {r["request_id"] for r in records} == request_ids
        return self.answers, records


def cache_of(trace):
    return trace["cache_status"], trace["cache_kind"], trace["cache_reason"]


def same(a, b):
    return a["data"] == b["data"] and a["schema_version"] == b["schema_version"] and a["request_id"] != b["request_id"]


# --- section 1: what success means ----------------------------------------------------------------------------------

def test_off_repeats_reuse_one_claude_answer(start):
    server = start("off", cache=SearchCache("model"))
    _, first, miss = server.ask("printer paper")
    _, second, hit = server.ask("printer paper")
    assert server.provider.calls == 1 and same(first, second) and len(server.traces()) == 2
    assert cache_of(miss) == ("miss", "model", None) and miss["cache_stored"] is True and miss["attempt_count"] == 1
    assert cache_of(hit) == ("hit", "model", None) and hit["cache_stored"] is None and hit["attempt_count"] == 0
    assert all(hit[k] is None for k in PROVIDER_FIELDS) and miss["model_id"] == "fake-model"
    assert hit["answer_source"] == second["data"]["product_source"] == "model_suggestion"
    assert hit["cache_age_ms"] >= 0 and hit["cache_lookup_ms"] >= 0 and hit["cache_wait_ms"] is None
    assert reused_model_answer(hit) and not reused_model_answer(miss)


@pytest.mark.parametrize("cache_mode", ["catalogue", "both"])
def test_serve_repeats_skip_the_search_but_check_the_database(start, cache_mode):
    db = Db()
    server = start(connect=db.connect, cache=SearchCache(cache_mode))
    _, first, miss = server.ask(EXACT)
    assert (db.searches, db.checks) == (1, 2)  # before the search, and again before its result counts
    _, second, hit = server.ask(EXACT)
    assert (db.searches, db.checks) == (1, 3) and server.provider.calls == 0
    assert same(first, second) and names(second) == [DOUBLE] and second["schema_version"] == "1.1"
    assert cache_of(miss) == ("miss", "catalogue", None) and miss["cache_stored"] is True
    assert cache_of(hit) == ("hit", "catalogue", None) and hit["answer_source"] == "catalogue"
    assert {k: hit[k] for k in ("route_reason", "engine_route", "retrieval_status", "would_serve", "retrieval_degraded")} \
        == {k: miss[k] for k in ("route_reason", "engine_route", "retrieval_status", "would_serve", "retrieval_degraded")}
    assert hit["sql_ms"] is not None and hit["encode_ms"] is None and hit["fusion_ms"] is None
    assert not reused_model_answer(hit)


def test_a_commit_is_seen_by_the_next_request_and_a_rollback_is_not(start):
    db, clock = Db(), Clock()
    server = start(connect=db.connect, cache=SearchCache("both", clock=clock))
    server.ask(EXACT)
    clock.now += 0.001  # almost the whole lifetime is left
    batch = copy.deepcopy(retrieval_au.load_batch())
    next(p for p in batch if p["name"] == DOUBLE)["name"] = "Arnott's Tim Tam Double Coat Renamed"
    renamed = Index(batch, retrieval.load_catalogue())
    assert server.ask(EXACT)[2]["cache_status"] == "hit"  # uncommitted, so no reader sees a new generation
    db.commit(renamed)
    _, envelope, trace = server.ask(EXACT)
    assert names(envelope) == ["Arnott's Tim Tam Double Coat Renamed"] and trace["cache_status"] == "miss"


# --- gates ----------------------------------------------------------------------------------------------------------

def test_no_rejected_request_reads_or_seeds_the_cache(start):
    cache = SearchCache("model")
    server = start("off", cache=cache)
    server.ask("milk", 5)
    server.ask("bread", 5)
    order, stats = list(cache.entries), dict(cache.stats)  # milk is the least recently used, and must stay so
    good = b'{"prompt": "milk"}'
    for body, code, status in [
        (good, "wrong", 401), (good, None, 401), (b'{"prompt": "milk", "prompt": "milk"}', "tester-code", 400),
        (b'{"prompt": "milk", "x": 1}', "tester-code", 400), (b'{"prompt": "  "}', "tester-code", 400),
        (b'{"prompt": "milk", "top_n": 0}', "tester-code", 400), (b'{"prompt": "milk", "top_n": 5.0}', "tester-code", 400),
        (b'{"prompt": "milk' + b" " * 17000 + b'"}', "tester-code", 400), (b"milk", "tester-code", 400)]:
        assert server.send(body, code=code)[0] == status
    assert server.send(b"", method="GET", path="/healthz")[0] == 200
    records = server.wait_for_traces(11)[2:]
    assert len(records) == 9 and {cache_of(r) for r in records} == {("bypass", None, "rejected")}
    assert list(cache.entries) == order and cache.stats == stats and server.provider.calls == 2
    assert server.ask("milk", 5)[2]["cache_status"] == "hit"


def test_a_hit_still_costs_a_rate_limit_token(start):
    server = start("off", cache=SearchCache("model"), searches_per_minute=2)
    assert [server.ask("milk")[0] for _ in range(3)] == [200, 200, 429] and server.provider.calls == 1


def test_mock_mode_and_the_command_line_never_touch_the_cache(tmp_path, monkeypatch):
    allow_loopback(monkeypatch)
    cache, trace_path = SearchCache("both"), tmp_path / "t.jsonl"
    cache._join = cache.key = None  # any use at all would fail
    request = json.loads((ROOT / "examples" / "request.json").read_text(encoding="utf-8"))
    http = server_module.BoundedThreadingHTTPServer(("127.0.0.1", 0), server_module.make_handler(
        CannedMockProvider(), "mock", trace_path, cache=cache))
    http.daemon_threads = False  # server_close must wait for the handler's post-response trace
    threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
    try:
        assert LiveServer.send(SimpleNamespace(server=http), json.dumps(request).encode())[0] == 200
    finally:
        http.shutdown()
        http.server_close()
    harness.run(request, CannedMockProvider(), "mock", trace_path=trace_path)
    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2 and not [k for r in records for k in r if k.startswith("cache")] and not cache.entries


# --- keys -----------------------------------------------------------------------------------------------------------

def test_only_what_normalisation_ignores_is_shared(start):
    cache = SearchCache("model")
    server = start("off", provider=FakeClaude(SIX), cache=cache)
    for body in (b'{"prompt": "milk"}', b'{"top_n": 5, "prompt": "  milk\\n"}', b'{"prompt": "milk", "top_n": 5}'):
        assert server.ask_body(body)[1]["data"]["returned_n"] == 5
    assert server.provider.calls == 1
    for top_n in (1, 6, 10):  # a longer or shorter list is a different request, never a slice of another
        for _ in range(2):
            assert server.ask("milk", top_n)[1]["data"]["returned_n"] == min(top_n, 6)
    assert server.provider.calls == 4


def test_no_two_different_requests_share_a_key():
    cache = SearchCache("both")
    prompts = ["milk", "Milk", "milk ", "mi lk", "mi  lk", "milk.", "milk 1L", "milk 1 L", "milk 1000ml", "2 milk", "no milk",
               "cafe\u0301", "caf\u00e9", "ｍilk", "milk\u00a0", "milk\u200b", '["milk",5]', "milk,5", "\ud800"]
    keys = [cache.key(kind, {"prompt": p, "top_n": n}, *extra) for kind in ("model", "catalogue") for p in prompts
            for n in (1, 5, 6, 10) for extra in ((), (None,), ("a", "b"), ("ab",), ("a", 1), ("a", "1"))]
    assert len(set(keys)) == len(keys)
    assert cache.key("model", {"top_n": 5, "prompt": "milk"}) == cache.key("model", normalize_request({"prompt": " milk "}))
    assert SearchCache("both").key("model", {"prompt": "milk", "top_n": 5}) != cache.key("model", {"prompt": "milk", "top_n": 5})


WEETBIX_CASES = {"Weet-Bix 575g": ([WEETBIX, MULTIGRAIN], "575 g"), "Weet-Bix 1.2 kg": ([WEETBIX], "1.2 kg"),
                 "Weet-Bix not 575g": ([WEETBIX], "1.2 kg"), "Weet-Bix not multigrain in a 575g pack": ([WEETBIX], "575 g")}


def test_prompts_that_parse_alike_never_answer_for_each_other(start):
    db = Db()
    claude = [item(WEETBIX, "Original cereal, 575 g pack."), item(CARAMEL, "Caramel biscuits.")]
    cached = start(connect=db.connect, provider=FakeClaude(claude), cache=SearchCache("both"))
    plain = start(provider=FakeClaude(claude))
    tim_tams = ["Tim Tams without caramel", "Tim Tams -caramel", "Tim Tams caramel"]
    prompts = [*WEETBIX_CASES, *tim_tams]
    for prompt in prompts * 2 + prompts[::-1] * 2:
        _, envelope, _ = cached.ask(prompt)
        assert same(envelope, plain.ask(prompt)[1]), prompt
        if prompt in WEETBIX_CASES:
            expected, pack = WEETBIX_CASES[prompt]
            assert names(envelope) == expected and all(pack in p["description"] for p in envelope["data"]["products"])
    assert set(names(cached.ask(tim_tams[0])[1])) == {ORIGINAL, DOUBLE}
    assert CARAMEL not in names(cached.ask(tim_tams[1])[1])


# --- what may be shared ---------------------------------------------------------------------------------------------

def test_the_policy_is_reviewed_exact_and_impersonal():
    prompts, _ = load_policy()
    assert {"milk", "Bananas", "printer paper", EXACT} <= prompts and len(prompts) <= 100
    personal = re.compile(r"\b(?:i|i'm|me|my|we|our|for|kids?|baby|child|husband|wife|son|daughter|cheap|budget)\b", re.I)
    for prompt in prompts:
        assert not (_DIET.search(prompt.lower()) or _ALLERGY.search(prompt.lower()) or personal.search(prompt)), prompt
        assert normalize_request({"prompt": prompt})["prompt"] == prompt


@pytest.mark.parametrize("prompt", ["milk for my son", "milk please", "MILK", "oat milk", "zebra marmalade for Kim, allergic to nuts"])
def test_anything_off_the_list_is_never_stored_or_shared(start, prompt):
    cache = SearchCache("both")
    server = start("off", cache=cache)
    server.ask("milk")
    for _ in range(2):
        assert cache_of(server.ask(prompt)[2]) == ("bypass", "model", "ineligible")
    assert server.provider.calls == 3 and len(cache.entries) == 1 and not cache.flights
    assert "zebra" not in repr(vars(cache)) and "zebra" not in json.dumps(server.traces())


@pytest.mark.parametrize("prompt, stored", [
    (EXACT, True), ("Tim Tams without caramel", True), ("Weet-Bix 1.2 kg", True), ("gluten free Vegemite 235g", False)])
def test_a_dietary_catalogue_answer_is_not_reused(start, prompt, stored):
    db, cache = Db(), SearchCache("catalogue")
    server = start(connect=db.connect, cache=cache)
    traces = [server.ask(prompt)[2] for _ in range(2)]
    assert all(t["answer_source"] == "catalogue" for t in traces) and server.provider.calls == 0
    assert db.searches == (1 if stored else 2) and len(cache.entries) == stored
    assert stored or cache_of(traces[1]) == ("miss", "catalogue", "ineligible")


@pytest.mark.parametrize("contents", [
    None, 'prompts = ["milk", " milk"]', 'prompts = "milk"', 'prompts = { milk = false }',
], ids=["missing", "untrimmed", "string", "table"])
def test_a_missing_or_broken_policy_only_stops_model_reuse(start, tmp_path, capsys, contents):
    path = tmp_path / "policy.toml"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    db, cache = Db(), SearchCache("both", policy_path=path)
    assert "model reuse is off" in capsys.readouterr().err
    assert not cache.prompts
    server = start(connect=db.connect, cache=cache)
    assert [server.ask("milk")[2]["cache_reason"] for _ in range(2)] == ["policy_unavailable"] * 2
    server.ask(EXACT)
    assert server.ask(EXACT)[2]["cache_status"] == "hit" and server.provider.calls == 2


# --- fallback protection --------------------------------------------------------------------------------------------

def test_an_answer_changed_by_the_constraint_checks_is_not_stored(start):
    cache = SearchCache("both")
    paper = [item("Viva Paper Towel White", "Paper towel rolls for spills."), item("Reflex A4 Copy Paper", "Office printer paper.")]
    server = start(connect=Db().connect, provider=FakeClaude(paper), cache=cache)
    for _ in range(2):
        _, envelope, trace = server.ask("printer paper")
        assert [(p["rank"], p["name"]) for p in envelope["data"]["products"]] == [(1, "Reflex A4 Copy Paper")]
        assert cache_of(trace) == ("miss", "model", "filtered") and trace["suggestions_removed"] == 1
        assert (trace["cache_catalogue"], trace["cache_model"], trace["cache_stored"]) == ("miss", "miss", None)
    assert server.provider.calls == 2 and not cache.entries


def test_a_stored_answer_that_current_checks_would_change_is_evicted(start, monkeypatch):
    server = start(connect=Db().connect, provider=FakeClaude([item("Reflex A4 Copy Paper", "Office printer paper.")]),
                   cache=SearchCache("both"))
    server.ask("printer paper")
    _, _, hit = server.ask("printer paper")
    assert cache_of(hit) == ("hit", "model", None) and hit["suggestions_removed"] == 0 and hit["sql_ms"] is not None
    real = catalogue.keep_constraints
    monkeypatch.setattr(catalogue, "keep_constraints", lambda output, *a: ({**output, "products": [], "shortfall_reason": "None."}, 1))
    _, envelope, trace = server.ask("printer paper")
    assert envelope["data"]["products"] == [] and envelope["data"]["shortfall_reason"] == "None."
    assert cache_of(trace) == ("miss", "model", "filtered") and server.provider.calls == 2
    monkeypatch.setattr(catalogue, "keep_constraints", real)
    assert server.ask("printer paper")[2]["cache_status"] == "miss"  # it really went


@pytest.mark.parametrize("query, name, explanation", [
    ("muesli bars for someone with a peanut allergy", "Peanut Crunch Bar", "A crunchy muesli bar made with peanuts."),
    ("Oatly 2 x 1L", "Oatly Oat Milk Barista Edition", "A single 1 L carton of oat milk."),
    ("Coles Jasmine Rice 1kg", "Coles Basmati Rice", "A 1 kg bag of Basmati rice."),
    ("Tim Tam Dark 200g", ORIGINAL, "Milk chocolate biscuits in a 200 g pack.")])
def test_step_3_3_conflicts_stay_fixed_when_repeated(start, query, name, explanation):
    cache = SearchCache("both")
    server = start(connect=Db().connect, provider=FakeClaude([item(name, explanation)]), cache=cache)
    for _ in range(2):
        assert server.ask(query)[1]["data"]["products"] == []
    assert server.provider.calls == 2 and not cache.entries


# --- modes ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cache_mode", ["catalogue", "model", "both"])
def test_shadow_always_searches_and_always_calls_claude(start, cache_mode):
    db, cache = Db(), SearchCache(cache_mode)
    server = start("shadow", connect=db.connect, cache=cache)
    for prompt in (EXACT, "milk"):
        for _ in range(2):
            trace = server.ask(prompt)[2]
            assert (trace["cache_status"], trace["cache_reason"], trace["attempt_count"]) == ("bypass", "shadow", 1)
    assert server.provider.calls == 4 and db.searches == 4 and db.checks == 0 and not cache.entries


def test_each_mode_only_reuses_its_own_kind(start):
    db = Db()
    only_model = start(connect=db.connect, cache=SearchCache("model"))
    assert [cache_of(only_model.ask(EXACT)[2]) for _ in range(2)] == [("bypass", None, "catalogue_answer")] * 2
    assert db.searches == 2
    assert [only_model.ask("milk")[2]["cache_status"] for _ in range(2)] == ["miss", "hit"]
    only_catalogue = start(connect=db.connect, cache=SearchCache("catalogue"))
    assert [cache_of(only_catalogue.ask("milk")[2]) for _ in range(2)] == [("miss", "catalogue", "no_catalogue_answer")] * 2
    assert only_catalogue.provider.calls == 2
    off = start("off", cache=SearchCache("catalogue"))
    assert [cache_of(off.ask("milk")[2]) for _ in range(2)] == [("bypass", None, "retrieval_off")] * 2


def test_disabled_is_step_3_3(start):
    db = Db()
    for mode, calls in (("off", 2), ("shadow", 2), ("serve", 0)):
        server = start(mode, connect=db.connect)
        for _ in range(2):
            trace = server.ask(EXACT)[2]
            assert cache_of(trace) == ("disabled", None, None)
            assert all(trace[k] is None for k in trace if k.startswith("cache_") and k != "cache_status")
        assert server.provider.calls == calls
    assert db.checks == 0  # not one extra query


def test_a_catalogue_answer_always_comes_first(start):
    db, cache = Db(), SearchCache("both")
    assert start("off", cache=cache).ask(EXACT)[2]["answer_source"] == "model_suggestion"
    serve = start(connect=db.connect, cache=cache)
    assert serve.ask(EXACT)[2]["answer_source"] == "catalogue" and serve.provider.calls == 0
    # And when a listing arrives after Claude's answer was stored under the older catalogue.
    without = Index([p for p in retrieval_au.load_batch() if p["name"] != DOUBLE], retrieval.load_catalogue())
    db.commit(without)
    assert [serve.ask(EXACT)[2]["cache_model"] for _ in range(2)] == ["miss", "hit"]
    db.commit(INDEX)
    assert serve.ask(EXACT)[2]["answer_source"] == "catalogue" and serve.provider.calls == 1


# --- expiry, bounds and invalidation --------------------------------------------------------------------------------

@pytest.mark.parametrize("mode, prompt, lifetime", [("off", "milk", 60), ("serve", "milk", 60), ("serve", EXACT, 300)])
def test_expiry_is_exact_and_hits_do_not_extend_it(start, mode, prompt, lifetime):
    clock = Clock()
    server = start(mode, connect=Db().connect, cache=SearchCache("both", clock=clock))
    server.ask(prompt)
    for _ in range(3):
        clock.now += lifetime / 4
        assert server.ask(prompt)[2]["cache_status"] == "hit"
    clock.now = 1000 + lifetime - 0.001
    assert server.ask(prompt)[2]["cache_age_ms"] == pytest.approx(lifetime * 1000 - 1)
    clock.now = 1000 + lifetime
    trace = server.ask(prompt)[2]
    assert (trace["cache_status"], trace["cache_reason"], trace["cache_stored"]) == ("miss", "expired", True)


def fill(cache, name, size=100, kind="model"):
    return cache.put(kind, name.encode(), b"x" * size, cache.epoch)


def test_the_store_is_bounded_and_drops_the_expired_before_the_least_recent():
    clock = Clock()
    cache = SearchCache("both", max_entries=3, max_bytes=1000, max_entry_bytes=600, clock=clock)
    for name in "abc":
        assert fill(cache, name) == (True, None)
    with cache.lock:
        cache._live(b"a")
    fill(cache, "d")
    assert list(cache.entries) == [b"c", b"a", b"d"]  # b was the least recently used
    assert fill(cache, "big", 601) == (False, "oversized") and len(cache.entries) == 3  # and nothing useful went
    fill(cache, "e", 600)
    assert list(cache.entries) == [b"a", b"d", b"e"] and cache.stats["bytes"] == 800
    fill(cache, "g", 300)
    assert list(cache.entries) == [b"d", b"e", b"g"] and cache.stats["bytes"] == 1000  # exactly full is allowed
    cache.clear()
    fill(cache, "long", kind="catalogue")
    fill(cache, "short")
    fill(cache, "newer", kind="catalogue")
    clock.now += 61
    evictions = cache.stats["evictions"]
    fill(cache, "f")
    assert set(cache.entries) == {b"long", b"newer", b"f"} and cache.stats["evictions"] == evictions
    for n in range(500):
        fill(cache, f"n{n}", n % 600)
        assert len(cache.entries) <= 3 and cache.stats["bytes"] <= 1000


def test_each_read_is_an_independent_copy():
    cache = SearchCache("model")
    answer = {"interpreted_description": "Milk.", "assumptions": [], "products": [item("Milk")], "shortfall_reason": None}
    cache.put("model", b"k", encode({"answer": answer}), 0)
    first = cache.find(b"k", 1).value
    first["answer"]["products"].clear()
    answer["products"].clear()
    assert cache.find(b"k", 1).value["answer"]["products"] == [item("Milk")]


@pytest.mark.parametrize("payload", [b"", b"{", b"\xff", b"{}", b'{"answer": {"products": []}}', b'{"answer": 1, "answer": 2}'])
@pytest.mark.parametrize("mode, prompt", [("off", "milk"), ("serve", EXACT)])
def test_a_corrupt_entry_is_replaced_by_one_normal_search(start, mode, prompt, payload):
    db, cache = Db(), SearchCache("both")
    server = start(mode, connect=db.connect, cache=cache)
    good = server.ask(prompt)[1]
    [(key, entry)] = cache.entries.items()
    with cache.lock:
        cache._drop(key)
    cache.entries[key] = Entry(payload, entry.created, entry.expires)
    cache.stats["bytes"] = len(payload)
    _, envelope, trace = server.ask(prompt)
    assert same(good, envelope) and (trace["cache_status"], trace["cache_reason"], trace["cache_stored"]) == ("error", "corrupt", True)
    assert server.provider.calls == (2 if mode == "off" else 0) and db.searches == (0 if mode == "off" else 2)
    assert server.ask(prompt)[2]["cache_status"] == "hit"
    assert cache.stats["bytes"] == sum(len(e.payload) for e in cache.entries.values())


@pytest.mark.parametrize("spoil", [
    lambda v: v.pop("route"), lambda v: v["route"].pop("reason"), lambda v: v.update(route=None),
    lambda v: v["answer"].update(products=[], shortfall_reason="None.")])
def test_a_stored_catalogue_answer_that_cannot_be_rebuilt_is_searched_again(start, monkeypatch, spoil):
    db, cache = Db(), SearchCache("both")
    server = start(connect=db.connect, cache=cache)
    good = server.ask(EXACT)[1]
    [(key, entry)] = cache.entries.items()
    value = json.loads(entry.payload)
    spoil(value)
    cache.evict(key)
    cache.put("catalogue", key, encode(value), cache.epoch)
    _, envelope, trace = server.ask(EXACT)
    assert same(good, envelope) and cache_of(trace) == ("error", "catalogue", "corrupt") and trace["cache_age_ms"] is None
    assert server.provider.calls == 0 and db.searches == 2 and server.ask(EXACT)[2]["cache_status"] == "hit"


def test_clear_restart_and_configuration_each_start_cold(start, tmp_path, monkeypatch):
    cache = SearchCache("model")
    server = start("off", cache=cache)

    def status():
        return server.ask("milk")[2]["cache_status"]
    assert [status(), status()] == ["miss", "hit"]
    cache.clear()
    assert [status(), status()] == ["miss", "hit"]
    for attribute, value in (("model_id", "another-model"), ("max_tokens", 4096)):
        setattr(server.provider, attribute, value)
        assert [status(), status()] == ["miss", "hit"]
    edited = tmp_path / "prompt.md"
    edited.write_text(harness.PROMPT_PATH.read_text(encoding="utf-8") + " ", encoding="utf-8")
    monkeypatch.setattr(harness, "PROMPT_PATH", edited)  # PROMPT_VERSION stays the same
    assert [status(), status()] == ["miss", "hit"]
    monkeypatch.setattr("shopping_assistant.search_cache._SCHEMA", "another output schema")
    assert [status(), status()] == ["miss", "hit"]
    request = {"prompt": "milk", "top_n": 6}
    policy = tmp_path / "policy.toml"
    policy.write_text(POLICY_PATH.read_text(encoding="utf-8") + "\n# reviewed again\n", encoding="utf-8")
    keys = set()
    for options in ({}, {"epoch": "2"}, {"policy_path": policy}):
        other = SearchCache("model", **options)
        other.secret = cache.secret
        keys.add(other.key("model", request))
    assert len(keys) == 3
    assert start("off", cache=SearchCache("model")).ask("milk")[2]["cache_status"] == "miss"  # a restart


def test_empty_and_failed_answers_are_never_stored(start):
    cache = SearchCache("model")
    for provider, status in ((FakeClaude(products=[]), 200), (FakeClaude(stop_reason="refusal"), 422),
                             (FakeClaude(stop_reason="max_tokens"), 502), (FakeClaude(text="not json"), 502),
                             (FakeClaude(products=[{"name": "x"}]), 502),
                             (FakeClaude(error=AppError("UPSTREAM_ERROR", "Down.", True)), 502)):
        server = start("off", provider=provider, cache=cache)
        for _ in range(2):
            got, envelope, trace = server.ask("milk")
            assert got == status and trace["attempt_count"] == 1 and trace["cache_stored"] is None
        assert provider.calls == 2 and not cache.entries and not cache.flights
    server = start("off", provider=FakeClaude([item("Only One")]), cache=cache)  # a valid shortfall is an answer
    assert [server.ask("milk")[1]["data"]["returned_n"] for _ in range(2)] == [1, 1] and server.provider.calls == 1


# --- simultaneous requests ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["off", "serve"])
def test_eight_at_once_make_one_call(start, mode):
    provider, cache = GatedClaude(), SearchCache("both")
    server = start(mode, connect=Db().connect, provider=provider, cache=cache, workers=8)
    joined, shoppers = joins(cache), Shoppers(server)
    shoppers.ask("milk", 8)
    take(joined, 8)
    assert len(cache.flights) == 1
    provider.gates["milk"].set()
    answers, records = shoppers.results()
    assert provider.calls == 1 and [s for s, _ in answers] == [200] * 8 and len(records) == 8
    assert len({e["request_id"] for _, e in answers}) == 8 == len({r["request_id"] for r in records})
    assert {json.dumps(e["data"]) for _, e in answers} == {json.dumps(answers[0][1]["data"])}
    followers = [r for r in records if r["cache_status"] == "coalesced"]
    assert len(followers) == 7 and sum(r["attempt_count"] for r in records) == 1
    assert all(r[k] is None for r in followers for k in PROVIDER_FIELDS)
    assert all(r["cache_wait_ms"] >= 0 and r["cache_kind"] == "model" and r["answer_source"] == "model_suggestion" for r in followers)
    assert not cache.flights and server.ask("milk")[2]["cache_status"] == "hit" and provider.calls == 1


def test_unrelated_and_private_requests_do_not_wait(start):
    provider, cache = GatedClaude(), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    shoppers = Shoppers(server)
    shoppers.ask("milk")
    take(provider.entered, 1)
    for prompt in ("bread", "milk for my son"):  # each completes while milk is still blocked
        assert server.send(json.dumps({"prompt": prompt, "top_n": 6}).encode())[0] == 200
    assert server.send(b'{"prompt": "bread", "top_n": 6}')[0] == 200 and provider.calls == 2
    provider.gates["milk"].set()
    shoppers.results()
    assert provider.calls == 3


@pytest.mark.parametrize("error, status, code, retryable", [
    (AppError("UPSTREAM_ERROR", "The Claude API returned HTTP 529.", True), 502, "UPSTREAM_ERROR", True),
    (RuntimeError("secret detail"), 500, "INTERNAL_ERROR", False)])
def test_a_failed_call_fails_its_followers_once_and_the_next_request_retries(start, error, status, code, retryable):
    provider, cache = GatedClaude(error=error), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    joined, shoppers = joins(cache), Shoppers(server)
    shoppers.ask("milk", 4)
    take(joined, 4)
    provider.gates["milk"].set()
    answers, records = shoppers.results()
    assert provider.calls == 1 and {s for s, _ in answers} == {status} and len({e["request_id"] for _, e in answers}) == 4
    assert {(e["error"]["code"], e["error"]["message"], e["error"]["retryable"]) for _, e in answers} \
        == {(code, error.message if isinstance(error, AppError) else "Unexpected application error.", retryable)}
    assert sorted((r["cache_status"], r["attempt_count"], r["cache_reason"]) for r in records) \
        == [("coalesced", 0, "leader_failed")] * 3 + [("miss", 1, None)]
    assert all(r["answer_source"] is None for r in records) and "secret" not in json.dumps([records, answers])
    assert not cache.flights and not cache.entries
    provider.error = None
    assert server.ask("milk")[2]["attempt_count"] == 1 and provider.calls == 2


def test_an_empty_answer_reaches_those_already_waiting_and_no_one_else(start):
    provider, cache = GatedClaude(products=[]), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    joined, shoppers = joins(cache), Shoppers(server)
    shoppers.ask("milk", 3)
    take(joined, 3)
    provider.gates["milk"].set()
    answers, records = shoppers.results()
    assert [s for s, _ in answers] == [200] * 3 and provider.calls == 1
    assert [r["cache_reason"] for r in records if r["cache_status"] == "miss"] == ["empty"]
    assert server.ask("milk")[2]["cache_status"] == "miss" and provider.calls == 2


def test_a_follower_stops_waiting_without_a_second_call(start):
    provider, cache = GatedClaude(), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    leader = Shoppers(server)
    leader.ask("milk")
    take(provider.entered, 1)
    cache.wait_seconds = 0.3
    status, envelope, trace = server.ask("milk")
    assert (status, envelope["error"]["code"], envelope["error"]["retryable"]) == (502, "UPSTREAM_ERROR", True)
    assert cache_of(trace) == ("coalesced", "model", "wait_timeout") and trace["attempt_count"] == 0 and trace["cache_wait_ms"] >= 200
    provider.gates["milk"].set()
    [(status, answer)], [miss] = leader.results()
    assert status == 200 and miss["request_id"] == answer["request_id"] != trace["request_id"]
    assert miss["cache_status"] == "miss" and miss["cache_stored"] is True
    assert server.ask("milk")[2]["cache_status"] == "hit" and provider.calls == 1


def test_the_wait_counts_from_the_requests_arrival_and_ends_before_the_app_gives_up():
    assert SearchCache("model", provider_timeout=30).wait_seconds == 35
    assert SearchCache("model", provider_timeout=600).wait_seconds == 55
    cache = SearchCache("model")
    flight = cache._join(b"k")[1]
    trace = {"cache_reason": None}
    with pytest.raises(AppError):
        cache._follow(flight, 5, None, trace, arrived=-1000.0)  # its time was used up before it could join
    assert trace["cache_reason"] == "wait_timeout" and trace["cache_wait_ms"] < 1000


def test_a_disconnected_leader_still_feeds_its_followers(start, monkeypatch):
    provider, cache = GatedClaude(), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    handler, writes = server.server.RequestHandlerClass, []
    send = handler._send

    def first_write_fails(self, status, body):
        writes.append(body["request_id"])
        if len(writes) == 1:
            raise ConnectionResetError
        send(self, status, body)
    joined = joins(cache)
    body = b'{"prompt": "milk", "top_n": 6}'

    def lost():
        with pytest.raises(OSError):
            server.send(body)
    shopper = threading.Thread(target=lost)
    shopper.start()
    take(joined, 1)
    monkeypatch.setattr(handler, "_send", first_write_fails)
    provider.gates["milk"].set()
    shopper.join(10)
    [record] = server.wait_for_traces(1)
    assert record["http_write_ok"] is False and record["cache_stored"] is True and record["attempt_count"] == 1
    assert server.ask("milk")[2]["cache_status"] == "hit" and provider.calls == 1


def test_clear_fences_a_call_already_in_progress(start):
    provider, cache = GatedClaude(), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    shoppers = Shoppers(server)
    shoppers.ask("milk")
    take(provider.entered, 1)
    cache.clear()
    shoppers.ask("milk")  # may not join the older call
    take(provider.entered, 1)
    assert len(cache.flights) == 2
    provider.gates["milk"].set()
    _, records = shoppers.results()
    assert provider.calls == 2 and sorted((r["cache_stored"], r["cache_reason"]) for r in records) == [(False, "invalidated"), (True, None)]
    assert len(cache.entries) == 1 and not cache.flights


def test_close_releases_everyone_waiting(start):
    provider, cache = GatedClaude(), SearchCache("model")
    server = start("off", provider=provider, cache=cache)
    joined, shoppers = joins(cache), Shoppers(server)
    shoppers.ask("milk", 3)
    take(joined, 3)
    cache.close()
    server.wait_for_traces(2)  # both followers finish while the call is still blocked
    assert len(server.traces()) == 2 and not cache.flights
    provider.gates["milk"].set()
    answers, _ = shoppers.results()
    assert sorted(s for s, _ in answers) == [200, 500, 500] and provider.calls == 1 and not cache.entries


def test_a_new_listing_beats_a_claude_call_that_started_before_it(start):
    db = Db()
    without = Index([p for p in retrieval_au.load_batch() if p["name"] != DOUBLE], retrieval.load_catalogue())
    db.commit(without)
    provider, cache = GatedClaude(held=(EXACT,)), SearchCache("both")
    server = start(connect=db.connect, provider=provider, cache=cache)
    old = Shoppers(server)
    old.ask(EXACT)
    take(provider.entered, 1)
    db.commit(INDEX)
    assert names(server.ask(EXACT)[1]) == [DOUBLE]  # before the older call returns
    provider.gates[EXACT].set()
    old.results()
    assert server.ask(EXACT)[2]["answer_source"] == "catalogue" and provider.calls == 1  # and after


# --- failures -------------------------------------------------------------------------------------------------------

def primed(start, **options):
    db, cache = Db(), SearchCache("both")
    server = start(connect=db.connect, cache=cache, **options)
    server.ask(EXACT)
    server.ask("milk")
    assert [server.ask(p)[2]["cache_status"] for p in (EXACT, "milk")] == ["hit", "hit"] and server.provider.calls == 1
    return server, db, cache


def fail(exc):
    def raise_():
        raise exc
    return raise_


@pytest.mark.parametrize("breakage, reason, bypass", [
    (lambda s, db: setattr(db, "before", fail(OSError("host"))), "database_error", "degraded"),
    (lambda s, db: setattr(db, "ready", False), "index_incompatible", "degraded"),
    (lambda s, db: setattr(s.router, "model", "model_unavailable"), "model_unavailable", "degraded"),
    (lambda s, db: [s.router.slots.acquire() for _ in range(2)], "pool_saturated", "degraded"),
    (lambda s, db: setattr(s.router, "budget", 0), "budget_exhausted", "degraded")])
def test_an_outage_is_never_hidden_by_a_stored_answer(start, breakage, reason, bypass):
    server, db, cache = primed(start)
    before = dict(cache.entries)
    breakage(server, db)
    for n, prompt in enumerate((EXACT, "milk"), 2):
        _, envelope, trace = server.ask(prompt)
        assert trace["route_reason"] == reason and trace["retrieval_degraded"] is True and trace["attempt_count"] == 1
        assert cache_of(trace) == ("bypass", "model", bypass) and trace["cache_catalogue"] == "bypass"
        assert envelope["data"]["product_source"] == "model_suggestion" and server.provider.calls == n
    assert cache.entries == before
    if reason == "pool_saturated":
        [server.router.slots.release() for _ in range(2)]


def test_a_database_without_migration_004_is_never_reused(start):
    db, cache = Db(), SearchCache("both")
    db.namespace = None
    server = start(connect=db.connect, cache=cache)
    for _ in range(2):
        trace = server.ask(EXACT)[2]
        assert trace["answer_source"] == "catalogue" and cache_of(trace) == ("bypass", "catalogue", "migration_missing")
        trace = server.ask("milk")[2]
        assert trace["retrieval_degraded"] is False and cache_of(trace) == ("bypass", "model", "migration_missing")
    assert db.searches == 4 and server.provider.calls == 2 and not cache.entries


def test_another_database_never_matches(start):
    server, db, _ = primed(start)
    db.namespace = "db-b"  # the same generation number in a different database
    assert [server.ask(p)[2]["cache_status"] for p in (EXACT, "milk")] == ["miss", "miss"]


@pytest.mark.parametrize("change", [lambda db: db.commit(), lambda db: setattr(db, "namespace", "db-b")])
def test_a_commit_during_the_search_discards_it(start, change):
    db, cache = Db(), SearchCache("both")
    server = start(connect=db.connect, cache=cache)
    db.on_search = lambda: change(db)
    trace = server.ask(EXACT)[2]
    assert (trace["route_reason"], trace["retrieval_degraded"], trace["answer_source"]) == ("catalogue_changed", True, "model_suggestion")
    assert (trace["cache_catalogue"], cache_of(trace)) == ("miss", ("bypass", "model", "invalidated"))
    assert server.provider.calls == 1 and not cache.entries
    db.on_search = lambda: None
    assert server.ask(EXACT)[2]["answer_source"] == "catalogue"


@pytest.mark.parametrize("stage", ["searching", "after its last deadline check"])
def test_a_late_worker_leaves_nothing_behind(start, monkeypatch, stage):
    db, cache, gate = Db(), SearchCache("both"), threading.Event()
    server = start(connect=db.connect, cache=cache, budget_ms=300, workers=1)
    if stage == "searching":
        db.on_search = lambda: gate.wait(10)
    else:
        monkeypatch.setattr(catalogue, "shareable", lambda *a: gate.wait(10))
    trace = server.ask(EXACT)[2]
    assert trace["route_reason"] == "budget_exhausted" and cache_of(trace) == ("bypass", "model", "degraded")
    gate.set()
    assert server.router.slots.acquire(timeout=10)
    server.router.slots.release()
    assert not cache.entries and len(server.traces()) == 1 and server.provider.calls == 1


class Broken(dict):
    """Fails on use, like a store hit by a bug."""

    def __init__(self, *broken):
        super().__init__()
        self.broken = broken

    def get(self, *a):
        if "read" in self.broken:
            raise RuntimeError("read")
        return super().get(*a)

    def __setitem__(self, *a):
        if "write" in self.broken:
            raise RuntimeError("write")
        super().__setitem__(*a)


@pytest.mark.parametrize("mode, prompt", [("off", "milk"), ("serve", "milk"), ("serve", EXACT)])
@pytest.mark.parametrize("fault", ["read", "write"])
def test_a_cache_fault_costs_nothing_but_the_saving(start, mode, prompt, fault):
    cache = SearchCache("both")
    cache.entries = Broken(fault)
    server = start(mode, connect=Db().connect, cache=cache)
    for n in (1, 2):
        status, _, trace = server.ask(prompt)
        assert status == 200 and server.provider.calls == (n if prompt == "milk" else 0)
        if fault == "read":
            assert (trace["cache_status"], trace["cache_reason"], trace["cache_stored"]) == ("error", "read_failed", None)
        else:
            assert (trace["cache_status"], trace["cache_reason"], trace["cache_stored"]) == ("miss", "write_failed", False)
    assert not cache.flights


# --- privacy and configuration --------------------------------------------------------------------------------------

def test_traces_and_cache_state_hold_no_shopper_product_or_secret_text(start, capfd):
    cache = SearchCache("both", epoch="epoch-marker")
    server = start(connect=Db().connect, cache=cache)
    for prompt in (EXACT, "Tim Tams without caramel", "milk", "zebra marmalade"):
        for _ in range(2):
            server.ask(prompt)
    logged = json.dumps(server.traces()) + "".join(capfd.readouterr())
    words = set(re.findall(r"[a-z0-9]+", json.dumps([list(r.values()) for r in server.traces()]).casefold()))
    assert not words & {"tim", "tam", "milk", "zebra", "marmalade", "arnott", "obela", "tester"} and "epoch-marker" not in logged
    for key in cache.entries:
        assert key.hex() not in logged and len(key) == 32
    assert cache.secret.hex() not in logged
    state = b"".join(e.payload for e in cache.entries.values()).decode()
    assert not any(word in state for word in ("zebra", "tester-code", "request_id", "req_fake", "fake-model", "rank"))


@pytest.mark.parametrize("env", [
    {"STARFISH_SEARCH_CACHE_MODE": "on"}, {"STARFISH_SEARCH_CACHE_MODE": "Model"},
    *({"STARFISH_SEARCH_CACHE_MODE": "model", f"STARFISH_SEARCH_CACHE_{k}": v} for k, v in (
        ("MODEL_TTL_SECONDS", "0"), ("MODEL_TTL_SECONDS", "3601"), ("CATALOGUE_TTL_SECONDS", "-1"), ("MAX_ENTRIES", "1.5"),
        ("MAX_ENTRIES", "4097"), ("MAX_BYTES", "lots"), ("MAX_ENTRY_BYTES", "1"), ("EPOCH", "x" * 65)))])
def test_bad_settings_are_config_errors(env):
    with pytest.raises(AppError) as exc:
        make_cache(env)
    assert exc.value.code == "CONFIG_ERROR"


def test_settings_reach_the_cache():
    assert make_cache({}) is make_cache({"STARFISH_SEARCH_CACHE_MODE": "off", "STARFISH_SEARCH_CACHE_MAX_ENTRIES": "junk"}) is None
    cache = make_cache({"STARFISH_SEARCH_CACHE_MODE": "model"})
    assert cache.ttl == {"model": 60, "catalogue": 300}
    assert (cache.max_entries, cache.max_bytes, cache.max_entry_bytes) == (256, 2 * 1024 * 1024, 32 * 1024)
    cache = make_cache({"STARFISH_SEARCH_CACHE_MODE": "both", "STARFISH_SEARCH_CACHE_MODEL_TTL_SECONDS": "5",
                        "STARFISH_SEARCH_CACHE_MAX_ENTRIES": "7", "STARFISH_SEARCH_CACHE_EPOCH": "b"})
    assert (cache.ttl["model"], cache.max_entries, cache.runtime_epoch) == (5, 7, "b")


<<<<<<< HEAD
def test_model_caching_with_retrieval_off_loads_no_retrieval_code():
    code = """
import sys
from shopping_assistant import server
server.load_dotenv = lambda *a, **k: None
class Stop:
    def __init__(self, *a): pass
    def serve_forever(self): pass
server.BoundedThreadingHTTPServer = Stop
made = []
real = server.make_handler
server.make_handler = lambda *a, **k: made.append(k["cache"]) or real(*a, **k)
server.main(["--mode", "live"]); server.main(["--mode", "mock"])
print(made[0].mode, made[0].wait_seconds, made[1], made[0].epoch)
print([m for m in sys.modules if "retrieval" in m or "catalogue" in m or m in ("psycopg", "torch")])
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("STARFISH")} | {
        "PYTHONPATH": str(ROOT / "src"), "ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m", "STARFISH_TESTER_CODE": "c",
        "STARFISH_SEARCH_CACHE_MODE": "both", "MODEL_TIMEOUT_SECONDS": "12"}
    done = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, timeout=120)
    assert done.stdout.splitlines()[-2:] == ["both 17.0 None 1", "[]"], done.stderr  # epoch 1: closed on the way out

=======
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3

# --- the benchmark's own scoring ------------------------------------------------------------------------------------

@pytest.fixture
def bench(monkeypatch):
    allow_loopback(monkeypatch)
    monkeypatch.syspath_prepend(str(ROOT / "Scripts"))
    import cache_bench
    return cache_bench


def test_a_hundred_requests_of_twenty_kinds_cost_twenty_calls(bench, tmp_path):
    failures = []
    assert bench.arithmetic(tmp_path, failures) == {
        "20 requests, 5 times each": {"calls_off": 100, "calls_on": 20, "hits": 80},
        "100 different requests": {"calls_off": 100, "calls_on": 100, "hits": 0}}
    assert not failures


def test_the_benchmark_catches_wrong_replays_and_counts_no_false_savings(bench):
    def sample(calls, status="miss", kind="model", answer="a", ok=True, **trace):
        fields = {"attempt_count": calls, "cache_status": status, "cache_kind": kind, "cache_reason": None, "cache_catalogue": None,
                  "answer_source": "model_suggestion", "http_write_ok": True, "engine_route": None, "model_id": None,
                  "provider_request_id": None, "input_tokens": None, "provider_call_ms": None} | trace
        return {"prompt": "milk", "status": 200 if ok else 502, "version": "1.0", "data": {"x": answer} if ok else None, "trace": fields}

    def why(on, off=None):
        failures = []
        bench.compare([off or sample(1, "disabled", None)], [on], failures, "t")
        return [f["why"] for f in failures]
    assert why(sample(0, "hit")) == why(sample(0, "coalesced")) == why(sample(1)) == []
    assert "the answer differs from the uncached one" in why(sample(0, "hit", answer="b"))
    assert why(sample(0)) == why(sample(1, "hit")) == why(sample(0, "hit", "catalogue")) == ["the provider call count disagrees with the trace"]
    assert why(sample(0, "hit", model_id="copied")) == ["provider details on a request that made no call"]
    assert why(sample(1), off=sample(1)) == ["the baseline used a cache"]
    side = SimpleNamespace(router=None, cache=SearchCache("model"))
    off = [sample(1, "disabled", None)] * 4
    on = [sample(1), sample(0, "hit"), sample(0, "coalesced", ok=False), sample(0, "hit", http_write_ok=False)]
    counts = bench.tally(off, on, side, {"milk"})
    assert (counts["matched_baseline_calls"], counts["calls_avoided"], counts["calls_avoided_share"]) == (2, 1, "50%")
    assert counts["provider_calls"] == {"off": 4, "on": 1}
    local = sample(0, "hit", "catalogue", answer_source="catalogue")
    assert bench.tally([local], [local], side, set())["calls_avoided_share"] == "not applicable"
