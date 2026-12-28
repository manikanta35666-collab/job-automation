"""Reconcile 'uncertain' ledger rows whose request was rejected by OpenAI before any work was billed.

OpenAI does not bill requests rejected with 429 insufficient_quota / rate limit, 401/403 or 400. The pinned
BudgetClient records them as 'uncertain' (cost = reservation) and then blocks identical retries. This settles
only those rows at cost 0; timeouts, connection errors and anything else stay uncertain.
"""
import json
import os
import sys
from pathlib import Path

NOT_BILLED = {"RateLimitError", "AuthenticationError", "PermissionDeniedError", "BadRequestError", "NotFoundError"}


def main():
    project = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    import pipeline as p
    import api_control as ac
    store = p.private_store(project)
    for ns in sys.argv[1:]:
        key = ac.safe_key("ledger-" + ns + ".json")
        raw = store.get(key)
        if raw is None:
            print(ns, "no ledger")
            continue
        x = json.loads(raw)
        fixed = 0
        for r in x["entries"]:
            if r.get("status") == "uncertain" and r.get("error_type") in NOT_BILLED:
                r.update(status="settled", cost_micros=0, reconciled="not billed: " + r["error_type"])
                fixed += 1
        left = sum(r.get("status") != "settled" for r in x["entries"])
        if fixed:
            store.put(key, ac.canonical(x))
        print(ns, "settled at $0:", fixed, "| still uncertain:", left, flush=True)


if __name__ == "__main__":
    main()
