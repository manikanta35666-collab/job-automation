"""Read-only frozen benchmark snapshot; no OpenAI, no Sheets writes."""
import csv,json,hashlib,random,os
from pathlib import Path
from collections import Counter,defaultdict
from jd_extraction import extract,VERSION
from vacancy_identity import related,name_key,title_key

SEED=11701
def read_jobs():
    from sheets_sync import connect
    ss=connect()
    ws=ss.worksheet("Jobs")
    # Existing schema contains 23 columns; one read, no writes.
    rows=ws.get("A1:W")
    if not rows:raise RuntimeError("Jobs tab empty")
    header=rows[0]
    required={"Job ID","Company","Title","Location","Job description","Relevance score","Priority"}
    if not required.issubset(header):raise RuntimeError("Jobs schema mismatch")
    jobs=[dict(zip(header,r+[""]*(len(header)-len(r)))) for r in rows[1:]]
    return [j for j in jobs if j.get("Job ID") and j.get("Job description","").strip()]

def group_jobs(jobs):
    # Conservative split-only grouping: same company/title stay together even
    # if distinct requisitions. This does not merge or alter production records.
    parent=list(range(len(jobs)))
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(jobs):
        for k in range(i):
            b=jobs[k]
            same=bool(name_key(a["Company"])) and name_key(a["Company"])==name_key(b["Company"]) and title_key(a["Title"])==title_key(b["Title"])
            if same or related(a,b):parent[root(i)]=root(k)
    groups=defaultdict(list)
    for i,j in enumerate(jobs):groups[root(i)].append(j)
    return list(groups.values())

def stratum(j):
    import re
    t=j["Title"];d=j["Job description"];p=j["Priority"]
    if re.search(r"\b(?:robotics|gnss|licensing|fund accounting|cybersecurity|geospatial|semiconductor|medical device|air.gapped)\b",t+" "+d,re.I):return "specialized"
    if p=="Manual review":return "eligibility_or_review"
    if j.get("Role category") in ("Secondary","Stretch") or p=="Low":return "adjacent_or_weak"
    if p=="High":return "high_baseline"
    return "medium_baseline"

def select(jobs):
    rng=random.Random(SEED);groups=group_jobs(jobs);buckets=defaultdict(list)
    # One representative per conservative duplicate group; split cannot leak
    # copies from the same group. The other members remain in full snapshot.
    for group in groups:
        group.sort(key=lambda j:j["Job ID"])
        representative=max(group,key=lambda j:(len(j["Job description"]),j["Job ID"]))
        buckets[stratum(representative)].append((representative,[j["Job ID"] for j in group]))
    for bucket in buckets.values():
        bucket.sort(key=lambda x:x[0]["Job ID"]);rng.shuffle(bucket)
    selected=[]
    for key in sorted(buckets):
        for i,(job,members) in enumerate(buckets[key][:10]):
            selected.append({"job_id":job["Job ID"],"group_ids":members,"stratum":key,"split":"development" if i<6 else "holdout"})
    # If a bucket has fewer than ten, fill from unused groups, preserving 30/20 targets.
    used={x["job_id"] for x in selected}
    leftovers=[(key,j,ids) for key,bucket in sorted(buckets.items()) for j,ids in bucket if j["Job ID"] not in used]
    rng.shuffle(leftovers)
    for split,target in (("development",30),("holdout",20)):
        deficit=target-sum(x["split"]==split for x in selected)
        for _ in range(max(0,deficit)):
            if not leftovers:break
            key,j,ids=leftovers.pop()
            selected.append({"job_id":j["Job ID"],"group_ids":ids,"stratum":key,"split":split})
    assert len({i for x in selected for i in x["group_ids"]})==sum(len(x["group_ids"]) for x in selected)
    return selected

def main():
    out=Path("benchmark_v1171");out.mkdir(exist_ok=True)
    jobs=sorted(read_jobs(),key=lambda j:j["Job ID"])
    if len({j["Job ID"] for j in jobs})!=len(jobs):raise RuntimeError("Duplicate Job IDs: resolve before benchmark")
    selected=select(jobs);lookup={x["job_id"]:x for x in selected}
    counts=Counter();snapshot=[]
    for j in jobs:
        parsed=extract(j["Job description"]);counts["jobs"]+=1
        counts["requirements"]+=len(parsed["requirements"])
        counts["no_headings"]+=int(parsed["diagnostics"]["no_headings"])
        counts["needs_review"]+=int(parsed["diagnostics"]["needs_review"])
        counts["mixed"]+=parsed["diagnostics"]["mixed_count"]
        # Do not export candidate profile, application history, credentials or AI results.
        record={k:j.get(k,"") for k in ("Job ID","Company","Title","Location","Source","URL","Job description","Relevance score","Priority","Role category")}
        record["raw_sha256"]=hashlib.sha256(j["Job description"].encode()).hexdigest()
        record["extraction"]=parsed
        snapshot.append(record)
    byid={j["Job ID"]:j for j in snapshot}
    for split in ("development","holdout"):
        rows=[x for x in selected if x["split"]==split]
        with (out/f"{split}.jsonl").open("w",encoding="utf-8") as f:
            for x in rows:f.write(json.dumps({**x,"job":byid[x["job_id"]]},ensure_ascii=False)+"\n")
        # Empty human labels, no invented ground truth.
        with (out/f"{split}_labels.csv").open("w",encoding="utf-8",newline="") as f:
            w=csv.writer(f);w.writerow(["job_id","stratum","fit_label","eligibility_label","missed_requirements","wrong_classifications","notes"])
            for x in rows:w.writerow([x["job_id"],x["stratum"],"","","","",""])
    with (out/"all_extractions.jsonl").open("w",encoding="utf-8") as f:
        for j in snapshot:f.write(json.dumps(j,ensure_ascii=False)+"\n")
    manifest={"version":VERSION,"seed":SEED,"counts":dict(counts),"split_counts":dict(Counter(x["split"] for x in selected)),"strata":dict(Counter(x["stratum"] for x in selected)),"selected":selected,"snapshot_sha256":hashlib.sha256((out/"all_extractions.jsonl").read_bytes()).hexdigest(),"label_status":"unlabeled; human adjudication required"}
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in manifest.items() if k!="selected"},indent=2))
    print("Read-only benchmark; zero AI calls; no production writes.")
if __name__=="__main__":main()
