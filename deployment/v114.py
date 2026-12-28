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
HEADERS=["Date discovered","Company","Job title","Location","Match score","AI recommendation","German requirement","Key strengths / reasoning","Gaps and blockers","View job description","Apply link","Your decision","Resume generation status","Resume PDF","Job ID"]
def norm(x): return re.sub(r"[^a-z0-9]+"," ",str(x).casefold()).strip()
def urlkey(j):
    u=urlsplit(str(j.get("Canonical URL") or j.get("URL") or ""))
    return (u.netloc.lower(),u.path.rstrip("/")) if u.netloc and u.path else None
def related(a,b):
    if urlkey(a) and urlkey(a)==urlkey(b): return "exact URL"
    if all(norm(a.get(k)) and norm(a.get(k))==norm(b.get(k)) for k in ("Company","Title","Location")): return "possible duplicate"
    return ""
def guard(job,jobs,apps):
    jid=job["Job ID"]
    if not r.eligible(job,apps.get(jid,(None,{}))[1]): return "existing resume or application ineligible"
    for other,(_,row) in jobs.items():
        if other==jid: continue
        relation=related(job,row)
        if relation: return "duplicate review required: "+relation
    return ""
def auto(rec):
    try: score=float(rec.get("Match Score",0)); flags=json.loads(rec.get("Mandatory Blockers") or "[]")
    except (ValueError,TypeError): return False
    return score>=85 and rec.get("Recommendation")=="Apply" and flags==[]
def queue(ss):
    ws=ss.worksheet("Review Queue")
    r.check(ws.row_values(1)==HEADERS,"Review Queue schema mismatch")
    return ws,r.unique(ws.get_all_records())
def sync_queue(ss):
    ws,existing=queue(ss)
    _,records=r.sheet_rows(ss,"AI Results",r.AI)
    # Use the native Sheets request, not the gspread enum-dependent helper.
    # This also repairs validation on rows written before an interrupted run.
    ss.batch_update({"requests":[{"setDataValidation":{
        "range":{"sheetId":ws.id,"startRowIndex":1,"startColumnIndex":11,"endColumnIndex":12},
        "rule":{"condition":{"type":"ONE_OF_LIST","values":[{"userEnteredValue":v} for v in ("Pending review","Generate resume","Hold","Skip")]},
                "strict":True,"showCustomUi":True}
    }}]})
    for jid in records:
        if jid in existing: continue
        row=len(ws.col_values(15))+1
        if row>ws.row_count: ws.add_rows(500)
        def lookup(source,key): return f'=IF($O{row}="","",IFNA(XLOOKUP($O{row},{key},{source}),""))'
        j=lambda col:lookup("Jobs!"+col+":"+col,"Jobs!R:R")
        a=lambda col:lookup("'AI Results'!"+col+":"+col,"'AI Results'!A:A")
        b=lambda col:lookup("Applications!"+col+":"+col,"Applications!A:A")
        values=[j("H"),a("B"),a("C"),j("D"),a("D"),a("E"),a("F"),a("H"),a("G"),f'=IFNA(HYPERLINK("#gid=198497974&range=Q"&MATCH($O{row},Jobs!R:R,0),"Job description"),"")',j("E"),"Pending review",b("M"),b("I"),jid]
        ws.update(range_name=f"A{row}:O{row}",values=[values],value_input_option="USER_ENTERED")
def flat_publish(project,job,result):
    from documents.drive_storage import connect_drive,escape_query
    from documents.application_tracker import register_resume
    from googleapiclient.http import MediaFileUpload
    ss,current=p.get_sheet_job(project,job["Job ID"])
    r.check(p.ac.digest(p.job_identity(current))==result["job_hash"],"Job changed")
    _,jobs=r.sheet_rows(ss,"Jobs",r.JOBS);_,apps=r.sheet_rows(ss,"Applications",r.APPS)
    r.check(not guard(current,jobs,apps),"Duplicate or existing application")
    _,q=queue(ss)
    r.check(q[job["Job ID"]][1]["Your decision"] not in ("Hold","Skip"),"Decision changed")
    p.require_approval(ss.worksheet("Applications").get_all_records(),job["Job ID"])
    path=Path(result["pdf"])
    r.check(result["status"]=="density_validated" and hashlib.sha256(path.read_bytes()).hexdigest()==result["pdf_sha256"],"Invalid PDF")
    drive=connect_drive()
    from documents.drive_storage import get_or_create_folder
    def verify_private_folder(fid,expected_name):
        folder=drive.files().get(fileId=fid,fields="id,name,mimeType,trashed,capabilities(canAddChildren)").execute()
        r.check(folder["name"]==expected_name and folder["mimeType"]=="application/vnd.google-apps.folder" and not folder.get("trashed") and folder["capabilities"]["canAddChildren"],"Target folder inaccessible")
        perms=drive.permissions().list(fileId=fid,fields="nextPageToken,permissions(type,role)").execute()
        r.check(perms.get("permissions") and not perms.get("nextPageToken") and all(x["type"]=="user" and x["role"]=="owner" for x in perms["permissions"]),"Folder not owner-only")
    # Use the existing application-created Documents root. drive.file cannot
    # access a folder created through an unrelated OAuth client.
    verify_private_folder(DOCUMENTS_ROOT,"Job_Automation_Documents")
    folder_id=get_or_create_folder(drive,FOLDER_NAME,DOCUMENTS_ROOT)
    verify_private_folder(folder_id,FOLDER_NAME)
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
    register_resume(jid,item,result.get("score",""))
    return {"status":"published_for_manual_review","resume_url":item["url"]}
def main():
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--mode",choices=["canary","queue"],default="canary")
    args=ap.parse_args()
    project=Path(os.environ["GITHUB_WORKSPACE"]);root=Path(os.environ["RUNNER_TEMP"])/"v11-private"
    kb=Knowledge(root/"knowledge");index=req.load_index(kb,root/"index")
    sys.path.insert(0,str(project))
    from sheets_sync import connect
    ss=connect();sync_queue(ss)
    store=p.private_store(project)
    client=r.CacheOnly(store) if args.mode=="canary" else r.ac.make_client(store,daily_usd=.33,monthly_usd=10,rpm=30,max_requests=12,namespace="v11")
    out=root/"output";out.mkdir(exist_ok=True)
    p.publish=flat_publish
    _,jobs=r.sheet_rows(ss,"Jobs",r.JOBS)
    ids=["109ddffec6fc5beabfa9cccb"] if args.mode=="canary" else list(jobs)
    for jid in ids:
        _,jobs=r.sheet_rows(ss,"Jobs",r.JOBS);_,apps=r.sheet_rows(ss,"Applications",r.APPS);_,records=r.sheet_rows(ss,"AI Results",r.AI);_,q=queue(ss)
        job=jobs[jid][1];app=apps.get(jid,(None,{}))[1];rec=records.get(jid,(None,{}))[1];decision=q.get(jid,(None,{}))[1].get("Your decision","Pending review")
        if guard(job,jobs,apps) or decision in ("Hold","Skip"):continue
        current=r.approval_current(rec,job,kb)
        if current and (decision=="Generate resume" or (args.mode=="queue" and auto(rec))):
            r.ensure_queue_row(ss,job,{"status":"awaiting_manual_approval","recommendation":rec["Recommendation"],"score":rec["Match Score"]})
            ws,apps=r.sheet_rows(ss,"Applications",r.APPS)
            ws.update_cell(apps[jid][0],15,p.APPROVAL)
            result=r.run_one(ss,job,kb,root/"knowledge",index,store,client,project,out,"approved")
        elif rec.get("Input Hash")==r.fingerprint(job,kb) and rec.get("Processing Status")!="Budget Deferred":continue
        else:
            result=r.run_one(ss,job,kb,root/"knowledge",index,store,client,project,out,"match")
        sync_queue(ss)
        if result["status"]=="budget_or_request_deferred":break
    print("V11.4 run finished; no applications submitted.")
if __name__=="__main__":main()
