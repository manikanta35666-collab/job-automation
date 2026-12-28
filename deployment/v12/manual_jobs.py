"""Manual Jobs intake: the owner pastes a job description and/or a job URL into the "Manual Jobs" tab.

The intake does not evaluate or write resumes itself. It turns each pending row into a normal Jobs-sheet
vacancy (same identity rules, same duplicate protection as discovery) and hands the Job ID to the existing
V12 pipeline with manual priority. Results are written back to the row.

Actions
  Evaluate                        professional evaluation (paid fallback allowed regardless of relevance)
  Generate resume                 evaluate, then generate the tailored resume (published for manual review)
  Generate resume + cover letter  as above; the cover letter module is not implemented yet (noted on the row)
  Prepare application             as Generate resume; application preparation is not implemented yet (noted)
  Hold                            ignored
Safeguards kept: German-above-B1 blocker, eligibility review flags, factual resume validation, budget caps.
A manual request authorises document preparation only, never application submission.
"""
import hashlib
import json
import re
import urllib.robotparser
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup
from jd_quality import lever_full,health,fetch_exact

TAB = "Manual Jobs"
HEADERS = ["ID", "Company", "Job Title", "Location", "Job URL", "Job Description", "Action", "Processing Status",
           "Professional Fit Score", "Recommendation", "Resume Link", "Cover Letter Link", "Notes", "Created At", "Processed At"]
ACTIONS = ["Evaluate", "Generate resume", "Generate resume + cover letter", "Prepare application", "Hold"]
GENERATE = {"Generate resume", "Generate resume + cover letter", "Prepare application"}
PENDING = {"", "Pending", "Retry"}
UA = {"User-Agent": "PersonalJobTracker/1.0 (manual job intake for one candidate)"}
NO_FETCH = ("linkedin.com", "indeed.", "glassdoor.", "xing.com", "hiring.cafe", "stepstone.")
COL = {h: i + 1 for i, h in enumerate(HEADERS)}


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_tab(ss):
    """Create the tab (once) with header, dropdown and layout. Existing rows are never touched."""
    try:
        ws = ss.worksheet(TAB)
    except Exception:
        ws = ss.add_worksheet(title=TAB, rows=500, cols=len(HEADERS))
        ws.update(range_name="A1", values=[HEADERS], value_input_option="RAW")
        ws.freeze(rows=1)
        ss.batch_update({"requests": [
            {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1},
                            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "backgroundColor": {"red": .84, "green": .89, "blue": .96}}},
                            "fields": "userEnteredFormat(textFormat,backgroundColor)"}},
            *[{"updateDimensionProperties": {"range": {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                                             "properties": {"pixelSize": w}, "fields": "pixelSize"}}
              for i, w in enumerate([190, 150, 220, 130, 220, 320, 200, 230, 90, 110, 200, 130, 320, 150, 150])]]})
    header = ws.row_values(1)
    if header != HEADERS:
        raise RuntimeError(f"'{TAB}' header differs from the expected schema; not modified: {header}")
    ss.batch_update({"requests": [{"setDataValidation": {
        "range": {"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": COL["Action"] - 1, "endColumnIndex": COL["Action"]},
        "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": a} for a in ACTIONS]}, "strict": True, "showCustomUi": True}}}]})
    return ws


# ---------------------------------------------------------------- URL retrieval (employer / ATS pages only)
def _get(url, **kw):
    from recovery_transport import get
    r = get(url, timeout=20, headers=UA, allow_redirects=False, **kw)
    r.raise_for_status()
    return r


def _text(html):
    return BeautifulSoup(html or "", "html.parser").get_text("\n", strip=True)


def allowed(url):
    host = urlsplit(url).netloc.lower()
    if any(b in host for b in NO_FETCH):
        return False, "this site is not fetched automatically; paste the job description"
    try:
        rp = urllib.robotparser.RobotFileParser(f"{urlsplit(url).scheme}://{urlsplit(url).netloc}/robots.txt")
        rp.read()
        if not rp.can_fetch(UA["User-Agent"], url):
            return False, "the site's robots.txt does not allow automated retrieval; paste the job description"
    except Exception:
        pass  # unreadable robots.txt: treat as allowed, as browsers and the ATS APIs do
    return True, ""


def fetch(url):
    """Return dict(company,title,location,description,source) for an employer/ATS job URL, or raise ValueError."""
    u = url.strip()
    m = re.search(r"(?:job-boards|boards)\.greenhouse\.io/([^/?#]+)/jobs/(\d+)", u) or re.search(r"[?&]gh_jid=(\d+)", u)
    if m and m.re.pattern.startswith("(?:job"):
        j = _get(f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}?content=true").json()
        import html as H
        return {"company": m.group(1), "title": j.get("title"), "location": (j.get("location") or {}).get("name"),
                "description": _text(H.unescape(j.get("content", ""))), "source": "greenhouse"}
    m = re.search(r"jobs\.(?:eu\.)?lever\.co/([^/?#]+)/([0-9a-f-]{36})", u)
    if m:
        host = "api.eu.lever.co" if "jobs.eu.lever.co/" in u else "api.lever.co"
        j = _get(f"https://{host}/v0/postings/{m.group(1)}/{m.group(2)}").json()
        return {"company": m.group(1), "title": j.get("text"), "location": (j.get("categories") or {}).get("location"),
                "description": lever_full(j), "source": "lever"}
    m = re.search(r"jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f-]{36})", u)
    if m:
        for j in _get(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}").json().get("jobs", []):
            if m.group(2) in (j.get("id"), str(j.get("jobUrl", "")).rstrip("/").split("/")[-1]):
                return {"company": m.group(1), "title": j.get("title"), "location": j.get("location"),
                        "description": j.get("descriptionPlain") or _text(j.get("descriptionHtml")), "source": "ashby"}
        raise ValueError("Ashby posting not found (closed?)")
    m = re.search(r"([a-z0-9-]+)\.jobs\.personio\.(?:de|com)/job/(\d+)", u)
    if m:
        soup = BeautifulSoup(_get(f"https://{m.group(1)}.jobs.personio.de/xml?language=en").content, "xml")
        for p in soup.find_all("position"):
            if p.find("id") and p.find("id").get_text() == m.group(2):
                return {"company": m.group(1), "title": p.find("name").get_text(), "location": p.find("office").get_text() if p.find("office") else "",
                        "description": p.get_text(" ", strip=True), "source": "personio"}
        raise ValueError("Personio posting not found (closed?)")
    ok, why = allowed(u)
    if not ok:
        raise ValueError(why)
    page = _get(u).text
    soup = BeautifulSoup(page, "html.parser")
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except ValueError:
            continue
        for d in (data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []):
            if isinstance(d, dict) and d.get("@type") in ("JobPosting", ["JobPosting"]):
                loc = d.get("jobLocation") or {}
                loc = loc[0] if isinstance(loc, list) and loc else loc
                addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
                return {"company": (d.get("hiringOrganization") or {}).get("name") if isinstance(d.get("hiringOrganization"), dict) else "",
                        "title": d.get("title"), "location": ", ".join(x for x in (addr.get("addressLocality"), addr.get("addressCountry") if isinstance(addr.get("addressCountry"), str) else "") if x),
                        "description": _text(d.get("description")), "source": "jsonld"}
    main = soup.find("main") or soup.body
    text = _text(str(main)) if main else ""
    if len(text) < 400:
        raise ValueError("no readable job description on the page; paste it into Job Description")
    return {"company": "", "title": (soup.title.get_text(strip=True) if soup.title else ""), "location": "", "description": text[:45000], "source": "page"}


def guess(desc):
    """Best-effort company/title/location from a pasted JD (explicit labels or the first lines)."""
    out = {}
    for key, pat in (("company", r"^(?:company|unternehmen|employer)\s*[:\-]\s*(.+)$"), ("title", r"^(?:job title|title|position|role|stelle)\s*[:\-]\s*(.+)$"),
                     ("location", r"^(?:location|standort|ort|arbeitsort)\s*[:\-]\s*(.+)$")):
        m = re.search(pat, desc, re.I | re.M)
        if m:
            out[key] = m.group(1).strip()[:120]
    if "title" not in out:
        first = next((ln.strip() for ln in desc.splitlines() if 5 <= len(ln.strip()) <= 110), "")
        if re.search(r"\b(manager|owner|lead|head|director|product|engineer|analyst|specialist)\b", first, re.I):
            out["title"] = first
    if "location" not in out:
        m = re.search(r"(?m)^(Berlin|Munich|München|Hamburg|Frankfurt|Cologne|Köln|Düsseldorf|Stuttgart|Leipzig|Remote(?: in Germany)?)(?:\s*[,|–-].*)?$", desc)
        if m:
            out["location"] = m.group(1)
    return out


# ---------------------------------------------------------------- intake
class Intake:
    def __init__(self, ss, sheets_sync, job_filter, related):
        self.ss, self.S, self.F, self.related = ss, sheets_sync, job_filter, related
        self.ws = ensure_tab(ss)
        self.requests = {}   # job_id -> {"action", "row"}
        self.notes = {}      # row -> the owner's notes at import time
        self.rows = {}

    def _set(self, row, values):
        if "Notes" in values:  # never overwrite the owner's own notes: system notes are appended once
            own = self.notes.get(row, "")
            add = values["Notes"]
            values = dict(values, Notes=own if (not add or add in own) else (own + " | " if own else "") + add)
        cells = [{"range": f"{chr(64 + COL[k])}{row}", "values": [[v]]} for k, v in values.items()]
        if cells:
            self.ws.batch_update(cells, value_input_option="RAW")

    def import_pending(self, jobs):
        """jobs: {job_id: (row, job)} snapshot of the Jobs sheet. Returns {job_id: action}."""
        values = self.ws.get_all_values()
        jobs_ws = self.ss.worksheet("Jobs")
        # Re-read the authoritative table before constructing any new jobs.
        # This ensures interrupted imports can be retried by stable identity.
        snapshot = jobs_ws.get_all_values()
        header = jobs_ws.row_values(1)
        last_row = self.S.validate_jobs_snapshot(snapshot, header)
        jobs = {}
        for rownum, raw in enumerate(snapshot[1:], 2):
            record = dict(zip(header, raw + [""] * (len(header) - len(raw))))
            jid = record.get("Job ID")
            if jid:
                jobs[jid] = (rownum, record)
        appended = []
        links = []
        recovery_count=0
        for i, raw in enumerate(values[1:], start=2):
            row = dict(zip(HEADERS, raw + [""] * (len(HEADERS) - len(raw))))
            self.notes[i] = row["Notes"]
            action, status = row["Action"].strip(), row["Processing Status"].strip()
            if action == "Hold" or not any(row[k].strip() for k in ("Job URL","Job Description","Company","Job Title")):
                continue
            # Blank Action means intake/recovery only, never document authorization.
            if row["ID"] and status not in PENDING:
                self.rows[row["ID"]] = (i, row)       # already imported: keep for write-back
                if status.startswith(("Queued", "Evaluated", "Deferred")):
                    self.requests[row["ID"]] = {"action": action, "row": i}
                continue
            if status not in PENDING:
                # Import the incomplete record without a fresh network call
                # when the owner already supplied employer, title and URL.
                if not row["ID"] and status in ("Needs job description","JD recovery pending","JD access blocked","JD partially retrieved","Manual JD required") and all(row[k].strip() for k in ("Company","Job Title","Job URL")):
                    pass
                # A user who completes previously missing input should not need
                # to discover a hidden Retry status before the row can be imported.
                elif not row["ID"] and ((status in ("Needs job description","Manual JD required","JD access blocked","JD partially retrieved") and health({"Source":"manual","Job description":row["Job Description"]})["ready"]) or (status=="Needs details" and all(row[k].strip() for k in ("Company","Job Title")))):
                    pass
                elif not row["ID"] and status in ("Needs job description","JD recovery pending") and row["Job URL"] and recovery_count<5:
                    # Retry a missing JD at most once per 48h, and at most
                    # five such manual rows per run. Do not fetch blocked sites.
                    try:
                        age=(datetime.now(timezone.utc)-datetime.fromisoformat(row["Processed At"])).total_seconds()
                        if age<172800:continue
                    except (ValueError,TypeError):pass
                    recovery_count+=1
                else:continue
            try:
                jid, note = self._one(i, row, jobs, header, appended)
            except Exception as e:  # one bad row never stops the run
                self._set(i, {"Processing Status": "Error", "Notes": f"{type(e).__name__}: {str(e)[:250]}", "Processed At": now()})
                continue
            if jid:
                self.requests[jid] = {"action": action, "row": i}
                self.rows[jid] = (i, row)
                notes = [note] if note else []
                if action == "Generate resume + cover letter":
                    notes.append("Cover letter generation is not implemented yet; the resume is prepared.")
                if action == "Prepare application":
                    notes.append("Application preparation is not implemented yet; the resume is prepared.")
                links.append((i,jid,{"ID": jid, "Processing Status": "Queued", "Notes": " ".join(notes), "Created At": row["Created At"] or now()}))
        if appended:
            # Do not let the Sheets append API infer a table or starting column.
            # Use the exact A:W writer shared with discovery, and fail closed
            # if the sheet changed while we were fetching manual descriptions.
            current = jobs_ws.get_all_values()
            if current != snapshot:
                raise RuntimeError("Jobs changed during manual intake; retry reconciliation")
            self.S.validate_jobs_snapshot(current, header)
            self.S.write_new_jobs(jobs_ws, last_row, appended)
            readback = jobs_ws.get_all_values()
            self.S.validate_jobs_snapshot(readback, header)
            idcol = header.index("Job ID")
            stored = [r[idcol] for r in readback[1:] if len(r) > idcol]
            if any(stored.count(r[idcol]) != 1 for r in appended):
                raise RuntimeError("Manual Jobs append identity readback failed")
        for i,jid,meta in links:self._set(i,meta)
        return {j: r["action"] for j, r in self.requests.items()}

    def _one(self, i, row, jobs, header, appended):
        url, desc = row["Job URL"].strip(), row["Job Description"].strip()
        info, notes = {}, []
        from deployment.v12.recovery_policy import unique_known_match, recovery_url, kind
        if url:
            matched=unique_known_match(url,jobs)
            if matched:
                jid,existing=matched
                if health(existing)["ready"] and not health({"Source":"manual","Job description":desc})["ready"]:
                    self._set(i,{"Job Description":existing["Job description"][:45000]})
                # Full owner-pasted text is reconciled by intake_v15 after link.
                return jid, "Linked existing exact vacancy; no duplicate or fetch."
        if url and not health({"Source":"manual","Job description":desc})["ready"] and not (row["Company"].strip() and row["Job Title"].strip()):
            # URL-only inputs need metadata; do not fetch arbitrary/no-fetch sites.
            try:
                from vacancy_identity import ats_identity
                if not ats_identity(url):raise ValueError("unsupported URL-only input; supply employer/title or paste full JD")
                info=fetch(url)
                if info.get("source")=="page":raise ValueError("unverified page; provide employer/title")
                incoming=info.get("description") or ""
                if health({"Source":"manual","Job description":incoming})["ready"]:
                    desc=incoming
                    self._set(i,{"Job Description":desc[:45000]})
            except Exception as e:
                state=kind(str(e))
                self._set(i,{"Processing Status":"Needs details","Notes":"Provide company/title and official job link or paste the full JD. "+str(e)[:160],"Processed At":now()})
                return None,""
        elif url and not all(row[k].strip() for k in ("Company","Job Title")) and not all(guess(desc).get(k) or row[h].strip() for k,h in (("company","Company"),("title","Job Title"))):
            try:
                from vacancy_identity import ats_identity
                if ats_identity(url):info = {k: v for k, v in fetch(url).items() if k != "description"}
            except Exception:
                info = {}
        if not url and (not desc or len(desc) < 300):
            self._set(i, {"Processing Status": "Needs job description",
                          "Notes": "Paste the full job description (at least a few paragraphs); a title or link alone cannot be evaluated.", "Processed At": now()})
            return None, ""
        g = guess(desc)
        company = row["Company"].strip() or (info.get("company") or "").strip() or g.get("company", "")
        title = row["Job Title"].strip() or (info.get("title") or "").strip() or g.get("title", "")
        location = row["Location"].strip() or (info.get("location") or "").strip() or g.get("location", "")
        missing = [k for k, v in (("Company", company), ("Job Title", title)) if not v]
        if missing:
            self._set(i, {"Processing Status": "Needs details", "Notes": f"Please fill in: {', '.join(missing)} (could not be extracted).", "Processed At": now()})
            return None, ""
        if not location:
            notes.append("Location not found; the eligibility check will flag it.")
        if url and not self.S.canonical_url(url):
            self._set(i, {"Processing Status": "Needs details", "Notes": "Job URL is invalid; correct it or remove it when a complete JD is pasted.", "Processed At": now()})
            return None, ""
        rec = {"URL": url, "Company": company, "Title": title, "Location": location}
        jid = self.S.generate_job_id(rec)
        if jid in jobs:
            return jid, "Already in Jobs (same vacancy); processed with manual priority. " + " ".join(notes)
        cand = {"Job ID": jid, "Company": company, "Title": title, "Location": location, "URL": url,
                "Canonical URL": self.S.canonical_url(url), "Job description": desc}
        for other, (_, existing) in jobs.items():
            rel = self.related(cand, existing)
            if rel:
                return other, f"Linked to existing job {other[:8]} ({rel}); not added twice. " + " ".join(notes)
        res = self.F.score_job(title, location, desc)
        ts = now()
        values = {"ID": hashlib.sha256("|".join(x.lower().strip() for x in (company, title, location)).encode()).hexdigest()[:24],
                  "Company": company, "Title": title, "Location": location, "URL": url, "Source": "manual",
                  "Language flag": res["Language flag"], "Discovered UTC": ts, "Status": "New", "Role category": res["Role category"],
                  "Seniority": res["Seniority"], "Language evidence": res["Language evidence"], "Experience mentioned": res["Experience mentioned"],
                  "Matched keywords": res["Matched keywords"], "Relevance score": res["Relevance score"],
                  "Priority": "Manual", "Job description": desc[:45000],
                  "Job ID": jid, "Canonical URL": self.S.canonical_url(url), "First seen UTC": ts, "Last seen UTC": ts,
                  "Application status": "Not applied", "AI status": "Pending"}
        unknown = [h for h in header if h not in values]
        if unknown:
            raise RuntimeError(f"Jobs sheet has columns the intake does not know: {unknown}")
        appended.append([values[h] for h in header])
        jobs[jid] = (None, {**values})
        return jid, "Added to Jobs. " + " ".join(notes)

    def writeback(self, snapshot):
        """Copy score, recommendation, resume link and status from the pipeline's sheets to the Manual Jobs rows."""
        (_, jobs), (_, apps), (_, records), (_, q) = snapshot
        for jid, (i, row) in self.rows.items():
            rec, entry = records.get(jid, (None, {}))[1], q.get(jid, (None, {}))[1]
            if not rec and not entry:
                continue
            reason = str(rec.get("Reasoning") or entry.get("Key strengths / reasoning") or "")
            not_assessed = reason.startswith("Not assessed")
            status = entry.get("Migration / processing status") or rec.get("Processing Status") or ""
            pdf = entry.get("Resume PDF") or ""
            action = row.get("Action", "")
            if pdf:
                state = "Resume ready"
            elif rec.get("Processing Status") == "Budget Deferred" or "budget" in status.lower():
                state = "Deferred (daily budget; retried next run)"
            elif action in GENERATE and rec:
                state = "Evaluated; resume not generated: " + (status or "see Review Queue")
            elif rec:
                state = "Evaluated"
            else:
                state = "Queued"
            job = jobs.get(jid, (None, {}))[1]
            fill = {k: job.get(src, "") for k, src in (("Company", "Company"), ("Job Title", "Title"), ("Location", "Location"))
                    if not str(row.get(k, "")).strip() and job.get(src)}
            self._set(i, {**fill, "Processing Status": state,
                          "Professional Fit Score": "Not assessed" if not_assessed else rec.get("Match Score", ""),
                          "Recommendation": rec.get("Recommendation", ""), "Resume Link": pdf, "Processed At": now()})
