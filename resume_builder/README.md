# Resume builder

Makes a one-page CV (Word, and PDF if LibreOffice is installed) for one job advert. It needs no API key.

It only selects and orders facts from your profile files. It copies your bullets word for word, puts the ones
closest to the advert first, and builds the profile text from phrases you have approved. It then lists the
tools the advert asks for that are not in your profile, so you can add the ones you really know.

## Use

```
pip install -r resume_builder/requirements.txt

# A job from the master sheet (File > Download > CSV). The row number is the one Google Sheets shows.
python -m resume_builder --profile path/to/profile --sheet jobs.csv --row 2

# Any other advert
python -m resume_builder --profile path/to/profile --title "Werkstudent Fertigung" --company "Example GmbH" --advert advert.txt
```

With `--sheet`, the advert link is opened. Some sites block this or load their text later. In that case, save the
advert text to a file and add `--advert advert.txt`. Files are written to `generated_resumes/`.

Read each CV before you send it.

## Profile folder

Keep this folder out of the repository: it holds your personal data. `profile/` and `generated_resumes/` are in `.gitignore`.

- `master_profile.json`: contact details, education and employers
- `confirmed_facts.json`: the bullets. A fact with status `needs_confirmation` is left out unless
  `safe_wording` in the settings gives a version without the open point.
- `resume_settings.json`: profile text, its phrases by topic, skills, certifications and languages

`topics.json` holds the German and English words that connect adverts to facts.
