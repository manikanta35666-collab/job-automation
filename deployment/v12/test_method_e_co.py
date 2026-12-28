import unittest,copy,tempfile,json
from pathlib import Path
from types import SimpleNamespace
from deployment.v12.method_e_co import normalize_invalid,normalize_bullet_punctuation,coverage_nonregression,disputed_claims,co_runtime,owner_language_profile,experience_keyword_report,feedback_experience_gaps,normalize_mapping_rows,safe_positioning,full_bullet_font_sizes,repair_font_parity_function

class CO(unittest.TestCase):
    def test_headline_recovery(self):
        raw={"headline":"Chief Product Officer | very long invalid text","roles":{}}
        data={"job":{"Title":"Senior Product Owner (all genders)"}}
        def errors(x,*a):return [] if x["headline"]=="Product Owner" else ["Headline title/length"]
        got=normalize_invalid(raw,data,None,errors)
        self.assertEqual(got["headline"],"Product Owner")
        self.assertEqual(raw["headline"],"Chief Product Officer | very long invalid text")
    def test_valid_is_unchanged(self):
        raw={"headline":"Data Product Manager | B2B SaaS","roles":{}}
        self.assertIs(normalize_invalid(raw,{},None,lambda *a:[]),raw)
    def test_punctuation_and_provenance(self):
        raw={"roles":{"AG":[{"text":"Defined acceptance criteria with engineering and coordinated product delivery across the team","metric_ids":["M"],"evidence_ids":["F"]}]}}
        a=normalize_bullet_punctuation(raw)
        self.assertEqual(a["roles"]["AG"][0]["text"],raw["roles"]["AG"][0]["text"]+".")
        self.assertEqual(a["roles"]["AG"][0]["metric_ids"],["M"])
        self.assertEqual(a["roles"]["AG"][0]["evidence_ids"],["F"])
    def test_does_not_hide_unresolved_issue(self):
        raw={"headline":"Invalid","roles":{}}
        got=normalize_invalid(raw,{},None,lambda *a:["Headline title/length","Unsupported metric"])
        self.assertIs(got,raw)
    def test_coverage_gate(self):
        row={"id":"M","classification":"mandatory","status":"supported","present":True,"in_context":True,"evidence_ids":["F"]}
        a={"terms":[row],"categories":{"hard":{"supported_matches":1}},"weighted_coverage":6,"local_ats_score":70,"headline_aligned":True,"standard_skills_heading":True}
        self.assertTrue(coverage_nonregression(a,a))
        b=copy.deepcopy(a);b["terms"][0]["in_context"]=False
        self.assertFalse(coverage_nonregression(a,b))
        b=copy.deepcopy(a);b["local_ats_score"]=69
        self.assertFalse(coverage_nonregression(a,b))
    def test_disputed_is_review_not_confirmation(self):
        raw={"roles":{"AG":[{"text":"Led a 30+ person cross-functional team."},{"text":"Managed 30+ direct reports."}],"AN":[{"text":"Enterprise Client pilot increased adoption by 15%."}]},"skills":["SQL","Schema Validation"]}
        self.assertEqual(len(disputed_claims(raw)),3)
        self.assertEqual(raw["skills"],["SQL","Schema Validation"])
    def test_audit_archive_even_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);final=root/"final";final.mkdir()
            pdf=final/"Tailored_Resume.pdf";pdf.write_bytes(b"fixture")
            (final/"evidence_audit.json").write_text(json.dumps({"content":{"fixture":True}}))
            pipe=SimpleNamespace(work=root)
            def original(*a):raise ValueError("fixture audit failure")
            u=SimpleNamespace(audit_pdf=original,cached_response=lambda *a,**k:None,read=lambda p:json.loads(p.read_text()),write=lambda p,x:p.write_text(json.dumps(x)))
            with co_runtime(u):
                with self.assertRaises(ValueError):u.audit_pdf(pipe,None,None,{"pdf":str(pdf)},None)
            self.assertIs(u.audit_pdf,original)
            a=json.loads((root/"audit_diagnostics"/"audit_01.json").read_text())
            self.assertEqual(a["status"],"error")
            self.assertEqual(a["content"],{"fixture":True})
    def test_owner_language_override(self):
        kb=SimpleNamespace(profile={"languages":{"English":"Professional working proficiency","German":"A2"}})
        with owner_language_profile(kb):
            self.assertEqual(kb.profile["languages"],{"English":"C1","German":"A2"})
        self.assertEqual(kb.profile["languages"]["English"],"Professional working proficiency")
    def test_experience_gap_not_profile_or_skills(self):
        raw={"roles":{"AG":[{"text":"Managed roadmaps and product delivery."}],"AN":[{"text":"Led data validation."}]},"skills":["SQL","Acceptance Criteria"]}
        data={"evidence":{"E":{"role":"AG"},"F":{"role":"AN"}}}
        rows=[
            {"id":"R1","term":"acceptance criteria","status":"supported","classification":"responsibility","category":"hard","evidence_ids":["E"]},
            {"id":"R2","term":"data validation","status":"supported","classification":"mandatory","category":"hard","evidence_ids":["F"]},
            {"id":"R3","term":"SQL","status":"supported","classification":"mandatory","category":"hard","evidence_ids":[]},
            {"id":"R4","term":"unconfirmed tool","status":"unconfirmed","classification":"mandatory","category":"hard","evidence_ids":["E"]}]
        before={"terms":rows,"actionable_missing":[]}
        has=lambda text,term:term.casefold() in text.casefold()
        report=experience_keyword_report(raw,before,data,has)
        self.assertEqual(report["priority_missing_ids"],["R1"])
        self.assertEqual(report["categories"]["hard"]["experience_matches"],1)
        self.assertEqual([x["id"] for x in feedback_experience_gaps(raw,before,data,has)["actionable_missing"]],["R1"])
        self.assertEqual(before["actionable_missing"],[])
    def test_bad_mapping_only_downgraded(self):
        data={"evidence":{"E":{}},"skills":{"SQL":"Technical"}}
        terms=[{"id":"K1"},{"id":"K2"},{"id":"K3"}]
        rows=[{"id":"K1","status":"supported","evidence_ids":["E"],"approved_skills":["SQL"],"reason":"confirmed"},
              {"id":"K2","status":"supported","evidence_ids":[],"approved_skills":[],"reason":"unsupported"},
              {"id":"K3","status":"unconfirmed","evidence_ids":["E"],"approved_skills":[],"reason":"contradiction"}]
        got=normalize_mapping_rows(rows,terms,data)
        self.assertEqual(got[0],rows[0])
        self.assertEqual([x["status"] for x in got],["supported","unconfirmed","unconfirmed"])
        self.assertEqual(got[2]["evidence_ids"],[])
        self.assertEqual(rows[1]["status"],"supported")
    def test_safe_positioning(self):
        self.assertEqual(safe_positioning({"headline":"Product Owner"})["headline"],"Product Manager | Product Ownership")
        self.assertEqual(safe_positioning({"headline":"Data Product Manager"})["headline"],"Data Product Manager")
    def test_font_across_spans_and_lines(self):
        import fitz
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"font.pdf"
            doc=fitz.open();p=doc.new_page()
            p.insert_text((30,40),"Wrote SQL queries",fontsize=11,fontname="helv")
            p.insert_text((117,40),"and Python",fontsize=11,fontname="hebo")
            p.insert_text((30,54),"code for data analysis.",fontsize=11)
            doc.save(str(f));doc.close()
            self.assertTrue(all(s>=9.9 for s in full_bullet_font_sizes(f,"Wrote SQL queries and Python code for data analysis.")))
            with self.assertRaises(ValueError):full_bullet_font_sizes(f,"Wrote SQL queries and Python code for data analysis. Missing claim")
    def test_font_recovery_keeps_rest_of_parity(self):
        import fitz
        def legacy(pdf,document):
            bullet=document["bullet"]
            sizes=[]
            if not sizes:
                raise ValueError("Could not verify bullet font: "+bullet[:45])
            if not document["parity"]:raise ValueError("Other parity failed")
            return min(sizes)
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"font.pdf"
            doc=fitz.open();p=doc.new_page();p.insert_text((30,40),"Exact entire bullet.",fontsize=11);doc.save(str(f));doc.close()
            fix=repair_font_parity_function(legacy)
            self.assertAlmostEqual(fix(f,{"bullet":"Exact entire bullet.","parity":True}),11)
            with self.assertRaisesRegex(ValueError,"Other parity failed"):fix(f,{"bullet":"Exact entire bullet.","parity":False})
            with self.assertRaises(ValueError):fix(f,{"bullet":"Absent bullet.","parity":True})
if __name__=="__main__":unittest.main()
