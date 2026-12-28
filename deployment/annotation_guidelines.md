# Blind annotation guide — V11.7.1.2

Goal: label what the employer actually says, not how well this candidate matches. No paid APIs, no candidate details. Start with pilot_annotations.csv (five whole development JDs, one per stratum); then remaining_annotations.csv. Use development_annotations.csv instead if you prefer one file. Do not mix the full file with overlapping pilot/remaining files when evaluating.

## How to label

Read each complete JD in its original row order. Previous/next unit and heading_hint provide context; heading_hint is a structural guess, not an answer. The CSV is deliberately blind: do not open the separate prediction artifact before initial labelling. Fill only semantic_label, requirement_strength, critical, and notes. Keep IDs, offsets, dataset_id and other columns unchanged. Save as UTF-8 CSV. An apostrophe may be prefixed to text that could be interpreted as a spreadsheet formula; exact source is in annotation_units.jsonl.

Semantic labels (exact lowercase values):
- qualification: experience, skills, education, language, work authorization or other explicit candidate conditions.
- responsibility: work the successful candidate will perform, not a prerequisite.
- benefits: leave, perks, learning budget, flexibility offered to employees.
- company: company/product/market description or mission.
- legal: equal opportunity, privacy notices, legal notices about the hiring process.
- process: application instructions, interview steps, AI policy for interviews.
- compensation: salary, bonus, equity offered to the employee (not billing/payroll expertise).
- heading: standalone section title, even when the heading is unknown to the parser.
- other: metadata, navigation, unrelated text, or genuinely different content.
- unclear: meaning is not resolvable even with context; explain in notes.
- mixed_content: more than one semantic class in a single unsplittable unit (e.g. a flattened heading plus qualification, or a duty and benefit); give the exact phrases and intended labels in notes. Do not force a single label.

Only qualification receives requirement_strength:
- mandatory: explicitly required, or an unqualified bullet in a clearly required/minimum qualification section.
- preferred: explicitly optional or in a preferred/nice-to-have section.
- mixed: both mandatory and preferred components; note the exact clause boundaries.
- unspecified: qualification exists but the employer has not established its strength.

Only qualification receives critical=yes/no. Yes is reserved for explicit or clearly stated mandatory screening gates (minimum years, required domain experience, required language or work authorization, mandatory credentials). Do not use the candidate profile or guess employer screening behavior. Preferred/unspecified cannot be critical. Mixed can be critical only if its mandatory component contains a gate. For all other labels leave strength and critical blank. Record ambiguity or clause boundaries in notes.

Examples:
- Requirements / WHO YOU ARE / Your toolkit -> heading; blank strength/critical.
- 5+ years of product management (under minimum qualifications) -> qualification, mandatory, yes.
- Python (under nice-to-have) -> qualification, preferred, no.
- German is a plus -> qualification, preferred, no.
- Subscription product experience, ideally in B2B SaaS (under requirements) -> qualification, mixed; critical only if explicit mandatory domain gate. Note optional clause.
- Own the product roadmap -> responsibility if it describes future work; qualification if wording/context explicitly describes past experience.
- Experience building billing and compensation systems -> qualification, not compensation.
- EUR 80,000 annual salary -> compensation.
- We are an equal opportunity employer -> legal.
- No AI during interviews -> process.

If the source is incomplete, label only the actual content; do not invent missing qualifications. Note incomplete source on relevant rows. For a long unit that cannot be labelled safely, use mixed_content and note suggested boundaries; we will refine segmentation before final evaluation.

## Evaluation
Only complete JDs are scored. A missing label is not a negative label. Unclear/mixed_content units are listed and excluded from resolved-unit metrics; their count is reported and they must be adjudicated before a final benchmark. Predictions are projected onto fixed source units with a conservative 80% word coverage rule and no competing semantic class. Unknown is an abstention and counts as a miss for a gold qualification. This measures unit-level classification, not exact atomic requirement extraction. Critical recall measures explicit mandatory gates, not candidate fit.

Pilot labels are for guideline refinement, not final generalization claims. Train/validation splits must be grouped by original vacancy/JD; never split sentences from the same JD across training and validation. Holdout is not exported or reparsed. Do not train or select models on holdout. The five pilot JDs were selected by frozen order within strata, not by predictions.

Once labels are returned, use the same GitHub benchmark workflow. It accepts completed CSV files under labels/ (one or more nonoverlapping files) and runs the evaluator automatically. No model is trained yet.
