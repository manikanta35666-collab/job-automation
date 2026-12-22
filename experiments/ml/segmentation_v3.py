"""Versioned segmentation migration v3 for units the annotators could not label.

Scope: only (a) units labelled mixed_content and (b) German abbreviation
fragments ("z." + "B." from "z. B.", also u. a., d. h., s. o.). Every other unit
keeps its v1/v2 ID and label. New units get IDs derived from their parent IDs and
exact offsets, carry parent links, and are exported WITHOUT labels for annotation.

Split rules for a mixed_content unit (applied in order, offsets exact):
  A. inline section headings (the jd_extraction heading vocabulary plus extra
     flattened-ATS headings), each heading becoming its own child;
  B. English units over 200 characters: bullet boundaries lost in flattening,
     i.e. "<lowercase word> <Capitalised bullet starter>", where the starter is a
     common requirement/duty opener (Own, Lead, Strong, Experience, ...).
Merge rule for abbreviation fragments: a unit ending in "z." / "u." / "d." / "s."
followed by a unit starting "B." / "a." / "h." / "o." merges with the next
unit(s) into one child whose parents are all merged units.
"""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from jd_extraction import HEADINGS

SCHEMA = "annotation-units-v3"
EXTRA_HEADINGS = (r"next steps|how we hire|our hiring process|working here you can expect to|employment type\s*:|"
                  r"location\s*:|about the job|about you|who you are|your toolkit|you'?ll be great for this role if\s*:?|"
                  r"what you(?:'| wi)ll get|what we offer|why join\b[^.:]{0,40}|benefits\s*:|über (?:uns|[A-ZÄÖÜ][\w-]+)|"
                  r"was dich erwartet|was wir dir bieten|deine aufgaben|dein profil|das bringst du mit|wir bieten|"
                  r"(?:ihre |deine )?aufgaben|deine tätigkeiten|(?:diese |deine |ihre )?qualifikation(?:en)?|ihr profil|"
                  r"ein plus, aber kein muss|so startest du|womit du arbeitest|wofür wir stehen|das bieten wir(?: dir)?|"
                  r"was wir bieten|bewirb dich|additional information|informationen über [^.:]{0,40}?(?= [A-ZÄÖÜ])|"
                  r"what you(?:'| wi)ll do|what you bring|your mission|your profile|nice to have")
HEADING_RE = re.compile(r"(?<![\w-])(?:" + "|".join(HEADINGS.values()) + "|" + EXTRA_HEADINGS + r")(?:\s*[:?])?(?=\s|$)", re.I)
STARTERS = ("Own|Lead|Manage|Define|Drive|Work|Partner|Collaborate|Build|Develop|Shape|Run|Ensure|Translate|Analy[sz]e|"
            "Support|Coordinate|Deliver|Create|Design|Identify|Prioriti[sz]e|Monitor|Track|Present|Champion|Establish|"
            "Strong|Experience|Excellent|Proven|Fluent|Bachelor|Master|Degree|Ability|Familiarity|Knowledge|Hands-on|"
            "Deep|Solid|Background|Comfort|Comfortable|Passion|Curiosity|Nice|Bonus|Ideally|Fluency|Native|"
            "Competitive|Flexible|Hybrid|Remote|Paid|Annual|Learning|Health|Pension|Equity|Relocation")
BULLET_RE = re.compile(r"(?<=[a-z0-9)%])\s+(?=(?:" + STARTERS + r")\b)")
ABBR_END = re.compile(r"(?:^|\s)(?:z|u|d|s)\.$")
ABBR_START = re.compile(r"^(?:B|a|h|o)\.(?:\s|$)")


def digest(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def child_id(parents, a, b):
    return digest(f"{SCHEMA}|{'+'.join(parents)}|{a}|{b}")


def _trim(text, a, b):
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def english(text):
    words = re.findall(r"[a-zA-ZäöüÄÖÜß]+", text.lower())
    en = sum(w in {"the", "and", "with", "you", "your", "our", "of", "to", "in", "for"} for w in words)
    de = sum(w in {"und", "der", "die", "das", "du", "dein", "wir", "mit", "für", "von"} for w in words)
    return en > de


def heading_context(text, m):
    """A flattened heading starts capitalised and is followed by ':', a capital, a bullet, or the end."""
    if not text[m.start()].isupper():
        return False
    if m.group().rstrip().endswith((":", "?")):
        return True
    rest = text[m.end():].lstrip()
    return not rest or rest[0].isupper() or rest[0] in "•-–·▪●◦*"


def split_unit(unit):
    """Return [(start, end, rule)] in absolute offsets; one tuple when no rule applies."""
    text, base = unit["text"], unit["start"]
    cuts = set()
    for m in HEADING_RE.finditer(text):
        if not heading_context(text, m):
            continue
        if m.start() > 0:
            cuts.add(m.start())
        if m.end() < len(text):
            cuts.add(m.end())
    rule = "A" if cuts else ""
    if len(text) > 200 and english(text):
        extra = {m.end() for m in BULLET_RE.finditer(text)}
        if extra - cuts:
            rule += "B"
        cuts |= extra
    pieces, prev = [], 0
    for c in sorted(cuts) + [len(text)]:
        a, b = _trim(text, prev, c)
        if a < b:
            pieces.append((base + a, base + b))
        prev = c
    if len(pieces) <= 1:
        return [(unit["start"], unit["end"], "")]
    return [(a, b, rule) for a, b in pieces]


def migrate(units, labels, normalized_text):
    """units: list of unit dicts (one JD, any order). labels: unit_id -> label row.

    normalized_text: job_id -> frozen normalized JD text (offsets refer to it).
    Returns (children, report). Children never carry labels.
    """
    by_job = {}
    for u in units:
        by_job.setdefault(u["job_id"], []).append(u)
    children, stats = [], Counter()
    for job, us in by_job.items():
        us.sort(key=lambda u: u["start"])
        text = normalized_text[job]
        i = 0
        while i < len(us):
            u = us[i]
            # Merge "z." + "B. ..." style fragments (possibly chained).
            if ABBR_END.search(u["text"].strip()) and i + 1 < len(us) and ABBR_START.match(us[i + 1]["text"].strip()):
                group = [u, us[i + 1]]
                j = i + 2
                # A bare fragment ("B.") means the real continuation is the following unit.
                if len(us[i + 1]["text"].strip()) <= 3 and j < len(us):
                    group.append(us[j])
                    j += 1
                a, b = group[0]["start"], group[-1]["end"]
                parents = [g["unit_id"] for g in group]
                children.append(_child(job, parents, a, b, text, "merge_abbreviation", group, labels))
                stats["merged_abbreviation_pairs"] += 1
                i = j
                continue
            if labels.get(u["unit_id"], {}).get("semantic_label") == "mixed_content":
                pieces = split_unit(u)
                if len(pieces) > 1:
                    stats["mixed_split"] += 1
                    stats[f"rule_{pieces[0][2]}"] += 1
                    for a, b, rule in pieces:
                        children.append(_child(job, [u["unit_id"]], a, b, text, f"split_{rule}", [u], labels))
                else:
                    stats["mixed_unsplittable"] += 1
            i += 1
    for c in children:
        if normalized_text[c["job_id"]][c["start"]:c["end"]] != c["text"]:
            raise ValueError(f"Offset mismatch for child of {c['parent_unit_ids']}")
    # Children of one parent must exactly cover the parent's non-space characters.
    by_parent = {}
    for c in children:
        if c["migration_rule"].startswith("split"):
            by_parent.setdefault(c["parent_unit_ids"][0], []).append(c)
    parent_text = {u["unit_id"]: u["text"] for u in units}
    for pid, cs in by_parent.items():
        if "".join(parent_text[pid].split()) != "".join("".join(c["text"].split()) for c in sorted(cs, key=lambda c: c["start"])):
            raise ValueError(f"Children do not cover parent {pid}")
    stats["children"] = len(children)
    stats["mixed_total"] = sum(1 for l in labels.values() if l.get("semantic_label") == "mixed_content")
    return children, dict(stats)


def _child(job, parents, a, b, text, rule, group, labels):
    first = group[0]
    return {"unit_id": child_id(parents, a, b), "schema": SCHEMA, "job_id": job, "dataset_id": first["dataset_id"],
            "parent_unit_ids": parents, "parent_dataset_id": first["dataset_id"], "migration_rule": rule,
            "start": a, "end": b, "text": text[a:b], "company": first.get("company", ""), "title": first.get("title", ""),
            "parent_notes": " | ".join(labels.get(p["unit_id"], {}).get("notes", "") for p in group).strip(" |"),
            "semantic_label": "", "requirement_strength": "", "critical": "", "notes": ""}


def write_exports(children, report, out):
    import csv
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fields = ["unit_id", "parent_unit_ids", "parent_dataset_id", "job_id", "company", "title", "migration_rule",
              "start", "end", "text", "parent_notes", "semantic_label", "requirement_strength", "critical", "notes"]
    from export_annotations import safe_cell
    with (out / "v3_children_for_annotation.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for c in children:
            row = {**c, "parent_unit_ids": "+".join(c["parent_unit_ids"])}
            w.writerow({k: safe_cell(row.get(k, "")) for k in fields})
    (out / "v3_children.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in children), encoding="utf-8")
    manifest = {"schema": SCHEMA, **report,
                "policy": "Only mixed_content units and abbreviation fragments are migrated. Parent IDs and labels are "
                          "unchanged; children have no labels until annotated. When children are labelled, they replace "
                          "their parents in training and evaluation; unsplittable mixed units stay excluded.",
                "children_sha256": digest("".join(sorted(c["unit_id"] for c in children)))}
    (out / "v3_migration_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main():
    """CLI: python -m experiments.ml.segmentation_v3 (reads blind units, draft labels and the frozen snapshot)."""
    import argparse
    from evaluate_extraction import load_jsonl, read_label_csv
    ap = argparse.ArgumentParser()
    ap.add_argument("--units", nargs="+", default=["annotation_blind/annotation_units.jsonl", "expansion_blind/annotation_units.jsonl"])
    ap.add_argument("--labels", nargs="+", default=["annotation_drafts/development_ai_draft.csv",
                                                    "experiments/ml/annotations/expansion_70_ai_draft_v1.csv"])
    ap.add_argument("--frozen", default="frozen_v1171/all_extractions.jsonl")
    ap.add_argument("--out", default="segmentation_v3")
    a = ap.parse_args()
    units = [u for p in a.units for u in load_jsonl(p)]
    labels = {r["unit_id"]: r for p in a.labels for r in read_label_csv(p)}
    jobs = {u["job_id"] for u in units}
    norm = {}
    for line in Path(a.frozen).read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec["Job ID"] in jobs:  # only development JDs are read
            norm[rec["Job ID"]] = rec["extraction"]["normalized_text"]
    children, stats = migrate(units, labels, norm)
    print(json.dumps(write_exports(children, stats, a.out), indent=2))


if __name__ == "__main__":
    main()
