# job-automation
Automated job discovery, AI resume tailoring and application tracking.

## Finding jobs now

This copy looks for working-student (Werkstudent) jobs in manufacturing, in Berlin and within about 50 km.
It needs no keys: open **Actions > Find jobs > Run workflow**, then open the finished run to see the list.

- `job_filter.py` decides which job titles count.
- `geography.py` lists the towns that count as near Berlin.
- `local_scoring.py` scores each advert.
- `job_boards.py` and `companies.csv` hold the sources.

Adverts that require fluent or B2+ German are left out. Other adverts written in German are kept and marked for checking.

Writing tailored resumes is not set up. It still needs the parts listed in `README_START_HERE.md`.
