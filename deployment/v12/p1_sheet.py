"""Conservative application outcome reconciliation. Never delete or date history."""
from collections import Counter
import re

NO_SUBMISSION={"", "Not applied yet", "Not applied (no email found)"}

def outcome_updates(rows):
    if not rows:return [],[]
    header=rows[0]
    required={"Job ID":0,"Application Status":13,"Latest outcome":36,"Outcome date":37,"Last email":39}
    if any(len(header)<=i or header[i]!=k for k,i in required.items()):
        raise ValueError("P1 Applications outcome schema mismatch")
    ids=Counter(str(r[0]).strip() for r in rows[1:] if r and r[0])
    edits=[];holds=[]
    for n,r in enumerate(rows[1:],2):
        r=list(r)+[""]*max(0,41-len(r))
        jid=str(r[0]).strip()
        if not jid:continue
        if ids[jid]!=1:raise ValueError("Duplicate Applications ID in P1 outcome reconciliation")
        a,o=r[13],r[36]
        if a=="Applied" and o in NO_SUBMISSION:
            if r[37] or r[39]:holds.append((jid,"Existing outcome date/email; verify manually"))
            else:edits.append((n,jid,o,"Applied"))
        elif a=="Rejected" and o=="Applied - no response yet" and not r[37] and re.search(r"\bapplied:",str(r[39]),re.I):
            edits.append((n,jid,o,"Rejected"))
        elif a=="Rejected" and o not in ("Rejected",""):
            holds.append((jid,"Terminal status conflicts with existing outcome"))
    return edits,holds

def reconcile(ss):
    ws=ss.worksheet("Applications")
    # Read formulas separately: never replace calculated outcomes.
    rows=ws.get("A1:AO",value_render_option="UNFORMATTED_VALUE")
    updates,holds=outcome_updates(rows)
    if updates:
        formulas=ws.get("AK1:AK",value_render_option="FORMULA")
        updates=[x for x in updates if not (len(formulas)>=x[0] and formulas[x[0]-1]
                  and str(formulas[x[0]-1][0]).startswith("="))]
        # Re-read IDs, official status, existing outcome, email/date immediately
        # before the write. Leave concurrent owner changes untouched.
        fresh=ws.get("A1:AO",value_render_option="UNFORMATTED_VALUE")
        current=set(outcome_updates(fresh)[0])
        updates=[x for x in updates if x in current]
        if updates:
            ws.batch_update([{"range":f"AK{n}","values":[[new]]} for n,_,_,new in updates],value_input_option="RAW")
            readback=ws.get("A1:AO",value_render_option="UNFORMATTED_VALUE")
            for n,jid,_,new in updates:
                if len(readback)<n or readback[n-1][0]!=jid or readback[n-1][36]!=new:
                    raise ValueError("P1 outcome readback mismatch")
    print("P1 application outcome reconciliation:",len(updates),"stale outcomes corrected;",len(holds),"history conflicts retained",flush=True)
    return len(updates),holds
