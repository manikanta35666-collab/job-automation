"""V12 hybrid overlay at the production `pipeline.Pipeline` boundary (pinned engines stay unchanged).

Modes (one switch, `V12_MODE`):
  legacy  exactly the V11 pipeline: paid extraction, OpenAI embeddings, paid V9.5.1 matcher.
  local   Config C extraction + V9.4 adapter, local E5 + BM25 retrieval, local matcher
          (structured safeguards -> capability graph -> conservative baseline), raw-JD eligibility
          scan and final gate. Zero paid matching calls.
  hybrid  `local`, plus the EXISTING paid V9.5.1 matcher as a selective fallback for promising jobs
          whose mandatory professional requirements stay unknown locally (SELECTIVE_PAID_FALLBACK.md).

What is reused unchanged: matching_v951.compact_prepare / validate / decide (30/30/30/10, Apply rule),
Pipeline.stage caching, the BudgetClient (daily/monthly/request limits), Pipeline.content (resume
content, factual evidence validation), Pipeline.pdf (rendering), publishing, Sheets and Drive code.

What the overlay changes:
  * Pipeline.extract     -> local extraction (no paid call).
  * Pipeline.make_packet -> local E5/BM25 hybrid index (no OpenAI embedding call).
  * Pipeline.response    -> for the `job_match_v951` request only: local raw assessments; in hybrid mode
                            the paid response is requested only under the fallback policy and fills only
                            rows that are still `unknown` locally.
  * matching_v951.decide -> wrapped during Pipeline.match: the original decision, then the eligibility
                            gate, which never upgrades and may only route to Review (with visible flags).
  * pipeline.engine_hash -> includes the mode and the local component identity, so the Sheets "Input Hash"
                            fingerprint and approvals distinguish legacy/local/hybrid.
  * Pipeline.stage       -> the cache `inputs` carry the same identity, so stage caches never mix modes.
"""
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

OVERLAY_VERSION = "12.1.0"  # evaluation identity: change ONLY when matching/extraction semantics change
RELEASE_VERSION = "12.2.0"  # displayed release (orchestration changes do not invalidate evaluations)
MODES = ("legacy", "local", "hybrid")
MATCH_REQUEST = "job_match_v951"
PAID_LOCALISED = ("jd_requirements",)  # must never be requested outside legacy mode
POSITIVE = {"direct", "transferable", "partial"}
NOT_ASSESSED_BELOW = 50  # known requirement weight %, below which a local-only score is not a fit assessment
NOT_ASSESSED_REASON = {
    "not_promising": "low internal relevance; add it to Manual Jobs with Action 'Evaluate' to request a professional assessment",
    "eligibility_blocker_found_review_without_paid_call": "eligibility blocker (for example German above B1); review manually",
    "local_extraction_critical_review": "the job description could not be read reliably; review manually",
    "mode_local": "local-only mode",
    "professional_fit_assessed_locally": "too few professional requirements were extracted",
}
ELIGIBILITY_VISIBLE = {"language", "location", "authorization"}


@dataclass(frozen=True)
class Policy:
    mode: str = "hybrid"
    # Promising = existing free rules-based relevance (local_scoring.score_local) priority.
    escalate_priorities: tuple = ("High", "Medium")
    escalate_min_unknown_professional: int = 1
    max_escalations_per_process: int = 8
    # Soft allocation: automatic paid matching stops when less than this remains of today's budget, so resume writing
    # keeps room. Manual requests ignore it. The hard limits ($0.33/day, $10/month, 12 requests/run) are unchanged.
    resume_reserve_usd: float = 0.22  # >= the budget client's conservative reservation for one resume request (~$0.21)
    # Optional hard cap on paid spend for this process (demo / dry runs). None = existing budget only.
    incremental_cap_usd: float = None

    def identity(self):
        d = asdict(self)
        d.pop("max_escalations_per_process")
        d.pop("resume_reserve_usd")
        d.pop("incremental_cap_usd")
        return d


def _sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Runtime:
    """Local components, loaded once per process and shared by every Pipeline instance."""

    def __init__(self, bundle, engine_cache, store_dir, hf_cache, graph=None, policy=Policy()):  # hf_cache: store embedding cache
        if policy.mode not in MODES:
            raise ValueError(f"V12_MODE must be one of {MODES}")
        self.policy = policy
        self.loaded = {}
        self.escalations = 0
        self.force_ids = set()  # Manual Jobs requests: relevance bypass only
        self.last_deferral = ""  # message of the most recent paid deferral (classified by deployment/v12/ops.py)
        self.paid_spent_usd = 0.0
        self.trace = []
        self.estimates = []
        self.graph = None
        if policy.mode == "legacy":  # rollback: nothing local is loaded or installed
            self.identity = None
            return
        t0 = time.perf_counter()
        from experiments.local_eval.runtime import Private
        from experiments.local_eval import vector_store, eligibility_scan
        from experiments.local_eval.matcher import LocalMatcher, VERSION as MATCHER_VERSION
        from experiments.ml.engine import shadow
        from experiments.ml.engine.extract import Engine
        self.private = Private()
        self.scan_mod = eligibility_scan
        store_dir = Path(store_dir)
        # Knowledge vectors are private-derived: kept only inside the run (never in the GitHub cache).
        try:
            self.store = vector_store.Store.load(store_dir, self.private, hf_cache)
            self.loaded["vector_store"] = "verified cache"
        except Exception as e:  # missing or failed verification: rebuild deterministically
            self.loaded["vector_store"] = f"built ({type(e).__name__})"
            self.store = vector_store.Store.build(self.private, hf_cache)
            self.store.save(store_dir)
        self.engine = Engine.load(bundle, engine_cache)
        self.local = shadow.LocalV94(self.private.req, engine=self.engine)
        self.index = vector_store.local_hybrid(self.private, self.store)
        self.emb = vector_store.E5Embeddings(self.store)
        self.metrics = self.private.confirmed_metrics()
        self.graph = graph
        self.matcher = LocalMatcher(self.private, capability=graph.matcher if graph else None)
        frozen = json.loads((Path(__file__).resolve().parents[2] / "experiments/ml/engine/FROZEN_ENGINE.json").read_text())
        self.identity = hashlib.sha256(json.dumps({
            "overlay": OVERLAY_VERSION, "policy": policy.identity(),
            "config_c": frozen["canonical_model_bundle"]["files_sha256"],
            # Not the vector SHA: CPU float differences across GitHub runners change it run to run, which would
            # silently invalidate (and re-pay) every cached stage. The vectors are a function of these inputs.
            "vector_inputs": {k: self.store.meta[k] for k in ("schema", "knowledge_version", "documents_digest", "model", "revision",
                                                             "passage_prefix", "query_prefix", "centering")},
            "matcher": MATCHER_VERSION, "scan": eligibility_scan.SCAN_VERSION,
            "graph": graph.sha256 if graph else None,
        }, sort_keys=True).encode()).hexdigest()
        self.loaded["seconds"] = round(time.perf_counter() - t0, 2)


def install(p, ac, rt):
    """Patch the imported `pipeline` module in place. Returns the original objects for rollback."""
    original = {"Pipeline": p.Pipeline, "engine_hash": p.engine_hash}
    if rt.policy.mode == "legacy":
        return original
    base_hash = p.engine_hash
    ma = rt.private.ma

    def engine_hash():
        return ac.digest({"v11_engine": base_hash(), "v12_mode": rt.policy.mode, "v12_identity": rt.identity})

    def _deferred(_rt, message):  # the existing Deferred type: run() reports budget_or_request_deferred, retried later
        _rt.last_deferral = message
        return ac.BudgetDeferred(message)

    to_usd = (lambda x: x / 1_000_000) if ac.charge(p.MATCH, 10_000, 4_500) > 1 else float

    cache_identity = {"v12_mode": rt.policy.mode, "v12_identity": rt.identity, "overlay": OVERLAY_VERSION}

    class HybridPipeline(original["Pipeline"]):
        def stage(self, name, job, inputs, generate, validate):
            # The pinned StageCache key is built from the stage name, job, knowledge, model/prompt/schema and
            # `inputs` -- not from engine_hash. Wrapping `inputs` gives local / hybrid / legacy results distinct
            # cache entries (and distinct entries per local component identity) without touching the cache code.
            return super().stage(name, job, {"v12_cache_identity": cache_identity, "inputs": inputs}, generate, validate)

        def extract(self, job):
            st = rt.local.extract_structured(job)
            self._v12 = {"structured": st, "job": job, "t": {"extraction_s": None}}
            return st["v94"]

        def make_packet(self, job, extraction):
            req, v941, hy = rt.private.req, rt.private.v941, rt.private.hy
            ranked = req.rank_requirements(rt.index, job, extraction["requirements"], rt.emb)
            anchors = v941.domain_anchors(rt.index, job, extraction, rt.emb, ranked)
            ranked["evidence_catalog"].update(anchors.pop("catalog"))
            plan = {"method": "V9.4.1 source-grounded extraction plus specialization anchors (V12 local E5/BM25)",
                    "source_units": extraction["source_units"], "ignored_ids": extraction["ignored_ids"],
                    "ignored_requirement_cues": extraction["ignored_requirement_cues"], "status": extraction["status"]}
            pk = hy.packet(rt.private.kb, job, ranked, plan, rt.private.knowledge_root)
            pk.update(version=v941.VERSION, job_id=job["Job ID"], extraction=extraction, evidence_catalog=ranked["evidence_catalog"],
                      domain_anchors=anchors, eligibility_context=v941.eligibility_context(extraction, job["Job description"]),
                      extraction_origin="v12_" + rt.policy.mode)
            self._v12["packet"] = pk
            return pk

        def match(self, job, packet):
            original_decide = ma.decide
            self._v12["decide"] = original_decide
            ma.decide = self._gated_decide(original_decide)
            try:
                return super().match(job, packet)
            finally:
                ma.decide = original_decide

        # --- helpers -------------------------------------------------------------------------
        def _local(self, job, packet):
            st = self._v12["structured"]
            data = ma.compact_prepare(rt.private.kb, packet, job, rt.metrics)
            raw, layers = rt.matcher.run(data, st)
            rows, concerns, repairs = ma.validate(raw, data)
            return data, raw, layers, rows, concerns, repairs

        def _gate(self, decision, rows):
            st, job = self._v12["structured"], self._v12["job"]
            findings = rt.scan_mod.scan(job["Job description"], st["v94"], rt.private.req.units)
            g = rt.scan_mod.gate(decision, rows, st, findings)
            # Mandatory German, location and work-authorization conditions stay visible: an Apply with any of
            # them unresolved goes to Review (never upgrades, never discards).
            unresolved = sorted({r["category"] for r in rows if r["kind"] == "mandatory" and r["category"] in ELIGIBILITY_VISIBLE
                                 and r["status"] == "unknown"})
            if g["recommendation"] == "Apply" and unresolved:
                g["recommendation"] = "Review"
                g["gate_reasons"] = g["gate_reasons"] + ["mandatory_eligibility_unresolved:" + ",".join(unresolved)]
            return g

        def _gated_decide(self, original_decide):
            def decide(rows, concerns, repairs, data):
                d = original_decide(rows, concerns, repairs, data)
                g = self._gate(d, rows)
                info = {"overlay": OVERLAY_VERSION, "mode": rt.policy.mode, "eligibility_status": g["eligibility_status"],
                        "eligibility_confirmed": False, "gate_reasons": g["gate_reasons"],
                        "uncovered_scan_findings": len(g["scan"]["uncovered"]),
                        "extraction_limitations": g["extraction_limitations"], "fallback": self._v12.get("fallback")}
                self._v12["gate"] = info
                if g["recommendation"] != d["recommendation"]:
                    d = dict(d)
                    d["recommendation"] = g["recommendation"]
                    d["review_flags"] = list(d["review_flags"]) + [
                        {"type": "v12_" + reason.split(":")[0], "severity": "substantive",
                         "reason": "V12 eligibility gate: " + reason.replace("_", " ")} for reason in g["gate_reasons"]]
                    d["decision_reason"] = (d.get("decision_reason") or "") + " V12 gate routed to Review: " + "; ".join(g["gate_reasons"]) + "."
                d = dict(d)
                fb = self._v12.get("fallback") or {}
                known = d.get("known_weight_pct")
                if fb and not fb.get("used") and isinstance(known, (int, float)) and known < NOT_ASSESSED_BELOW:
                    why = NOT_ASSESSED_REASON.get(fb.get("reason", "").split("_priority_")[0], fb.get("reason", "").replace("_", " "))
                    d["decision_reason"] = f"Not assessed (local evidence coverage {known:.0f}%): {why}. " + (d.get("decision_reason") or "")
                    info["assessed"] = False
                else:
                    info["assessed"] = True
                d["v12"] = info
                rt.trace.append({"job_id": self._v12["job"]["Job ID"], **info, "score": d.get("score"),
                                 "recommendation": d["recommendation"]})
                return d
            return decide

        def _escalation(self, job, rows, decision, gate):
            """V12.1 selective paid-matching policy (owner-approved 2026-12-05/07).

            * Hard eligibility blockers (German above B1, or a missing mandatory eligibility condition other than
              a years-of-experience shortfall) -> Review, no paid call.
            * A years-of-experience shortfall is a professional scoring gap: the row stays `missing`, stays
              mandatory and keeps blocking automatic resumes, but it no longer prevents the paid evaluation.
            * Any unresolved scorable professional requirement counts (mandatory, preferred, responsibility,
              unclear), not only mandatory ones (fixes the IDnow Trust Services class).
            * Relevance (High/Medium) is the normal selection condition; jobs the owner requested in Manual Jobs
              (rt.force_ids) bypass relevance only, never the safeguards or the budget.
            """
            pol = rt.policy
            if pol.mode != "hybrid":
                return False, "mode_local"
            elig = rt.scan_mod.ELIG_CATEGORIES
            german = any(f.get("type") == "german_above_b1_manual_review" for f in decision.get("review_flags", []))
            hard = [r for r in rows if r["kind"] == "mandatory" and r["category"] in elig and r["status"] == "missing"
                    and list(r.get("evidence_ids") or []) != ["P-EXPERIENCE"]]
            if german or hard:
                return False, "eligibility_blocker_found_review_without_paid_call"
            if self._v12["structured"]["review"]["blocks_automatic_decisions"]:
                return False, "local_extraction_critical_review"
            forced = job.get("Job ID") in rt.force_ids
            if not forced:
                from local_scoring import score_local
                rel = score_local(job.get("Title"), job.get("Location"), job.get("Job description"))
                if rel["Priority"] not in pol.escalate_priorities:
                    return False, f"not_promising_priority_{rel['Priority'].replace(' ', '_').lower()}"
            unknown = [r for r in rows if r["category"] not in elig and r["status"] == "unknown" and r["kind"] != "not_applicable"]
            if len(unknown) < pol.escalate_min_unknown_professional:
                return False, "professional_fit_assessed_locally"
            return True, f"{len(unknown)}_professional_unknown" + ("_manual_request" if forced else "")

        def response(self, model, prompt, body, cap, name, schema):
            if name in PAID_LOCALISED:
                raise RuntimeError(f"V12 {rt.policy.mode}: paid request '{name}' is replaced by a local stage")
            if name != MATCH_REQUEST:
                return self._paid(model, prompt, body, cap, name, schema)
            job, packet = self._v12["job"], self._v12["packet"]
            data, raw, layers, rows, concerns, repairs = self._local(job, packet)
            local_decision = self._v12["decide"](rows, concerns, repairs, data)  # the original, unwrapped
            gate = self._gate(local_decision, rows)
            escalate, why = self._escalation(job, rows, local_decision, gate)
            fb = {"considered": rt.policy.mode == "hybrid", "used": False, "reason": why,
                  "local_layers": _count(layers.values())}
            self._v12["fallback"] = fb
            if not escalate:
                return raw
            forced = job.get("Job ID") in rt.force_ids
            if not forced and _remaining(self.client) < rt.policy.resume_reserve_usd:
                fb["reason"] = "soft_allocation"
                raise _deferred(rt, "V12 soft allocation: remaining daily budget reserved for resume writing")
            if rt.escalations >= rt.policy.max_escalations_per_process:
                fb["reason"] = "per_process_escalation_limit"
                raise _deferred(rt, "V12 paid fallback limit for this process reached; retry next run")
            paid = self._paid(model, prompt, body, cap, name, schema)
            rt.escalations += 1
            fb["used"] = True
            keep = {a["requirement_id"]: a for a in raw["assessments"] if a["status"] != "unknown"}
            merged = [keep.get(a.get("requirement_id"), a) for a in paid.get("assessments", [])]
            have = {a.get("requirement_id") for a in merged}
            merged += [a for a in raw["assessments"] if a["requirement_id"] not in have]
            fb["paid_filled_unknown_rows"] = sum(1 for a in paid.get("assessments", []) if a.get("requirement_id") not in keep)
            fb["local_rows_kept"] = len(keep)
            out = dict(paid)
            out["assessments"] = merged
            out["concerns"] = list(paid.get("concerns", [])) + [c for c in raw["concerns"] if c not in paid.get("concerns", [])]
            return out

        def _paid(self, model, prompt, body, cap, name, schema):
            pol = rt.policy
            if pol.incremental_cap_usd is not None:
                # Conservative: >= 3 UTF-8 bytes per token for English/German JSON (typically ~4), full output cap.
                size = (len(str(prompt).encode()) + len(str(body).encode())) // 3 + 512
                estimate = to_usd(ac.charge(model, size, cap))
                ok = rt.paid_spent_usd + estimate <= pol.incremental_cap_usd
                rt.estimates.append({"request": name, "model": model, "estimate_usd": round(estimate, 6), "admitted": ok})
                if not ok:
                    raise _deferred(rt, f"V12 incremental cap ${pol.incremental_cap_usd:.2f} would be exceeded "
                                        f"(estimate ${estimate:.4f}, spent ${rt.paid_spent_usd:.4f})")
            before = _day_usd(self.client)
            try:
                return super().response(model, prompt, body, cap, name, schema)
            except ac.BudgetDeferred as e:
                rt.last_deferral = str(e) or type(e).__name__
                raise
            finally:
                rt.paid_spent_usd += max(0.0, _day_usd(self.client) - before)

    p.engine_hash = engine_hash
    p.Pipeline = HybridPipeline
    return original


def rollback(p, original):
    p.Pipeline, p.engine_hash = original["Pipeline"], original["engine_hash"]


def _count(values):
    out = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def _remaining(client):
    try:
        return float(client.summary().get("day_remaining_usd", 1.0))
    except Exception:
        return 1.0


def _day_usd(client):
    try:
        return float(client.summary().get("day_usd", 0.0))
    except Exception:
        return 0.0


def load_graph(spec):
    """Capability graph package (deployment/v12/graph_loader.py). None when not configured or not provided."""
    if not spec:
        return None
    from deployment.v12.graph_loader import load
    return load(spec)


def runtime_from_env(project):
    mode = os.environ.get("V12_MODE", "legacy")
    cap = os.environ.get("V12_INCREMENTAL_CAP_USD")
    policy = Policy(mode=mode, incremental_cap_usd=float(cap) if cap else None,
                    max_escalations_per_process=int(os.environ.get("V12_MAX_ESCALATIONS", "8")),
                    resume_reserve_usd=float(os.environ.get("V12_RESUME_RESERVE_USD", "0.22")))
    # JD and knowledge embeddings are private-derived: they live only in runner temp storage for this run.
    # Public model weights use the standard Hugging Face cache (~/.cache/huggingface, cached by the workflow).
    run_dir = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "v12-run"
    return Runtime(bundle=os.environ["V12_BUNDLE"], engine_cache=str(run_dir / "engine"), store_dir=run_dir / "e5_store",
                   hf_cache=str(run_dir / "knowledge_embeddings"),
                   graph=None if mode == "legacy" else load_graph(os.environ.get("V12_GRAPH")), policy=policy)
