import copy
import unittest
from types import SimpleNamespace
try:
    from deployment.v12 import method_e_fast_reliability as f
except ModuleNotFoundError:
    import method_e_fast_reliability as f


class Deferred(Exception):
    pass


class Reliability(unittest.TestCase):
    def fixture(self):
        criteria = [{"id": "R1", "classification": "mandatory"}, {"id": "R2", "classification": "responsibility"}]
        data = {"skills": {"Python": "technical", "SQL": "technical", "Roadmap": "product"}, "evidence": {"E1": {}}}
        answer = {"matches": [{"requirement_id": "R1", "status": "supported", "skills": ["Python"], "evidence_ids": [], "reason": "Missing citation"},
                              {"requirement_id": "R2", "status": "supported", "skills": ["SQL"], "evidence_ids": ["E1"], "reason": "Confirmed"}],
                  "ranked_skills": ["Python", "SQL", "Roadmap", "Invented", "SQL"]}
        return answer, criteria, data

    def test_bookingkit_missing_evidence(self):
        answer, criteria, data = self.fixture()
        before = copy.deepcopy(answer)
        fixed, diagnostics = f.sanitize_semantic(answer, criteria, data)
        self.assertEqual(fixed["matches"][0]["status"], "unconfirmed")
        self.assertEqual(fixed["matches"][0]["skills"], [])
        self.assertEqual(fixed["matches"][0]["evidence_ids"], [])
        self.assertEqual(fixed["matches"][1], answer["matches"][1])
        self.assertEqual(fixed["ranked_skills"], ["SQL", "Roadmap"])
        self.assertEqual(answer, before)
        self.assertTrue(diagnostics)

    def test_valid_independent_direct_skill_retained(self):
        answer, criteria, data = self.fixture()
        fixed, _ = f.sanitize_semantic(answer, criteria, data, direct=["Python"])
        self.assertIn("Python", fixed["ranked_skills"])
        self.assertEqual(fixed["matches"][0]["status"], "unconfirmed")

    def test_bad_evidence_does_not_get_credit(self):
        answer, criteria, data = self.fixture()
        answer["matches"][1]["evidence_ids"] = ["E1", "Invented"]
        fixed, _ = f.sanitize_semantic(answer, criteria, data)
        self.assertEqual([x["status"] for x in fixed["matches"]], ["unconfirmed", "unconfirmed"])
        self.assertNotIn("SQL", fixed["ranked_skills"])

    def test_duplicate_requirement_held(self):
        answer, criteria, data = self.fixture()
        answer["matches"][1]["requirement_id"] = "R1"
        with self.assertRaises(ValueError):
            f.sanitize_semantic(answer, criteria, data)

    def test_valid_plan_unchanged(self):
        answer, criteria, data = self.fixture()
        answer["matches"][0]["evidence_ids"] = ["E1"]
        answer["ranked_skills"] = ["Python", "SQL", "Roadmap"]
        fixed, diagnostics = f.sanitize_semantic(answer, criteria, data)
        self.assertEqual(fixed, answer)
        self.assertFalse(diagnostics)

    def test_navvis_typographic_anchor(self):
        jd = 'You own the product\nroadmap and “customer discovery”.'
        self.assertEqual(f.exact_anchor('product roadmap and "customer discovery"', jd), 'product\nroadmap and “customer discovery”')
        self.assertIsNone(f.exact_anchor('own all product strategy', jd))
        self.assertIsNone(f.exact_anchor('roadmap and customer discovery', jd))

    def test_anchor_ambiguity_fails_closed(self):
        self.assertIsNone(f.exact_anchor('product roadmap', 'product\nroadmap and product  roadmap'))
        self.assertIsNone(f.exact_anchor('duct roadmap', 'product\nroadmap'))

    def test_anchor_correction_keeps_requirement_fields(self):
        rows = [{"id": "R1", "jd_text": "own all strategy", "classification": "mandatory", "requirement": "Own roadmap"}]
        fixed, missing = f.repair_anchors(rows, "You own the product roadmap.")
        self.assertEqual(missing, ["R1"])
        corrected = f.apply_anchor_corrections(fixed, missing, [{"id": "R1", "jd_text": "own the product roadmap"}], "You own the product roadmap.")
        self.assertEqual(corrected[0], {**rows[0], "jd_text": "own the product roadmap"})
        with self.assertRaises(ValueError):
            f.apply_anchor_corrections(fixed, missing, [{"id": "R1", "jd_text": "own all strategy"}], "You own the product roadmap.")

    def test_qualifyze_admission_retry_only_once(self):
        calls = []
        def original(pipe,p,name,job,data,prompt,body,cap,schema,model):
            calls.append((cap, body))
            if len(calls) == 1:
                raise Deferred("Budget deferred: request would exceed configured admission limit")
            return {"success": True}
        u = SimpleNamespace(cached_response=original)
        p = SimpleNamespace(ac=SimpleNamespace(BudgetDeferred=Deferred))
        body = {"evidence": ["E1"]}
        with f.admission_recovery(u):
            self.assertEqual(u.cached_response(None,p,"method_e_ats_first_draft_v1",{}, {}, "prompt",body,5200), {"success": True})
        self.assertEqual(calls, [(5200, body), (3600, body)])
        self.assertIs(u.cached_response, original)

    def test_no_retry_quota_unknown_or_audit(self):
        for exc in (Deferred("quota exhausted"), Deferred("uncertain request"), RuntimeError("request would exceed configured admission limit")):
            self.assertIsNone(f.smaller_admission_cap("method_e_ats_first_draft_v1",5200,exc,Deferred))
        self.assertIsNone(f.smaller_admission_cap("final_pdf_audit",1600,Deferred("request would exceed configured admission limit"),Deferred))

    def test_second_admission_failure_propagates(self):
        calls = []
        def original(pipe,p,name,job,data,prompt,body,cap,schema,model):
            calls.append(cap)
            raise Deferred("request would exceed configured admission limit")
        u = SimpleNamespace(cached_response=original)
        p = SimpleNamespace(ac=SimpleNamespace(BudgetDeferred=Deferred))
        with self.assertRaises(Deferred):
            with f.admission_recovery(u):
                u.cached_response(None,p,"method_e_ats_first_draft_v1",{}, {}, "prompt",{},5200)
        self.assertEqual(calls, [5200,3600])
        self.assertIs(u.cached_response, original)


if __name__ == "__main__":
    unittest.main()
