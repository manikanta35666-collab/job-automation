"""Free intake reconciliation; never calls an AI API or publishes a resume."""
import hashlib,json,re
from collections import Counter
from datetime import datetime,timezone,timedelta
from concurrent.futures import ThreadPoolExecutor
from jd_quality import health,clean,fetch_exact,prefer_incoming,location_from_jd
from vacancy_identity import ats_identity,exact_keys,related,title_key,name_key
from hosted_vacancy import provider as hosted_provider,posting_id,tenant
from aggregator_vacancy import supported as aggregator_supported
from recovery_transport import seed,group,blocked,fair_select
from deployment.v12 import recovery_policy as RP
from vacancy_identity import canonical_url
from deployment.v12 import manual_jobs as M, review_policy as review
AUDIT="Intake Audit"
AUDIT_HEADER=["Job ID","Company","Job title","Location","Source","JD words","JD quality","Processing status","Review Queue row","Apply link","Recovery input hash","Last recovery attempt UTC","Recovery outcome","Relevance (triage only)"]
FIT="Fit Assessments"
FIT_HEADER=["Job ID","Evaluation fingerprint","Knowledge version","Evaluator version","Professional fit","Generic coverage","Tailored evidence potential","Known requirement weight %","Recommendation","Strengths","Gaps / eligibility","Criteria JSON","Updated UTC","Generic baseline hash"]
LEGACY="Fit Score History"
LEGACY_HEADER=["Job ID","Legacy fingerprint","Company","Job title","Old match score","Old recommendation","Old German requirement","Old strengths","Old gaps","Old evaluation version","Owner decision","Archived UTC"]
VERSION="fit-v16.9.1-validated-anchors"
BASELINE_SHA="98dad7870216e6c2bc7fc2e7f5207dd4f4d9d2ae88c228c9f1ebc10cd14bf21c"
def now():return datetime.now(timezone.utc).isoformat()
def table(ss,name,headers):
    import gspread
    try:ws=ss.worksheet(name)
    except gspread.exceptions.WorksheetNotFound:
        ws=ss.add_worksheet(title=name,rows=2000,cols=len(headers))
        ws.update(range_name="A1",values=[headers],value_input_option="RAW");ws.freeze(rows=1)
    if ws.row_values(1)!=headers:raise ValueError("Unexpected "+name+" schema")
    return ws
def indexed(ws,headers):
    vals=ws.get_all_values();result={}
    for i,r in enumerate(vals[1:],2):
        row=dict(zip(headers,r+[""]*(len(headers)-len(r))))
        key=row[headers[0]]
        if key:
            if key in result:raise ValueError("Duplicate key in "+ws.title)
            result[key]=(i,row)
    return result
def batches(ws,updates):
    for i in range(0,len(updates),200):ws.batch_update(updates[i:i+200],value_input_option="RAW")
def append(ws,rows):
    for i in range(0,len(rows),100):ws.append_rows(rows[i:i+100],value_input_option="RAW",insert_data_option="INSERT_ROWS")
def related_safe(a,b):
    # Manual requests may reuse a record only on exact identity or exact
    # employer/title and complete normalized description, not title alone.
    if set(exact_keys(a))&set(exact_keys(b)):return "confirmed identity"
    x,y=ats_identity(a.get("URL")),ats_identity(b.get("URL"))
    if x and y and x[:2]==y[:2] and x[2]!=y[2]:return ""
    if name_key(a.get("Company"))==name_key(b.get("Company")) and title_key(a.get("Title"))==title_key(b.get("Title")):
        ta,tb=clean(a.get("Job description")),clean(b.get("Job description"))
        if len(ta.split())>=90 and " ".join(ta.casefold().split())==" ".join(tb.casefold().split()):return "confirmed identical full text"
    return ""
def manual_intake(ss,jobs):
    """Restore the previous intake contract, with strict identity and no guessed Germany."""
    import sheets_sync,job_filter
    mj=M.Intake(ss,sheets_sync,job_filter,related_safe)
    # Previously imported rows are for writeback, not a fresh approval.
    before={i:dict(zip(M.HEADERS,r+[""]*(len(M.HEADERS)-len(r)))) for i,r in enumerate(mj.ws.get_all_values()[1:],2)}
    requests=mj.import_pending(dict(jobs))
    fresh={}
    for jid,meta in mj.requests.items():
        row=before.get(meta["row"],{})
        if (row.get("Processing Status","").strip() in M.PENDING or (not row.get("ID") and row.get("Processing Status") in ("Needs job description","Needs details","Manual JD required","JD partially retrieved","JD access blocked"))) and meta["action"] in M.GENERATE:
            fresh[jid]=meta["row"]
    # A pasted full description must not be discarded just because its exact
    # employer posting was already discovered as a summary. Only upgrade an
    # existing incomplete record with exact posting identity and complete text.
    from deployment.v12.simple_screen import snapshot
    (_,current),(_,apps),_,(_,queue)=snapshot(ss)
    jws=ss.worksheet("Jobs");header=jws.row_values(1)
    from gspread.utils import rowcol_to_a1
    from local_scoring import score_local
    updates=[]
    # Re-read after import: fetched text and already-linked rows must be used,
    # even when Action is blank. This is data recovery, not owner approval.
    manual_rows=[dict(zip(M.HEADERS,r+[""]*(len(M.HEADERS)-len(r)))) for r in mj.ws.get_all_values()[1:]]
    manual_holds,_=RP.manual_actions(ss)
    for row in manual_rows:
        jid=row.get("ID","")
        if not jid or row.get("Action")=="Hold" or str(row.get("Processing Status","")).startswith("Closed"):continue
        app=apps.get(jid,(None,{}))[1];qe=queue.get(jid,(None,{}))[1]
        if (row.get("Action") in M.GENERATE and row.get("Processing Status") in
            ("JD recovery pending","JD partially retrieved","JD access blocked","Manual JD required","Needs job description")
            and not app and qe.get("Your decision","Pending review")=="Pending review"):
            # A previously explicit manual document request can finish after JD
            # recovery, but never override a Hold/Skip/Applied/generic decision.
            fresh[jid]=True
        if jid not in current or app or not review.recovery_open(qe,jid in manual_holds):continue
        jr,j=current[jid]
        if j.get("Application status") not in ("","Not applied",None) or health(j)["ready"]:continue
        if not (set(exact_keys(j))&set(exact_keys({"URL":row.get("Job URL","")}))):continue
        candidate={**j,"Source":"manual","Job description":row.get("Job Description","")}
        if not health(candidate)["ready"]:continue
        # A compact aggregator-derived paraphrase isn't an authoritative JD.
        # Full manual text may be assessed, but only live official sources
        # qualify for automatic generation.
        if str(j.get("Source","")).casefold()=="freehire-summary" and clean(candidate["Job description"])==clean(j.get("Job description")):continue
        changes={"Source":"manual","Job description":candidate["Job description"][:45000],"AI status":"Pending"}
        if j.get("Canonical URL")!=canonical_url(j.get("URL")):changes["Canonical URL"]=canonical_url(j.get("URL"))
        changes.update(score_local(j["Title"],j["Location"],changes["Job description"]))
        updates.extend({"range":rowcol_to_a1(jr,header.index(k)+1),"values":[[v]]} for k,v in changes.items())
    batches(jws,updates)
    ss.batch_update({"requests":[{"updateSheetProperties":{"properties":{"sheetId":mj.ws.id,"hidden":False},"fields":"hidden"}}]})
    return fresh
def recovery_keys(job):
    keys=list(exact_keys(job))
    for url in (job.get("URL",""),job.get("Canonical URL","")):
        if hosted_provider(url) and posting_id(url):keys.append(("hosted",hosted_provider(url),tenant(url),posting_id(url)))
    return keys
def recover(ss,jobs,apps,queue,limit=50):
    """Bounded public ATS backfill. Preserve PDFs, applied records and approved JDs.
    Results are persisted so a failed source is not hammered every run."""
    ws=table(ss,AUDIT,AUDIT_HEADER);old=indexed(ws,AUDIT_HEADER)
    candidates=[];ts=datetime.now(timezone.utc);manual=RP.manual_ids(ss);manual_links=RP.manual_links(ss);held,_=RP.manual_actions(ss);results={}
    for jid,(_,prev) in old.items():
        if jid in jobs:seed(prev.get("Recovery outcome",""),prev.get("Last recovery attempt UTC",""),RP.recovery_url(jobs[jid][1]) or jobs[jid][1].get("URL",""))
    for jid,(row,j) in jobs.items():
        app=apps.get(jid,(None,{}))[1];q=queue.get(jid,(None,{}))[1]
        if app.get("Application Status") not in ("","Not applied",None) or app.get("Resume URL") or app.get("Resume File ID") or j.get("Application status") not in ("","Not applied",None) or not review.recovery_open(q,jid in held):continue
        h=health(j);owner_url=manual_links.get(jid,"");
        existing_route=RP.recovery_url(j)
        if existing_route and ats_identity(existing_route) and owner_url and ats_identity(owner_url)!=ats_identity(existing_route):owner_url=""
        url=owner_url or RP.recovery_url(j) or RP.known_board_link(j,jobs);ident=ats_identity(url)
        from jd_quality import discovery_location
        geo=discovery_location(j)
        # A complete aggregator summary is not a verified employer listing.
        # Upgrade exact ATS links even if the existing description passes health.
        from deployment.v12.daily_auto import verified_source
        needs_official=bool(ident and not verified_source(j))
        if h["ready"] and not needs_official and not (ident and ident[0].startswith("lever") and h["words"]<350) and geo=="Germany":continue
        key=RP.input_hash({**j,"_manual_url":owner_url})
        prev=old.get(jid,(None,{}))[1]
        if not url:
            if not h["ready"] and prev.get("Recovery input hash")!=key:
                suggestions=RP.candidate_links(j,jobs)
                results[jid]={"Recovery input hash":key,"Last recovery attempt UTC":"","Recovery outcome":"Manual JD required: no supported official URL; supply employer posting or full JD"+("; unverified candidates (confirm exact vacancy): "+", ".join(suggestions) if suggestions else "")}
            continue
        if blocked(group(url)) or not RP.retry_due(prev,key,ts):continue
        rank=(jid not in manual,bool(prev.get("Last recovery attempt UTC")),prev.get("Last recovery attempt UTC",""),geo!="Germany",h["ready"],-float(j.get("Relevance score") or 0),jid)
        candidates.append((rank,jid,row,{**j,"_recovery_url":url,"_manual_url":owner_url},key))
    selected=fair_select(candidates,limit,priority=lambda x:x[1] in manual)
    def run(x):
        _,jid,row,j,key=x
        try:
            url=RP.recovery_url(j)
            new=fetch_exact({**j,"URL":url})
            if url!=j.get("URL"):new={**new,"URL":j["URL"],"_verified_apply_url":url}
            if not prefer_incoming(j,new) and not (ats_identity(url) and health(new)["ready"] and new["Source"]!=j.get("Source")):return jid,row,j,key,None,"official text shorter/incomplete; retained"
            return jid,row,j,key,new,"official ATS details verified by posting ID"
        except Exception as e:
            msg=type(e).__name__+": "+str(e)[:240]
            if ats_identity(RP.recovery_url(j)) and getattr(getattr(e,"response",None),"status_code",None) in (404,410):
                msg="official ATS HTTP "+str(e.response.status_code)
            return jid,row,j,key,None,msg
    edits=[]
    # Only public exact ATS GET endpoints. A bounded batch; no private data leaves the job tracker.
    with ThreadPoolExecutor(max_workers=4) as pool:
        fetched=list(pool.map(run,selected))
    if fetched:
        from deployment.v12.simple_screen import snapshot
        (_,live_jobs),(_,live_apps),_,(_,live_q)=snapshot(ss)
        header=ss.worksheet("Jobs").row_values(1)
        live_manual_links=RP.manual_links(ss);live_held,_=RP.manual_actions(ss)
        identities={}
        for other,(_,live) in live_jobs.items():
            for k in recovery_keys(live):identities.setdefault(k,set()).add(other)
            prior=old.get(other,(None,{}))[1].get("Recovery outcome","")
            if "; verified apply URL: " in prior:
                for k in recovery_keys({"URL":prior.split("; verified apply URL: ",1)[1]}):identities.setdefault(k,set()).add(other)
    for jid,row,j,key,new,msg in fetched:
        results[jid]={"Recovery input hash":key,"Last recovery attempt UTC":now(),"Recovery outcome":msg}
        if not new and RP.kind(msg)=="Vacancy closed (official source)":
            if jid in live_jobs and live_jobs[jid][0]==row and RP.input_hash({**live_jobs[jid][1],"_manual_url":live_manual_links.get(jid,"")})==key and not live_apps.get(jid,(None,{}))[1] and review.recovery_open(live_q.get(jid,(None,{}))[1],jid in live_held):
                from gspread.utils import rowcol_to_a1
                edits.append({"range":rowcol_to_a1(row,header.index("Status")+1),"values":[["Vacancy closed (official source)"]]})
        if new:
            # A JD update is an atomic per-row batch and only touches exact identity.
            # Revalidate live job, application and approval before any write.
            if jid not in live_jobs or live_jobs[jid][0]!=row or (j.get("_manual_url","") and live_manual_links.get(jid,"")!=j["_manual_url"]) or any(live_jobs[jid][1].get(k,"")!=j.get(k,"") for k in ("URL","Canonical URL","Job description","Source","Location")) or live_apps.get(jid,(None,{}))[1] or live_jobs[jid][1].get("Application status") not in ("","Not applied",None) or not review.recovery_open(live_q.get(jid,(None,{}))[1],jid in live_held):
                results[jid]["Recovery outcome"]="live state changed; retained";continue
            official=new.get("_verified_apply_url","")
            if official:
                keys=recovery_keys({"URL":official})
                if any(identities.get(k,set())-{jid} for k in keys):
                    results[jid]["Recovery outcome"]="official vacancy already tracked; duplicate review required";continue
                for k in keys:identities.setdefault(k,set()).add(jid)
            from local_scoring import score_local
            d=score_local(new["Title"],new["Location"],new["Job description"])
            from gspread.utils import rowcol_to_a1
            changes={k:new[k] for k in ("Source","Location","Job description") if new[k]!=j.get(k)}
            changes.update(d);changes["AI status"]="Pending"
            if j.get("Status")=="Vacancy closed (official source)":changes["Status"]="New"
            # Exact official recovery proves the posting was seen now. Preserve
            # original listing URL, but retain the verified canonical apply URL.
            changes["Last seen UTC"]=now()
            if official:changes["Canonical URL"]=canonical_url(official)
            edits.extend({"range":rowcol_to_a1(row,header.index(k)+1),"values":[[v]]} for k,v in changes.items())
            results[jid]["Recovery outcome"]="upgraded official JD/location" if any(k in changes for k in ("Source","Location","Job description")) else "official source checked; unchanged"
            if official:results[jid]["Recovery outcome"]+="; verified apply URL: "+official
            results[jid]["Recovery input hash"]=RP.input_hash({**j,**changes})
    if edits:batches(ss.worksheet("Jobs"),edits)
    print("JD recovery attempted",len(selected),"outcomes",dict(Counter(x["Recovery outcome"].split(":")[0] for x in results.values())),flush=True)
    return results
def archive_legacy(ss,q):
    ws=table(ss,LEGACY,LEGACY_HEADER);rows=ws.get_all_values()
    seen={(r[0],r[1]) for r in rows[1:] if len(r)>1}
    new=[]
    for jid,(_,e) in q.items():
        fp=e.get("Evaluation fingerprint","")
        if (jid,fp) in seen or str(e.get("Evaluation version","")).startswith((VERSION,review.WAIT_PREFIX)) or e.get("Evaluation version") in ("Fit not assessed",review.CLAUDE_VERSION) or not any(e.get(k) not in ("",None) for k in ("Match score","AI recommendation")):continue
        new.append([jid,fp,e.get("Company",""),e.get("Job title",""),e.get("Match score",""),e.get("AI recommendation",""),e.get("German requirement",""),e.get("Key strengths / reasoning",""),e.get("Gaps and blockers",""),e.get("Evaluation version",""),e.get("Your decision",""),now()])
    append(ws,new)
    print("Preserved legacy evaluation records:",len(new),flush=True)
def sync_audit(ss,jobs,statuses,q,recovery=None):
    ws=table(ss,AUDIT,AUDIT_HEADER);old=indexed(ws,AUDIT_HEADER);updates=[];new=[];recovery=recovery or {}
    for jid,(_,j) in jobs.items():
        h=health(j);prev=old.get(jid,(None,{}))[1];meta={**prev,**recovery.get(jid,{})}
        recovery_state=("Vacancy closed (official source)" if j.get("Status")=="Vacancy closed (official source)" else ("JD complete (manual; source unverified)" if j.get("Source")=="manual" else "JD complete") if h["ready"] else RP.kind(meta.get("Recovery outcome","")) if meta.get("Recovery outcome") else "JD recovery pending" if RP.recovery_url(j) else "Manual JD required")
        vals=[jid,j.get("Company",""),j.get("Title",""),j.get("Location",""),j.get("Source",""),h["words"],recovery_state+": "+h["reason"],statuses[jid],q.get(jid,("",{}))[0],(meta.get("Recovery outcome","").split("; verified apply URL: ",1)[1] if "; verified apply URL: " in meta.get("Recovery outcome","") else j.get("URL","")),meta.get("Recovery input hash",""),meta.get("Last recovery attempt UTC",""),meta.get("Recovery outcome","") or ("official ATS recovery available" if not h["ready"] and (ats_identity(j.get("URL")) or hosted_provider(j.get("URL")) or aggregator_supported(j.get("URL"))) else "official employer link/full JD needed" if not h["ready"] else ""),j.get("Relevance score","")]
        if jid in old:
            row=old[jid][0]
            if any(str(prev.get(k,""))!=str(v) for k,v in zip(AUDIT_HEADER,vals)):updates.append({"range":f"A{row}:N{row}","values":[vals]})
        else:new.append(vals)
    batches(ws,updates);append(ws,new)
def fit_rows(ss):
    return indexed(table(ss,FIT,FIT_HEADER),FIT_HEADER)
def fit_display(job,entry,label,rec):
    from deployment.v12.simple_screen import eligible,fingerprint,mandatory_german,MANUAL_PREFIX
    if label.startswith(MANUAL_PREFIX):
        return ["","Manual review — generic resume possible","Unverified","Open original posting and independently check role, location and requirements","Incomplete or unverified JD. No automated fit score or tailored generation."],"Fit not assessed"
    if not eligible(label):
        return ["","Review hold","Blocked" if mandatory_german(job.get("Job description")) else "Check eligibility","",label],"Fit not assessed"
    from deployment.v12.daily_auto import KB_HASH
    if rec and rec.get("Evaluation fingerprint")==fingerprint(job) and rec.get("Evaluator version")==VERSION and rec.get("Knowledge version")==KB_HASH and rec.get("Generic baseline hash")==BASELINE_SHA:
        return [rec.get("Professional fit",""),rec.get("Recommendation",""),"No advanced German detected",rec.get("Strengths",""),rec.get("Gaps / eligibility","")],VERSION
    from deployment.v12.v16 import focus
    topics=" | ".join(label+" ["+", ".join(ids)+"]" for _,label,ids in focus(job))
    return ["","Needs fit assessment","No advanced German detected","Evidence leads only: "+(topics or "No direct topic hit"),"Full assessment pending. Planning estimate USD 0.40 per resume"],"Fit not assessed"
def sync_manual(ss,jobs,apps,q,statuses):
    audit=indexed(table(ss,AUDIT,AUDIT_HEADER),AUDIT_HEADER)
    ws=ss.worksheet(M.TAB);vals=ws.get_all_values();edits=[]
    for i,r in enumerate(vals[1:],2):
        e=dict(zip(M.HEADERS,r+[""]*(len(M.HEADERS)-len(r))));jid=e.get("ID","")
        if not jid or jid not in jobs or e.get("Action")=="Hold":continue
        job=jobs[jid][1];app=apps.get(jid,(None,{}))[1];entry=q.get(jid,(None,{}))[1]
        # Do not overwrite old closed/explicit skipped rows with unrelated live status.
        if str(e.get("Processing Status","")).startswith("Closed"):continue
        pdf=app.get("Resume URL") or entry.get("Resume PDF") or e.get("Resume Link","")
        state="Resume ready" if pdf else (entry.get("Migration / processing status") or statuses[jid])
        if not pdf and (state.startswith(("Needs JD:","Manual listing review:"))):
            meta=audit.get(jid,(None,{}))[1]; state=RP.kind(meta.get("Recovery outcome","")) if meta.get("Recovery outcome") else "JD recovery pending" if RP.recovery_url(job) else "Manual JD required"
        score=entry.get("Match score","") if str(entry.get("Evaluation version","")).startswith((VERSION,review.CLAUDE_VERSION)) else ""
        rec=entry.get("AI recommendation","") if entry else ""
        desired={"Processing Status":state,"Professional Fit Score":score,"Recommendation":rec,"Resume Link":pdf}
        # Write recovered full descriptions back to the Manual Jobs tab.
        # Never overwrite an owner's longer, already complete description.
        if set(exact_keys(job))&set(exact_keys({"URL":e.get("Job URL","")})):
            old=health({"Source":"manual","Job description":e.get("Job Description","")})
            new=health(job)
            if new["ready"] and (not old["ready"] or new["words"]>old["words"]*1.25):
                desired["Job Description"]=job.get("Job description","")[:45000]
        for k,v in desired.items():
            if str(e.get(k,""))!=str(v):edits.append({"range":f"{chr(64+M.COL[k])}{i}","values":[[v]]})
    batches(ws,edits)

