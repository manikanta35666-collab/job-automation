"""Grouped cross-validated comparison of ML unit classifiers against the rule parser.

Usage (repository root):

  python -m experiments.ml.run \
      --units annotation_blind/annotation_units.jsonl \
      --annotation-manifest annotation_blind/annotation_manifest.json \
      --frozen-manifest frozen_v1171/manifest.json \
      --labels annotation_drafts/development_ai_draft.csv \
      --provenance ai_assisted_draft \
      --expected-annotation-sha256 <hash from draft_manifest.json> \
      --rules-predictions annotation_predictions/predictions.jsonl \
      --out ml_results

Provenance is declared, never inferred. Anything except --provenance synthetic
requires both manifests and fails closed when development membership cannot be
verified. Writes predictions.jsonl (rules + ML columns, evaluator format),
evaluation.json (release/v11 evaluate_extraction output) and ml_report.json.
"""
import argparse
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

from evaluate_extraction import evaluate, load_jsonl
from experiments.ml.config import ABSTAIN, FRAMEWORK_VERSION, PROVENANCE, ExperimentConfig
from experiments.ml.data import load_dataset
from experiments.ml.grouping import assign_groups, grouped_folds
from experiments.ml.models import PROBABILISTIC, UnitClassifier
from experiments.ml.requirement_types import breakdown
from experiments.ml.runtime import environment, peak_rss_mb, set_seeds, timed
from experiments.ml.strength_rules import RULE_COLUMN, rule_strength

RISK_THRESHOLDS = (0.0, 0.3, 0.5, 0.7, 0.9)
INTERPRETATION = {
    "human_verified": "Human verification is user-declared, not inferred from IDs.",
    "ai_assisted_draft": "Agreement with AI-assisted draft labels, NOT independent human accuracy.",
    "unverified": "Unverified labels; no accuracy claim.",
    "synthetic": "Synthetic fixture: mechanics check only, NOT benchmark performance.",
}


class InsufficientData(ValueError):
    pass


def confidence_report(train, oof):
    """Risk-coverage computed separately per confidence type; types are never pooled.

    Only probability-type confidences get thresholds. Margins and degenerate
    single-class predictions are counted and reported, not mixed in.
    """
    by_type = defaultdict(list)
    for e, p in zip(train, oof):
        by_type[p["confidence_type"]].append((e, p))
    out = {}
    for ctype, items in sorted(by_type.items()):
        entry = {"units": len(items), "raw_accuracy": sum(p["raw_label"] == e.label for e, p in items) / len(items),
                 "abstentions": sum(p["abstained"] for _, p in items)}
        if ctype in PROBABILISTIC:
            rows = []
            for t in RISK_THRESHOLDS:
                covered = [(e, p) for e, p in items if p["confidence"] >= t]
                rows.append({"threshold": t, "coverage": len(covered) / len(items),
                             "accuracy": sum(p["raw_label"] == e.label for e, p in covered) / len(covered) if covered else None})
            entry["risk_coverage"] = rows
        else:
            entry["risk_coverage"] = "not applicable: confidence is not a probability"
        out[ctype] = entry
    return out


def cross_validate(train, config, model, variant, encoder=None):
    folds = grouped_folds(train, config.n_splits, config.seed)
    oof = [None] * len(train)
    fold_reports, times = [], {}
    for k, (tr, va) in enumerate(folds):
        tr_ex, va_ex = [train[i] for i in tr], [train[i] for i in va]
        if {e.group for e in tr_ex} & {e.group for e in va_ex}:
            raise AssertionError("Group leakage across folds")
        clf = UnitClassifier(model, variant, config, encoder)
        with timed(times, "fit_seconds"):
            clf.fit(tr_ex)
        with timed(times, "predict_seconds"):
            preds = clf.predict(va_ex)
        for i, p in zip(va, preds):
            oof[i] = p
        learnable = set(clf.fit_report["semantic"]["classes"])
        val_classes = Counter(e.label for e in va_ex)
        fold_reports.append({
            "fold": k, "train_units": len(tr), "validation_units": len(va),
            "train_groups": len({e.group for e in tr_ex}), "validation_groups": len({e.group for e in va_ex}),
            "fit": clf.fit_report,
            "validation_classes_unlearnable": {c: n for c, n in val_classes.items() if c not in learnable},
        })
    if any(p is None for p in oof):
        raise AssertionError("Missing out-of-fold prediction")
    times["predict_ms_per_unit"] = 1000 * times.get("predict_seconds", 0.0) / max(len(train), 1)
    return oof, fold_reports, times, len(folds)


def to_eval_prediction(p):
    label = p["semantic_label"]
    return {"semantic_label": label, "requirement_strength": p["requirement_strength"] if label == "qualification" else ""}


def validate_rule_predictions(rows, units, dataset_id):
    """Reject duplicate rows, foreign dataset IDs, coverage gaps and inconsistent model columns."""
    seen = {}
    for r in rows:
        uid = r.get("unit_id")
        if uid in seen:
            raise ValueError(f"Duplicate rule prediction row: {uid}")
        if r.get("dataset_id") != dataset_id:
            raise ValueError(f"Rule prediction dataset_id mismatch: {uid}")
        if not isinstance(r.get("models"), dict) or not r["models"]:
            raise ValueError(f"Rule prediction row without models: {uid}")
        seen[uid] = r
    if set(seen) != {u["unit_id"] for u in units}:
        raise ValueError("Rule predictions do not cover exactly the annotation units")
    columns = {tuple(sorted(r["models"])) for r in seen.values()}
    if len(columns) != 1:
        raise ValueError("Inconsistent rule model columns")
    return seen, list(columns.pop())


def run(dataset, config=None, encoder_factory=None, rules_predictions=None):
    config = config or ExperimentConfig()
    provenance = dataset["provenance"]
    set_seeds(config.seed)
    started = time.perf_counter()
    examples, train = dataset["examples"], dataset["train"]
    assign_groups(examples, config.duplicate_jaccard, config.group_by_company)
    train_groups = {e.group for e in train}
    if len(train_groups) < config.min_groups:
        raise InsufficientData(f"Only {len(train_groups)} independent labelled JD groups; need {config.min_groups}")
    report = {"framework": FRAMEWORK_VERSION, "annotation_provenance": provenance,
              "interpretation": INTERPRETATION[provenance], "annotation_sha256": dataset["annotation_sha256"],
              "dataset_id": dataset["dataset_id"], "membership_check": dataset["membership"],
              "config": config.as_dict(), "config_digest": config.digest(), "coverage": dataset["coverage"],
              "training_units": len(train), "training_groups": len(train_groups),
              "jobs_merged_into_shared_groups": len({e.job_id for e in train}) - len(train_groups),
              "class_support": dict(Counter(e.label for e in train)), "models": {}}
    rules, rule_columns = ({}, [])
    if rules_predictions is not None:
        rules, rule_columns = validate_rule_predictions(rules_predictions, dataset["units"], dataset["dataset_id"])
    columns = {}
    encoder = None
    for model in config.models:
        if model == "minilm_lr":
            if encoder_factory is None:
                report["models"][model] = {"skipped": "no encoder available (install requirements-minilm.txt)"}
                continue
            encoder = encoder or encoder_factory()
        for variant in config.input_variants:
            name = f"{model}__{variant}"
            if name in rule_columns:
                raise ValueError(f"ML column {name} collides with a rule prediction column")
            oof, folds, times, k = cross_validate(train, config, model, variant, encoder if model == "minilm_lr" else None)
            columns[name] = {e.unit_id: to_eval_prediction(p) for e, p in zip(train, oof)}
            report["models"][name] = {"folds_used": k, "timing": times, "fold_details": folds,
                                      "confidence_by_type": confidence_report(train, oof)}
            if config.hybrid_rule_strength:
                # Same out-of-fold semantic predictions; only the strength source changes.
                # +rule_strength: parser projection, else jd_extraction cue rules (pure rules).
                # +parser_then_learned: parser projection, else the learned strength head.
                for suffix, fallback in (("+rule_strength", "cue_rules"), ("+parser_then_learned", "learned")):
                    hybrid, sources = {}, Counter()
                    for e, p in zip(train, oof):
                        pred = to_eval_prediction(p)
                        if pred["semantic_label"] == "qualification":
                            rule_pred = rules[e.unit_id]["models"].get(RULE_COLUMN) if rules else None
                            strength, source = rule_strength(e, rule_pred)
                            if source == "cue_fallback" and fallback == "learned":
                                strength, source = pred["requirement_strength"], "learned_fallback"
                            pred["requirement_strength"] = strength
                            sources[source] += 1
                        hybrid[e.unit_id] = pred
                    columns[name + suffix] = hybrid
                    report["models"][name + suffix] = {
                        "semantic_from": name, "strength_from": f"{RULE_COLUMN} projection, else {fallback}",
                        "strength_sources": dict(sources)}
    if encoder is not None:
        report["minilm_encoder"] = {**encoder.facts, **encoder.stats}
    # Every unit gets a prediction. Units outside the scored gold (partial JDs,
    # unclear/mixed_content) get "unknown"; the evaluator never scores them.
    merged = []
    for e in examples:
        models = dict(rules[e.unit_id]["models"]) if rules else {}
        for name, col in columns.items():
            models[name] = col.get(e.unit_id, {"semantic_label": ABSTAIN, "requirement_strength": ""})
        merged.append({"unit_id": e.unit_id, "dataset_id": e.dataset_id, "models": models})
    evaluation = {"annotation_provenance": provenance, "annotation_sha256": dataset["annotation_sha256"],
                  "interpretation": INTERPRETATION[provenance], "coverage": dataset["coverage"],
                  **evaluate(dataset["units"], dataset["gold"], merged)}
    evaluation["requirement_types"] = breakdown(dataset["units"], dataset["gold"], merged)
    report["peak_rss_mb"] = round(peak_rss_mb(), 1)
    report["total_seconds"] = round(time.perf_counter() - started, 2)
    report["environment"] = environment()
    return merged, evaluation, report


def model_cache_dir(cache_root, dataset, config):
    import sklearn
    key = (f"{FRAMEWORK_VERSION}-{dataset['dataset_id'][:12]}-ann{dataset['annotation_sha256'][:12]}"
           f"-{config.digest()}-sk{sklearn.__version__}")
    return Path(cache_root) / "models" / key


def save_final_models(dataset, config, cache_root, encoder_factory=None):
    """Fit each model on ALL labelled units and store it in a versioned cache.

    The key includes the annotation hash, so corrected labels on the same
    dataset_id never reuse stale models. These models are for later shadow use
    only; their quality is what the out-of-fold run reports.
    """
    import joblib
    import sklearn
    root = model_cache_dir(cache_root, dataset, config)
    root.mkdir(parents=True, exist_ok=True)
    assign_groups(dataset["examples"], config.duplicate_jaccard, config.group_by_company)
    saved, encoder = [], None
    for model in config.models:
        if model == "minilm_lr":
            if encoder_factory is None:
                continue
            encoder = encoder or encoder_factory()
        for variant in config.input_variants:
            clf = UnitClassifier(model, variant, config, encoder if model == "minilm_lr" else None).fit(dataset["train"])
            clf.detach_encoder()  # recreated from the pinned config, never pickled
            path = root / f"{clf.name}.joblib"
            joblib.dump(clf, path)
            saved.append(str(path))
    (root / "manifest.json").write_text(json.dumps({
        "framework": FRAMEWORK_VERSION, "dataset_id": dataset["dataset_id"],
        "annotation_sha256": dataset["annotation_sha256"], "annotation_provenance": dataset["provenance"],
        "config": config.as_dict(), "sklearn": sklearn.__version__, "models": saved}, indent=2, default=list), encoding="utf-8")
    return saved


def summary(evaluation):
    keys = ("macro_f1_common_rules_classes", "macro_f1_supported_classes", "critical_mandatory_recall",
            "nonqualification_leakage_rate", "qualification_strength_conditional", "abstentions")
    out = {}
    for name, m in evaluation["models"].items():
        row = {k: m.get(k) for k in keys}
        q = m["qualification"]
        row["qualification_p_r_f1"] = (q["precision"], q["recall"], q["f1"])
        row["mandatory_recall"] = m["mandatory_including_mixed"]["recall"]
        types = evaluation.get("requirement_types", {}).get("models", {}).get(name, {})
        for key in ("ALL_ELIGIBILITY", "ALL_SKILL_EXPERIENCE"):
            if key in types:
                row[key.lower() + "_critical_recall"] = types[key]["critical_mandatory_recall"]
        out[name] = row
    return out


def main():
    d = ExperimentConfig()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--units", default="annotation_blind/annotation_units.jsonl")
    ap.add_argument("--annotation-manifest", default="annotation_blind/annotation_manifest.json")
    ap.add_argument("--frozen-manifest", default="frozen_v1171/manifest.json")
    ap.add_argument("--labels", nargs="+", required=True)
    ap.add_argument("--provenance", required=True, choices=PROVENANCE)
    ap.add_argument("--expected-annotation-sha256", help="fail unless the validated labels hash to this value")
    ap.add_argument("--rules-predictions", default="annotation_predictions/predictions.jsonl")
    ap.add_argument("--no-rules", action="store_true", help="run ML columns only")
    ap.add_argument("--models", default=",".join(d.models))
    ap.add_argument("--variants", default=",".join(d.input_variants))
    ap.add_argument("--abstain-threshold", type=float, default=d.abstain_threshold)
    ap.add_argument("--minilm-revision", default=d.minilm_revision)
    ap.add_argument("--cache", default=".ml_cache")
    ap.add_argument("--out", default="ml_results")
    ap.add_argument("--save-final", action="store_true", help="also fit on all labels and cache models")
    a = ap.parse_args()
    config = ExperimentConfig(models=tuple(a.models.split(",")), input_variants=tuple(a.variants.split(",")),
                              abstain_threshold=a.abstain_threshold, minilm_revision=a.minilm_revision)
    synthetic = a.provenance == "synthetic"
    manifests = {"frozen_manifest": a.frozen_manifest, "annotation_manifest": a.annotation_manifest}
    if synthetic:  # explicit test mode: manifests optional, checked only when present
        manifests = {k: v for k, v in manifests.items() if Path(v).exists()}
    dataset = load_dataset(a.units, a.labels, a.provenance, expected_annotation_sha256=a.expected_annotation_sha256,
                           **manifests)
    rules = None
    if not a.no_rules:
        if not Path(a.rules_predictions).exists():
            raise SystemExit(f"Rule predictions not found: {a.rules_predictions} (use --no-rules to skip)")
        rules = load_jsonl(a.rules_predictions)

    def encoder_factory():
        from experiments.ml.embeddings import MiniLMEncoder
        return MiniLMEncoder(config.minilm_model, config.minilm_revision, Path(a.cache) / "embeddings",
                             config.embed_batch_size, config.seed)

    merged, evaluation, report = run(dataset, config, encoder_factory, rules)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "predictions.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in merged), encoding="utf-8")
    (out / "evaluation.json").write_text(json.dumps(evaluation, indent=2, ensure_ascii=False), encoding="utf-8")
    if a.save_final:
        report["final_models"] = save_final_models(dataset, config, a.cache, encoder_factory)
    (out / "ml_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps({"annotation_provenance": report["annotation_provenance"], "interpretation": report["interpretation"],
                      "annotation_sha256": report["annotation_sha256"], "training_units": report["training_units"],
                      "training_groups": report["training_groups"], "summary": summary(evaluation)}, indent=2))


if __name__ == "__main__":
    main()
