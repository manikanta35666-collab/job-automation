"""Separate skill/experience requirements from eligibility conditions in error reports.

Gold qualification units are tagged by keyword rules into one primary type:
work_authorization, office_attendance, location, travel, language (all
eligibility conditions the V11.7.2 eligibility engine must handle) or
skill_experience. Tags are heuristic and listed in the report so they can be
audited; they never change a gold label or a prediction.
"""
import re
from collections import Counter, defaultdict

ELIGIBILITY_TYPES = {
    "work_authorization": r"right to work|work(?:ing)?\s+(?:permit|authori[sz]ation)|authori[sz]ed to work|\bvisa\b|sponsorship|citizenship|citizen\b|security clearance|\bclearance\b|eligib\w+ to work|arbeitserlaubnis|aufenthaltstitel",
    "office_attendance": r"\bon[- ]?site\b|\bin[- ]office\b|office (?:attendance|presence)|\bdays? (?:per|a|each) week\b|\bhybrid\b|from (?:our|the) (?:\w+ )?office|\bin[- ]person\b|präsenz",
    "location": r"\blocations?\s*:|\bbased in\b|\brelocat\w*|\blocated in\b|\breside\w*|commut\w+|\blive in\b|permitted (?:remote )?locations?|\btime ?zones?\b|\bremote (?:from|within|in)\b",
    "travel": r"\btravel\w*\b|reisebereitschaft|dienstreise",
    "language": r"\b(?:english|german|deutsch|englisch|french|spanish|dutch|italian|polish|portuguese)\b|language (?:skills|proficiency)|\bfluen(?:t|cy)\b|\b[abc][12]\b level",
}
ORDER = ("work_authorization", "office_attendance", "location", "travel", "language")
COMPILED = {k: re.compile(v, re.I) for k, v in ELIGIBILITY_TYPES.items()}


def requirement_type(text):
    for kind in ORDER:
        if COMPILED[kind].search(text):
            return kind
    return "skill_experience"


def is_mandatory(label):
    return label["semantic_label"] == "qualification" and label["requirement_strength"] in ("mandatory", "mixed")


def breakdown(units, gold, merged, snippet=160):
    """Per model and requirement type: qualification recall, mandatory recall, missed critical units."""
    by_id = {u["unit_id"]: u for u in units}
    preds = {r["unit_id"]: r["models"] for r in merged}
    resolved = {u: g for u, g in gold.items() if g["semantic_label"] == "qualification"}
    types = {u: requirement_type(by_id[u]["text"]) for u in resolved}
    models = sorted(next(iter(preds.values())))
    out = {"type_support": dict(Counter(types.values())),
           "eligibility_types": list(ORDER),
           "tagging": "keyword heuristic on gold qualification text; audit before relying on it",
           "models": {}}
    for m in models:
        rows = defaultdict(lambda: {"qualifications": 0, "detected": 0, "mandatory": 0, "mandatory_detected": 0,
                                    "critical": 0, "critical_missed": 0, "missed_critical_units": []})
        for u, g in resolved.items():
            p = preds[u][m]
            for key in (types[u], "ALL_ELIGIBILITY" if types[u] != "skill_experience" else "ALL_SKILL_EXPERIENCE"):
                r = rows[key]
                r["qualifications"] += 1
                r["detected"] += p["semantic_label"] == "qualification"
                if is_mandatory(g):
                    r["mandatory"] += 1
                    r["mandatory_detected"] += is_mandatory(p)
                if g["critical"] == "yes":
                    r["critical"] += 1
                    if not is_mandatory(p):
                        r["critical_missed"] += 1
                        if key == types[u]:
                            r["missed_critical_units"].append({"unit_id": u, "job_id": by_id[u]["job_id"],
                                                               "predicted": p["semantic_label"],
                                                               "text": by_id[u]["text"][:snippet]})
        for r in rows.values():
            r["qualification_recall"] = r["detected"] / r["qualifications"] if r["qualifications"] else None
            r["mandatory_recall"] = r["mandatory_detected"] / r["mandatory"] if r["mandatory"] else None
            r["critical_mandatory_recall"] = 1 - r["critical_missed"] / r["critical"] if r["critical"] else None
        out["models"][m] = dict(sorted(rows.items()))
    return out
