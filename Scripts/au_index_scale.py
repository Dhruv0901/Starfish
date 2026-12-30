"""Synthetic index-only stress test. This session uses temporary tables and never writes retail data."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict

from shopping_assistant import ROOT
from shopping_assistant.retrieval import load_catalogue
from shopping_assistant.retrieval_au import _search_index, load_index
from shopping_assistant.retrieval_au_bench import latency


def sample(fn, conn, n):
    times = []
    for _ in range(n):
        start = perf_counter()
        fn(conn)
        times.append(1000 * (perf_counter() - start))
    return latency(times)


def measure(conn):
    conn.execute("CREATE TEMP TABLE products (id text PRIMARY KEY, name text, category text, subcategory text, "
                 "aliases text[], description text, uses text[])")
    fields = ("id", "name", "category", "subcategory", "aliases", "description", "uses")
    concepts = load_catalogue()
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO pg_temp.products VALUES (%s,%s,%s,%s,%s,%s,%s)",
                           [tuple(p[k] for k in fields) for p in concepts])
    conn.execute("CREATE TEMP TABLE branded_products (id text PRIMARY KEY, concept_id text, brand text, "
                 "line text, variant text, name text, aliases text[], claims text[])")
    conn.execute("CREATE TEMP TABLE listings (product_id text, retailer text, retailer_item_id text, "
                 "title text, pack_quantity int, pack_unit text)")
    conn.execute("CREATE TEMP TABLE au_index_state (generation bigint)")
    conn.execute("INSERT INTO pg_temp.au_index_state VALUES (0)")
    out = []
    previous = 0
    for size in (100, 500, 750):
        with conn.cursor() as cursor:
            rows = [(f"sim-{i}", concepts[i % len(concepts)]["id"], "Example", "Product", str(i),
                     f"Example Product {i}", [], []) for i in range(previous, size)]
            cursor.executemany("INSERT INTO pg_temp.branded_products VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", rows)
        conn.execute("INSERT INTO pg_temp.listings SELECT id, 'synthetic', id, name, 100, 'g' "
                     "FROM pg_temp.branded_products WHERE id NOT IN (SELECT product_id FROM pg_temp.listings)")
        conn.execute("UPDATE pg_temp.au_index_state SET generation=%s", (size,))
        build = sample(_search_index, conn, 1)
        assert len(_search_index(conn).products) == size
        load_index(conn)
        out.append({"synthetic_variants": size, "index_build_ms": build["median"],
                    "full_load_ms": sample(load_index, conn, 30), "version_check_ms": sample(_search_index, conn, 30)})
        previous = size
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / ".starfish-local" / "synthetic-index.json")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env", override=False)
    url = os.environ["STARFISH_DATABASE_URL"]
    config = conninfo_to_dict(url)
    if config.get("host") not in {"127.0.0.1", "::1"} or config.get("dbname") != "starfish_dev" or "service" in config:
        parser.error("set an explicit loopback address and the local starfish_dev database")
    with psycopg.connect(url, hostaddr=config["host"], autocommit=True) as db:
        report = measure(db)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(report)
