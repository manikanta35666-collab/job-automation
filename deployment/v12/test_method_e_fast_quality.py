import unittest
from deployment.v12 import method_e_fast_quality as q

def family(cat):return cat
def source(evidence,ids):return " ".join(evidence[i]["text"] for i in ids)

class FastQuality(unittest.TestCase):
    def test_bookingkit_ai_specialty_and_branding(self):
        data={"job":{"Title":"AI Product Manager"},"evidence":{"E1":{"text":"Shipped AI agents."},"E2":{"text":"Managed B2B SaaS products."}}}
        criteria=[{"classification":"mandatory","jd_text":"Own AI agents in B2B SaaS"}]
        opts=q.headline_options(data,criteria,source)
        self.assertTrue(opts)
        plan=q.select_headline(opts,"ai+saas")
        self.assertEqual(plan["headline"],"AI Product Manager | AI Agents & B2B SaaS")
        self.assertNotIn("IIT",plan["headline"])
        raw={"headline":"Product Manager","summary_evidence_ids":["E2"],"roles":{}}
        revised=q.apply_headline(raw,plan)
        self.assertEqual(revised["summary_evidence_ids"],["E2","E1"])
        self.assertEqual(raw["headline"],"Product Manager")

    def test_navvis_mobile_specialty(self):
        d={"job":{"Title":"Product Manager - Mobile"},"evidence":{"M":{"text":"Managed mobile app delivery."},"S":{"text":"B2B SaaS products."}}}
        opts=q.headline_options(d,[{"classification":"preferred","jd_text":"B2B Mobile product"}],source)
        self.assertEqual(q.select_headline(opts,"saas+mobile")["headline"],"Product Manager | B2B SaaS & Mobile Products")

    def test_no_invented_domains_or_seniority(self):
        d={"job":{"Title":"Senior Product Owner - Dashboards"},"evidence":{"A":{"text":"Owned the roadmap and dashboards."}}}
        opts=q.headline_options(d,[{"classification":"mandatory","jd_text":"Build dashboards"}],source)
        out=q.select_headline(opts,"ownership+dashboards")
        self.assertEqual(out["headline"],"Product Manager | Product Ownership & Dashboards")
        self.assertNotIn("Senior",out["headline"])
        d["evidence"]={}
        self.assertEqual(q.select_headline(q.headline_options(d,[],source),"invented")["headline"],"Product Manager")

    def test_tool_or_generic_saas_alone_cannot_become_domain_headline(self):
        data={"job":{"Title":"Product Manager - Mobile Automation & B2B SaaS"},
              "evidence":{"E":{"text":"Used React Native and n8n; SaaS experience."}}}
        opts=q.headline_options(data,[],source)
        self.assertEqual(opts,[])
        self.assertEqual(q.select_headline(opts,"saas")["headline"],"Product Manager")

    def test_unknown_choice_falls_back_to_supported_option(self):
        d={"job":{"Title":"Product Manager - Automation"},"evidence":{"A":{"text":"Used n8n for workflow automation."}}}
        opts=q.headline_options(d,[],source)
        self.assertEqual(q.select_headline(opts,"fake")["headline"],"Product Manager | Workflow Automation")

    def test_full_list_balanced_tools_no_protected_loss(self):
        approved={**{f"P{i}":"product" for i in range(32)},**{f"T{i}":"technical" for i in range(8)},
                  "Jira":"tools","Figma":"tools","GitHub":"tools","Confluence":"tools",
                  "Product Analytics":"growth","KPIs":"growth","Funnel Analysis":"growth",
                  "Stakeholder Management":"leadership","Cross-functional Leadership":"leadership","Engineering Delivery Coordination":"leadership"}
        selected=[f"P{i}" for i in range(32)]+[f"T{i}" for i in range(8)]
        protected=selected[:20]
        result=q.balance_skills(selected,[],protected,approved,family,"Figma")
        self.assertEqual(len(result),40)
        self.assertTrue(set(protected)<=set(result))
        counts=q.family_counts(result,approved,family)
        self.assertGreaterEqual(counts["tools"],4)
        self.assertGreaterEqual(counts["growth"],3)
        self.assertGreaterEqual(counts["leadership"],3)
        self.assertEqual(len(set(result)),40)

    def test_all_protected_never_replaced(self):
        approved={f"P{i}":"product" for i in range(44)}|{"Jira":"tools"}
        required=list(approved)[:44]
        self.assertEqual(q.balance_skills(required,[],required,approved,family,"Jira"),required)

    def test_only_approved_generic_and_alias_exclusion(self):
        approved={"Python":"technical","REST APIs":"technical","REST API":"technical","Jira":"tools"}
        result=q.balance_skills(["REST APIs"],["Unapproved","Python"],["REST API"],approved,family,"Jira",excluded=["REST APIs"])
        self.assertEqual(set(result),{"REST API","Python","Jira"})

    def test_trim_optional_preserves_tools_when_possible(self):
        approved={"P":"product",**{f"T{i}":"technical" for i in range(7)},"Jira":"tools"}
        skills=list(approved)
        self.assertEqual(q.trim_optional(skills,["P"],approved,family),"T6")

    def test_short_qualifyze_patch_target_and_citation_guard(self):
        original={"roles":{"AG":[{"text":"Automated reporting workflows using n8n.","evidence_ids":["AG046","F-AG-28"],"metric_ids":[]}]}}
        targets=q.repair_targets(["AG1: length or format"],[{"section":"AG","index":0}])
        self.assertEqual(targets,[("AG",0)])
        patch={"section":"AG","index":0,"original":original["roles"]["AG"][0]["text"],
               "replacement":"Used n8n to automate reporting workflows as part of product operations.",
               "evidence_ids":["AG046","F-AG-28"],"metric_ids":[]}
        q.validate_format_patches(original,[patch],targets)
        bad=dict(patch,evidence_ids=["invented"])
        with self.assertRaises(ValueError):q.validate_format_patches(original,[bad],targets)
        self.assertEqual(q.repair_targets(["AG1: invalid or cross-role evidence"],[{"section":"AG","index":0}]),[])

    def test_format_does_not_invent_words_or_numbers(self):
        raw={"roles":{"AG":[{"text":"Cut   costs by 20%\nthrough verified automation","metric_ids":["M"],"evidence_ids":["E"]}]}}
        fixed=q.mechanical_format(raw)
        self.assertEqual(fixed["roles"]["AG"][0]["text"],"Cut costs by 20% through verified automation.")
        self.assertEqual(fixed["roles"]["AG"][0]["metric_ids"],["M"])
        self.assertIn("\n",raw["roles"]["AG"][0]["text"])

if __name__=="__main__":unittest.main()
