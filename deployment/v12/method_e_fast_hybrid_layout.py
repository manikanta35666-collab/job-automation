"""Production hybrid: keep Fast 0.3 writer inputs and draft intact.
Local, source-backed post-draft headline and row filling before the existing
independent factual audit. No added model requests, no automatic approval.
"""
import copy
from deployment.v12 import method_e_fast_quality as q,method_e_fast_v04 as v04

ROW_FILL_LIMIT = 64

def eligible_skills(data,u,e):
    positive=[u.source_text(data["evidence"],[i]) for i in data["evidence"]]
    return {s for s in data["skills"] if any(e.has_term(t,s) for t in positive)}

def polish(pipe,p,job,raw,result,data,criteria,plan,u,e):
    baseline=copy.deepcopy(raw)
    original_result=result
    folder=pipe.work/"final"
    names=("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json")
    saved={n:(folder/n).read_bytes() for n in names}
    report={"baseline_headline":raw["headline"],"headline_trials":[],"added":[]}
    options=plan.get("headline_options",[]) if data.get("v16") else v04.headline_options(data,criteria,u.source_text,e.role_jd)
    for option in options[:3]:
        if option["headline"]==baseline["headline"]:break
        candidate=q.apply_headline(baseline,option)
        if u.errors(candidate,data,p.be):
            report["headline_trials"].append({"headline":option["headline"],"accepted":False,"reason":"structural gate"});continue
        accepted=False
        try:
            trial=u.render(pipe,p,job,candidate,data)
            if trial["pages"]!=1 or not 8<=trial["bottom_margin_pt"]<=36 or trial["minimum_font_pt"]+0.001<original_result["minimum_font_pt"]:
                raise ValueError("Headline layout or font regression")
            actual=u.read(folder/"evidence_audit.json")["content"]
            if actual!=candidate or candidate["roles"]!=baseline["roles"] or candidate["summary"]!=baseline["summary"] or candidate["skills"]!=baseline["skills"]:
                raise ValueError("Locked content changed")
            raw,result=candidate,trial
            plan["headline_plan"]=copy.deepcopy(option)
            data["method_e_fast_headline_plan"]=copy.deepcopy(option)
            accepted=True
            report["headline_trials"].append({"headline":option["headline"],"accepted":True})
        except (ValueError,OSError) as exc:
            report["headline_trials"].append({"headline":option["headline"],"accepted":False,"reason":str(exc)[:180]})
        finally:
            if not accepted:
                for n,b in saved.items():(folder/n).write_bytes(b)
        if accepted:break
    # Keep the 44-skill drafting target, but use available width after layout.
    expanded=bool(data.get("v16"))
    if expanded:data["method_e_skill_limit"]=ROW_FILL_LIMIT
    raw,result,space=v04.optimize(pipe,p,job,raw,result,data,u,e.skill_family,
                                 limit=ROW_FILL_LIMIT if expanded else 44,
                                 protected=plan["protected"],eligible=eligible_skills(data,u,e),
                                 expanded=expanded)
    u.check(raw["roles"]==baseline["roles"] and raw["summary"]==baseline["summary"]
            and raw["skills"][:len(baseline["skills"])]==baseline["skills"],"Hybrid local polish changed locked content")
    report.update(space,baseline_headline=baseline["headline"],final_headline=raw["headline"],
                  evidence_gate=True,unchanged_experience=True,unchanged_summary=True)
    return raw,result,report
