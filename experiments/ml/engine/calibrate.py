"""Review-flag calibration on training-only out-of-fold engine runs.

For each of the 5 grouped folds over the 80 training JDs (same folds as Phase 2), the frozen
Config C architecture is refit on the other folds and the COMPLETE engine (segmentation,
routing, logic, structure, V9.4 adapter, review policy) runs on the held-out fold's raw JDs.
The 20 development-validation JDs are scored once with the final bundle for reporting only.
The protected holdout is never read.

Only one value is calibrated: the low-confidence threshold. Rule (declared before results):
  among thresholds {0.3, 0.4, 0.5, 0.6, 0.7}, take the best number of OOF critical misses caught
  at warning-or-above severity; choose the LOWEST threshold (fewest flags) within 1 miss of that
  best. Critical-severity rules are not tuned.
"""
import argparse
import json
import time
from collections import Counter
from pathlib import Path

from experiments.ml.config import ExperimentConfig
from experiments.ml.engine import review, v94_adapter
from experiments.ml.engine.extract import Engine
from experiments.ml.engine.model import BUNDLE_VERSION, FROZEN, ROUTES, make_encoder
from experiments.ml.grouping import grouped_folds

GRID = (0.3, 0.4, 0.5, 0.6, 0.7)


def overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0))


def fold_engines(data, config, cache):
    from experiments.ml.final_compare import CLASSES
    from experiments.ml.models import UnitClassifier
    encoders = {size: make_encoder(size, cache, config) for size in ("small", "base")}
    reps = sorted({e.job_id: e for e in data["examples"] if e.job_id in data["train"]}.values(), key=lambda e: e.job_id)
    folds = [({reps[i].job_id for i in tr}, {reps[i].job_id for i in va}) for tr, va in grouped_folds(reps, 5, config.seed)]
    manifest = {"classes": list(CLASSES), "routing": {"de": "de", "en": "shared", "mixed": "shared", "unknown": "shared"},
                "bundle_version": BUNDLE_VERSION + "-oof", **FROZEN}
    for tr, va in folds:
        ex = [e for e in data["examples"] if e.job_id in tr and e.label in CLASSES]
        models = {route: UnitClassifier(m, v, config, encoders[size]).fit(ex) for route, (m, v, size) in ROUTES.items()}
        yield va, Engine(manifest, models)


def run_jd(engine, raw, job_id, contract):
    result = engine.extract(raw["Job description"], title=raw.get("Title", ""), job_id=job_id)
    adapted, error = None, None
    try:
        adapted = v94_adapter.adapt(raw, result, contract and contract["validate"], contract and contract["units"])
    except ValueError as e:
        error = e
    return result, adapted, error


def misses_and_coverage(job, result, adapted, units, gold, raw_jd):
    """Gold critical units the engine missed, with the scopes that touch each one."""
    out = []
    span = None
    if adapted is not None:
        from jd_extraction import clean
        span, _ = v94_adapter.aligner(raw_jd, clean(raw_jd))
    src = {u["id"]: u for u in (adapted["source_units"] if adapted else [])}
    for g in units:
        lab = gold[g["unit_id"]]
        if lab["critical"] != "yes":
            continue
        over = [u for u in result["units"] if overlap(g["start"], g["end"], u["start"], u["end"])]
        hit = [u for u in over if u["semantic_label"] == "qualification" and u["requirement_strength"] in ("mandatory", "mixed")
               and overlap(g["start"], g["end"], u["start"], u["end"]) >= 0.5 * (g["end"] - g["start"])]
        if hit:
            continue
        scopes = {f"unit:{u['index']}" for u in over}
        scopes |= {f"requirement:{r['requirement_id']}" for r in result["requirements"] if overlap(g["start"], g["end"], r["start"], r["end"])}
        if span:
            sp = span(g["start"], g["end"])
            if sp:
                scopes |= {f"source_unit:{i}" for i, u in src.items() if overlap(sp[0], sp[1], u["start"], u["end"])}
        out.append({"job_id": job, "unit_id": g["unit_id"], "scopes": sorted(scopes)})
    return out


def evaluate(records, threshold):
    jds, miss_rows = [], []
    reasons = Counter()
    for rec in records:
        a = review.assess(rec["result"], rec["adapted"], rec["error"], low_confidence=threshold)
        reasons.update((f["severity"], f["reason"]) for f in a["flags"])
        caught = {}
        for m in rec["misses"]:
            fl = [f for f in a["flags"] if f["scope"] in m["scopes"]]
            sev = min((f["severity"] for f in fl), key=review.RANK.get) if fl else None
            caught[m["unit_id"]] = (sev, sorted({f["reason"] for f in fl}))
        miss_rows += [{"job_id": rec["job_id"], "unit_id": k, "flag_severity": v[0], "flag_reasons": v[1], "jd_level": a["level"]}
                      for k, v in caught.items()]
        jds.append({"job_id": rec["job_id"], "level": a["level"], "misses": len(rec["misses"])})
    n = len(jds)
    with_miss = [j for j in jds if j["misses"]]
    return {"threshold": threshold, "jds": n,
            "blocking_rate": round(sum(j["level"] == "critical" for j in jds) / n, 3),
            "warning_or_above_rate": round(sum(j["level"] in ("critical", "warning") for j in jds) / n, 3),
            "warning_only_rate": round(sum(j["level"] == "warning" for j in jds) / n, 3),
            "level_distribution": dict(Counter(j["level"] for j in jds)),
            "critical_misses": len(miss_rows),
            "misses_flagged_critical": sum(m["flag_severity"] == "critical" for m in miss_rows),
            "misses_flagged_warning_or_above": sum(m["flag_severity"] in ("critical", "warning") for m in miss_rows),
            "misses_in_blocked_jds": sum(m["jd_level"] == "critical" for m in miss_rows),
            "false_reassurance_jds": {"jds_with_critical_misses": len(with_miss),
                                      "not_blocked": sum(j["level"] != "critical" for j in with_miss),
                                      "no_warning_or_block": sum(j["level"] not in ("critical", "warning") for j in with_miss)},
            "misses": miss_rows,
            "reason_distribution": {f"{s}:{r}": c for (s, r), c in reasons.most_common()}}


def main():
    from experiments.ml.engine.__main__ import _data_args
    from experiments.ml.final_compare import load
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    _data_args(ap)
    ap.add_argument("--frozen", default="frozen_v1171/all_extractions.jsonl")
    ap.add_argument("--model-dir", default="models/config_c")
    ap.add_argument("--cache", default=".ml_cache")
    ap.add_argument("--contract", help="path to requirement_engine.py (9.4.0) to validate with the real function")
    ap.add_argument("--out", default="review_calibration")
    a = ap.parse_args()
    t0 = time.perf_counter()
    config = ExperimentConfig(abstain_threshold=0.0)
    data = load(a, config)
    contract = v94_adapter.load_contract(a.contract) if a.contract else None
    if contract and contract["sha256"] != v94_adapter.CONTRACT_SHA256:
        raise ValueError("requirement_engine.py is not the pinned 9.4.0 contract")
    wanted = data["train"] | data["val"]
    raws = {}
    for line in Path(a.frozen).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["Job ID"] in wanted:  # development JDs only; holdout records are skipped unread
            raws[r["Job ID"]] = r
    by_job = {}
    for u in data["units"]:
        by_job.setdefault(u["job_id"], []).append(u)

    def collect(engine, jobs):
        recs = []
        for j in sorted(jobs):
            result, adapted, error = run_jd(engine, raws[j], j, contract)
            recs.append({"job_id": j, "result": result, "adapted": adapted, "error": error,
                         "misses": misses_and_coverage(j, result, adapted, by_job[j], data["gold"], raws[j]["Job description"])})
        return recs
    oof = []
    for k, (test_jobs, engine) in enumerate(fold_engines(data, config, a.cache)):
        oof += collect(engine, test_jobs)
        print(f"fold {k + 1}/5 ({time.perf_counter() - t0:.0f}s)", flush=True)
    grid = [evaluate(oof, t) for t in GRID]
    best = max(g["misses_flagged_warning_or_above"] for g in grid)
    chosen = min(g["threshold"] for g in grid if g["misses_flagged_warning_or_above"] >= best - 1)
    import pickle
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "oof_records.pkl").open("wb") as f:  # private artifact: contains JD text
        pickle.dump([{**r, "error": str(r["error"]) if r["error"] else None} for r in oof], f)
    val = collect(Engine.load(a.model_dir, a.cache), data["val"])
    report = {"policy": review.POLICY_VERSION, "protocol": __doc__, "provenance": "ai_assisted_draft labels; agreement, not accuracy",
              "contract_validator": "requirement_engine.validate (9.4.0)" if contract else "validate_like",
              "adapter_failures_oof": [{"job_id": r["job_id"], "error": str(r["error"])[:160]} for r in oof if r["error"]],
              "chosen_low_confidence_threshold": chosen, "oof_grid": grid,
              "oof_at_chosen": next(g for g in grid if g["threshold"] == chosen),
              "validation_at_chosen_report_only": evaluate(val, chosen),
              "seconds": round(time.perf_counter() - t0, 1)}
    (out / "review_calibration.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    keys = ("threshold", "blocking_rate", "warning_or_above_rate", "critical_misses", "misses_flagged_critical",
            "misses_flagged_warning_or_above", "false_reassurance_jds")
    for g in grid:
        print({k: g[k] for k in keys})
    print("chosen", chosen)
    print("validation", {k: report["validation_at_chosen_report_only"][k] for k in keys})


if __name__ == "__main__":
    main()
