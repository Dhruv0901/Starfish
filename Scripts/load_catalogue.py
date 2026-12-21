"""Load the approved catalogue into the database the live API will read. Run it by hand, never from the web service.

    python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0
    python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s1 --batch path/to/approved.toml --apply

Without --apply it only reports what would change. --target must match the database STARFISH_DATABASE_URL reaches, so a
stale variable cannot send the load somewhere else. Existing rows are never overwritten or removed: a batch that
differs from what is stored stops the load. Loading the same files again writes and embeds nothing.
"""
import argparse
import json
import sys
import tomllib
from pathlib import Path

from shopping_assistant.catalogue import _READY_ARGS, _READY_SQL
from shopping_assistant.retrieval import DIMS, LOCK_ALL, connect, load_catalogue, migrate, product_text, seed, text_hash
from shopping_assistant.retrieval_au import BRANDED_VERSION, LISTINGS_PATH, branded_text, import_batch, validate_batch
from shopping_assistant.retrieval_au_bench import digest, snapshot_rows, stored_rows, verify_snapshot

# Frozen snapshots are identified by their rows, independent of line endings and TOML formatting.
APPROVED = {
    "s0": "f51e2748ee7b4ec48cebdaf2c9184ec2861760007490c18cc3bdd37adaefb094",
    "s1": "c7a4315c5260af2de53931782bf76e8f6c0f8ae7ec87ec451208927083472429",
}


def _inputs(paths, snapshot):
    """Read and validate the whole union before migration, even for a fresh database."""
    catalogue = load_catalogue()
    if not paths:
        raise ValueError("no listing batches supplied")
    batches = []
    for path in paths:
        raw = tomllib.loads(path.read_text(encoding="utf-8")).get("products")
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"{path.name} has no products")
        batches.append((path, raw))
    products = validate_batch([p for _, batch in batches for p in batch])
    rows = snapshot_rows(snapshot, products, catalogue, len(paths) > 1)
    if snapshot in APPROVED and digest(rows) != APPROVED[snapshot]:
        raise ValueError(f"the supplied rows do not match the approved {snapshot.upper()} snapshot")
    return catalogue, batches, rows


def _plan(conn, batches, rows):
    """Only additions are allowed. Compare all stored rows, including concepts and omitted packs."""
    if conn.execute("SELECT to_regclass('au_index_state')").fetchone()[0]:
        stored = stored_rows(conn)
    else:
        if conn.execute("SELECT to_regclass('products')").fetchone()[0]:
            raise ValueError("incomplete schema, migrate the database before a dry run")
        stored = ([], [], [])
    for table, current, expected in zip(("concepts", "products", "listings"), stored, rows):
        by_id = {r[:2] if table == "listings" else r[:1]: r for r in expected}
        changed = sum(row != by_id.get(row[:2] if table == "listings" else row[:1]) for row in current)
        if changed:
            raise ValueError(f"input differs from {changed} stored rows in {table}. Use a fresh database")
    known = {r[0] for r in stored[1]}
    listed = {r[:2] for r in stored[2]}
    plans = []
    for path, batch in batches:
        packs = [s for p in batch for s in p["listings"]]
        products_new = sum(p["id"] not in known for p in batch)
        packs_new = sum((s["retailer"], s["item_id"]) not in listed for s in packs)
        plans.append({"file": path.name,
                      "products": {"insert": products_new, "update": 0, "duplicate": len(batch) - products_new},
                      "listings": {"insert": packs_new, "update": 0, "duplicate": len(packs) - packs_new}})
    return plans, len(stored[0]) < len(rows[0])


def check(conn, batches, snapshot=None):
    _, inputs, rows = _inputs(batches, snapshot)
    return _plan(conn, inputs, rows)[0]


def _vectors_current(conn, catalogue, batches):
    if not conn.execute(_READY_SQL, _READY_ARGS).fetchone()[0]:
        return False
    concepts = {p["id"]: p for p in catalogue}
    expected = {p["id"]: text_hash(product_text(p)) for p in catalogue}
    branded = {p["id"]: text_hash(branded_text({"aliases": [], "claims": [], **p}, concepts[p["concept"]]))
               for _, batch in batches for p in batch}
    # Newly requested products have no stored vector until import_batch runs.
    return (dict(conn.execute("SELECT product_id, input_hash FROM product_embeddings")) == expected
            and all(branded.get(pid) == h for pid, h in conn.execute("SELECT product_id, input_hash FROM branded_embeddings")))


def _apply(conn, catalogue, batches, rows):
    plans, missing_concepts = _plan(conn, batches, rows)
    # Statement triggers invalidate the index even on a zero-row UPDATE. Skip the
    # writer entirely when the snapshot is present and compatible.
    seeded = None
    if missing_concepts or not _vectors_current(conn, catalogue, batches):
        seeded = seed(conn, catalogue)
    results = []
    for (_, raw), plan in zip(batches, plans):
        if plan["products"]["insert"] or plan["listings"]["insert"]:
            results.append(import_batch(conn, raw))
        else:
            results.append({"products": len(raw), "listings": plan["listings"]["duplicate"],
                            "products_written": 0, "listings_written": 0, "embedded": 0})
    return seeded, results


def _generation(conn):
    return conn.execute("SELECT generation FROM au_index_state").fetchone()[0]


def load(conn, snapshot, extra):
    catalogue, batches, rows = _inputs([LISTINGS_PATH, *extra], snapshot)
    # The underlying seed and import transactions are savepoints. No reader can
    # observe a batch until every batch and the final checks have succeeded.
    with conn.transaction():
        migrations = migrate(conn)
        conn.execute(LOCK_ALL)
        seeded, results = _apply(conn, catalogue, batches, rows)
        manifest, _ = verify_snapshot(conn, snapshot, extra)
        if manifest["sha256"] != digest(rows) or not conn.execute(_READY_SQL, _READY_ARGS).fetchone()[0]:
            raise ValueError("snapshot changed or vectors are incompatible")
        vectors, dims = conn.execute(
            "SELECT count(*), min(vector_dims(embedding)) FROM branded_embeddings WHERE version = %s",
            (BRANDED_VERSION,)).fetchone()
        if (vectors, dims) != (manifest["variants"], DIMS):
            raise ValueError(f"expected one {DIMS}-dimension vector per variant, found {vectors}")
        generation = _generation(conn)
        repeated, again = _apply(conn, catalogue, batches, rows)
        if (repeated is not None or generation != _generation(conn)
                or any(r["products_written"] or r["listings_written"] or r["embedded"] for r in again)):
            raise ValueError("a second load changed the database")
        return {"migrations_applied": migrations, "seed": seeded, "batches": results, "snapshot": manifest,
                "branded_vectors": vectors, "dimensions": dims, "second_load_changes": 0,
                "index_generation": generation}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, help="host/dbname you mean to load, e.g. 127.0.0.1/starfish_dev")
    parser.add_argument("--snapshot", choices=("s0", "s1", "s2"), required=True, help="s0 is the starter batch alone")
    parser.add_argument("--batch", type=Path, action="append", default=[], help="an approved batch, after the starter")
    parser.add_argument("--apply", action="store_true", help="write. Without this nothing changes")
    args = parser.parse_args(argv)
    try:
        with connect() as conn:
            actual = f"{conn.info.host}/{conn.info.dbname}"
            if actual != args.target:
                raise ValueError(f"STARFISH_DATABASE_URL reaches {actual}, not {args.target}")
            print(f"Target {actual}, PostgreSQL {conn.info.server_version // 10000}", file=sys.stderr)
            out = load(conn, args.snapshot, args.batch) if args.apply else {
                "dry_run": check(conn, [LISTINGS_PATH, *args.batch], args.snapshot)}
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
