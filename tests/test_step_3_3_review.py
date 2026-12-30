"""Public offline regressions for the Step 3.3 review. The private label set stays outside Git."""
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from live_http import FakeClaude, LiveServer
from shopping_assistant import ROOT
from shopping_assistant.retrieval_au_query import parse_query
from shopping_assistant.routing import CHECK_LABEL
from shopping_assistant.validation import validate_public
from test_routing import item, no_model, start  # noqa: F401 (pytest fixtures)


def post(server, prompt):
    status, envelope = server.send(json.dumps({"prompt": prompt, "top_n": 6}).encode())
    assert status == 200, envelope
    validate_public(envelope, 6)
    return envelope["data"]


@pytest.mark.parametrize("query, name, explanation", [
    ("muesli bars for someone with a peanut allergy", "Peanut Crunch Bar",
     "A crunchy muesli bar made with peanuts."),
    ("I am allergic to nuts, suggest a snack", "Almond Crunch", "Roasted almonds with salt."),
    ("printer paper", "Viva Paper Towel White", "Two rolls of absorbent kitchen paper towel."),
    ("Oatly 2 x 1L", "Oatly Oat Milk Barista Edition", "A single 1 L carton of oat milk."),
    ("Coles Jasmine Rice 1kg", "Coles Basmati Rice", "A 1 kg bag of Basmati rice."),
    ("Tim Tam Dark 200g", "Arnott's Tim Tam Original", "Milk chocolate biscuits in a 200 g pack."),
    ("no added sugar strawberry jam", "Sweet Jam", "Strawberry jam with added sugar."),
    ("Tim Tams -caramel", "Arnott's Tim Tam Caramel", "Caramel-filled biscuits."),
], ids=["peanut-allergy", "nut-allergy", "paper-type", "multipack", "rice-variety",
        "chocolate-variant", "added-sugar", "minus-exclusion"])
def test_reject_explicit_fallback_conflicts(start, query, name, explanation):
    provider = FakeClaude([item(name, explanation)])
    data = post(start("serve", provider=provider), query)
    assert provider.calls == 1
    assert data["product_source"] == "model_suggestion"
    assert data["products"] == [], data["products"]
    assert data["returned_n"] == 0 and data["shortfall_reason"]


def test_mixed_fallback_removes_only_the_conflict_and_reranks(start):
    provider = FakeClaude([item("Viva Paper Towel White", "Paper towel rolls for spills."),
                           item("Reflex A4 Copy Paper", "Office printer paper.")])
    data = post(start("serve", provider=provider), "printer paper")
    assert provider.calls == 1
    assert [(p["rank"], p["name"]) for p in data["products"]] == [(1, "Reflex A4 Copy Paper")]
    assert data["returned_n"] == 1 and data["shortfall_reason"]


@pytest.mark.parametrize("prompt", [
    "Weet-Bix not multigrain in a 575g pack", "Weet-Bix, not multigrain, 575g", "Weet-Bix 575 g not multigrain",
])
def test_trailing_pack_after_variant_exclusion(start, prompt):
    # Either ask Claude once or serve the standard 575 g product.
    # Do not silently turn a possible 575 g requirement into a 575 g ban.
    provider = FakeClaude([item("Sanitarium Weet-Bix", "Original cereal, 575 g pack.")])
    data = post(start("serve", provider=provider), prompt)
    assert provider.calls <= 1
    assert len(data["products"]) == 1 and "575 g" in data["products"][0]["description"]
    assert "1.2 kg" not in data["products"][0]["description"]


@pytest.mark.parametrize("prompt", ["Weet-Bix but not 575g", "Weet-Bix not the 575g pack", "Weet-Bix without 575g"])
def test_explicit_pack_exclusion_is_still_negative(prompt):
    parsed = parse_query(prompt)
    assert parsed["size"] is None and parsed["denied_sizes"] == [(575, "g")]


@pytest.mark.parametrize("model", ["ready", "model_unavailable"])
def test_allergy_is_scoped_and_applies_during_outages(start, model):
    provider = FakeClaude([item("Crunchy Bar", "An oat snack.", "Contains peanuts."),
                           item("Almond Milk", "An almond drink.", "Safe for allergies.")])
    data = post(start("serve", provider=provider, model=model), "almond milk for someone with a peanut allergy")
    assert provider.calls == 1
    [product] = data["products"]
    assert product["name"] == "Almond Milk" and product["rank"] == 1
    assert product["description"].endswith(CHECK_LABEL) and "Safe" not in product["reason"]


def test_intolerance_and_explicit_multipack_controls(start):
    provider = FakeClaude([item("Milk Drink", "Contains lactose."), item("Oat Drink", "A carton.")])
    data = post(start(provider=provider), "a drink for someone intolerant to lactose")
    assert [p["name"] for p in data["products"]] == ["Oat Drink"]
    provider = FakeClaude([item("Oat Drink", "A pack of 3 cartons of 1 L."), item("Oat Drink Duo", "2 x 1 L.")])
    data = post(start(provider=provider), "oat drink 1L x 2")
    assert [p["name"] for p in data["products"]] == ["Oat Drink Duo"]


def test_trace_reader_waits_for_the_record_terminator(tmp_path):
    server = SimpleNamespace(trace_path=tmp_path / "trace.jsonl")
    server.trace_path.write_text('{"complete": true}\n{"part":', encoding="utf-8")
    assert LiveServer.traces(server) == [{"complete": True}]


@pytest.mark.parametrize("count", [1, 3])
def test_benchmark_rejects_wrong_each_count(count, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "Scripts"))
    from routing_bench import verdict
    stored = {"ids": {"Synthetic Towel": "towel"}, "packs": {"towel": {"pack-id": (2, "each")}}}
    label = {"query": "Synthetic Towel 2 pack", "ids": ["towel"], "packs": {"towel": ["pack-id"]}}
    assert verdict(label, [item("Synthetic Towel", "Paper towels, 2 pack.")], stored) is None
    assert verdict(label, [item("Synthetic Towel", f"Paper towels, {count} pack.")], stored) is not None


def test_empty_database_dry_run_rejects_missing_file(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "Scripts"))
    import load_catalogue
    # to_regclass returns NULL for a database with no tables. No real DB connection.
    connection = SimpleNamespace(
        info=SimpleNamespace(host="internal", dbname="local", server_version=160002),
        execute=lambda *_: SimpleNamespace(fetchone=lambda: (None,)),
    )
    monkeypatch.setattr(load_catalogue, "connect", lambda: nullcontext(connection))
    assert load_catalogue.main(["--target", "internal/local", "--snapshot", "s1",
                                "--batch", str(tmp_path / "missing.toml")]) != 0


def test_validation_precedes_migrations_and_rejects_changed_frozen_rows(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "Scripts"))
    import load_catalogue
    starter = load_catalogue.LISTINGS_PATH
    with pytest.raises(ValueError, match="duplicate"):
        load_catalogue.load(None, "s2", [starter])
    changed = tmp_path / "changed.toml"
    changed.write_text(starter.read_text(encoding="utf-8").replace("2026-12-13", "2026-12-12"), encoding="utf-8")
    with pytest.raises(ValueError, match="approved S0"):
        load_catalogue.check(None, [changed], "s0")


def test_benchmark_checks_later_passes_and_never_counts_errors_as_savings(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "Scripts"))
    from routing_bench import assess, call_counts
    stored = {"ids": {"Towel": "t"}, "packs": {"t": {"id": (2, "each")}}}
    label = {"query": "Towel 2 pack", "ids": ["t"]}

    def sample(count):
        data = {"product_source": "catalogue", "products": [item("Towel", f"{count} pack")]}
        return {"status": 200, "response": {"status": "ok", "data": data},
                "trace": {"answer_source": "catalogue", "attempt_count": 0, "http_write_ok": True}}

    source, issues, wrong = assess(label, "serve", [sample(2), sample(3)], stored)
    assert source is None and "answer changed between passes" in issues
    assert len(wrong) == 1 and "wrong pack" in next(iter(wrong))
    error = {"status": 503, "response": {"status": "error", "data": None}, "trace": {"attempt_count": 0}}
    incomplete = sample(2)
    incomplete["trace"]["http_write_ok"] = False
    samples = [sample(2), error, incomplete]
    assert assess(label, "serve", samples, stored)[1]
    counts = call_counts(samples)
    assert counts["errors"] == 2 and counts["one_call_baseline"] == counts["avoided_calls"] == 1


@pytest.mark.parametrize("mode, calls, source", [
    ("off", 1, "model_suggestion"), ("shadow", 1, "model_suggestion"), ("serve", 0, "catalogue")
])
def test_control_exact_product(start, mode, calls, source):
    provider = FakeClaude()
    data = post(start(mode, provider=provider), "Tim Tam Double Coat 200g")
    assert provider.calls == calls and data["product_source"] == source
    if not calls:
        assert [p["name"] for p in data["products"]] == ["Arnott's Tim Tam Double Coat"]


def test_control_known_exclusion(start):
    provider = FakeClaude()
    data = post(start("serve", provider=provider), "Tim Tams without caramel")
    assert provider.calls == 0
    assert {p["name"] for p in data["products"]} == {"Arnott's Tim Tam Original", "Arnott's Tim Tam Double Coat"}
