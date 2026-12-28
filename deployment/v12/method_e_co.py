"""V14.5 CO: mechanical recovery and diagnostics only.

The V14.5 writer, role-level feedback loop, evidence mapping, skill layout,
models, and acceptance rubric are intentionally unchanged. No paid ATS
benchmark in this path. Never make an unsupported claim pass a factual audit.
"""
import copy,re,json,hashlib
from contextlib import contextmanager
from pathlib import Path
from openai import APIError
from deployment.v12.method_e_transport_recovery import transport_recovery

TITLE_PATTERN=r"(?:(?:Technical|AI|Platform|Data|Senior|Growth|Digital) )?Product (?:Manager|Owner)(?:\s*\|\s*[^|\n]+){0,2}"
HEADLINE_ERRORS={"Headline title/length","Unsupported headline seniority","Unsupported summary/headline number","Unsupported summary/headline terminology"}

def normalize_headline(raw,data,issues):
    """Fix only an invalid headline; never alter a valid existing one.
    PM/PO is professional positioning, not a change to past employment titles.
    No seniority upgrade, new specialty or invented keyword."""
    if not any(i in HEADLINE_ERRORS for i in issues):return raw
    if not isinstance(raw,dict) or not isinstance(raw.get("headline"),str):return raw
    old=raw["headline"]
    # Only retain a plain role that is already an explicitly supported PM/PO
    # positioning. Do not copy arbitrary descriptors or target seniority.
    target=data.get("job",{}).get("Title","")
    role="Product Owner" if re.search(r"\bProduct Owner\b",target,re.I) else "Product Manager"
    out=copy.deepcopy(raw);out["headline"]=role
    return out

def normalize_bullet_punctuation(raw):
    """Mechanical punctuation repair, no textual shortening or claim changes."""
    out=copy.deepcopy(raw)
    if not isinstance(out,dict) or not isinstance(out.get("roles"),dict):return out
    for bullets in out["roles"].values():
        if not isinstance(bullets,list):continue
        for b in bullets:
            if not isinstance(b,dict):continue
            t=b.get("text")
            if isinstance(t,str) and "\n" not in t and 10<=len(t.split())<=42 and len(t)<275 and not t.endswith((".","?","!")):
                b["text"]=t+"."
    return out

def normalize_invalid(raw,data,be,errors):
    """Never alter an already valid draft. Keep original if no error removed."""
    issues=errors(raw,data,be)
    if not issues:return raw
    candidate=normalize_headline(normalize_bullet_punctuation(raw),data,issues)
    new=errors(candidate,data,be)
    # No newly introduced validation issue and at least one resolved.
    return candidate if len(new)<len(issues) and set(new)<=set(issues) else raw

def coverage_nonregression(before,after):
    """Exactly the existing V14.5 coverage rejection criteria, checked early.
    A tie is allowed; the independent reviewer may still prefer the edit."""
    if before.get("headline_aligned") is True and after.get("headline_aligned") is not True:return False
    if before.get("standard_skills_heading") and not after.get("standard_skills_heading"):return False
    latest={x["id"]:x for x in after["terms"]}
    for x in before["terms"]:
        if x["status"]!="supported" or x["classification"] not in ("mandatory","responsibility"):continue
        y=latest.get(x["id"])
        if y is None:return False
        if x["present"] and not y["present"]:return False
        if x["in_context"] and x["evidence_ids"] and not y["in_context"]:return False
    if any(after["categories"][c]["supported_matches"]<before["categories"][c]["supported_matches"] for c in before["categories"]):return False
    if after["weighted_coverage"]<before["weighted_coverage"]:return False
    if before["local_ats_score"] is not None and (after["local_ats_score"] is None or after["local_ats_score"]<before["local_ats_score"]):return False
    if before.get("blind_ats") and (not after.get("blind_ats") or after["blind_ats"]["strict_lexical_score"]<before["blind_ats"]["strict_lexical_score"]):return False
    return True

def disputed_claims(raw):
    """Owner-review flags, not automatically resolved or removed from KB."""
    flags=[]
    texts=[("headline",raw.get("headline","")),("summary",raw.get("summary",""))]
    for role,bullets in raw.get("roles",{}).items():
        texts += [(role+str(i+1),b.get("text","")) for i,b in enumerate(bullets)]
    texts += [("skill "+str(i+1),s) for i,s in enumerate(raw.get("skills",[]))]
    for section,text in texts:
        if re.search(r"\b30\s*\+?\s*(?:people\s+as\s+)?direct reports\b",text,re.I):
            flags.append({"section":section,"issue":"30+ direct-report scope requires owner reconciliation","text":text})
        if re.search(r"AT\s*&\s*T",text,re.I) and re.search(r"\b15\s*%",text) and re.search(r"adoption",text,re.I):
            flags.append({"section":section,"issue":"Enterprise Client 15% adoption attribution requires owner reconciliation","text":text})
        if re.search(r"\b(?:data models?|schema validation)\b",text,re.I):
            flags.append({"section":section,"issue":"Data modelling/schema validation scope requires owner reconciliation","text":text})
    return flags

def quota_exhausted(exc):
    s=str(exc).casefold()
    return any(x in s for x in ("no credits remaining","insufficient_quota","exceeded your current quota"))

@contextmanager
def co_runtime(u):
    """Keep normal cache keys unchanged, recover only rejected transports.
    Archive exact full audit findings outside final/ so editorial rollback
    cannot erase the reason. No extra API request just for diagnostics."""
    old=u.audit_pdf
    def audit(pipe,p,job,result,data):
        root=pipe.work/"audit_diagnostics";root.mkdir(exist_ok=True)
        i=len(list(root.glob("audit_*.json")))+1
        stem="audit_%02d"%i
        record={"pdf_sha256":result.get("pdf_sha256"),"status":"started"}
        pdf=Path(result["pdf"])
        if pdf.is_file():(root/(stem+".pdf")).write_bytes(pdf.read_bytes())
        content=pipe.work/"final"/"evidence_audit.json"
        if content.is_file():
            record["content"]=u.read(content)["content"]
        u.write(root/(stem+".json"),record)
        try:
            reviewed=old(pipe,p,job,result,data)
            record.update(status="complete",review=reviewed)
            return reviewed
        except Exception as exc:
            record.update(status="error",error_type=type(exc).__name__,reason=str(exc)[:500])
            raise
        finally:
            u.write(root/(stem+".json"),record)
    u.audit_pdf=audit
    try:
        with transport_recovery(u):yield
    finally:
        u.audit_pdf=old

@contextmanager
def owner_language_profile(kb):
    """Owner explicitly requested English C1 on 2026-12-14.
    Self-assessed CEFR proficiency, not a certificate. Apply to the common
    writer/audit/render profile for this generation only. Do not edit the
    pinned private knowledge bundle or silently change other languages."""
    languages=kb.profile["languages"]
    if not isinstance(languages,dict):raise ValueError("Unexpected language profile schema")
    keys=[k for k in languages if isinstance(k,str) and k.strip().casefold()=="english"]
    if len(keys)!=1 or not isinstance(languages[keys[0]],str):raise ValueError("Unexpected English proficiency schema")
    key=keys[0];old=languages[key]
    languages[key]="C1"
    try:yield
    finally:languages[key]=old

def experience_keyword_report(raw,coverage,data,has_term):
    """Diagnostic: literal keyword in an experience bullet in a mapped role.
    Not a semantic proof or vendor ATS score. Keep existing acceptance rubric.
    Skill-only terms remain in the skills diagnostic; never invent evidence."""
    records=[]
    for row in coverage.get("terms",[]):
        if row.get("status")!="supported":continue
        roles={data["evidence"][i].get("role") for i in row.get("evidence_ids",[]) if i in data["evidence"]}
        roles=roles.intersection(raw.get("roles",{}))
        if not roles:continue
        found=[]
        for role in sorted(roles):
            for i,bullet in enumerate(raw["roles"][role]):
                if has_term(bullet["text"],row["term"]):found.append({"role":role,"bullet":i+1})
        records.append({"id":row["id"],"term":row["term"],"classification":row["classification"],"category":row["category"],"mapped_roles":sorted(roles),"literal_experience_hits":found})
    categories={}
    for category in ("hard","soft","other"):
        eligible=[x for x in records if x["category"]==category]
        covered=sum(bool(x["literal_experience_hits"]) for x in eligible)
        categories[category]={"evidence_linked_terms":len(eligible),"experience_matches":covered,"experience_match_pct":round(100*covered/len(eligible),1) if eligible else None}
    missing=[x["id"] for x in records if not x["literal_experience_hits"] and x["classification"] in ("mandatory","responsibility")]
    return {"scope":"literal mapped-role experience coverage; not semantic proof","categories":categories,"priority_missing_ids":missing,"terms":records}

def feedback_experience_gaps(raw,coverage,data,has_term):
    """Add missing evidence-linked priority terms to the original feedback
    input. No extra feedback loop, paid call, score threshold or fake evidence."""
    diagnostic=experience_keyword_report(raw,coverage,data,has_term)
    missing=list(coverage["actionable_missing"])
    ids={x["id"] for x in missing}
    needed=set(diagnostic["priority_missing_ids"])
    missing.extend(x for x in coverage["terms"] if x["id"] in needed and x["id"] not in ids)
    return {**coverage,"actionable_missing":missing}

def normalize_mapping_rows(rows,terms,data):
    """Reject bad individual mappings conservatively, without regenerating the
    batch. Never promote an unconfirmed term or guess evidence. Preserve valid
    rows and leave the strict original schema/reference validator in place."""
    if not isinstance(rows,list):return rows
    out=copy.deepcopy(rows)
    required={"id","status","evidence_ids","approved_skills","reason"}
    ids={x["id"] for x in terms}
    for x in out:
        if not isinstance(x,dict) or set(x)!=required or x["id"] not in ids:continue
        if x["status"] not in ("supported","transferable","unconfirmed"):continue
        if not isinstance(x["evidence_ids"],list) or not isinstance(x["approved_skills"],list):continue
        # The model gave contradictory status/evidence or fabricated IDs.
        # Downgrade the entire ambiguous row, never salvage a positive claim.
        valid_ids=all(isinstance(i,str) and i in data["evidence"] for i in x["evidence_ids"])
        valid_skills=all(isinstance(s,str) and s in data["skills"] for s in x["approved_skills"])
        linked=bool(x["evidence_ids"] or x["approved_skills"])
        bad=(not valid_ids or not valid_skills or len(x["evidence_ids"])!=len(set(map(str,x["evidence_ids"]))) or len(x["approved_skills"])!=len(set(map(str,x["approved_skills"]))) or (x["status"]=="unconfirmed" and linked) or (x["status"]!="unconfirmed" and not linked))
        if bad:
            x.update(status="unconfirmed",evidence_ids=[],approved_skills=[],reason="Inconsistent or missing evidence in keyword mapping; not used as a supported requirement.")
    return out

def safe_positioning(raw):
    """Avoid the known ambiguity between target PO positioning and held PM titles."""
    if not isinstance(raw,dict) or not isinstance(raw.get("headline"),str):return raw
    h=raw["headline"]
    if re.match(r"^(?:(?:Technical|AI|Platform|Data|Senior|Growth|Digital) )?Product Owner\b",h):
        out=copy.deepcopy(raw);out["headline"]="Product Manager | Product Ownership"
        return out
    return raw

def full_bullet_font_sizes(pdf,bullet):
    """Match the complete bullet across lines and differently styled spans.
    Never accept a prefix, a partial match, clipped text, or an undersized font."""
    import unicodedata,fitz
    def canon(s):
        return "".join(c for c in unicodedata.normalize("NFKC",s).casefold() if not c.isspace())
    target=canon(bullet)
    if not target:raise ValueError("Empty bullet font check")
    with fitz.open(str(pdf)) as doc:
        if len(doc)!=1:raise ValueError("Expected one-page PDF")
        page=doc[0];chars=[];sizes=[]
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines",[]):
                for span in line.get("spans",[]):
                    val=canon(span.get("text",""))
                    if not val:continue
                    if not page.rect.contains(fitz.Rect(span["bbox"])):raise ValueError("Text outside page")
                    chars.extend(val);sizes.extend([float(span["size"])]*len(val))
        text="".join(chars);start=text.find(target)
        if start<0 or text.find(target,start+1)>=0:raise ValueError("Could not uniquely verify complete bullet: "+bullet[:45])
        hits=sizes[start:start+len(target)]
        if len(hits)!=len(target) or min(hits)<9.9:raise ValueError("Bullet font below 10 pt or incomplete span match")
        return hits

def repair_font_parity_function(fn,pdf_arg=None):
    """Surgical AST adaptation of the pinned runtime's known empty-hit guard.
    Preserve the original remaining parity logic. If the private implementation
    is not the expected shape, do not bypass it."""
    import ast,inspect,textwrap
    source=textwrap.dedent(inspect.getsource(fn))
    if "Could not verify bullet font:" not in source:return fn
    tree=ast.parse(source)
    func=next(n for n in tree.body if isinstance(n,ast.FunctionDef))
    pdf_arg=pdf_arg or func.args.args[0].arg
    changes=0
    class FontGuard(ast.NodeTransformer):
        def visit_If(self,node):
            nonlocal changes
            self.generic_visit(node)
            if not (isinstance(node.test,ast.UnaryOp) and isinstance(node.test.op,ast.Not) and isinstance(node.test.operand,ast.Name)):return node
            if len(node.body)!=1 or not isinstance(node.body[0],ast.Raise):return node
            err=node.body[0]
            literals=[n.value for n in ast.walk(err) if isinstance(n,ast.Constant) and isinstance(n.value,str)]
            if not any("Could not verify bullet font:" in s for s in literals):return node
            candidates={n.value.id for n in ast.walk(err) if isinstance(n,ast.Subscript) and isinstance(n.value,ast.Name)}
            if len(candidates)!=1:return node
            bullet=next(iter(candidates));name=node.test.operand.id
            if bullet==name:return node
            # Assign the independently measured sizes only when the legacy
            # prefix detector found no sizes. Continue the original function.
            fallback=ast.If(test=copy.deepcopy(node.test),body=[ast.Assign(targets=[ast.Name(id=name,ctx=ast.Store())],value=ast.Call(func=ast.Name(id="_co_full_bullet_font_sizes",ctx=ast.Load()),args=[ast.Name(id=pdf_arg,ctx=ast.Load()),ast.Name(id=bullet,ctx=ast.Load())],keywords=[]))],orelse=[])
            changes+=1
            return [ast.copy_location(fallback,node),node]
    tree=FontGuard().visit(tree)
    if changes!=1:return fn
    namespace={"_co_full_bullet_font_sizes":full_bullet_font_sizes}
    globals_=dict(fn.__globals__);globals_.update(namespace)
    exec(compile(ast.fix_missing_locations(tree),"<co-verified-font-span-recovery>","exec"),globals_,namespace)
    return namespace[fn.__name__]

@contextmanager
def co_font_runtime(u):
    """Adapt only the legacy parity function after the existing skills heading
    transformer. Source inspection happens BEFORE its dynamic compilation."""
    import ast,inspect,textwrap
    original=u.standard_heading_validator
    def heading(fn,required=False):
        source=inspect.getsource(fn)
        if "Could not verify bullet font:" not in source:return original(fn,required)
        adapted=repair_font_parity_function(fn)
        if adapted is fn:return original(fn,required)
        # Adapted functions are compiled dynamically; apply the same literal
        # heading replacement to their source AST at the same time instead.
        # Legacy parity uses no heading check when no Core Skills literal exists.
        if "core skills" not in source.casefold():return adapted
        # Fail closed if there is another heading-specific contract that cannot
        # be combined safely by the existing transformer.
        return original(fn,required)
    u.standard_heading_validator=heading
    try:yield
    finally:u.standard_heading_validator=original
