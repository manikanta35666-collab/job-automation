
import re

def normalize_title(title):
    return re.sub(r"\s+", " ",re.sub(r"[-‐‑–—_/]+"," ",str(title or "").strip()))

# Target: working-student (Werkstudent) jobs in manufacturing.
# A title needs a student marker AND a manufacturing or engineering term.
STUDENT_ROLES=re.compile(
    r"\b(?:werkstud\w*|working\s+students?|student\s+(?:worker|job|assistant|employee)s?|studenten?jobs?|"
    r"studentisch\w*\W{0,2}\w{0,2}\W{0,2}\s*(?:hilfskr\w+|mitarbeit\w*|aushilf\w*|assisten\w*|besch\w+)|hiwi|shk)\b",re.I)
# Unambiguously manufacturing, whatever else the title says.
MANUFACTURING_ROLES=re.compile(
    r"\b(?:manufactur\w*|\w*fertigung\w*|zerspan\w*|machining|cnc|cad|cam|catia|solidworks|siemens nx|tecnomatix|"
    r"\w*konstruktion\w*|konstrukteur\w*|maschinenbau\w*|mechanical (?:engineer\w*|design)|industrial engineer\w*|industrialisi?z?\w*|"
    r"arbeitsvorbereitung|vorrichtung\w*|betriebsmittel\w*|werkzeug\w*|tooling|fixtures?|factory|fabrik\w*|werks?planung|"
    r"lean|kaizen|additive|3d[ -]?(?:druck|print\w*)|messtechnik|metrology|aerospace|luftfahrt\w*|produktionstechnik|"
    r"produktionsplan\w*|produktionsingenieur\w*|production (?:engineer\w*|planning|technology))\b",re.I)
# Manufacturing at a manufacturer, but also used for software, media and events.
PRODUCTION_ROLES=re.compile(
    r"\b(?:produktion\w*|production|\w*montage\w*|assembly|quality|qualit(?:ä|ae)t\w*|"
    r"process engineer\w*|prozess(?:ingenieur|technik|entwicklung|planung)\w*)\b",re.I)
RELATED_ROLES=re.compile(
    r"\b(?:engineer\w*|ingenieur\w*|\w*technik\w*|technisch\w*|technical|hardware|prototyp\w*|robot\w*|automation|automatisierung\w*|"
    r"supply chain|procurement|purchasing|\w*eink(?:auf|äufer)\w*|beschaffung\w*|supplier\w*|lieferanten\w*|logisti\w*|materialwirtschaft|"
    r"operations|process\w*|prozess\w*|instandhaltung\w*|maintenance|industrie\w*|industrial|test(?:ing|feld|stand)?|r&d|"
    r"verfahrenstechnik|werkstoff\w*|materials?|sap)\b",re.I)
UNRELATED_ROLES=re.compile(
    r"\b(?:software\w*|frontend|backend|full ?stack|web\w*|app|game\w*|it|devops|cloud|data (?:science|scientist|engineer\w*|analy\w*)|machine learning|ai|ki|"
    r"marketing|sales|vertrieb\w*|business development|account\w*|content|social media|video|film|foto\w*|photo\w*|media|medien\w*|musik|music|audio|tv|event\w*|"
    r"veranstaltung\w*|people|hr|human resources|recruit\w*|personal\w*|talent\w*|finance|finanz\w*|buchhaltung|legal|recht|jura|compliance|"
    r"ux|ui|graphic|grafik\w*|product (?:management|manager|owner|design|marketing)|produktmanagement|customer|kunden\w*|"
    r"architekt\w*|architecture|bim|tga|bauingenieur\w*|hochbau|tiefbau|geb(?:ä|ae)ude\w*|gastro\w*|küche|pflege\w*|medizin(?!technik|produkt)\w*|clinical|property|immobilien\w*|billing|partner|food|lebensmittel\w*|travel|fitness)\b",re.I)

SPECIALISED_DOMAINS = re.compile(
    r"\b(defence|defense|military|"
    r"electronic warfare|mission systems|"
    r"wehrtechnik|rüstung\w*)\b",
    re.I
)


def classify_role(title):
    """Primary: manufacturing. Secondary: related engineering or supply chain. Excluded: the rest."""
    title=normalize_title(title)
    if not STUDENT_ROLES.search(title):
        return "Excluded"
    unrelated=UNRELATED_ROLES.search(title)
    if MANUFACTURING_ROLES.search(title):
        return "Secondary" if unrelated else "Primary"
    if unrelated:
        return "Excluded"
    if PRODUCTION_ROLES.search(title):
        return "Primary"
    if RELATED_ROLES.search(title):
        return "Secondary"
    return "Excluded"


def classify_seniority(title):
    return "Working student" if STUDENT_ROLES.search(normalize_title(title)) else "Unspecified"


# "Fluent in English or German": English alone is enough, so German is not required.
EITHER_LANGUAGE=re.compile(
    r"\b(?:english|englisch\w*)-?\s*(?:and/|und/)?(?:or|oder)\s+(?:german|deutsch\w*)\b|"
    r"\b(?:german|deutsch\w*)-?\s*(?:and/|und/)?(?:or|oder)\s+(?:english|englisch\w*)\b",re.I)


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

        s = EITHER_LANGUAGE.sub("english", sentence.strip().lower())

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
    from local_scoring import score_local  # local_scoring imports this module
    return score_local(title, location, description)
