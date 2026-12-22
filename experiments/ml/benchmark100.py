"""100-JD benchmark: learning curves T30/T50/T80 on the fixed 20-JD development validation set.

Data: the original 30 development JDs (units v1) and the 70 expansion JDs (units v2),
each validated separately against its own dataset_id, then joined by job ID with
the committed expansion manifest. Training never uses the 20 validation JDs; the
original 20 holdout JDs are never loaded. mixed_content/unclear units are excluded
from training and scoring (reported), as in evaluate_extraction.

Every model is fitted on the training subset only (vectorisers, class weights,
calibration, hierarchical threshold via inner grouped splits) and evaluated on
validation with the unchanged release evaluator. Strength options (learned,
parser, parser-then-learned) and the eligibility-rule overlay are scored on the
same validation predictions.
"""
import argparse
import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

from evaluate_extraction import annotation_digest, evaluate, load_jsonl, read_label_csv, validate_labels
from experiments.ml import eligibility_rules
from experiments.ml.config import (E5_BASE_MODEL, E5_BASE_REVISION, E5_MODEL, E5_PREFIX, E5_REVISION, EXCLUDED_GOLD, FRAMEWORK_VERSION, MINILM_MODEL,
                                   MINILM_REVISION, ExperimentConfig)
from experiments.ml.data import build_examples
from experiments.ml.expansion.select_expansion import language
from experiments.ml.grouping import assign_groups
from experiments.ml.models import COMBINED_MODELS, UnitClassifier
from experiments.ml.requirement_types import breakdown
from experiments.ml.runtime import environment, peak_rss_mb, set_seeds, timed
from experiments.ml.strength_rules import RULE_COLUMN, rule_strength

MODELS = ("tfidf_lr", "tfidf_svm", "tfidf_cnb", "hier_tfidf_lr", "minilm_lr", "e5_lr", "tfidf_e5_lr")
SIZES = ("T30", "T50", "T80")
ABLATION_VARIANTS = ("text", "text_struct", "heading_struct")
KEY_METRICS = ("qualification_precision", "qualification_recall", "qualification_f1", "mandatory_precision",
               "mandatory_recall", "critical_mandatory_recall", "nonqualification_leakage_rate",
               "qualification_strength_conditional", "qualification_strength_exact",
               "macro_f1_common_rules_classes", "macro_f1_supported_classes")


def load_part(units_path, labels_path, expected_dataset):
    units = load_jsonl(units_path)
    ids = {u["dataset_id"] for u in units}
    if ids != {expected_dataset}:
        raise ValueError(f"{units_path}: dataset_id {ids} != {expected_dataset}")
    gold, coverage = validate_labels(units, read_label_csv(labels_path))
    if coverage["partial_jobs_excluded"] or coverage["unlabelled_jobs"]:
        raise ValueError(f"{labels_path}: incomplete JDs {coverage}")
    return units, gold, coverage


def check_membership(frozen_manifest, expansion_manifest, job_ids_v1, job_ids_v2):
    frozen = json.loads(Path(frozen_manifest).read_text(encoding="utf-8"))
    holdout = {i for x in frozen["selected"] if x["split"] == "holdout" for i in x["group_ids"]}
    dev = {x["job_id"] for x in frozen["selected"] if x["split"] == "development"}
    exp_jobs = {j["job_id"] for j in expansion_manifest["jobs"]}
    if job_ids_v1 != dev:
        raise ValueError("v1 units are not exactly the 30 frozen development JDs")
    if job_ids_v2 != exp_jobs:
        raise ValueError("v2 units are not exactly the 70 expansion JDs")
    if (job_ids_v1 | job_ids_v2) & holdout:
        raise ValueError("Holdout JD present")
    if expansion_manifest["snapshot_sha256"] != frozen["snapshot_sha256"]:
        raise ValueError("Expansion manifest snapshot mismatch")
    return {"development_v1": len(job_ids_v1), "expansion_v2": len(job_ids_v2), "holdout_overlap": 0}


def metrics_row(m):
    q, mand = m["qualification"], m["mandatory_including_mixed"]
    return {"qualification_precision": q["precision"], "qualification_recall": q["recall"], "qualification_f1": q["f1"],
            "mandatory_precision": mand["precision"], "mandatory_recall": mand["recall"],
            "critical_mandatory_recall": m["critical_mandatory_recall"],
            "nonqualification_leakage_rate": m["nonqualification_leakage_rate"],
            "qualification_strength_conditional": m["qualification_strength_conditional"],
            "qualification_strength_exact": m["qualification_strength_exact"],
            "macro_f1_common_rules_classes": m["macro_f1_common_rules_classes"],
            "macro_f1_supported_classes": m["macro_f1_supported_classes"],
            "abstentions": m["abstentions"], "critical_support": m["critical_support"]}


def quick_metrics(units, gold, preds, job_ids):
    """Qualification P/R/F1, critical recall and leakage on a subset of JDs (for bootstrap)."""
    tp = fp = fn = crit = crit_hit = leak_n = leak = 0
    for u in units:
        if u["job_id"] not in job_ids:
            continue
        g = gold.get(u["unit_id"])
        if not g or g["semantic_label"] in EXCLUDED_GOLD:
            continue
        p = preds[u["unit_id"]]
        gq, pq = g["semantic_label"] == "qualification", p["semantic_label"] == "qualification"
        tp += gq and pq
        fp += pq and not gq
        fn += gq and not pq
        if g["critical"] == "yes":
            crit += 1
            crit_hit += pq and p["requirement_strength"] in ("mandatory", "mixed")
        if g["semantic_label"] in ("benefits", "legal", "process", "compensation"):
            leak_n += 1
            leak += pq
    return {"qualification_precision": tp / (tp + fp) if tp + fp else None,
            "qualification_recall": tp / (tp + fn) if tp + fn else None,
            "qualification_f1": 2 * tp / (2 * tp + fp + fn) if tp else 0.0,
            "critical_mandatory_recall": crit_hit / crit if crit else None,
            "nonqualification_leakage_rate": leak / leak_n if leak_n else None}


def bootstrap(units, gold, preds, job_ids, n=1000, seed=0):
    """95% intervals by resampling validation JDs with replacement (group-level uncertainty)."""
    rng = random.Random(seed)
    jobs = sorted(job_ids)
    by_job = defaultdict(list)
    for u in units:
        if u["job_id"] in job_ids:
            by_job[u["job_id"]].append(u)
    draws = defaultdict(list)
    for _ in range(n):
        sample = [rng.choice(jobs) for _ in jobs]
        us = [dict(u, job_id=f"{u['job_id']}#{k}") for k, j in enumerate(sample) for u in by_job[j]]
        ids = {u["job_id"] for u in us}
        g = {u["unit_id"] + u["job_id"]: gold[u["unit_id"]] for u in us if u["unit_id"] in gold}
        p = {u["unit_id"] + u["job_id"]: preds[u["unit_id"]] for u in us}
        m = quick_metrics([dict(u, unit_id=u["unit_id"] + u["job_id"]) for u in us], g, p, ids)
        for k, v in m.items():
            if v is not None:
                draws[k].append(v)
    return {k: [round(sorted(v)[int(0.025 * len(v))], 4), round(sorted(v)[int(0.975 * len(v)) - 1], 4)]
            for k, v in draws.items()}


def strength_columns(name, val, preds, rules):
    """Learned strength (as predicted), parser strength, parser-then-learned; same semantic predictions."""
    cols = {name: preds}
    for suffix, fallback in (("+rule_strength", "cue_rules"), ("+parser_then_learned", "learned")):
        col = {}
        for e in val:
            p = dict(preds[e.unit_id])
            if p["semantic_label"] == "qualification":
                strength, source = rule_strength(e, rules[e.unit_id]["models"].get(RULE_COLUMN))
                if source == "cue_fallback" and fallback == "learned":
                    strength = p["requirement_strength"]
                p["requirement_strength"] = strength
            col[e.unit_id] = p
        cols[name + suffix] = col
    return cols


def prepare_data(args, config):
    """Load, validate and join both datasets; return everything the experiments need."""
    exp_manifest = json.loads(Path(args.expansion_manifest).read_text(encoding="utf-8"))
    ann_v1 = json.loads(Path(args.units_v1).with_name("annotation_manifest.json").read_text(encoding="utf-8"))
    ann_v2 = json.loads(Path(args.units_v2).with_name("annotation_manifest.json").read_text(encoding="utf-8"))
    u1, g1, c1 = load_part(args.units_v1, args.labels_v1, ann_v1["dataset_id"])
    u2, g2, c2 = load_part(args.units_v2, args.labels_v2, ann_v2["dataset_id"])
    hashes = {"v1_30_jds": annotation_digest(g1), "v2_70_jds": annotation_digest(g2)}
    for key, expected in (("v1_30_jds", args.expected_sha_v1), ("v2_70_jds", args.expected_sha_v2)):
        if expected and hashes[key] != expected:
            raise ValueError(f"Annotation hash mismatch for {key}: {hashes[key]}")
    membership = check_membership(args.frozen_manifest, exp_manifest, {u["job_id"] for u in u1}, {u["job_id"] for u in u2})
    units, gold = u1 + u2, {**g1, **g2}
    examples = build_examples(units, gold)
    assign_groups(examples, config.duplicate_jaccard, config.group_by_company)
    rules = {r["unit_id"]: r for path in (args.rules_v1, args.rules_v2) for r in load_jsonl(path)}
    if set(rules) != {u["unit_id"] for u in units}:
        raise ValueError("Rule predictions do not cover all units")
    split = {j["job_id"]: j for j in exp_manifest["jobs"]}
    val_jobs = {j for j, m in split.items() if m["split"] == "validation"}
    subset_jobs = {"T30": {u["job_id"] for u in u1}}
    subset_jobs["T50"] = subset_jobs["T30"] | {j for j, m in split.items() if "T50" in m["nested_subsets"]}
    subset_jobs["T80"] = subset_jobs["T30"] | {j for j, m in split.items() if "T80" in m["nested_subsets"]}
    if any(subset_jobs[s] & val_jobs for s in SIZES) or len(val_jobs) != 20:
        raise ValueError("Validation JDs leak into training")
    val_groups = {e.group for e in examples if e.job_id in val_jobs}
    train_groups = {e.group for e in examples if e.job_id in subset_jobs["T80"]}
    if val_groups & train_groups:
        raise ValueError("A company/near-duplicate group spans training and validation")
    lang = {}
    for job in sorted({u["job_id"] for u in units}):
        lang[job] = language(" ".join(u["text"] for u in units if u["job_id"] == job))
    for e in examples:
        e.extra["language"] = lang[e.job_id]
    train_pool = [e for e in examples if e.label and e.label not in EXCLUDED_GOLD]
    val = [e for e in examples if e.job_id in val_jobs]
    val_units = [u for u in units if u["job_id"] in val_jobs]
    val_gold = {k: v for k, v in gold.items() if k in {u["unit_id"] for u in val_units}}
    return {"units": units, "gold": gold, "examples": examples, "rules": rules, "hashes": hashes,
            "coverage": {"v1": c1, "v2": c2}, "membership": membership, "val_jobs": val_jobs,
            "subset_jobs": subset_jobs, "lang": lang, "train_pool": train_pool, "val": val,
            "val_units": val_units, "val_gold": val_gold}


def encoder_factory(args, config):
    encoders = {}

    def encoder_for(model, size="small"):
        from experiments.ml.embeddings import MiniLMEncoder
        if args.fake_encoder:  # tests only
            from experiments.ml.tests.synthetic import fake_encoder
            return MiniLMEncoder("fake", "test", Path(args.cache) / "embeddings", encode_fn=fake_encoder, prefix=size)
        if model == "minilm_lr":
            key = (MINILM_MODEL, MINILM_REVISION, "")
        elif size == "base":
            key = (E5_BASE_MODEL, E5_BASE_REVISION, E5_PREFIX)
        else:
            key = (E5_MODEL, E5_REVISION, E5_PREFIX)
        if key not in encoders:
            encoders[key] = MiniLMEncoder(key[0], key[1], Path(args.cache) / "embeddings", config.embed_batch_size,
                                          config.seed, prefix=key[2])
        return encoders[key]
    encoder_for.encoders = encoders
    return encoder_for


def run(args):
    config = ExperimentConfig(abstain_threshold=0.0)
    set_seeds(config.seed)
    t0 = time.perf_counter()
    d = prepare_data(args, config)
    units, gold, rules = d["units"], d["gold"], d["rules"]
    hashes, c1, c2, membership = d["hashes"], d["coverage"]["v1"], d["coverage"]["v2"], d["membership"]
    val_jobs, subset_jobs, lang = d["val_jobs"], d["subset_jobs"], d["lang"]
    train_pool, val, val_units, val_gold = d["train_pool"], d["val"], d["val_units"], d["val_gold"]
    encoder_for = encoder_factory(args, config)
    encoders = encoder_for.encoders

    columns, runs = {}, {}
    models = args.models.split(",")
    plan = [(m, "context_struct", s) for m in models for s in SIZES]
    plan += [("tfidf_lr", v, "T80") for v in ABLATION_VARIANTS if "tfidf_lr" in models]
    for model, variant, size in plan:
        train = [e for e in train_pool if e.job_id in subset_jobs[size]]
        enc = encoder_for(model) if model in ("minilm_lr", "e5_lr") + COMBINED_MODELS else None
        clf = UnitClassifier(model, variant, config, enc)
        times = {}
        with timed(times, "fit_seconds"):
            clf.fit(train)
        with timed(times, "predict_seconds"):
            preds = clf.predict(val)
        name = f"{model}__{variant}@{size}"
        base = {e.unit_id: {"semantic_label": p["semantic_label"],
                            "requirement_strength": p["requirement_strength"] if p["semantic_label"] == "qualification" else ""}
                for e, p in zip(val, preds)}
        for col, data in strength_columns(name, val, base, rules).items():
            columns[col] = data
        elig, hits = eligibility_rules.apply(val, columns[name + "+parser_then_learned"])
        columns[name + "+parser_then_learned+eligibility"] = elig
        runs[name] = {"model": model, "variant": variant, "train_subset": size,
                      "train_jds": len(subset_jobs[size]), "train_units": len(train), "timing": times,
                      "fit": clf.fit_report, "eligibility_rule_hits": len(hits)}
    for r in ("rules_v1", RULE_COLUMN):
        columns[r] = {e.unit_id: rules[e.unit_id]["models"][r] for e in val}
    merged = [{"unit_id": e.unit_id, "dataset_id": e.dataset_id, "models": {c: columns[c][e.unit_id] for c in columns}}
              for e in val]
    evaluation = evaluate(val_units, val_gold, merged)
    preds_by_col = {c: columns[c] for c in columns}
    table = {c: metrics_row(m) for c, m in evaluation["models"].items()}
    by_language = {}
    for lg in sorted({lang[j] for j in val_jobs}):
        jobs = {j for j in val_jobs if lang[j] == lg}
        us = [u for u in val_units if u["job_id"] in jobs]
        gs = {k: v for k, v in val_gold.items() if k in {u["unit_id"] for u in us}}
        ms = [r for r in merged if r["unit_id"] in {u["unit_id"] for u in us}]
        if gs:
            ev = evaluate(us, gs, ms)
            by_language[lg] = {"jds": len(jobs), "units": len(us),
                               "models": {c: metrics_row(m) for c, m in ev["models"].items()}}
    focus = [c for c in table if c.endswith("@T80+parser_then_learned") or c.endswith("@T80+parser_then_learned+eligibility")]
    focus += ["rules_v1", RULE_COLUMN]
    intervals = {c: bootstrap(val_units, val_gold, preds_by_col[c], val_jobs, seed=config.seed) for c in focus}
    jd_misses = defaultdict(dict)
    for c in focus:
        for u in val_units:
            g = val_gold.get(u["unit_id"])
            p = preds_by_col[c][u["unit_id"]]
            if g and g["critical"] == "yes" and not (p["semantic_label"] == "qualification"
                                                     and p["requirement_strength"] in ("mandatory", "mixed")):
                jd_misses[c][u["job_id"]] = jd_misses[c].get(u["job_id"], 0) + 1
    companies = {u["job_id"]: u.get("company", "") for u in units}
    report = {
        "framework": FRAMEWORK_VERSION, "annotation_provenance": "ai_assisted_draft",
        "interpretation": "Agreement with AI-assisted draft labels on the fixed development validation set; "
                          "NOT independent human accuracy, NOT the final holdout.",
        "annotation_sha256": hashes, "coverage": {"v1": c1, "v2": c2}, "membership": membership,
        "excluded_unresolved_units": {"total": sum(g["semantic_label"] in EXCLUDED_GOLD for g in gold.values()),
                                      "validation": sum(g["semantic_label"] in EXCLUDED_GOLD for g in val_gold.values())},
        "validation": {"jds": len(val_jobs), "units": len(val_units), "language": dict(Counter(lang[j] for j in val_jobs)),
                       "scored_units": evaluation["resolved_units"]},
        "training_subsets": {s: {"jds": len(subset_jobs[s]),
                                 "language": dict(Counter(lang[j] for j in subset_jobs[s]))} for s in SIZES},
        "models": runs, "metrics": table, "by_language": by_language, "bootstrap_95ci": intervals,
        "jd_level_critical_misses": {c: {"jds_with_miss": len(v), "per_jd": {f"{companies[j]} ({j[:8]})": n
                                                                             for j, n in sorted(v.items())}}
                                     for c, v in jd_misses.items()},
        "requirement_types": breakdown(val_units, val_gold, merged),
        "encoders": {f"{k[0]}@{k[1][:8]}": {**e.facts, **e.stats} for k, e in encoders.items()},
        "peak_rss_mb": round(peak_rss_mb(), 1), "total_seconds": round(time.perf_counter() - t0, 1),
        "environment": environment()}
    return report, evaluation, merged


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
    ap.add_argument("--models", default=",".join(MODELS))
    ap.add_argument("--cache", default=".ml_cache")
    ap.add_argument("--out", default="ml_benchmark100")
    ap.add_argument("--fake-encoder", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    report, evaluation, merged = run(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (out / "evaluation.json").write_text(json.dumps(evaluation, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "predictions.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in merged), encoding="utf-8")
    lines = ["| column | qP | qR | qF1 | mandR | critR | leak | strC | cmnF1 |", "|---|---|---|---|---|---|---|---|---|"]
    def pct(x):
        return "–" if x is None else f"{100 * x:.1f}"
    for c, m in sorted(report["metrics"].items(), key=lambda kv: -(kv[1]["critical_mandatory_recall"] or 0)):
        lines.append(f"| {c} | " + " | ".join(pct(m[k]) for k in ("qualification_precision", "qualification_recall",
                     "qualification_f1", "mandatory_recall", "critical_mandatory_recall", "nonqualification_leakage_rate",
                     "qualification_strength_conditional", "macro_f1_common_rules_classes")) + " |")
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("interpretation", "annotation_sha256", "validation", "training_subsets",
                                             "excluded_unresolved_units", "peak_rss_mb", "total_seconds")}, indent=2))


if __name__ == "__main__":
    main()
