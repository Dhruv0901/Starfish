# Step 3.1: local hybrid retrieval over a 150-product catalogue

Local retrieval only: PostgreSQL full-text search, pgvector cosine search and Reciprocal Rank Fusion
over an illustrative catalogue. No Claude calls. `POST /recommendations`, the live Claude path, the
mobile app, existing traces and the Render deployment are unchanged. Nothing here measures the live app.

Setup and commands: [setup guide](setup.md), "Local retrieval (Step 3.1)". Raw report for the run below:
[retrieval-benchmark-2026-12-13.json](retrieval-benchmark-2026-12-13.json).

## What was built

| Piece | Where | Notes |
| --- | --- | --- |
<<<<<<< HEAD
| Seed catalogue | `data/catalogue.toml` | 150 products: the 59 mobile demo concepts plus the 91 additions. Labelled illustrative. ID, shelf name, category, subcategory, description, aliases, uses, optional attributes (form, texture, flavour) and a separate `pack_size`. |
=======
| Seed catalogue | `.starfish-local/inputs/catalogue.toml` | 150 products: the 59 mobile demo concepts plus the 91 additions. Labelled illustrative. ID, shelf name, category, subcategory, description, aliases, uses, optional attributes (form, texture, flavour) and a separate `pack_size`. |
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
| Database | `compose.yaml`, `migrations/001_catalogue.sql` | `pgvector/pgvector:0.8.2-pg18` on `127.0.0.1:5433`, volume `starfish-db`. Password from `.env`. |
| Full-text field | `products.search_tsv` + GIN index | `english` config for documents and queries. Weights: A name and aliases, B category and subcategory, C description and attributes, D uses. |
| Embeddings | `product_embeddings`, `embedding_version` | `sentence-transformers/all-MiniLM-L6-v2` at revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, text format `product-text-v1`, one normalised `vector(384)` per product with the sha256 of its input text. The version is stored once, so mixed versions cannot coexist. |
| Seed | `python -m shopping_assistant.retrieval seed` | Applies pending migrations, validates every product and every new vector before writing, then writes in one transaction. Embeds only new or changed text; a model, revision or format change re-embeds everything. |
| Search | `shopping_assistant.retrieval.search` and `... search "QUERY"` | `keyword`, `semantic` (exact cosine, no ANN index) and `hybrid` (top 20 per method, RRF k = 60, ties by ID). `top_n` 1 to 10, default 6. `--debug` adds each method's rank and score, the fused score and stage timings. |
<<<<<<< HEAD
| Benchmark | `data/retrieval-benchmark.toml`, `python -m shopping_assistant.retrieval_bench` | 40 fixed cases written before any tuning, 8 out-of-catalogue searches. |
=======
| Benchmark | `.starfish-local/inputs/retrieval-benchmark.toml`, `python -m shopping_assistant.retrieval_bench` | 40 fixed cases written before any tuning, 8 out-of-catalogue searches. |
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3

### Catalogue decisions

- The demo's 10 categories were re-filed into the 15 ranges of the Step 3.1 brief (for example tofu
  stays in Fresh produce, oats, peanut butter and honey move to Breakfast & spreads, coffee and tea to
  Drinks). All 59 demo names are kept unchanged; none of the 91 additions overlapped them, so there were
  no substitutions. `mobile/src/catalog.ts` is untouched; an offline test checks the 59 names are present.
- Demo tags were not copied. Oat, almond and soy milk are described as plant-based drinks made from
  their source, not "dairy"; lactose-free milk says it is still a dairy milk; tofu's "vegan" tag was
  dropped. "Gluten-free" appears only where the product's own name says it.
- Generic names throughout and no brands, even as aliases (so "Vegemite" is an out-of-catalogue search).
- The seed text deliberately avoids benchmark sentences; an offline test fails if any benchmark query of
  four or more words appears inside a product's text.
- After the first benchmark runs, an audit found six descriptions that named what a product lacks
  ("made without wheat flour", "with no added sugar", "sweetened without sugar", "without added raising
  agents"). Retrieval reads those words as matches, so "bread with wheat" put gluten-free bread first in
  every mode. They now say what the product is (gluten-free bread, gluten-free penne, unsweetened almond
  and soy milk, plain flour, sugar-free cola); the reseed re-embedded exactly those six. Every benchmark
  number for quality came out identical. "bread with wheat" now puts wholemeal bread first in keyword
  and hybrid, but semantic still ranks gluten-free bread first. Shelf names keep their claims, so keyword
  still ranks "Orange juice, no added sugar" first for "something with added sugar".

## Results

Hardware: Intel Core i5-9300H (4 cores, 8 threads, 2.4 GHz), 7.8 GB RAM, Windows 11 (10.0.26200), no
GPU used, background load not controlled. PostgreSQL 18.4 and pgvector 0.8.2 in Docker Desktop 29.7.2 (WSL 2 VM,
4 CPUs, 3.7 GiB), so database times include the host-to-VM hop. Python 3.12.12, torch 2.15.0 (CPU,
4 threads), sentence-transformers 6.3.0, transformers 5.27.1, psycopg 3.3.10.

Method: 40 cases × 3 modes, one untimed warm-up pass, then 5 timed passes (200 samples per mode), model
loaded once and kept, no result or embedding cache (every pass re-encodes the query and re-queries the
database). Rankings were identical in every pass.

| Mode | Hit@6 | MRR@6 | Checks passed | Warm median ms | Warm p95 ms | Encode median ms | Database median ms | Fusion median ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Keyword | 97.5% (39/40) | 0.881 | 9/10 | 3.7 | 7.5 | none | 3.6 | 0.04 |
| Semantic | 92.5% (37/40) | 0.865 | 8/10 | 37.2 | 81.8 | 30.2 | 6.5 | 0.04 |
| Hybrid | 95.0% (38/40) | 0.871 | 8/10 | 47.3 | 99.1 | 35.7 | 4.0 keyword + 6.9 vector | 0.11 |

This is the final run, on the final catalogue, saved in the JSON report. Hybrid database time is shown
as two separate medians, not one total.

- Model startup, separate from the table: 29.3 s to import torch and sentence-transformers and load the
  cached weights (18.1 s and 20.5 s on earlier runs). Loading cached weights alone took about 1 s; the
  import dominates. The first-ever seed took about 2 minutes, including the model download.
- Seed: 150 products and 150 embeddings on the first run; the second run embedded 0 and finished in about
  2 s without loading the model.
- Latency varies a lot run to run on this laptop. Across three runs, warm medians were 2.0 to 3.7 ms
  (keyword), 22.1 to 37.2 ms (semantic) and 23.5 to 47.3 ms (hybrid); p95 ranged 4.3 to 7.5, 34.9 to 85.3
  and 40.1 to 99.1 ms. Quality numbers were identical in every run. Treat the times as rough: keyword
  takes a few milliseconds, and query encoding adds about 20 to 35 ms.

By case type (Hit@6, MRR@6): exact 6/6 everywhere; alias 7/7 everywhere; indirect 12/12 everywhere
with MRR 0.826 keyword, 0.840 semantic, 0.833 hybrid; Australian phrasing 7/8 keyword, 5/8 semantic,
6/8 hybrid; close alternatives 7/7 everywhere, MRR 0.929 keyword and semantic, 0.905 hybrid.

### The required checks

| Shopper's words | Keyword | Semantic | Hybrid |
| --- | --- | --- | --- |
| "the paper I put on a tray so my biscuits don't stick" | baking paper 1st | 1st | 1st (rank 1 in both lists) |
| "garbanzo beans" | chickpeas 1st | 1st | 1st |
| "something oat based that froths for a flat white" | barista oat milk 1st | 1st | 1st |
| "liquid for washing dishes by hand" | dishwashing liquid 1st, tablets not in top 6 | 1st, tablets 3rd | 1st, tablets not in top 6 |
| "milk for coffee without dairy" | **fail**: iced coffee, full cream, lactose-free first; first plant milk 4th | **fail**: lactose-free, full cream first; plant milk 4th | **fail**: iced coffee, lactose-free, full cream first; plant milk 4th |

Dairy milk (full cream and lactose-free) is flagged in the top six in every mode. The words "without
dairy" pull dairy products up: keyword matches the alias "dairy milk", and the embedding of a sentence
mentioning dairy sits close to dairy milks. Retrieval cannot honour an exclusion.

### Most important misses

- "milk for coffee without dairy": above; all three modes put a dairy product first.
- "flour for scones so I don't need baking powder": semantic ranks plain flour above self-raising flour;
  hybrid ranks baking powder 1st, plain flour 2nd, self-raising 3rd. The negation becomes a match.
- "slip slop slap" (the sun-safety slogan): no mode finds sunscreen; keyword returns nothing.
- "chook for a curry": semantic and hybrid miss chicken entirely; keyword finds chicken thighs 3rd only
  through "curries" in its uses. "bickies for morning tea": semantic misses; keyword and hybrid find the
  biscuits 2nd only through "morning tea" in their uses. MiniLM does not know these Australian words.

### Where hybrid loses

- "chook for a curry": keyword 3rd, hybrid out of the top six (semantic candidates crowd it out).
- "red fruity spread for my toast": semantic 3rd, hybrid 4th.
- "flour for scones so I don't need baking powder": keyword and semantic 2nd, hybrid 3rd.

Hybrid never found an item that keyword missed on this set: keyword's only miss ("slip slop slap") is
missed by all three. On these 40 cases hybrid costs about 20 to 45 ms more than keyword for slightly lower
MRR. The set flatters keyword search: the same person wrote the aliases and uses and the queries, and
13 of 40 cases are exact names or listed aliases.

### Out-of-catalogue searches (top 3; keyword ts_rank, semantic cosine similarity)

| Search | Keyword | Semantic | Misleading? |
| --- | --- | --- | --- |
| AA batteries | nothing | garlic 0.16, dog treats 0.13, black tea 0.13 | Yes in semantic and hybrid: unrelated items returned |
| printer paper | paper towels, toilet paper, baking paper | toilet paper 0.49, baking paper 0.48, paper towels 0.45 | Yes: all modes return paper products |
| Vegemite | nothing | rice vermicelli 0.32, muesli bars, salted almonds | Yes, and it misses the yeast extract spread that a shopper might accept |
| gluten-free soy sauce | gluten-free penne, gluten-free bread, soy sauce | soy sauce 0.58, gluten-free penne 0.53 | Yes: soy sauce here is brewed with wheat |
| lactose-free ice cream | lactose-free milk, vanilla ice cream | lactose-free milk 0.58, vanilla ice cream 0.53 | Yes: offers a dairy ice cream |
| fresh dill | fresh ginger, coriander | coriander 0.29, garlic 0.28 | Plausible substitutes, not dill |
| rockmelon | nothing | lemon cordial 0.31, bananas 0.30 | Yes in semantic and hybrid |
| dog lead | dog treats, dry dog food | dog treats 0.28, dry dog food 0.22 | Yes: food for a lead |

A similarity cut-off would not separate these from good answers: "gluten-free soy sauce" and
"lactose-free ice cream" reach 0.58, above baking paper's 0.54 for the headline query. Ranked neighbours
are candidates, not answers.

## Recommendation for the next change

Keep the database and hybrid candidate set, but add a filter step that checks candidates against the
shopper's constraints before anything is shown. Make it the first place Claude reasoning is used, and
run it only on complex searches: queries with an exclusion or negation ("without", "no", "not",
"don't need", "-free"), or where keyword and semantic disagree on the top result. Give it the hybrid
top 20 with their catalogue text, and let it drop or reorder items and say "not stocked". The evidence
is that the most important failures are constraints or absences that ranking cannot express: "without
dairy" fails in all modes, "don't need baking powder" puts baking powder first, and out-of-catalogue
searches return confident-looking neighbours that no threshold can reject. Plain searches (exact names
and aliases: 13/13 at rank 1 in every mode) can stay on the zero-call local path.

The other misses are vocabulary gaps, not constraints: "slip slop slap" fails in every mode, and "chook"
and "bickies" are words MiniLM does not know. Catalogue aliases (for example "chook" on the chicken
products) fix those more cheaply than Claude, but only once real shoppers show which words they use.

Before relying on hybrid over keyword, add 20 or more real shopper phrasings written by someone other
than the catalogue author. On this author-written set, the semantic half added no hits.

## Not covered

- Only one machine (a laptop); no concurrency or cold-database measurements.
- Encoding uses the CPU only. Times include Docker Desktop's VM network hop.
- The live app and `POST /recommendations` were not changed or measured. No speed-up is claimed for them.
