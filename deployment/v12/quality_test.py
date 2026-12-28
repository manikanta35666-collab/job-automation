"""V12.3 quality test: generate resumes for named Job IDs with the quality overlay.

Read-only Sheets (every non-GET refused), publication disabled. PDFs, tailored JSON and the
independent review are written to $V12_OUT for a private, short-retention CI artifact.
Job IDs come from deployment/v12/QUALITY_TEST.json.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
import v115 as v  # noqa: E402  pinned engines before the repo's own `ai` package
from v115 import r, p, Knowledge, req  # noqa: E402
sys.path.insert(0, str(HERE.parents[2]))
from deployment.v12 import hybrid, quality  # noqa: E402
from deployment.v12.dry_run import read_only_sheets, no_publish  # noqa: E402


def main():
    project = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root = Path(os.environ["RUNNER_TEMP"]) / "v11-private"
    out = Path(os.environ["V12_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    spec = json.loads((HERE.parent / os.environ.get("V12_TEST_FILE", "QUALITY_TEST.json")).read_text())
    blocked = read_only_sheets()
    os.environ["V12_MODE"] = "local"
    rt = hybrid.runtime_from_env(project)
    hybrid.install(p, r.ac, rt)
    quality.install(p)
    p.publish = no_publish
    kb = Knowledge(root / "knowledge")
    index = req.load_index(kb, root / "index")
    store = p.private_store(project)
    ns = os.environ.get("V12_LEDGER_NS", "v11")
    client = r.ac.make_client(store, rpm=30, max_requests=60, namespace=ns)
    client.day = r.ac.micros(float(os.environ.get("V12_TEST_DAY_USD", "3")))
    client.month = r.ac.micros(float(os.environ.get("V12_TEST_MONTH_USD", "40")))
    before = client.summary()
    print("Knowledge", kb.version[:12], "| month-to-date USD", before["month_usd"], "| today USD", before["day_usd"], flush=True)
    from sheets_sync import connect
    ss = connect()
    v.install_snapshot_reader(ss)
    (_, jobs), _, _, _ = v.snapshot(ss)
    report = []
    for jid in spec["job_ids"]:
        t0 = time.time()
        row = {"job_id": jid}
        try:
            job = jobs[jid][1]
            work = Path(tempfile.mkdtemp(prefix="q_", dir=root))
            pipe = p.Pipeline(kb, root / "knowledge", index, store, client, work, project)
            ident = p.validate_job(job)
            packet = pipe.make_packet(ident, pipe.extract(ident))
            result = pipe.pdf(ident, *pipe.content(ident, packet))
            dest = out / jid
            dest.mkdir(exist_ok=True)
            for name in ("Tailored_Resume.pdf", "tailored_resume.json", "evidence_audit.json"):
                src = work / "final" / name
                if src.exists():
                    (dest / name).write_bytes(src.read_bytes())
            import re as _re, subprocess as _sp
            txt = _sp.run(["pdftotext", "-layout", str(dest / "Tailored_Resume.pdf"), "-"], capture_output=True, text=True).stdout
            txt = _re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", "[email]", txt)
            txt = _re.sub(r"\+[0-9][0-9 ()-]{8,}", "[phone]", txt)
            (dest / "resume.txt").write_text(txt)
            (dest / "quality.json").write_text(json.dumps(getattr(pipe, "quality", None), indent=1))
            row.update(company=job["Company"], title=job["Title"], status=result["status"],
                       review_first=pipe.quality["first"]["total"],
                       review_revised=(pipe.quality["revised"] or {}).get("total"), chosen=pipe.quality["chosen"],
                       skills=result["skills"], bullets=result["bullet_counts"])
        except Exception as exc:  # report and continue
            row.update(status="error", error=type(exc).__name__ + ": " + str(exc)[:200])
        row["seconds"] = round(time.time() - t0)
        print(json.dumps(row), flush=True)
        report.append(row)
    after = client.summary()
    summary = {"jobs": report, "usd_this_run": round(after["month_usd"] - before["month_usd"], 4),
               "requests": client.calls, "blocked_sheet_writes": blocked}
    (out / "report.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
