"""V13 private contract and rendering smoke test. No production publication.
Uses a fake model first, then an optional bounded real writer test with production caps.
"""
import copy,json,os,sys,tempfile
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace
HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parents[1]))
import v115 as v
from v115 import p,r,Knowledge
sys.path.insert(0,str(HERE.parents[2]))
from deployment.v12 import unified_writer as u, simple_screen as screen

def check(ok,message):
    if not ok:raise AssertionError(message)

def offline(kb,root,project):
    job={"Job ID":"v13-structural-test","Company":"Fixture","Title":"Product Manager","Location":"Berlin, Germany",
         "URL":"https://example.invalid/test","Job description":"Own the product roadmap, discovery, integrations, delivery, customer needs and outcomes."}
    data=u.context(kb,root,job,p.be)
    # Use non-numeric candidate-confirmed facts for a structural mock. The mock
    # exercises format, provenance and renderer contracts, not actual writing quality.
    titles={"AG":["Owned product planning and delivery across a portfolio of digital products and cross-functional teams.",
                  "Defined requirements for software initiatives by translating business needs into concrete engineering priorities.",
                  "Coordinated cross-functional delivery and stakeholder discussions to support product decisions and releases.",
                  "Managed product roadmap priorities across customer-facing applications and internal business tools."],
            "AN":["Defined product requirements for an enterprise machine learning and data science software platform.",
                  "Coordinated product discovery and technical delivery with engineering and enterprise stakeholders.",
                  "Supported customer onboarding and product demonstrations to identify opportunities for improving workflows."],
            "LB":["Managed requirements for financial data products and enterprise API integrations with technical teams.",
                  "Coordinated data pipeline improvements with engineers to support enterprise data delivery and reliability."]}
    roles={}
    for role,bullets in titles.items():
        ids=[i for i,e in data["evidence"].items() if e["role"]==role]
        check(bool(ids),"Missing role evidence")
        roles[role]=[{"text":t,"evidence_ids":[ids[i%len(ids)]],"metric_ids":[]} for i,t in enumerate(bullets)]
    draft={"headline":"Product Manager | B2B SaaS","summary":"Product Manager with experience owning digital products across business software, machine learning and financial data. Combines product discovery and roadmap ownership with technical delivery, stakeholder collaboration and enterprise customer engagement to deliver relevant software capabilities.",
           "summary_evidence_ids":[roles[x][0]["evidence_ids"][0] for x in u.ROLES],"roles":roles,"skills":list(data["skills"])[:12],"gaps":[]}
    check(not u.errors(draft,data,p.be),"Valid fixture rejected: "+str(u.errors(draft,data,p.be)))
    altered=copy.deepcopy(draft);altered["roles"]["AG"][0]["text"]="Increased revenue by 999% while managing product planning and delivery across digital software products."
    check(any("numerical" in x for x in u.errors(altered,data,p.be)),"Unsupported number accepted")
    dropped=u.drop_bad_bullets(altered,data,p.be)
    check(dropped is not None and len(dropped["roles"]["AG"])==3,"Single invalid bullet not recoverable")
    bad=copy.deepcopy(draft);bad["roles"]["AG"][0]["evidence_ids"]=draft["roles"]["AN"][0]["evidence_ids"]
    check(any("cross-role evidence" in x for x in u.errors(bad,data,p.be)),"Cross-role evidence accepted")
    check(u.metric_numbers("Used Spark 3.3.x for data processing.",p.be,"Used Spark 3.3.x.")==[],"Supported technical version rejected")
    check(bool(u.metric_numbers("Used Spark 3.3.x for data processing.",p.be,"Used Spark.")),"Unsupported technical version accepted")
    check(bool(u.metric_numbers("Reduced costs by 3.3%.",p.be,"Spark 3.3.x")),"Percentage incorrectly exempted")
    check(u.metric_tokens({"value":"1-2 weeks to 3-4 days","unit":"duration"},p.be)==p.be.numeric("1-2 weeks to 3-4 days"),"Multi-value duration metric")
    check(u.metric_tokens({"value":"8.5% to 13.2%","unit":"conversion rate"},p.be)==p.be.numeric("8.5% to 13.2%"),"Multi-value rate metric")
    check(data["immutable_profile"]["education"]==kb.profile["education"],"Education missing from audit context")
    check(u.forbidden("RAG",p.be,"RAG",[],data["evidence"]),"Uncited RAG allowed")
    if "F-AG-24" in data["evidence"]:
        check(not u.forbidden("RAG",p.be,"RAG",["F-AG-24"],data["evidence"]),"Explicit scoped RAG blocked")
    patch={"section":"LB","index":0,"original":draft["roles"]["LB"][0]["text"],"replacement":"Managed product requirements for credit data products and enterprise API integrations with technical teams.","evidence_ids":draft["roles"]["LB"][0]["evidence_ids"],"metric_ids":[],"reason":"fixture"}
    changed=u.apply_patches(draft,[patch])
    check(changed["roles"]["AG"]==draft["roles"]["AG"] and changed["roles"]["AN"]==draft["roles"]["AN"] and changed["roles"]["LB"][1:]==draft["roles"]["LB"][1:],"Repair altered unrelated content")
    contract=u.chat_contract(kb,root,job,p.be)
    check(contract["context"]==data and contract["instructions"]==u.PROMPT and contract["output_schema"]==u.SCHEMA,"Chat/API inputs differ")
    for field in ("phone","email","linkedin"):
        value=kb.profile["personal_information"].get(field)
        check(not value or str(value) not in u.compact(contract),"Contact information leaked")
    work=Path(tempfile.mkdtemp(prefix="v13_fake_"))
    store=p.ac.LocalStore(work/"cache")
    pipe=p.Pipeline(kb,root,None,store,None,work/"output",project)
    calls=[]
    def fake(model,prompt,body,cap,name,schema):
        calls.append(name)
        return copy.deepcopy(draft)
    pipe.response=fake
    got=u.draft(pipe,p,job,data)
    check(got==draft and len(calls)==2,"Expected exactly two principal calls")
    check(u.draft(pipe,p,job,data)==draft and len(calls)==2,"Completed stages not reused")
    check(u.draft(pipe,p,job,data,imported=draft)==draft and len(calls)==2,"Chat import rewrote content or called API")
    # Real template + font + PDF text check, still no API.
    legacy_credential=p.po.CREDENTIAL
    result=u.render(pipe,p,job,draft,data)
    check(p.po.CREDENTIAL==legacy_credential,"Shared credential changed outside isolated render")
    check(result["status"]=="density_validated" and result["bullet_counts"]==[len(roles[r["id"]]) for r in data["employment"]],"Flexible allocation did not survive PDF")
    check(u.assemble(pipe,p,job,draft,data)["summary"]==draft["summary"]+" "+u.PROFILE_CREDENTIAL,"Assembler changed validated summary beyond fixed education credential")
    from fitz import open as open_pdf
    with open_pdf(result["pdf"]) as rendered:
        pdf_text=" ".join(" ".join(page.get_text().split()) for page in rendered)
    check(u.PROFILE_CREDENTIAL in pdf_text,"Safe credential not printed")
    check("Anabin H+ recognized" not in pdf_text,"Legacy ambiguous recognition wording still printed")
    check("Anabin H+ institution" in pdf_text,"Institution recognition missing from education")
    audit={"total":80,"unsupported_claims":[],"omitted_confirmed_evidence":["fixture"],"weak_bullets":[],"recruiter":24,"hiring_manager":32,"ats_writing":24}
    check(u.editorial_eligible(audit),"Actionable editorial issue ignored")
    check(not u.editorial_eligible({**audit,"omitted_confirmed_evidence":[]}),"Genuine gaps alone trigger paid editing")
    check(not u.editorial_eligible({**audit,"unsupported_claims":["fixture"]}),"Editorial pass bypasses factual repair")
    better={**audit,"total":82,"hiring_manager":34}
    check(u.editorial_better(audit,better),"Improved factual draft rejected")
    check(not u.editorial_better(audit,{**better,"unsupported_claims":["fixture"]}),"Unsupported improvement accepted")
    check(not u.editorial_better(audit,{**better,"recruiter":23}),"Weaker scan accepted")
    # Verify the exact production writer, not only the experiment entrypoint.
    from deployment.v12 import method_c, planned_benchmark
    check(method_c.FLEX_PROMPT==planned_benchmark.FLEX_PROMPT,"Method C prompt changed from benchmark")
    planned_benchmark.count_regressions(p.be)
    cwork=work/"method_c";cwork.mkdir()
    cp=p.Pipeline(kb,root,None,p.ac.LocalStore(work/"method_c_cache"),None,cwork,project)
    stages=[]
    review={"recruiter":24,"hiring_manager":32,"ats_writing":24,"verdict":"Shortlist",
            "top_fixes":["Fixture"],"must_haves_missing":[],"weak_bullets":[]}
    def fake_c(model,prompt,body,cap,name,schema):
        stages.append(name)
        if name=="v13_flex_capability_draft_v1":
            check(prompt==method_c.FLEX_PROMPT and cap==5200 and model==p.WRITE,"Wrong production writer")
            return copy.deepcopy(draft)
        if name=="v13_final_pdf_audit":
            return {**review,"unsupported_claims":[],"omitted_confirmed_evidence":[]}
        if name=="v13_prompt_ab_production_review":
            check(model==p.MATCH,"Wrong scoring model")
            return copy.deepcopy(review)
        raise AssertionError("Unexpected paid stage "+name)
    cp.response=fake_c
    result_c=method_c.generate(cp,p,job)
    check(result_c.get("factual_audit_passed") is True and result_c["pages"]==1,"Method C publication gate")
    check(stages==["v13_flex_capability_draft_v1","v13_final_pdf_audit","v13_prompt_ab_production_review"],"Expected one writer, one factual audit, one score")
    check(cp.quality["first"]["total"]==80 and not cp.quality["factual_audit"]["first"]["unsupported_claims"],"Separate score and audit")
    check(u.read(cwork/"final"/"evidence_audit.json")["semantic_accuracy_validated"] is True,"Audit provenance missing")
    check(u.metric_numbers==method_c._BASE_METRIC_NUMBERS and u.errors==method_c._BASE_ERRORS,"Scoped validation leaked")
    # Method E production integration: actual renderer, fake transport.
    from deployment.v12 import method_e
    from unittest.mock import patch
    ew=work/"method_e";ew.mkdir()
    ep=p.Pipeline(kb,root,None,p.ac.LocalStore(work/"method_e_cache"),None,ew,project)
    criterion={"id":"M1","classification":"mandatory","jd_text":"Own the product roadmap","requirement":"Roadmap ownership","expected_evidence":"Experience bullet","hard_keywords":["roadmap"],"soft_keywords":[],"other_keywords":[],"synonyms":["product planning"]}
    checklist={"requirements":[criterion]}
    # The Mytheresa-style diagnostic distinguishes hard/soft skill coverage,
    # contextual proof, exact JD terms, and unconfirmed tools.
    kd={"job":{"Job description":"SQL, Databricks, stakeholder management and data validation."},
        "skills":{"SQL":"technical","Stakeholder Management":"leadership"},
        "evidence":{"E1":{"text":"Validated data and coordinated stakeholders.","facts":[]}}}
    kc={**criterion,"hard_keywords":["SQL","Databricks","data validation","not in JD"],"soft_keywords":["stakeholder management"]}
    kt=method_e.jd_terms([kc],kd)
    km=[{"id":x["id"],"status":"unconfirmed" if x["term"]=="Databricks" else "supported",
         "evidence_ids":["E1"] if x["term"].lower()=="data validation" else [],
         "approved_skills":[s for s in kd["skills"] if s.casefold()==x["term"].casefold()],
         "reason":"fixture"} for x in kt]
    method_e.validate_mapping(km,kt,kd)
    kbefore=method_e.coverage_report(kt,km,"PROFILE\nData PM\nSKILLS\nSQL, Stakeholder Management")
    kafter=method_e.coverage_report(kt,km,"PROFILE\nStakeholder management through data validation.\nSKILLS\nSQL")
    check(kbefore["categories"]["hard"]["supported_pct"]==50 and kbefore["categories"]["soft"]["supported_pct"]==0,"Hard/soft coverage conflated")
    check(kafter["categories"]["hard"]["supported_pct"]==100 and kafter["categories"]["soft"]["supported_pct"]==100,"Coverage improvement missing")
    check(kbefore["unconfirmed"]==["Databricks"] and len(kt)==4,"Unknown term accepted or unsupported tool treated as supported")
    check(kbefore["categories"]["soft"]["supported_literal_pct"]==100 and kbefore["categories"]["soft"]["supported_pct"]==0,"Soft lexical and contextual coverage conflated")
    check(kafter["local_ats_score"]>kbefore["local_ats_score"],"Deterministic lexical score did not improve")
    check(method_e.role_jd("luxury luxury\nWhat You Will Do\nSQL\nWhat We Offer\nbenefits")=="What You Will Do\nSQL","Company and benefits leaked into keyword weighting")
    check(method_e.term_count("SQL queries, SQL queries; NoSQL queries","SQL queries")==2,"Exact frequency boundaries failed")
    # Compact role payload must include the complete scoped source and metric,
    # never the unrelated career context or private contact fields.
    rd={"job":{"Title":"Data Product Manager"},"evidence":{"E":{"role":"LB","text":"Used SQL to validate data","facts":[],"limits":["No ELT"]},"X":{"role":"AG","text":"Unrelated","facts":[]}},"metrics":{}}
    rb={"roles":{"LB":[{"text":"Used SQL to validate data and supported engineering delivery.","evidence_ids":["E"],"metric_ids":[]}]}}
    missing=[{"term":"data validation","category":"hard","weight":3,"evidence_ids":["E"],"reason":"confirmed","jd_count":1}]
    payload=method_e.role_patch_payload(rb,rd,missing,"LB")
    check(set(payload["evidence"])=={"E"} and payload["evidence"]["E"]["limits"]==["No ELT"] and len(u.compact(payload).encode())<=method_e.MAX_PATCH_BYTES,"Compact revision lost scope or leaked unrelated records")
    head=method_e.coverage_report(kt,km,"Data Product Manager\nPROFILE\nData PM\nSKILLS\nSQL","Data Product Manager")
    check(head["headline_aligned"] is True and head["standard_skills_heading"],"Headline/heading audit failed")
    head2=method_e.coverage_report(kt,km,"Product Manager\nPROFILE\nData Product Manager\nSKILLS\nSQL","Data Product Manager")
    check(head2["headline_aligned"] is False,"Profile term incorrectly counted as target headline")
    score0={"recruiter":24,"hiring_manager":32,"ats_writing":24,"total":80}
    check(method_e.revision_better(kbefore,kafter,score0,score0),"Better evidence-backed coverage rejected")
    check(not method_e.revision_better(kafter,kbefore,score0,{**score0,"total":99}),"Supported coverage regression accepted")
    check(not method_e.revision_better(kbefore,kafter,score0,{**score0,"ats_writing":23}),"Weaker writing accepted")
    check(method_e.validate_requirements([criterion],job["Job description"])==[criterion],"Anchored criterion rejected")
    for invalid in [[],[criterion,criterion],[{**criterion,"jd_text":"invented must-have"}],[{**criterion,"classification":"invented"}]]:
        try:method_e.validate_requirements(invalid,job["Job description"])
        except ValueError:pass
        else:raise AssertionError("Invalid screening checklist accepted")
    es=[]
    def fake_e(model,prompt,body,cap,name,schema):
        es.append(name)
        if name=="v13_method_e_requirements_v2":
            check(model==p.MATCH and prompt==method_e.REQUIREMENTS_PROMPT,"Wrong extractor")
            check(json.loads(body)=={"job_description":job["Job description"]},"Extractor context not isolated")
            return copy.deepcopy(checklist)
        if name=="v13_method_e_keyword_mapping_v1":
            payload=json.loads(body)
            return {"mapping":[{"id":x["id"],"status":"unconfirmed","evidence_ids":[],"approved_skills":[],"reason":"fixture"} for x in payload["terms"]]}
        if name=="v13_method_e_ats_first_draft_v1":
            check(model==p.WRITE and prompt==method_e.WRITER,"Wrong Method E writer")
            check(json.loads(body)["screening_requirements"]==[criterion],"Missing checklist")
            return copy.deepcopy(draft)
        if name=="v13_final_pdf_audit":
            return {**review,"unsupported_claims":[],"omitted_confirmed_evidence":[]}
        if name=="v13_prompt_ab_production_review":
            check(model==p.MATCH,"Wrong scoring model")
            return copy.deepcopy(review)
        raise AssertionError("Unexpected Method E stage "+name)
    ep.response=fake_e
    # Owner preferences: fill approved skills and use the exact career duration.
    enriched=method_e.fill_skills(method_e.prepare_content(draft,data),data)
    check(method_e.experience_phrase({"years_of_experience":5})=="5+ years of experience","Stored lower bound not normalized")
    check("5+ years of experience" in enriched["summary"],"Owner-confirmed experience duration omitted")
    plain=copy.deepcopy(enriched);plain["summary"]=plain["summary"].replace("5+ years of experience","5 years of experience")
    check(method_e.ensure_summary(plain,data)==enriched,"Plain duration not corrected")
    conflict=copy.deepcopy(enriched);conflict["summary"]=conflict["summary"].replace("5+ years","8 years")
    check(method_e.ensure_summary(conflict,data)==conflict,"Unsupported duration hidden")
    check(enriched["skills"][:len(draft["skills"])]==draft["skills"],"Tailored skills were displaced")
    check(len(enriched["skills"])==min(method_e.SKILL_TARGET,len(data["skills"])),"Approved skill backfill")
    check(set(enriched["skills"])<=set(data["skills"]),"Unapproved fallback skill")
    # Full-list reservation must displace generic entries, never a requested
    # approved tool, even when the writer already supplied 40 skills.
    fake={"skills":{**{f"Generic{i}":"Product & Delivery" for i in range(44)},"Jira":"Tools","Confluence":"Tools"},"job":{"Job description":"Jira and Confluence"},"method_e_protected_skills":["Jira","Confluence"]}
    full={"skills":[f"Generic{i}" for i in range(40)]}
    reserved=method_e.fill_skills(full,fake,40)["skills"]
    check(len(reserved)==40 and {"Jira","Confluence"}<=set(reserved),"Protected tools displaced from full section")
    expanded_data={**data,"method_e_skill_limit":method_e.SKILL_MAX}
    check(not method_e.method_c.validated_errors(enriched,expanded_data,p.be),"Enriched content invalid")
    check(bool(method_e.method_c.validated_errors(enriched,data,p.be)) or len(enriched["skills"])<=18,"Legacy skill cap changed")
    for family in method_e.FAMILY_PRIORITY:
        available=[s for s,c in data["skills"].items() if method_e.skill_family(c)==family]
        if available:check(any(s in enriched["skills"] for s in available),"Missing approved skill category "+family)
    er=method_e.generate(ep,p,job)
    check(er["pages"]==1 and er.get("factual_audit_passed") is True,"Method E clearance")
    check(es==["v13_method_e_requirements_v2","v13_method_e_keyword_mapping_v1","v13_method_e_ats_first_draft_v1","v13_final_pdf_audit","v13_prompt_ab_production_review"],"Method E call contract")
    ev=u.read(ew/"final"/"evidence_audit.json")
    check(ev["content_quality"]["skills"]==er["skills"] and er["skills"]<=method_e.SKILL_MAX,"Skill quality audit mismatch")
    check(er["skills"]>18 or len(data["skills"])<=18,"Actual PDF still has sparse skills")
    check("bottom_margin_pt" in ev["content_quality"],"Missing measured bottom margin")
    with open_pdf(er["pdf"]) as rendered:
        final_text=" ".join(" ".join(page.get_text().split()) for page in rendered)
    check("5+ years of experience" in final_text,"Exact owner-confirmed experience missing in actual PDF")
    check("CORE SKILLS" not in final_text.upper() and "SKILLS" in final_text.upper(),"Standard ATS heading missing")
    # The compatibility adapter changes exactly the intended heading literal,
    # leaves other required text untouched and restores the legacy functions.
    def legacy_heading_fixture(text):
        return all(s in text for s in ("Core Skills","Education","SQL"))
    heading_fixture=u.standard_heading_validator(legacy_heading_fixture,required=True)
    check(heading_fixture("Skills Education SQL"),"New heading rejected")
    check(not heading_fixture("Skills Education"),"Unrelated required field check weakened")
    check(legacy_heading_fixture("Core Skills Education SQL"),"Legacy validator mutated")
    check(p.rb.inspect_pdf.__name__=="inspect_pdf" and p.po.pdf_parity.__name__=="pdf_parity","Validator restoration failed")
    check("keyword_coverage" in ev and (ew/"final"/"keyword_coverage.json").exists(),"Keyword diagnostics missing")
    check("local_ats_score" in ev["keyword_coverage"],"Deterministic ATS report missing")
    # Validate that the renderer supports a conservative exact skill alias
    # without editing the immutable profile or weakening text parity.
    if "SQL" in data["skills"] and "SQL Queries" not in data["skills"]:
        ad=copy.deepcopy(data);ad["method_e_skill_limit"]=44;ad["method_e_standard_heading"]=True
        ad["skills"]["SQL Queries"]=data["skills"]["SQL"]
        ad["method_e_aliases"]={"SQL Queries":{"anchor":"SQL","category":data["skills"]["SQL"],"evidence_ids":[roles["LB"][0]["evidence_ids"][0]]}}
        ar=copy.deepcopy(draft);ar["skills"].append("SQL Queries")
        with method_c.validated_contract(),method_e.owner_render_contract():
            alias_result=u.render(pipe,p,job,ar,ad)
        check("SQL Queries" in method_c.pdf_text(alias_result,kb.profile),"Alias not rendered")
        check("SQL Queries" not in data["skills"],"Immutable profile mutated")
    check(ev["writer_version"]==method_e.VERSION and ev["semantic_accuracy_validated"] and not ev["automatic_application_allowed"],"Method E provenance")
    check(method_e.generate(ep,p,job)["factual_audit_passed"] and len(es)==5,"Method E cache reuse")
    check(u.metric_numbers==method_c._BASE_METRIC_NUMBERS and u.errors==method_c._BASE_ERRORS,"Method E validation leaked")
    mock_mapping=[{"id":x["id"],"status":"unconfirmed","evidence_ids":[],"approved_skills":[],"reason":"fixture"} for x in method_e.jd_terms([criterion],data)]
    check(ev["keyword_coverage"]["local_ats_score"] is None and ev["keyword_coverage"]["optimization_status"]=="insufficient_keyword_evidence","Empty supported map falsely scored")
    with patch.object(method_e,"checklist",return_value=[criterion]),patch.object(method_e,"map_keywords",return_value=mock_mapping),patch.object(u,"cached_response",return_value=altered),patch.object(u,"render",side_effect=AssertionError("Invalid Method E draft rendered")):
        try:method_e.generate(ep,p,job)
        except ValueError:pass
        else:raise AssertionError("Unsupported Method E draft accepted")
    with patch.object(method_e,"checklist",return_value=[criterion]),patch.object(method_e,"map_keywords",return_value=mock_mapping),patch.object(u,"cached_response",return_value=draft),patch.object(u,"audit_pdf",return_value={**review,"unsupported_claims":["fixture"]}),patch.object(u,"repair_after_audit",side_effect=ValueError("Unresolved claim")),patch.object(method_c,"score",side_effect=AssertionError("Uncleared Method E draft scored")):
        try:method_e.generate(ep,p,job)
        except ValueError:pass
        else:raise AssertionError("Method E bypassed audit")
    with patch.object(method_e,"checklist",return_value=[criterion]),patch.object(method_e,"map_keywords",return_value=[]),patch.object(u,"render",side_effect=AssertionError("Incomplete map reached render")):
        try:method_e.generate(ep,p,job)
        except ValueError as exc:check("Incomplete keyword mapping" in str(exc),"Wrong incomplete mapping error")
        else:raise AssertionError("Incomplete keyword map accepted")
    print("Method E offline integration passed: complete keyword mapping, deterministic coverage, real one-page PDF, cache reuse, strict factual and numeric rejection",flush=True)
    # Reject an unsupported draft before the audit or scoring; never publish it.
    from unittest.mock import patch
    with patch.object(u,"cached_response",return_value=altered), patch.object(u,"audit_pdf",side_effect=AssertionError("Invalid draft audited")):
        try:method_c.generate(cp,p,job)
        except ValueError:pass
        else:raise AssertionError("Method C accepted unsupported metric")
    # Factual failure after render must not reach scoring even when repair fails.
    with patch.object(u,"cached_response",return_value=draft), patch.object(u,"audit_pdf",return_value={**review,"unsupported_claims":["fixture"]}), patch.object(u,"repair_after_audit",side_effect=ValueError("Unresolved claim")), patch.object(method_c,"score",side_effect=AssertionError("Flagged resume scored for publication")):
        try:method_c.generate(cp,p,job)
        except ValueError:pass
        else:raise AssertionError("Method C accepted factual failure")
    # Explicitly bounded recovery: one invalid bullet may be removed; a
    # remaining invalid number or too few bullets must still fail closed.
    with method_c.validated_contract():
        issues=u.errors(altered,data,p.be)
        recovered=method_c.recover_structure(altered,data,p.be,issues)
        check(recovered is not None and len(recovered["roles"]["AG"])==3 and not u.errors(recovered,data,p.be),"Recovery should remove only the invalid fixture bullet")
        check(recovered["roles"]["AN"]==draft["roles"]["AN"] and recovered["roles"]["LB"]==draft["roles"]["LB"],"Structural recovery altered valid roles")
        check(method_c.recover_structure(altered,data,p.be,issues+["Summary length/format"]) is None,"Non-bullet error bypassed")
        check(method_c.recover_structure(altered,data,p.be,issues+["AN1: unsupported or missing numerical metric"]) is None,"Multiple invalid bullets bypassed")
    # Exercise actual final recovery, real rendering and a simulated independent
    # fresh audit. A remaining flag, no-op patch or invalid numeric claim fails.
    from unittest.mock import patch
    prior={**review,"unsupported_claims":["fixture unsupported scope"],"omitted_confirmed_evidence":[]}
    clear={**review,"unsupported_claims":[],"omitted_confirmed_evidence":[]}
    prior["total"]=80;clear["total"]=80
    recovery_patch={"section":"LB","index":0,"original":draft["roles"]["LB"][0]["text"],
        "replacement":"Coordinated requirements for financial data products and enterprise API integrations with technical teams.",
        "evidence_ids":draft["roles"]["LB"][0]["evidence_ids"],"metric_ids":[],"reason":"Narrow fixture scope"}
    def prepare_recovery():
        u.write(cp.work/"semantic_repair.json",{"content":draft})
        cp.quality={"first":prior,"revised":prior,"chosen":"revised"}
    prepare_recovery()
    with method_c.validated_contract(), patch.object(u,"cached_response",return_value={"patches":[recovery_patch]}), patch.object(u,"audit_pdf",return_value=clear):
        repaired,verified=method_c.recover_factual(cp,p,job,data)
        check(repaired["status"]=="density_validated" and not verified["unsupported_claims"],"Final recovery failed safe fixture")
    prepare_recovery()
    with method_c.validated_contract(), patch.object(u,"cached_response",return_value={"patches":[recovery_patch]}), patch.object(u,"audit_pdf",return_value=prior):
        try:method_c.recover_factual(cp,p,job,data)
        except ValueError:pass
        else:raise AssertionError("Final recovery accepted unsupported claim")
    prepare_recovery()
    with method_c.validated_contract(), patch.object(u,"cached_response",return_value={"patches":[{**recovery_patch,"replacement":recovery_patch["original"]}]}):
        try:method_c.recover_factual(cp,p,job,data)
        except ValueError:pass
        else:raise AssertionError("No-op final recovery accepted")
    # Summary recovery: exactly the flagged fields can be corrected; unrelated
    # bullets, no-op repairs and unsupported residual numbers are rejected.
    numeric=copy.deepcopy(draft)
    numeric["summary"]=draft["summary"].removesuffix(".")+" with 999% growth."
    with method_c.validated_contract():
        errs=u.errors(numeric,data,p.be)
        check(errs==["Unsupported summary/headline number"],"Unexpected numeric summary fixture "+str(errs))
        summary_patch={"section":"summary","index":0,"original":numeric["summary"],
            "replacement":draft["summary"],"evidence_ids":draft["summary_evidence_ids"],"metric_ids":[],"reason":"Remove unsupported numeric claim"}
        with patch.object(u,"cached_response",return_value={"patches":[summary_patch]}):
            check(method_c.recover_numeric(cp,p,job,data,numeric,errs)==draft,"Summary repair changed unrelated content")
        for invalid in [recovery_patch,{**summary_patch,"replacement":numeric["summary"]},
                        {**summary_patch,"replacement":draft["summary"].removesuffix(".")+" with 998% growth."}]:
            with patch.object(u,"cached_response",return_value={"patches":[invalid]}):
                try:method_c.recover_numeric(cp,p,job,data,numeric,errs)
                except ValueError:pass
                else:raise AssertionError("Invalid numeric patch accepted")
        # A two-bullet role cannot lose a bullet; patch the exact invalid one instead.
        two=copy.deepcopy(draft)
        two["roles"]["LB"][0]["text"]="Increased revenue by 999% while managing requirements for financial data products."
        errs=u.errors(two,data,p.be)
        check(method_c.numeric_targets(errs)=={("LB",0)},"Unexpected bullet targets "+str(errs))
        check(method_c.recover_structure(two,data,p.be,errs) is None,"Minimum role count bypassed")
        fix={**recovery_patch,"original":two["roles"]["LB"][0]["text"],"replacement":draft["roles"]["LB"][0]["text"]}
        with patch.object(u,"cached_response",return_value={"patches":[fix]}):
            check(method_c.recover_numeric(cp,p,job,data,two,errs)==draft,"Bullet repair changed unrelated content")
        check(not method_c.numeric_targets(errs+["Summary length/format"]),"Mixed structural errors accepted")
    print("Method C bounded recovery tests passed; invalid metrics and unresolved factual claims remain blocked.",flush=True)
    print("Method C production preflight passed: exact benchmark prompt, real PDF, one writer, separate factual and quality reviews, fail-closed checks.",flush=True)
    print("V13 offline checks passed: same chat/API context, 2-call writer, caching, targeted drop, metric/version and role guards, zero-call import, actual PDF rendering.",flush=True)
    print("Knowledge",kb.version[:12],"evidence groups",len(data["evidence"]),"metrics",len(data["metrics"]),"context bytes",len(u.compact(data).encode()),flush=True)
    print("PDF contract:",json.dumps({k:result[k] for k in ("bullet_counts","skills","pages","minimum_font_pt","bottom_margin_pt")}),flush=True)
    return True

def live(kb,root,project,jid=None,dest=None):
    # No Sheet writes or resume publication. Use the same serial ledger and
    # existing hard daily/monthly caps; never bypass monetary admission.
    from gspread.http_client import HTTPClient
    original=HTTPClient.request
    def read_only(self,method,endpoint,*a,**kw):
        if str(method).upper()!="GET":raise PermissionError("V13 shadow test Sheets read only")
        return original(self,method,endpoint,*a,**kw)
    HTTPClient.request=read_only
    from sheets_sync import connect
    ss=connect()
    (_,jobs),_,_,_=screen.snapshot(ss)
    batch=jid is not None
    jid=jid or os.environ["V13_TEST_JOB"]
    job=p.validate_job(jobs[jid][1])
    check(screen.language(job["Job description"])=="English" and not screen.mandatory_german(job["Job description"]),"Language gate")
    store=p.private_store(project)
    # Owner-authorized temporary shadow-only allowance. The shared ledger and
    # monthly cap remain unchanged; production never reads this config.
    cfg=u.read(project/"deployment/v12/V13_TEST.json")
    day=datetime.now(timezone.utc).date().isoformat()
    daily=cfg.get("shadow_daily_usd",1.5) if cfg.get("shadow_budget_date_utc")==day else 1.5
    check(type(daily) in (int,float) and 1.5<=daily<=3.0,"Invalid shadow-only allowance")
    client=r.ac.make_client(store,daily_usd=daily,monthly_usd=35,rpm=30,max_requests=5,namespace="v11")
    print("Shadow daily cap:",daily,"USD; UTC day:",day,flush=True)
    before=client.summary()
    work=Path(tempfile.mkdtemp(prefix="v13_shadow_",dir=root))
    pipe=p.Pipeline(kb,root,None,store,client,work,project)
    report={"job_id":jid,"company":job["Company"],"title":job["Title"]}
    dest=Path(dest or os.environ["V13_OUT"]);dest.mkdir(parents=True,exist_ok=True)
    u.write(dest/"chat_contract.json",u.chat_contract(kb,root,job,p.be))
    try:
        if os.environ.get("V13_REPLAY"):
            # Replay the exact original module against the persistent completed-response
            # cache. Refuse all provider requests until the old draft is recovered.
            import importlib.util
            spec=importlib.util.spec_from_file_location("v13_previous",Path(os.environ["RUNNER_TEMP"])/"v13_previous.py")
            old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
            response=pipe.response
            def cache_only(*args,**kwargs):raise ValueError("Original response not in cache; no duplicate paid call")
            pipe.response=cache_only
            old_error=None
            try:
                old.generate(pipe,p,job)
            except ValueError as exc:
                old_error=str(exc)
            finally:pipe.response=response
            source=work/"final"
            first=dest/"replayed_original";first.mkdir(exist_ok=True)
            for name in ("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json","quality.json"):
                if (source/name).is_file():(first/name).write_bytes((source/name).read_bytes())
            check((source/"evidence_audit.json").is_file(),"Replay could not recover previous document: "+str(old_error))
            raw=u.read(source/"evidence_audit.json")["content"]
            data=u.context(kb,root,job,p.be)
            check(not u.errors(raw,data,p.be),"Recovered content requires structural correction: "+str(u.errors(raw,data,p.be))[:180])
            result=u.render(pipe,p,job,raw,data)
            if (first/"quality.json").is_file():
                pipe.quality=u.read(first/"quality.json")
                audit=pipe.quality["first"]
                print("Recovered original audit from completed response cache.",flush=True)
            else:
                print("Original audit cache unavailable; auditing recovered PDF once.",flush=True)
                audit=u.audit_pdf(pipe,p,job,result,data)
            # Recover the RC2 review from cache too, so both known sets of
            # concerns can be corrected together without a new draft.
            if os.environ.get("V13_REPLAY_SECOND"):
                spec2=importlib.util.spec_from_file_location("v13_previous_second",Path(os.environ["RUNNER_TEMP"])/"v13_previous_second.py")
                old2=importlib.util.module_from_spec(spec2);spec2.loader.exec_module(old2)
                second=dest/"replayed_second";second.mkdir(exist_ok=True)
                previous_quality=copy.deepcopy(pipe.quality)
                pipe.response=cache_only
                try:
                    data2=old2.context(kb,root,job,p.be)
                    old2.repair_after_audit(pipe,p,job,data2,raw,result,audit)
                except (ValueError,TypeError,KeyError) as exc:
                    print("Prior RC2 replay ended:",type(exc).__name__,flush=True)
                finally:
                    pipe.response=response
                    for name in ("Tailored_Resume.pdf","tailored_resume.json","evidence_audit.json","quality.json"):
                        if (source/name).is_file():(second/name).write_bytes((source/name).read_bytes())
                    if (second/"quality.json").is_file():
                        old_review=u.read(second/"quality.json")
                        if old_review.get("revised"):
                            audit=copy.deepcopy(audit)
                            audit["unsupported_claims"]=list(dict.fromkeys(audit["unsupported_claims"]+old_review["revised"]["unsupported_claims"]))
                            print("Recovered RC2 factual findings.",flush=True)
                    pipe.quality=previous_quality
                    result=u.render(pipe,p,job,raw,data)
            u.write(dest/"replayed_review.json",audit)
            if os.environ.get("V13_REPLAY_THIRD"):
                spec3=importlib.util.spec_from_file_location("v13_previous_third",Path(os.environ["RUNNER_TEMP"])/"v13_previous_third.py")
                old3=importlib.util.module_from_spec(spec3);spec3.loader.exec_module(old3)
                # Reuse the exact completed RC3 patch response, not a new edit.
                pipe.response=cache_only
                try:
                    data3=old3.context(kb,root,job,p.be)
                    patches=old3.cached_response(pipe,p,"v13_semantic_patch",job,data3,old3.SEMANTIC_REPAIR_PROMPT,
                        {"context":data3,"previous_draft":raw,"unsupported_claims":audit["unsupported_claims"]},
                        cap=1800,schema=old3.PATCH_SCHEMA)["patches"]
                finally:pipe.response=response
                fixed=u.apply_patches(raw,patches)
                u.write(work/"semantic_repair.json",{"patches":patches,"content":fixed})
                check(not u.errors(fixed,data,p.be),"Cached repair invalid: "+str(u.errors(fixed,data,p.be))[:300])
                result=u.render(pipe,p,job,fixed,data)
                print("Recovered RC3 patch; all existing writing reused.",flush=True)
                final=u.audit_pdf(pipe,p,job,result,data)
                if final["unsupported_claims"]:
                    # Stop after the fresh factual audit. Preserve the exact result
                    # for human comparison instead of paying repeatedly for edits.
                    raise ValueError("Final audit concerns remain; see retained quality.json")
            elif audit["unsupported_claims"]:
                result=u.repair_after_audit(pipe,p,job,data,raw,result,audit)
        else:
            result=u.generate(pipe,p,job)
        report.update(status=result["status"],bullet_counts=result["bullet_counts"],skills=result["skills"],quality=pipe.quality)
    except r.ac.Deferred as exc:
        report.update(status="budget_deferred",reason=type(exc).__name__+": "+str(exc)[:160])
    except (ValueError,TypeError,KeyError) as exc:
        report.update(status="review_required",reason=type(exc).__name__+": "+str(exc)[:160])
    finally:
        for folder in ("final","review_initial","editorial_initial","editorial_revised"):
            if (work/folder).is_dir():
                target=dest/folder;target.mkdir(exist_ok=True)
                for src in (work/folder).iterdir():
                    if src.is_file():(target/src.name).write_bytes(src.read_bytes())
        for name in ("initial_content.json","semantic_repair.json","editorial_candidate.json"):
            if (work/name).is_file():(dest/name).write_bytes((work/name).read_bytes())
        if getattr(pipe,"quality",None):report["quality"]=pipe.quality
    after=client.summary()
    report.update(requests=client.calls,usd_delta=round(after["month_usd"]-before["month_usd"],6))
    # Do not log resume text, facts, contact details or reviewer free-text.
    print("V13 shadow report:",json.dumps({k:v for k,v in report.items() if k not in ("quality","reason")}),flush=True)
    if report.get("quality"):
        q=report["quality"]
        chosen=q["revised"] if q.get("chosen")=="revised" and q.get("revised") else q["first"]
        print("Final PDF review score:",chosen["total"],"flagged claims:",len(chosen["unsupported_claims"]),flush=True)
    u.write(dest/"report.json",report)
    if not batch and report["status"]!="density_validated":raise SystemExit("V13 real-model test did not complete; no production activation")
    return report

def main():
    project=Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root=Path(os.environ["RUNNER_TEMP"])/"v11-private"/"knowledge"
    kb=Knowledge(root)
    offline(kb,root,project)
    config=u.read(project/"deployment/v12/V13_TEST.json")
    ids=config.get("job_ids",[])
    if config.get("experiment")=="explicit_plan_ab":
        from deployment.v12 import planned_benchmark
        planned_benchmark.run(kb,root,project,config)
        return
    if ids:
        check(not os.environ.get("V13_REPLAY"),"Batch cannot replay a single cached vacancy")
        check(isinstance(ids,list) and 2<=len(ids)<=4 and len(set(ids))==len(ids) and all(isinstance(j,str) and j.isalnum() for j in ids),"Invalid bounded cohort")
        base=Path(os.environ["V13_OUT"]);base.mkdir(parents=True,exist_ok=True)
        reports=[]
        for jid in ids:
            try:report=live(kb,root,project,jid,base/jid)
            except (ValueError,TypeError,KeyError,AssertionError) as exc:
                report={"job_id":jid,"status":"review_required","reason":type(exc).__name__}
            reports.append(report)
            u.write(base/"batch_report.json",reports)
            if report["status"]=="budget_deferred":break
        if len(reports)!=len(ids) or any(x["status"]!="density_validated" for x in reports):
            raise SystemExit("V13 cohort incomplete; no production activation")
    elif os.environ.get("V13_TEST_JOB"):live(kb,root,project)

if __name__=="__main__":main()
