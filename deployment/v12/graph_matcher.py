"""Deterministic capability matcher, experimental. No network, no semantic entailment.
Structured input is authoritative only if its parser has established complete scope.
Raw parser deliberately supports limited templates; all unresolved clauses are preserved.
"""
import re,json,hashlib,collections
from pathlib import Path
def norm(s):return ' '.join(re.findall(r'[\w+#]+',s.casefold()))
VERSION='12.2.2-dev1'
POS={'direct','partial','transferable'}
MODES={'familiarity','practice','hands_on','ownership'}
class Matcher:
 def __init__(self,graph):
  self.g=graph;self.c=graph['capabilities'];self.alias=collections.defaultdict(set)
  for cid,c in self.c.items():
   for a in c['aliases']:self.alias[a].add(cid)
  self.pattern=re.compile(r'(?<!\w)(?:'+'|'.join(re.escape(x) for x in sorted(self.alias,key=lambda a:(-len(a),a)))+r')(?!\w)')
 def result(self,status,ids=(),reason='',**kw):return {'status':status,'evidence_ids':list(dict.fromkeys(ids)),'reason':reason,**kw}
 def atom(self,a):
  """Strict typed atom. All unrecognized modifiers are fail-closed."""
  allowed={'capability_id','mode','role_id','product','domain','min_months','proficiency','unresolved','negated','condition','accept_transferable'}
  if any(k in a and a[k] is not None and not isinstance(a[k],str) for k in ('capability_id','mode','role_id','product','domain','proficiency')):return self.result('unknown',reason='Malformed atom scope.')
  if 'accept_transferable' in a and type(a['accept_transferable']) is not bool:return self.result('unknown',reason='Malformed transfer policy.')
  if set(a)-allowed or a.get('unresolved') or a.get('negated') or a.get('condition'):return self.result('unknown',reason='Unresolved constraint or condition.')
  cid=a.get('capability_id');mode=a.get('mode','practice')
  if cid not in self.c or mode not in MODES:return self.result('unknown',reason='Unrecognized capability or involvement depth.')
  c=self.c[cid];r=c['records'];role=a.get('role_id');product=a.get('product');domain=a.get('domain');months=a.get('min_months');prof=a.get('proficiency')
  if role:r=[x for x in r if x['role_id']==role]
  if product:r=[x for x in r if x['product'] and norm(x['product'])==norm(product)]
  if domain:r=[x for x in r if norm(domain) in {norm(v) for v in x.get('verified_domains',[])}]
  if not r:
   absent=[x for x in c['limitations'] if x['classification']=='confirmed_absent' and role and x['role_id']==role and not product and not domain]
   if absent and mode in {'practice','hands_on','ownership'}:return self.result('missing',[x['evidence_id'] for x in absent],'Explicitly confirmed absence in requested role/action.')
   if a.get('accept_transferable') and mode in {'practice','familiarity'} and not any(v is not None for v in (role,product,domain,months,prof)):
    for link in c.get('transferable_from',[]):
     adjacent=self.atom({'capability_id':link['capability_id'],'mode':mode})
     if adjacent['status']=='direct':return self.result('transferable',adjacent['evidence_ids'],link['reason'])
   return self.result('unknown',reason='No confirmed evidence in requested role/product/domain scope.')
  # Familiarity is supported by practice, ownership or hands-on; practice is supported by actual ownership or hands-on.
  def supports(x):
   m=set(x['modes']);return mode in m or (mode=='familiarity' and bool(m)) or (mode=='practice' and bool(m&{'hands_on','ownership'}))
  qualified=[x for x in r if supports(x)]
  if not qualified:
   # Explicit absence is role-specific and action-specific. Never globalize it.
   # Kubernetes limitation is for deployment/config/admin, not all hands-on actions.
   return self.result('unknown',reason='Required involvement depth is not confirmed.',related_evidence_ids=list(dict.fromkeys(x['evidence_id'] for x in r)))
  if prof is not None:return self.result('unknown',reason='No verified proficiency rating for requested level.',related_evidence_ids=list(dict.fromkeys(x['evidence_id'] for x in qualified)))
  if months is not None:
   if type(months) is not int or months<0:return self.result('unknown',reason='Invalid duration constraint.')
   qualified=[x for x in qualified if x['verified_capability_months'] is not None and x['verified_capability_months']>=months]
   if not qualified:return self.result('unknown',reason='Capability duration is unverified; employment dates are not skill duration.')
  return self.result('direct',[x['evidence_id'] for x in qualified],f'Confirmed {mode} evidence for {cid}; required scope checked.',records=[{'role_id':x['role_id'],'evidence_id':x['evidence_id'],'source_value':x['source_value']} for x in qualified])
 def structured(self,node):
  """AND/OR tree. No cross-role synthesis when same-role scope is explicitly required.
  Explicit scoped negatives are accepted only for precisely identified actions."""
  if not isinstance(node,dict):return self.result('unknown',reason='Invalid requirement tree.')
  if node.get('op')=='atom':return self.atom({k:v for k,v in node.items() if k!='op'})
  op=node.get('op');children=node.get('children')
  if op not in {'and','or'} or set(node)-{'op','children','same_role'} or not isinstance(children,list) or not children or any(not isinstance(x,dict) for x in children) or ('same_role' in node and type(node['same_role']) is not bool):return self.result('unknown',reason='Unsupported logical structure.')
  if node.get('same_role'):
   # Only direct same-role evidence may clear; no union of unrelated roles or ambiguous recursive scopes.
   if any(x.get('op')!='atom' for x in children):return self.result('unknown',reason='Nested same-role scope unsupported.')
   candidates=[]
   for role in self.g['roles']:
    if any(x.get('role_id') not in (None,role) for x in children):continue
    rows=[self.structured({**x,'role_id':role}) for x in children];candidates.append(self.combine(op,rows))
   direct=next((x for x in candidates if x['status']=='direct'),None)
   return direct or self.result('unknown',reason='Same-role combination not fully supported.')
  return self.combine(op,[self.structured(x) for x in children])
 def combine(self,op,rows):
  st=[x['status'] for x in rows];ids=[i for x in rows if x['status'] in POS for i in x['evidence_ids']];neg=[i for x in rows if x['status']=='missing' for i in x['evidence_ids']]
  if op=='and':
   if all(s=='direct' for s in st):return self.result('direct',ids,'All explicit conjuncts supported.')
   if 'missing' in st:return self.result('missing',neg,'A required conjunct is explicitly unmet.')
   if any(s in POS for s in st):return self.result('partial',ids,'Only a subset of explicit conjuncts supported.')
  else:
   if 'direct' in st:return self.result('direct',next(x['evidence_ids'] for x in rows if x['status']=='direct'),'A complete explicit alternative is supported.')
   if all(s=='missing' for s in st):return self.result('missing',neg,'All alternatives explicitly unmet.')
   if any(s in POS for s in st):return self.result('partial',ids,'Some evidence for an alternative; no complete alternative confirmed.')
  return self.result('unknown',reason='No complete supported capability assessment.')
 def raw(self,quote):
  q=quote.strip().lstrip('-• ').strip();n=norm(q)
  unknown=lambda reason:self.result('unknown',reason=reason)
  # Language and location remain separate from professional matching. Never clear a job globally.
  if re.search(r'\b(?:security clearance|work authorization|work permit|right to work|visa sponsorship|arbeitserlaubnis|aufenthaltstitel)\b',n):return unknown('Authorization/clearance unconfirmed.')
  if re.search(r'\b(?:if|unless|except|provided|without|not|no|kein\w*|falls|sofern|ohne|nicht|keine)\b',n):return unknown('Negation or conditional scope needs structured parsing.')
  german=bool(re.search(r'\b(?:german|deutsch\w*)\b',n));english=bool(re.search(r'\b(?:english|englisch\w*)\b',n))
  if german or english:
   if re.search(r'\b(?:or|oder|alternatively)\b',n):return unknown('Language alternatives unparsed.')
   if german and (re.search(r'\b(?:b2|c1|c2|verhandlungssicher|fließend|muttersprache|business fluent|fluent in english and german|fluent in german)\b',n)):
    # explicit German level or shared fluency only; no ambiguous attachment of another language's level
    if not english or re.search(r'(?:german|deutsch\w*)\s+(?:at\s+)?(?:level\s+)?(?:b2|c1|c2)|(?:b2|c1|c2)\s+(?:level\s+)?(?:proficiency\s+in\s+)?german|(?:business fluent|fluent)\s+in\s+english\s+and\s+german|verhandlungssicher\s+auf\s+deutsch',n):return self.result('missing',['P-LANGUAGE'],'Explicit German level exceeds declared B1.')
   if not german and re.fullmatch(r'(?:language )?(?:our working language is english|english|professional (?:working )?proficiency in english|working proficiency in english)',n):return self.result('direct',['P-LANGUAGE'],'Ordinary professional English supported.')
   if german and not english and re.fullmatch(r'(?:german|deutsch) (?:at )?(?:level )?b1',n):return self.result('direct',['P-LANGUAGE'],'Declared German B1 meets explicit level.')
   if german and not english and re.fullmatch(r'german (?:strongly )?preferred|deutsch ist ein (?:starkes )?plus',n):return self.result('partial',['P-LANGUAGE'],'German B1 is some relevant proficiency; preferred depth unspecified.')
   return unknown('Language level or compound requirement not fully resolved.')
  if re.search(r'\b(?:on site|onsite|hybrid|remote|based in|relocation|standort|vor ort|umzug|wohnsitz)\b',n):return unknown('Attendance and location need separate explicit screening; current residence is not willingness to relocate.')
  if re.search(r'\b(?:degree|studium|abschluss|certif\w*|zertifikat)\b',n):return unknown('Credential or equivalent scope requires explicit parsing.')
  # Duration: declared general years, and broad PM-family experience only when
  # all main professional roles belong to that family. Exact designation or
  # capability-specific experience is not inferred from employment dates.
  if re.search(r'\b(?:years?|yrs?|jahre?n?|months?|monate?n?)\b',n):
   m=re.fullmatch(r'(?:at least |minimum of |must )?(\d+)\+? (?:years?|yrs?) (?:of )?(?:general |professional )?(?:work )?experience',n)
   if m:return self.result('direct' if self.g['profile']['declared_general_experience_years']>=int(m[1]) else 'missing',['P-EXPERIENCE'],'Declared general experience compared with explicit minimum.')
   m=re.match(r'^(?:at least |minimum of |must )?(\d+)\+? (?:years?|yrs?) (?:of )?(?:professional |work )?(?:experience )?(?:in )?product management(?: experience)?(?: |$)',n)
   pm_roles=all('product manager' in norm(x['title']) for x in self.g['roles'].values())
   if m and pm_roles:
    tail=n[m.end():].strip();years=self.g['profile']['declared_general_experience_years'];minimum=int(m[1])
    if minimum>years and not re.search(r'\b(?:or|oder)\b',tail):return self.result('missing',['P-EXPERIENCE'],'Declared general product-role experience falls below minimum.')
    if minimum<=years and not tail:return self.result('direct',['P-EXPERIENCE'],'Declared general experience across Product Manager/Associate Product Manager roles meets broad PM minimum.')
    if minimum<=years and re.match(r'^(?:including|with)\b',tail) and not re.search(r'\b(?:or|oder)\b',tail):return self.result('partial',['P-EXPERIENCE'],'Broad PM minimum supported; specific additional scope unconfirmed.')
   return unknown('Specific duration or multi-part experience condition not established.')
  # Strip only explicit preference markers and non-substantive requirement syntax.
  q=re.sub(r'^(?:nice[- ]to[- ]have|bonus|must[- ]have|required|preferred)\s*:\s*','',q,flags=re.I)
  q=re.sub(r'\s+(?:is a (?:strong |big )?plus|is (?:strongly )?preferred|is required|would be (?:a plus|valuable)|ist ein (?:zusätzliches |starkes )?plus)\s*[.!]*$','',q,flags=re.I)
  q=q.strip(' .!')
  # Standalone atomic lookup with explicit depth. No general fuzzy matching.
  def atom_text(s,default_mode='practice'):
   t=norm(s);mode=default_mode
   if re.search(r'\b(?:expert\w*|advanced|deep|extensive|strong expertise|proficiency|proficient|fortgeschritten|fundiert\w*|ausgezeichnet)\b',t):return unknown('Requested proficiency or depth unverified.')
   pref=[(r'^(?:familiarity with|knowledge of|basic knowledge of|exposure to|kenntnisse in|grundkenntnisse in|vertraut mit) ','familiarity'),(r'^(?:hands on experience (?:with|in)|hands on|praktische erfahrung mit) ','hands_on'),(r'^(?:ownership of|owned|owning|verantwortung für) ','ownership'),(r'^(?:prior experience (?:with|in)|experience (?:with|in|of|working with)|some experience (?:with|in|working with)|background in|erfahrung (?:mit|in)|praktische erfahrung in) ','practice')]
   for p,m in pref:
    if re.search(p,t):t=re.sub(p,'',t);mode=m;break
   t=re.sub(r' (?:experience|knowledge|familiarity|erfahrung|kenntnisse)$','',t)
   ids=self.alias.get(t,set())
   if len(ids)==1:return self.atom({'capability_id':next(iter(ids)),'mode':mode})
   return unknown('Unresolved atomic wording: '+t[:100])
  # An explicit professional-use template has a bounded capability object.
  used=re.fullmatch(r'(?:proven track record of )?(?:applying|using) (.+?) in (?:real operating|professional|work) environments',q,flags=re.I)
  if used:
   tested=atom_text(used[1]);
   if tested['status']=='direct':return tested
  direct=atom_text(q)
  if direct['status']!='unknown':return direct
  # Parenthetical examples can be discarded only when expressly marked e.g.;
  # a substantive parenthetical or "including" is never treated as optional.
  q=re.sub(r'\(\s*(?:e\.g\.|for example|z\.\s*b\.)[^()]*\)','',q,flags=re.I)
  if re.search(r'[();:]',q):return unknown('Nested or labelled syntax not established.')
  # "such as" adds examples of a supported broad capability; never use examples
  # alone as proof of the broad requirement.
  ex=re.split(r'\s*,?\s+(?:such as|zum beispiel)\s+',q,maxsplit=1,flags=re.I)
  if len(ex)==2:
   head=atom_text(ex[0]);
   if head['status']=='direct' and not re.search(r'\b(?:with|including|and|und|within|für)\b',ex[1],re.I):return head
   return unknown('Example list or additional scope unresolved.')
  # Parse uniform explicit enumerations (including Oxford comma and and/or).
  # Inherit the depth prefix across list objects, but not across independent clauses.
  q=re.sub(r'\band\s*/\s*or\b','or',q,flags=re.I)
  inherited='practice';head=norm(q)
  pref=[(r'^(?:familiarity with|knowledge of|exposure to|kenntnisse in|vertraut mit)\s+','familiarity'),(r'^(?:hands[- ]on experience (?:with|in)|hands[- ]on)\s+','hands_on'),(r'^(?:ownership of|owning|owned)\s+','ownership'),(r'^(?:prior experience (?:with|in)|experience (?:with|in|of|working with)|some experience (?:with|in|working with)|background in|erfahrung (?:mit|in))\s+','practice')]
  for p,m in pref:
   if re.search(p,q,re.I):q=re.sub(p,'',q,flags=re.I);inherited=m;break
  # Complex clauses with a possible shared modifier cannot be reduced to aliases.
  if re.search(r'\b(?:including|within|for|during|across|combined with|zusammen mit|insbesondere|für|sowie)\b',q,re.I):return unknown('Compound scope or shared modifier unresolved.')
  has_and=bool(re.search(r'\b(?:and|und)\b',q,re.I));has_or=bool(re.search(r'\b(?:or|oder)\b',q,re.I))
  if has_and and has_or:return unknown('Mixed AND/OR precedence unparsed.')
  if not (has_and or has_or):
   direct['candidate_capabilities']=sorted({cid for m in self.pattern.finditer(n) for cid in self.alias[m.group()]});return direct
  op='or' if has_or else 'and'
  sep=r'\s*(?:,\s*(?:(?:and|und|or|oder)\s+)?|\b(?:and|und|or|oder)\b)\s*'
  parts=[x.strip() for x in re.split(sep,q,flags=re.I) if x.strip()]
  if len(parts)<2 or any(len(norm(x).split())>9 for x in parts):return unknown('List boundaries unresolved.')
  # Unknown alternative may be a whole clause with additional constraints; permit OR
  # direct only for a bounded noun-phrase list with explicit shared experience predicate.
  if op=='or' and any(re.search(r'\b(?:must|need|required|where|when|who|that|which|with|owning|building|leading|experience)\b',x,re.I) for x in parts):return unknown('Alternative scope unresolved.')
  # Shared plural head: a list of disciplines followed by 'teams' describes
  # collaboration with those teams, not personal expertise in each discipline.
  if re.search(r'\bteams?$',parts[-1],re.I):
   if re.search(r'\bworking with\b',quote,re.I):
    parts=[re.sub(r'^other\s+','',x,flags=re.I) if re.search(r'\bteams?$',x,re.I) else x+' teams' for x in parts]
   elif any(not re.search(r'\bteams?$',x,re.I) for x in parts):return unknown('Shared team scope unresolved.')
  rows=[atom_text(x,inherited) for x in parts]
  return self.combine(op,rows)
 def assess(self,rid,kind,category,quote):
  r=self.raw(quote)
  if category in {'language','location','authorization','education','seniority','travel'} and any(x.startswith('F-') for x in r['evidence_ids']):r=self.result('unknown',reason='Eligibility category cannot be cleared by a professional capability.')
  if r['status'] in POS and len(r['evidence_ids'])>4:r=self.result('unknown',reason='Compound support exceeds V9.5.1 evidence-ID limit.')
  return {'requirement_id':rid,'status':r['status'],'importance':'core' if kind=='mandatory' else 'supporting','evidence_ids':r['evidence_ids'][:4],'reason':r['reason']}
 def run(self,data):
  rows=[]
  for rid,(_,kind,cat,quote) in data['requirements'].items():
   r=self.assess(rid,kind,cat,quote)
   if any(i not in data['evidence'] for i in r['evidence_ids']):r.update(status='unknown',evidence_ids=[],reason='Evidence outside validated packet; no unsupported match.')
   rows.append(r)
  return {'assessments':rows,'concerns':[{'unit_id':u,'severity':'substantive','reason':'Ignored requirement cue requires review.'} for u in data['ignored_cue_ids']]}

def scan_eligibility(raw):
 """Development-only raw cue scanner; no blocker found is NOT a clearance."""
 patterns={'language':r'\b(?:german|deutsch\w*|english|englisch\w*|b2|c1|c2|fließend|verhandlungssicher)\b','location':r'\b(?:on[ -]?site|hybrid|remote|based in|relocat\w*|vor ort|standort|umzug|wohnsitz|office)\b','authorization':r'\b(?:work permit|work authorization|right to work|visa|sponsorship|security clearance|arbeitserlaubnis|aufenthaltstitel)\b','duration':r'\b\d+\s*(?:\+|–|-)?\s*(?:years?|yrs?|jahre?n?)\b','credential':r'\b(?:degree|certification|certified|studium|abschluss|zertifikat)\b'}
 return {'clearance':'unconfirmed','cues':[{'category':c,'start':m.start(),'end':m.end(),'text':m.group()} for c,p in patterns.items() for m in re.finditer(p,raw,re.I)],'blocks_automatic_clearance':True}


def review_gated_decision(scored,raw_jd):
 """Prototype safety sidecar; preserve the V9.5.1 score and original decision.
 No scanner result is an eligibility clearance. No automatic Apply/Skip or resume.
 """
 scan=scan_eligibility(raw_jd)
 return {**scored,'local_original_recommendation':scored.get('recommendation'),'recommendation':'Review','decision_reason':'Local eligibility clearance remains unconfirmed.','automatic_resume_allowed':False,'accuracy_validated':False,'local_eligibility_scan':scan}
