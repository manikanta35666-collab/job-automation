import unittest
from deployment.v12.method_e_transport_recovery import compact_body,scoped_repair_body,is_input_limit,transport_recovery
from types import SimpleNamespace
class Recovery(unittest.TestCase):
    def fixture(self):
        return {"context":{"evidence":{"E":{"facts_ids":["F"],"limits":["scope"]},"F":{"facts_ids":[]},"Z":{"facts_ids":[]}},"metrics":{"M":{"evidence_id":"F"},"N":{"evidence_id":"Z"}},"skills":{"SQL":"Technical"},"tailoring_rules":{"never":"invent"},"immutable_profile":{"degree":"Economics"},"method_e_placement_plan":[{"term":"SQL","evidence_ids":["E"]}],"method_e_priority_skills":["SQL"]},"previous_draft":{"summary_evidence_ids":["E"],"roles":{"AG":[{"evidence_ids":["E"],"metric_ids":["M"]}]}}}
    def test_audit_full_evidence(self):
        b=self.fixture();a=compact_body(b,"final_pdf_audit")
        self.assertEqual(a["context"]["evidence"],b["context"]["evidence"])
        self.assertEqual(a["context"]["metrics"],b["context"]["metrics"])
        self.assertEqual(a["context"]["tailoring_rules"],b["context"]["tailoring_rules"])
        self.assertEqual(scoped_repair_body(b,"final_pdf_audit"),a)
    def test_repair_closure(self):
        b=self.fixture();a=scoped_repair_body(b,"method_e_structural_repair_v1")
        self.assertEqual(set(a["context"]["evidence"]),{"E","F"})
        self.assertEqual(set(a["context"]["metrics"]),{"M"})
        self.assertEqual(a["context"]["evidence"]["E"]["limits"],["scope"])
        self.assertEqual(a["context"]["immutable_profile"],b["context"]["immutable_profile"])
        self.assertEqual(set(b["context"]["evidence"]),{"E","F","Z"})
    def test_input_specific(self):
        self.assertTrue(is_input_limit(ValueError("Input byte ceiling exceeded")))
        self.assertFalse(is_input_limit(ValueError("Budget deferred: request would exceed configured admission limit")))
    def test_one_retry_and_restore(self):
        calls=[]
        class Deferred(Exception):pass
        def f(pipe,p,name,job,data,prompt,body,cap,schema,model):
            calls.append(name)
            if len(calls)==1:raise ValueError("Incomplete or refused response")
            return {"ok":True}
        u=SimpleNamespace(cached_response=f,compact=lambda x:str(x));p=SimpleNamespace(ac=SimpleNamespace(Deferred=Deferred))
        with transport_recovery(u):
            self.assertEqual(u.cached_response(None,p,"final_pdf_audit",{},{},"audit",self.fixture()),{"ok":True})
        self.assertIs(u.cached_response,f)
        self.assertEqual(calls,["final_pdf_audit","final_pdf_audit_transport_recovery_v1"])
if __name__=="__main__":unittest.main()
