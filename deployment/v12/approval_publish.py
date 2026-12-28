"""Approval-only PDF publication. No pre-publication Applications reservation.
All reads join on canonical Job ID, and the final record is written explicitly
to A:U so a filtered/hidden column cannot shift the table.
"""
import re, hashlib
from pathlib import Path
from datetime import datetime, timezone

FOLDER_NAME="Generated_Resumes"

def next_application_row(values, headers, jid):
    if not values or values[0]!=list(headers):
        raise ValueError("Applications schema mismatch")
    if any(str(row[0]).strip()==jid for row in values[1:] if row):
        raise ValueError("Application already exists; preserve its history")
    if any(any(str(x).strip() for x in row) and (not row or not str(row[0]).strip()) for row in values[1:]):
        raise ValueError("Malformed Applications record; reconcile before publishing")
    return len(values)+1

def shifted_placeholders(values,jobs,approved,headers):
    """Recognize only the exact old B:V reservation bug, with no files/history."""
    if not values or values[0][:len(headers)]!=list(headers) or any(values[0][len(headers):]):
        raise ValueError("Applications schema mismatch")
    result=[]
    for i,raw in enumerate(values[1:],2):
        row=list(raw)+[""]*max(0,22-len(raw))
        if not any(str(x).strip() for x in row):continue
        if row[0]:
            if any(row[21:]):raise ValueError("Unexpected trailing Applications data")
            continue
        jid=str(row[1]);job=jobs.get(jid,{})
        if (jid not in approved or not job or row[2:6]!=[job.get("Company"),job.get("Title"),job.get("Location"),job.get("URL")]
            or row[6]!=job.get("Source") or any(row[7:13])
            or row[13:16]!=["Awaiting resume approval","Not applied","Pending review"]
            or any(row[18:20]) or str(row[20]) not in ("0","0.0","") or any(row[21:])):
            # Old row is 22 columns; shifted attempts is U, last error is V.
            raise ValueError("Unrecognized malformed Applications row "+str(i))
        result.append((i,raw))
    return result

def clean_shifted(ss,jobs,approved,store,r,v):
    aws=ss.worksheet("Applications")
    values=aws.get("A1:V",value_render_option="UNFORMATTED_VALUE")
    for row,raw in shifted_placeholders(values,jobs,approved,r.APPS):
        v.archive(store,"shifted-application-reservation",{"row":row,"values":raw})
        aws.batch_clear([f"A{row}:V{row}"])
        print("Archived and cleared shifted empty reservation at row",row,flush=True)
    # Verify correct schema and absence of malformed data before paid work.
    vals=aws.get("A1:U",value_render_option="UNFORMATTED_VALUE")
    next_application_row(vals,r.APPS,"__preflight__")

def resume_stem(job):
    def safe(x):return re.sub(r"[^A-Za-z0-9]+","_",str(x)).strip("_")
    return ("Candidate_"+safe(job["Company"])+"_"+safe(job["Title"]))[:180]

def preflight_existing_resume(job):
    """Check exact canonical job property and role-specific legacy names before
    model spending. An orphan is held for reconciliation, never overwritten."""
    from documents.drive_storage import connect_drive,escape_query
    drive=connect_drive()
    folder_id="YOUR_RESUME_PDF_FOLDER_ID"
    jid=escape_query(job["Job ID"])
    stem=escape_query(resume_stem(job))
    query=(f"'{folder_id}' in parents and trashed = false and mimeType = 'application/pdf' and "
           f"(appProperties has {{ key='job_id' and value='{jid}' }} or name = '{stem}.pdf' or name contains '{stem}_')")
    response=drive.files().list(q=query,fields="nextPageToken,files(id,name,appProperties)",pageSize=100).execute()
    if response.get("nextPageToken"):raise ValueError("Prior PDF inventory ambiguous; reconcile before generating")
    return response.get("files",[])

def verify_destination(drive=None):
    """Read-only preflight, shared by CI and publication."""
    if drive is None:
        from documents.drive_storage import connect_drive
        drive=connect_drive()
    folder_id="YOUR_RESUME_PDF_FOLDER_ID"
    folder=drive.files().get(fileId=folder_id,fields="id,name,mimeType,trashed,parents,capabilities(canAddChildren)").execute()
    if not (folder.get("id")==folder_id and folder.get("name")==FOLDER_NAME and
            folder.get("mimeType")=="application/vnd.google-apps.folder" and not folder.get("trashed") and
            folder.get("capabilities",{}).get("canAddChildren") and
            folder.get("parents")==["YOUR_DRIVE_FOLDER_ID_2"]):
        raise RuntimeError("Resume destination inaccessible or moved")
    perms=drive.permissions().list(fileId=folder_id,fields="nextPageToken,permissions(type,role)").execute()
    if not (perms.get("permissions") and not perms.get("nextPageToken") and
            all(x["type"]=="user" and x["role"]=="owner" for x in perms["permissions"])):
        raise RuntimeError("Resume destination not owner-only")
    return folder_id

def publish(ss,job,result,live,r,p):
    from documents.drive_storage import connect_drive,escape_query
    from googleapiclient.http import MediaFileUpload
    jid=job["Job ID"]
    current,_,app,_,_=live(jid)
    r.check(not app,"Existing application must not be overwritten")
    r.check(p.ac.digest(p.job_identity(current))==result["job_hash"],"Job changed before upload")
    path=Path(result["pdf"])
    r.check(result["status"]=="density_validated" and hashlib.sha256(path.read_bytes()).hexdigest()==result["pdf_sha256"],"Invalid PDF")
    drive=connect_drive()
    folder_id=verify_destination(drive)
    print("Resume folder: https://drive.google.com/drive/folders/"+folder_id)
    jid=job["Job ID"]
    stem=resume_stem(job)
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
    # Recheck exact live approval, language, identity and duplicate state.
    current,_,app,_,_=live(jid)
    r.check(not app,"Application appeared during upload; preserve it")
    r.check(p.ac.digest(p.job_identity(current))==result["job_hash"],"Job changed during upload")
    write_application(ss,current,item,r,p)
    print("Published and verified resume for job "+jid,flush=True)
    return {"status":"published_for_manual_review","resume_url":item["url"]}


def write_application(ss,current,item,r,p):
    jid=current["Job ID"]
    aws=ss.worksheet("Applications")
    vals=aws.get("A1:U",value_render_option="UNFORMATTED_VALUE")
    row=next_application_row(vals,r.APPS,jid)
    if row>aws.row_count:aws.add_rows(500)
    now=datetime.now(timezone.utc).isoformat()
    record={"Job ID":jid,"Company":current["Company"],"Title":current["Title"],
            "Location":current.get("Location",""),"Career URL":current.get("URL",""),
            "ATS Provider":current.get("Source",""),"Match Score":"",
            "Resume File ID":item["id"],"Resume URL":item["url"],"Drive Folder URL":item["folder_url"],
            "Document Status":"Resume ready","Application Status":"Not applied",
            "Approval Status":p.APPROVAL,"Created UTC":now,"Updated UTC":now,"Application Attempts":0}
    aws.update(range_name=f"A{row}:U{row}",values=[[record.get(k,"") for k in r.APPS]],value_input_option="RAW")
    # Verify the exact row just written. Optional sheet columns W/X do not
    # belong to the publisher schema; never widen the readback to the tab.
    readback=aws.get(f"A{row}:U{row}",value_render_option="UNFORMATTED_VALUE")
    stored=readback[0] if len(readback)==1 else []
    r.check(len(stored)>=9 and (stored[0],stored[7],stored[8])==(jid,item["id"],item["url"]),"Publishing readback failed")
