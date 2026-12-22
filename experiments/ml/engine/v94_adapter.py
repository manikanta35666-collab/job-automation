"""V9.4.0 compatibility adapter for the local extraction engine.

Produces exactly what requirement_engine.validate() returns for the paid extractor:
    {"requirements": [{id, unit_id, quote, kind, category, source_start, source_end}],
     "ignored_ids": [...], "source_units": n, "ignored_requirement_cues": [...], "status": ...}
so rank_requirements() and everything downstream need no changes. Richer local metadata
(strength incl. mixed, eligibility details, conditional alternatives, durations, skills,
negation, confidence, review flags) is returned separately, keyed by requirement id.

Contract notes (requirement_engine.py 9.4.0, sha256 below):
  * V9.4 source units are the non-empty lines of the RAW job description (HTML included),
    chunked at 1,400 characters; quotes must be verbatim substrings of a unit's text.
  * Every unit is either covered by >=1 requirement or listed in ignored_ids, never both.
  * kind in mandatory/preferred/responsibility/unclear; category in the 13 CATEGORIES.
The engine works on normalized text, so every quote is mapped back to raw offsets through
an exact character alignment (HTML tags skipped, entities decoded) and split per V9.4 unit.
"""
import html as htmllib
import re

CONTRACT_VERSION = "9.4.0"
CONTRACT_SHA256 = "f7203554f3643b0588a28db94b85a8ce8ff3bc5fdcece77a02c1a550f4548e6f"
ADAPTER_VERSION = "v94-adapter-1"
KINDS = ("mandatory", "preferred", "responsibility", "unclear")
CATEGORIES = ("product", "technical", "domain", "commercial", "leadership", "delivery", "language", "location",
              "authorization", "education", "seniority", "travel", "other")
ELIGIBILITY_CATEGORIES = {"language", "location", "authorization", "education", "seniority", "travel"}
KIND_RANK = {"mandatory": 0, "unclear": 1, "preferred": 2, "responsibility": 3}
ELIGIBILITY_TO_CATEGORY = {"language": "language", "work_authorization": "authorization", "office_attendance": "location",
                           "location": "location", "travel": "travel"}
KEYWORDS = {
    "technical": r"\b(?:api|apis|sdk|sql|python|data|cloud|architecture|engineering|technical|system|systems|platform|infrastructure|"
                 r"integration\w*|ai|ml|llm\w*|machine learning|software|code|coding|developer\w*|security|devops|backend|frontend|"
                 r"technisch\w*|daten|schnittstelle\w*|entwickl\w*)\b",
    "domain": r"\b(?:industry|domain|sector|fintech|banking|insurance|e-?commerce|healthcare|mobility|logistics|energy|climate|"
              r"defen[cs]e|aerospace|telecom\w*|regulat\w*|compliance|branche|steuer\w*|finanz\w*|versicherung\w*)\b",
    "commercial": r"\b(?:pricing|revenue|p&l|go-to-market|gtm|sales|commercial|monetiz\w*|business model|growth|customer success|"
                  r"vertrieb\w*|umsatz|kunden\w*)\b",
    "delivery": r"\b(?:agile|scrum|kanban|safe|delivery|deliver|release\w*|sprint\w*|backlog|ship\w*|launch\w*|execution|jira|"
                r"user stor\w*|acceptance criteria|umsetzung|agil\w*)\b",
    "leadership": r"\b(?:lead\w*|stakeholder\w*|mentor\w*|communicat\w*|collaborat\w*|team\w*|influenc\w*|ownership|align\w*|"
                  r"führung\w*|kommunikation\w*|zusammenarbeit)\b",
    "product": r"\b(?:product\w*|roadmap\w*|discovery|user research|strategy|strateg\w*|prioriti[sz]\w*|requirement\w*|metrics|kpis?|"
               r"experiment\w*|produkt\w*|anforderung\w*)\b",
}
KEYWORD_RE = {k: re.compile(v, re.I) for k, v in KEYWORDS.items()}
TIE_ORDER = ("technical", "domain", "commercial", "delivery", "leadership", "product")


def v94_units(jd):
    """Same unit split as requirement_engine.units() (verified equal in the contract tests)."""
    if not isinstance(jd, str) or not jd.strip():
        raise ValueError("Missing JD")
    out = []
    for m in re.finditer(r"[^\r\n]+", jd):
        start, end = m.span()
        while start < end:
            stop = min(start + 1400, end)
            if stop < end:
                cut = jd.rfind(" ", start, stop)
                if cut > start:
                    stop = cut + 1
            raw = jd[start:stop]
            text = raw.strip()
            offset = start + len(raw) - len(raw.lstrip())
            if text:
                out.append({"id": f"U{len(out) + 1:03d}", "text": text, "start": offset, "end": offset + len(text)})
            start = stop
    if "".join(re.sub(r"\s", "", u["text"]) for u in out) != re.sub(r"\s", "", jd):
        raise ValueError("Source coverage failed")
    return out


ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]{1,31});")
TAG = re.compile(r"<[^>]*>")
SKIP_BLOCK = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)


def visible(raw, is_html):
    """[(char, raw_start, raw_end)] for every visible non-space character of the raw JD."""
    out, i, n = [], 0, len(raw)
    while i < n:
        if is_html:
            m = SKIP_BLOCK.match(raw, i) if raw[i] == "<" else None
            if m:
                i = m.end()
                continue
            m = TAG.match(raw, i) if raw[i] == "<" else None
            if m:
                i = m.end()
                continue
            m = ENTITY.match(raw, i) if raw[i] == "&" else None
            if m:
                for ch in htmllib.unescape(m.group(0)):
                    if not ch.isspace():
                        out.append((ch, i, m.end()))
                i = m.end()
                continue
        if not raw[i].isspace():
            out.append((raw[i], i, i + 1))
        i += 1
    return out


def aligner(raw, normalized):
    """Map normalized offsets to raw offsets via the shared sequence of non-space characters."""
    is_html = bool(re.search(r"<(?:p|li|div|h[1-6]|br|ul|ol|section|strong)\b", raw, re.I))
    vis = visible(raw, is_html)
    norm_idx = [i for i, ch in enumerate(normalized) if not ch.isspace()]
    norm_chars = "".join(normalized[i] for i in norm_idx)
    vis_chars = "".join(c for c, _, _ in vis)
    pos = {}
    if norm_chars == vis_chars:
        pos = {ni: k for k, ni in enumerate(norm_idx)}
    else:  # rare: fall back to an order-preserving diff alignment
        import difflib
        sm = difflib.SequenceMatcher(None, norm_chars, vis_chars, autojunk=False)
        for a, b, size in sm.get_matching_blocks():
            for k in range(size):
                pos[norm_idx[a + k]] = b + k

    def span(start, end):
        ks = [pos[i] for i in range(start, end) if i in pos]
        if not ks:
            return None
        return vis[min(ks)][1], vis[max(ks)][2]
    return span, norm_chars == vis_chars


def category_of(text, req=None):
    req = req or {}
    elig = req.get("eligibility")
    if elig:
        return ELIGIBILITY_TO_CATEGORY.get(elig["type"], "other")
    if req.get("languages"):
        return "language"
    if req.get("experience"):
        return "seniority"
    if req.get("category") == "education":
        return "education"
    hits = {k: len(r.findall(text)) for k, r in KEYWORD_RE.items()}
    best = max(hits.values())
    if not best:
        return "other"
    return next(k for k in TIE_ORDER if hits[k] == best)


def kind_of(strength):
    return {"mandatory": "mandatory", "preferred": "preferred"}.get(strength, "unclear")


def _records(raw_jd, result, source, span):
    """Candidate raw records [(record, meta)] before dedupe."""
    text_units = []
    for r in result["requirements"]:
        text_units.append((r["start"], r["end"], kind_of(r["strength"]), category_of(r["quote"], r),
                           {"origin": "qualification", "local_requirement_id": r["requirement_id"], "strength": r["strength"],
                            "screening_gate": r["screening_gate"], "eligibility": r["eligibility"], "experience": r["experience"],
                            "skills": r["skills"], "languages": r["languages"], "domains": r["domains"], "logic": r["logic"],
                            "negated": r["negated"], "local_category": r["category"], "confidence": r["confidence"],
                            "sources": r["sources"], "review_reasons": r["review_reasons"], "split_rule": r["split_rule"]}))
    for u in result["units"]:
        if u["semantic_label"] == "responsibility" and len(u["text"].split()) >= 3:
            text_units.append((u["start"], u["end"], "responsibility", category_of(u["text"]),
                               {"origin": "responsibility", "local_unit_index": u["index"], "confidence": u["confidence"],
                                "sources": u["sources"], "review_reasons": u["review_reasons"]}))
    out = []
    for a, b, kind, cat, meta in text_units:
        sp = span(a, b)
        if not sp:
            continue
        ra, rb = sp
        pieces = [u for u in source if u["start"] < rb and ra < u["end"]]
        for u in pieces:
            qa, qb = max(ra, u["start"]), min(rb, u["end"])
            quote = raw_jd[qa:qb].strip()
            if not re.search(r"\w", TAG.sub("", quote)) or quote not in u["text"]:
                continue
            out.append(({"unit_id": u["id"], "quote": quote, "kind": kind, "category": cat},
                        {**meta, "split_across_source_units": len(pieces) > 1}))
    return out


def adapt(job, result, validate_fn=None, units_fn=None):
    """Convert one engine result into the V9.4 extraction dict (+ separate local metadata).

    job: the pipeline row ({"Job description": raw, ...}); result: Engine.extract() output for
    the same raw text. validate_fn/units_fn: requirement_engine.validate/units when available.
    """
    raw_jd = job["Job description"]
    source = (units_fn or v94_units)(raw_jd)
    from jd_extraction import clean
    normalized = clean(raw_jd)
    import hashlib
    if hashlib.sha256(normalized.encode("utf-8")).hexdigest() != result["normalized_text_sha256"]:
        raise ValueError("Engine result does not belong to this job description")
    span, exact = aligner(raw_jd, normalized)
    best = {}
    for rec, meta in _records(raw_jd, result, source, span):
        key = (rec["unit_id"], rec["quote"])
        if key not in best or KIND_RANK[rec["kind"]] < KIND_RANK[best[key][0]["kind"]]:
            best[key] = (rec, meta)
    covered = {k[0] for k in best}
    raw = {"requirements": [r for r, _ in best.values()], "ignored_ids": [u["id"] for u in source if u["id"] not in covered]}
    validated = (validate_fn or validate_like)(raw, source)
    metadata = {r["id"]: best[(r["unit_id"], r["quote"])][1] for r in validated["requirements"]}
    return {"extraction": validated, "local_metadata": metadata, "source_units": source,
            "adapter": {"version": ADAPTER_VERSION, "contract": CONTRACT_VERSION, "contract_sha256": CONTRACT_SHA256,
                        "source_units": source,
                        "exact_alignment": exact, "validator": "requirement_engine.validate" if validate_fn else "validate_like"}}


CUES = re.compile(r"\b(must|required|essential|minimum|fluent|proficiency|work authori[sz]ation|visa|relocat\w*|on.site|office days|"
                  r"years? of experience|[abc][12]\s+(?:german|english)|(?:german|english)\s+[abc][12])\b", re.I)


def validate_like(raw, source):
    """Fallback with the same checks and output as requirement_engine.validate (contract tests compare both)."""
    if not isinstance(raw, dict) or set(raw) != {"requirements", "ignored_ids"}:
        raise ValueError("Invalid extraction object")
    by = {u["id"]: u for u in source}
    ignored, requirements = raw["ignored_ids"], raw["requirements"]
    if len(set(ignored)) != len(ignored) or not set(ignored) <= set(by):
        raise ValueError("Invalid ignored unit IDs")
    result, covered, seen = [], set(), set()
    for r in requirements:
        if set(r) != {"unit_id", "quote", "kind", "category"} or r["unit_id"] not in by or r["kind"] not in KINDS or r["category"] not in CATEGORIES:
            raise ValueError("Invalid requirement")
        u, q = by[r["unit_id"]], r["quote"]
        if not isinstance(q, str) or not q.strip() or q not in u["text"]:
            raise ValueError(f"Non-verbatim quote: {u['id']}")
        if (u["id"], q) in seen:
            raise ValueError("Duplicate requirement quote")
        seen.add((u["id"], q))
        covered.add(u["id"])
        start = u["start"] + u["text"].index(q)
        result.append(dict(r, source_start=start, source_end=start + len(q)))
    if covered & set(ignored) or covered | set(ignored) != set(by):
        raise ValueError("Incomplete or conflicting unit accounting")
    if not result:
        raise ValueError("No hiring requirements extracted")
    result.sort(key=lambda r: (r["source_start"], r["source_end"]))
    for i, r in enumerate(result, 1):
        r["id"] = f"R{i:03d}"
    warnings = [{"unit_id": i, "text": by[i]["text"]} for i in ignored if CUES.search(by[i]["text"])]
    return {"requirements": result, "ignored_ids": ignored, "source_units": len(source), "ignored_requirement_cues": warnings,
            "status": "review_required" if warnings else "extracted_unverified"}


def load_contract(path):
    """Load units/validate/KINDS/CATEGORIES from a requirement_engine.py without importing its retrieval deps."""
    import ast
    import hashlib
    from pathlib import Path
    src = Path(path).read_text(encoding="utf-8")
    sha = hashlib.sha256(src.encode("utf-8")).hexdigest()
    tree = ast.parse(src)
    keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in ("units", "validate")) or
            (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in ("VERSION", "KINDS", "CATEGORIES", "ELIGIBILITY", "CUES")
                                               for t in n.targets))]
    ns = {"re": re, "collections": __import__("collections"), "json": __import__("json")}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(path), "exec"), ns)
    return {"sha256": sha, "version": ns["VERSION"], "units": ns["units"], "validate": ns["validate"],
            "KINDS": ns["KINDS"], "CATEGORIES": ns["CATEGORIES"], "ELIGIBILITY": ns["ELIGIBILITY"]}
