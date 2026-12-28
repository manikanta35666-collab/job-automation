from job_filter import classify_role, normalize_title, STUDENT_ROLES, MANUFACTURING_ROLES, UNRELATED_ROLES
from deployment.v12.simple_screen import mandatory_german
from local_scoring import score_local as score_job
from vacancy_identity import canonical_url, collapse_exact, jd_hash, exact_keys, ats_identity
from urllib.parse import urlsplit
import time, threading
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import csv, os, re, json, hashlib, logging, argparse
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import requests
from bs4 import BeautifulSoup
logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
HEADERS=[
    'ID', 'Company', 'Title', 'Location',
    'URL', 'Source', 'Language flag',
    'Discovered UTC', 'Status',
    'Role category', 'Seniority',
    'Language evidence', 'Experience mentioned',
    'Matched keywords', 'Relevance score',
    'Priority', 'Job description'
]
GERMAN=re.compile(r'(fluent|native|business.fluent|professional proficiency|b2|c1|c2).{0,35}german|german.{0,45}(required|mandatory|fluent|b2|c1|c2)|verhandlungssicher.{0,30}deutsch|fließend.{0,30}deutsch',re.I)
LOCAL=threading.local()
from geography import location_fit, commute_area, MARKER
from jd_quality import lever_full, location_from_jd, discovery_location, health, clean
from collections import Counter
def get(url,params=None):
 if not hasattr(LOCAL,"session"):
  LOCAL.session=requests.Session()
  retry=Retry(total=2,connect=2,read=1,status=2,backoff_factor=1,status_forcelist=(429,500,502,503,504),allowed_methods=("GET",),respect_retry_after_header=True)
  LOCAL.session.mount("https://",HTTPAdapter(max_retries=retry))
  LOCAL.session.headers["User-Agent"]="PersonalJobTracker/1.0"
 r=LOCAL.session.get(url,params=params,timeout=(8,20))
 r.raise_for_status()
 return r

def polite(call,*args,**kwargs):
 """One request; if the site says it is too busy (429), wait as long as it asks, up to a minute, and try once more."""
 r=call(*args,**kwargs)
 if r.status_code==429:
  wait=r.headers.get("Retry-After","")
  time.sleep(min(int(wait),60) if wait.isdigit() else 30)
  r=call(*args,**kwargs)
 r.raise_for_status()
 return r

def workday(board,limit=40):
 """Student jobs from an employer's public Workday career site. board: "<tenant>.<data centre>:<site>"."""
 host,site=board.split(":",1); base=f"https://{host}.myworkdayjobs.com/wday/cxs/{host.split('.')[0]}/{site}"
 out=[]; seen=set()
 for query in ("Werkstudent","Working Student"):
  for offset in range(0,limit,20):
   r=polite(requests.post,f"{base}/jobs",json={"appliedFacets":{},"limit":20,"offset":offset,"searchText":query},
                   headers={"User-Agent":"PersonalJobTracker/1.0","Accept":"application/json"},timeout=(8,20))
   page=r.json().get("jobPostings") or []
   for j in page:
    path,title=j.get("externalPath") or "",j.get("title") or ""
    if not path or path in seen or not STUDENT_ROLES.search(normalize_title(title)):continue
    seen.add(path)
    # Read only adverts that can be in reach; "2 Locations" does not say where, so read those too.
    where=j.get("locationsText") or ""
    if not commute_area(where) and not re.search(r"\d+ (?:locations|standorte)",where,re.I):continue
    time.sleep(1)
    info=polite(requests.get,base+path,headers={"User-Agent":"PersonalJobTracker/1.0","Accept":"application/json"},timeout=(8,20)).json().get("jobPostingInfo") or {}
    description=clean(info.get("jobDescription") or "")
    location=", ".join([info.get("location") or j.get("locationsText") or ""]+list(info.get("additionalLocations") or []))
    # "Working Student (f/m/d)" alone says nothing about the work, so name the field the advert gives.
    if classify_role(title)=="Excluded" and not UNRELATED_ROLES.search(normalize_title(title)):
     field=MANUFACTURING_ROLES.search(description)
     if field:title=f"{title} - {field.group(0)}"
    url=info.get("externalUrl") or f"https://{host}.myworkdayjobs.com/{site}{path}"
    out.append((title,location+(", Germany" if commute_area(location) else ""),url,description))
   if len(page)<20:break
   time.sleep(1)
 return out

def fetch(row):
 s,c,b=(row[k].strip() for k in ('source','company','board')); out=[]
 def add(t,l,u,d):
  if isinstance(l,list): l=', '.join(str(x) for x in l)
  if u and t: out.append((c,t,str(l or ''),u,s,clean(d)))
 if s=='greenhouse':
  region,b=b.split(":",1) if ":" in b else ("global",b)
  host="boards-api.eu.greenhouse.io" if region=="eu" else "boards-api.greenhouse.io"
  public="job-boards.eu.greenhouse.io" if region=="eu" else "boards.greenhouse.io"
  from urllib.parse import parse_qs
  for j in get(f'https://{host}/v1/boards/{b}/jobs?content=true').json()['jobs']:
   u=j.get('absolute_url') or ""
   jid=str(j.get("id",""))
   # Preserve unrelated custom URLs; only convert a native URL or its
   # explicit matching gh_jid alias, so previously applied jobs stay deduped.
   if jid.isdigit() and (ats_identity(u) or parse_qs(urlsplit(u).query).get("gh_jid")==[jid] or not u):
    u=f"https://{public}/{b}/jobs/{jid}"
   add(j['title'],j.get('location',{}).get('name'),u,j.get('content'))
 elif s in ('lever','lever-eu'):
  host='api.eu.lever.co' if s=='lever-eu' else 'api.lever.co'
  for skip in range(0,2000,100):
   page=get(f'https://{host}/v0/postings/{b}',params={'mode':'json','skip':skip,'limit':100}).json()
   for j in page:
    cat=j.get('categories') or {}
    loc=cat.get('allLocations') or cat.get('location') or ''
    add(j['text'],loc,j.get('hostedUrl'),lever_full(j))
   if len(page)<100: break
 elif s=='ashby':
  for j in get(f'https://api.ashbyhq.com/posting-api/job-board/{b}').json()['jobs']:
   loc=[j.get('location','')]+[x.get('location','') for x in (j.get('secondaryLocations') or []) if isinstance(x,dict)]
   add(j['title'],loc,j.get('jobUrl'),j.get('descriptionPlain') or j.get('descriptionHtml'))
 elif s=='personio':
  soup=BeautifulSoup(get(f'https://{b}.jobs.personio.de/xml?language=en').content,'xml')
  for j in soup.find_all('position'):
   val=lambda k: j.find(k).get_text(strip=True) if j.find(k) else ''
   add(val('name'),val('office'),f'https://{b}.jobs.personio.de/job/{val("id")}',j.get_text(' ',strip=True))
 elif s=='smartrecruiters':
  base=f'https://api.smartrecruiters.com/v1/companies/{b}/postings'
  for offset in range(0,2000,100):
   data=get(base,params={'limit':100,'offset':offset,'country':'de'}).json()
   page=data.get('content',[])
   for j in page:
    loc=j.get('location') or {}
    location=', '.join(str(loc.get(k) or '') for k in ('city','region','country'))
    if str(loc.get('country','')).upper()=='DE':location+=', Germany'
    if loc.get('remote'):location+=', Remote'
    if classify_role(j.get('name',''))=='Excluded' or (not location_fit(location) and not loc.get("remote")):continue
    jid=str(j.get('id') or '')
    if not jid:continue
    detail=get(f'{base}/{jid}').json()
    sections=(detail.get('jobAd') or {}).get('sections') or {}
    description='\n'.join(str(v.get('text','')) for v in sections.values() if isinstance(v,dict))
    if not description.strip():continue
    add(j.get('name'),location,f'https://jobs.smartrecruiters.com/{b}/{jid}',description)
    time.sleep(.25)
   if len(page)<100 or offset+len(page)>=int(data.get('totalFound',offset+len(page))):break
 elif s=='workday':
  for title,location,url,description in workday(b):add(title,location,url,description)
 else: raise ValueError(f'Unsupported source {s}')
 return out

def arbeitnow():
 out=[]; url='https://www.arbeitnow.com/api/job-board-api'; visited=set()
 for page in range(10):
  if not url or url in visited:break
  if urlsplit(url).hostname not in ("www.arbeitnow.com","arbeitnow.com"):raise ValueError("Unexpected pagination host")
  visited.add(url)
  try:data=get(url).json()
  except requests.RequestException:
   if not out:raise
   logging.warning("Arbeitnow stopped after %d pages; retaining fetched jobs",page)
   break
  for j in data.get('data',[]):
   out.append((j['company_name'],j['title'],j['location'],j['url'],'arbeitnow',clean(j.get('description',''))))
  url=(data.get('links') or {}).get('next')
  logging.info("Arbeitnow page %d: cumulative %d",page+1,len(out))
  if not url:break
  time.sleep(.5)
 return out

def external_jobs(path="external_jobs.csv"):
 """User-provided job descriptions from alerts/manual research; no site scraping."""
 if not os.path.exists(path):return []
 out=[]
 with open(path,newline='',encoding='utf-8-sig') as f:
  for row in csv.DictReader(f):
   if not all(row.get(k,'').strip() for k in ("company","title","location","url","description","source")):continue
   if not canonical_url(row["url"]):continue
   out.append(tuple(row[k] for k in ("company","title","location","url","source","description")))
 return out

INBOX_TAB="LinkedIn Inbox"
INBOX_HEADERS=["Company","Job Title","Location","Job URL","Job Description","Source","Added","Notes"]
def sheet_inbox():
 """Jobs staged in the owner's Sheet: the hidden "LinkedIn Inbox" tab (filled by the morning LinkedIn scan)
 and "Manual Jobs" rows that carry a full job description. Read-only here; Jobs rows are written by sheets_sync."""
 if not os.environ.get('GOOGLE_SERVICE_ACCOUNT_JSON') or not os.environ.get('GOOGLE_SHEET_ID'):return []
 out=[]
 try:
  import gspread
  gc=gspread.service_account_from_dict(json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']))
  ss=gc.open_by_key(os.environ['GOOGLE_SHEET_ID'])
  for tab,cols in ((INBOX_TAB,("Company","Job Title","Location","Job URL","Job Description","Source")),
                   ("Manual Jobs",("Company","Job Title","Location","Job URL","Job Description",None))):
   try:values=ss.worksheet(tab).get_all_values()
   except Exception:continue
   if not values:continue
   head=values[0]
   for raw in values[1:]:
    row=dict(zip(head,raw))
    if tab=="Manual Jobs":
     action,status=row.get("Action","").strip(),row.get("Processing Status","").strip()
     if action=="Hold" or not status.startswith("LinkedIn scan"):continue  # explicit manual intake is handled by V15 reconciliation
    c,t,l,u,d=(str(row.get(k,"")).strip() for k in cols[:5])
    src=(row.get(cols[5],"") if cols[5] else "")or("LinkedIn (Apify)" if tab==INBOX_TAB or str(row.get("Processing Status","")).startswith("LinkedIn scan") else "Manual")
    if c and t and canonical_url(u) and len(BeautifulSoup(d,"html.parser").get_text(" ",strip=True))>=300:
     out.append((c,t,l,u,src,d))
  logging.info("Sheet inbox jobs: %d",len(out))
 except Exception as e:logging.warning("Sheet inbox failed: %s",type(e).__name__)
 return out

def main():
 p=argparse.ArgumentParser(); p.add_argument('--dry-run',action='store_true'); a=p.parse_args()
 # Production supplies the tracker credentials. Validate live data before
 # spending minutes on source requests; offline dry runs remain supported.
 if a.dry_run and os.environ.get('GOOGLE_SERVICE_ACCOUNT_JSON') and os.environ.get('GOOGLE_SHEET_ID'):
  from sheets_sync import connect, validate_jobs_snapshot, JOB_HEADERS
  validate_jobs_snapshot(connect().worksheet("Jobs").get_all_values(), JOB_HEADERS)
 with open('companies.csv',newline='',encoding='utf-8') as f: companies=list(csv.DictReader(f))
 if os.environ.get('GOOGLE_SERVICE_ACCOUNT_JSON') and os.environ.get('GOOGLE_SHEET_ID'):
  from sheets_sync import connect
  from employer_registry import expand
  values=connect().worksheet("Jobs").get_all_values()
  companies=expand(companies,[dict(zip(values[0],r)) for r in values[1:]]) if values else companies
 jobs=external_jobs()+sheet_inbox(); failures=0
 try: jobs.extend(arbeitnow())
 except Exception as e: logging.warning('Arbeitnow failed: %s',type(e).__name__); failures+=1
 board_jobs=[]
 def safe(row):
  try: return fetch(row),0
  except Exception as e: logging.warning('%s failed: %s %s',row['company'],type(e).__name__,getattr(getattr(e,'response',None),'status_code','')); return [],1
 with ThreadPoolExecutor(max_workers=8) as pool:
  for result,failed in pool.map(safe,companies): jobs.extend(result); failures+=failed
 if os.environ.get('JOB_BOARDS','1')!='0':
  from job_boards import all_boards
  board_jobs,board_failures=all_boards(); failures+=board_failures
 # Prefer official listings over aggregator aliases, even if an aggregator has a longer summary.
 official_sources={'greenhouse','lever','lever-eu','ashby','personio','smartrecruiters','workday'}
 official_keys={k for c,t,l,u,s,d in jobs if s in official_sources and str(d).strip() for k in exact_keys({'URL':u})}
 jobs.extend(r for r in board_jobs if not official_keys.intersection(exact_keys({'URL':r[3]})))
 if not jobs: raise RuntimeError('All sources failed or returned no vacancies')
 candidates=[]; now=datetime.now(timezone.utc).isoformat()
 rejected=Counter(); source_counts=Counter()
 for c,t,l,u,s,d in jobs:
  if classify_role(t)=='Excluded':rejected['outside target roles']+=1;continue
  if not canonical_url(u):rejected['invalid URL']+=1;continue
  geo=discovery_location({'Location':l,'Job description':d,'Source':s})
  if not geo:rejected['outside Germany or unknown location']+=1;continue
  if not commute_area(l):rejected['outside the Berlin area']+=1;continue
  if mandatory_german(d):rejected['explicit mandatory advanced German']+=1;continue
  d=str(d or '')
  result=score_job(t,l,d)
  source_counts[s]+=1
  if s=="freehire-summary":
   result["Priority"]="Manual review"
  if geo!="Germany":
   result["Priority"]="Manual review"
   result["Language evidence"]=result["Language evidence"] if MARKER in result["Language evidence"] else (MARKER+" | "+result["Language evidence"])[:2000]
  key=hashlib.sha256(("url|"+canonical_url(u)).encode()).hexdigest()[:24]
  row=[key,c,t,l,u,s,result['Language flag'],now,'New',result['Role category'],result['Seniority'],result['Language evidence'],result['Experience mentioned'],result['Matched keywords'],result['Relevance score'],result['Priority'],d[:45000]]
  candidates.append(dict(zip(HEADERS,row)))
 rows=[[j[h] for h in HEADERS] for j in collapse_exact(candidates)]
 logging.info("Discovery candidates before exact dedup: %d; after: %d",len(candidates),len(rows))
 logging.info("Discovery source intake: %s; excluded by reason: %s",dict(source_counts),dict(rejected))
 if a.dry_run:
  with open('preview.csv','w',newline='',encoding='utf-8') as f: csv.writer(f).writerows([HEADERS]+rows)
 else:
  import gspread
  gc=gspread.service_account_from_dict(json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']))
  sh=gc.open_by_key(os.environ['GOOGLE_SHEET_ID']).sheet1
  if not sh.row_values(1): sh.append_row(HEADERS,value_input_option='RAW')
  elif sh.row_values(1)!=HEADERS: raise RuntimeError('Unexpected sheet headers')
  existing=set(sh.col_values(1)); rows=[r for r in rows if r[0] not in existing]
  if rows: sh.append_rows(rows,value_input_option='RAW')
 logging.info('Fetched %d; new matching rows %d; source failures %d',len(jobs),len(rows),failures)
if __name__=='__main__': main()
