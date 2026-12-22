"""Rehydrate AI-assisted draft labels against exact frozen unit IDs; never infer human provenance."""
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter
from evaluate_extraction import load_jsonl,validate_labels,annotation_digest
CODE={"r":"responsibility","c":"company","h":"heading","b":"benefits","p":"process","l":"legal","s":"compensation","x":"mixed_content","o":"other","z":"unclear"}
QUAL={"M":("mandatory","yes"),"m":("mandatory","no"),"n":("preferred","no"),"X":("mixed","yes"),"y":("mixed","no"),"u":("unspecified","no")}
FIELDS=("dataset_id","unit_id","job_id","start","end","semantic_label","requirement_strength","critical","notes")
def sha(s):return hashlib.sha256(s.encode()).hexdigest()
def decode(units,pack):
    if pack["schema"]!="draft-label-codes-v1" or pack["provenance"]!="ai_assisted_draft":raise ValueError("Invalid draft provenance")
    if len(units)!=1603 or len(pack["codes"])!=1603 or len({u["job_id"] for u in units})!=30:raise ValueError("Draft unit count mismatch")
    if {u["dataset_id"] for u in units}!={pack["dataset_id"]}:raise ValueError("Dataset mismatch")
    if sha("|".join(u["unit_id"] for u in units))!=pack["unit_order_sha256"]:raise ValueError("Unit order hash mismatch")
    if sha(pack["codes"])!=pack["codes_sha256"]:raise ValueError("Label codes hash mismatch")
    if sha(json.dumps(pack["notes"],sort_keys=True,ensure_ascii=False,separators=(",",":")))!=pack["notes_sha256"]:raise ValueError("Notes hash mismatch")
    rows=[]
    for i,(u,c) in enumerate(zip(units,pack["codes"])):
        strength,critical=QUAL.get(c,("",""))
        label="qualification" if c in QUAL else CODE[c]
        rows.append({**{k:u[k] for k in FIELDS[:5]},"semantic_label":label,"requirement_strength":strength,"critical":critical,"notes":pack["notes"].get(str(i),"")})
    gold,coverage=validate_labels(units,rows)
    if coverage["complete_jobs"]!=30 or len(gold)!=1603:raise ValueError("Incomplete draft")
    return rows,gold
def main():
    units=load_jsonl("annotation_blind/annotation_units.jsonl")
    pack=json.loads(Path("annotations/development_draft_v1.json").read_text(encoding="utf-8"))
    rows,gold=decode(units,pack)
    out=Path("annotation_drafts");out.mkdir(exist_ok=True)
    with (out/"development_ai_draft.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=FIELDS);writer.writeheader();writer.writerows(rows)
    manifest={"annotation_provenance":"ai_assisted_draft","dataset_id":pack["dataset_id"],"annotation_sha256":annotation_digest(gold),"units":len(rows),"jobs":30,"semantic_counts":dict(Counter(r["semantic_label"] for r in rows)),"critical_units":sum(r["critical"]=="yes" for r in rows),"note_count":len(pack["notes"]),"human_verified":False}
    (out/"draft_manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    print(json.dumps(manifest,indent=2))
if __name__=="__main__":main()
