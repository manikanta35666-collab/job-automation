
import re

def normalize_title(title):
    return re.sub(r"\s+", " ",re.sub(r"[-‐‑–—_/]+"," ",str(title or "").strip()))

PRIMARY_ROLES=re.compile(
    r"\b(?:product\s+(?:manager(?:in)?|owner|management)|produkt\s*(?:manager(?:in)?|management|verantwortliche[rsn]?)|product\s+manager\s*[, :]\s*(?:ai|platform|growth|data))\b",re.I)
SECONDARY_ROLES=re.compile(
    r"\b(?:program(?:me)? manager|product operations|product ops|product strategy manager|product lead|"
    r"founder(?:['’]s|s['’]?|['’])?\s+(?:office|associate)|chief of staff|product enablement manager|product strategist|"
    r"product specialist|product analyst|product delivery manager|technical project manager|digital transformation manager|"
    r"innovation manager|product management consultant|produkt\s*(?:spezialist(?:in)?|analyst(?:in)?)|"
    r"technisch(?:er|e|es)?\s+projektmanager(?:in)?|digitalisierungsmanager(?:in)?)\b",re.I)
ADJACENT_ROLES=re.compile(
    r"\b(?:business operations manager|bizops manager|strategy\s*(?:&|and|und)\s*operations manager|"
    r"strategic operations manager|venture development manager|product consultant|"
    r"business operations lead|strategy manager|transformation manager)\b",re.I)
EXCLUDED_ROLES=re.compile(
    r"\b(?:product design|product designer|product marketing|product photographer|"
    r"produktdesigner(?:in)?|produktmarketing|ux designer|ui designer)\b",re.I)
STRETCH_ROLES=re.compile(
    r"\b(?:head of product|director of product|product director|group product manager|principal product manager|"
    r"staff product manager|lead product manager|vp(?: of)? product|vice president(?: of)? product|chief product officer|"
    r"leiter(?:in)? produktmanagement)\b",re.I)

DOMAIN_KEYWORDS = [
    "saas", "b2b", "artificial intelligence",
    "machine learning", "llm", "generative ai",
    "api", "integration", "automation",
    "fintech", "edtech", "mlops",
    "data platform", "analytics", "cloud",
    "platform", "python", "sql"
]

SPECIALISED_DOMAINS = re.compile(
    r"\b(defence|defense|military|"
    r"electronic warfare|mission systems|"
    r"sensor fusion|maritime)\b",
    re.I
)


def classify_role(title):

    title=normalize_title(title)
    if EXCLUDED_ROLES.search(title):
        return "Excluded"

    if STRETCH_ROLES.search(title):
        return "Stretch"

    if PRIMARY_ROLES.search(title):
        return "Primary"

    if SECONDARY_ROLES.search(title) or ADJACENT_ROLES.search(title):
        return "Secondary"

    return "Excluded"


def classify_seniority(title):

    title=normalize_title(title)
    if STRETCH_ROLES.search(title):
        return "Leadership / Stretch"

    if re.search(r"\b(senior|sr\.?)\b", title, re.I):
        return "Senior"

    if re.search(r"\b(associate|junior)\b", title, re.I):
        return "Junior / Associate"

    return "Mid-level / Unspecified"



def analyse_language(description):

    from bs4 import BeautifulSoup
    from html import unescape

    # Clean nested and escaped HTML
    description = unescape(description)
    description = BeautifulSoup(
        description, "html.parser"
    ).get_text("\n", strip=True)

    sentences = re.split(
        r"(?<=[.!?;])\s+|\n+",
        description
    )

    mandatory = []
    optional = []
    uncertain = []
    english = []

    for sentence in sentences:

        s = sentence.strip().lower()

        # Ignore job portal promotional text
        if "find more english speaking jobs" in s:
            continue

        # Detect explicit English language context
        if re.search(
            r"\b(english|englisch)\b", s
        ):
            english.append(sentence)

        if not re.search(
            r"\b(german|deutsch|deutschkenntnisse)\b",
            s
        ):
            continue

        # Ignore non-language references
        cleaned = re.sub(
            r"\bgerman\s+(?:seed|investors?|"
            r"government|market|office|"
            r"customers?|companies|"
            r"economy|law|regulations?|"
            r"citizenship|security clearance)\b",
            "",
            s
        )

        cleaned = re.sub(
            r"\bgerman\s+(?:language\s+)?"
            r"(?:classes|courses|lessons|training)\b",
            "",
            cleaned
        )

        if not re.search(
            r"\b(german|deutsch|deutschkenntnisse)\b",
            cleaned
        ):
            continue

        # German not required or preferred
        if re.search(
            r"(?:german|deutsch).{0,40}"
            r"(?:not required|not necessary|"
            r"not mandatory|optional|preferred|"
            r"nice.to.have|a (?:strong |big )?plus|"
            r"advantage|von vorteil)",
            cleaned
        ):
            optional.append(sentence)
            continue

        if re.search(
            r"(?:optional|preferred|"
            r"nice.to.have|bonus).{0,25}german",
            cleaned
        ):
            optional.append(sentence)
            continue

        # Mandatory or advanced proficiency
        if re.search(
            r"\b(fluent|fluently|fluency|"
            r"native|mandatory|required|"
            r"must have|proficiency|"
            r"verhandlungssicher|fließend|"
            r"b1|b2|c1|c2)\b",
            cleaned
        ):
            mandatory.append(sentence)
            continue

        uncertain.append(sentence)

    evidence = list(dict.fromkeys(
        mandatory + optional + uncertain + english
    ))

    if mandatory:
        flag = "Review - possible mandatory German"
    elif uncertain:
        flag = "Review - German mentioned"
    elif optional:
        flag = "German optional / preferred"
    elif english:
        flag = "English mentioned"
    else:
        flag = "Language unspecified"

    return flag, " | ".join(evidence)[:2000]


def extract_experience(description):

    patterns = [
        r"\b(\d{1,2})\s*(?:[-–]\s*\d{1,2})?"
        r"\s*\+?\s*years?\s+"
        r"(?:of\s+|in\s+)?[^.!?;\n]{0,70}"
        r"\bexperience\b",

        r"\b(\d{1,2})\s*(?:[-–]\s*\d{1,2})?"
        r"\s*\+?\s*years?\s+"
        r"(?:in|working in|working with|as)\b",

        r"\bexperience\s+of\s+"
        r"(?:at least\s+)?(\d{1,2})"
        r"\s*\+?\s*years?\b"
    ]

    years = set()

    for pattern in patterns:
        for match in re.findall(
            pattern, description, re.I
        ):
            value = int(match)

            if 1 <= value <= 25:
                years.add(value)

    return ", ".join(map(str, sorted(years)))


def score_job(title, location, description):

    role = classify_role(title)
    seniority = classify_seniority(title)
    language, evidence = analyse_language(description)

    text = (title + " " + description).lower()

    matched_skills = [
        keyword for keyword in DOMAIN_KEYWORDS
        if re.search(
            r"\b" + re.escape(keyword) + r"\b",
            text
        )
    ]

    score = {
        "Primary": 35,
        "Secondary": 20,
        "Stretch": 15,
        "Excluded": 0
    }[role]

    if "berlin" in location.lower():
        score += 15
    else:
        score += 10

    if seniority == "Mid-level / Unspecified":
        score += 15
    elif seniority == "Senior":
        score += 12
    elif seniority == "Junior / Associate":
        score += 5

    score += min(len(matched_skills) * 4, 25)

    if language == "German optional / preferred":
        score += 10
    elif language == "English mentioned":
        score += 8
    elif language == "Language unspecified":
        score += 3
    elif language == "Review - possible mandatory German":
        score -= 30

    specialised = bool(
        SPECIALISED_DOMAINS.search(title)
    )

    if specialised:
        score -= 20

    score = max(0, min(100, score))

    if role == "Excluded":
        priority = "Excluded"
    elif language.startswith("Review"):
        priority = "Manual review"
    elif ADJACENT_ROLES.search(normalize_title(title)) and role == "Secondary":
        priority = "Low"
    elif specialised or role == "Stretch":
        priority = "Manual review"
    elif score >= 75:
        priority = "High"
    elif score >= 55:
        priority = "Medium"
    else:
        priority = "Low"

    return {
        "Role category": role,
        "Seniority": seniority,
        "Language flag": language,
        "Language evidence": evidence,
        "Experience mentioned": extract_experience(description),
        "Matched keywords": ", ".join(matched_skills),
        "Relevance score": score,
        "Priority": priority
    }


# V1.7.1 Early career exclusions

EARLY_CAREER_ROLES = re.compile(
    r"\b(intern|internship|"
    r"new grad|new graduate|"
    r"graduate program(?:me)?|"
    r"graduate trainee|"
    r"working student|werkstudent|"
    r"praktikant|praktikum|"
    r"apprentice|apprenticeship|werkstudentin|praktikantin|trainee|student assistant|studentische hilfskraft)\b",
    re.I
)

_previous_classify_role = classify_role

def classify_role(title):

    if EARLY_CAREER_ROLES.search(normalize_title(title)):
        return "Excluded"

    return _previous_classify_role(title)
