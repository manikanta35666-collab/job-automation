"""Conservative P1 guardrails. No model calls, no widening of the approved knowledge."""
import re
import unicodedata

# These three verified KB records describe distinct, potentially overlapping
# scopes. Never derive a combined saving or attach the annual figure to the
# 80% or 40% result. The verified source and metric IDs are authoritative.
SAVINGS = {
    "M-LB-02": (r"(?<!\d)40\s*%", r"\binfrastructure\s+costs?\b|\bcosts?\s+of\s+infrastructure\b", r"reduc|cut|lower|decreas|sav"),
    "M-LB-03": (r"(?:\$\s*150(?:[,.]?000|\s*k)\b|150(?:[,.]?000|\s*k)\s*USD\b|USD\s*150(?:[,.]?000|\s*k)\b)", r"annual(?:ly)?|per year|/year|yearly", r"sav|reduc|cut|lower"),
    "M-LB-10": (r"(?<!\d)80\s*%", r"(?=.*\bdaily\b)(?=.*\b(?:processing|aggregation)\b)(?=.*\bcosts?\b)", r"reduc|cut|lower|decreas|sav"),
}
METRIC_GUIDANCE = (
    "Company C: M-LB-02/F-LB-08 = 40% infrastructure cost reduction; "
    "M-LB-03/F-LB-08 = USD 150,000 annual savings ($150K and $150,000 equivalent); "
    "M-LB-10/F-LB-09 = 80% daily data processing cost reduction through ETL and infrastructure optimisation. "
    "The figures are distinct and may overlap; never add them, attach the dollar figure to a particular percentage, "
    "or present one as the cause of the others. Explicitly identify each metric's scope and direction in its own clause. "
    "M-LB-04 = 50+ ETL customers, M-LB-12 = 50+ reusable-architecture B2B customers, "
    "M-LB-09 = 10+ daily API customers; do not aggregate or interchange. "
    "M-AG-01 = 30+ direct reports in AG/Product A2 combined, not a cross-role team size. "
    "Do not infer personal engineering implementation from product ownership. "
)

# Concrete failure modes observed in the earlier audits.
# The guidance reproduces the evidence boundaries, not the unsuccessful claims.
CLAIM_GUIDANCE = (
    "F-LB-12: prioritised reusable architecture over separate pipelines; do not assert that "
    "all customer pipelines were shared or no separate pipelines existed. No cost or onboarding result attributed to this decision. "
    "F-LB-03/F-LB-09: personally used Spark and Scala for ETL; specific optimisation-to-language mapping unknown. "
    "F-AG-24/F-AG-05: failure involved missing or irrelevant retrieval and an access OR student-context issue; "
    "do not select a particular alternative, failing tool, or event sequence. Checked changed prompts and an added fallback OR "
    "human escalation using labelled questions, regression testing and pilot OR student feedback; no proven regression outcome. "
    "F-AG-25: hypotheses and metrics across the experiment programme; guardrails reviewed for the registration test only. "
    "F-AG-08/F-AG-16: lead scoring is confirmed, not automated scoring; assignment and follow-ups automated. "
    "CRM automation reduced lead conversion time 30%; CRM automation AND bundled upselling increased paying-customer ARPU 18%. "
    "F-AN-04: evaluation using precision/recall/F1 and drift measures, not individual benchmark thresholds. "
    "Prefer Prototyping to a speed claim unless speed is explicitly established. Do not replace an explicitly uncertain alternative with a specific claim, even during factual repair."
)

def observed_claim_errors(role, text):
    """High-precision checks for exact recurring overclaims. The independent
    audit still decides semantic entailment; these are not an exhaustive list."""
    checks={
        "LB":[(r"\bwithout (?:maintaining|building|running|creating) (?:any )?(?:separate|bespoke|individual) (?:customer )?pipelines\b","F-LB-12 customer pipeline implementation unspecified"),
              (r"\b(?:ETL|pipeline|data processing) optimi[sz]ation with (?:Apache )?Spark and Scala\b","F-LB-03 specific optimisation language unspecified")],
        "AG":[(r"\bautomat(?:ed|ing) lead scoring\b","F-AG-08 lead scoring automation unconfirmed"),
              (r"\b(?:linked|due|traced|attributed) to retrieval and student context\b","F-AG-24 access or context alternative unconfirmed"),
              (r"\b(?:checked|validated|tested) (?:the )?correction[^.]{0,180}\busing [^.]{0,150}\bstudent feedback\b","F-AG-05 feedback cohort unconfirmed; pilot or student feedback")],
        "AN":[(r"\b(?:precision,? recall,? (?:and )?F1)[^.]{0,30}\bbenchmarks\b","F-AN-04 individual benchmark unconfirmed")]
    }
    # The explicitly-qualified alternative is allowed.
    if role=="AG" and re.search(r"pilot or student feedback",text,re.I):
        checks["AG"]=checks["AG"][:-1]
    return [reason for pattern,reason in checks.get(role,[]) if re.search(pattern,text,re.I)]


def metric_scope_errors(text, mids):
    """Numbers alone cannot establish scope. Reject a mixed savings clause even
    when all numeric tokens are legitimately present. Preserve independent claims."""
    wanted = set(mids) & SAVINGS.keys()
    if not wanted:
        return []
    clauses = re.split(r";|(?<=[.!?])\s+|\s+(?:and|while)\s+(?=(?:separately\s+)?(?:reduce|cut|save|lower|achieve|deliver|decrease)\w*\b)", text, flags=re.I)
    errors = []
    for mid in sorted(wanted):
        number, scope, direction = SAVINGS[mid]
        matches = [c for c in clauses if re.search(number, c, re.I)]
        if len(matches) != 1 or not re.search(scope, matches[0], re.I) or not re.search(direction, matches[0], re.I):
            errors.append("metric scope/direction " + mid)
            continue
        if any(other != mid and re.search(SAVINGS[other][0], matches[0], re.I) for other in wanted):
            errors.append("distinct savings must be separate, non-causal claims " + mid)
    # A causal bridge cannot be smuggled through punctuation.
    if len(wanted)>1 and re.search(r"\b(?:resulting in|thereby|equivalent to|which (?:saved|reduced)|total(?:ling|ing)|combined|amounting to)\b", text, re.I):
        errors.append("unsupported causal or combined savings")
    return errors

def key(text):
    return " ".join(unicodedata.normalize("NFKC", str(text)).casefold().split())

def exact(text, phrase):
    # Literal case-insensitive, layout-whitespace-insensitive phrase, with
    # lexical boundaries. Do not equate related tools or fuzzy matches.
    t,p=key(text),key(phrase)
    return bool(p and re.search(r"(?<!\w)"+re.escape(p)+r"(?!\w)",t))

def keyword_targets(criteria, plan, data, source_text, forbidden=None, limit=16):
    """Only terms present verbatim in an anchored requirement, backed by an
    explicitly supported semantic requirement AND literal positive evidence.
    Transferable or unconfirmed rows never qualify. IDs remain role-scoped."""
    by={r["requirement_id"]:r for r in plan.get("semantic_matches",[])}
    candidates=list(plan.get("terms",[]))+[{"term":s} for s in plan.get("direct",[])]
    targets={}
    for c in criteria:
        rank={"mandatory":0,"responsibility":1,"preferred":2}.get(c.get("classification"))
        row=by.get(c["id"],{})
        if rank is None or row.get("status")!="supported":continue
        jd=c.get("jd_text","")
        for t in candidates:
            phrase=str(t.get("term","")).strip()
            if len(phrase)<3 or len(phrase)>70 or not exact(jd,phrase):continue
            # Retain exact JD orthography, not a normalized alias.
            compact_jd=" ".join(jd.split())
            m=re.search(r"(?<!\w)"+re.escape(" ".join(phrase.split()))+r"(?!\w)",compact_jd,re.I)
            if not m:continue
            phrase=m.group(0)
            ids=[i for i in row.get("evidence_ids",[]) if i in data["evidence"]
                 and exact(source_text(data["evidence"],[i]),phrase)]
            if not ids or (forbidden and forbidden(phrase,ids)):continue
            item={"phrase":phrase,"requirement_id":c["id"],"priority":c["classification"],"evidence_ids":ids[:6]}
            k=key(phrase)
            if k not in targets or rank<targets[k][0]:targets[k]=(rank,item)
    ranked=sorted(targets.values(),key=lambda x:(x[0],-len(x[1]["phrase"]),key(x[1]["phrase"])))
    return [x[1] for x in ranked[:limit]]

def coverage(raw, targets, pdf_text=None):
    """Credit exact experience wording only if the bullet cites a target's
    supporting evidence; optional PDF check confirms the phrase survived render."""
    rows=[]
    for t in targets:
        phrase=t["phrase"]
        hits=[f"{role}{n}" for role,bullets in raw.get("roles",{}).items()
              for n,b in enumerate(bullets,1)
              if exact(b.get("text",""),phrase) and set(b.get("evidence_ids",[]))&set(t["evidence_ids"])]
        in_pdf=exact(pdf_text,phrase) if pdf_text is not None else None
        rows.append(dict(t,experience_hits=hits,in_pdf=in_pdf,covered=bool(hits) and in_pdf is not False))
    covered=sum(r["covered"] for r in rows)
    return {"target_count":len(rows),"covered_count":covered,"rows":rows,
            "missing":[r["phrase"] for r in rows if not r["covered"]],
            "scope":"Exact evidence-backed experience phrases; not a vendor ATS score."}

def keyword_revision_better(first,second,original,trial):
    """Never trade factual accuracy, quality dimensions, or existing phrase
    coverage for another keyword. Allow a quality tie only for genuine gain."""
    if second.get("unsupported_claims"):return False
    if any(second[k]<first[k] for k in ("recruiter","hiring_manager","ats_writing","total")):return False
    old={key(r["phrase"]) for r in original["rows"] if r["covered"]}
    new={key(r["phrase"]) for r in trial["rows"] if r["covered"]}
    return old<=new and (second["total"]>first["total"] or old<new)


def retains_verified_metrics(original,trial):
    """Optional keyword editing may not discard an already validated measurement."""
    def ids(raw):
        return {(role,mid) for role,bullets in raw.get("roles",{}).items()
                for b in bullets for mid in b.get("metric_ids",[])}
    return ids(original)<=ids(trial)
