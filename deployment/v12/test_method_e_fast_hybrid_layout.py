import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from deployment.v12 import method_e_fast_hybrid_layout as h,method_e_fast_v04 as v

class ProductionHybrid(unittest.TestCase):
    def test_padding_needs_positive_fact(self):
        data={"skills":{"Python":"technical","Postman":"tools","Figma":"tools"},
              "evidence":{"E":{"text":"Used Python and Figma.","limits":"Postman not confirmed"}}}
        u=SimpleNamespace(source_text=lambda e,ids:" ".join(e[i]["text"] for i in ids))
        e=SimpleNamespace(has_term=lambda text,s:s.casefold() in text.casefold())
        self.assertEqual(h.eligible_skills(data,u,e),{"Python","Figma"})

    def test_optimizer_respects_extra_evidence_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);folder=work/"final";folder.mkdir()
            for n in ("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json"):(folder/n).write_bytes(b"baseline")
            raw={"skills":["Jira"]+[f"P{i}" for i in range(39)]}
            data={"skills":{s:"product" for s in raw["skills"]}|{"Jira":"tools","Postman":"tools"}}
            result={"pdf":str(folder/"Tailored_Resume.pdf"),"pages":1,"bottom_margin_pt":20,"minimum_font_pt":11}
            u=SimpleNamespace(errors=lambda *a:[],render=lambda *a:self.fail("Unsupported addition rendered"))
            geom={"rows":{"tools":{"slack":300}}}
            with patch.object(v,"inspect_pdf",return_value=geom):
                r,x,report=v.optimize(SimpleNamespace(work=work),SimpleNamespace(be=None),{},raw,result,data,u,lambda x:x,eligible=set())
            self.assertEqual(r,raw);self.assertEqual(report["added"],[])

if __name__=="__main__":unittest.main()
