"""V11.9 local requirement matcher: produces the original V9.5.1 raw assessment shape.

Order (first decisive layer wins; everything else abstains to `unknown`):
  1. Structured safeguards from the local extraction metadata (shadow.structured_for / LocalV94):
     negation, authorization, language levels (German B1 / English professional), location and
     office attendance incl. conditional alternatives, explicit year thresholds above the declared
     total experience, alternatives (OR) and specialty-scoped durations.
  1b. Optional capability-graph layer (experiments.local_eval.capability.CapabilityMatcher), when supplied.
  2. ChatGPT's conservative V11.9 baseline (exact unrestricted whole-phrase matches, profile rules).
  3. (Optional hook, disabled.) Pretrained NLI was benchmarked and rejected (RESULTS.md): it may never set
     a status; at most it could attach evidence IDs to an `unknown` row. Cosine similarity never sets a status.
Every positive status cites evidence IDs that exist in the scoring packet; matching_v951.validate
downgrades anything else to unknown. automatic_resume_allowed stays False at this boundary.
"""
import re

from experiments.local_eval.conservative_matcher import Matcher as Conservative

VERSION = "11.9.0-local-1"
CONSERVATIVE_SOURCE_SHA256 = "b8f94d1e93e8cc3b15baabb330b1e3acdaeaf462b508487230b0e0dae5693e26"
ABOVE_B1 = re.compile(r"\b(?:b2|c1|c2|fluent\w*|native|business.fluent|verhandlungssicher\w*|muttersprach\w*|fließend\w*|fliessend\w*|sehr gute|excellent|proficient)\b", re.I)
AT_MOST_B1 = re.compile(r"\b(?:a1|a2|b1|basic|grundkenntnisse|conversational|gute? grundkenntnisse)\b", re.I)
ENGLISH_PROFESSIONAL = re.compile(r"\b(?:fluent\w*|business|professional|excellent|very good|strong|proficient|c1|b2|verhandlungssicher\w*|fließend\w*|sehr gute)\b", re.I)
GERMAN = re.compile(r"\b(?:german|deutsch\w*)\b", re.I)
ENGLISH = re.compile(r"\b(?:english|englisch\w*)\b", re.I)
GERMANY = re.compile(r"\b(?:germany|deutschland|berlin|remote[^.;]{0,20}(?:germany|deutschland|europe|eu|emea))\b", re.I)
BERLIN = re.compile(r"\bberlin\b", re.I)
OTHER_CITY = re.compile(r"\b(?:munich|münchen|hamburg|frankfurt|cologne|köln|stuttgart|düsseldorf|leipzig|dresden|nuremberg|nürnberg|"
                        r"hannover|bremen|essen|dortmund|london|paris|amsterdam|zurich|zürich|vienna|wien|warsaw|lisbon|madrid|barcelona|"
                        r"usa|united states|new york|san francisco|seattle|palo alto|toronto)\b", re.I)


class LocalMatcher:
    def __init__(self, private, nli=None, capability=None):
        self.private = private
        self.base = Conservative(knowledge_dir=private.knowledge_root, knowledge_version=private.kb.version)
        self.years = int(self.base.profile["personal_information"]["years_of_experience"])
        self.nli = nli
        self.capability = capability

    def safeguard(self, rid, kind, category, quote, meta):
        importance = "core" if kind == "mandatory" else "supporting"

        def out(status, ids, reason, layer="structured_safeguard"):
            return dict(requirement_id=rid, status=status, importance=importance, evidence_ids=ids[:4], reason=reason), layer
        if meta.get("negated") or meta.get("strength") == "not_required":
            return out("unknown", [], "Explicitly not required or negated; excluded from fit (kind unclear).")
        elig = meta.get("eligibility") or {}
        if category == "authorization" or elig.get("type") == "work_authorization":
            return out("unknown", [], "Work authorization is not confirmed; never inferred.")
        if category == "location" or elig.get("type") in ("location", "office_attendance"):
            if elig.get("alternative") or re.search(r"\b(?:or|oder)\b", quote, re.I):
                return out("unknown", [], "Conditional or alternative location/attendance condition needs review.")
            if BERLIN.search(quote) and not OTHER_CITY.search(quote):
                return out("direct", ["P-LOCATION"], "Candidate is based in Berlin; condition names Berlin only.")
            if OTHER_CITY.search(quote):
                return out("unknown", [], "Location outside Berlin; relocation willingness is not confirmed and never inferred.")
            if GERMANY.search(quote):
                return out("direct", ["P-LOCATION"], "Candidate is based in Berlin, Germany; condition is Germany-wide.")
            return out("unknown", [], "Location or attendance scope not established.")
        langs = meta.get("languages") or []
        if category == "language" or langs or GERMAN.search(quote) and ABOVE_B1.search(quote):
            if (meta.get("logic") or {}).get("operator") == "OR" and GERMAN.search(quote) and ENGLISH.search(quote):
                return out("unknown", [], "Language alternatives need structured review.")
            if GERMAN.search(quote) and ABOVE_B1.search(quote) and not AT_MOST_B1.search(quote):
                return out("missing", ["P-LANGUAGE"], "Confirmed German is B1; the stated level is above B1.")
            if GERMAN.search(quote) and AT_MOST_B1.search(quote) and not ENGLISH.search(quote):
                return out("direct", ["P-LANGUAGE"], "Confirmed German B1 meets a basic/B1 requirement.")
            if ENGLISH.search(quote) and not GERMAN.search(quote) and ENGLISH_PROFESSIONAL.search(quote) and not re.search(r"\bnative\b", quote, re.I):
                return out("direct", ["P-LANGUAGE"], "Confirmed professional working proficiency in English.")
            return None
        for e in meta.get("experience") or []:
            if e["min_years"] > self.years:
                return out("missing", ["P-EXPERIENCE"], f"Requires at least {e['min_years']} years; declared total professional experience is {self.years}. "
                                                        "Overlapping or specialty periods cannot add up to more.")
        if meta.get("experience"):
            return None  # within total years: scope decides; the conservative layer handles plain PM minimums only
        return None

    def run(self, data, structured):
        meta_by_id = (structured or {}).get("requirements", {})
        rows, layers = [], {}
        for rid, (_, kind, cat, quote) in data["requirements"].items():
            meta = meta_by_id.get(rid, {})
            got = self.safeguard(rid, kind, cat, quote, meta)
            if got is None and self.capability is not None:
                cap = self.capability.assess_row(rid, kind, cat, quote, meta, data["evidence"])
                got = (cap, "capability_graph") if cap is not None else None
            if got is None:
                row, layer = self.base.assess(rid, kind, cat, quote), "conservative_baseline"
            else:
                row, layer = got
            if any(i not in data["evidence"] for i in row["evidence_ids"]):
                row.update(status="unknown", evidence_ids=[], reason="Evidence unavailable in supplied scoring packet.")
                layer = "evidence_guard"
            if self.nli is not None and row["status"] == "unknown" and kind in ("mandatory", "preferred"):
                cands = self.nli.suggest(quote, data)
                if cands:
                    row = {**row, "reason": row["reason"] + f" NLI-ranked evidence for review only: {', '.join(cands)}."}
            rows.append(row)
            layers[rid] = layer
        raw = {"assessments": rows,
               "concerns": [{"unit_id": u, "severity": "substantive", "reason": "Ignored requirement cue requires review."}
                            for u in data["ignored_cue_ids"]]}
        return raw, layers
