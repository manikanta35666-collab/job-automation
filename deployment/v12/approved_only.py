"""Approval-only document preparation. Free screening runs before this entry."""
import os,sys,tempfile,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import v115 as v
from v115 import r,p,Knowledge,req
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from deployment.v12 import v16, unified_writer, method_c, method_e_fast as method_e, simple_screen as screen, approval_publish as publication
from deployment.v12 import method_e as method_e_base, method_e_fast_hybrid_layout, method_e_fast_quality, method_e_fast_v04, method_e_fast_reliability, method_e_co, method_e_transport_recovery

MAX_REQUESTS_PER_RUN = 120
# Owner decision 2026-12-10 (option A, top 3-5 tailored resumes a day): $1.50/day and $35/month for resume generation (V12.3 adds a review/revision stage).
DAILY_USD = 1.5  # Set your own daily AI spend cap (USD)
MONTHLY_USD = 35.0  # Set your own monthly AI spend cap (USD)
# The ten jobs from run 47834533004 completed writing before a shifted-column
# publication failure. Recover validated cache entries before any new paid work.
# V12.3 bumped the content stage versions, so the one-time recoveries for run
# 47834533004 and the two stage repairs no longer apply (they would only defer).
CACHE_RECOVERY_IDS = frozenset()
REPAIR_STAGES = {}
SOFT_RUN_SECONDS = 85 * 60

def configure_capacity(client):
    # The pinned BudgetClient validates payloads, reserves each request durably,
    # records actual charges, blocks uncertain duplicates, and rate-limits.
    # Cap amounts are integer microdollars.
    client.day = r.ac.micros(DAILY_USD)
    client.month = r.ac.micros(MONTHLY_USD)
    client.cap = MAX_REQUESTS_PER_RUN
    return client

def usage(client):
    # Do not serialize infinity in JSON. Monetary totals stay finite and auditable.
    current=client.summary()
    return {k:v for k,v in current.items() if k not in (
        "day_remaining_usd","month_remaining_usd","day_warning","month_warning"
    )}

def install_recovery(pipe,jid):
    original=pipe.stage
    def stage(name,job,inputs,generate,validate):
        def cache_only():
            raise r.ac.BudgetDeferred("Validated cache entry missing during publish recovery: "+name)
        if jid in CACHE_RECOVERY_IDS and name in ("bullets","profile","reserves"):
            return original(name,job,inputs,cache_only,validate)
        if REPAIR_STAGES.get(jid)!=name:
            return original(name,job,inputs,generate,validate)
        try:
            return original(name,job,inputs,generate,validate)
        except ValueError as exc:
            if "Stage validation previously failed" not in str(exc):
                raise
            print("One-time validated stage repair:",jid,name,flush=True)
            def repair():
                if name=="profile":
                    cr=p.cr
                    raw=pipe.response(p.WRITE,cr.PROMPT+" Follow every length, prefix, evidence-ID and skill-balance constraint exactly. Check them before returning.",p.be.compact(inputs),1200,"resume_content_v103",cr.schema(inputs))
                    raw=p.rb.deduplicate_ids(raw,inputs) or raw
                    errors=cr.validate(raw,inputs)
                    if errors:
                        print("Profile repair validation categories:",errors,flush=True)
                        raise ValueError("Profile repair rejected: "+("; ".join(errors))[:180])
                    return raw
                raw=generate()
                # Reserves are optional. Keep only the candidates that pass the
                # complete original base+reserve validator, without altering text.
                if not isinstance(raw,dict) or not isinstance(raw.get("roles"),dict):
                    raise ValueError("Reserve repair schema")
                accepted={"roles":{role:[] for role in p.be.COUNTS},"gaps":[]}
                for role in p.be.COUNTS:
                    items=raw["roles"].get(role,[])
                    if not isinstance(items,list):raise ValueError("Reserve repair schema")
                    for bullet in items:
                        if sum(map(len,accepted["roles"].values()))>=9:break
                        accepted["roles"][role].append(bullet)
                        try:
                            if validate(accepted) is not True:raise ValueError("Reserve rejected")
                        except (ValueError,TypeError,KeyError):
                            accepted["roles"][role].pop()
                if validate(accepted) is not True:raise ValueError("Reserve repair rejected")
                return accepted
            # Different stage inputs authorize one new validated repair without
            # deleting the original failure record or touching successful caches.
            return original(name,job,{"repair_v1":inputs},repair,validate)
    pipe.stage=stage

def settle_unbilled(store,ac,ns):
    """Requests OpenAI rejected before doing work (429 quota/spend limit, 401/403, 400) are not billed.
    Settle them at $0 so identical retries are not blocked as 'uncertain'. Timeouts etc. stay uncertain."""
    import json as _json
    key=ac.safe_key("ledger-"+ns+".json");raw=store.get(key)
    if raw is None:return
    x=_json.loads(raw);n=0
    for row in x.get("entries",[]):
        if row.get("status")=="uncertain" and row.get("error_type") in ("RateLimitError","AuthenticationError","PermissionDeniedError","BadRequestError","NotFoundError"):
            row.update(status="settled",cost_micros=0,reconciled="not billed: "+row["error_type"]);n+=1
    if n:
        store.put(key,ac.canonical(x));print("Ledger: settled",n,"unbilled rejected requests at $0",flush=True)

def write_quality(ss,jid,q):
    """Fill Applications Z:AF (score, recruiter, hiring manager, ATS, verdict, fixes, must-haves missing)
    and AK/AO (tracking) for the published row. Never fatal: publication already succeeded."""
    try:
        if not q:return
        rv=q["revised"] if q.get("chosen")=="revised" and q.get("revised") else q["first"]
        ws=ss.worksheet("Applications")
        ids=ws.col_values(1)
        if jid not in ids:return
        row=ids.index(jid)+1
        fixes=" | ".join(f"{i+1}) {f}" for i,f in enumerate(rv["top_fixes"][:3]))
        ws.update(range_name=f"Z{row}:AF{row}",values=[[rv["total"],rv["recruiter"],rv["hiring_manager"],rv["ats_writing"],rv["verdict"],fixes[:2000],"; ".join(rv["must_haves_missing"])[:1000]]])
        ws.update(range_name=f"AK{row}",values=[["Not applied yet"]])
        ws.update(range_name=f"AO{row}",values=[[time.strftime("%Y-%m-%d")]])
        print("Quality scores written to Applications row",row,flush=True)
    except Exception as exc:
        print("::warning::Quality score write skipped:",type(exc).__name__,str(exc)[:120],flush=True)

def run():
    from deployment.v12.factual_report import review_note
    from deployment.v12 import daily_auto
    from sheets_sync import connect
    ss=connect()
    (_,jobs),(_,apps),(_,records),(qws,queue)=screen.snapshot(ss)
    plain=lambda rows:{k:val for k,(_,val) in rows.items()}
    statuses=screen.classify_all(plain(jobs),plain(apps),plain(records),plain(queue))
    _,auto_ledger=daily_auto.ledger_rows(ss)
    held,requests=screen.intake.RP.manual_actions(ss)
    ids=[j for j in daily_auto.approved_ids(plain(jobs),plain(apps),plain(queue),plain(screen.intake.fit_rows(ss)),statuses,plain(auto_ledger),requests,daily_auto.today()) if j not in held]
    if not ids:
        print("No approved resumes eligible for today's attempt limit; no paid work.")
        return
    publication.verify_destination()  # fail before creating a paid client
    project=Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root=Path(os.environ["RUNNER_TEMP"])/"v11-private"
    # Local extraction and retrieval only. Detailed professional matching is
    # not a prerequisite for an owner-approved document.
    os.environ["V12_MODE"]="local"
    kb=Knowledge(root/"fulltext")
    index=None  # unified writer consumes all eligible facts, not a ranked subset
    store=p.private_store(project)
    settle_unbilled(store,r.ac,"v11")
    client=configure_capacity(r.ac.make_client(store,rpm=30,max_requests=MAX_REQUESTS_PER_RUN,namespace="v11",max_payload_bytes=unified_writer.MAX_REQUEST_BYTES))
    start=time.monotonic()
    published=deferred=review=0
    print("Approved resume capacity: $%.2f/day, $%.2f/month; Method E writer %s; max"%(DAILY_USD,MONTHLY_USD,method_e.VERSION),client.cap,"paid requests/run; 30 rpm",flush=True)
    print("Starting usage:",json.dumps(usage(client),allow_nan=False),flush=True)
    v.install_sheets_throttle()
    publication.clean_shifted(ss,plain(jobs),set(ids),store,r,v)
    def live(jid):
        (_,jobs),(_,apps),(_,records),(_,queue)=screen.snapshot(ss)
        job=jobs[jid][1];entry=queue.get(jid,(None,{}))[1];app=apps.get(jid,(None,{}))[1]
        status=screen.classify_all(plain(jobs),plain(apps),plain(records),plain(queue))[jid]
        if not screen.needs_owner_approval(entry.get("Your decision"),status,app) or entry.get("Evaluation fingerprint")!=screen.fingerprint(job):
            raise ValueError("Approval or vacancy changed")
        return job,entry,app,status,queue[jid][0]
    def record_queue_status(row,jid,expected_fp,message,hold=False):
        # Do not overwrite another job or a newly changed owner decision.
        current=qws.row_values(row)
        if len(current)<19 or current[14]!=jid or current[18]!=expected_fp or current[11]!="Generate resume":
            print("Queue status unchanged; owner decision or row changed",jid,flush=True)
            return
        edits=[{"range":f"R{row}","values":[[message]]}]
        if hold:edits.append({"range":f"L{row}","values":[["Hold"]]})
        qws.batch_update(edits,value_input_option="RAW")
    # Recover previously paid-for documents before attempting the two repairs.
    manual=requests
    ids.sort(key=lambda jid: (jid not in CACHE_RECOVERY_IDS,jid not in manual,v16.priority(jobs[jid][1],queue[jid][1])))
    def report_budget():
        try:v16.capacity(ss,client.summary(),len(ids)-published,screen.intake.table)
        except Exception as exc:print("::warning::Budget report unavailable",type(exc).__name__)
    report_budget()
    if v16.remaining(client.summary())<=0:
        print("::warning::Budget exhausted. Approvals retained without paid requests.")
        return
    def replacement_ids():
        nonlocal queue,statuses
        seen=set()
        batch=list(ids)
        while batch:
            for jid in batch:
                seen.add(jid)
                yield jid
            if client.calls>=client.cap or time.monotonic()-start>=SOFT_RUN_SECONDS or v16.remaining(client.summary())<=0:
                return
            daily_auto.enroll(ss,screen)
            (_,lj),(_,la),(_,lr),(_,queue)=screen.snapshot(ss)
            statuses=screen.classify_all(plain(lj),plain(la),plain(lr),plain(queue))
            _,ledger=daily_auto.ledger_rows(ss)
            day=daily_auto.today()
            held,requests=screen.intake.RP.manual_actions(ss)
            batch=[j for j in daily_auto.approved_ids(plain(lj),plain(la),plain(queue),plain(screen.intake.fit_rows(ss)),statuses,plain(ledger),requests,day) if j not in seen and j not in held]
            batch.sort(key=lambda j:(j not in requests,v16.priority(lj[j][1],queue[j][1])))
            ids.extend(batch)
    for jid in replacement_ids():
        if client.calls>=client.cap or time.monotonic()-start>=SOFT_RUN_SECONDS:
            print("Per-run request or time limit reached; remaining approvals retained.",flush=True)
            break
        work=None
        row=queue[jid][0];status=statuses[jid];phase="approval recheck"
        try:
            job,entry,app,status,row=live(jid)
            phase="prior PDF preflight"
            if publication.preflight_existing_resume(job):
                raise ValueError("Prior PDF exists in Generated_Resumes; reconcile existing file before paid generation")
            # Sequential execution protects the persistent ledger and Sheets/Drive publication.
            work=Path(tempfile.mkdtemp(prefix="approved_",dir=root))
            pipe=p.Pipeline(kb,root/"fulltext",index,store,client,work,project)
            phase="Method E content, layout and factual audit"
            job_identity=p.validate_job(job)
            # Retain free approval, duplicate, location and language gate.
            live(jid)
            if screen.language(job["Job description"])!="English" or screen.mandatory_german(job["Job description"]):
                raise ValueError("Language requirement blocked")
            if not daily_auto.begin_attempt(ss,jid,screen.fingerprint(job),job,entry):
                print("Daily attempt limit or current approval validation blocked",jid,flush=True)
                continue
            pipe.v16_client=client
            result=method_e.generate(pipe,p,job_identity)
            if result.get("factual_audit_passed") is not True:raise ValueError("Method E factual clearance required")
            # Publication provenance includes the new writer and renderer, not just
            # the legacy runtime hash. Cache entries remain release-specific.
            import hashlib
            paths=[Path(m.__file__) for m in (v16, method_e, method_e_base, method_e_fast_hybrid_layout, method_e_fast_quality, method_e_fast_v04, method_e_fast_reliability, method_e_co, method_e_transport_recovery)] + [Path(method_c.__file__), Path(unified_writer.__file__), project/"documents/pdf_generator.py", project/"documents/pdf_validator.py",project/"templates/resume.html",project/"templates/resume.css"]
            pipe.fingerprint=r.ac.digest([pipe.fingerprint]+[hashlib.sha256(path.read_bytes()).hexdigest() for path in paths])
            if result["status"]!="density_validated":
                raise ValueError("Resume layout requires review")
            result.update(job_hash=r.ac.digest(job_identity),knowledge_version=kb.version,engine_hash=pipe.fingerprint)
            current,_,_,_,_=live(jid)
            if p.job_identity(current)!=job_identity:raise ValueError("Vacancy changed")
            phase="verified publication"
            _,(_,live_apps),_,_=screen.snapshot(ss)
            if daily_auto.published_today(plain(live_apps),daily_auto.today())>=daily_auto.MAX_DAILY:
                print("Daily PDF target already met; validated draft retained in private cache",jid,flush=True)
                break
            publication.publish(ss,current,result,live,r,p)
            published+=1
            write_quality(ss,jid,getattr(pipe,"quality",None))
            try:v16.diagnostics(ss,screen.intake.table,jid,result,pipe.quality,entry)
            except Exception as exc:print("::warning::Audit summary unavailable",type(exc).__name__)
            print("Approved resume published:",jid,"count:",published,flush=True)
        except r.ac.Deferred as exc:
            deferred+=1
            reason=phase+": "+type(exc).__name__+": "+str(exc)[:180]
            category="input transport deferred" if "input byte ceiling exceeded" in str(exc).casefold() else "resume budget/request deferred"
            record_queue_status(row,jid,queue[jid][1].get("Evaluation fingerprint"),status+" | approved; "+category+": "+reason+review_note(work,jid))
            print("Resume deferred:",jid,reason,"requests:",client.calls,flush=True)
            # A global request/rate limit affects all jobs. An oversized payload
            # or an uncertain prior request affects this job only.
            if v16.remaining(client.summary())<=0 or client.calls>=client.cap or isinstance(exc,r.ac.RateDeferred):
                break
        except (ValueError,TypeError,KeyError) as exc:
            review+=1
            note=review_note(work,jid)
            record_queue_status(row,jid,queue[jid][1].get("Evaluation fingerprint"),status+" | resume review required: "+str(exc)[:150]+note,hold=True)
            print("Resume review required:",jid,phase,type(exc).__name__,str(exc)[:150],flush=True)
            # Keep going on job-specific validation failures.
    report_budget()
    print("Approved batch summary:",json.dumps({"approved":len(ids),"published":published,"deferred":deferred,"review_required":review,"usage":usage(client)},allow_nan=False),flush=True)
    screen.screen_sheet(ss)
    # Job-specific review holds and bounded deferrals are normal batch outcomes.
    # Infrastructure exceptions still propagate and fail the workflow.
    if ids and not published:
        print("::warning::No approved resumes published; inspect batch summary and review reasons",flush=True)
    if review or deferred:
        print("::warning::Some approved resumes remain pending; inspect batch summary",flush=True)

if __name__=="__main__":
    run()

