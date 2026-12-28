"""Read-only: print the Manual Jobs rows (without job descriptions) for verification."""
import sys
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sheets_sync import connect  # noqa: E402
from deployment.v12 import manual_jobs as M  # noqa: E402
ws = connect().worksheet(M.TAB)
for i, r in enumerate(ws.get_all_values()[1:], start=2):
    d = dict(zip(M.HEADERS, r + [""] * 15))
    print(i, "|", d["ID"][:10], "|", d["Company"][:25], "|", d["Job Title"][:40], "| url:", urlsplit(d["Job URL"]).netloc + urlsplit(d["Job URL"]).path[:60],
          "|", d["Action"], "|", d["Processing Status"], "|", d["Professional Fit Score"], "|", d["Recommendation"], "|", d["Resume Link"][:60], "|", d["Notes"][:220])
