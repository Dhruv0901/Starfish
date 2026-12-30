# Step 3.2.1 · Australian product retrieval

**17 December 2026 · Recommend merging the local retrieval changes. Keep live integration on hold.** All mandatory checks passed. The new search makes fewer confident mistakes, but still struggles with indirect descriptions. Only 52 variants across 28 concepts have a retailer link. Neither the API, mobile app, model prompt nor deployment changed.

[Reproduction guide](au-snapshots.md) · [Paired measurements](au-321-results.json) · [Coverage and scaling](au-321-coverage.json)

## What changed

The original default search stripped negation, relied on vocabulary from a small catalogue and could treat a single remaining pack as a confirmed identity. A direct hit could also skip the evidence that distinguished two flavours. The previous benchmark scored forced hybrid while timing the default separately.

The new path separates positive terms, exclusions, claims, sizes and uses before retrieval. A named family narrows the pool. Specific supported names can bypass encoding. Descriptions can still use both SQL rankings and pinned MiniLM. The same filters protect direct hits, concept expansion and independent brand results. The ranker retains reciprocal rank fusion with `k=60` and shared input ranks. It ranks a product once, then emits only compatible packs. An unresolved request can return an empty list. An empty list makes no statement about store availability.

The staged importer checks each pack's title and label evidence, normalised identities and existing owners. Migration 003 archives replaced observations and provides transactional index invalidation. A warm reader checks one version number per query. Transactions bypass the cache. Only the index is cached. A pack correction needs no new embedding. Earlier migrations, the original benchmark files, 150 concepts, 11 starter variants and 12 packs are unchanged.

## Default search results

Compared the reviewed source `cce6f65` with `269116b` on separate local databases. Each pair had identical catalogue and label hashes. Counts below show original → revised. A pass checks status, any required first result, accepted items, pack grouping and forbidden results at any rank. Top-1 uses only cases with a single unambiguous identity. Hit@6 and MRR@6 use every answerable request and count an empty response as a miss.

| Measure | Starter S0 | Expanded S1 | Fresh synthetic S1 |
| --- | ---: | ---: | ---: |
| Full passes | 52 → 72 / 72 | 52 → 81 / 81 | 49 → 83 / 96 |
| Paired gains / losses | 20 / 0 | 29 / 0 | 38 / 4 |
| Exact-variant Top-1 | 34 → 35 / 35 | 39 → 40 / 40 | 42 → 50 / 51 |
| Hit@6 | 49 → 53 / 53 | 57 → 62 / 62 | 63 → 60 / 73 |
| MRR@6 | .9151 → 1 | .9113 → 1 | .8333 → .8219 |
| Incorrect extra products | 22 → 0 | 33 → 0 | 45 → 0 |
| False exact / all exact claims | 9/32 → 0/21 | 12/40 → 0/26 | 1/13 → 0/13 |
| Absent requests with products | 8 → 0 / 19 | 10 → 0 / 18 | 19 → 0 / 23 |
| False exact on absent requests | 5 → 0 | 6 → 0 | 1 → 0 |
| Exclusion violations | 5 → 0 / 5 | 6 → 0 / 6 | 17 → 0 / 31 |
| Required pack correct | 12 → 12 / 12 | 16 → 16 / 16 | 26 → 28 / 29 |

No duplicate products or packs appeared. S0 uses the original 34 development cases, 10 reviewed paraphrases, 12 absent cases and 16 new cases. S1 adds ten labels including a replacement for an absence that now has support, lactose-free milk for coffee. S2 is an independent database build of the same retailer evidence, with 81/81 passes and 40/40 Top-1. Its matching catalogue hash confirms that manufacturer-only records did not enter search. S2 adds no independent relevance sample.

**Reproduced failures.** The old default selected Caramel first for “Timtams with two layers of chocolate”. It scored 7/8 for specific variants on the original paraphrases while forced hybrid scored 8/8. Both now score 8/8. The default used hybrid for this description and returned only Double Coat. “Tim Tams without caramel” went from an exact Caramel match to Original and Double Coat only. The old engine also called Caramel an exact raspberry match by pack size and returned two paper towels for printer paper on S1. Both requests now return no branded product. Positive controls retained the requested caramel and white paper towel packs.

### Where the final version still misses

An independent author saw only the catalogue and evidence. Four overlapping queries were removed before scoring, leaving 96 new synthetic requests spanning all 52 products. There were no genuine shopper logs. The full passes rose from 49/96 (51.0%) to 83/96 (86.5%). **All 13 remaining errors were empty answers.** One was an unambiguous 200 g biscuit request with “packet of” and the brand and variant in an unusual order. The other 12 were indirect descriptions. The engine passed 10/22 indirect descriptions, 27/33 Australian expressions, 37/38 size requests and 30/31 exclusions. The unsuccessful exclusion returned nothing. Categories overlap.

Four previously correct answers were lost, covering the biscuit pack, a salty toast spread, peas for a pie and chickpea dip. Other misses covered a sandwich biscuit, pressed wheat cereal, milk with lactose broken down, two cheese uses, crumbed fish strips, frozen mango, hand dishwashing and rice for biryani. The private `remaining-errors.json` records all 13 labels, actual results and reasons. Prioritise distinguishing packaging and preparation language from hard modifiers. Preserve the strict filters on flavours, claims and product type.

Three earlier independent sets became development data after inspection. Their initial scores were 75/100, 78/100 and 86/100. They exposed overly strict wording and list negation. All three passed on the subsequent development rerun. They are excluded from the final independent score. The separate concept benchmark retained all 40 rankings and eight out-of-catalogue probes, including 38/40 hybrid hits and MRR@6 of .871.

## Speed and method comparisons

The scorer first ran every query without debug as a warm-up, then verified public status, concept, IDs, rank and pack membership against five timed debug passes in one process per engine and snapshot. Changing the route during timing fails the run. Repeated samples count only for latency. These are local CPU measurements with no result cache or live calls.

| Default group | Timed calls | Median ms, old → new | p95 ms, old → new | Median index ms, old → new |
| --- | ---: | ---: | ---: | ---: |
| S0 | 360 | 2.954 → .615 | 8.967 → 8.900 | .526 → .084 |
| S1 | 405 | 4.201 → .669 | 10.513 → 10.020 | 1.092 → .085 |
| Fresh synthetic | 480 | 9.918 → 7.636 | 12.713 → 12.127 | 1.022 → .096 |
| S2 repeat | 405 | .551 | 8.028 | .078 |

On fresh queries, 30/96 used the direct route, with a warm median/p95 of .768/1.295 ms (150 calls). The other 66 used hybrid at 8.306/13.821 ms (330 calls). Median hybrid times included .098 ms for index access, .529 ms keyword SQL, 6.341 ms encoding, .725 ms semantic SQL, .020 ms filtering and .050 ms fusion. Timers exclude debug serialisation. S1 model startup was 4.782 → 4.718 s, with first request after load 25.89 → 33.21 ms. The first request pays for building the index.

Overall p95 fell slightly. The 18 S0 queries using hybrid on both engines had a higher p95 of 9.432 → 11.691 ms. Encoder p95 rose from 6.062 to 8.804 ms on the same 90 samples. S1 showed similar encoder variability. The full hybrid comparison on every S0 query decreased from 13.748 to 10.743 ms at p95. Sampling variation and route composition preclude a general speed guarantee.

| Fresh method | Passes before → after | Revised median / p95 ms |
| --- | ---: | ---: |
| Default | 49 → 83 / 96 | 7.636 / 12.127 |
| Keyword only | 54 → 83 / 96 | .700 / 1.241 |
| Semantic only | 49 → 83 / 96 | 8.377 / 12.856 |
| Full hybrid | 49 → 83 / 96 | 8.354 / 12.918 |

The three comparison modes force `fast=False`. Their final pass counts tie on this small collection. The evidence supports the shared constraints and leaves the value of embeddings at larger scale open. The JSON includes complete per-mode, per-route and per-stage results. Linux, Python 3.12.16, two Torch CPU threads, pinned all-MiniLM-L6-v2, PostgreSQL 16.2 and pgvector 0.6.2 were used. CI's PostgreSQL 18 and pgvector 0.8.2 combination remains unverified here.

A separate synthetic index test used temporary tables with 100, 500 and 750 variants. Full-load medians were 1.461, 4.653 and 6.378 ms versus .045, .044 and .045 ms for the warm generation check (30 samples each). Initial builds cost 16.275, 46.973 and 69.069 ms. These figures measure index work only. Run `python Scripts/au_index_scale.py` on the local development instance to repeat it.

## Catalogue coverage and review

The pilot added all 41 supplied observations dated 14 December. Six unconfirmed leads were held. S0 has 11 variants, 12 listings and 4 covered concepts. S1 and S2 have 52 Coles-linked variants, 53 listings and 28 covered concepts, including nine own-brand variants. Four starter listings retain a historical recheck and 49 listings are supplied-only. No new retailer pages were collected. These observations do not establish inventory, current availability or redistribution rights.

The separate Australian research catalogue contains **528 distinct variants in 145 of 150 concepts**, including the 52 above and 476 manufacturer-only identities. Of those 476, 34 have no confirmed pack. Across both sources 494 variants have known pack data. The identity total exceeds the 500 goal by 28 and falls 222 short of the stretch goal. There is a gap of 448 if the goal is 500 Coles-linked variants. Coriander, fresh ginger, pork loin chops, red capsicum and zucchini remain generic. The next retailer expansion needs an authorised feed with IDs, titles, pack evidence and observation dates.

| Wave | Submitted rows | Candidate identities | New variants | New concepts | Held / rejected rows | Elapsed seconds | New per hour | New per row |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 116 | 60 | 59 | 59 | 2 / 0 | 479.3 | 443.2 | 50.9% |
| 2 | 120 | 120 | 118 | 44 | 2 / 0 | 841.3 | 504.9 | 98.3% |
| 3 | 120 | 120 | 120 | 2 | 0 / 0 | 388.7 | 1,111.4 | 100% |
| 4 | 120 | 120 | 118 | 12 | 2 / 0 | 38,572.5 | 11.0 | 98.3% |
| 5 | 65 | 65 | 61 | 0 | 0 / 4 | 19,826.4 | 11.1 | 93.8% |

Four parallel assignments and a separate review returned 476 new identities from 541 observations (88.0%). A added 110, B 124, C 121 and D 121. The 531 accepted observations include 55 additional packs. No duplicate identities were promoted. Six records lack sufficient evidence, including an unconfirmed tin format and conflicting pack weights. Four snack kits were rejected as standalone dips. Four alternate source corrections are recorded separately. The private manifest contains full assignments, blocked sources, per-file hashes and decisions. Waves 4 and 5 include usage-limit interruptions. First assignment to final review took 60,132 seconds including pauses (28.5 new variants per wall-clock hour). No comparable sequential control was run.

## Verification

The initial 50 focused regressions produced 34 failures on the reviewed code. The original chocolate oat drink assertion was tightened to require an empty response, and a bare brand now stays uncertain. The final offline run passed 261 tests with 39 opt-in skips. With a disposable database and the pinned model, all 300 passed with no skips or failures. A baseline server trace test intermittently read the file before its second write. Both final runs passed without a server change.

Tests cover fresh setup, upgrades from 001 and 002, repeat migration, reseeds, partial updates, invalid ownership, stale verification, embedding compatibility, failed-vector rollback and index visibility across processes. An unchanged pilot reimport wrote zero products and listings and generated zero vectors. No remote mutation or live Claude request occurred. See the reproduction guide for exact PowerShell commands.
