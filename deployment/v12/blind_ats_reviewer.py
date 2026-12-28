"""Independent, local, no-model ATS reviewer. Does not read writer evidence,
prior scores, or candidate identity. Requires a frozen role rubric. Score is
a strict lexical diagnostic, not employer selection probability."""
import argparse,json,re,subprocess
from pathlib import Path

def normalize(text):
    return re.sub(r"[\s\u00ad–—/-]+"," ",text.casefold()).strip()

def count(text,term):
    value=normalize(term)
    return len(re.findall(r"(?<!\w)"+re.escape(value)+r"(?!\w)",normalize(text))) if value else 0

def review(text,rubric):
    # The caller supplies extracted PDF text. Strip identity, contact, and
    # branding preceding PROFILE; only the title is checked in that header.
    chunks=re.split(r"(?im)^\s*PROFILE\s*$",text,maxsplit=1)
    if len(chunks)!=2:raise ValueError("PROFILE heading missing; inspect parsing")
    header,body=chunks
    skill_parts=re.split(r"(?im)^\s*(?:CORE )?SKILLS\s*$",body,maxsplit=1)
    experience=skill_parts[0]
    skills=skill_parts[1] if len(skill_parts)==2 else ""
    rows={};score=0.0
    for name,group in rubric["categories"].items():
        terms=group["terms"]
        if not terms or len(set(map(normalize,terms)))!=len(terms):raise ValueError("Empty or duplicate rubric category")
        terms_result=[{"term":t,"occurrences":count(body,t),"in_context":bool(count(experience,t)),"in_skills":bool(count(skills,t))} for t in terms]
        hits=sum(x["occurrences"]>0 for x in terms_result)
        rows[name]={"matched":hits,"total":len(terms),"terms":terms_result}
        score+=group["weight"]*hits/len(terms)
    # Exact title is sought in the heading, not historical titles.
    title=bool(count(header,rubric["title"]))
    education=any(count(body,t) for t in rubric["education"])
    # Minimum duration signal, not independently verified tenure or fit.
    duration=re.search(r"\b(\d+)\+?\s+years of experience\b",body,re.I)
    years=bool(duration and int(duration.group(1))>=rubric["minimum_years"])
    headings={"Profile":True,**{h:bool(re.search(r"(?im)^\s*"+re.escape(h)+r"\s*$",body)) for h in ("Professional Experience","Education","Skills")}}
    score+=10*title+5*(int(education)+int(years))/2+5*sum(headings.values())/len(headings)
    skill_counts={}
    for m in re.finditer(r"(?ms)^(Technical|Product & Delivery|Growth & Analytics|Leadership|Tools):\s*(.*?)(?=^(?:Technical|Product & Delivery|Growth & Analytics|Leadership|Tools|Languages):|\Z)",skills):
        skill_counts[m.group(1)]=len([v for v in m.group(2).split(",") if v.strip()])
    return {"strict_lexical_score":round(score,1),"categories":rows,"title_match":title,
            "education_keyword_match":education,"minimum_years_signal":years,"headings":headings,
            "skill_counts":skill_counts,"skills_total":sum(skill_counts.values()),
            "alternative_tools_present":[t for t in rubric.get("alternative_tools",[]) if count(body,t)],
            "limitations":"Custom lexical score; no claim of qualification, factual accuracy or external ATS ranking."}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rubric",type=Path);parser.add_argument("resume",type=Path,nargs="+")
    args=parser.parse_args()
    rubric=json.loads(args.rubric.read_text(encoding="utf-8"))
    results=[]
    for i,path in enumerate(args.resume):
        text=subprocess.check_output(["pdftotext","-layout",str(path),"-"],text=True) if path.suffix.lower()==".pdf" else path.read_text(encoding="utf-8")
        results.append({"anonymous_id":f"R{i+1}",**review(text,rubric)})
    print(json.dumps(results,indent=2))
if __name__=="__main__":main()
