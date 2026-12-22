"""Review severity policy for local extraction (review-v1).

critical       blocks automatic decisions for the JD (human must look first)
warning        processing may continue, shown to the reviewer
informational  logged only

Principle: uncertainty that can change an eligibility or mandatory-requirement decision is
critical; uncertainty about requirement strength or segmentation is a warning; uncertainty
about nonessential text is informational. Source-integrity and eligibility signals are never
downgraded to reduce the review rate.

The only tuned value is LOW_CONFIDENCE (training-only OOF calibration, see calibrate.py).
"""
import re

from experiments.ml.engine import logic
from experiments.ml.engine.logic import STRONG_REQUIREMENT
from jd_extraction import REQUIRED

POLICY_VERSION = "review-v1"
LOW_CONFIDENCE = 0.6  # chosen by calibrate.py rule on training-only OOF runs (review_calibration.json)
ELIGIBILITY_CUE = re.compile(r"\b(?:fluent|proficiency|work authori[sz]ation|visa|relocat\w*|on.site|office days|years? of experience|"
                             r"[abc][12]\s+(?:german|english)|(?:german|english)\s+[abc][12]|deutsch\w*|german|"
                             r"\d\s*(?:days?|tage)\s+(?:a|per|pro|die)\s+(?:week|woche)|vor ort|arbeitserlaubnis|aufenthalt\w*)\b", re.I)
# Offers to the candidate ("relocation support", "visa sponsorship", "on-site babysitter") mention eligibility
# words but are not conditions.
OFFER = re.compile(r"\b(?:support\w*|sponsor\w*|package|we (?:offer|provide|help|welcome)|offer\w*|budget|allowance|benefit\w*|"
                   r"ticket|membership|unterstütz\w*|bieten|zuschuss)\b", re.I)
GENERIC_CUE = re.compile(r"\b(?:must|required|essential|minimum|mandatory|zwingend|erforderlich|voraussetzung)\b", re.I)
SEVERITY = {
    # critical
    "source_integrity_failure": "critical", "no_requirements_extracted": "critical", "no_mandatory_requirements": "critical",
    "ignored_unit_with_eligibility_cue": "critical", "conditional_eligibility_alternative": "critical",
    "language_requirement_uncertain": "critical", "eligibility_strength_uncertain": "critical",
    # warning
    "ignored_unit_with_requirement_cue": "warning", "low_confidence_requirement": "warning",
    "low_confidence_on_requirement_like_text": "warning", "unresolved_mixed_strength": "warning",
    "requirement_cue_override": "warning", "eligibility_outside_requirement_section": "warning",
    "section_demoted_qualification": "warning", "long_requirement": "warning", "bilingual_jd": "warning",
    "language_unknown": "warning", "explicit_negation": "warning", "strength_unspecified": "warning",
    "eligibility_marked_optional": "warning",
    # informational
    "low_confidence_nonessential": "informational", "low_confidence_confirmed_strength": "informational",
    "ignored_unit_with_offer_cue": "informational", "heuristic_bullet_split": "informational",
    "equivalent_alternative_allowed": "informational", "quote_split_across_source_units": "informational",
}
RANK = {"critical": 0, "warning": 1, "informational": 2}


def flag(reason, scope, detail=None):
    return {"reason": reason, "severity": SEVERITY[reason], "scope": scope, **({"detail": detail} if detail else {})}


def assess(result, adapted=None, error=None, low_confidence=None):
    """Return {"level", "flags", "counts"} for one JD. adapted: v94_adapter.adapt() output or None."""
    t = LOW_CONFIDENCE if low_confidence is None else low_confidence
    flags = []
    if error is not None:
        reason = "no_requirements_extracted" if "No hiring requirements" in str(error) else "source_integrity_failure"
        flags.append(flag(reason, "jd", str(error)[:200]))
    if result is not None:
        if result["language"] == "mixed":
            flags.append(flag("bilingual_jd", "jd"))
        if result["language"] == "unknown":
            flags.append(flag("language_unknown", "jd"))
        if result["requirements"] and not any(r["strength"] == "mandatory" for r in result["requirements"]):
            flags.append(flag("no_mandatory_requirements", "jd"))
        for u in result["units"]:
            scope = f"unit:{u['index']}"
            cue = bool(STRONG_REQUIREMENT.search(u["text"]) or REQUIRED.search(u["text"]) or ELIGIBILITY_CUE.search(u["text"]))
            low = u["confidence"] < t
            if u["semantic_label"] == "qualification":
                if low and (u["requirement_strength"] != "mandatory" or u.get("eligibility")):
                    flags.append(flag("low_confidence_requirement", scope))
                elif low:
                    flags.append(flag("low_confidence_confirmed_strength", scope))
                if "requirement_cue_override" in u["sources"]:
                    flags.append(flag("requirement_cue_override", scope))
                if "eligibility_condition_outside_requirement_section" in u["review_reasons"]:
                    flags.append(flag("eligibility_outside_requirement_section", scope))
                if "long_unit_possible_mixed_content" in u["review_reasons"]:
                    flags.append(flag("long_requirement", scope))
                if u["requirement_strength"] in ("unspecified", ""):
                    flags.append(flag("strength_unspecified", scope))
                elig = u.get("eligibility")
                if elig and elig.get("strength") == "preferred" and elig["type"] in ("office_attendance", "location", "work_authorization"):
                    flags.append(flag("eligibility_marked_optional", scope, elig["type"]))
                if elig:
                    if elig.get("alternative"):
                        flags.append(flag("conditional_eligibility_alternative", scope, elig["type"]))
                    atoms = [r for r in result["requirements"] if r["unit_index"] == u["index"]]
                    if not atoms or all(r["strength"] not in ("mandatory", "preferred", "not_required") for r in atoms):
                        reason = "language_requirement_uncertain" if elig["type"] == "language" else "eligibility_strength_uncertain"
                        flags.append(flag(reason, scope, elig["type"]))
            else:
                if "section_override" in u["sources"]:
                    flags.append(flag("section_demoted_qualification", scope))
                elif low and cue:
                    flags.append(flag("low_confidence_on_requirement_like_text", scope))
                elif low:
                    flags.append(flag("low_confidence_nonessential", scope))
            if u.get("segment_rule", "").startswith("split_B"):
                flags.append(flag("heuristic_bullet_split", scope))
        for r in result["requirements"]:
            scope = f"requirement:{r['requirement_id']}"
            if r["strength"] == "mixed":
                flags.append(flag("unresolved_mixed_strength", scope))
            if r["negated"]:
                flags.append(flag("explicit_negation", scope))
            if r["logic"]["equivalent_allowed"]:
                flags.append(flag("equivalent_alternative_allowed", scope))
            if r["languages"] and r["strength"] not in ("mandatory", "preferred", "not_required"):
                flags.append(flag("language_requirement_uncertain", scope))
    if adapted is not None:
        ext = adapted["extraction"]
        for w in ext["ignored_requirement_cues"]:
            elig = logic.eligibility(w["text"])
            if elig and elig["strength"] == "mandatory" and not OFFER.search(w["text"]):
                reason = "ignored_unit_with_eligibility_cue"
            elif OFFER.search(w["text"]) and not GENERIC_CUE.search(w["text"]):
                reason = "ignored_unit_with_offer_cue"
            else:
                reason = "ignored_unit_with_requirement_cue"
            flags.append(flag(reason, f"source_unit:{w['unit_id']}"))
        if any(m.get("split_across_source_units") for m in adapted["local_metadata"].values()):
            flags.append(flag("quote_split_across_source_units", "jd"))
    level = min((f["severity"] for f in flags), key=RANK.get, default="none")
    counts = {s: sum(f["severity"] == s for f in flags) for s in RANK}
    return {"policy": POLICY_VERSION, "level": level, "blocks_automatic_decisions": level == "critical",
            "flags": flags, "counts": counts}
