# Special step · People score real answers, after the shopper has them

**31 December 2026 · Built and tested on one PC with invented searches. Nothing is deployed, and collection is off by default.**

| Question | Answer |
| --- | --- |
| Can I see what Starfish answered and score it? | Yes. A search appeared on the private site 0.6 to 1.3 seconds after the shopper had the answer |
| Does it change the search? | No. Same answers, statuses, traces and Claude calls with it off, on metadata only, or fully on |
| What does it cost each search? | 1.6 to 3.7 ms at the current limit of 30 searches a minute. Under artificial overload it costs more: see [Performance](#performance) |
| Whose text is kept? | Only that of people who turn on **Share searches to improve Starfish**. For 14 days at most |
| Can I switch it all off? | Yes, in one step, while people keep searching. See [Switching off](#switching-off) |
| Is it ready for real shoppers? | **Not yet.** See [Before real shoppers](#before-real-shoppers) |

![The monitor](human-evaluation/monitor.png)

![Scoring a case](human-evaluation/review.png)

Reviewers should read the [reviewer guide](reviewer-guide.md).

## How it works

```
phone ──► Starfish API ──► answer to the phone                     (never waits for anything below)
              │ finished answer, redacted, into a small queue in memory
              ▼ one background thread, one connection
        evals_inbox ──► worker ──► events, text with an expiry date, cases ──► private review site
        (PostgreSQL database of its own)
```

- **The API** (`src/shopping_assistant/evaluation/`) copies the finished answer, removes personal details and queues it. If the queue is full or
  the database is down, the copy is dropped and counted. The search is unaffected. A crash loses what was queued.
- **The worker** (`python review/manage.py eval_worker`) files events, looks for likely mistakes, draws the random sample, frees abandoned claims and deletes
  expired text. It must run whenever data exists, because it does the deleting. Several can run at once.
- **The review site** (`review/`) is a separate Django app with its own accounts. It cannot reach the API, has no Anthropic key, and works without a catalogue.

### Who can do what

| | Sees totals | Reads shopper text | Scores | Settles, corrects, approves tests | Switches, accounts |
| --- | --- | --- | --- | --- | --- |
| Analyst | ✓ | | | | |
| Reviewer | ✓ | only the case they hold | ✓ | | |
| Lead | ✓ | ✓ | | ✓ | |
| Operator | ✓ | | | | ✓ |

One person can hold several roles. Even then, earlier votes stay hidden until a case is finished, and nobody settles a disagreement they voted in.

| Database user | May |
| --- | --- |
| ingest (the API) | add rows to two inbox tables and read one on/off switch. It cannot read anything back |
| web (the site) | read, and write reviews and settings. It cannot delete events |
| worker | read and write everything. It cannot change the schema |
| owner | run migrations. Used by a person, not by a service |

### What is stored

| Table | Holds | Kept |
| --- | --- | --- |
| `evals_inbox` | captured searches the worker has not filed yet | seconds. One that fails is tried again for up to 90 days, and its text still goes on its own expiry date |
| `evals_event` | one row per search: time, status, source, cache, timings, versions. No text | 90 days |
| `evals_payload` | redacted request and answer, for people who share | up to 14 days |
| `evals_window`, `evals_membership` | each UTC day's sample, and why each search was chosen | with the event |
| `evals_case`, `evals_assignment`, `evals_review`, `evals_label`, `evals_resolution` | the queue, every vote, and the one outcome that counts. Corrections add a new outcome and keep the old one | with the event. Notes 14 days at most |
| `evals_rollup` | daily totals, made final just before the day's first event is deleted | not deleted |
| `evals_tombstone` | IDs of deleted searches, so a late copy is refused | as long as an event could be |
| `evals_audit` | who did what to which ID. Never text | 365 days |

Never captured: tester codes, headers, IP or device details, shopping lists, Claude's raw output, system prompts and error text.
Emails, phone numbers, addresses, card and ID numbers, birth dates, passwords, links and names after phrases like "my name is" are replaced with a label such as `[email]`. A request
that mentions someone's health condition is dropped whole. The rules are pattern matching. **They will miss some personal details**, which is why
sharing is a choice and why there is a **Hide: personal details** button.

**Passwords and codes.** The sanitiser redacts recognised credentials with a clear end. A quoted value needs a matching closing quote on the same line.
If the quote is incomplete, mismatched or spans lines, the evaluation system keeps only metadata. The shopper still receives the original response.
An ordinary shopping list can span multiple lines. A complete quoted credential on one line can also be followed by a separate grocery item.
The existing checks for repeated values in the answer still apply. Labels are recognised in English and in Hinglish that uses the English word.

New snapshots use `sanitiser-v3`. Older snapshots are unchanged. Version 1 could retain alphabetic credentials and version 2 could retain part of a multiline
quoted credential. If either captured real traffic, use `sanitiser_version` in `evals_payload.body` to identify affected versions without printing shopper text.
Follow the existing restricted access and deletion procedure for affected records.

## Run it on your PC

You need Python 3.12 and Docker. Everything here uses invented data and makes no Claude call.

**PowerShell**, from the repository folder. `STARFISH_DB_PASSWORD` is the one in your `.env` (see [setup](setup.md#local-retrieval-step-31)).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r review/requirements.txt
docker compose up -d --wait
docker compose exec db createdb -U starfish starfish_eval
$env:STARFISH_REVIEW_DATABASE_URL = "postgresql://starfish:YOUR_PASSWORD@127.0.0.1:5433/starfish_eval"
.venv\Scripts\python review/manage.py migrate
.venv\Scripts\python review/manage.py eval_admin user dana --roles lead reviewer operator --generate
.venv\Scripts\python review/manage.py eval_admin content on
.venv\Scripts\python review/manage.py seed_demo --events 200
```

Then one window for each process, with the same `$env:STARFISH_REVIEW_DATABASE_URL`:

```powershell
.venv\Scripts\python review/manage.py eval_worker
```

```powershell
.venv\Scripts\python review/manage.py runserver 8100
```

```powershell
$env:STARFISH_EVAL_MODE = "review"; $env:STARFISH_EVAL_INGEST_URL = $env:STARFISH_REVIEW_DATABASE_URL
.venv\Scripts\python tests/scripted_service.py --arms A --port 8000 --cases tests/fixtures/evaluation/cases.toml --traces traces/evaluation
```

**macOS or Linux**

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r review/requirements.txt
docker compose up -d --wait
docker compose exec db createdb -U starfish starfish_eval
export STARFISH_REVIEW_DATABASE_URL="postgresql://starfish:YOUR_PASSWORD@127.0.0.1:5433/starfish_eval"
python review/manage.py migrate
python review/manage.py eval_admin user dana --roles lead reviewer operator --generate
python review/manage.py eval_admin content on
python review/manage.py seed_demo --events 200
python review/manage.py eval_worker                  # window 2
python review/manage.py runserver 8100               # window 3
STARFISH_EVAL_MODE=review STARFISH_EVAL_INGEST_URL="$STARFISH_REVIEW_DATABASE_URL" \
  python tests/scripted_service.py --arms A --port 8000 --cases tests/fixtures/evaluation/cases.toml --traces traces/evaluation   # window 4
```

Open <http://127.0.0.1:8100>. The password was printed once by `--generate`. Without `--generate` the command asks for one.

### The six-step journey

1. Sign in. You have the lead and reviewer roles.
2. Search as a shopper who shares. The invented Claude puts a caramel variant first.

   ```powershell
   $h = @{ "X-Starfish-Tester-Code" = "tester-code"; "X-Starfish-Eval-Opt-In" = "v1" }
   Invoke-RestMethod http://127.0.0.1:8000/recommendations -Method Post -Headers $h -ContentType application/json -Body '{"prompt":"Tim Tam Double Coat 200 g, no caramel","top_n":6}'
   ```

   ```bash
   curl http://127.0.0.1:8000/recommendations -H 'X-Starfish-Tester-Code: tester-code' -H 'X-Starfish-Eval-Opt-In: v1' \
     -H 'Content-Type: application/json' -d '{"prompt":"Tim Tam Double Coat 200 g, no caramel","top_n":6}'
   ```

3. Open **Searches**. It is there within seconds, with the source, reuse and timings under **How this answer was produced**.
4. It was flagged by itself. Open **Review**, choose **Start the next case**, mark product 1 **Violated** with **Exclusion**, product 2 **Best valid result**, overall **Fail**,
   reason **Ignored an exclusion**, and submit. Submitting twice still makes one vote.
5. **Overview** now counts it once under targeted. Close the sampling day without waiting for midnight, then draft, approve and export a test from **Regression cases**:

   ```powershell
   .venv\Scripts\python review/manage.py eval_worker --once --clock ((Get-Date).ToUniversalTime().AddDays(1).ToString("s"))
   .venv\Scripts\python Scripts/eval_bench.py regressions tests/fixtures/evaluation
   ```

   ```bash
   python review/manage.py eval_worker --once --clock "$(python -c 'import datetime as d; print((d.datetime.now(d.UTC) + d.timedelta(1)).isoformat())')"
   python Scripts/eval_bench.py regressions tests/fixtures/evaluation
   ```

   Save the exported file in `tests/fixtures/evaluation/` to keep it.
6. Search again without the `X-Starfish-Eval-Opt-In` header. The row says **Not shared**, and the text is not in the database at all.

## Switching off

From gentlest to complete. Shopping carries on through every one of them.

| To stop | Do | Takes effect |
| --- | --- | --- |
| New shared text | **System → Turn off**, or `eval_admin content off` | At once in the database, which also discards text still waiting. Counts continue |
| Anyone reading stored text | **System → Suspend access**, or `eval_admin access off` | On the next page load |
| All collection | set `STARFISH_EVAL_MODE=off` on the API and restart it | At the restart |
| The site | stop the web process | At once |

Keep the worker running for as long as data remains, because it does the deleting. If an API process cannot read the switch, it stops taking text by itself within 30 seconds.

**Upgrading a database made before 1 January 2027** adds migrations `0002_inbox_retry` and `0003_rollup_final`. Stop the worker, run `python review/manage.py migrate` as the owner with the worker's own `STARFISH_REVIEW_EVENT_DAYS`,
then start the new worker and site. No row is removed. To go back, stop the worker, run `python review/manage.py migrate evals 0001_initial` with the new code, then start the earlier version. That drops only the added columns:
retry times, and the marks that made totals final, so the earlier version will shrink them again.

To roll back the code, set the mode to `off` and deploy the earlier version. The API does not need the evaluation database to start. Leave the database in place: no rollback needs it dropped.

## Running it day to day

| Task | Command (`python review/manage.py …`) |
| --- | --- |
| Add or change a person. `--roles` replaces all their roles | `eval_admin user NAME --roles reviewer --languages hi` |
| Remove a person's access and end their sessions | `eval_admin user NAME --disable` |
| Delete one search everywhere, by request ID | `eval_admin delete REQUEST_ID` |
| See what is due for deletion, then delete it now | `eval_admin purge --dry-run`, then `eval_admin purge` |
| Compare recorded searches with the API's own trace file, by day | `eval_admin compare traces/runs.jsonl` |
| One pass of the worker | `eval_worker --once` |

- **The worker or site stopped.** Start it again. Every step can be repeated safely, and claims come back to the queue when their 10 minutes end.
- **"Could not be processed yet" on the Overview.** The worker failed on those searches and tries them again after 5 seconds, then 10, and so on up to 15 minutes. Later searches are not held up. Nothing is
  thrown away except a row that breaks the event format, which **System → Recent actions** lists as `event_rejected`. A failure is listed once as `event_deferred` with the type of error and no text. Fix the cause and the rows clear by themselves.
  This is separate from **Lost**, which counts searches that never reached the database. Turning content off, deletion requests and expiry apply to waiting searches too.
- **"Data may be incomplete" on the Overview.** Read the sentence after it. It names the worker, the collector or the losses. `/healthz` on the site says the same for a monitor.
- **The database is down.** The API writes one `starfish_eval_health` line of counts a minute to its log. It retries for about a minute per batch, then drops and counts.
- **Someone's personal details got through.** Use **Hide: personal details**. The text disappears for everyone, and a lead decides under **Disagreements → Privacy holds** whether to delete it.
- **Totals of old days.** A day is counted once, just before its first search reaches 90 days, and that total never changes again. A later correction or a search that arrives after that is not added. If counting fails, nothing of that day is deleted
  and the worker tries again. A day marked **may be partial** had begun to expire before this rule existed. Its missing searches cannot be recovered.
- **Backups keep deleted text until they expire.** Keep them no longer than 14 days. After restoring one, before opening the site: turn access off, run
  `eval_admin delete` again for every search deleted since that backup (keep that list of IDs outside the database), run `eval_admin purge`, then turn access on.

## Configuration

Placeholders for every process are in [review/.env.example](../review/.env.example). A wrong value on the API turns collection off with a warning and never stops searches.
A wrong value on the site stops the site.

| The API | Default | Range |
| --- | --- | --- |
| `STARFISH_EVAL_MODE` | `off` | `off`, `metadata` (counts only), `review` (also text that people share) |
| `STARFISH_EVAL_INGEST_URL` | none | `postgresql://` address with the ingest user |
| `STARFISH_EVAL_ENVIRONMENT`, `STARFISH_EVAL_RELEASE` | `local`, Render's commit | up to 40 letters, digits, `.`, `-`, `_` |
| `STARFISH_EVAL_CAPTURE_RATE` | 1.0 | 0 to 1, of the searches that people share |
| `STARFISH_EVAL_TEXT_TTL_DAYS` | 14 | 1 to 14. Set the same on the worker |
| `STARFISH_EVAL_QUEUE_SIZE`, `STARFISH_EVAL_BATCH_SIZE` | 256, 32 | to 10,000 and 500. The queue also stops at 4 MB |
| `STARFISH_EVAL_POLICY_SECONDS` | 10 | 1 to 300, between reads of the text switch |

The consent version is `v1`. It lives in `NOTICES` in `evaluation/contract.py` and `NOTICE` in `mobile/src/sharing.ts`. Change both when the wording or the 14 days change: everyone is then asked again.

| The site and worker | Default | Range |
| --- | --- | --- |
| `STARFISH_REVIEW_DATABASE_URL` | none | the web or worker user's address |
| `STARFISH_REVIEW_ENVIRONMENT` | `local` | anything but `local` and `test` needs the five settings below |
| `STARFISH_REVIEW_SECRET_KEY` | local only | 50 or more characters |
| `STARFISH_REVIEW_ALLOWED_HOSTS`, `STARFISH_REVIEW_TRUSTED_ORIGINS` | local only | exact hosts, and `https://` origins |
| `STARFISH_REVIEW_GATEWAY` | none | `private-network` or `identity-proxy`: what restricts access and asks for MFA. The site cannot check that it is true |
| `STARFISH_REVIEW_DATABASE_SSLMODE` | `require` | outside local |
| `STARFISH_REVIEW_BEHIND_PROXY` | off | `1` when a proxy sets `X-Forwarded-Proto` |
| `STARFISH_EVAL_DAILY_BASELINE` | 18 | random-sample cases a day |
| `STARFISH_REVIEW_DAILY_TARGETED`, `_DAILY_SECOND`, `_DAILY_RESERVE`, `_DAILY_PER_RULE` | 6, 2, 4, 3 | likely mistakes, second ratings, kept for people's own flags, most from one rule |
| `STARFISH_REVIEW_DAILY_MINUTES`, `_SECONDS_EACH`, `_MAX_BACKLOG_DAYS` | 30, 60, 2 | a reviewer's day. A larger backlog cuts the next day's sample before it is drawn |
| `STARFISH_REVIEW_LEASE_MINUTES`, `_SESSION_MINUTES` | 10, 480 | 1 to 120, 5 to 1440 |
| `STARFISH_REVIEW_EVENT_DAYS`, `_AUDIT_DAYS` | 90, 365 | 14 to 400, 90 to 2000 |
| `STARFISH_REVIEW_GRACE_MINUTES`, `_STALE_SECONDS`, `_LOGIN_FAILURES`, `_TIME_ZONE` | 30, 120, 5, Australia/Sydney | |

## Rollout

Each stage waits for you. The threshold and owner columns are proposals, not decisions.

| Stage | Do | Go on when | Owner |
| --- | --- | --- | --- |
| 1. Staging | Create a database, three users and the services below. Use the scripted API only | The six steps work, and roles, deletion and the switches behave as described | operator |
| 2. Metadata only | `STARFISH_EVAL_MODE=metadata` on the API for 7 days | `eval_admin compare` shows under 1% missing each day, and search time has not moved | operator |
| 3. Shared text, private testers | Finish [Before real shoppers](#before-real-shoppers), ship the new app build, set `review`, then `content on` | Two weeks with no privacy incident open for more than a day, and 90% of the sample scored | lead |
| 4. More people | Raise the budgets only as fast as reviewers finish | Agreement above 80% over at least 30 pairs | lead |

Database users for stage 1, run by the owner. Run the last line again after every migration.

```sql
CREATE ROLE starfish_eval_ingest LOGIN PASSWORD '…';
CREATE ROLE starfish_eval_web LOGIN PASSWORD '…';
CREATE ROLE starfish_eval_worker LOGIN PASSWORD '…';
```

```bash
python review/manage.py eval_admin grants --ingest starfish_eval_ingest --web starfish_eval_web --worker starfish_eval_worker
```

On the API, add `-r requirements-evaluation.txt` to the install. [review/render.example.yaml](../review/render.example.yaml) shows the two extra Render services and the database. It is an example and was
not deployed. The site uses up to 4 connections, the worker 1 and each API process 1. The live `render.yaml` is unchanged.

Installed copies of the app keep working and only ever supply counts. Sharing needs a new build.

## The numbers

Definitions are written under each number on the Overview. The ideas behind them:

- **Quality comes only from the random sample.** After each UTC day closes, 18 shared searches are drawn by a fixed shuffle of their IDs, so rerunning picks the same ones. Likely mistakes go to a separate targeted list
  that never touches the pass rate, because it was chosen for looking wrong.
- **It describes people who share, not every shopper.** Small samples get a warning and an approximate 95% range.
- **Days sampled at different rates, or under different capture policies, are shown side by side and never combined.** All five quality figures then read **See daily samples**, and the table has a row for each UTC day and capture policy,
  with its own counts and interval. The rate compared is the one of the whole day, also when filters are set. A day with nothing selected reads **No data**, not zero. No combined estimate is offered.
- One person cannot disagree with themselves. With a single reviewer, agreement reads **Unavailable**.

## Performance

Measured on 31 December 2026: i5-9300H laptop, 8 GB RAM, Windows 11, Python 3.12.12, PostgreSQL 18 in Docker on the same machine. Invented data. This says nothing about public capacity.

**What collection adds to a search**, three matched rounds off and on, alternating. "Handler" is the whole time the server holds a request, including work after the answer has gone.

| Workload | Handler p95 off → on | Added p95 in each round | Searches per second off → on |
| --- | --- | --- | --- |
| Shipped limit of 30 a minute, Claude 100 ms | 104.7 → 107.4 ms | **3.0, 1.6, 3.7 ms** | 9.1 → 9.1 |
| No limit, instant Claude | 4.3 → 9.3 ms | 4.4, 4.8, **5.4 ms** | 167 → 143 |
| No limit, 8 clients, Claude 100 ms | 124.0 → 128.7 ms | 2.1, **5.8**, 4.5 ms | 67 → 70 |
| No limit, 8 clients, instant Claude (overload) | 172.9 → 241.2 ms | **96, 19, 70 ms** | 244 → 138 |

The target was under 5 ms. It is met at the shipped limit, missed by up to 0.8 ms in two single rounds without it, and missed badly in the overload. There the API's one busy core is the bottleneck: collection adds about 3 ms of CPU to each search,
mostly redaction, and the server turned connections away with collection off as well (904 off, 1,035 on). No event was lost in any round (3,735 of 3,735). The deepest queue was 32 of 2,000. The process used 99 MB.
Raw results, including p50 and p99: [capture-2026-12-31.json](human-evaluation/capture-2026-12-31.json).

**The database**, with 100,000 searches over 30 days, about 13,000 of them with text:

| Measured | Result | Target |
| --- | --- | --- |
| 12 reviewers racing through 600 cases, each submitting twice, while 1,180 searches arrived | 0 duplicate outcomes, 0 errors, 26 s | 0 |
| Taking a case, p95 · submitting, p95 | 249 ms · 416 ms | |
| First page of Searches, p95, with and without filters | 144 to 244 ms | 1 s |
| Older pages, p95 · Overview for 7 and 30 days, p95 | 218 ms · 235 and 549 ms | |
| Answer sent to visible in the database, 4 searches | 0.6 to 1.3 s | 15 s |

Query plans showed no slow step: the longest single query took 101 ms (the 30-day Overview, which reads every search in the period). It will grow with traffic. Past roughly a million searches in 90 days, move the older days to `evals_rollup`.

Repeat both on a throwaway database:

```powershell
.venv\Scripts\python Scripts/eval_bench.py capture --url $env:STARFISH_REVIEW_DATABASE_URL
.venv\Scripts\python review/manage.py seed_demo --events 100000 --days 30 --bulk
.venv\Scripts\python review/manage.py load_check --plans
```

## Tests

```powershell
$env:PYTHONPATH = "src"; .venv\Scripts\python -m pytest
.venv\Scripts\python review/manage.py test
```

The second command makes and drops its own `test_…` database beside the one in `STARFISH_REVIEW_DATABASE_URL`. The browser tests also need `pip install playwright==1.66.1` and Chrome or Edge, and are skipped without them.
GitHub runs both, in the `python` and `review` jobs.

Exported regression cases run offline against controlled answers. That proves the check works, and the `constraints` option also runs the live exclusion filter on them. It is **not** a measure of search quality, because no Claude is asked.

## Before real shoppers

- [ ] Someone responsible for privacy approves the wording in the app, a public privacy policy that matches it, and the Play data-safety answers. The wording here is a draft, not legal advice.
- [ ] A way for a person to ask for deletion. Searches carry no account, so today only a request ID can find one.
- [ ] Database region, encryption, and backups of 14 days or less confirmed with the host.
- [ ] A gateway with MFA in front of the site, and a check from outside that it cannot be reached.
- [ ] An alert when `/healthz` says the worker is stale, because expired text is then not being deleted.
- [ ] A second reviewer, and a reviewer for each language you expect.
- [ ] The sharing switch checked on a real phone with a screen reader. It has only been tested in Jest.

## Where this differs from the brief

- **A search can be flagged only while its text exists.** Failures and unshared searches appear in Searches but have no case, because there is nothing to score.
- **Leads use Searches. Reviewers do not.** That is how a second reviewer is kept from looking up the first vote.
- **The review form scrolls.** With two products it is about two laptop screens. The shopper's request is at the top.
- **Language is guessed from the script.** Hinglish and other Latin-script text shows as unknown until a reviewer corrects it.
- **No pooled estimate and no text export**, on purpose.
