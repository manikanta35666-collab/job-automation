"""Durable, free recovery policy. Job identity is never guessed from a title."""
import hashlib,json,re
from datetime import datetime,timezone,timedelta
from vacancy_identity import canonical_url,ats_identity,exact_keys
from hosted_vacancy import provider
from aggregator_vacancy import supported

def recovery_url(job):
    # A previously verified official alias is a better recovery route than its
    # original aggregator. Only accept recognized job-specific URLs.
    for url in (job.get("_recovery_url"),job.get("Canonical URL"),job.get("URL")):
        if ats_identity(url) or provider(url) or supported(url):return url
    return ""

def input_hash(job):
    return hashlib.sha256(json.dumps([job.get(k,"") for k in ("URL","Canonical URL","Company","Title","Job description","Location","Source","_manual_url")],ensure_ascii=False).encode()).hexdigest()

def kind(outcome):
    s=str(outcome or "").lower()
    if "official posting expired" in s or "official ATS HTTP 410".lower() in s:return "Vacancy closed (official source)"
    if "retry_at=" in s or "429" in s or "403" in s or "access blocked" in s:return "JD access blocked"
    if "duplicate" in s:return "Duplicate review required"
    if "manual jd required" in s or "no unique" in s or "mismatch" in s or "unsupported" in s or "not found or ambiguous" in s:return "Manual JD required"
    if "incomplete" in s or "lacks complete" in s or "shorter" in s:return "JD partially retrieved"
    return "JD recovery pending"

def retry_due(previous,key,now):
    if previous.get("Recovery input hash")!=key or not previous.get("Last recovery attempt UTC"):return True
    outcome=previous.get("Recovery outcome","")
    state=kind(outcome)
    if state in ("Vacancy closed (official source)","Duplicate review required","Manual JD required"):return False
    try:
        retry=re.search(r"retry_at=([^\s;]+)",outcome)
        if retry:return now>=datetime.fromisoformat(retry.group(1))
        attempt=datetime.fromisoformat(previous["Last recovery attempt UTC"])
        return now-attempt>=timedelta(days=7 if state=="JD access blocked" or "unchanged" in outcome or "404" in outcome else 2)
    except (ValueError,TypeError):return True

def safe_alias(job):
    """Allow a verified recognized official alias without changing original Job ID."""
    link=job.get("Canonical URL","")
    original=job.get("URL","")
    if canonical_url(original)==link and link:return True
    src=str(job.get("Source","")).lower()
    a=ats_identity(link)
    return bool(original and canonical_url(original) and link==canonical_url(link) and
                ((a and src==a[0]) or (provider(link) and src=="official-hosted:"+provider(link))))

def manual_ids(ss):
    from deployment.v12.manual_jobs import HEADERS
    rows=ss.worksheet("Manual Jobs").get_all_values()
    return {r[0] for r in rows[1:] if r and r[0] and len(r)>7 and r[6]!="Hold" and not r[7].startswith("Closed")}

def manual_actions(ss):
    """Only exact imported IDs with explicit owner action, never title guesses."""
    from deployment.v12.manual_jobs import HEADERS,GENERATE
    rows=ss.worksheet("Manual Jobs").get_all_values()
    if not rows or rows[0]!=HEADERS:raise ValueError("Unexpected Manual Jobs schema")
    held=set();generate=set()
    for raw in rows[1:]:
        r=dict(zip(HEADERS,raw))
        jid=r.get("ID","")
        if not jid:continue
        if r.get("Action")=="Hold":held.add(jid)
        elif r.get("Action") in GENERATE and not str(r.get("Processing Status","")).startswith("Closed"):generate.add(jid)
    return held,generate-held

def unique_known_match(url,jobs):
    keys=set(exact_keys({"URL":url}))
    matches=[(jid,j) for jid,(_,j) in jobs.items() if keys&set(exact_keys(j))]
    return matches[0] if len(matches)==1 else None

def known_board_link(job,jobs):
    """Custom employer Greenhouse URL with explicit gh_jid + known employer board.
    No title-only cross-source merge and no conjectured board slug.
    """
    from urllib.parse import urlsplit,parse_qs
    from vacancy_identity import name_key,title_key
    u=canonical_url(job.get("URL"))
    if not u:return ""
    q=parse_qs(urlsplit(u).query).get("gh_jid",[])
    if len(q)!=1 or not q[0].isdigit():return ""
    emp=name_key(job.get("Company"))
    if not emp:return ""
    boards=set()
    for _,other in jobs.values():
        if name_key(other.get("Company"))!=emp:continue
        for link in (other.get("URL"),other.get("Canonical URL")):
            a=ats_identity(link)
            if a and a[0]=="greenhouse":boards.add(a[1])
    if len(boards)!=1:return ""
    region,board=next(iter(boards)).split(":",1)
    if not re.fullmatch(r"[a-z0-9_-]+",board):return ""
    host="job-boards.eu.greenhouse.io" if region=="eu" else "job-boards.greenhouse.io"
    return f"https://{host}/{board}/jobs/{q[0]}"

def candidate_links(job,jobs,max_links=3):
    """Suggest, never adopt, employer/title candidates without exact identity."""
    from vacancy_identity import name_key,title_key
    name,title=name_key(job.get("Company")),title_key(job.get("Title"))
    if not name or not title:return []
    found=[]
    for _,other in jobs.values():
        if name==name_key(other.get("Company")) and title==title_key(other.get("Title")):
            url=recovery_url(other)
            if url and (ats_identity(url) or provider(url)) and url not in found:
                found.append(url)
    return found[:max_links]

def manual_links(ss):
    """The owner can explicitly replace a linked manual row's URL with the
    official vacancy link. Conflicting replacements are never auto-selected.
    """
    rows=ss.worksheet("Manual Jobs").get_all_values()
    found={}
    for r in rows[1:]:
        if len(r)<8 or not r[0] or r[6]=="Hold" or r[7].startswith("Closed"):continue
        url=canonical_url(r[4])
        if ats_identity(url) or provider(url):
            found.setdefault(r[0],set()).add(url)
    return {j:next(iter(v)) for j,v in found.items() if len(v)==1}
