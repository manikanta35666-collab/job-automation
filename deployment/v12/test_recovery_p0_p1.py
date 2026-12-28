import unittest
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
from deployment.v12 import recovery_policy as P, external_fit as E, manual_jobs as M
from recovery_transport import fair_select
from deployment.v12.test_manual_intake_reliability import Sheet,SS,job
import sheets_sync as S
from deployment.v12 import simple_screen as screen

class RecoveryP0P1(unittest.TestCase):
    def test_canonical_alias_survives_next_run(self):
        r=job("Acme","Product Manager","Berlin","https://startup.jobs/product-manager-123")
        r[5]="greenhouse";r[18]="https://job-boards.greenhouse.io/acme/jobs/456"
        self.assertEqual(S.validate_jobs_snapshot([list(S.JOB_HEADERS),r],S.JOB_HEADERS),2)
        r[18]="https://unknown.example/job"
        with self.assertRaises(ValueError):S.validate_jobs_snapshot([list(S.JOB_HEADERS),r],S.JOB_HEADERS)
    def test_manual_blank_action_and_partial_url_enters_jobs(self):
        ws=Sheet([list(S.JOB_HEADERS)])
        row=dict.fromkeys(M.HEADERS,"")
        row.update({"Company":"Acme","Job Title":"Product Manager","Location":"Berlin","Job URL":"https://job-boards.greenhouse.io/acme/jobs/456","Job Description":"Short teaser","Processing Status":"Needs job description","Processed At":datetime.now(timezone.utc).isoformat()})
        manual=Sheet([M.HEADERS,[row[h] for h in M.HEADERS]])
        fake_filter=type("Filter",(),{"score_job":staticmethod(lambda *args: {"Language flag":"","Role category":"Primary","Seniority":"","Language evidence":"","Experience mentioned":"","Matched keywords":"","Relevance score":80,"Priority":"High"})})
        with patch.object(M,"ensure_tab",return_value=manual):
            intake=M.Intake(SS(ws),S,fake_filter,lambda *a:"")
            with patch.object(intake,"_set"),patch.object(M,"fetch") as fetch:
                result=intake.import_pending({})
            fetch.assert_not_called()
        self.assertEqual(len(result),1)
        self.assertEqual(list(result.values()),[""])
        self.assertEqual(len(ws.rows),2)
    def test_known_board_needs_requisition_id_and_unique_employer(self):
        live={"k":(2,{"Company":"Acme","URL":"https://job-boards.greenhouse.io/acme/jobs/3"})}
        j={"Company":"Acme","URL":"https://acme.example/career?gh_jid=456"}
        self.assertEqual(P.known_board_link(j,live),"https://job-boards.greenhouse.io/acme/jobs/456")
        self.assertEqual(P.known_board_link(dict(j,URL="https://acme.example/career"),live),"")
        self.assertEqual(P.known_board_link(dict(j,Company="Another"),live),"")
    def test_manual_priority_provider_cap(self):
        def row(n,manual):return ((not manual,n),str(n),n,{"URL":"https://job-boards.greenhouse.io/acme/jobs/"+str(n)},"")
        candidates=[row(i,False) for i in range(10)]+[row(20+i,True) for i in range(3)]
        selected=fair_select(candidates,8,per_provider=4,priority=lambda x:int(x[1])>=20)
        self.assertEqual([x[1] for x in selected],["20","21","22","0"])
    def test_terminal_status_and_cooldowns(self):
        now=datetime.now(timezone.utc)
        record={"Recovery input hash":"key","Last recovery attempt UTC":(now-timedelta(days=10)).isoformat(),"Recovery outcome":"official posting expired"}
        self.assertFalse(P.retry_due(record,"key",now))
        self.assertTrue(P.retry_due(record,"changed",now))
        record["Recovery outcome"]="HTTP 403";record["Last recovery attempt UTC"]=now.isoformat()
        self.assertFalse(P.retry_due(record,"key",now))
        self.assertEqual(P.kind("Manual JD required: no supported official URL"),"Manual JD required")
        self.assertEqual(P.kind("official ATS HTTP 404"),"JD recovery pending")
        self.assertIn("vacancy closed",screen.screen({"Status":"Vacancy closed (official source)"}))
    def test_scope_and_prerequisites_are_complete_description(self):
        from jd_quality import health
        duties="\n".join(["Write acceptance criteria for deployment and monitoring changes.","Keep tickets and release notes in shared repositories.","Lead regular planning sessions and track open work."])
        reqs="\n".join(["Experience creating user stories for engineering teams.","Familiarity with a ticketing tool and source control.","Previous work with cloud infrastructure and development workflows."])
        text="Role overview: We build platform software for business teams and work remotely in Germany.\nScope\n"+duties+"\nPrerequisites\n"+reqs+"\nConditions\n"+"We offer flexible working hours and professional development opportunities. "*4
        self.assertTrue(health({"Source":"manual","Job description":text})["ready"])
        self.assertFalse(health({"Source":"manual","Job description":text.replace(reqs,"")})["ready"])
    def test_cornerstone_job_specific_identity(self):
        from hosted_vacancy import provider,posting_id,same_posting
        u="https://simon-kucher.csod.com/ux/ats/careersite/6/home/requisition/4468"
        self.assertEqual(provider(u),"csod.com")
        self.assertEqual(posting_id(u),"4468")
        self.assertTrue(same_posting(u,u+"?lang=en"))
        self.assertFalse(same_posting(u,u.replace("4468","4512")))
        self.assertFalse(same_posting(u,u.replace("simon-kucher","other")))
    def test_external_handoff_fingerprint_and_source_required(self):
        rec=dict(zip(E.HEADERS,["j","fp","kb","baseline","Claude",'[{},{}]']))
        self.assertIsNotNone(E.response(rec,"j","fp","kb","baseline"))
        self.assertIsNone(E.response(rec,"j","new","kb","baseline"))
        self.assertIsNone(E.response(dict(rec,Provider="unknown"),"j","fp","kb","baseline"))
        self.assertIsNone(E.response(dict(rec,**{"Criteria JSON":"85"}),"j","fp","kb","baseline"))
if __name__=="__main__":unittest.main()
