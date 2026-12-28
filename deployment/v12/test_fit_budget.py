"""Offline fit budget selection contracts (no provider or live store)."""
import json
import unittest
from types import SimpleNamespace
from deployment.v12 import fit_v15 as f

class BudgetDeferred(RuntimeError):pass

class FakeClient:
    def __init__(self,preferred=170000,fallback=17000,transport=False):
        self.reserves={"gpt-6.1-terra":preferred,f.FIT_BUDGET_MODEL:fallback}
        self.wires=[]
        self.transport=transport
    def _admission(self,endpoint,wire):
        self.wires.append((endpoint,wire))
        if self.transport:raise BudgetDeferred("Input byte ceiling exceeded")
        return wire["model"],self.reserves[wire["model"]]

class TestFitBudget(unittest.TestCase):
    def setUp(self):
        self.p=SimpleNamespace(MATCH="gpt-6.1-terra",ac=SimpleNamespace(
            PRICES={"gpt-6.1-terra":("1","5"),f.FIT_BUDGET_MODEL:("0.1","0.5")},
            micros=lambda v:round(v*1e6),BudgetDeferred=BudgetDeferred))
        self.u=SimpleNamespace(compact=lambda v:json.dumps(v,sort_keys=True),
            obj=lambda v:{"type":"object","properties":v,"required":list(v),"additionalProperties":False},
            STR={"type":"string"},IDS={"type":"array","items":{"type":"string"}})
        self.body={"context":{"evidence":{"E":{"facts":["Verified fact"],"limits":["Scope restriction"]}}},
            "generic_resume":"actual baseline","generic_baseline_sha256":"hash"}
    def test_preferred_retained_when_full_request_fits(self):
        client=FakeClient(preferred=100000)
        self.assertEqual(f.select_fit_model(client,self.p,self.u,self.body),("gpt-6.1-terra",100000))
        self.assertEqual(len(client.wires),1)
    def test_asymmetric_reservation_uses_low_cost_fit_only_model(self):
        client=FakeClient()
        self.assertEqual(f.select_fit_model(client,self.p,self.u,self.body),(f.FIT_BUDGET_MODEL,17000))
        self.assertEqual(len(client.wires),2)
        a,b=[w for _,w in client.wires]
        self.assertEqual({k:v for k,v in a.items() if k!="model"},{k:v for k,v in b.items() if k!="model"})
        self.assertEqual(json.loads(b["input"]),self.body)
        self.assertEqual(b["max_output_tokens"],f.FIT_OUTPUT_CAP)
        self.assertFalse(b["store"])
    def test_no_model_admitted_if_cap_exceeded(self):
        with self.assertRaises(BudgetDeferred):
            f.select_fit_model(FakeClient(fallback=100001),self.p,self.u,self.body)
    def test_no_retry_of_transport_oversize(self):
        with self.assertRaises(BudgetDeferred):
            f.select_fit_model(FakeClient(transport=True),self.p,self.u,self.body)
    def test_generic_bad_quote_never_scores(self):
        self.u.check=lambda ok,msg: None if ok else (_ for _ in ()).throw(ValueError(msg))
        self.u.source_text=lambda e,ids:"Verified fact from source evidence"
        rows=[{"id":i,"classification":c,"jd_quote":"Exact requirement phrase "+i,
               "requirement":"Requirement "+i,"career_status":"full","evidence_ids":["E"],
               "evidence_quote":"Verified fact","generic_status":"full",
               "generic_quote":"fabricated quote","reason":"Proof"} for i,c in [("A","mandatory"),("B","responsibility")]]
        valid=f.validate(rows,"Exact requirement phrase A. Exact requirement phrase B.",
                         {"evidence":{"E":{"facts":["Verified fact from source evidence"]}}},"Actual generic text",self.u)
        self.assertTrue(all(r["generic_status"]=="unknown" and r["generic_quote"]=="" and "Generic citation not verified" in r["reason"] for r in valid))
        self.assertTrue(all(r["career_status"]=="full" for r in valid))
        score=f.score_rows(valid)
        self.assertEqual(score["professional"],100.0)
        self.assertEqual(score["generic"],"")
        self.assertEqual(score["recommendation"],"Needs generic evidence review")
    def test_bad_professional_quote_still_fails_validation(self):
        self.u.check=lambda ok,msg: None if ok else (_ for _ in ()).throw(ValueError(msg))
        self.u.source_text=lambda e,ids:"Verified fact from source evidence"
        rows=[{"id":i,"classification":c,"jd_quote":"Exact requirement phrase "+i,
               "requirement":"Requirement "+i,"career_status":"full","evidence_ids":["E"],
               "evidence_quote":"fabricated claim","generic_status":"unknown",
               "generic_quote":"","reason":"Proof"} for i,c in [("A","mandatory"),("B","responsibility")]]
        with self.assertRaisesRegex(ValueError,"Unanchored career evidence"):
            f.validate(rows,"Exact requirement phrase A. Exact requirement phrase B.",
                       {"evidence":{"E":{"facts":["Verified fact from source evidence"]}}},"Actual generic text",self.u)
    def test_hold_record_has_no_scores_and_no_approval(self):
        cells=f.fit_hold_cells("J","fp","KB","Unanchored career evidence")
        self.assertEqual(len(cells),14)
        self.assertEqual(cells[:4],["J","fp","KB",f.VERSION])
        self.assertEqual(cells[4:8],["","","",""])
        self.assertEqual(cells[8],"Needs evidence review — fit withheld")
        self.assertEqual(cells[11],"[]")
        self.assertEqual(cells[13],f.BASELINE_SHA)
    def test_hold_write_is_explicit_and_never_appends_over_existing(self):
        class Sheet:
            row_count=100
            def __init__(self):self.rows={2:["existing"]}
            def row_values(self,row):return self.rows.get(row,[])
            def update(self,range_name,values,value_input_option):
                self.rows[int(range_name.split(":")[0][1:])]=values[0]
        ws=Sheet();existing={"existing":(2,{})}
        cells=f.fit_hold_cells("J","fp","KB","Incomplete")
        f.write_fit_record(ws,existing,"J",cells)
        self.assertEqual(ws.rows[2],["existing"])
        self.assertEqual(ws.rows[3],cells)
        self.assertEqual(existing["J"][0],3)
        f.write_fit_record(ws,existing,"J",cells)
        self.assertEqual(len(ws.rows),2)
        ws.rows[4]=["owner-data"]
        with self.assertRaisesRegex(RuntimeError,"occupied"):
            f.write_fit_record(ws,existing,"K",f.fit_hold_cells("K","fp","KB","Incomplete"))
    def test_unpriced_fallback_not_used(self):
        del self.p.ac.PRICES[f.FIT_BUDGET_MODEL]
        client=FakeClient()
        with self.assertRaises(BudgetDeferred):
            f.select_fit_model(client,self.p,self.u,self.body)
        self.assertEqual(len(client.wires),1)

if __name__=="__main__":unittest.main()
