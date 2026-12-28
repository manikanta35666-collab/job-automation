"""Restore original job descriptions (from the owner-only Drive Sheet backup taken before the 2026-12-07 10:57 run)
for jobs whose evaluation or resume was based on them. Only the 'Job description' cell of the listed rows changes."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sheets_sync import connect  # noqa: E402
from documents.drive_storage import connect_drive, find_file  # noqa: E402
BACKUP = "sheet_backup_20261207T105112Z.json"
IDS = ["63b13f06f856b98254583c0a", "a7cb91b3d5bdbe220e0be927", "e08c6f212236805d79289739"]
drive = connect_drive()
F = "application/vnd.google-apps.folder"
state = find_file(drive, "Job_Automation_V11_Private_State", "root", F)
sub = find_file(drive, "sheet_backups", state["id"], F)
item = find_file(drive, BACKUP, sub["id"])
d = json.loads(drive.files().get_media(fileId=item["id"]).execute())
h, *rows = d["tabs"]["Jobs"]["values"]
orig = {r[h.index("Job ID")]: r[h.index("Job description")] for r in rows}
ws = connect().worksheet("Jobs")
header = ws.row_values(1)
ids = ws.col_values(header.index("Job ID") + 1)
col = header.index("Job description") + 1
for jid in IDS:
    row = ids.index(jid) + 1
    ws.update_cell(row, col, orig[jid])
    print("restored original job description:", jid, len(orig[jid]))
