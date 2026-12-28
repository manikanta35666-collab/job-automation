"""V12.2 production operations: deferral reasons, queue priority, primary-vacancy resolution, status sync,
incomplete-JD recovery and the Dashboard. Pure helpers plus small Sheets writers (batched).

Join key everywhere: the canonical Job ID (Jobs column R). The legacy Jobs column A is never used to join.
Nothing here deletes rows, overwrites PDFs, resets decisions or changes budgets.
"""
import json
import re
from datetime import datetime, timedelta, timezone

ATS_SOURCES = ("greenhouse", "ashby", "lever", "personio", "smartrecruiters")
AGGREGATOR_COMPANIES = ("jobgether",)          # recruiting aggregators re-posting other employers' vacancies
PAID_PRIORITIES = ("High", "Medium")           # relevance tiers that normally receive paid matching
MATCHING_ONLY = {"soft_allocation", "escalation_limit"}  # deferrals that stop paid MATCHING but not resume writing
DONE = {"Manual review", "Resume ready"}       # AI Results statuses of a completed evaluation

# ------------------------------------------------------------------ deferrals
DEFERRAL = [  # (pattern in the deferral message, reason code, human text, retry condition)
    (r"fallback limit for this process", "escalation_limit", "per-run paid matching limit reached", "next run"),
    (r"soft allocation|reserved for resume", "soft_allocation", "remaining daily budget reserved for resume writing", "next run or after 00:00 UTC"),
    (r"incremental cap", "test_cap", "test spending cap reached", "next run"),
    (r"month", "monthly_budget", "monthly budget ($10) exhausted", "1st of next month"),
    (r"\bday|daily", "daily_budget", "daily budget ($0.33) exhausted", "after 00:00 UTC"),
    (r"max_requests|request limit|requests per process|too many requests in this process", "request_limit", "paid request limit for this run (12) reached", "next run"),
    (r"rpm|rate", "rate_limit", "API rate limit", "next run"),
]


def classify_deferral(message, usage=None):
    """usage: BudgetClient.summary(); the client's own budget deferrals carry no text, so the ledger decides."""
    m = str(message or "")
    for pat, code, text, retry in DEFERRAL:
        if re.search(pat, m, re.I):
            return {"code": code, "text": text, "retry": retry, "message": m[:200]}
    if usage:
        for key, code in (("month_remaining_usd", "monthly_budget"), ("day_remaining_usd", "daily_budget")):
            try:
                if float(usage.get(key, 1)) < 0.25:
                    _, c, text, retry = next(d for d in DEFERRAL if d[1] == code)
                    return {"code": c, "text": text + f" (${float(usage[key]):.3f} left; the next request needs more)", "retry": retry, "message": m[:200]}
            except (TypeError, ValueError):
                pass
    return {"code": "budget_or_request_other", "text": "paid request deferred by the budget client", "retry": "next run", "message": m[:200]}


def deferral_status(d):
    return f"Deferred: {d['text']} (retry: {d['retry']})"


# ------------------------------------------------------------------ queue priority
def tier(jid, job, record, manual_requests, doc_requests, now=None):
    """Lower is earlier. 0 document requests, 1 evaluation requests, 2 new High, 3 High backlog, 4 Medium, 5 rest."""
    if jid in doc_requests:
        return 0
    if jid in manual_requests:
        return 1
    pr = str(job.get("Priority", ""))
    now = now or datetime.now(timezone.utc)
    first = str(job.get("First seen UTC", ""))
    try:
        new = now - datetime.fromisoformat(first.replace("Z", "+00:00")) <= timedelta(hours=36)
    except ValueError:
        new = False
    if pr == "High":
        return 2 if new else 3
    if pr == "Medium":
        return 4
    return 5


def order_key(jid, job, record, manual_requests, doc_requests, relevance):
    t = tier(jid, job, record, manual_requests, doc_requests)
    return (t, -float(relevance or 0), "berlin" not in str(job.get("Location", "")).lower(), str(job.get("First seen UTC", "")))


# ------------------------------------------------------------------ primary-vacancy resolution
def _src_rank(job):
    src = str(job.get("Source", "")).lower()
    return 0 if src in ATS_SOURCES else 1


def _title_key(t):
    return re.sub(r"\(.*?\)|\b[mwfdx](?:/[mwfdx])+\b|[^a-z0-9]+", " ", str(t).lower()).split()


def _shingles(text):
    w = re.sub(r"[^a-z0-9äöüß]+", " ", str(text).lower()).split()
    return set(zip(w, w[1:], w[2:]))


def aggregator_relation(a, b):
    """A recruiting aggregator (e.g. Jobgether) re-posting another employer's vacancy: same title, near-identical text."""
    ca, cb = str(a.get("Company", "")).lower(), str(b.get("Company", "")).lower()
    if not (any(x in ca for x in AGGREGATOR_COMPANIES) or any(x in cb for x in AGGREGATOR_COMPANIES)):
        return ""
    ta = _title_key(a.get("Title"))
    if ta != _title_key(b.get("Title")):
        return ""
    if len(ta) >= 5:  # identical, distinctive title (aggregators rewrite the text, e.g. "listed on behalf of a partner")
        return "aggregator re-post"
    s1, s2 = _shingles(a.get("Job description")), _shingles(b.get("Job description"))
    if s1 and s2 and len(s1 & s2) / len(s1 | s2) >= 0.5:
        return "aggregator re-post"
    return ""


def resolve(jobs, records, apps, related):
    """Returns {job_id: {"role": "primary"|"secondary"|"review", "other": id, "relation": str}} for related vacancies only.

    The record with history (application, PDF or completed evaluation) stays primary; otherwise the original employer
    ATS record beats an aggregator listing; a confirmed identity on equal sources keeps the earliest record. Anything
    ambiguous between two employer ATS records (possibly distinct requisitions) goes to manual duplicate review.
    Alternate records are never merged or deleted; their URLs and history stay in place."""
    ids = list(jobs)
    out = {}
    by_company = {}
    for j in ids:
        by_company.setdefault(re.sub(r"[^a-z0-9]", "", str(jobs[j].get("Company", "")).lower())[:12], []).append(j)
    pairs = []
    agg = [j for j in ids if any(x in str(jobs[j].get("Company", "")).lower() for x in AGGREGATOR_COMPANIES)]
    for group in by_company.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                rel = related(jobs[a], jobs[b])
                if rel:
                    pairs.append((a, b, rel))
    for a in agg:
        for b in ids:
            if b != a and b not in agg:
                rel = aggregator_relation(jobs[a], jobs[b])
                if rel:
                    pairs.append((a, b, rel))

    def history(j):
        app = apps.get(j, {})
        return app.get("Application Status","") not in ("","Not applied") or bool(app.get("Resume URL") or app.get("Resume File ID") or app.get("Additional resume PDF")) or records.get(j, {}).get("Processing Status") in DONE

    for a, b, rel in pairs:
        ha, hb = history(a), history(b)
        if ha != hb:
            p, s = (a, b) if ha else (b, a)
        elif rel == "aggregator re-post":
            p, s = (b, a)  # pairs are built (aggregator, employer): the employer's own posting is primary
        elif _src_rank(jobs[a]) != _src_rank(jobs[b]):
            p, s = (a, b) if _src_rank(jobs[a]) < _src_rank(jobs[b]) else (b, a)
        elif rel in ("confirmed identity", "aggregator re-post"):
            p, s = sorted((a, b), key=lambda j: str(jobs[j].get("First seen UTC", "")))
        else:
            for j, o in ((a, b), (b, a)):
                if out.get(j, {}).get("role") != "secondary":
                    out[j] = {"role": "review", "other": o, "relation": rel}
            continue
        out[s] = {"role": "secondary", "other": p, "relation": rel}
        if out.get(p, {}).get("role") != "secondary":
            out[p] = {"role": "primary", "other": s, "relation": rel}
    return out


def duplicate_status(r):
    if r["role"] == "secondary":
        return f"Duplicate of {r['other']} ({r['relation']}); evaluated on the primary record"
    if r["role"] == "review":
        return f"Duplicate review needed with {r['other']} ({r['relation']}); add the right one to Manual Jobs to evaluate it"
    return ""


# ------------------------------------------------------------------ incomplete job descriptions
def incomplete(job):
    jd = str(job.get("Job description", ""))
    words = len(jd.split())
    return words < 90 or (len(jd) < 600 and not re.search(r"\b(requirements?|qualifications?|you (?:have|bring)|your profile|anforderungen|dein profil|ihr profil)\b", jd, re.I))


def recover_jd(job, fetch):
    """Try the employer's own feeds/pages (permitted sources only). Returns longer text or ''."""
    url = str(job.get("URL", ""))
    cands = []
    m = re.search(r"([a-z0-9-]+)\.jobs\.personio\.(?:de|com)/job/(\d+)", url)
    if m:
        import requests
        from bs4 import BeautifulSoup
        for lang in ("de", "en"):
            try:
                soup = BeautifulSoup(requests.get(f"https://{m.group(1)}.jobs.personio.de/xml?language={lang}", timeout=20).content, "xml")
                for pos in soup.find_all("position"):
                    if pos.find("id") and pos.find("id").get_text() == m.group(2):
                        cands.append(html_to_text(pos.get_text("\n", strip=True)))
            except Exception:
                pass
    if not cands:  # the employer feed is authoritative; the page is only a fallback (it may list other jobs)
        try:
            cands.append(html_to_text(fetch(url)["description"]))
        except Exception:
            pass
    best = max(cands, key=len, default="")
    return best if len(best.split()) >= max(150, 2 * len(str(job.get("Job description", "")).split())) else ""


def html_to_text(text):
    """Personio feeds embed HTML inside XML values; keep readable text with line breaks."""
    if "<" not in str(text):
        return str(text)
    from bs4 import BeautifulSoup
    t = BeautifulSoup(str(text), "html.parser").get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", t)


def has_markup(jd):
    return bool(re.search(r"<(?:p|span|div|li|ul|br|strong)\b[^>]*>", str(jd)))


# ------------------------------------------------------------------ status sync + dashboard
def desired_statuses(jobs, records, apps, markers):
    """Jobs 'AI status' derived from the authoritative tabs (+ this run's markers)."""
    out = {}
    for j, job in jobs.items():
        rec, app = records.get(j, {}), apps.get(j, {})
        st = rec.get("Processing Status", "")
        if j in markers:
            out[j] = markers[j]
        elif st == "Budget Deferred" and completed(rec):
            out[j] = "Evaluated; resume writing deferred by the budget (retry: next run)"
        elif st == "Budget Deferred":
            out[j] = "Deferred: " + (rec.get("Last Error") or "budget") + " (retry: next run)"
        elif st:
            out[j] = st
        elif app.get("Resume URL") or app.get("Resume File ID"):
            out[j] = "Resume ready (historical evaluation unavailable)"
        else:
            out[j] = job.get("AI status") or "Pending"
    return out


def sync_job_statuses(ss, jobs_rows, desired):
    """One batch write of Jobs!W for rows whose status differs. jobs_rows: {job_id: (row_number, job)}."""
    ws = ss.worksheet("Jobs")
    header = ws.row_values(1)
    col = header.index("AI status") + 1
    letter = chr(64 + col)
    updates = [{"range": f"{letter}{row}", "values": [[desired[j]]]} for j, (row, job) in jobs_rows.items()
               if row and desired.get(j) and job.get("AI status") != desired[j]]
    for i in range(0, len(updates), 400):
        ws.batch_update(updates[i:i + 400], value_input_option="RAW")
    return len(updates)


def completed(rec):
    """A completed professional evaluation: numeric score, finished status, not a local-only 'Not assessed' result."""
    try:
        float(rec.get("Match Score"))
    except (TypeError, ValueError):
        return False
    if str(rec.get("Reasoning", "")).startswith("Not assessed"):
        return False
    # "Budget Deferred" with a score = evaluation complete, only the resume writing was deferred
    return rec.get("Processing Status") in DONE or (rec.get("Processing Status") == "Budget Deferred" and rec.get("Recommendation") in ("Apply", "Review", "Skip"))


def counters(jobs, records, apps, statuses, usage, run, queue=None):
    dup_secondary = sum(1 for s in statuses.values() if s.startswith("Duplicate of"))
    done = {j: r for j, r in records.items() if completed(r)}
    rec_counts = {k: sum(1 for r in done.values() if r.get("Recommendation") == k) for k in ("Apply", "Review", "Skip")}
    deferred = {}
    for s in statuses.values():
        if s.startswith("Deferred") or s.startswith("Awaiting paid matching"):
            key = re.sub(r"\s*\(retry:.*", "", s)
            deferred[key] = deferred.get(key, 0) + 1
    local_only = sum(1 for r in records.values() if str(r.get("Reasoning", "")).startswith("Not assessed"))
    awaiting_local = sum(1 for j, job in jobs.items() if j not in records and not statuses.get(j, "").startswith(("Duplicate", "Incomplete", "Deferred", "Awaiting", "Resume ready"))
                         and job.get("Application status") == "Not applied" and str(job.get("Priority", "")).lower() != "excluded")
    awaiting_paid = sum(deferred.values())
    resumes_ready = sum(1 for a in apps.values() if a.get("Resume URL") or a.get("Resume File ID"))
    queue = queue or {}

    def auto(r):
        try:
            return float(r.get("Match Score")) >= 85 and r.get("Recommendation") == "Apply" and json.loads(r.get("Mandatory Blockers") or "null") == []
        except (TypeError, ValueError):
            return False
    has_pdf = lambda j: bool(apps.get(j, {}).get("Resume URL") or apps.get(j, {}).get("Resume File ID"))  # noqa: E731
    queued_resumes = sum(1 for j, r in records.items() if completed(r) and not has_pdf(j)
                         and (auto(r) or queue.get(j, {}).get("Your decision") in ("Generate resume", "Regenerate legacy")))
    awaiting_decision = sum(1 for a in apps.values() if a.get("Document Status") == "Awaiting resume approval")
    submitted = sum(1 for a in apps.values() if a.get("Application Status") not in ("", "Not applied"))
    rows = [
        ("Discovered records (Jobs rows)", len(jobs)),
        ("Verified unique vacancies (excluding duplicate re-posts)", len(jobs) - dup_secondary),
        ("Awaiting local evaluation", awaiting_local),
        ("Locally assessed only (Not assessed, no paid matching)", local_only),
        ("Awaiting paid matching / deferred", awaiting_paid),
        ("Completed professional evaluations", len(done)),
        ("  Apply", rec_counts["Apply"]), ("  Review", rec_counts["Review"]), ("  Skip", rec_counts["Skip"]),
        ("  Score 85+ (completed evaluations)", sum(1 for r in done.values() if float(r["Match Score"]) >= 85)),
        ("Deferred by reason", json.dumps(deferred, ensure_ascii=False) if deferred else "none"),
        ("Duplicate re-posts (secondary records)", dup_secondary),
        ("Duplicate pairs needing your review", sum(1 for s in statuses.values() if s.startswith("Duplicate review"))),
        ("Incomplete job descriptions (paste full JD in Manual Jobs)", sum(1 for s in statuses.values() if s.startswith("Incomplete"))),
        ("Resumes queued for writing (your approvals + automatic 85+ Apply)", queued_resumes),
        ("Evaluated jobs awaiting your resume decision", awaiting_decision),
        ("Resumes ready", resumes_ready),
        ("Applications submitted (status other than Not applied)", submitted),
        ("Spend today (USD, limit 0.33)", round(float(usage.get("day_usd", 0)), 4)),
        ("Spend this month (USD, limit 10)", round(float(usage.get("month_usd", 0)), 4)),
        ("Automatic resume threshold", "85+ Apply, no blockers, Germany location"),
        ("Latest successful production run (UTC)", run.get("finished_utc", "")),
        ("Next scheduled run (UTC, approx.; GitHub may delay)", run.get("next_utc", "")),
        ("Production status", run.get("status", "")),
        ("Note on scores", "Applications 'Match Score' = score when that resume was generated; AI Results 'Match Score' = current professional fit."),
    ]
    return rows


def write_dashboard(ss, rows):
    ws = ss.worksheet("Dashboard")
    values = [["Metric", "Value"]] + [[k, v] for k, v in rows]
    ws.batch_clear([f"A1:B{max(ws.row_count, len(values) + 5)}"])
    ws.update(range_name="A1", values=values, value_input_option="RAW")
    return len(values) - 1


def next_run_utc(now=None, every_hours=4, minute=7):
    now = now or datetime.now(timezone.utc)
    t = now.replace(minute=minute, second=0, microsecond=0)
    while t <= now or t.hour % 2:
        t += timedelta(hours=1)
    return t.strftime("%Y-%m-%d %H:%M")
