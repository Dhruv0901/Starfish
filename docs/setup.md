# Starfish setup and operations

The short version is in the [README](../README.md). Run every command from the repo root unless it says otherwise.

A Python harness (CLI and a thin HTTP endpoint) that turns a rough shopping description into a short
interpretation and up to N ranked product suggestions, as validated JSON, plus the Starfish
shopping-list app for Android in `mobile/`. At most one Claude API call per live run. Suggestions are
written by the model and unverified: there are no prices, stock or store data. The live server can answer some
requests from its Australian catalogue instead; that is off by default
([Catalogue answers](#catalogue-answers-in-the-live-api-step-33)).

## Python setup (Windows)

`requirements.txt` pins the tested runtime set (Python 3.12). Put `src` on the path:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt pytest==9.2.0
$env:PYTHONPATH = "src"
```

For live mode, create `.env` with `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL` (optional:
`MODEL_TIMEOUT_SECONDS`, default 30; `MODEL_MAX_OUTPUT_TOKENS`, default 2048, use 8192 with
`claude-haiku-5-5`, which thinks by default; `PROVIDER_MODE`; `STARFISH_TESTER_CODE`). Never commit `.env`.

## Run

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m shopping_assistant --request examples/request.json --mode mock
.venv\Scripts\python -m shopping_assistant --prompt "Quick healthy lunch" --top-n 4 --mode live
.venv\Scripts\python -m shopping_assistant.server --host 127.0.0.1 --port 8000 --mode mock
.venv\Scripts\python -m shopping_assistant.smoke https://YOUR-API-ORIGIN   # one paid live search against a deployment
```

- `--request FILE` and `--prompt TEXT` are mutually exclusive. `--top-n` only goes with `--prompt`.
- `--mode` overrides `PROVIDER_MODE`. The default is mock, which only answers examples/request.json.
- Every run prints one JSON envelope and appends metadata to `traces/runs.jsonl`.
- Exit codes: 0 for ok, 2 for input or config errors, 1 for any other error.

### HTTP endpoint

`POST /recommendations` takes the request JSON (`{"prompt": "Milk for my coffee", "top_n": 6}`) and
returns the same public envelope as the CLI. Status is 200 for ok, 400 for `INVALID_INPUT`, 401 for
`UNAUTHORIZED`, 429 for `RATE_LIMITED`, 502 for upstream/model output errors, 422 for a refusal and
500 otherwise; the body is always the envelope. `GET /healthz` returns `{"status": "ok", "mode": ...}` and never calls Claude.
The server is plain HTTP and keeps the Anthropic key in its own environment; deploy it behind HTTPS.
`--trace-file /dev/stdout` sends the trace lines (metadata only, no shopping text) to the host's logs.

Contract versions: Claude's answers, mock answers and errors use `schema_version` `"1.0"`
(`schemas/public-response.schema.json`). A catalogue answer uses `"1.1"` with `product_source: "catalogue"`
(`schemas/catalogue-response.schema.json`) and otherwise has the same keys. Only `STARFISH_RETRIEVAL_MODE=serve`
sends it. A client that accepts only `"1.0"` must be updated first; the Starfish app reads both.

**Tester code (private test access).** When `STARFISH_TESTER_CODE` is set, `POST /recommendations` needs
a matching `X-Starfish-Tester-Code` header. A missing or wrong code gets 401 before the harness runs, so
it makes no Claude call (`attempt_count: 0` in the trace). Live mode refuses to start without a code.
The app asks for the code on the first live search and keeps it on the device; the APK contains no code
and no key. Searches with a valid code share one limit of 30 a minute across all testers (429
`RATE_LIMITED`, retryable); wrong codes do not count against it. The server also caps itself at 32
connections and gives each request body 15 s in total. The Anthropic workspace spend limit stays the
final cost ceiling. Demo builds call no server.

## Local retrieval (Step 3.1)

<<<<<<< HEAD
Search over an illustrative 150-product catalogue (`data/catalogue.toml`) that runs entirely on this
=======
Search over an illustrative 150-product catalogue (`.starfish-local/inputs/catalogue.toml`) that runs entirely on this
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
machine: PostgreSQL full-text search, pgvector cosine search with `sentence-transformers/all-MiniLM-L6-v2`
(pinned revision, CPU) and Reciprocal Rank Fusion. It makes no Claude calls. Results and analysis: [docs/step-3.1-retrieval.md](step-3.1-retrieval.md).

Needs Docker Desktop running and about 1 GB for the optional packages. The first seed downloads the
model (about 90 MB) into `~/.cache/huggingface`; later runs load it from there without the network. From
a clean checkout, in PowerShell at the repo root:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-retrieval.txt pytest==9.2.0
$env:PYTHONPATH = "src"
$pw = .venv\Scripts\python -c "import secrets; print(secrets.token_urlsafe(18))"
Add-Content .env "`nSTARFISH_DB_PASSWORD=$pw`nSTARFISH_DATABASE_URL=postgresql://starfish:$pw@127.0.0.1:5433/starfish_dev"
docker compose up -d --wait
.venv\Scripts\python -m shopping_assistant.retrieval seed
.venv\Scripts\python -m shopping_assistant.retrieval search "the paper I put on a tray so my biscuits don't stick" --debug
.venv\Scripts\python -m shopping_assistant.retrieval_bench --passes 5
```

- `seed` applies pending `migrations/*.sql`, then makes the database match the catalogue in one
  transaction. A rerun with unchanged data embeds nothing. Editing a product re-embeds only that product.
  Changing `MODEL_ID`, `MODEL_REVISION` or `TEXT_FORMAT` in `retrieval.py` re-embeds everything.
- `search` takes `--top-n` (1 to 10, default 6), `--mode keyword|semantic|hybrid` (default hybrid) and
  `--debug` (each method's rank and score, the fused score, and timings for each stage).
<<<<<<< HEAD
- `retrieval_bench` runs `data/retrieval-benchmark.toml` through all three modes. It prints a Markdown
=======
- `retrieval_bench` runs `.starfish-local/inputs/retrieval-benchmark.toml` through all three modes. It prints a Markdown
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
  summary and writes the full report to `traces/retrieval-bench.json` (`--out` to change).
- Opt-in database checks (drop and recreate a separate `starfish_test` database, never the dev data):
  `$env:STARFISH_DB_TESTS = "1"; .venv\Scripts\python -m pytest tests/test_retrieval_db.py`.
- Stop with `docker compose down`. `docker compose down -v` also deletes the database volume.

### Australian branded search (Step 3.2.1)

Real Coles products linked to the concepts above: one branded product per brand, line and variant, and one
<<<<<<< HEAD
listing per Coles pack. The starter batch `data/au-listings.toml` has 11 products, 12 listings and 4 concepts.
=======
listing per Coles pack. The starter batch `.starfish-local/inputs/au-listings.toml` has 11 products, 12 listings and 4 concepts.
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
Search runs locally and makes no Claude calls. The live API uses it only when
[catalogue answers](#catalogue-answers-in-the-live-api-step-33) are switched on.
See the [Step 3.2.1 results](step-3.2.1-retrieval.md), [snapshot instructions](au-snapshots.md)
and [historical Step 3.2 report](step-3.2-au-retrieval.md). After the Step 3.1 setup, run these
commands in PowerShell at the repo root on the starter database.

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python -m shopping_assistant.retrieval seed
<<<<<<< HEAD
.venv\Scripts\python -m shopping_assistant.retrieval import-au --file data/au-listings.toml --dry-run
.venv\Scripts\python -m shopping_assistant.retrieval import-au --file data/au-listings.toml
=======
.venv\Scripts\python -m shopping_assistant.retrieval import-au --file .starfish-local/inputs/au-listings.toml --dry-run
.venv\Scripts\python -m shopping_assistant.retrieval import-au --file .starfish-local/inputs/au-listings.toml
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
.venv\Scripts\python -m shopping_assistant.retrieval search "Tim Tams without caramel" --scope au --debug
.venv\Scripts\python -m shopping_assistant.retrieval search "Vegemite" --scope au --debug
.venv\Scripts\python -m shopping_assistant.retrieval search "that black spread for toast with less salt" --scope au --mode hybrid
.venv\Scripts\python -m shopping_assistant.retrieval_au_bench --snapshot s0 --passes 5
.venv\Scripts\python -m pytest tests -k retrieval
```

- `seed` applies pending migrations through `004_search_cache_invalidation.sql` in place. It preserves branded rows,
  archives replaced listing observations and refreshes vectors affected by inherited text edits.
  Run it once before a dry run on an older database.
- `import-au` validates the whole file first, then upserts it in one transaction. A partial file only updates;
  it never deletes. Reimporting unchanged data writes and embeds nothing. If any record conflicts or is
  malformed, nothing is written. To add products, write another file in the same shape and import it.
- `search --scope au` takes the same `--mode`, `--top-n` and `--debug` options. Each result has rank, product
  ID, concept ID, stored name, brand, variant and the matching Coles listings with packs. `status` is `exact`,
  `candidates`, `concept_only`, `no_matching_listing`, `no_confirmed_match` or `no_match`. Without `--scope`,
  search covers the Step 3.1 concepts as before.
- `retrieval_au_bench` verifies the entire snapshot, scores normal search first and compares keyword,
  semantic and full hybrid on the same queries. Results default to `.starfish-local/au-bench.json`.
  Use separate local databases for expanded batches. Keep private evidence and traces in `.starfish-local/`.
- [Snapshot instructions](au-snapshots.md) include the opt-in database tests. Those fixtures
  recreate three named test databases. Only enable them on a disposable development instance.

### Catalogue answers in the live API (Step 3.3)

With `STARFISH_RETRIEVAL_MODE`, the live server searches the Australian catalogue first. It answers from the
catalogue only when stored listings support the whole request ("Tim Tam Double Coat 200g"); everything else goes to
Claude in exactly one call. Results, limits and the Render rollout steps:
[docs/step-3.3-routing.md](step-3.3-routing.md).

| Variable | Values | Effect |
| --- | --- | --- |
| `STARFISH_RETRIEVAL_MODE` | `off` (default) | Every search goes to Claude. No retrieval code or database is loaded. |
| | `shadow` | Every search still goes to Claude. The trace records what the catalogue would have done. |
| | `serve` | Supported requests are answered from the catalogue without a Claude call. |
| `STARFISH_DATABASE_URL` | PostgreSQL URL | Required by `shadow` and `serve`. Use a role that can only read. |
| `STARFISH_RETRIEVAL_BUDGET_MS` | 50 to 5000, default 500 | Longest a search may wait for the catalogue before going to Claude. |

`shadow` and `serve` also need `requirements-retrieval.txt` and the cached model. Load the catalogue with
`Scripts/load_catalogue.py`; the server never migrates, seeds or downloads anything. The CLI and mock mode ignore
these variables.

### Search cache (Step 3.4)

With `STARFISH_SEARCH_CACHE_MODE`, the live server can reuse a recent answer to the same request instead of searching
or calling Claude again. It is off by default, lives in one process's memory and is empty after a restart. Claude's
<<<<<<< HEAD
answers are reused only for the plain grocery requests listed in `data/search-cache-policy.toml`, because every tester
=======
answers are reused only for the plain grocery requests listed in `.starfish-local/inputs/search-cache-policy.toml`, because every tester
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
shares one code. Results, limits, trial and rollback steps: [docs/step-3.4-search-cache.md](step-3.4-search-cache.md).

| Value | Effect |
| --- | --- |
| `off` (default) | Every search is answered afresh, as before |
| `model` | Reuses Claude's answers to listed requests for 60 seconds and shares one call between simultaneous ones. Needs no database |
| `catalogue` | With retrieval `serve`, reuses catalogue answers for 300 seconds after checking the database each time |
| `both` | Both of the above |

### The whole journey, from the app to the server (Step 3.5)

`Scripts/e2e_bench.py` runs the app's own search code against the real server on this PC, with a scripted Claude, and joins
each attempt to its server trace. `Scripts/android_journey.py` drives an installed app through `adb`. Results, what is still
unmeasured, the live trial and rollback: [docs/step-3.5-live-integration.md](step-3.5-live-integration.md).

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python Scripts/e2e_bench.py run --out .starfish-local/step-3.5/ab   # needs Node 22.18+, makes no paid call
```

## Mobile app (`mobile/`)

Expo SDK 58, React Native 0.88, TypeScript, npm lockfile. Two views: the shopping list and a
full-screen search. The list is stored on the device (AsyncStorage). No accounts, sync, prices or stock.

```powershell
cd mobile
npm ci
npm test                 # list, persistence, search adapter, timing and UI journey tests (demo and live)
npm run typecheck
npm run export:check     # Android and iOS JS bundles from the same source, into mobile/dist
npx expo start           # open in Expo Go or a dev build
```

## Deploy the API (Render)

`render.yaml` is a Render Blueprint for one Python web service, `starfish-api` (free plan, Singapore,
health check `/healthz`, model `claude-haiku-5-5`, 30 s Claude timeout, 8192 output tokens). It installs
`requirements.txt` and runs, with `PYTHONPATH=src` and the repo's `prompts/` and `schemas/` in place:

```
python -m shopping_assistant.server --host 0.0.0.0 --port $PORT --mode live --trace-file /dev/stdout
```

1. Anthropic Console (platform.claude.com), as an organization admin:
   - Settings → Workspaces → **Create workspace** → `Starfish`.
   - Open that workspace's **Limits** and set its monthly spend limit to the figure you choose. The
     organization limit at Settings → Spend limits (platform.claude.com/settings/spend-limits) always
     applies too. For scale: one biscuit search with `claude-haiku-5-5` used about 1,500 input and
     1,600 output tokens, a small fraction of a US cent.
   - Settings → API keys → **Create key**, workspace `Starfish`, name `starfish-render`. Copy it once.
2. Make a tester code on your own machine and keep it out of chat:
   `py -c "import secrets; print(secrets.token_urlsafe(9))"`. Put it in the repo's `.env` as
   `STARFISH_TESTER_CODE=...` (the smoke test reads it) and give it to testers separately.
3. Render dashboard → **New** → **Blueprint** → connect `Dhruv0901/Starfish`, pick the branch that holds
   `render.yaml`, and apply. When asked, paste `ANTHROPIC_API_KEY` and `STARFISH_TESTER_CODE` into the
   form yourself (Render keeps them as secret environment variables). Copy the service URL
   (`https://starfish-api....onrender.com`).
4. `.venv\Scripts\python -m shopping_assistant.smoke https://THAT-URL` (with `PYTHONPATH=src`): checks
   `/healthz`, that a request without the code gets 401, and makes one live search. Match its
   `request_id` in Render → `starfish-api` → **Logs**: the trace line there shows `provider_mode`,
   `attempt_count`, `model_id` and `provider_request_id` (the Anthropic request ID).

**Pause or revoke.** Render → `starfish-api` → Settings → **Suspend Web Service** stops all traffic
(Resume restarts it). To revoke testers, change `STARFISH_TESTER_CODE` under Environment and save
(Render redeploys); old codes get 401 and the app asks for the new one. To cut Claude off entirely,
disable or delete the `starfish-render` key in the Console, or lower the workspace spend limit.

The free plan spins down after 15 idle minutes and the next request waits for a cold start. The app
waits 60 s, so that first search is usually slow rather than failed. Set `plan: starter` to keep it up.

### Search source (build configuration only)

| Variable | Values | Effect |
| --- | --- | --- |
| `EXPO_PUBLIC_SEARCH_MODE` | `demo` (default) | Bundled 59-product catalogue, deterministic ranking, up to 6 results, works in airplane mode. Labelled "Demo search". |
| | `live` | `POST {EXPO_PUBLIC_API_BASE_URL}/recommendations` with `top_n: 6` and the tester code header. Accepts only HTTP 200 with a complete, consistent `provider_mode: "live"` answer (`mobile/src/contract.ts`), and shows and saves the backend's names and descriptions as they are. Anything else (offline, a mock server, a provider error) is an error with Add as written and, when retryable, Retry; never demo results. Waits up to 60 s, longer than the server's 30 s Claude timeout. |
| `EXPO_PUBLIC_API_BASE_URL` | `https://…` | Required for `live`: the bare origin, no path. On the EAS worker, `app.config.js` fails a live build whose value is missing, a placeholder or not HTTPS (EAS CLI reads the config locally before it loads EAS variables, so the check runs there, not on your PC). No secrets: it ships inside the app. |
| `EXPO_PUBLIC_STARFISH_TIMING` | empty (default), or a build name | Internal test builds only: writes stage times to the device log, never queries, products or codes. The `preview-live-timing` profile sets it. |

The variables are read at bundle time. Locally, set them in the shell or `mobile/.env` (see
`mobile/.env.example`). For EAS builds, the profile sets the mode and the URL comes from the EAS
environment, once per environment (`env:update` changes it later):

```powershell
npx eas-cli@latest env:create --name EXPO_PUBLIC_API_BASE_URL --value "https://THAT-URL" --environment preview --visibility plaintext
npx eas-cli@latest env:create --name EXPO_PUBLIC_API_BASE_URL --value "https://THAT-URL" --environment production --visibility plaintext
npx eas-cli@latest env:list --environment preview
```

### App identity

| Field | Value |
| --- | --- |
| Name | Starfish |
| Version | 0.2.6 |
| Android versionCode | 2 (bump for every Play upload; 0.2.5 (1) was the demo build and was never uploaded) |
| Android package / iOS bundle ID | `io.github.dhruv0901.starfish` (**proposed**, not yet registered anywhere; it cannot change after the first Play upload) |
| Icons | `mobile/assets/`, generated by `py -I mobile/scripts/make-icons.py mobile/assets` |

### Builds

| Profile | Artifact | Search | Use |
| --- | --- | --- | --- |
| `preview` | APK | demo | Direct install on a tester's phone |
| `production` | AAB | demo | Google Play internal testing |
| `preview-live-timing` | APK | live (Claude) | `preview-live` plus stage times in the device log |
| `preview-live`, `production-live` | APK, AAB | live (Claude) | Private live testing; needs `EXPO_PUBLIC_API_BASE_URL` in the EAS environment |

From a clean checkout, as the Expo account owner:

```powershell
cd mobile
npm ci
npx eas-cli@latest login
npx eas-cli@latest init                                         # once; writes the project ID into app.json, commit it
npx eas-cli@latest build --platform android --profile preview     # APK
npx eas-cli@latest build --platform android --profile production  # AAB
npx eas-cli@latest build --platform android --profile preview-live     # live APK
npx eas-cli@latest build --platform android --profile production-live  # live AAB for Play internal testing
```

EAS generates the Android upload keystore on the first build and keeps it on Expo's servers
(`npx eas-cli@latest credentials` to download a backup). Signing files, `credentials.json` and the Play
service-account key belong in `mobile/secrets/`, which Git ignores.

### Google Play internal testing

1. Play Console → Create app → "Starfish", package `io.github.dhruv0901.starfish`.
2. The first AAB must be uploaded by hand: Test and release → Internal testing → Create new release →
   upload the `production` AAB from the EAS build page, accept Play App Signing, and save.
3. Finish the dashboard tasks Play requires before a rollout (app access, ads, content rating, target
   audience, data safety, privacy policy link).
4. Internal testing → Testers: create an email list, add testers, save, then copy the "Join on the web"
   opt-in link and send it to them. Roll out the release.
5. Later releases: bump `android.versionCode`, put a Play service-account key at
   `mobile/secrets/play-service-account.json`, then
   `npx eas-cli@latest build --platform android --profile production --auto-submit`
   (submits to the internal track only).

## Layout

| Path | Role |
| --- | --- |
| src/shopping_assistant/__main__.py | CLI and exit codes |
| src/shopping_assistant/server.py | `POST /recommendations` (tester code) and `GET /healthz` over the same harness |
| src/shopping_assistant/routing.py | Whether the catalogue may answer a request, its wording, and the constraints kept on Claude's answers |
| src/shopping_assistant/catalogue.py | Bounded catalogue search inside a live request: connections, deadline, model warm-up |
| src/shopping_assistant/smoke.py | One-shot check of a deployed API and, with traces, of which source answered |
| render.yaml, requirements.txt | Render Blueprint and pinned runtime dependencies |
| src/shopping_assistant/harness.py | Fixed run sequence, envelopes, trace record |
| src/shopping_assistant/provider.py | Provider protocol, canned mock, Anthropic adapter |
| src/shopping_assistant/validation.py | Strict JSON, schema and rule checks |
| src/shopping_assistant/trace.py | Metadata JSONL |
| src/shopping_assistant/retrieval.py | Step 3.1 seed, migrations, keyword/semantic/hybrid search and CLI |
| src/shopping_assistant/retrieval_bench.py | Step 3.1 benchmark: Hit@6, MRR@6, stage latencies |
| src/shopping_assistant/retrieval_au.py | Australian import, evidence checks, index and search |
| src/shopping_assistant/retrieval_au_query.py | Query interpretation, hard constraints, ranking and confidence |
| src/shopping_assistant/retrieval_au_stage.py, retrieval_au_research.py | Private retailer staging and independent manufacturer review |
| Scripts/au_snapshot.py, Scripts/au_compare.py | Isolated database runs and paired aggregate reports |
| Scripts/load_catalogue.py | Controlled, verified catalogue load for the live API's database |
| Scripts/routing_bench.py | Step 3.3 HTTP benchmark: `off`, `shadow` and `serve` with a fake Claude |
| src/shopping_assistant/search_cache.py | Step 3.4 bounded in-memory reuse of recent answers, off by default |
| Scripts/cache_bench.py | Step 3.4 HTTP benchmark: search cache off against on, with a scripted Claude |
| Scripts/e2e_bench.py, Scripts/android_journey.py | Step 3.5 end-to-end benchmark, trace join and phone script |
| tests/scripted_service.py, mobile/scripts/adapter-driver.mjs | The real server with a scripted Claude, and the app's search code under Node |
| Scripts/render_build_retrieval.sh | Opt-in Render build with the retrieval packages and the model |
| src/shopping_assistant/retrieval_au_bench.py | Step 3.2 branded benchmark: exact-variant Top-1, Hit@6, MRR@6, absent requests |
<<<<<<< HEAD
| data/ | Illustrative seed catalogue, the Coles starter batch, the reviewed search cache list and the fixed retrieval, routing and end-to-end benchmark cases |
=======
| .starfish-local/inputs/ | Illustrative seed catalogue, the Coles starter batch, the reviewed search cache list and the fixed retrieval, routing and end-to-end benchmark cases |
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
| migrations/, compose.yaml | Retrieval schema and the local PostgreSQL + pgvector database |
| requirements-retrieval.txt | Optional pinned retrieval dependencies (Render's default build leaves them out) |
| docs/ | Step 3.1 through 3.5 results and setup |
| prompts/ | Runtime system prompt sent to the model |
| schemas/ | Request, model-output and public-response contracts |
| examples/ | Mock request/output and sample envelopes |
| tests/ | Offline tests (network blocked; the server test allows loopback only); `test_retrieval_db.py`, `test_retrieval_au_db.py` and `test_routing_db.py` are opt-in locally and run in CI's `database` job |
| mobile/App.tsx | List and search views |
| mobile/src/ | Demo catalogue, search adapter, answer checks, opt-in timing, list rules and storage |
| mobile/__tests__/ | Jest tests, including the acceptance journey through the UI |
| mobile/app.json, mobile/eas.json | App identity and build profiles |
| mobile/app.config.js | Fails a live build without a valid HTTPS origin |
