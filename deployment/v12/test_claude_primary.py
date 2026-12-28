import unittest,json
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
from deployment.v12 import review_policy as review,daily_auto as auto,simple_screen as screen,intake_v15 as intake
from deployment.v12.test_daily_throughput import AutoPolicy
class ClaudePolicy(unittest.TestCase):
    def setUp(self):
        self.job,self.pending,self.internal=AutoPolicy().fixture()
        self.entry={**self.pending,"Evaluation version":review.CLAUDE_VERSION,"Match score":70,
                    "Your decision":"Generate resume","AI recommendation":"Generate resume",
                    "German requirement":"None stated","Key strengths / reasoning":"Company B platform and API ownership",
                    "Gaps and blockers":"Adjacent product domain"}
    def test_direct_70_threshold_and_no_unscored_auto(self):
        self.assertTrue(review.approval(self.job,self.entry))
        self.assertTrue(auto.valid_approval(self.job,self.entry,{}))
        self.assertFalse(auto.valid_approval(self.job,dict(self.entry,**{"Match score":69}),{}))
        self.assertFalse(auto.valid_approval(self.job,dict(self.entry,**{"Match score":""}),{}))
        self.assertTrue(auto.valid_approval(self.job,dict(self.entry,**{"Match score":60,"AI recommendation":"Owner request"}),{},True))
        self.assertFalse(auto.valid_approval(self.job,dict(self.entry,**{"Match score":60,"AI recommendation":"Owner request"}),{}))
    def test_live_direct_handoff_before_version_write(self):
        # Reproduce production #107: owner/Claude wrote only E:I and L.
        for marker in ("Fit not assessed","",review.WAIT_PREFIX+"2026-12-21T17:00:00+00:00"):
            e=dict(self.entry,**{"Evaluation version":marker,"Match score":"79"})
            self.assertTrue(review.approval(self.job,e,{}))
            self.assertTrue(auto.valid_approval(self.job,e,{}))
            jobid=self.job["Job ID"];status={jobid:"Suitable: basic fit"}
            self.assertEqual(auto.approved_ids({jobid:self.job},{},{jobid:e},{},status,{},set(),"2026-12-21"),[jobid])
            self.assertEqual(auto.approved_ids({jobid:self.job},{},{jobid:e},{},status,{jobid:{"Evaluation fingerprint":screen.fingerprint(self.job),"Last attempt Berlin day":"2026-12-21","Attempt count":"1"}},set(),"2026-12-21"),[])
            for bad in ({"Match score":""},{"Match score":69},{"Gaps and blockers":""},{"AI recommendation":"Hold"},{"Evaluation fingerprint":"stale"},{"Your decision":"Hold"},{"Evaluation version":"fit-v16.9.1-validated-anchors"}):
                self.assertFalse(auto.valid_approval(self.job,dict(e,**bad),{}),bad)
            self.assertEqual(auto.approved_ids({jobid:self.job},{jobid:{"Application Status":"Applied"}},{jobid:e},{},status,{},set(),"2026-12-21"),[])
            self.assertEqual(auto.approved_ids({jobid:self.job},{},{jobid:e},{},{jobid:"Duplicate: same vacancy"}, {},set(),"2026-12-21"),[])
    def test_unstamped_internal_echo_cannot_bypass_anchor_validation(self):
        e=dict(self.entry,**{"Evaluation version":"Fit not assessed","Match score":"82.0"})
        r=dict(self.internal,**{"Professional fit":"82","Strengths":e["Key strengths / reasoning"],"Gaps / eligibility":e["Gaps and blockers"],"Known requirement weight %":"70"})
        self.assertFalse(review.approval(self.job,e,r))
        self.assertFalse(auto.valid_approval(self.job,e,r))
    def test_scope_of_germany_visa_sponsorship(self):
        j=dict(self.job,**{"Job description":self.job["Job description"]+" We can sponsor visas to Germany; for any other country, you need to have existing right to work."})
        e=dict(self.entry,**{"Evaluation fingerprint":screen.fingerprint(j),"Evaluation version":"Fit not assessed"})
        self.assertFalse(review.eligibility_blocker(j))
        self.assertTrue(auto.valid_approval(j,e,{}))
        j["Job description"]+=" You must hold German citizenship."
        self.assertTrue(review.eligibility_blocker(j))
        e["Evaluation fingerprint"]=screen.fingerprint(j)
        self.assertFalse(auto.valid_approval(j,e,{}))
    def test_explicit_work_authorization_gate(self):
        j=dict(self.job,**{"Job description":self.job["Job description"]+" You must have the right to work in Germany. No visa sponsorship."})
        e=dict(self.entry,**{"Evaluation fingerprint":screen.fingerprint(j)})
        self.assertFalse(auto.valid_approval(j,e,{},True))
    def test_internal_threshold_keeps_evidence_gate(self):
        r=dict(self.internal,**{"Professional fit":"70","Recommendation":"Review — tailoring may help"})
        self.assertTrue(auto.high_fit(self.job,self.pending,r))
        self.assertFalse(auto.high_fit(self.job,self.pending,dict(r,**{"Professional fit":"69.9"})))
        self.assertFalse(auto.high_fit(self.job,self.pending,dict(r,**{"Known requirement weight %":"84"})))
        rows=json.loads(r["Criteria JSON"]);rows[0]["career_status"]="partial"
        self.assertFalse(auto.high_fit(self.job,self.pending,dict(r,**{"Criteria JSON":json.dumps(rows)})))
    def test_durable_cap_for_unregistered_approval(self):
        day="2026-12-21"
        self.assertFalse(auto.attempt_allowed({},"new","fp",day,15))
        self.assertTrue(auto.attempt_allowed({},"new","fp",day,14))
        ledger={str(i):{"Last attempt Berlin day":day} for i in range(30)}
        self.assertFalse(auto.attempt_allowed(ledger,"new","fp",day,0))
    def test_internal_does_not_replace_claude(self):
        pending=dict(self.entry,**{"Your decision":"Pending review"})
        self.assertFalse(auto.high_fit(self.job,pending,self.internal))
        self.assertTrue(review.external_result(self.job,self.entry,["","Needs fit assessment","","",""],"Fit not assessed"))
        self.assertFalse(review.external_result(dict(self.job,Title="Changed"),self.entry,[],"Fit not assessed"))
    def test_fallback_grace_and_concurrent_assessment(self):
        now=datetime.now(timezone.utc)
        e=dict(self.pending,**{"Evaluation version":review.wait_version({},self.job,now)})
        self.assertFalse(review.due(self.job,e,now+timedelta(hours=2)))
        self.assertTrue(review.due(self.job,e,now+timedelta(hours=4)))
        self.assertFalse(review.due(self.job,dict(e,**{"Your decision":"Generate resume"}),now+timedelta(hours=4)))
        self.assertFalse(review.due(self.job,dict(e,**{"Match score":80,"AI recommendation":"Generate resume","Key strengths / reasoning":"API evidence"}),now+timedelta(hours=4)))
    def test_recover_only_incomplete_holds(self):
        e=dict(self.entry,**{"Your decision":"Hold","AI recommendation":"Hold","Match score":"","Gaps and blockers":"Incomplete JD — requirements missing","Evaluation fingerprint":"old"})
        self.assertTrue(review.recovery_open(e))
        self.assertTrue(review.can_requeue(self.job,e,"Suitable: basic fit"))
        self.assertFalse(review.can_requeue(self.job,e,"Needs JD: incomplete"))
        self.assertFalse(review.can_requeue(self.job,e,"Suitable: basic fit",manual_hold=True))
        self.assertFalse(review.can_requeue(self.job,e,"Suitable: basic fit",app={"Resume URL":"u"}))
        self.assertFalse(review.recovery_open(dict(e,**{"Gaps and blockers":"Possible duplicate"})))
        current=dict(e,**{"Evaluation fingerprint":screen.fingerprint(self.job)})
        self.assertFalse(review.can_requeue(self.job,current,"Suitable: basic fit"))
        self.assertTrue(review.can_requeue(self.job,current,"Suitable: basic fit",{"Recovery outcome":"upgraded official JD/location"}))
    def test_legacy_placeholder_not_claimed_as_claude(self):
        e=dict(self.entry,**{"Your decision":"Hold","AI recommendation":"Manual review — generic resume possible","Match score":"","Gaps and blockers":"Incomplete or unverified JD. No automated fit score or tailored generation.","Migration / processing status":"Manual listing review: check details","Evaluation version":"Fit not assessed"})
        self.assertTrue(review.incomplete_hold(e))
        self.assertFalse(review.external_result(self.job,e,review.fields(e),"Fit not assessed"))
    def test_sheet_recheck_skips_changed_row(self):
        e=self.entry
        raw=review.fields(e)+["","",e["Your decision"],"","",self.job["Job ID"],e["Evaluation version"],"","",e["Evaluation fingerprint"],""]
        self.assertEqual(len(raw),16)
        class WS:
            def get(self,*a,**k):return [raw]
        edits=[{"range":"E2:I2","values":[[1,2,3,4,5]]}]
        q={self.job["Job ID"]:(2,e)}
        self.assertEqual(review.protected_edits(WS(),edits,q),edits)
        raw[7]="Hold"
        self.assertEqual(review.protected_edits(WS(),edits,q),[])
if __name__=="__main__":unittest.main()
