import unittest
from deployment.v12.test_fit_anchors import AnchorTests,U
from deployment.v12 import fit_anchors as f,fit_v15 as scoring
class FitCoverageTests(unittest.TestCase):
    def setUp(self):
        self.base=AnchorTests();self.base.setUp()
    def test_single_invalid_anchor_only_withholds_affected_criterion(self):
        b=self.base;b.rows[0]["evidence_anchors"]=["invented"]
        rows=f.resolve(b.rows,b.p,U,recover_invalid=True)
        self.assertEqual(rows[0]["career_status"],"unknown")
        self.assertEqual(rows[0]["evidence_ids"],[])
        self.assertEqual(rows[0]["generic_status"],"unknown")
        self.assertEqual(rows[1]["career_status"],"full")
        self.assertEqual(scoring.score_rows(rows)["recommendation"],"Needs evidence review")
        self.assertEqual(scoring.score_rows(rows)["professional"],"")
    def test_unknown_jd_still_held(self):
        b=self.base;b.rows[0]["jd_anchor"]="invented"
        with self.assertRaises(ValueError):f.resolve(b.rows,b.p,U,recover_invalid=True)
    def test_omitted_mandatory_and_eligibility_added_as_unknown(self):
        b=self.base;b.p["jd"].update(J005="You must have experience with Kubernetes.",J006="You must have the right to work in Germany.",J007="Fluent German is a plus.")
        rows=f.enforce_coverage(b.rows,b.p,U)
        self.assertEqual([(r["jd_anchor"],r["classification"],r["career_status"]) for r in rows[2:]],[("J005","mandatory","unknown"),("J006","eligibility","unknown")])
        self.assertEqual(scoring.score_rows(f.resolve(rows,b.p,U,recover_invalid=True))["recommendation"],"Review eligibility")
    def test_named_tool_not_fabricated_from_unrelated_evidence(self):
        b=self.base;b.p["jd"]["J002"]="Experience with Python."
        b.rows[0]["requirement"]="Python"
        rows=f.resolve(b.rows,b.p,U,recover_invalid=True)
        self.assertEqual(rows[0]["career_status"],"unknown")
        self.assertIn("named technology missing",rows[0]["reason"])
if __name__=="__main__":unittest.main()
