import unittest
from types import SimpleNamespace
from deployment.v12 import fit_anchors as f

def check(ok,message):
    if not ok:raise ValueError(message)
U=SimpleNamespace(check=check,STR={"type":"string"},IDS={"type":"array","items":{"type":"string"}},
                  obj=lambda x:{"type":"object","properties":x,"required":list(x),"additionalProperties":False})
class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.jd="Requirements\nExperience with SaaS roadmaps.\nResponsibilities\nOwn product discovery."
        self.data={"job":{"Job description":self.jd},"evidence":{
            "F-AG-1":{"role":"AG","facts":["Owned SaaS product roadmaps and prioritisation."],"limits":["No hands-on engineering claim."]},
            "F-AN-2":{"role":"AN","facts":["Led customer discovery interviews."],"limits":["No design research team ownership."]}}}
        self.p=f.packet(self.data,self.jd,"Owned SaaS product roadmaps. Led discovery interviews.")
        self.rows=[
            {"id":"1","classification":"mandatory","jd_anchor":"J002","requirement":"SaaS roadmap","career_status":"full","evidence_anchors":["F-AG-1:1"],"generic_status":"full","generic_anchor":"G001","reason":"Direct product ownership"},
            {"id":"2","classification":"responsibility","jd_anchor":"J004","requirement":"Product discovery","career_status":"full","evidence_anchors":["F-AN-2:1"],"generic_status":"partial","generic_anchor":"G002","reason":"Direct customer discovery"}]
    def test_exact_source_resolution(self):
        rows=f.resolve(self.rows,self.p,U)
        self.assertIn(rows[0]["jd_quote"],self.jd)
        self.assertIn(rows[0]["evidence_quote"],self.data["evidence"]["F-AG-1"]["facts"])
        self.assertEqual(rows[1]["evidence_ids"],["F-AN-2"])
        self.assertIn("No hands-on engineering claim.",self.p["evidence"]["F-AG-1"]["limits"])
        self.assertNotIn("Job description",self.p["job"])
    def test_fabricated_jd_id_rejected(self):
        self.rows[0]["jd_anchor"]="J999"
        with self.assertRaisesRegex(ValueError,"Unknown JD anchor"):f.resolve(self.rows,self.p,U)
    def test_fabricated_evidence_id_rejected(self):
        self.rows[0]["evidence_anchors"]=["F-AG-9:1"]
        with self.assertRaisesRegex(ValueError,"Unknown career anchor"):f.resolve(self.rows,self.p,U)
    def test_positive_without_evidence_rejected(self):
        self.rows[0]["evidence_anchors"]=[]
        with self.assertRaisesRegex(ValueError,"Positive fit lacks source anchor"):f.resolve(self.rows,self.p,U)
    def test_generic_bad_anchor_never_scores(self):
        self.rows[0]["generic_anchor"]="G999"
        rows=f.resolve(self.rows,self.p,U)
        self.assertEqual(rows[0]["generic_status"],"unknown")
        self.assertIn("Generic citation not verified",rows[0]["reason"])
    def test_unknown_has_no_credited_evidence(self):
        self.rows[0]["career_status"]="unknown"
        self.assertEqual(f.resolve(self.rows,self.p,U)[0]["evidence_ids"],[])
    def test_keep_short_scope_and_headings(self):
        p=f.packet({"evidence":{"E":{"facts":["SQL"],"limits":["Read-only."]}}},"Must\nSQL experience.","Generic CV")
        self.assertEqual(p["jd"]["J001"],"Must")
        self.assertEqual(p["evidence"]["E"]["statements"]["E:1"],"SQL")
if __name__=="__main__":unittest.main()
