# V12 release candidate (`release/v12-rc`). NOT activated

This candidate takes the V11.5 production pipeline and puts the local front end in front of it. The existing paid V9.5.1 matcher stays available as a selective fallback.

- The branch was cut from `release/v11` at 1d0b7e8. `release/v11` itself is untouched.
- Scheduled production is off, nothing is published, and live Sheets are not written until the owner approves.

## What runs

```
Jobs (existing discovery, every 3 h, unchanged)
 └─ v115 orchestration (deployment/v12/run_v12.py)
     ├─ duplicate guard, approvals, freshness and 85+ rule: unchanged (parity test)
     └─ pipeline.Pipeline, overlaid by deployment/v12/hybrid.py
         ├─ extract       Config C + V9.4 adapter (local; was paid)
         ├─ make_packet   E5-base + BM25 hybrid retrieval (local; was OpenAI embeddings)
         ├─ match         local raw assessments, then the original compact_prepare/validate/decide (30/30/30/10)
         │    layers: structured safeguards → capability graph 12.2.1-dev1 → conservative baseline
         │    hybrid: paid V9.5.1 request only for promising jobs with unknown mandatory professional
         │            rows. It fills unknown rows only; local direct/missing rows are kept.
         │    gate:   raw-JD eligibility scan; never upgrades a decision; unresolved eligibility goes
         │            to Review, never a silent Skip
         ├─ content       unchanged (paid resume writing, factual evidence validation)
         └─ pdf           unchanged (renderer, one-page density validation)
 └─ unchanged: Drive Generated_Resumes destination, Sheets schema, budget client, approval
```

## Modes and rollback

| `V12_MODE` | Extraction | Retrieval | Matching | Paid calls |
|---|---|---|---|---|
| `legacy` | paid | OpenAI | paid V9.5.1 | as in V11: this is the rollback |
| `local` | Config C | E5 + BM25 | local layers + gate | none for matching (resume writing unchanged) |
| `hybrid` | Config C | E5 + BM25 | local, then selective paid V9.5.1 | fallback only, budget-bounded |

There are three ways to roll back:
- Run the existing V11 workflow (`job_production.yml` on `release/v11`). Nothing there was changed.
- Choose `v12_mode=legacy` in `job_production_v12.yml`. The overlay is then not installed, so fingerprints and caches are identical to V11.
- Unset the `V12_RELEASE_APPROVED` repository variable. That disables the V12 workflow entirely.

Cache identities:
- `pipeline.engine_hash` includes the mode and the local component identity. That covers the Config C bundle hashes, vector SHA, matcher, scan, graph SHA and policy, so the Sheets "Input Hash" and approvals differ per mode.
- Every `Pipeline.stage` key carries the same identity, so stage caches never mix modes. A regression test covers this; the bug it guards against was found in a dry run.

## Selective paid fallback policy

The paid V9.5.1 request is made only if all of these hold:
- the mode is `hybrid`;
- the local gate is not `blocker_found`;
- the local extraction review is not critical;
- the free relevance priority (`local_scoring.score_local`) is High or Medium;
- at least one mandatory professional requirement is still unknown;
- no more than 3 fallback requests have been made in this process.

The existing BudgetClient limits still apply on top: $0.33 per day, $10 per month and 12 requests per process. A deferral produces the existing `budget_or_request_deferred` status, and the job is retried on a later run.

## Persistent state and caching
- **pip:** `actions/setup-python` cache.
- **Model weights:** public E5 weights in `actions/cache` (`~/.cache/huggingface`, pinned revisions).
- **Stage outputs and budget ledger:** the existing owner-only Drive state folder.
- **Config C bundle:** restored from the owner-only Drive archive, with checksums verified against `FROZEN_ENGINE.json`.
- **Capability graph:** the `V12_CAPABILITY_GRAPH_XZ_B64` secret, SHA-pinned to `04aa4ccd…`.
- **Private-derived data:** JD and knowledge embeddings and the bundle stay in runner temp storage and are deleted after each run. They are never put in the GitHub cache.

## Demonstrated execution (dry runs; read-only Sheets, publication disabled)

These runs used the real Pipeline, the real budget client and 187 live Germany JDs from Sheets.

| Run | What | Paid |
|---|---|---|
| 47522245053 | local mode, all 10 scenarios | $0 |
| 47523450906 | hybrid mode, all 10 scenarios | $0.0366 (2 fallback calls) |
| 47524092409 | hybrid mode: strong-fit cache hit, changed JD, resume (deferred by cap) | $0.0247 (1 fallback call) |
| 47525252006 | quarantine + resume generation (owner-approved +$0.15): 3 of 4 writing requests completed; the 4th was deferred by the existing **daily** budget ($0.33) | $0.0751 |
| 47526211596 | resume retry under the owner's one-day $1.00 test allowance: the cache missed (vector-SHA identity drifted between runner CPUs) and the existing factual validator rejected the content (`LB6: missing required metric context`), so no PDF | $0.1269 |
| 47526792248 | runner-stable identity + authorization safeguard: **resume rendered and density-validated, 1 page** | $0.1256 |
| 47527355862 | final integration: cross-runner cache hit ($0), eligibility scenarios with scan v2, budget exhaustion, hybrid preflight | $0.0139 |
| 47527770073 | production preflight (`run_v12.py --preflight`, read-only) at production limits: **hybrid** (overlay installed, distinct identity, Sheets schemas OK, Drive Generated_Resumes owner-only and writable) and **legacy rollback** (no overlay, V11 engine hash, version 11.5.0) | $0 |

| Scenario | Result |
|---|---|
| Strong fit (live) | local 0 → hybrid **62, Review**; the fallback filled 26 unknown rows and kept 1 local row |
| Moderate fit (live) | 8, Review. Critical local extraction review, so no paid call |
| Unrelated role | 0, Review. Not promising, so no paid call; not discarded |
| Mandatory German C1 | Review with `german_above_b1_manual_review` and blocker_found; no paid call |
| Work authorization unresolved | **85 but Review.** Eligibility unresolved, so no automatic resume |
| Incomplete JD | `review_required` |
| Duplicate | flagged "possible cross-source duplicate"; re-evaluation is a stage-cache hit with 0 requests |
| Changed JD | new fingerprint, new evaluation (58.7, Review) |
| Budget exhaustion | `budget_or_request_deferred`, 0 SDK calls |
| Resume generation + PDF | `density_validated`: one A4 page, Carlito 10 pt body, no clipping, 9 working links. All 18 bullets cite confirmed evidence IDs, and their wording matches the confirmed knowledge records. One claim needs owner confirmation: "markets including the UK" (cites AG006 + F-AG-11; the master resume lists Eastern Europe, Australia, APAC, Gulf and Africa) |

Measured:
- Paid spend: $0.0613 in total. Paid requests are 1 per fallback (gpt-6.1-terra, $0.014–0.025). There were 0 paid extraction calls and 0 embedding calls.
- Warm runtime per JD: 2–8 s local; 22–45 s with a paid fallback (OpenAI latency).
- Start-up: 29–45 s (model load and vector store build).
- Peak RSS: 1.95–2.7 GB.

These are smoke tests, not accuracy measurements.

## Known limitations
- **Local matching alone rarely decides professional fit.** Graph 12.2.1-dev1 decided 8 of 112 rows it saw in the demo. The local-only strong-fit score was 0, so useful scores currently come from the paid fallback.
- **The fallback trigger depends on extraction review.** Jobs with a critical local extraction review get no fallback and stay in Review. In the demo, that included the moderate live job.
- **Extraction recall is limited.** The holdout critical recall is 88.1%. The scan and gate add Review routing, but a missing blocker is never treated as confirmed eligibility.
- **The demo cap estimator is deliberately conservative** (≥ 3 bytes/token, full output cap). Production uses only the existing BudgetClient admission.
- **Evaluation throughput rises in local and hybrid modes.** `V12_MAX_EVALUATIONS` is 20 there; V11 allowed 2 per run because every evaluation was paid. Paid fallbacks stay at ≤ 3 per run.
- **Fresh evaluation is still pending.** The dataset (`fresh_selection_v1.json`) and the sealed predictions (`f57f568a…`) are preserved, unopened, on `experiment/ml-classification`.
- **Pre-fix cache entries are quarantined.** Run 47525252006 moved exactly 6 stage entries into `Job_Automation_V11_Private_State/quarantine_v12_prefix_cache_20261205`, with a `QUARANTINE_MANIFEST.json`. They were created 12:53–13:09 UTC by the pre-fix dry runs. Nothing was deleted, and the move can be reversed. The 19 other stage entries (V11 production and post-fix V12), the ledger, the storage probe and the archives were not touched. The script is `deployment/v12/quarantine_cache.py`.
- **Merged extraction units: fixed for work authorization (scan v2).** An authorization cue now counts as covered only by an authorization-category requirement, so a merged row such as "German is a plus. Valid EU work authorization" routes to Review. Two regression tests cover this. Other merged conditions (language, location) still rely on the extracted row.
- **Cache identity is runner-stable.** It uses the vector store's deterministic inputs, not the vector SHA, which drifted between runner CPUs and caused one costly cache miss in testing.
- **Resume writing can be rejected by the existing factual validator.** One attempt in four was rejected (`LB6` metric context), with model-dependent output. The job then shows `review_required`, and the next run retries. This is unchanged V11 behaviour.
- **Total test spend on 2026-12-05:** $0.4028 for V12. The day's ledger is $0.459, including the morning's $0.056 sealed benchmark, against the owner's one-day $1.00 test allowance. The month is at $0.713 of $10. Production code always uses $0.33/day; the test allowance existed only in dated dry-run requests.

## Production activation package
The workflow is `deployment/v12/activation/job_production_v12.yml`. It is inert until it is copied to `main` and the variables are set:

| What | Value |
|---|---|
| Trigger | manual (`approved` or `queue`), plus a schedule at `37 */3 * * *` UTC, 37 min after each 3-hourly discovery run. It shares the `job-discovery` concurrency group, so runs never overlap |
| Code | checks out exactly `vars.V12_RELEASE_SHA`, not `main` |
| Variables | `V12_RELEASE_APPROVED=true` (master switch), `V12_RELEASE_SHA=<approved commit>`, `V12_SCHEDULE_ENABLED=true` (schedule on/off), `V12_MODE=hybrid` (or `local` / `legacy`) |
| Secrets | existing: `GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_SHEET_ID`, `GOOGLE_DRIVE_CLIENT_ID`, `GOOGLE_DRIVE_CLIENT_SECRET`, `GOOGLE_DRIVE_REFRESH_TOKEN`, `OPENAI_API_KEY`; new: `V12_CAPABILITY_GRAPH_XZ_B64` (already set) |
| Models | pinned runtime and knowledge via `deployment/restore_v11.py`; Config C via `restore_bundle.py` from the owner-only Drive archive (hash-verified); E5 weights via `actions/cache`; private-derived embeddings in runner temp only |
| Spending | unchanged BudgetClient: $0.33 per day, $10 per month, 12 requests per process, 30 rpm, ledger in the Drive state folder; plus ≤ 3 paid fallbacks per run |
| Throughput | ≤ 20 evaluations per run in local/hybrid; ≤ 1 resume generated per run (unchanged) |
| Sheets | the existing spreadsheet (`GOOGLE_SHEET_ID`): Jobs, AI Results, Applications and Review Queue; schema unchanged; the Evaluation version is written as `12.0.0-rc1-hybrid` |
| Drive | resumes go to the existing `Job_Automation/Generated_Resumes` folder (ID pinned in v115), owner-only, as before |
| Scheduled behaviour | `queue` mode: evaluates the queue and auto-generates a resume only for 85+, Apply, no blockers, Germany location. Nothing is ever submitted (`automatic_applications: 0`) |

Note for activation day: the ledger for 2026-12-05 is above $0.33, so on that day paid fallbacks and resume writing are deferred until 00:00 UTC. Local evaluation still runs.

## Activation (owner)
1. Review this candidate and the resume/PDF demonstration.
2. Copy `deployment/v12/activation/job_production_v12.yml` to `.github/workflows/` on `main`. GitHub only runs schedules and offers manual runs for workflows on the default branch.
3. Set `V12_RELEASE_SHA` to the approved commit and `V12_RELEASE_APPROVED=true`. Leave `V12_SCHEDULE_ENABLED` unset.
4. Run it manually once in `approved` mode, then once in `queue` mode. Check the Review Queue and the Generated_Resumes folder.
5. Set `V12_SCHEDULE_ENABLED=true` to start the 3-hourly schedule.

## Rollback (any of these, fastest first)
1. Set `V12_MODE=legacy`. The next run is byte-for-byte the V11 pipeline, with V11 fingerprints and caches.
2. Unset `V12_SCHEDULE_ENABLED` or `V12_RELEASE_APPROVED`. All V12 runs are then skipped.
3. Point `V12_RELEASE_SHA` at an earlier approved commit.
4. Run the untouched V11 workflow (`job_production.yml` on `release/v11`).

Sheets rows written by V12 keep their own fingerprints, so after a rollback V11 simply re-evaluates them. Nothing is deleted.
