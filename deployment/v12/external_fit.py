"""Optional Claude handoff. No provider calls, no acceptance of scores alone.
An external producer must use the exact current fit packet and anchored response
schema. The same local fit validators run before the result is committed.
"""
import json
TAB="External Fit Inbox"
HEADERS=["Job ID","Evaluation fingerprint","Knowledge version","Generic baseline hash","Provider","Criteria JSON"]

def read(ss):
    import gspread
    try:ws=ss.worksheet(TAB)
    except gspread.exceptions.WorksheetNotFound:return {}
    values=ws.get_all_values()
    if not values:return {}
    if values[0]!=HEADERS:
        print("External fit inbox ignored: unexpected schema",flush=True);return {}
    records={}
    duplicates=set()
    for row in values[1:]:
        r=dict(zip(HEADERS,row))
        j=r.get("Job ID")
        if not j:continue
        if j in records:duplicates.add(j)
        records[j]=r
    return {j:r for j,r in records.items() if j not in duplicates}

def response(record,jid,fp,version,baseline):
    if not record or (record.get("Job ID"),record.get("Evaluation fingerprint"),record.get("Knowledge version"),record.get("Generic baseline hash"),record.get("Provider","").lower())!=(jid,fp,version,baseline,"claude"):return None
    try:
        raw=record["Criteria JSON"]
        if len(raw)>48000:return None
        rows=json.loads(raw)
        return {"criteria":rows} if isinstance(rows,list) and 2<=len(rows)<=28 else None
    except (ValueError,TypeError,KeyError):return None
