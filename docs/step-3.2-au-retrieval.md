# Step 3.2: local search for real Australian supermarket products

Local only. No Claude calls, page fetches during search, result cache or hosted service. `POST /recommendations`,
the live Claude path, the public schemas, the mobile app and Render are unchanged (apart from one audit fix, below),
and nothing here measures the live app. Commands: [setup guide](setup.md), "Australian branded search". Raw benchmark
report: [au-benchmark-2026-12-14.json](au-benchmark-2026-12-14.json).

**Audit fixes, 14 December.** A whole-repo audit led to six fixes before commit. A named product is no longer
`exact` when another query word names something else ("Oatly chocolate milk"). A name or alias shared by two
concepts ("berries") names neither. "1,200g" now reads as 1200 g, not 200 g. Evidence dates may be one day ahead,
so a Sydney date passes on a UTC CI runner. `validation.strict_loads` turns too-deeply nested JSON into a
`ValueError`, so `POST /recommendations` answers it with a 400 instead of dropping the connection; this is the only
change on the live path. CI now runs the 32 database tests in a new `database` job. The benchmark and test counts
below are from the fixed code.

## What was asked versus what was delivered

| Asked | Delivered |
| --- | --- |
| 500–750 verified branded variants from Coles | **11 variants, 12 pack listings, 4 of 150 concepts**: the supplied starter set only |
| Importer, search, tests and benchmark | Complete, on that subset |

**Shortfall: 489 to 739 variants.** The repo holds no authorised Coles data file. When I fetched each of the 12
supplied pages once, coles.com.au served a bot-check page ("Pardon Our Interruption") for 8 of them. Collecting
hundreds more pages would mean getting around that check, so I did not try. I did not collect any
manufacturer pages either. I wrote no product from memory: every record traces to a Coles listing. To add a
<<<<<<< HEAD
batch, write a file shaped like `data/au-listings.toml` and run the command below. A partial batch only updates;
it never deletes anything.

```powershell
.venv\Scripts\python -m shopping_assistant.retrieval import-au --file data/au-listings-batch-2.toml
=======
batch, write a file shaped like `.starfish-local/inputs/au-listings.toml` and run the command below. A partial batch only updates;
it never deletes anything.

```powershell
.venv\Scripts\python -m shopping_assistant.retrieval import-au --file .starfish-local/inputs/au-listings-batch-2.toml
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
```

### Evidence, by record

| Status | Listings | Coles item IDs |
| --- | ---: | --- |
| Supplied (observed 13 Dec 2026, from the brief) | 12 | all twelve |
| Independently rechecked 13 Dec 2026: page loaded, same title and pack | 4 | 5998852, 3741980, 3447643, 8655375 |
| Recheck attempted, blocked by the bot check, so supplied only | 8 | 329607, 7029292, 2001784, 9393015, 429612, 4309124, 3488980, 4387300 |
| Rejected | 0 | no other candidates were collected |

Each listing stores `supplied_on` and `rechecked_on` separately. `evidence` is derived from them, and a later
supplied-only batch cannot erase a recheck.

## What was built

| Piece | Where | Notes |
| --- | --- | --- |
| Migration | `migrations/002_au_catalogue.sql` | Forward-only on top of 001. `branded_products` (stable ID, concept link with no cascade, brand, line, variant, display name, aliases, claims; unique name and unique brand + line + variant), `listings` (key `(retailer, retailer_item_id)` with the item ID as text, exact title, `pack_quantity` + `pack_unit` in g/ml/each, source URL, evidence dates), `branded_embeddings` (one vector per product with a `version` and input hash). |
<<<<<<< HEAD
| Starter batch | `data/au-listings.toml` | 11 products with 12 listings. Original and Double Coat are separate products. The 575 g and 1.2 kg Weet-Bix are one product with two listings, and each keeps Coles' own title. |
| Import | `retrieval_au.import_batch`, `... retrieval import-au --file` | Checks the whole batch before writing. Item IDs must be digits and must match the end of the Coles URL. Packs must be whole amounts. Every listing needs an evidence date that is not in the future (one day of slack, so a date written in Sydney still passes on a UTC CI runner). No duplicate IDs, names, variants or retailer items. Brand, line, variant and claims must each appear in one of the product's own listing titles. Then one transaction with parameterised upserts. It refuses a product that moves concept, a listing that belongs to another product, a name or variant held by another product, an unknown concept, or bad vectors. When it refuses, nothing is written. |
| Search | `retrieval_au.search_au`, `... retrieval search "Q" --scope au` | `--mode keyword|semantic|hybrid`, `--top-n` 1 to 10 (default 6), `--debug`. Details below. |
| Benchmark | `data/au-benchmark.toml`, `python -m shopping_assistant.retrieval_au_bench` | 34 answerable cases, 10 held-out paraphrases and 12 absent or conflicting requests, all written before any tuning. |
=======
| Starter batch | `.starfish-local/inputs/au-listings.toml` | 11 products with 12 listings. Original and Double Coat are separate products. The 575 g and 1.2 kg Weet-Bix are one product with two listings, and each keeps Coles' own title. |
| Import | `retrieval_au.import_batch`, `... retrieval import-au --file` | Checks the whole batch before writing. Item IDs must be digits and must match the end of the Coles URL. Packs must be whole amounts. Every listing needs an evidence date that is not in the future (one day of slack, so a date written in Sydney still passes on a UTC CI runner). No duplicate IDs, names, variants or retailer items. Brand, line, variant and claims must each appear in one of the product's own listing titles. Then one transaction with parameterised upserts. It refuses a product that moves concept, a listing that belongs to another product, a name or variant held by another product, an unknown concept, or bad vectors. When it refuses, nothing is written. |
| Search | `retrieval_au.search_au`, `... retrieval search "Q" --scope au` | `--mode keyword|semantic|hybrid`, `--top-n` 1 to 10 (default 6), `--debug`. Details below. |
| Benchmark | `.starfish-local/inputs/au-benchmark.toml`, `python -m shopping_assistant.retrieval_au_bench` | 34 answerable cases, 10 held-out paraphrases and 12 absent or conflicting requests, all written before any tuning. |
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
| Tests | `tests/test_retrieval_au.py` (offline, 33), `tests/test_retrieval_au_db.py` (opt-in, 23) | See "Tests". |

## Step 3.1: what was kept and what changed

<<<<<<< HEAD
Kept: the 150 concept IDs and `data/catalogue.toml`, concept search (still the default `--scope concepts`) and
=======
Kept: the 150 concept IDs and `.starfish-local/inputs/catalogue.toml`, concept search (still the default `--scope concepts`) and
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
its benchmark. A rerun on the upgraded database reproduced the saved Step 3.1 report exactly: the top six of
all 40 cases and every out-of-catalogue result matched in every mode. Concept-scope "Vegemite" still returns
rice vermicelli first. The quality numbers are identical; only the latencies differ from run to run.

Changed, and why:

- **`seed()` now protects branded data.** It locks the branded tables in the same order as `import-au`, so
  the two wait for each other instead of deadlocking. It refuses to remove a concept that a branded product
  links to, raising a `ValueError` and rolling back, instead of hitting a foreign-key error. After it updates
  concepts, it rebuilds branded keyword text and re-embeds only the branded vectors whose inherited concept text
  changed. Its result gains `branded_embedded`. An unchanged reseed leaves branded rows, listings and vectors
  byte-for-byte identical (tested).
- **`rrf()` also accepts `{id: rank}`**, so tied items can share a rank. Plain lists behave exactly as before.
- **`check_search_args()`** was extracted so both scopes validate input the same way.
- **CLI:** the `import-au` and `search --scope au` commands were added. Existing commands are unchanged.
- **`tests/test_retrieval_db.py`** now expects migrations `001` then `002`, then a no-op second run, and seed
  results that include `branded_embedded`.

## How the search works

1. **Direct lookup.** The query is folded: case, curly and straight apostrophes, spaces, hyphens and a final
   plural "s" are normalised, so "Weetbix", "Weet-Bix" and "weet bix" are the same, as are "Arnotts" and
   "Arnott's", and "Tim Tams" and "Tim Tam". If any run of up to 8 query words matches a product's line, its
   brand (only when it has no line), its display name, an alias or a listing title, the product is named.
   A term that is also a concept's name or alias, such as "barista oat milk", is generic and names no product.
   A name or alias shared by several concepts, such as "berries", names none of them.
   An own brand like Coles therefore needs its line: "Coles full cream milk" names nothing. Named products are
   always shown first and nothing else is added. A query that names a product or exactly matches a concept skips
   query encoding.
2. **Description lookup**, only when nothing is named. The top **3** concepts by keyword and/or meaning are
   expanded to their branded products. All variants of a concept share that concept's rank, so extra sizes or
   variants cannot boost it. Branded keyword and vector search (top 20 each) cover clues the concept lacks, such
   as "less salt". They **reorder** the expanded products but never add one on their own. The query is
   encoded once and used for both vector searches. Fusion is RRF with k = 60, and equal scores share a rank.
3. **Structured checks.** A stated brand, a variant word that a product in the pool actually has, a label claim
   (`gluten free`, `dairy free`, `lactose free`, also read from "without dairy" or "non-dairy"), and a pack size
   (g, kg, ml, L, pack; 1.2 kg = 1,200 g = 1200 g) must all hold. With a size, only the matching packs are shown. Lactose
   free never satisfies dairy free.
4. **Status.** `exact` means a named product is the only one left and no other query word names something else
   (as "chocolate" does in "Oatly chocolate milk": a word in some concept's name that is not the product's,
   its listings', its concept's or a stated claim's). `candidates` means plausible alternatives,
   none claimed as certain. An empty list always comes with a reason: `no_matching_listing` (named, but the
   stated pack, variant or claim is not stocked), `concept_only` (the query is a concept's exact name and no
   branded product links to it), `no_confirmed_match` (candidates existed but failed a check) or `no_match`.
   An empty list means the catalogue has no match, not that the item is out of stock.

**Changes from the starting point, with reasons.** Concept expansion uses the top 3 concepts per method, not 20.
Each concept expands to several products, and a 20-concept list is 13% of the catalogue. Branded lists cannot
introduce a product because, on 11 products, the vector top 20 is everything: "printer paper" would otherwise
return all 11. Equal scores share a rank because the first "Vegemite" run put the 40% Salt Reduced first only
because its ID sorts first.

**Index maintenance.** The vector input is the product's own words plus its concept's name, description and
uses, hashed with sha256. `version` is model@revision/`branded-text-v1`. Search reads only vectors of the
current version, and any seed or import re-embeds products whose hash or version differs. Packs and listing
titles are not embedded, so a pack correction re-embeds nothing. Reimporting unchanged data writes 0 rows and
embeds 0. Editing one alias re-embeds 1 product. Editing a concept's description re-embeds that concept and its
3 variants (all tested).

## Results

Same laptop as Step 3.1: Intel i5-9300H (4 cores, 8 threads), Windows 11 10.0.26200, CPU only, background load
not controlled. PostgreSQL 18.4 and pgvector 0.8.2 run in Docker Desktop (WSL 2). Python 3.12.12, torch 2.15.0
(4 threads), sentence-transformers 6.3.0, psycopg 3.3.10, MiniLM at the pinned revision. For each mode there was
one untimed warm-up pass, then 5 timed passes over all 56 queries (280 samples per mode). The fast path was
**off** for this comparison, so every mode computed all of its lists. No result cache. Rankings were identical
in every pass. These are the 14 December numbers, from the fixed code.

| Mode | Dev: exact-variant Top-1 | Dev: Hit@6 | Dev: MRR@6 | Held-out: Top-1 | Held-out: Hit@6 | Held-out: MRR@6 | Pack checks | Wrong matches, absent (claimed `exact`) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Keyword | 23/23 | 34/34 | 0.978 | 7/8 | 10/10 | 0.950 | 9/9 | 2/12 (0) |
| Semantic | 23/23 | 33/34 | 0.971 | 8/8 | 10/10 | 1.000 | 9/9 | 2/12 (0) |
| Hybrid | 23/23 | 34/34 | 1.000 | 8/8 | 10/10 | 1.000 | 9/9 | 2/12 (0) |

**Read these numbers narrowly.** Direct lookup settles 29 of the 44 answerable queries and an exact concept
name settles 3 more. Those 32 come out the same in every mode. The modes differ only on the 12 descriptive
queries. I wrote both the catalogue rows and every query, including the held-out ones, and there are only
11 products to choose from.

| Mode | Warm median ms | Warm p95 ms | Index load | Keyword DB | Encode | Vector DB | Decide |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Keyword | 25.0 | 50.4 | 7.7 | 6.4 | none | none | 4.0 |
| Semantic | 64.7 | 152.1 | 7.5 | none | 36.3 | 7.1 | 4.3 |
| Hybrid | 64.8 | 214.4 | 6.8 | 5.4 | 33.0 | 6.9 | 4.6 |

All figures are medians in ms except the p95 column.

- Default search (hybrid, fast path on): queries that name a product or concept took a median of 20.2 ms (p95
  35.6, 190 samples) with no encoding. Descriptive queries took a median of 50.8 ms (p95 108.2, 90 samples).
- Cold startup, measured separately: importing torch and sentence-transformers and loading the cached weights
  took 62.3 s in this benchmark (25.8 s in the first run on 13 December, 33.8 s in one CLI call). The CLI skips
  it entirely for named queries.
- The first run on 13 December had warm medians of 13.3 ms (keyword), 36.2 ms (semantic) and 42.4 ms (hybrid).
  Model loading and encoding, which no fix touched, were about twice as slow this time, so most of the gap is
  machine load (Docker Desktop had just restarted). Decide grew from about 3 ms to about 4.5 ms; part of that
  may be the new checks, which build the concept word list on each search.
- Laptop timings swing a lot from run to run (see Step 3.1). Treat them as rough, and do not read them as a
  speed-up for the live app.

### The required checks (end-to-end, hybrid, default fast path)

| Shopper's words | Result |
| --- | --- |
| Vegemite | `candidates`: Vegemite Spread, 40% Salt Reduced, Gluten Free. No filler; no encoding. |
| that black spread for toast with less salt | 40% Salt Reduced 1st. Rank 1 in branded keyword, branded vector and concept vector search. |
| gluten free Vegemite 235g | `exact`: Gluten Free, listing 3447643 only. The other 235 g jar is rejected as another variant. |
| Arnotts Tim Tam double coat | `exact`: Double Coat. Original is rejected as `variant`. |
| Tim Tam | `candidates`: all three variants, none claimed as certain. |
| weetbix 1200 g | `exact`: Weet-Bix, listing 9393015 only. "weetbix" alone gives the standard variant with both packs, 2001784 and 9393015. |
| something oat based that froths for a flat white | Three barista oat milks, no brand needed. |
| Vegemite 40% Salt Reduced 999 g | `[]`, `no_matching_listing`. The 235 g jar is rejected for its size and is not substituted. |
| baking paper | `[]`, `concept_only`, with concept `baking-paper`. |
| milk for coffee without dairy | `[]`, `no_match`. No product has dairy-free label evidence. The separate fixture test shows full-cream and lactose-free milk rejected while a dairy-free oat milk is kept. |
| printer paper | `[]`, `no_match`. |

### Failures and where each method loses

- **Absent, every mode: "Oatly chocolate milk" returns Oatly Barista Edition and "Tim Tam Dark Mint" returns
  the three stocked Tim Tams**, both as `candidates`. A named line with an unstocked variant is the main gap.
  Before the audit fix, "Oatly chocolate milk" came back as `exact`. Now a word that names another concept
  ("chocolate") blocks `exact`. A rule that blocked every unexplained word would also block answerable queries
  such as "Tim Tams with caramel filling" and "multigrain weetbix for brekkie", so only concept words count.
  "Tim Tam Dark Mint" names a line with three stocked variants, so it was never `exact`.
- Semantic misses "bikkies to dunk in a cuppa" entirely: MiniLM does not know "bikkies", and the biscuit
  concept is not in its top 3.
- Keyword ranks Weet-Bix 4th for "brekkie biscuits made of wheat", behind the Tim Tams, because "biscuits"
  matches both concepts. Keyword puts Caramel first for "Timtams with two layers of chocolate". Semantic and
  hybrid rank Double Coat first.
- Hybrid never ranked an acceptable product below the better single method on this set. Unlike Step 3.1,
  hybrid beats keyword here, but on 12 descriptive queries that is a weak signal.

## Actual outputs of the two opening queries

`search "Vegemite" --scope au --debug`: all three Vegemites are named (`exact_matches`), tie on branded keyword
(score 0.8275, shared rank 1) and are ordered standard variant first. `fast_path: true`, no encoding,
`timings_ms` `{index 17.6, keyword_db 9.2, fusion 1.0, total 29.9}` (first query in a new process).

```json
{"query": "Vegemite", "scope": "au", "mode": "hybrid", "top_n": 6, "status": "candidates", "concept": null, "results": [
 {"rank": 1, "product_id": "vegemite-spread", "concept_id": "yeast-extract-spread", "name": "Vegemite Spread", "brand": "Vegemite", "variant": null,
  "listings": [{"retailer": "coles", "retailer_item_id": "5998852", "title": "Vegemite Spread", "pack": {"quantity": 380, "unit": "g"}}]},
 {"rank": 2, "product_id": "vegemite-40-salt-reduced", "concept_id": "yeast-extract-spread", "name": "Vegemite 40% Salt Reduced", "brand": "Vegemite", "variant": "40% Salt Reduced",
  "listings": [{"retailer": "coles", "retailer_item_id": "3741980", "title": "Vegemite 40% Salt Reduced", "pack": {"quantity": 235, "unit": "g"}}]},
 {"rank": 3, "product_id": "vegemite-gluten-free", "concept_id": "yeast-extract-spread", "name": "Vegemite Gluten Free Spread", "brand": "Vegemite", "variant": "Gluten Free",
  "listings": [{"retailer": "coles", "retailer_item_id": "3447643", "title": "Vegemite Gluten Free Spread", "pack": {"quantity": 235, "unit": "g"}}]}]}
```

`search "that black spread for toast with less salt" --scope au --mode hybrid`:

```json
{"query": "that black spread for toast with less salt", "scope": "au", "mode": "hybrid", "top_n": 6, "status": "candidates", "concept": null, "results": [
 {"rank": 1, "product_id": "vegemite-40-salt-reduced", "concept_id": "yeast-extract-spread", "name": "Vegemite 40% Salt Reduced", "brand": "Vegemite", "variant": "40% Salt Reduced",
  "listings": [{"retailer": "coles", "retailer_item_id": "3741980", "title": "Vegemite 40% Salt Reduced", "pack": {"quantity": 235, "unit": "g"}}]},
 {"rank": 2, "product_id": "vegemite-spread", "concept_id": "yeast-extract-spread", "name": "Vegemite Spread", "brand": "Vegemite", "variant": null,
  "listings": [{"retailer": "coles", "retailer_item_id": "5998852", "title": "Vegemite Spread", "pack": {"quantity": 380, "unit": "g"}}]},
 {"rank": 3, "product_id": "vegemite-gluten-free", "concept_id": "yeast-extract-spread", "name": "Vegemite Gluten Free Spread", "brand": "Vegemite", "variant": "Gluten Free",
  "listings": [{"retailer": "coles", "retailer_item_id": "3447643", "title": "Vegemite Gluten Free Spread", "pack": {"quantity": 235, "unit": "g"}}]}]}
```

With `--debug`, the top concepts were ground black pepper, yeast extract spread and salted butter by keyword,
and yeast extract spread, salted butter and raisin toast by meaning. Only yeast extract spread has branded
products.

## Tests

- Offline (`tests/test_retrieval_au.py`, 33): the starter batch is 12 listings, 11 variants and 4 concepts; 20
  malformed-batch cases; dates one day ahead accepted, two days rejected; folding, sizes (including "1,200g") and
  claims; a word naming something else stopping an exact match; a name shared by two concepts naming neither; the required direct lookups with no database or model;
  generic words and own brands; a separate dairy fixture with conflicting dairy candidates (kept: dairy-free
  oat milk only; with no dairy-free claim, `no_confirmed_match` and all three rejected); tied concept ranks and
  branded lists that only reorder; deterministic order; branded text inheriting its concept and leaving packs
  out; benchmark hygiene (sizes, no long query inside product text, the Step 3.1 "Vegemite" case untouched).
  The network block in `conftest.py` is unchanged.
- Database (`tests/test_retrieval_au_db.py`, 23; `STARFISH_DB_TESTS=1`; uses the separate databases
  `starfish_test_au` and `starfish_test_upgrade`): upgrade of a 001-only database with data; migration order and
  a no-op rerun; import, then an unchanged reimport with 0 writes and 0 embeddings; an unchanged concept reseed
  after an import with branded data identical; a partial pack correction (1 listing written, 0 embeddings,
  nothing deleted); a recheck kept; alias and concept edits re-embedding only the affected products; four
  conflicts, bad vectors and a refused concept removal that leave everything unchanged; vectors of another
  version never searched and then replaced; the 11 required searches end-to-end; direct lookup with encoding
  disabled; deterministic results without duplicates in all modes. Search runs under the socket block, so a
  page fetch or a Claude call would fail the run.
- Final run, 14 December: 164 offline passed (32 opt-in skipped); 32 database passed (9 Step 3.1 + 23 Step 3.2),
  both against the development server and against a fresh container set up like the new CI job (no password).

## Gaps and risks

- **Coverage:** 4 of 150 concepts. The other 146 concepts return `concept_only` or `no_match` until batches
  are added. Loose produce can stay concept-only.
- **Unstocked variants of a named line** are shown as the stocked variants (as `candidates`, never `exact`
  in this benchmark). This is the first thing a future Claude reranker should check: words a product cannot
  explain, such as "dark mint".
- **Claims come only from listing titles.** No starter product carries `dairy free`, so "without dairy" can
  never confirm a match until label evidence is imported.
- One pack size per query; multipacks such as "2 x 1L" are not parsed. Product and concept names are read
  from the database on every query: about 7 ms in the latest run, and this grows with the catalogue.
- The benchmark is small and author-written; the held-out set was written by the same person.

Stopped at Step 3.2: nothing is wired into live search.
