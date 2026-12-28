"""Build the V11.4 private knowledge bundle (V8.4 knowledge) on the runner.

Input: deployment/v12/kb_transfer.enc (AES-256 encrypted zip of the V8.4 knowledge files with
email/phone blanked); hidden Sheet tab `_kb_transfer` holds the passphrase (A1) and plaintext sha256 (B1). Contact fields are merged back from the pinned
V11.3 knowledge restored by deployment/restore_v11.py, the knowledge is validated with the
pinned Knowledge class, the index is rebuilt (unchanged documents reuse their V11.3 vectors,
new documents are embedded once), and the result replaces knowledge/ and index/ in
$RUNNER_TEMP/v11-private for this run.

  build            apply in place for this run only (no Drive writes)
  build --upload   additionally upload v114-private-knowledge-index.zip (never overwrites)
  --clear-tab      after a verified upload, clear the transfer tab

Nothing private is printed: only counts, versions and checksums.
"""
import base64, hashlib, io, json, os, sys, zipfile
from pathlib import Path

EXPECTED_SOURCE_SHA = os.environ.get("KB_SOURCE_SHA", "53a655ff919e83946c4a564f25ac3f059a84af1227af226480ef05910953beaa")
FILES = ["profile/master_profile.json", "confirmed_facts.json", "confirmed_metrics.json",
         "role_strategies.json", "tailoring_rules.json", "projects.json"]
ZIP_NAME = os.environ.get("KB_ZIP_NAME", "v115-private-knowledge-index.zip")
RELEASE = os.environ.get("KB_RELEASE", "11.5.0")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    project = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root = Path(os.environ["RUNNER_TEMP"]) / "v11-private"
    import numpy as np
    # Pinned engines first (PYTHONPATH): the repo's own `ai` package would shadow the engines' `ai`.
    from ai.knowledge_retrieval import Knowledge
    import hybrid_retrieval as hy
    import pipeline as p
    import requirement_engine as req
    sys.path.append(str(project))

    from sheets_sync import connect
    ss = connect()
    ws = ss.worksheet("_kb_transfer")
    a1, b1 = (ws.get("A1:B1") or [["", ""]])[0][:2]
    # A1 holds the passphrase for the encrypted transfer file (the 25 KB base64 did not survive transcription).
    import subprocess
    enc = Path(__file__).resolve().parent / "kb_transfer.enc"
    raw = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-in", str(enc), "-pass", "env:KBK"],
                         env={**os.environ, "KBK": a1.strip()}, capture_output=True, check=True).stdout
    assert sha(raw) == b1 == EXPECTED_SOURCE_SHA, "Transfer checksum mismatch"
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = set(z.namelist()) - {n for n in z.namelist() if n.endswith("/")}
        assert names == set(FILES), "Unexpected transfer contents"
        new = {n: z.read(n) for n in FILES}

    old_profile = json.loads((root / "knowledge/profile/master_profile.json").read_text())
    prof = json.loads(new["profile/master_profile.json"])
    for k in ("email", "phone"):
        assert not prof["personal_information"].get(k), "Transfer should have blank " + k
        prof["personal_information"][k] = old_profile["personal_information"][k]
    new["profile/master_profile.json"] = (json.dumps(prof, ensure_ascii=False, indent=2) + "\n").encode()

    old_kb = Knowledge(root / "knowledge")
    old_meta = json.loads((root / "index/index_metadata.json").read_text())
    old_vec = np.load(root / "index/vectors.npy", allow_pickle=False)
    assert old_meta["documents"] == hy.build_documents(old_kb)

    staging = root / "knowledge_v114"
    for n, b in new.items():
        t = staging / n
        t.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        t.write_bytes(b)
        t.chmod(0o600)
    kb = Knowledge(staging)
    docs = hy.build_documents(kb)
    have = {d["embedding_text"]: old_vec[i] for i, d in enumerate(old_meta["documents"])}
    missing = list(dict.fromkeys(d["embedding_text"] for d in docs if d["embedding_text"] not in have))
    print("Knowledge", old_kb.version[:12], "->", kb.version[:12], "| documents", len(old_meta["documents"]), "->", len(docs),
          "| new embeddings", len(missing), flush=True)
    if missing:
        store = p.private_store(project)
        client = p.ac.make_client(store, daily_usd=3, monthly_usd=40, rpm=30, max_requests=10, namespace="v11")
        for i in range(0, len(missing), 64):
            batch = missing[i:i + 64]
            resp = client.embeddings.create(model=hy.MODEL, dimensions=hy.DIM, input=batch)
            for t, r in zip(batch, resp.data):
                assert hy.valid_vector(r.embedding)
                v = np.asarray(r.embedding, dtype=np.float32)
                have[t] = v / np.linalg.norm(v)
    vec = np.stack([np.asarray(have[d["embedding_text"]], dtype=np.float32) for d in docs]).astype(np.float32)
    assert np.allclose(np.linalg.norm(vec, axis=1), 1, atol=1e-5)
    buf = io.BytesIO()
    np.save(buf, vec, allow_pickle=False)
    vbytes = buf.getvalue()
    meta = {"version": old_meta["version"], "knowledge_version": kb.version, "model": hy.MODEL, "dimensions": hy.DIM,
            "vector_sha256": sha(vbytes), "documents": docs}
    mbytes = json.dumps(meta, ensure_ascii=False).encode()

    files = {"knowledge/" + n: b for n, b in new.items()}
    files.update({"index/index_metadata.json": mbytes, "index/vectors.npy": vbytes})
    manifest = {"release": RELEASE, "knowledge_version": kb.version, "files": {k: sha(v) for k, v in sorted(files.items())},
                "note": "V8.6 knowledge (confirmations 2026-12-09 to 2026-12-11); built on runner from the owner transfer"}

    # Apply for this run: replace knowledge/ and index/ in place.
    for name, content in files.items():
        t = root / name
        t.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        t.write_bytes(content)
        t.chmod(0o600)
    import shutil
    shutil.rmtree(staging)
    req.load_index(Knowledge(root / "knowledge"), root / "index")
    print("Applied V11.4 knowledge and index for this run:", kb.version, flush=True)

    if "--upload" in sys.argv:
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(files):
                z.writestr(name, files[name])
            z.writestr("manifest.json", json.dumps(manifest, indent=1))
        data = zbuf.getvalue()
        from documents.drive_storage import connect_drive, find_file
        from googleapiclient.http import MediaIoBaseUpload
        drive = connect_drive()
        folder = find_file(drive, "Job_Automation_V11_Private_State", "root", "application/vnd.google-apps.folder")["id"]
        q = f"name = '{ZIP_NAME}' and '{folder}' in parents and trashed = false"
        exists = drive.files().list(q=q, spaces="drive", fields="files(id)").execute().get("files", [])
        if exists:
            print("Upload skipped: a V11.4 bundle already exists (never overwritten)", flush=True)
        else:
            f = drive.files().create(body={"name": ZIP_NAME, "parents": [folder], "mimeType": "application/zip"},
                                     media_body=MediaIoBaseUpload(io.BytesIO(data), mimetype="application/zip", resumable=False),
                                     fields="id,size").execute()
            got = drive.files().get_media(fileId=f["id"]).execute()
            assert sha(got) == sha(data), "Upload verification failed"
            print("Uploaded", ZIP_NAME, "sha256", sha(data), "knowledge", kb.version, flush=True)
            if "--clear-tab" in sys.argv:
                ws.batch_clear(["A1:B1"])
                print("Transfer tab cleared", flush=True)


if __name__ == "__main__":
    main()
