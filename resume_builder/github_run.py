"""Make the missing resumes for the master sheet. Runs in the "Make resumes" workflow.

The repository's logs can be public, so this prints row numbers and reasons, never profile data or addresses.
"""
import base64
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .__main__ import file_name
from .adverts import AdvertError, new_session, read_advert
from .render import find_office, render
from .tailor import has_real_name, tailor

DONE = {"Skip", "Rejected", "Applied", "Interview"}
MAX_PER_RUN = 100


class SheetError(RuntimeError):
    pass


def url_problem(url, key):
    """What is wrong with the address, as far as its form shows. Never repeats a secret."""
    if re.fullmatch(r"[0-9a-f]{64}", url) and key.startswith("http"):
        return "The two secrets are swapped: RESUME_SHEET_URL holds the key and RESUME_SHEET_KEY holds the address."
    if not re.fullmatch(r"https://script\.google\.com/(a/)?macros/(\S+/)?s/[\w-]+/exec", url):
        if "docs.google.com" in url:
            found = "the address of the sheet"
        elif "/macros/library/" in url:
            found = "the library address"
        elif url.endswith("/dev"):
            found = "the test address, which ends in /dev"
        elif "script.google.com" in url and "/macros/" not in url:
            found = "the address of the script editor"
        elif re.fullmatch(r"AKfy[\w-]+", url):
            found = "the deployment ID"
        else:
            found = "something else"
        return f"RESUME_SHEET_URL holds {found}. It needs the web app URL, which ends in /exec."
    return ""


def key_problem(key):
    if re.fullmatch(r"[0-9a-f]{64}", key):
        return ""
    if re.fullmatch(r"AKfy[\w-]+", key):
        found = "the deployment ID"
    elif key.startswith("http"):
        found = "a web address"
    elif re.search(r"[0-9a-f]{64}", key):
        found = "extra text around the key"
    else:
        found = "something else"
    return f"RESUME_SHEET_KEY holds {found}. It needs only the key that setup() shows: 64 letters and digits."


def page_problem(response):
    """Why Google showed a web page instead of the script's answer."""
    host = urlsplit(response.url).hostname or ""
    if host == "accounts.google.com" or response.status_code in (401, 403):
        return "Google asks for a sign-in. Set 'Who has access' of the web app to 'Anyone'."
    if "doPost" in response.text:
        return "The web app does not contain the code from Code.gs. Save it, then deploy a new version."
    if response.status_code == 404:
        return "Google does not know this web app. Copy the URL again from Deploy > Manage deployments."
    return f"Google showed a page instead of an answer (code {response.status_code}, {host})."


class Sheet:
    def __init__(self, url, key):
        self.url, self.key = url, key

    def ask(self, action, **data):
        # Repeating a request is safe: a cell that is already filled is never written again.
        for attempt in range(3):
            try:
                response = requests.post(self.url, json={"key": self.key, "action": action, **data}, timeout=120)
            except requests.RequestException as error:
                problem = f"Google could not be reached ({type(error).__name__})."
                continue
            try:
                answer = response.json()
                break
            except ValueError:
                problem = page_problem(response)
        else:
            raise SheetError(problem)
        if "error" in answer:
            raise SheetError(answer["error"])
        return answer


def make(job, profile, session, folder):
    """Returns the PDF and a hint about tools the advert asks for."""
    text, employer = read_advert(job["link"], session)
    company = job["company"] if has_real_name(job["company"]) else employer or job["company"]
    resume = tailor(profile, job["title"], company, text)
    pdf = render(resume, folder / (file_name(resume) + ".docx"))
    hints = []
    if resume.missing_tools:
        hints.append("Asked for in the advert, but not in your CV: " + ", ".join(resume.missing_tools))
    return pdf, "\n".join(hints + [n for n in resume.notes if "German" in n])


def run(sheet, session=None):
    answer = sheet.ask("list")
    jobs = [j for j in answer["jobs"] if j["status"] not in DONE]
    print(f"{len(jobs)} jobs without a resume")
    session, results = session or new_session(), Counter()
    for job in jobs[:MAX_PER_RUN]:
        place = {k: job[k] for k in ("row", "title", "link")}
        try:
            with tempfile.TemporaryDirectory() as folder:
                pdf, hint = make(job, answer["profile"], session, Path(folder))
                saved = sheet.ask("save", **place, name=pdf.name, hint=hint, pdf=base64.b64encode(pdf.read_bytes()).decode())
            outcome = "saved" if saved["saved"] else "already filled"
        except AdvertError as error:
            sheet.ask("note", **place, text=str(error))
            outcome = str(error)
        except SheetError as error:
            outcome = f"failed: {error}"
        except Exception as error:  # one bad advert must not stop the others; no details in a public log
            outcome = f"failed: {type(error).__name__}"
        print(f"Row {job['row']}: {outcome}")
        results["failed" if outcome.startswith("failed") else "saved" if outcome == "saved" else "no resume"] += 1
    print(", ".join(f"{n} {name}" for name, n in results.items()) or "Nothing to do")
    return 1 if results["failed"] else 0


def main():
    url, key = os.environ.get("RESUME_SHEET_URL", "").strip(), os.environ.get("RESUME_SHEET_KEY", "").strip()
    if not (url and key):
        print("::notice::Setup is not finished: add RESUME_SHEET_URL and RESUME_SHEET_KEY (see resume_builder/README.md).")
        return 0
    problem = url_problem(url, key)
    if problem:
        print(f"::error::{problem}")
        return 1
    if key_problem(key):
        # Go on: the answer shows whether the web app has a problem of its own.
        print(f"::error::{key_problem(key)}")
    if not find_office():
        print("LibreOffice is missing")
        return 1
    try:
        return run(Sheet(url, key))
    except SheetError as error:
        print(f"::error::{error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
