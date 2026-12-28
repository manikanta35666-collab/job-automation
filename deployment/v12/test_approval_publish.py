"""Regression: approved PDFs must be written starting in column A, not append."""
import re
import unittest
from types import SimpleNamespace
from deployment.v12.approval_publish import shifted_placeholders,next_application_row,write_application,clean_shifted

HEADERS=["Job ID","Company","Title","Location","Career URL","ATS Provider","Match Score","Resume File ID","Resume URL","Cover Letter File ID","Cover Letter URL","Drive Folder URL","Document Status","Application Status","Approval Status","Created UTC","Updated UTC","Submitted UTC","Submission Evidence","Application Attempts","Last Error"]
JOB={"Job ID":"test-approved-id","Company":"Example","Title":"Product Manager","Location":"Berlin","URL":"https://example.com/job","Source":"ashby"}
ITEM={"id":"file-test","url":"https://drive.google.com/file/d/file-test/view","folder_url":"https://drive.google.com/drive/folders/test"}
def row_for(job=JOB):
    return [job["Job ID"],job["Company"],job["Title"],job["Location"],job["URL"],job["Source"],"","","","","","","Awaiting resume approval","Not applied","Pending review","2026-12-07","2026-12-07","","",0,""]
class Sheet:
    row_count=100
    def __init__(self,rows):
        self.rows=rows
        self.writes=[]
    def get(self,range_name,**kwargs):
        n=22 if range_name=="A1:V" else 21
        match=re.fullmatch(r"A(\d+):U(\d+)",range_name)
        if match:
            begin,end=map(int,match.groups())
            rows=[x[:n] for x in self.rows[begin-1:end]]
        else:
            rows=[x[:n] for x in self.rows]
        while rows and not any(rows[-1]):rows.pop()
        return rows
    def update(self,range_name,values,value_input_option):
        self.writes.append(range_name)
        assert range_name.startswith("A") and ":U" in range_name
        assert value_input_option=="RAW"
        row=int(range_name.split(":")[0][1:])
        assert len(values)==1 and len(values[0])==21
        assert row>len(self.rows) or not any(self.rows[row-1])
        while len(self.rows)<row:self.rows.append([])
        self.rows[row-1]=values[0]
    def batch_clear(self,ranges):
        for addr in ranges:
            assert addr.startswith("A") and ":V" in addr
            self.rows[int(addr.split(":")[0][1:])-1]=[]
    def append_row(self,*args,**kwargs):
        raise AssertionError("Never append to a filtered application table")
def check(ok,msg):
    if not ok:raise ValueError(msg)
def sheet_rows(ss,name,headers):
    ws=ss.worksheet(name)
    return ws,{x[0]:(i,dict(zip(headers,x))) for i,x in enumerate(ws.get("A1:U")[1:],2) if x and x[0]}
R=SimpleNamespace(APPS=HEADERS,sheet_rows=sheet_rows,check=check)
P=SimpleNamespace(APPROVAL="Generate resume")
class TestApplicationPublication(unittest.TestCase):
    def setUp(self):
        old=row_for(dict(JOB,**{"Job ID":"existing"}))
        old[7:9]=["old-pdf","https://example.com/pdf"]
        old[12]="Resume ready"
        self.old=old
        self.shifted=[""]+row_for()
    def test_exact_column_write(self):
        ws=Sheet([HEADERS,self.old])
        ss=SimpleNamespace(worksheet=lambda name:ws)
        write_application(ss,JOB,ITEM,R,P)
        self.assertEqual(ws.writes,["A3:U3"])
        self.assertEqual(ws.rows[1],self.old)
        self.assertEqual(ws.rows[2][0],JOB["Job ID"])
        self.assertEqual(ws.rows[2][7:9],[ITEM["id"],ITEM["url"]])
        self.assertEqual(ws.rows[2][12:15],["Resume ready","Not applied","Generate resume"])
        with self.assertRaises(ValueError):write_application(ss,JOB,ITEM,R,P)
    def test_readback_ignores_optional_columns_but_preserves_them(self):
        headers=HEADERS+["","Additional resume PDF","Posting notes"]
        old=self.old+["","extra-pdf-link","original note"]
        ws=Sheet([headers,old])
        ss=SimpleNamespace(worksheet=lambda name:ws)
        def legacy_sheet_rows(*args):
            raise ValueError("Applications schema mismatch")
        adapter=SimpleNamespace(APPS=HEADERS,sheet_rows=legacy_sheet_rows,check=check)
        write_application(ss,JOB,ITEM,adapter,P)
        self.assertEqual(ws.writes,["A3:U3"])
        self.assertEqual(ws.rows[0],headers)
        self.assertEqual(ws.rows[1],old)
        self.assertEqual(ws.rows[2][7:9],[ITEM["id"],ITEM["url"]])
    def test_exact_row_readback_rejects_bad_identity_or_pdf(self):
        for col in [0,7,8]:
            class CorruptReadback(Sheet):
                def get(self,range_name,**kwargs):
                    rows=super().get(range_name,**kwargs)
                    if range_name=="A3:U3":
                        rows[0][col]="changed-readback"
                    return rows
            ws=CorruptReadback([HEADERS,self.old])
            with self.assertRaisesRegex(ValueError,"Publishing readback failed"):
                write_application(SimpleNamespace(worksheet=lambda name:ws),JOB,ITEM,R,P)
    def test_shifted_placeholder_recovery(self):
        ws=Sheet([HEADERS,self.old,self.shifted])
        ss=SimpleNamespace(worksheet=lambda name:ws)
        archived=[]
        v=SimpleNamespace(archive=lambda *args:archived.append(args))
        clean_shifted(ss,{JOB["Job ID"]:JOB},{JOB["Job ID"]},None,R,v)
        self.assertEqual(len(archived),1)
        self.assertEqual(ws.rows[1],self.old)
        write_application(ss,JOB,ITEM,R,P)
        self.assertEqual(ws.writes,["A3:U3"])
    def test_unknown_or_file_bearing_shifted_row_is_not_deleted(self):
        for changed in [dict(JOB,Company="Other"),JOB]:
            shifted=self.shifted.copy()
            if changed==JOB:shifted[8]="file-existing"
            with self.assertRaises(ValueError):
                shifted_placeholders([HEADERS,self.old,shifted],{JOB["Job ID"]:changed},{JOB["Job ID"]},HEADERS)
    def test_duplicate_and_bad_schema(self):
        with self.assertRaises(ValueError):next_application_row([HEADERS,row_for()],HEADERS,JOB["Job ID"])
        with self.assertRaises(ValueError):next_application_row([HEADERS,self.shifted],HEADERS,"new")
        with self.assertRaises(ValueError):next_application_row([HEADERS[1:]],HEADERS,"new")
if __name__=="__main__":unittest.main()
