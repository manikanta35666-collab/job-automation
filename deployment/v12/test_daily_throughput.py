import json,unittest
from datetime import datetime,timezone
from deployment.v12 import simple_screen as screen, daily_auto as auto, intake_v15 as intake
from deployment.v12.history_guard import related_history
from vacancy_identity import exact_keys

def job(jid="j",company="Acme",title="Working Student Manufacturing",source="freehire-summary",url="https://startup.jobs/product-manager-123",description="We are hiring a working student for our production team."):
    return {"Job ID":jid,"Company":company,"Title":title,"Location":"Berlin, Germany",
            "Source":source,"URL":url,"Job description":description,"Application status":"Not applied",
            "Last seen UTC":datetime.now(timezone.utc).isoformat()}

class ManualLane(unittest.TestCase):
    def test_incomplete_listing_visible_but_not_approved(self):
        j=job()
        status=screen.classify_all({"j":j},{},{})["j"]
        self.assertTrue(screen.review_visible(status))
        self.assertFalse(screen.eligible(status))
        self.assertFalse(screen.needs_owner_approval("Generate resume",status,{}))
        fields,_=intake.fit_display(j,{},status,{})
        self.assertIn("generic resume possible",fields[1]);self.assertEqual(fields[0],"")
    def test_applied_alias_suppresses_summary(self):
        j=job(company="Scalable GmbH",title="Working Student Production Engineering - Machining (m/f/x)")
        hist={"old":{"Company":"Scalable Capital","Title":j["Title"],"Application Status":"Applied"}}
        self.assertIn("duplicate review",screen.classify_all({"j":j},hist,{})["j"].lower())
    def test_prior_queue_applied_suppresses_alternate(self):
        old=job("old","Bjak","Working Student Production - Assembly","LinkedIn (Apify)","https://www.linkedin.com/jobs/view/123")
        new=job("new","Bjak","Working Student Production - Assembly")
        r=screen.classify_all({"old":old,"new":new},{},{},{"old":{"Your decision":"Applied"}})
        self.assertIn("prior owner decision",r["new"])
    def test_distinct_roles_not_suppressed(self):
        j=job(company="Bjak",title="Working Student Production - Machining")
        hist={"old":{"Company":"Bjak","Title":"Working Student Production - Assembly","Application Status":"Applied"}}
        self.assertTrue(screen.review_visible(screen.classify_all({"j":j},hist,{})["j"]))
    def test_linkedin_slug_and_id(self):
        a=job(url="https://www.linkedin.com/jobs/view/product-manager-at-acme-123456?trackingId=abc")
        b=job(url="https://de.linkedin.com/jobs/view/123456?refId=x")
        self.assertIn(("listing","linkedin","123456"),set(exact_keys(a))&set(exact_keys(b)))
    def test_known_bad_language_or_location_not_visible(self):
        for j in (job(description="Fluent German is mandatory."),dict(job(),Location="Paris, France")):
            self.assertFalse(screen.review_visible(screen.classify_all({"j":j},{},{})["j"]))
    def test_summary_does_not_displace_full_candidate(self):
        full=job("full",source="greenhouse",url="https://boards.greenhouse.io/acme/jobs/10")
        summary=job("summary")
        statuses={"full":"Suitable: basic fit","summary":screen.MANUAL_PREFIX+" check"}
        self.assertNotIn("full",screen.manual_duplicate_holds({"full":full,"summary":summary},statuses))
        self.assertIn("summary",screen.manual_duplicate_holds({"full":full,"summary":summary},statuses))

class AutoPolicy(unittest.TestCase):
    def fixture(self,jid="j",company="Acme"):
        jd=("Responsibilities: You will own the product roadmap and collaborate with engineering. "
            "Requirements: You have experience with platform products and product management. ")*12
        j=job(jid,company,source="greenhouse",url="https://boards.greenhouse.io/acme/jobs/"+str(100+len(jid))+jid.replace("j",""),description=jd)
        fp=screen.fingerprint(j)
        e={"Your decision":"Pending review","Evaluation fingerprint":fp}
        rows=[{"classification":c,"career_status":"full","reason":"Verified"} for c in ("mandatory","responsibility")]
        rec={"Evaluation fingerprint":fp,"Evaluator version":intake.VERSION,"Knowledge version":auto.KB_HASH,
             "Generic baseline hash":intake.BASELINE_SHA,"Recommendation":"Generate resume","Professional fit":"82",
             "Known requirement weight %":"92","Criteria JSON":json.dumps(rows)}
        return j,e,rec
    def test_fit_and_current_fingerprint_required(self):
        j,e,r=self.fixture()
        self.assertTrue(auto.high_fit(j,e,r))
        self.assertFalse(auto.high_fit(j,e,dict(r,**{"Evaluation fingerprint":"stale"})))
        self.assertFalse(auto.high_fit(j,dict(e,**{"Your decision":"Applied"}),r))
        self.assertFalse(auto.high_fit(j,e,dict(r,**{"Recommendation":"Review eligibility"})))
        self.assertFalse(auto.high_fit(dict(j,Source="freehire-summary"),e,r))
        self.assertFalse(auto.high_fit(dict(j,**{"Last seen UTC":"2020-01-01T00:00:00Z"}),e,r))
    def test_limit_diversified_and_history_safe(self):
        js,es,rs={},{},{}
        for i in range(25):
            k=f"j{i}";js[k],es[k],rs[k]=self.fixture(k,"Company "+str(i))
        status={k:"Suitable: basic fit" for k in js}
        ledger={"old":{"Authorized Berlin day":"2026-12-21"}}
        result=auto.choose(js,{"j0":{}},es,rs,status,ledger,"2026-12-21")
        self.assertEqual(len(result),15);self.assertNotIn("j0",result)
    def test_no_repeat_attempt_same_day(self):
        day="2026-12-21";ledger={"j":{"Evaluation fingerprint":"fp","Last attempt Berlin day":day}}
        self.assertFalse(auto.attempt_allowed(ledger,"j","fp",day))
        self.assertTrue(auto.attempt_allowed(ledger,"j","fp","2026-12-22"))
        full={str(i):{"Evaluation fingerprint":"fp","Last attempt Berlin day":day} for i in range(auto.MAX_ATTEMPTS)}
        full["j"]={"Evaluation fingerprint":"fp","Last attempt Berlin day":""}
        self.assertFalse(auto.attempt_allowed(full,"j","fp",day))
    def test_old_automatic_fingerprint_fails_closed(self):
        day="2026-12-21"
        ledger={"j":{"Evaluation fingerprint":"old","Last attempt Berlin day":""}}
        self.assertFalse(auto.attempt_allowed(ledger,"j","new",day))
        ledger["j"]["Attempt count"]="2"
        self.assertFalse(auto.attempt_allowed(ledger,"j","old",day))
    def test_generic_master_high_fit_can_be_tailored(self):
        j,e,r=self.fixture()
        self.assertTrue(auto.high_fit(j,e,dict(r,Recommendation="Generic possible — verify master")))
    def test_publication_not_attempts_controls_output_limit(self):
        day="2026-12-21"
        ledger={"j":{"Evaluation fingerprint":"fp","Last attempt Berlin day":""}}
        self.assertTrue(auto.attempt_allowed(ledger,"j","fp",day,14))
        self.assertFalse(auto.attempt_allowed(ledger,"j","fp",day,15))
        self.assertEqual(auto.published_today({"a":{"Resume URL":"url","Resume File ID":"id","Created UTC":"2026-12-20T23:30:00+00:00"},"b":{"Created UTC":"2026-12-21T11:00:00+00:00"}},day),1)
class FullDescription(unittest.TestCase):
    def test_alternate_section_headings(self):
        from jd_quality import health
        duties="\n".join(["Identify customer problems using qualitative research and data.",
                          "Build prototypes alongside technical teams and test assumptions.",
                          "Own initiatives from discovery through launch and measure outcomes."]*4)
        reqs="\n".join(["Strong product judgment and analytical thinking are essential.",
                         "Demonstrated ability to work across complex product initiatives.",
                         "Clear written communication and effective stakeholder collaboration."]*4)
        jd="The Role\n"+duties+"\nWhat We're Looking For\n"+reqs
        self.assertTrue(health({"Source":"manual","Job description":jd})["ready"])
        self.assertFalse(health({"Source":"freehire-summary","Job description":jd})["ready"])
        self.assertFalse(health({"Source":"manual","Job description":"The Role\nWhat We're Looking For\n"+"Benefits "*180})["ready"])
if __name__=="__main__":unittest.main()
