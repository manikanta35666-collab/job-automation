"""Offline and blinded text diagnostics. Input stays in the owner's workspace."""
import json,re,sys,statistics
from deployment.v12 import method_e_fast_quality as q
def benchmark(rows,facts):
    sources={x['id']:' '.join(map(str,x['values'])) for x in facts if x['employment_id'] in ('AG','AN','LB') and x['status']=='candidate_confirmed'}
    counts=[];candidates=0;paired=0
    for row in rows:
        pdf=row['pdf']
        parts=re.split(r'(?im)^\s*(?:core )?skills\s*$',pdf)
        if len(parts)!=2:continue
        skills=parts[1].split('Languages:')[0]
        counts.append(skills.count(',')+skills.count(':'))
        criteria=[dict(jd_text=s,classification='responsibility') for s in row['Job description'].splitlines() if s.strip()]
        options=q.headline_options({'job':row,'evidence':sources},criteria,lambda e,ids:e[ids[0]])
        candidates+=bool(options)
        if row.get('candidate_pdf'):paired+=1
    return dict(records=len(rows),parsed=len(counts),median_skills=statistics.median(counts) if counts else None,
                above_25=sum(c>25 for c in counts),headline_options=candidates,paired_pdfs=paired)
if __name__=='__main__':print(benchmark(json.load(open(sys.argv[1])),json.load(open(sys.argv[2]))))
