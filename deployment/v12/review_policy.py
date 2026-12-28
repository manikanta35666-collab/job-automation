"""Review Queue is the primary external fit interface; no new Sheet schema."""
import math,re
from datetime import datetime,timezone,timedelta
CLAUDE_VERSION="claude-review-v2"
WAIT_PREFIX="awaiting-claude-v1:"
FIT_THRESHOLD=70
GRACE_HOURS=3
FIELDS=("Match score","AI recommendation","German requirement","Key strengths / reasoning","Gaps and blockers")
GENERIC=("Apply with generic Tech resume","Apply with generic Product resume","Apply with generic Growth resume")
DECISIONS=("Generate resume",*GENERIC,"Hold","Skip")

def fields(entry):
    return [entry.get(k,"") if entry.get(k) is not None else "" for k in FIELDS]

def score(entry):
    try:
        v=entry.get("Match score","")
        if isinstance(v,bool):return None
        n=float(v)
        return n if math.isfinite(n) and 0<=n<=100 else None
    except (ValueError,TypeError):return None

def incomplete_hold(entry):
    if entry.get("Your decision")!="Hold":return False
    f=str(entry.get("AI recommendation","")).strip()
    gap=str(entry.get("Gaps and blockers","")).strip()
    # Explicit Claude marker, or the exact legacy system placeholder on a
    # manual-listing row. Other eligibility/owner/duplicate holds are untouched.
    return (f=="Hold" and bool(re.match(r"^Incomplete JD\b",gap,re.I))) or (
        f=="Manual review — generic resume possible"
        and gap=="Incomplete or unverified JD. No automated fit score or tailored generation."
        and str(entry.get("Migration / processing status","")).startswith("Manual listing review:")
        and score(entry) is None)

def assessed(entry):
    """Recognize the direct Review Queue contract, not arbitrary score strings."""
    decision=entry.get("Your decision");rec=entry.get("AI recommendation")
    gap=str(entry.get("Gaps and blockers") or "").strip()
    strength=str(entry.get("Key strengths / reasoning") or "").strip()
    if incomplete_hold(entry):return True
    if decision=="Hold":return rec=="Hold" and bool(gap)
    if decision=="Skip":return rec in ("Skip","Skip - gate","Already applied") and bool(gap)
    if decision=="Generate resume":return rec in ("Generate resume","Owner request") and score(entry) is not None and bool(strength)
    if decision in GENERIC:return rec==decision and score(entry) is not None and bool(strength)
    # A fully written provisional assessment can remain pending for capacity.
    if decision=="Pending review":return rec in ("Generate resume",*GENERIC) and score(entry) is not None and bool(strength)
    return False

def external_result(job,entry,internal_fields,internal_version):
    from deployment.v12.simple_screen import fingerprint
    if entry.get("Evaluation fingerprint")!=fingerprint(job) or not assessed(entry):return False
    if entry.get("AI recommendation")=="Manual review — generic resume possible":return False # legacy placeholder, not Claude authorship
    if entry.get("Evaluation version")==CLAUDE_VERSION:return True
    # Internal evidence scores must retain their own exact validator and cannot
    # be promoted merely because the display recommendation matches a decision.
    if internal_version.startswith("fit-") and list(map(str,fields(entry)))==list(map(str,internal_fields)):return False
    if str(entry.get("Evaluation version","")).startswith("fit-") and not internal_version.startswith("fit-"):return False
    return True

def wait_version(entry,job,now=None,reset=False):
    from deployment.v12.simple_screen import fingerprint
    prior=str(entry.get("Evaluation version",""))
    if not reset and entry.get("Evaluation fingerprint")==fingerprint(job) and prior.startswith(WAIT_PREFIX):
        try:datetime.fromisoformat(prior[len(WAIT_PREFIX):]);return prior
        except ValueError:pass
    return WAIT_PREFIX+(now or datetime.now(timezone.utc)).isoformat()

def due(job,entry,now=None):
    from deployment.v12.simple_screen import fingerprint
    if entry.get("Your decision")!="Pending review" or entry.get("Evaluation fingerprint")!=fingerprint(job):return False
    if entry.get("Evaluation version")==CLAUDE_VERSION or assessed(entry):return False
    v=str(entry.get("Evaluation version",""))
    # Every newly exposed/recovered vacancy gets a Claude-first waiting window.
    if not v.startswith(WAIT_PREFIX):return False
    try:
        ts=datetime.fromisoformat(v[len(WAIT_PREFIX):])
        return ts.tzinfo is not None and (now or datetime.now(timezone.utc))-ts>=timedelta(hours=GRACE_HOURS)
    except (ValueError,TypeError):return False

def approval(job,entry,rec=None):
    """Recognize the actual Review Queue write contract at every admission.
    P is derived metadata, not an authorization prerequisite. Claude writes
    E:I and L only. A complete current decision must work even before the
    free reconciler has stamped P (or if a protected write is deferred).
    Internal scores must still pass their dedicated anchored validator.
    """
    from deployment.v12.simple_screen import fingerprint
    from jd_quality import health
    n=score(entry)
    if not (entry.get("Evaluation fingerprint")==fingerprint(job)
        and entry.get("Your decision")=="Generate resume"
        and entry.get("AI recommendation")=="Generate resume"
        and n is not None and n>=FIT_THRESHOLD
        and all(str(entry.get(k) or "").strip() for k in FIELDS[2:])
        and health(job)["ready"]):
        return False
    version=str(entry.get("Evaluation version") or "")
    if version!=CLAUDE_VERSION and version not in ("","Fit not assessed") and not version.startswith(WAIT_PREFIX):
        return False
    # A cached internal result is not external evidence simply because P was
    # cleared. Compare its substantive display fields, ignoring numeric format.
    rec=rec or {}
    if rec.get("Evaluation fingerprint")==fingerprint(job) and str(rec.get("Evaluator version","")).startswith("fit-"):
        internal_score=score({"Match score":rec.get("Professional fit")})
        if (n==internal_score and entry.get("AI recommendation")==rec.get("Recommendation")
            and str(entry.get("Key strengths / reasoning","")).strip()==str(rec.get("Strengths","")).strip()
            and str(entry.get("Gaps and blockers","")).strip()==str(rec.get("Gaps / eligibility","")).strip()):
            return False
    return True

def eligibility_blocker(job):
    """Do not infer work permission or citizenship; hold explicit unmet/unknown requirements."""
    from jd_quality import clean
    text=clean(job.get("Job description",""))
    # Recognize the narrow explicit case where an employer sponsors Germany
    # but requires existing authorization in OTHER countries. Do not waive
    # independent Germany requirements or infer sponsorship elsewhere.
    text=re.sub(r"\bwe can sponsor visas? (?:to|for|in) Germany\s*[;,.]\s*for (?:any )?other countr(?:y|ies),?\s*you need to have existing right to work\b",
                "Employer explicitly offers Germany visa sponsorship",text,flags=re.I)
    for clause in re.split(r"[\n.!?;]+",text.casefold()):
        if re.search(r"\b(?:not required|not necessary|not mandatory|preferred|nice.to.have|sponsorship (?:is )?available)\b",clause):continue
        if re.search(r"\b(?:no (?:visa )?sponsorship|unable to sponsor|cannot (?:provide )?sponsor|without (?:visa )?sponsorship)\b",clause):return True
        if re.search(r"\b(?:citizenship|citizen|security clearance|right to work|work authori[sz]ation|work permit|working permit)\b",clause) and re.search(r"\b(?:must|required|mandatory|essential|only| prerequisite|have|hold|possess|need)\b",clause):return True
    return False

def recovery_open(entry,manual_hold=False):
    return not manual_hold and (entry.get("Your decision") in ("",None,"Pending review") or incomplete_hold(entry))

def can_requeue(job,entry,label,recovery=None,manual_hold=False,app=None):
    from deployment.v12.simple_screen import fingerprint,eligible
    from jd_quality import health
    if manual_hold or app or not incomplete_hold(entry) or not eligible(label) or not health(job)["ready"]:return False
    changed=bool(entry.get("Evaluation fingerprint")) and entry.get("Evaluation fingerprint")!=fingerprint(job)
    outcome=(recovery or {}).get("Recovery outcome","")
    return changed or outcome.startswith("upgraded official JD/location")

def protected_edits(qws,edits,queue):
    """Recheck mutable review cells immediately before writes. Sheets has no CAS."""
    if not edits:return []
    baseline={row:(jid,e) for jid,(row,e) in queue.items()}
    last=max(baseline,default=1)
    if last<2:return edits
    actual=qws.get(f"E2:T{last}",value_render_option="UNFORMATTED_VALUE")
    def norm(v):return "" if v is None else str(v)
    blocked=set()
    for row,(jid,e) in baseline.items():
        raw=actual[row-2] if row-2<len(actual) else []
        raw=raw+[""]*(16-len(raw))
        expected=fields(e)+[e.get("Your decision",""),jid,e.get("Evaluation version",""),e.get("Evaluation fingerprint","")]
        live=raw[:5]+[raw[7],raw[10],raw[11],raw[14]]
        if list(map(norm,expected))!=list(map(norm,live)):blocked.add(row)
    if blocked:print("Concurrent review changes preserved:",len(blocked),flush=True)
    return [edit for edit in edits if int(re.search(r"[A-Z]+(\d+)",edit["range"]).group(1)) not in blocked]
