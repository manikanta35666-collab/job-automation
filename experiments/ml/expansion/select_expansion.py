"""Deterministic 70-JD expansion of the development benchmark (no training, no holdout evaluation).

Reads only the frozen V11.7.1 snapshot (all_extractions.jsonl + manifest.json),
verifies its SHA-256, and writes:
  expansion_manifest.json   selection, exclusions, splits, batches (no JD text)
  selected.jsonl            the 70 chosen frozen records (internal input to the export step)

Exclusion rules (group level, using existing vacancy fingerprints from
benchmark_v1171.group_jobs + vacancy_identity.related):
  * any group containing a holdout JD
  * any group containing a development JD
  * any group whose company also appears in the holdout (shared boilerplate risk)
  * any group whose text is a near-duplicate (word 3-shingle Jaccard >= 0.5) of a
    holdout or development JD
  * near-duplicates among candidates collapse to one representative
  * metadata-only records (< 80 words, no description) beyond the first one
Holdout text is used only to detect near-duplicates; nothing about it is printed
or exported except job IDs and counts.
"""
import argparse
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from benchmark_v1171 import group_jobs, stratum
from experiments.ml.grouping import company_key, shingles

SCHEMA = "expansion-v1"
SNAPSHOT_SHA = "d93ae6d6f04ee8a2c8963fd903dc89f752e672c2eee194f08c0bfc92dc9a56ef"
SEED = 11702
TARGET = 70
PER_STRATUM = 14
VALIDATION = 20
BATCHES = 7
JACCARD = 0.5
METADATA_ONLY_WORDS = 80
STRATA = ("high_baseline", "medium_baseline", "specialized", "eligibility_or_review", "adjacent_or_weak")
DE = set("der die das und mit für wir ist sie ein eine zu von im auf den des dem bei oder nicht du dein deine unsere unser als auch".split())
EN = set("the and with for we are you is a an to of in on our your as be will this that or".split())


def language(text):
    words = re.findall(r"[a-zäöüß]+", text.lower())
    de, en = sum(w in DE for w in words), sum(w in EN for w in words)
    if de + en < 20:
        return "unknown"
    share = de / (de + en)
    return "de" if share > 0.7 else "en" if share < 0.15 else "mixed"


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def features(rec):
    d = rec["extraction"]["diagnostics"]
    words = len(rec["Job description"].split())
    return {"source": rec["Source"], "language": language(rec["Job description"]),
            "flattened_no_headings": bool(d["no_headings"]), "parser_needs_review": bool(d["needs_review"]),
            "short_or_incomplete": words < 150, "words": words, "stratum": stratum(rec)}


def allocate(available, target, per):
    """Up to `per` from each stratum, then fill the shortfall round-robin from strata with spare capacity."""
    alloc = {s: min(per, available.get(s, 0)) for s in STRATA}
    while sum(alloc.values()) < target:
        spare = [s for s in STRATA if alloc[s] < available.get(s, 0)]
        if not spare:
            break
        for s in spare:
            if sum(alloc.values()) >= target:
                break
            alloc[s] += 1
    return alloc


def diverse_pick(cands, k, rng, chosen_feats):
    """Greedy coverage of source / language / format flags, seeded tie-breaks."""
    pool = sorted(cands, key=lambda c: c["job_id"])
    rng.shuffle(pool)
    picked = []
    for _ in range(min(k, len(pool))):
        def gain(c):
            f = c["features"]
            keys = [("source", f["source"]), ("language", f["language"]),
                    ("flat", f["flattened_no_headings"]), ("short", f["short_or_incomplete"])]
            return sum(chosen_feats[key] == 0 for key in keys) - 0.01 * sum(chosen_feats[key] for key in keys)
        best = max(pool, key=gain)  # max() keeps the first (shuffled) on ties
        pool.remove(best)
        picked.append(best)
        f = best["features"]
        for key in [("source", f["source"]), ("language", f["language"]),
                    ("flat", f["flattened_no_headings"]), ("short", f["short_or_incomplete"])]:
            chosen_feats[key] += 1
    return picked


def assign_splits(selected, dev_companies, rng):
    """20 fixed validation JDs from the new ones, no company/near-duplicate group crossing splits.

    Groups containing a company already in the existing 30 must be training.
    Then nested training subsets: T30 (existing) ⊂ T50 ⊂ T80.
    """
    parent = {c["job_id"]: c["job_id"] for c in selected}

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for i, a in enumerate(selected):
        for b in selected[:i]:
            if company_key(a["company"]) == company_key(b["company"]) or jaccard(a["_sh"], b["_sh"]) >= JACCARD:
                parent[root(a["job_id"])] = root(b["job_id"])
    groups = defaultdict(list)
    for c in selected:
        groups[root(c["job_id"])].append(c)
    eligible = [g for g in groups.values() if not any(company_key(c["company"]) in dev_companies for c in g)]
    eligible.sort(key=lambda g: g[0]["job_id"])
    rng.shuffle(eligible)
    share = Counter(c["features"]["stratum"] for c in selected)
    want = {s: max(1, round(VALIDATION * share[s] / len(selected))) if share[s] else 0 for s in STRATA}
    validation, have = [], Counter()
    for g in sorted(eligible, key=len):  # prefer singletons to hit 20 exactly
        if len(validation) + len(g) > VALIDATION:
            continue
        s = Counter(c["features"]["stratum"] for c in g)
        if all(have[k] + n <= want[k] for k, n in s.items()):
            validation.extend(g)
            have.update(s)
    for g in sorted(eligible, key=len):  # top up if stratum quotas left slack
        if len(validation) >= VALIDATION:
            break
        if g[0] in validation or len(validation) + len(g) > VALIDATION:
            continue
        validation.extend(g)
    val_ids = {c["job_id"] for c in validation}
    train_new = sorted((c for c in selected if c["job_id"] not in val_ids), key=lambda c: c["job_id"])
    rng.shuffle(train_new)
    for c in selected:
        c["split"] = "validation" if c["job_id"] in val_ids else "train"
    t50 = {c["job_id"] for c in train_new[:20]}
    for c in selected:
        c["nested_subsets"] = [] if c["split"] == "validation" else (["T50", "T80"] if c["job_id"] in t50 else ["T80"])
    return len(groups)


def select(frozen_dir, expected_sha=SNAPSHOT_SHA):
    frozen_dir = Path(frozen_dir)
    raw = (frozen_dir / "all_extractions.jsonl").read_bytes()
    manifest = json.loads((frozen_dir / "manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256(raw).hexdigest() != expected_sha or manifest["snapshot_sha256"] != expected_sha:
        raise ValueError("Frozen snapshot hash mismatch")
    recs = [json.loads(line) for line in raw.splitlines()]
    byid = {r["Job ID"]: r for r in recs}
    dev = {x["job_id"] for x in manifest["selected"] if x["split"] == "development"}
    dev_members = {i for x in manifest["selected"] if x["split"] == "development" for i in x["group_ids"]}
    hold_members = {i for x in manifest["selected"] if x["split"] == "holdout" for i in x["group_ids"]}
    if len(dev) != 30 or len({x["job_id"] for x in manifest["selected"] if x["split"] == "holdout"}) != 20:
        raise ValueError("Unexpected development/holdout counts")
    hold_companies = {company_key(byid[i]["Company"]) for i in hold_members}
    dev_companies = {company_key(byid[i]["Company"]) for i in dev_members}
    hold_sh = [shingles(byid[i]["Job description"]) for i in sorted(hold_members)]
    dev_sh = [shingles(byid[i]["Job description"]) for i in sorted(dev_members)]
    exclusions, candidates = defaultdict(list), []
    for g in group_jobs(recs):
        ids = sorted(j["Job ID"] for j in g)
        rep = max(g, key=lambda j: (len(j["Job description"]), j["Job ID"]))
        sh = shingles(rep["Job description"])
        if set(ids) & hold_members:
            reason = "holdout_group"
        elif set(ids) & dev_members:
            reason = "development_group"
        elif any(company_key(j["Company"]) in hold_companies for j in g):
            reason = "company_shared_with_holdout"
        elif any(jaccard(sh, h) >= JACCARD for h in hold_sh):
            reason = "near_duplicate_of_holdout"
        elif any(jaccard(sh, d) >= JACCARD for d in dev_sh):
            reason = "near_duplicate_of_development"
        else:
            reason = None
        if reason:
            exclusions[reason].append(ids)
            continue
        if len(ids) > 1:
            exclusions["duplicate_vacancy_collapsed"].append(sorted(set(ids) - {rep["Job ID"]}))
        candidates.append({"job_id": rep["Job ID"], "group_ids": ids, "company": rep["Company"], "title": rep["Title"],
                           "location": rep["Location"], "features": features(rep), "_sh": sh})
    # Near-duplicates among candidates (cross-source reposts that fingerprints missed): keep the first by ID.
    kept = []
    for c in sorted(candidates, key=lambda c: c["job_id"]):
        dup = next((k for k in kept if jaccard(c["_sh"], k["_sh"]) >= JACCARD), None)
        if dup:
            exclusions["near_duplicate_among_candidates"].append([c["job_id"], dup["job_id"]])
            dup["group_ids"] = sorted(set(dup["group_ids"]) | set(c["group_ids"]))
        else:
            kept.append(c)
    # Metadata-only records (ATS tags/IDs, no description) add no labelling value. Keep exactly one,
    # first by job ID, so incomplete sources stay represented; exclude the rest with a recorded reason.
    metadata_only = [c for c in kept if c["features"]["words"] < METADATA_ONLY_WORDS]
    for c in metadata_only[1:]:
        exclusions["metadata_only_no_description"].append(c["group_ids"])
    kept = [c for c in kept if c not in metadata_only[1:]]
    available = Counter(c["features"]["stratum"] for c in kept)
    alloc = allocate(available, TARGET, PER_STRATUM)
    rng = random.Random(SEED)
    chosen_feats, selected = Counter(), []
    for s in STRATA:
        selected += diverse_pick([c for c in kept if c["features"]["stratum"] == s], alloc[s], rng, chosen_feats)
    n_groups = assign_splits(selected, dev_companies, rng)
    # Seven batches of ~10, each mixing strata and splits (deal round-robin in a fixed order).
    order = sorted(selected, key=lambda c: (c["split"], STRATA.index(c["features"]["stratum"]), c["job_id"]))
    for i, c in enumerate(order):
        c["batch"] = f"batch_{i % BATCHES + 1:02d}"
    for c in selected:
        c.pop("_sh")
    dev_holdout_company_overlap = sorted(i for i in dev if company_key(byid[i]["Company"]) in hold_companies)
    report = {
        "schema": SCHEMA, "snapshot_sha256": expected_sha, "seed": SEED, "jaccard_threshold": JACCARD,
        "records_in_snapshot": len(recs), "existing_development_jobs": 30, "holdout_jobs": 20,
        "eligible_unique_candidates": len(kept), "eligible_by_stratum": dict(available),
        "requested": {"total": TARGET, "per_stratum": PER_STRATUM},
        "allocation": alloc, "selected": len(selected),
        "shortfall_note": None if all(alloc[s] >= PER_STRATUM for s in STRATA) else
            "Strata with fewer than 14 eligible JDs were taken in full; the shortfall was spread round-robin "
            "over strata with spare capacity.",
        "exclusions": {k: {"groups": len(v), "job_ids": v} for k, v in sorted(exclusions.items())},
        "contamination_audit": {
            "existing_development_jds_sharing_company_with_holdout": dev_holdout_company_overlap,
            "selected_sharing_company_with_holdout": 0,
            "selected_near_duplicate_of_holdout": 0,
            "note": "Existing development/holdout company overlap predates this expansion and is reported, "
                    "not changed. Holdout text was used only for near-duplicate exclusion."},
        "splits": {"validation": sum(c["split"] == "validation" for c in selected),
                   "train_new": sum(c["split"] == "train" for c in selected),
                   "train_existing": 30, "split_groups": n_groups,
                   "nested_training_subsets": {"T30": "existing 30 development JDs",
                                               "T50": "T30 + 20 new training JDs", "T80": "T30 + all new training JDs"}},
        "coverage": {"source": dict(Counter(c["features"]["source"] for c in selected)),
                     "language": dict(Counter(c["features"]["language"] for c in selected)),
                     "flattened_no_headings": sum(c["features"]["flattened_no_headings"] for c in selected),
                     "short_or_incomplete": sum(c["features"]["short_or_incomplete"] for c in selected),
                     "shares_company_with_existing_development": sum(company_key(c["company"]) in dev_companies for c in selected)},
        "jobs": sorted(selected, key=lambda c: (c["batch"], c["job_id"])),
    }
    return report, [byid[c["job_id"]] for c in report["jobs"]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frozen", default="frozen_v1171")
    ap.add_argument("--out", default="expansion")
    a = ap.parse_args()
    report, records = select(a.frozen)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "expansion_manifest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "selected.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("jobs", "exclusions")}, indent=2, ensure_ascii=False))
    print("exclusions:", {k: v["groups"] for k, v in report["exclusions"].items()})


if __name__ == "__main__":
    main()
