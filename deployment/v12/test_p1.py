import unittest
from deployment.v12 import p1_evidence as p, p1_sheet as s

class EvidenceTests(unittest.TestCase):
    def test_confirmed_metrics(self):
        for text,mid in [
            ("Reduced infrastructure costs by 40%.","M-LB-02"),
            ("Achieved $150K in annual savings through aggregation optimisation.","M-LB-03"),
            ("Saved $150,000 annually through ETL and aggregation optimisation.","M-LB-03"),
            ("Cut daily data processing costs by 80% through ETL optimisation.","M-LB-10"),
            ("Reduced daily costs of data processing by 80%.","M-LB-10")]:
            self.assertEqual(p.metric_scope_errors(text,[mid]),[],text)
        self.assertEqual(p.metric_scope_errors("Reduced infrastructure costs by 40%; saved $150K annually.",["M-LB-02","M-LB-03"]),[])
    def test_scope_and_causality(self):
        for text,mids in [
            ("Reduced infrastructure costs by 80%.",["M-LB-10"]),
            ("Increased infrastructure costs by 40%.",["M-LB-02"]),
            ("Reduced processing costs by 40%.",["M-LB-02"]),
            ("Saved $150K monthly.",["M-LB-03"]),
            ("Reduced daily data processing costs by 80%, saving $150K annually.",["M-LB-10","M-LB-03"]),
            ("Reduced daily processing costs by 40%; reduced infrastructure costs by 80%.",["M-LB-10","M-LB-02"])]:
            self.assertTrue(p.metric_scope_errors(text,mids),text)
    def test_observed_false_claims(self):
        self.assertTrue(p.observed_claim_errors("LB","Served 50+ customers without maintaining separate pipelines."))
        self.assertFalse(p.observed_claim_errors("LB","Prioritised reusable architecture over separate customer pipelines."))
        self.assertTrue(p.observed_claim_errors("AG","Diagnosed a failure linked to retrieval and student context."))
        self.assertTrue(p.observed_claim_errors("AG","Checked the correction using labelled questions, regression tests and student feedback."))
        self.assertFalse(p.observed_claim_errors("AG","Checked the correction using labelled questions, regression testing and pilot or student feedback."))
        self.assertTrue(p.observed_claim_errors("AG","Built a CRM, automating lead scoring."))
        self.assertFalse(p.observed_claim_errors("AG","Added lead scoring and automated follow-ups."))
    def test_keywords_require_exact_source_and_supported_criterion(self):
        data={"evidence":{"F-AG":{"text":"MCP and AI Agents"},"F-LB":{"text":"SQL"}}}
        criteria=[{"id":"R1","classification":"mandatory","jd_text":"Experience with MCP and GraphQL"},
                  {"id":"R2","classification":"responsibility","jd_text":"Use SQL"},
                  {"id":"R3","classification":"preferred","jd_text":"AI Agents"}]
        plan={"terms":[{"term":"MCP"},{"term":"GraphQL"},{"term":"SQL"},{"term":"AI Agents"}],
              "semantic_matches":[{"requirement_id":"R1","status":"supported","evidence_ids":["F-AG"]},
                                  {"requirement_id":"R2","status":"transferable","evidence_ids":["F-LB"]},
                                  {"requirement_id":"R3","status":"supported","evidence_ids":["F-AG"]}]}
        t=p.keyword_targets(criteria,plan,data,lambda d,ids:d[ids[0]]["text"])
        self.assertEqual([x["phrase"] for x in t],["MCP","AI Agents"])
        raw={"roles":{"AG":[{"text":"Used MCP and AI Agents","evidence_ids":["F-AG"]}],"LB":[{"text":"Used SQL","evidence_ids":["F-LB"]}]}}
        self.assertEqual(p.coverage(raw,t,"Used MCP and AI\nAgents")["covered_count"],2)
        self.assertEqual(p.coverage(raw,t,"Used MCP")["covered_count"],1)
        raw["roles"]["AG"][0]["evidence_ids"]=["F-LB"]
        self.assertEqual(p.coverage(raw,t,"Used MCP and AI Agents")["covered_count"],0)
        self.assertFalse(p.exact("NoSQL","SQL"))
    def test_preserve_verified_metric(self):
        original={"roles":{"LB":[{"metric_ids":["M-LB-02","M-LB-03"]}]}}
        self.assertFalse(p.retains_verified_metrics(original,{"roles":{"LB":[{"metric_ids":["M-LB-02"]}]}}))
        self.assertTrue(p.retains_verified_metrics(original,original))
    def test_revision_no_downgrade(self):
        base=dict(total=80,recruiter=25,hiring_manager=32,ats_writing=23,unsupported_claims=[])
        old={"rows":[{"phrase":"A","covered":True},{"phrase":"B","covered":False}]}
        new={"rows":[{"phrase":"A","covered":True},{"phrase":"B","covered":True}]}
        self.assertTrue(p.keyword_revision_better(base,base,old,new))
        self.assertFalse(p.keyword_revision_better(base,base|{"unsupported_claims":["flag"]},old,new))
        self.assertFalse(p.keyword_revision_better(base,base|{"ats_writing":22},old,new))
        self.assertFalse(p.keyword_revision_better(base,base|{"total":81},new,old))

class SheetTests(unittest.TestCase):
    def fixture(self):
        h=[""]*41
        for i,k in {0:"Job ID",13:"Application Status",36:"Latest outcome",37:"Outcome date",39:"Last email"}.items():h[i]=k
        def row(id,status,outcome,date="",mail=""):
            r=[""]*41;r[0]=id;r[13]=status;r[36]=outcome;r[37]=date;r[39]=mail;return r
        return [h,row("applied","Applied","Not applied yet"),row("interview","Applied","Assessment","2026-12-01","Assessment"),
                row("old","Rejected","Applied - no response yet",mail="2026-12-07 applied: confirmation"),
                row("conflict","Rejected","Assessment","2026-12-01","assessment"),
                row("new","Not applied","Not applied yet"),row("date","Applied","Not applied yet","2026-12-01","mail")]
    def test_correct_labels_preserve_history(self):
        changes,holds=s.outcome_updates(self.fixture())
        self.assertEqual(changes,[(2,"applied","Not applied yet","Applied"),(4,"old","Applied - no response yet","Rejected")])
        self.assertEqual({x[0] for x in holds},{"conflict","date"})
    def test_schema_or_duplicate_fails_closed(self):
        rows=self.fixture()
        with self.assertRaises(ValueError):s.outcome_updates(rows+[rows[1]])
        rows[0][36]="Other"
        with self.assertRaises(ValueError):s.outcome_updates(rows)

if __name__=="__main__":unittest.main()
