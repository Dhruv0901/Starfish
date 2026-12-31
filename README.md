<div align="center">

# Starfish

**Describe it. Find it. Add it.**

A shopping list app for when you know what a product is for, but not what it's called.
<<<<<<< HEAD

[![Tests](https://github.com/Dhruv0901/Starfish/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Dhruv0901/Starfish/actions/workflows/tests.yml)
![Android](https://img.shields.io/badge/Android-3DDC84?logo=android&logoColor=white)
![React Native](https://img.shields.io/badge/React%20Native-Expo%2058-20232A?logo=react&logoColor=61DAFB)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Claude](https://img.shields.io/badge/Claude-Haiku%205.5-D97757?logo=claude&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)

<img src="assets/describe-it.jpg" width="100%" alt="Searching Starfish for 'cheese that keeps its shape in a curry' returns five cheeses, including Amul Paneer">

</div>

<table>
<tr>
<td width="50%"><img src="assets/any-language.jpg" alt="The same description in Spanish and in Chinese both find Vegemite Less Salt"></td>
<td width="50%"><img src="assets/shopping-list.jpg" alt="A Starfish shopping list with two items picked and two to get"></td>
</tr>
<tr>
<td><b>Use your own words.</b> Descriptions in Spanish and Chinese both found reduced-salt Vegemite.</td>
<td><b>One tap to add.</b> The list is saved on your phone, with no account.</td>
</tr>
</table>

```mermaid
flowchart LR
    A[Describe it] --> B[Starfish API]
    B --> C[Claude suggests<br/>up to 6 products]
    C --> D[Answer checked<br/>against a schema]
    D --> E[Tap to add<br/>to your list]
```

<details>
<summary><b>Run the app</b></summary>
<br>

The demo search is bundled with the app, so it needs no server and no API key.

```powershell
cd mobile
npm ci
npx expo start
```

</details>

<details>
<summary><b>Run the API</b></summary>
<br>

Mock mode is free and answers only the example request.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
.venv\Scripts\python -m shopping_assistant --request examples/request.json --mode mock
=======

[![Tests](https://github.com/Dhruv0901/Starfish/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Dhruv0901/Starfish/actions/workflows/tests.yml)
![Android](https://img.shields.io/badge/Android-3DDC84?logo=android&logoColor=white)
![React Native](https://img.shields.io/badge/React%20Native-Expo%2058-20232A?logo=react&logoColor=61DAFB)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Claude](https://img.shields.io/badge/Claude-Haiku%205.5-D97757?logo=claude&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)

<img src="assets/describe-it.jpg" width="100%" alt="Searching Starfish for 'cheese that keeps its shape in a curry' returns five cheeses, including Amul Paneer">

</div>

<table>
<tr>
<td width="50%"><img src="assets/any-language.jpg" alt="The same description in Spanish and in Chinese both find Vegemite Less Salt"></td>
<td width="50%"><img src="assets/shopping-list.jpg" alt="A Starfish shopping list with two items picked and two to get"></td>
</tr>
<tr>
<td><b>Use your own words.</b> Descriptions in Spanish and Chinese both found reduced-salt Vegemite.</td>
<td><b>One tap to add.</b> The list is saved on your phone, with no account.</td>
</tr>
</table>

```mermaid
flowchart LR
    A[Describe it] --> B[Starfish API]
    B --> C[Claude suggests<br/>up to 6 products]
    C --> D[Answer checked<br/>against a schema]
    D --> E[Tap to add<br/>to your list]
```

<details>
<summary><b>Run the app</b></summary>
<br>

The demo search is bundled with the app, so it needs no server and no API key.

```powershell
cd mobile
npm ci
npx expo start
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
```

For live answers from Claude, deployment and Android builds, see the [setup guide](docs/setup.md).

</details>

<<<<<<< HEAD
<details>
<summary><b>Results</b></summary>
<br>

Measured on a PC with test requests, not with real shoppers. The catalogue and the cache are optional and off by default.

| What was tested | Result |
|:--|:--|
| [Catalogue search](docs/step-3.1-retrieval.md), 40 descriptions | Right product in the top 6 for **38 of 40** |
| [Branded search](docs/step-3.2.1-retrieval.md), 96 new requests | **83 of 96** passed. The other 13 returned nothing |
| [Answering without Claude](docs/step-3.3-routing.md), 173 requests | **50 of 84** answerable requests, **0** wrong answers |
| [Search cache](docs/step-3.4-search-cache.md), 200 searches, half repeated | Claude calls cut from 200 to **157**, **0** wrong answers |

Search time on a real phone has [not been measured yet](docs/step-3.5-live-integration.md).

</details>

<details>
<summary><b>What's in the repo</b></summary>
<br>

| Folder | What it is |
|:--|:--|
| `mobile/` | The Android app |
| `src/shopping_assistant/` | The API, answer checks, catalogue search and cache |
| `prompts/`, `schemas/` | What Claude is told, and the shape its answers must have |
| `data/`, `migrations/` | The product catalogue, test requests and database setup |
| `docs/` | The setup guide and a report for each step |
| `tests/` | API and search tests. The app's own are in `mobile/__tests__/` |

</details>

<details>
<summary><b>Limits</b></summary>
<br>

- Claude writes the suggestions and nobody verifies them. Check the label, especially for allergies.
- There are no prices, stock levels or store data.
- Starfish is Android only for now and is not on Google Play yet.
- The pictures above are rebuilt from the app's code, not photographed on a phone. The search results in them are real answers from Claude, and the other list items are samples.

</details>
=======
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

## Private inputs

The API runs with retrieval and caching off by default. A normal checkout supports that
configuration without any private files. For local seeding, benchmarks, model caching and the
full test suite, put the private input bundle in `.starfish-local/inputs/` (ignored by Git).
Keep a separate backup outside the checkout. The bundle contains:

- `catalogue.toml` and `au-listings.toml` for seeding and imports
- `search-cache-policy.toml` for reviewed model cache prompts
- `retrieval-benchmark.toml`, `au-benchmark.toml`, `au-regressions.jsonl`,
  `routing-cases.jsonl` and `e2e-cases.toml` for evaluation

Without the bundle, pytest reports skips for tests that need it. A partial test bundle fails
validation. Public CI uses synthetic rows for database checks. Run the full suite locally
with the bundle before changing retrieval, routing or cache behaviour.

## Local retrieval (Step 3.1)

<details>
<summary><b>Run the API</b></summary>
<br>

Needs Docker Desktop running and about 1 GB for the optional packages. The first seed downloads the
model (about 90 MB) into `~/.cache/huggingface`; later runs load it from there without the network. From
a checkout with the private inputs, in PowerShell at the repo root:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
.venv\Scripts\python -m shopping_assistant --request examples/request.json --mode mock
```

For live answers from Claude, deployment and Android builds, see the [setup guide](docs/setup.md).

</details>

<details>
<summary><b>Results</b></summary>
<br>

Measured on a PC with test requests, not with real shoppers. The catalogue and the cache are optional and off by default.

| What was tested | Result |
|:--|:--|
| [Catalogue search](docs/step-3.1-retrieval.md), 40 descriptions | Right product in the top 6 for **38 of 40** |
| [Branded search](docs/step-3.2.1-retrieval.md), 96 new requests | **83 of 96** passed. The other 13 returned nothing |
| [Answering without Claude](docs/step-3.3-routing.md), 173 requests | **50 of 84** answerable requests, **0** wrong answers |
| [Search cache](docs/step-3.4-search-cache.md), 200 searches, half repeated | Claude calls cut from 200 to **157**, **0** wrong answers |

Search time on a real phone has [not been measured yet](docs/step-3.5-live-integration.md).

</details>

<details>
<summary><b>What's in the repo</b></summary>
<br>

| Folder | What it is |
|:--|:--|
| `mobile/` | The Android app |
| `src/shopping_assistant/` | The API, answer checks, catalogue search and cache |
| `prompts/`, `schemas/` | What Claude is told, and the shape its answers must have |
| `.starfish-local/inputs/`, `migrations/` | The product catalogue, test requests and database setup |
| `docs/` | The setup guide and a report for each step |
| `tests/` | API and search tests. The app's own are in `mobile/__tests__/` |

</details>

<details>
<summary><b>Limits</b></summary>
<br>

- Claude writes the suggestions and nobody verifies them. Check the label, especially for allergies.
- There are no prices, stock levels or store data.
- Starfish is Android only for now and is not on Google Play yet.
- The pictures above are rebuilt from the app's code, not photographed on a phone. The search results in them are real answers from Claude, and the other list items are samples.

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
| migrations/, compose.yaml | Retrieval schema and the local PostgreSQL + pgvector database |
| requirements-retrieval.txt | Optional pinned retrieval dependencies (Render's default build leaves them out) |
| docs/ | Step 3.1 through 3.5 results and setup |
| prompts/ | Runtime system prompt sent to the model |
| schemas/ | Request, model-output and public-response contracts |
| examples/ | Mock request/output and sample envelopes |
| tests/ | Offline tests with loopback only. The database job runs synthetic retrieval checks. The full database suite also needs private inputs. |
| mobile/App.tsx | List and search views |
| mobile/src/ | Demo catalogue, search adapter, answer checks, opt-in timing, list rules and storage |
| mobile/__tests__/ | Jest tests, including the acceptance journey through the UI |
| mobile/app.json, mobile/eas.json | App identity and build profiles |
| mobile/app.config.js | Fails a live build without a valid HTTPS origin |
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
