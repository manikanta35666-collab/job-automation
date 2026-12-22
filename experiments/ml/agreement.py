"""Inter-annotator agreement and adjudication sheet for two label files.

Agreement between two AI annotators is a consistency check, not verified ground
truth. The output sheet has blank adjudication columns for a human to fill.

  python -m experiments.ml.agreement --units annotation_blind/annotation_units.jsonl \
      --a claude.csv --a-name claude --b gpt.csv --b-name gpt --out adjudication
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from evaluate_extraction import load_jsonl, validate_labels
from experiments.ml.data import read_label_rows


def kappa(pairs):
    """Observed agreement and Cohen's kappa; kappa is None when undefined."""
    n = len(pairs)
    if not n:
        return None, None
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return po, ((po - pe) / (1 - pe) if pe < 1 else None)


def compare(units, rows_a, rows_b):
    gold_a, cov_a = validate_labels(units, rows_a)
    gold_b, cov_b = validate_labels(units, rows_b)
    shared = sorted(set(gold_a) & set(gold_b), key=lambda u: (units_by_id(units)[u]["job_id"], units_by_id(units)[u]["start"]))
    sem = [(gold_a[u]["semantic_label"], gold_b[u]["semantic_label"]) for u in shared]
    both_q = [u for u in shared if gold_a[u]["semantic_label"] == gold_b[u]["semantic_label"] == "qualification"]
    strength = [(gold_a[u]["requirement_strength"], gold_b[u]["requirement_strength"]) for u in both_q]
    critical = [(gold_a[u]["critical"], gold_b[u]["critical"]) for u in both_q]
    # Disagreements that change whether a unit is treated as a qualification matter most downstream.
    qual_boundary = [u for u in shared if (gold_a[u]["semantic_label"] == "qualification") != (gold_b[u]["semantic_label"] == "qualification")]
    report = {"shared_units": len(shared), "coverage_a": cov_a, "coverage_b": cov_b}
    for name, pairs in (("semantic", sem), ("strength_when_both_qualification", strength), ("critical_when_both_qualification", critical)):
        po, k = kappa(pairs)
        report[name] = {"n": len(pairs), "agreement": po, "cohen_kappa": k}
    report["qualification_boundary_disagreements"] = len(qual_boundary)
    report["critical_yes"] = {"a": sum(g["critical"] == "yes" for g in gold_a.values()),
                              "b": sum(g["critical"] == "yes" for g in gold_b.values())}
    report["semantic_confusion"] = {f"{a} -> {b}": n for (a, b), n in Counter(sem).most_common() if a != b}
    disagreements = [u for u in shared if gold_a[u] != gold_b[u]]
    return report, disagreements, gold_a, gold_b, set(qual_boundary)


_cache = {}


def units_by_id(units):
    key = id(units)
    if key not in _cache:
        _cache[key] = {u["unit_id"]: u for u in units}
    return _cache[key]


def write_sheet(path, units, ids, gold_a, gold_b, notes_a, notes_b, name_a, name_b, boundary):
    by_id = units_by_id(units)
    fields = ["unit_id", "dataset_id", "job_id", "start", "end", "company", "previous_unit", "text", "next_unit",
              "priority", f"{name_a}_label", f"{name_a}_strength", f"{name_a}_critical", f"{name_a}_notes",
              f"{name_b}_label", f"{name_b}_strength", f"{name_b}_critical", f"{name_b}_notes",
              "semantic_label", "requirement_strength", "critical", "notes"]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for u in ids:
            x, a, b = by_id[u], gold_a[u], gold_b[u]
            pr = "1-qualification-boundary" if u in boundary else "2-critical-or-strength" if a["semantic_label"] == b["semantic_label"] else "3-non-qualification"
            w.writerow({"unit_id": u, "dataset_id": x["dataset_id"], "job_id": x["job_id"], "start": x["start"], "end": x["end"],
                        "company": x.get("company", ""), "previous_unit": x.get("previous_unit", ""), "text": x["text"],
                        "next_unit": x.get("next_unit", ""), "priority": pr,
                        f"{name_a}_label": a["semantic_label"], f"{name_a}_strength": a["requirement_strength"],
                        f"{name_a}_critical": a["critical"], f"{name_a}_notes": notes_a.get(u, ""),
                        f"{name_b}_label": b["semantic_label"], f"{name_b}_strength": b["requirement_strength"],
                        f"{name_b}_critical": b["critical"], f"{name_b}_notes": notes_b.get(u, ""),
                        "semantic_label": "", "requirement_strength": "", "critical": "", "notes": ""})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--units", required=True)
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--a-name", default="a")
    ap.add_argument("--b-name", default="b")
    ap.add_argument("--out", default="adjudication")
    args = ap.parse_args()
    units = load_jsonl(args.units)
    rows_a, rows_b = read_label_rows([args.a]), read_label_rows([args.b])
    report, ids, ga, gb, boundary = compare(units, rows_a, rows_b)
    ids.sort(key=lambda u: (u not in boundary, ga[u]["semantic_label"] != gb[u]["semantic_label"]))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report["note"] = "Agreement between annotators is consistency, not verified ground truth."
    (out / "agreement.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    write_sheet(out / "adjudication.csv", units, ids, ga, gb,
                {r["unit_id"]: r.get("notes", "") for r in rows_a}, {r["unit_id"]: r.get("notes", "") for r in rows_b},
                args.a_name, args.b_name, boundary)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
