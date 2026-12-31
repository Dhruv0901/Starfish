# Reproduce Australian retrieval

Run these commands at the repository root in PowerShell. The [evaluation report](step-3.2.1-retrieval.md) explains the snapshots. All paths under `.starfish-local` are private. Never force-add them. The public tests and S0 need only the repository files.

## Prepare a local instance

For a new checkout follow [Local retrieval in the setup guide](setup.md#local-retrieval-step-31) to create a Python 3.12 virtual environment, install the pinned requirements, set up a **new** development database and cache MiniLM. Keep existing credentials if already configured. The snapshot helper expects an explicit loopback address and `starfish_dev` in `STARFISH_DATABASE_URL`. It creates new databases and refuses to reuse or drop a database. Use a new `--run` label for repeats.

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
$env:PYTHONPATH = "src"
docker compose up -d --wait
git check-ignore .starfish-local/research/w1/known.json
& $python -m pytest -q
& $python Scripts/au_snapshot.py --snapshot s0 --run check
```

The helper seeds, validates and imports the selected data. It invokes `shopping_assistant.retrieval_au_bench` with the default five passes. Keep each snapshot isolated. Importing only the starter on a database containing the pilot leaves the extra rows there. The scorer checks all concept, brand and listing fields against the selected files and refuses a mismatch.

## Stage and inspect private data

The private delivery contains `.starfish-local/pilot/approved.toml`, its source and decision records, snapshot labels and the frozen synthetic queries. To regenerate the pilot directly from the supplied Markdown brief, put the original brief outside tracked files and run the following optional check. The parser reads the marked tables as data. It expects 41 supplied rows and six held leads.

```powershell
& $python -m shopping_assistant.retrieval_au_stage pilot --file ..\Starfish_Step_3_2_1_Claude_Code_Prompt.md --out .starfish-local/pilot-check
```

For an authorised retailer export, supply one UTF-8 JSON object per observed pack. Use `product_id`, `concept_id`, `brand`, `line`, `variant`, `title`, `pack`, `retailer`, `retailer_item_id`, `gtin`, `source_url`, `source_kind`, `observed_on`, `claims` and `review_state`. Preserve string IDs, ISO dates and null unknowns. Use `authorised_export` and `accepted` only after review. Optional fields include `display_name` and `aliases`. Every display token and label claim must be supported on each listing. Use a common supported display name to group multiple packs. A `rechecked_on` needs matching `recheck_evidence` with `retailer`, `item_id`, `title`, `pack` and `url`. Hold structural multipacks for manual review. Never flatten them to a single bottle.

```powershell
& $python -m shopping_assistant.retrieval_au_stage prepare --file .starfish-local/feed.jsonl --out .starfish-local/feed-review
& $python -m shopping_assistant.retrieval import-au --file .starfish-local/feed-review/approved.toml --dry-run
```

The last command reads the current migrated development database. Check the reported inserts, updates, duplicates and any conflict before running the same import without `--dry-run`. Conflicts or rejected retailer observations block the batch. Manufacturer observations remain separate. The real import repeats checks under the writer lock, preserves omitted rows, archives replaced observations and commits all writes together. The TOML importer treats a supplied file as reviewed evidence. It does no online verification.

## Compare engines

<<<<<<< HEAD
Use the current code for S0, S1 and S2. This release has no additional authorised retailer feed for S2, so it starts with exactly the same known listings and labels as S1. An expansion needs approved additional `--batch` files and corresponding `--labels` overrides frozen independently before any new search. Each JSONL label gives a query, acceptable and forbidden product IDs, optional exact ID, listing ID and allowed statuses. See `data/au-regressions.jsonl`. A repeated query in an extra file replaces its earlier expectation for that run.
=======
Use the current code for S0, S1 and S2. This release has no additional authorised retailer feed for S2, so it starts with exactly the same known listings and labels as S1. An expansion needs approved additional `--batch` files and corresponding `--labels` overrides frozen independently before any new search. Each JSONL label gives a query, acceptable and forbidden product IDs, optional exact ID, listing ID and allowed statuses. See `.starfish-local/inputs/au-regressions.jsonl`. A repeated query in an extra file replaces its earlier expectation for that run.
>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3

```powershell
$pilot = ".starfish-local/pilot/approved.toml"
$labels = ".starfish-local/s1-regressions.jsonl"
$blind = ".starfish-local/final-blind.jsonl"
& $python Scripts/au_snapshot.py --snapshot s1 --run check --batch $pilot --labels $labels --blind $blind
& $python Scripts/au_snapshot.py --snapshot s2 --run check --batch $pilot --labels $labels
```

For the old algorithm use a separate worktree and the same scorer. Create this worktree once. The commands use the current development connection settings, the historical code and a fresh database per run. The aggregation step keeps all failed examples in the ignored directory.

```powershell
git worktree add --detach ..\starfish-32 cce6f65610751b7656c17d55a88fb56f27ed2937
$originalPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Resolve-Path ..\starfish-32\src).Path
    & $python Scripts/au_snapshot.py --snapshot s0 --run old
    & $python Scripts/au_snapshot.py --snapshot s1 --run old --batch $pilot --labels $labels --blind $blind
} finally {
    $env:PYTHONPATH = $originalPath
}
& $python Scripts/au_compare.py --before old --after check --expansion check
```

To score a preconfigured, already seeded S1 instance directly, use the following command. For S0 omit all batch, label and blind options. For a like-for-like repeat of S2 omit `--blind` and change the snapshot and output names.

```powershell
& $python -m shopping_assistant.retrieval_au_bench --snapshot s1 --batch $pilot --labels $labels --blind $blind --passes 5 --out .starfish-local/rerun.json
& $python -m shopping_assistant.retrieval search "Tim Tams without caramel" --scope au --debug
& $python -m shopping_assistant.retrieval search "printer paper" --scope au --debug
& $python -m shopping_assistant.retrieval_bench --passes 5 --out .starfish-local/concepts-check.json
```

The opt-in tests recreate `starfish_test`, `starfish_test_au` and `starfish_test_upgrade`. Confirm this is your disposable local server first. Run them serially.

```powershell
$previous = $env:STARFISH_DB_TESTS
try {
    $env:STARFISH_DB_TESTS = "1"
    & $python -m pytest -q
} finally {
    $env:STARFISH_DB_TESTS = $previous
}
```

## Resume manufacturer discovery

Run the collector against the included five waves to recheck decisions and produce the manifest. Its input hashes, ownership lists, held decisions and worker summaries allow a stopped assignment to resume from its last complete row. The last command prepares the next queue without contacting any website.

```powershell
$waves = 1..5 | ForEach-Object { ".starfish-local/research/w$_" }
& $python -m shopping_assistant.retrieval_au_research @waves --batch $pilot --out .starfish-local/review-check
& $python Scripts/au_wave.py w6 --batch pilot/approved.toml --reviewed review-check/manufacturer-products.jsonl
```

1. Assign the four disjoint files in `research/w6` and `known.json` to separate workers. A owns fresh, chilled, bakery and meat, B pantry, C frozen, snacks and drinks, D household, care, baby and pets. Start new sources with up to 15 identities per worker and expand to 20–30 only after review. Share a permitted source centrally. Avoid repeated requests to inaccessible sources.
2. Each worker writes only its own `A.jsonl` and `A.summary.json` or equivalent. Use manufacturer evidence from official Australian pages, record original title, source URL, date, pack if observed, inferred concept, worker and pending state. Leave retailer IDs and unsupported facts null. Keep source data private. For a new retailer feed first confirm its rights and use the separate retailer staging path.
3. Freeze worker files before review. A separate reviewer checks each source and compares against previous identities. Write `review.jsonl` with `worker`, one-based `row`, stable `key`, `source_url`, `decision` and `reason`. Decisions are `accepted`, `duplicate`, `needs-review` or `rejected`. Use the same key for additional packs. Record inaccessible sources, mismatches, blockers and unused leads. Only the coordinator resolves conflicts, verifies alternative sources and runs imports.
4. After review record the finish time with `& $python -c "from pathlib import Path; import time; Path('.starfish-local/research/w6/end').open('x').write(str(time.time()))"`. Repeat the collector with waves 1–6 and a new output folder. The output has no retailer listing authority. A new blind author sees only the frozen catalogue and evidence, with no previous examples or ranks. Record new label hashes before scoring.
