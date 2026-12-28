"""Free, conservative canonical history reconciliation; never submits an application."""
from datetime import datetime, timezone
from deployment.v12 import history_guard

ACTIVE = frozenset(("Applied", "Interview", "Offer", "Rejected", "Withdrawn"))
APPS = ["Job ID","Company","Title","Location","Career URL","ATS Provider","Match Score",
        "Resume File ID","Resume URL","Cover Letter File ID","Cover Letter URL",
        "Drive Folder URL","Document Status","Application Status","Approval Status",
        "Created UTC","Updated UTC","Submitted UTC","Submission Evidence","Application Attempts","Last Error"]

def status_updates(jobs, apps):
    """Populate missing Jobs status, not overwrite a conflicting historical outcome."""
    return [(row, jid, apps[jid][1]["Application Status"])
            for jid,(row,job) in jobs.items()
            if job.get("Application status") in ("",None,"Not applied")
            and apps.get(jid,(None,{}))[1].get("Application Status") in ACTIVE]

def applied_plan(jid, jobs, apps, entry, fingerprint):
    job=jobs[jid][1]
    if entry.get("Your decision")!="Applied" or entry.get("Evaluation fingerprint")!=fingerprint(job):
        return "ignore"
    if str(job.get("Company","")).strip().casefold()=="generic":
        return "ignore"
    current=apps.get(jid,(None,{}))[1]
    if current.get("Application Status") in ACTIVE:
        return "existing"
    if current.get("Application Status") not in ("",None,"Not applied"):
        return "hold"
    if job.get("Application status") in ACTIVE-{"Applied"}:
        return "hold"
    # Check other IDs even if this row already has a PDF.
    others={k:v for k,(_,v) in apps.items() if k!=jid}
    if history_guard.related_history({jid:job},others):
        return "hold"
    return "update" if jid in apps else "create"

def reconcile(ss, snapshot, fingerprint):
    (jws,jobs),(aws,apps),_,(qws,queue)=snapshot(ss)
    if aws.row_values(1)[:21]!=APPS:
        raise ValueError("Applications schema mismatch during reconciliation")
    owner_count=0
    for jid,(qr,entry) in queue.items():
        if jid not in jobs:continue
        plan=applied_plan(jid,jobs,apps,entry,fingerprint)
        if plan not in ("update","create"):
            if plan=="hold":print("::warning::Applied decision needs history reconciliation",jid,flush=True)
            continue
        # Re-read identity, decision and fingerprint before writing; never infer
        # submission from a PDF or a recommendation.
        (_,lj),(_,la),_,(_,lq)=snapshot(ss)
        if jid not in lj or jid not in lq:continue
        if applied_plan(jid,lj,la,lq[jid][1],fingerprint)!=plan:continue
        job=lj[jid][1]
        now=datetime.now(timezone.utc).isoformat()
        note="Owner marked Applied in Review Queue at "+now+"; actual submission time not independently verified."
        if plan=="update":
            row,app=la[jid]
            edits=[{"range":f"N{row}","values":[["Applied"]]},
                   {"range":f"Q{row}","values":[[now]]}]
            if not app.get("Submitted UTC"):
                # Owner explicitly confirmed completion now; record this
                # timestamp, with provenance rather than an invented past date.
                edits.append({"range":f"R{row}:S{row}","values":[[now,
                    " | ".join(x for x in (app.get("Submission Evidence",""),note) if x)]]})
            aws.batch_update(edits,value_input_option="RAW")
        else:
            values=aws.get("A1:U",value_render_option="UNFORMATTED_VALUE")
            from deployment.v12.approval_publish import next_application_row
            row=next_application_row(values,APPS,jid)
            if row>aws.row_count:aws.add_rows(500)
            record={"Job ID":jid,"Company":job["Company"],"Title":job["Title"],
                    "Location":job.get("Location",""),"Career URL":job.get("URL",""),
                    "ATS Provider":job.get("Source",""),"Document Status":"Manual application",
                    "Application Status":"Applied","Created UTC":now,"Updated UTC":now,
                    "Submitted UTC":now,"Submission Evidence":note}
            aws.update(range_name=f"A{row}:U{row}",values=[[record.get(k,"") for k in APPS]],value_input_option="RAW")
        (_,jobs),(_,apps),_,(_,queue)=snapshot(ss)
        if apps.get(jid,(None,{}))[1].get("Application Status")!="Applied":
            raise ValueError("Owner application history readback failed")
        owner_count+=1
    # Fresh snapshot after any owner writes. Existing historical dates/outcomes
    # remain unchanged; only mirror known active statuses to missing Jobs values.
    (_,jobs),(_,apps),_,_=snapshot(ss)
    header=jws.row_values(1)
    if header.index("Application status")!=21 or header.index("Job ID")!=17:
        raise ValueError("Jobs canonical status schema mismatch")
    updates=status_updates(jobs,apps)
    for start in range(0,len(updates),300):
        jws.batch_update([{"range":f"V{row}","values":[[status]]}
                          for row,jid,status in updates[start:start+300]],value_input_option="RAW")
    if updates:
        (_,readback),_,_,_=snapshot(ss)
        if any(readback.get(jid,(None,{}))[1].get("Application status")!=status for _,jid,status in updates):
            raise ValueError("Jobs application status readback failed")
    print("Application history reconciled:",len(updates),"Jobs statuses;",owner_count,"owner decisions",flush=True)
