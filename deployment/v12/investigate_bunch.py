"""Read-only: list the Drive folder recorded for the bunch application and any bunch files in Generated_Resumes."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from documents.drive_storage import connect_drive  # noqa: E402
drive = connect_drive()
def ls(q):
    return drive.files().list(q=q, spaces="drive", fields="files(id,name,mimeType,createdTime,size)", pageSize=200).execute().get("files", [])
for f in ls("'YOUR_DRIVE_FILE_ID_5' in parents and trashed=false"):
    print("bunch folder:", f["name"], f["mimeType"], f["createdTime"], f.get("size"))
for f in ls("name contains 'bunch' and trashed=false"):
    print("named bunch:", f["name"], f["mimeType"], f["createdTime"], f.get("size"))
for f in ls("fullText contains 'a0760e53e769d2cfda3d4e5b' and trashed=false"):
    print("mentions job id:", f["name"], f["mimeType"], f["createdTime"])
