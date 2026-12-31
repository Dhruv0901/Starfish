"""Offline checks for Step 3.2 Australian search: the starter batch, validation, normalisation and the pure decision
step (direct lookup, constraints, ambiguity, ordering). No database, model or network (conftest blocks sockets)."""

import copy
import datetime
import tomllib

import pytest

<<<<<<< HEAD
from shopping_assistant import ROOT
=======
from shopping_assistant import INPUTS
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant.retrieval import load_catalogue, rrf, text_hash
from shopping_assistant.retrieval_au import (
    LISTINGS_PATH, branded_text, concept_terms, decide, direct_hits, expand, load_batch, parse_pack, parse_query, ranked, squash,
    validate_batch)

<<<<<<< HEAD
=======
from private_inputs import require_inputs

require_inputs()

>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
CATALOGUE = load_catalogue()
CONCEPTS = {c["id"]: c for c in CATALOGUE}
BATCH = load_batch()
RAW = tomllib.loads(LISTINGS_PATH.read_text(encoding="utf-8"))["products"]
<<<<<<< HEAD
BENCH = tomllib.loads((ROOT / "data" / "au-benchmark.toml").read_text(encoding="utf-8"))
=======
BENCH = tomllib.loads((INPUTS / "au-benchmark.toml").read_text(encoding="utf-8"))
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3


def run(query, products=BATCH, lists=None, top_n=6):
    """The decision step as search_au runs it when the database supplies no ranked lists (the fast path)."""
    q = parse_query(query)
    hits = direct_hits(q, products, concept_terms(CATALOGUE))
    return decide(q, products, CATALOGUE, hits, lists or {}, top_n)


def ids(out):
    return [r["product_id"] for r in out["results"]]


def listing_ids(result):
    return [x["retailer_item_id"] for x in result["listings"]]


def test_starter_batch_is_12_listings_11_variants_4_concepts():
    assert len(BATCH) == 11 and len({p["id"] for p in BATCH}) == 11
    assert sum(len(p["listings"]) for p in BATCH) == 12
    assert {p["concept"] for p in BATCH} == {"yeast-extract-spread", "chocolate-cream-biscuits", "wheat-biscuit-cereal",
                                             "barista-oat-milk"} <= set(CONCEPTS)
    by_id = {p["id"]: p for p in BATCH}
    assert by_id["tim-tam-original"]["variant"] == "Original" and by_id["tim-tam-double-coat"]["variant"] == "Double Coat"
    weet_bix = by_id["weet-bix"]["listings"]
    assert [(x["item_id"], x["quantity"], x["unit"]) for x in weet_bix] == [("2001784", 575, "g"), ("9393015", 1200, "g")]
    assert weet_bix[0]["title"] != weet_bix[1]["title"]  # Coles words the two packs differently; both kept
    rechecked = sorted(x["item_id"] for p in BATCH for x in p["listings"] if x["rechecked_on"])
    assert rechecked == ["3447643", "3741980", "5998852", "8655375"]
    assert all(x["supplied_on"] == datetime.date(2026, 12, 13) for p in BATCH for x in p["listings"])


def _bad(change):
    products = copy.deepcopy(RAW)
    change(products)
    return products


@pytest.mark.parametrize("change, message", [
    (lambda ps: ps[1]["listings"].append(copy.deepcopy(ps[0]["listings"][0])), "duplicate retailer item"),
    (lambda ps: ps.append(copy.deepcopy(ps[0]) | {"name": "Other", "listings": []}), "at least one"),
    (lambda ps: ps[1].update(id="vegemite-spread"), "duplicate id"),
    (lambda ps: ps[1].update(variant=None), "duplicate brand, line and variant"),
    (lambda ps: ps[0]["listings"][0].update(item_id="59988A2"), "digits"),
    (lambda ps: ps[0]["listings"][0].update(item_id="5998853"), "match the end of the retailer url"),
    (lambda ps: ps[0]["listings"][0].update(url="https://example.com/product/vegemite-5998852"), "match the end"),
    (lambda ps: ps[0]["listings"][0].update(retailer="woolworths"), "unknown retailer"),
    (lambda ps: ps[0]["listings"][0].update(pack="380oz"), "not a whole amount"),
    (lambda ps: ps[0]["listings"][0].update(pack="0.5g"), "not a whole amount"),
    (lambda ps: [ps[0]["listings"][0].pop(k) for k in ("supplied_on", "rechecked_on")], "supplied_on and/or"),
    (lambda ps: ps[0]["listings"][0].update(supplied_on=datetime.date(2999, 1, 1)), "no later than today"),
    (lambda ps: ps[0]["listings"][0].update(price="5.50"), "fields are"),
    (lambda ps: ps[0].update(price="5.50"), "fields are"),
    (lambda ps: ps[0]["listings"][0].update(title=" "), "non-blank"),
    (lambda ps: ps[0].update(variant="Squeezy"), "not supported by listing title"),
    (lambda ps: ps[0].update(claims=["dairy free"]), "not supported by listing title"),
    (lambda ps: ps[0].update(claims=["vegan"]), "unknown claims"),
    (lambda ps: ps[0].update(concept="Yeast Spread"), "lowercase"),
    (lambda ps: ps.clear(), "no products"),
])
def test_validation_rejects_bad_batches(change, message):
    with pytest.raises(ValueError, match=message):
        validate_batch(_bad(change))


def test_dates_allow_one_day_ahead_for_time_zones():
    tomorrow = datetime.date.today() + datetime.timedelta(days=1)  # Sydney's date on a UTC CI runner
    assert validate_batch(_bad(lambda ps: ps[0]["listings"][0].update(rechecked_on=tomorrow)))
    with pytest.raises(ValueError, match="no later than today"):
        validate_batch(_bad(lambda ps: ps[0]["listings"][0].update(rechecked_on=tomorrow + datetime.timedelta(days=1))))


def test_folding_sizes_and_claims():
    assert squash("Weet-Bix") == squash("Weetbix") == squash("weet bix") == "weetbix"
    assert squash("Arnott's") == squash("ARNOTT’S") == squash("Arnotts")
    assert parse_pack("1.2kg") == parse_pack("weetbix 1200 g") == parse_pack("1.2 kilo") == (1200, "g")
    assert parse_pack("1L") == parse_pack("1000 ml") == parse_pack("1 litre") == (1000, "ml")
    assert parse_pack("Vegemite 40% Salt Reduced") is None and parse_pack("0.5g") is None
    assert parse_pack("380g and more", whole=True) is None
    assert parse_pack("Weet-Bix 1,200g") == parse_pack("1,200 g", whole=True) == (1200, "g")
    assert parse_query("Weet-Bix 1,200g")["whole"] == "weetbix"
    assert "timtam" in parse_query("Tim Tams")["grams"] and "doublecoat" in parse_query("double-coat")["grams"]
    assert parse_query("milk for coffee without dairy")["claims"] == ["dairy free"]
    assert parse_query("non-dairy milk")["claims"] == ["dairy free"]
    assert parse_query("lactose-free milk")["claims"] == ["lactose free"]  # never treated as dairy free
    parsed = parse_query("gluten free Vegemite 235g")
    assert {k: parsed[k] for k in ("size", "claims", "words", "whole")} == {
        "size": (235, "g"), "claims": ["gluten free"], "words": ["gluten", "free", "vegemite"],
        "whole": "glutenfreevegemite"}


def test_required_direct_lookups():
    vegemite = run("Vegemite")[0]
    assert ids(vegemite)[0] == "vegemite-spread" and all(i.startswith("vegemite") for i in ids(vegemite))

    gluten_free = run("gluten free Vegemite 235g")[0]
    assert gluten_free["status"] == "exact" and ids(gluten_free) == ["vegemite-gluten-free"]
    assert listing_ids(gluten_free["results"][0]) == ["3447643"]  # the 235 g salt reduced jar is another variant

    double = run("Arnotts Tim Tam double coat")
    assert ids(double[0]) == ["tim-tam-double-coat"] and double[1]["rejected"]["tim-tam-original"] == "variant"

    tim_tam = run("Tim Tam")[0]
    assert tim_tam["status"] == "candidates"  # plausible variants, none claimed as certain
    assert sorted(ids(tim_tam)) == ["tim-tam-caramel", "tim-tam-double-coat", "tim-tam-original"]

    big = run("weetbix 1200 g")[0]
    assert ids(big)[0] == "weet-bix" and listing_ids(big["results"][0]) == ["9393015"]
    assert listing_ids(run("Weet-Bix")[0]["results"][0]) == ["2001784", "9393015"]  # one result, both packs

    missing = run("Vegemite 40% Salt Reduced 999 g")
    assert missing[0]["results"] == [] and missing[0]["status"] == "no_matching_listing"
    assert missing[1]["rejected"]["vegemite-40-salt-reduced"] == "no listing of that size"

    paper = run("baking paper")[0]
    assert paper == {"status": "concept_only", "concept": {"id": "baking-paper", "name": "Baking paper"}, "results": []}
    assert run("printer paper")[0]["results"] == []


def test_generic_words_and_bare_own_brands_name_nothing():
    assert run("barista oat milk")[1]["exact_matches"] == {}  # a concept's name, not a product's
    assert run("Coles full cream milk")[0]["results"] == []
    assert ids(run("Coles barista oat milk")[0]) == ["coles-barista-oat-milk"]
    assert run("Arnott's")[1]["exact_matches"] == {}  # a brand with lines needs its line


def test_a_word_naming_something_else_stops_an_exact_match():
    for query in ("Oatly chocolate milk", "Minor Figures chocolate milk"):  # the brand alone names the product
        out = run(query)[0]
        assert out["status"] == "no_matching_listing" and out["results"] == []
    # A brand alone does not positively identify its only listed variant.
    assert run("Oatly")[0]["status"] == "candidates" and ids(run("Oatly")[0]) == ["oatly-barista-edition"]
    for query in ("Oatly barista oat drink 1 litre", "Vegemite without gluten", "gluten free Vegemite 235g",
                  "Vegemite no gluten"):  # "no" is also in "Orange juice, no added sugar"
        assert run(query)[0]["status"] == "exact"  # words of the product, its concept, its pack or a claim


def test_a_term_shared_by_two_concepts_names_neither():
    assert concept_terms(CATALOGUE)["berries"] is None  # blueberries and strawberries
    out, info = run("berries")
    assert info["named_concept"] is None and out == {"status": "no_match", "concept": None, "results": []}


def _dairy_fixture(oat_claims):
    """Conflicting dairy candidates, so an empty pool cannot hide a failed exclusion."""
    def product(pid, concept, title, claims, item):
        return {"id": pid, "concept": concept, "brand": "Testco", "line": title.split(" ", 1)[1], "name": title,
                "claims": claims,
                "listings": [{"retailer": "coles", "item_id": item, "title": title, "pack": "1L",
                              "url": f"https://www.coles.com.au/product/{pid}-1l-{item}",
                              "supplied_on": datetime.date(2026, 12, 13)}]}
    return validate_batch([
        product("testco-lactose-free-milk", "lactose-free-milk", "Testco Lactose Free Milk", ["lactose free"], "91"),
        product("testco-full-cream-milk", "full-cream-milk", "Testco Full Cream Milk", [], "92"),
        product("testco-oat-milk", "barista-oat-milk", "Testco Dairy Free Oat Milk", oat_claims, "93")])


def _all_in_pool(products):
    return {"concept_keyword": {p["id"]: (rank, 0.1) for rank, p in enumerate(products, start=1)}}


def test_dairy_free_rejects_dairy_milk_including_lactose_free():
    products = _dairy_fixture(["dairy free"])
    out, info = run("milk for coffee without dairy", products, _all_in_pool(products))
    assert ids(out) == ["testco-oat-milk"]
    assert info["rejected"] == {"testco-full-cream-milk": "no dairy free claim",
                                "testco-lactose-free-milk": "no dairy free claim"}
    lactose = run("lactose free milk", products, _all_in_pool(products))[0]
    assert ids(lactose) == ["testco-lactose-free-milk"]  # lactose free is a different claim


def test_dairy_free_without_label_evidence_confirms_nothing():
    products = _dairy_fixture([])
    out, info = run("milk for coffee without dairy", products, _all_in_pool(products))
    assert out["results"] == [] and out["status"] == "no_confirmed_match" and len(info["rejected"]) == 3


def test_concept_expansion_ties_variants_and_branded_lists_only_reorder():
    rows = [("wheat-biscuit-cereal", "n", "d", 0.5), ("yeast-extract-spread", "n", "d", 0.4)]
    expanded = expand(rows, BATCH)
    assert expanded["weet-bix"] == expanded["weet-bix-multi-grain"] == (1, 0.5)  # two packs, one entry, one rank
    assert expanded["vegemite-spread"] == (2, 0.4) and "tim-tam-original" not in expanded
    lists = {"concept_keyword": expanded, "branded_keyword": {"vegemite-40-salt-reduced": (1, 0.3),
                                                              "tim-tam-caramel": (2, 0.2)}}
    out = run("something for breakfast", lists=lists)[0]
    assert ids(out) == ["vegemite-40-salt-reduced",  # concept rank 2 plus a branded hit beats concept rank 1 alone
                        "weet-bix", "weet-bix-multi-grain",  # tied: the standard variant first, then by name
                        "vegemite-spread", "vegemite-gluten-free"]
    assert "tim-tam-caramel" not in ids(out)  # a branded list never adds a product on its own
    assert run("something for breakfast", lists=lists) == run("something for breakfast", lists=lists)
    assert len(ids(out)) == len(set(ids(out))) == 5
    assert len(ids(run("something for breakfast", lists=lists, top_n=2)[0])) == 2


def test_equal_scores_share_a_rank_and_rrf_accepts_shared_ranks():
    assert ranked([("b", 0.5), ("a", 0.3), ("c", 0.3), ("d", 0.1)]) == {
        "b": (1, 0.5), "a": (2, 0.3), "c": (2, 0.3), "d": (4, 0.1)}
    assert rrf({"a": {"x": 1, "y": 1}, "b": ["y"]}) == [("y", 2 / 61), ("x", 1 / 61)]


def test_branded_text_inherits_the_concept_and_leaves_packs_out():
    p = next(p for p in BATCH if p["id"] == "weet-bix")
    concept = CONCEPTS["wheat-biscuit-cereal"]
    text = branded_text(p, concept)
    assert text.startswith("Sanitarium Weet-Bix. Brand: Sanitarium. Line: Weet-Bix.") and concept["description"] in text
    assert "575" not in text and "Breakfast Cereal" not in text  # packs and listing titles are not embedded
    repacked = copy.deepcopy(p)
    repacked["listings"][1]["quantity"] = 1250
    assert text_hash(branded_text(repacked, concept)) == text_hash(text)
    assert branded_text(p, concept | {"description": "Changed."}) != text


def test_benchmark_is_large_enough_and_kept_out_of_product_text():
    by_id = {p["id"]: p for p in BATCH}
    cases, holdout, absent = BENCH["cases"], BENCH["holdout"], BENCH["absent"]
    assert len(cases) >= 30 and len(absent) >= 10 and holdout
    assert not {c["query"].casefold() for c in cases} & {c["query"].casefold() for c in holdout}
    for case in cases + holdout:
        assert set(case["expected"]) <= set(by_id) and case.get("exact", case["expected"][0]) in case["expected"]
        if "listing" in case:
            assert case["listing"] in [x["item_id"] for x in by_id[case["exact"]]["listings"]]
    texts = [" ".join([branded_text(p, CONCEPTS[p["concept"]]), *p["aliases"]]).casefold() for p in BATCH]
    long_queries = [c["query"].casefold() for c in cases + holdout + absent if len(c["query"].split()) >= 4]
    assert not [q for q in long_queries if any(q in t for t in texts)]
    queries = {c["query"] for c in cases} | {c["query"] for c in absent}
    assert {"Vegemite", "that black spread for toast with less salt", "gluten free Vegemite 235g",
            "Arnotts Tim Tam double coat", "Tim Tam", "weetbix 1200 g",
            "something oat based that froths for a flat white"} <= queries
    assert {"Vegemite 40% Salt Reduced 999 g", "baking paper", "milk for coffee without dairy",
            "printer paper"} <= queries
<<<<<<< HEAD
    assert "Vegemite" in tomllib.loads((ROOT / "data" / "retrieval-benchmark.toml").read_text(encoding="utf-8"))[
=======
    assert "Vegemite" in tomllib.loads((INPUTS / "retrieval-benchmark.toml").read_text(encoding="utf-8"))[
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
        "out_of_catalogue"]  # the Step 3.1 historical case is untouched
