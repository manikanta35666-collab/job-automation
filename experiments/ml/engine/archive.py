"""Durable private storage for the exact trained Config C bundle (no retraining).

  prepare  download artifact <id> from run <run>, verify every hash against the run's own
           frozen_engine_run.json and bundle manifest, assemble the archive folder and
           checksums.sha256. Read-only; nothing is written to Drive.
  upload   write the prepared folder to My Drive/Job_Automation/V11_Deployment/Local_Evaluation/
           V11.7_Config_C. Refuses unless --approve equals the sha256 of checksums.sha256 shown by
           `prepare`, the target folder is new or holds identical files, and every created file is
           owner-only. Uses the existing drive.file OAuth client (documents/drive_storage.py).

The bundle contains JD-derived vocabulary: private storage only, never public, never in git.
"""
import argparse
import hashlib
import io
import json
import subprocess
import zipfile
from pathlib import Path

REPO = "YOUR_GITHUB_USER/job-automation"
DEFAULT_RUN, DEFAULT_ARTIFACT, DEFAULT_COMMIT = "47507679020", "15927133838", "088438e34590efbef7855006ca320e92c3fd5a65"
DRIVE_PATH = ("Job_Automation", "V11_Deployment", "Local_Evaluation", "V11.7_Config_C")
ROOT = Path(__file__).resolve().parents[3]
DOCS = ["experiments/ml/engine/FROZEN_ENGINE.json", "experiments/ml/engine/DEPLOYMENT.md",
        "experiments/ml/requirements-ml.txt", "experiments/ml/requirements-minilm.txt"]


def sha(b):
    return hashlib.sha256(b).hexdigest()


def git_show(commit, path):
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{path}"], check=True, capture_output=True).stdout


def prepare(run, artifact, commit, out):
    meta = json.loads(subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{artifact}"], check=True,
                                     capture_output=True, text=True).stdout)
    if str(meta["workflow_run"]["id"]) != run or meta["expired"]:
        raise SystemExit("Artifact does not belong to the run, or has expired")
    if meta["workflow_run"]["head_sha"] != commit:
        raise SystemExit("Artifact was not built from the frozen commit")
    raw = subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{artifact}/zip"], check=True, capture_output=True).stdout
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for i in z.infolist():
            if not i.is_dir():
                files[i.filename] = z.read(i)
    run_info = json.loads(files["frozen_engine_run.json"])
    bundle = json.loads(files["models/config_c/manifest.json"])
    if run_info["differences"]:
        raise SystemExit("The artifact's own freeze check reported differences")
    if sha(files["models/config_c/manifest.json"]) != run_info["model_bundle"]["manifest_sha256"]:
        raise SystemExit("Bundle manifest hash mismatch")
    for route, f in bundle["files"].items():
        if sha(files[f"models/config_c/{f['file']}"]) != f["sha256"]:
            raise SystemExit(f"Model file hash mismatch: {route}")
    out = Path(out)
    if out.exists():
        raise SystemExit(f"{out} exists; use a fresh folder")
    keep = {k: v for k, v in files.items() if k.startswith("models/config_c/") or k in (
        "frozen_engine_run.json", "review_calibration/review_calibration.json", "engine_eval/engine_evaluation.json")}
    for path in DOCS:  # documents exactly as frozen at the bundle's commit
        keep[Path(path).name] = git_show(commit, path)
    provenance = {"repository": REPO, "workflow_run": run, "artifact_id": artifact, "artifact_name": meta["name"],
                  "artifact_created": meta["created_at"], "artifact_expires": meta["expires_at"], "commit": commit,
                  "dataset": {k: bundle[k] for k in ("dataset_version", "dataset_id", "labels_sha256")},
                  "annotation_provenance": bundle["annotation_provenance"], "human_verified": bundle["human_verified"],
                  "encoders": {r: f["encoder"] for r, f in bundle["files"].items()}, "sklearn": bundle["sklearn"],
                  "retrained": False, "contains": "JD-derived vocabulary; private storage only"}
    keep["provenance.json"] = json.dumps(provenance, indent=2).encode()
    for name, content in keep.items():
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    lines = "".join(f"{sha(keep[n])}  {n}\n" for n in sorted(keep))
    (out / "checksums.sha256").write_text(lines, encoding="utf-8")
    approval = sha(lines.encode())
    print(json.dumps({"prepared": str(out), "files": len(keep) + 1, "bytes": sum(map(len, keep.values())),
                      "approve_with": approval, "drive_target": "/".join(DRIVE_PATH)}, indent=2))


def upload(folder, approve):
    folder = Path(folder)
    lines = (folder / "checksums.sha256").read_text(encoding="utf-8")
    if sha(lines.encode()) != approve:
        raise SystemExit("--approve does not match checksums.sha256; re-run prepare and approve that hash")
    entries = [line.split("  ", 1) for line in lines.splitlines()]
    for h, name in entries:
        if sha((folder / name).read_bytes()) != h:
            raise SystemExit(f"Local file changed after approval: {name}")
    import sys
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "deployment"))
    import restore_v11 as R
    from documents.drive_storage import connect_drive, find_file, get_or_create_folder
    from googleapiclient.http import MediaInMemoryUpload
    drive = connect_drive()
    parent = "root"
    for part in DRIVE_PATH:
        parent = get_or_create_folder(drive, part, parent)
    R.private(drive, parent)
    targets = {"": parent}
    for h, name in entries + [(None, "checksums.sha256")]:
        sub = str(Path(name).parent) if Path(name).parent != Path(".") else ""
        if sub not in targets:
            pid = parent
            for part in Path(sub).parts:
                pid = get_or_create_folder(drive, part, pid)
            targets[sub] = pid
        data = (folder / name).read_bytes()
        existing = find_file(drive, Path(name).name, targets[sub])
        if existing:
            remote = drive.files().get(fileId=existing["id"], fields="sha256Checksum,size").execute()
            if remote.get("sha256Checksum") != sha(data):
                raise SystemExit(f"Drive already holds a different {name}; refusing to overwrite")
            continue
        created = drive.files().create(body={"name": Path(name).name, "parents": [targets[sub]]},
                                       media_body=MediaInMemoryUpload(data, mimetype="application/octet-stream"),
                                       fields="id,sha256Checksum").execute()
        if created.get("sha256Checksum") not in (None, sha(data)):
            raise SystemExit(f"Upload checksum mismatch: {name}")
        R.private(drive, created["id"])
    print(json.dumps({"uploaded_to": "/".join(DRIVE_PATH), "files": len(entries) + 1, "approved": approve}, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("prepare", "upload"))
    ap.add_argument("--run", default=DEFAULT_RUN)
    ap.add_argument("--artifact", default=DEFAULT_ARTIFACT)
    ap.add_argument("--commit", default=DEFAULT_COMMIT)
    ap.add_argument("--folder", default="V11.7_Config_C")
    ap.add_argument("--approve")
    a = ap.parse_args()
    if a.command == "prepare":
        prepare(a.run, a.artifact, a.commit, a.folder)
    else:
        if not a.approve:
            raise SystemExit("upload requires --approve <sha256 printed by prepare>")
        upload(a.folder, a.approve)


if __name__ == "__main__":
    main()
