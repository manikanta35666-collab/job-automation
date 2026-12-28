# V11.7.1.1 development audit and replay

Baseline run 47332850982, artifact 15840326153, snapshot SHA256 d93ae6d6f04ee8a2c8963fd903dc89f752e672c2eee194f08c0bfc92dc9a56ef.
255 records; 133 needs_review; 64 no_headings; 69 needs_review with headings; 11 matching development rows. Ten reviewed; all contain qualifications missed or misclassified. This is a targeted audit, not a population accuracy estimate.

| Job ID | Company | Observed miss |
|---|---|---|
| e26c38400592505b667c406f | Isar Aerospace | Qualification Checklist |
| 23014972c79621128586e182 | Almedia | WHAT YOU'LL BRING |
| c1b80a603d4873ada07dff86 | N26 | What you need to be successful |
| bc715959290f41985d20ea8d | Xsolla | ABOUT YOU, narrative |
| 47274f7a79dde42af61d88d0 | freenow | TO BE SUCCESSFUL IN THIS ROLE |
| a0760e53e769d2cfda3d4e5b | bunch | ABOUT YOU, integrations |
| 7760ba4bf2ad8977b2778c1f | emnify | What We Expect |
| 55ffb5ee14578e773a17d0d9 | Taxfix | flattened Your profile |
| 5b2d42214bc07b290d262518 | Insider One | What are we searching for? |
| 68a7a8eaa80e8fc1d98109a4 | bunch | ABOUT YOU, reporting |

Changes: conservative heading recovery, explicit review reasons, duty/qualification separation, mixed optional scope, abbreviation-aware segmentation. Replay checks the original snapshot, exact development rows and group isolation; no individual holdout reparsing. Results counts are not precision/recall. Review reasons changed, so review-rate deltas are not like-for-like. Regression fixtures are simplified examples, not independent gold labels. Original artifact expires after 7 days: successful replay reuploads frozen source with 90-day retention; repin to a verified new artifact before expiry. No source JDs committed; no production code, scores, Sheets or AI calls changed. GitHub Actions is the test environment.
