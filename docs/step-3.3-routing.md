# Step 3.3 · Catalogue search in the live API

**22 December 2026 · Keep `STARFISH_RETRIEVAL_MODE=off`.** In the original 512 MB simulation, none of the eight
description searches finished within 500 ms at 0.1 CPU. Verify the target runtime before trying `shadow` or `serve`.

| Question | Status |
| --- | --- |
| What changed in review? | Fallback filtering, pack parsing, atomic loading, build packaging and benchmark checks. |
| Is it deployed? | No deployment or change to Render was made in this review. |
| Are there production results? | None. Claude was a local stand-in throughout, and no paid call was made. |

## Review checks

The rerun used the live HTTP handler over loopback, PostgreSQL 16.2, pgvector 0.6.2, deterministic test vectors
and a scripted provider. Each mode ran one warm-up pass and five timed passes. The scorer checks every response,
including count-based packs. It reports unstable responses and errors separately, groups timings by the actual
source and credits only successful zero-call catalogue responses. Quality counts each distinct prompt once.

| Request set | Unique prompts | Answerable | Correct catalogue answers | Wrong catalogue answers | Calls avoided in five passes |
| --- | ---: | ---: | ---: | ---: | ---: |
| S0 public | 173 | 84 | 50 | 0 | 250 / 865 |
| S1 earlier Step 3.2.1 synthetic labels | 96 | 73 | 4 | 0 | 20 / 480 |

All 270 timed catalogue responses came from direct lookup. There were no errors or changing responses in these
runs. The private S1 labels predate this routing change (SHA-256
`01d609270d9a3642285f8fbcafca8a5575f28316fb2e738529cf82149299475e`). They cover a different mix of requests
from the 64 S1 prompts in the original report. The two coverage figures cannot measure the effect of catalogue
growth. Only four distinct S1 prompts received a local answer. This run tests routing and scoring. It cannot
establish semantic retrieval quality, real Claude accuracy, latency or production savings.

The [public regression tests](../tests/test_step_3_3_review.py) exercise deliberately conflicting model suggestions
separately from those scores. They cover explicit allergy and intolerance wording even during outages, several named
product variants, multipacks, exclusions, and mixed answers that need reranking. Filtering uses text clues and a
limited vocabulary. It cannot certify dietary suitability or infer ingredients that a suggestion omits.

The [database tests](../tests/test_routing_db.py) include a second read-only connection during a forced late
failure. It sees the previous snapshot during the write and after rollback. Repeating an identical load leaves
the index generation unchanged. The loader checks the complete S0 or S1 fingerprint before migration, even
on a dry run against an empty database. S2 is for explicitly supplied additional evidence.

## What changed

- The live server can search the Australian catalogue before calling Claude. It answers from the catalogue only when the
  stored listings account for the whole request. Otherwise it makes exactly one Claude call, as today.
- `off` is the default and loads no search code. `shadow` still sends every request to Claude and records what the
  catalogue would have done. `serve` uses the catalogue answer. Any other value stops the server with `CONFIG_ERROR`.
- Catalogue answers use response version 1.1 with `product_source: "catalogue"`
  ([schema](../schemas/catalogue-response.schema.json), [example](../examples/catalogue-response.json)). Claude answers
  keep version 1.0 unchanged.
- In `serve` only, Claude's suggestions are also checked against the request: a product the shopper excluded, or another
  variant offered in place of the one named, is removed. Dietary requests get a "check the label" note.
- A search may use at most 500 ms, two at a time, over read-only connections. When it is late, busy or broken, the request
  goes to Claude.
- Traces record the mode, the source, a fixed reason and the timings. They never hold what was typed.
- `Scripts/load_catalogue.py` loads the catalogue as a separate step. The server never migrates, loads or downloads.
- One older fault is fixed: on Windows, simultaneous requests could lose trace lines (about 4 in 1,000).

| Request | Answered by | Why |
| --- | --- | --- |
| Tim Tam Double Coat 200g | Catalogue, one product | Names one stored variant and its pack |
| Tim Tams without caramel | Catalogue, Original and Double Coat | The line is named and the excluded flavour is a known sibling |
| Weet-Bix 1.2 kg | Catalogue, the 1.2 kg pack only | One variant, one matching pack |
| Vegemite | Claude | A brand alone does not pick a product |
| Tim Tam Raspberry 175g | Claude | Raspberry is not in the catalogue; a same-size pack is no substitute |
| Tim Tam Double Coat for vegans | Claude | The listing does not support the claim |
| Timtams with two layers of chocolate | Claude | Double Coat is found, but a description is not proof |
| Something easy to pack for a vegetarian picnic | Claude | Open-ended |

## Original benchmark at `5020c5e` (21 December)

These historical measurements used the pinned model and the original scorer. That scorer checked only the first
response for each prompt and skipped count-based packs. Use the review checks above for the revised behaviour.

Measured over real HTTP with a local stand-in for Claude that answers at once. "Before" is `off`, which makes the same one
call per request as the previous release (checked on commit `09dc50c`).

| Measure | S0 before | S0 `serve` | S1 before | S1 `serve` |
| --- | ---: | ---: | ---: | ---: |
| Unique requests (each timed 5 times) | 173 | 173 | 64 | 64 |
| Claude calls | 865 of 865 | 620 of 865 | 320 of 320 | 215 of 320 |
| Calls avoided | 0 | 245 (28%) | 0 | 105 (33%) |
| Right catalogue answers / all catalogue answers | – | 49 / 49 | – | 21 / 21 |
| Wrong answers to requests the catalogue cannot meet | – | 0 / 89 | – | 0 / 40 |
| Answerable requests served from the catalogue | – | 49 / 84 | – | 21 / 24 |
| Searches that failed over to Claude | – | 0 / 865 | – | 1 / 320 |
| Response time, median / p95 ms | 4.3 / 5.5 | 14.7 / 39.9 | 4.8 / 6.2 | 17.5 / 47.4 |

S0 is the public starter batch. S1 adds the private pilot. `shadow` made one call for every request (865 of 865 and 320 of
320) and would have served the same 49 and 21 requests; those are estimates, not savings. No request changed its number of
calls between passes. Requests that never reach a search (wrong tester code, rate limit, malformed input) are tested
separately and are not counted here.

**These shares describe the test sets, not shoppers.** Many of the requests were written to be answerable, and others to be
traps. Real coverage is unknown until `shadow` runs. With 70 right answers and no wrong ones, the true error rate could
still be as high as about 4% (95% upper bound, treating the requests as independent).

### Labels and scoring

<<<<<<< HEAD
- The 101 requests in `data/routing-cases.jsonl` and 64 private S1 requests were written and frozen, with their file
=======
- The 101 requests in `.starfish-local/inputs/routing-cases.jsonl` and 64 private S1 requests were written and frozen, with their file
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
  hashes, before the routing code existed. **The same author, Claude, wrote the labels and the code**, so they are not
  independent. S0 also uses the 72 existing Step 3.2 requests. The earlier S1 labels were recovered after this run.
- **The scoring script was corrected once after a run.** The first S0 run scored 48 of 49. It marked "Sanitarium Weet-Bix
  575g" wrong because the older label lists products but no packs, and the script then expected the 1.2 kg pack as well.
  The answer, both 575 g packs, was right. The script now expects the pack written in the request. No label or routing
  code changed, and the full S0 run was repeated.
- 78 further trick requests, tried once without frozen labels, gave no wrong catalogue answer. They are not in the table.

### What it misses

A miss costs one Claude call. The original score did not evaluate the quality of those model suggestions.

- From the new S0 set, 5 of 31 answerable requests went to Claude: "a packet of Tim Tam Original please", "Tim Tam dubble
  coat", "Vegimite Spread 380g", "Tim Tams no caramel 200g" and "What Tim Tam flavours are there".
- The older S0 requests are harder: 23 of 53 answerable ones were served. Many are descriptions, bare brands or uses, which
  the rule sends to Claude on purpose.
- From S1, 3 of 24 went to Claude: one incompletely named product and two phrasings for lactose-free milk.
- One S1 search in 320 stalled and used the full 500 ms before going to Claude.

### Response time

Extra time against `off` for the same request. The sampling unit is the unique request, with 95% bootstrap intervals.

| Route | S0 extra ms | S1 extra ms |
| --- | ---: | ---: |
| `serve`, answered by the catalogue | 6.5 [6.2, 6.7], n=49 | 9.1 [8.4, 9.6], n=21 |
| `serve`, answered by Claude | 27.2 [26.7, 27.7], n=124 | 31.4 [29.7, 32.2], n=43 |
| `shadow`, catalogue would answer | 8.1 [7.9, 8.2], n=49 | 10.7 [9.8, 11.2], n=21 |
| `shadow`, catalogue would not | 26.0 [25.2, 26.5], n=124 | 30.2 [25.9, 31.8], n=43 |

The stand-in takes no time, so a catalogue answer looks slower here than "Claude". A real Claude call takes far longer than
these differences; that saving has not been measured. Search time alone, in `serve`:

| Search, median / p95 ms | S0 | S1 |
| --- | ---: | ---: |
| Direct lookup, by name | 7.3 / 9.9 (n=465) | 9.7 / 13.5 (n=175) |
| Description search, with the language model | 26.6 / 36.9 (n=400) | 31.2 / 43.6 (n=144) |

Claude time was under one clock step for every route and says nothing about paid calls. `server_total_ms` moves in steps of
about 16 ms on Windows, so response times above are measured by the client.

With 8 clients sending only catalogue requests at once, S0 answered 196 of 196 locally at 41.5 / 48.6 ms. S1 answered 78 of
84 at 50.2 / 104.5 ms and passed 6 to Claude because both search slots were busy. At 1, 2 and 4 clients nothing was
passed on.

## Memory and start-up: why the free plan is too small

Measured in a Linux container with fixed memory and CPU limits and no swap, built by `Scripts/render_build_retrieval.sh`,
with the S0 database in a separate container. This imitates a plan's limits. It is not a measurement of Render.

| Memory and CPU | Mode | Server answers after | Catalogue ready after | Peak memory | Lookup by name, median | Description searches finished |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 512 MB, 0.1 CPU (free plan) | `off` | 21 s | – | 82 MB | – | – |
| 512 MB, 0.1 CPU (free plan) | `serve` | 21 s | 173 s | 427 MB, at the limit | 3 ms | **0 of 8** |
| 512 MB, 0.5 CPU (US$7 plan) | `serve` | 4 s | 26 s | 433 MB, at the limit | 3 ms | **0 of 8** |
| 768 MB, 1 CPU (not sold) | `serve` | 2 s | 15 s | 549 MB | 3 ms | 8 of 8, 16 ms |
| 2 GB, 1 CPU (US$25 plan) | `serve` | 2 s | 11 s | 546 MB | 3 ms | 8 of 8, 16 ms |
| 512 MB, 0.1 CPU, trial without the model | `serve` | 46 s | 51 s | **94 MB** | 3 ms | does not apply |
| 512 MB, 0.5 CPU, trial without the model | `serve` | 7 s | 12 s | **94 MB** | 3 ms | does not apply |

Each row is one run, so treat the start-up times as rough.

- At 512 MB nothing crashed and names still worked. But the model's files no longer fit in memory, so Linux kept reading
  them back from disk. Across four runs at 0.1 to 2 CPUs, none of 32 description searches finished in time, and some
  found the search slots still busy. Each still made its one Claude call.
- **The gap is between 512 MB and 768 MB.** Render [sells](https://render.com/pricing) no size between 512 MB and 2 GB. The
  smallest that fits is 1 CPU with 2 GB, US$25 a month when read on 21 December 2026. The US$7 plan also has 512 MB, so it
  does not help.
- Until the model is ready after a wake-up, every request goes to Claude. The free plan sleeps after 15 idle minutes, so
  this would happen often.
- **All 350 timed catalogue answers came from the direct lookup.** The description search answered none of them; it only
  told Claude's route what it had found. In a trial with the model never loaded, the server needed far less memory (last
  rows). That is not a setting today.

## Recommendation

1. Keep retrieval `off` on the free plan.
2. Compare direct lookup alone with hybrid search using identical held-out requests, the pinned model and the same
   hardware before considering more memory. Direct-only operation is a proposed experiment.
3. Verify model packaging, memory and the request budget on the intended runtime before any shadow trial.

## Your installed app

No rebuild is needed. The app's search code has not changed since 20 November 2026 (version 0.2.6) and already accepts the
new response. Its tests now cover a catalogue answer: the product name, the pack in the description, adding it to the list
and keeping it after a restart. With `off` the app sees no difference. In `serve`, an exact request can return one product
instead of six, with a short explanation. This was tested with the app's own code, not on a phone against a live server. If
an installed APK is older than 0.2.6, check it before `serve`.

## Sample traces

Real records from the benchmark, with IDs, times and unrelated fields removed.

```json
{"retrieval_mode": "serve", "answer_source": "catalogue", "route_reason": "exact_identity", "engine_route": "direct", "retrieval_degraded": false, "would_serve": true, "attempt_count": 0, "provider_call_ms": null, "model_id": null, "input_tokens": null, "retrieval_ms": 7.625, "pool_ms": 0.111, "sql_ms": 5.555, "encode_ms": null, "format_ms": 1.237, "returned_n": 1, "schema_version": "1.1", "status": "ok"}
{"retrieval_mode": "serve", "answer_source": "model_suggestion", "route_reason": "descriptive_match", "engine_route": "hybrid", "retrieval_degraded": false, "would_serve": false, "attempt_count": 1, "provider_call_ms": 0, "model_id": "fake-model", "input_tokens": 10, "retrieval_ms": 27.885, "pool_ms": 0.106, "sql_ms": 10.314, "encode_ms": 15.971, "format_ms": 0.086, "returned_n": 2, "schema_version": "1.0", "status": "ok"}
{"retrieval_mode": "shadow", "answer_source": "model_suggestion", "route_reason": "exact_identity", "engine_route": "direct", "retrieval_degraded": false, "would_serve": true, "attempt_count": 1, "provider_call_ms": 0, "model_id": "fake-model", "input_tokens": 10, "retrieval_ms": 7.675, "pool_ms": 0.109, "sql_ms": 5.846, "encode_ms": null, "format_ms": 1.102, "returned_n": 2, "schema_version": "1.0", "status": "ok"}
{"retrieval_mode": "serve", "answer_source": "model_suggestion", "route_reason": "budget_exhausted", "engine_route": null, "retrieval_degraded": true, "would_serve": false, "attempt_count": 1, "provider_call_ms": 0, "model_id": "fake-model", "input_tokens": 10, "retrieval_ms": 506.598, "pool_ms": 0.104, "sql_ms": 5.723, "encode_ms": 15.423, "format_ms": null, "returned_n": 2, "schema_version": "1.0", "status": "ok"}
```

In order: a catalogue answer, a fallback, a shadow decision and a search that ran out of time. `null` means the work did not
happen; `0` was measured.

## Snapshots used

| | S0 (public) | S1 (private pilot) |
| --- | --- | --- |
| Variants / listings / linked concepts | 11 / 12 / 4 | 52 / 53 / 28 |
| Vectors | 11 × 384 | 52 × 384 |
| `snapshot.sha256` | `f51e2748ee7b4ec48cebdaf2c9184ec2861760007490c18cc3bdd37adaefb094` | `c7a4315c5260af2de53931782bf76e8f6c0f8ae7ec87ec451208927083472429` |
| Rows changed by a second load | 0 | 0 |

S1 used the staged `approved.toml`, SHA-256 `452a122dd2d2f2e9d83a0c727b44979acc35016ef193af416412f3f730d3a202`. The new S0
labels are `19ccb90a8fda491e033f1d1d2bed33189173e2c76ec5b58b4e3435b7f18b3fda` and the private S1 labels
`fdc1093130573c83e155c93987e934d03bc82c8b97b00a85a95005fa54159992`. The six leads awaiting verification are in neither.

## Reproduce it locally

This uses the project's Docker database and makes no paid call. It needs `requirements-retrieval.txt` and the cached model
([setup](au-snapshots.md)). The dummy key matters: exported values override `.env`.

```powershell
docker compose up -d --wait
$env:PYTHONPATH = "src"; $env:ANTHROPIC_API_KEY = "dummy"
docker compose exec db createdb -U starfish starfish_s0
$env:STARFISH_DATABASE_URL = Read-Host "postgresql://starfish:PASSWORD@127.0.0.1:5433/starfish_s0"
.venv\Scripts\python Scripts/load_catalogue.py --target 127.0.0.1/starfish_s0 --snapshot s0 --apply
<<<<<<< HEAD
.venv\Scripts\python Scripts/routing_bench.py --snapshot s0 --labels data/routing-cases.jsonl --out .starfish-local/routing-s0.json
=======
.venv\Scripts\python Scripts/routing_bench.py --snapshot s0 --labels .starfish-local/inputs/routing-cases.jsonl --out .starfish-local/routing-s0.json
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
```

```bash
docker compose up -d --wait
export PYTHONPATH=src ANTHROPIC_API_KEY=dummy
docker compose exec db createdb -U starfish starfish_s0
read -rsp "postgresql://starfish:PASSWORD@127.0.0.1:5433/starfish_s0: " STARFISH_DATABASE_URL; export STARFISH_DATABASE_URL
.venv/bin/python Scripts/load_catalogue.py --target 127.0.0.1/starfish_s0 --snapshot s0 --apply
<<<<<<< HEAD
.venv/bin/python Scripts/routing_bench.py --snapshot s0 --labels data/routing-cases.jsonl --out .starfish-local/routing-s0.json
=======
.venv/bin/python Scripts/routing_bench.py --snapshot s0 --labels .starfish-local/inputs/routing-cases.jsonl --out .starfish-local/routing-s0.json
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
```

For S1, use a separate database with `--snapshot s1 --batch .starfish-local/step-3.3/pilot/approved.toml`.
Use `--labels .starfish-local/frozen/final-blind.jsonl --no-existing` for the 96 earlier requests or
`--labels .starfish-local/step-3.3/s1-routing-cases.jsonl --no-existing` for the original 64. Keep the files and
raw responses private. The benchmark exits with 1 on incorrect catalogue answers, failed responses, changes
between passes or disagreement between the response and its trace.

Tests: `python -m pytest -q` needs only `requirements.txt`. The database tests recreate their own `starfish_test*` databases,
so run them only on a disposable local server, with `STARFISH_DB_TESTS=1`.

| Original checks at `5020c5e` | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Offline Python tests, base packages only, on Windows and on Linux | 406 | 0 | 46, the database tests below |
| Database tests, PostgreSQL 18 and the pinned model | 46 | 0 | 0 |
| Mobile tests, then `npm run typecheck` | 44, clean | 0 | 0 |
| The same suites on `09dc50c`, before this step | 300 Python, 41 mobile | 0 | 0 |

## Not verified

- Anything on Render: actual service settings, whether files made during the build (`.models/`) are present at run time, real
  start-up time, and time to a same-region database.
- Time and cost of real Claude calls on either route.
- How often real shoppers name a catalogue product.
- Whether the retailer observations, collected earlier, still match what is on sale.
- Whether the private S1 records may be shown to testers. That is your decision; S0 is the safe default.

## Rollout on Render

Only step 1 is recommended now. Nothing below has been run against Render. The steps come from Render's own pages, read on
21 December 2026:
[free plan](https://render.com/docs/free), [extensions](https://render.com/docs/postgresql-extensions),
[database connections](https://render.com/docs/postgresql-creating-connecting),
[database users](https://render.com/docs/postgresql-credentials), [deploys](https://render.com/docs/deploys),
[environment variables](https://render.com/docs/configure-environment-variables),
[health checks](https://render.com/docs/health-checks) and [rollbacks](https://render.com/docs/rollbacks).

### What the plans allow

| Item | Free plan | What it means here |
| --- | --- | --- |
| Web service | 512 MB, 0.1 CPU, sleeps after 15 idle minutes, about a minute to wake | **Too small for `shadow` and `serve`** (see above). `off` runs as today. |
| Postgres | 1 GB, no backups, **expires 30 days after creation** and is deleted 14 days later, one per workspace | Fine for a trial. When it expires, searches go back to Claude. |
| Pre-deploy command, shell, one-off jobs | Not available | Load the catalogue from your own PC, as below. |
| Build | 120 minutes at most; the Hobby workspace includes 500 build minutes a month | The retrieval build downloads several hundred MB each time. |

### 1. Deploy the code with retrieval off

Merge and let Render deploy as usual. Do not set `STARFISH_RETRIEVAL_MODE`. Check the existing flow; this makes one paid
Claude call.

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN
```

```bash
PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN
```

### 2. Create and load the database

1. Render dashboard → **New** → **Postgres**, region **Singapore** (the same as `starfish-api`), PostgreSQL 18.
2. On its **Info** page, under **Networking**, replace `0.0.0.0/0` with your own IP address followed by `/32`.
3. Copy the **External Database URL** into the current shell only. Do not put it in `.env` or Git.
4. Dry run, load, then dry run again. `--target` must name the host and database in that URL, or the loader stops.
   Migration 001 creates the `vector` extension.

```powershell
$env:PYTHONPATH = "src"
$env:STARFISH_DATABASE_URL = Read-Host "External database URL (add ?sslmode=require)"
.venv\Scripts\python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0
.venv\Scripts\python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0 --apply
```

```bash
export PYTHONPATH=src
read -rsp "External database URL (add ?sslmode=require): " STARFISH_DATABASE_URL; export STARFISH_DATABASE_URL
.venv/bin/python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0
.venv/bin/python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0 --apply
```

For S1 use `--snapshot s1 --batch .starfish-local/step-3.3/pilot/approved.toml` on both commands. Decide first whether
those private retailer observations may be served at all. The loader checks every row, vector and the snapshot
fingerprint, loads a second time to prove nothing changes, and stops rather than overwrite a row that differs. Loading
S0 over S1 does not remove the extra products; use a new database. Compare `snapshot.sha256` with the table above.

5. Create a login that can only read, in `psql` with the external URL. Choose the password yourself.

```sql
CREATE USER starfish_reader PASSWORD 'CHOOSE-ONE';
GRANT USAGE ON SCHEMA public TO starfish_reader;
GRANT SELECT ON products, product_embeddings, embedding_version, branded_products, branded_embeddings,
  listings, au_index_state TO starfish_reader;
```

Render does not manage or show users made this way, so keep the password with your other secrets. The database tests
run the API as a role with exactly these grants.

6. Back up. Free Postgres has none, so keep the input files: they rebuild the whole database. On a paid plan also run
   `pg_dump --format=custom --file=starfish-catalogue.dump "$STARFISH_DATABASE_URL"` with your shell's variable syntax.

### 3. Shadow

**Stop here on a 512 MB plan.** These steps need the 2 GB plan, or the follow-up that runs without the model. Changing the
plan is your decision and costs money; nothing here does it for you.

On `starfish-api`:

1. Settings → **Build Command**: `bash Scripts/render_build_retrieval.sh`. It installs CPU-only packages, puts the pinned
   model in `.models/` and fails the build if the model cannot load offline. The prefetch process temporarily
   overrides inherited offline flags. A fresh Python process then verifies offline encoding with downloads disabled.
2. Environment:

| Variable | Value |
| --- | --- |
| `STARFISH_DATABASE_URL` | The **internal** URL, with `starfish_reader` and its password in place of the owner |
| `STARFISH_RETRIEVAL_MODE` | `shadow` |
| `HF_HOME` | `.models` |
| `HF_HUB_OFFLINE` | `1` |

3. **Save, rebuild, and deploy**. If the service came from the Blueprint, put the same build command in `render.yaml` too,
   or the next Blueprint sync will restore the light build.
4. Wait for a trace with `"model_ready": true`, then run the check. It makes **two** paid Claude calls.

```powershell
.venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode shadow
.venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode shadow --traces render.log --request-ids EXACT-ID FALLBACK-ID
```

```bash
PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode shadow
PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode shadow --traces render.log --request-ids EXACT-ID FALLBACK-ID
```

`render.log` is the service's log text saved from the dashboard. The second command sends nothing. HTTP 200 with
`provider_mode: "live"` does not say which route answered; the trace does.

Leave shadow on until testers have made at least 50 searches, then read the traces. Traces never hold what was typed, so
ask testers to note any request they want checked. Stay in shadow, or go back to `off`, if any of these is true:

- `retrieval_degraded` is true on more than 1 in 20 searches after the first minute following a wake-up.
- `retrieval_ms` often approaches 500, or the service restarts or reports running out of memory.
- A request a tester noted would have been answered wrongly (`would_serve: true`).

### 4. Serve, for private testers only

Set `STARFISH_RETRIEVAL_MODE=serve` and choose **Save and deploy**, which reuses the build. The check now expects the exact
product to cost nothing and the description to cost one call, so at most **two** paid calls if something is wrong.

```powershell
.venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode serve
.venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode serve --traces render.log --request-ids EXACT-ID FALLBACK-ID
```

```bash
PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode serve
PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --retrieval-mode serve --traces render.log --request-ids EXACT-ID FALLBACK-ID
```

Any client other than the Starfish app that accepts only `schema_version: "1.0"` must be updated before this step.

### Rollback

1. Set `STARFISH_RETRIEVAL_MODE=off`, then **Save and deploy**. A plain restart does not pick up a changed variable.
2. Run the step 1 smoke command with `--prompt "Tim Tam Double Coat 200g"`. It must report
   `product_source=model_suggestion`, and its trace must show `attempt_count: 1`.
3. If the service will not start or runs out of memory, use **Rollback** beside the last good deploy. That restores the
   earlier build and its variables, and turns automatic deploys off until you turn them on again. On the free plan an old
   build is kept for 7 days.
4. Leave the database alone. `off` never connects to it.
