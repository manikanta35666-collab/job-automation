"""Free rules-based prioritization, not AI fit or ATS scoring."""
import re
from geography import location_fit,GERMANY,MARKER
from job_filter import classify_role,classify_seniority,analyse_language,extract_experience,normalize_title,ADJACENT_ROLES,SPECIALISED_DOMAINS

VERSION="rules-v2"
GROUPS={
 "AI/ML":r"\b(?:ai|artificial intelligence|machine learning|mlops|llms?|generative ai|ai agents?)\b",
 "SaaS/B2B":r"\b(?:saas|b2b|enterprise software|software as a service)\b",
 "Data/platform":r"\b(?:data platform|data products?|data engineering|analytics platform|feature store|data quality)\b",
 "API/integrations":r"\b(?:apis?|integrations?|restful|developer platform)\b",
 "FinTech":r"\b(?:fintech|lending|credit risk|financial technology|digital banking)\b",
 "EdTech":r"\b(?:edtech|learning platform|learning management|lms|education technology)\b",
 "Automation":r"\b(?:automation|workflow automation|process automation|crm)\b",
 "Mobile":r"\b(?:mobile app|mobile product|react native|ios|android)\b",
}
CAPABILITIES={
 "Strategy/roadmap":r"\b(?:product strategy|roadmap|prioriti[sz]\w*|product vision)\b",
 "Discovery":r"\b(?:customer research|customer interviews?|product discovery|user research|customer feedback)\b",
 "Delivery":r"\b(?:agile|sprints?|product delivery|acceptance criteria|backlog|shape up)\b",
 "Metrics":r"\b(?:kpis?|metrics|a/b test\w*|experimentation|product analytics|data.driven)\b",
 "Commercial":r"\b(?:p&l|revenue|go.to.market|pricing|monetization|commercial strategy)\b",
 "Technical":r"\b(?:python|sql|system architecture|technical requirements|cloud infrastructure)\b",
 "Leadership":r"\b(?:cross.functional|stakeholder management|team leadership|engineering teams)\b",
}
def matches(patterns,text):
    return [k for k,p in patterns.items() if re.search(p,text,re.I)]

def score_local(title,location,description):
    title=str(title or ""); location=str(location or ""); description=str(description or "")
    role=classify_role(title); senior=classify_seniority(title)
    lang,evidence=analyse_language(description)
    years=extract_experience(description)
    adjacent=role=="Secondary" and bool(ADJACENT_ROLES.search(normalize_title(title)))
    specialised=bool(SPECIALISED_DOMAINS.search(title))
    geo=location_fit(location,description)
    domains=matches(GROUPS,title+" "+description)
    capabilities=matches(CAPABILITIES,description)
    parts={
        "title":30 if role=="Primary" else 19 if role=="Secondary" and not adjacent else 10 if adjacent else 15 if role=="Stretch" else 0,
        "domain":min(25,5*len(domains)),
        "capabilities":min(20,4*len(capabilities)),
        "seniority":15 if senior=="Mid-level / Unspecified" else 13 if senior=="Senior" else 6 if senior=="Junior / Associate" else 5,
        "language":10 if lang=="English mentioned" else 9 if lang=="German optional / preferred" else 5 if lang=="Language unspecified" else 2 if lang=="Review - German mentioned" else 0,
    }
    score=max(0,min(100,sum(parts.values())-(15 if specialised else 0)))
    if role=="Excluded":score=0;priority="Excluded"
    elif geo!=GERMANY or lang.startswith("Review") or specialised or role=="Stretch":priority="Manual review"
    elif adjacent:priority="Low"
    elif score>=75:priority="High"
    elif score>=55:priority="Medium"
    else:priority="Low"
    if geo!=GERMANY:evidence=(MARKER+" | "+evidence)[:2000]
    return {"Role category":role,"Seniority":senior,"Language flag":lang,"Language evidence":evidence,"Experience mentioned":years,"Matched keywords":", ".join(domains+capabilities),"Relevance score":score,"Priority":priority}
