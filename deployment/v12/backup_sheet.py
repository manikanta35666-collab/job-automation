"""Read-only backup of every tab of the production spreadsheet (displayed values AND formulas).
Writes sheet_backup_<UTC>.json to the output directory and uploads the same file to the owner-only Drive state
folder (Job_Automation_V11_Private_State/sheet_backups). Nothing in the spreadsheet is modified."""
import json, sys, hashlib
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "deployment"))
from sheets_sync import connect  # noqa: E402

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
ss = connect()
stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
data = {"spreadsheet_title": ss.title, "taken_utc": stamp, "tabs": {}}
for ws in ss.worksheets():
    vals = ws.get_all_values()
    forms = ws.get(value_render_option="FORMULA")
    data["tabs"][ws.title] = {"sheet_id": ws.id, "rows": len(vals), "values": vals, "formulas": forms}
    print(f"{ws.title}: {len(vals)} rows x {max((len(r) for r in vals), default=0)} cols")
blob = json.dumps(data, ensure_ascii=False).encode()
name = f"sheet_backup_{stamp}.json"
(out / name).write_bytes(blob)
print("sha256", hashlib.sha256(blob).hexdigest(), "bytes", len(blob))
import restore_v11 as R
from documents.drive_storage import connect_drive, find_file
from googleapiclient.http import MediaInMemoryUpload
drive = connect_drive()
FOLDER = "application/vnd.google-apps.folder"
state = find_file(drive, "Job_Automation_V11_Private_State", "root", FOLDER)
sub = find_file(drive, "sheet_backups", state["id"], FOLDER) or drive.files().create(
    body={"name": "sheet_backups", "mimeType": FOLDER, "parents": [state["id"]]}, fields="id").execute()
R.private(drive, sub["id"])
f = drive.files().create(body={"name": name, "parents": [sub["id"]]}, media_body=MediaInMemoryUpload(blob, mimetype="application/json"), fields="id").execute()
R.private(drive, f["id"])
print("Drive backup:", "Job_Automation_V11_Private_State/sheet_backups/" + name)
