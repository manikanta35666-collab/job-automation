"""Choose and order the owner's facts for one advert.

Nothing here writes new claims: bullets are copied from the profile files, and the summary is put
together from phrases stored there. A fact that is not in the profile cannot reach the resume.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

CONFIG = json.loads((Path(__file__).parent / "topics.json").read_text(encoding="utf-8"))
TOPICS = {name: [re.compile(p, re.I) for p in patterns] for name, patterns in CONFIG["topics"].items()}
TOOLS = {name: re.compile(p, re.I) for name, p in CONFIG["tools"].items()}

MAX_MENTIONS = 3   # one word repeated through an advert should not decide everything
TITLE_BONUS = 2
MIN_BULLETS = (5, 3)  # latest employer, earlier ones: no job on the resume should look empty

GERMAN = re.compile(r"\b(deutsch\w*|german)\b", re.I)
STRONG_LEVEL = re.compile(
    r"\b(b2|c1|c2|fluent|fließend\w*|verhandlungssicher\w*|sehr gut\w*|muttersprach\w*|native|business[- ]fluent)\b", re.I)
NOT_NEEDED = re.compile(r"not required|not necessary|nicht erforderlich|advantage|von vorteil|nice to have|\bplus\b", re.I)


class ProfileError(ValueError):
    pass


@dataclass
class Resume:
    title: str
    company: str
    person: dict
    summary: str
    education: list
    experience: list          # [{..., "bullets": [{"text", "score"}]}]
    skills: list              # [(group, [skills])]
    certifications: list
    languages: str
    topics: dict
    missing_tools: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def drop_weakest_bullet(self):
        """Remove the least relevant bullet. Returns False when nothing more may go."""
        options = [(b["score"], -index, job, b) for job in self.experience
                   for index, b in enumerate(job["bullets"]) if len(job["bullets"]) > 1]
        if not options:
            return False
        _, _, job, bullet = min(options, key=lambda o: o[:2])
        job["bullets"].remove(bullet)
        return True


def load_profile(folder):
    """The profile from its three files; resume_profile.json in Drive holds the same three parts."""
    folder = Path(folder)
    names = {"profile": "master_profile.json", "facts": "confirmed_facts.json", "settings": "resume_settings.json"}
    data = {}
    for key, name in names.items():
        path = folder / name
        if not path.is_file():
            raise ProfileError(f"Missing profile file: {path}")
        data[key] = json.loads(path.read_text(encoding="utf-8"))
    return data


def count_topics(text):
    found = {name: sum(len(p.findall(text)) for p in patterns) for name, patterns in TOPICS.items()}
    return {name: n for name, n in found.items() if n}


def advert_topics(title, text):
    weights = {name: min(n, MAX_MENTIONS) for name, n in count_topics(text).items()}
    for name in count_topics(title):
        weights[name] = weights.get(name, 0) + TITLE_BONUS
    return weights


def relevance(text, weights):
    return sum(weights.get(name, 0) for name in count_topics(text))


def fact_text(fact, settings):
    """The wording to use, or None when an unconfirmed fact has no safe wording."""
    if fact["id"] in settings.get("safe_wording", {}):
        return settings["safe_wording"][fact["id"]]
    return None if fact.get("status") == "needs_confirmation" else fact["text"]


GENERIC = re.compile(
    r"\b(werkstudent\w*|working student|student\w*|internship|praktik\w*|paid|master|thesis|in|innen|s|gesucht)\b|[\W_]", re.I)


def clean_title(title):
    title = re.sub(r"\([^)]*\)|\b[mwfdx]\s*[/|-]\s*[mwfdx]\s*[/|-]\s*[mwfdx]\b", " ", title)
    parts = [re.sub(r"\s+", " ", p).strip(" -–!") for p in re.split(r"\s[–|-]\s|,", title)]
    parts = [p for p in parts if p] or [title.strip()]
    if len(parts) > 1 and not GENERIC.sub("", parts[0]):
        # "Working Student – Service Engineering": the first part alone does not name the job.
        kind = "" if GENERIC.sub("", parts[1]) != re.sub(r"[\W_]", "", parts[1]) else parts[0].split(" / ")[0] + " "
        return kind + parts[1]
    return parts[0]


def has_real_name(company):
    """Job boards sometimes give a web address or account name instead of the employer."""
    return bool(company) and not re.search(r"\.\w{2,}$|\d$", company)


def clean_company(company):
    return re.sub(r"\s+(e\.K\.|GmbH( & Co\. KG)?|AG|SE( & Co\. KG)?)(?=\s|$).*", "", company).strip()


def join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def build_summary(settings, weights, title, company):
    phrases = settings["summary_phrases"]
    order = list(phrases)
    chosen = sorted((t for t in order if weights.get(t)), key=lambda t: (-weights[t], order.index(t)))[:4]
    chosen += [t for t in settings["default_topics"] if t not in chosen][:max(0, 3 - len(chosen))]
    template = settings["summary"]
    if not has_real_name(company):
        template = template.replace(" at {company}", "")
    return template.format(strengths=join([phrases[t] for t in chosen]),
                                      title=clean_title(title), company=clean_company(company))


def language_notes(text):
    for sentence in re.split(r"(?<=[.;!?])\s+|\n", text):
        for clause in re.split(r",\s*(?=\w+ (?:is|are|required))", sentence):
            if GERMAN.search(clause) and STRONG_LEVEL.search(clause) and not NOT_NEEDED.search(clause):
                return ["The advert seems to ask for strong German: " + clause.strip()]
    return []


def tailor(data, title, company, advert):
    profile, settings = data["profile"], data["settings"]
    weights = advert_topics(title, advert)
    notes = language_notes(advert)
    if not weights:
        notes.append("No manufacturing topics were recognised in this advert, so the CV order was kept.")

    experience = []
    for index, job in enumerate(profile["experience"]):
        bullets = []
        for fact in data["facts"]:
            if fact["employment_id"] != job["id"]:
                continue
            text = fact_text(fact, settings)
            if text is None:
                notes.append(f"Left out {fact['id']}: it still needs to be confirmed.")
                continue
            bullets.append({"text": text, "score": relevance(text, weights)})
        bullets.sort(key=lambda b: -b["score"])
        related = [b for b in bullets if b["score"]] if weights else bullets
        kept = bullets[:max(len(related), MIN_BULLETS[min(index, 1)])]
        experience.append({**job, "bullets": kept})

    groups = [(name, sorted(items, key=lambda s: -relevance(s, weights))) for name, items in settings["skills"].items()]
    groups.sort(key=lambda g: -max(relevance(s, weights) for s in g[1]))

    own_text = json.dumps([profile, settings["skills"], [f["text"] for f in data["facts"]]], ensure_ascii=False)
    missing = [name for name, p in TOOLS.items() if p.search(advert) and not p.search(own_text)]
    return Resume(title=title, company=company, person=profile["personal_information"],
                  summary=build_summary(settings, weights, title, company), education=profile["education"],
                  experience=experience, skills=groups, certifications=settings["certifications"],
                  languages=settings["languages"], topics=weights, missing_tools=missing, notes=notes)
