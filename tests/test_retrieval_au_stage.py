"""Public synthetic ingestion and scoring contracts, independent of private research files."""
import json
import tomllib

import pytest

<<<<<<< HEAD
=======
from private_inputs import needs_inputs

>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant.retrieval import load_catalogue
from shopping_assistant.retrieval_au import load_batch, validate_batch
from shopping_assistant.retrieval_au_bench import check_labels, load_cases, score, summarise
from shopping_assistant.retrieval_au_stage import _toml, coverage, prepare, queue


def observation(item="0001", pack="1.2 kg"):
    return dict(product_id="fixture-brown-rice", concept_id="brown-rice", brand="Fixture", line="Brown Rice",
                variant=None, title="Fixture Brown Rice", retailer="coles", retailer_item_id=item, pack=pack,
                source_kind="authorised_export", source_url=f"https://www.coles.com.au/product/test-{item}",
                gtin="000005", review_state="accepted", claims=[], observed_on="2026-01-01")


def test_stage_roundtrip_preserves_zeroes_and_groups_packs():
    rows = [observation(), observation("0002", "500g"), observation()]
<<<<<<< HEAD
    batch, decisions = prepare(rows, load_batch(), {"brown-rice"})
=======
    batch, decisions = prepare(rows, [], {"brown-rice"})
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
    assert [d["decision"] for d in decisions] == ["insert", "insert", "duplicate"]
    checked = validate_batch(tomllib.loads(_toml(batch))["products"])
    assert len(checked) == 1
    assert [(s["item_id"], s["quantity"]) for s in checked[0]["listings"]] == [("0001", 1200), ("0002", 500)]


@pytest.mark.parametrize("change", [
    {"source_url": "https://example.org/test-0001"}, {"retailer_item_id": 1}, {"gtin": 123},
    {"review_state": "pending"}, {"source_kind": "snippet"}, {"claims": ["gluten free"]},
    {"rechecked_on": "2026-01-02"}, {"concept_id": "does-not-exist"}, {"pack": "2 × 1kg"},
    {"line": "Basmati Rice"}, {"display_name": "Fixture Organic Brown Rice"},
])
def test_stage_rejects_unsubstantiated_records(change):
    batch, decisions = prepare([observation() | change], [], {"brown-rice"})
    assert not batch and decisions[0]["decision"] == "rejected"


def test_product_only_evidence_cannot_be_promoted_to_retailer():
    batch, decisions = prepare([observation() | {"source_kind": "manufacturer"}], [], {"brown-rice"})
    assert not batch and decisions[0]["decision"] == "product-only"


def test_conflicting_rows_cannot_overwrite_the_first_observation():
    first = observation()
    rows = [first, observation(pack="500g"), observation("3") | {"product_id": "different", "brand": "fixture"}]
    batch, decisions = prepare(rows, [], {"brown-rice"})
    assert [d["decision"] for d in decisions] == ["insert", "conflict", "conflict"]
    assert len(batch[0]["listings"]) == 1 and batch[0]["listings"][0]["pack"] == first["pack"]


<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_disjoint_queue_and_coverage(tmp_path):
    catalogue, batch = load_catalogue(), load_batch()
    assert queue(tmp_path, batch, catalogue) == dict(A=54, B=36, C=32, D=28)
    ids = []
    for path in tmp_path.glob("*.assignment.json"):
        tasks = json.loads(path.read_text(encoding="utf-8"))
        ids += [item["id"] for item in tasks]
        assert tasks[0]["count"] == 0 and tasks[-1]["count"] == max(t["count"] for t in tasks)
    assert len(ids) == len(set(ids)) == 150
    report = coverage(batch, catalogue)
    assert (report["variants"], report["listings"], report["concepts"], report["rechecked"]) == (11, 12, 4, 4)


<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_default_labels_and_scoring_penalise_wrong_packs_and_forbidden_tails():
    check_labels(load_cases(), {p["id"]: {s["item_id"] for s in p["listings"]} for p in load_batch()})
    label = dict(query="test", expected=["a"], exact="a", listing="1", tags=["exclusion"], forbidden=["b"])
    out = {"status": "exact", "concept": None, "results": [
        {"rank": 1, "product_id": "a", "listings": [{"retailer_item_id": "2"}]},
        {"rank": 2, "product_id": "b", "listings": [{"retailer_item_id": "3"}]}]}
    bad = score(label, out)
    assert bad["false_exact"] and not bad["correct_pack"] and bad["excluded"] == ["b"]
    empty = score(label, dict(status="no_match", concept=None, results=[]))
    assert not empty["ok"] and not empty["top1"]
    summary = summarise([bad, empty, score({"query": "absent"}, out)])
    assert (summary["violations"], summary["false_positives"], summary["false_exact"]) == (1, 1, 2)
    assert summary["top1"] == 1 and summary["top1_of"] == 2 and summary["mrr_at_6"] == 0.5


<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_research_review_keeps_multiple_packs_outside_retail(tmp_path):
    from shopping_assistant.retrieval_au_research import collect
    from shopping_assistant.retrieval_au_stage import jsonl

    queue(tmp_path, load_batch(), load_catalogue())
    source = dict(worker="B", concept_id="brown-rice", brand="Example", line="Brown Rice", variant=None,
                  title="Example Brown Rice", source_kind="manufacturer", source_url="https://example.org/au/rice",
                  observed_on="2026-01-01", retailer=None, retailer_item_id=None)
    rows = [source | {"pack": amount} for amount in ("1kg", "2kg", "5kg", "10kg")]
    decision = dict(worker="B", key="example-rice", decision="accepted", reason="Fixture",
                    source_url=source["source_url"])
    decisions = [decision | {"row": i} for i in (1, 2)] + [decision | {"row": 3, "key": "rice-again"}]
    (tmp_path / "B.jsonl").write_text(jsonl(rows), encoding="utf-8")
    (tmp_path / "review.jsonl").write_text(jsonl(decisions), encoding="utf-8")
    products, held, summary = collect([tmp_path], load_batch())
    assert [h["decision"] for h in held] == ["duplicate", "pending"]
    assert len(products) == 1 and len(products[0]["observations"]) == 2
    assert summary["retailer"]["listings"] == 12 and summary["observed_variants"] == 12
    assert summary["total_concepts_covered"] == 5 and summary["waves"][0]["accepted_per_row"] == 0.25
    assert summary["waves"][0]["remaining_workers"] == ["A", "C", "D"]
    rows[0]["retailer_item_id"] = "0005"
    (tmp_path / "B.jsonl").write_text(jsonl(rows), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid manufacturer"):
        collect([tmp_path], load_batch())
    rows[0].update(source_url="https://example.org/different")
    (tmp_path / "B.jsonl").write_text(jsonl(rows), encoding="utf-8")
    with pytest.raises(ValueError, match="mismatched review"):
        collect([tmp_path], load_batch())
