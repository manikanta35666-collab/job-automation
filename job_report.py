"""Turn preview.csv (written by `main.py --dry-run`) into a readable Markdown list."""
import csv
import sys

ORDER = {"High": 0, "Medium": 1, "Manual review": 2, "Low": 3}
HEADINGS = {"High": "Best matches", "Medium": "Good matches",
            "Manual review": "Check the language or location first", "Low": "Weaker matches"}


def cell(value):
    return " ".join(str(value or "").split()).replace("|", "/").replace("[", "(").replace("]", ")").replace("<", "&lt;")


def report(rows):
    rows = sorted(rows, key=lambda r: (ORDER.get(r["Priority"], 9), -float(r["Relevance score"] or 0)))
    out = [f"# Working-student manufacturing jobs around Berlin: {len(rows)}"]
    for priority, heading in HEADINGS.items():
        group = [r for r in rows if r["Priority"] == priority]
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
