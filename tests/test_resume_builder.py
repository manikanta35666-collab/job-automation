import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from docx import Document

from resume_builder.__main__ import main, read_sheet_row
from resume_builder import github_run
from resume_builder.adverts import AdvertError, from_page, host_of
from resume_builder.render import find_office, write_docx
from resume_builder.tailor import clean_company, clean_title, language_notes, load_profile, tailor

FACTS = [
    ("A", "Designed fixtures in CAD"),
    ("A", "Led root cause analysis"),
    ("A", "Managed tool procurement and suppliers in SAP"),
    ("A", "Ran Kaizen activities"),
    ("A", "Trained new colleagues"),
    ("A", "Wrote shift reports"),
    ("B", "Machining of housings"),
]
PROFILE = {
    "personal_information": {"name": "Test Person", "address": "Street 1", "phone": "1", "email": "t@example.com", "linkedin": "example.com/t"},
    "education": [{"degree": "M.Sc. Test", "school": "Test University", "place": "Berlin", "start": "2026-10", "end": "present"}],
    "experience": [{"id": i, "title": "Engineer", "company": f"Company {i}", "place": "Berlin", "start_date": "2023-01", "end_date": "2024-01"} for i in "AB"],
}
SETTINGS = {
    "summary": "Engineer with {strengths}. Applying for {title} at {company}.",
    "summary_phrases": {"cad": "CAD design", "fixtures": "fixture design", "procurement": "tool procurement", "root_cause": "root cause analysis"},
    "default_topics": ["cad", "fixtures", "root_cause"],
    "skills": {"CAD": ["CATIA V5"], "Other": ["tool procurement", "SAP (basic)"]},
    "certifications": ["Certificate"], "languages": "German (A2)", "safe_wording": {},
}
BUYING = "Unterstützung im Einkauf, Kontakt mit Lieferanten, Bestellungen in SAP und Auswertungen in Excel. " * 4


class ResumeBuilderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.facts = [{"id": f"F{i}", "employment_id": job, "text": text, "status": "stated_in_cv"} for i, (job, text) in enumerate(FACTS)]
        self.settings = json.loads(json.dumps(SETTINGS))
        self.save()

    def save(self):
        for name, data in (("master_profile", PROFILE), ("confirmed_facts", self.facts), ("resume_settings", self.settings)):
            (self.dir / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def tailor(self, title="Werkstudent Einkauf (m/w/d)", advert=BUYING):
        return tailor(load_profile(self.dir), title, "Example GmbH", advert)

    def test_most_relevant_facts_and_skills_come_first(self):
        resume = self.tailor()
        self.assertEqual(resume.experience[0]["bullets"][0]["text"], FACTS[2][1])
        self.assertEqual(len(resume.experience[0]["bullets"]), 5)
        self.assertEqual(resume.skills[0][0], "Other")
        self.assertIn("tool procurement", resume.summary)
        self.assertIn("Applying for Werkstudent Einkauf at Example.", resume.summary)

    def test_every_bullet_is_an_approved_fact(self):
        path = self.dir / "cv.docx"
        write_docx(self.tailor(), path)
        bullets = [p.text for p in Document(path).paragraphs if p.style.name == "List Bullet"]
        self.assertTrue(bullets)
        self.assertLessEqual(set(bullets), {text for _, text in FACTS})

    def test_missing_tool_is_reported_and_never_written(self):
        resume = self.tailor()
        self.assertEqual(resume.missing_tools, ["Microsoft Excel / Office"])
        path = self.dir / "cv.docx"
        write_docx(resume, path)
        self.assertNotIn("Excel", "\n".join(p.text for p in Document(path).paragraphs))

    def test_unconfirmed_fact_needs_safe_wording(self):
        self.facts[2]["status"] = "needs_confirmation"
        self.save()
        texts = lambda: [b["text"] for b in self.tailor().experience[0]["bullets"]]
        self.assertNotIn(FACTS[2][1], texts())
        self.settings["safe_wording"] = {"F2": "Managed procurement"}
        self.save()
        self.assertIn("Managed procurement", texts())

    def test_language_warning(self):
        self.assertTrue(language_notes("Sehr gute Deutschkenntnisse in Wort und Schrift"))
        self.assertTrue(language_notes("German at C1 level"))
        self.assertFalse(language_notes("Fluent English is required, German is an advantage"))
        self.assertFalse(language_notes("Fluent English. German is not required"))

    def test_names(self):
        self.assertEqual(clean_title("Working Student EUV Engineering – Analysis (no internship)"), "Working Student EUV Engineering")
        self.assertEqual(clean_title("Working Student / Internship (f/m/d) – Service Engineering"), "Working Student Service Engineering")
        self.assertEqual(clean_title("Werkstudenten gesucht! - Praktikum (m/w/d) in der Montage!"), "Praktikum in der Montage")
        self.assertEqual(clean_company("Example Technik GmbH & Co. KG"), "Example Technik")

    def test_web_address_is_not_used_as_employer(self):
        resume = tailor(load_profile(self.dir), "Werkstudent Einkauf", "careers.example.com", BUYING)
        self.assertIn("Applying for Werkstudent Einkauf.", resume.summary)

    def test_structured_advert_is_preferred(self):
        data = {"@graph": [{"@type": "JobPosting", "description": "&lt;p&gt;" + BUYING + "&lt;/p&gt;", "hiringOrganization": {"name": "Example"}}]}
        page = f'<p>Other jobs</p><script type="application/ld+json">{json.dumps(data)}</script>'
        text, employer = from_page(page)
        self.assertEqual((text, employer), (BUYING.strip(), "Example"))

    def test_sites_that_refuse_robots_are_not_opened(self):
        for url in ("https://de.linkedin.com/jobs/view/1", "", "ftp://example.com"):
            with self.assertRaises(AdvertError):
                host_of(url)

    def test_sheet_rows_use_sheet_numbers(self):
        path = self.dir / "jobs.csv"
        path.write_text("Score,Job (click to open),Company,Advert link\n80,First,One,https://example.com/1\n", encoding="utf-8")
        self.assertEqual(read_sheet_row(path, 2), ("First", "One", "https://example.com/1"))
        with self.assertRaises(ValueError):
            read_sheet_row(path, 3)

    def test_short_advert_is_refused(self):
        advert = self.dir / "advert.txt"
        advert.write_text("Please enable JavaScript", encoding="utf-8")
        self.assertEqual(main(["--profile", str(self.dir), "--title", "T", "--company", "C", "--advert", str(advert), "--out", str(self.dir)]), 1)

    @unittest.skipUnless(find_office(), "LibreOffice is not installed")
    def test_long_resume_is_cut_to_one_page(self):
        from pypdf import PdfReader
        self.facts += [{"id": f"X{i}", "employment_id": "A", "status": "stated_in_cv", "text": f"Purchasing task {i} " + "with suppliers " * 12} for i in range(30)]
        self.save()
        advert = self.dir / "advert.txt"
        advert.write_text(BUYING, encoding="utf-8")
        self.assertEqual(main(["--profile", str(self.dir), "--title", "Einkauf", "--company", "C", "--advert", str(advert), "--out", str(self.dir)]), 0)
        self.assertEqual(len(PdfReader(next(self.dir.glob("*.pdf"))).pages), 1)

    def test_setup_problems_are_named(self):
        web_app, key = "https://script.google.com/macros/s/AKfycb_x-1/exec", "0a" * 32
        self.assertEqual(github_run.url_problem(web_app, key), "")
        self.assertIn("swapped", github_run.url_problem(key, web_app))
        self.assertEqual(github_run.key_problem(key), "")
        self.assertIn("deployment ID", github_run.key_problem("AKfycb_x-1"))
        self.assertIn("extra text", github_run.key_problem("key: " + key))
        for url, name in ((web_app[:-4] + "dev", "/dev"), ("https://docs.google.com/spreadsheets/d/1/edit", "sheet"),
                          ("https://script.google.com/home/projects/1/edit", "editor"), ("AKfycb_x-1", "deployment ID")):
            self.assertIn(name, github_run.url_problem(url, key))
        page = mock.Mock(url="https://accounts.google.com/x", status_code=200, text="")
        self.assertIn("Anyone", github_run.page_problem(page))

    @unittest.skipUnless(find_office(), "LibreOffice is not installed")
    def test_run_fills_only_open_jobs(self):
        job = lambda row, status, link: {"row": row, "title": "Einkauf", "company": "Example", "status": status, "link": link}
        sheet = mock.Mock()
        sheet.ask.side_effect = lambda action, **data: {
            "list": {"profile": load_profile(self.dir), "jobs": [job(2, "", "good"), job(3, "Skip", "good"), job(4, "", "gone")]},
        }.get(action, {"saved": True})

        def read(link, session):
            if link == "gone":
                raise AdvertError("the advert is no longer online")
            return BUYING, ""

        with mock.patch.object(github_run, "read_advert", read):
            self.assertEqual(github_run.run(sheet), 0)
        calls = [(c.args[0], c.kwargs.get("row")) for c in sheet.ask.call_args_list]
        self.assertEqual(calls, [("list", None), ("save", 2), ("note", 4)])
        self.assertTrue(sheet.ask.call_args_list[1].kwargs["pdf"].startswith("JVBERi0"))


if __name__ == "__main__":
    unittest.main()
