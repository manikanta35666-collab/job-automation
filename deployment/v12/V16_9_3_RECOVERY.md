# V16.9.3 — P0/P1 manual intake and JD recovery

- Manual Jobs with a blank Action enter intake only (no explicit document authorization).
- Partial/URL-only entries with employer/title are persisted in Jobs so recovery can prioritize them, even after the source becomes official.
- Use known exact listing IDs and verified official URLs. For custom Greenhouse career links with explicit gh_jid, a unique already-known employer board can be used. Arbeitnow structured postings may link directly to a supported official ATS; never trust aggregator text as an official JD. Other unsupported listings get candidate employer links for owner review, not a guessed match. Replace Job URL on the linked manual row with the confirmed official link to recover it. Do not fetch a blocked board or bypass access restrictions.
- Recovery attempts, input hashes, cooldown and status are durable in Intake Audit. Explicit official expiry/410 is terminal until input changes; 404 is not proof of closure. A temporarily blocked provider respects Retry-After. Preserve original listing Job ID, application history and existing decisions. The Apply link in Review Queue uses a verified canonical URL where available.
- Complete owner-pasted JD can be evaluated; it is not automatic proof of an open employer posting.
- External fit handoff is optional. The existing paid evaluator remains the fallback if no externally validated result exists. No extra fit calls are made for already explicitly approved documents.

## Claude handoff contract (operator configuration only)

An external scheduled producer can write one row per Job ID to the optional **External Fit Inbox** tab, with this exact header:

Job ID | Evaluation fingerprint | Knowledge version | Generic baseline hash | Provider | Criteria JSON

Use Provider=Claude, the current screen.fingerprint(job), current Knowledge.version, current generic baseline hash, and the raw anchored criteria array from fit_anchors.response_schema (use the actual fit_anchors.packet of the same job/evidence/baseline). The external producer must receive the authorized evidence packet securely; do not copy private runtime credentials or full knowledge into public services. A score-only response, stale fingerprint, ambiguous duplicate row or invalid schema is not accepted. The same coverage, anchored evidence and eligibility validations are applied locally before Fit Assessments is written. Fit criteria record provenance in fit_source. Existing owner decisions and automatic high-fit gates remain unchanged.

The code does not configure or verify Claude's actual external schedule. Verify that schedule and its output format before relying exclusively on Claude.

## Release verification

Add the dedicated recovery tests to the existing full read-only release verification. Only activate a candidate whose exact SHA has passed that workflow; preserve money limits and 15/day publication target.
