"""Build a new, isolated AU benchmark DB on the local dev server and run the default-path scorer.

Run at the repository root with PYTHONPATH=src. To benchmark the original engine, point
PYTHONPATH at its worktree's src instead. The scorer always comes from this checkout.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from shopping_assistant import retrieval_au
from shopping_assistant.retrieval import connect, load_catalogue, migrate, seed
from shopping_assistant.retrieval_au import LISTINGS_PATH, import_batch

PROJECT = Path(__file__).resolve().parents[1]


def create_local_database(url, name):
    config = conninfo_to_dict(url)
    loopback = {"127.0.0.1", "::1"}
    if (config.get("host") not in loopback or config.get("hostaddr", config["host"]) not in loopback
            or config.get("dbname") != "starfish_dev" or "service" in config):
        raise ValueError("use an explicit loopback connection to the disposable starfish_dev instance")
    # Fix the address even if libpq has a different PGHOSTADDR set in the environment.
    target = make_conninfo(url, hostaddr=config["host"])
    with psycopg.connect(target, autocommit=True) as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
            raise ValueError(f"{name} already exists. Use a new --run name")
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return make_conninfo(target, dbname=name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", choices=("s0", "s1", "s2"), required=True)
    parser.add_argument("--run", required=True, help="short unique label, e.g. revised")
    parser.add_argument("--batch", type=Path, action="append", default=[])
    parser.add_argument("--labels", type=Path, action="append", default=[])
    parser.add_argument("--blind", type=Path)
    parser.add_argument("--passes", type=int, default=5)
    args = parser.parse_args(argv)
    if not re.fullmatch("[a-z][a-z0-9_]{0,23}", args.run) or args.passes < 5:
        parser.error("--run must be a lowercase identifier up to 24 characters and --passes at least five")
    if args.snapshot == "s0" and (args.batch or args.labels):
        parser.error("S0 uses only the starter and public labels")
    if args.snapshot != "s0" and not (args.batch and args.labels):
        parser.error("supply --batch and --labels for this snapshot")
    out = PROJECT / ".starfish-local" / f"{args.snapshot}-{args.run}.json"
    if out.exists():
        parser.error(f"{out.name} exists. Choose a fresh --run")
    command = [sys.executable, str(PROJECT / "src/shopping_assistant/retrieval_au_bench.py"),
               "--snapshot", args.snapshot, "--passes", str(args.passes), "--out", str(out)]
    for option, files in (("--batch", args.batch), ("--labels", args.labels),
                          ("--blind", [args.blind] if args.blind else [])):
        for path in files:
            if not path.is_file():
                parser.error(f"missing {option} file {path}")
            command.extend([option, str(path)])
    load_dotenv(PROJECT / ".env", override=False)
    url = os.environ.get("STARFISH_DATABASE_URL")
    if not url:
        parser.error("set STARFISH_DATABASE_URL in the local environment or .env")
    batches = [tomllib.loads(path.read_text(encoding="utf-8"))["products"] for path in [LISTINGS_PATH, *args.batch]]
    db = f"starfish_321_{args.snapshot}_{args.run}"
    try:
        os.environ["STARFISH_DATABASE_URL"] = create_local_database(url, db)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Created local snapshot {db}", flush=True)
    with connect() as conn:
        migrate(conn)
        seed(conn, load_catalogue())
        plans = []
        for batch in batches:
            if hasattr(retrieval_au, "preflight"):  # the original branch predates this check
                plan = retrieval_au.preflight(conn, batch)
                if not plan["ok"]:
                    raise ValueError("batch preflight failed")
                plans.append(plan)
            print(import_batch(conn, batch), flush=True)
        if plans:
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.with_suffix(".preflight.json").open("x", encoding="utf-8") as handle:
                json.dump(plans, handle, indent=2)
    return subprocess.run(command).returncode


if __name__ == "__main__":
    raise SystemExit(main())
