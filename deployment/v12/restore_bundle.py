"""Restore the frozen Config C bundle from private Drive storage (read-only, no retraining).

Source: My Drive/Job_Automation/V11_Deployment/Local_Evaluation/V11.7_Config_C (written once by
experiments/ml/engine/archive.py upload, approval 9caece09...). Every file is checked against the
archived checksums.sha256 (whose own hash must equal FROZEN_ENGINE.json archive_checksums_sha256) and every model file against
experiments/ml/engine/FROZEN_ENGINE.json. Folders and files must be owner-only. The bundle holds
JD-derived vocabulary, so it is written only to runner temp storage and deleted after the run.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVE_PATH = ("Job_Automation", "V11_Deployment", "Local_Evaluation", "V11.7_Config_C")
FOLDER = "application/vnd.google-apps.folder"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main(out):
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "deployment"))
    import restore_v11 as R
    from documents.drive_storage import connect_drive, find_file
    drive = connect_drive()
    parent = "root"
    for part in DRIVE_PATH:
        item = find_file(drive, part, parent, FOLDER)
        if item is None:
            raise SystemExit("Config C archive folder not found: " + "/".join(DRIVE_PATH))
        parent = item["id"]
    R.private(drive, parent)

    def read(name):
        pid = parent
        for part in Path(name).parent.parts:
            item = find_file(drive, part, pid, FOLDER)
            if item is None:
                raise SystemExit("Missing archive folder for " + name)
            pid = item["id"]
        item = find_file(drive, Path(name).name, pid)
        if item is None:
            raise SystemExit("Missing archive file " + name)
        R.private(drive, item["id"])
        return drive.files().get_media(fileId=item["id"]).execute()

    bundle = json.loads((ROOT / "experiments/ml/engine/FROZEN_ENGINE.json").read_text())["canonical_model_bundle"]
    frozen = bundle["files_sha256"]
    lines = read("checksums.sha256")
    approval = sha(lines)
    if approval != bundle["archive_checksums_sha256"]:
        raise SystemExit("Archived checksum list differs from the approved archive")
    out = Path(out)
    n = 0
    for line in lines.decode().splitlines():
        h, name = line.split("  ", 1)
        if not name.startswith("models/config_c/"):
            continue
        data = read(name)
        if sha(data) != h:
            raise SystemExit("Checksum mismatch: " + name)
        short = name[len("models/config_c/"):]
        if short in frozen and frozen[short] != h:
            raise SystemExit("Archive differs from FROZEN_ENGINE.json: " + short)
        target = out / short
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        n += 1
    missing = [k for k in frozen if not (out / k).is_file()]
    if missing:
        raise SystemExit(f"Frozen bundle files missing from archive: {missing}")
    print(json.dumps({"restored": n, "archive_approval": approval[:16], "frozen_files_verified": sorted(frozen)}))


if __name__ == "__main__":
    main(sys.argv[1])
