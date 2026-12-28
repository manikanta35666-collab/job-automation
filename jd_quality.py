"""V15: conservative vacancy-content quality checks and authoritative ATS retrieval.
A structural pass means sufficient text for assessment, not employer verification.
Never upgrade an aggregator summary by length alone. No candidate data.
"""
import re,html
from functools import lru_cache
from bs4 import BeautifulSoup
from vacancy_identity import ats_identity,title_key,name_key
VERSION="jd-quality-v15.1"
REQ=re.compile(r"\b(?:requirements?|qualifications?|what (?:you(?:'ll| will)? (?:bring|need)|we(?:'re| are) looking for)|your (?:profile|experience|background|skills)|must[- ]haves?|you (?:have|bring|are experienced|are familiar|possess)|experience (?:in|with|as|of|working)|[0-9]+\+?\s*(?:years?|yrs?)|required skills|minimum qualifications|ideal candidate|about you|what makes you a (?:great )?fit|what we expect from you|what you bring|your toolkit|to be successful in this role|anforderungen|(?:dein|ihr) profil|berufserfahrung|qualifikation(?:en)?|voraussetzungen|(?:das|was) (?:bringst du mit|du mitbringst|sie mitbringen)|sie bringen mit)\b",re.I)
DUTY=re.compile(r"\b(?:responsibilit\w+|your (?:role|mission|tasks|impact|responsibilities)|your daily adventures|what success looks like|day-to-day|what (?:you(?:'ll| will)? (?:do|work on)|we expect)|you (?:will|own|lead|drive|define|manage|shape|work|partner|develop)|(?:own|lead|drive|define|manage|shape|deliver|build|develop|prioriti[sz]e|coordinate|collaborate|partner|translate) (?:the |our |a |product |with )|aufgaben|aufgabengebiet|tätigkeiten|verantwortung|(?:das|was) (?:erwartet dich|dich erwartet))\b",re.I)
CHROME=re.compile(r"This button displays the currently selected search type|Your cookie preferences will be stored|Access denied|enable javascript to continue|job no longer available|this job is no longer accepting applications",re.I)
CLOSED=re.compile(r"\b(?:this (?:job|position|vacancy) (?:is )?no longer (?:available|accepting applications)|job posting has expired|position has been filled)\b",re.I)
def clean(value):
    soup=BeautifulSoup(html.unescape(str(value or "")),"html.parser")
    for tag in soup(["script","style","noscript"]):tag.decompose()
    text=soup.get_text("\n",strip=True)
    text="\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    # Remove well-known LinkedIn navigation only if the role-content marker
    # follows it; never remove a real paragraph merely because it is long.
    if text.startswith("This button displays the currently selected search type"):
        m=re.search(r"(?:^|\n)About the job(?:\s*\n|$)",text,re.I)
        if m:text=text[m.end():].strip()
    return text
def health(job):
    t=clean(job.get("Job description",""));n=len(t.split())
    cues=t.replace("’","'")
    if CLOSED.search(t):return {"ready":False,"reason":"posting text indicates closure; verify","words":n,"text":t}
    if str(job.get("Source","")).casefold()=="freehire-summary":return {"ready":False,"reason":"aggregator summary only; authoritative JD required","words":n,"text":t}
    if n<90:return {"ready":False,"reason":"short or missing vacancy description","words":n,"text":t}
    # Long company descriptions/benefits and teaser paragraphs do not pass.
    req,duty=bool(REQ.search(cues)),bool(DUTY.search(cues))
    # Recognise real employer section headings without accepting a bare teaser.
    # Require substantive content inside both alternate-heading sections.
    parts=re.split(r"(?im)^(the role|indulge your passion|you'll have|what we're looking for|about you|scope|prerequisites|optional|conditions|company|benefits)[ .…:]*$",cues)
    for i in range(1,len(parts),2):
        section=parts[i+1].split("\n") if i+1<len(parts) else []
        substantial=sum(len(line.split())>=5 for line in section)>=3
        if not substantial:continue
        heading=parts[i].casefold()
        if heading in ("the role","indulge your passion","scope"):duty=True
        elif heading in ("you'll have","what we're looking for","about you","prerequisites"):req=True
    if not req or not duty:
        return {"ready":False,"reason":"requirements or responsibilities not identifiable; verify complete JD","words":n,"text":t}
    if CHROME.search(t) and n<250:
        return {"ready":False,"reason":"page/navigation text may obscure vacancy content","words":n,"text":t}
    if n<150 and not re.search(r"\b(?:requirements?|qualifications?|prerequisites|your profile|what you bring|what we're looking for)\b",t,re.I):
        return {"ready":False,"reason":"short description without explicit requirements section","words":n,"text":t}
    return {"ready":True,"reason":"requirements and responsibilities present; structurally usable","words":n,"text":t}
def prefer_incoming(old,new):
    a,b=health(old),health(new)
    if a["ready"] and not b["ready"]:return False
    if not a["ready"] and b["ready"]:return True
    # A shorter incomplete record is never an upgrade. Very large declines
    # require review even when the new text contains both cue types.
    if a["words"] and b["words"]<.60*a["words"]:return False
    return b["words"]>0
def lever_full(j):
    pieces=[j.get("descriptionPlain") or clean(j.get("description") or "")]
    for item in j.get("lists") or []:
        if isinstance(item,dict):
            pieces.extend([str(item.get("text") or ""),clean(item.get("content") or "")])
    pieces.append(j.get("additionalPlain") or clean(j.get("additional") or ""))
    out=[]
    for p in pieces:
        p=clean(p)
        if p and not any(" ".join(p.split()).casefold() in " ".join(x.split()).casefold() for x in out):out.append(p)
    return "\n\n".join(out)
def location_from_jd(location,jd):
    """Only explicit positive workplace clauses; region names alone are not clearance."""
    from geography import location_fit,GERMANY,EXCLUDE,REMOTE,REGION
    geo=location_fit(location,jd);t=clean(jd)
    if EXCLUDE.search(t) or EXCLUDE.search(str(location)):return ""
    if geo==GERMANY:return geo
    if not (REMOTE.search(str(location)) or REGION.search(str(location)) or not str(location).strip()):return geo
    if re.search(r"\b(?:work|working|based|reside|residing|hired|employed|employment)\s+(?:remotely\s+)?(?:from|in|within)\s+(?:anywhere in\s+)?Germany\b|\b(?:remote work|remote position|remote role)\s+(?:from|within|in)\s+Germany\b|\b(?:remote|hybrid)\s*[:–-]\s*Germany\b",t,re.I):return GERMANY
    # Explicit universal hiring/work scope is vacancy-location proof, not
    # candidate work-authorisation or a guarantee of employer sponsorship.
    if re.search(r"\b(?:work|working|hire|hiring|hired|be based|reside)\s+(?:remotely\s+)?(?:from|in|within)\s+(?:anywhere in|any country in|all countries in|any of the countries in)\s+(?:the\s+)?(?:European Union|EU)\b",t,re.I):return GERMANY
    for line in re.split(r"[\n.!?;]",t):
        if re.search(r"\b(?:eligible (?:hiring |applicant |employment )?(?:countries|locations)|(?:we (?:can |currently )?hire|you can work|you may work|you must be based) (?:remotely )?(?:in|from))\s*[:–-]?\s*",line,re.I) and re.search(r"\bGermany\b",line,re.I) and not re.search(r"\b(?:not|except|excluding|outside|unable|cannot|only if)\b",line,re.I):return GERMANY
    return geo
def discovery_location(job):
    """Legacy aggregator country tags are hints, not employer location proof."""
    from geography import GERMANY, REVIEW, FOREIGN, EXCLUDE, location_fit
    loc=str(job.get("Location","") or "")
    jd=job.get("Job description","")
    if not loc.strip() or loc=="Location unverified":
        return "" if EXCLUDE.search(clean(jd)) else location_from_jd("",jd) or REVIEW
    if str(job.get("Source","")).casefold() in ("freehire","freehire-summary"):
        stripped=re.sub(r",\s*Germany\s*$","",loc,flags=re.I).strip()
        if stripped!=loc and (FOREIGN.search(stripped) or re.search(r"\b(?:london|paris|dublin|lisbon|amsterdam|sydney|barcelona|madrid|prague|warsaw|zurich|vienna|stockholm|copenhagen|helsinki|oslo|brussels|limassol|budapest|bucharest|athens)\b",stripped,re.I)) and location_fit(stripped)!=GERMANY:
            return location_from_jd(stripped,jd) or REVIEW
    return location_from_jd(loc,jd)

def _get(url,params=None):
    from recovery_transport import get
    r=get(url,params=params,timeout=(6,15),allow_redirects=False,headers={"User-Agent":"PersonalJobTracker/1.0"})
    if 300<=r.status_code<400:raise ValueError("unexpected ATS API redirect")
    r.raise_for_status();return r
@lru_cache(maxsize=48)
def _ashby(board):
    return _get("https://api.ashbyhq.com/posting-api/job-board/"+board).json().get("jobs",[])
@lru_cache(maxsize=48)
def _personio(board):
    return _get("https://"+board+".jobs.personio.de/xml",{"language":"en"}).content
def fetch_exact(job):
    """Fetch only a known public ATS identity, never an arbitrary redirect or title search."""
    ident=ats_identity(job.get("URL")) or ats_identity(job.get("Canonical URL"))
    if not ident:
        from hosted_vacancy import fetch,provider
        from aggregator_vacancy import supported,fetch as aggregator_fetch
        if supported(job.get("URL")):return aggregator_fetch(job)
        return fetch(job)
    provider,board,jid=ident
    if provider=="greenhouse":
        region,board=board.split(":",1)
        host="boards-api.eu.greenhouse.io" if region=="eu" else "boards-api.greenhouse.io"
        j=_get(f"https://{host}/v1/boards/{board}/jobs/{jid}",{"content":"true"}).json()
        if str(j.get("id",jid))!=jid:raise ValueError("posting ID mismatch")
        title=j.get("title");loc=(j.get("location") or {}).get("name");desc=clean(j.get("content"));source="greenhouse"
    elif provider in ("lever","lever-eu"):
        host="api.eu.lever.co" if provider=="lever-eu" else "api.lever.co"
        j=_get(f"https://{host}/v0/postings/{board}/{jid}").json()
        if str(j.get("id",jid)).lower()!=jid:raise ValueError("posting ID mismatch")
        title=j.get("text");cat=j.get("categories") or {};loc=cat.get("allLocations") or cat.get("location");desc=lever_full(j);source=provider
    elif provider=="ashby":
        matches=[j for j in _ashby(board) if str(j.get("id","")).lower()==jid or str(j.get("jobUrl","")).rstrip("/").split("/")[-1].lower()==jid]
        if len(matches)!=1:raise ValueError("posting not found or ambiguous")
        j=matches[0];title=j.get("title");loc=[j.get("location","")]+[x.get("location","") for x in j.get("secondaryLocations") or [] if isinstance(x,dict)];desc=clean(j.get("descriptionPlain") or j.get("descriptionHtml"));source=provider
    elif provider=="personio":
        soup=BeautifulSoup(_personio(board),"xml")
        matches=[x for x in soup.find_all("position") if x.find("id") and x.find("id").get_text(strip=True)==jid]
        if len(matches)!=1:raise ValueError("posting not found or ambiguous")
        j=matches[0];title=j.find("name").get_text(strip=True) if j.find("name") else "";loc=j.find("office").get_text(strip=True) if j.find("office") else "";desc=clean(j.get_text("\n",strip=True));source=provider
    elif provider=="smartrecruiters":
        j=_get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{jid}").json()
        if str(j.get("id",jid))!=jid:raise ValueError("posting ID mismatch")
        title=j.get("name");l=j.get("location") or {};loc=", ".join(str(l.get(k) or "") for k in ("city","region","country"));desc=clean("\n".join(str(v.get("text","")) for v in ((j.get("jobAd") or {}).get("sections") or {}).values() if isinstance(v,dict)));source=provider
    else:raise ValueError("unsupported ATS")
    if isinstance(loc,list):loc=", ".join(str(x) for x in loc if x)
    if not title or title_key(title)!=title_key(job.get("Title")):raise ValueError("official title differs; owner review required")
    out={**job,"Source":source,"Job description":desc[:45000],"Location":str(loc or "Location unverified")}
    if not health(out)["ready"]:raise ValueError("official text still lacks complete requirement/role cues")
    return out

