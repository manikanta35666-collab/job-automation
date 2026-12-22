"""Frozen-engine manifest: code, schema, policy, dependency and model checksums.

  python -m experiments.ml.engine.freeze write  --out experiments/ml/engine/FROZEN_ENGINE.json   (code-level, committed)
  python -m experiments.ml.engine.freeze verify --manifest experiments/ml/engine/FROZEN_ENGINE.json [--model-dir models/config_c]

`verify` fails if any frozen code file, version constant or pin differs. With --model-dir it
also records the bundle's file hashes (the bundle is a private CI artifact, so its hashes are
reported per run in frozen_engine_run.json rather than committed).
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CODE = ["jd_extraction.py", "export_annotations.py", "evaluate_extraction.py",
        "experiments/ml/config.py", "experiments/ml/data.py", "experiments/ml/models.py", "experiments/ml/embeddings.py",
        "experiments/ml/grouping.py", "experiments/ml/strength_rules.py", "experiments/ml/eligibility_rules.py",
        "experiments/ml/segmentation_v3.py", "experiments/ml/expansion/select_expansion.py", "experiments/ml/final_compare.py",
        "experiments/ml/engine/segment.py", "experiments/ml/engine/model.py", "experiments/ml/engine/extract.py",
        "experiments/ml/engine/logic.py", "experiments/ml/engine/structure.py", "experiments/ml/engine/v94_adapter.py",
        "experiments/ml/engine/review.py", "experiments/ml/engine/shadow.py", "experiments/ml/engine/__main__.py",
        "experiments/ml/engine/restore_contract.py", "experiments/ml/engine/archive.py",
        "experiments/ml/requirements-ml.txt", "experiments/ml/requirements-minilm.txt"]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def constants():
    from experiments.ml.config import E5_BASE_MODEL, E5_BASE_REVISION, E5_MODEL, E5_PREFIX, E5_REVISION
    from experiments.ml.engine import extract, model, review, segment, structure, v94_adapter
    return {"engine_version": extract.ENGINE_VERSION, "segmenter": segment.SEGMENTER_VERSION,
            "requirements_schema": structure.SCHEMA_VERSION, "bundle_version": model.BUNDLE_VERSION,
            "adapter": v94_adapter.ADAPTER_VERSION, "v94_contract": v94_adapter.CONTRACT_VERSION,
            "v94_contract_sha256": v94_adapter.CONTRACT_SHA256, "review_policy": review.POLICY_VERSION,
            "review_low_confidence": review.LOW_CONFIDENCE, "routing": {"de": "e5_lr / E5-base", "other": "tfidf_e5_lr / E5-small"},
            "encoders": {"small": {"model": E5_MODEL, "revision": E5_REVISION, "prefix": E5_PREFIX},
                         "base": {"model": E5_BASE_MODEL, "revision": E5_BASE_REVISION, "prefix": E5_PREFIX}},
            "dataset": model.FROZEN}


def build():
    return {"frozen": "jd-engine-v1 extraction architecture", "provenance": "trained on ai_assisted_draft labels (jd-units-v5)",
            "constants": constants(), "code_sha256": {p: sha(ROOT / p) for p in CODE},
            "python": sys.version.split()[0]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("write", "verify"))
    ap.add_argument("--out", default="experiments/ml/engine/FROZEN_ENGINE.json")
    ap.add_argument("--manifest", default="experiments/ml/engine/FROZEN_ENGINE.json")
    ap.add_argument("--model-dir")
    ap.add_argument("--run-out", default="frozen_engine_run.json")
    a = ap.parse_args()
    current = build()
    if a.command == "write":
        current.pop("python")
        # The trained bundle is not retrained when only integration code changes. Record the canonical
        # archived bundle; model-affecting code (segmentation, models, logic, structure) is unchanged since it.
        current["canonical_model_bundle"] = {
            "workflow_run": "47507679020", "artifact_id": "15927133838", "built_from_commit": "088438e34590efbef7855006ca320e92c3fd5a65",
            "files_sha256": {"shared.joblib": "c5d1fb20149ad2f1fd23104e7d74f7f8622aba47fc360b8f50b31723f7b9ff2e",
                             "de.joblib": "9bcb2fb1ccc5c8fa05d4a16d2a5f879ec030d25fa3fed9e766457ef4f44cfca8",
                             "manifest.json": "8d5b6bd035c063da14e66dc38aca1047fd38c6f05a2c871b7878760fe0fec18f"},
            "archive_checksums_sha256": "9caece0978978353db2b1848be7697773b33559f8eb1e7448f9b405094452196",
            "durable_storage": "pending approval: My Drive/Job_Automation/V11_Deployment/Local_Evaluation/V11.7_Config_C"}
        Path(a.out).write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {a.out}")
        return
    frozen = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
    diffs = [p for p, h in frozen["code_sha256"].items() if current["code_sha256"].get(p) != h]
    if frozen["constants"] != current["constants"]:
        diffs.append("constants")
    run = {"verified_against": a.manifest, "manifest_sha256": sha(a.manifest), "differences": diffs, "python": current["python"]}
    if a.model_dir:
        bundle = json.loads((Path(a.model_dir) / "manifest.json").read_text(encoding="utf-8"))
        run["model_bundle"] = {"manifest_sha256": sha(Path(a.model_dir) / "manifest.json"), "files": bundle["files"],
                               "dataset_id": bundle["dataset_id"], "sklearn": bundle["sklearn"]}
    Path(a.run_out).write_text(json.dumps(run, indent=2), encoding="utf-8")
    print(json.dumps(run, indent=2))
    if diffs:
        raise SystemExit(f"Frozen engine differs: {diffs}")


if __name__ == "__main__":
    main()
