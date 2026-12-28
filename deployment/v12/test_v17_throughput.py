import unittest
from unittest.mock import patch
from employer_registry import expand
from vacancy_identity import exact_keys
from deployment.v12 import throughput, daily_auto
class Registry(unittest.TestCase):
    def test_observed_only_and_conflicts(self):
        jobs=[{"Source":"greenhouse","Company":"ACME","URL":"https://boards.greenhouse.io/acme/jobs/5"},
              {"Source":"freehire-summary","Company":"Other","URL":"https://boards.greenhouse.io/other/jobs/7"},
              {"Source":"ashby","Company":"Company A","URL":"https://jobs.ashbyhq.com/shared/12345678-1234-1234-1234-123456789abc"},
              {"Source":"ashby","Company":"Company B","URL":"https://jobs.ashbyhq.com/shared/12345678-1234-1234-1234-123456789abc"}]
        self.assertEqual(expand([],jobs,window=1),[{"source":"greenhouse","company":"ACME","board":"acme"}])
    def test_custom_gh_id_alias_same_employer(self):
        a={"Company":"Acme","Source":"greenhouse","URL":"https://careers.acme.com/job?gh_jid=123"}
        b={"Company":"Acme","Source":"greenhouse","URL":"https://boards.greenhouse.io/acme/jobs/123"}
        self.assertTrue(set(exact_keys(a))&set(exact_keys(b)))
        self.assertFalse(set(exact_keys(a))&set(exact_keys(dict(b,Company="Another"))))
class Counters(unittest.TestCase):
    def test_fit_ceiling(self):
        obj=throughput.FitAttempts.__new__(throughput.FitAttempts)
        obj.day="2026-12-21"
        obj.rows={str(i):(i,{"Berlin day":obj.day}) for i in range(80)}
        self.assertEqual(obj.count(),80)
        self.assertFalse(obj.claim("j","fp"))
    def test_daily_bound(self):
        self.assertEqual(daily_auto.MAX_DAILY,15)
        self.assertEqual(daily_auto.MAX_ATTEMPTS,30)
        self.assertEqual(throughput.MAX_FIT_ATTEMPTS,80)
if __name__=="__main__":unittest.main()
