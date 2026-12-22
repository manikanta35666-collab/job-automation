"""Restore ONLY requirement_engine.py (V9.4.0) from the pinned private V11 runtime, for contract tests.

Uses the existing authorized mechanism (deployment/restore_v11.py helpers: owner-only folder and
file checks, size limits, pinned runtime checksum, safe zip reading). Unlike the production
restore, it never downloads the private knowledge/index bundle. The file is written owner-only
to $RUNNER_TEMP/v94-contract and must be deleted after the tests (the workflow does this).
"""
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def main():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "deployment"))
    import restore_v11 as R
    from documents.drive_storage import connect_drive, find_file
    from experiments.ml.engine.v94_adapter import CONTRACT_SHA256
    drive = connect_drive()
    found = find_file(drive, "Job_Automation_V11_Private_State", "root", "application/vnd.google-apps.folder")
    R.check(found is not None, "Private release folder not found")
    R.private(drive, found["id"])
    code = R.get(drive, found["id"], R.CODE_NAME, 2_000_000)
    R.check(R.sha(code) == R.CODE_SHA, "Pinned runtime checksum mismatch")
    files = R.read_zip(code, 2_000_000)
    matches = [k for k in files if k.rsplit("/", 1)[-1] == "requirement_engine.py"]
    R.check(len(matches) == 1, "requirement_engine.py not found exactly once in the pinned runtime")
    content = files[matches[0]]
    R.check(hashlib.sha256(content).hexdigest() == CONTRACT_SHA256, "requirement_engine.py differs from the pinned 9.4.0 contract")
    out = Path(os.environ["RUNNER_TEMP"]) / "v94-contract"
    out.mkdir(mode=0o700, exist_ok=False)
    target = out / "requirement_engine.py"
    target.write_bytes(content)
    target.chmod(0o600)
    print("Pinned V9.4.0 contract restored (checksum verified); no other private files downloaded.")


if __name__ == "__main__":
    main()
