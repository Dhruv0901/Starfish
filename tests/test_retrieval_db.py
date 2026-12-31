"""Opt-in Step 3.1 checks against real PostgreSQL + pgvector and the real model (no Claude, no downloads).

Needs the Docker database, requirements-retrieval.txt, STARFISH_DATABASE_URL and a model already cached by
one `seed`. Run with STARFISH_DB_TESTS=1 (docs/setup.md, Local retrieval). Each run drops and recreates the
separate database starfish_test, so the development data is never touched.
"""

import copy
import os

import pytest

<<<<<<< HEAD
=======
from private_inputs import AVAILABLE, needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from shopping_assistant import ROOT

pytestmark = pytest.mark.skipif(os.environ.get("STARFISH_DB_TESTS") != "1",
                                reason="opt-in: set STARFISH_DB_TESTS=1 with the Docker database running")

BISCUIT_QUERY = "the paper I put on a tray so my biscuits don't stick"


@pytest.fixture(scope="module")
def conn():
    psycopg = pytest.importorskip("psycopg")
    from dotenv import load_dotenv
    from psycopg.conninfo import make_conninfo

    from shopping_assistant.retrieval import migrate

    load_dotenv(ROOT / ".env", override=False)
    url = os.environ["STARFISH_DATABASE_URL"]
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS starfish_test WITH (FORCE)")
        admin.execute("CREATE DATABASE starfish_test")
    with psycopg.connect(make_conninfo(url, dbname="starfish_test"), autocommit=True) as c:
        assert migrate(c) == ["001_catalogue.sql", "002_au_catalogue.sql", "003_au_evidence.sql", "004_search_cache_invalidation.sql"] and migrate(c) == []  # in order, then a no-op
        yield c


@pytest.fixture(scope="module")
def catalogue():
    from shopping_assistant.retrieval import load_catalogue
<<<<<<< HEAD
    return load_catalogue()
=======
    if AVAILABLE:
        return load_catalogue()
    # Public CI still exercises migrations, embedding, updates, rollback and all three search modes.
    return [dict(id=f"fixture-{i}", name=f"Fixture {i}", description=f"Test coffee {i}",
                 category="Test", subcategory="Coffee", aliases=[], uses=["making coffee"], pack_size="1 kg")
            for i in range(150)]
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3


def stored(conn):
    return dict(conn.execute("SELECT product_id, input_hash FROM product_embeddings").fetchall())


def test_seed_then_reseed_is_a_no_op(conn, catalogue):
    from shopping_assistant.retrieval import seed

    assert seed(conn, catalogue) == {"products": 150, "embedded": 150, "deleted": 0, "rebuilt": False, "branded_embedded": 0}
    count, distinct = conn.execute("SELECT count(*), count(DISTINCT id) FROM products").fetchone()
    assert count == distinct == 150
    vectors = conn.execute("SELECT count(*), min(vector_dims(embedding)), max(vector_dims(embedding)), "
                           "min(vector_norm(embedding)), max(vector_norm(embedding)) FROM product_embeddings").fetchone()
    assert vectors[:3] == (150, 384, 384)
    assert 0.999 < vectors[3] <= vectors[4] < 1.001  # finite, non-zero, normalised

    before = stored(conn)
    assert seed(conn, catalogue) == {"products": 150, "embedded": 0, "deleted": 0, "rebuilt": False, "branded_embedded": 0}
    assert stored(conn) == before


def test_one_changed_record_re_embeds_only_that_record(conn, catalogue):
    from shopping_assistant.retrieval import seed

    before = stored(conn)
    changed = copy.deepcopy(catalogue)
    changed[0]["description"] += " Sold loose."
    assert seed(conn, changed)["embedded"] == 1
    after = stored(conn)
    assert [pid for pid in after if after[pid] != before[pid]] == [changed[0]["id"]]
    assert seed(conn, catalogue)["embedded"] == 1 and stored(conn) == before


def test_a_removed_product_is_deleted_with_its_vector(conn, catalogue):
    from shopping_assistant.retrieval import seed

    gone = catalogue[-1]["id"]
    assert seed(conn, catalogue[:-1]) == {"products": 149, "embedded": 0, "deleted": 1, "rebuilt": False, "branded_embedded": 0}
    assert conn.execute("SELECT count(*) FROM products WHERE id = %s", (gone,)).fetchone()[0] == 0
    assert gone not in stored(conn) and len(stored(conn)) == 149
    assert seed(conn, catalogue) == {"products": 150, "embedded": 1, "deleted": 0, "rebuilt": False, "branded_embedded": 0}


def test_bad_vectors_roll_back_the_whole_seed(conn, catalogue):
    from shopping_assistant.retrieval import seed

    before = stored(conn)
    changed = copy.deepcopy(catalogue)
    changed[1]["description"] += " Changed."
    del changed[2]
    with pytest.raises(ValueError):
        seed(conn, changed, embed=lambda texts: [[float("nan")] * 384 for _ in texts])
    assert stored(conn) == before
    assert conn.execute("SELECT count(*) FROM products").fetchone()[0] == 150


def test_a_new_text_format_rebuilds_every_vector(conn, catalogue):
    from shopping_assistant.retrieval import seed

    conn.execute("UPDATE embedding_version SET text_format = 'product-text-v0'")
    assert seed(conn, catalogue) == {"products": 150, "embedded": 150, "deleted": 0, "rebuilt": True, "branded_embedded": 0}
    assert seed(conn, catalogue)["embedded"] == 0


@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_search_is_deterministic_without_duplicates(conn, mode):
    from shopping_assistant.retrieval import RRF_K, search

    for query in (BISCUIT_QUERY, "garbanzo beans", "milk for coffee without dairy", "AA batteries"):
        first = search(conn, query, 6, mode, debug=True)
        assert search(conn, query, 6, mode, debug=True)["results"] == first["results"]
        ids = [r["id"] for r in first["results"]]
        assert len(ids) == len(set(ids)) <= 6
        assert [r["rank"] for r in first["results"]] == list(range(1, len(ids) + 1))
        for r in first["results"]:
            ranks = [r.get(f"{m}_rank") for m in ("keyword", "semantic")]
            assert r["fused_score"] == pytest.approx(sum(1 / (RRF_K + k) for k in ranks if k), abs=1e-6)


<<<<<<< HEAD
=======
@needs_inputs
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
def test_baking_paper_is_in_the_hybrid_top_six(conn):
    from shopping_assistant.retrieval import search

    result = search(conn, BISCUIT_QUERY, 6, "hybrid", debug=True)
    assert "baking-paper" in [r["id"] for r in result["results"]]
    assert {"keyword_db_ms", "encode_ms", "semantic_db_ms", "fusion_ms", "total_ms"} <= set(result["timings_ms"])
