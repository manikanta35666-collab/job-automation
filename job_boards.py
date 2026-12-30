"""Job boards and aggregators beyond company career pages.

Each source returns tuples (company, title, location, url, source, description), the same shape
main.fetch() produces, so main.main() filters, scores and dedupes them like every other job.

Only public, unauthenticated endpoints are used, with small page budgets and pauses between requests.
Every source fails independently: a broken or blocked board is logged and skipped, never fatal.
"""
import base64, html, json, logging, re, time
from collections import Counter
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup
import requests
from urllib.parse import urlsplit
from vacancy_identity import canonical_url
from job_filter import classify_role
from geography import location_fit, GERMANY

class TargetTitle:
    def search(self, title):
        return classify_role(str(title or '')) != 'Excluded'
TITLE = TargetTitle()
BROWSER_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'
MAX_AGE_DAYS = 30
# Supplemental sources must leave time for screening and approved generation.
_BOARD_DEADLINE = None
BOARD_BUDGET_SECONDS = 900

def _remaining():
    if _BOARD_DEADLINE is None:
        return 120
    left = _BOARD_DEADLINE - time.monotonic()
    if left <= 0:
        raise requests.Timeout('Supplemental discovery time budget exhausted')
    return left


def _session(ua='PersonalJobTracker/1.0'):
    s = requests.Session()
    s.headers.update({'User-Agent': ua, 'Accept-Language': 'en'})
    return s


def _get(s, url, params=None, tries=3):
    for attempt in range(tries):
        remaining = _remaining()
        r = s.get(url, params=params, timeout=(min(8,remaining), min(25,remaining)))
        if r.status_code == 429 and attempt + 1 < tries:
            ra = r.headers.get('Retry-After', '')
            delay = int(ra) if ra.isdigit() else 20 * (attempt + 1)
            if delay > min(60,_remaining()):
                r.raise_for_status()
            time.sleep(delay)
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()


def _text(h):
    return BeautifulSoup(h or '', 'html.parser').get_text(' ', strip=True)


def _recent(ts):
    """True when the ISO date or epoch timestamp is within MAX_AGE_DAYS (or unknown)."""
    if not ts:
        return True
    try:
        if str(ts).isdigit():
            d = datetime.fromtimestamp(int(ts), timezone.utc)
        else:
            d = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
        return d >= datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    except (ValueError, OverflowError):
        return True


# ---------------------------------------------------------------- Bundesagentur fuer Arbeit
# Germany's largest vacancy database. The client id is the public one its own web search uses:
# https://github.com/bundesAPI/jobsuche-api
BA = 'https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc'
BA_RADIUS_KM = 50


def arbeitsagentur(max_pages=10):
    s, out, seen, without_text = _session(), [], set(), 0
    s.headers['X-API-Key'] = 'jobboerse-jobsuche'
    for q in ('Werkstudent', 'Working Student', 'Studentische Hilfskraft'):
        for page in range(1, max_pages + 1):
            data = _get(s, BA + '/v6/jobs', {'was': q, 'wo': 'Berlin', 'umkreis': BA_RADIUS_KM, 'page': page, 'size': 100}).json()
            rows = data.get('ergebnisliste') or []
            for j in rows:
                ref, title = j.get('referenznummer'), j.get('stellenangebotsTitel') or ''
                if not ref or ref in seen or not TITLE.search(title):
                    continue
                seen.add(ref)
                places = [x.get('adresse') or {} for x in j.get('stellenlokationen') or []]
                loc = ', '.join(dict.fromkeys(str(p[k]).title() for p in places for k in ('ort', 'region') if p.get(k)))
                url = j.get('externeUrl') or j.get('externeURL') or f'https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}'
                try:
                    d = _get(s, f"{BA}/v4/jobdetails/{base64.b64encode(ref.encode()).decode()}").json()
                    desc = _text(d.get('stellenangebotsBeschreibung') or d.get('stellenbeschreibung'))
                except (requests.HTTPError, ValueError):
                    desc = ''
                without_text += not desc
                # Partner adverts carry no text here; keep them so the link can be checked by hand.
                out.append((j.get('firma') or 'Unknown employer', title, (loc + ', Germany').lstrip(', '), url, 'arbeitsagentur', desc or 'Full advert only on the linked page.'))
                time.sleep(0.3)
            if len(rows) < 100:
                break
            time.sleep(0.5)
    logging.info('Arbeitsagentur jobs: %d (%d without advert text)', len(out), without_text)
    return out


# ---------------------------------------------------------------- Freehire (freehire.me)
# Free guest tier for personal use: 300 requests/60 s, 100 results/page. Guest reads return a short
# summary and no employer link, so for ATS-sourced jobs we rebuild the employer URL and fetch the
# full description from the ATS's own public API.
FH = 'https://freehire.me/api/v1/jobs/search'


def _ats_url(src, ext):
    board, _, jid = (ext or '').partition(':')
    if not jid:
        return ''
    return {
        'greenhouse': f'https://boards.greenhouse.io/{board}/jobs/{jid}',
        'ashby': f'https://jobs.ashbyhq.com/{board}/{jid}',
        'lever': f'https://jobs.lever.co/{board}/{jid}',
        'smartrecruiters': f'https://jobs.smartrecruiters.com/{board}/{jid}',
        'personio': f'https://{board}.jobs.personio.de/job/{jid}',
        'recruitee': f'https://{board}.recruitee.com/o/{jid}',
        'workable': f'https://apply.workable.com/{board}/j/{jid}/',
    }.get(src, '')


# jobgether reposts other employers' jobs; arbeitnow is already fetched directly by main.arbeitnow().
SKIP_FREEHIRE_SOURCES = {'jobgether', 'arbeitnow'}


def _resolve_go(s, go_url, problems=None):
    """Freehire's /go/ link 302-redirects to the original posting; return that URL without tracking."""
    if not isinstance(go_url, str) or not canonical_url(go_url):
        return ''
    parsed = urlsplit(go_url)
    if parsed.scheme != 'https' or parsed.hostname not in ('freehire.me', 'www.freehire.me'):
        return ''
    problems = Counter() if problems is None else problems
    try:
        r = s.get(go_url, allow_redirects=False, timeout=(min(8,_remaining()), min(15,_remaining())))
        if r.status_code == 429:  # guest limit is 300 requests per 60 s across all endpoints
            ra = r.headers.get('Retry-After', '')
            delay = int(ra) if ra.isdigit() else 30
            if delay > min(60,_remaining()):
                problems['HTTP 429, wait too long'] += 1
                return ''
            time.sleep(delay)
            r = s.get(go_url, allow_redirects=False, timeout=(min(8,_remaining()), min(15,_remaining())))
        loc = r.headers.get('Location', '')
        time.sleep(0.4)
        if r.status_code in (301, 302, 303, 307, 308) and loc.startswith('http'):
            return re.sub(r'[?&]utm_source=freehire\.me$', '', loc)
        problems[f'HTTP {r.status_code}'] += 1
    except requests.RequestException as e:
        problems[type(e).__name__] += 1
    return ''


def _ats_description(s, src, ext, cache):
    board, _, jid = (ext or '').partition(':')
    try:
        if src == 'greenhouse':
            return _text(_get(s, f'https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}').json().get('content'))
        if src == 'lever':
            j = _get(s, f'https://api.lever.co/v0/postings/{board}/{jid}').json()
            return (j.get('descriptionPlain') or '') + ' ' + ' '.join(_text(x.get('content')) for x in j.get('lists') or [])
        if src == 'smartrecruiters':
            j = _get(s, f'https://api.smartrecruiters.com/v1/companies/{board}/postings/{jid}').json()
            return ' '.join(_text((v or {}).get('text')) for v in ((j.get('jobAd') or {}).get('sections') or {}).values())
        if src == 'ashby':
            if ('ashby', board) not in cache:
                cache[('ashby', board)] = {j['id']: j.get('descriptionPlain') or _text(j.get('descriptionHtml')) for j in _get(s, f'https://api.ashbyhq.com/posting-api/job-board/{board}').json().get('jobs', [])}
            return cache[('ashby', board)].get(jid, '')
    except (requests.RequestException, ValueError, KeyError) as e:
        logging.info('Freehire ATS lookup %s %s failed: %s', src, board, type(e).__name__)
    return ''


def freehire(max_pages=12):
    s, out, seen, cache = _session(), [], set(), {}
    received, problems = 0, Counter()
    from vacancy_identity import ats_identity
    from jd_quality import fetch_exact
    exact_attempts=0
    for params in ({'q': 'Werkstudent', 'countries': 'DE'}, {'q': 'Working Student', 'countries': 'DE'}):
        for page in range(max_pages):
            try:
                data = _get(s, FH, dict(params, limit=100, offset=page * 100)).json()
            except (requests.RequestException, ValueError) as e:
                logging.warning('Freehire stopped at offset %d (%s); keeping %d jobs', page * 100, type(e).__name__, len(out))
                break
            rows = data.get('data') or []
            received += len(rows)
            for j in rows:
                if not isinstance(j, dict):
                    continue
                slug = j.get('public_slug') or (str(j.get('source')), str(j.get('external_id')))
                if not j.get('title') or not j.get('company') or slug in seen or not TITLE.search(j['title']) or not _recent(j.get('posted_at')):
                    continue
                seen.add(slug)
                src, ext = str(j.get('source') or ''), str(j.get('external_id') or '')
                if src in SKIP_FREEHIRE_SOURCES:
                    continue
                url = _ats_url(src, ext) or (f'https://www.linkedin.com/jobs/view/{ext}' if src == 'linkedin' and ext.isdigit() else '') or _resolve_go(s, j.get('apply_url'), problems)
                if not url:
                    continue
                # Exact employer API, including title/ID, complete JD and its
                # official location. Aggregator metadata never proves geography.
                if ats_identity(url) and exact_attempts<40 and _remaining()>20:
                    exact_attempts+=1
                    try:
                        official=fetch_exact({"Company":j["company"],"Title":j["title"],"URL":url})
                        out.append((j["company"],j["title"],official["Location"],url,official["Source"],official["Job description"]))
                        continue
                    except (requests.RequestException,ValueError,TypeError,KeyError):
                        pass
                # Retain the summary for exact, bounded recovery in its own lane.
                full = ""
                desc = full or _text(j.get('description'))
                countries = [str(x).lower() for x in (j.get('countries') or []) if isinstance(x,str)]
                loc = str(j.get('location') or '').strip()
                # Aggregator country metadata is not proof of employment location.
                if 'de' in countries and loc and location_fit(loc) == GERMANY and 'germany' not in loc.lower():
                    loc += ', Germany'
                if not loc and ('de' in countries or params.get('work_mode') == 'remote'):
                    loc = 'Remote Europe'
                source = 'freehire' if full else 'freehire-summary'
                out.append((j['company'], j['title'], loc, url, source, desc))
            total = (data.get('meta') or {}).get('total')
            if len(rows) < 100 or (isinstance(total, int) and (page + 1) * 100 >= total):
                break
            time.sleep(0.5)
    logging.info('Freehire received %d adverts, %d with a matching title; employer link failures: %s', received, len(seen), dict(problems) or 'none')
    logging.info('Freehire jobs: %d', len(out))
    return out


# ---------------------------------------------------------------- Bulldogjob (bulldogjob.com)
# Product roles are filed under role "project_manager". Listing pages embed Next.js JSON; the
# detail page carries the full description and the countries remote applicants may live in.
def bulldogjob(max_pages=8):
    s, out = _session(BROWSER_UA), []
    data_re = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
    for page in range(1, max_pages + 1):
        url = 'https://bulldogjob.com/companies/jobs/s/role,project_manager' + ('' if page == 1 else f'/page,{page}')
        jobs = json.loads(data_re.search(_get(s, url).text).group(1))['props']['pageProps'].get('jobs') or []
        if not jobs:
            break
        for j in jobs:
            if not TITLE.search(j.get('position', '')):
                continue
            detail_url = f"https://bulldogjob.com/companies/jobs/{j['id']}"
            try:
                props = json.loads(data_re.search(_get(s, detail_url).text).group(1))['props']['pageProps']
                job = (props.get('data') or {}).get('job') or {}
                desc = ' '.join(_text(job.get(k)) for k in ('details', 'requirements', 'offer'))
                ld = json.loads((props.get('metaData') or {}).get('jsonLd') or '{}')
                countries = [c.get('name', '') for c in ld.get('applicantLocationRequirements') or [] if isinstance(c, dict)]
            except (requests.RequestException, ValueError, AttributeError, KeyError):
                continue
            loc = j.get('city') or ''
            if j.get('remote') and countries:
                loc = (loc + ', ' if loc else '') + 'Remote: ' + ', '.join(countries)
            elif j.get('remote'):
                loc = (loc + ', ' if loc else '') + 'Remote'
            out.append(((j.get('company') or {}).get('name', ''), j['position'], loc, detail_url, 'bulldogjob', desc))
            time.sleep(0.7)
        time.sleep(1)
    logging.info('Bulldogjob product jobs: %d', len(out))
    return out


# ---------------------------------------------------------------- Remote boards with public APIs
def himalayas(max_pages=10):
    s, out = _session(), []
    for page in range(max_pages):
        data = _get(s, 'https://himalayas.app/jobs/api/search', {'q': 'product manager', 'country': 'Germany', 'page': page + 1}).json()
        rows = data.get('jobs') or []
        for j in rows:
            if not TITLE.search(j.get('title', '')) or not _recent(j.get('pubDate')):
                continue
            restr = j.get('locationRestrictions') or []
            loc = 'Remote: ' + (', '.join(restr[:40]) if restr else 'Worldwide')
            out.append((j.get('companyName', ''), j['title'], loc, j.get('guid') or j.get('applicationLink'), 'himalayas', _text(j.get('description'))))
        if len(rows) < 20:
            break
        time.sleep(1)
    logging.info('Himalayas product jobs: %d', len(out))
    return out


def remotive():
    data = _get(_session(), 'https://remotive.com/api/remote-jobs', {'category': 'product'}).json()
    out = [(j.get('company_name', ''), j['title'], 'Remote: ' + (j.get('candidate_required_location') or ''), j.get('url'), 'remotive', _text(j.get('description')))
           for j in data.get('jobs') or [] if TITLE.search(j.get('title', '')) and _recent(j.get('publication_date'))]
    logging.info('Remotive product jobs: %d', len(out))
    return out


def jobicy():
    out = []
    for geo in ('germany', 'europe', 'emea'):
        data = _get(_session(), 'https://jobicy.com/api/v2/remote-jobs', {'count': 50, 'industry': 'product', 'geo': geo}).json()
        out += [(j.get('companyName', ''), j['jobTitle'], 'Remote: ' + (j.get('jobGeo') or geo), j.get('url'), 'jobicy', _text(j.get('jobDescription')))
                for j in data.get('jobs') or [] if TITLE.search(j.get('jobTitle', '')) and _recent(j.get('pubDate'))]
        time.sleep(1)
    logging.info('Jobicy product jobs: %d', len(out))
    return out


def remoteok():
    data = _get(_session(), 'https://remoteok.com/api', {'tag': 'product'}).json()
    out = [(j.get('company', ''), j['position'], 'Remote: ' + (j.get('location') or 'Worldwide'), j.get('url'), 'remoteok', _text(j.get('description')))
           for j in data if isinstance(j, dict) and j.get('position') and TITLE.search(j['position']) and _recent(j.get('date'))]
    logging.info('RemoteOK product jobs: %d', len(out))
    return out


# ---------------------------------------------------------------- Workable job search (jobs.workable.com)
def workable_search(max_pages=6):
    s, out = _session(BROWSER_UA), []
    for q in ('werkstudent', 'working student'):
        token = None
        for _ in range(max_pages):
            params = {'query': q, 'location': 'Berlin, Germany'}
            if token:
                params['pageToken'] = token
            data = _get(s, 'https://jobs.workable.com/api/v1/jobs', params).json()
            for j in data.get('jobs') or []:
                if not TITLE.search(j.get('title', '')) or not _recent(j.get('created')):
                    continue
                loc = ', '.join(j.get('locations') or []) + (', Remote' if j.get('workplace') == 'remote' else '')
                desc = ' '.join(_text(j.get(k)) for k in ('description', 'requirementsSection', 'benefitsSection'))
                out.append(((j.get('company') or {}).get('title', ''), j['title'], loc, j.get('url'), 'workable', desc))
            token = data.get('nextPageToken')
            if not token:
                break
            time.sleep(1.5)
        time.sleep(2)
    logging.info('Workable search jobs: %d', len(out))
    return out


# ---------------------------------------------------------------- Berlin Startup Jobs (RSS)
def berlinstartupjobs():
    xml = _get(_session(), 'https://berlinstartupjobs.com/feed/').content
    soup, out = BeautifulSoup(xml, 'xml'), []
    for it in soup.find_all('item'):
        title = it.title.get_text(strip=True) if it.title else ''
        company = ''
        if ' // ' in title:
            title, company = title.split(' // ', 1)
        if not TITLE.search(title):
            continue
        link = it.link.get_text(strip=True) if it.link else ''
        if not canonical_url(link) or urlsplit(link).hostname not in ('berlinstartupjobs.com','www.berlinstartupjobs.com'):
            continue
        body = it.find('content:encoded') or it.description
        desc = _text(body.get_text() if body else '')
        try:  # the feed carries a teaser only; the job page has the full text
            page = BeautifulSoup(_get(_session(BROWSER_UA), link).text, 'html.parser')
            main_div = page.select_one('.bsj-template__content, .entry-content, article')
            desc = main_div.get_text(' ', strip=True) if main_div else desc
            time.sleep(1)
        except requests.RequestException:
            pass
        out.append((company.strip(), title.strip(), 'Berlin, Germany', link, 'berlinstartupjobs', desc))
    logging.info('Berlin Startup Jobs jobs: %d', len(out))
    return out


# The remote-only product boards (remotive, jobicy, remoteok, himalayas, bulldogjob) are left out:
# they list no on-site working-student jobs.
SOURCES = (arbeitsagentur, berlinstartupjobs, workable_search, freehire)


def all_boards():
    """Run every board; returns (jobs, failures). One board failing never stops the others."""
    global _BOARD_DEADLINE
    jobs, failures = [], 0
    deadline = time.monotonic() + BOARD_BUDGET_SECONDS
    for fn in SOURCES:
        _BOARD_DEADLINE = min(deadline, time.monotonic() + (300 if fn in (arbeitsagentur, freehire) else 75))
        try:
            _remaining()
            for row in fn():
                if not isinstance(row,(tuple,list)) or len(row)!=6 or not all(isinstance(v,str) for v in row):
                    logging.warning('Malformed row ignored from %s', fn.__name__)
                    continue
                c,t,l,u,s,d=row
                if not c.strip() or not t.strip() or not canonical_url(u) or not d.strip():
                    continue
                jobs.append(tuple(row))
        except Exception as e:  # network, HTML layout change, rate limit
            logging.warning('Job board %s failed: %s %s', fn.__name__, type(e).__name__, getattr(getattr(e, 'response', None), 'status_code', ''))
            failures += 1
    _BOARD_DEADLINE = None
    return jobs, failures
