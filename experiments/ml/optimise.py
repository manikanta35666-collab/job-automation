"""Optimisation round: language handling, decision threshold, contextual stacking, CRF,
regularisation search and a larger encoder.

Protocol (fixed before any results were seen):
  * Selection uses grouped 5-fold cross-validation over the 80 training JDs only.
    Groups are JD company/near-duplicate groups, so a JD never spans folds.
  * Every candidate is then scored ONCE on the fixed 20-JD validation set. The
    validation set is reported, never used to choose a candidate or a setting.
  * Inner choices (threshold, stacking/CRF inputs) use grouped inner folds of the
    current training data only.
  * Semantic predictions vary; requirement strength (learned strength head of the
    shared tfidf_e5_lr base, parser projection first) and the eligibility-rule
    overlay are identical for every candidate, so differences are semantic only.
  * Ranking rule: CV critical-mandatory recall, then CV qualification F1, with CV
    leakage reported alongside.
"""
import argparse
import dataclasses
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

from evaluate_extraction import evaluate
from experiments.ml import eligibility_rules
from experiments.ml.benchmark100 import bootstrap, encoder_factory, metrics_row, prepare_data, quick_metrics
from experiments.ml.config import EXCLUDED_GOLD, FRAMEWORK_VERSION, ExperimentConfig
from experiments.ml.grouping import grouped_folds
from experiments.ml.models import STRUCT_KEYS, UnitClassifier
from experiments.ml.runtime import environment, peak_rss_mb, set_seeds, timed
from experiments.ml.strength_rules import RULE_COLUMN, rule_strength

BASE = ("tfidf_e5_lr", "context_struct")
CANDIDATES = ("base_tfidf_e5", "base_e5", "lang_feature", "per_language", "route_de_to_e5", "qual_threshold_f2",
              "stacking", "crf", "tfidf_e5_C0.3", "tfidf_e5_C3", "tfidf_e5_C10", "e5base", "tfidf_e5base")
WINDOW = (-2, -1, 1, 2)


def by_job(examples):
    out = defaultdict(list)
    for e in examples:
        out[e.job_id].append(e)
    return out


def job_folds(jobs, all_by_job, n, seed):
    """Grouped folds over JDs (one representative example per JD carries the group)."""
    reps = [all_by_job[j][0] for j in sorted(jobs)]
    return [({reps[i].job_id for i in tr}, {reps[i].job_id for i in va}) for tr, va in grouped_folds(reps, n, seed)]


class Context:
    def __init__(self, data, config, encoder_for, classes):
        self.data, self.config, self.encoder_for, self.classes = data, config, encoder_for, classes
        self.all_by_job = by_job(data["examples"])
        self._first_pass = {}

    def labelled(self, jobs):
        return [e for j in sorted(jobs) for e in self.all_by_job[j] if e.label and e.label not in EXCLUDED_GOLD]

    def units_of(self, jobs):
        return [e for j in sorted(jobs) for e in self.all_by_job[j]]

    def fit(self, model, variant, jobs, c=None, size="small"):
        cfg = self.config if c is None else dataclasses.replace(self.config, lr_c=c)
        enc = self.encoder_for(model, size) if model in ("e5_lr", "tfidf_e5_lr", "minilm_lr") else None
        return UnitClassifier(model, variant, cfg, enc).fit(self.labelled(jobs))

    def first_pass(self, jobs):
        """Base model on all `jobs` + leakage-free inner OOF probabilities for every unit of those JDs."""
        key = tuple(sorted(jobs))
        if key not in self._first_pass:
            oof = {}
            for tr, va in job_folds(jobs, self.all_by_job, 5, self.config.seed + 7):
                clf = self.fit(*BASE, tr)
                ex = self.units_of(va)
                for e, row in zip(ex, clf.semantic_proba(ex, self.classes)):
                    oof[e.unit_id] = row
            self._first_pass[key] = (self.fit(*BASE, jobs), oof)
        return self._first_pass[key]


def labels_from(proba, classes):
    return [classes[i] for i in proba.argmax(axis=1)]


def neighbour_features(seq, probs, struct=True):
    """Own probabilities, neighbours' probabilities (window), nearest-heading probabilities."""
    n, k = len(seq), probs.shape[1]
    feats = []
    heading_row = np.zeros(k)
    for i, e in enumerate(seq):
        parts = [probs[i]]
        for d in WINDOW:
            parts.append(probs[i + d] if 0 <= i + d < n else np.zeros(k))
        parts.append(heading_row)
        if struct:
            parts.append(np.array([e.structure[s] for s in STRUCT_KEYS]))
        feats.append(np.concatenate(parts))
        if e.structure["heading_like"]:
            heading_row = probs[i]
    return np.vstack(feats)


def crf_features(seq, probs, classes):
    out = []
    for i, e in enumerate(seq):
        f = {"bias": 1.0, "lang=" + e.extra.get("language", "unknown"): 1.0}
        f.update({"p_" + c: float(probs[i, j]) for j, c in enumerate(classes)})
        f.update({"s_" + s: float(e.structure[s]) for s in STRUCT_KEYS})
        for w in (e.heading or "").lower().split()[:3]:
            f["h:" + w] = 1.0
        first = (e.text or "").strip().lower().split()[:1]
        if first:
            f["w0:" + first[0]] = 1.0
        out.append(f)
    return out


def predict_candidate(name, ctx, train_jobs, target_jobs):
    """Return {unit_id: semantic_label} for every unit of target_jobs, trained on train_jobs only."""
    target = ctx.units_of(target_jobs)
    classes = ctx.classes
    if name in ("base_tfidf_e5", "base_e5", "lang_feature", "e5base", "tfidf_e5base") or name.startswith("tfidf_e5_C"):
        model, variant, c, size = {"base_tfidf_e5": ("tfidf_e5_lr", "context_struct", None, "small"),
                                   "base_e5": ("e5_lr", "context_struct", None, "small"),
                                   "lang_feature": ("tfidf_e5_lr", "context_struct_lang", None, "small"),
                                   "e5base": ("e5_lr", "context_struct", None, "base"),
                                   "tfidf_e5base": ("tfidf_e5_lr", "context_struct", None, "base")}.get(
            name, ("tfidf_e5_lr", "context_struct", float(name.split("_C")[1]) if "_C" in name else None, "small"))
        clf = ctx.fit(model, variant, train_jobs, c, size)
        return {e.unit_id: p["raw_label"] for e, p in zip(target, clf.predict(target, abstain_threshold=0.0))}
    if name == "per_language":
        pooled = ctx.first_pass(train_jobs)[0]
        out = {}
        for lang in ("de", "en"):
            is_de = lang == "de"  # the "en" model also serves unknown-language JDs
            lang_train = {j for j in train_jobs if (ctx.data["lang"][j] == "de") == is_de}
            ex = [e for e in target if (ctx.data["lang"][e.job_id] == "de") == is_de]
            if not ex:
                continue
            clf = ctx.fit(*BASE, lang_train) if len(lang_train) >= 8 else pooled
            out.update({e.unit_id: p["raw_label"] for e, p in zip(ex, clf.predict(ex, abstain_threshold=0.0))})
        return out
    if name == "route_de_to_e5":
        pooled = ctx.first_pass(train_jobs)[0]
        e5 = ctx.fit("e5_lr", "context_struct", train_jobs)
        out = {}
        for e, p in zip(target, pooled.predict(target, abstain_threshold=0.0)):
            out[e.unit_id] = p["raw_label"]
        de = [e for e in target if ctx.data["lang"][e.job_id] == "de"]
        if de:
            out.update({e.unit_id: p["raw_label"] for e, p in zip(de, e5.predict(de, abstain_threshold=0.0))})
        return out
    base, oof = ctx.first_pass(train_jobs)
    train_lab = ctx.labelled(train_jobs)
    if name == "qual_threshold_f2":
        q = classes.index("qualification")
        y = np.array([e.label == "qualification" for e in train_lab])
        p = np.array([oof[e.unit_id][q] for e in train_lab])
        best = (-1.0, 0.5)
        for t in np.arange(0.05, 0.91, 0.05):
            pred = p >= t
            tp, fp, fn = int((pred & y).sum()), int((pred & ~y).sum()), int((~pred & y).sum())
            f2 = 5 * tp / (5 * tp + 4 * fn + fp) if tp else 0.0
            if f2 > best[0]:
                best = (f2, float(round(t, 2)))
        t = best[1]
        probs = base.semantic_proba(target, classes)
        others = [i for i in range(len(classes)) if i != q]
        labels = [classes[q] if row[q] >= t else classes[others[int(np.argmax(row[others]))]] for row in probs]
        ctx.last_info = {"threshold": t, "inner_f2": round(best[0], 4)}
        return {e.unit_id: lab for e, lab in zip(target, labels)}
    # Stacking and CRF: second-pass models over sequences of first-pass probabilities.
    target_probs = {e.unit_id: row for e, row in zip(target, base.semantic_proba(target, classes))}
    if name == "stacking":
        X, y = [], []
        for j in sorted(train_jobs):
            seq = ctx.all_by_job[j]
            feats = neighbour_features(seq, np.vstack([oof[e.unit_id] for e in seq]))
            for e, f in zip(seq, feats):
                if e.label and e.label not in EXCLUDED_GOLD:
                    X.append(f)
                    y.append(e.label)
        clf = LogisticRegression(C=1.0, class_weight="balanced", max_iter=5000, random_state=ctx.config.seed).fit(np.vstack(X), y)
        out = {}
        for j in sorted(target_jobs):
            seq = ctx.all_by_job[j]
            feats = neighbour_features(seq, np.vstack([target_probs[e.unit_id] for e in seq]))
            out.update({e.unit_id: lab for e, lab in zip(seq, clf.predict(feats))})
        return out
    if name == "crf":
        import sklearn_crfsuite
        Xs, ys = [], []
        for j in sorted(train_jobs):
            seq = [e for e in ctx.all_by_job[j] if e.label and e.label not in EXCLUDED_GOLD]
            if seq:
                Xs.append(crf_features(seq, np.vstack([oof[e.unit_id] for e in seq]), classes))
                ys.append([e.label for e in seq])
        crf = sklearn_crfsuite.CRF(algorithm="lbfgs", c1=0.1, c2=0.1, max_iterations=200, all_possible_transitions=True)
        crf.fit(Xs, ys)
        out = {}
        for j in sorted(target_jobs):
            seq = ctx.all_by_job[j]
            pred = crf.predict_single(crf_features(seq, np.vstack([target_probs[e.unit_id] for e in seq]), classes))
            out.update({e.unit_id: lab for e, lab in zip(seq, pred)})
        return out
    raise ValueError(f"Unknown candidate {name}")


def finalize(ctx, train_jobs, target_jobs, semantic):
    """Shared strength source + eligibility overlay, identical for every candidate."""
    base = ctx.first_pass(train_jobs)[0]
    target = ctx.units_of(target_jobs)
    strength = {}
    if base.strength is not None:
        s = base.strength.scores(target)
        strength = {e.unit_id: str(base.strength.classes[int(np.argmax(row))]) for e, row in zip(target, s)}
    preds = {}
    for e in target:
        lab = semantic[e.unit_id]
        p = {"semantic_label": lab, "requirement_strength": ""}
        if lab == "qualification":
            st, src = rule_strength(e, ctx.data["rules"][e.unit_id]["models"].get(RULE_COLUMN))
            p["requirement_strength"] = strength.get(e.unit_id, "unspecified") if src == "cue_fallback" else st
        preds[e.unit_id] = p
    final, _ = eligibility_rules.apply(target, preds)
    return final


def score(units, gold, preds, jobs, name, dataset_ids):
    us = [u for u in units if u["job_id"] in jobs]
    gs = {k: v for k, v in gold.items() if k in {u["unit_id"] for u in us}}
    merged = [{"unit_id": u["unit_id"], "dataset_id": dataset_ids[u["unit_id"]], "models": {name: preds[u["unit_id"]]}} for u in us]
    return metrics_row(evaluate(us, gs, merged)["models"][name])


def run(args):
    config = ExperimentConfig(abstain_threshold=0.0)
    set_seeds(config.seed)
    t0 = time.perf_counter()
    data = prepare_data(args, config)
    encoder_for = encoder_factory(args, config)
    classes = sorted({e.label for e in data["train_pool"]})
    ctx = Context(data, config, encoder_for, classes)
    units, gold = data["units"], data["gold"]
    dataset_ids = {u["unit_id"]: u["dataset_id"] for u in units}
    train_jobs, val_jobs, lang = data["subset_jobs"]["T80"], data["val_jobs"], data["lang"]
    outer = job_folds(train_jobs, ctx.all_by_job, 5, config.seed)
    candidates = args.candidates.split(",")
    results = {}
    for name in candidates:
        times, cv_preds, info = {}, {}, []
        with timed(times, "cv_seconds"):
            for tr, va in outer:
                ctx.last_info = None
                cv_preds.update(finalize(ctx, tr, va, predict_candidate(name, ctx, tr, va)))
                if ctx.last_info:
                    info.append(ctx.last_info)
        ctx.last_info = None
        with timed(times, "final_fit_and_validation_seconds"):
            val_preds = finalize(ctx, train_jobs, val_jobs, predict_candidate(name, ctx, train_jobs, val_jobs))
        val_info = ctx.last_info
        cv = score(units, gold, cv_preds, train_jobs, name, dataset_ids)
        val = score(units, gold, val_preds, val_jobs, name, dataset_ids)
        by_lang = {}
        for lg in ("de", "en"):
            for split, jobs, preds in (("cv", train_jobs, cv_preds), ("validation", val_jobs, val_preds)):
                js = {j for j in jobs if (lang[j] == "de") == (lg == "de")}
                if js:
                    by_lang.setdefault(lg, {})[split] = {"jds": len(js), **quick_metrics(units, gold, preds, js)}
        results[name] = {"cv": cv, "validation": val, "by_language": by_lang, "timing": times,
                         "cv_interval_95": bootstrap(units, gold, cv_preds, train_jobs, n=500, seed=config.seed),
                         "validation_interval_95": bootstrap(units, gold, val_preds, val_jobs, n=500, seed=config.seed),
                         "inner_choices": {"cv_folds": info, "final": val_info}}
        print(f"{name:20} CV critR {cv['critical_mandatory_recall']:.3f} qF1 {cv['qualification_f1']:.3f} "
              f"leak {cv['nonqualification_leakage_rate']:.3f} | VAL critR {val['critical_mandatory_recall']:.3f} "
              f"qF1 {val['qualification_f1']:.3f} leak {val['nonqualification_leakage_rate']:.3f} | {times['cv_seconds']:.0f}s",
              flush=True)
    ranking = sorted(results, key=lambda n: (-(results[n]["cv"]["critical_mandatory_recall"] or 0),
                                             -(results[n]["cv"]["qualification_f1"] or 0)))
    return {"framework": FRAMEWORK_VERSION, "annotation_provenance": "ai_assisted_draft",
            "interpretation": "Agreement with AI-assisted draft labels. Selection by grouped CV on 80 training JDs; "
                              "validation (20 JDs) reported once per candidate, not used for selection.",
            "protocol": __doc__, "annotation_sha256": data["hashes"], "cv_folds": len(outer),
            "train_jds": len(train_jobs), "validation_jds": len(val_jobs),
            "train_language": dict(Counter(lang[j] for j in train_jobs)),
            "validation_language": dict(Counter(lang[j] for j in val_jobs)),
            "ranking_by_cv": ranking, "results": results,
            "encoders": {f"{k[0]}@{k[1][:8]}": {**e.facts, **e.stats} for k, e in encoder_for.encoders.items()},
            "peak_rss_mb": round(peak_rss_mb(), 1), "total_seconds": round(time.perf_counter() - t0, 1),
            "environment": environment()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--units-v1", default="annotation_blind/annotation_units.jsonl")
    ap.add_argument("--labels-v1", default="annotation_drafts/development_ai_draft.csv")
    ap.add_argument("--units-v2", default="expansion_blind/annotation_units.jsonl")
    ap.add_argument("--labels-v2", default="experiments/ml/annotations/expansion_70_ai_draft_v1.csv")
    ap.add_argument("--rules-v1", default="annotation_predictions/predictions.jsonl")
    ap.add_argument("--rules-v2", default="expansion_predictions/predictions.jsonl")
    ap.add_argument("--expansion-manifest", default="experiments/ml/expansion/expansion_manifest_v1.json")
    ap.add_argument("--frozen-manifest", default="frozen_v1171/manifest.json")
    ap.add_argument("--expected-sha-v1", default="add606f1397ee3cd2d0bc9cd31c00778e38d250b986cae5f57d3bed27cd69249")
    ap.add_argument("--expected-sha-v2", default="dd9d1eba963272ae70f2517e70bd201f5dc4efc98c073ed00055a61eae2ddbc0")
    ap.add_argument("--candidates", default=",".join(CANDIDATES))
    ap.add_argument("--cache", default=".ml_cache")
    ap.add_argument("--out", default="ml_optimise")
    ap.add_argument("--fake-encoder", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    report = run(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ranking_by_cv", "train_language", "validation_language",
                                             "peak_rss_mb", "total_seconds")}, indent=2))


if __name__ == "__main__":
    main()
