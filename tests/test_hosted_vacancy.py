import json,unittest
from datetime import datetime,timezone
from hosted_vacancy import provider,parse
from jd_quality import discovery_location,location_from_jd,health
from geography import location_fit

JD=("Responsibilities: Own the SaaS roadmap and lead stakeholder collaboration with engineering. "
    "Requirements: experience with customer discovery and five years of product management. ")*7
JOB={"Company":"Acme GmbH","Title":"Product Manager","URL":"https://acme.recruitee.com/o/12345",
     "Source":"freehire-summary","Location":"Remote Europe","Job description":"Teaser"}
def payload(**kw):
    return {"@type":"JobPosting","title":JOB["Title"],"hiringOrganization":{"name":"Acme"},
            "url":JOB["URL"],"description":JD,"jobLocationType":"TELECOMMUTE",
            "applicantLocationRequirements":[{"@type":"Country","name":"Germany"}]}|kw
def html(*items):return '<script type="application/ld+json">'+json.dumps({"@graph":list(items)})+'</script>'
class HostedTests(unittest.TestCase):
    def test_provider_strict(self):
        self.assertEqual(provider(JOB["URL"]),"recruitee.com")
        for url in ["https://acme.recruitee.com.evil.example/o/12345","http://acme.recruitee.com/o/12345",
                    "https://acme.recruitee.com:8443/o/12345","https://acme.recruitee.com/",
                    "https://username@acme.recruitee.com/o/12345"]:
            self.assertFalse(provider(url),url)
    def test_full_verified_recovery(self):
        j=parse(JOB,html(payload()))
        self.assertTrue(health(j)["ready"])
        self.assertEqual(discovery_location(j),"Germany")
        self.assertEqual(j["URL"],JOB["URL"])
    def test_wrong_employer_and_wrong_title_rejected(self):
        for p in (payload(hiringOrganization={"name":"Another employer"}),payload(title="Sales Manager")):
            with self.assertRaises(ValueError):parse(JOB,html(p))
    def test_mismatching_url_rejected(self):
        with self.assertRaises(ValueError):parse(JOB,html(payload(url="https://acme.recruitee.com/o/other")))
    def test_multiple_candidates_rejected(self):
        with self.assertRaises(ValueError):parse(JOB,html(payload(),payload()))
    def test_expired_rejected(self):
        with self.assertRaisesRegex(ValueError,"expired"):
            parse(JOB,html(payload(validThrough="2020-01-01")),now=datetime(2026,12,21,tzinfo=timezone.utc))
    def test_remote_foreign_office_not_clearance(self):
        j=parse(JOB,html(payload(applicantLocationRequirements=[],jobLocation={"address":{"addressCountry":"Germany"}})))
        self.assertEqual(j["Location"],"Remote")
        self.assertNotEqual(discovery_location(j),"Germany")
    def test_remote_eu_generic_vs_explicit(self):
        self.assertNotEqual(location_from_jd("Remote Europe","Our company is headquartered in Germany."),"Germany")
        self.assertEqual(location_from_jd("Remote Europe","You can work from anywhere in the European Union."),"Germany")
        self.assertNotEqual(location_from_jd("Remote Europe","You can work from anywhere in the European Union except Germany."),"Germany")
    def test_us_only_remote(self):
        self.assertEqual(location_fit("Remote - DC; Remote - NYC"),"")
        self.assertEqual(location_fit("Remote - AZ; Remote - CA; Remote - TX"),"")
        self.assertNotEqual(location_fit("Remote - Europe; Remote - NYC"),"")
    def test_summary_never_passes(self):
        self.assertFalse(health({**JOB,"Job description":JD})["ready"])
if __name__=="__main__":unittest.main()
