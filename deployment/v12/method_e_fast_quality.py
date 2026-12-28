"""Fast 0.3 deterministic positioning and balanced skills. No new facts.
All headline labels are bounded combinations of source-backed specializations.
All generic skills must already exist in the approved profile vocabulary.
"""
import copy
import re
from collections import Counter

FLOORS={"product":10,"technical":6,"growth":3,"leadership":3,"tools":4}
# Curated generic fallback; never copy a JD's unapproved tool. Match full
# approved labels, not substring guesses. Family classification is authoritative.
GENERIC={
 "product":("Product Strategy","Roadmap Ownership","Roadmapping","Product Discovery","User Research","Backlog Management","Agile","Scrum","Sprint Planning","PRDs","User Stories","Acceptance Criteria","Release Planning","Product Lifecycle Management","Product Prioritization"),
 "technical":("REST APIs","API Integrations","SQL","Python","System Architecture","System Design","ETL Data Pipelines"),
 "growth":("Product Analytics","KPIs","Funnel Analysis","Cohort Analysis","Experimentation","Retention","A/B Testing","GA4"),
 "leadership":("Stakeholder Management","Cross-functional Leadership","Engineering Delivery Coordination","Executive Stakeholder Management","Team Leadership"),
 "tools":("Jira","Figma","GitHub","Confluence","Claude Code","Cursor","ChatGPT","Postman","Jupyter Notebook","Firebase","Amplitude","Mixpanel","Optimizely","Power BI","Tableau","Looker Studio","Android Studio","n8n","Asana")
}
# Each label requires BOTH an eligible JD signal and positive source evidence.
# Compound labels require independently confirmed components. The semantic
# planner may choose only a supplied option; no free-form title invention.
TOPICS=(
 ("monetisation","Monetisation",r"\b(?:moneti[sz]ation|pricing|arpu)\b",r"\b(?:moneti[sz]ation|pricing|arpu)\b"),
 ("retention","Retention",r"\bretention\b",r"\bretention\b"),
 ("marketplace","Marketplaces",r"\bmarketplaces?\b",r"\bmarketplaces?\b"),
 ("technical","Technical Products",r"\btechnical product",r"\b(?:api products?|technical product|data platform|rest apis?)\b"),
 ("growth","Growth",r"\bgrowth\b",r"\bgrowth\b"),
 ("payments","Payments",r"\bpayments?\b",r"\bpayments?\b"),
 ("fintech","FinTech",r"\bfintech\b",r"\bfintech\b"),
 ("chat","Conversational AI",r"\b(?:chatbots?|conversational ai)\b",r"\b(?:chatbots?|conversational ai)\b"),
 ("ai","AI Agents",r"\b(?:AI|LLM|agentic|artificial intelligence)\b",r"\b(?:AI agents?|agentic AI|LLM-powered agents?)\b"),
 ("automation","Workflow Automation",r"\b(?:automation|automate|internal tools|workflows?)\b",r"\b(?:workflow automation|automat(?:ed|ing|ion) (?:reporting|workflows?|CRM|processes)|(?:reporting|workflow|CRM|process) automation)\b"),
 ("integrations","API Integrations",r"\b(?:APIs?|integrations?)\b",r"\b(?:API integrations?|REST APIs?|API clients?|API onboarding)\b"),
 ("dashboards","Dashboards",r"\bdashboards?\b",r"\b(?:dashboard|dashboards)\b"),
 ("ownership","Product Ownership",r"\b(?:product owner|product ownership|own the roadmap|roadmap ownership)\b",r"\b(?:product ownership|owned (?:the |product )?roadmap|roadmap ownership|owned (?:product|end.to.end))\b"),
 ("mobile","Mobile Products",r"\b(?:mobile|Android|iOS|apps?)\b",r"\b(?:mobile (?:app|apps|application|product|platform)|Android and iOS (?:app|apps|product|product management))\b"),
 ("saas","B2B SaaS",r"\b(?:B2B|SaaS|enterprise software)\b",r"\b(?:B2B|business.to.business)\b.{0,60}\bSaaS\b|\bSaaS\b.{0,60}\b(?:B2B|business.to.business)\b"),
 ("experiments","A/B Testing",r"\b(?:experiments?|experimentation|A/B test(?:ing|s)?)\b",r"\b(?:A/B tests?|A/B testing|experimentation)\b"),
 ("data","Data Products",r"\b(?:data products?|data platforms?|analytics|data.intensive)\b",r"\b(?:data products?|data platforms?|DaaS|data.as.a.service)\b"),
 ("discovery","Product Discovery",r"\b(?:discovery|customer research|user research|customer needs)\b",r"\b(?:product discovery|customer discovery|user research|customer interviews|stakeholder interviews)\b"),
 ("delivery","Product Delivery",r"\b(?:delivery|agile|release|ship(?:ped|ping)?)\b",r"\b(?:product delivery|release planning|release management|sprint planning|end.to.end delivery)\b"),
 ("analytics","Product Analytics",r"\b(?:analytics|data.driven|KPIs?|metrics)\b",r"\b(?:product analytics|funnel analysis|cohort analysis|product metrics)\b")
)

def ordered_unique(seq):
    return list(dict.fromkeys(seq))

def headline_options(data,criteria,source_text):
    title=str(data.get("job",{}).get("Title",""))
    # Eligibility can carry a substantive role domain (e.g. B2B SaaS). Do not
    # read benefits or employer marketing text as headline specialization.
    material=[c for c in criteria if c.get("classification")!="eligibility"]
    context=title+"\n"+"\n".join(str(c.get("jd_text","")) for c in criteria)
    evidence=data.get("evidence",{})
    available={}
    for key,label,jd_pattern,source_pattern in TOPICS:
        if not re.search(jd_pattern,context,re.I):continue
        ids=[i for i in evidence if re.search(source_pattern,source_text(evidence,[i]),re.I)]
        if not ids:continue
        weight=(100 if re.search(jd_pattern,title,re.I) else 0)+sum(
            (3 if c.get("classification") in ("mandatory","responsibility") else 1)
            for c in material if re.search(jd_pattern,str(c.get("jd_text","")),re.I))
        # Keep a minimal positive-source anchor rather than attaching all facts.
        available[key]={"label":label,"evidence_ids":ids[:2],"weight":weight}
    combinations=[("monetisation","retention"),("growth","experiments"),("chat","saas"),("technical","integrations"),("marketplace","growth"),("ai","saas"),("automation","integrations"),("ownership","dashboards"),
                  ("saas","mobile"),("mobile","experiments"),("dashboards","data"),
                  ("data","analytics"),("discovery","delivery"),("ai","automation")]
    options=[]
    for keys in combinations+[(k,) for k in available]:
        if not all(k in available for k in keys):continue
        labels=[available[k]["label"] for k in keys]
        role="AI Product Manager" if "ai" in keys and re.search(r"\bAI\b",title,re.I) else "Product Manager"
        if "technical" in keys:
            role="Technical Product Manager"
            labels=[s for s in labels if s!="Technical Products"]
        head=role+(" | "+" & ".join(labels) if labels else "")
        if len(head)>68:continue # Leave room for immutable IIT branding.
        ids=ordered_unique(i for k in keys for i in available[k]["evidence_ids"])
        score=sum(available[k]["weight"] for k in keys)
        # Prefer specific paired specialties over generic product activities.
        if len(keys)==2:score+=4
        if any(k not in ("discovery","delivery","analytics","ownership") for k in keys):score+=5
        if "dashboards" in keys and re.search(r"\bProduct Owner\b",title,re.I):score+=8
        options.append({"id":"+".join(keys),"headline":head,"evidence_ids":ids,"rank":score})
    options.sort(key=lambda x:(-x["rank"],x["id"]))
    # Restrict the model to competitive candidates, avoiding generic fallbacks
    # when a clear supported specialty exists.
    if not options:return []
    best=options[0]["rank"]
    return [x for x in options if x["rank"]>=best-5][:6]

def select_headline(options,chosen):
    if not options:return {"id":"generic","headline":"Product Manager","evidence_ids":[]}
    return copy.deepcopy(next((x for x in options if x["id"]==chosen),options[0]))

def apply_headline(raw,plan):
    if not isinstance(raw,dict) or not isinstance(raw.get("headline"),str):return raw
    if not isinstance(plan,dict):return raw
    ids=raw.get("summary_evidence_ids")
    # Do not silently repair malformed evidence lists; strict validation holds.
    if not isinstance(ids,list) or not all(isinstance(i,str) for i in ids):return raw
    result=copy.deepcopy(raw)
    result["headline"]=plan["headline"]
    result["summary_evidence_ids"]=ordered_unique(ids+plan["evidence_ids"])
    return result

def family_counts(skills,approved,family):
    return dict(Counter(family(approved[s]) for s in skills if s in approved))

def balance_skills(selected,ranked,protected,approved,family,jd,target=40,limit=44,excluded=()):
    if any(s not in approved for s in selected) or len(selected)!=len(set(selected)):return selected
    required=ordered_unique(protected)
    if any(s not in approved for s in required) or len(required)>limit:raise ValueError("Invalid protected skill set")
    target=min(limit,max(target,len(required)))
    excluded=set(excluded)-set(required)
    primary=ordered_unique(s for s in selected+ranked if s in approved and s not in excluded)
    generic=[]
    # Only curated, exact approved entries. Prefer literal JD mentions and
    # existing ranked/writer choices; no unrelated free-form vocabulary fill.
    by_case={s.casefold():s for s in approved if s not in excluded}
    for f,labels in GENERIC.items():
        for label in labels:
            s=by_case.get(label.casefold())
            if s and family(approved[s])==f:generic.append(s)
    generic=ordered_unique(generic)
    generic.sort(key=lambda s:not bool(re.search(r"(?<!\w)"+re.escape(s)+r"(?!\w)",jd,re.I)))
    pool=ordered_unique(primary+generic)
    chosen=list(required)
    # Reserve deficits in underrepresented families BEFORE optional fill, even
    # when the writer has already supplied forty skills. Never evict required.
    while len(chosen)<target:
        counts=family_counts(chosen,approved,family)
        needs=[f for f,n in FLOORS.items() if counts.get(f,0)<n and any(
            s not in chosen and family(approved[s])==f for s in pool)]
        if not needs:break
        f=min(needs,key=lambda f:(counts.get(f,0)/FLOORS[f],list(FLOORS).index(f)))
        chosen.append(next(s for s in pool if s not in chosen and family(approved[s])==f))
    for s in primary:
        if len(chosen)>=target:break
        if s not in chosen:chosen.append(s)
    # Generic backfill is for category deficits, not arbitrary 40-skill padding.
    return chosen

def trim_optional(skills,protected,approved,family):
    optional=[s for s in skills if s not in protected]
    if not optional:return None
    counts=family_counts(skills,approved,family)
    for s in reversed(optional):
        f=family(approved[s]) if s in approved else None
        if f is None or counts.get(f,0)>FLOORS.get(f,0):return s
    return optional[-1]

def mechanical_format(raw):
    """Only collapse whitespace and add/normalize terminal punctuation."""
    out=copy.deepcopy(raw)
    for bullets in out.get("roles",{}).values():
        for b in bullets:
            t=b.get("text")
            if not isinstance(t,str):continue
            t=" ".join(t.split())
            if t.endswith(("!","?")):t=t[:-1]+"."
            elif not t.endswith("."):t+="."
            b["text"]=t
    return out

def repair_targets(issues,patches):
    allowed={(x["section"],x["index"]) for x in patches if x["section"] in ("AG","AN","LB")}
    result=[]
    for issue in issues:
        m=re.fullmatch(r"(AG|AN|LB)(\d+): length or format",issue)
        if not m:return []
        key=(m.group(1),int(m.group(2))-1)
        if key not in allowed:return []
        if key not in result:result.append(key)
    return result

def validate_format_patches(fixed,patches,targets):
    """Only length/format of already repaired bullets; exact same citations."""
    expected=set(targets)
    if not isinstance(patches,list) or len(patches)!=len(expected):raise ValueError("Invalid formatting patch count")
    seen=set()
    for x in patches:
        key=(x["section"],x["index"])
        if key not in expected or key in seen:raise ValueError("Formatting repair outside failed bullets")
        seen.add(key)
        b=fixed["roles"][key[0]][key[1]]
        if x["original"]!=b["text"] or x["evidence_ids"]!=b["evidence_ids"] or x["metric_ids"]!=b["metric_ids"]:
            raise ValueError("Formatting repair changed original or evidence")
    if seen!=expected:raise ValueError("Incomplete formatting repair")
