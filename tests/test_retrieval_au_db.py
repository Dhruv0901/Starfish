"""Opt-in Step 3.2 checks against real PostgreSQL + pgvector and the real model (no Claude, no downloads).

Run with STARFISH_DB_TESTS=1 (docs/setup.md, Local retrieval). Each run drops and recreates the separate databases
starfish_test_au and starfish_test_upgrade; the development database is never touched. conftest blocks Python
sockets here too, so a search that tried to fetch a page or call Claude would fail (libpq is not affected).
"""

import copy
import os
import tomllib

import pytest

<<<<<<< HEAD
from shopping_assistant import ROOT
=======
from shopping_assistant import INPUTS, ROOT

from private_inputs import require_inputs

require_inputs()
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3

pytestmark = pytest.mark.skipif(os.environ.get("STARFISH_DB_TESTS") != "1",
                                reason="opt-in: set STARFISH_DB_TESTS=1 with the Docker database running")

<<<<<<< HEAD
RAW = tomllib.loads((ROOT / "data" / "au-listings.toml").read_text(encoding="utf-8"))["products"]
=======
RAW = tomllib.loads((INPUTS / "au-listings.toml").read_text(encoding="utf-8"))["products"]
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3


def _fresh(name):
    import psycopg
    from dotenv import load_dotenv
    from psycopg.conninfo import make_conninfo

    load_dotenv(ROOT / ".env", override=False)
    url = os.environ["STARFISH_DATABASE_URL"]
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {name}")
    return psycopg.connect(make_conninfo(url, dbname=name), autocommit=True)


@pytest.fixture(scope="module")
def catalogue():
    from shopping_assistant.retrieval import load_catalogue
    return load_catalogue()


@pytest.fixture(scope="module")
def conn(catalogue):
    pytest.importorskip("psycopg")
    from shopping_assistant.retrieval import migrate, seed

    with _fresh("starfish_test_au") as c:
        assert migrate(c) == ["001_catalogue.sql", "002_au_catalogue.sql", "003_au_evidence.sql", "004_search_cache_invalidation.sql"] and migrate(c) == []
        assert seed(c, catalogue)["branded_embedded"] == 0
        yield c


def snapshot(conn):
    """Every branded row, listing and vector, as stored."""
    return [conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in ("branded_products", "listings", "branded_embeddings")]


def hashes(conn):
    return dict(conn.execute("SELECT product_id, input_hash FROM branded_embeddings").fetchall())


def test_upgrade_keeps_an_existing_step_31_database(catalogue):
    from shopping_assistant.retrieval import MIGRATIONS_DIR, _UPSERT_PRODUCT, _product_row, migrate

    with _fresh("starfish_test_upgrade") as c:
        c.execute((MIGRATIONS_DIR / "001_catalogue.sql").read_text(encoding="utf-8"))
        c.execute("CREATE TABLE schema_migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        c.execute("INSERT INTO schema_migrations (name) VALUES ('001_catalogue.sql')")
        c.execute(_UPSERT_PRODUCT, _product_row(catalogue[0]))
        assert migrate(c) == ["002_au_catalogue.sql", "003_au_evidence.sql", "004_search_cache_invalidation.sql"] and migrate(c) == []
        assert c.execute("SELECT id FROM products").fetchall() == [(catalogue[0]["id"],)]
        assert c.execute("SELECT count(*) FROM branded_products").fetchone()[0] == 0


def test_import_then_reimport_is_a_no_op(conn):
    from shopping_assistant.retrieval_au import import_batch

    assert import_batch(conn, RAW) == {"products": 11, "listings": 12, "products_written": 11, "listings_written": 12,
                                       "embedded": 11}
    assert conn.execute("SELECT count(*), count(DISTINCT concept_id) FROM branded_products").fetchone() == (11, 4)
    assert conn.execute("SELECT evidence, count(*) FROM listings GROUP BY 1 ORDER BY 1").fetchall() == [
        ("rechecked", 4), ("supplied", 8)]
    vectors = conn.execute("SELECT count(*), min(vector_dims(embedding)), min(vector_norm(embedding)), "
                           "max(vector_norm(embedding)) FROM branded_embeddings").fetchone()
    assert vectors[:2] == (11, 384) and 0.999 < vectors[2] <= vectors[3] < 1.001
    before = snapshot(conn)
    assert import_batch(conn, RAW) == {"products": 11, "listings": 12, "products_written": 0, "listings_written": 0,
                                       "embedded": 0}
    assert snapshot(conn) == before


def test_unchanged_concept_reseed_keeps_branded_data(conn, catalogue):
    from shopping_assistant.retrieval import seed

    before = snapshot(conn)
    assert seed(conn, catalogue) == {"products": 150, "embedded": 0, "deleted": 0, "rebuilt": False,
                                     "branded_embedded": 0}
    assert snapshot(conn) == before


def test_partial_pack_correction_writes_one_listing_and_embeds_nothing(conn):
    from shopping_assistant.retrieval_au import import_batch

    before = hashes(conn)
    weet_bix = copy.deepcopy(next(p for p in RAW if p["id"] == "weet-bix"))
    weet_bix["listings"][1]["pack"] = "1.25kg"
    assert import_batch(conn, [weet_bix]) == {"products": 1, "listings": 2, "products_written": 0,
                                              "listings_written": 1, "embedded": 0}
    assert conn.execute("SELECT pack_quantity FROM listings WHERE retailer_item_id = '9393015'").fetchone() == (1250,)
    assert conn.execute("SELECT count(*) FROM listings").fetchone()[0] == 12  # absent listings are never deleted
    assert hashes(conn) == before
    assert import_batch(conn, RAW)["listings_written"] == 1


def test_a_supplied_only_batch_keeps_a_recheck(conn):
    from shopping_assistant.retrieval_au import import_batch

    spread = copy.deepcopy(next(p for p in RAW if p["id"] == "vegemite-spread"))
    del spread["listings"][0]["rechecked_on"]
    assert import_batch(conn, [spread])["listings_written"] == 0
    assert conn.execute("SELECT evidence FROM listings WHERE retailer_item_id = '5998852'").fetchone() == ("rechecked",)


def test_text_changes_re_embed_only_the_affected_products(conn, catalogue):
    from shopping_assistant.retrieval import seed
    from shopping_assistant.retrieval_au import import_batch

    before = hashes(conn)
    aliased = copy.deepcopy(RAW)
    aliased[0]["aliases"] = ["test alias"]
    assert import_batch(conn, aliased)["embedded"] == 1
    assert [pid for pid, h in hashes(conn).items() if h != before[pid]] == ["vegemite-spread"]
    assert import_batch(conn, RAW)["embedded"] == 1 and hashes(conn) == before

    edited = copy.deepcopy(catalogue)
    next(p for p in edited if p["id"] == "yeast-extract-spread")["description"] += " Sold in jars."
    result = seed(conn, edited)
    assert (result["embedded"], result["branded_embedded"]) == (1, 3)  # the concept and its three variants
    assert sorted(pid for pid, h in hashes(conn).items() if h != before[pid]) == [
        "vegemite-40-salt-reduced", "vegemite-gluten-free", "vegemite-spread"]
    assert seed(conn, catalogue)["branded_embedded"] == 3 and hashes(conn) == before


def test_conflicts_and_failures_write_nothing(conn, catalogue):
    from shopping_assistant.retrieval import seed
    from shopping_assistant.retrieval_au import import_batch

    before = snapshot(conn)
    moved = copy.deepcopy(RAW[1:2])
    moved[0]["listings"].append(RAW[0]["listings"][0] | {"title": moved[0]["name"]})  # the 380 g jar would move to the salt reduced variant
    relinked = copy.deepcopy(RAW[:1])
    relinked[0]["concept"] = "smooth-peanut-butter"
    renamed = copy.deepcopy(RAW[:1])
    renamed[0]["id"] = "vegemite-spread-copy"
    renamed[0]["listings"][0] |= {"item_id": "1", "url": "https://www.coles.com.au/product/x-1"}
    unknown = copy.deepcopy(RAW[:1])
    unknown[0]["concept"] = "no-such-concept"
    for batch, message in ((moved, "belong to another product"), (relinked, "another concept"),
                           (renamed, "stored product"), (unknown, "unknown concept")):
        with pytest.raises(ValueError, match=message):
            import_batch(conn, batch)
    new = copy.deepcopy(RAW[:1])
    new[0] |= {"id": "vegemite-spread-new", "name": "Vegemite Spread New", "line": "Spread"}
    new[0]["listings"][0] |= {"title": new[0]["name"], "item_id": "2", "url": "https://www.coles.com.au/product/x-2"}
    with pytest.raises(ValueError, match="finite unit vector"):
        import_batch(conn, new, embed=lambda texts: [[float("nan")] * 384 for _ in texts])
    with pytest.raises(ValueError, match="cannot remove concepts"):
        seed(conn, [p for p in catalogue if p["id"] != "yeast-extract-spread"])
    assert snapshot(conn) == before


def test_vectors_of_another_version_are_never_searched_and_get_replaced(conn):
    from shopping_assistant.retrieval_au import import_batch, search_au

    conn.execute("UPDATE branded_embeddings SET version = 'old-model@0/branded-text-v0'")
    with pytest.raises(RuntimeError, match="No branded embeddings"):
        search_au(conn, "something oat based that froths for a flat white")
    assert import_batch(conn, RAW)["embedded"] == 11


ACCEPTANCE = [
    "Vegemite", "that black spread for toast with less salt", "gluten free Vegemite 235g",
    "Arnotts Tim Tam double coat", "Tim Tam", "weetbix 1200 g", "something oat based that froths for a flat white",
    "Vegemite 40% Salt Reduced 999 g", "baking paper", "milk for coffee without dairy", "printer paper"]
OAT_MILKS = {"minor-figures-barista-oat-milk", "oatly-barista-edition", "coles-barista-oat-milk"}


@pytest.mark.parametrize("query", ACCEPTANCE)
def test_required_searches(conn, query):
    from shopping_assistant.retrieval_au import search_au

    out = search_au(conn, query, debug=True)
    ids = [r["product_id"] for r in out["results"]]
    packs = [[x["retailer_item_id"] for x in r["listings"]] for r in out["results"]]
    if query == "Vegemite":
        assert ids and all(i.startswith("vegemite") for i in ids)  # no rice vermicelli or other filler
    elif query == "that black spread for toast with less salt":
        assert ids[0] == "vegemite-40-salt-reduced"
    elif query == "gluten free Vegemite 235g":
        assert ids == ["vegemite-gluten-free"] and packs == [["3447643"]] and out["status"] == "exact"
    elif query == "Arnotts Tim Tam double coat":
        assert ids == ["tim-tam-double-coat"]
    elif query == "Tim Tam":
        assert out["status"] == "candidates" and set(ids) == {"tim-tam-original", "tim-tam-double-coat",
                                                              "tim-tam-caramel"}
    elif query == "weetbix 1200 g":
        assert ids[0] == "weet-bix" and packs[0] == ["9393015"]
        grouped = search_au(conn, "weetbix")["results"][0]
        assert [x["retailer_item_id"] for x in grouped["listings"]] == ["2001784", "9393015"]
    elif query == "something oat based that froths for a flat white":
        assert ids and ids[0] in OAT_MILKS and set(ids) <= OAT_MILKS
    elif query == "Vegemite 40% Salt Reduced 999 g":
        assert ids == [] and out["status"] == "no_matching_listing"
    elif query == "baking paper":
        assert ids == [] and out["status"] == "concept_only" and out["concept"]["id"] == "baking-paper"
    elif query in ("milk for coffee without dairy", "printer paper"):
        assert ids == [] and out["status"] != "exact"
    names = dict(conn.execute("SELECT id, name FROM branded_products").fetchall())
    assert all(r["name"] == names[r["product_id"]] for r in out["results"])  # names come from stored records


def test_direct_lookup_needs_no_embeddings(conn, monkeypatch):
    import shopping_assistant.retrieval_au as au

    def broken(texts):
        raise AssertionError("encoding must not run for a named product")

    monkeypatch.setattr(au, "encode", broken)
    for mode in ("hybrid", "semantic"):
        out = au.search_au(conn, "weetbix 1200 g", mode=mode, debug=True)
        assert [r["product_id"] for r in out["results"]] == ["weet-bix"] and out["fast_path"]
        assert "encode_ms" not in out["timings_ms"]
        assert au.search_au(conn, "baking paper", mode=mode)["status"] == "concept_only"


@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_search_is_deterministic_without_duplicates(conn, mode):
    from shopping_assistant.retrieval_au import search_au

    for query in ACCEPTANCE + ["chocolate biscuits", "Oatly", "brekkie biscuits made of wheat"]:
        first = search_au(conn, query, 6, mode, debug=True, fast=False)
        again = search_au(conn, query, 6, mode, debug=True, fast=False)
        assert [r | {"scores": None} for r in again["results"]] == [r | {"scores": None} for r in first["results"]]
        ids = [r["product_id"] for r in first["results"]]
        assert len(ids) == len(set(ids)) <= 6 and [r["rank"] for r in first["results"]] == list(range(1, len(ids) + 1))


def test_evidence_updates_and_cache_visibility(conn):
    """A different DB session sees commits only. In-flight readers never poison the index."""
    import psycopg
    from shopping_assistant.retrieval_au import import_batch, preflight, search_au

    def quantity(c):
        result = search_au(c, "Vegemite Spread 380g", mode="keyword")
        return [s["pack"]["quantity"] for r in result["results"] for s in r["listings"]]

    spread = copy.deepcopy(RAW[:1])
    listing = spread[0]["listings"][0]
    listing["pack"] = "390g"
    with psycopg.connect(conn.info.dsn, autocommit=True) as reader:
        assert quantity(reader) == [380]
        plan = preflight(conn, spread)
        assert plan["ok"] and plan["listings"]["update"] == ["coles:5998852"]
        assert quantity(conn) == [380]
        with conn.transaction(force_rollback=True):
            assert import_batch(conn, spread)["embedded"] == 0
            assert quantity(conn) == [] and quantity(reader) == [380]
        assert quantity(conn) == [380]
        with conn.transaction():
            assert import_batch(conn, spread)["listings_written"] == 1
            assert quantity(reader) == [380]
        assert quantity(reader) == []
        assert conn.execute("SELECT evidence FROM listings WHERE retailer_item_id='5998852'").fetchone() == ("supplied",)
        previous = conn.execute("SELECT previous FROM listing_history WHERE retailer_item_id='5998852' "
                                "ORDER BY revision DESC LIMIT 1").fetchone()[0]
        assert previous["pack_quantity"] == 380 and previous["evidence"] == "rechecked"
        assert import_batch(conn, RAW)["listings_written"] == 1 and quantity(reader) == [380]
        assert import_batch(conn, RAW)["listings_written"] == 0


@pytest.mark.parametrize("field, value", [
    ("title", "Spread Vegemite"), ("url", "https://www.coles.com.au/product/spread-5998852")])
def test_new_observation_never_borrows_an_old_recheck(conn, field, value):
    from shopping_assistant.retrieval_au import import_batch

    changed = copy.deepcopy(RAW[:1])
    changed[0]["listings"][0][field] = value
    del changed[0]["listings"][0]["rechecked_on"]
    with conn.transaction(force_rollback=True):
        assert import_batch(conn, changed)["embedded"] == 0
        assert conn.execute("SELECT rechecked_on FROM listings WHERE retailer_item_id='5998852'").fetchone() == (None,)


def test_normalised_ownership_checked_before_writes(conn):
    from shopping_assistant.retrieval_au import import_batch, preflight

    other = copy.deepcopy(RAW[:1])
    other[0].update(id="other", brand="VEGEMITE", name="VEGEMITE-SPREAD")
    other[0]["listings"][0].update(item_id="999", url="https://www.coles.com.au/product/test-999")
    before = snapshot(conn)
    assert preflight(conn, other)["conflicts"]
    with pytest.raises(ValueError, match="stored product"):
        import_batch(conn, other)
    assert snapshot(conn) == before


def test_au_default_debug_parity_and_degraded_search(conn, monkeypatch):
    from shopping_assistant import retrieval_au as au

    query = "Timtams with two layers of chocolate"
    named = au.search_au(conn, "Tim Tam caramel 175g", debug=True)
    assert named["status"] == "exact" and not named["model_used"]
    full = au.search_au(conn, query, debug=True)
    assert full["route"] == "hybrid" and full["model_used"]
    assert full["results"][0]["product_id"] == "tim-tam-double-coat"
    assert [r["product_id"] for r in au.search_au(conn, query)["results"]] == [r["product_id"] for r in full["results"]]

    def unavailable():
        raise OSError("sensitive local information")

    monkeypatch.setattr(au, "load_model", unavailable)
    out = au.search_au(conn, "Tim Tam Dark Mint", debug=True)
    assert not out["results"] and out["degraded"] == "keyword_fallback" and "sensitive" not in str(out)
    assert au.search_au(conn, query)["results"][0]["product_id"] == "tim-tam-double-coat"
    with pytest.raises(OSError):
        au.search_au(conn, query, fast=False)


def test_upgrade_from_002_with_observed_rows(catalogue, tmp_path, monkeypatch):
    from shopping_assistant import retrieval as r
    from shopping_assistant.retrieval_au import import_batch

    for path in sorted(r.MIGRATIONS_DIR.glob("00[12]_*")):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    with _fresh("starfish_test_upgrade") as c:
        with monkeypatch.context() as m:
            m.setattr(r, "MIGRATIONS_DIR", tmp_path)
            assert r.migrate(c) == ["001_catalogue.sql", "002_au_catalogue.sql"]
            r.seed(c, catalogue)
            import_batch(c, RAW)
        before = snapshot(c)
        assert r.migrate(c) == ["003_au_evidence.sql", "004_search_cache_invalidation.sql"] and not r.migrate(c)
        assert snapshot(c) == before


def test_other_process_invalidates_cached_listings(conn):
    """Warm a reader here, then commit a pack-only change in a separate Python interpreter."""
    import subprocess
    import sys

    from shopping_assistant.retrieval_au import import_batch, search_au

    def quantities():
        result = search_au(conn, "Weet-Bix", mode="keyword")
        return [s["pack"]["quantity"] for r in result["results"] if r["product_id"] == "weet-bix"
                for s in r["listings"]]

    assert conn.info.dbname == "starfish_test_au"
    import_batch(conn, RAW)
    assert quantities() == [575, 1200]
    child = """
import tomllib
from shopping_assistant.retrieval import connect
from shopping_assistant.retrieval_au import LISTINGS_PATH, import_batch
products = tomllib.loads(LISTINGS_PATH.read_text(encoding="utf-8"))["products"]
pack = next(p for p in products if p["id"] == "weet-bix")
pack["listings"][0]["pack"] = "576g"
with connect() as db:
    assert db.info.dbname == "starfish_test_au"
    result = import_batch(db, [pack], embed=lambda texts: [])
    assert result["listings_written"] == 1 and result["embedded"] == 0
"""
    # Use the named disposable test database. Do not send the dev connection to the child.
    from psycopg.conninfo import make_conninfo
    url = make_conninfo(os.environ["STARFISH_DATABASE_URL"], dbname=conn.info.dbname)
    try:
        subprocess.run([sys.executable, "-c", child], env={**os.environ, "STARFISH_DATABASE_URL": url}, check=True)
        assert quantities() == [576, 1200]
    finally:
        import_batch(conn, RAW)
    assert quantities() == [575, 1200]
