"""Opt-in Step 3.4 checks: cache freshness against PostgreSQL + pgvector and the pinned model, with separate readers.

Run with STARFISH_DB_TESTS=1, like test_routing_db.py. Each run recreates its starfish_test* databases. The API reads
through the same SELECT-only role, and every change is made on another connection.
"""

import shutil

import pytest

from live_http import FakeClaude, names
from shopping_assistant.search_cache import SearchCache
from test_retrieval_au_db import _fresh, pytestmark  # noqa: F401 (same opt-in rule)
from test_routing_db import TABLES, conn, loaded, start  # noqa: F401 (pytest fixtures)
from test_search_cache import EXACT, GatedClaude, Shoppers, cache_of, take

DOUBLE = "Arnott's Tim Tam Double Coat"
RENAME = "UPDATE branded_products SET name = 'Renamed Double Coat' WHERE name = %s"
VECTOR_CHANGES = [
    "UPDATE product_embeddings SET embedding = embedding WHERE product_id = 'barista-oat-milk'",
    "UPDATE branded_embeddings SET embedding = (SELECT embedding FROM branded_embeddings ORDER BY product_id LIMIT 1) "
    "WHERE product_id = 'vegemite-spread'",
    "UPDATE embedding_version SET text_format = text_format",
    "INSERT INTO embedding_version SELECT * FROM embedding_version ON CONFLICT DO NOTHING",
    "DELETE FROM branded_embeddings WHERE product_id = 'vegemite-spread'",
    "TRUNCATE branded_embeddings", "TRUNCATE product_embeddings", "TRUNCATE embedding_version"]


@pytest.fixture
def writer(conn, loaded):  # noqa: F811
    """A second connection that commits. Whatever a test changed is put back from a copy, on commit."""
    import psycopg
    tables = [t.strip() for t in TABLES.split(",")][:-1]
    with psycopg.connect(conn.info.dsn + f" password={conn.info.password}", autocommit=True) as other:
        for t in tables:
            columns = "'evidence'" if t == "listings" else "'search_tsv-none'"  # evidence is generated
            names_ = other.execute("SELECT string_agg(quote_ident(column_name), ',') FROM information_schema.columns "
                                   f"WHERE table_name = %s AND column_name <> {columns}", (t,)).fetchone()[0]
            other.execute(f"CREATE TEMP TABLE kept_{t} AS SELECT {names_} FROM {t}")
        yield other
        with other.transaction():
            other.execute(f"TRUNCATE {', '.join(tables)}")
            for t in tables:
                names_ = other.execute("SELECT string_agg(quote_ident(column_name), ',' ORDER BY ordinal_position) "
                                       "FROM information_schema.columns WHERE table_name = %s", (f"kept_{t}",)).fetchone()[0]
                other.execute(f"INSERT INTO {t} ({names_}) SELECT {names_} FROM kept_{t}")


def generation(db):
    return db.execute("SELECT generation FROM au_index_state").fetchone()[0]


def statuses(server, *prompts):
    return [server.ask(p)[2]["cache_status"] for p in prompts]


@pytest.mark.parametrize("change", VECTOR_CHANGES)
def test_every_vector_change_moves_the_generation_only_when_committed(conn, writer, change):  # noqa: F811
    before = generation(conn)
    with writer.transaction(force_rollback=True):
        writer.execute(change)
        assert generation(writer) == before + 1 and generation(conn) == before
    assert generation(conn) == before
    writer.execute(change)
    assert generation(conn) == before + 1


def test_repeats_hit_until_a_commit_and_a_rollback_changes_nothing(start, writer):  # noqa: F811
    servers = [start(cache=SearchCache("both")) for _ in range(2)]  # two instances, each with its own cache
    for server in servers:
        assert statuses(server, EXACT, EXACT, "milk", "milk") == ["miss", "hit", "miss", "hit"]
        hit = server.ask(EXACT)[2]
        assert hit["sql_ms"] > 0 and hit["encode_ms"] is None and hit["fusion_ms"] is None and server.provider.calls == 1
    with writer.transaction(force_rollback=True):
        writer.execute(RENAME, (DOUBLE,))
        assert [statuses(s, EXACT, "milk") for s in servers] == [["hit", "hit"]] * 2  # still uncommitted
    assert [statuses(s, EXACT, "milk") for s in servers] == [["hit", "hit"]] * 2
    writer.execute(RENAME, (DOUBLE,))
    for server in servers:
        _, envelope, trace = server.ask("Tim Tam 200g")
        assert "Renamed Double Coat" in names(envelope)
        _, envelope, trace = server.ask("milk")
        assert trace["cache_status"] == "miss" and server.provider.calls == 2


def test_pack_correction_and_removal_reach_the_next_request(start, writer):  # noqa: F811
    server = start(provider=FakeClaude(), cache=SearchCache("both"))
    server.ask(EXACT)
    assert "200 g" in server.ask(EXACT)[1]["data"]["products"][0]["description"]
    ours = "WHERE product_id = (SELECT id FROM branded_products WHERE name = %s)"
    writer.execute(f"UPDATE listings SET pack_quantity = 250 {ours}", (DOUBLE,))
    _, envelope, trace = server.ask(EXACT)
    assert trace["answer_source"] == "model_suggestion" and trace["cache_catalogue"] == "miss"
    _, envelope, _ = server.ask("Tim Tam Double Coat 250g")
    assert names(envelope) == [DOUBLE] and "250 g" in envelope["data"]["products"][0]["description"]
    assert statuses(server, "Tim Tam Double Coat 250g") == ["hit"]
    writer.execute(f"DELETE FROM listings {ours}", (DOUBLE,))
    trace = server.ask("Tim Tam Double Coat 250g")[2]
    assert trace["answer_source"] == "model_suggestion" and trace["cache_catalogue"] == "miss"


def test_a_vector_only_change_and_an_incompatible_model_are_seen_at_once(start, writer):  # noqa: F811
    server = start(cache=SearchCache("both"))
    assert statuses(server, EXACT, EXACT, "milk", "milk") == ["miss", "hit", "miss", "hit"]
    writer.execute(VECTOR_CHANGES[1])
    assert statuses(server, EXACT, "milk") == ["miss", "miss"] and server.provider.calls == 2
    revision = writer.execute("SELECT model_revision FROM embedding_version").fetchone()[0]
    writer.execute("UPDATE embedding_version SET model_revision = 'older'")
    for calls, prompt in ((3, EXACT), (4, "milk")):
        trace = server.ask(prompt)[2]
        assert trace["route_reason"] == "index_incompatible" and cache_of(trace) == ("bypass", "model", "degraded")
        assert server.provider.calls == calls
    writer.execute("UPDATE embedding_version SET model_revision = %s", (revision,))
    assert statuses(server, EXACT, EXACT, "milk", "milk") == ["miss", "hit", "miss", "hit"]


def test_repeated_and_rejected_loads_keep_what_is_stored(conn, start, writer, tmp_path):  # noqa: F811
    from load_catalogue import load
    from shopping_assistant.retrieval_au import LISTINGS_PATH
    server = start(cache=SearchCache("both"))
    server.ask(EXACT)
    before = generation(conn)
    assert load(writer, "s0", [])["index_generation"] == before
    batch = tmp_path / "synthetic.toml"
    first = LISTINGS_PATH.read_text(encoding="utf-8").split("\n[[products]]\n")[1]
    batch.write_text("[[products]]\n" + first.replace("Vegemite", "Fixture").replace("vegemite", "fixture")
                     .replace("5998852", "999999999"), encoding="utf-8")
    with pytest.raises(ValueError):
        load(writer, "s0", [batch])
    assert generation(conn) == before and statuses(server, EXACT) == ["hit"]
    load(writer, "s2", [batch])  # an accepted one
    assert generation(conn) > before and statuses(server, EXACT, EXACT) == ["miss", "hit"]
    with writer.transaction():
        for t in ("listings", "branded_embeddings"):
            writer.execute(f"DELETE FROM {t} WHERE product_id LIKE 'fixture%'")
        writer.execute("DELETE FROM branded_products WHERE id LIKE 'fixture%'")


def test_a_new_listing_wins_over_a_blocked_claude_call(start, writer):  # noqa: F811
    writer.execute("CREATE TEMP TABLE gone AS SELECT retailer, retailer_item_id, product_id, title, pack_quantity, pack_unit, "
                   "source_url, supplied_on, rechecked_on FROM listings WHERE title LIKE '%%Double Coat%%'")
    writer.execute("DELETE FROM listings WHERE title LIKE '%%Double Coat%%'")
    provider = GatedClaude(held=(EXACT,))
    server = start(provider=provider, cache=SearchCache("both"))
    old = Shoppers(server)
    old.ask(EXACT)
    take(provider.entered, 1)
    writer.execute("INSERT INTO listings (retailer, retailer_item_id, product_id, title, pack_quantity, pack_unit, source_url, "
                   "supplied_on, rechecked_on) SELECT * FROM gone")
    assert names(server.ask(EXACT)[1]) == [DOUBLE]
    provider.gates[EXACT].set()
    old.results()
    assert server.ask(EXACT)[2]["answer_source"] == "catalogue" and provider.calls == 1


def test_a_dead_connection_is_an_outage_then_a_recovery(conn, start, loaded):  # noqa: F811
    server = start(cache=SearchCache("both"))
    assert statuses(server, EXACT, EXACT) == ["miss", "hit"]
    conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'starfish_test_reader'")
    trace = server.ask(EXACT)[2]
    assert trace["route_reason"] == "database_error" and cache_of(trace) == ("bypass", "model", "degraded")
    assert trace["attempt_count"] == 1 and statuses(server, EXACT) == ["hit"]  # reconnected, and checked again


def test_upgrade_from_003_turns_reuse_on(conn, loaded, tmp_path, monkeypatch, start):  # noqa: F811
    """The role's existing SELECT grant must cover the marker, and the older schema must keep working without it."""
    from psycopg.conninfo import make_conninfo
    from shopping_assistant import retrieval
    from shopping_assistant.catalogue import connect_reader
    everything, older = retrieval.MIGRATIONS_DIR, tmp_path / "older"
    older.mkdir()
    for path in sorted(everything.glob("00[123]_*.sql")):
        shutil.copy(path, older)
    with _fresh("starfish_test_upgrade_004") as db:
        monkeypatch.setattr(retrieval, "MIGRATIONS_DIR", older)
        from load_catalogue import load
        load(db, "s0", [])
        db.execute(f"GRANT SELECT ON {TABLES} TO starfish_test_reader")
        rows, before = db.execute("SELECT * FROM listings ORDER BY 1, 2").fetchall(), generation(db)
        server = start(cache=SearchCache("both"))
        url = make_conninfo(db.info.dsn, user="starfish_test_reader", password="reader-test")
        server.router.connect = lambda: connect_reader(url, 5000)
        while not server.router.idle.empty():
            server.router.idle.get_nowait().close()
        try:
            for _ in range(2):
                trace = server.ask(EXACT)[2]
                assert trace["answer_source"] == "catalogue" and cache_of(trace) == ("bypass", "catalogue", "migration_missing")
            monkeypatch.setattr(retrieval, "MIGRATIONS_DIR", everything)
            assert retrieval.migrate(db) == ["004_search_cache_invalidation.sql"] and retrieval.migrate(db) == []
            assert statuses(server, EXACT, EXACT) == ["miss", "hit"]  # on the same warm connection
            assert db.execute("SELECT * FROM listings ORDER BY 1, 2").fetchall() == rows and generation(db) == before
            assert db.execute("SELECT cache_namespace FROM au_index_state").fetchone() \
                != conn.execute("SELECT cache_namespace FROM au_index_state").fetchone()
        finally:
            while not server.router.idle.empty():
                server.router.idle.get_nowait().close()
            db.execute("DROP OWNED BY starfish_test_reader")
