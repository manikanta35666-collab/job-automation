"""Extraction modes for the V11 pipeline: legacy (default), shadow, local.

    import requirement_engine as req
    from experiments.ml.engine import shadow
    shadow.install(req, mode=os.environ.get("EXTRACTION_MODE", "legacy"), model_dir=..., cache=..., log_dir=...)

legacy  nothing is patched; behaviour is byte-for-byte the current paid extraction.
shadow  the paid extractor runs and its result is returned UNCHANGED; the local engine runs
        on the same job, is validated with requirement_engine.validate, and a comparison
        record is appended to <log_dir>/extraction_shadow.jsonl. Local failures are logged,
        never raised. Scoring, Sheets decisions and resume publication see only legacy output.
local   the local engine replaces the paid call (no API request, no budget use); output is
        validated by requirement_engine.validate and is byte-identical to that function's result.
        A critical review level is exposed via structured_for(job)["review"]; the caller must route
        such jobs to Review. Not for production without approval.

The shadow log contains JD quotes: keep it in private runner storage, never in git.

Structured metadata (durations, alternatives, negation, conditional eligibility, strength incl.
mixed, review flags) never enters the V9.4 dict. Downstream retrieval/matching reads it through:
    shadow.structured_for(job)  -> StructuredExtraction dict or None   (after a shadow/local extract)
    LocalV94(...).extract_structured(job)                            (direct use, no patching)
"""
import hashlib
import json
import time
from collections import OrderedDict
from pathlib import Path

from experiments.ml.engine import review, v94_adapter

MODES = ("legacy", "shadow", "local")
SHADOW_LOG = "extraction_shadow.jsonl"
STRUCTURED_SCHEMA = "jd-structured-extraction-v1"
_STRUCTURED = OrderedDict()  # bounded per-process registry: job key -> StructuredExtraction
_MAX_STRUCTURED = 512


def job_key(job):
    """Stable key: Job ID plus a hash of the raw JD (a changed description never reuses stale metadata)."""
    raw = str(job.get("Job description", ""))
    return f"{job.get('Job ID', '')}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


def _remember(job, structured):
    _STRUCTURED[job_key(job)] = structured
    _STRUCTURED.move_to_end(job_key(job))
    while len(_STRUCTURED) > _MAX_STRUCTURED:
        _STRUCTURED.popitem(last=False)


def structured_for(job):
    """Structured local extraction for this job (same raw JD) if the local engine processed it, else None."""
    return _STRUCTURED.get(job_key(job))


class LocalV94:
    """Local engine + adapter behind the V9.4 extract(job) interface."""

    def __init__(self, req_module, model_dir=None, cache=None, engine=None):
        self.req = req_module
        if getattr(req_module, "VERSION", None) != v94_adapter.CONTRACT_VERSION:
            raise ValueError("requirement_engine version differs from the adapter contract")
        if engine is None:
            from experiments.ml.engine.extract import Engine
            engine = Engine.load(model_dir, cache)
        self.engine = engine

    def extract_structured(self, job):
        """V9.4 dict plus everything the matcher needs, keyed by the same requirement IDs."""
        out, adapted, assessment = self.extract(job)
        return {"schema": STRUCTURED_SCHEMA, "job_key": job_key(job), "v94": out, "language": self.last_language,
                "requirements": {r["id"]: {**r, **adapted["local_metadata"].get(r["id"], {})} for r in out["requirements"]},
                "review": assessment, "adapter": adapted["adapter"]}

    def extract(self, job):
        result = self.engine.extract(job["Job description"], title=job.get("Title", ""), company=job.get("Company", ""),
                                     job_id=str(job.get("Job ID", "adhoc")))
        self.last_language = result.get("language", "")
        error, adapted = None, None
        try:
            adapted = v94_adapter.adapt(job, result, self.req.validate, self.req.units)
        except ValueError as e:
            error = e
        assessment = review.assess(result, adapted, error)
        if error is not None:
            raise ValueError(f"Local extraction failed review: {error}") from error
        # The V9.4 dict stays exactly what requirement_engine.validate() returned: matching_engine.prepare()
        # re-validates and requires equality. Blocking review travels separately (structured["review"]).
        return dict(adapted["extraction"]), adapted, assessment


def compare(legacy, local, assessment, source_units):
    """Unit-level agreement between the paid (legacy) and local V9.4 outputs."""
    def per_unit(ext):
        d = {}
        for r in (ext or {}).get("requirements", []):
            d.setdefault(r["unit_id"], set()).add((r["kind"], r["category"]))
        return d
    a, b = per_unit(legacy), per_unit(local)
    ids = [u["id"] for u in source_units]
    elig = v94_adapter.ELIGIBILITY_CATEGORIES

    def has(d, u, pred):
        return any(pred(k, c) for k, c in d.get(u, ()))
    mand_a = {u for u in ids if has(a, u, lambda k, c: k == "mandatory")}
    mand_b = {u for u in ids if has(b, u, lambda k, c: k == "mandatory")}
    el_a = {u for u in ids if has(a, u, lambda k, c: c in elig)}
    el_b = {u for u in ids if has(b, u, lambda k, c: c in elig)}
    return {"source_units": len(ids),
            "coverage_agreement": round(sum((u in a) == (u in b) for u in ids) / len(ids), 4) if ids else None,
            "mandatory_units": {"legacy": len(mand_a), "local": len(mand_b), "both": len(mand_a & mand_b),
                                "legacy_only": sorted(mand_a - mand_b), "local_only": sorted(mand_b - mand_a)},
            "eligibility_units": {"legacy": len(el_a), "local": len(el_b), "both": len(el_a & el_b),
                                  "legacy_only": sorted(el_a - el_b), "local_only": sorted(el_b - el_a)},
            "status": {"legacy": (legacy or {}).get("status"), "local": (local or {}).get("status")},
            "local_review_level": assessment["level"] if assessment else None}


def install(req_module, mode="legacy", model_dir="models/config_c", cache=".ml_cache", log_dir=".", engine=None):
    """Patch requirement_engine.Extractor for shadow/local mode. Returns the mode actually installed."""
    if mode not in MODES:
        raise ValueError(f"Unknown extraction mode {mode!r}")
    if mode == "legacy":
        return "legacy"
    base = req_module.Extractor
    if getattr(base, "_local_mode", None):
        return base._local_mode
    state = {"local": None}
    log = Path(log_dir) / SHADOW_LOG

    def local():
        if state["local"] is None:
            state["local"] = LocalV94(req_module, model_dir, cache, engine=engine)
        return state["local"]

    class ModalExtractor(base):
        _local_mode = mode

        def extract(self, job):
            if mode == "local":
                structured = local().extract_structured(job)
                _remember(job, structured)
                return structured["v94"]
            legacy = super().extract(job)  # unchanged paid result is what the pipeline receives
            try:  # nothing below may affect the legacy result: local, comparison and logging failures are contained
                rec = {"job_id": str(job.get("Job ID", "")), "mode": "shadow", "time": time.time()}
                try:
                    t0 = time.perf_counter()
                    structured = local().extract_structured(job)
                    _remember(job, structured)
                    out = structured["v94"]
                    rec.update(seconds=round(time.perf_counter() - t0, 3),
                               comparison=compare(legacy, out, structured["review"], structured["adapter"].get("source_units", [])),
                               review={"level": structured["review"]["level"], "flags": structured["review"]["flags"]},
                               local=out, structured=structured["requirements"])
                except Exception as e:
                    rec.update(error=f"{type(e).__name__}: {e}"[:300])
                rec["legacy"] = legacy
                with log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            except Exception:  # noqa: BLE001 - e.g. unwritable log directory; shadow never raises
                pass
            return legacy

    req_module.Extractor = ModalExtractor
    return mode


def summarize(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    ok = [r for r in rows if "comparison" in r]
    agg = lambda f: round(sum(f(r) for r in ok) / len(ok), 4) if ok else None
    return {"jobs": len(rows), "local_errors": len(rows) - len(ok),
            "mean_coverage_agreement": agg(lambda r: r["comparison"]["coverage_agreement"] or 0),
            "mandatory_unit_recall_vs_legacy": round(sum(r["comparison"]["mandatory_units"]["both"] for r in ok) /
                                                     max(1, sum(r["comparison"]["mandatory_units"]["legacy"] for r in ok)), 4),
            "eligibility_unit_recall_vs_legacy": round(sum(r["comparison"]["eligibility_units"]["both"] for r in ok) /
                                                       max(1, sum(r["comparison"]["eligibility_units"]["legacy"] for r in ok)), 4),
            "jobs_with_legacy_only_eligibility": sum(bool(r["comparison"]["eligibility_units"]["legacy_only"]) for r in ok),
            "local_review_levels": {lv: sum(r["review"]["level"] == lv for r in ok) for lv in ("critical", "warning", "informational", "none")},
            "mean_local_seconds": agg(lambda r: r["seconds"])}


if __name__ == "__main__":
    import sys
    print(json.dumps(summarize(sys.argv[1]), indent=2))
