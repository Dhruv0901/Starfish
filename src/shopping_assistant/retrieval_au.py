"""Step 3.2 local Australian product search: branded products and Coles listings over the Step 3.1 concepts.

python -m shopping_assistant.retrieval import-au --file .starfish-local/inputs/au-listings.toml
python -m shopping_assistant.retrieval search "QUERY" --scope au [--top-n 6] [--mode hybrid] [--debug]

Three identities: a concept (products.id from Step 3.1: what the shopper means), a branded product (one brand,
line and variant) and a listing (one retailer pack, keyed by the retailer's item ID). Search runs in four steps:

1. Direct lookup: the query names a product (its line, its brand when it has no line, its display name, an
   alias or a listing title), after folding case, apostrophes, spaces, hyphens and plurals.
2. Description lookup, only when nothing is named: the top concepts by keyword and/or meaning are expanded to
   their branded products. Branded keyword and vector search reorder those but never add a product alone.
3. Structured checks: a brand, variant, label claim or pack size the query states must hold.
4. An honest status: exact, candidates, or an empty list with a reason.

No Claude calls, no page fetches, no result cache.
"""

import datetime
import re
import time
import tomllib
import unicodedata
from decimal import Decimal
from pathlib import Path

from . import ROOT
from .retrieval import (_ID, _KEYWORD_SQL, _SEMANTIC_SQL, CANDIDATES, LOCK_ALL, MODEL_ID, MODEL_REVISION, TEXT_FORMAT,
                        TS_CONFIG, _nonblank, _vector, check_search_args, check_vectors, encode, load_model, rrf,
                        text_hash)

LISTINGS_PATH = ROOT / ".starfish-local" / "inputs" / "au-listings.toml"
BRANDED_FORMAT = "branded-text-v1"  # change whenever branded_text changes: the next seed or import re-embeds all
BRANDED_VERSION = f"{MODEL_ID}@{MODEL_REVISION}/{BRANDED_FORMAT}"
CONCEPT_TOP = 3  # concepts per method expanded to their branded products
CLAIMS = ("gluten free", "dairy free", "lactose free")  # label claims: lactose free is not dairy free
RETAILERS = {"coles": re.compile(r"https://www\.coles\.com\.au/product/[^/?#\s]+-([0-9]+)")}
UNITS = {"g": ("g", 1), "gm": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "kg": ("g", 1000), "kilo": ("g", 1000),
         "kilos": ("g", 1000), "ml": ("ml", 1), "l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000),
         "liter": ("ml", 1000), "liters": ("ml", 1000), "pack": ("each", 1)}
_SIZE = re.compile(r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)\s*("  # 1,200 has a thousands comma
                   + "|".join(sorted(UNITS, key=len, reverse=True)) + r")\b")


# --- normalising text ---------------------------------------------------------------------------------------------

def fold(text: str) -> str:
    """Width and case folded, apostrophes dropped: Arnott's = Arnotts."""
    return re.sub(r"['’‘`]", "", unicodedata.normalize("NFKC", text).casefold())


def tokens(text: str) -> list[str]:
    return re.findall(r"[0-9a-z]+", fold(text))


def squash(text: str) -> str:
    """Spaces, hyphens and punctuation gone: Weet-Bix = Weetbix = weet bix."""
    return "".join(tokens(text))


def stem(word: str) -> str:
    """Without a final s, so "Tim Tams" names Tim Tam."""
    return word[:-1] if word.endswith("s") and len(word) > 2 else word


def parse_pack(text: str, whole: bool = False) -> tuple[int, str] | None:
    """The first pack size in `text` as whole grams, millilitres or items: '1.2kg' -> (1200, 'g'). With whole=True the
    text must be only a pack size. '1,200g' is 1200 g. None if there is none or it is not a whole amount."""
    match = (_SIZE.fullmatch if whole else _SIZE.search)(fold(text).strip())
    if not match:
        return None
    unit, factor = UNITS[match[2]]
    amount = Decimal(match[1].replace(",", "")) * factor
    return (int(amount), unit) if amount > 0 and amount == amount.to_integral_value() else None


def parse_query(query: str) -> dict:
    """Every run of up to 8 consecutive words squashed (and without a final s), the stated pack size and claims, and
    the query's words without its pack size, also squashed whole."""
    words, folded = tokens(query), fold(query)
    grams = set()
    for i in range(len(words)):
        for j in range(i + 1, min(len(words), i + 8) + 1):
            gram = "".join(words[i:j])
            grams |= {gram, stem(gram)}
    claims = [c for c in CLAIMS
              if re.search(rf"\b{c.split()[0]}[\s-]*free\b|\b(?:no|without|non)[\s-]*{c.split()[0]}\b", folded)]
    rest = tokens(_SIZE.sub(" ", folded))
    return {"grams": grams, "size": parse_pack(query), "claims": claims, "words": rest, "whole": "".join(rest)}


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


def validate_batch(products, latest: datetime.date | None = None) -> list[dict]:
    """Check a whole batch before anything is written; return it with optional fields filled and each pack parsed.
    Brand, line, variant and claims must each appear in one of the product's own listing titles (retailer evidence)."""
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
        titles = [squash(listing["title"]) for listing in listings]
        if unsupported := [v for v in (p["brand"], p["line"], p["variant"], *p["claims"])
                           if v and not any(squash(v) in t for t in titles)]:
            raise ValueError(f"{label}: {unsupported} not in any of its listing titles")
        identity = tuple(squash(v or "") for v in (p["brand"], p["line"], p["variant"]))
        for key, value in (("id", p["id"]), ("name", p["name"].casefold()), ("brand, line and variant", identity)):
            if value in seen[key]:
                raise ValueError(f"{label}: duplicate {key}")
            seen[key].add(value)
        checked.append(p | {"listings": listings})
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
                 string_agg(l.title, ', ' ORDER BY l.retailer, l.retailer_item_id))), 'A')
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

# A batch without a date keeps the stored one: a later supplied-only batch cannot erase a recheck.
_UPSERT_LISTING = """
INSERT INTO listings (retailer, retailer_item_id, product_id, title, pack_quantity, pack_unit, source_url,
                      supplied_on, rechecked_on)
VALUES (%(retailer)s, %(item_id)s, %(product_id)s, %(title)s, %(quantity)s, %(unit)s, %(url)s, %(supplied_on)s,
        %(rechecked_on)s)
ON CONFLICT (retailer, retailer_item_id) DO UPDATE SET title = EXCLUDED.title, pack_quantity = EXCLUDED.pack_quantity,
    pack_unit = EXCLUDED.pack_unit, source_url = EXCLUDED.source_url,
    supplied_on = coalesce(EXCLUDED.supplied_on, listings.supplied_on),
    rechecked_on = coalesce(EXCLUDED.rechecked_on, listings.rechecked_on)
WHERE (listings.title, listings.pack_quantity, listings.pack_unit, listings.source_url, listings.supplied_on,
       listings.rechecked_on)
      IS DISTINCT FROM (EXCLUDED.title, EXCLUDED.pack_quantity, EXCLUDED.pack_unit, EXCLUDED.source_url,
                        coalesce(EXCLUDED.supplied_on, listings.supplied_on),
                        coalesce(EXCLUDED.rechecked_on, listings.rechecked_on))
"""


def import_batch(conn, products: list[dict], embed=encode) -> dict:
    """Upsert one batch in one transaction: products, listings, keyword text, then vectors for new or changed text only.
    Never deletes: a partial batch is an update. A product that would move to another concept, a listing that belongs
    to another product, or a name or variant held by another product is a conflict, and nothing is written."""
    import psycopg

    products = validate_batch(products)
    listings = [listing | {"product_id": p["id"]} for p in products for listing in p["listings"]]
    try:
        with conn.transaction():
            conn.execute(LOCK_ALL)
            known = {cid for (cid,) in conn.execute("SELECT id FROM products")}
            if missing := sorted({p["concept"] for p in products} - known):
                raise ValueError(f"unknown concept IDs: {missing}; run seed first")
            stored = dict(conn.execute("SELECT id, concept_id FROM branded_products WHERE id = ANY(%s)",
                                       ([p["id"] for p in products],)).fetchall())
            if moved := sorted(p["id"] for p in products if stored.get(p["id"], p["concept"]) != p["concept"]):
                raise ValueError(f"conflict: {moved} already link to another concept; IDs are stable")
            owner = {(listing["retailer"], listing["item_id"]): listing["product_id"] for listing in listings}
            stored_owners = conn.execute(
                "SELECT retailer, retailer_item_id, product_id FROM listings "
                "WHERE (retailer, retailer_item_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
                ([r for r, _ in owner], [i for _, i in owner])).fetchall()
            if clash := sorted(f"{r}:{i}" for r, i, pid in stored_owners if owner[(r, i)] != pid):
                raise ValueError(f"conflict: listings {clash} belong to another product")
            with conn.cursor() as cur:
                cur.executemany(_UPSERT_BRANDED, products)
                products_written = cur.rowcount
                cur.executemany(_UPSERT_LISTING, listings)
                listings_written = cur.rowcount
            embedded = refresh_branded(conn, embed)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(f"conflict with a stored product: {exc.diag.message_detail}") from exc
    return {"products": len(products), "listings": len(listings), "products_written": products_written,
            "listings_written": listings_written, "embedded": embedded}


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
            cur.execute("SELECT id, name, aliases FROM products ORDER BY id").fetchall())


def concept_terms(concepts: list[dict]) -> dict[str, str | None]:
    """Squashed concept name or alias -> concept ID, or None when it belongs to several concepts ("berries" is
    blueberries and strawberries): such a term is still generic but names no single concept."""
    terms: dict[str, str | None] = {}
    for c in concepts:
        for t in {squash(t) for t in (c["name"], *c["aliases"])}:
            terms[t] = c["id"] if terms.get(t, c["id"]) == c["id"] else None
    return terms


def identity_terms(p: dict, generic) -> set[str]:
    """What names this product: display name, aliases, listing titles and its line (or its brand when it has no line).
    A term that is also a concept's name or alias, such as "barista oat milk", is generic and does not count."""
    names = [p["name"], *p["aliases"], *(listing["title"] for listing in p["listings"])]
    names += [p["line"], f"{p['brand']} {p['line']}"] if p.get("line") else [p["brand"]]
    return {squash(n) for n in names} - set(generic)


def direct_hits(q: dict, products: list[dict], generic) -> dict[str, str]:
    """Product ID -> the longest of its names that the query contains."""
    hits = {}
    for p in products:
        if found := identity_terms(p, generic) & q["grams"]:
            hits[p["id"]] = max(found, key=lambda t: (len(t), t))
    return hits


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


def strays(q: dict, p: dict, concepts: list[dict]) -> set[str]:
    """Query words that are part of some concept's name or alias but not of this product, its listings, its concept
    or a stated claim (with its "no", "non" or "without"): "chocolate" in "Oatly chocolate milk". A named product
    with a stray is not an exact match."""
    concept = next(c for c in concepts if c["id"] == p["concept"])
    own = [p["brand"], p["name"], p.get("line") or "", p.get("variant") or "", *p["aliases"], *q["claims"],
           "no non without" if q["claims"] else "", *(x["title"] for x in p["listings"]), concept["name"],
           *concept["aliases"]]
    known = {stem(w) for text in own for w in tokens(text)}
    vocab = {stem(w) for c in concepts for text in (c["name"], *c["aliases"]) for w in tokens(text)}
    return {w for w in map(stem, q["words"]) if w in vocab and w not in known}


def constrain(q: dict, pool: list[dict], rejected: dict) -> list[tuple[dict, list[dict]]]:
    """Keep products that meet every stated brand, variant (only if a product in the pool has it), label claim and
    pack size, each with its matching listings. Records each rejection's reason in `rejected`."""
    brands = {squash(p["brand"]) for p in pool} & q["grams"]
    variants = {squash(p["variant"]) for p in pool if p.get("variant")} & q["grams"]
    kept = []
    for p in pool:
        listings = [x for x in p["listings"] if q["size"] in (None, (x["quantity"], x["unit"]))]
        missing = [c for c in q["claims"] if c not in p["claims"]]
        if brands and squash(p["brand"]) not in brands:
            rejected[p["id"]] = "brand"
        elif variants and squash(p.get("variant") or "") not in variants:
            rejected[p["id"]] = "variant"
        elif missing:
            rejected[p["id"]] = f"no {', '.join(missing)} claim"
        elif not listings:
            rejected[p["id"]] = "no listing of that size"
        else:
            kept.append((p, listings))
    return kept


def decide(q: dict, products: list[dict], concepts: list[dict], hits: dict, lists: dict, top_n: int) -> tuple[dict, dict]:
    """Pick, check and order the results. Pure: offline tests drive it without a database. `lists` maps a list name to
    {branded ID: (rank, score)}; concept_* lists decide which products may appear, branded_* lists only reorder."""
    terms = concept_terms(concepts)
    named = terms.get(q["whole"])
    fused = dict(rrf({name: {pid: rank for pid, (rank, _) in ranks.items()} for name, ranks in lists.items()}))
    if hits:
        pool = sorted(hits)
    elif named:
        pool = [p["id"] for p in products if p["concept"] == named]
    else:
        pool = sorted({pid for name, ranks in lists.items() if name.startswith("concept") for pid in ranks})
    by_id = {p["id"]: p for p in products}
    rejected: dict[str, str] = {}
    kept = constrain(q, [by_id[pid] for pid in pool], rejected)
    kept.sort(key=lambda pl: (-len(hits.get(pl[0]["id"], "")), -fused.get(pl[0]["id"], 0.0),
                              pl[0].get("variant") is not None, pl[0]["name"]))
    if kept:
        status = "exact" if hits and len(kept) == 1 and not strays(q, kept[0][0], concepts) else "candidates"
    else:
        status = ("no_matching_listing" if hits else "concept_only" if named and not pool
                  else "no_confirmed_match" if pool else "no_match")
    concept = next(({"id": c["id"], "name": c["name"]} for c in concepts if c["id"] == named), None)
    results = [{"rank": rank, "product_id": p["id"], "concept_id": p["concept"], "name": p["name"], "brand": p["brand"],
                "variant": p.get("variant"),
                "listings": [{"retailer": x["retailer"], "retailer_item_id": x["item_id"], "title": x["title"],
                              "pack": {"quantity": x["quantity"], "unit": x["unit"]}} for x in listings]}
               for rank, (p, listings) in enumerate(kept[:top_n], start=1)]
    return ({"status": status, "concept": concept, "results": results},
            {"exact_matches": hits, "named_concept": named, "rejected": rejected, "fused": fused})


def search_au(conn, query: str, top_n: int = 6, mode: str = "hybrid", debug: bool = False, fast: bool = True) -> dict:
    """Search Australian branded products. Results are read from stored records. With fast=True a query that names a
    product or a concept skips query encoding; fast=False runs every list of the mode (for method comparisons)."""
    check_search_args(query, top_n, mode)
    started = time.perf_counter()
    timings: dict[str, float] = {}

    def timed(stage, fn):
        t = time.perf_counter()
        result = fn()
        timings[stage] = round((time.perf_counter() - t) * 1000, 3)
        return result

    products, concepts = timed("index_ms", lambda: load_index(conn))
    q = parse_query(query)
    terms = concept_terms(concepts)
    hits = direct_hits(q, products, terms)
    lists: dict[str, dict] = {}
    concept_rows: dict[str, list] = {}
    if mode != "semantic":
        concept_rows["keyword"], branded = timed("keyword_db_ms", lambda: (
            conn.execute(_KEYWORD_SQL, {"cfg": TS_CONFIG, "text": query, "limit": CONCEPT_TOP}).fetchall(),
            conn.execute(_BRANDED_KEYWORD_SQL, {"cfg": TS_CONFIG, "text": query, "limit": CANDIDATES}).fetchall()))
        lists["concept_keyword"] = expand(concept_rows["keyword"], products)
        lists["branded_keyword"] = ranked(branded)
    if mode != "keyword" and not (fast and (hits or terms.get(q["whole"]))):
        timed("model_load_ms", load_model)  # near zero once loaded
        vec = _vector(timed("encode_ms", lambda: encode([query])[0]))  # one encoding serves both vector searches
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
    out, info = timed("fusion_ms", lambda: decide(q, products, concepts, hits, lists, top_n))
    timings["total_ms"] = round((time.perf_counter() - started) * 1000, 3)

    out = {"query": query, "scope": "au", "mode": mode, "top_n": top_n, **out}
    if debug:
        for item in out["results"]:
            pid = item["product_id"]
            item["ranks"] = {name: ranks[pid][0] for name, ranks in lists.items() if pid in ranks}
            item["scores"] = {name: round(ranks[pid][1], 4) for name, ranks in lists.items() if pid in ranks}
            item["fused_score"] = round(info["fused"].get(pid, 0.0), 6)
        out |= {"exact_matches": info["exact_matches"], "named_concept": info["named_concept"],
                "filters": {"size": q["size"], "claims": q["claims"]},
                "concepts": {m: [[r[0], round(float(r[-1]), 4)] for r in rows] for m, rows in concept_rows.items()},
                "rejected": info["rejected"], "fast_path": mode != "keyword" and "concept_semantic" not in lists,
                "timings_ms": timings}
    return out
