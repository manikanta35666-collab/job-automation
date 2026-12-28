"""Turn preview.csv (written by `main.py --dry-run`) into a readable Markdown list."""
import csv
import sys

from geography import UNVERIFIED, commute_area
from vacancy_identity import name_key, title_key

ORDER = {"High": 0, "Medium": 1, "Manual review": 2, "Low": 3, UNVERIFIED: 4}
HEADINGS = {"High": "Best matches", "Medium": "Good matches",
            "Manual review": "Check the full advert first, mainly for the German level", "Low": "Weaker matches",
            UNVERIFIED: "Location not stated; may not be near Berlin"}


def cell(value):
    return " ".join(str(value or "").split()).replace("|", "/").replace("[", "(").replace("]", ")").replace("<", "&lt;")


def group_of(row):
    return UNVERIFIED if commute_area(row["Location"]) == UNVERIFIED else row["Priority"]


def report(rows):
    rows = sorted(rows, key=lambda r: (ORDER.get(group_of(r), 9), -float(r["Relevance score"] or 0)))
    # The same advert often comes from several boards, as "Zeiss" and "Zeiss Group". Keep the best-scored one.
    unique = {}
    for r in rows:
        unique.setdefault((title_key(r["Title"]), name_key((r["Company"].split() or [""])[0])), r)
    rows = list(unique.values())
    out = [f"# Working-student manufacturing jobs around Berlin: {len(rows)}"]
    for priority, heading in HEADINGS.items():
        group = [r for r in rows if group_of(r) == priority]
        if not group:
            continue
        out += ["", f"## {heading} ({len(group)})", "", "| Score | Job | Company | Location | Language | Matches |", "|---|---|---|---|---|---|"]
        for r in group:
            url = r["URL"].replace("(", "%28").replace(")", "%29").replace("|", "%7C")
            out.append(f"| {r['Relevance score']} | [{cell(r['Title'])}]({url}) | {cell(r['Company'])} | {cell(r['Location'])} | {cell(r['Language flag'])} | {cell(r['Matched keywords'])} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    with open(sys.argv[1] if len(sys.argv) > 1 else "preview.csv", newline="", encoding="utf-8") as f:
        print(report(list(csv.DictReader(f))))
