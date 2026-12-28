"""V12 release-candidate smoke test and end-to-end demonstration (dry run).

Runs the real production Pipeline (pinned engines + V12 overlay) on live Jobs rows read from Sheets and on
synthetic scenarios, WITHOUT changing anything the user sees:
  * Sheets: every non-GET request is refused at the HTTP layer (read-only snapshot).
  * Drive: publishing is disabled; generated PDFs stay on the runner (optionally uploaded as a private,
    short-retention CI artifact). The only Drive writes are the existing private state folder (budget
    ledger and stage cache), exactly as in production.
  * Paid calls go through the existing BudgetClient (namespace v11) and a hard incremental cap
    (V12_INCREMENTAL_CAP_USD, default $0.10). Budget exhaustion is tested with a separate local ledger whose
    SDK refuses every call.
Output: a JSON report with statuses, scores, routing reasons, timing and API usage. No JD text, no resume text.
This is a smoke test, not an accuracy measurement.
"""
import hashlib
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
import v115 as v  # noqa: E402  (pinned engines on PYTHONPATH; imported BEFORE the repository root is on sys.path,
from v115 import r, p, Knowledge  # noqa: E402   because the repo's regular `ai` package would shadow the engines' `ai`)
sys.path.insert(0, str(HERE.parents[2]))  # as v115.main does, after `ai` is bound to the engines
from deployment.v12 import hybrid  # noqa: E402

SMOKE_URL = "https://example.invalid/v12-smoke/"


def read_only_sheets():
    from gspread.http_client import HTTPClient
    original = HTTPClient.request
    blocked = []

    def request(self, method, endpoint, *a, **k):
        if str(method).upper() != "GET":
            blocked.append(f"{method} {endpoint.split('?')[0][-60:]}")
            raise PermissionError("V12 dry run: Sheets is read-only")
        return original(self, method, endpoint, *a, **k)
    HTTPClient.request = request
    return blocked


def no_publish(*a, **k):
    raise PermissionError("V12 dry run: resume publication disabled")


def ledger(client):
    try:
        return [dict(e) for e in client._load()["entries"]]
    except Exception:
        return []


def usage_delta(before, after):
    ids = {e.get("id") for e in before}
    new = [e for e in after if e.get("id") not in ids]
    return {"requests": len(new), "by": hybrid._count(f"{e.get('endpoint')}:{e.get('model')}:{e.get('status')}" for e in new),
            "usd": round(sum(int(e.get("cost_micros") or 0) for e in new) / 1e6, 6)}


def synthetic(name, title, jd, company="V12 Smoke Test GmbH", location="Berlin, Germany"):
    from sheets_sync import generate_job_id
    row = {"URL": SMOKE_URL + name, "Company": company, "Title": title, "Location": location}
    return {"Job ID": generate_job_id(row), "Company": company, "Title": title, "Location": location,
            "URL": row["URL"], "Canonical URL": row["URL"], "Job description": jd}


PM_CORE = """About the role
We are looking for a Product Manager to own the roadmap of our B2B SaaS platform in Berlin.

Your responsibilities
- Own product discovery with customers and translate insights into requirements
- Define and prioritise the roadmap together with engineering and design
- Define KPIs and run A/B tests to measure product impact
- Work cross-functionally with sales, marketing and customer success

Your profile
- 3+ years of experience as a Product Manager in B2B SaaS
- Experience with agile delivery, backlog management and writing user stories
- Data-driven mindset; experience with SQL and product analytics
- Excellent communication and stakeholder management skills
"""

SCENARIOS = {
    "unrelated_role": ("Senior Tax Accountant", """About the role
We are hiring a Senior Tax Accountant for our finance department in Berlin.

Requirements
- Completed training as Steuerfachangestellte(r) or a degree in accounting
- 5+ years of experience preparing corporate tax returns under German HGB
- Expert knowledge of DATEV and German VAT regulations
- Certified tax advisor (Steuerberater) exam preferred
"""),
    "mandatory_german": ("Product Manager (m/w/d)", PM_CORE + """- Fluent German (C1) is mandatory; you will work with German-speaking customers daily
- Very good English skills
"""),
    "work_authorization_unresolved": ("Product Manager", PM_CORE + """- You must hold a valid work permit for Germany; we are unable to sponsor visas
- Fluent English
"""),
    "incomplete_jd": ("Product Manager", "Product Manager. Berlin. Apply now."),
}


ONLY = set()


def run_case(name, job, make_pipe, rt, client, approved=False):
    if ONLY and name not in ONLY:
        return {"case": name, "status": "not_requested_in_this_run", "usage": {"requests": 0, "by": {}, "usd": 0.0}, "seconds": 0}
    t0 = time.perf_counter()
    n0 = len(rt.trace)
    before = ledger(client)
    out = {"case": name, "job_id": job["Job ID"], "approved_run": approved}
    pipe = None
    try:
        pipe = make_pipe()
        res = pipe.run(job, approved=approved)
        out.update({k: res.get(k) for k in ("status", "score", "recommendation") if k in res})
        for k in ("error", "error_type", "reason", "deferred"):
            if res.get(k):
                out["result_" + k] = str(res[k])[:200]
        flags = res.get("review_flags") or []
        out["review_flags"] = [f.get("type") if isinstance(f, dict) else str(f) for f in flags]
        for k in ("pdf_sha256", "layout_review", "pages", "semantic_accuracy_validated", "automatic_application_allowed"):
            if k in res:
                out[k] = res[k]
        if res.get("pdf"):
            out["pdf_file"] = Path(res["pdf"]).name
            out["_pdf_path"] = res["pdf"]
    except Exception as e:
        out.update(status="exception", error=f"{type(e).__name__}: {str(e)[:200]}",
                   where=traceback.format_exc().splitlines()[-3][:160])
    out["v12"] = rt.trace[-1] if len(rt.trace) > n0 else None
    state = getattr(pipe, "_v12", None) or {}
    out["fallback"] = state.get("fallback")  # set even when the paid request was deferred
    out["match_stage"] = "cache_hit" if state and "fallback" not in state and "decide" in state else "evaluated" if state.get("fallback") else None
    out["usage"] = usage_delta(before, ledger(client))
    out["seconds"] = round(time.perf_counter() - t0, 2)
    return out


def main():
    project = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root = Path(os.environ["RUNNER_TEMP"]) / "v11-private"
    outdir = Path(os.environ.get("V12_OUT", project / "v12_dry_run"))
    outdir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("V12_MODE", "hybrid")
    os.environ.setdefault("V12_INCREMENTAL_CAP_USD", "0.10")
    request = json.loads((project / "deployment/v12/RUN_REQUEST.json").read_text())
    ONLY.update(request.get("cases") or [])
    blocked = read_only_sheets()
    t_load = time.perf_counter()
    rt = hybrid.runtime_from_env(project)
    original = hybrid.install(p, r.ac, rt)
    p.publish = no_publish
    v.flat_publish = no_publish
    load_s = round(time.perf_counter() - t_load, 2)
    kb = Knowledge(root / "knowledge")
    store = p.private_store(project)
    # Production limits ($0.33/day, $10/month) unless the owner approved a one-day test allowance in RUN_REQUEST.
    daily = float(request.get("test_daily_usd", 0.33))
    if daily != 0.33 and not (request.get("owner_approval_daily") == "2026-12-05T14:39+01:00 daily 1.00 USD total for testing today"
                              and daily <= 1.0 and time.strftime("%Y-%m-%d", time.gmtime()) == "2026-12-05"):
        raise SystemExit("Test daily allowance not approved for today")
    client = r.ac.make_client(store, daily_usd=daily, monthly_usd=10, rpm=30, max_requests=12, namespace="v11")
    summary_before = client.summary()
    work = Path(tempfile.mkdtemp(prefix="v12_", dir=outdir))

    def pipe(st=store, cl=client):
        return p.Pipeline(kb, root / "knowledge", rt.index, st, cl, work, project)

    from sheets_sync import connect
    from local_scoring import score_local
    from geography import location_fit, GERMANY
    ss = connect()
    v.install_snapshot_reader(ss)
    (_, jobs), (_, apps), _, _ = v.snapshot(ss)
    ranked = []
    for jid, (_, job) in jobs.items():
        jd = str(job.get("Job description", ""))
        if len(jd) < 1500 or location_fit(job.get("Location"), jd) != GERMANY:
            continue
        s = score_local(job.get("Title"), job.get("Location"), jd)
        ranked.append((s["Priority"], s["Relevance score"], jid))
    pick = lambda pr: max((x for x in ranked if x[0] == pr), key=lambda x: x[1], default=None)  # noqa: E731
    cases = []
    strong, moderate = pick("High"), pick("Medium")
    real = lambda t: {k: jobs[t[2]][1].get(k, "") for k in ("Job ID", "Company", "Title", "Location", "URL", "Canonical URL", "Job description")}  # noqa: E731

    # 1-2. Real strong / moderate candidates (by the existing free relevance rules), hybrid mode.
    s_job = real(strong) if strong else synthetic("strong", "Product Manager", PM_CORE)
    cases.append(run_case("strong_fit" + ("" if strong else "_synthetic"), s_job, pipe, rt, client))
    # 10. Resume generation and PDF (dry run: rendered locally, never published). Uses the cached match.
    cases.append(run_case("resume_and_pdf", s_job, pipe, rt, client, approved=True))
    if moderate:
        cases.append(run_case("moderate_fit", real(moderate), pipe, rt, client))
    # 3-6. Synthetic eligibility and robustness scenarios.
    for name, (title, jd) in SCENARIOS.items():
        cases.append(run_case(name, synthetic(name, title, jd), pipe, rt, client))
    # 7. Duplicate job: same vacancy under another source URL -> existing duplicate guard; repeated evaluation
    #    of the same job -> stage cache, no new paid request.
    dup = dict(s_job, **{"Job ID": hashlib.sha256(b"v12-dup" + s_job["Job ID"].encode()).hexdigest()[:24],
                         "URL": SMOKE_URL + "duplicate", "Canonical URL": SMOKE_URL + "duplicate"})
    reason = v.related(dup, s_job)
    again = run_case("duplicate_reevaluation", s_job, pipe, rt, client)
    again["duplicate_guard"] = reason or "not detected"
    cases.append(again)
    # 8. Changed JD: new fingerprint -> new evaluation; old approval no longer current.
    changed = dict(s_job, **{"Job description": s_job["Job description"] + "\n\nUpdate: the team now also owns the mobile app."})
    c = run_case("changed_jd", changed, pipe, rt, client)
    c["fingerprint_changed"] = r.fingerprint(changed, kb) != r.fingerprint(s_job, kb)
    cases.append(c)
    # 9. Budget exhaustion: separate local ledger + stage cache; the SDK refuses every call.
    class Refuse:
        calls = 0

        class _E:
            def create(self, **k):
                Refuse.calls += 1
                raise AssertionError("SDK must not be called when the budget is exhausted")
        responses = embeddings = _E()
    tmp = Path(tempfile.mkdtemp(prefix="v12_budget_"))
    lstore = r.ac.LocalStore(tmp)
    poor = r.ac.BudgetClient(Refuse(), lstore, daily_usd=0.000001, monthly_usd=0.000001, rpm=30, max_requests=12, namespace="v12-budget-test")
    saved = rt.policy
    rt.policy = hybrid.Policy(mode="hybrid", escalate_priorities=("High", "Medium", "Low", "Manual review"),
                              max_escalations_per_process=99, incremental_cap_usd=None)
    b_job = synthetic("budget", "Senior Product Manager", PM_CORE + "- Experience with Kubernetes-based developer platforms\n")
    b = run_case("budget_exhaustion", b_job, lambda: pipe(lstore, poor), rt, poor)
    rt.policy = saved
    b["sdk_calls"] = Refuse.calls
    cases.append(b)

    summary_after = client.summary()
    pdfs = [c.pop("_pdf_path") for c in cases if "_pdf_path" in c]
    for pth in pdfs:
        target = outdir / "pdf" / Path(pth).name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(Path(pth).read_bytes())
    for c in cases:
        c.pop("_pdf_path", None)
    if request.get("inspect"):
        # Private inspection copy (CI artifact, 3-day retention): resume JSON, evidence audit, match output.
        import shutil
        dest = outdir / "inspect"
        for fpath in work.rglob("*"):
            if fpath.is_file() and fpath.suffix in (".json", ".pdf"):
                t = dest / fpath.relative_to(work)
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(fpath, t)
    report = {"schema": "v12-dry-run-v1", "overlay": hybrid.OVERLAY_VERSION, "mode": rt.policy.mode,
              "runtime_load_seconds": load_s, "loaded": rt.loaded, "graph_loaded": rt.graph is not None,
              "graph": {"version": rt.graph.version, "sha256": rt.graph.sha256, "capabilities": rt.graph.capabilities,
                        "layer_stats": rt.graph.stats} if rt.graph else None,
              "live_jobs_considered": len(ranked), "cases": cases,
              "usage": {"day_usd_before": summary_before.get("day_usd"), "day_usd_after": summary_after.get("day_usd"),
                        "incremental_usd": round(rt.paid_spent_usd, 6), "cap_usd": rt.policy.incremental_cap_usd},
              "peak_rss_mb": round(__import__("resource").getrusage(__import__("resource").RUSAGE_SELF).ru_maxrss / 1024, 1),
              "total_seconds": round(time.perf_counter() - t_load, 1),
              "budget_limits": {"daily_usd": daily, "monthly_usd": 10, "production_daily_usd": 0.33},
              "cap_estimates": rt.estimates, "cases_requested": sorted(ONLY) or "all",
              "sheets_writes_blocked": blocked, "publication": "disabled", "accuracy_claim": "none (smoke test)"}
    hybrid.rollback(p, original)
    (outdir / "v12_dry_run_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
