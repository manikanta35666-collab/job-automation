"""Isolate stage-cache entries written by the V12 dry runs BEFORE the cache-identity fix (cf6d48d).

Those runs (47522245053 local, 47522857803 hybrid; 2026-12-05 12:53-13:09 UTC) stored match outputs under
un-namespaced stage keys in the private state folder. Nothing else wrote to that folder in that window
(no V11 production run). This script moves exactly those entries into a quarantine subfolder; it never
deletes. A moved file is no longer found by DriveStore (lookups are by name inside the state folder), so
the entries are invalidated; moving them back restores them. The budget ledger, the storage probe and every
entry created outside the window (all V11 production caches and the post-fix V12 entries) are untouched.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = "Job_Automation_V11_Private_State"
QUARANTINE = "quarantine_v12_prefix_cache_20261205"
WINDOW = ("2026-12-05T12:53:00Z", "2026-12-05T13:09:00Z")
PROTECTED_PREFIXES = ("ledger-", "v112-", "archive-")
FOLDER = "application/vnd.google-apps.folder"


def main(apply):
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "deployment"))
    import restore_v11 as R
    from documents.drive_storage import connect_drive, find_file
    drive = connect_drive()
    state = find_file(drive, STATE, "root", FOLDER)
    if state is None:
        raise SystemExit("State folder not found")
    R.private(drive, state["id"])
    files, token = [], None
    while True:
        res = drive.files().list(q=f"'{state['id']}' in parents and trashed = false", spaces="drive",
                                 fields="nextPageToken,files(id,name,mimeType,createdTime,modifiedTime)", pageSize=1000,
                                 pageToken=token).execute()
        files += res.get("files", [])
        token = res.get("nextPageToken")
        if not token:
            break
    files = [f for f in files if f["mimeType"] != FOLDER]
    in_window = lambda t: WINDOW[0] <= t.replace(".000Z", "Z")[:19] + "Z" < WINDOW[1]  # noqa: E731
    target = [f for f in files if in_window(f["createdTime"]) and not f["name"].startswith(PROTECTED_PREFIXES)]
    prefix = lambda n: n.split("-")[0] if "-" in n else n[:8]  # noqa: E731
    summary = {"state_files": len(files), "in_window": len(target),
               "in_window_by_prefix": {p: sum(1 for f in target if prefix(f["name"]) == p) for p in sorted({prefix(f["name"]) for f in target})},
               "kept_by_prefix": {p: sum(1 for f in files if f not in target and prefix(f["name"]) == p)
                                  for p in sorted({prefix(f["name"]) for f in files if f not in target})},
               "window_utc": WINDOW, "applied": apply}
    if apply and target:
        q = find_file(drive, QUARANTINE, state["id"], FOLDER)
        qid = q["id"] if q else drive.files().create(body={"name": QUARANTINE, "mimeType": FOLDER, "parents": [state["id"]]},
                                                     fields="id").execute()["id"]
        R.private(drive, qid)
        for f in target:
            drive.files().update(fileId=f["id"], addParents=qid, removeParents=state["id"], fields="id").execute()
        left = [f for f in target if find_file(drive, f["name"], state["id"])]
        summary["moved"] = len(target) - len(left)
        summary["still_visible_to_cache"] = len(left)
        manifest = json.dumps({"moved": [{"name": f["name"], "created": f["createdTime"]} for f in target], **summary}, indent=1)
        from googleapiclient.http import MediaInMemoryUpload
        drive.files().create(body={"name": "QUARANTINE_MANIFEST.json", "parents": [qid]},
                             media_body=MediaInMemoryUpload(manifest.encode(), mimetype="application/json"), fields="id").execute()
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main("--apply" in sys.argv)
