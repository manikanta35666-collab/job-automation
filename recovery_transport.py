"""Bounded public vacancy recovery transport; respect provider Retry-After.
No retries or alternate network routes after a provider blocks a request.
"""
import re,threading,time,math
from collections import defaultdict,deque
from datetime import datetime,timezone,timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from vacancy_identity import ats_identity

_MIN=6*3600
_lock=threading.Lock()
_locks={}
_until={}
_last={}
def group(url):
    a=ats_identity(url)
    if a:return a[0].removesuffix("-eu")
    h=(urlsplit(str(url or "")).hostname or "").lower()
    for suffix,g in (("csod.com","csod"),("myworkdayjobs.com","workday"),("recruitee.com","recruitee"),("softgarden.io","softgarden"),("teamtailor.com","teamtailor"),("workable.com","workable"),("hibob.com","hibob"),("eightfold.ai","eightfold"),("greenhouse.io","greenhouse"),("lever.co","lever"),("ashbyhq.com","ashby"),("personio.de","personio"),("personio.com","personio"),("smartrecruiters.com","smartrecruiters")):
        if h==suffix or h.endswith("."+suffix):return g
    return h.removeprefix("www.")
def blocked(g):
    with _lock:return _until.get(g,0)>time.time()
def _record(g,until):
    with _lock:_until[g]=max(until,_until.get(g,0))
def _timestamp(t):return datetime.fromtimestamp(t,timezone.utc).isoformat()
class RateLimited(ValueError):pass
class RecoveryDeferred(RateLimited):pass
def seed(outcome,attempt,url):
    """Load cooldowns from durable audit rows, including legacy 429 records."""
    m=re.search(r"provider=([a-z0-9.-]+); retry_at=([^\s;]+)",str(outcome))
    try:
        if m:_record(m[1],datetime.fromisoformat(m[2]).timestamp())
        elif "HTTP 429" in str(outcome) and attempt:_record(group(url),datetime.fromisoformat(attempt).timestamp()+_MIN)
    except (ValueError,TypeError,OverflowError):pass
def get(url,**kwargs):
    import requests
    g=group(url)
    with _lock:lock=_locks.setdefault(g,threading.Lock())
    with lock:
        with _lock:until=_until.get(g,0)
        if until>time.time():raise RecoveryDeferred(f"provider={g}; retry_at={_timestamp(until)}")
        time.sleep(max(0,.35-(time.monotonic()-_last.get(g,0))))
        r=requests.get(url,**kwargs)
        _last[g]=time.monotonic()
        if r.status_code==429:
            wait=_MIN
            retry=r.headers.get("Retry-After","")
            try:
                wait=max(wait,float(retry))
            except (ValueError,TypeError):
                try:wait=max(wait,parsedate_to_datetime(retry).timestamp()-time.time())
                except (ValueError,TypeError,OverflowError):pass
            if not math.isfinite(wait) or wait>365*86400:wait=365*86400
            until=time.time()+wait
            _record(g,until);r.close()
            raise RateLimited(f"provider={g}; retry_at={_timestamp(until)}")
        return r
def fair_select(candidates,limit,per_provider=10,priority=None):
    """Round-robin providers, with manual candidates ahead of background work.
    Share the same per-provider cap across both lanes.
    """
    buckets=defaultdict(deque)
    for x in sorted(candidates,key=lambda x:x[0]):
        g=group(x[3].get("_recovery_url") or x[3].get("URL"))
        if not blocked(g) and len(buckets[g])<per_provider:buckets[g].append(x)
    out=[]
    while buckets and len(out)<limit:
        first=bool(priority and any(priority(q[0]) for q in buckets.values()))
        for g in list(buckets):
            if len(out)>=limit:break
            if first and not priority(buckets[g][0]):continue
            out.append(buckets[g].popleft())
            if not buckets[g]:del buckets[g]
    return out
