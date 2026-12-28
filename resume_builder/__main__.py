"""Command line: python -m resume_builder --help"""
import argparse
import csv
import re
import sys
from pathlib import Path

from .render import render
from .tailor import ProfileError, clean_company, clean_title, load_profile, tailor

MIN_ADVERT = 300


def read_sheet_row(path, row):
    """Row numbers match the ones Google Sheets shows; row 1 holds the headers."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    if not 2 <= row <= len(rows):
        raise ValueError(f"Row {row} is not in the sheet (rows 2 to {len(rows)}).")
    record = dict(zip(rows[0], rows[row - 1]))
    title = next((v for k, v in record.items() if k.startswith("Job")), "")
    return title, record.get("Company", ""), record.get("Advert link", "")


def fetch_advert(url):
    import requests
    from bs4 import BeautifulSoup
    if not re.match(r"https?://", url):
        raise ValueError("This row has no advert link. Save the advert text to a file and use --advert.")
    try:
        response = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
    except requests.RequestException as error:
        raise ValueError(f"Could not open the advert ({error}). Save its text to a file and use --advert.") from error
    soup = BeautifulSoup(response.content, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript"]):
        tag.decompose()
    return soup.get_text("\n", strip=True)


def file_name(resume):
    words = f"CV {resume.person['name']} {clean_company(resume.company)} {clean_title(resume.title)}"
    return re.sub(r"[^\w]+", "_", words).strip("_")[:120]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="resume_builder", description=__doc__)
    parser.add_argument("--profile", required=True, type=Path, help="folder with your profile files")
    parser.add_argument("--sheet", type=Path, help="the master sheet, downloaded as CSV")
    parser.add_argument("--row", type=int, help="row number in the sheet")
    parser.add_argument("--title", help="job title, when no sheet is used")
    parser.add_argument("--company", help="company, when no sheet is used")
    parser.add_argument("--advert", type=Path, help="text file with the advert; otherwise the link is opened")
    parser.add_argument("--out", type=Path, default=Path("generated_resumes"))
    args = parser.parse_args(argv)
    try:
        link = ""
        title, company = args.title, args.company
        if args.sheet:
            if not args.row:
                parser.error("--sheet needs --row")
            sheet_title, sheet_company, link = read_sheet_row(args.sheet, args.row)
            title, company = title or sheet_title, company or sheet_company
        if not (title and company):
            parser.error("give --sheet and --row, or --title and --company")
        advert = args.advert.read_text(encoding="utf-8") if args.advert else fetch_advert(link)
        if len(advert) < MIN_ADVERT:
            raise ValueError("The advert text is too short to tailor to. Save the full text to a file and use --advert.")
        resume = tailor(load_profile(args.profile), title, company, advert)
        docx = args.out / (file_name(resume) + ".docx")
        pdf = render(resume, docx)
    except (ProfileError, ValueError, OSError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Word: {docx}")
    print(f"PDF: {pdf}" if pdf else "PDF: not made, because LibreOffice is not installed. Check that the Word file is one page.")
    print("Advert topics: " + (", ".join(sorted(resume.topics, key=lambda t: -resume.topics[t])) or "none"))
    if resume.missing_tools:
        print("Asked for, but not in your profile: " + ", ".join(resume.missing_tools))
    for note in resume.notes:
        print("Check: " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
