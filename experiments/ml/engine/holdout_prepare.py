"""Prepare the protected 20-JD holdout for independent annotation (NOT evaluation).

Refuses to run unless:
  * the frozen-engine manifest verifies (code, constants, pins unchanged), and
  * --confirm-frozen <sha256 of FROZEN_ENGINE.json> is passed explicitly.
It never imports or runs the extraction engine, never writes predictions, and builds units
exactly like the development export (canonical units over the frozen normalized text), so
the engine's own segmentation cannot shape the gold units. See HOLDOUT_EVALUATION.md.
"""
import argparse
import hashlib
import json
import random
from pathlib import Path

from export_annotations import canonical_units, digest, safe_cell, structural_hint

SCHEMA = "annotation-units-holdout-v1"
BASE_SHA = "d93ae6d6f04ee8a2c8963fd903dc89f752e672c2eee194f08c0bfc92dc9a56ef"
POLICIES = {  # user-approved annotation policies (100jd-policy-approved-v1), verbatim
    "A": "explicit office attendance and explicit role location conditions: qualification/mandatory/yes; separate eligibility "
         "subtype downstream; flexibility alone remains benefits",
    "B": "degree or equivalent experience and nonquantified travel willingness/obligation and general technical comfort: noncritical "
         "unless another explicit gate exists; preserve mandatory/preferred/mixed strength; retain explicit language, domain, minimum "
         "experience, credential, quantified travel and explicit technical gates",
    "C": "invitation/application instructions: process; company mission/culture/info: company; formal equality, privacy, hiring "
         "accommodations, employing-entity notices: legal; standalone navigation: other",
}
INSTRUCTIONS = """# Blind holdout annotation: instructions for annotator {who}

You are one of two independent annotators. Do not look at any other annotator's labels or at any
model output. Label every row of `holdout_blind_{who}.csv`; do not edit unit_id, job_id, start, end or text.

- semantic_label: qualification, responsibility, benefits, company, legal, process, compensation, heading, other, mixed_content
- requirement_strength (qualification only): mandatory, preferred, mixed, unspecified
- critical (qualification only): yes / no. A screening gate the employer would reject on
- eligibility_type (optional): language, location, office_attendance, work_authorization, travel, education, years
- boundary_note (mixed_content only): the exact phrases where each new topic starts, verbatim from `text`
- notes: short reason for any non-obvious decision

Judge the employer's requirements only, never any candidate's suitability. Follow `annotation_guidelines.md`
and the approved policies in `policies.md`. When unsure, say so in notes instead of guessing.
"""
FIELDS = ["unit_id", "job_id", "company", "title", "start", "end", "heading_hint", "previous_unit", "text", "next_unit",
          "semantic_label", "requirement_strength", "critical", "eligibility_type", "boundary_note", "notes"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frozen-dir", default="frozen_v1171")
    ap.add_argument("--engine-manifest", default="experiments/ml/engine/FROZEN_ENGINE.json")
    ap.add_argument("--confirm-frozen", required=True, help="sha256 of the engine manifest being frozen for this evaluation")
    ap.add_argument("--out", default="holdout_annotation")
    a = ap.parse_args()
    man_sha = hashlib.sha256(Path(a.engine_manifest).read_bytes()).hexdigest()
    if a.confirm_frozen != man_sha:
        raise SystemExit("Engine manifest hash does not match --confirm-frozen; freeze first, then prepare the holdout.")
    from experiments.ml.engine.freeze import build
    frozen = json.loads(Path(a.engine_manifest).read_text(encoding="utf-8"))
    if frozen["code_sha256"] != build()["code_sha256"]:
        raise SystemExit("Working tree differs from the frozen engine manifest.")
    src = Path(a.frozen_dir)
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    if manifest["snapshot_sha256"] != BASE_SHA:
        raise SystemExit("Frozen snapshot hash mismatch")
    holdout = {x["job_id"]: x for x in manifest["selected"] if x["split"] == "holdout"}
    rows = [json.loads(line) for line in (src / "holdout.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 20 or {r["job_id"] for r in rows} != set(holdout):
        raise SystemExit("Holdout split mismatch")
    units = []
    for x in sorted(rows, key=lambda r: r["job_id"]):
        j = x["job"]
        text = j["extraction"]["normalized_text"]
        if digest(text) != j["extraction"]["normalized_sha256"]:
            raise SystemExit("Normalized source hash mismatch")
        spans = list(canonical_units(text))
        quotes = [text[s:e] for s, e in spans]
        hint = ""
        for i, (s, e) in enumerate(spans):
            units.append({"unit_id": digest(f"{SCHEMA}|{x['job_id']}|{j['extraction']['normalized_sha256']}|{s}|{e}"),
                          "job_id": x["job_id"], "company": j["Company"], "title": j["Title"], "start": s, "end": e,
                          "heading_hint": hint, "previous_unit": quotes[i - 1] if i else "", "text": quotes[i],
                          "next_unit": quotes[i + 1] if i + 1 < len(quotes) else ""})
            if structural_hint(quotes[i]):
                hint = quotes[i]
    dataset_id = digest(SCHEMA + "|" + BASE_SHA + "|" + "|".join(u["unit_id"] for u in units))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "holdout_units.jsonl").write_text("".join(json.dumps({**u, "dataset_id": dataset_id}, ensure_ascii=False) + "\n"
                                                     for u in units), encoding="utf-8")
    import csv
    for name in ("annotator_A", "annotator_B"):
        order = sorted({u["job_id"] for u in units})
        random.Random(f"{dataset_id}|{name}").shuffle(order)  # different JD order per annotator
        with (out / f"holdout_blind_{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            for job in order:
                for u in (u for u in units if u["job_id"] == job):
                    w.writerow({k: safe_cell(u.get(k, "")) for k in FIELDS})
    guide = Path(__file__).resolve().parents[3] / "deployment" / "annotation_guidelines.md"
    (out / "annotation_guidelines.md").write_text(guide.read_text(encoding="utf-8"), encoding="utf-8")
    (out / "policies.md").write_text("# Approved annotation policies (100jd-policy-approved-v1)\n\n" +
                                     "".join(f"- **{k}:** {v}\n" for k, v in POLICIES.items()), encoding="utf-8")
    for who in ("annotator_A", "annotator_B"):
        (out / f"INSTRUCTIONS_{who}.md").write_text(INSTRUCTIONS.format(who=who), encoding="utf-8")
    info = {"schema": SCHEMA, "dataset_id": dataset_id, "snapshot_sha256": BASE_SHA, "jobs": 20, "units": len(units),
            "engine_manifest_sha256": man_sha, "engine_run_on_holdout": False, "predictions_written": False,
            "label_status": "unlabeled; two blind annotators + human adjudication required (HOLDOUT_EVALUATION.md)"}
    (out / "holdout_annotation_manifest.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
