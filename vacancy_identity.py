"""Stable, conservative vacancy identity. Never merge by title alone."""
import re
import hashlib
import unicodedata
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode,parse_qs

TRACKING={"gh_src","fbclid","gclid","msclkid","trid","source","referrer","trackingid"}
def canonical_url(value):
    try:
        p=urlsplit(str(value or "").strip())
        if p.scheme.lower() not in ("http","https") or not p.hostname or p.username or p.password:return ""
        query=[(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not k.lower().startswith("utm_") and k.lower() not in TRACKING]
        return urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path.rstrip("/"),urlencode(sorted(query)),""))
    except ValueError:return ""

def normalized(value):
    return " ".join(unicodedata.normalize("NFKC",str(value or "")).casefold().split())

def name_key(value):
    return re.sub(r"[\W_]+","",normalized(value))

def title_key(value):
    s=normalized(value)
    s=re.sub(r"\(\s*(?:all genders|[mfwxd]\s*[/|]\s*[mfwxd]\s*[/|]\s*[mfwxd])\s*\)","",s)
    return name_key(s)

def jd_hash(value):
    return hashlib.sha256(normalized(value).encode()).hexdigest()

def ats_identity(url):
    u=canonical_url(url)
    if not u:return None
    p=urlsplit(u); host=p.hostname; seg=[s for s in p.path.split("/") if s]
    if host in ("boards.greenhouse.io","job-boards.greenhouse.io","boards.eu.greenhouse.io","job-boards.eu.greenhouse.io") and len(seg)>=3 and seg[1]=="jobs" and seg[2].isdigit():
        region="eu" if ".eu." in host else "global"
        return ("greenhouse",region+":"+seg[0].lower(),seg[2])
    if host in ("jobs.lever.co","jobs.eu.lever.co","jobs.ashbyhq.com") and len(seg)>=2 and re.fullmatch(r"[a-fA-F0-9-]{36}",seg[1]):
        provider="ashby" if host=="jobs.ashbyhq.com" else "lever-eu" if host=="jobs.eu.lever.co" else "lever"
        return (provider,seg[0].lower(),seg[1].lower())
    if host.endswith((".jobs.personio.de",".jobs.personio.com")) and len(seg)>=2 and seg[0]=="job" and seg[1].isdigit():
        return ("personio",host.split(".jobs.personio.")[0],seg[1])
    if host=="jobs.smartrecruiters.com" and len(seg)>=2:
        m=re.match(r"^(\d+)(?:-|$)",seg[1])
        if m:return ("smartrecruiters",seg[0].lower(),m.group(1))
    return None

def listing_identity(url):
    """Stable public listing IDs across tracking links, without treating them as ATS proof."""
    try:
        p=urlsplit(canonical_url(url));h=(p.hostname or "").lower()
        if h=="linkedin.com" or h.endswith(".linkedin.com"):
            match=re.fullmatch(r"/jobs/view/(?:[^/]+-)?(\d+)",p.path)
            if match:return ("listing","linkedin",match.group(1))
        if (h=="indeed.com" or h.endswith(".indeed.com") or h=="indeed.de" or h.endswith(".indeed.de")) and p.path=="/viewjob":
            ids=[v.lower() for k,v in parse_qsl(p.query) if k=="jk" and re.fullmatch(r"[a-fA-F0-9]{16}",v)]
            if len(ids)==1:return ("listing","indeed",ids[0])
    except ValueError:pass
    return None

def exact_keys(job):
    keys=[]
    for raw in (job.get("Canonical URL"),job.get("URL")):
        u=canonical_url(raw)
        if not u:continue
        keys.append(("url",u))
        a=ats_identity(u);listing=listing_identity(u)
        if a:keys.append(("ats",)+a)
        # Exact native Greenhouse requisition ID + employer, not title-only.
        # Both URL forms occur in the employer's own public feed.
        company=name_key(job.get("Company"))
        if company:
            if a and a[0]=="greenhouse":
                keys.append(("greenhouse-employer-id",company,a[2]))
            elif str(job.get("Source","")).lower()=="greenhouse":
                ids=parse_qs(urlsplit(u).query).get("gh_jid",[])
                if len(ids)==1 and ids[0].isdigit():keys.append(("greenhouse-employer-id",company,ids[0]))
        if listing:keys.append(listing)
    return list(dict.fromkeys(keys))

def direct(job):
    return bool(ats_identity(job.get("Canonical URL") or job.get("URL")))

def related(a,b):
    if set(exact_keys(a))&set(exact_keys(b)):return "confirmed identity"
    x=ats_identity(a.get("Canonical URL") or a.get("URL"))
    y=ats_identity(b.get("Canonical URL") or b.get("URL"))
    # Distinct known requisitions on the same board are different jobs.
    if x and y and x[:2]==y[:2] and x[2]!=y[2]:return ""
    if not name_key(a.get("Company")) or name_key(a.get("Company"))!=name_key(b.get("Company")):return ""
    if not title_key(a.get("Title")) or title_key(a.get("Title"))!=title_key(b.get("Title")):return ""
    loc1=name_key(a.get("Location"));loc2=name_key(b.get("Location"))
    text1=normalized(a.get("Job description"));text2=normalized(b.get("Job description"))
    # Similar titles on separate sources are review candidates, not merge decisions.
    if loc1 and loc2 and (loc1 in loc2 or loc2 in loc1):return "possible cross-source duplicate"
    if len(text1)>=300 and len(text2)>=300:
        def shingles(text):
            w=text.split()
            return set(zip(w,w[1:],w[2:]))
        s1,s2=shingles(text1),shingles(text2)
        if s1 and s2 and len(s1&s2)/len(s1|s2)>=.8:return "possible description duplicate"
    return ""

def collapse_exact(rows):
    result=[];index={}
    for job in rows:
        keys=exact_keys(job)
        hits={index[k] for k in keys if k in index}
        if len(hits)>1:raise ValueError("Conflicting vacancy identities")
        if hits:
            i=hits.pop()
            old=result[i]
            if direct(job) and not direct(old) or bool(direct(job))==bool(direct(old)) and len(job.get("Job description",""))>len(old.get("Job description","")):
                result[i]=job
        else:
            i=len(result);result.append(job)
        for k in keys:index[k]=i
    return result

