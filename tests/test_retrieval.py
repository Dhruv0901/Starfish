"""Offline checks for the Step 3.1 seed catalogue, benchmark file, fusion and input rules. No database or model."""

import copy
import re

import pytest

<<<<<<< HEAD
from shopping_assistant import ROOT
=======
from shopping_assistant import INPUTS, ROOT
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant.retrieval import (
    check_vectors, load_catalogue, product_text, rrf, search, text_hash, validate_products)
from shopping_assistant.retrieval_bench import load_cases, percentile, score_case

<<<<<<< HEAD
CATALOGUE = load_catalogue()
CASES, OUT_OF_CATALOGUE = load_cases()


=======
from private_inputs import AVAILABLE, needs_inputs

if AVAILABLE:
    CATALOGUE = load_catalogue()
    CASES, OUT_OF_CATALOGUE = load_cases()


@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_catalogue_has_150_distinct_products_including_the_mobile_demo():
    assert len(CATALOGUE) == 150
    assert len({p["id"] for p in CATALOGUE}) == 150
    assert len({p["name"].casefold() for p in CATALOGUE}) == 150
    demo = re.findall(r"^  '([^|'\n]+)(?:\|[^|'\n]+){3}',$", (ROOT / "mobile" / "src" / "catalog.ts").read_text(encoding="utf-8"), re.M)
    assert len(demo) == 59
    assert {n.casefold() for n in demo} <= {p["name"].casefold() for p in CATALOGUE}


<<<<<<< HEAD
def test_catalogue_is_labelled_illustrative_and_holds_no_retail_data():
    assert "ILLUSTRATIVE DATA" in (ROOT / "data" / "catalogue.toml").read_text(encoding="utf-8")
=======
@needs_inputs
def test_catalogue_is_labelled_illustrative_and_holds_no_retail_data():
    assert "ILLUSTRATIVE DATA" in (INPUTS / "catalogue.toml").read_text(encoding="utf-8")
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
    assert not [p["id"] for p in CATALOGUE if "$" in product_text(p)]


@pytest.mark.parametrize("change, message", [
    (lambda ps: ps.append(copy.deepcopy(ps[0])), "duplicate"),
    (lambda ps: ps[0].update(price="4.50"), "fields must be"),
    (lambda ps: ps[0].update(name=" "), "non-blank"),
    (lambda ps: ps[0].update(uses=[]), "non-blank"),
    (lambda ps: ps[0].update(id="Bananas 1kg"), "lowercase"),
])
<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_validation_rejects_bad_catalogues(change, message):
    products = copy.deepcopy(CATALOGUE)
    change(products)
    with pytest.raises(ValueError, match=message):
        validate_products(products)


<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_product_text_leaves_out_pack_size_and_hashes_stably():
    paper = next(p for p in CATALOGUE if p["id"] == "baking-paper")
    text = product_text(paper)
    assert text.startswith("Baking paper. Also called parchment paper") and "lining baking trays" in text
    assert paper["pack_size"] not in text
    assert text_hash(text) == text_hash(product_text(copy.deepcopy(paper) | {"pack_size": "10 m"}))


<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_benchmark_has_30_answerable_cases_and_keeps_its_sentences_out_of_product_text():
    ids = {p["id"] for p in CATALOGUE}
    assert len(CASES) >= 30 and {c["kind"] for c in CASES} == {"exact", "alias", "indirect", "australian", "alternative"}
    for case in CASES:
        assert set(case["expected"]) | set(case.get("first", [])) | set(case.get("before", [])) | set(case.get("flag", [])) <= ids
    texts = [product_text(p).casefold() for p in CATALOGUE]
    sentences = [c["query"].casefold() for c in CASES if len(c["query"].split()) >= 4]
    assert not [s for s in sentences if any(s in t for t in texts)]
    by_query = {c["query"]: c for c in CASES}
    assert by_query["garbanzo beans"]["first"] == ["chickpeas-tin"]
    assert by_query["liquid for washing dishes by hand"]["before"] == ["dishwashing-liquid", "dishwasher-tablets"]
    assert {"full-cream-milk", "lactose-free-milk"} <= set(by_query["milk for coffee without dairy"]["flag"])
    assert "barista-oat-milk" in by_query["something oat based that froths for a flat white"]["expected"]
    assert OUT_OF_CATALOGUE


def test_rrf_sums_reciprocal_ranks_and_breaks_ties_by_id():
    fused = rrf({"keyword": ["b", "a", "c"], "semantic": ["a", "b", "d"]})
    assert [pid for pid, _ in fused] == ["a", "b", "c", "d"]  # a and b tie on 1/61 + 1/62
    assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62) and fused[2][1] == pytest.approx(1 / 63)
    assert fused == rrf({"keyword": ["b", "a", "c"], "semantic": ["a", "b", "d"]})
    assert len({pid for pid, _ in fused}) == len(fused)


@pytest.mark.parametrize("args", [("", 6, "hybrid"), ("x" * 2001, 6, "hybrid"), ("tea\x00", 6, "hybrid"),
                                  ("tea", 0, "hybrid"), ("tea", 11, "hybrid"), ("tea", True, "hybrid"),
                                  ("tea", 6, "fuzzy")])
def test_search_rejects_bad_input_before_touching_the_database(args):
    with pytest.raises(ValueError):
        search(None, *args)


def test_check_vectors_accepts_only_finite_unit_vectors_of_384():
    check_vectors([[1.0] + [0.0] * 383], 1)
    for bad in ([[0.0] * 384], [[float("nan")] + [0.0] * 383], [[1.0] + [0.0] * 382]):
        with pytest.raises(ValueError):
            check_vectors(bad, 1)
    with pytest.raises(ValueError):
        check_vectors([], 1)


def test_score_case_ranks_checks_and_flags():
    case = {"expected": ["oat", "soy"], "first": ["oat", "soy"], "before": ["oat", "tabs"], "flag": ["cow"]}
    assert score_case(case, ["cow", "soy", "oat"]) == (2, {"first": False, "before": True}, ["cow"])
    assert score_case(case, ["tabs", "oat"]) == (2, {"first": False, "before": False}, [])
    assert score_case(case, ["x"]) == (None, {"first": False, "before": False}, [])
    assert percentile([5, 1, 3, 2, 4], 95) == 5 and percentile([5, 1, 3, 2, 4], 50) == 3
