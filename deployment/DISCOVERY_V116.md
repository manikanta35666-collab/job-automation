# V11.6 discovery candidate

Manual discovery on release/v11 runs identity unit tests before any spreadsheet sync. Existing main scheduled discovery is unchanged until tested. No paid AI calls are made by discovery.

- Arbeitnow: up to ten pages, stop on repeated/missing pagination, retain partial successful pages.
- 41 original plus 108 additional board candidates (149 total); prior notebook endpoint results and recent employer career pages, not all independently revalidated in a live run. Failed boards logged; do not infer expiry from failure.
- SmartRecruiters public posting API; Lever EU support. Recruitee/Workday/Teamtailor deferred until source-specific verification.
- User-supplied Wellfound/job-alert records can be added in external_jobs.csv (full JD and actual URL; do not commit personal data or credentials). No automated Wellfound scraping or login bypass; email ingestion not configured.
- Preserve canonical vacancy IDs including functional URL query parameters, exact ATS identity across hosted variants; retain distinct requisitions and hold possible cross-source duplicates before AI.
- Rediscovery refreshes changed JD and filters for same-source, unapplied jobs; old AI result retained, current fingerprint checked by V11 before reuse. Existing resumes are not automatically regenerated. No application submissions.
- Broad remote Europe/EMEA is retained for review; do not infer Germany employment eligibility. Existing scoring engine unchanged.

## V11.6.1 geographic and title expansion
GeoNames public DE country data (CC BY 4.0, https://www.geonames.org/export/) is downloaded once when cache absent, converted to local name lookup and cached by GitHub Actions. Built-in cities/states remain available on download failure. Unqualified gazetteer-only names and broad regional locations require review; no country eligibility inference from description alone. Explicit DE/DEU and DE subdivision codes supported; US Delaware ambiguity protected. Berlin preference in discovery score unchanged. More English/German title variants, low-priority adjacent roles, regression cases for locations/titles. The production auto-generation gate independently rechecks location; broader locations still may be manually approved. No paid AI work or production cutover.
