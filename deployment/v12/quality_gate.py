"""Pre-draft triage from a validated evidence plan, not an ATS score."""
def weak_mandatory_fit(criteria,matches):
    mandatory=[c["id"] for c in criteria if c.get("classification")=="mandatory"]
    by={r["requirement_id"]:r["status"] for r in matches}
    if len(mandatory)<3:return None
    missing=[i for i in mandatory if by.get(i)=="unconfirmed"]
    # Hold a strong pattern of missing mandatory evidence. Unknown is not proof
    # of absence; owner can review. Do not penalize preferred/transferable alone.
    if len(missing)>=2 and len(missing)*2>len(mandatory):
        return {"mandatory":len(mandatory),"unconfirmed":len(missing),"requirement_ids":missing}
    return None
