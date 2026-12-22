"""Blind, source-anchored development annotations; no candidate data or APIs."""
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from jd_extraction import extract
from replay_v1171 import BASE_SHA

SCHEMA="annotation-units-v1"
LABELS=("qualification","responsibility","benefits","company","legal","process","compensation","heading","other","unclear","mixed_content")
STRENGTHS=("mandatory","preferred","mixed","unspecified")
FIELDS=("dataset_id","unit_id","job_id","company","title","stratum","phase","start","end","heading_hint","previous_unit","text","next_unit","semantic_label","requirement_strength","critical","notes")
BOUNDARY=re.compile(r"\n+|(?<=[.!?;])\s+|\s+(?=[•▪●◦]\s*)|\s+(?=[-–]\s+[A-Z])")
ABBREV=re.compile(r"\b(?:e\.g|i\.e|etc|vs|incl|approx|Dr|Mr|Ms|Prof|z\.B|bzw|u\.a)\.$",re.I)
TOKEN=re.compile(r"\w+",re.UNICODE)

def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def canonical_units(text):
    """Parser-independent segmentation; never remove non-whitespace source characters."""
    start=0
    def trim(a,b):
        while a<b and text[a].isspace():a+=1
        while b>a and text[b-1].isspace():b-=1
        return (a,b)
    for m in BOUNDARY.finditer(text):
        if text[m.start()-1:m.start()]=="." and ABBREV.search(text[start:m.start()]):continue
        a,b=trim(start,m.start())
        if a<b:yield a,b
        start=m.end()
    a,b=trim(start,len(text))
    if a<b:yield a,b

def structural_hint(quote):
    # A display hint only, NOT a gold label and not the parser's section prediction.
    q=quote.strip()
    words=q.split()
    if not 1<=len(words)<=8 or q.startswith(("•","-","▪","●","◦")) or q.endswith("."):return False
    if q.endswith((":","?")):return True
    return len(words)>=2 and q.isupper() and any(c.isalpha() for c in q)

def read_frozen(source):
    raw=(source/"all_extractions.jsonl").read_bytes()
    manifest=json.loads((source/"manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256(raw).hexdigest()!=BASE_SHA or manifest["snapshot_sha256"]!=BASE_SHA:
        raise ValueError("Frozen snapshot hash mismatch")
    indexed={r["Job ID"]:r for r in map(json.loads,raw.splitlines())}
    expected=[x for x in manifest["selected"] if x["split"]=="development"]
    holdout={i for x in manifest["selected"] if x["split"]=="holdout" for i in x["group_ids"]}
    dev=[json.loads(line) for line in (source/"development.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(dev)!=30 or [x["job_id"] for x in dev]!=[x["job_id"] for x in expected]:
        raise ValueError("Development split mismatch")
    for x,m in zip(dev,expected):
        j=x["job"]
        if x["group_ids"]!=m["group_ids"] or x["stratum"]!=m["stratum"] or set(x["group_ids"])&holdout or j!=indexed[x["job_id"]]:
            raise ValueError("Frozen row mismatch or holdout overlap")
        if digest(j["Job description"])!=j["raw_sha256"]:raise ValueError("Raw JD hash mismatch")
        if digest(j["extraction"]["normalized_text"])!=j["extraction"]["normalized_sha256"]:raise ValueError("Normalized source hash mismatch")
    return dev

def project(unit,parsed):
    """Map unchanged historical parser spans to a common annotation unit.
    A heterogeneous or poorly covered unit abstains; no invented heading label.
    """
    text=unit["text"]
    a,b=unit["start"],unit["end"]
    words=list(TOKEN.finditer(text))
    counts=Counter()
    for word in words:
        lo,hi=a+word.start(),a+word.end()
        hits={u["kind"] for u in parsed["units"] if u["start"]<hi and u["end"]>lo}
        if len(hits)>1:raise ValueError("Overlapping parser spans")
        counts[next(iter(hits),"uncovered")]+=1
    mapped=Counter()
    strengths=set()
    for label,n in counts.items():
        if label in ("mandatory","preferred","mixed"):
            mapped["qualification"]+=n;strengths.add(label)
        elif label in ("responsibility","benefits","company","legal","process","compensation"):
            mapped[label]+=n
        else:mapped["unknown"]+=n
    # Fixed 80% known-label coverage, with no competing semantic class.
    # This is a conservative projection rule, not a calibrated model confidence.
    known=[k for k in mapped if k!="unknown"]
    label=known[0] if len(known)==1 and mapped[known[0]]>=0.8*len(words) and words else "unknown"
    strength=""
    if label=="qualification":
        strength="mixed" if "mixed" in strengths or len(strengths)>1 else next(iter(strengths))
    return {"semantic_label":label,"requirement_strength":strength,
            "token_counts":dict(counts),"token_total":len(words)}

def validate_parser_spans(parsed,text):
    if parsed["normalized_text"]!=text:raise ValueError("Parser normalization changed; span mapping must be versioned")
    prev=0
    for u in parsed["units"]:
        a,b=u["start"],u["end"]
        if not prev<=a<b<=len(text) or text[a:b]!=u["quote"]:
            raise ValueError("Parser source offset mismatch")
        prev=b

def safe_cell(value):
    # Guard untrusted JD text when opened in spreadsheet software.
    if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@","\t","\r")):return "'"+value
    return value

def write_csv(path,rows):
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k:safe_cell(row.get(k,"")) for k in FIELDS})

def write_jsonl(path,rows):
    path.write_text("".join(json.dumps(r,ensure_ascii=False,sort_keys=True)+"\n" for r in rows),encoding="utf-8")

def main():
    source=Path("frozen_v1171")
    blind=Path("annotation_blind");blind.mkdir(exist_ok=True)
    pred=Path("annotation_predictions");pred.mkdir(exist_ok=True)
    dev=read_frozen(source)
    # Choose the first frozen development representative per stratum, independent of predictions.
    pilot={}
    for x in dev:pilot.setdefault(x["stratum"],x["job_id"])
    if len(pilot)!=5:raise ValueError("Expected five pilot strata")
    units=[];predictions=[]
    for x in dev:
        j=x["job"];old=j["extraction"];text=old["normalized_text"]
        new=extract(j["Job description"])
        validate_parser_spans(old,text);validate_parser_spans(new,text)
        spans=list(canonical_units(text))
        if not spans:raise ValueError("Empty normalized JD")
        # No missing characters except whitespace. No overlapping or duplicated spans.
        if "".join(c for c in text if not c.isspace())!="".join(c for a,b in spans for c in text[a:b] if not c.isspace()):
            raise ValueError("Canonical units lost source characters")
        quotes=[text[a:b] for a,b in spans];hint=""
        for i,(a,b) in enumerate(spans):
            uid=digest(f"{SCHEMA}|{x['job_id']}|{old['normalized_sha256']}|{a}|{b}")
            row={"unit_id":uid,"job_id":x["job_id"],"company":j["Company"],"title":j["Title"],
                 "stratum":x["stratum"],"phase":"pilot" if x["job_id"] in pilot.values() else "remaining",
                 "start":a,"end":b,"heading_hint":hint,"text":quotes[i],
                 "previous_unit":quotes[i-1] if i else "","next_unit":quotes[i+1] if i+1<len(quotes) else ""}
            units.append(row)
            predictions.append({"unit_id":uid,"models":{"rules_v1":project(row,old),"rules_v1_1":project(row,new)}})
            if structural_hint(quotes[i]):hint=quotes[i]
    dataset_id=digest(SCHEMA+"|"+BASE_SHA+"|"+"|".join(r["unit_id"] for r in units))
    for row in units:row["dataset_id"]=dataset_id
    for row in predictions:row["dataset_id"]=dataset_id
    write_jsonl(blind/"annotation_units.jsonl",units)
    write_csv(blind/"development_annotations.csv",units)
    write_csv(blind/"pilot_annotations.csv",[r for r in units if r["phase"]=="pilot"])
    write_csv(blind/"remaining_annotations.csv",[r for r in units if r["phase"]=="remaining"])
    (blind/"annotation_guidelines.md").write_text(Path("deployment/annotation_guidelines.md").read_text(encoding="utf-8"),encoding="utf-8")
    write_jsonl(pred/"predictions.jsonl",predictions)
    manifest={"schema":SCHEMA,"dataset_id":dataset_id,"snapshot_sha256":BASE_SHA,
              "development_jobs":len(dev),"units":len(units),"phase_counts":dict(Counter(r["phase"] for r in units)),
              "pilot_jobs":[{"job_id":x["job_id"],"company":x["job"]["Company"],"title":x["job"]["Title"],"stratum":x["stratum"]} for x in dev if x["job_id"] in pilot.values()],
              "holdout_annotated":0,"gold_status":"unlabeled","offsets":"frozen normalized JD, Python Unicode character offsets, end exclusive"}
    (blind/"annotation_manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(manifest,indent=2,ensure_ascii=False))
if __name__=="__main__":main()
