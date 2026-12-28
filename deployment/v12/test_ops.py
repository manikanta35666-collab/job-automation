"""V12.2 operations: deferral reasons, priority tiers, primary-vacancy resolution, status sync and counters."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from vacancy_identity import related  # noqa: E402
from deployment.v12 import ops  # noqa: E402

JD = ("We are hiring a Product Manager for our payments platform. You own discovery, roadmap and delivery with engineering. "
      "Requirements: 5+ years of product management in B2B SaaS, APIs, SQL, stakeholder management, English. ") * 4


def job(jid, company, title, source, url, loc="Berlin", jd=JD, first="2026-12-01T00:00:00+00:00", prio="High"):
    return {"Job ID": jid, "Company": company, "Title": title, "Source": source, "URL": url, "Canonical URL": url, "Location": loc,
            "Job description": jd, "First seen UTC": first, "Priority": prio, "Application status": "Not applied", "AI status": "Pending"}


class TestDeferral(unittest.TestCase):
    def test_reasons_are_specific(self):
        cases = {"V12 paid fallback limit for this process reached; retry next run": "escalation_limit",
                 "V12 soft allocation: remaining daily budget reserved for resume writing": "soft_allocation",
                 "Daily budget exceeded": "daily_budget", "Monthly budget exceeded": "monthly_budget", "": "budget_or_request_other"}
        for msg, code in cases.items():
            self.assertEqual(ops.classify_deferral(msg)["code"], code, msg)
        self.assertIn("retry: after 00:00 UTC", ops.deferral_status(ops.classify_deferral("daily budget")))
        self.assertEqual(ops.classify_deferral("", {"day_remaining_usd": 0.088, "month_remaining_usd": 8.9})["code"], "daily_budget")
        self.assertEqual(ops.classify_deferral("", {"day_remaining_usd": 0.3, "month_remaining_usd": 0.1})["code"], "monthly_budget")


class TestPriority(unittest.TestCase):
    def test_tier_order(self):
        now = datetime.now(timezone.utc)
        new = job("n", "A", "PM", "ashby", "u1", first=now.isoformat())
        old = job("o", "A", "PM", "ashby", "u2", first=(now - timedelta(days=5)).isoformat())
        med = job("m", "A", "PM", "ashby", "u3", prio="Medium")
        low = job("l", "A", "PM", "ashby", "u4", prio="Manual review")
        t = lambda j, **k: ops.tier(j["Job ID"], j, {}, k.get("mr", {}), k.get("dr", {}))
        self.assertEqual([t(new, dr={"n": 1}), t(new, mr={"n": 1}), t(new), t(old), t(med), t(low)], [0, 1, 2, 3, 4, 5])
        keys = sorted([ops.order_key(j["Job ID"], j, {}, {}, {}, 60) for j in (low, med, old, new)])
        self.assertEqual([k[0] for k in keys], [2, 3, 4, 5])


class TestResolution(unittest.TestCase):
    def test_employer_ats_record_is_primary_over_aggregator_listing(self):
        a = job("ats", "Superchat", "Technical Product Owner Integrations (m/f/d)", "greenhouse", "https://job-boards.greenhouse.io/superchat/jobs/1")
        b = job("agg", "Superchat", "Technical Product Owner Integrations (m/f/d)", "arbeitnow", "https://www.arbeitnow.com/jobs/companies/superchat/x")
        r = ops.resolve({"ats": a, "agg": b}, {}, {}, related)
        self.assertEqual((r["ats"]["role"], r["agg"]["role"], r["agg"]["other"]), ("primary", "secondary", "ats"))

    def test_record_with_history_stays_primary(self):
        a = job("ats", "Superchat", "Technical Product Owner Integrations", "greenhouse", "https://job-boards.greenhouse.io/superchat/jobs/1")
        b = job("agg", "Superchat", "Technical Product Owner Integrations", "arbeitnow", "https://www.arbeitnow.com/jobs/companies/superchat/x")
        r = ops.resolve({"ats": a, "agg": b}, {}, {"agg": {"Resume URL": "https://drive/x"}}, related)
        self.assertEqual(r["agg"]["role"], "primary")

    def test_jobgether_repost_is_secondary(self):
        a = job("emp", "Sport Alliance GmbH", "(Senior) Product Manager Payments – Finion Pay (m/f/d)", "arbeitnow", "https://www.arbeitnow.com/a")
        b = job("jg", "Jobgether", "(Senior) Product Manager Payments – Finion Pay (m/f/d)", "arbeitnow", "https://www.arbeitnow.com/b")
        r = ops.resolve({"emp": a, "jg": b}, {}, {}, related)
        self.assertEqual((r["jg"]["role"], r["jg"]["other"]), ("secondary", "emp"))

    def test_generic_aggregator_title_is_not_paired_on_title_alone(self):
        a = job("emp", "Acme", "AI Product Manager", "ashby", "https://jobs.ashbyhq.com/acme/1", jd=JD)
        b = job("jg", "Jobgether", "AI Product Manager", "arbeitnow", "https://www.arbeitnow.com/b", jd="Listed on behalf of a partner. " * 40)
        self.assertEqual(ops.resolve({"emp": a, "jg": b}, {}, {}, related), {})

    def test_distinct_requisitions_on_one_board_are_not_merged(self):
        a = job("b1", "Capco", "Product Manager Artificial Intelligence", "greenhouse", "https://job-boards.greenhouse.io/capco/jobs/1", loc="Berlin")
        b = job("m1", "Capco", "Product Manager Artificial Intelligence", "greenhouse", "https://job-boards.greenhouse.io/capco/jobs/2", loc="Munich")
        self.assertEqual(ops.resolve({"b1": a, "m1": b}, {}, {}, related), {})

    def test_ambiguous_pair_from_two_ats_goes_to_review_not_merge(self):
        a = job("x1", "Buena", "Product Manager (m/f/d)", "ashby", "https://jobs.ashbyhq.com/buena/11111111-1111-1111-1111-111111111111")
        b = job("x2", "Buena", "Product Manager (m/f/d)", "personio", "https://buena.jobs.personio.de/job/2")
        r = ops.resolve({"x1": a, "x2": b}, {}, {}, related)
        self.assertEqual({r["x1"]["role"], r["x2"]["role"]}, {"review"})


class TestStatusesAndCounters(unittest.TestCase):
    def test_statuses(self):
        jobs = {"done": job("done", "A", "PM", "ashby", "u1"), "bunch": job("bunch", "bunch", "PM", "ashby", "u2"),
                "def": job("def", "C", "PM", "ashby", "u3"), "new": job("new", "D", "PM", "ashby", "u4")}
        recs = {"done": {"Processing Status": "Manual review", "Match Score": "70", "Recommendation": "Review", "Reasoning": "x"},
                "def": {"Processing Status": "Budget Deferred", "Last Error": "escalation_limit: per-run limit", "Match Score": ""}}
        apps = {"bunch": {"Resume URL": "https://drive/b", "Match Score": "69"}}
        st = ops.desired_statuses(jobs, recs, apps, {"new": "Awaiting paid matching: daily budget (retry: after 00:00 UTC)"})
        self.assertEqual(st["done"], "Manual review")
        self.assertEqual(st["bunch"], "Resume ready (historical evaluation unavailable)")
        self.assertTrue(st["def"].startswith("Deferred: escalation_limit"))
        rows = dict(ops.counters(jobs, recs, apps, st, {"day_usd": 0.1, "month_usd": 1}, {}))
        self.assertEqual(rows["Completed professional evaluations"], 1)            # deferred row is not counted
        self.assertEqual(rows["Awaiting paid matching / deferred"], 2)
        self.assertEqual(rows["Resumes ready"], 1)

    def test_deferred_resume_keeps_a_completed_evaluation_and_is_queued(self):
        rec = {"Processing Status": "Budget Deferred", "Match Score": "92.8", "Recommendation": "Apply", "Mandatory Blockers": "[]", "Reasoning": "Strong fit"}
        self.assertTrue(ops.completed(rec))
        jobs = {"i": job("i", "IDnow", "PM", "greenhouse", "u")}
        st = ops.desired_statuses(jobs, {"i": rec}, {}, {})
        self.assertTrue(st["i"].startswith("Evaluated; resume writing deferred"))
        rows = dict(ops.counters(jobs, {"i": rec}, {"x": {"Document Status": "Awaiting resume approval"}}, st, {}, {}, queue={}))
        self.assertEqual((rows["Resumes queued for writing (your approvals + automatic 85+ Apply)"], rows["Evaluated jobs awaiting your resume decision"]), (1, 1))

    def test_not_assessed_is_not_a_completed_evaluation(self):
        self.assertFalse(ops.completed({"Processing Status": "Manual review", "Match Score": "0", "Reasoning": "Not assessed (local evidence coverage 0%)"}))
        self.assertTrue(ops.completed({"Processing Status": "Resume ready", "Match Score": "92.8", "Reasoning": "Strong fit"}))

    def test_feed_html_is_converted_to_text(self):
        raw = '2757388 / Deine Mission bei ucm: / <p style="line-height:1.38"><span style="font-size:11pt">Du baust Produkte.</span></p><ul><li>SQL</li></ul>'
        self.assertTrue(ops.has_markup(raw))
        t = ops.html_to_text(raw)
        self.assertFalse(ops.has_markup(t))
        self.assertIn("Du baust Produkte.", t)
        self.assertNotIn("font-size", t)

    def test_matching_only_deferrals_do_not_block_resume_writing(self):
        self.assertIn(ops.classify_deferral("V12 soft allocation: remaining daily budget reserved for resume writing")["code"], ops.MATCHING_ONLY)
        self.assertNotIn(ops.classify_deferral("daily budget exceeded")["code"], ops.MATCHING_ONLY)

    def test_incomplete_jd(self):
        self.assertTrue(ops.incomplete({"Job description": "AI Product Manager (m/w/d). Join our team in Berlin. Apply now!"}))
        self.assertFalse(ops.incomplete({"Job description": JD}))


if __name__ == "__main__":
    unittest.main()
