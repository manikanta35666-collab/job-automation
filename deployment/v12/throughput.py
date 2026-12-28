"""Serialized daily counters and a derived throughput report; never submits applications."""
from deployment.v12 import intake_v15 as intake, daily_auto as auto, review_policy as review
from datetime import datetime
from zoneinfo import ZoneInfo
FIT_TAB="V17 Fit Attempts"
FIT_HEADERS=["Attempt key","Berlin day","Job ID","Evaluation fingerprint","Claimed UTC"]
MAX_FIT_ATTEMPTS=80

class FitAttempts:
    def __init__(self,ss):
        self.ws=intake.table(ss,FIT_TAB,FIT_HEADERS)
        self.rows=intake.indexed(self.ws,FIT_HEADERS)
        self.day=auto.today()
    def key(self,jid,fp):
        return "|".join((self.day,jid,fp))
    def used(self,jid,fp):
        return self.key(jid,fp) in self.rows
    def count(self):
        return sum(r.get("Berlin day")==self.day for _,r in self.rows.values())
    def claim(self,jid,fp):
        # Runs share the production concurrency group; claim before any paid
        # request. Interrupted/failed calls consume a slot conservatively.
        if self.used(jid,fp) or self.count()>=MAX_FIT_ATTEMPTS:return False
        key=self.key(jid,fp);row=max((i for i,_ in self.rows.values()),default=1)+1
        if row>self.ws.row_count:self.ws.add_rows(100)
        vals=[key,self.day,jid,fp,intake.now()]
        if any(self.ws.row_values(row)):raise RuntimeError("Fit ledger row occupied")
        self.ws.update(range_name=f"A{row}:E{row}",values=[vals],value_input_option="RAW")
        if self.ws.row_values(row)!=vals:raise RuntimeError("Fit claim readback failed")
        self.rows[key]=(row,dict(zip(FIT_HEADERS,vals)))
        return True

TAB="V17 Daily Throughput"
HEADERS=["Berlin day","New vacancies","New complete JDs","Verified eligible pending","Pending fit","High-fit buffer","Resume publications","Daily PDF target","Auto attempts","Fit attempts claimed","Fit records updated today","PDFs remaining","Shortfall reason","Updated UTC"]
def on_day(value,day):
    try:
        dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return dt.tzinfo is not None and dt.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat()==day
    except (ValueError,TypeError):return False

def report(ss,screen):
    from jd_quality import health
    (_,jr),(_,ar),(_,rr),(_,qr)=screen.snapshot(ss)
    plain=lambda z:{j:v for j,(_,v) in z.items()}
    jobs,apps,records,q=map(plain,(jr,ar,rr,qr))
    fit=plain(intake.fit_rows(ss));day=auto.today()
    _,lr=auto.ledger_rows(ss);ledger=plain(lr)
    statuses=screen.classify_all(jobs,apps,records,q)
    fresh=[j for j,v in jobs.items() if on_day(v.get("First seen UTC"),day)]
    eligible=[j for j,e in q.items() if j in jobs and j not in apps and screen.eligible(statuses.get(j,"")) and e.get("Your decision") in ("Pending review","Generate resume") and (auto.verified_source(jobs[j]) or auto.valid_approval(jobs[j],e,fit.get(j,{})))]
    pending=sum(q[j].get("Your decision")=="Pending review" and q[j].get("Evaluation version")!=review.CLAUDE_VERSION and (fit.get(j,{}).get("Evaluation fingerprint")!=screen.fingerprint(jobs[j]) or fit.get(j,{}).get("Evaluator version")!=intake.VERSION or fit.get(j,{}).get("Knowledge version")!=auto.KB_HASH or fit.get(j,{}).get("Generic baseline hash")!=intake.BASELINE_SHA) for j in eligible)
    buffer=sum((auto.high_fit(jobs[j],{**q[j],"Your decision":"Pending review"},fit.get(j,{})) or auto.valid_approval(jobs[j],q[j],fit.get(j,{}))) and (j not in ledger or auto.attempt_allowed(ledger,j,screen.fingerprint(jobs[j]),day,0)) for j in eligible)
    pdf=auto.published_today(apps,day);attempts=sum(r.get("Last attempt Berlin day")==day for r in ledger.values())
    nfit=FitAttempts(ss).count(); remaining=max(0,auto.MAX_DAILY-pdf)
    reason=("Target met" if not remaining else "Daily attempt ceiling reached" if attempts>=auto.MAX_ATTEMPTS else "Verified high-fit buffer insufficient" if buffer<remaining else "Qualified work available; see writer budget and validation reports")
    vals=[day,len(fresh),sum(health(jobs[j])["ready"] for j in fresh),len(eligible),pending,buffer,pdf,auto.MAX_DAILY,attempts,nfit,sum(on_day(r.get("Updated UTC"),day) and bool(r.get("Professional fit")) for r in fit.values()),remaining,reason,intake.now()]
    ws=intake.table(ss,TAB,HEADERS);rows=intake.indexed(ws,HEADERS)
    row=rows[day][0] if day in rows else max((i for i,_ in rows.values()),default=1)+1
    if row>ws.row_count:ws.add_rows(100)
    ws.update(range_name=f"A{row}:N{row}",values=[vals],value_input_option="RAW")
    print("V17 daily throughput:",dict(zip(HEADERS,vals)),flush=True)
