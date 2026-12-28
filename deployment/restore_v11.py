"""Restore the pinned V11 runtime and owner-only knowledge into runner temp storage."""
import hashlib
import io
import json
import os
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

CODE_SHA = "f2074170b5fc13dc2d7820ef85401c7afb3f80be3a91d3401a3701d49ce01055"
# V11.6: V8.7 knowledge (build 49328252251). V11.5: V8.6 knowledge (confirmations to 2026-12-11); V11.4: V8.4 knowledge (2026-12-09 confirmations), built on the runner from the V11.3 index.
KNOWLEDGE = "2e8d474fe5383b67b16649e7fa767a02c2ff980e2833b4cf6c5fbdefcceb7407"
DATA_SHA = "89926c644934b045f6726c4d88a5905851f43a1b721d45378751175e0851e495"
CODE_NAME = "v113-runtime-" + CODE_SHA[:16] + ".zip"
DATA_NAME = "v116-private-knowledge-index.zip"
DATA_FILES = {
    "knowledge/profile/master_profile.json", "knowledge/confirmed_facts.json",
    "knowledge/confirmed_metrics.json", "knowledge/role_strategies.json",
    "knowledge/tailoring_rules.json", "knowledge/projects.json",
    "index/index_metadata.json", "index/vectors.npy",
}

def check(ok, message):
    if not ok:
        raise ValueError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def private(drive, fid):
    r = drive.permissions().list(fileId=fid, fields="nextPageToken,permissions(type,role)", pageSize=100).execute()
    rows = r.get("permissions", [])
    check(rows and not r.get("nextPageToken") and all(x.get("type") == "user" and x.get("role") == "owner" for x in rows), "Release folder or file is not owner-only")

def get(drive, folder, name, maximum):
    r = drive.files().list(q=f"name = '{name}' and '{folder}' in parents and trashed = false", spaces="drive", fields="nextPageToken,files(id,size,mimeType)", pageSize=100).execute()
    rows = r.get("files", [])
    check(len(rows) == 1 and not r.get("nextPageToken"), "Missing or ambiguous private release: " + name)
    item = rows[0]
    check(item.get("mimeType") == "application/zip" and 0 < int(item.get("size", 0)) <= maximum, "Invalid release file")
    private(drive, item["id"])
    content = drive.files().get_media(fileId=item["id"]).execute()
    check(len(content) == int(item["size"]), "Release size mismatch")
    return content

def read_zip(raw, maximum):
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        check(sum(i.file_size for i in z.infolist()) <= maximum, "Release expanded size exceeds limit")
        for i in z.infolist():
            p = PurePosixPath(i.filename)
            check(not i.is_dir() and not p.is_absolute() and ".." not in p.parts and "\\" not in i.filename and not stat.S_ISLNK(i.external_attr >> 16), "Unsafe release member")
            check(i.filename not in files, "Duplicate release member")
            files[i.filename] = z.read(i)
    return files

def main():
    project = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project))
    from documents.drive_storage import connect_drive, find_file
    drive = connect_drive()
    found = find_file(drive, "Job_Automation_V11_Private_State", "root", "application/vnd.google-apps.folder")
    check(found is not None, "Run the Colab private release transfer first")
    folder = found["id"]
    private(drive, folder)
    code = get(drive, folder, CODE_NAME, 2_000_000)
    check(sha(code) == CODE_SHA, "Pinned runtime checksum mismatch")
    codefiles = read_zip(code, 2_000_000)
    check("engines/run_release.py" in codefiles and all(k.startswith("engines/") and k.endswith(".py") for k in codefiles), "Unexpected runtime files")
    raw_data = get(drive, folder, DATA_NAME, 20_000_000)
    check(sha(raw_data) == DATA_SHA, "Pinned private bundle checksum mismatch")
    datafiles = read_zip(raw_data, 20_000_000)
    manifest = json.loads(datafiles.pop("manifest.json"))
    check(set(datafiles) == DATA_FILES and set(manifest["files"]) == DATA_FILES, "Unexpected private bundle contents")
    check(manifest["release"] == "11.6.0" and manifest["knowledge_version"] == KNOWLEDGE, "Knowledge release mismatch")
    check(all(sha(v) == manifest["files"][k] for k, v in datafiles.items()), "Private bundle checksum mismatch")
    meta = json.loads(datafiles["index/index_metadata.json"])
    check(meta["knowledge_version"] == KNOWLEDGE and meta["vector_sha256"] == sha(datafiles["index/vectors.npy"]), "Index mismatch")
    root = Path(os.environ["RUNNER_TEMP"]) / "v11-private"
    root.mkdir(mode=0o700, exist_ok=False)
    for name, content in {**codefiles, **datafiles}.items():
        target = root / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(content)
        target.chmod(0o600)
    # Full-context writers use an independently pinned bundle. The legacy
    # vector engine retains its original, matching knowledge/index pair.
    overlay = get(drive, folder, "v16-82-owner-8052310288f1.zip", 1000000)
    check(sha(overlay) == "8052310288f14a2e037baf9b8b6e7a93dddb691fade1dc960415aa0aea48707f", "Full-context checksum mismatch")
    files = read_zip(overlay, 2000000)
    check(set(files) == {Path(k).name for k in DATA_FILES if k.startswith("knowledge/")}, "Unexpected full-context files")
    for name in sorted(DATA_FILES):
        if not name.startswith("knowledge/"): continue
        target = root / "fulltext" / Path(name).relative_to("knowledge")
        target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        record = json.loads(files[target.name])
        if target.name == "master_profile.json":
            check("personal_information" not in record, "Unexpected profile identity")
            record["personal_information"] = json.loads(datafiles[name])["personal_information"]
        target.write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        target.chmod(0o600)
    print("Pinned runtime and private bundle verified; no sensitive data printed.")

if __name__ == "__main__":
    main()
