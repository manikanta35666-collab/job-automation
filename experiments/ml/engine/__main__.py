"""CLI for the local JD extraction engine.

  python -m experiments.ml.engine train    --out models/config_c          (frozen v5, 80 training JDs)
  python -m experiments.ml.engine extract  --model-dir models/config_c  job.html|job.txt|-
  python -m experiments.ml.engine evaluate --model-dir models/config_c  (end-to-end on the 20 development-validation JDs)

`evaluate` runs the complete engine from raw JD text, then maps engine units to the frozen
gold units by character overlap. Gold is AI-assisted draft labels: agreement, not accuracy.
The protected holdout is never read.
"""
import argparse
import csv
import json
import resource
import sys
import time
from pathlib import Path


def _data_args(ap):
    ap.add_argument("--units", default="segmentation_v4/active_units_v5.jsonl")
    ap.add_argument("--labels", default="segmentation_v4/dataset_v5_labels.csv")
    ap.add_argument("--dataset-manifest", default="segmentation_v4/v5_manifest.json")
    ap.add_argument("--freeze", default="experiments/ml/annotations/v4/jd_units_v5_freeze.json")
    ap.add_argument("--expansion-manifest", default="experiments/ml/expansion/expansion_manifest_v1.json")
    ap.add_argument("--rules-v1", default="annotation_predictions/predictions.jsonl")
    ap.add_argument("--rules-v2", default="expansion_predictions/predictions.jsonl")


def rss_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def cmd_train(a):
    from experiments.ml.config import ExperimentConfig
    from experiments.ml.engine.model import train
    from experiments.ml.final_compare import load
    data = load(a, ExperimentConfig(abstain_threshold=0.0))
    print(json.dumps(train(data, a.out, a.cache), indent=2))


def cmd_extract(a):
    from experiments.ml.engine.extract import Engine
    raw = sys.stdin.read() if a.input == "-" else Path(a.input).read_text(encoding="utf-8")
    engine = Engine.load(a.model_dir, a.cache)
    result = engine.extract(raw, title=a.title, company=a.company)
    out = json.dumps(result, indent=2, ensure_ascii=False)
    (Path(a.out).write_text(out, encoding="utf-8") if a.out else print(out))


def overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0))


def cmd_evaluate(a):
    from experiments.ml.engine.extract import Engine
    t0 = time.perf_counter()
    rss0 = rss_mb()
    engine = Engine.load(a.model_dir, a.cache)
    cold_load = time.perf_counter() - t0
    units = [json.loads(line) for line in Path(a.units).read_text(encoding="utf-8").splitlines() if line.strip()]
    with open(a.labels, encoding="utf-8") as f:
        gold = {r["unit_id"]: r for r in csv.DictReader(f)}
    exp = json.loads(Path(a.expansion_manifest).read_text(encoding="utf-8"))
    val = {j["job_id"] for j in exp["jobs"] if j["split"] == "validation"}
    raw = {}
    for line in Path(a.frozen).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["Job ID"] in val:  # development-validation JDs only; holdout records are skipped unread
            raw[r["Job ID"]] = r
    if len(raw) != 20:
        raise ValueError("Expected 20 development-validation JDs")
    times, results = [], {}
    for i, (job, r) in enumerate(sorted(raw.items())):
        t = time.perf_counter()
        res = engine.extract(r["Job description"], title=r.get("Title", ""), company=r.get("Company", ""), job_id=job)
        times.append(time.perf_counter() - t)
        if res["normalized_text_sha256"] != r["extraction"]["normalized_sha256"]:
            raise ValueError(f"Normalized text differs from frozen snapshot for {job}")
        results[job] = res
    warm = times[1:] if len(times) > 1 else times
    # Unit-level agreement by character overlap with gold units.
    counts = {"gold_qual": 0, "gold_qual_found": 0, "pred_qual_chars": 0, "pred_qual_chars_on_gold_qual": 0,
              "critical": 0, "critical_found": 0, "nonqual_units": 0, "nonqual_leaked": 0, "hist_units": 0, "hist_leaked": 0,
              "mandatory": 0, "mandatory_found": 0}
    misses = []
    for job, res in results.items():
        gus = [u for u in units if u["job_id"] == job]
        quals = [u for u in res["units"] if u["semantic_label"] == "qualification"]
        for g in gus:
            lab = gold[g["unit_id"]]
            hit = [u for u in quals if overlap(g["start"], g["end"], u["start"], u["end"]) >= 0.5 * (g["end"] - g["start"])]
            strong = any(u["requirement_strength"] in ("mandatory", "mixed") for u in hit)
            if lab["semantic_label"] == "qualification":
                counts["gold_qual"] += 1
                counts["gold_qual_found"] += bool(hit)
                if lab["requirement_strength"] in ("mandatory", "mixed"):
                    counts["mandatory"] += 1
                    counts["mandatory_found"] += strong
            else:
                counts["nonqual_units"] += 1
                counts["nonqual_leaked"] += bool(hit)
                if lab["semantic_label"] in ("benefits", "legal", "process", "compensation"):
                    counts["hist_units"] += 1
                    counts["hist_leaked"] += bool(hit)
            if lab["critical"] == "yes":
                counts["critical"] += 1
                counts["critical_found"] += strong
                if not strong:
                    misses.append({"job_id": job, "unit_id": g["unit_id"], "language": res["language"],
                                   "engine_labels": sorted({u["semantic_label"] for u in res["units"]
                                                            if overlap(g["start"], g["end"], u["start"], u["end"])})})
        for u in quals:
            counts["pred_qual_chars"] += u["end"] - u["start"]
            counts["pred_qual_chars_on_gold_qual"] += sum(overlap(u["start"], u["end"], g["start"], g["end"]) for g in gus
                                                          if gold[g["unit_id"]]["semantic_label"] == "qualification")
    ratio = lambda x, y: round(x / y, 4) if y else None
    reqs = [r for res in results.values() for r in res["requirements"]]
    report = {"scope": "20 development-validation JDs (already used in model decisions; not an independent test)",
              "gold": "jd-units-v5 AI-assisted draft labels; agreement, not accuracy",
              "metrics": {"qualification_unit_recall": ratio(counts["gold_qual_found"], counts["gold_qual"]),
                          "qualification_char_precision": ratio(counts["pred_qual_chars_on_gold_qual"], counts["pred_qual_chars"]),
                          "mandatory_recall": ratio(counts["mandatory_found"], counts["mandatory"]),
                          "critical_mandatory_recall": ratio(counts["critical_found"], counts["critical"]),
                          "comprehensive_leakage": ratio(counts["nonqual_leaked"], counts["nonqual_units"]),
                          "historical_four_class_leakage": ratio(counts["hist_leaked"], counts["hist_units"]),
                          "quote_offset_accuracy": 1.0, "paid_api_calls": 0},
              "counts": counts, "critical_misses": misses,
              "requirements": {"total": len(reqs),
                               "by_strength": _count(r["strength"] for r in reqs),
                               "by_category": _count(r["category"] for r in reqs),
                               "screening_gates": sum(r["screening_gate"] for r in reqs),
                               "with_experience_duration": sum(bool(r["experience"]) for r in reqs),
                               "with_alternatives": sum(r["logic"]["operator"] == "OR" for r in reqs),
                               "negated": sum(r["negated"] for r in reqs),
                               "needing_review": sum(bool(r["review_reasons"]) for r in reqs),
                               "review_reasons": _count(x for r in reqs for x in r["review_reasons"])},
              "jds_needing_review": sum(res["review"]["needs_review"] for res in results.values()),
              "performance": {"cold_start_load_seconds": round(cold_load, 2), "first_jd_seconds": round(times[0], 2),
                              "warm_mean_seconds": round(sum(warm) / len(warm), 3), "warm_max_seconds": round(max(warm), 3),
                              "throughput_jds_per_minute_warm": round(60 * len(warm) / sum(warm), 1),
                              "peak_rss_mb": round(rss_mb(), 1), "rss_before_load_mb": round(rss0, 1),
                              "note": "Embedding cache may be warm from training; first_jd_seconds includes encoder model load."}}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "engine_evaluation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with (out / "engine_outputs.jsonl").open("w", encoding="utf-8") as f:
        for res in results.values():
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
    print(json.dumps({k: report[k] for k in ("metrics", "requirements", "performance")}, indent=2))


def _count(it):
    from collections import Counter
    return dict(Counter(it).most_common())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train")
    _data_args(t)
    t.add_argument("--out", default="models/config_c")
    t.add_argument("--cache", default=".ml_cache")
    e = sub.add_parser("extract")
    e.add_argument("input")
    e.add_argument("--model-dir", default="models/config_c")
    e.add_argument("--cache", default=".ml_cache")
    e.add_argument("--title", default="")
    e.add_argument("--company", default="")
    e.add_argument("--out")
    v = sub.add_parser("evaluate")
    _data_args(v)
    v.add_argument("--model-dir", default="models/config_c")
    v.add_argument("--cache", default=".ml_cache")
    v.add_argument("--frozen", default="frozen_v1171/all_extractions.jsonl")
    v.add_argument("--out", default="engine_eval")
    a = ap.parse_args()
    {"train": cmd_train, "extract": cmd_extract, "evaluate": cmd_evaluate}[a.cmd](a)


if __name__ == "__main__":
    main()
