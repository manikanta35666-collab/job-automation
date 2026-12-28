"""Launch smoke test: create the Manual Jobs tab (if missing) and add two labelled test rows built from vacancies
already in the Jobs sheet, so no new vacancy is invented and duplicate linking is exercised.
  Row A: URL only, Action "Generate resume"  (the Sport Alliance payments PM job; URL retrieval + resume + Drive)
  Row B: pasted JD only, Action "Evaluate"   (IDnow Trust Services; JD ingestion + IDnow-class paid evaluation)
Rows are never duplicated: an existing smoke row with the same note is left as it is.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sheets_sync import connect  # noqa: E402
from deployment.v12 import manual_jobs as M  # noqa: E402

NOTE = "Launch smoke test row (created by Claude on 2026-12-07); you can delete it."
ss = connect()
ws = M.ensure_tab(ss)
values = ws.get_all_values()
if any(NOTE in " ".join(r) for r in values[1:]) or sum(1 for r in values[1:] if any(r)) >= 2:
    for i, r in enumerate(values[1:], start=2):
        d = dict(zip(M.HEADERS, r + [""] * 15))
        if NOTE in d["Notes"] and d["Processing Status"] == "Needs job description":
            ws.update_cell(i, M.COL["Processing Status"], "Retry")
            print("smoke row", i, "set to Retry")
    print("smoke rows already present; nothing added")
    sys.exit(0)
jobs = ss.worksheet("Jobs").get_all_records()
a = next(j for j in jobs if "sport alliance" in str(j["Company"]).lower() and "payments" in str(j["Title"]).lower())
b = next(j for j in jobs if "idnow" in str(j["Company"]).lower() and "trust services" in str(j["Title"]).lower())
ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
rows = [["", "", "", "", a["URL"], "", "Generate resume", "Pending", "", "", "", "", NOTE, ts, ""],
        ["", b["Company"], b["Title"], b["Location"], "", b["Job description"], "Evaluate", "Pending", "", "", "", "", NOTE, ts, ""]]
ws.append_rows(rows, value_input_option="RAW")
print("added 2 smoke rows: URL-only Generate resume (", a["Company"], ") and pasted-JD Evaluate (", b["Company"], ")")
