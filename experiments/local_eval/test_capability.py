"""Contract tests for the capability-graph interface (synthetic records; no private data)."""
import unittest

from experiments.local_eval import capability as C

FACTS = {"F-AN-05": {"employment_id": "AN"}, "F-AG-03": {"employment_id": "AG"}}
EMP = {"AN": {"start_date": "2022-06", "end_date": "2023-11"}, "AG": {"start_date": "2024-01", "end_date": "2026-09"}}
K8S = C.CapabilityRecord("CAP-K8S", "Kubernetes", ("kubernetes", "k8s"), "technical", ("mlops",), ("F-AN-05",), "AN",
                         products=("Company B MLOps platform",), involvement="product_level", start="2022-06", end="2023-11",
                         limitations=(C.Limitation(C.CONFIRMED_ABSENCE, "hands-on Kubernetes deployment or model-serving ownership",
                                                   above_involvement="product_level"),))
API = C.CapabilityRecord("CAP-API", "REST API products", ("rest api", "apis"), "technical", ("b2b saas",), ("F-AG-03",), "AG",
                         involvement="owned", proficiency="advanced", start="2024-01", end="2026-09", verified_duration_months=30)
CLOUD = C.CapabilityRecord("CAP-CLOUD", "Cloud ML platforms", ("cloud ml",), "technical", ("mlops",), ("F-AN-05",), "AN",
                           involvement="collaborated", limitations=(C.Limitation(C.UNCONFIRMED, "platform administration"),))


def req(rid, **kw):
    base = dict(requirement_id=rid, quote=kw.pop("quote", "q"), kind=kw.pop("kind", "mandatory"), category=kw.pop("category", "technical"))
    return C.AtomicRequirement(**base, **kw)


def mapper(r):
    q = r.quote.casefold()
    return [c for c in (K8S, API, CLOUD) if any(a in q for a in c.aliases)]


class GraphContract(unittest.TestCase):
    def test_valid_graph(self):
        self.assertEqual(C.validate_graph([K8S, API, CLOUD], FACTS, EMP), [])

    def test_cross_employer_evidence_rejected(self):
        bad = C.CapabilityRecord("X", "x", (), "technical", (), ("F-AG-03",), "AN")
        self.assertTrue(any("belongs to AG" in p for p in C.validate_graph([bad], FACTS, EMP)))

    def test_limitation_kind_required(self):
        bad = C.CapabilityRecord("Y", "y", (), "technical", (), ("F-AN-05",), "AN", limitations=(C.Limitation("maybe", "x"),))
        self.assertTrue(any("confirmed_absence or unconfirmed" in p for p in C.validate_graph([bad], FACTS, EMP)))

    def test_dates_inside_employment_and_duration_bounded(self):
        bad = C.CapabilityRecord("Z", "z", (), "technical", (), ("F-AG-03",), "AG", start="2023-01", end="2024-06", verified_duration_months=40)
        probs = C.validate_graph([bad], FACTS, EMP)
        self.assertTrue(any("outside" in p for p in probs) and any("exceeds" in p for p in probs))


class KubernetesExample(unittest.TestCase):  # ChatGPT's illustrative table
    def s(self, **kw):
        return C.assess(req("R1", **kw), mapper).status

    def test_familiarity_direct(self): self.assertEqual(self.s(quote="Familiarity with Kubernetes", required_involvement="aware"), "direct")
    def test_pm_of_k8s_products_direct(self): self.assertEqual(self.s(quote="PM experience with Kubernetes-based products", required_involvement="product_level"), "direct")
    def test_hands_on_missing_by_confirmed_absence(self): self.assertEqual(self.s(quote="Hands-on Kubernetes deployment", required_involvement="hands_on"), "missing")
    def test_three_years_admin_unknown_or_missing(self):
        self.assertIn(self.s(quote="3 years of Kubernetes administration", required_involvement="hands_on", min_years=3), ("missing", "unknown"))
    def test_cloud_platform_unconfirmed_depth_is_unknown(self):
        self.assertEqual(self.s(quote="Cloud ML platform administration", required_involvement="hands_on"), "unknown")


class Rules(unittest.TestCase):
    def test_absent_from_graph_is_unknown_not_missing(self):
        self.assertEqual(C.assess(req("R1", quote="SAP S/4HANA migration"), mapper).status, "unknown")

    def test_duration(self):
        self.assertEqual(C.assess(req("R1", quote="REST API", min_years=2), mapper).status, "direct")
        self.assertEqual(C.assess(req("R1", quote="REST API", min_years=3), mapper).status, "partial")

    def test_overlapping_periods_not_summed(self):
        self.assertEqual(C.union_months([("2022-01", "2022-12"), ("2022-07", "2023-06")]), 18)

    def test_proficiency_below(self):
        self.assertEqual(C.assess(req("R1", quote="REST API", required_proficiency="expert"), mapper).status, "partial")

    def test_and_requires_all(self):
        r = req("R1", operator="AND", children=(req("a", quote="REST API"), req("b", quote="Hands-on Kubernetes", required_involvement="hands_on")))
        self.assertEqual(C.assess(r, mapper).status, "partial")

    def test_or_takes_best(self):
        r = req("R1", operator="OR", children=(req("a", quote="SAP"), req("b", quote="REST API")))
        self.assertEqual(C.assess(r, mapper).status, "direct")

    def test_negation_and_conditional_not_assessed(self):
        self.assertEqual(C.assess(req("R1", quote="REST API", negated=True), mapper).status, "unknown")
        self.assertEqual(C.assess(req("R1", quote="REST API", conditional="if no office nearby"), mapper).status, "unknown")

    def test_v951_row_requires_packet_evidence(self):
        a = C.assess(req("R1", quote="REST API"), mapper)
        self.assertEqual(C.to_v951(a, "mandatory", {"F-AG-03"})["status"], "direct")
        self.assertEqual(C.to_v951(a, "mandatory", set())["status"], "unknown")

    def test_plugin_defers_when_unmapped(self):
        m = C.CapabilityMatcher([K8S, API, CLOUD], mapper, lambda rid, q, k, c, meta: req(rid, quote=q, kind=k, category=c), FACTS, EMP)
        self.assertIsNone(m.assess_row("R1", "mandatory", "technical", "SAP", {}, {"F-AG-03"}))
        self.assertEqual(m.assess_row("R2", "mandatory", "technical", "REST API", {}, {"F-AG-03"})["status"], "direct")

    def test_invalid_graph_rejected_at_construction(self):
        bad = C.CapabilityRecord("X", "x", (), "technical", (), ("F-AG-03",), "AN")
        with self.assertRaises(ValueError):
            C.CapabilityMatcher([bad], mapper, lambda *a: None, FACTS, EMP)


if __name__ == "__main__":
    unittest.main()
