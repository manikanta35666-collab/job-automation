import json
import argparse

from pathlib import Path

from documents.drive_storage import (
    upload_application_resume
)

from documents.application_tracker import (
    register_resume
)

from ai.job_matcher import get_job_by_id


def publish_resume(job_id):

    job = get_job_by_id(job_id)

    output = Path("output") / job_id

    pdf_files = list(
        output.glob("*_Resume.pdf")
    )

    if len(pdf_files) != 1:

        raise ValueError(
            "Expected exactly one resume PDF "
            f"for job {job_id}"
        )

    match_score = ""

    match_path = output / "match_analysis.json"

    if match_path.exists():

        analysis = json.loads(
            match_path.read_text(encoding="utf-8")
        )

        match_score = analysis.get(
            "data", {}
        ).get("match_score", "")

    upload_result = upload_application_resume(
        job_id=job_id,
        company=job["Company"],
        pdf_path=pdf_files[0]
    )

    register_resume(
        job_id=job_id,
        upload_result=upload_result,
        match_score=match_score
    )

    print("\nPUBLISHING COMPLETE")
    print("=" * 50)
    print("Job ID:", job_id)
    print("Company:", job["Company"])
    print("Resume:", upload_result["url"])

    return upload_result


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument("--job-id", required=True)

    args = parser.parse_args()

    publish_resume(args.job_id)
