import unittest
from unittest.mock import patch
from jd_quality import health,prefer_incoming,lever_full,location_from_jd,fetch_exact
from deployment.v12 import intake_v15,fit_v15
JD=("Your responsibilities: Own the product roadmap and collaborate with engineering to deliver B2B SaaS integrations. "
    "Requirements: 5+ years of product management, experience with APIs and SQL, customer discovery and stakeholder management. ")*5
def job(**kw):return {"Job ID":"x","Company":"Acme","Title":"Product Manager","Location":"Berlin","Source":"lever","URL":"https://jobs.lever.co/acme/11111111-1111-1111-1111-111111111111","Job description":JD}|kw
class IntakeTests(unittest.TestCase):
    def test_teaser_not_jd(self):
        teaser="Join our innovative company and be part of our global mission to change the world. "*20
        self.assertFalse(health(job(**{"Job description":teaser}))["ready"])
        self.assertFalse(health(job(Source="freehire-summary"))["ready"])
        self.assertTrue(health(job())["ready"])
    def test_lever_lists(self):
        text=lever_full({"descriptionPlain":"Our company.","lists":[{"text":"Responsibilities","content":"<li>Own roadmap</li>"},{"text":"Requirements","content":"<li>5 years and SQL</li>"}],"additionalPlain":"Benefits"})
        self.assertIn("5 years and SQL",text);self.assertIn("Own roadmap",text);self.assertIn("Benefits",text)
    def test_prevent_downgrade(self):
        self.assertFalse(prefer_incoming(job(),job(**{"Job description":"Apply now."})))
        self.assertTrue(prefer_incoming(job(Source="freehire-summary"),job()))
    def test_location(self):
        self.assertNotEqual(location_from_jd("Remote Europe","Our company is headquartered in Germany."),"Germany")
        self.assertEqual(location_from_jd("Remote Europe","You can work remotely from Germany."),"Germany")
        self.assertNotEqual(location_from_jd("Remote Europe","Work remotely from Germany except Germany."),"Germany")
    def test_no_title_only_manual_link(self):
        a=job();b=job(URL="https://another.example/abc",**{"Job description":JD+" Another project."})
        self.assertEqual(intake_v15.related_safe(a,b),"")
        b["Job description"]=JD
        self.assertEqual(intake_v15.related_safe(a,b),"confirmed identical full text")
        b["URL"]="https://jobs.lever.co/acme/22222222-2222-2222-2222-222222222222"
        self.assertEqual(intake_v15.related_safe(a,b),"")
    def test_exact_official_fetch(self):
        from types import SimpleNamespace
        payload={"id":"11111111-1111-1111-1111-111111111111","text":"Product Manager","categories":{"location":"Berlin"},"descriptionPlain":"Company introduction.","lists":[{"text":"Responsibilities and requirements","content":JD}]}
        with patch("jd_quality._get",return_value=SimpleNamespace(json=lambda:payload)) as get:
            r=fetch_exact(job(Source="freehire-summary"))
        self.assertTrue(health(r)["ready"]);self.assertIn("Requirements",r["Job description"]);self.assertIn("api.lever.co",get.call_args[0][0])
        with self.assertRaises(ValueError):fetch_exact(job(URL="https://unknown.example/job"))
    def test_eligibility_scope(self):
        data={"years_of_experience":"5+","employment":[],"immutable_profile":{"education":[{}]}}
        self.assertEqual(fit_v15.eligibility_from_profile("4+ years of product management experience",data)[0],"full")
        self.assertEqual(fit_v15.eligibility_from_profile("6+ years of product management experience",data)[0],"partial")
        self.assertEqual(fit_v15.eligibility_from_profile("3+ years in fintech product management",data)[0],"unknown")
        self.assertEqual(fit_v15.eligibility_from_profile("C2 English required",data)[0],"unknown")
        self.assertEqual(fit_v15.eligibility_from_profile("Must have the right to work in Germany",data)[0],"unknown")
    def test_fit_is_not_keyword_relevance(self):
        rows=[{"classification":"mandatory","career_status":"full","generic_status":"partial"},{"classification":"responsibility","career_status":"full","generic_status":"full"}]
        sc=fit_v15.score_rows(rows)
        self.assertEqual(sc["professional"],100);self.assertEqual(sc["recommendation"],"Generate resume")
        rows[0]["career_status"]="unknown";rows[0]["generic_status"]="absent"
        self.assertEqual(fit_v15.score_rows(rows)["professional"],"")
        self.assertNotEqual(fit_v15.score_rows(rows)["recommendation"],"Generate resume")
        rows.append({"classification":"eligibility","career_status":"unknown","generic_status":"unknown"})
        self.assertEqual(fit_v15.score_rows(rows)["recommendation"],"Review eligibility")
if __name__=="__main__":unittest.main()
