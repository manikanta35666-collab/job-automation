import unittest
from deployment.v12.blind_ats_reviewer import review,count

class TestReviewer(unittest.TestCase):
    def setUp(self):
        self.r={"title":"Data Product Manager","education":["Economics"],"minimum_years":3,
                "categories":{"hard":{"weight":45,"terms":["SQL queries"]},"other":{"weight":20,"terms":["Product Ownership"]},"soft":{"weight":15,"terms":["Stakeholder Management"]}}}
    def test_exact_and_anonymous(self):
        t="Anonymous\nData Product Manager\nPROFILE\n5+ years of experience\nPROFESSIONAL EXPERIENCE\nSQL queries, Product Ownership\nEDUCATION\nEconomics\nSKILLS\nTechnical: SQL queries,\nPython\nLeadership: Stakeholder Management\nTools: Jira, Confluence\n"
        r=review(t,self.r)
        self.assertEqual(r["strict_lexical_score"],100)
        self.assertEqual(r["skills_total"],5)
        self.assertFalse(r["categories"]["soft"]["terms"][0]["in_context"])
        self.assertEqual(review(t.replace("Anonymous","Other person"),self.r),r)
    def test_no_substring(self):
        self.assertEqual(count("NoSQL queries","SQL queries"),0)
    def test_missing_keywords(self):
        t="Product Manager\nPROFILE\n5+ years of experience\nPROFESSIONAL EXPERIENCE\nSQL\nEDUCATION\nEconomics\nCORE SKILLS\nTechnical: SQL\n"
        self.assertEqual(review(t,self.r)["strict_lexical_score"],8.8)
if __name__=="__main__":unittest.main()
