"""Free rules-based prioritization, not AI fit or ATS scoring."""
import re
from geography import location_fit,commute_area,GERMANY,MARKER
from job_filter import classify_role,classify_seniority,analyse_language,extract_experience,SPECIALISED_DOMAINS

VERSION="rules-v3-werkstudent"
GERMAN_ADVERT="Review - advert written in German"
# English and German wording. Each group counts once, however often it is repeated.
SKILLS={
 "CAD/design":r"\b(?:cad|siemens nx|nx|catia|solidworks|inventor|creo|autocad|konstruktion\w*|konstruier\w*|mechanical design|technische zeichnung\w*|technical drawings?)\b",
 "CAM/machining":r"\b(?:cam|cnc|machining|milling|turning|zerspan\w*|fräs\w*|dreh(?:en|teile\w*|maschine\w*)|5[- ]?(?:axis|achs)\w*)\b",
 "Process planning":r"\b(?:process (?:planning|design|engineering|development|optimi[sz]ation)|manufacturing (?:process\w*|engineering)|prozess(?:planung|entwicklung|optimierung\w*)|arbeitsvorbereitung|arbeitspl(?:an|än)\w*|fertigungsprozess\w*|fertigungsplanung|produktionsprozess\w*)\b",
 "Fixtures/tooling":r"\b(?:fixtures?|jigs?|tooling|vorrichtung\w*|betriebsmittel\w*|werkzeug(?!kasten)\w*)\b",
 "Quality":r"\b(?:quality (?:control|assurance|management|engineering|inspection)|first article|fai|gd&t|inspection|metrology|qualitäts\w*|messtechnik|erstmuster\w*|prüfpl\w*)\b",
 "Problem solving":r"\b(?:root cause|capa|8d|fmea|corrective actions?|ursachenanalyse\w*|fehleranalyse\w*)\b",
 "Lean":r"\b(?:lean|kaizen|5s|continuous improvement|six sigma|kvp|kontinuierliche\w* verbesserung\w*)\b",
 "Assembly/production":r"\b(?:assembly|shop ?floor|production (?:line|planning|process\w*)|manufacturing|montage\w*|fertigung\w*|produktion\w*)\b",
 "Factory planning":r"\b(?:factory (?:planning|layout)|plant layout|material flow|tecnomatix|plant simulation|fabrikplanung|materialfluss\w*|layoutplanung)\b",
 "SAP/procurement":r"\b(?:sap|erp|procurement|supplier\w*|vendors?|einkauf\w*|lieferant\w*|beschaffung\w*)\b",
 "Aerospace":r"\b(?:aerospace|aviation|aircraft|space ?flight|luftfahrt\w*|raumfahrt\w*|triebwerk\w*)\b",
 "Mechanical degree":r"\b(?:mechanical engineering|industrial engineering|production engineering|aerospace engineering|maschinenbau\w*|produktionstechnik|wirtschaftsingenieur\w*|fertigungstechnik)\b",
}
def matches(patterns,text):
    return [k for k,p in patterns.items() if re.search(p,text,re.I)]

def score_local(title,location,description):
    from deployment.v12.simple_screen import language  # lazy: simple_screen pulls in the sheet modules
    title=str(title or ""); location=str(location or ""); description=str(description or "")
    role=classify_role(title)
    lang,evidence=analyse_language(description)
    if language(description)=="German" and not lang.startswith("Review"):lang=GERMAN_ADVERT
    specialised=bool(SPECIALISED_DOMAINS.search(title))
    geo=location_fit(location,description);area=commute_area(location)
    skills=matches(SKILLS,title+" "+description)
    parts={
        "title":35 if role=="Primary" else 20,
        "skills":min(35,7*len(skills)),
        "location":15 if area=="Berlin" else 12 if area=="Near Berlin" else 4 if area else 0,
        "language":15 if lang=="English mentioned" else 13 if lang=="German optional / preferred" else 9 if lang=="Language unspecified" else 5 if lang in ("Review - German mentioned",GERMAN_ADVERT) else 0,
    }
    score=max(0,min(100,sum(parts.values())-(15 if specialised else 0)))
    if role=="Excluded":score=0;priority="Excluded"
    elif geo!=GERMANY or area not in ("Berlin","Near Berlin") or lang.startswith("Review") or specialised:priority="Manual review"
    elif score>=75:priority="High"
    elif score>=55:priority="Medium"
    else:priority="Low"
    if geo!=GERMANY:evidence=(MARKER+" | "+evidence)[:2000]
    return {"Role category":role,"Seniority":classify_seniority(title),"Language flag":lang,"Language evidence":evidence,"Experience mentioned":extract_experience(description),"Matched keywords":", ".join(skills),"Relevance score":score,"Priority":priority}
