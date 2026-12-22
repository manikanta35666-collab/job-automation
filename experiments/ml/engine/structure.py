"""Structured requirements from classified qualification units (Phase 4 core).

Each qualification unit becomes one or more atomic requirements with exact quotes and offsets.
Heuristic fields say so ("method": "rule"). Nothing is inferred beyond the source text: scopes,
skills and domains are literal fragments of the quote, never normalised to a taxonomy here.
The V9.4 adapter maps this neutral schema onto the private requirement-engine contract.
"""
import re

from jd_extraction import YEARS
from experiments.ml.engine.logic import SOFT_OPTIONAL_MID

SCHEMA_VERSION = "jd-requirements-v1"
SKILLS = (r"SQL|Python|R\b|Java(?:Script)?|TypeScript|Go\b|Scala|Excel|Google Sheets|Jira|Confluence|Figma|Miro|Notion|"
          r"Productboard|Aha!|Tableau|Power ?BI|Looker|Metabase|Amplitude|Mixpanel|Google Analytics|GA4|Pendo|Hotjar|"
          r"Salesforce|HubSpot|Zendesk|SAP|Dynamics|BigQuery|Snowflake|Redshift|dbt|Spark|Kafka|Airflow|Databricks|"
          r"AWS|Azure|GCP|Google Cloud|Kubernetes|Docker|Terraform|Git(?:Hub|Lab)?|CI/CD|REST(?:ful)?|GraphQL|APIs?|SDKs?|"
          r"microservices|OAuth|SSO|SCIM|SAML|MDM|LLMs?|GenAI|generative AI|agentic AI|AI agents?|MCP|RAG|machine learning|ML|AI|"
          r"NLP|computer vision|data analysis|A/B[- ]test\w*|experimentation|Scrum|Kanban|SAFe|Agile|Lean|OKRs?|"
          r"user research|usability testing|prototyping|discovery|roadmapping|stakeholder management|go-to-market|GTM|"
          r"payments?|billing|pricing|B2B|B2C|SaaS|PaaS|IoT|ERP|CRM|e-?commerce|fintech|insurtech|healthtech|edtech")
SKILL_RE = re.compile(rf"(?<![\w-])(?:{SKILLS})(?![\w-])", re.I)
PROFICIENCY = re.compile(r"\b(?:expert\w*|deep|advanced|strong|excellent|solid|proficien\w*|hands-on|working knowledge|"
                         r"good|basic|familiar\w*|understanding|exposure|fundierte?\w*|tiefgehende?\w*|sehr gute?\w*|gute?\w*|"
                         r"grundkenntnisse|erste\w* erfahrung\w*|verhandlungssicher\w*|fließend\w*|fluent\w*|native|[abc][12]\+?)\b", re.I)
DOMAIN_RE = re.compile(r"\b(?:in|within|from|im|in der|aus der)\s+(?:the\s+|a\s+|an\s+)?((?:[\w&/-]+\s+){0,3}?"
                       r"(?:industry|domain|sector|space|market|environment|branche|umfeld|bereich))\b", re.I)
DOMAIN_TERMS = re.compile(r"\b(?:fintech|banking|insurance|insurtech|e-?commerce|retail|healthcare|healthtech|pharma|"
                          r"mobility|automotive|logistics|energy|climate|defen[cs]e|aerospace|telecom\w*|media|gaming|"
                          r"public sector|government|legal|real estate|proptech|travel|food|marketplace\w*|"
                          r"financial services|payments|SaaS|B2B|B2C|enterprise)\b", re.I)
ALT_EQUIV = re.compile(r"\b(?:or (?:an? )?equivalent(?: practical)? experience|or equivalent|or similar|or comparable|"
                       r"oder (?:eine )?vergleichbare?\w*|bzw\.|or a related field|oder ähnlich\w*)\b", re.I)
OR_RE = re.compile(r"\s(?:or|oder)\s", re.I)
AND_RE = re.compile(r"\s(?:and|und|as well as|sowie)\s", re.I)
NEGATION = re.compile(r"\b(?:no|not|without|kein\w*|nicht|don't|do not|doesn't)\b[^.;\n]{0,40}\b(?:required|necessary|needed|"
                      r"need|must|mandatory|erforderlich|notwendig|vorausgesetzt|voraussetzung|muss)\b", re.I)
LANG_LEVEL = re.compile(r"\b(english|german|deutsch|englisch|french|französisch|spanish|spanisch|italian|dutch|polish)\b"
                        r"(?:[^.;\n]{0,30}?\b([abc][12]\+?|native|fluent|business|verhandlungssicher|fließend|muttersprach\w*))?", re.I)
EDUCATION = re.compile(r"\b(?:degree|bachelor\w*|master\w*|phd|diploma|studium|hochschul\w*|universit\w*|mba)\b", re.I)
SOFT = re.compile(r"\b(?:communication|collaborat\w*|stakeholder|leadership|ownership|curious|curiosity|teamwork|"
                  r"kommunikation\w*|teamfähig\w*|eigenverantwort\w*|pragmati\w*|structured|analytical|problem[- ]solving)\b", re.I)


def _spans(regex, quote, base):
    return [{"text": m.group(0), "start": base + m.start(), "end": base + m.end()} for m in regex.finditer(quote)]


def atoms(text, start, end, strength):
    """Split one qualification unit into atoms [(a, b, strength, split_rule)] with absolute offsets."""
    quote = text[start:end]
    if strength == "mixed":
        m = SOFT_OPTIONAL_MID.search(quote)
        if m and m.start() > 0:
            cut = m.start() + (1 if quote[m.start()] in ",(;–-" else 0)
            out = []
            for a, b, st in ((0, m.start(), "mandatory"), (cut, len(quote), "preferred")):
                while a < b and quote[a] in " ,;(–-":
                    a += 1
                while b > a and quote[b - 1] in " ,;)":
                    b -= 1
                if a < b:
                    out.append((start + a, start + b, st, "optional_extension"))
            if len(out) == 2:
                return out
    pieces, prev = [], 0
    for m in re.finditer(r";\s+", quote):
        pieces.append((prev, m.start()))
        prev = m.end()
    pieces.append((prev, len(quote)))
    rule = "semicolon" if len(pieces) > 1 else ""
    return [(start + a, start + b, strength, rule) for a, b in pieces if quote[a:b].strip()]


def describe(quote, base):
    years = []
    for m in YEARS.finditer(quote):
        tail = quote[m.end():].strip()
        scope = re.split(r"[.;]|\s+(?:and|und)\s+(?=\d)", tail, maxsplit=1)[0].strip()[:160]
        years.append({"min_years": int(m.group("low")), "max_years": int(m.group("high")) if m.group("high") else None,
                      "plus": bool(m.group("plus")) or bool(re.search(r"\b(?:at least|minimum|mindestens)\b", quote[:m.start()], re.I)),
                      "literal": m.group(0), "scope_literal": scope, "start": base + m.start(), "end": base + m.end()})
    skills = []
    for m in SKILL_RE.finditer(quote):
        prof = [p for p in PROFICIENCY.finditer(quote[:m.start()]) if m.start() - p.end() <= 60]
        skills.append({"term": m.group(0), "start": base + m.start(), "end": base + m.end(),
                       "proficiency": prof[-1].group(0) if prof else None})
    langs = [{"language": m.group(1), "level": m.group(2), "start": base + m.start(), "end": base + m.end()}
             for m in LANG_LEVEL.finditer(quote) if m.group(2) or re.search(r"\b(?:speak|spoken|written|sprach|kenntnisse|skills)\b", quote, re.I)]
    domains = _spans(DOMAIN_RE, quote, base) + _spans(DOMAIN_TERMS, quote, base)
    logic = {"operator": None, "alternatives": [], "equivalent_allowed": bool(ALT_EQUIV.search(quote))}
    if OR_RE.search(quote) or logic["equivalent_allowed"]:
        logic["operator"] = "OR"
        logic["alternatives"] = [p.strip(" ,.;") for p in OR_RE.split(quote) if p.strip(" ,.;")]
    elif AND_RE.search(quote) and len(skills) > 1:
        logic["operator"] = "AND"
    if langs:
        category = "language"
    elif years or re.search(r"\b(?:experience|erfahrung\w*|track record|background in|berufserfahrung)\b", quote, re.I):
        category = "experience"
    elif EDUCATION.search(quote):
        category = "education"
    elif skills:
        category = "skill"
    elif SOFT.search(quote):
        category = "soft_skill"
    else:
        category = "other"
    return {"category": category, "experience": years, "skills": skills, "languages": langs, "domains": domains,
            "logic": logic, "negated": bool(NEGATION.search(quote))}


def build(text, units, language):
    """units: engine unit dicts with final predictions. Returns atomic requirements."""
    reqs = []
    for u in units:
        if u["semantic_label"] != "qualification":
            continue
        for a, b, st, rule in atoms(text, u["start"], u["end"], u["requirement_strength"] or "unspecified"):
            quote = text[a:b]
            d = describe(quote, a)
            elig = u.get("eligibility")
            reasons = list(u["review_reasons"])
            if d["negated"]:
                st = "not_required"
                reasons.append("explicit_negation")
            if len(quote) > 250:
                reasons.append("long_requirement")
            if st == "mixed":
                reasons.append("unresolved_mixed_strength")
            if d["logic"]["equivalent_allowed"]:
                reasons.append("equivalent_alternative_allowed")
            gate = st == "mandatory" and bool(elig or d["experience"] or d["languages"] or
                                               (d["category"] == "education" and not d["logic"]["equivalent_allowed"]))
            reqs.append({"requirement_id": f"R{len(reqs) + 1:03d}", "unit_index": u["index"], "quote": quote, "start": a, "end": b,
                         "strength": st, "screening_gate": gate, "split_rule": rule, **d,
                         "category": "eligibility" if elig else d["category"],
                         "eligibility": elig, "language": language, "sources": u["sources"],
                         "confidence": u["confidence"], "review_reasons": sorted(set(reasons)), "method": "rule"})
    for r in reqs:
        if text[r["start"]:r["end"]] != r["quote"]:
            raise AssertionError("Requirement quote/offset mismatch")
    return reqs
