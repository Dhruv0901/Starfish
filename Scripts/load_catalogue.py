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
from shopping_assistant.retrieval import DIMS, connect, load_catalogue, migrate, seed
from shopping_assistant.retrieval_au import BRANDED_VERSION, LISTINGS_PATH, import_batch, preflight
from shopping_assistant.retrieval_au_bench import verify_snapshot


def check(conn, batches):
    """What each batch would change, batch by batch. Raises rather than overwrite a stored row that differs."""
    if not conn.execute("SELECT to_regclass('au_index_state')").fetchone()[0]:
        return "empty database: every batch is new"
    plans = []
    for path in batches:
        plan = preflight(conn, tomllib.loads(path.read_text(encoding="utf-8"))["products"])
        if not plan["ok"]:
            raise ValueError(f"{path.name}: {plan['conflicts'] if 'conflicts' in plan else plan['rejections']}")
        if differs := plan["products"]["update"] + plan["listings"]["update"]:
            raise ValueError(f"{path.name} differs from {len(differs)} stored rows. Load it into a new database instead")
        plans.append({"file": path.name, **{t: {op: len(ids) for op, ids in plan[t].items()} for t in ("products", "listings")}})
    return plans


def load(conn, snapshot, extra):
    batches = [LISTINGS_PATH, *extra]
    report = {"migrations_applied": migrate(conn), "seed": seed(conn, load_catalogue()), "batches": []}
    for path in batches:
        check(conn, [path])
        report["batches"].append(import_batch(conn, tomllib.loads(path.read_text(encoding="utf-8"))["products"]))
    report["snapshot"], _ = verify_snapshot(conn, snapshot, extra)
    if not conn.execute(_READY_SQL, _READY_ARGS).fetchone()[0]:
        raise ValueError("the stored vectors do not match this version of the code")
    vectors, dims = conn.execute(
        "SELECT count(*), min(vector_dims(embedding)) FROM branded_embeddings WHERE version = %s", (BRANDED_VERSION,)).fetchone()
    if (vectors, dims) != (report["snapshot"]["variants"], DIMS):
        raise ValueError(f"expected one {DIMS}-dimension vector per variant, found {vectors}")
    again = [import_batch(conn, tomllib.loads(path.read_text(encoding="utf-8"))["products"]) for path in batches]
    if any(r["products_written"] or r["listings_written"] or r["embedded"] for r in again):
        raise ValueError("a second load changed the database")
    return report | {"branded_vectors": vectors, "dimensions": dims, "second_load_changes": 0,
                     # Counts writer statements, not changes: a no-op load moves it too, and readers just reload once.
                     "index_generation": conn.execute("SELECT generation FROM au_index_state").fetchone()[0]}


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
                "dry_run": check(conn, [LISTINGS_PATH, *args.batch])}
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
