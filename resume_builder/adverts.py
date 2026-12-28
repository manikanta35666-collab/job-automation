"""Read the text of a public job advert. Pages that refuse automated reading are left alone."""
import base64
import json
import re
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

AGENT = "PersonalJobTracker/1.0"
MAX_BYTES = 3_000_000
MIN_TEXT = 300
NEVER = ("linkedin.com", "indeed.com", "stepstone.de")
# Details service of Germany's employment agency; the key is the public one its own web search uses.
BA_DETAILS = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobdetails/"
BA_LINK = re.compile(r"^https://www\.arbeitsagentur\.de/jobsuche/jobdetail/([^/?#]+)")
CUES = re.compile(r"aufgaben|anforderungen|profil|qualifikation|kenntnisse|studium|immatrikuliert|erwarte[nt]|"
                  r"responsibilit|requirement|qualification|your tasks|what you|enrolled|studies|skills", re.I)


class AdvertError(ValueError):
    """The message is written to the sheet."""


def plain(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form", "aside"]):
        tag.decompose()
    return soup.get_text("\n", strip=True)


def postings(value):
    if isinstance(value, list):
        for item in value:
            yield from postings(item)
    elif isinstance(value, dict):
        kind = value.get("@type")
        if "JobPosting" in (kind if isinstance(kind, list) else [kind]):
            yield value
        yield from postings(value.get("@graph", []))


def from_page(html):
    """Returns (text, employer or ""). The structured advert is preferred over the page around it."""
    for script in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "", strict=False)
        except ValueError:
            continue
        for item in postings(data):
            fields = (item.get(k) for k in ("description", "responsibilities", "qualifications", "skills"))
            # Descriptions are often HTML that was escaped once more.
            text = "\n".join(plain(BeautifulSoup(str(f), "html.parser").get_text()) if "&lt;" in str(f) else plain(str(f))
                             for f in fields if f)
            if len(text) >= MIN_TEXT:
                employer = item.get("hiringOrganization")
                name = employer.get("name") if isinstance(employer, dict) else employer
                return text, str(name or "").strip()
    return plain(html), ""


def host_of(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        raise AdvertError("the advert link is missing or not a web address")
    if any(host == h or host.endswith("." + h) for h in NEVER):
        raise AdvertError("this site does not allow automatic reading")
    return host


def fetch(session, url):
    """GET with a size limit. Every address on the way is checked against that site's robots.txt."""
    for _ in range(6):
        host = host_of(url)
        root = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
        if root not in session.robots:
            rules = RobotFileParser()
            answer = session.get(root + "/robots.txt", timeout=(8, 15))
            rules.parse(answer.text.splitlines() if answer.status_code == 200 else [])
            session.robots[root] = rules
        if not session.robots[root].can_fetch(AGENT, url):
            raise AdvertError("this site does not allow automatic reading")
        with session.get(url, timeout=(8, 25), stream=True, allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status_code in (404, 410):
                raise AdvertError("the advert is no longer online")
            if response.status_code != 200:
                raise AdvertError(f"{host} did not show the advert (error {response.status_code})")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise AdvertError("the advert page is too large")
            return bytes(data)
    raise AdvertError("the advert link redirects too often")


def new_session():
    session = requests.Session()
    session.headers["User-Agent"] = AGENT
    session.robots = {}
    return session


def read_advert(url, session=None):
    """Returns (text, employer or ""). Raises AdvertError with a reason a reader understands."""
    session = session or new_session()
    host_of(url)
    try:
        agency = BA_LINK.match(url)
        if agency:
            number = base64.b64encode(agency[1].encode()).decode()
            response = session.get(BA_DETAILS + number, headers={"X-API-Key": "jobboerse-jobsuche"}, timeout=(8, 25))
            if response.status_code == 404:
                raise AdvertError("the advert is no longer online")
            response.raise_for_status()
            details = response.json()
            text = plain(details.get("stellenangebotsBeschreibung") or details.get("stellenbeschreibung") or "")
            employer = str(details.get("firma") or details.get("arbeitgeber") or "")
            partner = details.get("externeUrl") or details.get("externeURL")
            if len(text) < MIN_TEXT and partner:
                text, name = from_page(fetch(session, partner))
                employer = name or employer
        else:
            text, employer = from_page(fetch(session, url))
    except (requests.RequestException, ValueError) as error:
        if isinstance(error, AdvertError):
            raise
        raise AdvertError("the advert page could not be opened") from error
    if len(text) < MIN_TEXT or not CUES.search(text):
        raise AdvertError("the page does not show the job description to a script")
    return text, employer
