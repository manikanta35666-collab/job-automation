"""Offline regression for positional writes and interrupted manual intake."""
import copy
import re
import unittest
from unittest.mock import patch, Mock
import sheets_sync as S
from deployment.v12 import manual_jobs as M

class Sheet:
    def __init__(self, rows):
        self.rows=copy.deepcopy(rows)
        self.row_count=100
        self.writes=[]
    def get_all_values(self):
        return copy.deepcopy(self.rows)
    def row_values(self, n):
        return copy.deepcopy(self.rows[n-1])
    def get(self, span, **kwargs):
        a,b=map(int,re.findall(r"\d+",span))
        return copy.deepcopy(self.rows[a-1:b])
    def update(self, range_name, values, **kwargs):
        a,b=map(int,re.findall(r"\d+",range_name))
        assert range_name.startswith("A") and ":W" in range_name
        assert b-a+1==len(values)
        self.writes.append(range_name)
        while len(self.rows)<b:
            self.rows.append([])
        self.rows[a-1:b]=copy.deepcopy(values)
    def append_rows(self,*args,**kwargs):
        raise AssertionError("Unsafe implicit table append called")
    def add_rows(self,n):
        self.row_count+=n

def job(company,title,location,url):
    jid=S.generate_job_id({"Company":company,"Title":title,"Location":location,"URL":url})
    d={"ID":jid,"Company":company,"Title":title,"Location":location,"URL":url,"Source":"manual","Job ID":jid,"Canonical URL":S.canonical_url(url),"Job description":"Description "*80,"Application status":"Not applied","AI status":"Pending"}
    return [d.get(h,"") for h in S.JOB_HEADERS]

class SS:
    def __init__(self,jobs):
        self.jobs=jobs
    def worksheet(self,name):
        assert name=="Jobs"
        return self.jobs

class TestManualIntakeReliability(unittest.TestCase):
    def setUp(self):
        self.header=list(S.JOB_HEADERS)
        self.old=job("Old","PM","Berlin","https://example.com/old")
        self.new=job("New","PM","Berlin","https://example.com/new")
    def test_strict_positional_append(self):
        ws=Sheet([self.header,self.old])
        S.write_new_jobs(ws,S.validate_jobs_snapshot(ws.get_all_values(),self.header),[self.new])
        self.assertEqual(ws.writes,["A3:W3"])
        self.assertEqual(ws.rows,[self.header,self.old,self.new])
    def test_shift_duplicate_and_occupied_destination_are_rejected(self):
        shifted=[self.old[0]]+self.new
        for rows in ([self.header,shifted],[self.header,self.old,self.old]):
            with self.assertRaises(ValueError):
                S.validate_jobs_snapshot(rows,self.header)
        ws=Sheet([self.header,self.old])
        with self.assertRaises(ValueError):
            S.write_new_jobs(ws,1,[self.new])
        self.assertEqual(ws.writes,[])
    def test_url_less_manual_requires_correct_identity(self):
        row=job("No link","PM","Berlin","")
        self.assertEqual(S.validate_jobs_snapshot([self.header,row],self.header),2)
        row[17]="0"*24
        with self.assertRaises(ValueError):
            S.validate_jobs_snapshot([self.header,row],self.header)
    def test_manual_import_retry_reuses_existing_identity(self):
        ws=Sheet([self.header,self.old])
        manual_row=dict.fromkeys(M.HEADERS,"")
        manual_row.update({"Company":"New","Job Title":"PM","Location":"Berlin","Job URL":"https://example.com/new","Job Description":"Description "*80,"Action":"Evaluate","Processing Status":"Pending"})
        manual=Sheet([M.HEADERS,[manual_row[h] for h in M.HEADERS]])
        fake_filter=type("Filter",(),{"score_job":staticmethod(lambda *args: {"Language flag":"English mentioned","Role category":"Primary","Seniority":"Mid-level","Language evidence":"","Experience mentioned":"","Matched keywords":"","Relevance score":80,"Priority":"High"})})
        with patch.object(M,"ensure_tab",return_value=manual):
            intake=M.Intake(SS(ws),S,fake_filter,lambda *a: "")
            # Simulate the writeback being interrupted after the Jobs write.
            with patch.object(intake,"_set",side_effect=RuntimeError("interrupted")):
                with self.assertRaisesRegex(RuntimeError,"interrupted"):
                    intake.import_pending({})
            jid=self.new[17]
            self.assertEqual(ws.rows[2][17],jid)
            self.assertEqual(ws.rows[1],self.old)
            self.assertEqual(ws.writes,["A3:W3"])
            retry=M.Intake(SS(ws),S,fake_filter,lambda *a: "")
            with patch.object(retry,"_set") as setrow:
                self.assertEqual(retry.import_pending({}),{jid:"Evaluate"})
                setrow.assert_called_once()
            self.assertEqual(ws.writes,["A3:W3"])


class TestQuotaRetry(unittest.TestCase):
    def error(self, code):
        response = Mock(status_code=code, headers={})
        response.json.return_value = {"error":{"code":code,"message":"test","status":"RESOURCE_EXHAUSTED"}}
        return S.APIError(response)
    def client(self):
        return object.__new__(S.SheetsQuotaHTTPClient)
    def test_explicit_quota_rejection_retries(self):
        with patch.object(S.HTTPClient,"request",side_effect=[self.error(429),"ok"]) as request, patch.object(S.time,"sleep") as sleep:
            self.assertEqual(self.client().request("get","test"),"ok")
            self.assertEqual(request.call_count,2)
            sleep.assert_called_once_with(65)
    def test_nonquota_rejected_without_retry(self):
        with patch.object(S.HTTPClient,"request",side_effect=self.error(403)) as request, patch.object(S.time,"sleep") as sleep:
            with self.assertRaises(S.APIError):
                self.client().request("post","test")
            self.assertEqual(request.call_count,1)
            sleep.assert_not_called()
    def test_quota_retry_is_bounded(self):
        with patch.object(S.HTTPClient,"request",side_effect=self.error(429)) as request, patch.object(S.time,"sleep"):
            with self.assertRaises(S.APIError):
                self.client().request("get","test")
            self.assertEqual(request.call_count,4)

if __name__=="__main__":
    unittest.main()
