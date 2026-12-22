"""Standalone local JD extraction engine (no API calls, no annotation labels).

    from experiments.ml.engine.extract import Engine
    engine = Engine.load("models/config_c", cache=".ml_cache")
    result = engine.extract(raw_text_or_html, title="...", company="...")

Pipeline: segmentation -> language routing -> frozen Config C classifier -> strength
(parser projection, else learned) -> post-classifier logic (eligibility, requirement cues,
strength refinement) -> structured requirements -> output validation (exact quotes/offsets).
"""
import hashlib
import time

import numpy as np

from experiments.ml.data import build_examples
from experiments.ml.engine import logic, structure
from experiments.ml.engine.model import load as load_bundle
from experiments.ml.engine.segment import SEGMENTER_VERSION, segment
from experiments.ml.expansion.select_expansion import language

ENGINE_VERSION = "jd-engine-v1"
LOW_CONFIDENCE = 0.5


class Engine:
    def __init__(self, manifest, models):
        self.manifest, self.models = manifest, models
        self.classes = manifest["classes"]

    @classmethod
    def load(cls, model_dir, cache=".ml_cache", encode_fn=None):
        manifest, models = load_bundle(model_dir, cache, encode_fn)
        return cls(manifest, models)

    def extract(self, raw, title="", company="", job_id="adhoc"):
        t0 = time.perf_counter()
        text, segs = segment(raw)
        t_seg = time.perf_counter()
        lang = language(text)
        route = self.manifest["routing"].get(lang, "shared")
        units = [{"unit_id": f"{job_id}:{s.index}", "dataset_id": "inference", "job_id": job_id, "company": company,
                  "title": title, "start": s.start, "end": s.end, "text": s.text, "heading_hint": s.heading_hint,
                  "previous_unit": s.previous_unit, "next_unit": s.next_unit} for s in segs]
        examples = build_examples(units, {})
        for e in examples:
            e.extra["language"] = lang
        by_id = {e.unit_id: e for e in examples}
        ordered = [by_id[u["unit_id"]] for u in units]
        out_units, review = [], []
        if ordered:
            clf, shared = self.models[route], self.models["shared"]
            sem = clf.predict(ordered, abstain_threshold=0.0)
            proba = clf.semantic_proba(ordered, self.classes)
            learned = {}
            if shared.strength is not None:
                for e, row in zip(ordered, shared.strength.scores(ordered)):
                    learned[e.unit_id] = str(shared.strength.classes[int(np.argmax(row))])
            t_clf = time.perf_counter()
            for s, e, p, row in zip(segs, ordered, sem, proba):
                label = p["raw_label"]
                base = (s.parser_kind or learned.get(e.unit_id, "unspecified")) if label == "qualification" else ""
                final = logic.apply(e, label, base)
                conf = float(row.max())
                reasons = list(final["review_reasons"])
                if conf < LOW_CONFIDENCE:
                    reasons.append("low_classifier_confidence")
                if s.rule.startswith("split_B"):
                    reasons.append("heuristic_bullet_split")
                if final["semantic_label"] == "qualification" and len(s.text) > 300:
                    reasons.append("long_unit_possible_mixed_content")
                out_units.append({"index": s.index, "start": s.start, "end": s.end, "text": s.text,
                                  "heading": e.heading, "semantic_label": final["semantic_label"],
                                  "requirement_strength": final["requirement_strength"],
                                  "classifier_label": label, "confidence": round(conf, 4),
                                  "eligibility": final["eligibility"], "sources": final["sources"],
                                  "review_reasons": sorted(set(reasons)), "segment_rule": s.rule})
        else:
            t_clf = time.perf_counter()
        if lang == "mixed":
            review.append("bilingual_jd_routed_to_shared_model")
        if lang == "unknown":
            review.append("language_unknown")
        reqs = structure.build(text, out_units, lang)
        if not any(r["strength"] == "mandatory" for r in reqs):
            review.append("no_mandatory_requirements_found")
        for u in out_units:
            if text[u["start"]:u["end"]] != u["text"]:
                raise AssertionError("Unit quote/offset mismatch")
        t_end = time.perf_counter()
        flagged = sorted({x for r in reqs for x in r["review_reasons"]})
        return {"schema": structure.SCHEMA_VERSION, "engine_version": ENGINE_VERSION, "segmenter": SEGMENTER_VERSION,
                "model_bundle": {k: self.manifest[k] for k in ("bundle_version", "dataset_version", "dataset_id", "labels_sha256")},
                "job": {"job_id": job_id, "title": title, "company": company},
                "language": lang, "route": route,
                "normalized_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "units": out_units, "requirements": reqs,
                "eligibility": [r for r in reqs if r["eligibility"]],
                "review": {"needs_review": bool(review or flagged), "jd_reasons": review, "requirement_reasons": flagged},
                "validation": {"quotes_and_offsets_verified": True, "paid_api_calls": 0},
                "timing_seconds": {"segment": round(t_seg - t0, 4), "classify": round(t_clf - t_seg, 4),
                                   "logic_and_structure": round(t_end - t_clf, 4), "total": round(t_end - t0, 4)}}
