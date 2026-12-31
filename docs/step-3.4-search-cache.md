# Step 3.4 · Search caching and invalidation

**23 December 2026 · Recommendation: a limited trial of `STARFISH_SEARCH_CACHE_MODE=model` with retrieval still `off`.**
Keep `catalogue` and `both` off, because they need retrieval `serve`, which does not fit the free plan
([Step 3.3](step-3.3-routing.md#memory-and-start-up-why-the-free-plan-is-too-small)).

| Question | Status |
| --- | --- |
| Is anything on by default? | No. With the cache off, the server behaves as in Step 3.3. |
| Is it deployed? | No. Nothing on Render was changed or contacted. |
| Were there paid calls? | None. Claude was a scripted stand-in throughout. |
| Tested commit | `0bdc48e7c737782fbd9e478f0569b2d582ce91e5`, based on `main` at `3776ef8` |

## What it does

The live server can reuse a recent, already validated answer when the same request arrives again. The store lives in one
process's memory, so a restart empties it and two servers never share it.

| Kind | What is reused | When | Default lifetime |
| --- | --- | --- | ---: |
| `model` | Claude's answer | The request is on the reviewed list | 60 s |
| `catalogue` | A catalogue answer found by name | Retrieval is `serve`, and the database was just read and has not changed | 300 s |

- `model` also shares one Claude call between identical listed requests that arrive together.
- The tester code is checked, the rate limit is charged and the request is validated before the cache is consulted.
- Every reused answer is validated again and gets its own request ID and trace. The response has no new fields.
- In `serve`, the catalogue is searched before a stored Claude answer is considered, and the product filters run again.
- `shadow`, the command line, mock mode and health checks never use the cache.
- When the database is unavailable or changes during the search, nothing is reused and nothing is stored.

## Results

Measured over real HTTP on Windows 11 (8 CPUs, Python 3.12.12), with five paired runs per workload and a fixed seed. Both
sides received the same requests, and every answer was compared with the uncached one. **There were no wrong answers.** The
repeat rates were chosen for the test. The real repeat rate is unknown.

### Retrieval `off`, cache off against `model`

| Workload (200 requests each) | Repeats on the list | Claude calls before | Claude calls after | Avoided |
| --- | ---: | ---: | ---: | ---: |
| No repeats | 0 | 200 | 200 | 0% |
| 25% repeats | 22 of 50 | 200 | 178 | 11% |
| 50% repeats | 43 of 100 | 200 | 157 | 22% |
| 90% repeats | 101 of 180 | 200 | 99 | 50% |
| 50% repeats, mostly free-form requests | 17 of 100 | 200 | 183 | 8% |

Half of the new requests in the first four rows were drawn from the list on purpose. Real traffic may contain far fewer.

| Check | Result |
| --- | --- |
| Added p95 server time, 500 unique requests | **0.16 ms**, 95% CI −0.29 to 0.76. The budget was 5 ms, so the gate passes |
| Added median server time, same requests | 0.0 ms, 95% CI −0.1 to 0.1 |
| Response with a 50 ms stand-in, median | 3.9 ms for a stored answer, 54.9 ms for a call |
| Eight identical requests at once, five rounds | 40 calls before, 5 after. 27 requests shared a call and 8 arrived later and hit |
| Control: 20 requests sent 5 times each | 100 calls before, 20 after, 80 hits |
| Control: 100 different requests | 100 calls before, 100 after |
| Peak memory of the server process | 86.1 MB off, 86.0 MB on |
| Peak memory of a process with a full store | 80.1 MB with 256 entries (2 MiB), 78.5 MB with an empty one |
| Time until a new process answers `/healthz` | 5.3–5.8 s off, 5.2–5.8 s on |

With a stand-in that answers at once, a stored answer is no faster than a call (3.0 and 2.9 ms server median). The time
saved in real use is Claude's own response time, which was not measured.

### Retrieval `serve`, cache off against `both`

This used snapshot S0 on a disposable PostgreSQL 18 database with the pinned model.

| Workload (200 requests each) | Claude calls before | Claude calls after | Full searches before | Full searches after |
| --- | ---: | ---: | ---: | ---: |
| No repeats | 158 | 158 | 200 | 200 |
| 25% repeats | 153 | 133 | 200 | 188 |
| 50% repeats | 152 | 126 | 200 | 178 |
| 90% repeats | 146 | 82 | 200 | 149 |
| 50% repeats, mostly free-form | 180 | 167 | 199 | 192 |

- A catalogue hit took 5.7 ms of server time (median) instead of 11.6 ms. It saves no Claude call, because Step 3.3 already
  answered those requests without one.
- A stored Claude answer still pays for a fresh catalogue search in `serve` (17.8 ms median).
- **The second freshness check costs time on new requests:** median +2.4 ms (95% CI 1.8 to 2.7) and p95 +3.5 ms (95% CI 0.4
  to 8.4). The interval reaches past 5 ms. The brief set its budget for the retrieval-off run only.
- In the unique workload, 3 of 1,000 searches did not finish, two with the cache off and one with it on. They went to Claude,
  and nothing was stored. That run did not save the reason. Three more searches stopped this way in the table above, two of
  them with the cache on, and all three had used the full 500 ms budget.
- Eight identical requests at once made 22 calls instead of 40. There are two catalogue workers, so 17 requests found them
  busy and went to Claude alone, as in Step 3.3. The other 23 needed one call per round.

The first `serve` run was reported as failed. The benchmark wrongly expected one call per round even when the catalogue
workers were busy. The check now counts shared calls and busy requests separately, and all runs were repeated on the tested
commit.

The original Step 3.3 benchmark was rerun with the cache off: 50 of 173 requests answered by the catalogue, none wrong, and
615 Claude calls in 865 requests. These match the [Step 3.3 review](step-3.3-routing.md#review-checks).

### Cost of migration 004

| Measure, S0 | Before | After |
| --- | ---: | ---: |
| First load, median of six (range) | 463 ms (380–690) | 575 ms (440–871) |
| Repeat load that changes nothing, median of six | 168 ms | 128 ms |
| Reading the database state | 1.87 ms | 1.92 ms |

A first load was about 0.1 s slower at the median, but the ranges overlap. A repeat load still leaves the generation unchanged.

## What the reviewed list costs

All testers share one code, so the server cannot tell shoppers apart. A stored Claude answer could therefore reach anyone.
To keep that safe, only 51 exact, impersonal requests in
<<<<<<< HEAD
[`data/search-cache-policy.toml`](../data/search-cache-policy.toml) can be reused or shared. **Only 1 of the 173 public
=======
`.starfish-local/inputs/search-cache-policy.toml` can be reused or shared. **Only 1 of the 173 public
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
benchmark requests is on it.** Everything else, including typos, sizes and longer sentences, costs one Claude call every
time. Wider reuse needs a way to identify shoppers, which is outside this step.

To add a request:

1. Read it and confirm that it names a common product and nothing else. Leave out allergies, diets, health, ages, religion,
   names, places, occasions, budgets and lists.
2. Add the exact text. Case and inner spaces count, so `milk` and `Milk` are separate entries.
3. Never copy entries from logs or generate them. Commit the reviewed change and restart the server.

If the file is missing or damaged, the server prints a warning and stops reusing Claude's answers. Searches still work.

## Settings

A value outside its range stops the server with `CONFIG_ERROR`. When the mode is `off`, the other settings are ignored.

| Variable | Default | Allowed |
| --- | --- | --- |
| `STARFISH_SEARCH_CACHE_MODE` | `off` | `off`, `catalogue`, `model`, `both` |
| `STARFISH_SEARCH_CACHE_MODEL_TTL_SECONDS` | 60 | 1–3600 |
| `STARFISH_SEARCH_CACHE_CATALOGUE_TTL_SECONDS` | 300 | 1–3600 |
| `STARFISH_SEARCH_CACHE_MAX_ENTRIES` | 256 | 1–4096 |
| `STARFISH_SEARCH_CACHE_MAX_BYTES` | 2097152 | 1024–67108864 |
| `STARFISH_SEARCH_CACHE_MAX_ENTRY_BYTES` | 32768 | 1024–1048576 |
| `STARFISH_SEARCH_CACHE_EPOCH` | empty | Any text up to 64 characters |

A request that waits for another's Claude call gives up `MODEL_TIMEOUT_SECONDS` + 5 s after it arrived, and never later than
55 s, because the app stops waiting at 60 s. It then returns the usual retryable error and does not make a second call.

## Trial: `model` with retrieval still off

This runs on the current light build. It needs no database, no language model and no app update. These
checks were rehearsed locally with the stand-in, where they made two calls in total.

1. Merge and deploy with no new variables. Run the normal check. Its default request is never stored, so success proves that
   Claude is reachable and that a missing tester code is refused. **It makes one paid call.**

   ```powershell
   $env:PYTHONPATH = "src"
   .venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN
   ```

   ```bash
   PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN
   ```

2. On `starfish-api`, set `STARFISH_SEARCH_CACHE_MODE` to `model`, then **Save and deploy**. The start-up line in the logs
   must contain `search cache model`.
3. Run these two commands within 60 seconds of each other. **They make one paid call in total if the cache works, and two at
   most.** The second one also sends `milk` without a tester code while the answer is stored, and that must still be refused
   with 401.

   ```powershell
   .venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --prompt milk
   .venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --prompt milk --allow-cached
   ```

   ```bash
   PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --prompt milk
   PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --prompt milk --allow-cached
   ```

4. Save the service's log text as `render.log` and check the second request by its ID. This sends nothing.

   ```powershell
   .venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --prompt milk --allow-cached --traces render.log --request-ids SECOND-ID
   ```

   ```bash
   PYTHONPATH=src .venv/bin/python -m shopping_assistant.smoke https://YOUR-API-ORIGIN --prompt milk --allow-cached --traces render.log --request-ids SECOND-ID
   ```

   `--allow-cached` accepts either a stored answer or a paid call, so also look for `"cache_status": "hit"` and
   `"attempt_count": 0` in that trace. A stored answer never shows that Claude is healthy. Use step 1 for that.

Run the trial until testers have made at least 50 searches, then read the daily report. Its "Cached Claude answers" and
"Shared Claude answers" are the calls saved. Turn the cache off if any request receives an answer to a different one,
errors rise, or memory grows. If almost nothing is reused, the cache is not worth keeping on.

## Clear it or turn it off

There is no public address that clears the cache.

| Goal | Do this |
| --- | --- |
| Turn it off | Set `STARFISH_SEARCH_CACHE_MODE=off` or delete it, then **Save and deploy**. A plain restart does not pick up a changed variable |
| Empty it | Restart every instance. Each one starts empty |
| The model behind the same Claude name changed | Set `STARFISH_SEARCH_CACHE_EPOCH` to a new value, such as the date, then **Save and deploy**. Until then, only the 60 s lifetime limits old answers |

To confirm that it is off, run step 3's first command twice. Each run must make one call, and each trace must show
`"cache_status": "disabled"`. That is two paid calls. Rolling back the code needs no database change: the previous release
answered from a database with migration 004 in a local check.

## Database, for `catalogue` or `both` only

The server never migrates. The loader applies `004_search_cache_invalidation.sql`, as it did the earlier ones. The dry run
changes nothing.

```powershell
$env:PYTHONPATH = "src"
$env:STARFISH_DATABASE_URL = Read-Host "Database URL"
.venv\Scripts\python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0
.venv\Scripts\python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0 --apply
```

```bash
export PYTHONPATH=src
read -rsp "Database URL: " STARFISH_DATABASE_URL; export STARFISH_DATABASE_URL
.venv/bin/python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0
.venv/bin/python Scripts/load_catalogue.py --target HOST/DBNAME --snapshot s0 --apply
```

Then connect as `starfish_reader`. Its existing `SELECT` permission is enough. The first query must return `t` and the
second must return 3.

```sql
SELECT cache_namespace IS NOT NULL AS supports_reuse FROM au_index_state;
SELECT count(*) FROM pg_trigger WHERE tgenabled = 'O'
  AND tgname IN ('au_concept_vector_change', 'au_branded_vector_change', 'au_vector_version_change');
```

Without migration 004, `serve` works as in Step 3.3, and traces show `migration_missing`.

**After replacing, restoring or copying a database, or resetting its generation,** old answers could look current again. Do
this in order:

1. Set `STARFISH_RETRIEVAL_MODE=off` and deploy. Wait until every old instance has stopped. That ends running searches,
   closes the database connections and drops the search index each connection keeps.
2. Restore or replace the database.
3. As its owner, run `UPDATE au_index_state SET cache_namespace = gen_random_uuid();`
4. Dry-run the loader and run the two queries above.
5. Turn retrieval back on and deploy.

## Reading the traces

Traces hold fixed words and numbers only, never the request, the products or a key.

| Field | Meaning |
| --- | --- |
| `cache_status` | `disabled`, `bypass`, `miss`, `hit`, `coalesced` (shared another request's call) or `error` |
| `cache_kind`, `cache_reason` | Which kind was consulted last, and a fixed reason |
| `cache_catalogue`, `cache_model` | The outcome of each kind when both were consulted |
| `cache_lookup_ms`, `cache_wait_ms`, `cache_age_ms` | Lookup time, time spent waiting for another call, and age of the stored answer |
| `cache_stored` | `true` if this answer was stored, `false` if storing it was refused, `null` if it was not tried |
| `attempt_count` | Claude calls made by this request. Hits and shared calls have 0, with no model name or tokens |

| Reason | What it means |
| --- | --- |
| `ineligible` | Not on the reviewed list, or a catalogue answer that must not be shared |
| `rejected` | Refused before the search: wrong code, rate limit or invalid request |
| `shadow`, `retrieval_off`, `catalogue_answer` | This mode or route does not use that cache |
| `no_catalogue_answer` | The catalogue had no complete answer |
| `expired`, `corrupt`, `invalidated` | The stored answer was too old or damaged, or the data or cache changed meanwhile |
| `degraded`, `migration_missing`, `policy_unavailable` | The database, its migration or the reviewed list is not usable |
| `filtered`, `empty`, `oversized` | A valid answer that must not be stored |
| `wait_timeout`, `leader_failed` | The shared call took too long or failed |
| `read_failed`, `write_failed` | The cache itself failed. The search continued without it |

Benchmark traces, shortened to the relevant fields:

```json
{"cache_status": "miss", "cache_kind": "model", "cache_stored": true, "cache_lookup_ms": 0.017, "attempt_count": 1, "model_id": "fake-model", "retrieval_mode": "off"}
{"cache_status": "hit", "cache_kind": "model", "cache_lookup_ms": 0.261, "cache_age_ms": 94.0, "attempt_count": 0, "model_id": null, "retrieval_mode": "off"}
{"cache_status": "bypass", "cache_kind": "model", "cache_reason": "ineligible", "attempt_count": 1, "model_id": "fake-model", "retrieval_mode": "off"}
{"cache_status": "hit", "cache_kind": "catalogue", "cache_lookup_ms": 0.341, "cache_age_ms": 16.0, "sql_ms": 2.029, "attempt_count": 0, "model_id": null, "retrieval_mode": "serve"}
```

## Reproduce it locally

The first command needs `requirements.txt` only. The others need `requirements-retrieval.txt`, the cached model
([setup](au-snapshots.md)) and a disposable database. No command makes a paid call. Raw output contains requests, so keep it
in the ignored `.starfish-local/`.

```powershell
$env:PYTHONPATH = "src"; $env:ANTHROPIC_API_KEY = "dummy"
.venv\Scripts\python Scripts/cache_bench.py --retrieval off --out .starfish-local/cache-off.json
docker compose up -d --wait
docker compose exec db createdb -U starfish starfish_s0
$env:STARFISH_DATABASE_URL = Read-Host "postgresql://starfish:PASSWORD@127.0.0.1:5433/starfish_s0"
.venv\Scripts\python Scripts/load_catalogue.py --target 127.0.0.1/starfish_s0 --snapshot s0 --apply
.venv\Scripts\python Scripts/cache_bench.py --retrieval serve --target 127.0.0.1/starfish_s0 --out .starfish-local/cache-serve.json
<<<<<<< HEAD
.venv\Scripts\python Scripts/routing_bench.py --snapshot s0 --labels data/routing-cases.jsonl --out .starfish-local/routing-s0.json
=======
.venv\Scripts\python Scripts/routing_bench.py --snapshot s0 --labels .starfish-local/inputs/routing-cases.jsonl --out .starfish-local/routing-s0.json
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
```

```bash
export PYTHONPATH=src ANTHROPIC_API_KEY=dummy
.venv/bin/python Scripts/cache_bench.py --retrieval off --out .starfish-local/cache-off.json
docker compose up -d --wait
docker compose exec db createdb -U starfish starfish_s0
read -rsp "postgresql://starfish:PASSWORD@127.0.0.1:5433/starfish_s0: " STARFISH_DATABASE_URL; export STARFISH_DATABASE_URL
.venv/bin/python Scripts/load_catalogue.py --target 127.0.0.1/starfish_s0 --snapshot s0 --apply
.venv/bin/python Scripts/cache_bench.py --retrieval serve --target 127.0.0.1/starfish_s0 --out .starfish-local/cache-serve.json
<<<<<<< HEAD
.venv/bin/python Scripts/routing_bench.py --snapshot s0 --labels data/routing-cases.jsonl --out .starfish-local/routing-s0.json
=======
.venv/bin/python Scripts/routing_bench.py --snapshot s0 --labels .starfish-local/inputs/routing-cases.jsonl --out .starfish-local/routing-s0.json
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
```

`cache_bench.py` exits with 1 on any wrong answer, wrong count or failed response, or if the 5 ms gate fails. The workload
fingerprints are `77a5cf7f5b4239a88a2dff0b28a82fcd1cb93dfe6fc41327a79c5c4c9b4a4d8e` (`off`) and
`a4fffc9a110dca1e0980d59902e002a73542b6980ddebc22b3bd9a1b3e97e544` (`serve`).

Tests: `python -m pytest -q`. The database tests also need `STARFISH_DB_TESTS=1`. They drop and recreate their
`starfish_test*` databases, so run them only on a disposable local server.

| Checks on the tested commit | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Offline Python tests, base packages only | 536 | 0 | 63, the database tests below |
| Database tests, PostgreSQL 18, pgvector 0.8.2, pinned model | 63 | 0 | 0 |
| Mobile: `npm ci`, `npm test`, `npm run typecheck` | 44, clean | 0 | 0 |
| Offline Python tests on `3776ef8`, before this step | 434 | 0 | 48 |

## Which test catches which failure

All are in [`tests/test_search_cache.py`](../tests/test_search_cache.py) or, marked DB,
[`tests/test_search_cache_db.py`](../tests/test_search_cache_db.py). During development, 16 deliberate faults were put into
the code one at a time. One was missed at first (a late worker storing its answer), so that test was strengthened, and then
all 16 were caught.

| Failure | Tests |
| --- | --- |
| A stored answer skips the code, rate limit, pack rules or the catalogue | `test_no_rejected_request_reads_or_seeds_the_cache`, `test_a_hit_still_costs_a_rate_limit_token`, `test_prompts_that_parse_alike_never_answer_for_each_other`, `test_a_catalogue_answer_always_comes_first` |
| An old answer survives a correction, restart, policy change or late finish | `test_pack_correction_and_removal_reach_the_next_request` (DB), `test_clear_restart_and_configuration_each_start_cold`, `test_clear_fences_a_call_already_in_progress`, `test_a_new_listing_wins_over_a_blocked_claude_call` (DB) |
| A waiting request inherits another's ID, usage, error object or data | `test_eight_at_once_make_one_call`, `test_a_failed_call_fails_its_followers_once_and_the_next_request_retries`, `test_each_read_is_an_independent_copy` |
| An outage is hidden, or a cache fault causes a second call | `test_an_outage_is_never_hidden_by_a_stored_answer`, `test_a_cache_fault_costs_nothing_but_the_saving`, `test_a_dead_connection_is_an_outage_then_a_recovery` (DB) |
| A false speed-up from missing answers, skipped checks or a warm start | `test_the_benchmark_catches_wrong_replays_and_counts_no_false_savings` |
| Expired answers or waiting calls pile up | `test_the_store_is_bounded_and_drops_the_expired_before_the_least_recent`, `test_close_releases_everyone_waiting` |

## Your installed app

No rebuild or update is needed. The app sends the same request and receives the same response format. During the trial, a
listed search repeated within 60 seconds should return the same suggestions sooner. Today a repeat may return different
ones. All other searches behave as they do now. The app's own tests pass unchanged. It was not tested on a phone against a
live server.

## Limits and what still needs a live check

- **Not measured:** real Claude time and cost, how often testers repeat a listed request, and anything on Render, including
  memory and speed at 0.1 CPU.
- The free plan sleeps after 15 idle minutes, and the store is then lost.
- A stored answer can be up to 60 seconds old. All testers may see the same suggestions in that time.
- Expired answers leave memory when they are next requested or when another answer is stored, not on a timer. The size
  limits always hold.
- The limits count stored answers only, not Python's own overhead. The memory rows above include it.
- The list is English, short and written by the same author as the code. A person should review it before the trial.
