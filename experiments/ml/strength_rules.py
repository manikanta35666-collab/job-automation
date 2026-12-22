"""Rule-based requirement strength for the hybrid configuration.

Hybrid = ML decides WHETHER a unit is a qualification; Python rules decide
mandatory / preferred / mixed. Strength comes from the parser's own projected
prediction (rules_v1_1) when the parser also saw a qualification there;
otherwise from the same cue logic jd_extraction.extract applies (OPTIONAL /
REQUIRED phrases plus the section implied by the nearest heading).

No labels are used, so this adds no leakage to the out-of-fold evaluation.
"""
from jd_extraction import OPTIONAL, REQUIRED, heading_kind

RULE_COLUMN = "rules_v1_1"


def cue_strength(text, heading):
    """Mirror jd_extraction.extract's mandatory/preferred/mixed decision for one unit."""
    section = heading_kind(heading) if heading else None
    if OPTIONAL.search(text):
        if REQUIRED.search(text) or (section == "mandatory" and not OPTIONAL.match(text)):
            return "mixed"
        return "preferred"
    if section == "mandatory" or REQUIRED.search(text):
        return "mandatory"
    if section == "preferred":
        return "preferred"
    return "unspecified"


def rule_strength(example, rule_prediction=None):
    """Return (strength, source). source is 'parser_projection' or 'cue_fallback'."""
    if rule_prediction and rule_prediction.get("semantic_label") == "qualification" and rule_prediction.get("requirement_strength"):
        return rule_prediction["requirement_strength"], "parser_projection"
    return cue_strength(example.text, example.heading), "cue_fallback"
