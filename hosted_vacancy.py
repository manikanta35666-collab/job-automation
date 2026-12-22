"""Conservative first-party hosted job page recovery.

Only provider-hosted, job-specific HTTPS URLs are accepted. No arbitrary URLs,
cross-tenant redirects, login, page scraping heuristics, or inferred eligibility.
A single matching structured JobPosting is required.
"""
import json,re
from datetime import datetime,timezone
from urllib.parse import urlsplit,urljoin
from vacancy_identity import canonical_url,title_key,name_key

HOSTS={
 "csod.com":r"^/ux/ats/careersite/\d+/home/requisition/\d+/?$",
 "recruitee.com":r"^/o/[^/]+/?$",
 "softgarden.io":r"^/job/\d+(?:/[^/]+)?/?$",
 "myworkdayjobs.com":r"^/.+/job/.+",
 "teamtailor.com":r"^/jobs/\d+(?:-[^/]+)?/?$",
 "apply.workable.com":r"^/[^/]+/j/[A-Za-z0-9]+/?$",
 "careers.hibob.com":r"^/jobs/[A-Fa-f0-9-]{36}/?$",
 "eightfold.ai":r"^/careers/job/\d+/?$",
}
def provider(url):
    try:
        p=urlsplit(str(url or "").strip())
        if p.scheme!="https" or p.username or p.password or p.port not in (None,443):return ""
        h=p.hostname or ""
        if not re.fullmatch(r"[a-z0-9.-]+",h):return ""
        for suffix,pattern in HOSTS.items():
            if (h==suffix or h.endswith("."+suffix)) and re.fullmatch(pattern,p.path):
                return suffix
    except ValueError:pass
    return ""

def _nodes(value):
    if isinstance(value,list):
        for v in value:yield from _nodes(v)
    elif isinstance(value,dict):
        t=value.get("@type",[])
        if any(str(x).rstrip("/").split("/")[-1]=="JobPosting" for x in ([t] if isinstance(t,str) else t if isinstance(t,list) else [])):yield value
        if "@graph" in value:yield from _nodes(value["@graph"])
        if "mainEntity" in value:yield from _nodes(value["mainEntity"])

def _names(value):
    if isinstance(value,list):
        return [s for x in value for s in _names(x)]
    if isinstance(value,str):return [value.strip()] if value.strip() else []
    if isinstance(value,dict):
        return _names(value.get("name") or value.get("addressCountry") or value.get("addressLocality"))
    return []
def _country(value):
    # Country codes from an explicit country field, never an addressRegion.
    return {"DE":"Germany","DEU":"Germany","US":"United States","USA":"United States","GB":"United Kingdom","GBR":"United Kingdom"}.get(str(value).upper(),value)
def _locations(value):
    if isinstance(value,list):return [s for x in value for s in _locations(x)]
    if not isinstance(value,dict):return []
    addr=value.get("address",{})
    if isinstance(addr,dict):
        return [", ".join(x for k in ("addressLocality","addressRegion","addressCountry") for x in (_country(z) if k=="addressCountry" else z for z in _names(addr.get(k))))]
    return []
def _orgkey(name):
    name=re.sub(r"\b(?:gmbh|ag|inc|ltd|limited|llc|se|sarl|company|corp|corporation)\b","",str(name),flags=re.I)
    return name_key(name)
def posting_id(url):
    """Only provider-defined requisition IDs, not matching titles or slugs."""
    p=urlsplit(url);src=provider(url);path=p.path.rstrip("/")
    patterns={"csod.com":r"/requisition/(\d+)$","softgarden.io":r"^/job/(\d+)(?:/|$)", "teamtailor.com":r"^/jobs/(\d+)(?:-|$)",
              "myworkdayjobs.com":r"_([A-Za-z]*[-]?\d[A-Za-z0-9-]*)$",
              "recruitee.com":r"^/o/(\d+)$", "apply.workable.com":r"/j/([A-Za-z0-9]+)$",
              "careers.hibob.com":r"/jobs/([A-Fa-f0-9-]{36})$", "eightfold.ai":r"/careers/job/(\d+)$"}
    m=re.search(patterns.get(src,r"(?!)"),path)
    return m.group(1).lower() if m else ""
def tenant(url):
    p=urlsplit(url)
    # Workable's tenant is part of the path, not host.
    return (p.hostname,p.path.split("/")[1].lower() if provider(url)=="apply.workable.com" else "")
def same_posting(a,b):
    if not provider(a) or not provider(b) or tenant(a)!=tenant(b):return False
    return canonical_url(a)==canonical_url(b) or bool(posting_id(a) and posting_id(a)==posting_id(b))
def structured_nodes(html):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,"html.parser")
    for script in soup.find_all("script",type="application/ld+json"):
        try:yield from _nodes(json.loads(script.string or script.get_text()))
        except (ValueError,TypeError):continue
def matching_nodes(job,html):
    items=list(structured_nodes(html))
    if not items:raise ValueError("structured JobPosting missing")
    items=[x for x in items if title_key(x.get("title"))==title_key(job.get("Title"))]
    if not items:raise ValueError("structured title mismatch")
    items=[x for x in items if any(_orgkey(n) and _orgkey(n)==_orgkey(job.get("Company")) for n in _names(x.get("hiringOrganization")))]
    if not items:raise ValueError("structured employer mismatch")
    return items
def parse(job,html,now=None,final_url=None):
    """Verify employer, title and exact identity, including bounded redirects."""
    from jd_quality import clean,health
    url=job.get("URL","");src=provider(url);final_url=final_url or url
    if not src or provider(final_url)!=src or tenant(final_url)!=tenant(url):raise ValueError("unapproved hosted vacancy URL")
    matches=[]
    for item in matching_nodes(job,html):
        published=item.get("url") or final_url
        if not isinstance(published,str) or not same_posting(published,final_url):continue
        if not same_posting(url,final_url):
            # A numeric ID-to-slug redirect is accepted only with the original
            # identifier explicitly supplied in the final structured posting.
            ident=item.get("identifier")
            value=ident.get("value") if isinstance(ident,dict) else ident
            if posting_id(final_url) or not posting_id(url) or str(value).lower()!=posting_id(url):continue
        matches.append(item)
    if len(matches)!=1:raise ValueError("structured posting identity mismatch or ambiguous")
    j=matches[0]
    if j.get("validThrough"):
        try:
            expiry=datetime.fromisoformat(str(j["validThrough"]).replace("Z","+00:00"))
            if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
            if expiry<(now or datetime.now(timezone.utc)):raise ValueError("official posting expired")
        except (TypeError,OverflowError):raise ValueError("unusable expiry")
    desc=clean(j.get("description"))
    location=[x for x in _locations(j.get("jobLocation")) if x]
    remote=str(j.get("jobLocationType","")).upper()=="TELECOMMUTE"
    eligible=[_country(x) for x in _names(j.get("applicantLocationRequirements"))]
    if remote:
        # Keep applicant country restrictions separate from office addresses.
        loc="Remote: "+", ".join(eligible) if eligible else "Remote"
    else:
        loc="; ".join(location)
    if not loc:raise ValueError("official structured location missing")
    out={**job,"Source":"official-hosted:"+src,"Job description":desc[:45000],"Location":loc}
    if not health(out)["ready"]:raise ValueError("official structured JD still incomplete")
    return out

def page(url,accept,redirects=0):
    """Read an allowlisted, bounded public page; reject every unsafe redirect."""
    from recovery_transport import get
    original=url
    for i in range(redirects+1):
        with get(url,timeout=(6,15),allow_redirects=False,stream=True,headers={"User-Agent":"PersonalJobTracker/1.0"}) as r:
            if r.status_code in (301,302,303,307,308):
                target=urljoin(url,r.headers.get("Location",""))
                if i==redirects or not accept(original,target):raise ValueError("unsafe or excessive posting redirect")
                url=target;continue
            if r.status_code!=200:raise ValueError("hosted posting HTTP "+str(r.status_code))
            raw=bytearray()
            for chunk in r.iter_content(65536):
                raw.extend(chunk)
                if len(raw)>2_000_000:raise ValueError("hosted posting response too large")
            return raw.decode("utf-8",errors="replace"),url
    raise ValueError("posting redirect exhausted")
def redirect_allowed(a,b):
    return bool(provider(a) and provider(a)==provider(b) and tenant(a)==tenant(b))
def fetch(job):
    url=job.get("URL")
    if not provider(url):raise ValueError("unapproved hosted vacancy URL")
    raw,final=page(url,redirect_allowed,redirects=2)
    try:return parse(job,raw,final_url=final)
    except ValueError as exc:
        # Never retry access denial, expired postings, identity mismatch,
        # incomplete structured data or quota rejection through a browser.
        import os
        if str(exc)!="structured JobPosting missing" or os.environ.get("V17_BROWSER_RECOVERY")!="1":raise
        from public_jd_browser import render
        rendered=render(final,redirect_allowed)
        return parse(job,rendered,final_url=final)
