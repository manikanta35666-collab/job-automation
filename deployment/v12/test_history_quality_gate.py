import unittest
from deployment.v12.history_guard import related_history,has_history,has_pdf
from deployment.v12.quality_gate import weak_mandatory_fit

class HistoryTest(unittest.TestCase):
    def job(self,company,title,url=""):
        return {"Company":company,"Title":title,"URL":url}
    def test_exact_identity_manual_no_jobs_row(self):
        apps={"old":{"Company":"Other Name","Title":"PM","Career URL":"https://boards.greenhouse.io/acme/jobs/12","Application Status":"Applied"}}
        jobs={"new":self.job("Acme","Changed title","https://job-boards.greenhouse.io/acme/jobs/12?utm_source=x")}
        self.assertTrue(related_history(jobs,apps)["new"].startswith("Duplicate:"))
    def test_same_title_distinct_requisition_held_not_merged(self):
        apps={"old":{"Company":"Acme GmbH","Title":"Senior Product Manager (m/f/d) - Berlin","Career URL":"https://jobs.smartrecruiters.com/acme/111","Application Status":"Rejected"}}
        jobs={"new":self.job("Acme","Senior Product Manager - Hamburg","https://jobs.smartrecruiters.com/acme/222"),
              "different":self.job("Acme","Senior Product Manager - Payments","https://jobs.smartrecruiters.com/acme/333")}
        result=related_history(jobs,apps)
        self.assertTrue(result["new"].startswith("Needs duplicate review:"))
        self.assertNotIn("different",result)
    def test_alternate_pdf_no_submission(self):
        app={"Company":"Acme","Title":"Technical PM","Application Status":"Not applied","Additional resume PDF":"https://drive.google.com/file/d/abc/view"}
        self.assertTrue(has_pdf(app));self.assertTrue(has_history(app))
        self.assertIn("new",related_history({"new":self.job("Acme","Technical PM")},{"old":app}))
    def test_no_history_for_empty_placeholder(self):
        self.assertFalse(has_history({"Application Status":"Not applied"}))
        self.assertEqual(related_history({"new":self.job("Acme","PM")},{"old":{"Company":"Acme","Title":"PM","Application Status":"Not applied"}}),{})
    def test_different_company_not_held(self):
        self.assertEqual(related_history({"new":self.job("Other","PM")},{"old":{"Company":"Acme","Title":"PM","Application Status":"Applied"}}),{})

class QualityTest(unittest.TestCase):
    def fixture(self,statuses):
        criteria=[{"id":str(i),"classification":"mandatory"} for i in range(len(statuses))]
        matches=[{"requirement_id":str(i),"status":s} for i,s in enumerate(statuses)]
        return criteria,matches
    def test_majority_unconfirmed_held(self):
        self.assertEqual(weak_mandatory_fit(*self.fixture(["unconfirmed","unconfirmed","supported"]))["unconfirmed"],2)
    def test_transferable_is_not_missing(self):
        self.assertIsNone(weak_mandatory_fit(*self.fixture(["transferable","transferable","supported"])))
    def test_small_sample_and_half_not_held(self):
        self.assertIsNone(weak_mandatory_fit(*self.fixture(["unconfirmed","unconfirmed"])))
        self.assertIsNone(weak_mandatory_fit(*self.fixture(["unconfirmed","unconfirmed","supported","supported"])))
if __name__=="__main__":unittest.main()
