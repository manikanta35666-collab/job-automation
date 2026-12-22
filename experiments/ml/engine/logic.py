"""Post-classifier extraction logic (label-free, fixed in code).

Applied after the frozen Config C classifiers. The classifiers themselves are not changed.
Three layers, each recording why it fired so every change is reviewable:

  1. Eligibility v2: explicit candidate conditions anywhere in the JD (language, work
     authorisation, office attendance, location, travel), incl. conditional alternatives
     such as "hybrid at an office, or remote if none is nearby".
  2. Requirement cue override: strongly requirement-shaped sentences that the classifier
     put under responsibility/company/other/benefits/heading become qualifications.
  3. Strength v2: "X, ideally Y" is mixed rather than preferred; negated optional cues
     ("kein 'nice to have'") and explicit prerequisite verbs ("setzt ... voraus") are mandatory.
"""
import re

from experiments.ml import eligibility_rules
from experiments.ml.strength_rules import cue_strength
from jd_extraction import REQUIRED, heading_kind

OFFICE = r"(?:office|offices|büro|campus|on[- ]?site|in[- ]person|vor ort|standort|niederlassung\w*|hub|headquarters|hq)"
NUM = r"(?:\d|one|two|three|four|five|zwei|drei|vier|fünf)"
ELIGIBILITY_EXTRA = {
    "office_attendance": [
        rf"\bhybrid\b[^.;\n]{{0,80}}\b{NUM}\s*(?:\+\s*)?(?:days?|tage?)\b",
        rf"\b{NUM}\s*(?:\+\s*)?(?:days?|tage?)\s+(?:a|per|each|pro|die|in der)\s+(?:week|woche)\b[^.;\n]{{0,60}}\b{OFFICE}"
        rf"|\b{OFFICE}\b[^.;\n]{{0,80}}\b{NUM}\s*(?:\+\s*)?(?:days?|tage?)\s+(?:a|per|each|pro|die|in der)\s+(?:week|woche)\b",
        rf"\b{NUM}\s*(?:\+\s*)?(?:days?|tage?)\s+(?:of\s+)?in[- ]office",
        rf"\b{NUM}\s*\+\s*{NUM}\s+hybrid\b",
        rf"\b(?:dedicated|fixed|set)\s+(?:office\s+)?day\b[^.;\n]{{0,40}}\b(?:each|every|per|a)\s+week",
        rf"\b(?:wir arbeiten|we work)\b[^.;\n]{{0,40}}\b(?:aus|from|in|at)\s+unserem\s+büro|\b(?:we work|we're|we are)\b[^.;\n]{{0,25}}\b(?:from|in|at) our\s+{OFFICE}",
        rf"\bin anbindung an\b[^.;\n]{{0,40}}\b{OFFICE}",
    ],
    "location": [
        r"^\s*(?:location|locations|standort|arbeitsort|einsatzort|based in)\s*:",
        r"\b(?:this|the)\s+(?:role|position|job|stelle|opportunity)\b[^.;\n]{0,25}\b(?:is|will be|can be)\b[^.;\n]{0,20}\b(?:based|located|available)\s+in\b",
        r"\b(?:role|position|stelle)\b[^.;\n]{0,10}\b(?:based|located)\s+in\b",
        r"^\s*based in\s+[A-ZÄÖÜ]",
        rf"\b(?:looking for|seeking|hiring)\b[^.;\n]{{0,60}}\bin our\s+[A-ZÄÖÜ][\w-]+(?:\s+(?:or|and|oder|und)\s+[A-ZÄÖÜ][\w-]+)?\s+{OFFICE}",
        rf"\((?:[A-ZÄÖÜ][\w-]+(?:er)?\s+)?{OFFICE}\b[^)]{{0,25}}hybrid\)",
    ],
}
EXTRA = {k: [re.compile(p, re.I | re.M) for p in v] for k, v in ELIGIBILITY_EXTRA.items()}
ALTERNATIVE = re.compile(r"\b(?:or|oder)\s+(?:alternativ\w*\s+|alternatively\s+|fully\s+)?(?:\w+\s+){0,2}(?:remote|home ?office|mobil\w*)\b", re.I)

STRONG_REQUIREMENT = re.compile(
    r"\b(?:this role requires|the role requires|requires? (?:deep|strong|solid|proven|hands-on|excellent)|we need [\w ,]{0,40}(?:skills|experience|knowledge)|"
    r"must[- ]have|you must|is (?:required|essential|mandatory|a must)|are (?:required|essential|mandatory)|proven track record|"
    r"you have (?:\w+ ){0,3}(?:built|shipped|led|launched|owned|worked|coded|managed|delivered|experience)|"
    r"you(?:'ve| have) (?:a|an) (?:degree|bachelor|master)|graduated (?:from )?(?:a|an)\b[^.;\n]{0,40}(?:university|college|school|hochschule)|degree in|"
    r"du hast (?:\w+ ){0,8}(?:entwickelt|gearbeitet|verantwortet|gesammelt|aufgebaut|geführt|umgesetzt|erfahrung)|"
    r"wir erwarten|setzt [^.;\n]{0,80}voraus|voraussetzung|essenziell|zwingend|unabdingbar|erforderlich)\b", re.I)
REQUIREMENT_HEADINGS = re.compile(
    r"\b(?:requirements?|qualifications?|what you bring|who you are|about you|your profile|you have|what we(?:'re| are) looking for|"
    r"skills|was (?:du|sie) mitbring\w*|dein profil|ihr profil|was wir suchen|anforderungen|das bringst du mit)\b", re.I)
SECTION_DEMOTE = {"benefits": "benefits", "company": "company", "legal": "legal", "process": "process"}
OVERRIDABLE = {"responsibility", "company", "other", "benefits", "heading"}

SOFT_OPTIONAL_MID = re.compile(
    r"[,(;–-]\s*(?:and\s+|und\s+)?(?:ideally|preferably|idealerweise|vorzugsweise|optimalerweise|bonus if|"
    r"[\w ]{1,30}\b(?:is|are|would be) a (?:big |strong |great )?plus|[\w ]{1,30}\bvon vorteil)", re.I)
NEGATED_OPTIONAL = re.compile(r"\b(?:kein|keine|not an?|no)\s+[\"'„“”]?(?:nice[- ]to[- ]have|optional|bonus|plus)\b", re.I)
PREREQUISITE = re.compile(r"\b(?:setzt [^.;\n]{0,80}voraus|voraussetzung|we expect|wir erwarten|essenziell|essential|"
                          r"zwingend|must|required|unabdingbar|is the core|ist der kern)\b", re.I)


REMOTE_BENEFIT_ONLY = re.compile(r"^\s*(?:we are )?flexib\w*\W*$", re.I)
REMOTE_BENEFIT = re.compile(r"\b(?:home ?office|from home|remote|mobil\w* arbeit\w*|flexib\w*)\b", re.I)
HEADING_ONLY = re.compile(r"^\s*[\w &/'’-]{1,40}[:?]\s*$")


LOCATION_HEADING = re.compile(r"^\s*(?:job\s+)?(?:location|locations|standort|arbeitsort|einsatzort|office location)\s*:?\s*$", re.I)


def eligibility(text, heading=""):  # heading: the immediately preceding line
    """Return {"type", "strength", "alternative", "rule"} or None."""
    if HEADING_ONLY.match(text):
        return None
    # "Location:" segmented as its own heading line, value on the next unit.
    if heading and LOCATION_HEADING.match(heading) and len(text.split()) <= 15 and not REMOTE_BENEFIT_ONLY.match(text):
        return {"type": "location", "strength": "mandatory", "alternative": bool(ALTERNATIVE.search(text)) or
                bool(re.search(r"\bor\b|\boder\b", text, re.I)), "rule": "eligibility_v2_heading"}
    hit = eligibility_rules.detect(text)
    kind = hit[0] if hit else None
    strength = hit[1] if hit else None
    rule = "eligibility_v1" if hit else None
    if not hit:
        for k, patterns in EXTRA.items():
            if any(p.search(text) for p in patterns):
                # Remote/home-office allowances and "we are flexible" are benefits, not conditions,
                # unless an explicit office or location obligation is also stated.
                if REMOTE_BENEFIT.search(text) and not re.search(rf"\b{OFFICE}\b|^\s*(?:location|standort)\s*:\s*[A-ZÄÖÜ][\w-]+[,(]", text, re.I | re.M):
                    continue
                kind, rule = k, "eligibility_v2"
                strength = "preferred" if eligibility_rules.OPTIONAL.search(text) or eligibility_rules.NEGATED.search(text) else "mandatory"
                break
    if not kind:
        return None
    return {"type": kind, "strength": strength, "alternative": bool(ALTERNATIVE.search(text)), "rule": rule}


def strength(text, heading, base):
    """Refine a qualification's strength. Returns (strength, reason or None)."""
    if NEGATED_OPTIONAL.search(text):
        return "mandatory", "negated_optional_cue"
    if base == "preferred":
        if SOFT_OPTIONAL_MID.search(text) and not re.match(r"\s*(?:ideally|preferably|idealerweise|nice|bonus|plus)", text, re.I):
            return "mixed", "main_clause_with_optional_extension"
        if PREREQUISITE.search(text) and not eligibility_rules.OPTIONAL.search(text):
            return "mandatory", "explicit_prerequisite"
    if base in ("unspecified", "") and PREREQUISITE.search(text):
        return "mandatory", "explicit_prerequisite"
    return base, None


def requirement_override(text, heading, label):
    """Classifier said non-qualification but the sentence is strongly requirement-shaped."""
    if label not in OVERRIDABLE or HEADING_ONLY.match(text) or not STRONG_REQUIREMENT.search(text):
        return False
    if re.match(r"\s*(?:you(?:'ll| will)|du wirst|sie werden|in this role you will|your responsibilities)", text, re.I):
        return False
    return True


def apply(unit, label, base_strength, confidence=None):
    """Return the final prediction for one unit plus review metadata.

    unit: object with .text and .heading. label/base_strength: classifier output (Config C
    label, learned/parser strength for qualifications).
    """
    reasons, sources = [], ["classifier"]
    elig = eligibility(unit.text, getattr(unit, "previous", "") or "")  # location value directly after a "Location:" line
    if label != "qualification" and requirement_override(unit.text, unit.heading, label):
        label, base_strength = "qualification", cue_strength(unit.text, unit.heading) or "unspecified"
        sources.append("requirement_cue_override")
        reasons.append(f"classifier_said_{label}_but_requirement_cue")
    if elig:
        if label != "qualification":
            label, base_strength = "qualification", elig["strength"]
            sources.append(elig["rule"])
            reasons.append("eligibility_condition_outside_requirement_section")
        if elig["alternative"]:
            reasons.append("conditional_alternative")
    section = heading_kind(unit.heading) if unit.heading else None
    if (label == "qualification" and section in SECTION_DEMOTE and not elig and "requirement_cue_override" not in sources
            and not STRONG_REQUIREMENT.search(unit.text) and not REQUIRED.search(unit.text)):
        label = SECTION_DEMOTE[section]
        sources.append("section_override")
        reasons.append(f"qualification_under_{section}_heading_demoted")
    st = ""
    if label == "qualification":
        st, why = strength(unit.text, unit.heading, base_strength or "unspecified")
        if why:
            sources.append(why)
        if elig and elig["strength"] == "mandatory" and st in ("preferred", "unspecified"):
            st = "mandatory"
            sources.append("eligibility_strength")
    return {"semantic_label": label, "requirement_strength": st, "eligibility": elig,
            "sources": sources, "review_reasons": reasons}
