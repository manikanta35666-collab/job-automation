import unittest
from geography import location_fit
from jd_quality import discovery_location,location_from_jd
from deployment.v12.simple_screen import mandatory_german

class BottleneckTests(unittest.TestCase):
    def test_either_language_is_enough(self):
        from job_filter import analyse_language
        for clause in ("Fluency in English or German","Fluent in German or English.","Verhandlungssichere Deutsch- oder Englischkenntnisse"):
            with self.subTest(clause=clause):
                self.assertFalse(mandatory_german(clause)); self.assertEqual(analyse_language(clause)[0],"English mentioned")
        for clause in ("Fluency in English and German","Fluent German required, English or French a plus","English or German, and fluent German for customer calls"):
            with self.subTest(clause=clause): self.assertTrue(mandatory_german(clause))

    def test_optional_german(self):
        for clause in ("English fluently, German as a plus",
                       "German skills and a feel for the German-speaking market and culture (a real plus for positioning work)",
                       "Excellent English; German/English tutoring, 25 vacation days",
                       "German language skills are a plus."):
            with self.subTest(clause=clause): self.assertFalse(mandatory_german(clause))
    def test_required_german(self):
        for clause in ("Fluent German (C1) is mandatory.",
                       "Excellent English skills (at least C1) and good German skills (at least B2)",
                       "Working proficiency in English and German is required."):
            with self.subTest(clause=clause): self.assertTrue(mandatory_german(clause))
    def test_locations(self):
        self.assertEqual(location_fit("Greater Munich Metropolitan Area"),"Germany")
        self.assertEqual(location_fit("Frankfurt Rhine-Main Metropolitan Area"),"Germany")
        self.assertNotEqual(location_fit("Berlin, New Jersey"),"Germany")
        self.assertEqual(location_fit("Remote"),"Remote eligibility review")
        self.assertNotEqual(discovery_location({"Location":"London, Germany","Source":"freehire"}),"Germany")
        self.assertEqual(discovery_location({"Location":"Berlin, Germany","Source":"freehire"}),"Germany")
        self.assertNotEqual(location_from_jd("Germany","Germany not eligible."),"Germany")
        self.assertEqual(location_fit("Remote US"),"")
        self.assertEqual(location_fit("Remote US only"),"")
if __name__=="__main__":unittest.main()
