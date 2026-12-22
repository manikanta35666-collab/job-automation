"""Independent eligibility extraction over every unit of a JD, regardless of section.

Targets explicit candidate conditions that section-based classifiers miss,
e.g. office attendance listed under "What we offer". Each rule needs a
requirement-shaped phrase, not just a keyword: "German" alone never fires;
"fluent German", "German C1" or "Deutsch fließend" does. An optional cue in the
same unit ("a plus", "von Vorteil", "nice to have", "not required") makes the
condition preferred. Rules are fixed in code; they are not fitted to labels.
"""
import re

LANG = r"(?:english|german|deutsch|englisch|french|französisch|italian|italienisch|spanish|spanisch|dutch|polish)"
LEVEL = (r"(?:fluent|fluency|fluently|native|mother tongue|business[- ]fluent|business level|proficien\w*|excellent|"
         r"very good|strong|verhandlungssicher|fließend|muttersprach\w*|sehr gut\w*|gut\w*|[abc][12]\+?|c1\+)")
RULES = {
    "language": [rf"\b{LEVEL}\b[^.;\n]{{0,40}}\b{LANG}\b", rf"\b{LANG}\b[^.;\n]{{0,30}}\b{LEVEL}"],
    "work_authorization": [r"right to work", r"work(?:ing)? permit", r"\beligib\w* to work", r"authori[sz]ed to work",
                           r"(?:no|not|unable to|cannot|can't)\s+(?:\w+\s+){0,3}sponsor", r"visa sponsorship",
                           r"security clearance", r"arbeitserlaubnis", r"aufenthaltstitel"],
    "office_attendance": [r"\b(?:\d|one|two|three|four|five|zwei|drei|vier|fünf)\s*(?:\+\s*)?(?:days?|tage?|x|mal)\b[^.;\n]{0,40}"
                          r"\b(?:office|büro|on[- ]?site|in[- ]person|vor ort|standort|präsenz)",
                          r"\b(?:office|büro|on[- ]?site|vor ort)\b[^.;\n]{0,25}\b(?:\d|two|three|four|five|zwei|drei|vier|fünf)\s*"
                          r"(?:days?|tage?)\b",
                          r"\b(?:fully|100\s*%|full[- ]time)\s+(?:on[- ]?site|in[- ]office|vor ort)",
                          r"\b(?:on[- ]?site|in[- ]office|vor[- ]ort)\b[^.;\n]{0,20}\b(?:role|position|stelle|required|only)"],
    "location": [r"\b(?:must|need to|required to|should|have to)\s+(?:be\s+)?(?:based|located|living|reside)",
                 r"willing(?:ness)? to relocate", r"\brelocat\w+ to\b", r"bereitschaft zu(?:m)? umz", r"wohnsitz in"],
    "travel": [r"(?:willing\w*|ready|able|open|bereitschaft|bereit)\b[^.;\n]{0,25}\b(?:travel|reisen|dienstreisen)",
               r"reisebereitschaft", r"\btravel\b[^.;\n]{0,15}\b(?:up to|\d+\s*%|regularly|required|frequently)"],
}
OPTIONAL = re.compile(r"\b(?:a (?:big |strong |great )?plus|nice[- ]to[- ]have|preferred|bonus|ideally|von vorteil|"
                      r"wünschenswert|kein muss|not (?:required|mandatory|necessary)|optional|advantage)\b", re.I)
NEGATED = re.compile(r"\b(?:not required|no need|nicht erforderlich|kein muss|not mandatory)\b", re.I)
COMPILED = {k: [re.compile(p, re.I) for p in v] for k, v in RULES.items()}


def detect(text):
    """Return (type, strength) for the first matching eligibility rule, else None."""
    for kind, patterns in COMPILED.items():
        if any(p.search(text) for p in patterns):
            strength = "preferred" if OPTIONAL.search(text) or NEGATED.search(text) else "mandatory"
            return kind, strength
    return None


def apply(examples, predictions):
    """Overlay rule hits on model predictions (dict unit_id -> evaluator prediction).

    A rule hit on a unit the model did not call a qualification turns it into a
    qualification with the rule's strength; existing qualification predictions
    keep their label and strength. Returns (new_predictions, hits).
    """
    out, hits = {}, {}
    for e in examples:
        pred = dict(predictions[e.unit_id])
        hit = detect(e.text)
        if hit:
            hits[e.unit_id] = hit
            if pred["semantic_label"] != "qualification":
                pred = {"semantic_label": "qualification", "requirement_strength": hit[1]}
        out[e.unit_id] = pred
    return out, hits
