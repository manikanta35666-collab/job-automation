import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from deployment.v12 import method_e_fast as f

def criterion(text, hard=(), soft=(), kind="mandatory"):
    return {"id":"R1","classification":kind,"jd_text":text,"requirement":text,
            "expected_evidence":text,"hard_keywords":list(hard),
            "soft_keywords":list(soft),"other_keywords":[],"synonyms":[]}

def context(jd):
    return {"job":{"Job description":jd,"Title":"Product Manager"},
            "skills":{"Python":"technical","SQL":"technical","REST APIs":"technical",
                      "A/B Testing":"product","Product Prioritization":"product",
                      "AWS":"technical","MySQL":"technical","Roadmapping":"product"},
            "evidence":{"E1":{"role":"AG","text":"Used REST APIs and A/B testing for product delivery.","facts":[]},
                        "E2":{"role":"AN","text":"Used Python and SQL.","facts":[]}}}

class FastSkills(unittest.TestCase):
    def plan(self,jd,criteria):
        with patch.object(f.u,"forbidden",return_value=False), patch.object(f.e,"frozen_rubric",return_value=None):
            data=context(jd)
            plan=f.skill_plan(criteria,data,SimpleNamespace())
            data["method_e_aliases"]=plan["aliases"]
            data["skills"].update({s:r["category"] for s,r in plan["aliases"].items()})
            return plan,data

    def test_exact_required_skills_protected_even_if_writer_omits(self):
        jd="Requirements\nPython, SQL and REST APIs.\nBenefits\nMySQL training."
        plan,data=self.plan(jd,[criterion("Python, SQL and REST APIs.",["Python","SQL","REST APIs"])])
        self.assertEqual(set(plan["protected"]),{"Python","SQL","REST APIs"})
        raw={"skills":["AWS","Roadmapping"]}
        merged=f.merge_skills(raw,data,plan["protected"])
        self.assertEqual(merged["skills"][:3],plan["protected"])
        self.assertNotIn("MySQL",merged["skills"])
        self.assertEqual(raw["skills"],["AWS","Roadmapping"])

    def test_no_substring_or_neighboring_tool_inference(self):
        jd="Requirements\nNoSQL and Databricks."
        plan,data=self.plan(jd,[criterion("NoSQL and Databricks.",["NoSQL","Databricks"])])
        self.assertEqual(plan["protected"],[])
        self.assertNotIn("Databricks",data["skills"])
        self.assertNotIn("SQL",plan["protected"])

    def test_equivalent_requires_source_for_new_label(self):
        jd="Requirements\nExperience with REST API and product prioritisation."
        plan,data=self.plan(jd,[criterion("Experience with REST API and product prioritisation.",
                                           ["REST API","product prioritisation"])])
        self.assertIn("REST API",plan["protected"])
        self.assertEqual(plan["aliases"]["REST API"]["anchor"],"REST APIs")
        self.assertNotIn("product prioritisation",plan["aliases"])
        self.assertIn("Product Prioritization",plan["protected"])
        merged=f.merge_skills({"skills":["REST APIs","AWS"]},data,plan["protected"])
        self.assertNotIn("REST APIs",merged["skills"])

    def test_unapproved_or_duplicate_writer_skill_not_silently_normalized(self):
        data=context("Python")
        for raw in ({"skills":["Invented"]},{"skills":["Python","Python"]}):
            self.assertEqual(f.merge_skills(raw,data,["Python"]),raw)

    def test_pdf_skills_section_not_profile(self):
        jd="Requirements\nPython and SQL."
        plan,data=self.plan(jd,[criterion("Python and SQL.",["Python","SQL"])])
        raw={"skills":["Python","SQL"],"roles":{"AG":[{"text":"Used Python.","evidence_ids":["E2"]}]}}
        report=f.coverage(raw,plan,data,"PROFILE\nPython and SQL\nSKILLS\nPython\nLanguages: English")
        self.assertEqual(report["missing_protected"],[])
        self.assertEqual(report["missing_protected_pdf"],["SQL"])
        self.assertEqual(report["terms"][0]["classification"],"mandatory")

    def test_never_trim_protected_for_layout(self):
        data=context("Python SQL")
        raw={"skills":["Python","SQL"]+[f"Other{i}" for i in range(10)]}
        calls=[]
        def render(pipe,p,job,candidate,data):
            calls.append(list(candidate["skills"]))
            if len(candidate["skills"])>10:
                raise ValueError("No acceptable one-page layout")
            return {"pages":1,"minimum_font_pt":11.5,"bottom_margin_pt":18}
        with patch.object(f.u,"errors",return_value=[]), patch.object(f.u,"render",side_effect=render):
            result,_=f.fit(None,SimpleNamespace(be=None),{},raw,data,["Python","SQL"])
        self.assertEqual(len(result["skills"]),10)
        self.assertEqual(result["skills"][:2],["Python","SQL"])
        self.assertEqual(len(calls),3)

    def test_underfilled_layout_held_before_paid_audit(self):
        raw={"skills":["Python"]}
        with patch.object(f.u,"errors",return_value=[]), patch.object(f.u,"render",return_value={
                "pages":1,"minimum_font_pt":12,"bottom_margin_pt":53.45}):
            with self.assertRaisesRegex(ValueError,"Underfilled layout: bottom margin 53.45"):
                f.fit(None,SimpleNamespace(be=None),{},raw,context("Python"),["Python"])

    def test_fast_layout_flag_is_scoped(self):
        with patch.dict(os.environ,{},clear=True):
            with f.fast_layout():
                self.assertEqual(os.environ["METHOD_E_FAST_LAYOUT"],"1")
            self.assertNotIn("METHOD_E_FAST_LAYOUT",os.environ)

    def test_semantic_selection_only_approved_evidence_linked_skills(self):
        data=context("Requirements\nPython")
        c=criterion("Python",["Python"])
        valid={"matches":[{"requirement_id":"R1","status":"supported","skills":["Python"],
                          "evidence_ids":["E2"],"reason":"Confirmed use"}],"ranked_skills":["Python","SQL"]}
        self.assertEqual(f.validate_semantic_plan(valid,[c],data),valid)
        for key,value in (("skills",["Databricks"]),("evidence_ids",["invented"]),("evidence_ids",[])):
            bad=copy.deepcopy(valid);bad["matches"][0][key]=value
            with self.assertRaises(ValueError):f.validate_semantic_plan(bad,[c],data)
        bad=copy.deepcopy(valid);bad["matches"][0]["status"]="unconfirmed"
        with self.assertRaises(ValueError):f.validate_semantic_plan(bad,[c],data)

    def test_ranked_skills_added_without_unapproved_or_duplicates(self):
        data=context("Python")
        data["method_e_fast_ranked_skills"]=["SQL","REST APIs","Python","Invented"]
        raw={"skills":["AWS"]}
        self.assertEqual(set(f.merge_skills(raw,data,["Python"])["skills"]),
                         {"Python","AWS","SQL","REST APIs","Roadmapping","Product Prioritization"})

    def test_product_owner_target_headline_does_not_change_held_title(self):
        raw={"headline":"Product Manager | Product Ownership","roles":{"AG":[]}}
        data=context("Product Owner")
        data["job"]["Title"]="Product Owner - Dashboards (f/m/d)"
        out=f.aligned_headline(raw,data)
        self.assertEqual(out["headline"],"Product Manager | Product Ownership")
        self.assertEqual(out["roles"],raw["roles"])
        self.assertEqual(raw["headline"],"Product Manager | Product Ownership")

    def test_product_manager_headline_retained(self):
        raw={"headline":"Product Manager | Consumer Mobile Apps & Experimentation"}
        self.assertEqual(f.aligned_headline(raw,context("Mobile")),raw)

    def test_prompt_has_no_generic_backfill_or_role_revision_loop(self):
        self.assertIn("underrepresented categories",f.WRITER)
        self.assertIn("44 distinct",f.WRITER)
        self.assertIn("disputed 15% adoption",f.WRITER)
        self.assertIn("personal AI tool use",f.WRITER)
        self.assertNotIn("Every role should",f.WRITER)

if __name__=="__main__":
    unittest.main()
