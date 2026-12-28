"""Manual, cache-only Babbel approval/publishing canary. No paid client."""
import os
import sys
import tempfile
from pathlib import Path

import run_release as r
import pipeline as p
import requirement_engine as req
from ai.knowledge_retrieval import Knowledge

JOB_ID = "109ddffec6fc5beabfa9cccb"

def main():
    if os.environ.get("OPENAI_API_KEY") or os.environ.get("GROQ_API_KEY"):
        raise RuntimeError("AI credentials are forbidden in this canary")
    project = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root = Path(os.environ["RUNNER_TEMP"]) / "v11-private"
    knowledge = root / "knowledge"
    kb = Knowledge(knowledge)
    index = req.load_index(kb, root / "index")
    ss, job = p.get_sheet_job(project, JOB_ID)
    _, apps = r.sheet_rows(ss, "Applications", r.APPS)
    _, results = r.sheet_rows(ss, "AI Results", r.AI)
    app = apps.get(JOB_ID, (None, {}))[1]
    rec = results.get(JOB_ID, (None, {}))[1]
    if app.get("Resume File ID") or app.get("Resume URL"):
        r.check(bool(app.get("Resume File ID") and app.get("Resume URL")), "Existing incomplete resume record; manual review required")
        print("Existing published resume preserved. No new processing.")
        return
    r.check(r.eligible(job, app), "Job or application not eligible")
    approval = app.get("Approval Status", "")
    if approval == p.APPROVAL:
        r.check(r.approval_current(rec, job, kb), "Stale approval; re-review current match")
        mode = "approved"
    else:
        r.check(not app or approval == "Pending review", "Existing user decision preserved")
        mode = "match"
    out = root / "output"
    out.mkdir(exist_ok=True)
    store = p.private_store(project)
    client = r.CacheOnly(store)
    result = r.run_one(ss, job, kb, knowledge, index, store, client, project, out, mode)
    r.check(client.summary()["requests_this_process"] == 0, "Unexpected paid request")
    r.check(result["stages"] and all(s["cache_hit"] for s in result["stages"]), "Cache incomplete; no paid calls made")
    _, apps = r.sheet_rows(ss, "Applications", r.APPS)
    _, results = r.sheet_rows(ss, "AI Results", r.AI)
    app = apps.get(JOB_ID, (None, {}))[1]
    rec = results.get(JOB_ID, (None, {}))[1]
    if mode == "match":
        r.check(result["status"] == "awaiting_manual_approval" and result["recommendation"] in ("Review", "Apply"), "Match canary did not complete")
        r.check(r.approval_current(rec, job, kb) and app.get("Approval Status") == "Pending review" and not app.get("Resume File ID"), "Queue readback failed")
        print("Approval queue verified. Set Approval Status to Generate resume only if you approve the vacancy.")
    else:
        r.check(result.get("publication", {}).get("status") == "published_for_manual_review", "Publication did not complete")
        r.check(bool(app.get("Resume File ID") and app.get("Resume URL")) and app.get("Document Status") == "Resume ready" and app.get("Application Status") == "Not applied" and rec.get("Processing Status") == "Resume ready", "Publishing readback failed; review existing record before retry")
        print("Resume published and Sheets readback verified. No application submitted.")

if __name__ == "__main__":
    main()
