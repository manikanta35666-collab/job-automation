"""Lossless reference anchors for fit assessment. No AI or network calls.

The model selects source IDs, not reconstructed quotations. Every positive rating
must resolve to an eligible original fact, and every criterion to the original JD.
Limits remain visible and are never positive evidence.
"""
import re

POSITIVE={"full","partial"}
# Narrow literal guard for named technologies, not broad skills or synonyms.
# Full proof of a specifically named technology must mention it in a selected
# career fact; related platform experience remains a possible human review.
TECH=re.compile(r"\b(?:Python|SQL|Java|Scala|AWS|Azure|GCP|Docker|Kubernetes|Kafka|Snowflake|Databricks|Salesforce|SAP|Figma|Tableau|Power BI|Looker Studio|React Native|TypeScript|JavaScript|Jira|HubSpot)\b",re.I)
def named_tech(text):return {x.casefold() for x in TECH.findall(str(text))}

def normalized(s):
    return " ".join(str(s).replace("\u200b","").replace("\u00ad","").split()).casefold()

def segments(text,prefix):
    # Preserve complete clauses and literal source punctuation. Avoid splitting
    # at hyphens, commas or conjunctions (scope/negation must remain visible).
    chunks=re.split(r"\n+|(?<=[.!?;])\s+|\s+[•▪●]\s+",str(text or ""))
    # Preserve every nonempty chunk, including short headings. Very long
    # clauses remain intact so a condition cannot be silently cut off.
    return {f"{prefix}{i:03d}":s.strip() for i,s in enumerate(chunks,1) if s.strip()}

def packet(data,jd,baseline):
    # Keep every eligible evidence row and all scope restrictions. Omit
    # secondary drafting instructions/projects/strategies, not evidence.
    evidence={}
    for eid,record in sorted(data["evidence"].items()):
        statements={f"{eid}:{i}":str(s) for i,s in enumerate([record.get("text","")]+record.get("facts",[]))
                    if str(s).strip()}
        evidence[eid]={"role":record.get("role",""),"mode":record.get("mode",""),
                       "limits":record.get("limits",[]),"linked_facts":record.get("facts_ids",[]),
                       "statements":statements}
    return {"job":{k:v for k,v in data.get("job",{}).items() if k!="Job description"},
            "knowledge_version":data.get("knowledge_version",""),
            "employment":data.get("employment",[]),"years_of_experience":data.get("years_of_experience",""),
            "immutable_profile":data.get("immutable_profile",{}),"jd":segments(jd,"J"),
            "evidence":evidence,"generic":segments(baseline,"G")}

def response_schema(u):
    st={"type":"string","enum":["full","partial","unknown","absent"]}
    return u.obj({"criteria":{"type":"array","items":u.obj({
        "id":u.STR,"classification":{"type":"string","enum":["mandatory","responsibility","preferred","eligibility"]},
        "jd_anchor":u.STR,"requirement":u.STR,"career_status":st,"evidence_anchors":u.IDS,
        "generic_status":st,"generic_anchor":u.STR,"reason":u.STR})}})

def resolve(rows,p,u,recover_invalid=False):
    """Expand only known IDs. Invalid anchors never become a positive score."""
    u.check(isinstance(rows,list) and 2<=len(rows)<=28,"Fit checklist size")
    anchors={k:(eid,v) for eid,e in p["evidence"].items() for k,v in e["statements"].items()}
    output=[]
    required=set(response_schema(u)["properties"]["criteria"]["items"]["required"])
    for r in rows:
        u.check(isinstance(r,dict) and set(r)==required,"Fit anchor schema")
        j=r["jd_anchor"];u.check(j in p["jd"],"Unknown JD anchor")
        ids=r["evidence_anchors"]
        if recover_invalid and isinstance(ids,list) and all(isinstance(i,str) for i in ids):
            fixed=[]
            for i in ids:
                i=i.strip()
                statements=p["evidence"].get(i,{}).get("statements",{})
                if i not in anchors and len(statements)==1:i=next(iter(statements))
                fixed.append(i)
            ids=list(dict.fromkeys(fixed))
        valid=isinstance(ids,list) and len(ids)<=6 and all(isinstance(i,str) for i in ids) and len(set(ids))==len(ids) and all(i in anchors for i in ids)
        positive=r["career_status"] in POSITIVE and r["classification"]!="eligibility"
        reason=r["reason"];career=r["career_status"]
        if not valid or (positive and not ids):
            if not recover_invalid:
                u.check(valid,"Unknown career anchor")
                u.check(not positive or bool(ids),"Positive fit lacks source anchor")
            ids=[];positive=False;career="unknown"
            reason=(reason+" | Career citation not verified").strip(" |")
        # Never substitute a different fact for a short or malformed selected anchor.
        if recover_invalid and positive and len(normalized(anchors[ids[0]][1]))<8:
            ids=[];positive=False;career="unknown"
            reason=(reason+" | Career citation not verified").strip(" |")
        # Do not let a keyword in the JD become full proof through an unrelated fact.
        required_tech=named_tech(r["requirement"]) & named_tech(p["jd"][j])
        if recover_invalid and career=="full" and positive and required_tech and not required_tech.issubset(named_tech(" ".join(anchors[i][1] for i in ids))):
            ids=[];positive=False;career="unknown"
            reason=(reason+" | Career citation not verified: named technology missing").strip(" |")
        # A non-positive assessment has no positive career evidence; discard
        # any unused IDs rather than letting them appear as proof.
        if not positive:ids=[]
        ev=list(dict.fromkeys(anchors[i][0] for i in ids))
        # A literal contiguous excerpt from the selected source. Full source
        # references are retained through evidence IDs and the anchor reason.
        evidence_quote=" ".join(anchors[ids[0]][1].split()[:24]) if ids else ""
        if ids and len(normalized(evidence_quote))<8:evidence_quote=anchors[ids[0]][1]
        g=r["generic_anchor"]
        generic=r["generic_status"]
        if career=="unknown" and "Career citation not verified" in reason:generic="unknown"
        if generic in POSITIVE and g not in p["generic"]:
            generic="unknown";reason=(reason+" | Generic citation not verified").strip(" |")
        output.append({"id":r["id"],"classification":r["classification"],"jd_quote":p["jd"][j],
                       "requirement":r["requirement"],"career_status":career,"evidence_ids":ev,
                       "evidence_quote":evidence_quote,"generic_status":generic,
                       "generic_quote":p["generic"].get(g,"") if generic in POSITIVE else "",
                       "reason":reason})
    return output


# Only unequivocal gate clauses; do not turn preferences or benefits into requirements.
GATE=re.compile(r"\b(?:must (?:already )?(?:be (?:legally )?(?:authorized|authorised|eligible) to work|have (?:(?:a valid|the) )?(?:work permit|right to work|security clearance)|hold (?:a valid )?(?:work permit|security clearance))|(?:visa |work permit )?sponsorship (?:is )?(?:not available|not provided|not offered)|(?:cannot|unable to|do not) (?:offer|provide|support) (?:visa )?sponsorship|(?:fluent|native|business fluent|advanced|c1|c2|b2) (?:in )?German|German (?:language )?(?:proficiency|skills) (?:at )?(?:b2|c1|c2)|German (?:is )?(?:mandatory|required)|Deutsch(?:kenntnisse)? .*?(?:zwingend|erforderlich|verhandlungssicher))\b",re.I)
MUST=re.compile(r"\b(?:must have|must possess|required to have|minimum of|at least \d+\s*\+?\s*(?:years?|yrs?))\b",re.I)
OPTIONAL=re.compile(r"\b(?:nice to have|preferred|a plus|not required|optional|advantage|not mandatory|we offer)\b",re.I)
def enforce_coverage(rows,p,u):
    """Ensure explicitly required clauses are represented, even if the AI omitted them.
    Unknown evidence is never converted into a positive; overlong checklists hold.
    """
    u.check(isinstance(rows,list) and all(isinstance(x,dict) for x in rows),"Fit anchor schema")
    rows=[dict(x) for x in rows]
    # Normalize only an unambiguous syntactic variant of an existing JD ID.
    for r in rows:
        key=r.get("jd_anchor")
        if isinstance(key,str):
            m=re.fullmatch(r"J(\d{1,3})",key.strip(),re.I)
            canonical=f"J{int(m.group(1)):03d}" if m else key
            if canonical in p["jd"]:r["jd_anchor"]=canonical
    for anchor,quote in p["jd"].items():
        if len(normalized(quote))<12 or OPTIONAL.search(quote):continue
        gate=bool(GATE.search(quote))
        mandatory=bool(MUST.search(quote))
        if not gate and not mandatory:continue
        matching=[r for r in rows if r.get("jd_anchor")==anchor]
        if gate:
            if any(r.get("classification")=="eligibility" for r in matching):continue
            if matching:
                # The explicitly stated condition must not get professional-fit credit.
                matching[0].update(classification="eligibility",career_status="unknown",generic_status="unknown",evidence_anchors=[],generic_anchor="",reason="Explicit eligibility clause requires separate verification")
                continue
        elif any(r.get("classification") in ("mandatory","eligibility") for r in matching):continue
        elif matching:
            matching[0]["classification"]="mandatory";continue
        u.check(len(rows)<28,"Explicit requirement coverage exceeds checklist limit")
        ident="coverage-"+anchor
        u.check(not any(r.get("id")==ident for r in rows),"Duplicate fit ID")
        rows.append({"id":ident,"classification":"eligibility" if gate else "mandatory",
                     "jd_anchor":anchor,"requirement":quote[:110],"career_status":"unknown",
                     "evidence_anchors":[],"generic_status":"unknown","generic_anchor":"",
                     "reason":"Explicit eligibility clause not assessed" if gate else "Explicit mandatory criterion omitted; evidence review needed"})
    return rows

