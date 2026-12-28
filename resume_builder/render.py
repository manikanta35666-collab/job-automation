"""Write a Resume as a one-page A4 Word file, and as PDF when LibreOffice is installed."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from pypdf import PdfReader

TEXT_WIDTH = Cm(21 - 2 * 1.6)


def month(value):
    m = re.fullmatch(r"(\d{4})-(\d{2})", value)
    return f"{m[2]}/{m[1]}" if m else value


def paragraph(doc, before=0, after=0, style=None):
    p = doc.add_paragraph(style=style)
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(before), Pt(after)
    p.paragraph_format.line_spacing = 1.0
    return p


def heading(doc, text):
    p = paragraph(doc, before=7, after=2, style="Heading 1")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(text)
    border = OxmlElement("w:pBdr")
    line = OxmlElement("w:bottom")
    for key, value in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", "000000")):
        line.set(qn("w:" + key), value)
    border.append(line)
    # The schema fixes the order of these elements; pBdr comes before spacing.
    p._p.get_or_add_pPr().insert_element_before(border, "w:shd", "w:tabs", "w:spacing", "w:ind", "w:jc")


def two_sided(doc, left, right, before=0, **style):
    p = paragraph(doc, before=before)
    p.paragraph_format.tab_stops.add_tab_stop(TEXT_WIDTH, WD_TAB_ALIGNMENT.RIGHT)
    p.paragraph_format.keep_with_next = True
    for text, bold in ((left, style.get("bold", False)), ("\t" + right, False)):
        run = p.add_run(text)
        run.bold, run.italic = bold, style.get("italic", False)


def labelled(doc, label, text):
    p = paragraph(doc)
    p.add_run(label + ": ").bold = True
    p.add_run(text)


def write_docx(resume, path):
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(1.6)
    section.top_margin = section.bottom_margin = Cm(1.4)
    for name, size in (("Normal", 10.5), ("Heading 1", 10.5), ("Title", 15)):
        style = doc.styles[name]
        style.font.name, style.font.size = "Calibri", Pt(size)
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for key in list(fonts.attrib):
            if key.endswith("Theme"):
                del fonts.attrib[key]
        for key in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn("w:" + key), "Calibri")
        if name != "Normal":
            style.font.bold = True
            color = style.element.rPr.find(qn("w:color"))
            if color is not None:
                style.element.rPr.remove(color)
    title_border = doc.styles["Title"].element.pPr.find(qn("w:pBdr"))
    if title_border is not None:
        doc.styles["Title"].element.pPr.remove(title_border)

    me = resume.person
    doc.core_properties.title = f"CV {me['name']}"
    doc.core_properties.author = me["name"]
    doc.core_properties.comments = ""

    p = paragraph(doc, after=2, style="Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(me["name"])
    for line in (" • ".join((me["address"], me["phone"], me["email"])), me["linkedin"]):
        p = paragraph(doc)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run(line)

    heading(doc, "Profile")
    paragraph(doc).add_run(resume.summary)

    heading(doc, "Education")
    for i, item in enumerate(resume.education):
        two_sided(doc, item["school"], item["place"], before=3 if i else 0, bold=True)
        degree = item["degree"] + (f", {item['grade']}" if item.get("grade") else "")
        two_sided(doc, degree, f"{month(item['start'])} – {month(item['end'])}", italic=True)
        if item.get("focus"):
            paragraph(doc).add_run("Focus: " + item["focus"][0].lower() + item["focus"][1:])

    heading(doc, "Experience")
    for i, job in enumerate(resume.experience):
        two_sided(doc, job["company"], job["place"], before=4 if i else 0, bold=True)
        two_sided(doc, job["title"], f"{month(job['start_date'])} – {month(job['end_date'])}", italic=True)
        for bullet in job["bullets"]:
            p = paragraph(doc, style="List Bullet")
            p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Cm(1), Cm(-0.5)
            p.add_run(bullet["text"])

    heading(doc, "Skills, Certifications & Languages")
    for group, items in resume.skills:
        labelled(doc, group, ", ".join(items))
    labelled(doc, "Certifications & awards", "; ".join(resume.certifications))
    labelled(doc, "Languages", resume.languages)
    doc.save(path)


def find_office():
    mac = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    windows = r"C:\Program Files\LibreOffice\program\soffice.exe"
    return shutil.which("soffice") or next((p for p in (mac, windows) if Path(p).is_file()), None)


def write_pdf(docx, office):
    with tempfile.TemporaryDirectory() as home:
        subprocess.run([office, f"-env:UserInstallation={Path(home).as_uri()}", "--headless", "--convert-to", "pdf",
                        "--outdir", str(docx.parent), str(docx)], check=True, capture_output=True, timeout=120)
    return docx.with_suffix(".pdf")


def render(resume, docx):
    """Returns the PDF path, or None when LibreOffice is missing and the length is unchecked."""
    docx.parent.mkdir(parents=True, exist_ok=True)
    office = find_office()
    while True:
        write_docx(resume, docx)
        if office is None:
            return None
        pdf = write_pdf(docx, office)
        if len(PdfReader(pdf).pages) == 1:
            return pdf
        if not resume.drop_weakest_bullet():
            raise RuntimeError("The resume does not fit on one page.")
