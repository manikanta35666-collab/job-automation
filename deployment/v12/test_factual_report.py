import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from deployment.v12.factual_report import build_report, review_note

class FactualReports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.job = "a"*24
        env = patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1")
        env.start()
        self.addCleanup(env.stop)

    def put(self, path, value):
        target = self.root/path
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(value))

    def test_both_audits_and_corrections(self):
        self.put("final/quality.json", {"first":{"unsupported_claims":["old"]},
                                        "revised":{"unsupported_claims":["different"]}})
        self.put("review_initial/evidence_audit.json", {"content":{"headline":"original","phone":"secret"}})
        self.put("final/evidence_audit.json", {"content":{"headline":"changed"}})
        self.put("semantic_repair.json", {"patches":[{"reason":"unsupported"}]})
        self.put("semantic_format_recovery.json", {"patches":[{"reason":"length"}]})
        save = Mock(return_value="https://drive.google.com/open?id=test")
        note = review_note(self.root, self.job, save)
        report = save.call_args.args[0]
        self.assertEqual(report["original_flags"], ["old"])
        self.assertEqual(report["remaining_flags"], ["different"])
        self.assertEqual(report["original"], {"headline":"original"})
        self.assertEqual(report["last_rendered"]["headline"], "changed")
        self.assertEqual(report["patches"][0]["reason"], "unsupported")
        self.assertEqual(report["format_patches"][0]["reason"], "length")
        self.assertIn("1 remaining flags", note)
        self.assertNotIn("different", note)

    def test_partial(self):
        self.put("review_initial/quality.json", {"first":{"unsupported_claims":["old"]}})
        self.assertIsNone(build_report(self.root,self.job,"1","1")["remaining_flags"])

    def test_no_flags_no_write(self):
        save = Mock()
        self.assertEqual(review_note(None,self.job,save), "")
        self.put("final/quality.json", {"first":{"unsupported_claims":[]}})
        self.assertEqual(review_note(self.root,self.job,save), "")
        save.assert_not_called()

    def test_storage_error_isolated(self):
        self.put("final/quality.json", {"first":{"unsupported_claims":["sensitive"]}})
        with patch("builtins.print") as log:
            note=review_note(self.root,self.job,Mock(side_effect=RuntimeError("secret")))
        self.assertIn("unavailable",note)
        self.assertNotIn("secret",str(log.call_args))
