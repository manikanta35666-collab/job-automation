import unittest
from unittest.mock import patch
from vacancy_identity import canonical_url,ats_identity,related,collapse_exact,jd_hash
from main import location_fit,arbeitnow
from job_filter import classify_role

class DiscoveryTests(unittest.TestCase):
 def job(self,url,title="Product Manager",loc="Berlin",company="Example"):
  return {"URL":url,"Title":title,"Location":loc,"Company":company,"Job description":"Build excellent software products"}
 def test_tracking(self):
  self.assertEqual(canonical_url("https://example.com/careers?id=1&utm_source=test"),"https://example.com/careers?id=1")
  self.assertNotEqual(canonical_url("https://example.com/careers?id=1"),canonical_url("https://example.com/careers?id=2"))
 def test_gh(self):
  a=self.job("https://boards.greenhouse.io/example/jobs/123")
  b=self.job("https://job-boards.greenhouse.io/example/jobs/123?gh_src=x")
  c=self.job("https://boards.greenhouse.io/example/jobs/124")
  self.assertEqual(related(a,b),"confirmed identity")
  self.assertEqual(related(a,c),"")
  self.assertEqual(len(collapse_exact([a,b,c])),2)
 def test_aggregator(self):
  a=self.job("https://jobs.ashbyhq.com/example/12345678-1234-1234-1234-123456789012")
  b=self.job("https://www.arbeitnow.com/jobs/example/product-manager-123")
  self.assertIn("possible",related(a,b))
  self.assertEqual(len(collapse_exact([a,b])),2)
 def test_smartrecruiters(self):
  self.assertEqual(ats_identity("https://jobs.smartrecruiters.com/Example/123-product-manager"),ats_identity("https://jobs.smartrecruiters.com/example/123"))
 def test_location(self):
  self.assertEqual(location_fit("Darmstadt"),"Germany")
  self.assertEqual(location_fit("Remote Europe"),"Remote eligibility review")
  self.assertEqual(location_fit("New York"),"")
 def test_jd(self):
  self.assertEqual(jd_hash("Hello  WORLD"),jd_hash("Hello world"))
  self.assertNotEqual(jd_hash("German B1"),jd_hash("German C1"))
 def test_role(self):
  self.assertEqual(classify_role("Technical Product Manager"),"Primary")
  self.assertEqual(classify_role("Product Manager Intern"),"Excluded")
 def test_arbeitnow_max_pages(self):
  class Resp:
   def __init__(self,n):self.n=n
   def json(self):
    return {"data":[{"company_name":"Example","title":"Product Manager","location":"Berlin","url":f"https://example.com/{self.n}","description":"Software"}],"links":{"next":f"https://www.arbeitnow.com/api/job-board-api?page={self.n+1}"}}
  calls=[]
  def fetch(url):calls.append(url);return Resp(len(calls))
  with patch("main.get",side_effect=fetch),patch("main.time.sleep"):
   self.assertEqual(len(arbeitnow()),10)
  self.assertEqual(len(calls),10)

class GeographyRoleTests(unittest.TestCase):
 def test_german_locations(self):
  from geography import location_fit
  examples=["Berlin","Munich","München","Hamburg","Frankfurt","Frankfurt am Main","Stuttgart","Cologne","Köln","Düsseldorf","Dusseldorf","Leipzig","Bonn","Bremen","Dresden","Hannover","Hanover","Potsdam","Karlsruhe","Nuremberg","Nürnberg","Aachen","Darmstadt","Heidelberg","Mannheim","Münster","Dortmund","Wolfsburg","Walldorf","Böblingen","Garching","Herzogenaurach","Gütersloh","Erlangen","Ulm","Kiel","Freiburg im Breisgau","Eschborn","Ingolstadt","Norderstedt","Berlin / Munich","Munich, DE","DE","DEU","Germany","Deutschland","Germany / Austria / Switzerland","Remote - Germany","DE-BY","DE-NW","Baden-Württemberg","Bavaria","Bayern","Brandenburg","Hesse","Hessen","Niedersachsen","Lower Saxony","Mecklenburg-Vorpommern","Nordrhein-Westfalen","Rhineland-Palatinate","Rheinland-Pfalz","Saarland","Sachsen","Saxony-Anhalt","Schleswig-Holstein","Thüringen","Berlin (Hybrid)","10115 Berlin","Munich, Germany (Remote)"]
  for x in examples:
   with self.subTest(location=x):self.assertEqual(location_fit(x),"Germany")
 def test_review_locations(self):
  from geography import location_fit
  for x in ["Remote Europe","Remote EMEA","Remote within EU","Europe","DACH","Worldwide remote","Global remote","Remote - EEA","EMEA (Hybrid)","Remote EU / UK","Berlin, New Jersey","Paris / Berlin, France"]:
   with self.subTest(location=x):self.assertEqual(location_fit(x),"Remote eligibility review")
 def test_excluded_locations(self):
  from geography import location_fit
  for x in ["New York","London","Paris, France","Remote US","Wilmington, DE","Remote Canada","Amsterdam","Zurich, Switzerland","Remote Europe excluding Germany","Germany not eligible",""]:
   with self.subTest(location=x):self.assertEqual(location_fit(x),"")
 def test_gazetteer_and_description(self):
  from geography import location_fit
  with patch("geography.gazetteer",return_value=frozenset({"kleines beispieldorf"})):
   self.assertEqual(location_fit("Kleines Beispieldorf"),"Remote eligibility review")
   self.assertEqual(location_fit("Kleines Beispieldorf, Germany"),"Germany")
   self.assertEqual(location_fit("Near Kleines Beispieldorf"),"")
  self.assertEqual(location_fit("Remote","We can hire in Germany"),"Remote eligibility review")
  self.assertEqual(location_fit("Remote Canada","German customers"),"")
 def test_primary_titles(self):
  for x in ["Product Manager","Senior Product Manager","Technical Product Manager","AI Product Manager","Platform Product Manager","Data Product Manager","Growth Product Manager","Digital Product Manager","Mobile Product Manager","B2B Product Manager","SaaS Product Manager","Product Owner","Technical Product Owner","Senior Product Owner","Associate Product Manager","Product Manager, AI","Product-Manager","Product-Owner","Produktmanager","Produktmanagerin","Produktmanagement","Product Managerin","Product Manager (m/w/d)","Product Manager – Platform"]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Primary")
 def test_secondary_titles(self):
  for x in ["Program Manager","Programme Manager","Technical Program Manager","AI Program Manager","Product Operations Manager","Product Ops Manager","Product Strategy Manager","Product Lead","Technical Product Lead","Founder's Office","Founders Office","Founder's Associate","Founder Associate","Chief of Staff","Product Enablement Manager","Product Strategist","Product Specialist","Product Analyst","Product Delivery Manager","Technical Project Manager","Digital Transformation Manager","Innovation Manager","Business Operations Manager","Strategy & Operations Manager","Strategy and Operations Manager","Venture Development Manager","Product Consultant","Technischer Projektmanager","Digitalisierungsmanager","Produktanalyst"]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Secondary")
 def test_stretch_titles(self):
  for x in ["Head of Product","Director of Product","Product Director","Group Product Manager","Principal Product Manager","Staff Product Manager","Lead Product Manager","VP Product","Chief Product Officer"]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Stretch")
 def test_excluded_titles(self):
  for x in ["Product Manager Intern","Product Management Internship","Working Student Product Management","Werkstudentin Produktmanagement","Product Marketing Manager","Product Designer","UX Designer","Product Manager Trainee","Graduate Programme Manager","Software Engineer","Account Executive"]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Excluded")
 def test_adjacent_priority(self):
  from job_filter import score_job
  self.assertEqual(score_job("Strategy & Operations Manager","Berlin","English SaaS platform product management")["Priority"],"Low")


class LocalScoreTests(unittest.TestCase):
 def test_relevant_beats_adjacent(self):
  from local_scoring import score_local
  a=score_local("AI Product Manager","Berlin","English SaaS APIs and AI agents. Product roadmap, customer research, agile delivery, KPIs, revenue.")
  b=score_local("Business Operations Manager","Berlin","English office administration.")
  self.assertGreater(a["Relevance score"],b["Relevance score"])
  self.assertEqual(a["Priority"],"High")
  self.assertEqual(b["Priority"],"Low")
 def test_repeat_synonyms(self):
  from local_scoring import score_local
  a=score_local("Product Manager","Berlin","English SaaS API")
  b=score_local("Product Manager","Berlin","English SaaS SaaS SaaS API API API")
  self.assertEqual(a["Relevance score"],b["Relevance score"])
 def test_remote_and_language_review(self):
  from local_scoring import score_local
  self.assertEqual(score_local("Product Manager","Remote EMEA","English SaaS")["Priority"],"Manual review")
  self.assertEqual(score_local("Product Manager","Berlin","Fluent German required.")["Priority"],"Manual review")

if __name__=="__main__":unittest.main()
