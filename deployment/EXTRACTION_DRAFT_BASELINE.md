# V11.7.1.2 draft-label baseline (review follow-up)

The AI-assisted annotation CSV has 1603 units, 30 JDs, 277 qualifications,
115 critical units, 23 mixed_content units, and 94 notes. It is not independently
human-verified. The compact draft is anchored to the unchanged dataset ID, exact
ordered unit IDs, code hash and notes hash. The materializer reconstructs labels
without committing raw JD text. Draft agreement is not real-world accuracy.

Report full and common rule-label macro F1 (intersection omits process, absent
from v1), qualification precision/recall/F1, mandatory/critical recall, leakage,
heading metrics, and both conditional and end-to-end strength accuracy.
Unresolved units excluded with counts; critical clauses inside those units may
be missed by the evaluation. The unit schema and parser remain unchanged.
Any segmentation repair requires a new schema/version and explicit annotation
migration; do not silently regenerate IDs. CSV import accepts UTF-8 comma or
semicolon. Returned labels are unverified unless explicitly attested separately.

The workflow is repinned to the preserved snapshot from run 47337827323; durable
storage beyond artifact retention is still needed. Do not copy raw JDs to public
storage. Holdout is not annotated or evaluated. Claude's ML branch is not merged.
The commit must pass GitHub Actions before any baseline claim.
