"""Independent raw-JD eligibility scan + final decision gate (V12.2 task F).

The protected extraction holdout reached only 88.14% critical recall, so a missing extracted
blocker is NOT evidence of eligibility. This scan re-reads every V9.4 source unit of the RAW job
description for screening conditions (German/English level, location/attendance, authorization,
minimum years, mandatory credentials) and reports any that no extracted requirement covers.

Rules come from development data only (eligibility_rules / logic.eligibility, built on the 100
development JDs). Protected-holdout misses were not inspected. The scanner is pluggable:
`gate(..., scanner=...)` accepts any callable with the same signature, and its own reliability is
untested until measured on the fresh set.

Eligibility status is never "confirmed": blocker_found | unresolved | no_blocker_detected_unconfirmed.
"""
import re

from experiments.ml.engine.logic import eligibility

SCAN_VERSION = "raw-eligibility-scan-v2"  # v2: authorization cues need an authorization-category requirement
HOLDOUT_CRITICAL_RECALL = 0.8814  # protected holdout, run 47513927892 (ChatGPT-annotated, AI-self-reviewed)
ELIG_CATEGORIES = {"language", "location", "authorization", "education", "seniority", "travel"}
PATTERNS = {
    "language": re.compile(r"\b(?:german|deutsch\w*|english|englisch\w*)\b[^.;\n]{0,40}\b(?:[abc][12]|fluent\w*|native|business|verhandlungssicher\w*|"
                           r"fließend\w*|muttersprach\w*|sehr gute|required|erforderlich|must)\b|\b(?:[abc][12]|fluent\w*|fließend\w*|verhandlungssicher\w*)\b"
                           r"[^.;\n]{0,25}\b(?:german|deutsch\w*|english|englisch\w*)\b", re.I),
    "authorization": re.compile(r"\b(?:work (?:permit|authori[sz]ation)|right to work|visa sponsorship|sponsor\w* visa|arbeitserlaubnis|"
                                r"aufenthaltstitel|eu citizen\w*|security clearance)\b", re.I),
    "seniority": re.compile(r"\b\d{1,2}\s*\+?\s*(?:years?|yrs?|jahre?n?)\b", re.I),
    "education": re.compile(r"\b(?:degree|bachelor\w*|master\w*|phd|diplom\w*|studium|hochschulabschluss)\b[^.;\n]{0,60}\b(?:required|must|"
                            r"erforderlich|vorausgesetzt|abgeschlossen\w*)\b|\b(?:abgeschlossenes|completed)\s+(?:studium|degree)\b", re.I),
}
OFFER = re.compile(r"\b(?:we (?:offer|provide|sponsor|support)|support\w* (?:with|for)|relocation (?:support|package)|bieten|unterstütz\w*)\b", re.I)


def scan(raw_jd, extraction, units_fn):
    """Findings for screening conditions in the raw JD, with whether an extracted requirement covers each unit."""
    covered = {}
    for r in extraction.get("requirements", []):
        covered.setdefault(r["unit_id"], set()).add((r["kind"], r["category"]))
    findings = []
    for u in units_fn(raw_jd):
        text = u["text"]
        types = set()
        e = eligibility(text)
        if e:
            types.add({"work_authorization": "authorization", "office_attendance": "location"}.get(e["type"], e["type"]))
        for t, p in PATTERNS.items():
            if p.search(text):
                types.add(t)
        if not types or OFFER.search(text) and not re.search(r"\b(?:must|required|erforderlich|need)\b", text, re.I):
            continue
        kinds = covered.get(u["id"], set())
        qual = {k for k, c in kinds if k in ("mandatory", "preferred", "unclear")}
        # A work-authorization condition is covered only by a requirement extracted AS authorization. A unit merged
        # into another row (e.g. "German is a plus. You hold a valid EU work authorization." -> preferred/language)
        # would otherwise hide a mandatory screening condition.
        auth_ok = "authorization" not in types or any(c == "authorization" for k, c in kinds if k in ("mandatory", "preferred", "unclear"))
        findings.append({"unit_id": u["id"], "start": u["start"], "end": u["end"], "types": sorted(types),
                         "covered": bool(qual) and auth_ok, "covered_as": sorted(f"{k}/{c}" for k, c in kinds),
                         **({} if auth_ok or not qual else {"note": "authorization condition merged into a non-authorization requirement"})})
    return findings


def gate(decision, rows, structured, findings, scanner_version=SCAN_VERSION):
    """Final decision gate. Never upgrades a decision; may only route to Review. Keeps all limitations visible."""
    elig_rows = [r for r in rows if r["category"] in ELIG_CATEGORIES and r["kind"] == "mandatory"]
    uncovered = [f for f in findings if not f["covered"]]
    blocker = any(r["status"] == "missing" for r in elig_rows) or any(f["type"] == "german_above_b1_manual_review" for f in decision["review_flags"])
    unresolved = any(r["status"] == "unknown" for r in elig_rows) or bool(uncovered)
    status = "blocker_found" if blocker else "unresolved" if unresolved else "no_blocker_detected_unconfirmed"
    final, reasons = decision["recommendation"], []
    if uncovered and final != "Review":
        final, reasons = "Review", reasons + ["possible_omitted_eligibility_condition"]
    if structured["review"]["blocks_automatic_decisions"] and final != "Review":
        final, reasons = "Review", reasons + ["local_extraction_critical_review"]
    if final == "Skip" and status in ("unresolved", "blocker_found"):
        # An eligibility question must never silently discard a job.
        final, reasons = "Review", reasons + ["eligibility_unresolved_not_discarded"]
    return {"recommendation": final, "gate_reasons": reasons, "eligibility_status": status,
            "eligibility_confirmed": False, "scan": {"version": scanner_version, "findings": len(findings), "uncovered": uncovered},
            "extraction_limitations": {"holdout_critical_recall": HOLDOUT_CRITICAL_RECALL,
                                       "local_review_level": structured["review"]["level"],
                                       "local_critical_flags": [f["reason"] for f in structured["review"]["flags"] if f["severity"] == "critical"],
                                       "note": "Absence of an extracted blocker does not confirm eligibility."}}
