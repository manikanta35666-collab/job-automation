"""Read-only history checks before spending or publishing.
Same-title evidence is a review hold, never an identity merge or rejection."""
import re
import unicodedata
from collections import defaultdict
from vacancy_identity import exact_keys

def normalized_words(value):
    s=unicodedata.normalize("NFKD",str(value or "")).casefold()
    s="".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+",s))

def company_key(value):
    s=normalized_words(value)
    s=re.sub(r"(?:\s+(?:gmbh|inc|ltd|llc|ag|se|limited|b v))+$","",s).strip()
    # Observed cross-source brand variants. Used only for conservative review holds.
    return {"scalable":"scalable capital"}.get(s,s)

def role_key(value):
    s=str(value or "")
    s=re.sub(r"\(\s*(?:all genders|[mfwxd]\s*[/|]\s*[mfwxd]\s*[/|]\s*[mfwxd])\s*\)","",s,flags=re.I)
    s=re.sub(r"\s*[-–—|]\s*(?:berlin|hamburg|munich|münchen|cologne|köln|frankfurt|germany|remote|hybrid)\s*$","",s,flags=re.I)
    return normalized_words(s)

def has_pdf(app):
    return any(str(app.get(k) or "").strip() for k in ("Resume URL","Resume File ID","Additional resume PDF"))

def has_history(app):
    return has_pdf(app) or str(app.get("Application Status") or "").strip().casefold() not in ("","not applied")

def _app_job(jid,app,jobs):
    record=dict(jobs.get(jid,{}))
    for k in ("Company","Title","Location"):
        if app.get(k):record[k]=app[k]
    if not record.get("URL"):record["URL"]=app.get("Career URL","")
    return record

def _keys(job,app=None):
    k=set(exact_keys(job))
    if app and app.get("Career URL"):k.update(exact_keys({"URL":app["Career URL"]}))
    return k

def _boards(job,app=None):
    return {k[1:3] for k in _keys(job,app) if k[0]=="ats"}

def _shingles(text):
    words=normalized_words(text).split()
    if len(words)<100:return set()
    return set(zip(words,words[1:],words[2:]))

def related_history(jobs,apps):
    """Check all Applications history, including manual rows and alternate PDFs,
    even if the historical Jobs row is missing. Return only holds."""
    apps=dict(apps)
    # A legacy Jobs-only active status must also block another vacancy with
    # the same identity, even before its Applications entry is reconciled.
    for jid,job in jobs.items():
        status=job.get("Application status")
        if status in ("Applied","Interview","Offer","Rejected","Withdrawn") and not has_history(apps.get(jid,{})):
            apps[jid]={"Application Status":status,"Company":job.get("Company"),
                       "Title":job.get("Title"),"Career URL":job.get("URL")}
    exact=defaultdict(set);companies=defaultdict(set);titles=defaultdict(set);boards=defaultdict(set);history={}
    for jid,app in apps.items():
        if not has_history(app):continue
        row=_app_job(jid,app,jobs);history[jid]=row
        c,t=company_key(row.get("Company")),role_key(row.get("Title"))
        for k in _keys(row,app):exact[k].add(jid)
        if c:companies[c].add(jid)
        if c and t:titles[(c,t)].add(jid)
        if t:
            for b in _boards(row,app):boards[(b,t)].add(jid)
    out={}
    for jid,job in jobs.items():
        if has_history(apps.get(jid,{})):continue
        hits=set()
        for k in _keys(job):hits.update(exact.get(k,()))
        hits.discard(jid)
        if hits:
            out[jid]="Duplicate: prior application or PDF, same URL/ATS identity ("+", ".join(sorted(hits))+")"
            continue
        c,t=company_key(job.get("Company")),role_key(job.get("Title"))
        hits=set(titles.get((c,t),())) if c and t else set()
        if t:
            for b in _boards(job):hits.update(boards.get((b,t),()))
        hits.discard(jid)
        if hits:
            out[jid]="Needs duplicate review: prior application or PDF, same normalized role ("+", ".join(sorted(hits))+")"
            continue
        if not c or not t:continue
        tokens=set(t.split())
        for earlier in sorted(companies.get(c,())):
            if earlier==jid:continue
            prior=history[earlier];other=set(role_key(prior.get("Title")).split())
            if not other or len(tokens&other)/max(1,len(tokens|other))<.67:continue
            left,right=_shingles(job.get("Job description")),_shingles(prior.get("Job description"))
            if left and right and len(left&right)/len(left|right)>=.85:
                out[jid]="Needs duplicate review: similar prior vacancy description ("+earlier+")"
                break
    return out

