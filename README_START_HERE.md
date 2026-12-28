# Job Application Automation – shareable copy

This is a cleaned copy of a working job-search automation system. It runs on GitHub Actions and uses a Google Sheet as the control panel. It:

1. **Discovers** working-student manufacturing jobs around Berlin from public job boards and LinkedIn (via a separate Claude scheduled task that writes to the "Manual Jobs" tab).
2. **Screens** them for location, language and seniority, and **scores the fit** against the candidate's real experience.
3. **Generates tailored, one-page PDF resumes** for jobs the owner approves in the sheet. The resumes are grounded only in a confirmed-facts knowledge base and never invent experience.
4. **Tracks applications** and outcomes in the sheet. It **never submits applications automatically**.

Snapshot: production release `V17.2` (commit 466540c2), 21 Dec 2026, plus the live workflows from `main`.

## What was removed

- **Credentials:** no API keys, OAuth tokens or service-account files were ever in the code; they live in GitHub Secrets (listed below).
- **The original owner's personal data:**
  - name, contact details and LinkedIn
  - Google Sheet and Drive IDs, GCP project and service-account email
  - employer names, university, client names
  - Replacements: placeholders such as `YOUR_GOOGLE_SHEET_ID`, `YOUR_RESUME_PDF_FOLDER_ID`, `Company A/B/C`, `Your University`, `Candidate_`.
- **The private runtime and knowledge base:**
  - Not included: the candidate's knowledge base (facts, metrics, profile JSON), the "private runtime" bundle that `deployment/restore_v11.py` downloads from Drive (includes `requirement_engine.py` and an `ai.knowledge_retrieval` module), and the capability-graph secret.
  - You must build your own versions (see "Rebuilding with Claude").
- **Owner-specific prompt guidance:**
  - Some writer prompts still contain anonymised rules about the original owner's metrics, e.g. in `deployment/v12/p1_evidence.py`, `method_e_fast.py` and `unified_writer.py` (IDs like `M-LB-02`, "Company C: 40% infrastructure cost reduction").
  - Replace them with rules for your own facts, or delete them.

## Layout

| Path | What it does |
|---|---|
| `.github/workflows/job_production_v12.yml` | Main production workflow (discovery, screening, fit, approved resume generation). Driven by `deployment/production_control.json`. |
| `.github/workflows/job_discovery.yml` | "Find jobs": lists matching jobs on the run page, without keys or a Google Sheet |
| `.github/workflows/fast_hybrid_production_verify.yml` | Release verification that must pass before a commit is pinned to production |
| `deployment/production_control.example.json` | Template for the production pin. Copy it to `deployment/production_control.json` on `main`. |
| `deployment/v12/` | The pipeline: `simple_screen.py` (screening and Review Queue), `intake_v15.py`, `fit_v15.py`, `approved_only.py` (resume generation and spend caps), `method_e*.py` / `unified_writer.py` (resume writer), `quality.py` (reviewer), `approval_publish.py` (PDF upload) |
| `job_boards.py`, `jd_extraction.py`, `jd_quality.py`, `geography.py`, `job_filter.py` | Discovery, job-description extraction and filtering |
| `resume_builder/` | "Make resumes" workflow: a one-page resume for each job in the master sheet, saved to Drive, without an AI key. See `resume_builder/README.md`. |
| `documents/`, `templates/` | PDF resume generator (HTML/CSS template) |
| `ai/` | LLM client helpers |
| `tests/`, `deployment/v12/test_*.py` | Tests |

## GitHub Secrets you need

`GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_SHEET_ID`, `GOOGLE_DRIVE_CLIENT_ID`, `GOOGLE_DRIVE_CLIENT_SECRET`, `GOOGLE_DRIVE_REFRESH_TOKEN`, `OPENAI_API_KEY`, `V12_CAPABILITY_GRAPH_XZ_B64` (optional; built from your own knowledge base).

## How the Google Sheet works

Main tabs:
- **Jobs:** raw discovered jobs and full job descriptions.
- **Manual Jobs:** jobs you add yourself. Columns: A ID blank, B Company, C Job Title, D Location, E Job URL, F full JD, G Action `Evaluate`, H Status `Pending`, M Notes.
- **Review Queue:** your decisions in column L, using these values:
  - `Generate resume`
  - `Apply with generic Tech resume`
  - `Apply with generic Product resume`
  - `Apply with generic Growth resume`
  - `Applied`
  - `Hold`
  - `Skip`
- **Applications:** generated resumes, scores and status.

Only rows marked `Generate resume` are sent to the paid resume writer.

## Safety rules built in (keep them)

- **Evidence only:** every resume claim must map to a confirmed fact or metric ID in your knowledge base. Nothing is invented.
- **Spend caps:** `DAILY_USD = 1.5` and `MONTHLY_USD = 35.0` in `deployment/v12/approved_only.py`. The verification workflow asserts these values, so change both together.
- **No automatic submission;** a human applies.
- **Safe releases:** production only runs a commit that passed the verification workflow and is pinned in `production_control.json`.

## Rebuilding with Claude (suggested path)

1. Create a new private GitHub repo and push this folder.
2. Ask Claude (Claude Code) to:
   - read this README and `deployment/v12/`
   - design your knowledge base: `master_profile.json`, `confirmed_facts.json`, `confirmed_metrics.json`, `tailoring_rules.json`, `role_strategies.json`, `projects.json`, `review_only.json`, with fact and metric IDs per employer
   - replace the private-runtime download in `deployment/restore_v11.py` with your own source
   - swap the anonymised owner-specific prompt rules for yours.
3. Create your Google Sheet with the tabs above. Share it with your service account and set the secrets.
4. Run the tests, then the verification workflow, then pin the verified commit in `production_control.json` and bump `run_request.id` to trigger a run.

Start with `discover` mode, then `fit`, then `approved`, and check the outputs at each step before enabling schedules.
