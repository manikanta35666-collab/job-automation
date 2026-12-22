import os
import re
import argparse

from pathlib import Path
from datetime import datetime, timezone

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


FOLDER_MIME = "application/vnd.google-apps.folder"


def connect_drive():

    credentials = Credentials(
        token=None,
        refresh_token=os.environ[
            "GOOGLE_DRIVE_REFRESH_TOKEN"
        ],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ[
            "GOOGLE_DRIVE_CLIENT_ID"
        ],
        client_secret=os.environ[
            "GOOGLE_DRIVE_CLIENT_SECRET"
        ],
        scopes=[
            "https://www.googleapis.com/auth/drive.file"
        ]
    )

    credentials.refresh(Request())

    return build(
        "drive",
        "v3",
        credentials=credentials,
        cache_discovery=False
    )


def escape_query(value):

    return str(value).replace(
        "\\", "\\\\"
    ).replace("'", "\\'")


def find_file(drive, name, parent_id, mime_type=None):

    query = (
        f"name = '{escape_query(name)}' "
        f"and '{escape_query(parent_id)}' in parents "
        "and trashed = false"
    )

    if mime_type:
        query += f" and mimeType = '{mime_type}'"

    result = drive.files().list(
        q=query,
        spaces="drive",
        fields="files(id,name,webViewLink,mimeType)",
        pageSize=100
    ).execute()

    files = result.get("files", [])

    if len(files) > 1:
        raise ValueError(f"Duplicate Drive items: {name}")

    return files[0] if files else None


def get_or_create_folder(drive, name, parent_id="root"):

    existing = find_file(
        drive,
        name,
        parent_id,
        FOLDER_MIME
    )

    if existing:
        return existing["id"]

    metadata = {
        "name": name,
        "mimeType": FOLDER_MIME,
        "parents": [parent_id]
    }

    folder = drive.files().create(
        body=metadata,
        fields="id,name,webViewLink"
    ).execute()

    print("Folder created:", name)

    return folder["id"]


def upload_pdf(drive, local_path, folder_id, filename=None):

    local_path = Path(local_path)

    if not local_path.is_file():
        raise FileNotFoundError(local_path)

    if local_path.suffix.lower() != ".pdf":
        raise ValueError("Expected a PDF file")

    filename = filename or local_path.name

    existing = find_file(
        drive,
        filename,
        folder_id,
        "application/pdf"
    )

    media = MediaFileUpload(
        str(local_path),
        mimetype="application/pdf",
        resumable=True
    )

    if existing:

        result = drive.files().update(
            fileId=existing["id"],
            media_body=media,
            fields="id,name,webViewLink,size"
        ).execute()

        print("Existing PDF updated:", filename)

    else:

        result = drive.files().create(
            body={
                "name": filename,
                "parents": [folder_id]
            },
            media_body=media,
            fields="id,name,webViewLink,size"
        ).execute()

        print("PDF uploaded:", filename)

    result["url"] = result.get(
        "webViewLink",
        f"https://drive.google.com/file/d/{result['id']}/view"
    )

    return result


def upload_application_resume(
    job_id,
    company,
    pdf_path
):

    drive = connect_drive()

    safe_company = re.sub(
        r"[^a-zA-Z0-9_-]+",
        "_",
        company
    )

    root_id = get_or_create_folder(
        drive,
        "Job_Automation_Documents"
    )

    applications_id = get_or_create_folder(
        drive,
        "Applications",
        root_id
    )

    job_folder_id = get_or_create_folder(
        drive,
        f"{safe_company}_{job_id}",
        applications_id
    )

    result = upload_pdf(
        drive,
        pdf_path,
        job_folder_id
    )

    result["folder_id"] = job_folder_id

    result["folder_url"] = (
        f"https://drive.google.com/drive/folders/"
        f"{job_folder_id}"
    )

    result["uploaded_at"] = datetime.now(
        timezone.utc
    ).isoformat()

    return result


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument("--job-id", required=True)
    parser.add_argument("--company", required=True)
    parser.add_argument("--pdf", required=True)

    args = parser.parse_args()

    result = upload_application_resume(
        args.job_id,
        args.company,
        args.pdf
    )

    print("\nUPLOAD REPORT")
    print("=" * 50)
    print("File ID:", result["id"])
    print("Filename:", result["name"])
    print("Drive URL:", result["url"])
    print("Folder URL:", result["folder_url"])
    print("Upload status: SUCCESS")
