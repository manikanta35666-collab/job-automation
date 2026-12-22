"""Replay only the original development sample. No live Sheets or paid AI."""
import hashlib,json
from collections import Counter
from pathlib import Path
from jd_extraction import extract,VERSION

BASE_SHA="d93ae6d6f04ee8a2c8963fd903dc89f752e672c2eee194f08c0bfc92dc9a56ef"
def main():
    source=Path("frozen_v1171")
    out=Path("benchmark_v1171");out.mkdir(exist_ok=True)
    manifest=json.loads((source/"manifest.json").read_text())
    raw=(source/"all_extractions.jsonl").read_bytes()
    if hashlib.sha256(raw).hexdigest()!=BASE_SHA or manifest["snapshot_sha256"]!=BASE_SHA:
        raise RuntimeError("Frozen snapshot hash mismatch")
    dev=[json.loads(line) for line in (source/"development.jsonl").read_text().splitlines()]
    expected=[r for r in manifest["selected"] if r["split"]=="development"]
    holdout_groups={i for r in manifest["selected"] if r["split"]=="holdout" for i in r["group_ids"]}
    if len(dev)!=30 or [r["job_id"] for r in dev]!=[r["job_id"] for r in expected]:
        raise RuntimeError("Development split mismatch")
    baseline={r["Job ID"]:r for r in map(json.loads,raw.splitlines())}
    counts=Counter();before=Counter();reasons=Counter();results=[]
    flagged=[]
    for j in baseline.values():
        d=j["extraction"]["diagnostics"]
        if d["needs_review"] and not d["no_headings"]:flagged.append(j["Job ID"])
    for row,meta in zip(dev,expected):
        j=row["job"];old=baseline[row["job_id"]]
        if row["group_ids"]!=meta["group_ids"] or set(row["group_ids"])&holdout_groups or j!=old:
            raise RuntimeError("Frozen development row mismatch or split overlap")
        if hashlib.sha256(j["Job description"].encode()).hexdigest()!=j["raw_sha256"]:
            raise RuntimeError("JD hash mismatch")
        new=extract(j["Job description"])
        for label,p,c in [("before",j["extraction"],before),("after",new,counts)]:
            d=p["diagnostics"];c["jobs"]+=1
            c["requirements"]+=len(p["requirements"])
            for k in ("no_headings","needs_review"):c[k]+=int(d[k])
            for k in ("mandatory_count","mixed_count"):c[k]+=d[k]
            if not d["mandatory_count"]:c["zero_mandatory"]+=1
            for r in p["requirements"]:
                assert p["normalized_text"][r["start"]:r["end"]]==r["quote"]
                c["kind_"+r["kind"]]+=1
        reasons.update(new["diagnostics"]["review_reasons"])
        results.append({"job_id":row["job_id"],"company":j["Company"],"title":j["Title"],"baseline":j["extraction"]["diagnostics"],"current":new["diagnostics"],"job":j,"new_extraction":new})
    (out/"development_comparison.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in results))
    (out/"baseline_flagged_job_ids.txt").write_text("\n".join(sorted(flagged))+"\n")
    report={"version":VERSION,"frozen_snapshot_sha256":BASE_SHA,"before":dict(before),"after":dict(counts),"review_reasons":dict(reasons),"baseline_flagged_ids":len(flagged),"holdout_reparsed":0,"label_status":"unlabeled; counts are not accuracy"}
    (out/"comparison.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    print("Read-only frozen development replay; zero AI calls; no production writes.")
if __name__=="__main__":main()
