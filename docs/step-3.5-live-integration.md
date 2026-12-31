# Step 3.5 · From the Search tap to the saved list

**23 December 2026 · Recommendation: build a new `preview-live-timing` APK, then run the six-search trial below. Keep the
search cache and catalogue retrieval off until that trial has passed.**

| Question | Answer |
| --- | --- |
| How long from Search to a product you can tap, on your phone? | **Not measured.** This PC has no `adb`, no emulator and no attached phone. The app now records it, and the commands are below |
| Does the right pack reach the list and survive a restart? | It did not always. It does now in the app's own UI tests. Not checked on a phone |
| Where does the time go? | Known here only for a scripted Claude: with a 500 ms stand-in, about 99% of the wait was that call |
| Which setting helps? | `STARFISH_SEARCH_CACHE_MODE=model`, and only for one of 51 listed requests repeated within 60 s |
| Is anything deployed, paid for or switched on? | No. Every Claude in this report is a stand-in |

Starting point: `main` at `898be3d378766085d386568e82ecd6ee4b240ca0`, with nothing merged after it. Tested commit: `5851138f3fcaa4017a2ce7e702d0830ef28c37cc`.

## What was wrong, and what the app does now

The new tests were also run against the original app code. Each problem below was reproduced there and is gone now.

| Found in the merged app | Now |
| --- | --- |
| Live "Full cream milk, 1 L" was saved as "2 L", from the demo catalogue | The server's description, with its pack and cautions, is what is shown and saved. The demo catalogue only lends the tile colour |
| Weet-Bix 575 g and 1.2 kg became one row | A different description under the same name asks: **Keep what I have** or **Add as well**. An identical open item is never added twice. A picked item can be bought again |
| Going Back while the tester code was being read still sent the search | A cancelled search is never sent. After it has been sent, cancelling only stops the app from waiting |
| An answer with the wrong version, source or count was accepted | The whole answer is checked first. One bad row rejects it as an error. Partial lists are never shown |
| `request_id` and `product_source` were discarded | Kept for measurement. Never shown or saved on the list |

Four more problems turned up on the way and are fixed:

- If the saved list could not be read, the app treated it as empty and then overwrote it. It now says so, changes nothing and offers **Try again**.
- A failed save was silent. It is now shown, with **Try again**.
- Two saves could finish in the wrong order. They now run one after another.
- A connection lost while the answer was arriving was reported as an odd answer that could not be retried. It is now a retryable error.

Claude can word the same pack differently on two days. The app will then ask, because guessing a pack from a sentence could merge
two real ones.

## Results

### The 14-search control, retrieval off

The app's real `createSearch` ran under Node and sent real HTTP to the real server handler on this PC. Each of five rounds used a
new server process, and the two arms took turns to go first. This is **not** phone performance: there is no screen, no phone
storage and no network in it.

| Five rounds, 70 searches per arm | A, cache off | B, `model` |
| --- | ---: | ---: |
| Claude calls | 70 | 55 |
| Stored answers used | 0 | 15 |
| Listed request, first time | 0 | 15 |
| Not on the list, always a call | 0 | 40 |
| Answers with a wrong product or pack | 0 | 0 |
| Attempts matched to exactly one server trace | 70 | 70 |

Both delays gave these same counts. All four example chips are off the reviewed list, so the cache never helps them.

| Search to checked rows, warm, median / p95 | A | B |
| --- | ---: | ---: |
| Claude stand-in answers at once, all searches | 5.0 / 7.9 ms | 5.0 / 7.9 ms |
| Stand-in waits 500 ms, Claude calls | 504.7 / 508.1 ms | 504.6 / 507.8 ms |
| Stand-in waits 500 ms, stored answers (15, exploratory) | none | 4.4 / 6.0 ms |

With the 500 ms wait, each eligible repeat was 500 to 503 ms faster in every round, and the whole 14-search control was 1.50 to 1.54
seconds faster. That is three avoided waits and nothing more. The other 11 searches gained nothing. With an instant stand-in the
cache saved no time at all: between 1.8 ms slower and 1.2 ms faster per repeat.

The first search of a new server process took 52 to 78 ms with the instant stand-in and is not in the warm rows. A real first search
on Render also includes waking the server, which nothing here measures.

The eight extra requests (Weet-Bix packs and exclusions, `Tim Tams without caramel`, printer paper and a repeated allergy request)
gave 40 searches per arm. All were correct, and all were Claude calls. The allergy request was never stored.

### Added server time

`Scripts/cache_bench.py`, retrieval off, unique requests only, with a Claude stand-in that answers at once.

| 500 unique requests per arm | Cache off | `model` |
| --- | ---: | ---: |
| p95 server time | 5.41 ms | 5.05 ms |
| Peak memory | 85.9 MB | 86.0 MB |

Added p95 was −0.36 ms, with a 95% interval of −0.98 to 0.19 ms. The whole interval is under the 5 ms limit. It does not show that
the cache makes a unique search faster.

| 200 searches | Repeats scheduled | Of those, eligible | Hits | Claude calls, off → `model` |
| --- | ---: | ---: | ---: | ---: |
| No repeats | 0 | 0 | 0 | 200 → 200 |
| 25% repeated | 50 | 22 | 22 | 200 → 178 |
| 50% repeated | 100 | 43 | 43 | 200 → 157 |
| 50% repeated, mostly free-form | 100 | 17 | 17 | 200 → 183 |
| 90% repeated | 180 | 101 | 101 | 200 → 99 |

Eight identical searches at once, five times, made 5 calls. 27 searches shared a call that was still running and 8 used the stored
answer. These mixes are invented. They do not say how often real shoppers repeat a search.

### With the catalogue

One warmed process on this PC, disposable PostgreSQL 18 with snapshot S0 and the pinned model, a stand-in that answers at once,
and empty result caches before each of five rounds. The default 500 ms catalogue budget applied.

| Five rounds, 70 searches per arm | C, `serve` | D, `serve` + `both` | E, `shadow` + `both` |
| --- | ---: | ---: | ---: |
| Claude calls | 60 | 50 | 70 |
| Stored Claude answers used | 0 | 10 | 0 |
| Stored catalogue answers used | 0 | 5 | 0 |
| Full catalogue searches | 70 | 65 | 70 |
| Catalogue unavailable or over budget | 0 | 0 | 0 |
| Wrong answers | 0 | 0 | 0 |
| Search to checked rows, median / p95 | 31.5 / 106.5 ms | 34.1 / 117.5 ms | 32.9 / 98.8 ms |
| Catalogue time on the server, median / p95 | 24.2 / 35.2 ms | 27.1 / 41.9 ms | 26.0 / 53.6 ms |

- `Tim Tam Double Coat 200g` came from the catalogue in C and D, so its repeat saved a catalogue search and **no** Claude call.
- D made 10 fewer calls than C. It was not faster here, because the stand-in answers at once and a stored Claude answer still waits
  for the catalogue search before it. Over the whole 14-search control, D was between 65 ms slower and 94 ms faster per round.
- The five Weet-Bix and Tim Tam requests returned exactly the products and packs that the repository's labels expect. In `serve`,
  `printer paper` lost the paper towel that the stand-in had added. With retrieval off or in `shadow` it stayed, as designed.
- The slowest searches spent up to 112 ms outside the server's own total. The cause was not found. The p95 row includes it.
- These are times on a PC with 8 GB of memory. Step 3.4 found catalogue serving too slow on the small hosted plan, and nothing here
  changes that.

### Payload size

A search request was 27 to 61 bytes and an answer 473 to 610 bytes of JSON for the scripted answers of one or two products. Real
answers with six products are larger. HTTP headers and encryption are not counted.

## Release gates

These were fixed in the brief before anything was measured.

| Gate | Result | Evidence |
| --- | --- | --- |
| No wrong replay, wrong saved pack, stale screen, skipped access check or extra call | **Pass** off the phone | The control, `tests/test_e2e.py`, `mobile/__tests__/` |
| Exactly one trace for every delivered answer | **Pass** off the phone | 690 of 690 searches: 360 in A and B, 330 in C, D and E |
| At most 5 ms added p95 server time | **Pass**, −0.36 ms (−0.98 to 0.19) | `cache_bench.py` above |
| At most 50 ms added p95 from tap to usable on a device | **Not measured** | Needs a phone |
| Exact A/B counts | **Pass** | 70 and 55 calls |
| Faster eligible repeats with a realistic delay | **Pass** off the phone | Table above |
| Fake, adapter, phone and hosted results kept apart | **Pass** | Every report names its layer |

The missing runs are the phone, the hosted server and real Claude. They are unverified, not failed.

## How a search is timed

Timing is off unless the build sets `EXPO_PUBLIC_STARFISH_TIMING` to a name for the build. Only the new `preview-live-timing`
profile does. Each stage is then one line in the phone's own log, at most 2,000 per launch. It holds fixed words, numbers, the
build name, an attempt number, a random name for that launch and the server's request ID. It never holds a query, product, list,
code or device ID, and nothing is sent anywhere.

| Stage | Meaning |
| --- | --- |
| `submit` | The accepted tap, before the tester code is read. A second tap on a running search is not a new attempt |
| `dispatch` | Just before the request is sent |
| `response` | The app's network code has the status line and headers. In this Expo version the body may still be arriving |
| `decoded` | The body has been read and parsed. The two are timed together |
| `mapped` | Every contract check has passed and the rows are ready |
| `usable` | The first product row was laid out and one frame followed. **This is an estimate** and does not prove that pixels were shown |
| `terminal` | The same, for an empty, code-required or error screen |
| `pick`, `list_visible`, `save_complete` | The deliberate choice, its row on the list, and storage confirming the save |
| `cancelled`, `superseded`, `backgrounded` | Why an attempt has no usable result |

The join uses the request ID only. From each matched pair it works out the parts, and only then takes medians:

- **Unattributed time** is dispatch to decoded, minus the server's own total. It mixes the network, hosting, scheduling and
  decoding, and the two clocks are never compared directly.
- On Windows, the server's clock moves in steps of about 16 ms. Small server times read as 0 or 16, and some unattributed times
  come out negative. The report counts them instead of hiding them. Linux has no such steps.
- `cold_start` marks only the first request to a server process. Those searches are listed apart from the warm ones.
- A group of fewer than 20 is marked `exploratory`. Its p95 is little more than its slowest sample.
- `http_write_ok` means that the server wrote its answer, not that the phone received it.

## Run it yourself

Off the phone. The first command needs `requirements.txt` and Node 22.18 or newer, and takes about two minutes. Raw output stays
in the ignored `.starfish-local/`. An existing output folder is refused, and any wrong answer, count or trace exits with 1.

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python Scripts/e2e_bench.py run --out .starfish-local/step-3.5/ab
.venv\Scripts\python Scripts/cache_bench.py --retrieval off --out .starfish-local/step-3.5/cache-off.json
# With the catalogue: the database from docs/step-3.4-search-cache.md, "Reproduce it locally"
$env:STARFISH_DATABASE_URL = Read-Host "postgresql://starfish:PASSWORD@127.0.0.1:5433/starfish_s0"
.venv\Scripts\python Scripts/e2e_bench.py run --arms CDE --delays 0 --target 127.0.0.1/starfish_s0 --out .starfish-local/step-3.5/cde
```

```bash
export PYTHONPATH=src
.venv/bin/python Scripts/e2e_bench.py run --out .starfish-local/step-3.5/ab
.venv/bin/python Scripts/cache_bench.py --retrieval off --out .starfish-local/step-3.5/cache-off.json
read -rsp "postgresql://starfish:PASSWORD@127.0.0.1:5433/starfish_s0: " STARFISH_DATABASE_URL; export STARFISH_DATABASE_URL
.venv/bin/python Scripts/e2e_bench.py run --arms CDE --delays 0 --target 127.0.0.1/starfish_s0 --out .starfish-local/step-3.5/cde
```

### On a phone, with the scripted server

**None of this section has been run.** The script's logic was tested against a simulated phone only. It needs Android
platform-tools (`adb`), a phone with USB debugging and Expo Go. The phone reaches this PC through the cable, so no Wi-Fi or mobile
data is involved. Plain HTTP works only in a development build. A release build refuses it, and that check has not been loosened.

Terminal 1, the server. Press Ctrl+C to stop it.

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python tests/scripted_service.py --arms B --port 8000 --traces .starfish-local/step-3.5/phone-server-B
```

Terminal 2, the app:

```powershell
adb reverse tcp:8000 tcp:8000
adb reverse tcp:8081 tcp:8081
cd mobile
$env:EXPO_PUBLIC_SEARCH_MODE = "live"; $env:EXPO_PUBLIC_API_BASE_URL = "http://127.0.0.1:8000"; $env:EXPO_PUBLIC_STARFISH_TIMING = "dev-usb"
npx expo start --localhost
```

Terminal 3, the journey and the join. The list must be empty. The script stops on a list that is not.

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python Scripts/android_journey.py --arm B --network usb --package host.exp.exponent --url exp://127.0.0.1:8081 --searches milk milk "Milk for my coffee" --out .starfish-local/step-3.5/phone-B
.venv\Scripts\python Scripts/e2e_bench.py join --controlled --client .starfish-local/step-3.5/phone-B/client.jsonl --server .starfish-local/step-3.5/phone-server-B/B-server.jsonl --out .starfish-local/step-3.5/phone-B/joined.json
adb reverse --remove-all
```

On Linux, use `export PYTHONPATH=src`, `.venv/bin/python` and `export EXPO_PUBLIC_…=…` with the same arguments. Repeat with
`--arms A` and `--arm A`, alternating five times, for a paired comparison. A development build is slower than a release build, so
these runs show that the journey is correct. They do not show how fast it is.

If you capture the log yourself, keep only the timing fields before sharing it:

```powershell
adb logcat -d -v raw -s ReactNativeJS:V | Out-File -Encoding utf8 .starfish-local/step-3.5/device.log
.venv\Scripts\python Scripts/e2e_bench.py export --log .starfish-local/step-3.5/device.log --out .starfish-local/step-3.5/client.jsonl
```

## The six-search live trial

This is the first run that can say how long **your** phone takes. It needs your approval at each marked step and makes **at most six
paid calls**. Every manual Retry counts. Send nothing else meanwhile: no health check, smoke test or warm-up before the first search,
because that search shows the cold start.

**Before**

1. **Approve** an EAS build of the tested commit: `npx eas-cli@latest build --platform android --profile preview-live-timing`. Check
   first that `EXPO_PUBLIC_API_BASE_URL` in the EAS `preview` environment is your real server's bare HTTPS origin.
2. Install it as a test app with an empty list. It shares its identity with your current APK, so it **replaces that app and keeps
   its list**. Use a spare phone, or empty the list first. Type the tester code on the phone.
3. In the Render dashboard, write down the deployed commit, plan, instance count (it must be 1) and the names and values of
   `STARFISH_RETRIEVAL_MODE` and `STARFISH_SEARCH_CACHE_MODE`. Both should be missing or `off`. Do not copy any secret.
4. Write down the phone model, Android version, network, and the version shown by `adb shell dumpsys package io.github.dhruv0901.starfish`.

**A, three searches, cache off.** **Approve** first.

5. Run this. It searches three times, saves one product, restarts the app and checks it.

   ```powershell
   .venv\Scripts\python Scripts/android_journey.py --network wifi --searches milk milk "Milk for my coffee" --out .starfish-local/step-3.5/live-A
   ```

6. Save the service's log text as `render-A.log` and join it. This sends nothing.

   ```powershell
   .venv\Scripts\python Scripts/e2e_bench.py join --client .starfish-local/step-3.5/live-A/client.jsonl --server render-A.log --out .starfish-local/step-3.5/live-A/joined.json
   ```

   Expect three matched traces, each with `cache_status` `disabled` and `attempt_count` 1. Look at the products yourself: do they
   fit, and is the saved pack the one you tapped?

**B, three searches, `model`.** **Approve** the setting change first.

7. Set `STARFISH_SEARCH_CACHE_MODE` to `model`, keep retrieval `off`, choose **Save and deploy**, and wait until the start-up line says
   `search cache model`. Empty the test list.
8. Repeat steps 5 and 6 with `live-B` and `render-B.log`. The two `milk` searches must be less than 60 seconds apart. Expect:

   | Search | `cache_status` | `attempt_count` |
   | --- | --- | ---: |
   | `milk` | `miss` | 1 |
   | `milk` again | `hit`, with a new request ID and the same products | 0 |
   | `Milk for my coffee` | `bypass`, reason `ineligible` | 1 |

   A first `milk` that is already a `hit` means someone else searched for it within the minute. Two misses can mean two instances.
   Write either down. Do not send another search to fix it.

**Stop at once** on unexpected spend, a refused code, an answer to a different search, or doubt about what is deployed.

Six searches show that the path works. They cannot show how much faster it is. For that, let testers use the app normally until there
are about 50 searches, and report how many have matched timings and how many were eligible repeats. Do not make up traffic.

`provider_mode: live` does not prove a Claude call or a cache hit. Only the trace does.

## Undo it

| Goal | Do this |
| --- | --- |
| Turn the cache off | Set `STARFISH_SEARCH_CACHE_MODE=off` or delete it, then **Save and deploy** on every instance. The next approved search must show `"cache_status": "disabled"` |
| Restore the server settings | Put back the values from step 3. Leave migration 004 in place |
| Go back to the old app | Install the previous APK **over** the new one. Do not uninstall, which deletes the list. The storage format is unchanged, so the old app reads lists saved by the new one. Android refuses this if the old version code is lower. Both are 2 today |
| Undo the code | Revert the commits of this step. No database, server or API change is involved |

If the old app opens a list with two packs of one product, it shows both rows and keeps them.

## Your installed APK

- **Without a new build,** your current live APK can only benefit from the server's cache setting, if it was built with that server's
  origin. The repository says 0.2.6 (2), but that does not show what is on your phone. Step 4 does.
- **With a new build,** you get every fix in the first table and the timing. The wrong-pack problem affects any live APK built before
  this step.
- **Still off:** search cache, catalogue retrieval, timing in every other profile.
- **Needs your approval:** the EAS build, the setting change, up to six paid searches, and pushing or merging this branch.

## Checks

Run on this PC on the tested commit unless a row says otherwise. The Python and mobile checks used a copy of the commit on a faster
drive.

| Check | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Offline Python suite | 570 | 0 | 63 database tests, run in the next row |
| Database tests, disposable PostgreSQL 18 with pgvector | 63 | 0 | 0 |
| `npm test`, 6 suites | 89 | 0 | 0 |
| `npm run typecheck`, `npm run export:check` | 2 | 0 | 0 |
| `npm ci`, on `a2a0745`; nothing under `mobile/` changed after it | 1 | 0 | 0 |
| `e2e_bench.py`, arms C, D and E | 330 searches | 0 | 0 |
| `e2e_bench.py`, arms A and B, on `8b391dd` | 360 searches | 0 | 0 |
| `cache_bench.py --retrieval off`, on `a2a0745` | all | 0 | 0 |
| The new mobile tests against the **original** app | 38 | 39 | 0 |
| Phone, emulator, Render, real Claude, GitHub Actions | 0 | 0 | **all, not run** |

The commits after `8b391dd` and `a2a0745` changed no server or app code. The last one only added the catalogue's expected answers for
<<<<<<< HEAD
C and D, after the first C/D/E run failed for lack of them. They were taken from `data/routing-cases.jsonl`,
`data/au-regressions.jsonl` and `data/au-listings.toml`, not from the server's output. Some of the 39 failures against the original
=======
C and D, after the first C/D/E run failed for lack of them. They were taken from `.starfish-local/inputs/routing-cases.jsonl`,
`.starfish-local/inputs/au-regressions.jsonl` and `.starfish-local/inputs/au-listings.toml`, not from the server's output. Some of the 39 failures against the original
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
app only reflect fields it never had.

| Failure | Caught by |
| --- | --- |
| Wrong pack shown, saved or restored | `the pack on the result row…`, `another pack of a listed product…`, the control's exact comparison |
| A cancelled or older search reaches the screen | `Back while the tester code…`, `a newer search wins…`, `a superseded search…` |
| A cancelled search counted as free | `test_cancelling_before_dispatch…`: three abandoned or finished searches, three Claude calls |
| A saved list lost | `a list that cannot be opened…`, `a failed save is shown…`, `a slow early write…` |
| The report hides a missing or doubled trace, an error counted as a hit, or a late cancelled answer | `test_the_join_rejects_a_broken_measurement` and the test after it |
| Expiry, restart, correction, rollback and late results in the cache | Step 3.4's `tests/test_search_cache.py` and `tests/test_search_cache_db.py`, rerun here |
| A real Claude call from the scripted path | `test_the_service_cannot_reach_claude` |

## Limits

- Nothing here was measured on a phone, over Wi-Fi or mobile data, on Render, or against real Claude. No claim about cost or typical
  repeat rates is possible.
- The `usable` estimate needs checking against `android_journey.py`, which looks at the screen about once a second, or a frame trace.
- Cancelling does not stop Claude. The server finishes the call, and it is billed.
- The timing code itself costs a little: up to one log line per stage. That cost was not measured on a phone.
- The rows of a list saved wrongly by an older build are not corrected. The app cannot know which pack was meant.
