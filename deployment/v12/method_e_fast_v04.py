"""Fast 0.4: evidence-backed headline combinations and measured PDF row fill.
No model requests are made here. All inserted skills come from the approved
vocabulary and the curated generic pool. Final factual audit remains mandatory.
"""
import copy
import re
from itertools import combinations
from pathlib import Path
from deployment.v12 import method_e_fast_quality as q

# Separate independently evidenced domains; a B2B SaaS label cannot be
# synthesized by mixing unrelated B2B and SaaS projects.
EXTRA_TOPICS=(
 ("saas_product","SaaS Products",r"\b(?:SaaS|software.as.a.service)\b",r"\b(?:SaaS|software.as.a.service)\b"),
 ("internal","Internal Tools",r"\b(?:internal tools?|internal automation|internal systems?|internal workflows?|internal processes)\b",r"\b(?:internal (?:CRM|tools?|platform|systems?|reporting)|CRM built in.house)\b"),
 ("marketplace","Marketplaces",r"\b(?:marketplaces?|two.sided|booking platform)\b",r"\b(?:marketplaces?|two.sided recruitment)\b"),
 ("cloud","Cloud Platforms",r"\b(?:cloud|cloud.based|cloud.native)\b",r"\b(?:cloud (?:platforms?|data products?|infrastructure)|AWS (?:EMR|infrastructure)|Azure migration)\b"),
)
DOMAIN_KEYS={"ai","saas","saas_product","internal","marketplace","cloud","mobile","data","dashboards"}
GENERIC_KEYS={"discovery","delivery","analytics","ownership"}
LABELS={"technical":"Technical","product":"Product & Delivery","growth":"Growth & Analytics",
        "leadership":"Leadership","tools":"Tools","mobile":"Mobile"}
NAMES={v.casefold():k for k,v in LABELS.items()}
NAMES.update({"product":"product","technical skills":"technical","leadership & management":"leadership"})
MAX_TRIALS=12
MIN_SLACK_PT=48
MIN_GAIN_PT=8

def headline_options(data,criteria,source_text,role_jd):
    title=str(data.get("job",{}).get("Title",""))
    body=role_jd(str(data.get("job",{}).get("Job description","")))
    evidence=data.get("evidence",{})
    topics={}
    for key,label,jd_pattern,source_pattern in q.TOPICS+EXTRA_TOPICS:
        title_hit=bool(re.search(jd_pattern,title,re.I))
        anchored=[c for c in criteria if re.search(jd_pattern,str(c.get("jd_text","")),re.I)]
        # Weaker full-role JD signal can supplement checklist omissions, not
        # override title relevance. Must have positive candidate source.
        if not (title_hit or anchored or re.search(jd_pattern,body,re.I)):continue
        ids=[i for i in evidence if re.search(source_pattern,source_text(evidence,[i]),re.I)]
        if not ids:continue
        # Prefer specific direct fact IDs over broad grouped records.
        ids.sort(key=lambda i:(not str(i).startswith("F-"),str(i)))
        weight=12*title_hit+sum(3 if c.get("classification") in ("mandatory","responsibility") else 1 for c in anchored)
        weight+=3 if key in DOMAIN_KEYS else (0 if key in GENERIC_KEYS else 2)
        topics[key]={"label":label,"evidence_ids":ids[:2],"weight":weight,
                     "title_hit":title_hit,"anchored":bool(anchored)}
    # SaaS Products can be generalized only from a literal SaaS source;
    # if both labels available prefer the more specific B2B SaaS proof.
    if "saas" in topics:topics.pop("saas_product",None)
    order=list(topics)
    result=[]
    for n in (1,2,3):
        for keys in combinations(order,n):
            ts=[topics[k] for k in keys]
            # Do not let a long list of generic activities outscore a domain.
            if n>1 and sum(k in GENERIC_KEYS for k in keys)>1:continue
            if n==3 and sum(k in DOMAIN_KEYS for k in keys)<2:continue
            if any(not t["anchored"] and not t["title_hit"] for t in ts) and n==3:continue
            # At least one meaningful title-aligned domain if available.
            title_domains={k for k,t in topics.items() if t["title_hit"] and k not in GENERIC_KEYS}
            if title_domains and not title_domains.intersection(keys):continue
            # Don't conflate consumer mobile with B2B mobile: the independent
            # specializations are joined by "&", never a new compound claim.
            keys=tuple(sorted(keys,key=lambda k:(not topics[k]["title_hit"],k in GENERIC_KEYS,-topics[k]["weight"],k)))
            labels=[topics[k]["label"] for k in keys]
            prefix="AI Product Manager" if "ai" in keys and re.search(r"\bAI\b",title,re.I) else "Product Manager"
            if n==3:tail=", ".join(labels[:2])+" & "+labels[2]
            else:tail=" & ".join(labels)
            h=prefix+" | "+tail
            if len(h)>68:continue
            ids=q.ordered_unique(i for k in keys for i in topics[k]["evidence_ids"])
            # Cap additive frequency so common agile/automation words cannot
            # dominate a role-specific domain. Reward diverse proven topics.
            score=sum(min(15,topics[k]["weight"]) for k in keys)+4*(n-1)
            score+=6*sum(k in DOMAIN_KEYS for k in keys)
            score+=8*sum(topics[k]["title_hit"] for k in keys)
            if "internal" in keys and "automation" in keys and re.search(r"internal|automation",title,re.I):score+=9
            if re.search(r"\bProduct Owner\b",title,re.I) and "dashboards" in keys:score+=6
            result.append({"id":"+".join(keys),"headline":h,"evidence_ids":ids,"rank":score})
    result.sort(key=lambda x:(-x["rank"],x["id"]))
    if not result:return []
    best=result[0]["rank"]
    return [x for x in result if x["rank"]>=best-8][:8]

def skill_rows_from_lines(lines,page_width):
    """Parse category rows from real PDF lines. Unknown layouts fail closed.
    lines is ordered physical lines: (text,x0,x1,y0,y1,tuple(font sizes)).
    """
    heading=[i for i,l in enumerate(lines) if l[0].strip().casefold()=="skills"]
    if len(heading)!=1:raise ValueError("Unrecognized Skills heading")
    start=heading[0]
    rows={};family=None;language_index=None
    for i in range(start+1,len(lines)):
        text=lines[i][0].strip()
        if re.match(r"(?i)^languages?\s*:",text):
            language_index=i;break
        prefix=text.split(":",1)[0].strip().casefold() if ":" in text else ""
        if prefix in NAMES:
            family=NAMES[prefix]
            if family in rows:raise ValueError("Duplicate skill category")
            rows[family]=[]
        if family is None:raise ValueError("Unexpected skills layout")
        rows[family].append(lines[i])
    if not rows or language_index is None:raise ValueError("Missing skill rows or language boundary")
    left=min(l[1] for vals in rows.values() for l in vals)
    right=page_width-left
    out={}
    for f,vals in rows.items():
        out[f]={"lines":len(vals),"last_right":round(vals[-1][2],3),
                "slack":round(right-vals[-1][2],3),
                "fonts":sorted({s for l in vals for s in l[5]}),
                "text":" ".join(l[0].strip() for l in vals)}
    outside=[(l[0],l[5]) for l in lines[:start+1]+lines[language_index:]]
    return {"rows":out,"outside":outside,"right":right}

def inspect_pdf(path):
    import fitz
    with fitz.open(str(path)) as doc:
        if len(doc)!=1:raise ValueError("Not a one-page PDF")
        page=doc[0];lines=[]
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines",[]):
                spans=[s for s in line["spans"] if s["text"].strip()]
                if not spans:continue
                box=line["bbox"]
                lines.append(("".join(s["text"] for s in line["spans"]),box[0],box[2],box[1],box[3],
                              tuple(sorted({round(s["size"],2) for s in spans}))))
        # PDF extraction order preserves the renderer's category order.
        return skill_rows_from_lines(lines,page.rect.width)

def valid_addition(before,after,family):
    if before["outside"]!=after["outside"] or set(before["rows"])!=set(after["rows"]):return False
    for f,a in before["rows"].items():
        b=after["rows"][f]
        if a["lines"]!=b["lines"] or a["fonts"]!=b["fonts"]:return False
        if f!=family and a["text"]!=b["text"]:return False
    a,b=before["rows"][family],after["rows"][family]
    return a["text"]!=b["text"] and b["last_right"]-a["last_right"]>=MIN_GAIN_PT and b["slack"]>=-0.8

def candidate_row(skill,category,family_fn,geom):
    if skill in ("GitHub","Android Studio","Firebase","Jupyter Notebook") and "tools" in geom["rows"]:
        return "tools"
    if skill in ("Product Analytics","Cohort Analysis") and "growth" in geom["rows"]:
        return "growth"
    if str(category).casefold()=="mobile" and "mobile" in geom["rows"]:return "mobile"
    return family_fn(category)

ROW_POOL=(
    "Jira","Figma","Confluence","Miro","Postman","GitHub","Notion","Claude Code","Cursor","ChatGPT","Gemini","n8n","Amplitude","Mixpanel","Looker Studio","Tableau","Power BI","Optimizely","Firebase","Android Studio","Jupyter Notebook","Trello","Asana","ClickUp","Google Sheets",
    "GA4","Conversion Tracking","A/B Testing","Experimentation","Retention","Funnel Analysis","Cohort Analysis","Product Analytics","Unit Economics","Customer Acquisition Cost","Customer Lifetime Value","ARPU","NPS / CSAT","Conversion Rate Optimisation",
    "P&L Management","Cross-functional Leadership","Resource Allocation","Enterprise Client Engagement","Engineering Delivery Coordination","Revenue Forecasting","Stakeholder Management","Budget Allocation","Direct People Management",
    "React Native","Mobile Analytics","Push Notifications","Deep Linking","Authentication","Crash Monitoring","Release Management","Phased Rollouts",
    "Competitive Analysis","GTM Strategy","Customer Onboarding","Continuous Discovery","Product Pricing","Product-Market Fit Validation","Enterprise Pilots","Commercial Product Ownership","Technical Product Ownership","Customer Journey Mapping","User Personas","Product Positioning","Build vs Buy Decisions","Release Readiness Reviews","Post-launch Reviews","Risk Management","Capacity Planning","Business Case & ROI Analysis","B2B SaaS","B2B Product Management","Enterprise Product Management","Subscription Management","Product Discovery","Customer Workflow Analysis","Enterprise Customer Discovery","0-to-1 Product Delivery","MoSCoW","OKRs","Prototyping","Wireframing","UX Design","Technical Documentation",
)
ROLE_TOOLS=(
    (r"\b(?:ai|llm|agentic|generative ai)\b",("Claude Code","Cursor","ChatGPT","Gemini")),
    (r"\b(?:automation|workflows?|integrations?|apis?)\b",("n8n","Postman","GitHub","Claude Code","Cursor")),
    (r"\b(?:mobile|android|ios|apps?)\b",("Firebase","Android Studio","Figma","Amplitude","Mixpanel")),
    (r"\b(?:analytics|data|experiments?|experimentation|growth|metrics)\b",("Amplitude","Mixpanel","Looker Studio","Tableau","Power BI","Optimizely")),
)

def generic_candidates(raw,data,family_fn,geom,attempted,expanded=False):
    approved=data["skills"];current=set(raw["skills"])
    aliases=data.get("method_e_aliases",{})
    # Exclude both sides of any already-selected equivalent alias.
    excluded=current|{x["anchor"] for k,x in aliases.items() if k in current}|{k for k,x in aliases.items() if x["anchor"] in current}
    by_case={s.casefold():s for s in approved}
    ranked=data.get("method_e_fast_ranked_skills",[])
    jd=str(data.get("job",{}).get("Job description",""))
    order=({"tools":0,"product":1,"growth":2,"leadership":3,"technical":4,"mobile":5} if expanded else {"tools":0,"growth":1,"leadership":2,"technical":3,"product":4,"mobile":5})
    preferred={s for pattern,ss in ROLE_TOOLS if re.search(pattern,jd,re.I) for s in ss} if expanded else set()
    pool=q.ordered_unique(list(ROW_POOL)+[s for vs in q.GENERIC.values() for s in vs]+ranked+[s for s in approved if re.search(r"(?<!\w)"+re.escape(s)+r"(?!\w)",jd,re.I)]) if expanded else []
    candidates=[]
    for f,row in geom["rows"].items():
        if row["slack"]<(25 if expanded else MIN_SLACK_PT):continue
        for i,label in enumerate(pool if expanded else q.GENERIC.get(f,())):
            s=by_case.get(label.casefold())
            if not s or s in excluded or s in attempted or (candidate_row(s,approved[s],family_fn,geom) if expanded else family_fn(approved[s]))!=f:continue
            if s.casefold() in {x.casefold() for x in excluded}:continue
            # Cheap approximate prefilter only; exact PDF check is authoritative.
            if (2.7 if expanded else 3.2)*(len(s)+2)>row["slack"]:continue
            direct=bool(re.search(r"(?<!\w)"+re.escape(s)+r"(?!\w)",jd,re.I))
            if expanded and str(approved[s]).casefold()=="mobile" and s not in ranked and not direct and not re.search(r"\b(?:mobile|android|ios|apps?)\b",jd,re.I):continue
            if expanded:candidates.append((order[f],not direct,s not in preferred,s not in ranked,i,-row["slack"],s,f))
            else:candidates.append((not direct, s not in ranked,order[f],i,-row["slack"],s,f))
    candidates.sort()
    return [(x[-1],x[-2]) for x in candidates]

def measured_batch(choices,family,geom,slots,font):
    """Use font metrics as a cheap estimate. The real render remains the gate."""
    if font is None:return []
    remaining=geom["rows"][family]["slack"]-5.0
    size=max(geom["rows"][family]["fonts"])
    batch=[]
    for f,s in choices:
        if f!=family or len(batch)>=slots:continue
        advance=font.text_length(", "+s,fontsize=size)
        if advance<=remaining:
            batch.append(s);remaining-=advance
    return batch

def optimize(pipe,p,job,raw,result,data,u,family_fn,limit=44,protected=(),eligible=None,expanded=False):
    """Bounded local renders before the first audit. Revert rejected trials
    byte-for-byte, including structured evidence; never audit a rejected PDF.
    """
    report={"baseline_skills":len(raw["skills"]),"added":[],"trials":[]}
    if len(raw["skills"])<40 or len(raw["skills"])>=limit:
        report["status"]="not_applicable";return raw,result,report
    folder=pipe.work/"final"
    names=("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json")
    try:geom=inspect_pdf(result["pdf"])
    except (ValueError,OSError) as exc:
        report.update(status="layout_not_measurable",reason=str(exc)[:180]);return raw,result,report
    report["before"]={f:{k:v for k,v in x.items() if k!="text"} for f,x in geom["rows"].items()}
    attempted=set()
    blocked_batches=set()
    font=None
    if expanded:
        try:
            import fitz,subprocess
            font=fitz.Font(fontfile=subprocess.check_output(["fc-match","-f","%{file}","Carlito:style=Regular"],text=True).strip())
        except (ValueError,OSError,RuntimeError,subprocess.SubprocessError):pass
    for _ in range(32 if expanded else MAX_TRIALS):
        if len(raw["skills"])>=limit:break
        choices=generic_candidates(raw,data,family_fn,geom,attempted,expanded=expanded)
        if eligible is not None:choices=[(f,s) for f,s in choices if s in eligible]
        if not choices:break
        f,s=choices[0]
        batch=measured_batch(choices,f,geom,limit-len(raw["skills"]),font) if expanded and f not in blocked_batches else []
        if len(batch)<2:batch=[s]
        candidate=copy.deepcopy(raw);candidate["skills"].extend(batch)
        if u.errors(candidate,data,p.be) or not set(protected)<=set(candidate["skills"]):
            if len(batch)>1:blocked_batches.add(f)
            else:attempted.add(s)
            report["trials"].append({"skill":s,"batch":batch,"family":f,"accepted":False,"reason":"structural gate"});continue
        saved={n:(folder/n).read_bytes() for n in names}
        accepted=False
        try:
            trial=u.render(pipe,p,job,candidate,data)
            if trial["pages"]!=1 or not 8<=trial["bottom_margin_pt"]<=36 or trial["minimum_font_pt"]+0.001<result["minimum_font_pt"]:
                raise ValueError("page or font regression")
            later=inspect_pdf(trial["pdf"])
            if not valid_addition(geom,later,f):raise ValueError("row wrap, font, or outside-content regression")
            # Verify the exact selected skill survives the actual extracted row.
            if any(k.casefold() not in later["rows"][f]["text"].casefold() for k in batch):raise ValueError("skill missing in measured category")
            accepted=True;raw=candidate;result=trial;geom=later;report["added"].extend(batch);attempted.update(batch)
            report["trials"].extend({"skill":k,"family":f,"accepted":True,"batch_size":len(batch)} for k in batch)
        except (ValueError,OSError) as exc:
            if len(batch)>1:blocked_batches.add(f)
            else:attempted.add(s)
            report["trials"].append({"skill":s,"batch":batch,"family":f,"accepted":False,"reason":str(exc)[:180]})
        finally:
            if not accepted:
                for n,b in saved.items():(folder/n).write_bytes(b)
    report["after"]={f:{k:v for k,v in x.items() if k!="text"} for f,x in geom["rows"].items()}
    report["final_pre_audit_skills"]=len(raw["skills"])
    report["status"]="complete"
    return raw,result,report
