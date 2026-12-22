"""Segmentation v4: boundary-driven splits for the units v3 could not resolve.

Two kinds of parents are split at reviewed topic boundaries:
  * the 60 original mixed_content units v3 could not split ("original_unsplittable");
  * the 45 v3 children still labelled mixed_content ("v3_mixed_child").

Boundaries come from ChatGPT's AI-assisted draft package (v3_boundaries.json and the
"Exact next topic boundaries" notes in v3_children_ai_draft.csv). `derive` converts the
verbatim phrases into relative character offsets plus phrase hashes, so the committed
spec carries no JD text. `migrate` rebuilds children from the frozen normalized text.

Rules:
  * Offsets refer to the frozen normalized JD text; every child is checked against it.
  * Children of one parent cover the parent's non-space characters exactly, in order.
  * Children never inherit labels from a mixed parent; they are exported unlabelled.
  * Original units, v3 children and their labels are never modified; v4 is a new version.
"""
import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

SCHEMA = "annotation-units-v4"
SCHEMA_FINAL = "annotation-units-v5"
SPEC_SCHEMA = "v4-split-spec-v1"
BOUNDARY_NOTE = re.compile(r"Exact next topic boundaries:\s*(\[.*?\])", re.S)
EXPECTED_INPUTS = {
    "v3_children_ai_draft.csv": "c88134c418456b8c4063dd1bad322b070e2dd9445727cf125d2386fbdd47bf0f",
    "v3_boundaries.json": "766793ab747b871877d35562df8f058e09f34db265f0c4dadbd61434d89cbab1",
    "pilot_adjudication_proposed.csv": "b8d0dad1173633168fdd3627613b0144c0739516825cd0ebce6c4a8a1b21eb57",
    "development_annotations_policy_approved_ai_draft.csv": "ccc59c58d31081dee0c251e1981b3352983a3a0143f7501988601cfef882049f",
    "expansion_70_jds_policy_approved_ai_draft.csv": "7e9adf23df58fcf558ae325d5ba3e59c86e8ea88401e984cddaa4520b6911d7b",
    "policy_changes.csv": "38bc412f2d7c5863cbd6e37617565fb3704a98f694db757f93469969a3e3c53f",
}
EXPECTED_FINAL_INPUTS = {
    "v4_children_ai_draft.csv": "c741d5e45642c74f8cb5ac24af3b55c2607c48f748780ae96d1cb7f20f9f2f11",
    "v4_remaining_boundaries.json": "e318857299058255d1b8b2e6a32522d7e0a04caa753977b5b021f8e56bb42eba",
    "v3_children_policy_reviewed.csv": "57f597538c2d21b5978d20b5749341d4d4fdc757c84e734ad55ee93921a6ebce",
    "v3_policy_changes.csv": "5577ec84976ac302cab08208b765d86c1b03f131a9870b06d78cdc1f51caff75",
}
EXPECTED_V5_LABELS = "c368e1bc98f2fc588178f833cb2b30ec90e8252bce5b622d54a634fe0cd82fbc"
FREEZE_FILE = "jd_units_v5_freeze.json"
LABEL_FIELDS = ("dataset_id", "unit_id", "job_id", "start", "end", "semantic_label", "requirement_strength", "critical", "notes")


def digest(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def child_id(parents, a, b):
    return digest(f"{SCHEMA}|{'+'.join(parents)}|{a}|{b}")


def unescape(text):
    """Undo the spreadsheet formula escape applied by export_annotations.safe_cell."""
    return text[1:] if text.startswith("'") and text[1:2] in "=+-@" else text


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def phrase_cuts(text, phrases, pid):
    """Relative start offsets of each phrase; phrases must be verbatim, unique and in order."""
    cuts, pos = [], 0
    for p in phrases:
        if text.count(p) != 1:
            raise ValueError(f"Boundary phrase not unique/present in {pid}: found {text.count(p)}x")
        i = text.index(p)
        if i <= pos and cuts:
            raise ValueError(f"Boundary phrases out of order in {pid}")
        if i == 0:
            raise ValueError(f"Boundary at parent start in {pid}")
        cuts.append(i)
        pos = i
    return cuts


def derive(units, v3_children, boundaries, v3_draft_rows):
    """Build the text-free split spec from ChatGPT's boundary phrases."""
    by_id = {u["unit_id"]: u for u in units}
    parents = []
    for pid in sorted(boundaries):
        u = by_id[pid]
        cuts = phrase_cuts(u["text"], boundaries[pid], pid)
        parents.append({"parent_unit_id": pid, "kind": "original_unsplittable", "cuts": cuts,
                        "phrase_sha256": [digest(p) for p in boundaries[pid]]})
    parents += mixed_child_spec(v3_children, v3_draft_rows, "v3_mixed_child")
    return {"schema": SPEC_SCHEMA, "provenance": "ai_assisted_draft", "parents": parents}


def mixed_child_spec(children, draft_rows, kind, boundaries=None):
    """Split specs for children ChatGPT left mixed; phrases from a boundaries map or from the notes."""
    by_id = {c["unit_id"]: c for c in children}
    parents = []
    mixed = [r for r in draft_rows if r["semantic_label"] == "mixed_content"]
    if boundaries is not None and set(boundaries) != {r["unit_id"] for r in mixed}:
        raise ValueError("Boundary file does not match the mixed children")
    for r in sorted(mixed, key=lambda r: r["unit_id"]):
        if boundaries is not None:
            phrases = boundaries[r["unit_id"]]
        else:
            m = BOUNDARY_NOTE.search(r["notes"])
            if not m:
                raise ValueError(f"No boundary note for mixed child {r['unit_id']}")
            phrases = json.loads(m.group(1))
        c = by_id[r["unit_id"]]
        if unescape(r["text"]) != c["text"]:
            raise ValueError(f"Child text differs from regenerated child {r['unit_id']}")
        parents.append({"parent_unit_id": r["unit_id"], "kind": kind, "cuts": phrase_cuts(c["text"], phrases, r["unit_id"]),
                        "phrase_sha256": [digest(p) for p in phrases]})
    return parents


def _trim(text, a, b):
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def migrate(units, v3_children, spec, normalized_text, notes=None, v4_children=(), schema=SCHEMA):
    """Return (children, stats). Children are unlabelled and carry full lineage."""
    notes = notes or {}
    by_id = {u["unit_id"]: u for u in units}
    v3_by_id = {c["unit_id"]: c for c in v3_children}
    v4_by_id = {c["unit_id"]: c for c in v4_children}
    children, stats = [], Counter()
    for p in spec["parents"]:
        pid = p["parent_unit_id"]
        if p["kind"] == "original_unsplittable":
            parent, origin = by_id[pid], [pid]
        elif p["kind"] == "v3_mixed_child":
            parent, origin = v3_by_id[pid], list(v3_by_id[pid]["parent_unit_ids"])
        elif p["kind"] == "v4_mixed_child":
            parent, origin = v4_by_id[pid], list(v4_by_id[pid]["original_parent_unit_ids"])
        else:
            raise ValueError(f"Unknown parent kind {p['kind']}")
        text = normalized_text[parent["job_id"]]
        base, ptext = parent["start"], parent["text"]
        if text[base:parent["end"]] != ptext:
            raise ValueError(f"Parent text/offset mismatch {pid}")
        pieces, prev = [], 0
        for cut in list(p["cuts"]) + [len(ptext)]:
            a, b = _trim(ptext, prev, cut)
            if a < b:
                pieces.append((base + a, base + b))
            prev = cut
        if len(pieces) < 2:
            raise ValueError(f"Split of {pid} produced fewer than two children")
        if "".join(ptext.split()) != "".join("".join(text[a:b].split()) for a, b in pieces):
            raise ValueError(f"Children do not cover parent {pid}")
        for k, (a, b) in enumerate(pieces):
            children.append({"unit_id": digest(f"{schema}|{pid}|{a}|{b}"), "schema": schema, "job_id": parent["job_id"],
                             "dataset_id": parent["dataset_id"], "parent_unit_ids": [pid], "parent_kind": p["kind"],
                             "original_parent_unit_ids": origin, "migration_rule": "boundary_split",
                             "piece": f"{k + 1}/{len(pieces)}", "start": a, "end": b, "text": text[a:b],
                             "company": parent.get("company", ""), "title": parent.get("title", ""),
                             "parent_notes": notes.get(pid, ""), "semantic_label": "", "requirement_strength": "",
                             "critical": "", "notes": ""})
        stats[f"parents_{p['kind']}"] += 1
        stats[f"children_{p['kind']}"] += len(pieces)
    for c in children:
        if normalized_text[c["job_id"]][c["start"]:c["end"]] != c["text"]:
            raise ValueError(f"Offset mismatch {c['unit_id']}")
    if len({c["unit_id"] for c in children}) != len(children):
        raise ValueError("Duplicate child IDs")
    stats["children"] = len(children)
    return children, dict(stats)


def consolidate(units, original_labels, layers):
    """Active unit layer: any unit named as a parent by a later layer drops out; its children take its place.

    layers: [(name, children, labels_by_id, label_source)]. Unlabelled children are "pending".
    Returns rows (one per active unit, text-free) and counts.
    """
    replaced = {p for _, children, _, _ in layers for c in children for p in c["parent_unit_ids"]}
    rows = []

    def row(u, layer, label, source, parents=""):
        lab = label or {}
        return {"dataset_id": u["dataset_id"], "unit_id": u["unit_id"], "job_id": u["job_id"], "start": u["start"],
                "end": u["end"], "layer": layer, "parent_unit_ids": parents, "label_source": source if label else "pending",
                **{k: lab.get(k, "") for k in ("semantic_label", "requirement_strength", "critical", "notes")}}
    for u in units:
        if u["unit_id"] in replaced:
            continue
        lab = original_labels[u["unit_id"]]
        if lab["semantic_label"] == "mixed_content":
            raise ValueError(f"Unresolved mixed parent left in layer: {u['unit_id']}")
        rows.append(row(u, "original", lab, "policy_approved_ai_draft"))
    for name, children, labels, source in layers:
        for c in children:
            if c["unit_id"] in replaced:
                continue
            lab = labels.get(c["unit_id"])
            if lab and lab["semantic_label"] == "mixed_content":
                raise ValueError(f"Mixed {name} child left in layer: {c['unit_id']}")
            rows.append(row(c, name, lab, source, "+".join(c["parent_unit_ids"])))
    rows.sort(key=lambda r: (r["dataset_id"], r["job_id"], int(r["start"]), int(r["end"])))
    if len({r["unit_id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate active unit IDs")
    by_job = {}
    for r in rows:
        by_job.setdefault(r["job_id"], []).append(r)
    for job, rs in by_job.items():
        for x, y in zip(rs, rs[1:]):
            if int(y["start"]) < int(x["end"]):
                raise ValueError(f"Overlapping active units in {job}")
    original_ids = {u["unit_id"] for u in units}
    counts = {"active_units": len(rows), "jobs": len(by_job), "by_layer": dict(Counter(r["layer"] for r in rows)),
              "by_label_source": dict(Counter(r["label_source"] for r in rows)),
              "semantic_labelled": dict(Counter(r["semantic_label"] for r in rows if r["semantic_label"])),
              "replaced_original_units": len(replaced & original_ids),
              "replaced_children": len(replaced - original_ids)}
    return rows, counts


def coverage_check(units, rows, normalized_text):
    """Active units must cover every non-space character the original units covered, once."""
    for job in {u["job_id"] for u in units}:
        text = normalized_text[job]
        orig = "".join("".join(text[u["start"]:u["end"]].split()) for u in sorted((u for u in units if u["job_id"] == job), key=lambda u: u["start"]))
        act = "".join("".join(text[int(r["start"]):int(r["end"])].split()) for r in rows if r["job_id"] == job)
        if orig != act:
            raise ValueError(f"Active layer does not reproduce source coverage for {job}")


def write_annotation_export(children, units_index, out, name="v4_children_for_annotation.csv"):
    """Unlabelled CSV for annotation with neighbouring context (contains JD text: artifact only)."""
    from export_annotations import safe_cell
    fields = ["unit_id", "parent_unit_ids", "parent_kind", "original_parent_unit_ids", "dataset_id", "job_id", "company",
              "title", "piece", "start", "end", "previous_unit", "text", "next_unit", "parent_notes",
              "semantic_label", "requirement_strength", "critical", "notes"]
    by_parent = {}
    for c in children:
        by_parent.setdefault(c["parent_unit_ids"][0], []).append(c)
    with (Path(out) / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for pid in sorted(by_parent, key=lambda p: (by_parent[p][0]["job_id"], by_parent[p][0]["start"])):
            sib = sorted(by_parent[pid], key=lambda c: c["start"])
            before, after = units_index.get(pid, ("", ""))
            for k, c in enumerate(sib):
                row = {**c, "parent_unit_ids": "+".join(c["parent_unit_ids"]),
                       "original_parent_unit_ids": "+".join(c["original_parent_unit_ids"]),
                       "previous_unit": sib[k - 1]["text"] if k else before,
                       "next_unit": sib[k + 1]["text"] if k + 1 < len(sib) else after}
                w.writerow({k2: safe_cell(row.get(k2, "")) for k2 in fields})


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _load_common(a):
    from evaluate_extraction import load_jsonl
    units = [u for p in a.units for u in load_jsonl(p)]
    v3 = [json.loads(line) for line in Path(a.v3_children).read_text(encoding="utf-8").splitlines() if line.strip()]
    jobs = {u["job_id"] for u in units}
    norm = {}
    for line in Path(a.frozen).read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec["Job ID"] in jobs:  # development JDs only; holdout records are skipped unread
            norm[rec["Job ID"]] = rec["extraction"]["normalized_text"]
    return units, v3, norm


def cmd_derive(a):
    """One-time, local: verify ChatGPT inputs, write the text-free spec and label files for commit."""
    src = Path(a.inputs)
    hashes = {}
    for name, expected in EXPECTED_INPUTS.items():
        hashes[name] = file_sha(src / name)
        if hashes[name] != expected:
            raise ValueError(f"Hash mismatch for {name}")
    units, v3, _ = _load_common(a)
    boundaries = json.loads((src / "v3_boundaries.json").read_text(encoding="utf-8"))
    v3_rows = read_csv(src / "v3_children_ai_draft.csv")
    spec = derive(units, v3, boundaries, v3_rows)
    spec["input_sha256"] = hashes
    out = Path(a.annotations)
    out.mkdir(parents=True, exist_ok=True)
    (out / "v4_split_spec.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    unit_ids = {u["unit_id"]: u for u in units}
    for name, target in (("development_annotations_policy_approved_ai_draft.csv", "development_policy_v1.csv"),
                         ("expansion_70_jds_policy_approved_ai_draft.csv", "expansion_70_policy_v1.csv")):
        rows = read_csv(src / name)
        for r in rows:
            u = unit_ids[r["unit_id"]]
            if (int(r["start"]), int(r["end"]), r["job_id"], r["dataset_id"]) != (u["start"], u["end"], u["job_id"], u["dataset_id"]):
                raise ValueError(f"Policy label row does not match frozen unit {r['unit_id']}")
        write_csv(out / target, rows, LABEL_FIELDS)
    v3_fields = ("unit_id", "parent_unit_ids", "parent_dataset_id", "job_id", "migration_rule", "start", "end",
                 "semantic_label", "requirement_strength", "critical", "notes")
    write_csv(out / "v3_children_ai_draft_v1.csv", v3_rows, v3_fields)
    changes = read_csv(src / "policy_changes.csv")
    keep = [k for k in changes[0] if k not in ("text", "previous_unit", "next_unit")]
    write_csv(out / "policy_changes_v1.csv", changes, keep)
    adj = read_csv(src / "pilot_adjudication_proposed.csv")
    keep = [k for k in adj[0] if k not in ("text", "previous_unit", "next_unit")]
    write_csv(out / "pilot_adjudication_v1.csv", adj, keep)
    print(json.dumps({"parents": Counter(p["kind"] for p in spec["parents"]), "input_sha256": hashes}, indent=2))


def cmd_derive_final(a):
    """One-time, local: verify ChatGPT's v4 package; write v4 labels (text-free) and the final split spec."""
    units, v3, norm = _load_common(a)
    src, ann = Path(a.inputs), Path(a.annotations)
    for name, expected in EXPECTED_FINAL_INPUTS.items():
        if file_sha(src / name) != expected:
            raise ValueError(f"Hash mismatch for {name}")
    spec = json.loads((ann / "v4_split_spec.json").read_text(encoding="utf-8"))
    v4, _ = migrate(units, v3, spec, norm)
    v4_rows = read_csv(src / "v4_children_ai_draft.csv")
    v4_by_id = {c["unit_id"]: c for c in v4}
    if set(v4_by_id) != {r["unit_id"] for r in v4_rows}:
        raise ValueError("v4 labels do not match the regenerated v4 children")
    for r in v4_rows:
        c = v4_by_id[r["unit_id"]]
        if (int(r["start"]), int(r["end"]), unescape(r["text"])) != (c["start"], c["end"], c["text"]):
            raise ValueError(f"v4 label row does not match child {r['unit_id']}")
    old_v3 = {r["unit_id"]: r for r in read_csv(ann / "v3_children_ai_draft_v1.csv")}
    reviewed = read_csv(src / "v3_children_policy_reviewed.csv")
    changed = [r["unit_id"] for r in reviewed if any(r[k] != old_v3[r["unit_id"]][k] for k in ("semantic_label", "requirement_strength", "critical"))]
    if changed or len(reviewed) != sum(r["semantic_label"] != "mixed_content" for r in old_v3.values()):
        raise ValueError("v3 policy review differs from the committed v3 labels; apply it explicitly")
    boundaries = json.loads((src / "v4_remaining_boundaries.json").read_text(encoding="utf-8"))
    final = {"schema": SPEC_SCHEMA, "provenance": "ai_assisted_draft",
             "parents": mixed_child_spec(v4, v4_rows, "v4_mixed_child", boundaries),
             "input_sha256": {n: file_sha(src / n) for n in EXPECTED_FINAL_INPUTS},
             "v3_policy_review": {"rows": len(reviewed), "label_changes": 0}}
    (ann / "v5_split_spec.json").write_text(json.dumps(final, indent=1), encoding="utf-8")
    write_csv(ann / "v4_children_ai_draft_v1.csv", v4_rows, ("unit_id", "parent_unit_ids", "parent_kind", "original_parent_unit_ids",
                                                              "dataset_id", "job_id", "piece", "start", "end", "semantic_label",
                                                              "requirement_strength", "critical", "notes"))
    print(json.dumps({"final_parents": len(final["parents"]), "v4_labelled": len(v4_rows)}, indent=2))


def cmd_add_v5_labels(a):
    """One-time, local: verify ChatGPT's 13 v5 labels and write them text-free."""
    src = Path(a.inputs)
    if file_sha(src) != EXPECTED_V5_LABELS:
        raise ValueError("Hash mismatch for v5_children_ai_draft.csv")
    rows = read_csv(src)
    if any(r["semantic_label"] in ("mixed_content", "unclear", "") for r in rows):
        raise ValueError("Unresolved v5 label")
    write_csv(Path(a.annotations) / "v5_children_ai_draft_v1.csv", rows,
              ("unit_id", "parent_unit_ids", "parent_kind", "original_parent_unit_ids", "dataset_id", "job_id", "piece",
               "start", "end", "semantic_label", "requirement_strength", "critical", "notes"))


def cmd_migrate(a):
    units, v3, norm = _load_common(a)
    ann = Path(a.annotations)
    spec = json.loads((ann / "v4_split_spec.json").read_text(encoding="utf-8"))
    v3_labels = {r["unit_id"]: r for r in read_csv(ann / "v3_children_ai_draft_v1.csv")}
    if {c["unit_id"] for c in v3} != set(v3_labels):
        raise ValueError("Regenerated v3 children do not match the labelled v3 children")
    original = {r["unit_id"]: r for n in ("development_policy_v1.csv", "expansion_70_policy_v1.csv") for r in read_csv(ann / n)}
    if set(original) != {u["unit_id"] for u in units}:
        raise ValueError("Policy-approved labels do not cover every original unit")
    notes = {**{u: r["notes"] for u, r in original.items()}, **{u: r["notes"] for u, r in v3_labels.items()}}
    v4, stats = migrate(units, v3, spec, norm, notes)
    layers = [("v3", v3, v3_labels, "v3_ai_draft")]
    export, version, label_files = v4, "jd-units-v4", ["development_policy_v1.csv", "expansion_70_policy_v1.csv", "v3_children_ai_draft_v1.csv"]
    final_spec = ann / "v5_split_spec.json"
    if final_spec.exists():
        v4_labels = {r["unit_id"]: r for r in read_csv(ann / "v4_children_ai_draft_v1.csv")}
        if {c["unit_id"] for c in v4} != set(v4_labels):
            raise ValueError("Regenerated v4 children do not match the labelled v4 children")
        notes.update({u: r["notes"] for u, r in v4_labels.items()})
        v5, stats5 = migrate(units, v3, json.loads(final_spec.read_text(encoding="utf-8")), norm, notes, v4, SCHEMA_FINAL)
        stats = {"v4": stats, "v5": stats5}
        v5_path = ann / "v5_children_ai_draft_v1.csv"
        v5_labels = {r["unit_id"]: r for r in read_csv(v5_path)} if v5_path.exists() else {}
        if v5_labels and set(v5_labels) != {c["unit_id"] for c in v5}:
            raise ValueError("v5 labels do not match the regenerated v5 children")
        layers += [("v4", v4, v4_labels, "v4_ai_draft"), ("v5", v5, v5_labels, "v5_ai_draft")]
        export, version = v5, "jd-units-v5"
        label_files += ["v4_children_ai_draft_v1.csv"] + (["v5_children_ai_draft_v1.csv"] if v5_labels else [])
    else:
        layers.append(("v4", v4, {}, ""))
    rows, counts = consolidate(units, original, layers)
    coverage_check(units, rows, norm)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ordered = {}
    for u in units:
        ordered.setdefault(u["job_id"], []).append(u)
    context = {}
    for us in ordered.values():
        us.sort(key=lambda u: u["start"])
        for i, u in enumerate(us):
            context[u["unit_id"]] = (us[i - 1]["text"] if i else "", us[i + 1]["text"] if i + 1 < len(us) else "")
    for c in list(v3) + list(v4):
        context[c["unit_id"]] = (context.get(c["original_parent_unit_ids"][0] if "original_parent_unit_ids" in c else c["parent_unit_ids"][0], ("", ""))[0],
                                 context.get(c["original_parent_unit_ids"][-1] if "original_parent_unit_ids" in c else c["parent_unit_ids"][-1], ("", ""))[1])
    tag = version.split("-")[-1]
    write_annotation_export(export, context, out, f"{tag}_children_for_annotation.csv")
    (out / f"{tag}_children.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in export), encoding="utf-8")
    write_csv(out / f"dataset_{tag}_labels.csv", rows, ("dataset_id", "unit_id", "job_id", "start", "end", "layer", "parent_unit_ids",
                                                       "label_source", "semantic_label", "requirement_strength", "critical", "notes"))
    specs = ["v4_split_spec.json"] + (["v5_split_spec.json"] if final_spec.exists() else [])
    manifest = {"schema": SCHEMA_FINAL if final_spec.exists() else SCHEMA, "dataset_version": version,
                "provenance": "ai_assisted_draft", "human_verified": False,
                "dataset_id": digest("|".join(f"{r['unit_id']}:{r['start']}:{r['end']}" for r in rows)),
                "labels_sha256": digest("|".join(f"{r['unit_id']}:{r['semantic_label']}:{r['requirement_strength']}:{r['critical']}" for r in rows)),
                "children_sha256": digest("".join(sorted(c["unit_id"] for c in export))),
                "split_specs_sha256": {n: file_sha(ann / n) for n in specs},
                "label_files_sha256": {n: file_sha(ann / n) for n in label_files},
                "migration": stats, "dataset": counts,
                "checks": {"offsets_match_frozen_text": True, "children_cover_parents": True, "no_duplicate_or_overlapping_units": True,
                           "active_layer_reproduces_source_coverage": True, "no_unresolved_mixed_in_labelled_units": True},
                "policy": "Baseline v1/v2 units and labels are unchanged. Original labels are the user-approved policy "
                          "revision (100jd-policy-approved-v1, 70 changed units). v3/v4 child labels are ChatGPT drafts "
                          "under the same policies (v3 policy review: 0 changes). Split children inherit nothing from mixed "
                          "parents; pending units are excluded from training and evaluation until labelled.",
                "holdout_accessed": False}
    freeze = ann / FREEZE_FILE
    if freeze.exists():
        frozen = json.loads(freeze.read_text(encoding="utf-8"))
        for k in ("dataset_id", "labels_sha256", "label_files_sha256", "split_specs_sha256"):
            if frozen[k] != manifest[k]:
                raise ValueError(f"Frozen dataset mismatch: {k}")
        manifest["frozen"] = True
    manifest["pending_units"] = counts["by_label_source"].get("pending", 0)
    (out / f"{tag}_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    # Active units with text for training/evaluation (artifact only; JD text is never committed).
    text_of = {u["unit_id"]: u for u in units}
    for c in list(v3) + list(v4) + (list(export) if export is not v4 else []):
        text_of[c["unit_id"]] = c
    by_job = {}
    for r in rows:
        by_job.setdefault(r["job_id"], []).append(r)
    with (out / f"active_units_{tag}.jsonl").open("w", encoding="utf-8") as f:
        for job, rs in by_job.items():
            for i, r in enumerate(rs):
                src = text_of[r["unit_id"]]
                f.write(json.dumps({"unit_id": r["unit_id"], "dataset_id": r["dataset_id"], "job_id": job, "start": int(r["start"]),
                                    "end": int(r["end"]), "text": src["text"], "company": src.get("company", ""),
                                    "title": src.get("title", ""), "heading_hint": src.get("heading_hint", ""),
                                    "previous_unit": text_of[rs[i - 1]["unit_id"]]["text"] if i else "",
                                    "next_unit": text_of[rs[i + 1]["unit_id"]]["text"] if i + 1 < len(rs) else "",
                                    "layer": r["layer"]}, ensure_ascii=False) + "\n")
    print(json.dumps(manifest, indent=2))


def cmd_freeze(a):
    """Write the freeze record from a complete migrate run (no pending units allowed)."""
    m = json.loads((Path(a.out) / "v5_manifest.json").read_text(encoding="utf-8"))
    if m["pending_units"] or m["dataset_version"] != "jd-units-v5":
        raise ValueError("Cannot freeze: dataset incomplete")
    freeze = {k: m[k] for k in ("dataset_version", "dataset_id", "labels_sha256", "label_files_sha256", "split_specs_sha256",
                                "dataset", "provenance", "human_verified")}
    freeze["note"] = "Frozen for final model selection. Changes require a new dataset version."
    (Path(a.annotations) / FREEZE_FILE).write_text(json.dumps(freeze, indent=2), encoding="utf-8")
    print(json.dumps(freeze, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("derive", "derive-final", "add-v5-labels", "migrate", "freeze"))
    ap.add_argument("--units", nargs="+", default=["annotation_blind/annotation_units.jsonl", "expansion_blind/annotation_units.jsonl"])
    ap.add_argument("--v3-children", default="segmentation_v3/v3_children.jsonl")
    ap.add_argument("--frozen", default="frozen_v1171/all_extractions.jsonl")
    ap.add_argument("--annotations", default="experiments/ml/annotations/v4")
    ap.add_argument("--inputs", help="derive only: folder with ChatGPT's package files")
    ap.add_argument("--out", default="segmentation_v4")
    a = ap.parse_args()
    {"derive": cmd_derive, "derive-final": cmd_derive_final, "add-v5-labels": cmd_add_v5_labels,
     "migrate": cmd_migrate, "freeze": cmd_freeze}[a.command](a)


if __name__ == "__main__":
    main()
