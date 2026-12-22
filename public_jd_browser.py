"""Small public JavaScript rendering fallback; no access circumvention.
Only successful allowlisted official pages with absent structured data qualify.
"""
import threading
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from recovery_transport import get
MAX_PAGES=3
_lock=threading.Lock()
_taken=0
def render(url,accept):
    global _taken
    with _lock:
        if _taken>=MAX_PAGES:raise ValueError("browser recovery cap reached")
        _taken+=1
    p=urlsplit(url)
    ua="PersonalJobTracker/1.0"
    # If robots cannot be read, hold rather than assume permission.
    with get(f"https://{p.hostname}/robots.txt",timeout=(5,8),allow_redirects=False,stream=True,headers={"User-Agent":ua}) as response:
        if response.status_code!=200:raise ValueError("browser recovery robots policy unavailable")
        raw=bytearray()
        for chunk in response.iter_content(16384):
            raw.extend(chunk)
            if len(raw)>250000:raise ValueError("browser robots response too large")
    robots=RobotFileParser();robots.parse(raw.decode("utf-8",errors="replace").splitlines())
    if not robots.can_fetch(ua,url) or robots.crawl_delay(ua):raise ValueError("browser recovery disallowed by robots policy")
    from playwright.sync_api import sync_playwright,TimeoutError
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            context=browser.new_context(user_agent=ua,service_workers="block",accept_downloads=False)
            def route(r):
                req=r.request;target=urlsplit(req.url)
                # Same HTTPS origin only; no tracking, third-party scripts,
                # credentials, form submissions, or navigations elsewhere.
                if (target.scheme!="https" or target.netloc!=p.netloc or req.method not in ("GET","HEAD")
                    or not robots.can_fetch(ua,req.url) or req.resource_type in ("image","media","font")
                    or (req.is_navigation_request() and not accept(url,req.url))):r.abort()
                else:r.continue_()
            context.route("**/*",route)
            page=context.new_page()
            try:
                resp=page.goto(url,wait_until="domcontentloaded",timeout=12000)
                if not resp or resp.status!=200 or not accept(url,page.url):raise ValueError("browser official page unavailable")
                page.wait_for_selector("script[type='application/ld+json']",state="attached",timeout=6000)
                data=page.content()
                if len(data.encode("utf-8"))>2_000_000:raise ValueError("rendered official page too large")
                return data
            except TimeoutError as exc:raise ValueError("browser structured data unavailable") from exc
        finally:browser.close()
