import unittest
from jd_extraction import extract
from benchmark_v1171 import select

class ExtractionTests(unittest.TestCase):
 def test_sections_and_offsets(self):
  p=extract("<h2>Requirements</h2><ul><li>5+ years in product management.</li><li>Own APIs.</li></ul><h2>Nice to have</h2><p>Python.</p><h2>Benefits</h2><p>Free German classes.</p>")
  r=p["requirements"]
  self.assertEqual([x["kind"] for x in r],["mandatory","mandatory","preferred"])
  for x in r:self.assertEqual(p["normalized_text"][x["start"]:x["end"]],x["quote"])
  self.assertEqual(r[0]["years"][0]["min"],5)
  self.assertIn("own",r[1]["action_hints"])
 def test_flat_legacy(self):
  p=extract("We build SaaS. REQUIREMENTS You have 6+ years in Product. Own billing. NICE TO HAVE: Python. BENEFITS: Lunch.")
  self.assertEqual(p["diagnostics"]["mandatory_count"],2)
  self.assertTrue(any(x["kind"]=="preferred" for x in p["requirements"]))
 def test_no_heading_fallback(self):
  p=extract("We build software. You must have 7 years in fintech. German is a plus.")
  self.assertTrue(p["diagnostics"]["no_headings"])
  self.assertEqual([x["kind"] for x in p["requirements"]],["mandatory","preferred"])
 def test_multiple_years(self):
  p=extract("Requirements:\n5+ years in B2B SaaS and 3+ years in fintech.")
  self.assertEqual([y["min"] for r in p["requirements"] for y in r["years"]],[5,3])
 def test_mixed_clause(self):
  p=extract("Requirements:\nExcellent English is required (German is a plus).")
  self.assertEqual(p["requirements"][0]["kind"],"mixed")
  self.assertTrue(p["requirements"][0]["requires_split_review"])
 def test_german_sections(self):
  p=extract("Dein Profil:\nMindestens 3 Jahre Erfahrung. Kenntnisse in SQL.\nDas bieten wir dir:\nDeutschkurse.")
  self.assertEqual(p["diagnostics"]["mandatory_count"],2)
 def test_benefits_not_requirements(self):
  p=extract("Benefits:\nYou have free access to German lessons.")
  self.assertEqual(p["requirements"],[])
 def test_audited_heading_variants(self):
  headings=["Qualification Checklist","WHAT YOU'LL BRING","What you need to be successful","ABOUT YOU","TO BE SUCCESSFUL IN THIS ROLE","What We Expect","What are we searching for?","You should apply if you","Must-haves","What you’ll bring"]
  for heading in headings:
   with self.subTest(heading=heading):
    p=extract("About us\nCompany history.\n"+heading+"\n5+ years in product.\nExperience with APIs.\nBenefits\nFree meals.")
    self.assertEqual(p["diagnostics"]["mandatory_count"],2)
    self.assertNotIn("Free meals.",[x["quote"] for x in p["requirements"]])
 def test_flat_company_exit(self):
  p=extract("Our story: Company history. Your responsibilities Build products. Your profile You bring 5+ years in product. Experience with APIs. Why Taxfix? Free meals.")
  self.assertEqual([x["kind"] for x in p["requirements"]],["responsibility","mandatory","mandatory"])
 def test_optional_scope_and_duties(self):
  p=extract("Responsibilities\nDefine required metrics.\nWhat We Expect\nSenior PM experience, ideally in B2B.\nGerman is a plus.\nNice-to-haves\nPython.\nBenefits\nFree meals.")
  self.assertEqual([x["kind"] for x in p["requirements"]],["responsibility","mixed","preferred","preferred"])
 def test_no_prose_heading(self):
  p=extract("About us\nWe build software with requirements for clients.\nOur platform meets security requirements: GDPR.\nBenefits\nFree meals.")
  self.assertEqual(p["requirements"],[])
 def test_grouped_split(self):
  jobs=[]
  for i in range(60):
   jobs.append({"Job ID":str(i),"Company":str(i),"Title":"Product Manager","Job description":"Requirements: Own APIs.","Location":"Berlin","Priority":"High","URL":"https://example.com/"+str(i)})
  jobs.append({**jobs[0],"Job ID":"alias","URL":"https://example.org/alias"})
  a=select(jobs);b=select(jobs)
  self.assertEqual(a,b)
  self.assertEqual(len(a),50)
  self.assertEqual(sum(x["split"]=="development" for x in a),30)
  self.assertEqual(sum(x["split"]=="holdout" for x in a),20)
  members=[i for x in a for i in x["group_ids"]]
  self.assertEqual(len(members),len(set(members)))
if __name__=="__main__":unittest.main()
