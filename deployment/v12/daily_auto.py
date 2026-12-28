"""Owner-authorized automatic document preparation (not submission).
Only current, verified, evidence-backed high-fit vacancies can be authorized.
Durable ledger bounds automatic publication to 15 PDFs per Berlin day, with bounded replacement attempts.
"""
import json
from datetime import datetime,timezone,timedelta
from zoneinfo import ZoneInfo
from deployment.v12 import intake_v15 as intake, review_policy as review
from vacancy_identity import ats_identity
from hosted_vacancy import provider as hosted_provider,posting_id
from jd_quality import health
TAB="Daily Resume Authorizations"
HEADERS=["Job ID","Evaluation fingerprint","Authorized Berlin day","Last attempt Berlin day","Attempt count"]
MAX_DAILY=15
MAX_ATTEMPTS=30
MAX_ATTEMPTS_PER_JOB=2
KB_HASH="18f45d7e9a951c869cb0881216e258295ffc18f4581b5b3ce46d2590b1ed70f5"
SOURCES={"ashby","greenhouse","lever","lever-eu","personio","smartrecruiters"}
def today():
    return datetime.now(ZoneInfo("Europe/Berlin")).date().isoformat()
def verified_source(job):
    source=str(job.get("Source","")).casefold()
    # Only current official listings; a summary or stale posting cannot become
    # a paid authorization merely because a relevance or fit score is high.
    try:
        seen=datetime.fromisoformat(str(job.get("Last seen UTC","")).replace("Z","+00:00"))
        if seen.tzinfo is None:return False
        age=datetime.now(timezone.utc)-seen
        if age>timedelta(days=7) or age<timedelta(hours=-1):return False
    except (ValueError,TypeError):return False
    links=(job.get("URL"),job.get("Canonical URL"))
    native=source in SOURCES and any((ats_identity(u) or ("",))[0]==source for u in links)
    hosted=source.startswith("official-hosted:") and any(hosted_provider(u) and posting_id(u) for u in links if u)
    return bool((native or hosted) and health(job)["ready"])

def high_fit(job,entry,rec):
    from deployment.v12 import simple_screen as screen
    if entry.get("Your decision")!="Pending review" or entry.get("Evaluation fingerprint")!=screen.fingerprint(job):return False
    if entry.get("Evaluation version")==review.CLAUDE_VERSION or not verified_source(job):return False
    if (rec.get("Evaluation fingerprint")!=screen.fingerprint(job)
        or rec.get("Evaluator version")!=intake.VERSION
        or rec.get("Knowledge version")!=KB_HASH
        or rec.get("Generic baseline hash")!=intake.BASELINE_SHA
        or rec.get("Recommendation") not in ("Generate resume","Priority review","Generic possible — verify master","Review — tailoring may help")):return False
    try:
        if float(rec["Professional fit"])<review.FIT_THRESHOLD or float(rec["Known requirement weight %"])<85:return False
        rows=json.loads(rec["Criteria JSON"])
        if not isinstance(rows,list) or not any(r["classification"]=="mandatory" for r in rows) or not any(r["classification"]=="responsibility" for r in rows):return False
        if any(r["classification"] in ("mandatory","eligibility") and r["career_status"]!="full" for r in rows):return False
        if any("citation not verified" in str(r.get("reason","")).casefold() or "criterion omitted" in str(r.get("reason","")).casefold() for r in rows):return False
    except (ValueError,TypeError,KeyError):return False
    return True
def published_today(apps,day):
    total=0
    for app in apps.values():
        if not app.get("Resume URL") or not app.get("Resume File ID"):continue
        try:
            created=datetime.fromisoformat(str(app.get("Created UTC","")).replace("Z","+00:00"))
            if created.tzinfo is not None and created.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat()==day:total+=1
        except (ValueError,TypeError):continue
    return total
def choose(jobs,apps,queue,fit,statuses,ledger,day):
    from deployment.v12 import simple_screen as screen,history_guard
    # Reserve only still-valid, unattempted approvals. Failed, held or
    # fingerprint-changed jobs must not consume today's publication capacity.
    reserved=sum(j in jobs and j not in apps and r.get("Last attempt Berlin day")!=day
                 and int(r.get("Attempt count") or 0)<MAX_ATTEMPTS_PER_JOB
                 and queue.get(j,{}).get("Your decision")=="Generate resume"
                 and r.get("Evaluation fingerprint")==queue[j].get("Evaluation fingerprint")
                 and screen.eligible(statuses.get(j,""))
                 and valid_approval(jobs[j],queue[j],fit.get(j,{}))
                 for j,r in ledger.items())
    reserved+=sum(j in jobs and j not in apps and j not in ledger and screen.eligible(statuses.get(j,""))
                  and valid_approval(jobs[j],e,fit.get(j,{})) for j,e in queue.items())
    attempts=sum(r.get("Last attempt Berlin day")==day for r in ledger.values())
    capacity=max(0,min(MAX_DAILY-published_today(apps,day)-reserved,MAX_ATTEMPTS-attempts-reserved))
    candidates=[j for j,e in queue.items() if j in jobs and j not in apps and j not in ledger
                and screen.eligible(statuses.get(j,"")) and high_fit(jobs[j],e,fit.get(j,{}))]
    candidates.sort(key=lambda j:(-float(fit[j]["Professional fit"]),
                            -float(fit[j]["Known requirement weight %"]),j))
    # Diversify the batch; do not make an employer-wide ban. Other distinct
    # vacancies may fill the remaining slots if there are not enough employers.
    first=[];rest=[];seen=set()
    for j in candidates:
        employer=history_guard.company_key(jobs[j].get("Company"))
        (rest if employer in seen else first).append(j);seen.add(employer)
    return (first+rest)[:capacity]
def ledger_rows(ss):
    ws=intake.table(ss,TAB,HEADERS)
    return ws,intake.indexed(ws,HEADERS)
def _values(row,vals):
    return {"start":{"sheetId":row[0],"rowIndex":row[1]-1,"columnIndex":row[2]-1},
            "rows":[{"values":[{"userEnteredValue":{"stringValue":str(x)}} for x in vals]}],"fields":"userEnteredValue"}
def enroll(ss,screen):
    # All writes to the queue and authorization ledger are one atomic Sheets
    # batch; no orphan approval after an interrupted run.
    (_,jobs),(_,apps),(_,records),(qws,q)=screen.snapshot(ss)
    plain=lambda z:{j:v for j,(_,v) in z.items()}
    statuses=screen.classify_all(plain(jobs),plain(apps),plain(records),plain(q))
    fit=plain(intake.fit_rows(ss))
    ws,ledger=ledger_rows(ss);day=today()
    selected=choose(plain(jobs),plain(apps),plain(q),fit,statuses,plain(ledger),day)
    if not selected:return 0
    start=max((i for i,_ in ledger.values()),default=1)+1
    end=start+len(selected)-1
    if end>ws.row_count:ws.add_rows(max(100,end-ws.row_count))
    requests=[]
    for i,j in enumerate(selected,start):
        qr,entry=q[j];fp=screen.fingerprint(jobs[j][1])
        requests.extend([{"updateCells":_values((ws.id,i,1),[j,fp,day,"","0"])},
                         {"updateCells":_values((qws.id,qr,12),["Generate resume"])}])
    ss.batch_update({"requests":requests})
    _,live=ledger_rows(ss)
    (_,lj),(_,la),_,(_,lq)=screen.snapshot(ss)
    for j in selected:
        if j not in live or j not in lj or j not in lq or lq[j][1].get("Your decision")!="Generate resume" or live[j][1]["Evaluation fingerprint"]!=screen.fingerprint(lj[j][1]):
            raise RuntimeError("Automatic authorization readback failed")
    print("Owner policy: authorized",len(selected),"verified high-fit documents; no submission",flush=True)
    return len(selected)
def attempt_allowed(ledger,jid,fp,day,published=0):
    # All approvals (direct Claude, owner manual, internal) share the same
    # published-PDF and daily attempt caps. No unregistered approval bypass.
    if published>=MAX_DAILY or sum(r.get("Last attempt Berlin day")==day for r in ledger.values())>=MAX_ATTEMPTS:return False
    row=ledger.get(jid)
    if not row:return True
    if row.get("Evaluation fingerprint")!=fp:return False
    if int(row.get("Attempt count") or 0)>=MAX_ATTEMPTS_PER_JOB:return False
    return row.get("Last attempt Berlin day")!=day

def valid_approval(job,entry,rec,manual_requested=False):
    from deployment.v12 import simple_screen as screen
    if entry.get("Your decision")!="Generate resume" or entry.get("Evaluation fingerprint")!=screen.fingerprint(job):return False
    if not health(job)["ready"] or review.eligibility_blocker(job):return False
    if manual_requested:return True  # exact owner-requested Manual Jobs identity
    return review.approval(job,entry,rec) or high_fit(job,{**entry,"Your decision":"Pending review"},rec)

def approval_reason(job,entry,rec,status,app,ledger,manual,day,published,held=False):
    """Explain every rejection; same predicates as paid admission."""
    from deployment.v12 import simple_screen as screen
    if held:return "manual owner hold"
    if not screen.needs_owner_approval(entry.get("Your decision"),status,app):
        if app:return "existing application/resume/reservation"
        return "screen: "+(status or "missing status")
    fp=screen.fingerprint(job)
    if entry.get("Evaluation fingerprint")!=fp:return "stale JD fingerprint"
    if not health(job)["ready"]:return "incomplete JD"
    if review.eligibility_blocker(job):return "explicit work authorization/citizenship requirement"
    if not valid_approval(job,entry,rec,manual):return "invalid or incomplete fit approval"
    if not attempt_allowed(ledger,job["Job ID"],fp,day,published):return "daily cap or prior attempt"
    return "admitted"

def approved_ids(jobs,apps,queue,fit,statuses,ledger,manual,day):
    published=published_today(apps,day)
    return [jid for jid,e in queue.items() if jid in jobs and e.get("Your decision")=="Generate resume"
            and approval_reason(jobs[jid],e,fit.get(jid,{}),statuses.get(jid,""),apps.get(jid,{}),ledger,jid in manual,day,published)=="admitted"]

def begin_attempt(ss,jid,fp,job=None,entry=None):
    """Claim a durable slot before any paid writing request, including direct approvals."""
    from deployment.v12 import simple_screen as screen
    _,rows=ledger_rows(ss)
    plain=lambda z:{j:v for j,(_,v) in z.items()}
    (_,jobs),(_,apps),(_,records),(_,queue)=screen.snapshot(ss)
    if jid not in jobs or jid not in queue:return False
    job=jobs[jid][1];entry=queue[jid][1];app=apps.get(jid,(None,{}))[1]
    if fp!=screen.fingerprint(job):return False
    statuses=screen.classify_all(plain(jobs),plain(apps),plain(records),plain(queue))
    held,manual=intake.RP.manual_actions(ss)
    if jid in held or not screen.needs_owner_approval(entry.get("Your decision"),statuses.get(jid,""),app):return False
    rec=intake.fit_rows(ss).get(jid,(None,{}))[1]
    if not valid_approval(job,entry,rec,jid in manual):return False
    day=today()
    if not attempt_allowed(plain(rows),jid,fp,day,published_today(plain(apps),day)):return False
    ws,live=ledger_rows(ss)
    if live!=rows:raise RuntimeError("Attempt ledger changed before claim")
    if jid in live:
        i,r=live[jid];vals=[day,str(int(r.get("Attempt count") or 0)+1)]
        ws.update(range_name=f"D{i}:E{i}",values=[vals],value_input_option="RAW")
        expected=[jid,fp,r["Authorized Berlin day"],*vals]
    else:
        i=max((i for i,_ in live.values()),default=1)+1
        if i>ws.row_count:ws.add_rows(100)
        if any(ws.row_values(i)):raise RuntimeError("Attempt ledger destination occupied")
        expected=[jid,fp,day,day,"1"]
        ws.update(range_name=f"A{i}:E{i}",values=[expected],value_input_option="RAW")
    check=ws.row_values(i)
    if check!=expected:raise RuntimeError("Daily attempt readback failed")
    return True
