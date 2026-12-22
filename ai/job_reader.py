from sheets_sync import connect


def get_pending_jobs(limit=5):

    spreadsheet = connect()

    worksheet = spreadsheet.worksheet("Jobs")

    jobs = worksheet.get_all_records()

    pending = []

    for job in jobs:

        if str(job.get("AI status", "")).strip() != "Pending":
            continue

        if not str(job.get("Job description", "")).strip():
            continue

        pending.append(job)

    def relevance_score(job):
        try:
            return float(job.get("Relevance score", 0))
        except (ValueError, TypeError):
            return 0

    pending.sort(
        key=relevance_score,
        reverse=True
    )

    return pending[:limit]


if __name__ == "__main__":

    jobs = get_pending_jobs(limit=10)

    print("Selected pending vacancies:", len(jobs))

    for index, job in enumerate(jobs, 1):

        print("\n" + "=" * 60)

        print("Number:", index)
        print("Job ID:", job.get("Job ID"))
        print("Company:", job.get("Company"))
        print("Title:", job.get("Title"))
        print("Location:", job.get("Location"))
        print("Score:", job.get("Relevance score"))
        print("Language:", job.get("Language flag"))
        print("Priority:", job.get("Priority"))
        print("URL:", job.get("URL"))

        print(
            "Description length:",
            len(str(job.get("Job description", "")))
        )
