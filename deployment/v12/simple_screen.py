"""Free, broad job screening. No professional evidence scores or paid calls."""
import hashlib
import os
import re
from collections import Counter
from html import unescape
from urllib.parse import urlsplit
from jd_quality import health,location_from_jd,discovery_location,clean
from deployment.v12 import intake_v15 as intake, history_guard, review_policy as review

DE = set("der die das den dem des ein eine einer eines einem einen und oder sowie mit für von zu zum zur bei auf aus im in am an als sich wir du ihr ihnen ihnen dein deine deiner deinen unser unsere unseren sie sind ist werden wird hast haben kannst können auch nicht nach über durch um ohne diese dieser dieses dich dir uns was wie mehr sehr gerne bereits sowohl damit dabei berufserfahrung aufgaben profil erfahrung kenntnisse voraussetzungen verantwortlich gestalten entwickelst bringst bieten m/w/d".split())
EN = set("the a an and or with for from to of at on by as is are be been being have has had you your yours our we us they their them this these those that which who will would can could should must not about into through across between within experience requirements responsibilities qualifications skills team work working including".split())

def plain(text):
    from bs4 import BeautifulSoup
    return BeautifulSoup(unescape(str(text or "")), "html.parser").get_text(" ", strip=True)

def language(text):
    words = re.findall(r"[a-zäöüß]+", plain(text).lower())
    d, e = sum(w in DE for w in words), sum(w in EN for w in words)
    if d >= 10 and d >= 1.65 * max(e, 1):
        return "German"
    if e >= 10 and e >= 1.2 * max(d, 1):
        return "English"
    return "Unclear"

# Only explicit proficiency requirements. A reference to the German market is not a language requirement.
ADVANCED = r"(?:fluen\w*|native(?:[- ]level)?|business[- ]fluent|professional(?: working)? proficiency|advanced|[bc][12]|verhandlungssicher\w*|fließend\w*)"
OPTIONAL = r"(?:not required|not necessary|not mandatory|optional|preferred|nice[- ]to[- ]have|a (?:strong |big |real |significant )?plus|advantage|bonus|desirable|a benefit)"
def mandatory_german(text):
    """Language clauses, including flattened ATS bullets and bilingual requirements.
    Be conservative on ambiguous requirements; optional German stays eligible.
    """
    from job_filter import EITHER_LANGUAGE
    t=EITHER_LANGUAGE.sub("english",clean(text).lower())
    # Strong German-language requirements can occur in otherwise English JDs.
    if re.search(r"(?:fließend\w*|verhandlungssicher\w*|muttersprachlich\w*|sehr gut\w*).{0,35}deutsch|deutsch.{0,30}(?:muttersprach\w*|verhandlungssicher\w*|fließend\w*)",t):
        return True
    for m in re.finditer(r"\bgerman\b",t):
        after=t[m.end():m.end()+100]
        before=t[max(0,m.start()-100):m.start()]
        # Explicit preference attached to German is not a requirement, even when English is fluent.
        if re.match(r"\s*(?:language\s+)?(?:skills\s+)?(?:are\s+|is\s+|as\s+)?(?:a\s+(?:strong\s+|real\s+)?plus|optional|preferred|not required|a bonus)",after):continue
        if re.match(r"\s*(?:/|and|&)\s*english\s+(?:tutoring|training|classes|courses|lessons)",after):continue
        if re.match(r"\s*skills\b",after) and re.search(r"\ba\s+(?:real|strong)\s+plus\b",re.split(r"[.;!?•●\n]",after)[0]):continue
        # Exclude nonlanguage references and language-learning benefits.
        if re.match(r"\s+(?:market|office|companies|law|regulations?|government|citizenship|courses?|classes?|lessons?|tutoring|training|tax|headquarters|subsidiary)\b",after):
            continue
        if re.search(r"(?:learn(?:ing)?|improve|language (?:training|lessons|courses)|support (?:you )?with learning)\s*$",before):
            continue
        clause_before=re.split(r"[.;!?•●\n]",before)[-1]
        clause_after=re.split(r"[.;!?•●\n]",after)[0]
        if re.match(r".{0,70}?(?:"+OPTIONAL+r")\b",clause_after) or re.search(r"(?:"+OPTIONAL+r").{0,35}$",clause_before):
            # A different 'plus' later in a flattened bullet does not negate
            # an already explicit required/fluent German clause.
            if re.search(r"\b(?:required|mandatory|essential)\b",clause_after[:30]) and not re.search(r"\bnot (?:required|mandatory)\b",clause_after[:30]):
                pass
            elif not re.search(r"(?:"+ADVANCED+r").{0,24}$",clause_before) or re.search(r"\b(?:is|are|would be)\s+(?:a |an )?(?:plus|advantage|bonus|benefit)|\b(?:optional|preferred|not required|not mandatory)\b",clause_after[:55]):
                continue
        frag=clause_before[-70:]+"german"+clause_after[:70]
        if re.search(r"\b(?:a1|a2|b1|basic|beginner)\b",frag) and not re.search(r"\b(?:b2|c1|c2|fluen\w*|native|advanced)\b",frag):
            continue
        if re.search(ADVANCED+r".{0,48}\bgerman\b|\bgerman\b.{0,45}"+ADVANCED,frag):
            return True
        if re.search(r"\b(?:excellent|strong|good|very good|proficien\w*|confident\w*|business.level|working knowledge|written and spoken|spoken and written|communicat\w*|command|bilingual)\b.{0,55}\bgerman\b|\bgerman\b.{0,45}\b(?:skills|proficien\w*|required|mandatory|essential|must|written|spoken|communication)\b",frag):
            return True
        if re.search(r"\b(?:english\s*(?:and|&|\+|/)\s*german|german\s*(?:and|&|\+|/)\s*english)\b",frag):
            return True
    # Catch explicit German requirements written in German inside an English JD.
    if re.search(r"\b(?:deutschkenntnisse|deutsch)\b.{0,30}\b(?:b2|c1|c2|erforderlich|vorausgesetzt|zwingend)\b|\b(?:b2|c1|c2)\b.{0,20}\bdeutsch(?:kenntnisse)?\b", t):
        return True
    return False

SPECIALIST_REQUIREMENT=re.compile(r"\b(?:UK (?:energy|electricity|gas) (?:market|sector|regulation)|robotics|financial crime|fincrime|anti.money laundering|AML compliance)\b",re.I)

def required_specialist_domain(jd):
    """Conservative explicit mandatory domain gate. Preferred and transferable
    domain descriptions are not a hard exclusion; ambiguous cases remain reviewable."""
    for clause in re.split(r"[\n;.!?]+",str(jd)):
        if not SPECIALIST_REQUIREMENT.search(clause):continue
        if re.search(r"\b(?:nice.to.have|preferred|bonus|advantage|not required|not mandatory|a plus|desirable)\b",clause,re.I):continue
        if re.search(r"\b(?:experience|expertise|knowledge|background)\b",clause,re.I) and re.search(r"\b(?:must have|must possess|required|mandatory|essential|minimum of)\b",clause,re.I):
            return True
    return False

def fingerprint(job):
    payload = "\n".join(str(job.get(k,"")) for k in ("Job ID","Company","Title","Location","URL","Job description"))
    return "screen-v2:"+hashlib.sha256(payload.encode()).hexdigest()

def screen(job):
    from job_filter import classify_role, extract_experience, SPECIALISED_DOMAINS
    from geography import commute_area, GERMANY, UNVERIFIED
    title, jd = str(job.get("Title","")), str(job.get("Job description",""))
    if job.get("Status")=="Vacancy closed (official source)":return "Ignored: vacancy closed (official source)"
    h=health(job)
    if not h["ready"]:
        return "Needs JD: "+h["reason"]
    jd=h["text"]
    lang=language(jd)
    if mandatory_german(jd):
        return "Ignored: mandatory advanced German"
    if str(job.get("Source","")).lower()=="freehire-summary":
        return "Needs JD: aggregator summary only; full vacancy details required"
    if not title.strip() or not str(job.get("Company","")).strip() or len(plain(jd).split()) < 90:
        return "Needs JD: full vacancy details required"
    role=classify_role(title)
    if role=="Excluded":
        return "Ignored: outside target roles"
    if not str(job.get("URL","")).strip() and str(job.get("Source","")).lower()!="manual":
        return "Needs JD: missing vacancy link"
    geo=discovery_location(job)
    if not geo:
        return "Ignored: location outside Germany"
    area=commute_area(job.get("Location"))
    if not area:
        return "Ignored: outside the Berlin area"
    # A German advert without an advanced-German requirement is shown for the owner to
    # judge. It never reaches the resume writer, which works from English adverts only.
    if lang=="German":
        return MANUAL_PREFIX+" advert written in German; check the language level it expects"
    if lang!="English":
        return "Needs JD: English language not confirmed"
    if required_specialist_domain(jd):
        return "Needs domain review: explicit specialist experience requirement; confirm evidence before generating"
    years=[int(y) for y in extract_experience(plain(jd)).split(", ") if y.isdigit()]
    # Keep ambiguous region-wide remote roles in the verification queue.
    if geo!=GERMANY or area==UNVERIFIED:
        return "Needs location: Germany employment not confirmed"
    if SPECIALISED_DOMAINS.search(title):
        return "Stretch: defence role; check nationality and security-clearance conditions"
    if role=="Secondary":
        return "Stretch: related role; review responsibilities"
    if years and max(years)>5:
        return "Stretch: experience requirement above five years"
    return "Suitable: basic role, language and location fit"

def eligible(status):
    return status.startswith(("Suitable:", "Stretch:"))

MANUAL_PREFIX="Manual listing review:"
def review_visible(status):
    return eligible(status) or status.startswith(MANUAL_PREFIX)

def manual_listing_status(job,status):
    """Expose incomplete listings for owner inspection only. No fit or paid writer admission."""
    from job_filter import classify_role
    from vacancy_identity import canonical_url
    from jd_quality import CLOSED
    src=str(job.get("Source","")).casefold()
    if not (src.startswith("freehire") or src.startswith("linkedin") or src=="manual"):return ""
    if not status.startswith(("Needs JD:","Needs location:")):return ""
    if classify_role(job.get("Title",""))=="Excluded" or not str(job.get("Company","")).strip():return ""
    url=canonical_url(job.get("URL"))
    if not url or not urlsplit(url).path.strip("/"):return ""
    jd=clean(job.get("Job description",""))
    if CLOSED.search(jd) or mandatory_german(jd) or language(jd)=="German" or required_specialist_domain(jd):return ""
    if not discovery_location(job):return ""
    return MANUAL_PREFIX+" check live employer posting, full JD, language and Germany eligibility before generic application"

def manual_duplicate_holds(jobs,statuses):
    """Keep normal verified candidates ahead of uncertain summaries. Never merge rows.
    Deduplicate same-title source variants into one manual representative; distinct
    known native requisitions are not collapsed."""
    from vacancy_identity import exact_keys,ats_identity
    def key(j):
        return history_guard.company_key(j.get("Company")),history_guard.role_key(j.get("Title"))
    def distinct(a,b):
        x,y=ats_identity(a.get("Canonical URL") or a.get("URL")),ats_identity(b.get("Canonical URL") or b.get("URL"))
        return x and y and x[:2]==y[:2] and x[2]!=y[2]
    selected={}
    exact={}
    def add(jid):
        job=jobs[jid]
        selected.setdefault(key(job),[]).append(jid)
        for k in exact_keys(job):exact.setdefault(k,jid)
    for jid,status in statuses.items():
        if eligible(status):add(jid)
    holds={}
    manual=[jid for jid,status in statuses.items() if status.startswith(MANUAL_PREFIX)]
    manual.sort(key=lambda jid:(not bool(ats_identity(jobs[jid].get("URL"))),
                    -len(clean(jobs[jid].get("Job description","")).split()),jid))
    for jid in manual:
        job=jobs[jid];hits={exact[k] for k in exact_keys(job) if k in exact}
        if hits:
            holds[jid]="Duplicate: same vacancy listing as "+sorted(hits)[0];continue
        hits=[i for i in selected.get(key(job),[]) if not distinct(job,jobs[i])]
        if hits:
            holds[jid]="Needs duplicate review: normalized employer/title already represented by "+hits[0];continue
        add(jid)
    return holds

def needs_owner_approval(decision, status, app):
    return (eligible(status) and decision=="Generate resume" and not app
            and not history_guard.has_pdf(app)
            and app.get("Application Status","Not applied")=="Not applied"
            and app.get("Approval Status","Pending review") not in ("Hold","Skip"))

def hide_filters(ss, jobs, queue, apps):
    # Filter views affect visibility only. Fixed backend schemas and values are retained.
    requests=[]
    for ws, width, formula in (
        (jobs,23,'=AND($R2<>"",NOT(REGEXMATCH($W2,"^Ignored:")))'),
        (queue,20,'=AND($O2<>"",$N2="",REGEXMATCH($R2,"^(Suitable|Stretch|Manual listing review):"),$L2<>"Skip",$L2<>"Hold",$L2<>"Applied")'),
        (apps,21,'=AND($A2<>"",OR($I2<>"",AND($N2<>"",$N2<>"Not applied")))'),
    ):
        requests.append({"clearBasicFilter":{"sheetId":ws.id}})
        requests.append({"setBasicFilter":{"filter":{
            "range":{"sheetId":ws.id,"startRowIndex":0,"endRowIndex":ws.row_count,"startColumnIndex":0,"endColumnIndex":width},
            "criteria":{"1":{"condition":{"type":"CUSTOM_FORMULA","values":[{"userEnteredValue":formula}]}}}
        }}})
    ss.batch_update({"requests":requests})

def snapshot(ss):
    names=("Jobs","Applications","AI Results","Review Queue")
    ends=("W","W","N","T")
    values=ss.values_batch_get([f"'{n}'!A:{e}" for n,e in zip(names,ends)],params={"valueRenderOption":"UNFORMATTED_VALUE"})["valueRanges"]
    # Fetch all worksheet metadata once instead of four metadata GETs.
    sheets = {ws.title: ws for ws in ss.worksheets()}
    result=[]
    for name,block in zip(names,values):
        rows=block.get("values",[])
        if not rows or "Job ID" not in rows[0]:
            raise ValueError(f"{name} schema missing Job ID")
        header=rows[0]; mapping={}
        for i,row in enumerate(rows[1:],2):
            record=dict(zip(header,row+[""]*(len(header)-len(row))))
            jid=str(record.get("Job ID","")).strip()
            if jid:
                if jid in mapping: raise ValueError(f"Duplicate canonical ID in {name}")
                mapping[jid]=(i,record)
        if name not in sheets:
            raise ValueError(f"{name} worksheet missing")
        result.append((sheets[name],mapping))
    return result

def classify_all(jobs,apps,records,decisions=None):
    from vacancy_identity import related, exact_keys
    from deployment.v12 import ops
    simple={k:screen(j) for k,j in jobs.items()}
    # Prefer actual suitable employer postings; don't let a German listing's old
    # diagnostic score displace the English original. Keep PDFs as duplicate history.
    def has_history(k):
        a=apps.get(k,{})
        return history_guard.has_history(a)
    candidates={k:j for k,j in jobs.items() if eligible(simple[k]) or has_history(k)}
    relations=ops.resolve(candidates,{},apps,related)
    # Exact URL / provider identities across different company names are also checked.
    keys={}
    for jid in candidates:
        for key in exact_keys(candidates[jid]):
            keys.setdefault(key,[]).append(jid)
    for ids in keys.values():
        if len(set(ids))<2:continue
        primary=min(set(ids),key=lambda j:(not has_history(j),str(jobs[j].get("First seen UTC","")),j))
        for j in set(ids)-{primary}:
            relations[j]={"role":"secondary","other":primary,"relation":"confirmed identity"}
    history_holds=history_guard.related_history(jobs,apps)
    # Explicit owner dispositions are suppression evidence, not proof of submission.
    # This includes an Applied decision whose reconciliation is still pending.
    virtual={k:{"Company":jobs[k].get("Company"),"Title":jobs[k].get("Title"),
                "Career URL":jobs[k].get("URL"),"Application Status":"Owner decision: "+e["Your decision"]}
             for k,e in (decisions or {}).items() if k in jobs and e.get("Your decision") in ("Applied","Skip","Hold")
             and not review.incomplete_hold(e) and not history_guard.has_history(apps.get(k,{}))}
    disposition_holds=history_guard.related_history(jobs,virtual) if virtual else {}
    for jid,label in disposition_holds.items():
        if jid not in history_holds:history_holds[jid]="Needs duplicate review: prior owner decision; "+label

    for jid,job in jobs.items():
        app=apps.get(jid,{})
        if app.get("Application Status","Not applied") not in ("","Not applied") or job.get("Application status") not in ("","Not applied",None):
            simple[jid]="Application active"
        elif history_guard.has_pdf(app):
            simple[jid]="Resume ready"
        elif app and (eligible(simple[jid]) or manual_listing_status(job,simple[jid])):
            simple[jid]="Needs application reservation review: existing row retained"
        elif jid in history_holds and (eligible(simple[jid]) or manual_listing_status(job,simple[jid])):
            simple[jid]=history_holds[jid]
        elif eligible(simple[jid]) and relations.get(jid,{}).get("role") in ("secondary","review"):
            simple[jid]=("Needs duplicate review: " if relations[jid]["role"]=="review" else "Duplicate: ")+ops.duplicate_status(relations[jid])
        elif manual_listing_status(job,simple[jid]):
            simple[jid]=manual_listing_status(job,simple[jid])
    simple.update(manual_duplicate_holds(jobs,simple))
    return simple

def screen_sheet(ss, rebuild=False, manual_approvals=None, recovery=None):
    """Rebuild once from the previous release, then maintain decisions by canonical ID.
    No AI Results writes, API key, model loading or paid requests.
    """
    from deployment.v12 import ops
    from deployment.v12.p0_reconcile import reconcile
    reconcile(ss,snapshot,fingerprint)
    from deployment.v12.p1_sheet import reconcile as reconcile_outcomes
    reconcile_outcomes(ss)
    (jws,jobs),(aws,apps),(_,records),(qws,q)=snapshot(ss)
    plain_rows=lambda rows:{k:val for k,(_,val) in rows.items()}
    statuses=classify_all(plain_rows(jobs),plain_rows(apps),plain_rows(records),plain_rows(q))
    # The initial migration is owner-requested. Keep existing decisions only
    # if they belong to the new screen fingerprint. Previous state has a backup.
    intake.archive_legacy(ss,q)
    fit=intake.fit_rows(ss)
    manual_approvals=manual_approvals or {}
    manual_holds,manual_requests=intake.RP.manual_actions(ss)
    initial=False  # never wipe prior owner decisions during reconciliation
    old_end=max([1]+[i for i,_ in q.values()])
    if initial:
        q={}
    edits=[];new=[];remove=[]
    next_row=max([1]+[i for i,_ in q.values()])+1
    for jid,(jr,job) in jobs.items():
        label=statuses[jid]
        qr,entry=q.get(jid,(None,{}));fp=fingerprint(job)
        if qr:
            if label in ("Resume ready","Application active") and not (
                    entry.get("Your decision")=="Applied" and
                    apps.get(jid,(None,{}))[1].get("Application Status") not in
                    ("Applied","Interview","Offer","Rejected","Withdrawn")):
                remove.append(f"A{qr}:T{qr}")
                continue
            # Display the canonical official apply link once resolved.
            if job.get("Canonical URL") and job.get("Canonical URL")!=job.get("URL") and entry.get("Apply link")!=job["Canonical URL"]:
                edits.append({"range":f"K{qr}","values":[[job["Canonical URL"]]]})
            # Retain previously queued holds/ignored/duplicates and their decisions.
            fields,version=intake.fit_display(job,entry,label,fit.get(jid,(None,{}))[1])
            reopened=review.can_requeue(job,entry,label,(recovery or {}).get(jid),jid in manual_holds,apps.get(jid,(None,{}))[1])
            stale_approval=entry.get("Your decision")=="Generate resume" and entry.get("Evaluation fingerprint")!=fp
            if reopened:
                # The exact incomplete-JD problem was resolved; obtain a fresh
                # Claude assessment rather than authorizing generation directly.
                fields,version=intake.fit_display(job,{},label,{})
                version=review.wait_version({},job,reset=True)
                edits.append({"range":f"L{qr}","values":[["Pending review"]]})
            elif review.external_result(job,entry,fields,version):
                fields,version=review.fields(entry),review.CLAUDE_VERSION
            elif entry.get("Your decision") in ("Hold","Skip","Applied",*review.GENERIC) and (review.assessed(entry) or entry.get("Evaluation version")==review.CLAUDE_VERSION):
                # Preserve even historical reasons; these final dispositions
                # are not reapproved merely by a changed job description.
                fields,version=review.fields(entry),entry.get("Evaluation version","")
            elif eligible(label) and version=="Fit not assessed" and (entry.get("Your decision")=="Pending review" or stale_approval):
                version=review.wait_version(entry,job,reset=stale_approval)
            if review.fields(entry)!=fields:
                edits.append({"range":f"E{qr}:I{qr}","values":[fields]})
            if entry.get("Evaluation version")!=version:edits.append({"range":f"P{qr}","values":[[version]]})
            if eligible(label) and jid in manual_approvals and jid not in manual_holds and entry.get("Your decision")=="Pending review":
                edits.append({"range":f"L{qr}","values":[["Generate resume"]]})
            if eligible(label) and entry.get("Your decision")=="Generate resume" and entry.get("Evaluation fingerprint")!=fp:
                edits.append({"range":f"L{qr}","values":[["Pending review"]]})
            if review_visible(label) and (reopened or entry.get("Your decision") in ("Pending review","Generate resume")) and entry.get("Evaluation fingerprint")!=fp:
                edits.append({"range":f"S{qr}","values":[[fp]]})
            if eligible(label) and entry.get("Your decision")=="Generate resume" and entry.get("Evaluation fingerprint")==fp:
                previous=str(entry.get("Migration / processing status",""))
                label=previous if previous.startswith(("Suitable:","Stretch:")) and ("budget" in previous.lower() or "transport deferred" in previous.lower() or "review required" in previous.lower()) else label+" | approved; awaiting resume"
            if not reopened and eligible(label) and entry.get("Your decision")=="Hold" and entry.get("Evaluation fingerprint")==fp:
                previous=str(entry.get("Migration / processing status",""))
                if "resume review required:" in previous.lower() or "prior pdf" in previous.lower():label=previous
            if entry.get("Migration / processing status")!=label:
                edits.append({"range":f"R{qr}","values":[[label]]})
        elif review_visible(label):
            row=next_row+len(new)
            def lookup(tab,col,key):
                return f'=IF($O{row}="","",IFNA(XLOOKUP($O{row},{key},{tab}!{col}:{col}),""))'
            j=lambda col:lookup("Jobs",col,"Jobs!R:R")
            b=lambda col:lookup("Applications",col,"Applications!A:A")
            fields,version=intake.fit_display(job,{},label,fit.get(jid,(None,{}))[1])
            if eligible(label) and version=="Fit not assessed":version=review.wait_version({},job)
            new.append([j("H"),j("B"),j("C"),j("D"),*fields,
                        f'=IFNA(HYPERLINK("#gid=198497974&range=Q"&MATCH($O{row},Jobs!R:R,0),"Job description"),"")',
                        j("S") if job.get("Canonical URL") else j("E"),"Generate resume" if eligible(label) and jid in manual_approvals else "Pending review",b("M"),b("I"),jid,version,"",label,fp,""])
    if initial:
        # Atomic replacement clears all old values, including the tail, without
        # altering column positions, formats, or validation. No paid calls.
        end=max(old_end,1+len(new))
        if end>qws.row_count:qws.add_rows(max(500,end-qws.row_count))
        if end>1:
            cells=[{"values":[{"userEnteredValue":{("formulaValue" if x.startswith("=") else "stringValue"):x}} for x in row]} for row in new]
            ss.batch_update({"requests":[{"updateCells":{"range":{"sheetId":qws.id,"startRowIndex":1,"endRowIndex":end,"startColumnIndex":0,"endColumnIndex":20},"rows":cells,"fields":"userEnteredValue"}}]})
        print("Rebuilt Review Queue: removed",old_end-1,"old rows; added",len(new),flush=True)
    elif new:
        end=next_row+len(new)-1
        if end>qws.row_count:qws.add_rows(max(500,end-qws.row_count))
        qws.update(range_name=f"A{next_row}:T{end}",values=new,value_input_option="USER_ENTERED")
    if remove:qws.batch_clear(remove)
    edits=review.protected_edits(qws,edits,q)
    for start in range(0,len(edits),300):
        qws.batch_update(edits[start:start+300],value_input_option="RAW")
    # Preserve all application records, including reservations and historical
    # notes outside the narrow operational snapshot. No row deletion.
    placeholders=[jid for jid,(_,a) in apps.items() if not history_guard.has_pdf(a) and a.get("Application Status")=="Not applied"]
    if placeholders:print("::warning::Application reservations retained for owner reconciliation",len(placeholders),flush=True)
    ops.sync_job_statuses(ss,jobs,statuses)
    ss.batch_update({"requests":[{"setDataValidation":{"range":{"sheetId":qws.id,"startRowIndex":1,"endRowIndex":qws.row_count,"startColumnIndex":11,"endColumnIndex":12},"rule":{"condition":{"type":"ONE_OF_LIST","values":[{"userEnteredValue":x} for x in ("Pending review","Generate resume","Apply with generic Tech resume","Apply with generic Product resume","Apply with generic Growth resume","Applied","Hold","Skip")]},"strict":True,"showCustomUi":True}}}]})
    ss.batch_update({"requests":[{"setDataValidation":{"range":{"sheetId":aws.id,"startRowIndex":1,"endRowIndex":aws.row_count,"startColumnIndex":13,"endColumnIndex":14},"rule":{"condition":{"type":"ONE_OF_LIST","values":[{"userEnteredValue":x} for x in ("Not applied","Applied","Interview","Offer","Rejected","Withdrawn")]},"strict":True,"showCustomUi":True}}}]})
    hide_filters(ss,jws,qws,aws)
    from deployment.v12 import daily_auto
    import sys
    daily_auto.enroll(ss,sys.modules[__name__])
    (_,jobs),(_,apps),(_,records),(_,q)=snapshot(ss)
    _,ledger=daily_auto.ledger_rows(ss)
    # Refresh from live data, not the pre-reconciliation classification snapshot.
    live_jobs,live_apps,live_q,live_fit,live_ledger=map(plain_rows,(jobs,apps,q,intake.fit_rows(ss),ledger))
    statuses=classify_all(live_jobs,live_apps,plain_rows(records),live_q)
    manual_holds,manual_requests=intake.RP.manual_actions(ss)
    day=daily_auto.today();published=daily_auto.published_today(live_apps,day)
    approvals={}
    for jid,e in live_q.items():
        if e.get("Your decision")!="Generate resume" or jid not in live_jobs:continue
        reason=daily_auto.approval_reason(live_jobs[jid],e,live_fit.get(jid,{}),statuses.get(jid,""),live_apps.get(jid,{}),live_ledger,jid in manual_requests,day,published,jid in manual_holds)
        approvals[jid]=reason
        print("APPROVAL_ADMISSION",jid,"score",review.score(e),"version",e.get("Evaluation version",""),reason,flush=True)
    approved=sum(reason=="admitted" for reason in approvals.values())
    print("Approval admission summary:",dict(Counter(approvals.values())),flush=True)
    counts=dict(Counter(x.split(":")[0] for x in statuses.values()))
    expected={jid for jid,label in statuses.items() if review_visible(label)}
    if not expected<=set(q) or not set(q)<=set(jobs):raise ValueError("Review Queue readback does not match eligible canonical jobs")
    intake.sync_audit(ss,jobs,statuses,q,recovery)
    intake.sync_manual(ss,jobs,apps,q,statuses)
    from deployment.v12.v16 import dashboard
    try:dashboard(ss,intake.table)
    except Exception as exc:print("::warning::Outcome report unavailable",type(exc).__name__)
    from deployment.v12 import throughput
    try:throughput.report(ss,sys.modules[__name__])
    except Exception as exc:print("::warning::Throughput report unavailable",type(exc).__name__)
    print("Basic screening:",counts,"review rows:",len(q),"applications:",len(apps),"approved:",approved,flush=True)
    return approved

if __name__=="__main__":
    import os
    from sheets_sync import connect, validate_jobs_snapshot, JOB_HEADERS
    ss=connect()
    validate_jobs_snapshot(ss.worksheet("Jobs").get_all_values(), JOB_HEADERS)
    (_,jobs),(_,apps),_,(_,q)=snapshot(ss)
    manual_approvals=intake.manual_intake(ss,jobs)
    (_,jobs),(_,apps),_,(_,q)=snapshot(ss)
    recovery=intake.recover(ss,jobs,apps,q) if os.environ.get("MODE","full") in ("full","manual","rebuild","recovery","queue") else None
    approved=screen_sheet(ss,manual_approvals=manual_approvals,recovery=recovery)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"],"a") as out:
            print(f"approved={approved}",file=out)
            (_,jobs),(_,apps),_,(_,q)=snapshot(ss)
            from deployment.v12.daily_auto import KB_HASH
            fit=intake.fit_rows(ss)
            print('fit_pending='+str(sum(eligible(e.get('Migration / processing status','')) and jid in jobs and review.due(jobs[jid][1],e) and (fit.get(jid,(None,{}))[1].get("Evaluation fingerprint")!=fingerprint(jobs[jid][1]) or fit.get(jid,(None,{}))[1].get("Evaluator version")!=intake.VERSION or fit.get(jid,(None,{}))[1].get("Knowledge version")!=KB_HASH or fit.get(jid,(None,{}))[1].get("Generic baseline hash")!=intake.BASELINE_SHA) for jid,(_,e) in q.items())),file=out)

