"""Opt-in Step 3.3 checks: the live handler, a real connection pool, PostgreSQL + pgvector and the pinned model.

Run with STARFISH_DB_TESTS=1, like test_retrieval_au_db.py. Each run recreates the database starfish_test_routing.
The API connects as a role that can only SELECT, exactly as docs/step-3.3-routing.md sets it up.
"""

import copy
import sys
import tomllib

import pytest

from live_http import PICNIC, FakeClaude, LiveServer, allow_loopback, names
<<<<<<< HEAD
from shopping_assistant import ROOT
=======
from shopping_assistant import INPUTS, ROOT
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from test_retrieval_au_db import RAW, _fresh, pytestmark  # noqa: F401 (same opt-in rule)

sys.path.insert(0, str(ROOT / "Scripts"))
TABLES = "products, product_embeddings, embedding_version, branded_products, branded_embeddings, listings, au_index_state"


@pytest.fixture(scope="module")
def conn():
    pytest.importorskip("psycopg")
    with _fresh("starfish_test_routing") as c:
        c.execute("DROP ROLE IF EXISTS starfish_test_reader")
        c.execute("CREATE ROLE starfish_test_reader LOGIN PASSWORD 'reader-test'")
        yield c
        c.execute("DROP OWNED BY starfish_test_reader")
        c.execute("DROP ROLE starfish_test_reader")


@pytest.fixture(scope="module")
def loaded(conn):
    from load_catalogue import load
    report = load(conn, "s0", [])
    conn.execute(f"GRANT SELECT ON {TABLES} TO starfish_test_reader")
    return report


@pytest.fixture
def start(conn, loaded, tmp_path, monkeypatch):
    from psycopg.conninfo import make_conninfo

    from shopping_assistant import retrieval
    from shopping_assistant.catalogue import CatalogueRouter, connect_reader
    allow_loopback(monkeypatch)
    monkeypatch.setattr(retrieval, "ALLOW_DOWNLOAD", False)
    url = make_conninfo(conn.info.dsn, user="starfish_test_reader", password="reader-test")
    servers = []

    def run(mode="serve", provider=None, workers=1, **options):
        router = CatalogueRouter(mode, lambda: connect_reader(url, 5000), 5000, workers)
        router.start().join(120)
        assert router.model == "ready"
        servers.append(LiveServer(provider or FakeClaude(), router, tmp_path / f"{len(servers)}.jsonl", **options))
        return servers[-1]
    yield run
    for server in servers:
        server.close()


def test_the_loader_reports_what_it_loaded(conn, loaded):
    from load_catalogue import check, load
    from shopping_assistant.retrieval_au import LISTINGS_PATH
    assert loaded["snapshot"]["variants"] == 11 and loaded["snapshot"]["listings"] == 12
    assert (loaded["branded_vectors"], loaded["dimensions"], loaded["second_load_changes"]) == (11, 384, 0)
    assert check(conn, [LISTINGS_PATH])[0]["products"] == {"insert": 0, "update": 0, "duplicate": 11}
    again = load(conn, "s0", [])
    assert again["migrations_applied"] == [] and again["snapshot"] == loaded["snapshot"]
    assert again["seed"] is None and again["index_generation"] == loaded["index_generation"]
    assert all(b["products_written"] == b["listings_written"] == b["embedded"] == 0 for b in again["batches"])


def test_stale_embedding_is_repaired_even_when_the_rows_match(conn, loaded):
    from load_catalogue import load
    with conn.transaction(force_rollback=True):
        conn.execute("UPDATE branded_embeddings SET input_hash = repeat('0', 64) WHERE product_id = 'vegemite-spread'")
        report = load(conn, "s0", [])
        assert report["seed"]["branded_embedded"] == 1
        assert load(conn, "s0", [])["seed"] is None


def test_failed_load_is_never_visible_to_a_second_reader(conn, loaded, tmp_path, monkeypatch):
    import psycopg
    from psycopg.conninfo import make_conninfo
    import load_catalogue
    from shopping_assistant.retrieval_au import LISTINGS_PATH

    batch = tmp_path / "synthetic.toml"
    first = LISTINGS_PATH.read_text(encoding="utf-8").split("\n[[products]]\n")[1]
    batch.write_text("[[products]]\n" + first.replace("Vegemite", "Fixture").replace("vegemite", "fixture")
                     .replace("5998852", "999999999"), encoding="utf-8")
    url = make_conninfo(conn.info.dsn, user="starfish_test_reader", password="reader-test")

    def state(db):
        return db.execute("SELECT (SELECT count(*) FROM branded_products), "
                          "(SELECT count(*) FROM listings), generation FROM au_index_state").fetchone()

    with psycopg.connect(url, autocommit=True) as reader:
        before = state(reader)
        with pytest.raises(ValueError, match="incorrect batch selection"):
            load_catalogue.load(conn, "s0", [batch])
        assert state(reader) == before

        def fail_late(writer, *_):
            assert state(writer)[0] == before[0] + 1
            assert state(reader) == before
            raise ValueError("forced verification failure")

        monkeypatch.setattr(load_catalogue, "verify_snapshot", fail_late)
        with pytest.raises(ValueError, match="forced verification failure"):
            load_catalogue.load(conn, "s2", [batch])
        assert state(reader) == state(conn) == before


def test_a_differing_or_bad_batch_changes_nothing(conn, loaded, tmp_path, monkeypatch, capsys):
    import load_catalogue
<<<<<<< HEAD
    text = (ROOT / "data" / "au-listings.toml").read_text(encoding="utf-8")
=======
    text = (INPUTS / "au-listings.toml").read_text(encoding="utf-8")
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
    before = conn.execute("SELECT * FROM listings ORDER BY 1, 2").fetchall()
    for name, changed, why in (("newer", text.replace("supplied_on = 2026-12-13", "supplied_on = 2026-12-14", 1), "differs from 1"),
                               ("unknown", text.replace('concept = "', 'concept = "no-such-', 1), "unknown concept")):
        assert changed != text
        path = tmp_path / f"{name}.toml"
        path.write_text(changed, encoding="utf-8")
        with pytest.raises(ValueError, match=why):
            load_catalogue.check(conn, [path])
    monkeypatch.setenv("STARFISH_DATABASE_URL", conn.info.dsn + f" password={conn.info.password}")
    assert load_catalogue.main(["--target", "elsewhere/starfish", "--snapshot", "s0", "--apply"]) == 1
    assert "not elsewhere/starfish" in capsys.readouterr().err
    assert conn.execute("SELECT * FROM listings ORDER BY 1, 2").fetchall() == before


def test_direct_hybrid_and_empty_routes(start):
    server = start()
    _, envelope, trace = server.ask("Tim Tam Double Coat 200g")
    assert names(envelope) == ["Arnott's Tim Tam Double Coat"] and server.provider.calls == 0
    assert trace["engine_route"] == "direct" and trace["encode_ms"] is None and trace["sql_ms"] > 0
    # Right candidate, but it is a description. It must still go to Claude.
    _, envelope, trace = server.ask("Timtams with two layers of chocolate")
    assert names(envelope) == [p["name"] for p in PICNIC] and server.provider.calls == 1
    assert trace["encode_ms"] > 0 and trace["fusion_ms"] is not None and trace["would_serve"] is False
    _, _, trace = server.ask("printer paper")
    assert trace["answer_source"] == "model_suggestion" and server.provider.calls == 2
    assert trace["retrieval_degraded"] is False


def test_the_api_role_cannot_write(conn, loaded):
    import psycopg
    from psycopg.conninfo import make_conninfo
    url = make_conninfo(conn.info.dsn, user="starfish_test_reader", password="reader-test")
    with psycopg.connect(url, autocommit=True) as reader:
        for statement in ("DELETE FROM listings", "CREATE TABLE x (y int)", "UPDATE au_index_state SET generation = 0"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                reader.execute(statement)


def test_a_warm_reader_sees_an_import_on_its_next_request(conn, start):
    from shopping_assistant.retrieval_au import import_batch
    server = start()
    assert names(server.ask("Tim Tam caramel 175g")[1]) == ["Arnott's Tim Tam Caramel"]
    renamed = copy.deepcopy(next(p for p in RAW if p["id"] == "tim-tam-caramel"))
    renamed["name"] = "Arnott's Tim Tam Biscuits Caramel"
    import_batch(conn, [renamed])
    try:
        assert names(server.ask("Tim Tam caramel 175g")[1]) == ["Arnott's Tim Tam Biscuits Caramel"]
        assert server.provider.calls == 0
    finally:
<<<<<<< HEAD
        import_batch(conn, tomllib.loads((ROOT / "data" / "au-listings.toml").read_text(encoding="utf-8"))["products"])
=======
        import_batch(conn, tomllib.loads((INPUTS / "au-listings.toml").read_text(encoding="utf-8"))["products"])
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3


def test_incompatible_vectors_and_a_killed_connection_go_to_claude_then_recover(conn, start):
    server = start()
    assert server.ask("Tim Tam caramel 175g")[2]["answer_source"] == "catalogue"
    conn.execute("UPDATE embedding_version SET model_revision = 'older'")
    try:
        trace = server.ask("Tim Tam caramel 175g")[2]
        assert trace["route_reason"] == "index_incompatible" and trace["answer_source"] == "model_suggestion"
    finally:
        from shopping_assistant.retrieval import MODEL_REVISION
        conn.execute("UPDATE embedding_version SET model_revision = %s", (MODEL_REVISION,))
    assert server.ask("Tim Tam caramel 175g")[2]["answer_source"] == "catalogue"
    conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'starfish_test_reader'")
    trace = server.ask("Tim Tam caramel 175g")[2]
    assert trace["route_reason"] == "database_error" and trace["answer_source"] == "model_suggestion"
    assert server.ask("Tim Tam caramel 175g")[2]["answer_source"] == "catalogue" and server.provider.calls == 2


def test_a_locked_table_times_out_and_the_reader_recovers(conn, start):
    import psycopg
    server = start()
    server.router.budget = 0.3
    server.ask("Tim Tam caramel 175g")
    with psycopg.connect(conn.info.dsn + f" password={conn.info.password}") as blocker:
        blocker.execute("LOCK TABLE listings IN ACCESS EXCLUSIVE MODE")
        trace = server.ask("Tim Tam caramel 175g")[2]
        assert trace["route_reason"] == "budget_exhausted" and trace["attempt_count"] == 1
        assert trace["retrieval_ms"] < 1500
        blocker.rollback()
    server.router.budget = 5
    server.router.slots.acquire(timeout=6)  # wait for the abandoned search to hand its connection back
    server.router.slots.release()
    assert server.ask("Tim Tam caramel 175g")[2]["answer_source"] == "catalogue"
