"""Raw-JD eligibility scan and final gate (synthetic; no private data)."""
import unittest

from experiments.local_eval import eligibility_scan as S
from experiments.ml.engine.v94_adapter import v94_units

JD = "Product Manager\nWhat we offer\n- Fluent German (C1) is required for client calls\n- Relocation support package\n- 30 vacation days"


def decision(rec="Apply", flags=()):
    return {"recommendation": rec, "review_flags": [{"type": t} for t in flags]}


STRUCT = {"review": {"level": "warning", "blocks_automatic_decisions": False, "flags": []}}


class Scan(unittest.TestCase):
    def test_uncovered_condition_found(self):
        f = S.scan(JD, {"requirements": []}, v94_units)
        lang = [x for x in f if "language" in x["types"]]
        self.assertEqual(len(lang), 1)
        self.assertFalse(lang[0]["covered"])

    def test_offer_is_not_a_condition(self):
        self.assertFalse(any("Relocation" in JD[x["start"]:x["end"]] for x in S.scan(JD, {"requirements": []}, v94_units)))

    def test_covered_when_extracted(self):
        uid = next(u["id"] for u in v94_units(JD) if "German" in u["text"])
        f = S.scan(JD, {"requirements": [{"unit_id": uid, "kind": "mandatory", "category": "language"}]}, v94_units)
        self.assertTrue(all(x["covered"] for x in f if "language" in x["types"]))


    def test_authorization_merged_into_language_row_is_not_covered(self):
        jd = "Product Manager\n- German is a plus You hold a valid EU work authorization (or EU citizenship).\n- 30 vacation days"
        uid = next(u["id"] for u in v94_units(jd) if "authorization" in u["text"])
        f = S.scan(jd, {"requirements": [{"unit_id": uid, "kind": "preferred", "category": "language"}]}, v94_units)
        auth = [x for x in f if "authorization" in x["types"]]
        self.assertEqual(len(auth), 1)
        self.assertFalse(auth[0]["covered"])
        g = S.gate(decision("Apply"), [], STRUCT, f)
        self.assertEqual(g["recommendation"], "Review")
        self.assertEqual(g["eligibility_status"], "unresolved")

    def test_authorization_extracted_as_authorization_is_covered(self):
        jd = "Product Manager\n- You must hold a valid work permit for Germany."
        uid = next(u["id"] for u in v94_units(jd) if "permit" in u["text"])
        f = S.scan(jd, {"requirements": [{"unit_id": uid, "kind": "mandatory", "category": "authorization"}]}, v94_units)
        self.assertTrue(all(x["covered"] for x in f if "authorization" in x["types"]))


class Gate(unittest.TestCase):
    def test_uncovered_routes_to_review(self):
        f = S.scan(JD, {"requirements": []}, v94_units)
        g = S.gate(decision("Apply"), [], STRUCT, f)
        self.assertEqual(g["recommendation"], "Review")
        self.assertIn("possible_omitted_eligibility_condition", g["gate_reasons"])
        self.assertEqual(g["eligibility_status"], "unresolved")
        self.assertFalse(g["eligibility_confirmed"])

    def test_unresolved_eligibility_never_discards(self):
        rows = [{"category": "location", "kind": "mandatory", "status": "unknown"}]
        self.assertEqual(S.gate(decision("Skip"), rows, STRUCT, [])["recommendation"], "Review")

    def test_never_upgrades(self):
        self.assertEqual(S.gate(decision("Review"), [], STRUCT, [])["recommendation"], "Review")
        self.assertEqual(S.gate(decision("Skip"), [], STRUCT, [])["recommendation"], "Skip")

    def test_clean_is_unconfirmed_not_confirmed(self):
        g = S.gate(decision("Apply"), [{"category": "language", "kind": "mandatory", "status": "direct"}], STRUCT, [])
        self.assertEqual(g["eligibility_status"], "no_blocker_detected_unconfirmed")
        self.assertEqual(g["extraction_limitations"]["holdout_critical_recall"], 0.8814)

    def test_critical_local_review_blocks(self):
        crit = {"review": {"level": "critical", "blocks_automatic_decisions": True, "flags": [{"severity": "critical", "reason": "x"}]}}
        self.assertEqual(S.gate(decision("Apply"), [], crit, [])["recommendation"], "Review")


if __name__ == "__main__":
    unittest.main()
