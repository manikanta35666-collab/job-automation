import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from deployment.v12 import method_e_fast_v04 as v

def source(evidence,ids):return " ".join(evidence[i]["text"] for i in ids)
def role_jd(x):return x
def line(t,x=28,r=400,y=10,font=11):return (t,x,r,y,y+12,(font,))
def rows(tool="Tools: Jira",r=100,extra=(),font=11):
    return v.skill_rows_from_lines([line("PROFILE"),line("SKILLS"),line("Technical: Python",r=110),
        line("Product & Delivery: Roadmap Ownership",r=220),line("Growth & Analytics: KPIs",r=180),
        line("Leadership: Team Leadership",r=180),line(tool,r=r,font=font),*extra,
        line("Languages: English (C1)")],595)

class Fast04(unittest.TestCase):
    def test_title_saas_prioritized_over_generic(self):
        data={"job":{"Title":"Product Manager, SaaS","Job description":"SaaS products, mobile apps, workflows and agile delivery."},
              "evidence":{"E1":{"text":"Managed enterprise SaaS products."},"E2":{"text":"Owned mobile app roadmap."},
                          "E3":{"text":"Managed sprint planning and workflow automation."}}}
        opts=v.headline_options(data,[{"classification":"preferred","jd_text":"Mobile apps"}],source,role_jd)
        self.assertTrue(opts)
        self.assertTrue(all("SaaS" in x["headline"] for x in opts))
        self.assertTrue(any("Mobile Products" in x["headline"] for x in opts))
        self.assertTrue(all(len(x["headline"])<=68 for x in opts))

    def test_internal_automation_positioning(self):
        d={"job":{"Title":"Product Owner - Internal Automation","Job description":"Internal tools and automation; AI agents"},
           "evidence":{"A":{"text":"Built internal CRM and workflow automation."},"B":{"text":"Shipped AI agents."}}}
        opts=v.headline_options(d,[{"classification":"mandatory","jd_text":"Internal tools and automation"}],source,role_jd)
        self.assertTrue(opts)
        self.assertIn("Internal Tools",opts[0]["headline"])
        self.assertIn("Workflow Automation",opts[0]["headline"])
        self.assertTrue(opts[0]["headline"].startswith("Product Manager |"))

    def test_no_domain_from_jd_only_or_mixed_sources(self):
        d={"job":{"Title":"Senior Product Manager, SaaS","Job description":"B2B SaaS, cloud, mobile apps"},
           "evidence":{"A":{"text":"Managed B2B clients."},"B":{"text":"SaaS product roadmap."}}}
        opts=v.headline_options(d,[],source,role_jd)
        self.assertTrue(opts)
        self.assertFalse(any("B2B SaaS" in x["headline"] or "Senior" in x["headline"] or "Cloud" in x["headline"] for x in opts))

    def test_row_fit_accepts_fill_only(self):
        before=rows()
        self.assertTrue(v.valid_addition(before,rows("Tools: Jira, Figma",160),"tools"))
        self.assertFalse(v.valid_addition(before,rows("Tools: Jira, Figma",160,font=10),"tools"))
        self.assertFalse(v.valid_addition(before,rows("Tools: Jira,",100,extra=(line("Figma"),)),"tools"))
        self.assertFalse(v.valid_addition(before,rows("Tools: Jira, Figma",580),"tools"))

    def test_unrelated_section_or_other_category_change_rejected(self):
        a,b=rows(),rows("Tools: Jira, Figma",160)
        b["outside"][0]=("CHANGED",(11,))
        self.assertFalse(v.valid_addition(a,b,"tools"))
        b=rows("Tools: Jira, Figma",160)
        b["rows"]["technical"]["text"]="Technical: SQL"
        self.assertFalse(v.valid_addition(a,b,"tools"))

    def test_only_approved_unused_category_candidates(self):
        a=rows()
        d={"skills":{"Jira":"tools","Figma":"tools","Python":"technical","Unknown":"tools","REST API":"technical","REST APIs":"technical"},
           "method_e_aliases":{"REST API":{"anchor":"REST APIs"}},
           "method_e_fast_ranked_skills":["Figma"],"job":{"Job description":"Figma"}}
        c=v.generic_candidates({"skills":["Jira","Python","REST API"]},d,lambda x:x,a,set())
        self.assertEqual(c,[("tools","Figma")])

    def test_expanded_candidates_prefer_tools_and_recognize_mobile(self):
        geom=v.skill_rows_from_lines([line("SKILLS"),line("Technical: SQL",r=180),
            line("Mobile: React Native",r=200),line("Tools: Jira",r=150),line("Languages: English")],595)
        d={"v16":True,"skills":{"Jira":"tools","Figma":"tools","n8n":"tools","SQL":"technical","Python":"technical","React Native":"mobile","Deep Linking":"mobile"},
           "job":{"Job description":"Workflow automation and mobile apps using SQL and n8n"}}
        c=v.generic_candidates({"skills":["Jira","SQL","React Native"]},d,lambda x:x,geom,set(),expanded=True)
        self.assertEqual(c[0],("tools","n8n"))
        self.assertIn(("mobile","Deep Linking"),c)
        self.assertNotIn(("tools","Jira"),c)

    def test_measured_batch_stays_within_family_and_width(self):
        geom={"rows":{"tools":{"slack":80,"fonts":[11]}}}
        font=SimpleNamespace(text_length=lambda t,fontsize:len(t)*4)
        picks=v.measured_batch([("tools","Jira"),("product","Agile"),("tools","Figma"),("tools","Long name out of space")],"tools",geom,3,font)
        self.assertEqual(picks,["Jira","Figma"])

    def test_trial_rollback_preserves_final_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);folder=work/"final";folder.mkdir()
            names=("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json")
            for n in names:(folder/n).write_bytes(b"baseline")
            raw={"skills":["Jira"]+[f"P{i}" for i in range(39)]}
            data={"skills":{s:"product" for s in raw["skills"]}|{"Jira":"tools","Figma":"tools"}}
            result={"pdf":str(folder/names[0]),"pages":1,"bottom_margin_pt":20,"minimum_font_pt":11}
            def render(*a):
                for n in names:(folder/n).write_bytes(b"rejected")
                return dict(result,minimum_font_pt=10)
            u=SimpleNamespace(errors=lambda *a:[],render=render)
            with patch.object(v,"inspect_pdf",return_value=rows()):
                r,x,report=v.optimize(SimpleNamespace(work=work),SimpleNamespace(be=None),{},raw,result,data,u,lambda x:x)
            self.assertEqual(r,raw);self.assertEqual(x,result);self.assertEqual(report["added"],[])
            self.assertTrue(all((folder/n).read_bytes()==b"baseline" for n in names))

    def test_trial_acceptance_and_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);folder=work/"final";folder.mkdir()
            for n in ("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json"):(folder/n).write_bytes(b"baseline")
            raw={"skills":["Jira"]+[f"P{i}" for i in range(42)]}
            data={"skills":{s:"product" for s in raw["skills"]}|{"Jira":"tools","Figma":"tools"}}
            result={"pdf":str(folder/"Tailored_Resume.pdf"),"pages":1,"bottom_margin_pt":20,"minimum_font_pt":11}
            u=SimpleNamespace(errors=lambda *a:[],render=lambda *a:dict(result))
            with patch.object(v,"inspect_pdf",side_effect=[rows(),rows("Tools: Jira, Figma",160)]):
                r,x,report=v.optimize(SimpleNamespace(work=work),SimpleNamespace(be=None),{},raw,result,data,u,lambda x:x)
            self.assertEqual(len(r["skills"]),44);self.assertEqual(report["added"],["Figma"])

if __name__=="__main__":unittest.main()
