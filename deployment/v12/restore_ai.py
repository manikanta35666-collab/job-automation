"""Restore the AI Results rows of evaluations that were overwritten by local-only results on 2026-12-07
(Famedly, Statista), from the owner-only Drive backup taken at 10:07 UTC before any V12.2 change.
Only those two rows (columns A:N) are written; every other row is untouched."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sheets_sync import connect  # noqa: E402
from documents.drive_storage import connect_drive, find_file  # noqa: E402
BACKUP = "sheet_backup_20261207T100743Z.json"
NAMES = {"Famedly GmbH": "Product Manager Healthcare", "Statista": "Senior Platform Product Manager"}
drive = connect_drive(); F = "application/vnd.google-apps.folder"
state = find_file(drive, "Job_Automation_V11_Private_State", "root", F)
item = find_file(drive, BACKUP, find_file(drive, "sheet_backups", state["id"], F)["id"])
d = json.loads(drive.files().get_media(fileId=item["id"]).execute())
h, *rows = d["tabs"]["AI Results"]["values"]
old = {r[0]: r + [""] * (len(h) - len(r)) for r in rows
       if any(r[h.index("Company")] == c and r[h.index("Title")].startswith(t) for c, t in NAMES.items())}
assert len(old) == 2, old.keys()
ws = connect().worksheet("AI Results")
assert ws.row_values(1) == h, "AI Results header changed; not restoring"
ids = ws.col_values(1)
for jid, values in old.items():
    row = ids.index(jid) + 1
    ws.update(range_name=f"A{row}:N{row}", values=[values[:14]], value_input_option="RAW")
    print("restored evaluation:", values[1], "|", values[2][:40], "| score", values[3], values[4])
