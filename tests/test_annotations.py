import unittest
import tempfile
from pathlib import Path
from evaluate_extraction import read_label_csv,annotation_digest
from export_annotations import canonical_units,project,safe_cell
from evaluate_extraction import validate_labels,evaluate

class AnnotationTests(unittest.TestCase):
    def test_lossless_units(self):
        text="WHO YOU ARE\n• Python\nExperience e.g. APIs.  Salary €80k; next"
        spans=list(canonical_units(text))
        self.assertEqual("".join(c for a,b in spans for c in text[a:b] if not c.isspace()),"".join(text.split()))
        self.assertIn("WHO YOU ARE",[text[a:b] for a,b in spans])
        self.assertIn("• Python",[text[a:b] for a,b in spans])
        self.assertIn("Experience e.g. APIs.",[text[a:b] for a,b in spans])
    def test_projection_missed_and_mixed(self):
        unit={"text":"Python and SQL","start":0,"end":14}
        self.assertEqual(project(unit,{"units":[]})["semantic_label"],"unknown")
        p=project(unit,{"units":[{"kind":"mandatory","start":0,"end":6},{"kind":"preferred","start":7,"end":14}]})
        self.assertEqual((p["semantic_label"],p["requirement_strength"]),("qualification","mixed"))
        p=project(unit,{"units":[{"kind":"mandatory","start":0,"end":6},{"kind":"benefits","start":7,"end":14}]})
        self.assertEqual(p["semantic_label"],"unknown")
    def test_csv_formula(self):
        self.assertEqual(safe_cell("=HYPERLINK(x)"),"'=HYPERLINK(x)")
    def test_complete_only_and_metrics(self):
        units=[{"unit_id":i,"dataset_id":"d","job_id":j,"start":0,"end":1} for i,j in [("a","j1"),("b","j1"),("c","j2"),("d","j2")]]
        labels=[{**u,"semantic_label":"qualification" if u["unit_id"] in ("a","c") else "benefits",
                 "requirement_strength":"mandatory" if u["unit_id"] in ("a","c") else "",
                 "critical":"yes" if u["unit_id"] in ("a","c") else ""} for u in units[:3]]
        gold,coverage=validate_labels(units,labels)
        self.assertEqual(set(gold),{"a","b"});self.assertEqual(coverage["partial_jobs_excluded"],1)
        preds=[{"unit_id":u["unit_id"],"dataset_id":"d","models":{"m":{"semantic_label":"qualification" if u["unit_id"]=="b" else "unknown","requirement_strength":"mandatory" if u["unit_id"]=="b" else ""}}} for u in units]
        report=evaluate(units,gold,preds)["models"]["m"]
        self.assertEqual(report["qualification"]["recall"],0)
        self.assertEqual(report["nonqualification_leakage_rate"],1)
        self.assertEqual(report["jobs_with_missed_critical"],1)
    def test_reject_duplicate_and_wrong_strength(self):
        u={"unit_id":"a","dataset_id":"d","job_id":"j","start":0,"end":1}
        row={**u,"semantic_label":"benefits","requirement_strength":"mandatory","critical":""}
        with self.assertRaises(ValueError):validate_labels([u],[row])
        with self.assertRaises(ValueError):validate_labels([u],[row,row])
    def test_semicolon_import_and_header(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"labels.csv"
            p.write_text("dataset_id;unit_id;job_id;start;end;semantic_label;requirement_strength;critical\nD;U;J;0;1;qualification;mandatory;yes\n",encoding="utf-8")
            self.assertEqual(read_label_csv(p)[0]["unit_id"],"U")
            p.write_text("bad;header\n1;2",encoding="utf-8")
            with self.assertRaises(ValueError):read_label_csv(p)
    def test_strength_denominators(self):
        units=[{"unit_id":i,"dataset_id":"d","job_id":"j","start":0,"end":1} for i in ("a","b")]
        gold={i:{"semantic_label":"qualification","requirement_strength":"mandatory","critical":"yes"} for i in ("a","b")}
        preds=[{"unit_id":i,"dataset_id":"d","models":{"m":{"semantic_label":"qualification" if i=="a" else "unknown","requirement_strength":"mandatory" if i=="a" else ""}}} for i in ("a","b")]
        m=evaluate(units,gold,preds)["models"]["m"]
        self.assertEqual(m["qualification_strength_exact"],0.5)
        self.assertEqual(m["qualification_strength_conditional"],1.0)
        self.assertEqual(m["qualification_strength_conditional_support"],1)
        self.assertNotEqual(annotation_digest(gold),annotation_digest({"a":gold["a"]}))
if __name__=="__main__":unittest.main()
