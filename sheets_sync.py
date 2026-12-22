import os
import json
import hashlib
import pandas as pd
import gspread
import logging
import time
from gspread.http_client import HTTPClient
from gspread.exceptions import APIError

from datetime import datetime, timezone
from urllib.parse import (
    urlsplit,
    urlunsplit,
    parse_qsl,
    urlencode
)
from google.oauth2.service_account import Credentials
from gspread.utils import rowcol_to_a1


class SheetsQuotaHTTPClient(HTTPClient):
    """Retry explicit Sheets quota rejection only; never retry ambiguous writes.

    A 429 is a rejected request, unlike a timeout or transport failure where
    a write may already have committed. Bounded waits span the one-minute quota.
    """
    def request(self, *args, **kwargs):
        for attempt in range(4):
            try:
                return super().request(*args, **kwargs)
            except APIError as exc:
                if getattr(exc.response, "status_code", None) != 429 or attempt == 3:
                    raise
                delay = (65, 90, 120)[attempt]
                headers = getattr(exc.response, "headers", {}) or {}
                try:
                    delay = max(delay, min(180, int(headers.get("Retry-After", 0))))
                except (TypeError, ValueError):
                    pass
                logging.warning("Sheets quota rejected request; retry %d/3 in %ds", attempt + 1, delay)
                time.sleep(delay)


def connect():

    credentials = Credentials.from_service_account_info(
        json.loads(
            os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]
        ),
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets"
        ]
    )

    client = gspread.authorize(credentials, http_client=SheetsQuotaHTTPClient)

    return client.open_by_key(
        os.environ["GOOGLE_SHEET_ID"]
    )


from vacancy_identity import canonical_url, exact_keys, jd_hash, collapse_exact, ats_identity
from local_scoring import score_local
from jd_quality import health,prefer_incoming


def generate_job_id(row):

    url = canonical_url(row.get("URL", ""))

    if url:
        identity = "url|" + url
    else:
        identity = "|".join(
            str(row.get(key, "")).strip().lower()
            for key in ["Company", "Title", "Location"]
        )

    return hashlib.sha256(
        identity.encode("utf-8")
    ).hexdigest()[:24]


def get_or_create_sheet(
    spreadsheet, name, rows=2000, cols=40
):

    try:
        return spreadsheet.worksheet(name)

    except gspread.WorksheetNotFound:
        return spreadsheet.add_worksheet(
            title=name,
            rows=rows,
            cols=cols
        )


JOB_HEADERS = (
    "ID", "Company", "Title", "Location", "URL", "Source", "Language flag",
    "Discovered UTC", "Status", "Role category", "Seniority", "Language evidence",
    "Experience mentioned", "Matched keywords", "Relevance score", "Priority",
    "Job description", "Job ID", "Canonical URL", "First seen UTC", "Last seen UTC",
    "Application status", "AI status",
)


def _has_value(value):
    return value is not None and value != ""


def validate_jobs_snapshot(values, headers):
    if tuple(headers) != JOB_HEADERS:
        raise ValueError("Unexpected Jobs input schema; no rows overwritten")
    if not values:
        return 0
    width = len(JOB_HEADERS)
    if list(values[0][:width]) != list(JOB_HEADERS):
        raise ValueError("Jobs worksheet schema mismatch; no rows overwritten")
    last = 1
    seen = set()
    for i, raw in enumerate(values[1:], 2):
        if not any(map(_has_value, raw)):
            continue
        last = i
        row = list(raw[:width])
        if not any(map(_has_value, row)):
            continue
        row += [""] * (width - len(row))
        jid = row[17]
        # A pasted JD can have no URL. Admit that only for a manual row
        # with the exact fallback identity and nonempty employer/title.
        from deployment.v12.recovery_policy import safe_alias
        url_ok = safe_alias(dict(zip(JOB_HEADERS,row)))
        manual_no_url = (row[5] == "manual" and not row[4] and not row[18]
                         and bool(row[1] and row[2])
                         and jid == generate_job_id(dict(zip(JOB_HEADERS, row))))
        if (not row[0] or not isinstance(jid, str) or len(jid) != 24
            or any(c not in "0123456789abcdef" for c in jid)
            or not (url_ok or manual_no_url)):
            raise ValueError(f"Malformed or shifted Jobs row {i}; reconcile before sync")
        if jid in seen:
            raise ValueError(f"Duplicate Jobs identity at row {i}; reconcile before sync")
        seen.add(jid)
    return last


def write_new_jobs(ws, last_row, rows):
    if not rows:
        return
    if any(len(row) != len(JOB_HEADERS) for row in rows):
        raise ValueError("Unexpected Jobs row width; no new rows written")
    end = last_row + len(rows)
    if end > ws.row_count:
        ws.add_rows(end - ws.row_count)
    pending = ws.get(f"A{last_row + 1}:W{end}", value_render_option="FORMULA")
    if any(_has_value(value) for row in pending for value in row):
        raise ValueError("Jobs write destination is no longer empty")
    keys = (0, 17, 18, 21, 22)
    for i in range(0, len(rows), 100):
        batch = rows[i:i + 100]
        first = last_row + i + 1
        span = f"A{first}:W{first + len(batch) - 1}"
        ws.update(range_name=span, values=batch, value_input_option="RAW")
        readback = ws.get(span, value_render_option="UNFORMATTED_VALUE")
        if len(readback) != len(batch) or any(
            len(actual) != len(JOB_HEADERS)
            or any(actual[key] != expected[key] for key in keys)
            for actual, expected in zip(readback, batch)
        ):
            raise ValueError("New Jobs rows failed position or identity verification")


def sync_jobs(input_file="preview.csv"):

    spreadsheet = connect()

    ws = get_or_create_sheet(
        spreadsheet, "Jobs"
    )

    df = pd.read_csv(
        input_file,
        dtype=str,
        keep_default_na=False
    )

    required = {"Company", "Title", "Location", "URL"}

    if not required.issubset(df.columns):
        raise ValueError("Missing required job columns")

    now = datetime.now(timezone.utc).isoformat()

    df["Job ID"] = df.apply(
        generate_job_id, axis=1
    )

    df["Canonical URL"] = df["URL"].map(
        canonical_url
    )

    df = df.drop_duplicates(
        subset=["Job ID"]
    ).copy()

    df["First seen UTC"] = now
    df["Last seen UTC"] = now
    df["Application status"] = "Not applied"
    df["AI status"] = "Pending"

    headers = df.columns.tolist()

    values=ws.get_all_values()
    last_row=validate_jobs_snapshot(values,headers)
    if last_row==0:
        ws.update(range_name="A1:W1",values=[headers],value_input_option="RAW")
        ws.freeze(rows=1)
        last_row=1

    # Exact URL / provider identity aliases reuse the existing Job ID.
    # No row deletions, no title-only merges, no rewriting application history.
    lookup={}; existing_by_id={}
    for rownum,raw in enumerate(values[1:],2):
        j=dict(zip(headers,raw+[""]*(len(headers)-len(raw))))
        jid=j.get("Job ID")
        if not jid:continue
        if jid in existing_by_id:raise ValueError("Existing duplicate Job ID: reconcile before syncing")
        existing_by_id[jid]=(rownum,j)
        for key in exact_keys(j):lookup.setdefault(key,set()).add(jid)

    incoming=collapse_exact(df.to_dict("records"))
    updates=[];new=[];known=changed=conflicts=0
    refreshed=set()
    for j in incoming:
        hits=set()
        if j["Job ID"] in existing_by_id:hits.add(j["Job ID"])
        for k in exact_keys(j):hits.update(lookup.get(k,set()))
        if len(hits)>1:
            conflicts+=1;continue
        if not hits:
            j.update(score_local(j.get("Title"),j.get("Location"),j.get("Job description")))
            new.append([j.get(h,"") for h in headers])
            continue
        jid=hits.pop()
        rownum,old=existing_by_id[jid]
        known+=1
        def set_cell(name,value):
            updates.append({"range":rowcol_to_a1(rownum,headers.index(name)+1),"values":[[value]]})
        from employer_registry import SOURCES
        official=lambda src:src in SOURCES or str(src).startswith("official-hosted:")
        # Aggregator reappearance must never renew official freshness.
        if not official(old.get("Source")) or (j.get("Source")==old.get("Source") and health(j)["ready"] and prefer_incoming(old,j)):
            set_cell("Last seen UTC",now)
        # Keep submitted/application history immutable. Preserve the stable URL
        # and source; update the JD only from the same recorded source.
        if old.get("Application status")=="Not applied":
            jd=old.get("Job description","")
            # Upgrade a held summary only on exact vacancy identity; keep its stable ID and URL.
            upgrade=((old.get("Source")=="freehire-summary" and j.get("Source")=="freehire")
                     or (not official(old.get("Source")) and official(j.get("Source"))))
            upgrade=upgrade and health(j)["ready"]
            if upgrade and official(j.get("Source")):
                set_cell("Last seen UTC",now)
            if old.get("Source")==j.get("Source")=="greenhouse" and ats_identity(j.get("URL")) and not ats_identity(old.get("Canonical URL")) and health(j)["ready"]:
                set_cell("Canonical URL",j["Canonical URL"])
            if (upgrade or old.get("Source")==j.get("Source")) and (prefer_incoming(old,j) or (upgrade and official(j.get("Source")))) and j.get("Job description","").strip() and (upgrade or jd_hash(jd)!=jd_hash(j["Job description"])):
                jd=j["Job description"];set_cell("Job description",jd)
                set_cell("AI status","Pending")
                if upgrade:
                    # Write full JD before lifting the source hold, even across a batch boundary.
                    if j.get("Source")!="freehire":
                        set_cell("Location",j.get("Location",""))
                    set_cell("Source",j["Source"])
                    if official(j.get("Source")):set_cell("Canonical URL",j["Canonical URL"])
                changed+=1
            if jd.strip():
                local=score_local(old.get("Title"),old.get("Location"),jd)
                for name,value in local.items():
                    if str(old.get(name,""))!=str(value):set_cell(name,value)
            refreshed.add(jid)
    for jid,(rownum,old) in existing_by_id.items():
        if jid in refreshed or old.get("Application status")!="Not applied" or not old.get("Job description","").strip():continue
        for name,value in score_local(old.get("Title"),old.get("Location"),old.get("Job description")).items():
            if str(old.get(name,""))!=str(value):
                updates.append({"range":rowcol_to_a1(rownum,headers.index(name)+1),"values":[[value]]})
    # Chunk writes, not individual cell updates. No paid AI in discovery.
    for i in range(0,len(updates),300):
        ws.batch_update(updates[i:i+300],value_input_option="RAW")
    write_new_jobs(ws,last_row,new)
    print("GOOGLE SHEETS SYNC REPORT")
    print("Unique incoming:",len(incoming),"Previously known:",known,"New:",len(new),"Changed JDs:",changed,"Identity conflicts held:",conflicts)
    print("Local relevance scoring: rules-v2; no AI requests")
    print("Sync status: SUCCESS")


if __name__ == "__main__":
    sync_jobs()
