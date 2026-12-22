"""Evaluate canonical-unit annotations; provenance is explicit, never inferred from IDs."""
import argparse
import csv
import json
import io
import hashlib
from collections import Counter,defaultdict
from pathlib import Path
from export_annotations import LABELS,STRENGTHS

def load_jsonl(path):
    return [json.loads(s) for s in Path(path).read_text(encoding="utf-8").splitlines() if s.strip()]

REQUIRED_COLUMNS={"dataset_id","unit_id","job_id","start","end","semantic_label","requirement_strength","critical"}
COMMON_CLASSES=("qualification","responsibility","benefits","company","legal")
def read_label_csv(path):
    try:
        raw=Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: save as UTF-8 CSV") from exc
    for delimiter in (",",";"):
        reader=csv.DictReader(io.StringIO(raw,newline=""),delimiter=delimiter)
        header=reader.fieldnames or []
        if REQUIRED_COLUMNS<=set(header) and len(header)==len(set(header)):
            rows=list(reader)
            if any(None in r or any(r[k] is None for k in REQUIRED_COLUMNS) for r in rows):
                raise ValueError(f"{path}: malformed CSV row")
            return rows
    raise ValueError(f"{path}: missing required columns; use comma or semicolon UTF-8 CSV")

def annotation_digest(gold):
    return hashlib.sha256(json.dumps(gold,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def index(rows,key):
    result={}
    for r in rows:
        k=r[key]
        if k in result:raise ValueError("Duplicate "+key+": "+k)
        result[k]=r
    return result

def validate_labels(units,rows):
    source=index(units,"unit_id")
    labels=index(rows,"unit_id")
    accepted={}
    for uid,r in labels.items():
        if uid not in source or r["dataset_id"]!=source[uid]["dataset_id"]:
            raise ValueError("Unknown unit or dataset mismatch: "+uid)
        u=source[uid]
        if r["job_id"]!=u["job_id"] or int(r["start"])!=u["start"] or int(r["end"])!=u["end"]:
            raise ValueError("Edited source identifiers: "+uid)
        label=r["semantic_label"].strip().lower()
        strength=r["requirement_strength"].strip().lower()
        critical=r["critical"].strip().lower()
        notes=r.get("notes","").strip()
        if not label:
            if strength or critical:raise ValueError("Strength/critical without semantic label: "+uid)
            continue
        if label not in LABELS:raise ValueError("Invalid semantic label: "+uid)
        if label=="qualification":
            if strength not in STRENGTHS or critical not in ("yes","no"):
                raise ValueError("Qualification requires valid strength and yes/no critical: "+uid)
            if critical=="yes" and strength not in ("mandatory","mixed"):
                raise ValueError("Critical means explicit mandatory gate: "+uid)
        elif strength or critical:
            raise ValueError("Non-qualification must leave strength and critical blank: "+uid)
        if label in ("mixed_content","unclear") and not notes:
            raise ValueError("Unresolved unit needs annotation notes: "+uid)
        accepted[uid]={"semantic_label":label,"requirement_strength":strength,"critical":critical}
    byjob=defaultdict(set)
    for uid,u in source.items():byjob[u["job_id"]].add(uid)
    complete={j for j,ids in byjob.items() if ids<=accepted.keys()}
    partial={j for j,ids in byjob.items() if ids&accepted.keys() and j not in complete}
    gold={uid:label for uid,label in accepted.items() if source[uid]["job_id"] in complete}
    return gold,{"complete_jobs":len(complete),"partial_jobs_excluded":len(partial),
                 "unlabelled_jobs":len(byjob)-len(complete)-len(partial),
                 "accepted_units":len(accepted),"evaluated_job_units":len(gold)}

def ratio(n,d):
    return n/d if d else None

def binary(pairs):
    tp=sum(g and p for g,p in pairs)
    fp=sum(not g and p for g,p in pairs)
    fn=sum(g and not p for g,p in pairs)
    return {"tp":tp,"fp":fp,"fn":fn,"support":tp+fn,
            "precision":ratio(tp,tp+fp),"recall":ratio(tp,tp+fn),"f1":ratio(2*tp,2*tp+fp+fn)}

def mandatory(label):
    return label["semantic_label"]=="qualification" and label["requirement_strength"] in ("mandatory","mixed")

def evaluate(units,gold,preds):
    source=index(units,"unit_id")
    predicted=index(preds,"unit_id")
    if set(predicted)!=set(source):raise ValueError("Prediction unit coverage mismatch")
    if any(r["dataset_id"]!=source[k]["dataset_id"] for k,r in predicted.items()):raise ValueError("Prediction dataset mismatch")
    models=sorted(next(iter(predicted.values()))["models"])
    if not models or any(sorted(r["models"])!=models for r in predicted.values()):raise ValueError("Inconsistent model columns")
    unresolved={uid:g for uid,g in gold.items() if g["semantic_label"] in ("unclear","mixed_content")}
    resolved={uid:g for uid,g in gold.items() if uid not in unresolved}
    out={}
    for model in models:
        pairs=[]
        for uid,g in resolved.items():
            p=predicted[uid]["models"][model]
            if p["semantic_label"] not in LABELS+("unknown",):raise ValueError("Invalid prediction")
            if p["semantic_label"]=="qualification":
                if p["requirement_strength"] not in STRENGTHS:raise ValueError("Invalid predicted strength")
            elif p["requirement_strength"]:raise ValueError("Nonqualification predicted strength")
            pairs.append((uid,g,p))
        classes={c:binary([(g["semantic_label"]==c,p["semantic_label"]==c) for _,g,p in pairs])
                 for c in LABELS if c not in ("unclear","mixed_content")}
        supported=[v["f1"] for v in classes.values() if v["support"]]
        leakage=[(g,p) for _,g,p in pairs if g["semantic_label"] in ("benefits","legal","process","compensation")]
        critical=[(uid,p) for uid,g,p in pairs if g["critical"]=="yes"]
        strength=[(g,p) for _,g,p in pairs if g["semantic_label"]=="qualification"]
        detected_strength=[(g,p) for g,p in strength if p["semantic_label"]=="qualification"]
        strength_confusion=Counter(f'{g["requirement_strength"]} -> {p["requirement_strength"]}' for g,p in detected_strength)
        common=[classes[c]["f1"] for c in COMMON_CLASSES if classes[c]["support"]]
        failed_jobs={source[uid]["job_id"] for uid,p in critical if not mandatory(p)}
        critical_jobs={source[uid]["job_id"] for uid,_ in critical}
        confusion=Counter(f'{g["semantic_label"]} -> {p["semantic_label"]}' for _,g,p in pairs)
        errors=[{"unit_id":uid,"job_id":source[uid]["job_id"],"gold":g,"prediction":p}
                for uid,g,p in pairs if g["semantic_label"]!=p["semantic_label"] or
                (g["semantic_label"]=="qualification" and g["requirement_strength"]!=p["requirement_strength"])]
        out[model]={"semantic_classes":classes,
                    "macro_f1_supported_classes":ratio(sum(supported),len(supported)),
                    "macro_f1_common_rules_classes":ratio(sum(common),len(common)),
                    "heading_metrics":classes["heading"],
                    "qualification":classes["qualification"],
                    "mandatory_including_mixed":binary([(mandatory(g),mandatory(p)) for _,g,p in pairs]),
                    "qualification_strength_exact":ratio(sum(g["requirement_strength"]==p["requirement_strength"] and p["semantic_label"]=="qualification" for g,p in strength),len(strength)),
                    "qualification_strength_conditional_support":len(detected_strength),
                    "qualification_strength_conditional":ratio(sum(g["requirement_strength"]==p["requirement_strength"] for g,p in detected_strength),len(detected_strength)),
                    "qualification_strength_confusion":dict(strength_confusion),
                    "critical_support":len(critical),"critical_qualification_recall":ratio(sum(p["semantic_label"]=="qualification" for _,p in critical),len(critical)),
                    "critical_mandatory_recall":ratio(sum(mandatory(p) for _,p in critical),len(critical)),
                    "jobs_with_critical_requirements":len(critical_jobs),"jobs_with_missed_critical":len(failed_jobs),
                    "nonqualification_leakage_support":len(leakage),
                    "nonqualification_leakage_rate":ratio(sum(p["semantic_label"]=="qualification" for _,p in leakage),len(leakage)),
                    "abstentions":sum(p["semantic_label"]=="unknown" for _,_,p in pairs),
                    "confusion":dict(confusion),"errors":errors}
    return {"resolved_units":len(resolved),"unresolved_units_excluded":len(unresolved),
            "unresolved_unit_ids":sorted(unresolved),"models":out,
            "limitation":"Unit classification only; atomic clause extraction and exact span recall are not measured. Unresolved units need adjudication."}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--labels",required=True,nargs="+")
    ap.add_argument("--units",default="annotation_blind/annotation_units.jsonl")
    ap.add_argument("--predictions",default="annotation_predictions/predictions.jsonl")
    ap.add_argument("--out",default="annotation_predictions/evaluation.json")
    ap.add_argument("--provenance",choices=("ai_assisted_draft","human_verified","unverified"),default="unverified")
    args=ap.parse_args()
    units=load_jsonl(args.units)
    rows=[]
    for path in args.labels:
        rows.extend(read_label_csv(path))
    gold,coverage=validate_labels(units,rows)
    if not gold:raise SystemExit("No fully annotated JD; complete at least one JD before evaluation")
    report={"coverage":coverage,"annotation_provenance":args.provenance,
            "annotation_sha256":annotation_digest(gold),
            "interpretation":"Agreement with AI-assisted draft labels, not independent human accuracy" if args.provenance=="ai_assisted_draft" else "Human verification is user-declared, not inferred from IDs" if args.provenance=="human_verified" else "Unverified labels; no independent accuracy claim",
            **evaluate(units,gold,load_jsonl(args.predictions))}
    Path(args.out).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    summary={**report,"models":{k:{i:v for i,v in m.items() if i not in ("errors","confusion","semantic_classes")} for k,m in report["models"].items()}}
    print(json.dumps(summary,indent=2))
if __name__=="__main__":main()
