from datetime import datetime, timezone

from sheets_sync import connect
from gspread.exceptions import WorksheetNotFound
from gspread.utils import rowcol_to_a1


HEADERS = [
    "Job ID",
    "Company",
    "Title",
    "Location",
    "Career URL",
    "ATS Provider",
    "Match Score",
    "Resume File ID",
    "Resume URL",
    "Cover Letter File ID",
    "Cover Letter URL",
    "Drive Folder URL",
    "Document Status",
    "Application Status",
    "Approval Status",
    "Created UTC",
    "Updated UTC",
    "Submitted UTC",
    "Submission Evidence",
    "Application Attempts",
    "Last Error"
]


def get_applications_sheet(spreadsheet):

    try:

        worksheet = spreadsheet.worksheet(
            "Applications"
        )

    except WorksheetNotFound:

        worksheet = spreadsheet.add_worksheet(
            title="Applications",
            rows=2000,
            cols=len(HEADERS)
        )

    existing_headers = worksheet.row_values(1)

    if not existing_headers:

        worksheet.update(
            range_name="A1",
            values=[HEADERS],
            value_input_option="RAW"
        )

        worksheet.freeze(rows=1)

    elif existing_headers != HEADERS:

        raise ValueError(
            "Applications worksheet schema mismatch"
        )

    return worksheet


def find_job(spreadsheet, job_id):

    jobs = spreadsheet.worksheet("Jobs")

    for job in jobs.get_all_records():

        if str(job.get("Job ID")) == job_id:

            return job

    raise ValueError(f"Job not found: {job_id}")


def register_resume(
    job_id,
    upload_result,
    match_score=""
):

    spreadsheet = connect()

    job = find_job(spreadsheet, job_id)

    worksheet = get_applications_sheet(
        spreadsheet
    )

    now = datetime.now(
        timezone.utc
    ).isoformat()

    existing_ids = worksheet.col_values(1)[1:]

    matching_rows = [
        index + 2
        for index, value in enumerate(existing_ids)
        if value == job_id
    ]

    if len(matching_rows) > 1:
        raise ValueError("Duplicate application records")

    updates = {
        "Resume File ID": upload_result["id"],
        "Resume URL": upload_result["url"],
        "Drive Folder URL": upload_result["folder_url"],
        "Document Status": "Resume ready",
        "Updated UTC": now
    }

    if match_score != "":
        updates["Match Score"] = match_score

    if matching_rows:

        row_number = matching_rows[0]

        batch = []

        for column, value in updates.items():

            column_number = HEADERS.index(column) + 1

            batch.append({
                "range": rowcol_to_a1(
                    row_number,
                    column_number
                ),
                "values": [[value]]
            })

        worksheet.batch_update(
            batch,
            value_input_option="RAW"
        )

        print("Existing application updated")

    else:

        record = {
            "Job ID": job_id,
            "Company": job.get("Company", ""),
            "Title": job.get("Title", ""),
            "Location": job.get("Location", ""),
            "Career URL": job.get("URL", ""),
            "ATS Provider": job.get("Source", ""),
            "Application Status": "Not applied",
            "Approval Status": "Pending review",
            "Created UTC": now,
            "Application Attempts": 0
        }

        record.update(updates)

        worksheet.append_row(
            [record.get(header, "") for header in HEADERS],
            value_input_option="RAW"
        )

        print("New application record created")

    print("Company:", job.get("Company"))
    print("Resume URL:", upload_result["url"])
    print("Google Sheets sync: SUCCESS")
