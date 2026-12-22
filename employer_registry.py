"""Grow discovery from previously observed, verified ATS vacancies, not guessed slugs."""
from collections import defaultdict
from datetime import datetime,timezone
import hashlib,re
from vacancy_identity import ats_identity,name_key
SOURCES={"greenhouse","ashby","lever","lever-eu","personio","smartrecruiters"}
def expand(seed,jobs,limit=60,window=None):
    known={(r["source"],r["board"].lower().removeprefix("global:")) for r in seed}
    candidates=defaultdict(dict)
    for job in jobs:
        for link in (job.get("Canonical URL"),job.get("URL")):
            ident=ats_identity(link)
            if not ident or ident[0] not in SOURCES or job.get("Source")!=ident[0]:continue
            src,board,_=ident
            board=board.removeprefix("global:")
            company=str(job.get("Company") or "").strip()
            if not company or not re.fullmatch(r"(?:eu:)?[a-z0-9_-]+",board) or (src,board) in known:continue
            candidates[(src,board)][name_key(company)]=company
    # Ambiguous labels are not silently assigned to an employer.
    valid=[{"source":src,"company":next(iter(labels.values())),"board":board} for (src,board),labels in candidates.items() if len(labels)==1]
    # Stable rotation per 4-hour discovery window limits repeated source load.
    window=str(window if window is not None else int(datetime.now(timezone.utc).timestamp()//14400))
    valid.sort(key=lambda r:hashlib.sha256((window+"|"+r["source"]+"|"+r["board"]).encode()).hexdigest())
    import logging
    logging.info("Employer registry: %d seeded, %d additional observed boards, %d selected",len(known),len(valid),min(limit,len(valid)))
    return list(seed)+valid[:limit]
