"""V11.4 orchestration overlay; pinned AI engines remain unchanged."""
import json, re, hashlib, os, tempfile, sys
from pathlib import Path
from urllib.parse import urlsplit
import run_release as r
import pipeline as p
from ai.knowledge_retrieval import Knowledge
import requirement_engine as req

DOCUMENTS_ROOT="YOUR_DRIVE_FOLDER_ID_3"
FOLDER_NAME="Generated_Resumes"
VERSION="11.5.0"
EXTRA=["Evaluation version","Resume version","Migration / processing status","Evaluation fingerprint","Legacy resume PDF"]
HEADERS=["Date discovered","Company","Job title","Location","Match score","AI recommendation","German requirement","Key strengths / reasoning","Gaps and blockers","View job description","Apply link","Your decision","Resume generation status","Resume PDF","Job ID"]
# Shared with discovery; preserve query-based vacancy identifiers.
def related(a,b):
    from vacancy_identity import related as compare
    return compare(a,b)
def guard(job,jobs,apps):
    jid=job["Job ID"]
    if not eligible_for_match(job,apps.get(jid,(None,{}))[1]): return "Application already active, excluded or missing JD"
    for other,(_,row) in jobs.items():
        if other==jid: continue
        relation=related(job,row)
        if relation: return "duplicate review required: "+relation
    return ""
def eligible_for_match(job,app):
    # Existing PDFs are not an application status. They may be reevaluated,
    # but their references cannot be replaced without a separate user decision.
    return bool(job and str(job.get("Job description","")).strip()
                and job.get("Application status")=="Not applied"
                and str(job.get("Priority","")).lower()!="excluded"
                and (not app or app.get("Application Status")=="Not applied"))
def has_pdf(app):
    return bool(app.get("Resume File ID") or app.get("Resume URL"))
def auto(rec):
    try: score=float(rec.get("Match Score",0)); flags=json.loads(rec.get("Mandatory Blockers") or "null")
    except (ValueError,TypeError): return False
    return score>=85 and rec.get("Recommendation")=="Apply" and flags==[]
def queue(ss):
    ws=ss.worksheet("Review Queue")
    r.check(ws.row_values(1)==HEADERS+EXTRA,"Review Queue schema mismatch")
    return ws,r.unique(ws.get_all_records())
def sync_queue(ss):
    ws=ss.worksheet("Review Queue")
    header=ws.row_values(1)
    if header==HEADERS:
        if ws.col_count<len(HEADERS+EXTRA): ws.add_cols(len(HEADERS+EXTRA)-ws.col_count)
        ws.update(range_name="P1:T1",values=[EXTRA],value_input_option="RAW")
    ws,existing=queue(ss)
    _,records=r.sheet_rows(ss,"AI Results",r.AI)
    # Use the native Sheets request, not the gspread enum-dependent helper.
    # This also repairs validation on rows written before an interrupted run.
    ss.batch_update({"requests":[{"setDataValidation":{
        "range":{"sheetId":ws.id,"startRowIndex":1,"startColumnIndex":11,"endColumnIndex":12},
        "rule":{"condition":{"type":"ONE_OF_LIST","values":[{"userEnteredValue":v} for v in ("Pending review","Generate resume","Regenerate legacy","Hold","Skip")]},
                "strict":True,"showCustomUi":True}
    }}]})
    missing=[jid for jid in records if jid not in existing]
    if not missing:return
    row=len(ws.get_all_values())+1
    end=row+len(missing)-1
    if end>ws.row_count:ws.add_rows(max(500,end-ws.row_count))
    batch=[]
    for jid in missing:
        def lookup(source,key): return f'=IF($O{row}="","",IFNA(XLOOKUP($O{row},{key},{source}),""))'
        j=lambda col:lookup("Jobs!"+col+":"+col,"Jobs!R:R")
        a=lambda col:lookup("'AI Results'!"+col+":"+col,"'AI Results'!A:A")
        b=lambda col:lookup("Applications!"+col+":"+col,"Applications!A:A")
        values=[j("H"),a("B"),a("C"),j("D"),a("D"),a("E"),a("F"),a("H"),a("G"),f'=IFNA(HYPERLINK("#gid=198497974&range=Q"&MATCH($O{row},Jobs!R:R,0),"Job description"),"")',j("E"),"Pending review",b("M"),b("I"),jid]
        batch.append(values);row+=1
    ws.update(range_name=f"A{end-len(batch)+1}:O{end}",values=batch,value_input_option="USER_ENTERED")

def flat_publish(project,job,result,store,allow_legacy=False):
    from documents.drive_storage import connect_drive,escape_query
    from documents.application_tracker import register_resume
    from googleapiclient.http import MediaFileUpload
    ss,current=p.get_sheet_job(project,job["Job ID"])
    r.check(p.ac.digest(p.job_identity(current))==result["job_hash"],"Job changed")
    (_,jobs),(_,apps),(_,records),(_,q)=snapshot(ss)
    r.check(not guard(current,jobs,apps),"Duplicate or existing application")
    r.check(q[job["Job ID"]][1]["Your decision"] not in ("Hold","Skip"),"Decision changed")
    jid=job["Job ID"]
    app=apps.get(jid,(None,{}))[1]
    decision=q[jid][1]["Your decision"]
    r.check(app.get("Approval Status")==p.APPROVAL and app.get("Application Status")=="Not applied","Approval or application status changed")
    if has_pdf(app):
        r.check(allow_legacy and decision=="Regenerate legacy" and q[jid][1].get("Resume version")=="Legacy / unverified","Existing PDF protected")
        r.check(bool(app.get("Resume File ID") and app.get("Resume URL")),"Incomplete legacy PDF reference")
        archive(store,"application",app)
    else:
        p.require_approval(ss.worksheet("Applications").get_all_records(),jid)
    path=Path(result["pdf"])
    r.check(result["status"]=="density_validated" and hashlib.sha256(path.read_bytes()).hexdigest()==result["pdf_sha256"],"Invalid PDF")
    drive=connect_drive()
    def verify_private_folder(fid,expected_name):
        folder=drive.files().get(fileId=fid,fields="id,name,mimeType,trashed,capabilities(canAddChildren)").execute()
        r.check(folder["name"]==expected_name and folder["mimeType"]=="application/vnd.google-apps.folder" and not folder.get("trashed") and folder["capabilities"]["canAddChildren"],"Target folder inaccessible")
        perms=drive.permissions().list(fileId=fid,fields="nextPageToken,permissions(type,role)").execute()
        r.check(perms.get("permissions") and not perms.get("nextPageToken") and all(x["type"]=="user" and x["role"]=="owner" for x in perms["permissions"]),"Folder not owner-only")
    # Retain the runner-created folder ID after moving it to Job_Automation.
    # No name-based fallback or creation of another folder.
    folder_id="YOUR_RESUME_PDF_FOLDER_ID"
    verify_private_folder(folder_id,FOLDER_NAME)
    location=drive.files().get(fileId=folder_id,fields="parents").execute()
    r.check(location.get("parents")==["YOUR_DRIVE_FOLDER_ID_2"],"Generated_Resumes must be under Job_Automation")
    print("Resume folder: https://drive.google.com/drive/folders/"+folder_id)
    jid=job["Job ID"]
    def safe(x):return re.sub(r"[^A-Za-z0-9]+","_",str(x)).strip("_")
    stem=("Candidate_"+safe(job["Company"])+"_"+safe(job["Title"]))[:180]
    def find(query):
        res=drive.files().list(q=f"'{folder_id}' in parents and trashed = false and "+query,fields="nextPageToken,files(id,name,webViewLink,appProperties,md5Checksum)",pageSize=100).execute()
        r.check(not res.get("nextPageToken"),"Ambiguous Drive listing")
        return res.get("files",[])
    matches=find("appProperties has { key='job_id' and value='"+escape_query(jid)+"' }")
    r.check(len(matches)<=1,"Duplicate published PDFs")
    pdf_md5=hashlib.md5(path.read_bytes()).hexdigest()
    publication_identity={"job_id":jid,"job_hash":result["job_hash"],"knowledge_version":result["knowledge_version"],"engine_hash":result["engine_hash"]}
    if matches:
        item=matches[0]
        props=item.get("appProperties",{})
        # Rendering a second time can change PDF metadata/bytes. Recover an
        # interrupted publish only when the stored document has the same inputs
        # and its Drive checksum agrees with its upload-time checksum.
        r.check(all(props.get(k)==v for k,v in publication_identity.items()) and props.get("pdf_md5") and item.get("md5Checksum")==props["pdf_md5"],"Existing PDF differs or lacks verified provenance; manual reconciliation")
    else:
        name=stem+".pdf"
        if find("name = '"+escape_query(name)+"'"):name=stem+"_"+jid[:8]+".pdf"
        r.check(not find("name = '"+escape_query(name)+"'"),"Filename collision")
        item=drive.files().create(body={"name":name,"parents":[folder_id],"appProperties":{**publication_identity,"pdf_md5":pdf_md5}},media_body=MediaFileUpload(str(path),mimetype="application/pdf"),fields="id,name,webViewLink,md5Checksum").execute()
        r.check(item.get("md5Checksum")==pdf_md5,"Upload checksum mismatch")
    item["url"]=item.get("webViewLink") or f"https://drive.google.com/file/d/{item['id']}/view"
    item["folder_url"]="https://drive.google.com/drive/folders/"+folder_id
    # Re-read again immediately before changing the sheet reference.
    (_,live_jobs),(_,live_apps),(_,live_records),(_,live_q)=snapshot(ss)
    live=live_apps.get(jid,(None,{}))[1]
    r.check(p.ac.digest(p.job_identity(live_jobs[jid][1]))==result["job_hash"] and not guard(live_jobs[jid][1],live_jobs,live_apps),"Job changed during upload")
    r.check(live_q[jid][1]["Your decision"]==decision and live.get("Approval Status")==p.APPROVAL and live.get("Application Status")=="Not applied","Approval changed during upload")
    r.check(live.get("Resume File ID")==app.get("Resume File ID") and live.get("Resume URL")==app.get("Resume URL"),"Resume reference changed during upload")
    if has_pdf(app) and allow_legacy:
        meta(ss,jid,{"Legacy resume PDF":app["Resume URL"]})
    register_resume(jid,item,result.get("score",""))
    _,readback=r.sheet_rows(ss,"Applications",r.APPS)
    r.check(readback[jid][1].get("Resume File ID")==item["id"] and readback[jid][1].get("Resume URL")==item["url"],"Publishing readback failed")
    meta(ss,jid,{"Resume version":VERSION,"Migration / processing status":"V11 resume ready"})
    print("Published and verified resume for job "+jid,flush=True)
    return {"status":"published_for_manual_review","resume_url":item["url"]}

def archive(store,kind,row):
    if not row:return
    data=r.ac.canonical(row)
    key="archive-"+kind+"-"+r.ac.digest(row)+".json"
    if store.get(key) is None:store.put(key,data)
    r.check(store.get(key)==data,"Migration archive readback failed")

def meta(ss,jid,updates):
    ws,rows=queue(ss)
    row=rows[jid][0]
    changes=[{"range":f"{chr(80+EXTRA.index(k))}{row}","values":[[v]]} for k,v in updates.items()]
    if changes:ws.batch_update(changes,value_input_option="RAW")

def fresh(rec,job,kb):
    if rec.get("Input Hash")!=r.fingerprint(job,kb):return False
    if rec.get("Processing Status") not in ("Manual review","Skipped","Resume ready","Budget Deferred"):return False
    try:
        data=json.loads(rec.get("Match JSON") or "{}")
        return (rec.get("Recommendation") in ("Apply","Review","Skip") and
                data.get("recommendation")==rec["Recommendation"] and
                float(data["score"])==float(rec["Match Score"]) and
                isinstance(data.get("review_flags"),list))
    except (ValueError,TypeError,KeyError):return False

def german_blocked(rec):
    try:
        flags=json.loads(rec.get("Mandatory Blockers") or "null")
        return not isinstance(flags,list) or any(not isinstance(f,dict) or f.get("type")=="german_above_b1_manual_review" for f in flags)
    except (ValueError,TypeError):return True

def refresh_versions(ss,kb):
    (_,jobs),(_,apps),(_,records),(ws,rows)=snapshot(ss)
    edits=[]
    for jid,(i,q) in rows.items():
        app=apps.get(jid,(None,{}))[1];rec=records.get(jid,(None,{}))[1]
        current=jid in jobs and fresh(rec,jobs[jid][1],kb)
        ev=VERSION if current else "Legacy / stale" if rec else "Not evaluated"
        rv=q.get("Resume version","")
        if has_pdf(app) and not rv:rv="Legacy / unverified"
        if not has_pdf(app):rv=""
        # A previous V11 evaluation fingerprint remains until a fresh match succeeds.
        fp=rec.get("Input Hash","") if current else q.get("Evaluation fingerprint","")
        if [ev,rv,fp]!=[q.get("Evaluation version",""),q.get("Resume version",""),q.get("Evaluation fingerprint","")]:
            edits.extend([{"range":f"P{i}:Q{i}","values":[[ev,rv]]},{"range":f"S{i}","values":[[fp]]}])
    if edits:ws.batch_update(edits,value_input_option="RAW")

def priority(job):
    try:score=float(job.get("Relevance score",0))
    except (ValueError,TypeError):score=0
    return (str(job.get("Priority","")).lower()=="high",score,str(job.get("Last seen UTC","")))

def install_sheets_throttle():
    """Cover every Sheets connection, including those opened by pinned engines.
    Pace actual HTTP requests, not just outer orchestration calls. Never retry
    ambiguous writes after network/5xx errors; 429 means quota rejection.
    """
    import time
    import random
    import threading
    from gspread.http_client import HTTPClient
    from gspread.exceptions import APIError
    original=HTTPClient.request
    lock=threading.Lock()
    last=[0.0]
    global SHEETS_METRICS
    SHEETS_METRICS={"requests":0,"quota_retries":0}
    def request(self,method,endpoint,*args,**kwargs):
        for attempt in range(6):
            with lock:
                delay=max(0.0,last[0]+1.5-time.monotonic())
                if delay:time.sleep(delay)
                last[0]=time.monotonic()
            SHEETS_METRICS["requests"]+=1
            try:return original(self,method,endpoint,*args,**kwargs)
            except APIError as exc:
                if getattr(exc.response,"status_code",None)!=429 or attempt==5:raise
                try:retry_after=float(exc.response.headers.get("Retry-After",0))
                except (ValueError,TypeError):retry_after=0
                delay=max(retry_after, min(65, 15*2**attempt))+random.uniform(0,1)
                SHEETS_METRICS["quota_retries"]+=1
                print("Sheets quota backoff; retry",attempt+1,flush=True)
                time.sleep(delay)
    HTTPClient.request=request

def install_snapshot_reader(ss):
    """Reuse sheet metadata and batch read the four live tables.
    No persistent or cross-stage value cache: each snapshot is a fresh read.
    Pinned engine reads still use the rate-limited HTTP client.
    """
    global SHEETS
    SHEETS={w.title:w for w in ss.worksheets()}

def snapshot(ss):
    names=("Jobs","Applications","AI Results","Review Queue")
    ranges=["'"+name+"'!A:"+end for name,end in zip(names,("W","U","N","T"))]
    response=ss.values_batch_get(ranges,params={"valueRenderOption":"UNFORMATTED_VALUE"})
    tables=[]
    for name,expected,block in zip(names,(r.JOBS,r.APPS,r.AI,HEADERS+EXTRA),response["valueRanges"]):
        values=block.get("values",[])
        r.check(bool(values) and all(k in values[0] for k in expected),"Sheet schema mismatch: "+name)
        header=values[0]
        records=[dict(zip(header,row+[""]*(len(header)-len(row)))) for row in values[1:]]
        tables.append((SHEETS[name],r.unique(records)))
    return tables

def main():
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--mode",choices=["approved","queue"],default="approved")
    args=ap.parse_args()
    project=Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root=Path(os.environ["RUNNER_TEMP"])/"v11-private"
    kb=Knowledge(root/"knowledge");index=req.load_index(kb,root/"index")
    sys.path.insert(0,str(project))
    from sheets_sync import connect
    install_sheets_throttle()
    ss=connect();sync_queue(ss);install_snapshot_reader(ss);refresh_versions(ss,kb)
    store=p.private_store(project)
    client=r.ac.make_client(store,daily_usd=.33,monthly_usd=10,rpm=30,max_requests=12,namespace="v11")
    out=root/"output";out.mkdir(exist_ok=True)
    (_,jobs),(_,apps),(_,records),(_,q)=snapshot(ss)
    manual=[jid for jid in jobs if q.get(jid,(None,{}))[1].get("Your decision") in ("Generate resume","Regenerate legacy")]
    from local_scoring import score_local
    from geography import location_fit,GERMANY,MARKER
    rank={}
    for jid,(_,job) in jobs.items():
        if jid in manual or args.mode!="queue":continue
        app=apps.get(jid,(None,{}))[1];rec=records.get(jid,(None,{}))[1];entry=q.get(jid,(None,{}))[1]
        if entry.get("Your decision") in ("Hold","Skip") or app.get("Approval Status") in ("Hold","Skip"):continue
        if not eligible_for_match(job,app) or has_pdf(app):continue
        if fresh(rec,job,kb):
            if not auto(rec):continue
            if location_fit(job.get("Location"),job.get("Job description",""))!=GERMANY:continue
            if MARKER in str(job.get("Language evidence","")) or "Remote employment eligibility for Germany unverified" in str(job.get("Language evidence","")):continue
        if guard(job,jobs,apps):continue
        local=score_local(job.get("Title"),job.get("Location"),job.get("Job description"))
        rank[jid]=(local["Priority"]=="High",local["Relevance score"],"berlin" in str(job.get("Location","")).lower(),str(job.get("First seen UTC","")))
    others=sorted(rank,key=rank.get,reverse=True)
    print("Initial snapshot: total jobs",len(jobs),"eligible nonmanual candidates",len(others),"excluded before repeated reads",len(jobs)-len(others)-len(manual),flush=True)
    ids=manual+(others if args.mode=="queue" else [])
    processed=0;generated=0;matched=0
    print("Queue candidates:",len(ids),"manual selections:",len(manual),flush=True)
    for jid in ids:
        if generated>=1 or matched>=2:break
        (_,jobs),(_,apps),(_,records),(_,q)=snapshot(ss)
        job=jobs.get(jid,(None,{}))[1];app=apps.get(jid,(None,{}))[1];rec=records.get(jid,(None,{}))[1];entry=q.get(jid,(None,{}))[1]
        decision=entry.get("Your decision","Pending review")
        if not job or decision in ("Hold","Skip") or app.get("Approval Status") in ("Hold","Skip"):continue
        if args.mode=="approved" and decision not in ("Generate resume","Regenerate legacy"):continue
        # An existing resume with missing provenance is preserved unless the user
        # specifically selects Regenerate legacy. Normal Generate never replaces it.
        legacy=has_pdf(app) and entry.get("Resume version")=="Legacy / unverified"
        regenerate=legacy and decision=="Regenerate legacy"
        if has_pdf(app) and not regenerate and (args.mode=="approved" or fresh(rec,job,kb)):
            print("Skip existing resume:",jid,flush=True);continue
        reason=guard(job,jobs,apps)
        if reason:
            if entry:meta(ss,jid,{"Migration / processing status":reason})
            print("Skip:",jid,reason,flush=True);continue
        current=fresh(rec,job,kb)
        if current and decision=="Pending review" and not auto(rec):continue
        if not current:
            old_fp=entry.get("Evaluation fingerprint","")
            archive(store,"evaluation",rec)
            result=r.run_one(ss,job,kb,root/"knowledge",index,store,client,project,out,"match")
            processed+=1;matched+=1
            sync_queue(ss);refresh_versions(ss,kb)
            if result["status"]=="budget_or_request_deferred":break
            if result["status"]!="awaiting_manual_approval":
                meta(ss,jid,{"Migration / processing status":"Evaluation requires review"});continue
            _,records=r.sheet_rows(ss,"AI Results",r.AI)
            rec=records[jid][1]
            r.check(fresh(rec,job,kb),"Fresh evaluation readback failed")
            # A stale V11 approval or newly surfaced substantive flags needs
            # another human decision. A legacy Generate request can continue
            # immediately only for a fresh match with no unresolved flags.
            if decision in ("Generate resume","Regenerate legacy") and (old_fp and old_fp!=rec["Input Hash"] or result.get("review_flags")):
                ws,live=queue(ss)
                if live[jid][1]["Your decision"]==decision:ws.update_cell(live[jid][0],12,"Pending review")
                meta(ss,jid,{"Migration / processing status":"Fresh match needs renewed approval"})
                continue
        (_,jobs),(_,apps),(_,records),(_,q)=snapshot(ss)
        decision=q[jid][1]["Your decision"]
        if decision in ("Hold","Skip"):continue
        app=apps.get(jid,(None,{}))[1]
        regenerate=has_pdf(app) and q[jid][1].get("Resume version")=="Legacy / unverified" and decision=="Regenerate legacy"
        if has_pdf(app) and not regenerate:continue
        if not r.approval_current(rec,job,kb) or german_blocked(rec):
            meta(ss,jid,{"Migration / processing status":"Manual review / eligibility blocker"});continue
        approved=decision in ("Generate resume","Regenerate legacy")
        from geography import location_fit, MARKER, GERMANY
        automatic=(args.mode=="queue" and decision=="Pending review" and auto(rec)
                   and location_fit(job.get("Location"),job.get("Job description",""))==GERMANY
                   and MARKER not in str(job.get("Language evidence",""))
                   and "Remote employment eligibility for Germany unverified" not in str(job.get("Language evidence","")))
        if not (approved or automatic):
            meta(ss,jid,{"Migration / processing status":"Awaiting review"});continue
        r.ensure_queue_row(ss,job,{"status":"awaiting_manual_approval","recommendation":rec["Recommendation"],"score":rec["Match Score"]})
        aws,apps=r.sheet_rows(ss,"Applications",r.APPS)
        app=apps[jid][1]
        r.check(eligible_for_match(job,app) and app.get("Approval Status") not in ("Hold","Skip"),"Application decision changed")
        aws.update_cell(apps[jid][0],15,p.APPROVAL)
        if regenerate:
            # The pinned approval wrapper intentionally refuses existing PDFs.
            # For explicitly requested legacy replacement, preserve the original
            # file and archive the complete old record; change links only after upload.
            work=Path(tempfile.mkdtemp(prefix="v115_",dir=out))
            result=p.Pipeline(kb,root/"knowledge",index,store,client,work,project).run(job,approved=True)
            if result["status"]=="density_validated":
                result["publication"]=flat_publish(project,job,result,store,allow_legacy=True)
            r.update_ai(ss,job,kb,result,work)
        else:
            p.publish=lambda project,job,result:flat_publish(project,job,result,store)
            result=r.run_one(ss,job,kb,root/"knowledge",index,store,client,project,out,"approved")
        processed+=1
        if result.get("publication",{}).get("status")=="published_for_manual_review":
            generated+=1
            meta(ss,jid,{"Resume version":VERSION,"Migration / processing status":"V11 resume ready"})
        else:
            meta(ss,jid,{"Migration / processing status":result["status"]})
        if result["status"]=="budget_or_request_deferred":break
    sync_queue(ss);refresh_versions(ss,kb)
    print(json.dumps({"processed":processed,"matches":matched,"published":generated,"usage":client.summary(),"sheets":SHEETS_METRICS,"automatic_applications":0}),flush=True)
if __name__=="__main__":main()
