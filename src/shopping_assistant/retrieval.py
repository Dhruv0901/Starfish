"""Step 3.1 local retrieval over the seed catalogue: PostgreSQL full-text search, pgvector and RRF.

python -m shopping_assistant.retrieval seed
python -m shopping_assistant.retrieval search "QUERY" [--top-n 6] [--mode hybrid|keyword|semantic] [--debug]
<<<<<<< HEAD
python -m shopping_assistant.retrieval import-au --file data/au-listings.toml       (Step 3.2, retrieval_au.py)
=======
python -m shopping_assistant.retrieval import-au --file .starfish-local/inputs/au-listings.toml       (Step 3.2, retrieval_au.py)
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
python -m shopping_assistant.retrieval search "QUERY" --scope au [...]              (Step 3.2 branded search)

Needs requirements-retrieval.txt, the Docker database (compose.yaml) and STARFISH_DATABASE_URL.
Makes no Claude calls. psycopg and sentence-transformers are imported only when used, so the offline
suite still runs on requirements.txt alone.
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import tomllib
from functools import cache
from pathlib import Path

from dotenv import load_dotenv

<<<<<<< HEAD
from . import ROOT

CATALOGUE_PATH = ROOT / "data" / "catalogue.toml"
=======
from . import INPUTS, ROOT

CATALOGUE_PATH = INPUTS / "catalogue.toml"
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
MIGRATIONS_DIR = ROOT / "migrations"

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"  # Hugging Face commit, pinned 2026-12-13
TEXT_FORMAT = "product-text-v1"  # change whenever product_text changes: the next seed re-embeds everything
DIMS = 384
TS_CONFIG = "english"  # the one text-search config for documents and queries
CANDIDATES = 20  # per method, before fusion
RRF_K = 60
MODES = ("keyword", "semantic", "hybrid")
ALLOW_DOWNLOAD = True  # the live server turns this off: serving must never fetch the model
_ENCODER = threading.Lock()  # the fast tokenizer cannot be shared by two threads at once
# seed and import-au take every table in this one order, so they wait for each other instead of deadlocking.
LOCK_ALL = ("LOCK TABLE products, product_embeddings, embedding_version, branded_products, listings, branded_embeddings"
            " IN EXCLUSIVE MODE")

_REQUIRED = ("id", "name", "category", "subcategory", "description", "aliases", "uses", "pack_size")
_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _nonblank(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_products(products) -> None:
    """Raise ValueError on the first bad product. Runs before anything is written."""
    if not isinstance(products, list) or not products:
        raise ValueError("the catalogue has no products")
    ids, names = set(), set()
    for p in products:
        label = f"product {p.get('id')!r}" if isinstance(p, dict) else repr(p)
        if not isinstance(p, dict) or set(p) - {*_REQUIRED, "attributes"} or set(_REQUIRED) - set(p):
            raise ValueError(f"{label}: fields must be {', '.join(_REQUIRED)} and optional attributes")
        attributes = p.get("attributes", {})
        if not (all(_nonblank(p[k]) for k in _REQUIRED if k not in ("aliases", "uses"))
                and all(isinstance(p[k], list) and all(map(_nonblank, p[k])) for k in ("aliases", "uses"))
                and p["uses"]
                and isinstance(attributes, dict) and all(map(_nonblank, attributes.values()))):
            raise ValueError(f"{label}: every field must be non-blank text (aliases and uses: lists of text)")
        if not _ID.fullmatch(p["id"]):
            raise ValueError(f"{label}: id must be lowercase words joined by hyphens")
        if p["id"] in ids or p["name"].casefold() in names:
            raise ValueError(f"{label}: duplicate id or name")
        ids.add(p["id"])
        names.add(p["name"].casefold())


def load_catalogue(path: Path = CATALOGUE_PATH) -> list[dict]:
    products = tomllib.loads(path.read_text(encoding="utf-8")).get("products")
    validate_products(products)
    return products


def product_text(p: dict) -> str:
    """The one text embedded per product (TEXT_FORMAT). Pack size stays out: it never changes what a product is."""
    aliases = f" Also called {', '.join(p['aliases'])}." if p["aliases"] else ""
    attributes = "".join(f" {k.capitalize()}: {v}." for k, v in p.get("attributes", {}).items())
    return (f"{p['name']}.{aliases} {p['category']}, {p['subcategory']}. {p['description']}{attributes}"
            f" Used for {', '.join(p['uses'])}.")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@cache
def load_model():
    """Loaded once per process and reused by every later query. Offline once cached (~/.cache/huggingface)."""
    from sentence_transformers import SentenceTransformer
    try:
        return SentenceTransformer(MODEL_ID, revision=MODEL_REVISION, device="cpu", local_files_only=True)
    except OSError:  # not cached yet: the first seed downloads the pinned revision
        if not ALLOW_DOWNLOAD:
            raise
        return SentenceTransformer(MODEL_ID, revision=MODEL_REVISION, device="cpu")


def encode(texts: list[str]) -> list[list[float]]:
    """Unit-length embeddings, batch-encoded locally on the CPU."""
    with _ENCODER:
        vectors = load_model().encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)
    return vectors.tolist()


def check_vectors(vectors, count: int) -> None:
    if len(vectors) != count:
        raise ValueError(f"expected {count} embeddings, got {len(vectors)}")
    for v in vectors:
        if len(v) != DIMS or not all(map(math.isfinite, v)) or abs(math.hypot(*v) - 1) > 1e-3:
            raise ValueError(f"an embedding is not a finite unit vector of {DIMS} dimensions")


def _vector(v) -> str:
    return "[" + ",".join(map(repr, v)) + "]"


def rrf(ranked: dict[str, list[str] | dict[str, int]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: each ID scores the sum of 1 / (k + rank) over the lists it is in (ranks
    start at 1). A list ranks its IDs in order; a dict gives each ID's rank, so tied IDs can share one.
    Highest score first; equal scores in ID order, so the output is deterministic."""
    scores: dict[str, float] = {}
    for ids in ranked.values():
        for pid, rank in (ids.items() if isinstance(ids, dict) else zip(ids, range(1, len(ids) + 1))):
            scores[pid] = scores.get(pid, 0.0) + 1 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def connect():
    """Autocommit connection to STARFISH_DATABASE_URL; migrate and seed open their own transactions."""
    load_dotenv(ROOT / ".env", override=False)
    url = os.environ.get("STARFISH_DATABASE_URL")
    if not url:
        raise RuntimeError("Set STARFISH_DATABASE_URL (see docs/setup.md, Local retrieval).")
    import psycopg
    return psycopg.connect(url, autocommit=True)


def migrate(conn) -> list[str]:
    """Apply each migrations/*.sql not yet recorded, in name order, one transaction each."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                 "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
    done = {name for (name,) in conn.execute("SELECT name FROM schema_migrations")}
    applied = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name not in done:
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied


_UPSERT_PRODUCT = """
INSERT INTO products (id, name, category, subcategory, description, aliases, uses, attributes, pack_size, search_tsv)
VALUES (%(id)s, %(name)s, %(category)s, %(subcategory)s, %(description)s, %(aliases)s, %(uses)s,
        %(attributes)s::jsonb, %(pack_size)s,
        setweight(to_tsvector(%(cfg)s::regconfig, %(a)s), 'A') || setweight(to_tsvector(%(cfg)s::regconfig, %(b)s), 'B')
        || setweight(to_tsvector(%(cfg)s::regconfig, %(c)s), 'C') || setweight(to_tsvector(%(cfg)s::regconfig, %(d)s), 'D'))
ON CONFLICT (id) DO UPDATE SET
    name = EXCLUDED.name, category = EXCLUDED.category, subcategory = EXCLUDED.subcategory,
    description = EXCLUDED.description, aliases = EXCLUDED.aliases, uses = EXCLUDED.uses,
    attributes = EXCLUDED.attributes, pack_size = EXCLUDED.pack_size, search_tsv = EXCLUDED.search_tsv
"""

_UPSERT_EMBEDDING = """
INSERT INTO product_embeddings (product_id, input_hash, embedding) VALUES (%s, %s, %s::vector)
ON CONFLICT (product_id) DO UPDATE SET input_hash = EXCLUDED.input_hash, embedding = EXCLUDED.embedding
"""

_SET_VERSION = """
INSERT INTO embedding_version (model_id, model_revision, text_format, dims) VALUES (%s, %s, %s, %s)
ON CONFLICT (singleton) DO UPDATE SET model_id = EXCLUDED.model_id, model_revision = EXCLUDED.model_revision,
    text_format = EXCLUDED.text_format, dims = EXCLUDED.dims
"""


def _product_row(p: dict) -> dict:
    attributes = p.get("attributes", {})
    return {**{k: p[k] for k in _REQUIRED}, "attributes": json.dumps(attributes), "cfg": TS_CONFIG,
            "a": ", ".join([p["name"], *p["aliases"]]),
            "b": f"{p['category']}, {p['subcategory']}",
            "c": ", ".join([p["description"], *attributes.values()]),
            "d": ", ".join(p["uses"])}


def seed(conn, products: list[dict], embed=encode) -> dict:
    """Make the database match `products` in one transaction, embedding only new or changed product text.

    A different model, revision or text format discards every stored vector and re-embeds all products.
    Products and new vectors are validated before the first write; any failure rolls everything back.
    Step 3.2 branded products are kept: a concept they link to cannot be removed, and only the branded vectors
    whose inherited concept text (or version) changed are re-embedded."""
    from .retrieval_au import refresh_branded  # lazy: retrieval_au imports this module

    validate_products(products)
    texts = {p["id"]: product_text(p) for p in products}
    version = (MODEL_ID, MODEL_REVISION, TEXT_FORMAT, DIMS)
    with conn.transaction():
        conn.execute(LOCK_ALL)
        linked = [cid for (cid,) in conn.execute("SELECT DISTINCT concept_id FROM branded_products "
                                                 "WHERE concept_id <> ALL(%s) ORDER BY 1", (list(texts),))]
        if linked:
            raise ValueError(f"cannot remove concepts that branded products link to: {linked}")
        stored = conn.execute("SELECT model_id, model_revision, text_format, dims FROM embedding_version").fetchone()
        rebuild = stored is not None and tuple(stored) != version
        hashes = {} if rebuild else dict(conn.execute("SELECT product_id, input_hash FROM product_embeddings").fetchall())
        stale = [pid for pid, text in texts.items() if hashes.get(pid) != text_hash(text)]
        vectors = embed([texts[pid] for pid in stale]) if stale else []
        check_vectors(vectors, len(stale))

        if stored is None or rebuild:
            conn.execute("DELETE FROM product_embeddings")
            conn.execute(_SET_VERSION, version)
        deleted = conn.execute("DELETE FROM products WHERE id <> ALL(%s)", (list(texts),)).rowcount
        with conn.cursor() as cur:
            cur.executemany(_UPSERT_PRODUCT, [_product_row(p) for p in products])
            if stale:
                cur.executemany(_UPSERT_EMBEDDING,
                                [(pid, text_hash(texts[pid]), _vector(v)) for pid, v in zip(stale, vectors)])
        branded = refresh_branded(conn, embed)
    return {"products": len(products), "embedded": len(stale), "deleted": deleted, "rebuilt": rebuild,
            "branded_embedded": branded}


# OR of the query's lexemes: plainto_tsquery alone ANDs them, so a sentence-long query would match nothing.
_KEYWORD_SQL = """
SELECT p.id, p.name, p.description, ts_rank(p.search_tsv, q.query) AS score
FROM products p,
     (SELECT replace(plainto_tsquery(%(cfg)s::regconfig, %(text)s)::text, ' & ', ' | ')::tsquery AS query) q
WHERE p.search_tsv @@ q.query
ORDER BY score DESC, p.id
LIMIT %(limit)s
"""

_SEMANTIC_SQL = """
SELECT p.id, p.name, p.description, 1 - (e.embedding <=> q.vec) AS score
FROM (SELECT %(vec)s::vector AS vec) q, embedding_version v,
     product_embeddings e JOIN products p ON p.id = e.product_id
WHERE (v.model_id, v.model_revision, v.text_format) = (%(model)s, %(revision)s, %(format)s)
ORDER BY e.embedding <=> q.vec, p.id
LIMIT %(limit)s
"""


def check_search_args(query: str, top_n: int, mode: str) -> None:
    if not _nonblank(query) or len(query) > 2000 or "\x00" in query:  # PostgreSQL text cannot hold NUL
        raise ValueError("query must be 1 to 2000 characters, without NUL")
    if type(top_n) is not int or not 1 <= top_n <= 10:
        raise ValueError("top_n must be an integer from 1 to 10")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")


def search(conn, query: str, top_n: int = 6, mode: str = "hybrid", debug: bool = False) -> dict:
    """Rank catalogue products for `query`. Results are candidates: a high rank does not prove relevance,
    and nothing here can honour an exclusion such as "without dairy"."""
    check_search_args(query, top_n, mode)

    started = time.perf_counter()
    limit = CANDIDATES if mode == "hybrid" else top_n
    timings: dict[str, float] = {}
    lists: dict[str, list] = {}

    def timed(stage, fn):
        t = time.perf_counter()
        result = fn()
        timings[stage] = round((time.perf_counter() - t) * 1000, 3)
        return result

    if mode != "semantic":
        lists["keyword"] = timed("keyword_db_ms", lambda: conn.execute(
            _KEYWORD_SQL, {"cfg": TS_CONFIG, "text": query, "limit": limit}).fetchall())
    if mode != "keyword":
        timed("model_load_ms", load_model)  # near zero once the model is loaded
        vector = timed("encode_ms", lambda: encode([query])[0])
        rows = timed("semantic_db_ms", lambda: conn.execute(_SEMANTIC_SQL, {
            "vec": _vector(vector), "model": MODEL_ID, "revision": MODEL_REVISION, "format": TEXT_FORMAT,
            "limit": limit}).fetchall())
        if not rows:
            raise RuntimeError(f"No embeddings for {MODEL_ID} at {MODEL_REVISION[:7]} ({TEXT_FORMAT}): run seed.")
        lists["semantic"] = rows
    fused = timed("fusion_ms", lambda: rrf({name: [r[0] for r in rows] for name, rows in lists.items()})[:top_n])
    timings["total_ms"] = round((time.perf_counter() - started) * 1000, 3)

    rows_by_id = {r[0]: r for rows in lists.values() for r in rows}
    results = []
    for rank, (pid, score) in enumerate(fused, start=1):
        item = {"rank": rank, "id": pid, "name": rows_by_id[pid][1], "description": rows_by_id[pid][2]}
        if debug:
            for name, rows in lists.items():
                position = next((i for i, r in enumerate(rows, start=1) if r[0] == pid), None)
                item[f"{name}_rank"] = position
                item[f"{name}_score"] = None if position is None else round(float(rows[position - 1][3]), 4)
            item["fused_score"] = round(score, 6)
        results.append(item)
    return {"query": query, "mode": mode, "top_n": top_n, "results": results} | (
        {"timings_ms": timings} if debug else {})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m shopping_assistant.retrieval")
    commands = parser.add_subparsers(dest="command", required=True)
<<<<<<< HEAD
    commands.add_parser("seed", help="apply pending migrations, then load data/catalogue.toml")
    batch = commands.add_parser("import-au", help="apply pending migrations, then upsert a batch of Australian "
                                                  "branded products and listings")
    batch.add_argument("--file", type=Path, required=True, help="a batch like data/au-listings.toml")
=======
    commands.add_parser("seed", help="apply pending migrations, then load .starfish-local/inputs/catalogue.toml")
    batch = commands.add_parser("import-au", help="apply pending migrations, then upsert a batch of Australian "
                                                  "branded products and listings")
    batch.add_argument("--file", type=Path, required=True, help="a batch like .starfish-local/inputs/au-listings.toml")
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
    batch.add_argument("--dry-run", action="store_true", help="report changes against a migrated database without writing")
    find = commands.add_parser("search", help="search the seeded catalogue")
    find.add_argument("query")
    find.add_argument("--scope", choices=("concepts", "au"), default="concepts",
                      help="concepts: the Step 3.1 catalogue (default); au: Australian branded products")
    find.add_argument("--top-n", type=int, default=6, help="1 to 10, default 6")
    find.add_argument("--mode", choices=MODES, default="hybrid")
    find.add_argument("--debug", action="store_true", help="each method's rank and score, fused score, timings")
    args = parser.parse_args(argv)
    from .retrieval_au import import_batch, preflight, search_au  # lazy: retrieval_au imports this module
    try:
        with connect() as conn:
            if args.command == "seed":
                out = {"migrations_applied": migrate(conn), **seed(conn, load_catalogue())}
            elif args.command == "import-au":
                products = tomllib.loads(args.file.read_text(encoding="utf-8")).get("products")
                if args.dry_run:
                    out = preflight(conn, products)
                else:
                    out = {"migrations_applied": migrate(conn), **import_batch(conn, products)}
            elif args.scope == "au":
                out = search_au(conn, args.query, args.top_n, args.mode, args.debug)
            else:
                out = search(conn, args.query, args.top_n, args.mode, args.debug)
    except ValueError as exc:
        parser.error(str(exc))
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
