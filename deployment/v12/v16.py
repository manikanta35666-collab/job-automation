"""Offline prioritisation, evidence selection and operational reporting."""
from collections import Counter
import re
from datetime import datetime,timezone

# Category assignment is deterministic. Only anchored fit-assessor rows supply scores.
DIMENSIONS=[
 ('impact',20,r'impact|measur|outcome|track record|achiev|results|successfully'),
 ('seniority',10,r'years?|leadership|mentor|manag\w* teams?|senior'),
 ('commercial',10,r'revenue|profit|p&l|moneti[sz]|pricing|commercial|growth|retention|roi'),
 ('tools',5,r'jira|figma|tableau|looker|amplitude|mixpanel|confluence|postman|optimizely'),
 ('technical',10,r'apis?|integration|technical|engineer|sql|python|architecture|machine learning|llm'),
 ('customer',10,r'customer|user research|discovery|interviews?|enterprise|consumer'),
 ('domain',15,r'fintech|saas|mobile|platform|ai|marketplace|healthcare|travel|edtech|payments|b2b|b2c'),
 ('core',20,r'.*')]
def dimension(row):
    t=row.get('requirement') or row.get('jd_quote','')
    return next(k for k,w,rx in DIMENSIONS if re.search(r'\b(?:'+rx+')',t,re.I))
def weighted(rows,field):
    # Missing dimensions do not give free credit. Weight mandatory rows more heavily within each group.
    total=weight=0
    for name,w,_ in DIMENSIONS:
        pairs=[({'full':1,'partial':.5,'unknown':0,'absent':0}[r[field]],
                {'mandatory':3,'responsibility':2,'preferred':1}[r['classification']])
               for r in rows if r['classification']!='eligibility' and dimension(r)==name]
        if pairs:
            total+=w*sum(x*y for x,y in pairs)/sum(y for x,y in pairs)
            weight+=w
    return round(100*total/weight,1) if weight else 0

def priority(job,entry):
    # Existing verified assessment first. Local relevance stays a triage signal.
    try:
        from deployment.v12.intake_v15 import VERSION as fit_version
        from deployment.v12.review_policy import CLAUDE_VERSION, approval
        if (entry.get('Evaluation version') in (fit_version,CLAUDE_VERSION) or approval(job,entry)) and str(entry.get('Match score','')).strip():
            return (0,-float(entry['Match score']))
        return (1,-sum(x[0] for x in focus(job)),-float(job.get('Relevance score') or 0))
    except (TypeError,ValueError):return (2,0)

def evidence_plan(criteria,plan,data):
    by={r['requirement_id']:r for r in plan['semantic_matches']}
    output=[]
    for c in criteria:
        if c['classification']=='eligibility':continue
        row=by[c['id']]
        ids=row['evidence_ids'] if row['status']=='supported' else []
        anchors=set(ids)
        for k in ids:anchors.update(data['evidence'][k].get('facts_ids',[]))
        mids=[k for k,m in data['metrics'].items() if m['evidence_id'] in anchors
              and m.get('automatic_generation_allowed',True) and any(
              data['evidence'][i].get('role')==m['employment_id'] for i in ids)]
        output.append(dict(requirement=c['id'],priority=c['classification'],status=row['status'],
                           evidence_ids=ids,metric_candidates=mids))
    return sorted(output,key=lambda x:['mandatory','responsibility','preferred'].index(x['priority']) if x['priority'] in ('mandatory','responsibility','preferred') else 3)

def remaining(summary):
    return min(float(summary['day_remaining_usd']),float(summary['month_remaining_usd']))

def capacity(ss,summary,count,table):
    ws=table(ss,'V16 Budget',['Updated UTC','Day USD left','Month USD left','Uncertain requests','Approved queue','Planning estimate USD','Estimated capacity','Status'])
    left=max(0,remaining(summary))
    # Planning reserve only. The client's durable reservation is authoritative.
    row=[datetime.now(timezone.utc).isoformat(),summary['day_remaining_usd'],summary['month_remaining_usd'],
         summary.get('uncertain_requests',0),count,round(.40*count,2),min(count,int(left/.40+1e-8)),
         'Budget exhausted' if left<=0 else 'Request limits apply']
    ws.update(range_name='A2:H2',values=[row],value_input_option='RAW')

def outcome_rows(rows):
    counts=Counter()
    for r in rows:
        a,o=r.get('Application Status',''),r.get('Latest outcome','')
        mismatch=(a=='Applied' and (not o or o.startswith('Not applied'))) or (
            a in ('Interview','Rejected') and o!=a) or (
            a=='Not applied' and o and not o.startswith('Not applied'))
        outcome='Check submission' if mismatch else o or 'Unknown'
        if r.get('Verdict')=='No resume PDF in Drive' and r.get('Resume File ID'):outcome='Check PDF link'
        counts[r.get('Verdict') or 'Unscored',outcome]+=1
        if outcome.startswith('Check'):yield [r['Job ID'],a,o,outcome,1]
    for (verdict,outcome),n in sorted(counts.items()):yield ['Summary',verdict,outcome,'Observed only',n]

def dashboard(ss,table):
    # Derived report only. Never infer a submission from a missing email.
    data=ss.worksheet('Applications').get('A1:AO')
    if not data or not {'Job ID','Latest outcome','Application Status','Verdict'}<=set(data[0]):return
    rows=list(outcome_rows(dict(zip(data[0],r)) for r in data[1:] if r and r[0]))
    ws=table(ss,'V16 Outcomes',['Job ID or summary','Status or verdict','Outcome','Review','Count'])
    n=max(len(ws.get_all_values())-1,len(rows))
    if n>ws.row_count-1:ws.add_rows(n-ws.row_count+1)
    if n:ws.update(range_name=f'A2:E{n+1}',values=rows+[['']*5]*(n-len(rows)),value_input_option='RAW')

# The profile is a retrieval hint. A topic hit is never eligibility or a match score.
FOCUS=[
 ('Mobile products',r'mobile|ios|android|react native','AG-14 AG-42 AG-20'),
 ('Technical product delivery',r'technical product|technical program|api integrations?','LB-02 LB-03 LB-13 AG-04'),
 ('Marketplace',r'marketplaces?|two.sided|matching|recruiters?','AG-02 AG-19 AG-29'),
 ('AI platforms',r'mlops|ai platform|machine learning|model evaluation','AN-01 AN-04 AN-09'),
 ('AI products',r'ai|genai|artificial intelligence','AG-03 AG-05 AN-04'),
 ('Conversational AI',r'chatbots?|conversational ai|ai agents?|rag|llms?|generative ai','AG-24 AG-05 AG-40 AG-44'),
 ('Commercial growth',r'moneti[sz]ation|retention|subscriptions?|pricing|revenue','AG-12 AG-16 AG-09'),
 ('Payments',r'payments?|billing|collections?|reconciliation','AG-09 AG-43 AG-23'),
 ('Fintech',r'fintech|banking|credit risk|lending','LB-01 LB-09 LB-11'),
 ('Enterprise SaaS',r'enterprise|b2b|saas|key accounts?','AN-05 AN-10 LB-06'),
 ('Platforms',r'platform|apis?|integration|infrastructure','LB-11 LB-12 LB-13'),
 ('Data products',r'data products?|analytics|etl|data platform','LB-02 LB-03 LB-12'),
 ('Experimentation',r'growth|conversion|experimentation|a/b testing','AG-13 AG-25 AG-41'),
 ('Leadership',r'product lead|senior product|team leadership|mentoring','AG-01 AG-31 LB-07'),
 ('Founding and strategy',r'founding|founder|portfolio|strategy|business case','AG-01 AG-12 AG-32'),
 ('Ownership and operations',r'product owner|product operations|kanban|scrum|delivery','AG-07 AG-37 AG-38')]
def focus(job,allowed=None):
    title=job.get('Title','')
    jd=job.get('Job description','')
    ranked=[]
    for label,pat,ids in FOCUS:
        rx=re.compile(r'\b(?:'+pat+r')\b',re.I)
        score=10*bool(rx.search(title))+min(5,len(rx.findall(jd)))
        keys=['F-'+k for k in ids.split() if allowed is None or 'F-'+k in allowed]
        if score and keys:ranked.append((score,label,keys))
    return sorted(ranked,reverse=True)[:3]

def diagnostics(ss,table,jid,result,quality,entry):
    ws=table(ss,'V16 Resume Audit',['Job ID','Writer','Knowledge','Engine','PDF SHA256','Editorial','Original score','Final score','Manual review','Omissions','Missing requirements','Fit','Estimate USD','Updated UTC'])
    a=quality['first']
    keys=ws.col_values(1)
    row=keys.index(jid)+1 if jid in keys else len(keys)+1
    if row>ws.row_count:ws.add_rows(100)
    ws.update(range_name=f'A{row}:N{row}',values=[[jid,quality['version'],result['knowledge_version'],result['engine_hash'],result['pdf_sha256'],quality['editorial'],
        quality['pre_editorial']['total'],a['total'],bool(result.get('owner_review_required')),
        ' | '.join(a.get('omitted_confirmed_evidence',[]))[:2000],' | '.join(a.get('must_haves_missing',[]))[:2000],entry.get('Match score',''),.40,datetime.now(timezone.utc).isoformat()]],value_input_option='RAW')
