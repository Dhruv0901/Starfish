"""Step 3.2 local Australian product search: branded products and Coles listings over the Step 3.1 concepts.

<<<<<<< HEAD
python -m shopping_assistant.retrieval import-au --file data/au-listings.toml
=======
python -m shopping_assistant.retrieval import-au --file .starfish-local/inputs/au-listings.toml
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
python -m shopping_assistant.retrieval search "QUERY" --scope au [--top-n 6] [--mode hybrid] [--debug]

The query planner separates positive and negative spans before ranking. A versioned, connection-local
index supports direct lookup and hard filtering on both lexical and semantic routes.
No Claude calls, no page fetches, no result cache.
"""

import datetime
import re
import time
import tomllib
from pathlib import Path

<<<<<<< HEAD
from . import ROOT
=======
from . import INPUTS
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
from .retrieval import (_ID, _KEYWORD_SQL, _SEMANTIC_SQL, CANDIDATES, LOCK_ALL, MODEL_ID, MODEL_REVISION, TEXT_FORMAT,
                        TS_CONFIG, _nonblank, _vector, check_search_args, check_vectors, encode, load_model,
                        text_hash)

from .retrieval_au_query import (CLAIMS, Index, concept_terms, decide, direct_hits, fast_reason, fold,
                                 identity_terms, parse_pack, parse_query, resolve, squash, tokens)

<<<<<<< HEAD
LISTINGS_PATH = ROOT / "data" / "au-listings.toml"
=======
LISTINGS_PATH = INPUTS / "au-listings.toml"
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
BRANDED_FORMAT = "branded-text-v1"  # change whenever branded_text changes: the next seed or import re-embeds all
BRANDED_VERSION = f"{MODEL_ID}@{MODEL_REVISION}/{BRANDED_FORMAT}"
CONCEPT_TOP = 3  # concepts per method expanded to their branded products
RETAILERS = {"coles": re.compile(r"https://www\.coles\.com\.au/product/[^/?#\s]+-([0-9]+)")}


# --- validating and importing a batch -----------------------------------------------------------------------------

_PRODUCT_KEYS = {"id", "concept", "brand", "line", "variant", "name", "aliases", "claims", "listings"}
_LISTING_KEYS = {"retailer", "item_id", "title", "pack", "url", "supplied_on", "rechecked_on"}


def _check_listing(listing, label: str, latest: datetime.date, seen: set) -> dict:
    where = f"{label} listing {listing.get('item_id')!r}" if isinstance(listing, dict) else label
    if (not isinstance(listing, dict) or set(listing) - _LISTING_KEYS
            or {"retailer", "item_id", "title", "pack", "url"} - set(listing)):
        raise ValueError(f"{where}: fields are retailer, item_id, title, pack, url and supplied_on and/or rechecked_on")
    if not all(_nonblank(listing[k]) for k in ("retailer", "item_id", "title", "pack", "url")):
        raise ValueError(f"{where}: retailer, item_id, title, pack and url must be non-blank text")
    url = RETAILERS.get(listing["retailer"])
    if url is None:
        raise ValueError(f"{where}: unknown retailer; known: {', '.join(RETAILERS)}")
    match = url.fullmatch(listing["url"])
    if not (re.fullmatch(r"[0-9]+", listing["item_id"]) and match and match[1] == listing["item_id"]):
        raise ValueError(f"{where}: item_id must be digits and match the end of the retailer url")
    dates = [listing[k] for k in ("supplied_on", "rechecked_on") if k in listing]
    if not dates or not all(type(d) is datetime.date and d <= latest for d in dates):
        raise ValueError(f"{where}: needs supplied_on and/or rechecked_on, as dates no later than today")
    pack = parse_pack(listing["pack"], whole=True)
    if pack is None:
        raise ValueError(f"{where}: pack {listing['pack']!r} is not a whole amount in g, kg, ml, L or pack")
    if (listing["retailer"], listing["item_id"]) in seen:
        raise ValueError(f"{where}: duplicate retailer item")
    seen.add((listing["retailer"], listing["item_id"]))
    return {"supplied_on": None, "rechecked_on": None, **listing, "quantity": pack[0], "unit": pack[1]}


def validate_evidence(p, title):
    """A different word order is fine. Substrings and evidence borrowed from another pack are not."""
    observed = set(tokens(title))
    for value in (p["brand"], p.get("line"), p.get("variant"), p["name"], *p["claims"]):
        if value and (not tokens(value) or set(tokens(value)) - observed):
            raise ValueError(f"{p['id']}: {value!r} not supported by listing title {title!r}")
    normal_title = " " + " ".join(tokens(title)) + " "
    # A regular product name can be a strict subset of a separately labelled variant.
    identity = set(tokens(p["name"])) | set(tokens(p.get("variant") or ""))
    for claim in CLAIMS:
        if f" {claim} " in normal_title and not set(claim.split()) <= identity:
            raise ValueError(f"{p['id']}: listing has a different labelled variant")
    for claim in p["claims"]:
        if f" {claim} " not in normal_title:
            raise ValueError(f"{p['id']}: unsupported label claim {claim!r}")


def _check_siblings(products, observations):
    """A general line cannot absorb a pack explicitly naming its more specific sibling."""
    siblings = {}
    for product in products:
        if product.get("variant"):
            group = (squash(product["brand"]), squash(product.get("line") or ""))
            siblings.setdefault(group, []).append((product["id"], set(tokens(product["variant"]))))
    for product, title in observations:
        group = (squash(product["brand"]), squash(product.get("line") or ""))
        name, observed = set(tokens(product["name"])), set(tokens(title))
        for sibling, variant in siblings.get(group, []):
            if sibling != product["id"] and variant <= observed and not variant <= name:
                raise ValueError(f"conflict: {product['id']} listing names the variant of {sibling}")


def validate_batch(products, latest: datetime.date | None = None) -> list[dict]:
    """Check a whole batch before anything is written; return it with optional fields filled and each pack parsed.
    Every individual listing must support the product, display name and label claims."""
    # One day ahead: a date written in Sydney is still tomorrow on a UTC machine such as a CI runner.
    latest = latest or datetime.date.today() + datetime.timedelta(days=1)
    if not isinstance(products, list) or not products:
        raise ValueError("the batch has no products")
    seen: dict[str, set] = {"id": set(), "name": set(), "brand, line and variant": set(), "listing": set()}
    checked = []
    for p in products:
        label = f"product {p.get('id')!r}" if isinstance(p, dict) else repr(p)
        if not isinstance(p, dict) or set(p) - _PRODUCT_KEYS or {"id", "concept", "brand", "name", "listings"} - set(p):
            raise ValueError(f"{label}: fields are id, concept, brand, name, listings and optional line, variant, "
                             "aliases, claims")
        p = {"line": None, "variant": None, "aliases": [], "claims": [], **p}
        texts = [p[k] for k in ("id", "concept", "brand", "name")] + [p[k] for k in ("line", "variant") if p[k] is not None]
        if not (all(map(_nonblank, texts))
                and all(isinstance(p[k], list) and all(map(_nonblank, p[k])) for k in ("aliases", "claims"))):
            raise ValueError(f"{label}: text fields must be non-blank (aliases and claims: lists of text)")
        if not (_ID.fullmatch(p["id"]) and _ID.fullmatch(p["concept"])):
            raise ValueError(f"{label}: id and concept must be lowercase words joined by hyphens")
        if unknown := set(p["claims"]) - set(CLAIMS):
            raise ValueError(f"{label}: unknown claims {sorted(unknown)}; known: {', '.join(CLAIMS)}")
        if not isinstance(p["listings"], list) or not p["listings"]:
            raise ValueError(f"{label}: needs at least one retailer listing as evidence")
        listings = [_check_listing(listing, label, latest, seen["listing"]) for listing in p["listings"]]
        for listing in listings:
            validate_evidence(p, listing["title"])
        identity = tuple(squash(v or "") for v in (p["brand"], p["line"], p["variant"]))
        for key, value in (("id", p["id"]), ("name", squash(p["name"])), ("brand, line and variant", identity)):
            if value in seen[key]:
                raise ValueError(f"{label}: duplicate {key}")
            seen[key].add(value)
        checked.append(p | {"listings": listings})
    _check_siblings(checked, ((p, s["title"]) for p in checked for s in p["listings"]))
    return checked


def load_batch(path: Path = LISTINGS_PATH) -> list[dict]:
    return validate_batch(tomllib.loads(path.read_text(encoding="utf-8")).get("products"))


def branded_text(p: dict, concept: dict) -> str:
    """The one text embedded per branded product (BRANDED_FORMAT). It inherits its concept's name, description and
    uses, so a concept edit re-embeds the concept's branded products. Packs and listing titles stay out, so a pack
    correction never re-embeds."""
    text = f"{p['name']}. Brand: {p['brand']}."
    if p.get("line"):
        text += f" Line: {p['line']}."
    if p.get("variant"):
        text += f" Variant: {p['variant']}."
    if p["aliases"]:
        text += f" Also called {', '.join(p['aliases'])}."
    if p["claims"]:
        text += f" Label: {', '.join(p['claims'])}."
    return text + f" {concept['name']}: {concept['description']} Used for {', '.join(concept['uses'])}."


_BRANDED_TSV = """
UPDATE branded_products b SET search_tsv = x.tsv
FROM (SELECT bp.id,
             setweight(to_tsvector(%(cfg)s::regconfig, concat_ws(', ', bp.name, bp.brand, bp.line, bp.variant,
                 array_to_string(bp.aliases, ', '), array_to_string(bp.claims, ', '),
                 array_to_string(tsvector_to_array(to_tsvector('simple',
                     string_agg(l.title, ' ' ORDER BY l.retailer, l.retailer_item_id))), ' '))), 'A')
             || setweight(to_tsvector(%(cfg)s::regconfig, concat_ws(', ', p.name, array_to_string(p.aliases, ', '),
                 array_to_string(p.uses, ', '))), 'D') AS tsv
      FROM branded_products bp JOIN products p ON p.id = bp.concept_id LEFT JOIN listings l ON l.product_id = bp.id
      GROUP BY bp.id, p.id) x
WHERE b.id = x.id AND b.search_tsv IS DISTINCT FROM x.tsv
"""

_BRANDED_SOURCE = """
SELECT b.id, b.name, b.brand, b.line, b.variant, b.aliases, b.claims,
       p.name AS concept_name, p.description AS concept_description, p.uses AS concept_uses, e.version, e.input_hash
FROM branded_products b JOIN products p ON p.id = b.concept_id LEFT JOIN branded_embeddings e ON e.product_id = b.id
ORDER BY b.id
"""

_UPSERT_BRANDED_EMBEDDING = """
INSERT INTO branded_embeddings (product_id, version, input_hash, embedding) VALUES (%s, %s, %s, %s::vector)
ON CONFLICT (product_id) DO UPDATE SET version = EXCLUDED.version, input_hash = EXCLUDED.input_hash,
    embedding = EXCLUDED.embedding
"""


def refresh_branded(conn, embed=encode) -> int:
    """Inside the caller's transaction: rebuild keyword text that changed, then embed only the branded products whose
    text (including inherited concept text) or model version changed. Returns how many were embedded."""
    from psycopg.rows import dict_row

    conn.execute(_BRANDED_TSV, {"cfg": TS_CONFIG})
    rows = conn.cursor(row_factory=dict_row).execute(_BRANDED_SOURCE).fetchall()
    texts = {r["id"]: branded_text(r, {"name": r["concept_name"], "description": r["concept_description"],
                                       "uses": r["concept_uses"]}) for r in rows}
    stale = [r["id"] for r in rows if (r["version"], r["input_hash"]) != (BRANDED_VERSION, text_hash(texts[r["id"]]))]
    vectors = embed([texts[pid] for pid in stale]) if stale else []
    check_vectors(vectors, len(stale))
    if stale:
        with conn.cursor() as cur:
            cur.executemany(_UPSERT_BRANDED_EMBEDDING, [(pid, BRANDED_VERSION, text_hash(texts[pid]), _vector(v))
                                                        for pid, v in zip(stale, vectors)])
    return len(stale)


_UPSERT_BRANDED = """
INSERT INTO branded_products (id, concept_id, brand, line, variant, name, aliases, claims)
VALUES (%(id)s, %(concept)s, %(brand)s, %(line)s, %(variant)s, %(name)s, %(aliases)s, %(claims)s)
ON CONFLICT (id) DO UPDATE SET brand = EXCLUDED.brand, line = EXCLUDED.line, variant = EXCLUDED.variant,
    name = EXCLUDED.name, aliases = EXCLUDED.aliases, claims = EXCLUDED.claims
WHERE (branded_products.brand, branded_products.line, branded_products.variant, branded_products.name,
       branded_products.aliases, branded_products.claims)
      IS DISTINCT FROM (EXCLUDED.brand, EXCLUDED.line, EXCLUDED.variant, EXCLUDED.name, EXCLUDED.aliases, EXCLUDED.claims)
"""

# _plan has already merged dates against the locked observation.
_UPSERT_LISTING = """
INSERT INTO listings (retailer, retailer_item_id, product_id, title, pack_quantity, pack_unit, source_url,
                      supplied_on, rechecked_on)
VALUES (%(retailer)s, %(item_id)s, %(product_id)s, %(title)s, %(quantity)s, %(unit)s, %(url)s, %(supplied_on)s,
        %(rechecked_on)s)
ON CONFLICT (retailer, retailer_item_id) DO UPDATE SET title = EXCLUDED.title, pack_quantity = EXCLUDED.pack_quantity,
    pack_unit = EXCLUDED.pack_unit, source_url = EXCLUDED.source_url,
    supplied_on = EXCLUDED.supplied_on, rechecked_on = EXCLUDED.rechecked_on
"""


def _key(p):
    return tuple(squash(p[k] or "") for k in ("brand", "line", "variant"))


def _observation(row):
    return tuple(row[k] for k in ("title", "quantity", "unit", "url"))


def _evidence_dates(row, old):
    """A carried-over date cannot verify changed facts. Never downgrade unchanged evidence."""
    if old is None:
        return row
    if _observation(row) == _observation(old):
        return row | {k: max(filter(None, [row[k], old[k]]), default=None)
                      for k in ("rechecked_on", "supplied_on")}
    if row["rechecked_on"] and old["rechecked_on"] and row["rechecked_on"] <= old["rechecked_on"]:
        if not row["supplied_on"]:
            raise ValueError("changed listing needs a supplied observation or a fresh recheck")
        return row | {"rechecked_on": None}
    return row


def _plan(conn, products):
    """Compare a validated batch with the actual database, including untouched packs of each ID."""
    from psycopg.rows import dict_row

    known = {cid for (cid,) in conn.execute("SELECT id FROM products")}
    if missing := sorted({p["concept"] for p in products} - known):
        raise ValueError(f"unknown concept IDs: {missing}; run seed first")
    with conn.cursor(row_factory=dict_row) as cur:
        stored = {p["id"]: p for p in cur.execute(
            "SELECT id, concept_id AS concept, brand, line, variant, name, aliases, claims FROM branded_products")}
        owners = {(s["retailer"], s["item_id"]): s for s in cur.execute(
            "SELECT retailer, retailer_item_id AS item_id, product_id, title, pack_quantity AS quantity, "
            "pack_unit AS unit, source_url AS url, supplied_on, rechecked_on FROM listings")}
    identities = {_key(p): pid for pid, p in stored.items()}
    names = {squash(p["name"]): pid for pid, p in stored.items()}
    changes = {table: {op: [] for op in ("insert", "update", "duplicate")} for table in ("products", "listings")}
    writes, packs = [], []
    incoming = {p["id"]: p for p in products}
    for pid, p in incoming.items():
        old = stored.get(pid)
        if old and old["concept"] != p["concept"]:
            raise ValueError(f"conflict: {pid} already links to another concept")
        if identities.get(_key(p), pid) != pid or names.get(squash(p["name"]), pid) != pid:
            raise ValueError(f"conflict with a stored product: {pid}")
        if old and _key(old) != _key(p):
            raise ValueError(f"conflict: {pid} changed brand, line or variant. Review the stable identity first")
        action = "insert" if old is None else "update" if any(p[k] != old[k] for k in old) else "duplicate"
        changes["products"][action].append(pid)
        if action != "duplicate":
            writes.append(p)
        for listing in p["listings"]:
            key = (listing["retailer"], listing["item_id"])
            before = owners.get(key)
            if before and before["product_id"] != pid:
                raise ValueError(f"conflict: listings {key} belong to another product")
            row = _evidence_dates(listing | {"product_id": pid}, before)
            action = ("insert" if before is None else
                      "update" if any(before[k] != row[k] for k in before) else "duplicate")
            changes["listings"][action].append(":".join(key))
            if action != "duplicate":
                packs.append(row)
            owners[key] = row
    for row in owners.values():
        if row["product_id"] in incoming:
            validate_evidence(incoming[row["product_id"]], row["title"])
    combined = stored | incoming
    _check_siblings(combined.values(), ((combined[s["product_id"]], s["title"]) for s in owners.values()))
    return changes, writes, packs


def preflight(conn, products):
    """No writes or embeddings. A real import repeats all checks under the writer lock."""
    try:
        changes, _, _ = _plan(conn, validate_batch(products))
    except ValueError as exc:
        key = "conflicts" if str(exc).startswith("conflict") else "rejections"
        return {"ok": False, key: [str(exc)]}
    return {"ok": True, **changes, "conflicts": [], "rejections": []}


def import_batch(conn, products: list[dict], embed=encode) -> dict:
    """Validate, preflight, write changes, refresh and audit in one transaction. Never remove omitted rows."""
    products = validate_batch(products)
    with conn.transaction():
        conn.execute(LOCK_ALL)
        _, writes, packs = _plan(conn, products)
        with conn.cursor() as cur:
            if writes:
                cur.executemany(_UPSERT_BRANDED, writes)
            if packs:
                cur.executemany(_UPSERT_LISTING, packs)
        embedded = refresh_branded(conn, embed)
    return {"products": len(products), "listings": sum(len(p["listings"]) for p in products),
            "products_written": len(writes), "listings_written": len(packs), "embedded": embedded}


class DeadlineExceeded(Exception):
    """Not a TimeoutError: that is an OSError, which the encoder fallback below would swallow."""


# --- searching ----------------------------------------------------------------------------------------------------

_INDEX_SQL = """
SELECT b.id, b.concept_id AS concept, b.brand, b.line, b.variant, b.name, b.aliases, b.claims,
       json_agg(json_build_object('retailer', l.retailer, 'item_id', l.retailer_item_id, 'title', l.title,
                                  'quantity', l.pack_quantity, 'unit', l.pack_unit)
                ORDER BY l.retailer, l.pack_quantity, l.retailer_item_id) AS listings
FROM branded_products b JOIN listings l ON l.product_id = b.id
GROUP BY b.id
ORDER BY b.id
"""

_BRANDED_KEYWORD_SQL = """
SELECT b.id, ts_rank(b.search_tsv, q.query) AS score
FROM branded_products b,
     (SELECT replace(plainto_tsquery(%(cfg)s::regconfig, %(text)s)::text, ' & ', ' | ')::tsquery AS query) q
WHERE b.search_tsv @@ q.query
ORDER BY score DESC, b.id
LIMIT %(limit)s
"""

_BRANDED_SEMANTIC_SQL = """
SELECT product_id, 1 - (embedding <=> %(vec)s::vector) AS score
FROM branded_embeddings
WHERE version = %(version)s
ORDER BY embedding <=> %(vec)s::vector, product_id
LIMIT %(limit)s
"""


def load_index(conn) -> tuple[list[dict], list[dict]]:
    """Branded products that have at least one listing (others are never searchable), and every concept's names."""
    from psycopg.rows import dict_row

    cur = conn.cursor(row_factory=dict_row)
    return (cur.execute(_INDEX_SQL).fetchall(),
            cur.execute("SELECT id, name, category, subcategory, aliases, description, uses FROM products ORDER BY id").fetchall())


def ranked(rows) -> dict[str, tuple[int, float]]:
    """ID -> (rank, score) for rows sorted best first, score last. Equal scores share a rank (1, 2, 2, 4), so the ID
    order SQL uses to make a list deterministic never turns a real tie into a preference."""
    out: dict[str, tuple[int, float]] = {}
    rank, last = 0, None
    for position, row in enumerate(rows, start=1):
        if float(row[-1]) != last:
            rank, last = position, float(row[-1])
        out[row[0]] = (rank, last)
    return out


def expand(concept_rows, products: list[dict]) -> dict[str, tuple[int, float]]:
    """Branded product ID -> (rank, score) of its concept. A concept's variants tie, so they cannot boost each other."""
    of = ranked(concept_rows)
    return {p["id"]: of[p["concept"]] for p in products if p["concept"] in of}


def _search_index(conn):
    """Never cache in-flight writes. Each autocommit reader checks the database generation."""
    if not conn.autocommit or conn.info.transaction_status:
        return Index(*load_index(conn))
    version = conn.execute("SELECT generation FROM au_index_state").fetchone()[0]
    cached = getattr(conn, "_starfish_au", None)
    if cached and cached[0] == version:
        return cached[1]
    index = Index(*load_index(conn))
    conn._starfish_au = (version, index)
    return index


def search_au(conn, query: str, top_n: int = 6, mode: str = "hybrid", debug: bool = False, fast: bool = True, *,
              signals: dict | None = None, deadline: float | None = None) -> dict:
    """Default hybrid may skip encoding for resolved requests. Forced modes always run their own lists.

    For the live router only: `signals` receives the evidence behind the result, counted before top_n, and its
    timings even when the search fails. No stage starts after `deadline` (time.perf_counter)."""
    check_search_args(query, top_n, mode)
    started = time.perf_counter()
    timings = {}
    if signals is not None:
        signals["timings"] = timings

    def timed(stage, fn):
        if deadline is not None and time.perf_counter() >= deadline:
            raise DeadlineExceeded(stage)
        t = time.perf_counter()
        try:
            return fn()
        finally:
            timings[stage] = round((time.perf_counter() - t) * 1000, 3)

    index = timed("index_ms", lambda: _search_index(conn))
    products = list(index.products.values())
    q = timed("parse_ms", lambda: parse_query(query))
    hits = index.hits(q)
    intent = resolve(q, index, hits)
    skip = fast_reason(q, index, hits, intent) if fast else None
    lists, concept_rows = {}, {}
    route, reason = mode, "forced method" if not fast else "description or unresolved terms"
    if skip and mode != "keyword":
        route, reason = "direct", skip
    if mode != "semantic":
        concept_rows["keyword"], branded = timed("keyword_db_ms", lambda: (
            conn.execute(_KEYWORD_SQL, {"cfg": TS_CONFIG, "text": q["text"], "limit": CONCEPT_TOP}).fetchall(),
            conn.execute(_BRANDED_KEYWORD_SQL, {"cfg": TS_CONFIG, "text": q["text"], "limit": CANDIDATES}).fetchall()))
        lists["concept_keyword"] = expand(concept_rows["keyword"], products)
        lists["branded_keyword"] = ranked(branded)
    if mode != "keyword" and route != "direct":
        try:
            timed("model_load_ms", load_model)
            vec = _vector(timed("encode_ms", lambda: encode([q["text"]])[0]))
        except (ImportError, OSError, RuntimeError) as exc:
            if mode != "hybrid" or not fast:
                raise
            route, reason = "keyword_fallback", f"encoder unavailable ({type(exc).__name__})"
        else:
            concept_rows["semantic"], branded = timed("semantic_db_ms", lambda: (
                conn.execute(_SEMANTIC_SQL, {"vec": vec, "model": MODEL_ID, "revision": MODEL_REVISION,
                                            "format": TEXT_FORMAT, "limit": CONCEPT_TOP}).fetchall(),
                conn.execute(_BRANDED_SEMANTIC_SQL, {"vec": vec, "version": BRANDED_VERSION,
                                                     "limit": CANDIDATES}).fetchall()))
            if not concept_rows["semantic"]:
                raise RuntimeError(f"No concept embeddings for {MODEL_ID} at {MODEL_REVISION[:7]}: run seed.")
            if products and not branded:
                raise RuntimeError(f"No branded embeddings of version {BRANDED_VERSION}: run seed or import-au.")
            lists["concept_semantic"] = expand(concept_rows["semantic"], products)
            lists["branded_semantic"] = ranked(branded)
    out, info = timed("fusion_ms", lambda: decide(q, products, index.concepts.values(), hits, lists, top_n,
                                               index=index, intent=intent, timings=timings))
    timings["fusion_ms"] = round(timings["fusion_ms"] - timings["filter_ms"], 3)
    timings["total_ms"] = round((time.perf_counter() - started) * 1000, 3)
    out = {"query": query, "scope": "au", "mode": mode, "top_n": top_n, **out}
    if route == "keyword_fallback":
        out["degraded"] = route
    if signals is not None:
        signals.update(q=q, index=index, hits=hits, eligible=info["eligible"], route=route)
    if debug:
        for item in out["results"]:
            pid = item["product_id"]
            item["ranks"] = {name: ranks[pid][0] for name, ranks in lists.items() if pid in ranks}
            item["scores"] = {name: round(ranks[pid][1], 4) for name, ranks in lists.items() if pid in ranks}
            item["fused_score"] = round(info["fused"].get(pid, 0.0), 6)
        out |= {"exact_matches": hits, "named_concept": info["named_concept"], "spans": q["spans"],
                "route": route, "reason": reason, "model_used": "concept_semantic" in lists,
                "counts": info["counts"], "unresolved": info["unresolved"],
                "filters": {"size": q["size"], "claims": q["claims"], "invalid": q["invalid"],
                            "exclude": q["excluded"], "exclude_sizes": q["denied_sizes"], "use": q["uses"],
                            "required": sorted(q["required"]), "brands": sorted(intent["brands"]),
                            "choices": [sorted(g) for g in q["choices"]],
                            "type": intent["typed"]},
                "concepts": {m: [[r[0], round(float(r[-1]), 4)] for r in rows] for m, rows in concept_rows.items()},
                "rejected": info["rejected"], "fast_path": route == "direct", "timings_ms": timings}
    return out
