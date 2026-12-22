"""Load annotation units and declared-provenance labels into model-ready examples.

Gold labels come only from evaluate_extraction.validate_labels, so the ML
framework uses exactly the same completeness and validation rules as the
rule-parser evaluation. Nothing here reads holdout data or parser predictions.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from evaluate_extraction import annotation_digest, load_jsonl, read_label_csv, validate_labels
from experiments.ml.config import EXCLUDED_GOLD, PROVENANCE

BULLET = re.compile(r"^\s*(?:[•▪●◦]|[-–]\s)")
CURRENCY = re.compile(r"(?:€|\$|£|\bEUR\b|\bUSD\b|\bGBP\b|\bsalary\b|\bcompensation\b|\bequity\b|\bgehalt\b)", re.I)
YEARS = re.compile(r"\b\d{1,2}\s*(?:\+|[-–]\s*\d{1,2})?\s*(?:years?|yrs?|jahre)\b", re.I)


@dataclass
class Example:
    unit_id: str
    dataset_id: str
    job_id: str
    company: str
    text: str
    heading: str
    previous: str
    next: str
    structure: dict
    label: str = ""          # gold semantic label ("" when unlabelled)
    strength: str = ""       # gold requirement strength for qualifications
    group: str = ""          # CV group, assigned by grouping.py
    extra: dict = field(default_factory=dict)


def is_heading_like(text):
    """Parser-independent heading guess, broader than export's structural_hint.

    Adds single-word uppercase headings (REQUIREMENTS) and short title-case lines
    without terminal punctuation (About You), which structural_hint misses (review M2).
    Uses only the unit's own text, so it cannot leak labels.
    """
    q = text.strip()
    words = q.split()
    if not 1 <= len(words) <= 8 or BULLET.match(q) or q.endswith((".", ";", ",")):
        return False
    if q.endswith((":", "?")):
        return True
    letters = [c for c in q if c.isalpha()]
    if letters and q.isupper() and len("".join(letters)) >= 4:
        return True
    titled = [w for w in words if w[:1].isupper()]
    return 2 <= len(words) <= 5 and len(titled) == len(words)


def structure_features(text, position, total):
    q = text.strip()
    words = q.split()
    letters = [c for c in q if c.isalpha()]
    return {
        "n_words": min(len(words), 60) / 60.0,
        "is_bullet": float(bool(BULLET.match(q))),
        "ends_colon": float(q.endswith(":")),
        "ends_question": float(q.endswith("?")),
        "upper_ratio": (sum(c.isupper() for c in letters) / len(letters)) if letters else 0.0,
        "has_digit": float(any(c.isdigit() for c in q)),
        "has_currency": float(bool(CURRENCY.search(q))),
        "has_years": float(bool(YEARS.search(q))),
        "heading_like": float(is_heading_like(q)),
        "relative_position": position / max(total - 1, 1),
    }


def read_label_rows(paths):
    """Read label CSVs with the evaluator's own reader (UTF-8, comma or semicolon)."""
    rows = []
    for path in paths:
        rows.extend(read_label_csv(path))
    return rows


def build_examples(units, gold):
    """Turn annotation units into examples. gold: unit_id -> label dict (may be empty)."""
    by_job = {}
    for u in units:
        by_job.setdefault(u["job_id"], []).append(u)
    examples = []
    for job_id, job_units in by_job.items():
        job_units.sort(key=lambda u: u["start"])
        heading = ""
        total = len(job_units)
        for i, u in enumerate(job_units):
            g = gold.get(u["unit_id"])
            label = g["semantic_label"] if g else ""
            # Prefer the nearest parser-independent heading above this unit; fall back to export hint.
            ex = Example(
                unit_id=u["unit_id"], dataset_id=u["dataset_id"], job_id=job_id,
                company=u.get("company", ""), text=u["text"],
                heading=heading or u.get("heading_hint", ""),
                previous=u.get("previous_unit", ""), next=u.get("next_unit", ""),
                structure=structure_features(u["text"], i, total),
                label=label,
                strength=g["requirement_strength"] if g and label == "qualification" else "",
            )
            examples.append(ex)
            if is_heading_like(u["text"]):
                heading = u["text"].strip()
    return examples


def check_benchmark_membership(units, dataset_id, frozen_manifest, annotation_manifest):
    """Fail closed unless every unit belongs to a frozen development JD.

    Checks: annotation manifest dataset_id and snapshot match the frozen
    manifest; no holdout was annotated; every unit's job_id is a development
    representative and none is in any holdout group.
    """
    for path in (frozen_manifest, annotation_manifest):
        if not path or not Path(path).exists():
            raise ValueError(f"Required manifest missing: {path}. Benchmark runs fail closed.")
    frozen = json.loads(Path(frozen_manifest).read_text(encoding="utf-8"))
    ann = json.loads(Path(annotation_manifest).read_text(encoding="utf-8"))
    if ann.get("dataset_id") != dataset_id:
        raise ValueError("Annotation manifest dataset_id does not match the units")
    if not frozen.get("snapshot_sha256") or ann.get("snapshot_sha256") != frozen.get("snapshot_sha256"):
        raise ValueError("Annotation snapshot does not match the frozen manifest")
    if ann.get("holdout_annotated", 0) != 0:
        raise ValueError("Annotation manifest reports annotated holdout units")
    selected = frozen.get("selected") or []
    development = {x["job_id"] for x in selected if x.get("split") == "development"}
    holdout = {i for x in selected if x.get("split") == "holdout" for i in x.get("group_ids", [])}
    jobs = {u["job_id"] for u in units}
    if not development:
        raise ValueError("Frozen manifest lists no development JDs")
    if jobs & holdout:
        raise ValueError(f"Holdout JDs present in annotation units: {sorted(jobs & holdout)[:3]}")
    if not jobs <= development:
        raise ValueError(f"Units include non-development JDs: {sorted(jobs - development)[:3]}")
    return {"development_jobs": len(development), "unit_jobs": len(jobs), "holdout_groups_checked": len(holdout)}


def load_dataset(units_path, label_paths, provenance, frozen_manifest=None, annotation_manifest=None,
                 expected_annotation_sha256=None):
    """Return units, gold, examples, train, coverage, dataset_id and annotation hash.

    provenance is declared by the caller (never inferred from IDs). Anything but
    "synthetic" requires both manifests and passes the development-membership check.
    """
    if provenance not in PROVENANCE:
        raise ValueError(f"provenance must be one of {PROVENANCE}")
    units = load_jsonl(units_path)
    if not units:
        raise ValueError("No annotation units")
    dataset_ids = {u["dataset_id"] for u in units}
    if len(dataset_ids) != 1:
        raise ValueError("Units span multiple dataset_ids")
    dataset_id = dataset_ids.pop()
    membership = None
    if provenance != "synthetic" or frozen_manifest or annotation_manifest:
        membership = check_benchmark_membership(units, dataset_id, frozen_manifest, annotation_manifest)
    if not label_paths:
        raise ValueError("No label files")
    gold, coverage = validate_labels(units, read_label_rows(label_paths))
    if not gold:
        raise ValueError("No fully annotated JD in the label files")
    digest = annotation_digest(gold)
    if expected_annotation_sha256 and expected_annotation_sha256 != digest:
        raise ValueError(f"Annotation SHA-256 mismatch: got {digest}")
    examples = build_examples(units, gold)
    train = [e for e in examples if e.label and e.label not in EXCLUDED_GOLD]
    return {"units": units, "gold": gold, "examples": examples, "train": train, "coverage": coverage,
            "dataset_id": dataset_id, "annotation_sha256": digest, "provenance": provenance,
            "membership": membership}
