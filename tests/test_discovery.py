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
 def test_workday(self):
  from main import workday
  class Reply:
   def __init__(self,data,status_code=200):self.data,self.status_code,self.headers=data,status_code,{"Retry-After":"5"}
   def raise_for_status(self):pass
   def json(self):return self.data
  posts=[{"title":"Working Student (f/m/d)","locationsText":"Dahlewitz","externalPath":"/job/Dahlewitz/a_JR1"},{"title":"Senior Engineer","locationsText":"Dahlewitz","externalPath":"/job/Dahlewitz/b_JR2"},
         {"title":"Werkstudent Marketing","locationsText":"Dahlewitz","externalPath":"/job/Dahlewitz/c_JR3"}]
  info={"jobPostingInfo":{"location":"Dahlewitz","jobDescription":"<p>Placement in Manufacturing Engineering</p>","externalUrl":"https://x.example/a_JR1"}}
  with patch("main.requests.post",side_effect=[Reply({},429),Reply({"jobPostings":posts}),Reply({})]),patch("main.requests.get",return_value=Reply(info)),patch("main.time.sleep"):
   rows=workday("example.wd3:Students")
  self.assertEqual(len(rows),2)
  title,location,url,description=rows[0]
  self.assertEqual(classify_role(title),"Primary")
  self.assertEqual((location,url),("Dahlewitz, Germany","https://x.example/a_JR1"))
  self.assertEqual(classify_role(rows[1][0]),"Excluded")
 def test_location(self):
  self.assertEqual(location_fit("Darmstadt"),"Germany")
  self.assertEqual(location_fit("Remote Europe"),"Remote eligibility review")
  self.assertEqual(location_fit("New York"),"")
 def test_jd(self):
  self.assertEqual(jd_hash("Hello  WORLD"),jd_hash("Hello world"))
  self.assertNotEqual(jd_hash("German B1"),jd_hash("German C1"))
 def test_role(self):
  self.assertEqual(classify_role("Werkstudent Fertigung"),"Primary")
  self.assertEqual(classify_role("Praktikum Fertigung"),"Excluded")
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
  for x in ["Werkstudent (m/w/d) Produktion","Werkstudent/-in Fertigungsplanung","Werkstudent:in Konstruktion","Werkstudentin Qualitätssicherung","Werkstudierende Montageplanung","Working Student Manufacturing Engineering (f/m/d)","Working Student - CAD Design","Working Student Quality Management","Working Student (m/w/d) Process Engineering","Studentische Hilfskraft Produktionstechnik","Studentische*r Mitarbeiter*in Maschinenbau","Praktikant / Werkstudent Arbeitsvorbereitung","Werkstudent Vorrichtungsbau","Werkstudent Produktion Medizintechnik","Working Student Aerospace Assembly"]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Primary")
 def test_secondary_titles(self):
  for x in ["Werkstudent Supply Chain","Working Student Hardware Engineering","Werkstudent Technischer Einkauf","Werkstudent Logistik","Working Student Operations","Werkstudent Ingenieurwesen","Working Student Software for CNC Machining"]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Secondary")
 def test_excluded_titles(self):
  for x in ["Manufacturing Engineer","Produktionsmitarbeiter","Internship Production","Duales Studium Maschinenbau","Werkstudent Marketing","Working Student Software Quality Assurance","Working Student Video Production","Werkstudent Vertrieb","Working Student Product Management","Werkstudent IT Operations","Development Working Student","Quality & Food Safety Working Student","Werkstudent (m/w/d)",""]:
   with self.subTest(title=x):self.assertEqual(classify_role(x),"Excluded")

class CommuteTests(unittest.TestCase):
 def test_areas(self):
  from geography import commute_area,UNVERIFIED
  for area,places in {"Berlin":["Berlin","Berlin, Germany","10115 Berlin","Munich, Berlin","Berlin-Adlershof","Berlin (Hybrid)","Berlin, Berlin, Germany"],
                      "Near Berlin":["Potsdam","Hennigsdorf, Brandenburg, Germany","Schönefeld","Grünheide (Mark)","Bernau bei Berlin","Brandenburg an der Havel","Ludwigsfelde, DE","Berlin-Brandenburg"],
                      UNVERIFIED:["Remote","Germany","Remote, Germany",""],
                      "":["Munich","Hamburg, Germany","Cottbus, Brandenburg","Leipzig","Paris, France","Lichtenberg/Erzgeb., Sachsen, Deutschland"]}.items():
   for x in places:
    with self.subTest(location=x):self.assertEqual(commute_area(x),area)
 def test_towns_are_in_germany(self):
  for x in ["Hennigsdorf","Grünheide (Mark)","Dahlewitz","Fürstenwalde/Spree","Adlershof"]:
   with self.subTest(location=x):self.assertEqual(location_fit(x),"Germany")

GERMAN_AD=("Wir suchen dich als Werkstudent für die Fertigung. Deine Aufgaben: Du unterstützt uns bei der Planung von Vorrichtungen und der Montage. "
           "Dein Profil: Du studierst Maschinenbau und hast erste Erfahrung mit CAD. Wir bieten dir ein Team, das sich auf dich freut. ")

class LocalScoreTests(unittest.TestCase):
 def score(self,*a):
  from local_scoring import score_local
  return score_local(*a)
 def test_relevant_beats_related(self):
  a=self.score("Working Student Manufacturing Engineering","Berlin","English team. Siemens NX fixtures, CNC machining, process planning, root cause analysis, lean production.")
  b=self.score("Working Student Operations","Potsdam","English office administration.")
  self.assertEqual(a["Priority"],"High");self.assertGreater(a["Relevance score"],b["Relevance score"])
 def test_repeat_synonyms(self):
  a=self.score("Werkstudent Fertigung","Berlin","English CAD");b=self.score("Werkstudent Fertigung","Berlin","English CAD CAD NX CATIA")
  self.assertEqual(a["Relevance score"],b["Relevance score"])
 def test_review_cases(self):
  self.assertEqual(self.score("Werkstudent Fertigung","Remote Germany","English CAD")["Priority"],"Manual review")
  self.assertEqual(self.score("Werkstudent Fertigung","Berlin","Fluent German required.")["Priority"],"Manual review")
  r=self.score("Werkstudent Fertigung","Berlin",GERMAN_AD)
  self.assertEqual((r["Priority"],r["Language flag"]),("Manual review","Review - advert written in German"))

class ScreenTests(unittest.TestCase):
 def status(self,location="Berlin",text=GERMAN_AD*4,title="Werkstudent Fertigung"):
  from deployment.v12.simple_screen import screen
  return screen({"Title":title,"Company":"Example","Location":location,"URL":"https://example.com/1","Source":"arbeitsagentur","Job description":text})
 def test_german_advert_is_shown_but_never_sent_to_the_writer(self):
  from deployment.v12.simple_screen import eligible,review_visible
  s=self.status();self.assertTrue(review_visible(s));self.assertFalse(eligible(s))
 def test_blockers(self):
  self.assertEqual(self.status(text=GERMAN_AD*4+"Fließende Deutschkenntnisse."),"Ignored: mandatory advanced German")
  self.assertEqual(self.status(location="Munich"),"Ignored: outside the Berlin area")
 def test_english_advert_is_suitable(self):
  ad="Your responsibilities: you will support the manufacturing team with fixtures and process planning. Your profile: you are enrolled at a university and have experience with CAD. "
  self.assertTrue(self.status(text=ad*6).startswith("Suitable:"))

class ReportTests(unittest.TestCase):
 def test_order_and_escaping(self):
  from job_report import report
  row=dict(Title="A|B",URL="https://e.com/(1)",Company="C",Location="Berlin",Priority="Medium",**{"Relevance score":"60","Language flag":"","Matched keywords":""})
  out=report([row,dict(row,Title="Top",Priority="High",**{"Relevance score":"90"})])
  self.assertEqual(report([row,dict(row,Company="C Group",URL="https://e.com/2")]).count("A/B"),1)
  self.assertIn("Location not stated",report([dict(row,Location="Germany")]))
  self.assertLess(out.index("Top"),out.index("A/B"));self.assertIn("https://e.com/%281%29",out)

if __name__=="__main__":unittest.main()
