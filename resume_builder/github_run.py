"""Make the missing resumes for the master sheet. Runs in the "Make resumes" workflow.

The repository's logs can be public, so this prints row numbers and reasons, never profile data or addresses.
"""
import base64
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

import requests

from .__main__ import file_name
from .adverts import AdvertError, new_session, read_advert
from .render import find_office, render
from .tailor import has_real_name, tailor

DONE = {"Skip", "Rejected", "Applied", "Interview"}
MAX_PER_RUN = 100


class SheetError(RuntimeError):
    pass


class Sheet:
    def __init__(self, url, key):
        self.url, self.key = url, key

    def ask(self, action, **data):
        # Repeating a request is safe: a cell that is already filled is never written again.
        for attempt in range(3):
            try:
                response = requests.post(self.url, json={"key": self.key, "action": action, **data}, timeout=120)
                answer = response.json()
                break
            except ValueError:
                problem = "Google did not answer as expected. Check that the web app is deployed for 'Anyone'."
            except requests.RequestException as error:
                problem = f"Google could not be reached ({type(error).__name__})."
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
