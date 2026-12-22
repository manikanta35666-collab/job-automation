"""Phase 2: final three-configuration comparison on the frozen jd-units-v5 dataset.

Configurations (nothing else is compared):
  A  shared      TF-IDF + E5-small for every JD.
  B  routed_s    English/other JDs -> TF-IDF + E5-small; German JDs -> E5-small.
  C  routed_b    English/other JDs -> TF-IDF + E5-small; German JDs -> E5-base.
Strength (learned head of the TF-IDF + E5-small model, parser projection first) and the
eligibility overlay are identical for all three, so only the German semantic route differs.

Protocol:
  * Selection uses grouped 5-fold CV over the 80 training JDs only (company/near-duplicate groups).
  * The class vocabulary is fixed in CLASSES; no labels outside training are consulted.
  * The 20 validation JDs are development validation: scored once per configuration, reported,
    never used for selection.

SELECTION RULE (declared before any v5 results were produced):
  1. Critical gate: CV critical-mandatory recall >= best CV critical-mandatory recall - 1.0 point.
  2. Quality gate: CV qualification F1 >= best F1 among gate-1 survivors - 1.0 point.
  3. Among survivors, the lowest CV comprehensive leakage wins; any configuration within
     0.5 point of that lowest leakage is treated as tied, and ties go to the cheaper
     configuration in the fixed order A < B < C (runtime/memory).
"""
import argparse
import csv
import json
import random
import time
from collections import Counter
from pathlib import Path

import numpy as np

from evaluate_extraction import evaluate
from experiments.ml import eligibility_rules
from experiments.ml.benchmark100 import encoder_factory, metrics_row
from experiments.ml.config import FRAMEWORK_VERSION, ExperimentConfig
from experiments.ml.data import build_examples
from experiments.ml.expansion.select_expansion import language
from experiments.ml.grouping import assign_groups, grouped_folds
from experiments.ml.models import UnitClassifier
from experiments.ml.runtime import environment, peak_rss_mb, set_seeds
from experiments.ml.strength_rules import RULE_COLUMN, rule_strength

CLASSES = ("benefits", "company", "compensation", "heading", "legal", "other", "process", "qualification", "responsibility")
CONFIGS = ("A_shared", "B_routed_e5small", "C_routed_e5base")
HISTORICAL = ("benefits", "legal", "process", "compensation")
V1_DATASET = "6f54cc74fe5af4944f8b08d0105136fabf0b80656aca6a8cc5dbb75ec1e84ec3"


def load(args, config):
    freeze = json.loads(Path(args.freeze).read_text(encoding="utf-8"))
    manifest = json.loads(Path(args.dataset_manifest).read_text(encoding="utf-8"))
    for k in ("dataset_id", "labels_sha256"):
        if manifest[k] != freeze[k]:
            raise ValueError(f"Dataset is not the frozen jd-units-v5 ({k})")
    units = [json.loads(l) for l in Path(args.units).read_text(encoding="utf-8").splitlines() if l.strip()]
    with open(args.labels, encoding="utf-8") as f:
        gold = {r["unit_id"]: r for r in csv.DictReader(f)}
    if set(gold) != {u["unit_id"] for u in units} or any(g["semantic_label"] not in CLASSES for g in gold.values()):
        raise ValueError("Labels/units mismatch or label outside the fixed vocabulary")
    examples = build_examples(units, gold)
    assign_groups(examples, config.duplicate_jaccard, config.group_by_company)
    exp = json.loads(Path(args.expansion_manifest).read_text(encoding="utf-8"))
    split = {j["job_id"]: j for j in exp["jobs"]}
    jobs = {u["job_id"] for u in units}
    val = {j for j in jobs if split.get(j, {}).get("split") == "validation"}
    train = {u["job_id"] for u in units if u["dataset_id"] == V1_DATASET} | {j for j in jobs if "T80" in split.get(j, {}).get("nested_subsets", [])}
    if len(val) != 20 or len(train) != 80 or train & val:
        raise ValueError("Split error")
    if {e.group for e in examples if e.job_id in val} & {e.group for e in examples if e.job_id in train}:
        raise ValueError("A group spans training and validation")
    lang = {j: language(" ".join(u["text"] for u in units if u["job_id"] == j)) for j in sorted(jobs)}
    for e in examples:
        e.extra["language"] = lang[e.job_id]
    rules = {}
    for p in (args.rules_v1, args.rules_v2):
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            rules[r["unit_id"]] = r["models"].get(RULE_COLUMN)
    return {"units": units, "gold": gold, "examples": examples, "train": train, "val": val, "lang": lang,
            "rules": rules, "freeze": freeze}


def fit(model, jobs, data, config, encoder_for, size, times, key):
    t0 = time.perf_counter()
    ex = [e for e in data["examples"] if e.job_id in jobs and e.label in CLASSES]
    clf = UnitClassifier(model, "context_struct", config, encoder_for(model, size)).fit(ex)
    times[key] = times.get(key, 0.0) + time.perf_counter() - t0
    return clf


def predict_all(train_jobs, target_jobs, data, config, encoder_for, times):
    """One fit per model; the three configurations are assembled from the same fits."""
    shared = fit("tfidf_e5_lr", train_jobs, data, config, encoder_for, "small", times, "fit_tfidf_e5_small")
    e5s = fit("e5_lr", train_jobs, data, config, encoder_for, "small", times, "fit_e5_small")
    e5b = fit("e5_lr", train_jobs, data, config, encoder_for, "base", times, "fit_e5_base")
    target = [e for e in data["examples"] if e.job_id in target_jobs]
    sem = {}
    for name, clf in (("shared", shared), ("e5s", e5s), ("e5b", e5b)):
        t0 = time.perf_counter()
        sem[name] = {e.unit_id: p["raw_label"] for e, p in zip(target, clf.predict(target, abstain_threshold=0.0))}
        times[f"predict_{name}"] = times.get(f"predict_{name}", 0.0) + time.perf_counter() - t0
    strength = {}
    if shared.strength is not None:
        for e, row in zip(target, shared.strength.scores(target)):
            strength[e.unit_id] = str(shared.strength.classes[int(np.argmax(row))])
    out = {}
    for cfg, de_src in (("A_shared", "shared"), ("B_routed_e5small", "e5s"), ("C_routed_e5base", "e5b")):
        preds = {}
        for e in target:
            lab = sem[de_src if data["lang"][e.job_id] == "de" else "shared"][e.unit_id]
            p = {"semantic_label": lab, "requirement_strength": ""}
            if lab == "qualification":
                st, src = rule_strength(e, data["rules"].get(e.unit_id))
                p["requirement_strength"] = strength.get(e.unit_id, "unspecified") if src == "cue_fallback" else st
            preds[e.unit_id] = p
        out[cfg], _ = eligibility_rules.apply(target, preds)
    return out


def score(data, preds, jobs):
    us = [u for u in data["units"] if u["job_id"] in jobs]
    ids = {u["unit_id"] for u in us}
    gold = {k: v for k, v in data["gold"].items() if k in ids}
    merged = [{"unit_id": u["unit_id"], "dataset_id": u["dataset_id"], "models": {"m": preds[u["unit_id"]]}} for u in us]
    m = evaluate(us, gold, merged)["models"]["m"]
    row = metrics_row(m)
    nonq = [k for k in ids if gold[k]["semantic_label"] != "qualification"]
    row["comprehensive_leakage_rate"] = sum(preds[k]["semantic_label"] == "qualification" for k in nonq) / len(nonq) if nonq else None
    row["historical_four_class_leakage_rate"] = row.pop("nonqualification_leakage_rate")
    row["leakage_by_gold_class"] = {c: sum(preds[k]["semantic_label"] == "qualification" for k in nonq if gold[k]["semantic_label"] == c)
                                    for c in CLASSES if c != "qualification"}
    return row


def critical_misses(data, preds, jobs):
    out = []
    for u in data["units"]:
        g = data["gold"][u["unit_id"]]
        if u["job_id"] in jobs and g["critical"] == "yes":
            p = preds[u["unit_id"]]
            if not (p["semantic_label"] == "qualification" and p["requirement_strength"] in ("mandatory", "mixed")):
                out.append({"unit_id": u["unit_id"], "job_id": u["job_id"], "language": data["lang"][u["job_id"]],
                            "predicted_label": p["semantic_label"], "predicted_strength": p["requirement_strength"],
                            "gold_strength": g["requirement_strength"]})
    return out


def per_jd(data, preds, jobs):
    rows = {}
    for j in sorted(jobs):
        ids = [u["unit_id"] for u in data["units"] if u["job_id"] == j]
        g = {k: data["gold"][k] for k in ids}
        tp = sum(g[k]["semantic_label"] == "qualification" and preds[k]["semantic_label"] == "qualification" for k in ids)
        fp = sum(g[k]["semantic_label"] != "qualification" and preds[k]["semantic_label"] == "qualification" for k in ids)
        fn = sum(g[k]["semantic_label"] == "qualification" and preds[k]["semantic_label"] != "qualification" for k in ids)
        crit = [k for k in ids if g[k]["critical"] == "yes"]
        rows[j] = {"qualification_f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
                   "false_positives": fp, "false_negatives": fn, "critical": len(crit),
                   "critical_missed": sum(not (preds[k]["semantic_label"] == "qualification" and preds[k]["requirement_strength"] in ("mandatory", "mixed")) for k in crit)}
    return rows


def paired(jd_a, jd_b, seed, n=2000):
    """Paired JD-level differences (b - a): mean, wins/losses, bootstrap 95% CI."""
    out = {}
    for metric in ("qualification_f1", "false_positives", "critical_missed"):
        d = [jd_b[j][metric] - jd_a[j][metric] for j in jd_a if jd_a[j][metric] is not None and jd_b[j][metric] is not None]
        if not d:
            continue
        rng = random.Random(seed)
        boots = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(n))
        out[metric] = {"jds": len(d), "mean_difference": round(sum(d) / len(d), 4), "better": sum(x > 0 for x in d) if metric == "qualification_f1" else sum(x < 0 for x in d),
                       "worse": sum(x < 0 for x in d) if metric == "qualification_f1" else sum(x > 0 for x in d),
                       "ci95": [round(boots[int(0.025 * n)], 4), round(boots[int(0.975 * n) - 1], 4)]}
    return out


def select(cv):
    """Apply the predeclared rule to CV metrics. Returns (winner, trace)."""
    trace = {}
    best_crit = max(cv[c]["critical_mandatory_recall"] for c in CONFIGS)
    gate1 = [c for c in CONFIGS if cv[c]["critical_mandatory_recall"] >= best_crit - 0.01]
    best_f1 = max(cv[c]["qualification_f1"] for c in gate1)
    gate2 = [c for c in gate1 if cv[c]["qualification_f1"] >= best_f1 - 0.01]
    low = min(cv[c]["comprehensive_leakage_rate"] for c in gate2)
    tied = [c for c in gate2 if cv[c]["comprehensive_leakage_rate"] <= low + 0.005]
    winner = sorted(tied, key=CONFIGS.index)[0]
    trace.update(critical_gate=gate1, quality_gate=gate2, leakage_tied=tied, winner=winner)
    return winner, trace


def run(args):
    config = ExperimentConfig(abstain_threshold=0.0)
    set_seeds(config.seed)
    t0 = time.perf_counter()
    data = load(args, config)
    encoder_for = encoder_factory(args, config)
    reps = sorted({e.job_id: e for e in data["examples"] if e.job_id in data["train"]}.values(), key=lambda e: e.job_id)
    folds = [({reps[i].job_id for i in tr}, {reps[i].job_id for i in va}) for tr, va in grouped_folds(reps, 5, config.seed)]
    times, oof, fold_of = {}, {c: {} for c in CONFIGS}, {}
    for k, (tr, va) in enumerate(folds):
        for j in va:
            fold_of[j] = k
        for c, p in predict_all(tr, va, data, config, encoder_for, times).items():
            oof[c].update(p)
        print(f"fold {k + 1}/5 done ({time.perf_counter() - t0:.0f}s)", flush=True)
    cv_times = dict(times)
    times.clear()
    val_preds = predict_all(data["train"], data["val"], data, config, encoder_for, times)
    report = {"framework": FRAMEWORK_VERSION, "dataset": {k: data["freeze"][k] for k in ("dataset_version", "dataset_id", "labels_sha256")},
              "annotation_provenance": "ai_assisted_draft", "human_verified": False, "protocol": __doc__,
              "classes": CLASSES, "train_jds": len(data["train"]), "validation_jds": len(data["val"]),
              "language": {"train": dict(Counter(data["lang"][j] for j in data["train"])),
                           "validation": dict(Counter(data["lang"][j] for j in data["val"]))},
              "cv": {}, "validation": {}, "per_language": {}, "critical_misses": {}, "paired_jd": {}}
    jd = {}
    for split, preds, jobs in (("cv", oof, data["train"]), ("validation", val_preds, data["val"])):
        for c in CONFIGS:
            report[split][c] = score(data, preds[c], jobs)
            report["critical_misses"].setdefault(split, {})[c] = critical_misses(data, preds[c], jobs)
            for lg in ("de", "en", "other"):
                js = {j for j in jobs if (data["lang"][j] if data["lang"][j] in ("de", "en") else "other") == lg}
                if js:
                    report["per_language"].setdefault(split, {}).setdefault(lg, {})[c] = {"jds": len(js), **score(data, preds[c], js)}
            jd[(split, c)] = per_jd(data, preds[c], jobs)
        report["paired_jd"][split] = {f"{b} vs {a}": paired(jd[(split, a)], jd[(split, b)], config.seed)
                                      for a, b in (("A_shared", "B_routed_e5small"), ("A_shared", "C_routed_e5base"), ("B_routed_e5small", "C_routed_e5base"))}
    winner, trace = select(report["cv"])
    report["selection"] = trace
    report["runtime_seconds"] = {"cv": {k: round(v, 1) for k, v in cv_times.items()},
                                 "final_fit_and_validation": {k: round(v, 1) for k, v in times.items()},
                                 "per_configuration_fit_cost": {"A_shared": ["fit_tfidf_e5_small"],
                                                                "B_routed_e5small": ["fit_tfidf_e5_small", "fit_e5_small"],
                                                                "C_routed_e5base": ["fit_tfidf_e5_small", "fit_e5_base"]},
                                 "total": round(time.perf_counter() - t0, 1)}
    report["encoders"] = {f"{k[0]}@{k[1][:8]}": {**e.facts, **e.stats} for k, e in encoder_for.encoders.items()}
    report["peak_rss_mb"] = round(peak_rss_mb(), 1)
    report["environment"] = environment()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (out / "folds.json").write_text(json.dumps({"folds": [{"train": sorted(tr), "test": sorted(va)} for tr, va in folds],
                                                "validation": sorted(data["val"])}, indent=1), encoding="utf-8")
    with (out / "oof_predictions.jsonl").open("w", encoding="utf-8") as f:
        for split, preds in (("cv", oof), ("validation", val_preds)):
            for uid in sorted(preds["A_shared"]):
                u = data["gold"][uid]
                f.write(json.dumps({"split": split, "unit_id": uid, "job_id": u["job_id"], "fold": fold_of.get(u["job_id"]),
                                    "language": data["lang"][u["job_id"]],
                                    "gold": {k: u[k] for k in ("semantic_label", "requirement_strength", "critical")},
                                    "predictions": {c: preds[c][uid] for c in CONFIGS}}) + "\n")
    (out / "per_jd.json").write_text(json.dumps({f"{s}|{c}": v for (s, c), v in jd.items()}, indent=1), encoding="utf-8")
    lines = ["# Phase 2 final comparison (jd-units-v5, AI-assisted draft labels)", "",
             "| Config | split | qual P | qual R | qual F1 | mandatory R | critical R | comprehensive leak | historical leak |", "|---|---|---|---|---|---|---|---|---|"]
    for split in ("cv", "validation"):
        for c in CONFIGS:
            r = report[split][c]
            lines.append(f"| {c} | {split} | {r['qualification_precision']:.3f} | {r['qualification_recall']:.3f} | {r['qualification_f1']:.3f} | "
                         f"{r['mandatory_recall']:.3f} | {r['critical_mandatory_recall']:.3f} | {r['comprehensive_leakage_rate']:.3f} | "
                         f"{r['historical_four_class_leakage_rate']:.3f} |")
    lines += ["", f"Selected by the predeclared rule: **{winner}** ({json.dumps(trace)})"]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--units", default="segmentation_v4/active_units_v5.jsonl")
    ap.add_argument("--labels", default="segmentation_v4/dataset_v5_labels.csv")
    ap.add_argument("--dataset-manifest", default="segmentation_v4/v5_manifest.json")
    ap.add_argument("--freeze", default="experiments/ml/annotations/v4/jd_units_v5_freeze.json")
    ap.add_argument("--expansion-manifest", default="experiments/ml/expansion/expansion_manifest_v1.json")
    ap.add_argument("--rules-v1", default="annotation_predictions/predictions.jsonl")
    ap.add_argument("--rules-v2", default="expansion_predictions/predictions.jsonl")
    ap.add_argument("--cache", default=".ml_cache")
    ap.add_argument("--out", default="ml_final_compare")
    ap.add_argument("--fake-encoder", action="store_true", help=argparse.SUPPRESS)
    run(ap.parse_args())


if __name__ == "__main__":
    main()
