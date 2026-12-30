import json

from shopping_assistant import ROOT
from shopping_assistant.smoke import problems, trace_problems

MOCK = json.loads((ROOT / "examples" / "public-response.json").read_text(encoding="utf-8"))
LIVE = {**MOCK, "data": {**MOCK["data"], "provider_mode": "live"}}


def test_live_envelope_passes():
    assert problems(200, LIVE) == []


def test_the_answer_source_must_be_the_expected_one():
    catalogue = json.loads((ROOT / "examples" / "catalogue-response.json").read_text(encoding="utf-8"))
    assert problems(200, catalogue, "catalogue") == []
    assert any("model_suggestion" in p for p in problems(200, LIVE, "catalogue"))
    assert any("'catalogue'" in p for p in problems(200, catalogue))


def test_mock_error_and_bad_status_fail():
    assert any("provider_mode" in p for p in problems(200, MOCK))
    assert problems(502, LIVE)
    error = json.loads((ROOT / "examples" / "error-response.json").read_text(encoding="utf-8"))
    assert problems(400, error)


def test_a_free_claude_answer_needs_evidence_and_permission():
    def found(allow_cached, **trace):
        record = {"request_id": "r", "retrieval_mode": "off", "answer_source": "model_suggestion", "attempt_count": 0} | trace
        return trace_problems([json.dumps(record)], "r", "off", "milk", "model_suggestion", allow_cached)
    hit, shared = {"cache_status": "hit", "cache_kind": "model"}, {"cache_status": "coalesced", "cache_kind": "model"}
    assert found(True, **hit) == found(True, **shared) == [] and found(False, **hit) and found(False, **shared)
    assert found(True) and found(True, cache_status="miss", cache_kind="model") and found(True, cache_status="hit", cache_kind="catalogue")
    assert found(True, attempt_count=1, **hit)  # a hit that also paid is a fault
    assert found(False, attempt_count=1) == []
