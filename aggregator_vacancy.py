"""Resolve a public job-specific aggregator record through explicit official links.
Never trust aggregator description/location, use title-only search or follow
tracking redirects. LinkedIn, Indeed and other unsupported boards stay on hold.
"""
import re
from urllib.parse import urlsplit,urljoin
from vacancy_identity import canonical_url,ats_identity
from hosted_vacancy import provider as hosted,matching_nodes,page
HOSTS={"arbeitnow.com":r"^/jobs/companies/[^/]+/[^/]+-\d+/?$","englishjobsgermany.com":r"^/jobs/[0-9a-f]{24}/?$",
       "startup.jobs":r"^/[^/]+-\d+/?$",
       "djinni.co":r"^/jobs/\d+-[^/]+/?$",
       "devglobaljobs.com":r"^/jobs/detail/\d+/?$"}
def supported(url):
    try:
        p=urlsplit(str(url or ""));h=(p.hostname or "").removeprefix("www.")
        return (p.scheme=="https" and not p.username and not p.password and p.port in (None,443)
                and h in HOSTS and bool(re.fullmatch(HOSTS[h],p.path)))
    except ValueError:return False
def is_official(url):
    try:
        p=urlsplit(str(url or ""))
        return p.scheme=="https" and not p.username and not p.password and p.port in (None,443) and bool(ats_identity(url) or hosted(url))
    except ValueError:return False
def resolve(job,html):
    from bs4 import BeautifulSoup
    source=job["URL"]
    if not supported(source):raise ValueError("unapproved aggregator vacancy URL")
    matches=matching_nodes(job,html)
    if len(matches)!=1:raise ValueError("ambiguous aggregator JobPosting")
    item=matches[0]
    published=item.get("url")
    # If the publisher names another aggregator job, reject it.
    if published and (not isinstance(published,str) or not (is_official(published) or canonical_url(published)==canonical_url(source))):
        raise ValueError("aggregator posting identity mismatch")
    links=[]
    for field in ("url","sameAs","applicationUrl","applyUrl"):
        vals=item.get(field,[])
        for val in vals if isinstance(vals,list) else [vals]:
            if isinstance(val,str) and is_official(val):links.append(val)
    # Anchor must explicitly indicate an employer/official application link.
    soup=BeautifulSoup(html,"html.parser")
    for a in soup.find_all("a",href=True):
        label=" ".join(a.get_text(" ",strip=True).casefold().split())
        if re.fullmatch(r"(?:apply (?:on|at|via) (?:the )?(?:company|employer|official)(?: website| site| careers page)?|(?:company|employer|official) (?:website|application|careers page)|original job posting)",label):
            link=urljoin(source,a["href"])
            if is_official(link):links.append(link)
    keys={}
    for link in links:
        key=ats_identity(link) or canonical_url(link)
        keys[key]=link
    if len(keys)!=1:raise ValueError("no unique explicit employer posting link")
    return next(iter(keys.values()))
def fetch(job):
    from jd_quality import fetch_exact
    html,_=page(job["URL"],lambda a,b:False)
    url=resolve(job,html)
    # Native/hosted official fetch separately validates exact job identity.
    out=fetch_exact({**job,"URL":url,"Canonical URL":url})
    return {**out,"URL":job["URL"],"Canonical URL":job.get("Canonical URL",""),"_verified_apply_url":url}
