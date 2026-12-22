"""V11.7.1 shadow-only JD extraction. No candidate fit or eligibility decisions."""
import re
import hashlib
from bs4 import BeautifulSoup
VERSION="jd-extraction-v1.1"
HEADINGS={
 "mandatory":r"(?:minimum qualifications|required qualifications|essential qualifications|mandatory requirements|minimum requirements|qualification checklist|what you need to be successful|to be successful in this role|what are we searching for|what we expect|you should apply if you|what you(?:['’]ll| will) bring|what you bring|what makes you a fit|what you(?:['’]ll| will) need|what we(?:['’]re| are) looking for|your profile|your skills|your experience|about you|must[- ]haves?|requirements|qualifications|anforderungen|dein profil|das bringst du mit|was du mitbringst|voraussetzungen)",
 "preferred":r"(?:preferred qualifications|preferred requirements|preferred experience|nice[- ]to[- ]haves?|what puts you ahead|bonus points|desirable qualifications|preferred skills|wünschenswert|von vorteil)",
 "responsibility":r"(?:your daily adventures will include|your role in our space mission|what you(?:['’]ll| will) be working on|what you(?:['’]ll| will) own|what you(?:['’]ll| will) do|what are you going to do|in this role, you will|what success looks like|success looks like|the day-to-day|your responsibilities|your tasks|your mission|about the role|your impact|what awaits you|your role|the opportunity|about the opportunity|responsibilities|the role|deine aufgaben|deine mission|das erwartet dich)",
 "benefits":r"(?:workplace\s*&\s*benefits|perks\s*&\s*benefits|what are we offering|what we offer|what(?:['’]s| is) in it for you|why join us|why us|why [A-Za-z][\w.-]*(?: [A-Za-z][\w.-]*){0,2}(?=\?)|our offer|benefits|perks|was wir bieten|das bieten wir dir)",
 "company":r"(?:curious to learn more|what is our mission|about us|about the company|who we are|our story|mission brief|company description|über uns|wer wir sind)",
 "legal":r"(?:equal employment opportunity|equal opportunity|privacy notice|data protection|diversity and inclusion|chancengleichheit|disclaimer)",
 "process":r"(?:interview process|hiring process|recruitment process|application process|our process|how to apply)",
}
FLAT=re.compile(r"(?<![\w-])(?P<h>"+"|".join(HEADINGS.values())+r")(?![\w-])",re.I)
NONQUAL={"company","benefits","legal","process"}
OPTIONAL=re.compile(r"\b(?:nice.to.have|a (?:strong |big )?plus|preferred|bonus|desirable|ideally|wünschenswert|von vorteil|optional)\b",re.I)
REQUIRED=re.compile(r"\b(?:must|required|mandatory|essential|minimum|at least|you have|you bring|you possess|we require|du bringst|du hast|mindestens|zwingend|erforderlich)\b",re.I)
YEARS=re.compile(r"(?<!\w)(?P<low>\d{1,2})\s*(?:(?:-|–|—|to|bis)\s*(?P<high>\d{1,2}))?\s*(?P<plus>\+|or more|oder mehr)?\s*(?:years?|yrs?\.?|jahre[n]?)\b",re.I)
ACTIONS={
 "operate":r"\b(?:operate|administer|maintain|deploy|run production|betrieb|betreiben)\w*\b",
 "build":r"\b(?:build|develop|implement|engineer|train models?|entwickeln|implementieren)\w*\b",
 "own":r"\b(?:own|ownership|lead|manage|responsible for|verantwort\w*|leiten)\w*\b",
 "collaborate":r"\b(?:collaborat|partner with|work with|support|assist|zusammenarbeit|unterstütz)\w*\b",
 "knowledge":r"\b(?:familiarity|understanding|knowledge|aware|kenntnisse|verständnis)\b",
}
def heading_kind(text):
    for kind,pattern in HEADINGS.items():
        # Include the trailing question mark for lookahead-based headings.
        if re.fullmatch(pattern,text.strip().rstrip(":?").strip(),re.I):
            return kind
    if re.fullmatch(r"why [\w.-]+(?: [\w.-]+){0,2}",text.strip(),re.I):
        return "benefits"
    return None

def clean(raw):
    raw=str(raw or "").replace("\r\n","\n").replace("\r","\n")
    # Keep headings and bullet boundaries. Do not fetch any external content.
    if re.search(r"<(?:p|li|div|h[1-6]|br|ul|ol|section|strong)\b",raw,re.I):
        soup=BeautifulSoup(raw,"html.parser")
        for tag in soup(["script","style"]):tag.decompose()
        for tag in soup.find_all(["br","p","li","div","h1","h2","h3","h4","h5","h6","section"]):
            tag.insert_before("\n");tag.append("\n")
        raw=soup.get_text(" ",strip=False)
    raw=re.sub(r"[^\S\n]+"," ",raw)
    raw=re.sub(r"\n[ \t]*\n+","\n",raw).strip()
    return raw

def sections(text):
    edits=[]
    for m in FLAT.finditer(text):
        h=m.group("h");start,end=m.span()
        prev=text[:start].rstrip();after=text[end:]
        line_start=not prev or "\n" in text[len(prev):start]
        # An exact standalone line or a marked heading at a structural boundary.
        suffix=re.match(r"[ \t]*[:?]?",after).group()
        marked=":" in suffix or "?" in suffix
        standalone=bool(re.match(r"[ \t]*(?:[:?][ \t]*)?(?:\n|$)",after))
        boundary=line_start or (bool(prev) and prev[-1] in ".!?;")
        uppercase=h.isupper() and len(h)>4
        # Flat title-case multiword headings require both a sentence boundary
        # and a plausible next clause. Generic words in prose never suffice.
        flat_title=(len(h.split())>=2 and h[0].isupper() and
                    bool(re.match(r"[ \t]+(?:[-•▪●][ \t]+)?(?:[A-Z0-9]|You\b)",after)))
        if not (boundary and (standalone or marked or uppercase or flat_title)):
            continue
        kind=heading_kind(h)
        if kind is None:continue
        # Inline "Nice to have: X" within a bullet is not a section change.
        if kind=="preferred" and not standalone and not uppercase and prev.endswith(("-","•","▪","●")):
            continue
        edits.append((start,end+len(suffix),kind))
    output=[];pos=0;kind="unknown"
    for start,end,new_kind in edits:
        if start<pos:continue
        if start>pos and text[pos:start].strip():output.append((kind,pos,start))
        kind=new_kind;pos=end
        while pos<len(text) and text[pos] in ":? \n\t":pos+=1
    if text[pos:].strip():output.append((kind,pos,len(text)))
    return output,len(edits)

def split_units(text,start,end):
    # Retain exact offsets; do not split titles or compound terms at spaced dashes.
    boundaries=re.compile(r"\n+|(?<=[.!?;])\s+|\s+[•▪●]\s+|\s+(?:and|und)\s+(?=(?:at least |mindestens )?\d{1,2}\s*(?:\+|[-–]\s*\d{1,2})?\s*(?:years?|yrs?|jahre)\b)",re.I)
    p=start
    for m in boundaries.finditer(text,start,end):
        # Do not split common abbreviations in otherwise continuous text.
        if re.search(r"\b(?:e\.g|i\.e|etc|vs|incl|approx|Dr|Mr|Ms)\.$",text[p:m.start()],re.I):
            continue
        yield p,m.start();p=m.end()
    yield p,end

def extract(raw):
    text=clean(raw);blocks,headings=sections(text)
    requirements=[];units=[];unknown_words=0;classified_words=0
    for section,start,end in blocks:
        for a,b in split_units(text,start,end):
            while a<b and text[a] in " \t\n-•▪●":a+=1
            while b>a and text[b-1].isspace():b-=1
            quote=text[a:b]
            if not quote:continue
            words=len(quote.split())
            kind=section
            if section in NONQUAL:
                pass
            elif section=="responsibility":
                # Duties are not candidate prerequisites, even if they contain
                # words like required, preferred, or years.
                kind="responsibility"
            elif section=="mandatory" and re.match(r"(?:the (?:senior )?[\w &-]{1,60} will|you will (?!need|have to|be expected to)|they['’]ll)\b",quote,re.I):
                kind="responsibility"
            elif OPTIONAL.search(quote):
                explicit_optional=bool(re.match(r"(?:nice[- ]to[- ]haves?|preferred|bonus|optional|desirable)\b",quote,re.I))
                standalone_plus=bool(re.fullmatch(r"[^;.!?]+ (?:is|are|would be) (?:a (?:strong |big )?plus|optional|preferred)[.!]?",quote,re.I))
                if section=="mandatory" and not explicit_optional and not standalone_plus:
                    kind="mixed"
                elif REQUIRED.search(quote) and not explicit_optional and not standalone_plus:
                    kind="mixed"
                else:kind="preferred"
            elif section=="mandatory" or (section=="unknown" and REQUIRED.search(quote)):kind="mandatory"
            elif section=="preferred":kind="preferred"
            else:kind="unknown"
            units.append({"section":section,"kind":kind,"start":a,"end":b,"quote":quote})
            if kind=="unknown":unknown_words+=words
            else:classified_words+=words
            if kind not in ("mandatory","preferred","responsibility","mixed"):continue
            years=[]
            for m in YEARS.finditer(quote):
                # Scope is a literal nearby fragment, NOT a resolved domain.
                tail=quote[m.end():].strip()
                scope=re.split(r"[.;]|\s+(?:and|und)\s+(?=\d)",tail,maxsplit=1)[0].strip()[:180]
                years.append({"min":int(m.group("low")),"max":int(m.group("high")) if m.group("high") else None,"plus":bool(m.group("plus")),"literal":m.group(),"scope_hint":scope,"start":a+m.start(),"end":a+m.end()})
            actions=[k for k,p in ACTIONS.items() if re.search(p,quote,re.I)]
            requirements.append({"id":f"R{len(requirements)+1:03}","section":section,"kind":kind,"quote":quote,"start":a,"end":b,"years":years,"action_hints":actions,"requires_split_review":kind=="mixed" or len(quote)>500 or len(years)>1})
    reasons=[]
    if headings==0:reasons.append("no_headings")
    if not any(s=="mandatory" for s,_,_ in blocks):reasons.append("no_qualification_section")
    if unknown_words>classified_words:reasons.append("unknown_text_majority")
    if not any(r["kind"]=="mandatory" for r in requirements):reasons.append("no_mandatory_records")
    if any(r["requires_split_review"] for r in requirements):reasons.append("ambiguous_or_long_record")
    return {"version":VERSION,"normalized_text":text,"normalized_sha256":hashlib.sha256(text.encode()).hexdigest(),"headings":headings,"units":units,"requirements":requirements,"diagnostics":{"classified_words":classified_words,"unknown_words":unknown_words,"mandatory_count":sum(r["kind"]=="mandatory" for r in requirements),"mixed_count":sum(r["kind"]=="mixed" for r in requirements),"no_headings":headings==0,"needs_review":bool(reasons),"review_reasons":reasons}}
