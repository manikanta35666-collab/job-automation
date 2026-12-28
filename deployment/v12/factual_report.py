"""Owner-only factual review history. No model calls, no publication decisions."""
import json
import os
import re
from pathlib import Path


def build_report(work, job_id, run_id, attempt):
    work = Path(work)

    def read(name):
        path = work / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    quality = read("final/quality.json")
    first = read("review_initial/quality.json").get("first") or quality.get("first") or {}
    revised = quality.get("revised") or {}
    flags = first.get("unsupported_claims") or []
    remaining = revised.get("unsupported_claims") or []
    if not flags and not remaining:
        return None

    def wording(name):
        content = read(name).get("content", {})
        return {key: content[key] for key in
                ("headline", "summary", "summary_evidence_ids", "roles", "skills") if key in content}

    return {
        "schema": 1, "job_id": job_id, "run_id": run_id, "attempt": attempt,
        "original": wording("review_initial/evidence_audit.json") or wording("final/evidence_audit.json"),
        "original_flags": flags,
        "patches": read("semantic_repair.json").get("patches", []),
        "format_patches": read("semantic_format_recovery.json").get("patches", []),
        "last_rendered": wording("final/evidence_audit.json"),
        "remaining_flags": remaining if revised else None,
        "review_status": "requires human evidence check",
    }


def save_private(report):
    from googleapiclient.http import MediaInMemoryUpload
    from documents.drive_storage import connect_drive, find_file, FOLDER_MIME
    from deployment.restore_v11 import private

    drive = connect_drive()
    folder = find_file(drive, "Job_Automation_V11_Private_State", "root", FOLDER_MIME)["id"]
    private(drive, folder)
    name = "factual-review-{job_id}-{run_id}-{attempt}.json".format(**report)
    body = json.dumps(report, ensure_ascii=False, indent=2).encode()
    existing = find_file(drive, name, folder)
    if existing:
        fid = existing["id"]
    else:
        fid = drive.files().create(
            body={"name": name, "parents": [folder]},
            media_body=MediaInMemoryUpload(body, mimetype="application/json"),
            fields="id").execute()["id"]
    private(drive, fid)
    if drive.files().get_media(fileId=fid).execute() != body:
        raise ValueError("Report verification failed")
    return "https://drive.google.com/open?id=" + fid


def review_note(work, job_id, save=save_private):
    if work is None:
        return ""
    try:
        if not re.fullmatch(r"[a-f0-9]{24}", job_id):
            raise ValueError("Invalid job ID")
        report = build_report(work, job_id, os.environ["GITHUB_RUN_ID"],
                              os.environ["GITHUB_RUN_ATTEMPT"])
        if report is None:
            return ""
        link = save(report)
        count = report["remaining_flags"]
        detail = "recheck incomplete" if count is None else f"{len(count)} remaining flags"
        return f" | {detail} | Private audit {link}"
    except Exception as exc:
        print("::warning::Private factual report unavailable", job_id, type(exc).__name__, flush=True)
        return " | Private audit unavailable"
