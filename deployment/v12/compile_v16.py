"""Compile the six writer inputs from a private archive. Never include practice or review records."""
import hashlib,json,sys,zipfile
from pathlib import Path
NAMES='confirmed_facts confirmed_metrics master_profile projects role_strategies tailoring_rules'.split()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def index(rows,key):
    result={r[key]:r for r in rows}
    require(len(rows)==len(result) and all(result),'Invalid or duplicate ID')
    return result
def compile_bundle(src,out):
    with zipfile.ZipFile(src) as z:
        data={}
        for name in NAMES:
            path='production/'+name+'.json'
            require(z.namelist().count(path)==1,path)
            data[name]=json.loads(z.read(path))
    facts=index(data['confirmed_facts'],'id')
    metrics=index(data['confirmed_metrics'],'id')
    projects=index(data['projects'],'project_id')
    require('personal_information' not in data['master_profile'],'Identity belongs in private baseline')
    require(all(f['status']=='candidate_confirmed' for f in facts.values()),'Unknown evidence status')
    for m in metrics.values():
        require(m['employment_id']==facts[m['evidence_id']]['employment_id'],'Cross-employer metric')
        require(type(m['automatic_generation_allowed']) is bool,'Missing usage policy')
        if m['automatic_generation_allowed']:
            require(m['status']=='candidate_confirmed','Unconfirmed metric')
    for p in projects.values():
        require(all(facts[k]['employment_id']==p['employment_id'] for k in p['evidence_ids']),'Project mismatch')
    with zipfile.ZipFile(out,'w') as z:
        for name,record in data.items():
            z.writestr(zipfile.ZipInfo(name+'.json'),json.dumps(record,ensure_ascii=False,separators=(',',':')).encode())
    return hashlib.sha256(Path(out).read_bytes()).hexdigest()
if __name__=='__main__':print(compile_bundle(*sys.argv[1:]))
