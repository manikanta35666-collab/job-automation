import unittest
from unittest.mock import patch,MagicMock
from datetime import datetime,timezone,timedelta
from tests.test_hosted_vacancy import JOB,payload,html
from hosted_vacancy import parse,redirect_allowed
from aggregator_vacancy import resolve,supported
from recovery_transport import get,RateLimited,RecoveryDeferred,seed,blocked,fair_select
from deployment.v12.intake_v15 import recovery_keys

class RecoveryTests(unittest.TestCase):
    def test_numeric_slug_requires_original_identifier(self):
        target="https://acme.recruitee.com/o/product-manager"
        self.assertTrue(redirect_allowed(JOB["URL"],target))
        for value in ("999",None):
            with self.assertRaises(ValueError):parse(JOB,html(payload(url=target,identifier={"value":value})),final_url=target)
        self.assertEqual(parse(JOB,html(payload(url=target,identifier={"value":"12345"})),final_url=target)["URL"],JOB["URL"])
    def test_wrong_tenant_or_listing_rejected(self):
        for target in ("https://evil.recruitee.com/o/12345","https://acme.recruitee.com/","http://acme.recruitee.com/o/12345"):
            self.assertFalse(redirect_allowed(JOB["URL"],target))
    def test_numeric_id_canonical_path(self):
        job={**JOB,"URL":"https://acme.softgarden.io/job/12345/old"}
        target="https://acme.softgarden.io/job/12345/new"
        self.assertEqual(parse(job,html(payload(url=target)),final_url=target)["URL"],job["URL"])
        self.assertTrue(set(recovery_keys(job))&set(recovery_keys({**job,"URL":target})))
    def test_structured_country_code_and_missing_location(self):
        from jd_quality import discovery_location
        from geography import location_fit
        new=parse(JOB,html(payload(applicantLocationRequirements=[{"@type":"Country","name":"DE"}])))
        self.assertEqual(discovery_location(new),"Germany")
        self.assertNotEqual(location_fit("Berlin, DE, United States"),"Germany")
        self.assertEqual(discovery_location({**JOB,"Location":"Location unverified"}),"Remote eligibility review")
        self.assertEqual(discovery_location({**JOB,"Location":"Location unverified","Job description":"You can work from Germany."}),"Germany")
    def test_aggregator_only_explicit_verified_link(self):
        j={**JOB,"URL":"https://englishjobsgermany.com/jobs/6b1cecb86609c42ffd2a4b61"}
        url="https://job-boards.greenhouse.io/acme/jobs/12345"
        data=payload(url=j["URL"],sameAs=url)
        self.assertTrue(supported(j["URL"]))
        self.assertEqual(resolve(j,html(data)),url)
        with self.assertRaises(ValueError):resolve(j,html(payload(url=j["URL"],sameAs="https://evil.example/x")))
        with self.assertRaises(ValueError):resolve(j,html(payload(url=j["URL"],sameAs=[url,url+"6"])))
        with self.assertRaises(ValueError):resolve(j,html(payload(url=j["URL"],sameAs=url,hiringOrganization={"name":"Wrong"})))
        self.assertFalse(supported("https://www.linkedin.com/jobs/view/123"))
    def test_rate_limit_blocks_all_tenants_and_seeds_future_run(self):
        import recovery_transport as r
        with patch.dict(r._until,{},clear=True),patch("requests.get") as request:
            response=MagicMock(status_code=429,headers={"Retry-After":"86400"})
            request.return_value=response
            with self.assertRaises(RateLimited) as cm:get("https://a.myworkdayjobs.com/a/job/A")
            self.assertIn("provider=workday; retry_at=",str(cm.exception))
            with self.assertRaises(RecoveryDeferred):get("https://b.myworkdayjobs.com/b/job/B")
            self.assertEqual(request.call_count,1)
            r._until.clear()
            seed(str(cm.exception),datetime.now(timezone.utc).isoformat(),"https://a.myworkdayjobs.com/a/job/A")
            self.assertTrue(blocked("workday"))
    def test_fairness_and_blocked_provider(self):
        import recovery_transport as r
        with patch.dict(r._until,{},clear=True):
            candidates=[((i,),str(i),i,{"URL":"https://a.myworkdayjobs.com/a/job/A"+str(i)},"") for i in range(25)]
            candidates.append(((99,),"99",99,JOB,""))
            selected=fair_select(candidates,50)
            self.assertEqual(len(selected),11)
            self.assertEqual(selected[1][1],"99")
            seed("ValueError: hosted posting HTTP 429",datetime.now(timezone.utc).isoformat(),candidates[0][3]["URL"])
            self.assertEqual([x[1] for x in fair_select(candidates,50)],["99"])
if __name__=="__main__":unittest.main()
