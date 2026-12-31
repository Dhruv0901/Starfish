"""Step 3.3 routing through the real live HTTP handler, offline and on requirements.txt alone.

<<<<<<< HEAD
search_au, the decision and the wording are real, over the tracked starter batch. Only SQL rows, the encoder and
=======
search_au, the decision and the wording are real, over the private starter batch. Only SQL rows, the encoder and
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
Claude are faked. tests/test_routing_db.py repeats the important cases on PostgreSQL with the pinned model.
"""

import copy
import json
<<<<<<< HEAD
import os
import re
import subprocess
=======
import re
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from live_http import CODE, PICNIC, FakeClaude, LiveServer, allow_loopback, names
from shopping_assistant import ROOT, catalogue, retrieval, retrieval_au, routing, smoke
from shopping_assistant.catalogue import CatalogueRouter, make_router
from shopping_assistant.errors import AppError
from shopping_assistant.retrieval_au_query import Index
from shopping_assistant.routing import CHECK_LABEL, build_answer, decide_route, keep_constraints
from shopping_assistant.trace import append_trace
from shopping_assistant.validation import validate_public

<<<<<<< HEAD
=======
from private_inputs import require_inputs

require_inputs()

>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
INDEX = Index(retrieval_au.load_batch(), retrieval.load_catalogue())
FIXTURE = json.loads((ROOT / "examples" / "catalogue-response.json").read_text(encoding="utf-8"))
ORIGINAL, DOUBLE, CARAMEL = "Arnott's Tim Tam Original", "Arnott's Tim Tam Double Coat", "Arnott's Tim Tam Caramel"
WEETBIX, MULTIGRAIN = "Sanitarium Weet-Bix", "Sanitarium Weet-Bix Multi-grain"


class DatabaseError(Exception):
    """Looks like a psycopg error to the router, which may run without psycopg installed."""
    sqlstate = "08006"


class FakeConn:
    """Answers search_au's queries from the starter batch, with every vector equally close."""
    autocommit = True

    def __init__(self, before=lambda: None, ready=True):
        self.before, self.ready, self.closed = before, ready, False
        self.info = SimpleNamespace(transaction_status=0)
        self._starfish_au = (1, INDEX)

    def close(self):
        self.closed = True

    def execute(self, sql, params=None):
        self.before()
        rows = {catalogue._READY_SQL: [(self.ready,)],
                "SELECT generation FROM au_index_state": [(1,)],
                retrieval_au._SEMANTIC_SQL: [(c, "", "", 0.5) for c in ("barista-oat-milk", "chocolate-cream-biscuits")],
                retrieval_au._BRANDED_SEMANTIC_SQL: [(pid, 0.5) for pid in INDEX.products]}.get(sql, [])
        return SimpleNamespace(fetchone=lambda: rows[0], fetchall=lambda: rows)


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    monkeypatch.setattr(retrieval_au, "load_model", lambda: None)
    monkeypatch.setattr(retrieval_au, "encode", lambda texts: [[1.0] + [0.0] * 383 for _ in texts])


@pytest.fixture
def start(tmp_path, monkeypatch):
    allow_loopback(monkeypatch)
    servers = []

    def run(mode="serve", provider=None, connect=FakeConn, model="ready", budget_ms=2000, workers=2, **options):
        router = None
        if mode != "off":
            router = CatalogueRouter(mode, connect, budget_ms, workers)
            router.model = model
        server = LiveServer(provider or FakeClaude(), router, tmp_path / f"{len(servers)}.jsonl", **options)
        servers.append(server)
        return server

    yield run
    for server in servers:
        server.close()


def search(query, top_n=6):
    signals = {}
    out = retrieval_au.search_au(FakeConn(), query, top_n=top_n, signals=signals)
    return out, signals


# --- the required routes --------------------------------------------------------------------------------------------

CATALOGUE = [
    ("Tim Tam Double Coat 200g", 6, [DOUBLE], "200 g"),
    ("Tim Tam caramel 175g", 6, [CARAMEL], "175 g"),
    ("Tim Tam caramel 175g", 1, [CARAMEL], "175 g"),
    ("Tim Tams without caramel", 6, [ORIGINAL, DOUBLE], "200 g"),
    ("Tim Tams without caramel", 1, [ORIGINAL, DOUBLE], "200 g"),
    ("Weet-Bix 1.2 kg", 6, [WEETBIX], "1.2 kg"),
    ("Weet-Bix 575g", 10, [WEETBIX, MULTIGRAIN], "575 g"),
    ("Weet-Bix but not 575g", 6, [WEETBIX], "1.2 kg"),
    ("gluten free Vegemite 235g", 6, ["Vegemite Gluten Free Spread"], "235 g"),
    ("Tim Tam flavours", 6, [ORIGINAL, CARAMEL, DOUBLE], " g"),
]
CLAUDE = [
    ("Vegemite", 6), ("Vegemite", 1), ("Tim Tam", 6), ("Oatly 1L", 6), ("Minor Figures oat milk 1L", 6),
    ("Tim Tam Raspberry 175g", 6), ("Oatly Organic 1L", 6), ("Oatly 2 x 1L", 6), ("printer paper", 6), ("baking paper", 6),
    ("Tim Tam Double Coat for vegans", 6), ("Tim Tam Double Coat for a party and a bottle of Coke", 6),
    ("something easy to pack for a vegetarian picnic", 6), ("Timtams with two layers of chocolate", 6),
]


@pytest.mark.parametrize("query, top_n, expected, pack", CATALOGUE)
def test_the_catalogue_answers_without_claude(start, query, top_n, expected, pack):
    server = start()
    status, envelope, trace = server.ask(query, top_n)
    assert status == 200 and server.provider.calls == 0
    validate_public(envelope, top_n)
    data = envelope["data"]
    assert (envelope["schema_version"], data["provider_mode"], data["product_source"]) == ("1.1", "live", "catalogue")
    assert len(names(envelope)) == min(top_n, len(expected)) and set(names(envelope)) <= set(expected)
    assert all(pack in p["description"] for p in data["products"])
    assert (data["shortfall_reason"] is None) == (len(expected) >= top_n)
    assert (trace["answer_source"], trace["attempt_count"], trace["would_serve"]) == ("catalogue", 0, True)
    assert trace["schema_version"] == "1.1" and trace["retrieval_degraded"] is False
    assert [trace[k] for k in ("provider_call_ms", "model_id", "provider_request_id", "input_tokens", "output_tokens")
            ] == [None] * 5
    assert trace["server_total_ms"] >= 0 and trace["retrieval_ms"] > 0


@pytest.mark.parametrize("query, top_n", CLAUDE)
def test_everything_uncertain_goes_to_claude_once(start, query, top_n):
    server = start()
    status, envelope, trace = server.ask(query, top_n)
    assert status == 200 and server.provider.payloads == [{"prompt": query, "top_n": top_n}]
    assert envelope["schema_version"] == "1.0" and envelope["data"]["product_source"] == "model_suggestion"
    assert (trace["answer_source"], trace["attempt_count"], trace["would_serve"]) == ("model_suggestion", 1, False)
    assert trace["retrieval_degraded"] is False and trace["provider_request_id"] == "req_fake"


@pytest.mark.parametrize("query, top_n", [(q, n) for q, n, *_ in CATALOGUE[:4]] + CLAUDE[:9])
def test_shadow_and_off_return_claude_unchanged(start, query, top_n):
    answers = []
    for mode in ("off", "shadow"):
        server = start(mode)
        status, envelope, trace = server.ask(query, top_n)
        assert status == 200 and server.provider.calls == 1 and envelope["data"]["products"] == [
            {"rank": i, **p} for i, p in enumerate(PICNIC[:top_n], 1)]
        assert trace["retrieval_mode"] == mode and trace["attempt_count"] == 1
        assert trace["suggestions_removed"] is None
        answers.append(envelope["data"])
    assert answers[0] == answers[1]
    assert trace["would_serve"] is ((query, top_n) in {(q, n) for q, n, *_ in CATALOGUE})
    assert server.traces()[0]["retrieval_ms"] > 0


def test_off_records_that_retrieval_never_ran(start):
    _, _, trace = start("off").ask("Tim Tam Double Coat 200g")
    assert trace["retrieval_mode"] == "off" and trace["answer_source"] == "model_suggestion"
    assert all(trace[k] is None for k in ("retrieval_ms", "sql_ms", "pool_ms", "route_reason", "would_serve", "model_ready"))


def test_the_fixture_is_what_the_server_sends(start):
    _, envelope, _ = start().ask("Tim Tam Double Coat 200g")
    assert {**envelope, "request_id": FIXTURE["request_id"]} == FIXTURE


@pytest.mark.parametrize("body, status", [
    (b"not json", 400), (b"[" * 16000, 400), (b'{"prompt": "x", "prompt": "y"}', 400), (b'{"prompt": "x", "top_n": 11}', 400),
    (b'{"prompt": "x", "top_n": 0}', 400), (b'{"prompt": " "}', 400), (b'{"prompt": "' + b"x" * 17000 + b'"}', 400)])
def test_rejected_requests_do_no_retrieval_and_no_call(start, body, status):
    connections = []
    server = start(connect=lambda: connections.append(1) or FakeConn())
    got, envelope = server.send(body)
    assert got == status and envelope["schema_version"] == "1.0"
    [trace] = server.wait_for_traces(1)
    assert trace["retrieval_mode"] == "serve" and trace["retrieval_ms"] is None and trace["answer_source"] is None
    assert not connections and not server.provider.calls


def test_code_rate_limit_and_health_checks_come_before_retrieval(start):
    connections = []
    server = start(connect=lambda: connections.append(1) or FakeConn(), searches_per_minute=1)
    body = b'{"prompt": "Tim Tam Double Coat 200g"}'
    assert server.send(b"", method="GET", path="/healthz") == (200, {"status": "ok", "mode": "live"})
    assert server.send(body, code=None)[0] == server.send(body, code="wrong")[0] == 401
    assert not connections
    status, envelope = server.send(body)
    assert status == 200 and envelope["data"]["requested_n"] == 5
    assert server.send(body)[0] == 429
    assert len(connections) == 1 and not server.provider.calls and len(server.wait_for_traces(4)) == 4


@pytest.mark.parametrize("mode, calls", [("off", 1), ("shadow", 2), ("serve", 1)])
def test_the_smoke_command_proves_each_route(start, monkeypatch, capsys, mode, calls):
    monkeypatch.setenv("STARFISH_TESTER_CODE", CODE)
    server = start(mode)
    # Replace only the smoke command's sleep. The trace poller itself needs time.sleep.
    monkeypatch.setattr(smoke, "time", SimpleNamespace(sleep=lambda _: server.wait_for_traces(2 + (mode != "off"))))
    origin = f"http://127.0.0.1:{server.server.server_address[1]}"
    args = [origin, "--retrieval-mode", mode, "--traces", str(server.trace_path)]
    assert smoke.main(args) == 0 and server.provider.calls == calls
    out = capsys.readouterr().out
    assert f"at most {2 if mode != 'off' else 1} paid" in out and CODE not in out
    ids = re.findall(r"request_id=(\S+)", out)
    assert smoke.main([*args, "--request-ids", *ids]) == 0
    assert smoke.main([*args, "--request-ids", *ids[1:], "gone"]) == 1  # a missing or swapped trace is not proof
    wrong = "serve" if mode != "serve" else "shadow"
    assert smoke.main([origin, "--retrieval-mode", wrong, "--traces", str(server.trace_path), "--request-ids", *(ids * 2)[:2]]) == 1
    assert server.provider.calls == calls


# --- the decision ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("query, reason", [
    # The Step 3.2.1 shortcut: these reached `exact` with the rest of the request left over.
    ("Tim Tam Double Coat for vegans", "use_clause"), ("Tim Tam Double Coat to take to a vegan mate", "use_clause"),
    ("Tim Tam Double Coat for a party and a bottle of Coke", "use_clause"),
    # Words the parser drops as filler, but which change the request.
    ("something like Tim Tam Double Coat", "unaccounted_terms"), ("Tim Tam Double Coat bottle", "unaccounted_terms"),
    ("Tim Tam Double Coat, chocolate biscuits", "unaccounted_terms"), ("Tim Tam Double Coat & Coke", "no_matching_listing"),
    ("Tim Tam Double Coat and chocolate biscuits", "unaccounted_terms"), ("Tim Tam caramel $4", "no_matching_listing"), ("Tim Tam caramel €", "unaccounted_terms"),
    ("Tim Tam Double Coat 不要", "unaccounted_terms"), ("Tim Tams -caramel", "unaccounted_terms"),
    ("another big Tim Tam Double Coat 200g", "unaccounted_terms"), ("Tim Tam Double Coat with chocolate", "unaccounted_terms"),
    # An exclusion only counts when it names a stored variant of the same line, with nothing ambiguous after it.
    ("Tim Tams without nuts", "unsupported_exclusion"), ("Tim Tams without caramel, double coat", "unaccounted_terms"),
    ("Vegemite, not the gluten-free one", "bare_brand"),
    # One survivor of a pack or brand filter is not an identity.
    ("Vegemite 380g", "bare_brand"), ("Minor Figures oat milk 1L", "identity_incomplete"), ("Tim Tam", "bare_line"),
    ("Tim Tam Double Coat or Caramel", "alternatives"), ("chocolate biscuits", "descriptive_match"),
    ("Tim Tam Raspberry 175g", "no_matching_listing"), ("baking paper", "concept_only"),
])
def test_fallback_reasons(query, reason):
    for top_n in (1, 6):
        assert decide_route(*search(query, top_n)).reason == reason


@pytest.mark.parametrize("query, reason, count", [
    ("a pack of Tim Tam Double Coat please", "exact_identity", 1), ("double-coated TimTams 200g", "exact_identity", 1),
    ("Arnott's Tim Tam Chocolate Biscuits Double Coat", "exact_identity", 1), ("GF Vegemite 235g", "exact_identity", 1),
    ("Tim Tam 175g", "line_pack", 1), ("Tim Tam 200g", "line_pack", 2), ("Tim Tams, no caramel", "line_exclusion", 2),
    ("Tim Tams without caramel or original", "line_exclusion", 1), ("what kind of Tim Tam", "line_variants", 3),
])
def test_supported_requests_are_judged_before_top_n(query, reason, count):
    for top_n in (1, 6):
        decision = decide_route(*search(query, top_n))
        assert decision.serve and decision.reason == reason and len(decision.product_ids) == count


def test_a_result_that_contradicts_its_own_evidence_is_malformed():
    out, signals = search("Tim Tam caramel 175g")
    for change in (lambda o, s: o["results"].clear(), lambda o, s: s["eligible"].append("tim-tam-original"),
                   lambda o, s: o["results"][0]["listings"][0]["pack"].update(quantity=200),
                   lambda o, s: o["results"][0].update(product_id="tim-tam-original")):
        o, s = copy.deepcopy(out), {**signals, "eligible": list(signals["eligible"])}
        change(o, s)
        assert decide_route(o, s).reason == "malformed_result"
    assert decide_route({**out, "degraded": "keyword_fallback"}, signals).reason == "keyword_fallback"


def test_only_listings_of_the_requested_pack_support_an_answer():
    for query, listings in (("Tim Tam Double Coat 200g", ["7029292"]), ("Tim Tam caramel 175g", ["8655375"]),
                            ("Weet-Bix 1.2 kg", ["9393015"])):
        out, signals = search(query)
        assert decide_route(out, signals).serve
        assert [s["retailer_item_id"] for r in out["results"] for s in r["listings"]] == listings


def test_a_single_survivor_is_worded_as_an_option():
    for query, option in (("Tim Tam 175g", True), ("Tim Tam caramel 175g", False)):
        out, signals = search(query)
        answer = build_answer(out, signals, decide_route(out, signals))
        assert ("option" in answer["products"][0]["reason"]) is option
        assert ("options" in answer["interpreted_description"]) is option


# --- failures -------------------------------------------------------------------------------------------------------

def _fail(exc):
    def raise_():
        raise exc
    return raise_


@pytest.mark.parametrize("options, reason", [
    ({"model": "model_loading"}, "model_loading"), ({"model": "model_unavailable"}, "model_unavailable"),
    ({"connect": _fail(DatabaseError("postgresql://user:hunter2@db/x"))}, "database_error"),
    ({"connect": _fail(ImportError("psycopg"))}, "dependency_missing"),
    ({"connect": lambda: FakeConn(before=_fail(DatabaseError("Tim Tam Double Coat")))}, "database_error"),
    ({"connect": lambda: FakeConn(ready=False)}, "index_incompatible"),
    ({"connect": lambda: FakeConn(before=lambda: time.sleep(0.08)), "budget_ms": 60}, "budget_exhausted"),
])
def test_every_dependency_failure_costs_one_claude_call(start, options, reason):
    server = start(**options)
    status, envelope, trace = server.ask("Tim Tam Double Coat 200g")
    assert status == 200 and server.provider.calls == 1 and names(envelope) == [p["name"] for p in PICNIC]
    assert (trace["route_reason"], trace["retrieval_degraded"], trace["would_serve"]) == (reason, True, False)
    assert trace["retrieval_ms"] >= 0 and trace["attempt_count"] == 1
    assert not {"hunter2", "Tim Tam", "postgresql"} & set(json.dumps(trace).split())


def test_encoder_failure_is_degraded_and_never_served(start, monkeypatch):
    monkeypatch.setattr(retrieval_au, "load_model", _fail(OSError("cache path")))
    server = start()
    _, _, trace = server.ask("Tim Tam Dark Mint")
    assert (trace["route_reason"], trace["engine_route"]) == ("keyword_fallback", "keyword_fallback")
    assert trace["retrieval_degraded"] is True and server.provider.calls == 1


def test_an_invalid_local_answer_is_never_sent(start, monkeypatch):
    monkeypatch.setattr(routing, "_kind", lambda *args: "x" * 241)
    server = start()
    _, envelope, trace = server.ask("Tim Tam Double Coat 200g")
    assert envelope["data"]["product_source"] == "model_suggestion" and server.provider.calls == 1
    assert trace["route_reason"] == "invalid_local_answer" and trace["would_serve"] is False


def test_a_slow_search_is_abandoned_bounded_and_recovers(start):
    gate, opened = threading.Event(), []

    def connect():
        opened.append(FakeConn(before=lambda: gate.wait(5)))
        return opened[-1]
    server = start(connect=connect, budget_ms=100, workers=1)
    started = time.monotonic()
    _, _, slow = server.ask("Tim Tam Double Coat 200g")
    assert slow["route_reason"] == "budget_exhausted" and 100 <= slow["retrieval_ms"] < 1000
    # The only worker is still stuck, so the next request does not wait for it or share its connection.
    _, _, busy = server.ask("Tim Tam Double Coat 200g")
    assert busy["route_reason"] == "pool_saturated" and busy["sql_ms"] is None and len(opened) == 1
    assert time.monotonic() - started < 3 and server.router.idle.empty()
    gate.set()
    time.sleep(0.2)  # the abandoned search stops at its next stage and hands its connection back
    _, envelope, after = server.ask("Tim Tam Double Coat 200g")
    assert after["answer_source"] == "catalogue" and len(opened) == 1
    assert server.provider.calls == 2 and len(server.traces()) == 3  # nothing late: no extra call, no extra record


def test_a_lost_connection_is_replaced(start):
    broken = [True]

    def drop():
        if broken[0]:
            raise DatabaseError
    opened = []

    def connect():
        opened.append(FakeConn(before=drop))
        opened[-1].info.transaction_status = 4 if broken[0] else 0  # UNKNOWN: psycopg's state for a dead connection
        return opened[-1]
    server = start(connect=connect)
    assert server.ask("Tim Tam Double Coat 200g")[2]["route_reason"] == "database_error" and opened[0].closed
    broken[0] = False
    assert server.ask("Tim Tam Double Coat 200g")[2]["answer_source"] == "catalogue" and len(opened) == 2


def test_concurrent_requests_stay_isolated(start):
    server, asked = start(workers=4), {"Tim Tam caramel 175g": [CARAMEL], "Weet-Bix 1.2 kg": [WEETBIX],
                                       "Tim Tam Double Coat 200g": [DOUBLE], "Vegemite": [p["name"] for p in PICNIC]}
    wrong = []

    def go(query, expected):
        for _ in range(5):
            _, envelope = server.send(json.dumps({"prompt": query, "top_n": 6}).encode())
            wrong.extend([(query, names(envelope))] if names(envelope) != expected else [])
    threads = [threading.Thread(target=go, args=item) for item in asked.items()]
    [t.start() for t in threads]
    [t.join() for t in threads]
    records = server.wait_for_traces(20)
    # A burst may send a request on to Claude, which is allowed. It may never mix two shoppers' answers.
    assert all(n == [p["name"] for p in PICNIC] for _, n in wrong)
    assert len({r["request_id"] for r in records}) == 20
    assert server.provider.calls == sum(r["attempt_count"] for r in records) == 5 + len(wrong)
    assert server.router.idle.qsize() <= 4


@pytest.mark.parametrize("provider, status, code", [
    (FakeClaude(error=AppError("UPSTREAM_ERROR", "The Claude API request timed out.", True)), 502, "UPSTREAM_ERROR"),
    (FakeClaude(stop_reason="refusal"), 422, "MODEL_REFUSAL"), (FakeClaude(stop_reason="max_tokens"), 502, "INCOMPLETE_OUTPUT"),
    (FakeClaude(text="not json"), 502, "INVALID_MODEL_OUTPUT"), (FakeClaude(products=[{"name": "x"}]), 502, "INVALID_MODEL_OUTPUT")])
def test_a_failed_fallback_ends_the_request(start, provider, status, code):
    provider.payloads.clear()
    got, envelope, trace = start(provider=provider).ask("Tim Tam Raspberry 175g")
    assert (got, envelope["error"]["code"], envelope["schema_version"]) == (status, code, "1.0")
    assert provider.calls == trace["attempt_count"] == 1 and trace["answer_source"] is None
    assert trace["provider_call_ms"] is not None and trace["route_reason"] == "no_matching_listing"


# --- keeping the shopper's constraints on Claude's answer -----------------------------------------------------------

def item(name, description="A grocery product.", reason="It fits."):
    return {"name": name, "description": description, "reason": reason}


@pytest.mark.parametrize("prompt, suggestions, kept", [
    ("chocolate biscuits but no caramel", [item("Arnott's Tim Tam Caramel"), item("Arnott's Tim Tam Original"),
        item("Arnott's Royals", "Biscuits with a caramel layer."), item("Choc Ripple", "Plain, with no caramel."),
        item("Choc Slice", "A caramel-free slice.")], [1, 3, 4]),
    ("Tim Tam Raspberry 175g", [item(CARAMEL), item("Arnott's Tim Tam Raspberry"), item(ORIGINAL),
        item("Arnott's Iced VoVo", "Biscuits with raspberry jam.")], [1, 3]),
    ("Oatly Organic 1L", [item("Oatly Oat Milk Barista Edition"), item("Oatly Organic Oat Drink"), item("Vitasoy Oat Milk")], [1, 2]),
    ("Oatly 2 x 1L", [item("Oatly Oat Milk", "A single 2 L carton."), item("Oatly Oat Drink", "Sold in 1 L cartons.")], [1]),
    ("Weet-Bix 2kg", [item(WEETBIX, "Cereal in a 575 g pack."), item("Vita Brits", "Wheat biscuit cereal.")], [1]),
    ("Weet-Bix but not 575g", [item(WEETBIX, "Cereal in a 575g pack."), item(WEETBIX + " Family", "A 1.2 kg pack.")], [1]),
    ("Vegemite, not the gluten-free one", [item("Vegemite Gluten Free Spread"), item("Vegemite Spread")], [1]),
    ("peppermint or raspberry slice", [item("Mint Slice"), item("Raspberry Slice"), item("Caramel Slice")], [0, 1]),
    ("chocolate or raspberry muffins", [item("White Chocolate Muffins"), item("Blueberry Muffins")], [0]),
    ("zesty or raspberry slice", [item("Lemon Zest Slice"), item("Raspberry Slice")], [0, 1]),
    ("mint tea", [item("Twinings Pure Peppermint Tea"), item("Dilmah Green Tea")], [0]),
    ("milk for coffee without dairy", [item("Oatly Barista", "Contains no dairy."), item("Vitasoy", "A non-dairy soy milk."),
        item("Pauls Milk", "Full cream dairy milk.")], [0, 1]),
    ("muesli bars without nuts", [item("Hazelnut Bar"), item("Oat Bar", "Made with almonds."), item("Fruit Bar")], [2]),
    ("biscuits for the office", [item(CARAMEL), item("Scotch Finger")], [0, 1]),
])
def test_only_demonstrable_conflicts_are_removed(prompt, suggestions, kept):
    output = {"interpreted_description": "x", "assumptions": [], "products": suggestions, "shortfall_reason": None}
    result, removed = keep_constraints(output, prompt, len(suggestions))
    assert [p["name"] for p in result["products"]] == [suggestions[i]["name"] for i in kept]
    assert removed == len(suggestions) - len(kept)
    assert (result["shortfall_reason"] is None) == (removed == 0)


def test_unconfirmed_suitability_is_never_asserted(start):
    provider = FakeClaude([item(DOUBLE, "Vegan chocolate biscuits.", "Suitable for vegans."),
                           item("Oreo Original", "Cream-filled biscuits. Safe for vegans!", "Vegan friendly.")])
    _, envelope, trace = start(provider=provider).ask("Tim Tam Double Coat for vegans")
    [product] = envelope["data"]["products"]  # the named product's listing says nothing about vegans
    assert product == {"rank": 1, "name": "Oreo Original", "description": f"Cream-filled biscuits. {CHECK_LABEL}",
                       "reason": "It may fit your description."}
    assert trace["suggestions_removed"] == 1 and envelope["data"]["shortfall_reason"]


def test_nothing_safe_left_is_an_empty_success(start):
    status, envelope, trace = start(provider=FakeClaude([item(CARAMEL), item(ORIGINAL)])).ask("Tim Tam Raspberry 175g", 2)
    assert status == 200 and envelope["data"]["products"] == [] and envelope["data"]["returned_n"] == 0
    assert envelope["data"]["shortfall_reason"] == "No suggestion could be confirmed against everything you asked for."
    assert trace["suggestions_removed"] == 2 and trace["attempt_count"] == 1


def test_a_separately_labelled_variant_survives_with_the_label_note():
    output = {"interpreted_description": "x", "assumptions": ["Weet-Bix is suitable for coeliacs."], "shortfall_reason": None,
              "products": [item("Sanitarium Gluten Free Weet-Bix"), item(WEETBIX)]}
    result, removed = keep_constraints(output, "Weet-Bix suitable for coeliacs", 2, {"weetbix"})
    assert [p["name"] for p in result["products"]] == ["Sanitarium Gluten Free Weet-Bix"] and removed == 1
    assert result["products"][0]["description"].endswith(CHECK_LABEL) and result["assumptions"] == []


def test_a_picnic_answer_keeps_every_suggestion(start):
    _, envelope, trace = start().ask("something easy to pack for a vegetarian picnic")
    assert names(envelope) == [p["name"] for p in PICNIC] and trace["suggestions_removed"] == 0
    assert all(p["description"].endswith(CHECK_LABEL) for p in envelope["data"]["products"])


# --- contract, configuration and privacy ----------------------------------------------------------------------------

@pytest.mark.parametrize("mutate", [
    lambda e: e.update(schema_version="1.0"), lambda e: e.update(schema_version="1.2"),
    lambda e: e["data"].update(product_source="model_suggestion"), lambda e: e["data"].update(provider_mode="mock"),
    lambda e: e["data"].update(shortfall_reason=None), lambda e: e["data"].update(returned_n=2),
    lambda e: e["data"]["products"][0].update(rank=2), lambda e: e["data"]["products"][0].update(price="4.50"),
    lambda e: e["data"].update(products=[], returned_n=0), lambda e: e.update(request_id="x"),
    lambda e: e.update(status="error")])
def test_version_and_source_cannot_be_mixed(mutate):
    validate_public(FIXTURE, 6)
    envelope = copy.deepcopy(FIXTURE)
    mutate(envelope)
    with pytest.raises(AppError):
        validate_public(envelope, 6)


def test_traces_hold_no_shopper_or_product_text(start):
    server = start()
    for query in ("Tim Tam Double Coat 200g", "Tim Tams without caramel", "Oatly Organic 1L", "zebra marmalade"):
        server.ask(query)
    words = set(re.findall(r"[a-z0-9]+", json.dumps([list(r.values()) for r in server.traces()]).casefold()))
    assert not words & {"tim", "tam", "caramel", "oatly", "organic", "zebra", "marmalade", "arnott", "7029292", "coles", "tester"}


def test_simultaneous_requests_each_keep_their_trace(tmp_path):
    path = tmp_path / "t.jsonl"
    threads = [threading.Thread(target=lambda n: [append_trace({"n": n, "i": i}, path) for i in range(100)], args=(n,))
               for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len({line for line in path.read_text(encoding="utf-8").splitlines() if json.loads(line)}) == 800


@pytest.mark.parametrize("env", [{"STARFISH_RETRIEVAL_MODE": "Serve"}, {"STARFISH_RETRIEVAL_MODE": "on"},
                                 {"STARFISH_RETRIEVAL_MODE": "serve", "STARFISH_DATABASE_URL": ""},
                                 {"STARFISH_RETRIEVAL_MODE": "shadow", "STARFISH_RETRIEVAL_BUDGET_MS": "0"},
                                 {"STARFISH_RETRIEVAL_MODE": "shadow", "STARFISH_RETRIEVAL_BUDGET_MS": "fast"}])
def test_bad_retrieval_settings_stop_the_live_server(monkeypatch, env):
    from shopping_assistant import server
    monkeypatch.setattr(server, "load_dotenv", lambda *a, **k: None)
    for key, value in {"ANTHROPIC_API_KEY": "test-key", "ANTHROPIC_MODEL": "m", "STARFISH_TESTER_CODE": "c",
                       "STARFISH_DATABASE_URL": "postgresql://unused", **env}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(server, "BoundedThreadingHTTPServer", _fail(AssertionError("started")))
    with pytest.raises(AppError) as exc:
        server.main(["--mode", "live", "--port", "0"])
    assert exc.value.code == "CONFIG_ERROR" and "postgresql" not in exc.value.message


<<<<<<< HEAD
def test_no_retrieval_code_loads_unless_the_live_server_enables_it():
    code = """
import os, sys
from shopping_assistant import server
server.load_dotenv = lambda *a, **k: None
class Stop:
    def __init__(self, *a): pass
    def serve_forever(self): pass
server.BoundedThreadingHTTPServer = Stop
for mode, retrieval_mode in (("mock", "serve"), ("live", "off"), ("live", "")):
    os.environ["STARFISH_RETRIEVAL_MODE"] = retrieval_mode
    server.main(["--mode", mode])
print([m for m in sys.modules if "retrieval" in m or "catalogue" in m or m in ("psycopg", "torch")])
"""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m",
           "STARFISH_TESTER_CODE": "c"}
    done = subprocess.run([sys.executable, "-c", code], env=env, text=True, capture_output=True, timeout=120)
    assert done.stdout.splitlines()[-1] == "[]", done.stderr


=======
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_warm_up_loads_once_and_never_downloads(monkeypatch):
    monkeypatch.setattr(retrieval, "ALLOW_DOWNLOAD", True)  # restored afterwards
    loads = []
    monkeypatch.setattr(retrieval, "encode", lambda texts: loads.append(retrieval.ALLOW_DOWNLOAD))
    router = make_router("serve", {"STARFISH_DATABASE_URL": "postgresql://unused"})
    router.connect = FakeConn
    assert router.model == "model_loading"
    router.start().join(5)
    assert router.model == "ready" and loads == [False] and router.idle.qsize() == 2  # connected and indexed already
    router.connect = _fail(DatabaseError())
    router.start().join(5)
    assert router.model == "ready"  # a database that is down is reported by each request, and can come back
    monkeypatch.setattr(retrieval, "encode", _fail(OSError("not cached")))
    router.start().join(5)
    assert router.model == "model_unavailable"
    router.close()


def test_load_model_refuses_to_download_when_told(monkeypatch):
    asked = []

    def missing(*args, **kwargs):
        asked.append(kwargs.get("local_files_only", False))
        raise OSError("not cached")
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=missing))
    monkeypatch.setattr(retrieval, "ALLOW_DOWNLOAD", False)
    with pytest.raises(OSError):
        retrieval.load_model.__wrapped__()
    assert asked == [True]


def test_the_benchmark_marks_the_wrong_product_pack_or_absent_answer_as_wrong(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "Scripts"))
    from routing_bench import verdict
    stored = {"ids": {"Weet-Bix": "wb", "Weet-Bix Multi-grain": "mg"},
              "packs": {"wb": {"1": (575, "g"), "2": (1200, "g")}, "mg": {"3": (575, "g")}}}

    def shown(*packs):
        return [{"name": "Weet-Bix", "description": f"Wheat biscuits, {' or '.join(packs)} pack."}]

    old = {"query": "Weet-Bix 575g", "expected": ["wb", "mg"]}  # a Step 3.2 label: products, no packs
    assert verdict(old, shown("575 g"), stored) is None
    assert "wrong pack" in verdict(old, shown("1.2 kg"), stored) and "wrong pack" in verdict(old, shown("575 g", "1.2 kg"), stored)
    assert verdict({**old, "query": "Weet-Bix"}, shown("575 g", "1.2 kg"), stored) is None
    new = {"query": "Weet-Bix 575g", "ids": ["wb"], "packs": {"wb": ["1"]}}
    assert verdict(new, shown("575 g"), stored) is None and "wrong pack" in verdict(new, shown("1.2 kg"), stored)
    assert "incomplete" in verdict({**new, "ids": ["wb", "mg"]}, shown("575 g"), stored)
    assert "nothing" in verdict({"query": "x", "expected": []}, shown("575 g"), stored)
    assert "wrong products" in verdict({**old, "expected": ["mg"]}, shown("575 g"), stored)
