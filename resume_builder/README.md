# Resume builder

Makes a one-page resume for each job in the master sheet, on GitHub, without an AI key:

1. The workflow "Make resumes" runs every morning, or when you start it under **Actions**.
2. For each job with an empty **Resume** cell, it opens the advert and reads the job description.
3. It copies the facts closest to the advert word for word from your profile, most relevant first.
4. It saves the PDF in the **Resumes** folder next to the sheet, and puts its location, as a link, in the Resume column.

If an advert can't be read, the Resume cell says why, and the next run tries again. A note on the cell lists tools
the advert asks for that your profile doesn't have. Jobs with the status Skip, Applied, Interview or Rejected are
left out. To get a new version of a resume, empty its Resume cell. Read each resume before you send it.

## Setup (once)

GitHub can't open your Drive by itself. A small Google Apps Script in your sheet does that part.

1. Open the sheet and choose **Extensions > Apps Script**. Replace everything there with the content of
   [`google/Code.gs`](google/Code.gs) and save.
2. Choose the function `setup`, click **Run**, and allow access. Google warns that the app isn't verified, because it
   is your own: choose **Advanced**, then **Go to ... (unsafe)**. The execution log then shows your key.
3. Choose **Deploy > New deployment**, type **Web app**, **Execute as: Me**, **Who has access: Anyone**. Copy the web
   app URL. "Anyone" lets GitHub reach it; the script answers only requests that carry your key.
4. In the GitHub repository, open **Settings > Secrets and variables > Actions** and add two repository secrets:
   `RESUME_SHEET_URL` (the web app URL) and `RESUME_SHEET_KEY` (the key).
5. Under **Actions > Make resumes**, click **Run workflow**.

After a change to `Code.gs`, use **Deploy > Manage deployments > Edit > New version**, so that the URL stays the same.
If the key ever leaks, delete `KEY` under **Project settings > Script properties**, run `setup` again and update the secret.

## Your profile

`resume_profile.json` lies next to the sheet in Drive, not in this repository. It has three parts:

- `profile`: contact details, education and employers
- `facts`: the bullets. A fact with status `needs_confirmation` is left out unless `safe_wording` in the settings
  gives a version without the open point.
- `settings`: profile text, its phrases by topic, skills, certifications and languages

`topics.json` holds the German and English words that connect adverts to facts.

## On your own computer

```
pip install -r resume_builder/requirements.txt
python -m resume_builder --profile path/to/profile --title "Werkstudent Fertigung" --company "Example GmbH" --advert advert.txt
```

Here the profile is a folder with the three parts as `master_profile.json`, `confirmed_facts.json` and
`resume_settings.json`. `--sheet jobs.csv --row 2` takes the job from the sheet, downloaded as CSV. The PDF needs
LibreOffice. `profile/` and `generated_resumes/` are in `.gitignore`: keep personal data out of the repository.
