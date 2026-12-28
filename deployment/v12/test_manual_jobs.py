"""Manual Jobs intake tests with an in-memory spreadsheet (no network, no Google APIs)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import job_filter  # noqa: E402
import sheets_sync  # noqa: E402
from vacancy_identity import related  # noqa: E402
from deployment.v12 import manual_jobs as M  # noqa: E402

JOBS_HEADER = ["ID", "Company", "Title", "Location", "URL", "Source", "Language flag", "Discovered UTC", "Status", "Role category",
               "Seniority", "Language evidence", "Experience mentioned", "Matched keywords", "Relevance score", "Priority",
               "Job description", "Job ID", "Canonical URL", "First seen UTC", "Last seen UTC", "Application status", "AI status"]
JD = ("About the role\nWe are hiring a Senior Product Manager for our payments platform in Berlin.\n"
      "You own discovery, the roadmap and delivery with engineering and design.\n"
      "Requirements\n- 5+ years of product management in B2B SaaS\n- Experience with APIs and data-driven decisions\n"
      "- Excellent English; German is a plus\nWhat we offer\n- Hybrid work in Berlin, 30 vacation days\n")


class WS:
    def __init__(self, rows, title=""):
        self.rows, self.title, self.id = [list(r) for r in rows], title, 1
        self.appended = []

    def row_values(self, i):
        return self.rows[i - 1] if len(self.rows) >= i else []

    def get_all_values(self):
        return [list(r) for r in self.rows]

    def batch_update(self, cells, value_input_option=None):
        for c in cells:
            col, row = ord(c["range"][0]) - 64, int(c["range"][1:])
            while len(self.rows) < row:
                self.rows.append([])
            r = self.rows[row - 1]
            r += [""] * (col - len(r))
            r[col - 1] = c["values"][0][0]

    def append_rows(self, rows, value_input_option=None):
        self.appended += rows
        self.rows += rows


class SS:
    def __init__(self, manual_rows):
        self.tabs = {M.TAB: WS([M.HEADERS] + manual_rows, M.TAB), "Jobs": WS([JOBS_HEADER], "Jobs")}
        self.requests = []

    def worksheet(self, name):
        return self.tabs[name]

    def batch_update(self, body):
        self.requests.append(body)


def row(**kw):
    r = {h: "" for h in M.HEADERS}
    r.update(kw)
    return [r[h] for h in M.HEADERS]


def cell(ss, i, col):
    r = ss.tabs[M.TAB].rows[i - 1]
    return r[M.COL[col] - 1] if len(r) >= M.COL[col] else ""


def intake(ss):
    return M.Intake(ss, sheets_sync, job_filter, related)


class TestIntake(unittest.TestCase):
    def test_pasted_jd_without_url_is_added_and_queued(self):
        ss = SS([row(Company="Acme Pay", **{"Job Title": "Senior Product Manager", "Location": "Berlin", "Job Description": JD, "Action": "Generate resume"})])
        req = intake(ss).import_pending({})
        self.assertEqual(len(req), 1)
        jid = next(iter(req))
        self.assertEqual(cell(ss, 2, "ID"), jid)
        self.assertEqual(cell(ss, 2, "Processing Status"), "Queued")
        added = dict(zip(JOBS_HEADER, ss.tabs["Jobs"].appended[0]))
        self.assertEqual((added["Source"], added["Application status"], added["Job ID"]), ("manual", "Not applied", jid))
        self.assertEqual(jid, sheets_sync.generate_job_id({"URL": "", "Company": "Acme Pay", "Title": "Senior Product Manager", "Location": "Berlin"}))

    def test_missing_company_and_title_are_extracted_or_flagged(self):
        ss = SS([row(**{"Job Description": "Company: Acme Pay\nJob title: Product Owner Payments\n" + JD, "Action": "Evaluate"}),
                 row(**{"Job Description": "x" * 50 + "\n" + JD.replace("Senior Product Manager", "colleague").replace("About the role", "Hello"), "Action": "Evaluate"})])
        req = intake(ss).import_pending({})
        self.assertEqual(len(req), 1)
        self.assertEqual(cell(ss, 3, "Processing Status"), "Needs details")
        self.assertIn("Company", cell(ss, 3, "Notes"))

    def test_exact_and_cross_source_duplicates_are_linked_not_added(self):
        existing = {"Job ID": "e" * 24, "Company": "Acme Pay", "Title": "Senior Product Manager", "Location": "Berlin, Germany",
                    "URL": "https://jobs.ashbyhq.com/acme/11111111-1111-1111-1111-111111111111", "Job description": JD}
        ss = SS([row(Company="Acme Pay", **{"Job Title": "Senior Product Manager", "Location": "Berlin", "Job Description": JD, "Action": "Evaluate"})])
        req = intake(ss).import_pending({"e" * 24: (2, existing)})
        self.assertEqual(list(req), ["e" * 24])
        self.assertEqual(ss.tabs["Jobs"].appended, [])
        self.assertIn("Linked to existing job", cell(ss, 2, "Notes"))

    def test_short_or_missing_description_asks_for_the_jd(self):
        ss = SS([row(Company="A", **{"Job Title": "PM", "Job Description": "Product Manager. Apply now.", "Action": "Evaluate"})])
        self.assertEqual(intake(ss).import_pending({}), {})
        self.assertEqual(cell(ss, 2, "Processing Status"), "Needs job description")

    def test_url_of_an_already_discovered_job_uses_the_stored_description(self):
        url = "https://www.arbeitnow.com/jobs/companies/acme/senior-product-manager-berlin-123"
        existing = {"Job ID": "f" * 24, "Company": "Acme", "Title": "Senior Product Manager", "Location": "Berlin", "URL": url,
                    "Canonical URL": sheets_sync.canonical_url(url), "Job description": JD}
        ss = SS([row(**{"Job URL": url + "?utm_source=x", "Action": "Generate resume"})])
        with mock.patch.object(M.requests, "get", side_effect=AssertionError("must not fetch")):
            req = intake(ss).import_pending({"f" * 24: (2, existing)})
        self.assertEqual(req, {"f" * 24: "Generate resume"})
        self.assertIn("used the stored job description", cell(ss, 2, "Notes"))

    def test_linkedin_url_is_not_fetched(self):
        ss = SS([row(**{"Job URL": "https://www.linkedin.com/jobs/view/123", "Action": "Evaluate"})])
        with mock.patch.object(M.requests, "get", side_effect=AssertionError("must not fetch")):
            self.assertEqual(intake(ss).import_pending({}), {})
        self.assertEqual(cell(ss, 2, "Processing Status"), "Needs job description")
        self.assertIn("not fetched automatically", cell(ss, 2, "Notes"))

    def test_url_only_greenhouse_uses_the_official_api(self):
        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {"title": "Senior Product Manager", "location": {"name": "Berlin"}, "content": "&lt;p&gt;" + JD.replace("\n", "&lt;br&gt;") + "&lt;/p&gt;"}
        ss = SS([row(**{"Job URL": "https://job-boards.greenhouse.io/acmepay/jobs/4242", "Action": "Evaluate"})])
        with mock.patch.object(M.requests, "get", return_value=R()) as g:
            req = intake(ss).import_pending({})
        self.assertIn("boards-api.greenhouse.io/v1/boards/acmepay/jobs/4242", g.call_args[0][0])
        self.assertEqual(len(req), 1)
        added = dict(zip(JOBS_HEADER, ss.tabs["Jobs"].appended[0]))
        self.assertEqual((added["Company"], added["Title"], added["Location"]), ("acmepay", "Senior Product Manager", "Berlin"))
        self.assertIn("payments platform", added["Job description"])

    def test_owner_notes_are_kept(self):
        ss = SS([row(Company="A", Notes="referral from Anna", **{"Job Title": "PM", "Job Description": "short", "Action": "Evaluate"})])
        intake(ss).import_pending({})
        self.assertTrue(cell(ss, 2, "Notes").startswith("referral from Anna | Paste the full job description"))

    def test_hold_and_processed_rows_are_ignored(self):
        ss = SS([row(Company="A", **{"Job Title": "PM", "Job Description": JD, "Action": "Hold"}),
                 row(ID="a" * 24, Company="A", **{"Job Title": "PM", "Job Description": JD, "Action": "Evaluate", "Processing Status": "Resume ready"})])
        self.assertEqual(intake(ss).import_pending({}), {})

    def test_cover_letter_and_application_requests_are_honestly_noted(self):
        ss = SS([row(Company="Acme Pay", **{"Job Title": "Senior Product Manager", "Location": "Berlin", "Job Description": JD,
                                            "Action": "Generate resume + cover letter"})])
        intake(ss).import_pending({})
        self.assertIn("Cover letter generation is not implemented yet", cell(ss, 2, "Notes"))

    def test_writeback_shows_not_assessed_and_resume_link(self):
        ss = SS([row(ID="j" * 24, Company="A", **{"Job Title": "PM", "Job Description": JD, "Action": "Generate resume", "Processing Status": "Queued"}),
                 row(ID="k" * 24, Company="B", **{"Job Title": "PM", "Job Description": JD, "Action": "Evaluate", "Processing Status": "Queued"})])
        mj = intake(ss)
        mj.import_pending({})
        snap = ((None, {"j" * 24: (2, {"Company": "Acme Pay", "Title": "Senior PM", "Location": "Berlin"})}), (None, {}),
                (None, {"j" * 24: (2, {"Match Score": 88, "Recommendation": "Apply", "Processing Status": "Resume ready"}),
                        "k" * 24: (3, {"Match Score": 0, "Recommendation": "Review", "Processing Status": "Manual review"})}),
                (None, {"j" * 24: (2, {"Resume PDF": "https://drive/x"}),
                        "k" * 24: (3, {"Key strengths / reasoning": "Not assessed (local evidence coverage 0%): low relevance."})}))
        mj.writeback(snap)
        self.assertEqual((cell(ss, 2, "Processing Status"), cell(ss, 2, "Resume Link"), cell(ss, 2, "Professional Fit Score")), ("Resume ready", "https://drive/x", 88))
        self.assertEqual((cell(ss, 3, "Processing Status"), cell(ss, 3, "Professional Fit Score")), ("Evaluated", "Not assessed"))
        self.assertEqual(cell(ss, 2, "Company"), "A")  # owner-entered values are never replaced


class TestGuess(unittest.TestCase):
    def test_labels_and_first_line(self):
        g = M.guess("Senior Product Manager – Payments\nLocation: Berlin\n" + JD)
        self.assertEqual((g["title"], g["location"]), ("Senior Product Manager – Payments", "Berlin"))


if __name__ == "__main__":
    unittest.main()
