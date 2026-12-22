"""V12.2 candidate capability graph: extension interface (no graph content here).

ChatGPT builds the actual graph (CapabilityRecord list) and the development matcher. This module
fixes the contract both must obey and the deterministic rules that turn capability judgements
into V9.5.1 six-status assessments:

  * A capability cites confirmed evidence IDs from the private knowledge, and its employer must be
    the employer of every cited fact group (no cross-role merging; projects are never employment).
  * Limitations are typed: CONFIRMED_ABSENCE (explicitly not done -> may yield `missing`) versus
    UNCONFIRMED (not established -> `unknown`). Absence from the graph is always `unknown`, never `missing`.
  * Involvement depth and proficiency are ordered; a requirement needing more depth than confirmed is
    `missing` only under a CONFIRMED_ABSENCE limitation for that depth, otherwise `partial`/`unknown`.
  * Durations come from verified capability months or the union of dated employment intervals:
    overlapping periods are never summed, and general PM years never establish specialty years.
  * AND requires every material conjunct; OR takes the best fully supported alternative; negated
    requirements are not assessed for fit; conditional requirements stay `unknown` for review.
  * Similarity scores may rank candidate capabilities (`candidates`) but never set a status.
"""
from dataclasses import dataclass, field
from datetime import date

SCHEMA = "capability-graph-v1"
STATUSES = ("direct", "transferable", "partial", "missing", "unknown", "not_applicable")
INVOLVEMENT = ("aware", "conceptual", "product_level", "collaborated", "hands_on", "led", "owned")  # ascending depth
PROFICIENCY = ("basic", "working", "advanced", "expert")
CONFIRMED_ABSENCE, UNCONFIRMED = "confirmed_absence", "unconfirmed"
RANK = {"direct": 5, "transferable": 4, "partial": 3, "unknown": 2, "missing": 1, "not_applicable": 0}


@dataclass(frozen=True)
class Limitation:
    kind: str                      # CONFIRMED_ABSENCE | UNCONFIRMED
    scope: str                     # e.g. "hands-on Kubernetes deployment"
    above_involvement: str = ""    # applies to depths above this level (e.g. "product_level"); "" = whole capability
    source_evidence_ids: tuple = ()


@dataclass(frozen=True)
class CapabilityRecord:
    capability_id: str
    label: str
    aliases: tuple                 # English and German surface forms (matching hints, not proof)
    category: str                  # V9.4 category: product/technical/domain/commercial/leadership/delivery/language/...
    domains: tuple
    evidence_ids: tuple            # confirmed fact groups / achievements / profile IDs (F-.., A-.., P-..)
    employer_id: str               # AG | AN | LB | PROFILE
    products: tuple = ()
    involvement: str = "aware"
    proficiency: str = ""
    start: str = ""                # YYYY-MM of the evidence period (inside the employment)
    end: str = ""
    verified_duration_months: int = 0   # explicitly confirmed duration for this capability, 0 if unknown
    limitations: tuple = ()
    status: str = "candidate_confirmed"


@dataclass(frozen=True)
class AtomicRequirement:
    requirement_id: str            # V9.4 requirement ID (R001...), same as the scoring packet
    quote: str
    kind: str                      # mandatory | preferred | responsibility | unclear
    category: str
    required_involvement: str = ""
    required_proficiency: str = ""
    min_years: int = 0
    specialty_scope: str = ""      # e.g. "card issuing"; non-empty = specialty years, not general PM years
    operator: str = ""             # "", "AND", "OR"
    children: tuple = ()           # AtomicRequirement conjuncts/alternatives when operator is set
    negated: bool = False
    conditional: str = ""          # e.g. "remote if no office nearby"
    eligibility_type: str = ""


@dataclass
class CapabilityAssessment:
    requirement_id: str
    status: str
    evidence_ids: list
    reason: str
    capability_ids: list = field(default_factory=list)
    rule: str = ""
    candidates: list = field(default_factory=list)   # ranked capability IDs (similarity) for the reviewer only


def months(start, end):
    def p(s):
        y, m = (int(x) for x in s.split("-")[:2])
        return date(y, m, 1)
    a, b = p(start), p(end)
    return (b.year - a.year) * 12 + b.month - a.month + 1


def union_months(intervals):
    """Months covered by the union of (start, end) YYYY-MM intervals; overlaps are not double counted."""
    covered = set()
    for s, e in intervals:
        y, m = (int(x) for x in s.split("-")[:2])
        for _ in range(months(s, e)):
            covered.add((y, m))
            m += 1
            if m > 12:
                y, m = y + 1, 1
    return len(covered)


def validate_graph(records, facts, employment):
    """facts: {group_id: fact} (private kb.facts); employment: {employer_id: {start_date, end_date}}.
    Returns a list of problems; an empty list means the graph satisfies the contract."""
    problems, seen = [], set()
    for r in records:
        if r.capability_id in seen:
            problems.append(f"{r.capability_id}: duplicate ID")
        seen.add(r.capability_id)
        if r.status != "candidate_confirmed":
            problems.append(f"{r.capability_id}: status {r.status} is not usable for positive assessments")
        if r.involvement not in INVOLVEMENT or (r.proficiency and r.proficiency not in PROFICIENCY):
            problems.append(f"{r.capability_id}: unknown involvement/proficiency")
        if not r.evidence_ids:
            problems.append(f"{r.capability_id}: no evidence")
        for e in r.evidence_ids:
            if e.startswith("F-"):
                f = facts.get(e)
                if f is None:
                    problems.append(f"{r.capability_id}: unknown evidence {e}")
                elif f["employment_id"] != r.employer_id:
                    problems.append(f"{r.capability_id}: evidence {e} belongs to {f['employment_id']}, not {r.employer_id}")
        for lim in r.limitations:
            if lim.kind not in (CONFIRMED_ABSENCE, UNCONFIRMED):
                problems.append(f"{r.capability_id}: limitation kind must be confirmed_absence or unconfirmed")
            if lim.above_involvement and lim.above_involvement not in INVOLVEMENT:
                problems.append(f"{r.capability_id}: limitation depth unknown")
        if r.start and r.end:
            emp = employment.get(r.employer_id)
            if emp and not (emp["start_date"][:7] <= r.start <= r.end <= (emp["end_date"] or "9999-12")[:7]):
                problems.append(f"{r.capability_id}: dates outside the {r.employer_id} employment")
            if r.verified_duration_months > months(r.start, r.end):
                problems.append(f"{r.capability_id}: verified duration exceeds its dated period")
    return problems


def _limit_for(record, depth):
    """The limitation that applies when `depth` is required, if any."""
    lims = [x for x in record.limitations if not x.above_involvement or INVOLVEMENT.index(depth) > INVOLVEMENT.index(x.above_involvement)]
    absent = [x for x in lims if x.kind == CONFIRMED_ABSENCE]
    return absent[0] if absent else (lims[0] if lims else None)


def assess_single(req, matched):
    """Deterministic status for one atomic requirement given the capability records a matcher mapped it to.

    `matched` must come from an explicit mapping (aliases/rules), not from similarity alone.
    """
    def out(status, recs, reason, rule):
        ids = list(dict.fromkeys(e for r in recs for e in r.evidence_ids))[:4] if status in ("direct", "transferable", "partial", "missing") else []
        return CapabilityAssessment(req.requirement_id, status, ids, reason, [r.capability_id for r in recs], rule)
    if req.negated:
        return out("unknown", [], "Negated requirement; not assessed for fit.", "negation")
    if req.conditional:
        return out("unknown", [], f"Conditional requirement ({req.conditional}) needs review.", "conditional")
    if not matched:
        return out("unknown", [], "No confirmed capability mapped; absence from the graph is not evidence of absence.", "unmapped")
    best = None
    for rec in matched:
        need = req.required_involvement or "aware"
        if INVOLVEMENT.index(rec.involvement) >= INVOLVEMENT.index(need):
            if req.required_proficiency and rec.proficiency and PROFICIENCY.index(rec.proficiency) < PROFICIENCY.index(req.required_proficiency):
                cand = ("partial", "Confirmed capability below the required proficiency.", "proficiency_below")
            elif req.min_years:
                have = rec.verified_duration_months
                if not have:
                    cand = ("unknown", "Duration for this capability is not verified.", "duration_unverified")
                elif have >= 12 * req.min_years:
                    cand = ("direct", "Confirmed capability at the required depth and verified duration.", "depth_and_duration")
                else:
                    cand = ("partial", f"Verified {have} months; {req.min_years} years required.", "duration_short")
            else:
                cand = ("direct", "Confirmed capability at the required depth.", "depth")
        else:
            lim = _limit_for(rec, need)
            if lim is not None and lim.kind == CONFIRMED_ABSENCE:
                cand = ("missing", f"Explicitly not done at the required depth: {lim.scope}.", "confirmed_absence")
            elif lim is not None:
                cand = ("unknown", f"Required depth not confirmed: {lim.scope}.", "unconfirmed_depth")
            else:
                cand = ("partial", f"Confirmed at {rec.involvement}; {need} required.", "depth_below")
        if best is None or RANK[cand[0]] > RANK[best[0][0]]:
            best = (cand, rec)
    (status, reason, rule), rec = best
    return out(status, [rec], reason, rule)


def assess(req, mapper):
    """Recursive AND/OR combination. mapper(req) -> list[CapabilityRecord] for an atomic requirement."""
    if req.operator in ("AND", "OR") and req.children:
        parts = [assess(c, mapper) for c in req.children]
        if req.operator == "OR":
            best = max(parts, key=lambda p: RANK[p.status])
            return CapabilityAssessment(req.requirement_id, best.status, best.evidence_ids, f"Best alternative: {best.reason}",
                                        best.capability_ids, "or_best")
        statuses = [p.status for p in parts]
        if all(s == "direct" for s in statuses):
            status = "direct"
        elif "missing" in statuses:
            status = "missing" if all(s == "missing" for s in statuses) else "partial"
        elif any(s in ("direct", "transferable", "partial") for s in statuses):
            status = "partial"
        else:
            status = "unknown"
        ids = list(dict.fromkeys(e for p in parts if p.status in ("direct", "transferable", "partial", "missing") for e in p.evidence_ids))[:4]
        return CapabilityAssessment(req.requirement_id, status, ids if status != "unknown" else [],
                                    "All conjuncts: " + "; ".join(f"{p.status}" for p in parts),
                                    [c for p in parts for c in p.capability_ids], "and_all")
    return assess_single(req, mapper(req))


def to_v951(a, kind, evidence_index):
    """V9.5.1 raw assessment row. Positive or missing statuses must cite IDs present in the scoring packet."""
    ids = [i for i in a.evidence_ids if i in evidence_index]
    status = a.status
    if status in ("direct", "transferable", "partial") and not ids:
        status, ids = "unknown", []
    return {"requirement_id": a.requirement_id, "status": status, "importance": "core" if kind == "mandatory" else "supporting",
            "evidence_ids": ids[:4], "reason": a.reason[:800]}


class CapabilityMatcher:
    """Plug-in for experiments.local_eval.matcher.LocalMatcher (layer "capability_graph").

    graph: list[CapabilityRecord] (validated); mapper: callable(AtomicRequirement) -> list[CapabilityRecord];
    decompose: callable(requirement_id, quote, kind, category, structured_meta) -> AtomicRequirement | None.
    Returns None to defer to the next layer.
    """

    def __init__(self, graph, mapper, decompose, facts=None, employment=None):
        if facts is not None:
            problems = validate_graph(graph, facts, employment or {})
            if problems:
                raise ValueError(f"Capability graph violates the contract: {problems[:5]}")
        self.graph, self.mapper, self.decompose = graph, mapper, decompose

    def assess_row(self, rid, kind, category, quote, meta, evidence_index):
        req = self.decompose(rid, quote, kind, category, meta)
        if req is None:
            return None
        a = assess(req, self.mapper)
        if a.status == "unknown" and a.rule == "unmapped":
            return None
        return to_v951(a, kind, evidence_index)
