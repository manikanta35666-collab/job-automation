"""Inference-time segmentation. Uses no annotation labels.

raw text/HTML -> jd_extraction.clean (keeps headings, bullets, line breaks) -> canonical
units (the same boundaries the annotation units were built from) -> merge German
abbreviation fragments ("z." + "B. ...") -> split units that contain an embedded heading
or, for long English units, run-on bullets (segmentation_v3.split_unit, applied to every
unit rather than only to gold mixed_content units).

Every unit carries exact offsets into the normalized text; text == normalized[start:end].
"""
from dataclasses import dataclass, field

from export_annotations import canonical_units, project, structural_hint
from jd_extraction import clean, extract
from experiments.ml.segmentation_v3 import ABBR_END, ABBR_START, split_unit

SEGMENTER_VERSION = "engine-segment-v1"


@dataclass
class Unit:
    index: int
    start: int
    end: int
    text: str
    heading_hint: str = ""
    previous_unit: str = ""
    next_unit: str = ""
    parser_kind: str = ""
    rule: str = ""
    extra: dict = field(default_factory=dict)


def _merge_abbreviations(spans, text):
    out, i = [], 0
    while i < len(spans):
        a, b = spans[i]
        if ABBR_END.search(text[a:b].strip()) and i + 1 < len(spans) and ABBR_START.match(text[spans[i + 1][0]:spans[i + 1][1]].strip()):
            j = i + 2
            if spans[i + 1][1] - spans[i + 1][0] <= 3 and j < len(spans):
                j += 1
            out.append((a, spans[j - 1][1], "merge_abbreviation"))
            i = j
            continue
        out.append((a, b, ""))
        i += 1
    return out


def segment(raw):
    """Return (normalized_text, [Unit]) for raw JD text or HTML."""
    text = clean(raw)
    spans = _merge_abbreviations(list(canonical_units(text)), text)
    pieces = []
    for a, b, rule in spans:
        if rule:
            pieces.append((a, b, rule))
            continue
        split = split_unit({"text": text[a:b], "start": a, "end": b})
        merged = []
        for x, y, r in split:
            # Keep a heading whole: "WHAT WE OFFER" + "YOU:" -> "WHAT WE OFFER YOU:".
            if merged and r and len(text[x:y].split()) <= 3 and text[x:y].rstrip().endswith((":", "?")) \
                    and len(text[merged[-1][0]:merged[-1][1]].split()) <= 6 and not text[merged[-1][0]:merged[-1][1]].rstrip().endswith((".", ":", "?", "!")):
                merged[-1] = (merged[-1][0], y, merged[-1][2])
                continue
            merged.append((x, y, r))
        for x, y, r in merged:
            pieces.append((x, y, f"split_{r}" if r and len(merged) > 1 else ""))
    parsed = extract(raw)
    if parsed.get("normalized_text", text) != text:
        parsed = None  # parser saw different text; do not project its spans
    units = []
    for i, (a, b, rule) in enumerate(pieces):
        u = Unit(index=i, start=a, end=b, text=text[a:b], rule=rule)
        if parsed is not None:
            try:
                p = project({"text": u.text, "start": a, "end": b}, parsed)
                if p["semantic_label"] == "qualification":
                    u.parser_kind = p["requirement_strength"]
            except ValueError:
                pass
        units.append(u)
    heading = ""
    for i, u in enumerate(units):
        u.previous_unit = units[i - 1].text if i else ""
        u.next_unit = units[i + 1].text if i + 1 < len(units) else ""
        u.heading_hint = heading
        if structural_hint(u.text):
            heading = u.text.strip()
    for u in units:
        if text[u.start:u.end] != u.text:
            raise AssertionError("Segment offset mismatch")
    return text, units
