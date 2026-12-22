"""Blind annotation batches for the 70 expansion JDs (segmentation schema v2).

Segmentation v2 = release export_annotations.canonical_units with one fix: an
abbreviation (e.g., etc., z.B.) only suppresses a split when the boundary has no
line break, so "etc.\nBenefits:" is no longer fused into one unit. Unit IDs carry
the schema name, so v2 IDs can never collide with v1 IDs; the existing 30 JDs keep
their v1 units, and migration_v1_to_v2.json lists which of their units v2 would change.

Outputs (blind):   expansion_blind/  batch_NN_annotations.csv, batch_NN_jds.md,
                   batch_NN_jds.jsonl, annotation_units.jsonl, annotation_manifest.json,
                   annotation_guidelines.md, migration_v1_to_v2.json
Outputs (separate): expansion_predictions/predictions.jsonl  (parser projections; never ground truth)
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from export_annotations import ABBREV, BOUNDARY, canonical_units as canonical_units_v1, project, safe_cell
from experiments.ml.data import is_heading_like
from jd_extraction import extract

SCHEMA = "annotation-units-v2"
FIELDS = ("dataset_id", "unit_id", "job_id", "batch", "company", "title", "stratum", "start", "end", "heading_hint",
          "previous_unit", "text", "next_unit", "semantic_label", "requirement_strength", "critical", "notes")


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_units_v2(text):
    start = 0

    def trim(a, b):
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        return a, b
    for m in BOUNDARY.finditer(text):
        # v2 fix: never let an abbreviation swallow a line break.
        if "\n" not in m.group() and text[m.start() - 1:m.start()] == "." and ABBREV.search(text[start:m.start()]):
            continue
        a, b = trim(start, m.start())
        if a < b:
            yield a, b
        start = m.end()
    a, b = trim(start, len(text))
    if a < b:
        yield a, b


def lossless(text, spans):
    return "".join(c for c in text if not c.isspace()) == "".join(c for a, b in spans for c in text[a:b] if not c.isspace())


def safe_project(row, parsed):
    try:
        return project(row, parsed)
    except ValueError as exc:  # token straddling two parser kinds: abstain on this unit only
        return {"semantic_label": "unknown", "requirement_strength": "", "error": str(exc)}


def write_batch_csv(path, rows):
    import csv
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: safe_cell(r.get(k, "")) for k in FIELDS})


def jd_markdown(rec, meta, n_units):
    parts = [f"## {meta['company']} — {meta['title']}",
             f"job_id `{meta['job_id']}` · source {rec['Source']} · location {rec['Location']} · "
             f"stratum {meta['features']['stratum']} · language {meta['features']['language']} · units {n_units}",
             f"URL: {rec['URL']}", "", "```text", rec["extraction"]["normalized_text"], "```", ""]
    return "\n".join(parts)


def migration_report(frozen_dir):
    """Which v1 units of the existing 30 development JDs would change under v2 (IDs are not changed)."""
    frozen_dir = Path(frozen_dir)
    manifest = json.loads((frozen_dir / "manifest.json").read_text(encoding="utf-8"))
    recs = {json.loads(l)["Job ID"]: json.loads(l) for l in (frozen_dir / "all_extractions.jsonl").read_text(encoding="utf-8").splitlines()}
    changed = []
    for x in manifest["selected"]:
        if x["split"] != "development":
            continue
        ex = recs[x["job_id"]]["extraction"]
        text = ex["normalized_text"]
        v1, v2 = list(canonical_units_v1(text)), list(canonical_units_v2(text))
        for a, b in sorted(set(v1) - set(v2)):
            changed.append({"job_id": x["job_id"], "v1_unit_id": digest(f"annotation-units-v1|{x['job_id']}|{ex['normalized_sha256']}|{a}|{b}"),
                            "start": a, "end": b, "v2_pieces": [[c, d] for c, d in v2 if a <= c and d <= b]})
    return {"from": "annotation-units-v1", "to": SCHEMA, "v1_units_that_v2_would_split": len(changed),
            "jobs_affected": len({c["job_id"] for c in changed}), "units": changed,
            "policy": "Existing v1 IDs and labels are unchanged. Re-segmenting the 30 JDs needs an explicit label migration."}


def export(expansion_dir, frozen_dir, blind_dir, pred_dir):
    expansion_dir, blind, pred = Path(expansion_dir), Path(blind_dir), Path(pred_dir)
    blind.mkdir(parents=True, exist_ok=True)
    pred.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((expansion_dir / "expansion_manifest.json").read_text(encoding="utf-8"))
    recs = {json.loads(l)["Job ID"]: json.loads(l) for l in (expansion_dir / "selected.jsonl").read_text(encoding="utf-8").splitlines()}
    jobs = manifest["jobs"]
    if len(jobs) != len(recs) or {j["job_id"] for j in jobs} != set(recs):
        raise ValueError("selected.jsonl does not match the expansion manifest")
    units, predictions, md, jds_jsonl = [], [], {}, {}
    for meta in jobs:
        rec = recs[meta["job_id"]]
        ex = rec["extraction"]
        text = ex["normalized_text"]
        if digest(text) != ex["normalized_sha256"] or digest(rec["Job description"]) != rec["raw_sha256"]:
            raise ValueError(f"Text hash mismatch for {meta['job_id']}")
        spans = list(canonical_units_v2(text))
        if not spans or not lossless(text, spans):
            raise ValueError(f"Segmentation lost characters for {meta['job_id']}")
        current = extract(rec["Job description"])
        quotes, heading = [text[a:b] for a, b in spans], ""
        for i, (a, b) in enumerate(spans):
            uid = digest(f"{SCHEMA}|{meta['job_id']}|{ex['normalized_sha256']}|{a}|{b}")
            row = {"unit_id": uid, "job_id": meta["job_id"], "batch": meta["batch"], "company": meta["company"],
                   "title": meta["title"], "stratum": meta["features"]["stratum"], "start": a, "end": b,
                   "heading_hint": heading, "text": quotes[i],
                   "previous_unit": quotes[i - 1] if i else "", "next_unit": quotes[i + 1] if i + 1 < len(quotes) else ""}
            units.append(row)
            models = {"rules_v1": safe_project(row, ex)}
            # rules_v1_1 is re-run on the raw JD; spans only map if its normalisation is unchanged.
            models["rules_v1_1"] = safe_project(row, current) if current["normalized_text"] == text else \
                {"semantic_label": "unknown", "requirement_strength": "", "error": "normalisation changed"}
            predictions.append({"unit_id": uid, "models": models})
            if is_heading_like(quotes[i]):
                heading = quotes[i].strip()
        md.setdefault(meta["batch"], []).append(jd_markdown(rec, meta, len(spans)))
        jds_jsonl.setdefault(meta["batch"], []).append({
            "job_id": meta["job_id"], "company": meta["company"], "title": meta["title"], "location": rec["Location"],
            "source": rec["Source"], "url": rec["URL"], "stratum": meta["features"]["stratum"],
            "language": meta["features"]["language"], "normalized_text": text, "raw_description": rec["Job description"]})
    dataset_id = digest(SCHEMA + "|" + manifest["snapshot_sha256"] + "|" + "|".join(u["unit_id"] for u in units))
    if len({u["unit_id"] for u in units}) != len(units):
        raise ValueError("Duplicate unit IDs")
    for u in units:
        u["dataset_id"] = dataset_id
    for p in predictions:
        p["dataset_id"] = dataset_id
    batch_counts = {}
    for batch in sorted(md):
        rows = [u for u in units if u["batch"] == batch]
        batch_counts[batch] = {"jds": len(md[batch]), "units": len(rows)}
        write_batch_csv(blind / f"{batch}_annotations.csv", rows)
        (blind / f"{batch}_jds.md").write_text(f"# {batch}: full JD text\n\n" + "\n".join(md[batch]), encoding="utf-8")
        (blind / f"{batch}_jds.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in jds_jsonl[batch]), encoding="utf-8")
    (blind / "annotation_units.jsonl").write_text("".join(json.dumps(u, ensure_ascii=False, sort_keys=True) + "\n" for u in units), encoding="utf-8")
    (pred / "predictions.jsonl").write_text("".join(json.dumps(p, sort_keys=True) + "\n" for p in predictions), encoding="utf-8")
    guidelines = Path("deployment/annotation_guidelines.md").read_text(encoding="utf-8")
    addendum = (
        "\n\n## Expansion batches (annotation-units-v2)\n"
        "Same labels, strength and critical rules as above. Each batch has an annotation CSV and the full JD text "
        "(`batch_NN_jds.md`) for context. Segmentation v2 no longer fuses a line break after an abbreviation. "
        "Record provenance with your returned file: `ai_assisted_draft` for AI annotators, `human_verified` only "
        "for human review. Open questions still being adjudicated on the pilot (office attendance as qualification "
        "vs other; critical flag for degree-or-equivalent and travel) apply here too: label what the text says and "
        "add a note on such units.\n")
    (blind / "annotation_guidelines.md").write_text(guidelines + addendum, encoding="utf-8")
    migration = migration_report(frozen_dir)
    (blind / "migration_v1_to_v2.json").write_text(json.dumps(migration, indent=2), encoding="utf-8")
    ann_manifest = {"schema": SCHEMA, "dataset_id": dataset_id, "snapshot_sha256": manifest["snapshot_sha256"],
                    "expansion_schema": manifest["schema"], "jobs": len(jobs), "units": len(units),
                    "batches": batch_counts, "holdout_annotated": 0, "gold_status": "unlabeled",
                    "label_columns": ["semantic_label", "requirement_strength", "critical", "notes"],
                    "offsets": "frozen normalized JD, Python Unicode character offsets, end exclusive",
                    "parser_predictions": "separate artifact; not ground truth",
                    "segmentation_change": "v2: abbreviation never suppresses a line-break boundary",
                    "v1_units_that_v2_would_split": migration["v1_units_that_v2_would_split"]}
    (blind / "annotation_manifest.json").write_text(json.dumps(ann_manifest, indent=2), encoding="utf-8")
    return ann_manifest, units, predictions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--expansion", default="expansion")
    ap.add_argument("--frozen", default="frozen_v1171")
    ap.add_argument("--blind", default="expansion_blind")
    ap.add_argument("--predictions", default="expansion_predictions")
    a = ap.parse_args()
    m, units, preds = export(a.expansion, a.frozen, a.blind, a.predictions)
    print(json.dumps(m, indent=2))
    print("parser projection labels (rules_v1_1):", dict(Counter(p["models"]["rules_v1_1"]["semantic_label"] for p in preds)))


if __name__ == "__main__":
    main()
