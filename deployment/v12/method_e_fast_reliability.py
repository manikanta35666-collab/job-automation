"""Conservative, offline-testable validation and admission recovery for Fast.
No evidence fabrication, fuzzy JD matching, billing overrides or automatic reruns.
"""
import copy
import re
from contextlib import contextmanager


def require(ok, message):
    if not ok:
        raise ValueError(message)


# Only typographic differences: punctuation is not removed and words are never
# inserted, reordered, case-folded or substituted. Preserve exact source offsets.
_TRANSLATE = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"',
                           "\u201d": '"', "\u2010": "-", "\u2011": "-",
                           "\u2013": "-", "\u2014": "-"})


def canonical_offsets(text):
    chars, offsets = [], []
    for i, char in enumerate(text):
        if char.isspace():
            if not chars or chars[-1] == " ":
                continue
            char = " "
        chars.append(char.translate(_TRANSLATE))
        offsets.append(i)
    if chars and chars[-1] == " ":
        chars.pop()
        offsets.pop()
    return "".join(chars), offsets


def exact_anchor(quote, jd):
    if not isinstance(quote, str) or not quote.strip():
        return None
    if quote in jd:
        return quote
    canonical, offsets = canonical_offsets(jd)
    needle, _ = canonical_offsets(quote)
    if not needle:
        return None
    hits = []
    start = canonical.find(needle)
    while start != -1:
        end = start + len(needle)
        # Do not recover a fragment from the middle of a word.
        left_ok = start == 0 or not (canonical[start-1].isalnum() and needle[0].isalnum())
        right_ok = end == len(canonical) or not (canonical[end].isalnum() and needle[-1].isalnum())
        if left_ok and right_ok:
            hits.append(jd[offsets[start]:offsets[end-1]+1])
        start = canonical.find(needle, start+1)
    return hits[0] if len(hits) == 1 else None


def repair_anchors(criteria, jd):
    require(isinstance(criteria, list), "Invalid screening checklist")
    fixed = copy.deepcopy(criteria)
    unresolved = []
    for row in fixed:
        require(isinstance(row, dict) and isinstance(row.get("id"), str), "Invalid screening criterion")
        anchor = exact_anchor(row.get("jd_text"), jd)
        if anchor is None:
            unresolved.append(row["id"])
        else:
            row["jd_text"] = anchor
    return fixed, unresolved


def apply_anchor_corrections(criteria, unresolved, corrections, jd):
    require(isinstance(corrections, list) and len(corrections) == len(unresolved),
            "Incomplete anchor recovery")
    expected = set(unresolved)
    by_id = {}
    for row in corrections:
        require(isinstance(row, dict) and set(row) == {"id", "jd_text"}, "Invalid anchor correction")
        ident = row["id"]
        require(isinstance(ident, str) and ident in expected and ident not in by_id, "Invalid recovery ID")
        anchor = exact_anchor(row["jd_text"], jd)
        require(anchor is not None, "Recovered anchor is not verbatim JD text")
        by_id[ident] = anchor
    require(set(by_id) == expected, "Missing recovered anchor")
    return [{**row, "jd_text": by_id[row["id"]]} if row["id"] in by_id else copy.deepcopy(row)
            for row in criteria]


def sanitize_semantic(answer, criteria, data, direct=()):
    """Downgrade suspect rows, never grant new supported status or source IDs.
    Remove affected skills from ranking unless independently supported or exact.
    Structural corruption (missing/duplicate/unknown requirement IDs) still holds.
    """
    require(isinstance(answer, dict) and set(answer) == {"matches", "ranked_skills"}, "Invalid semantic skill plan schema")
    ids = {c["id"] for c in criteria if c["classification"] != "eligibility"}
    require(isinstance(answer["matches"], list) and len(answer["matches"]) == len(ids), "Incomplete semantic skill plan")
    require(isinstance(answer["ranked_skills"], list) and all(isinstance(s, str) for s in answer["ranked_skills"]), "Invalid ranked skills")
    approved, evidence = data["skills"], data["evidence"]
    fixed = copy.deepcopy(answer)
    seen, suspect, independently_supported, diagnostics = set(), set(), set(direct), []
    for row in fixed["matches"]:
        require(isinstance(row, dict) and set(row) == {"requirement_id", "status", "skills", "evidence_ids", "reason"}, "Invalid semantic skill row")
        ident = row["requirement_id"]
        require(isinstance(ident, str) and ident in ids and ident not in seen, "Duplicate or invalid requirement")
        seen.add(ident)
        require(row["status"] in ("supported", "transferable", "unconfirmed"), "Invalid semantic status")
        require(isinstance(row["reason"], str) and 0 < len(row["reason"]) <= 600, "Invalid semantic reason")
        require(all(isinstance(row[k], list) and all(isinstance(x, str) for x in row[k]) for k in ("skills", "evidence_ids")), "Invalid semantic source shape")
        invalid = (len(row["skills"]) > 12 or len(row["evidence_ids"]) > 12 or
                   any(s not in approved for s in row["skills"]) or
                   any(i not in evidence for i in row["evidence_ids"]) or
                   len(set(row["skills"])) != len(row["skills"]) or
                   len(set(row["evidence_ids"])) != len(row["evidence_ids"]) or
                   (row["status"] != "unconfirmed" and not row["evidence_ids"]) or
                   (row["status"] == "unconfirmed" and bool(row["skills"] or row["evidence_ids"])))
        if invalid:
            suspect.update(row["skills"])
            diagnostics.append({"requirement_id": ident, "original_status": row["status"], "action": "downgraded_unconfirmed"})
            row.update(status="unconfirmed", skills=[], evidence_ids=[], reason="No valid source-linked mapping; not credited as demonstrated.")
        elif row["status"] == "supported":
            independently_supported.update(row["skills"])
    excluded = suspect - independently_supported
    ranked = list(dict.fromkeys(s for s in fixed["ranked_skills"] if s in approved and s not in excluded))[:44]
    if ranked != fixed["ranked_skills"]:
        diagnostics.append({"action": "filtered_ranked_skills", "removed_count": len(fixed["ranked_skills"]) - len(ranked)})
    fixed["ranked_skills"] = ranked
    return fixed, diagnostics


# A BudgetDeferred admission rejection is pre-provider; do not retry quota,
# unknown transport errors, uncertain charges, or a request already admitted.
_SMALLER_CAPS = {"method_e_requirements_v2": 4200,
                 "method_e_requirements_v2_anchor_recovery": 1800,
                 "method_e_fast_semantic_skills_v1": 3200,
                 "method_e_fast_semantic_skills_v2": 3600,
                 "method_e_ats_first_draft_v1": 3600,
                 "method_e_structural_repair_v1": 3600}


def smaller_admission_cap(name, cap, exc, deferred_type):
    if not isinstance(exc, deferred_type) or "request would exceed configured admission limit" not in str(exc).casefold():
        return None
    smaller = _SMALLER_CAPS.get(name)
    return smaller if smaller is not None and smaller < cap else None


@contextmanager
def admission_recovery(u):
    original = u.cached_response
    def wrapped(pipe, p, name, job, data, prompt, body, cap=5200, schema=None, model=None):
        try:
            return original(pipe, p, name, job, data, prompt, body, cap, schema, model)
        except p.ac.BudgetDeferred as exc:
            smaller = smaller_admission_cap(name, cap, exc, p.ac.BudgetDeferred)
            if smaller is None:
                raise
            print("Fast admission recovery:", name, "output cap", cap, "->", smaller, flush=True)
            return original(pipe, p, name, job, data, prompt, body, smaller, schema, model)
    u.cached_response = wrapped
    try:
        yield
    finally:
        u.cached_response = original
