
import os
import sys
import json
import argparse
import subprocess
import hashlib

from pathlib import Path
from datetime import datetime, timezone

import gspread

from sheets_sync import connect
from ai.job_matcher import load_profile, match_job
from ai.resume_tailor import tailor_resume
from documents.pdf_generator import generate_pdf
from documents.publish_resume import publish_resume


MAX_MATCHES = int(os.getenv("MAX_MATCHES", "5"))
MAX_RESUMES = int(os.getenv("MAX_RESUMES", "3"))
MIN_SCORE = int(os.getenv("MIN_MATCH_SCORE", "80"))
MAX_ATTEMPTS = 3

HEADERS = [
    "Job ID",
    "Company",
    "Title",
    "Match Score",
    "Recommendation",
    "German Requirement",
    "Mandatory Blockers",
    "Reasoning",
    "Match JSON",
    "Processing Status",
    "Attempts",
    "Last Error",
    "Updated UTC",
    "Input Hash"
]


def now():
    return datetime.now(timezone.utc).isoformat()


def number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0



def error_summary(error):

    details = [type(error).__name__]

    status = getattr(error, "status_code", None)

    if status is not None:
        details.append(f"HTTP {status}")

    error_code = getattr(error, "code", None)

    if error_code:
        details.append(f"Code: {error_code}")

    return " | ".join(details)


def get_results_sheet(spreadsheet):

    try:
        ws = spreadsheet.worksheet("AI Results")
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(
            title="AI Results",
            rows=2000,
            cols=len(HEADERS)
        )

    existing = ws.row_values(1)

    if not existing:
        ws.update(
            range_name="A1",
            values=[HEADERS],
            value_input_option="RAW"
        )
        ws.freeze(rows=1)

    elif existing != HEADERS:
        raise ValueError("AI Results schema mismatch")

    return ws


def run_command(*args):

    subprocess.run(
        [sys.executable, *args],
        check=True
    )


def save_json(path, data):

    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


def input_hash(job, profile):

    payload = {
        "title": job.get("Title"),
        "description": job.get("Job description"),
        "profile": profile,
        "model": os.getenv("AI_MODEL"),
        "version": "5.2"
    }

    return hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False
        ).encode()
    ).hexdigest()


def validate_blockers(data, description):

    normalized = " ".join(
        description.lower().split()
    )

    verified = []
    uncertain = []

    for blocker in data.get("mandatory_blockers", []):

        blocker = str(blocker)

        if "|" not in blocker:
            uncertain.append(blocker)
            continue

        requirement, quote = blocker.split("|", 1)

        quote = " ".join(
            quote.strip().strip("\"'“”").lower().split()
        )

        if quote and quote in normalized:
            verified.append(blocker)
        else:
            uncertain.append(blocker)

    data["mandatory_blockers"] = verified

    if uncertain:
        data.setdefault("uncertainties", []).extend(
            uncertain
        )

    score = data["match_score"]

    if verified or uncertain:
        data["final_recommendation"] = "Review"
    elif score >= MIN_SCORE:
        data["final_recommendation"] = "Apply"
    elif score >= 65:
        data["final_recommendation"] = "Review"
    else:
        data["final_recommendation"] = "Skip"

    return data


def run_pipeline(skip_discovery=False, match_only=False):

    print("=" * 60)
    print("GERMANY JOB AUTOMATION — PRODUCTION PIPELINE")
    print("Started:", now())
    print("=" * 60)

    if not skip_discovery:

        print("\nSTAGE 1: JOB DISCOVERY")
        run_command("main.py", "--dry-run")

        print("\nSTAGE 2: GOOGLE SHEETS SYNC")
        run_command("sheets_sync.py")

    spreadsheet = connect()

    jobs_ws = spreadsheet.worksheet("Jobs")
    jobs = jobs_ws.get_all_records()

    profile = load_profile()

    results_ws = get_results_sheet(spreadsheet)
    records = results_ws.get_all_records()

    results = {
        str(record["Job ID"]): record
        for record in records
    }

    result_rows = {
        str(record["Job ID"]): index
        for index, record in enumerate(records, start=2)
    }

    job_rows = {
        str(job["Job ID"]): index
        for index, job in enumerate(jobs, start=2)
    }

    ai_status_col = jobs_ws.row_values(1).index(
        "AI status"
    ) + 1

    try:
        applications = spreadsheet.worksheet(
            "Applications"
        ).get_all_records()

    except gspread.WorksheetNotFound:
        applications = []

    existing_applications = {
        str(app["Job ID"])
        for app in applications
        if app.get("Resume File ID")
        or app.get("Application Status") not in (
            "", "Not applied"
        )
    }

    def persist(record):

        job_id = str(record["Job ID"])

        record["Updated UTC"] = now()

        values = [
            record.get(header, "")
            for header in HEADERS
        ]

        if job_id in result_rows:

            row = result_rows[job_id]

            results_ws.update(
                range_name=f"A{row}:N{row}",
                values=[values],
                value_input_option="RAW"
            )

        else:

            results_ws.append_row(
                values,
                value_input_option="RAW"
            )

            result_rows[job_id] = (
                max(result_rows.values(), default=1) + 1
            )

        results[job_id] = record

        jobs_ws.update_cell(
            job_rows[job_id],
            ai_status_col,
            record["Processing Status"]
        )

    stats = {
        "total_jobs": len(jobs),
        "matched": 0,
        "resumes": 0,
        "review": 0,
        "skipped": 0,
        "errors": 0
    }

    jobs.sort(
        key=lambda job: number(
            job.get("Relevance score")
        ),
        reverse=True
    )

    print("\nSTAGE 3: AI MATCHING")

    for job in jobs:

        if stats["matched"] >= MAX_MATCHES:
            break

        job_id = str(job.get("Job ID", ""))

        if not job_id:
            continue

        if job_id in existing_applications:
            continue

        if not job.get("Job description"):
            continue

        if str(job.get("Priority", "")).lower() == "excluded":
            continue

        previous = results.get(job_id, {})

        fingerprint = input_hash(job, profile)

        same_input = (
            previous.get("Input Hash") == fingerprint
        )

        if same_input:

            status = previous.get("Processing Status")

            if status != "Match error":
                continue

            if number(previous.get("Attempts")) >= MAX_ATTEMPTS:
                continue

        record = {
            "Job ID": job_id,
            "Company": job["Company"],
            "Title": job["Title"],
            "Input Hash": fingerprint,
            "Attempts": (
                int(number(previous.get("Attempts"))) + 1
                if same_input else 1
            ),
            "Processing Status": "Matching"
        }

        print(
            "\nMatching:",
            job["Company"],
            "|",
            job["Title"]
        )

        stats["matched"] += 1

        try:

            result = match_job(job, profile)

            data = validate_blockers(
                result["data"],
                job["Job description"]
            )

            recommendation = data["final_recommendation"]

            record.update({
                "Match Score": data["match_score"],
                "Recommendation": recommendation,
                "German Requirement": str(
                    data.get("german_requirement", "")
                ),
                "Mandatory Blockers": json.dumps(
                    data.get("mandatory_blockers", []),
                    ensure_ascii=False
                ),
                "Reasoning": str(
                    data.get("reasoning", "")
                )[:10000],
                "Match JSON": json.dumps(
                    data,
                    ensure_ascii=False
                ),
                "Processing Status": {
                    "Apply": "Resume pending",
                    "Review": "Manual review",
                    "Skip": "Skipped"
                }[recommendation],
                "Attempts": 0,
                "Last Error": ""
            })

            if recommendation == "Review":
                stats["review"] += 1

            if recommendation == "Skip":
                stats["skipped"] += 1

            print(
                "Match:",
                data["match_score"],
                "|",
                recommendation
            )

        except Exception as error:

            record["Processing Status"] = "Match error"
            record["Last Error"] = error_summary(error)

            stats["errors"] += 1

            print("Matching failed:", error_summary(error))

        persist(record)

    if not match_only:

        print("\nSTAGE 4: RESUME GENERATION")

        jobs_by_id = {
            str(job["Job ID"]): job
            for job in jobs
        }

        pending = [
            record for record in results.values()
            if record.get("Processing Status") in (
                "Resume pending",
                "Resume error"
            )
            and number(record.get("Match Score")) >= MIN_SCORE
            and number(record.get("Attempts")) < MAX_ATTEMPTS
            and str(record["Job ID"]) not in existing_applications
        ]

        pending.sort(
            key=lambda record: number(
                record["Match Score"]
            ),
            reverse=True
        )

        for record in pending[:MAX_RESUMES]:

            job_id = str(record["Job ID"])

            if job_id not in jobs_by_id:
                continue

            job = jobs_by_id[job_id]

            if record["Input Hash"] != input_hash(job, profile):
                continue

            print(
                "\nPreparing:",
                job["Company"],
                "|",
                job["Title"]
            )

            output = Path("output") / job_id

            try:

                analysis = {
                    "data": json.loads(
                        record["Match JSON"]
                    )
                }

                save_json(
                    output / "match_analysis.json",
                    analysis
                )

                resume, usage = tailor_resume(
                    job,
                    profile
                )

                save_json(
                    output / "tailored_resume.json",
                    resume
                )

                generate_pdf(job_id)

                publish_resume(job_id)

                record["Processing Status"] = "Resume ready"
                record["Attempts"] = 0
                record["Last Error"] = ""

                stats["resumes"] += 1

            except Exception as error:

                record["Processing Status"] = "Resume error"

                record["Attempts"] = (
                    int(number(record.get("Attempts"))) + 1
                )

                record["Last Error"] = error_summary(error)

                stats["errors"] += 1

                print(
                    "Resume preparation failed:",
                    error_summary(error)
                )

            persist(record)

    print("\n" + "=" * 60)
    print("PIPELINE REPORT")
    print("=" * 60)

    for key, value in stats.items():
        print(f"{key}: {value}")

    print("Finished:", now())
    print("Automatic applications submitted: 0")

    return stats


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--skip-discovery",
        action="store_true"
    )

    parser.add_argument(
        "--match-only",
        action="store_true"
    )

    args = parser.parse_args()

    stats = run_pipeline(
        skip_discovery=args.skip_discovery,
        match_only=args.match_only
    )

    if stats["errors"]:
        sys.exit(1)
