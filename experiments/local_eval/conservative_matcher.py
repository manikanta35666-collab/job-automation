"""Source: ChatGPT v119_local_matcher_prototype/local_matcher.py (sha256 recorded in matcher.py).
Conservative V9.5.1 assessment baseline. No paid API, no similarity-as-entailment.
Only deliberately supported templates are auto-assessed; all others abstain.
"""
import re, json, hashlib, collections
from zipfile import ZipFile
from pathlib import Path
VERSION='11.9.0-dev'
KNOWLEDGE_SHA='24212279d88dc1255e017820391a5051d45be890180d29fd13def581cb796df0'
def norm(s): return ' '.join(re.findall(r'[\w+#]+',s.casefold()))
class Matcher:
    """ChatGPT V11.9 conservative baseline, unchanged except construction (from the verified
    restored knowledge directory instead of the zip; restore_v11 already verified the zip SHA)."""
    def __init__(self, path=None, knowledge_dir=None, knowledge_version=None):
        if knowledge_dir is not None:
            from experiments.local_eval.runtime import KNOWLEDGE_VERSIONS
            if knowledge_version not in KNOWLEDGE_VERSIONS: raise ValueError('Unverified knowledge directory')
            self.profile=json.loads((Path(knowledge_dir)/'profile/master_profile.json').read_text())
            self.facts={f['id']:f for f in json.loads((Path(knowledge_dir)/'confirmed_facts.json').read_text())}
        else:
            if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=KNOWLEDGE_SHA: raise ValueError('Unverified knowledge package')
            with ZipFile(path) as z:
                self.profile=json.loads(z.read('knowledge/profile/master_profile.json'))
                self.facts={f['id']:f for f in json.loads(z.read('knowledge/confirmed_facts.json'))}
        self.exact=collections.defaultdict(list)
        for g,f in self.facts.items():
            if f['employment_id'] not in {'AG','AN','LB'} or g=='F-AG-15' or f['status']!='candidate_confirmed':continue
            # Restricted groups require manual scope review even for exact terminology.
            if f['limits'] or re.search('restricted|conceptual|monitoring only',f['experience_mode'],re.I):continue
            for v in f['values']:
                if len(norm(v))>1 and not re.search(r'\d',v): self.exact[norm(v)].append(g)
    def assess(self,rid,kind,category,quote):
        q=quote.strip(); n=norm(q); importance='core' if kind=='mandatory' else 'supporting'
        def out(status,ids,reason):return dict(requirement_id=rid,status=status,importance=importance,evidence_ids=ids[:4],reason=reason)
        def unknown(reason='Requirement scope not established by supported local rules.'):return out('unknown',[],reason)
        # Never clear conditional or negative wording by isolated term match.
        if re.search(r'\b(?:unless|except|provided|if|without|not|kein\w*|falls|sofern|ohne)\b',q,re.I):return unknown('Conditional or negative wording requires structured evaluation.')
        if category=='authorization' or re.search(r'\b(?:security clearance|work authorization|work permit|right to work|arbeitserlaubnis)\b',q,re.I):return unknown('Authorization or clearance not verified.')
        # Profile-level language rules; cross-language alternatives are intentionally unresolved.
        german=bool(re.search(r'\b(?:german|deutsch\w*)\b',q,re.I));english=bool(re.search(r'\b(?:english|englisch\w*)\b',q,re.I))
        if german or english or category=='language':
            if re.search(r'\b(?:or|oder|alternatively)\b',q,re.I):return unknown('Language alternatives need structured assessment.')
            if german and (re.search(r'\b(?:b2|c1|c2|fluent|fluency|business fluent|native|verhandlungssicher|fließend|muttersprache)\b',q,re.I)):
                # Mixed language proficiency attachment is ambiguous except clear shared fluency or adjacent German level.
                clear=not english or re.search(r'(?:german|deutsch\w*)\s+(?:at\s+)?(?:level\s+)?(?:b2|c1|c2)|(?:business fluent|fluent)\s+in\s+(?:english|german)\s+and\s+(?:english|german)',q,re.I)
                if clear:return out('missing',['P-LANGUAGE'],'Confirmed German B1 is below the stated requirement.')
            if english and not german and re.fullmatch(r'(?:language )?(?:our working language is english|english|professional working proficiency in english|working proficiency in english)',n):return out('direct',['P-LANGUAGE'],'Confirmed professional working English supports ordinary workplace English.')
            if german and not english and re.fullmatch(r'(?:german|deutsch) (?:at )?(?:level )?b1',n):return out('direct',['P-LANGUAGE'],'Confirmed German B1 meets the stated B1 level.')
            return unknown('Language proficiency or scope requires verification.')
        # A plain general PM minimum can use declared years; scoped and compound thresholds cannot.
        m=re.fullmatch(r'(?:must\s*:\s*)?(?:you have\s+)?(?:at least\s+)?(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:professional\s+)?(?:experience\s+)?(?:in\s+)?product management(?:\s+experience)?[.!]?',q.lstrip('-• '),re.I)
        if m:
            years=self.profile['personal_information']['years_of_experience'];required=int(m.group(1))
            return out('direct' if years>=required else 'missing',['P-EXPERIENCE'],f'Declared general experience {years} years; stated minimum {required}.')
        # If overall professional PM minimum exceeds profile, even a specialty cannot increase it.
        m=re.search(r'\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:professional\s+)?(?:experience\s+)?(?:in\s+)?product management\b',q,re.I)
        if m and int(m.group(1))>self.profile['personal_information']['years_of_experience'] and not re.search(r'\b(?:or|oder)\b',q,re.I):return out('missing',['P-EXPERIENCE'],'General PM minimum exceeds declared experience; specialty experience cannot increase it.')
        if category in {'language','location','education','seniority','travel'} or re.search(r'\b(?:years?|yrs?|jahre?n?|degree|certifi\w*)\b',q,re.I):return unknown('Eligibility, credential or scoped duration requires structured assessment.')
        if re.search(r'\b(?:and|or|including|with|und|oder|mit|sowie)\b|[,;/]',q,re.I):return unknown('Compound scope requires atomic assessment; no keyword-only match.')
        # Strict whole-phrase matches, not substrings or inferred proficiency.
        skill=re.sub(r'^(?:experience (?:with|in|of)|knowledge of|familiarity with|skills in)\s+','',n)
        if skill in self.exact:return out('direct',self.exact[skill],'Whole capability phrase matches confirmed unrestricted role-level evidence.')
        return unknown()
    def run(self,data):
        rows=[]
        for rid,(_,kind,cat,quote) in data['requirements'].items():
            row=self.assess(rid,kind,cat,quote)
            if any(i not in data['evidence'] for i in row['evidence_ids']):row.update(status='unknown',evidence_ids=[],reason='Evidence unavailable in supplied scoring packet.')
            rows.append(row)
        return {'assessments':rows,'concerns':[{'unit_id':u,'severity':'substantive','reason':'Ignored requirement cue requires review.'} for u in data['ignored_cue_ids']]}
