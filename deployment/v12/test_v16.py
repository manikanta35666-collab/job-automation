import unittest
from deployment.v12 import v16 as v,method_e_fast_quality as q

class Tests(unittest.TestCase):
    def test_score_excludes_eligibility(self):
        rows=[dict(classification='mandatory',requirement='SQL',career_status='full'),dict(classification='eligibility',career_status='unknown')]
        self.assertEqual(v.weighted(rows,'career_status'),100)
        rows.append(dict(classification='mandatory',requirement='pricing',career_status='unknown'))
        self.assertEqual(v.weighted(rows,'career_status'),50)
    def test_budget(self):
        self.assertLessEqual(v.remaining(dict(day_remaining_usd=1,month_remaining_usd=-1)),0)
    def test_head(self):
        data={'job':{'Title':'Product Manager – Monetization & Retention'},'evidence':{'x':1}}
        options=q.headline_options(data,[dict(jd_text='AI agents',classification='mandatory')],lambda *_:'AI agents pricing and retention')
        self.assertEqual(options[0]['headline'],'Product Manager | Monetisation & Retention')
    def test_hold(self):
        a=list(v.outcome_rows([{'Application Status':'Applied','Latest outcome':'Not applied yet','Job ID':'id'}]))
        self.assertEqual(a[0][3],'Check submission')
    def test_mapping(self):
        data={'metrics':{'m':dict(employment_id='AN',evidence_id='f')},'evidence':{'f':dict(role='AG')}}
        rows=[dict(id='c',classification='mandatory')]
        plan=dict(semantic_matches=[dict(requirement_id='c',status='supported',evidence_ids=['f'])])
        self.assertEqual(v.evidence_plan(rows,plan,data)[0]['metric_candidates'],[])
    def test_fallback(self):
        self.assertFalse(q.headline_options({'job':{'Title':'Marketplace'},'evidence':{}},[],lambda *_:''))
    def test_revision_rolls_back(self):
        import tempfile
        from types import SimpleNamespace as NS
        from pathlib import Path
        from unittest.mock import patch
        from deployment.v12 import method_e_fast as fast
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)/'final'
            folder.mkdir()
            pdf=folder/'Tailored_Resume.pdf'
            pdf.write_bytes(b'original')
            pipe=NS(work=Path(d),quality={},v16_client=NS(summary=lambda:dict(day_remaining_usd=1,month_remaining_usd=10)))
            audit=dict(total=75,unsupported_claims=[],weak_bullets=['weak'],omitted_confirmed_evidence=[],must_haves_missing=[],top_fixes=[])
            def fail(*args):
                pdf.write_bytes(b'rejected')
                raise ValueError()
            with patch.object(fast.u,'cached_response',side_effect=fail):
                result,_,choice=fast.editorial(pipe,NS(WRITE='stub',ac=NS(Deferred=RuntimeError)),{}, {},{},'first',audit,[])
            self.assertEqual(result,'first')
            self.assertEqual(pdf.read_bytes(),b'original')
    def test_skill_limit(self):
        from deployment.v12 import method_e_fast as fast
        pool=['s'+str(i) for i in range(44)]
        data=dict(v16=True,skills=dict.fromkeys(pool,'tools'),method_e_fast_ranked_skills=pool)
        chosen=fast.merge_skills({'skills':pool},data,[pool[-1]])['skills']
        self.assertEqual(len(chosen),44)
        self.assertIn(pool[-1],chosen)

    def test_mobile(self):
        item={'Title':'Mobile Product Manager','Job description':'AI agents and growth'}
        self.assertEqual(v.focus(item)[0][1],'Mobile products')
        self.assertEqual(v.focus(item,{}),[])
        self.assertEqual(v.focus(item,{'F-AG-42'})[0][2],['F-AG-42'])
