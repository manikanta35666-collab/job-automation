"""Blind A/B judging of resume texts with the pipeline's independent reviewer (OpenAI MATCH model).

Inputs: $AB_DIR/<arm>/<job_id>/resume.txt for pipeline arms, and the Sheet tab `_ab_test`
(A job_id, B arm name, C resume text) for externally written arms. Every resume is judged
separately with the arm hidden; each is judged twice and averaged to reduce noise.
Writes $AB_DIR/judgements.json. Nothing is written to the Sheet.
"""
import hashlib, json, os, random, sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
import v115 as v  # noqa: E402
from v115 import r, p, Knowledge, req  # noqa: E402
sys.path.insert(0, str(HERE.parents[2]))
from deployment.v12 import hybrid, quality  # noqa: E402
from deployment.v12.dry_run import read_only_sheets  # noqa: E402


def main():
    project = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root = Path(os.environ["RUNNER_TEMP"]) / "v11-private"
    ab = Path(os.environ["AB_DIR"])
    read_only_sheets()
    os.environ["V12_MODE"] = "local"
    hybrid.install(p, r.ac, hybrid.runtime_from_env(project))
    kb = Knowledge(root / "knowledge")
    index = req.load_index(kb, root / "index")
    store = p.private_store(project)
    client = r.ac.make_client(store, rpm=30, max_requests=80, namespace=os.environ.get("V12_LEDGER_NS", "abtest"))
    client.day, client.month = r.ac.micros(3), r.ac.micros(10)
    from sheets_sync import connect
    ss = connect()
    v.install_snapshot_reader(ss)
    (_, jobs), _, _, _ = v.snapshot(ss)
    items = []
    for arm_dir in sorted(x for x in ab.iterdir() if x.is_dir()):
        for jd in sorted(x for x in arm_dir.iterdir() if (x / "resume.txt").exists()):
            items.append((jd.name, arm_dir.name, (jd / "resume.txt").read_text()))
    for row in ss.worksheet("_ab_test").get_all_values():
        if len(row) >= 3 and row[0] in jobs and row[2].strip():
            items.append((row[0], row[1], row[2]))
    random.Random(7).shuffle(items)
    (root / "abwork").mkdir(exist_ok=True)
    pipe = p.Pipeline(kb, root / "knowledge", index, store, client, root / "abwork", project)
    out = []
    for jid, arm, text in items:
        job = jobs[jid][1]
        payload = {"job": {"title": job["Title"], "company": job["Company"], "location": job.get("Location", ""),
                           "description": job["Job description"]}, "resume_text": text}
        scores = []
        for rep in range(2):
            body = p.be.compact(dict(payload, review_round=rep))
            raw = pipe.response(p.MATCH, quality.REVIEW_PROMPT, body, 1500, "resume_review_ab", quality.REVIEW_SCHEMA)
            quality.review_valid(raw)
            scores.append(raw)
        avg = lambda k: round(sum(s[k] for s in scores) / len(scores), 1)
        rec = {"job_id": jid, "company": job["Company"], "arm": arm, "recruiter": avg("recruiter"),
               "hiring_manager": avg("hiring_manager"), "ats_writing": avg("ats_writing"),
               "total": round(sum(quality.total(s) for s in scores) / len(scores), 1),
               "verdicts": [s["verdict"] for s in scores], "fixes": scores[0]["top_fixes"],
               "lines": len([l for l in text.splitlines() if l.strip()]),
               "sha": hashlib.sha256(text.encode()).hexdigest()[:10]}
        print(json.dumps({k: rec[k] for k in ("company", "arm", "total", "verdicts", "lines")}), flush=True)
        out.append(rec)
    (ab / "judgements.json").write_text(json.dumps(out, indent=1))
    by = {}
    for o in out:
        by.setdefault(o["arm"], []).append(o["total"])
    print("ARM AVERAGES", json.dumps({k: round(sum(x) / len(x), 1) for k, x in by.items()}), "usd", client.summary(), flush=True)


if __name__ == "__main__":
    main()
