import unittest
from deployment.v12.p0_reconcile import applied_plan,status_updates,APPS
from deployment.v12.history_guard import related_history
from deployment.v12.approval_publish import verify_destination
from types import SimpleNamespace

class ReconciliationTest(unittest.TestCase):
    def setUp(self):
        self.job={"Company":"Acme","Title":"PM","URL":"https://boards.greenhouse.io/acme/jobs/12","Application status":"Not applied"}
        self.jobs={"j":(2,self.job)}
        self.entry={"Your decision":"Applied","Evaluation fingerprint":"verified"}
        self.fp=lambda job:"verified"

    def test_owner_decision_and_existing_pdf(self):
        self.assertEqual(applied_plan("j",self.jobs,{},self.entry,self.fp),"create")
        app={"Application Status":"Not applied","Resume File ID":"pdf"}
        self.assertEqual(applied_plan("j",self.jobs,{"j":(2,app)},self.entry,self.fp),"update")
        app["Application Status"]="Rejected"
        self.assertEqual(applied_plan("j",self.jobs,{"j":(2,app)},self.entry,self.fp),"existing")
    def test_stale_or_generic_not_recorded(self):
        self.assertEqual(applied_plan("j",self.jobs,{},self.entry,lambda _: "changed"),"ignore")
        self.job["Company"]="Generic"
        self.assertEqual(applied_plan("j",self.jobs,{},self.entry,self.fp),"ignore")
    def test_duplicate_never_creates_second_row(self):
        apps={"old":(3,{"Company":"Acme","Title":"PM","Career URL":self.job["URL"],"Application Status":"Applied"})}
        self.assertEqual(applied_plan("j",self.jobs,apps,self.entry,self.fp),"hold")
    def test_sync_missing_status_only(self):
        apps={"j":(9,{"Application Status":"Rejected"})}
        self.assertEqual(status_updates(self.jobs,apps),[(2,"j","Rejected")])
        self.job["Application status"]="Interview"
        self.assertEqual(status_updates(self.jobs,apps),[])
    def test_jobs_only_history_blocks_duplicate(self):
        earlier=dict(self.job,**{"Application status":"Applied"})
        self.assertTrue(related_history({"old":earlier,"new":self.job},{})["new"].startswith("Duplicate:"))

class DestinationTest(unittest.TestCase):
    def drive(self,folder_changes=None,permissions=None):
        folder={"id":"YOUR_RESUME_PDF_FOLDER_ID","name":"Generated_Resumes",
                "mimeType":"application/vnd.google-apps.folder","parents":["YOUR_DRIVE_FOLDER_ID_2"],
                "capabilities":{"canAddChildren":True}}
        folder.update(folder_changes or {})
        response=lambda x:SimpleNamespace(execute=lambda:x)
        return SimpleNamespace(files=lambda:SimpleNamespace(get=lambda **k:response(folder)),
            permissions=lambda:SimpleNamespace(list=lambda **k:response({"permissions":permissions if permissions is not None else [{"type":"user","role":"owner"}]})))
    def test_destination_valid(self):
        self.assertEqual(verify_destination(self.drive()),"YOUR_RESUME_PDF_FOLDER_ID")
    def test_destination_moved_or_shared(self):
        for drive in (self.drive({"parents":["wrong"]}),self.drive(permissions=[{"type":"anyone","role":"reader"}]),self.drive({"capabilities":{"canAddChildren":False}})):
            with self.assertRaises(RuntimeError):verify_destination(drive)
if __name__=="__main__":unittest.main()
