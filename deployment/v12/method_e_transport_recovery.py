"""Benchmark-only transport recovery. Preserve original cache keys and writer
inputs on normal paths. A byte-limit rejection is not a monetary exhaustion.
Never relax factual validation or synthesize evidence."""
import copy
from contextlib import contextmanager

RECOVERABLE={"method_e_ats_first_draft_v1","method_e_structural_repair_v1",
             "final_pdf_audit","v13_semantic_patch","prompt_ab_production_review",
             "method_e_frozen_ats_pair_v1","method_e_fast_semantic_skills_v2","v16_editorial"}

def compact_body(body,name):
    x=copy.deepcopy(body)
    d=x.get("context")
    if not isinstance(d,dict):return x
    # Keep full confirmed facts, metrics, scope rules and immutable profile.
    # Only remove planning duplicates from review/repair prompts.
    for k in ("method_e_priority_skills","method_e_protected_skills"):
        d.pop(k,None)
    if name in ("final_pdf_audit","v13_semantic_patch"):
        d.pop("method_e_placement_plan",None)
        d.pop("role_strategies",None)
    criteria=x.get("screening_requirements")
    if isinstance(criteria,dict) and isinstance(criteria.get("requirements"),list):
        for r in criteria["requirements"]:
            for key in ("hard_keywords","soft_keywords","other_keywords","synonyms"):
                r.pop(key,None)
    elif isinstance(criteria,list):
        for r in criteria:
            if isinstance(r,dict):
                for key in ("hard_keywords","soft_keywords","other_keywords","synonyms"):
                    r.pop(key,None)
    return x

def scoped_repair_body(body,name):
    """For an oversized *repair*, keep every valid cited record, all linked
    facts and metrics, and the complete scope rules. Never scope factual audits:
    they must see full confirmed knowledge, including contradictions."""
    x=compact_body(body,name)
    if name not in ("method_e_structural_repair_v1","v13_semantic_patch"):return x
    d=x.get("context")
    raw=x.get("previous_draft")
    if not isinstance(d,dict) or not isinstance(raw,dict):return x
    evidence=d.get("evidence",{}); metrics=d.get("metrics",{})
    ids=set(i for i in raw.get("summary_evidence_ids",[]) if isinstance(i,str) and i in evidence)
    mids=set()
    for bullets in raw.get("roles",{}).values():
        if not isinstance(bullets,list):continue
        for b in bullets:
            if not isinstance(b,dict):continue
            ids.update(i for i in b.get("evidence_ids",[]) if isinstance(i,str) and i in evidence)
            mids.update(i for i in b.get("metric_ids",[]) if isinstance(i,str) and i in metrics)
    for m in mids:
        if metrics[m].get("evidence_id") in evidence:ids.add(metrics[m]["evidence_id"])
    if not ids:return x
    pending=list(ids)
    while pending:
        for i in evidence[pending.pop()].get("facts_ids",[]):
            if i in evidence and i not in ids:ids.add(i);pending.append(i)
    d["evidence"]={i:v for i,v in evidence.items() if i in ids}
    d["metrics"]={i:v for i,v in metrics.items() if i in mids or v.get("evidence_id") in ids}
    d["projects"]=[p for p in d.get("projects",[]) if set(p.get("evidence_ids",[]))<=ids]
    d.pop("role_strategies",None)
    d["method_e_placement_plan"]=[{**p,"evidence_ids":[i for i in p.get("evidence_ids",[]) if i in ids]} for p in d.get("method_e_placement_plan",[]) if p.get("evidence_ids") and set(p["evidence_ids"])<=ids]
    d["method_e_aliases"]={k:v for k,v in d.get("method_e_aliases",{}).items() if set(v.get("evidence_ids",[]))<=ids}
    return x

def is_input_limit(exc):
    return "input byte ceiling exceeded" in str(exc).casefold()

def incomplete(exc):
    return isinstance(exc,ValueError) and "incomplete or refused response" in str(exc).casefold()

@contextmanager
def transport_recovery(u):
    original=u.cached_response
    def wrapped(pipe,p,name,job,data,prompt,body,cap=5200,schema=None,model=None):
        try:return original(pipe,p,name,job,data,prompt,body,cap,schema,model)
        except (p.ac.Deferred,ValueError) as exc:
            if name not in RECOVERABLE or not (is_input_limit(exc) or incomplete(exc)):raise
            reason="input_bytes" if is_input_limit(exc) else "incomplete"
            print("Method E recovery:",name,reason,"original bytes",len(u.compact(body).encode("utf-8")),flush=True)
            small=compact_body(body,name)
            if is_input_limit(exc) and small==body:
                raise  # Never repeat an unchanged oversized request.
            # Original audit remains mandatory; no partial audit is accepted.
            # A larger output allowance plus concise explanations is bounded.
            limit=max(cap,2400) if name=="final_pdf_audit" else cap
            extra="\nReturn complete schema-compliant JSON. Keep explanatory notes concise; do not omit any required field or unsupported claim."
            try:
                return original(pipe,p,name+"_transport_recovery_v1",job,data,prompt+extra,small,limit,schema,model)
            except p.ac.Deferred as retry:
                if not is_input_limit(retry) or name not in ("method_e_structural_repair_v1","v13_semantic_patch"):raise
                scoped=scoped_repair_body(body,name)
                if scoped==small:raise
                print("Method E scoped repair:",name,"bytes",len(u.compact(scoped).encode("utf-8")),flush=True)
                return original(pipe,p,name+"_scoped_repair_v1",job,data,prompt+extra+"\nRepair only using supplied cited evidence; remove unsupported content rather than inventing replacements.",scoped,limit,schema,model)
    u.cached_response=wrapped
    try:yield
    finally:u.cached_response=original
