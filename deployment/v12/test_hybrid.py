"""Overlay integration tests with stand-ins for the pinned engines (no private data, no network, no API).

They exercise the real overlay code (deployment/v12/hybrid.py), the real eligibility scan/gate and the real
free relevance rules against a fake Pipeline with the same method boundaries as pipeline.Pipeline.
"""
import hashlib
import json
import re
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from deployment.v12 import hybrid  # noqa: E402
from experiments.local_eval import eligibility_scan  # noqa: E402

STUDENT_JD = ("We are looking for a Working Student for manufacturing engineering in Berlin.\n"
         "You design fixtures in Siemens NX and support process planning for CNC machining.\n"
         "Root cause analysis and quality inspection on the shop floor.\n"
         "Fluent English required.\n")


class BudgetDeferred(RuntimeError):
    pass


def make_ac():
    ac = types.SimpleNamespace()
    ac.digest = lambda x: hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()
    ac.charge = lambda model, i, o: int(i * 2 + o * 8)  # micro-dollars
    ac.BudgetDeferred = BudgetDeferred
    return ac


def make_ma():
    ma = types.SimpleNamespace()

    def compact_prepare(kb, packet, job, metrics):
        return {"requirements": {r["id"]: (r["unit_id"], r["kind"], r["category"], r["quote"]) for r in packet["reqs"]},
                "evidence": {"P-LOCATION": 1, "P-LANGUAGE": 1, "F-1": 1}, "ignored_cue_ids": []}

    def validate(raw, data):
        rows = []
        for a in raw["assessments"]:
            _, kind, cat, _ = data["requirements"][a["requirement_id"]]
            rows.append({"id": a["requirement_id"], "status": a["status"], "evidence_ids": a["evidence_ids"], "kind": kind, "category": cat})
        return rows, [], []

    def decide(rows, concerns, repairs, data):
        st = [r["status"] for r in rows if r["kind"] == "mandatory" and (r["category"] not in ("authorization", "location") or r["status"] == "missing")]
        rec = "Apply" if st and all(s == "direct" for s in st) else "Skip" if "missing" in st else "Review"
        flags = [{"type": "german_above_b1_manual_review"}] if any(r["category"] == "language" and r["status"] == "missing" for r in rows) else []
        known = 100.0 * sum(1 for r in rows if r["status"] != "unknown") / max(1, len(rows))
        return {"recommendation": rec, "score": 90 if rec == "Apply" else 40, "review_flags": flags, "decision_reason": "fake", "known_weight_pct": known}
    ma.compact_prepare, ma.validate, ma.decide = compact_prepare, validate, decide
    return ma


def units(jd):
    out, pos = [], 0
    for i, line in enumerate(jd.splitlines(True)):
        out.append({"id": f"U{i + 1:03d}", "text": line.strip(), "start": pos, "end": pos + len(line)})
        pos += len(line)
    return out


def make_p(ma, paid_calls):
    p = types.SimpleNamespace(MATCH="gpt-test")
    p.engine_hash = lambda: "v11-engine"

    class Pipeline:
        def __init__(self, client):
            self.client = client

        def response(self, model, prompt, body, cap, name, schema):
            paid_calls.append(name)
            reqs = self._v12["packet"]["reqs"]
            return {"assessments": [{"requirement_id": r["id"], "status": "direct", "importance": "core", "evidence_ids": ["F-1"],
                                     "reason": "paid"} for r in reqs], "concerns": []}

        def stage(self, name, job, inputs, generate, validate):  # key from name + inputs, like the pinned StageCache
            self.keys = getattr(self, "keys", []) + [hashlib.sha256(json.dumps([name, inputs], sort_keys=True).encode()).hexdigest()]
            return generate()

        def match(self, job, packet):  # same order as pipeline.Pipeline.match
            data = ma.compact_prepare(None, packet, job, {})
            raw = self.stage("match", job, data, lambda: self.response(p.MATCH, "prompt", json.dumps(data), 4500, "job_match_v951", {}), None)
            rows, concerns, repairs = ma.validate(raw, data)
            return ma.decide(rows, concerns, repairs, data)
    p.Pipeline = Pipeline
    return p


class Client:
    def __init__(self):
        self.day = 0.0

    def summary(self):
        return {"day_usd": self.day}


def build(mode="hybrid", reqs=None, layers=None, policy=None, jd=STUDENT_JD, title="Working Student Manufacturing", critical=False):
    paid = []
    ma = make_ma()
    p = make_p(ma, paid)
    ac = make_ac()
    rt = object.__new__(hybrid.Runtime)
    rt.policy = policy or hybrid.Policy(mode=mode)
    rt.identity, rt.escalations, rt.paid_spent_usd, rt.trace, rt.loaded, rt.estimates = "local-id", 0, 0.0, [], {}, []
    rt.metrics, rt.scan_mod, rt.graph, rt.force_ids = {}, eligibility_scan, None, set()
    rt.private = types.SimpleNamespace(ma=ma, kb=None, req=types.SimpleNamespace(units=units))
    reqs = reqs or []
    raw = {"assessments": [{"requirement_id": r["id"], "status": r["local"], "importance": "core",
                            "evidence_ids": ["F-1"] if r["local"] in ("direct", "partial", "transferable") else
                            (["P-LANGUAGE"] if r["local"] == "missing" else []), "reason": "local"} for r in reqs], "concerns": []}
    rt.matcher = types.SimpleNamespace(run=lambda data, st: (raw, layers or {r["id"]: "conservative_baseline" for r in reqs}))
    original = hybrid.install(p, ac, rt)
    pipe = p.Pipeline(Client())
    uid = {u["text"]: u["id"] for u in units(jd)}
    v94 = {"requirements": [{"id": r["id"], "unit_id": next((i for t, i in uid.items() if r["quote"] in t), "U001"), "kind": r["kind"],
                             "category": r["category"], "quote": r["quote"]} for r in reqs]}
    job = {"Job ID": "a" * 24, "Title": title, "Location": "Berlin, Germany", "Job description": jd}
    structured = {"v94": v94, "review": {"blocks_automatic_decisions": critical, "level": "critical" if critical else "ok", "flags": []}}
    pipe._v12 = {"structured": structured, "job": job, "packet": {"reqs": reqs}}
    return types.SimpleNamespace(p=p, ac=ac, rt=rt, pipe=pipe, job=job, paid=paid, original=original)


def R(i, kind, category, quote, local):
    return {"id": f"R{i:03d}", "kind": kind, "category": category, "quote": quote, "unit_id": "U001", "local": local}


PROF = [R(1, "mandatory", "product", "own the roadmap", "unknown"), R(2, "mandatory", "language", "Fluent English required.", "direct")]


class TestIdentity(unittest.TestCase):
    def test_modes_have_distinct_cache_identities_and_rollback(self):
        hashes = {}
        for mode in ("local", "hybrid"):
            env = build(mode)
            hashes[mode] = env.p.engine_hash()
            self.assertNotEqual(hashes[mode], "v11-engine")
            hybrid.rollback(env.p, env.original)
            self.assertEqual(env.p.engine_hash(), "v11-engine")
        self.assertNotEqual(hashes["local"], hashes["hybrid"])

    def test_stage_cache_keys_differ_between_local_and_hybrid(self):
        keys = {}
        for mode in ("local", "hybrid"):
            env = build(mode, PROF, policy=hybrid.Policy(mode=mode, escalate_priorities=()))  # no paid call in either
            env.pipe.match(env.job, env.pipe._v12["packet"])
            keys[mode] = env.pipe.keys[-1]
            hybrid.rollback(env.p, env.original)
        self.assertNotEqual(keys["local"], keys["hybrid"])

    def test_legacy_runtime_has_complete_report_state(self):
        rt = hybrid.Runtime(bundle=None, engine_cache=None, store_dir=None, hf_cache=None, policy=hybrid.Policy(mode="legacy"))
        self.assertEqual((rt.graph, rt.trace, rt.estimates, rt.identity, rt.paid_spent_usd), (None, [], [], None, 0.0))

    def test_legacy_mode_installs_nothing(self):
        p = make_p(make_ma(), [])
        before = (p.Pipeline, p.engine_hash)
        rt = object.__new__(hybrid.Runtime)
        rt.policy = hybrid.Policy(mode="legacy")
        hybrid.install(p, make_ac(), rt)
        self.assertEqual((p.Pipeline, p.engine_hash), before)

    def test_paid_extraction_request_refused_outside_legacy(self):
        env = build("local", PROF)
        with self.assertRaises(RuntimeError):
            env.pipe.response("m", "p", "{}", 100, "jd_requirements", {})


class TestFallbackPolicy(unittest.TestCase):
    def test_local_mode_never_calls_paid(self):
        env = build("local", PROF)
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])
        self.assertEqual(env.pipe._v12["fallback"]["reason"], "mode_local")
        self.assertEqual(d["recommendation"], "Review")

    def test_hybrid_escalates_promising_unknown_and_keeps_local_decisions(self):
        reqs = PROF + [R(3, "mandatory", "product", "SQL", "missing")]
        env = build("hybrid", reqs)
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, ["job_match_v951"])
        fb = env.pipe._v12["fallback"]
        self.assertTrue(fb["used"])
        self.assertEqual(fb["local_rows_kept"], 2)          # direct language + missing SQL stay local
        self.assertEqual(fb["paid_filled_unknown_rows"], 1)  # only the unknown row came from the paid matcher
        self.assertEqual(d["recommendation"], "Skip")         # local `missing` was not overwritten by paid `direct`

    def test_no_paid_for_unpromising_role(self):
        env = build("hybrid", [R(1, "mandatory", "domain", "tax returns", "unknown")], title="Senior Tax Accountant",
                    jd="Senior Tax Accountant. 5+ years of German tax returns.\n")
        env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])
        self.assertTrue(env.pipe._v12["fallback"]["reason"].startswith("not_promising"))

    def test_no_paid_when_eligibility_blocker_found(self):
        jd = STUDENT_JD + "Fluent German (C1) is mandatory.\n"
        reqs = PROF + [R(3, "mandatory", "language", "Fluent German (C1) is mandatory.", "missing")]
        env = build("hybrid", reqs, jd=jd)
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])
        self.assertEqual(env.pipe._v12["fallback"]["reason"], "eligibility_blocker_found_review_without_paid_call")
        self.assertEqual(d["recommendation"], "Review")  # never silently discarded
        self.assertIn("eligibility_unresolved_not_discarded", d["v12"]["gate_reasons"])

    def test_no_paid_on_critical_local_extraction_review(self):
        env = build("hybrid", PROF, critical=True)
        env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])

    def test_per_process_escalation_limit_defers(self):
        env = build("hybrid", PROF, policy=hybrid.Policy(mode="hybrid", max_escalations_per_process=0))
        with self.assertRaises(BudgetDeferred):
            env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])

    def test_incremental_cap_defers_before_any_call(self):
        env = build("hybrid", PROF, policy=hybrid.Policy(mode="hybrid", incremental_cap_usd=0.0))
        with self.assertRaises(BudgetDeferred):
            env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])


class TestV121Policy(unittest.TestCase):
    def test_idnow_class_non_mandatory_unknowns_trigger_paid_evaluation(self):
        reqs = [R(1, "responsibility", "product", "own the roadmap", "unknown"), R(2, "preferred", "technical", "SQL", "unknown"),
                R(3, "mandatory", "location", "Berlin office", "unknown")]
        env = build("hybrid", reqs)
        env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, ["job_match_v951"])
        self.assertTrue(env.pipe._v12["fallback"]["reason"].startswith("2_professional_unknown"))

    def test_experience_shortfall_permits_evaluation_but_keeps_missing_and_review(self):
        jd = STUDENT_JD + "7+ years of product management experience.\n"
        reqs = PROF + [R(3, "mandatory", "seniority", "7+ years of product management experience.", "missing")]
        env = build("hybrid", reqs, jd=jd)
        # the local matcher marks the shortfall with the P-EXPERIENCE profile fact
        raw = env.rt.matcher.run(None, None)[0]
        for a in raw["assessments"]:
            if a["requirement_id"] == "R003":
                a["evidence_ids"] = ["P-EXPERIENCE"]
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, ["job_match_v951"])                      # evaluated
        self.assertNotEqual(d["recommendation"], "Apply")                     # never cleared
        self.assertEqual(d["v12"]["eligibility_status"], "blocker_found")     # still a missing mandatory requirement

    def test_german_blocker_still_prevents_paid_evaluation(self):
        jd = STUDENT_JD + "Fluent German (C1) is mandatory.\n"
        reqs = PROF + [R(3, "mandatory", "language", "Fluent German (C1) is mandatory.", "missing")]
        env = build("hybrid", reqs, jd=jd)
        env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])

    def test_manual_request_bypasses_relevance_only(self):
        env = build("hybrid", [R(1, "mandatory", "domain", "tax returns", "unknown")], title="Senior Tax Accountant",
                    jd="Senior Tax Accountant. 5+ years of German tax returns.\n")
        env.rt.force_ids.add(env.job["Job ID"])
        env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, ["job_match_v951"])
        env2 = build("hybrid", PROF + [R(3, "mandatory", "language", "Fluent German (C1) is mandatory.", "missing")],
                     jd=STUDENT_JD + "Fluent German (C1) is mandatory.\n")
        env2.rt.force_ids.add(env2.job["Job ID"])
        env2.pipe.match(env2.job, env2.pipe._v12["packet"])
        self.assertEqual(env2.paid, [])                                       # safeguards still apply

    def test_not_assessed_reason_when_not_evaluated(self):
        env = build("hybrid", [R(1, "mandatory", "domain", "tax returns", "unknown")], title="Senior Tax Accountant",
                    jd="Senior Tax Accountant. 5+ years of German tax returns.\n")
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertFalse(d["v12"]["assessed"])
        self.assertTrue(d["decision_reason"].startswith("Not assessed (local evidence coverage 0%): low internal relevance"))


class TestV122Budget(unittest.TestCase):
    def test_soft_allocation_defers_automatic_matching_with_reason(self):
        env = build("hybrid", PROF)
        env.pipe.client.summary = lambda: {"day_usd": 0.25, "day_remaining_usd": 0.08}
        with self.assertRaises(BudgetDeferred):
            env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, [])
        from deployment.v12 import ops
        self.assertEqual(ops.classify_deferral(env.rt.last_deferral)["code"], "soft_allocation")

    def test_manual_request_ignores_soft_allocation_but_not_hard_limits(self):
        env = build("hybrid", PROF)
        env.pipe.client.summary = lambda: {"day_usd": 0.25, "day_remaining_usd": 0.08}
        env.rt.force_ids.add(env.job["Job ID"])
        env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(env.paid, ["job_match_v951"])

    def test_escalation_limit_reason_is_recorded(self):
        env = build("hybrid", PROF, policy=hybrid.Policy(mode="hybrid", max_escalations_per_process=0))
        with self.assertRaises(BudgetDeferred):
            env.pipe.match(env.job, env.pipe._v12["packet"])
        from deployment.v12 import ops
        self.assertEqual(ops.classify_deferral(env.rt.last_deferral)["code"], "escalation_limit")

    def test_defaults_keep_hard_limits_and_identity(self):
        pol = hybrid.Policy()
        self.assertEqual((pol.max_escalations_per_process, pol.resume_reserve_usd), (8, 0.22))
        self.assertNotIn("resume_reserve_usd", pol.identity())   # budget knobs never invalidate evaluations
        self.assertEqual(hybrid.OVERLAY_VERSION, "12.1.0")


class TestGate(unittest.TestCase):
    def test_apply_with_unresolved_work_authorization_goes_to_review(self):
        jd = STUDENT_JD + "You must hold a valid work permit for Germany.\n"
        reqs = [R(1, "mandatory", "product", "own the roadmap", "direct"),
                R(2, "mandatory", "authorization", "You must hold a valid work permit for Germany.", "unknown")]
        env = build("local", reqs, jd=jd)
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(d["recommendation"], "Review")
        self.assertTrue(any(f["type"].startswith("v12_") for f in d["review_flags"]))
        self.assertEqual(d["v12"]["eligibility_status"], "unresolved")
        self.assertFalse(d["v12"]["eligibility_confirmed"])

    def test_clean_apply_is_not_changed(self):
        reqs = [R(1, "mandatory", "product", "own the roadmap", "direct"), R(2, "mandatory", "language", "Fluent English required.", "direct")]
        env = build("local", reqs)
        d = env.pipe.match(env.job, env.pipe._v12["packet"])
        self.assertEqual(d["recommendation"], "Apply")
        self.assertEqual(d["score"], 90)  # the score is never altered by the overlay
        self.assertEqual(d["review_flags"], [])


class TestGraphAdapter(unittest.TestCase):
    """Synthetic graph (no candidate data) through the vendored package matcher and the adapter."""
    def graph(self):
        from deployment.v12 import graph_loader as gl
        g = {"schema": "x", "version": "test", "knowledge_version": gl.KNOWLEDGE_VERSION, "roles": {"r1": {"title": "Product Manager"}},
             "profile": {"declared_general_experience_years": 5},
             "capabilities": {"tech_sql": {"capability_id": "tech_sql", "aliases": ["sql"], "limitations": [],
                                           "records": [{"role_id": "r1", "evidence_id": "F-TEST", "modes": ["hands_on"], "product": None,
                                                        "verified_domains": [], "verified_capability_months": None, "source_value": "synthetic"}]}}}
        data = json.dumps(g).encode()
        old = gl.GRAPH_SHA256
        gl.GRAPH_SHA256 = hashlib.sha256(data).hexdigest()
        try:
            return gl.PackageGraph(data)
        finally:
            gl.GRAPH_SHA256 = old

    def test_decides_only_with_packet_evidence_and_defers_unknown(self):
        g = self.graph()
        self.assertEqual(g.assess_row("R1", "mandatory", "technical", "Experience with SQL", {}, {"F-TEST": 1})["status"], "direct")
        self.assertIsNone(g.assess_row("R1", "mandatory", "technical", "Experience with SQL", {}, {}))      # evidence not in packet
        self.assertIsNone(g.assess_row("R2", "mandatory", "technical", "Experience with Rust", {}, {"F-TEST": 1}))  # absent -> defer, never missing

    def test_checksum_pin_rejects_other_graphs(self):
        from deployment.v12 import graph_loader as gl
        with self.assertRaises(ValueError):
            gl.PackageGraph(b"{}")


class TestEntryParity(unittest.TestCase):
    """run_v12.main is v115.main plus the documented V12 changes only: every other V11 line is kept verbatim."""
    DOCUMENTED = {  # V11 lines that V12.1 replaces (each replacement is described in run_v12.py)
        'ap.add_argument("--mode",choices=["approved","queue"],default="approved")',
        'if jid in manual or args.mode!="queue":continue', 'if fresh(rec,job,kb):',
        'ids=manual+(others if args.mode=="queue" else [])',
        'print("Queue candidates:",len(ids),"manual selections:",len(manual),flush=True)',
        'if generated>=1 or matched>=2:break',
        'if args.mode=="approved" and decision not in ("Generate resume","Regenerate legacy"):continue',
        'if has_pdf(app) and not regenerate and (args.mode=="approved" or fresh(rec,job,kb)):',
        'current=fresh(rec,job,kb)', 'if current and decision=="Pending review" and not auto(rec):continue',
        'if decision in ("Generate resume","Regenerate legacy") and (old_fp and old_fp!=rec["Input Hash"] or result.get("review_flags")):',
        'def main():',
        # V12.2 (2026-12-07): ranked tiers, primary-vacancy resolution, PDF preservation, no stop on paid deferral,
        # automatic resumes in full mode
        'if guard(job,jobs,apps):continue',
        'rank[jid]=(local["Priority"]=="High",local["Relevance score"],"berlin" in str(job.get("Location","")).lower(),str(job.get("First seen UTC","")))',
        'others=sorted(rank,key=rank.get,reverse=True)', 'print("Skip existing resume:",jid,flush=True);continue',
        'reason=guard(job,jobs,apps)', 'if result["status"]=="budget_or_request_deferred":break',
        'automatic=(args.mode=="queue" and decision=="Pending review" and auto(rec)', 'rank={}',
        'print(json.dumps({"processed":processed,"matches":matched,"published":generated,"usage":client.summary(),"sheets":SHEETS_METRICS,"automatic_applications":0}),flush=True)',
    }

    def test_run_v12_main_keeps_every_other_v115_line(self):
        v115 = (ROOT / "deployment/v115.py").read_text()
        ref = v115[v115.index("def main():"):v115.index('if __name__=="__main__"')]
        v12 = (ROOT / "deployment/v12/run_v12.py").read_text()
        got = v12[v12.index("def main(rt):"):v12.index("\n\ndef preflight(")]
        norm = lambda t: [re.sub(r"(?<![\w.])v\.(?=\w+\()", "", ln).replace("v.SHEETS_METRICS", "SHEETS_METRICS").replace("v.VERSION", "VERSION").strip()
                          for ln in t.splitlines() if ln.strip()]
        have = set(norm(got))
        dropped = [ln for ln in norm(ref) if ln not in have and ln not in self.DOCUMENTED]
        self.assertEqual(dropped, [])
        self.assertIn('if not doc and decision in ("Generate resume","Regenerate legacy") and (old_fp and old_fp!=rec["Input Hash"] or result.get("review_flags")):', [x.strip() for x in got.splitlines()])
        self.assertIn("automatic_applications\":0", got)
        self.assertIn('automatic=(QUEUE and decision=="Pending review" and v.auto(rec)', got)    # full mode included
        self.assertNotIn('budget_or_request_deferred":break', got)                              # never stops free work
        self.assertIn("never replace a completed (paid) evaluation", got)                         # V11/V12 paid scores kept


if __name__ == "__main__":
    unittest.main()
