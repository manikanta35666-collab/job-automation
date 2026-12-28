import json, unittest
from unittest.mock import patch, MagicMock
import job_boards as jb


class Resp:
    def __init__(self, data=None, text='', status=200, headers=None, content=b''):
        self._data, self.text, self.status_code, self.headers, self.content = data, text, status, headers or {}, content
    def json(self):
        return self._data
    def raise_for_status(self):
        if self.status_code >= 400:
            raise jb.requests.HTTPError(str(self.status_code))


class FreehireTests(unittest.TestCase):
    def test_ats_url(self):
        self.assertEqual(jb._ats_url('greenhouse', 'apaleo:8201260003'), 'https://boards.greenhouse.io/apaleo/jobs/8201260003')
        self.assertEqual(jb._ats_url('ashby', 'n8n:abc'), 'https://jobs.ashbyhq.com/n8n/abc')
        self.assertEqual(jb._ats_url('personio', 'zvoove:2909496'), 'https://zvoove.jobs.personio.de/job/2909496')
        self.assertEqual(jb._ats_url('xing', ':159642963'), '')

    def test_resolve_go_strips_tracking(self):
        s = MagicMock()
        s.get.return_value = Resp(status=302, headers={'Location': 'https://join.com/companies/x/1-pm?utm_source=freehire.me'})
        with patch('job_boards.time.sleep'):
            self.assertEqual(jb._resolve_go(s, 'https://freehire.me/api/v1/go/x'), 'https://join.com/companies/x/1-pm')
        s.get.return_value = Resp(status=200)
        with patch('job_boards.time.sleep'):
            self.assertEqual(jb._resolve_go(s, 'https://freehire.me/api/v1/go/x'), '')

    def test_freehire_filters_and_skips_reposters(self):
        page = {'data': [
            {'public_slug': 'a', 'title': 'Working Student Production Engineering', 'company': 'Apaleo', 'source': 'greenhouse', 'external_id': 'apaleo:1', 'location': 'Berlin', 'countries': ['de'], 'description': 'summary', 'posted_at': None},
            {'public_slug': 'b', 'title': 'Werkstudent Fertigung', 'company': 'X', 'source': 'jobgether', 'external_id': 'x:1', 'location': 'Germany', 'countries': ['de'], 'posted_at': None},
            {'public_slug': 'c', 'title': 'Software Engineer', 'company': 'Y', 'source': 'greenhouse', 'external_id': 'y:1', 'location': 'Berlin', 'countries': ['de'], 'posted_at': None},
        ], 'meta': {'total': 3}}
        with patch('job_boards._get', return_value=Resp(page)), patch('jd_quality.fetch_exact', return_value={'Location':'Berlin, Germany','Source':'greenhouse','Job description':'full JD'}), patch('job_boards.time.sleep'):
            out = jb.freehire(max_pages=1)
        self.assertEqual([o[1] for o in out], ['Working Student Production Engineering'])
        self.assertEqual(out[0][3], 'https://boards.greenhouse.io/apaleo/jobs/1')
        self.assertIn('Germany', out[0][2])
        self.assertEqual(out[0][5], 'full JD')
        self.assertEqual(out[0][4], 'greenhouse')

    def test_recent(self):
        self.assertTrue(jb._recent(None))
        self.assertFalse(jb._recent('2020-01-01T00:00:00Z'))
        self.assertFalse(jb._recent('1577836800'))


class ArbeitsagenturTests(unittest.TestCase):
    def test_details_partner_links_and_duplicates(self):
        rows = [{'referenznummer': '1-S', 'stellenangebotsTitel': 'Werkstudent Fertigung (m/w/d)', 'firma': 'A', 'stellenlokationen': [{'adresse': {'ort': 'Hennigsdorf', 'region': 'BRANDENBURG'}}]},
                {'referenznummer': '2-S', 'stellenangebotsTitel': 'Werkstudent Konstruktion', 'firma': 'B', 'stellenlokationen': [{'adresse': {'ort': 'Berlin', 'region': 'BERLIN'}}], 'externeUrl': 'https://b.example/jobs/2'},
                {'referenznummer': '3-S', 'stellenangebotsTitel': 'Werkstudent Marketing', 'firma': 'C', 'stellenlokationen': [{'adresse': {'ort': 'Berlin'}}]}]
        def get(s, url, params=None, tries=3):
            if url.endswith('/v6/jobs'):
                return Resp({'ergebnisliste': rows})
            if url.endswith('/MS1T'):  # base64 of 1-S
                return Resp({'stellenangebotsBeschreibung': '<p>CNC</p>'})
            raise jb.requests.HTTPError('404')
        with patch('job_boards._get', side_effect=get), patch('job_boards.time.sleep'):
            out = jb.arbeitsagentur()
        self.assertEqual([(o[2], o[3], o[5]) for o in out], [
            ('Hennigsdorf, Brandenburg, Germany', 'https://www.arbeitsagentur.de/jobsuche/jobdetail/1-S', 'CNC'),
            ('Berlin, Germany', 'https://b.example/jobs/2', 'Full advert only on the linked page.')])


class BulldogTests(unittest.TestCase):
    def _page(self, props):
        return Resp(text='<script id="__NEXT_DATA__" type="application/json">' + json.dumps({'props': {'pageProps': props}}) + '</script>')

    def test_remote_countries_in_location(self):
        listing = self._page({'jobs': [{'id': '1-pm-mollie', 'position': 'Working Student Production Engineering', 'company': {'name': 'Mollie'}, 'city': 'Berlin', 'remote': True},
                                       {'id': '2-dev', 'position': 'Java Developer', 'company': {'name': 'Z'}, 'city': '', 'remote': True}]})
        detail = self._page({'data': {'job': {'details': '<p>Build banking</p>', 'requirements': '', 'offer': ''}},
                             'metaData': {'jsonLd': json.dumps({'applicantLocationRequirements': [{'name': 'Germany'}, {'name': 'Austria'}]})}})
        empty = self._page({'jobs': []})
        with patch('job_boards._get', side_effect=[listing, detail, empty]), patch('job_boards.time.sleep'):
            out = jb.bulldogjob(max_pages=2)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][2], 'Berlin, Remote: Germany, Austria')
        self.assertIn('Build banking', out[0][5])


class ResilienceTests(unittest.TestCase):
    def test_one_board_failing_does_not_stop_others(self):
        ok = lambda: [('C', 'Werkstudent Fertigung', 'Berlin', 'https://e.com/1', 'x', 'd')]
        def boom(): raise jb.requests.ConnectionError()
        ok.__name__, boom.__name__ = 'ok', 'boom'
        with patch('job_boards.SOURCES', (boom, ok)):
            jobs, failures = jb.all_boards()
        self.assertEqual((len(jobs), failures), (1, 1))


class IntegrationSafetyTests(unittest.TestCase):
    def test_summary_never_approved(self):
        from deployment.v12.simple_screen import screen, needs_owner_approval
        jd='We are looking for a working student to support manufacturing and work with the team. '*20
        job={'Title':'Werkstudent Fertigung','Company':'Example','Location':'Berlin','URL':'https://example.com/job','Source':'freehire-summary','Job description':jd}
        status=screen(job)
        self.assertTrue(status.startswith('Needs JD:'))
        self.assertFalse(needs_owner_approval('Generate resume',status,{}))
    def test_malformed_rows_and_missing_links_are_ignored(self):
        def source():
            return [None, ('C','Werkstudent Fertigung','Berlin',None,'x','JD'),
                    ('C','Werkstudent Fertigung','Berlin','https://example.com/job','x','JD')]
        with patch('job_boards.SOURCES',(source,)):
            self.assertEqual(jb.all_boards(),([('C','Werkstudent Fertigung','Berlin','https://example.com/job','x','JD')],0))
    def test_official_duplicate_takes_priority_in_preview(self):
        import csv, os, sys, tempfile
        import main
        jd='We are looking for a working student to support manufacturing and work with the team. '*20
        direct=('C','Werkstudent Fertigung','Berlin','https://boards.greenhouse.io/c/jobs/123','greenhouse',jd)
        summary=('C','Werkstudent Fertigung','Berlin','https://job-boards.greenhouse.io/c/jobs/123','freehire-summary',jd*2)
        fresh=('D','Werkstudent Fertigung','Berlin','https://example.com/pm','jobicy',jd)
        previous=os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with open('companies.csv','w') as f:f.write('company,source,board\nC,greenhouse,c\n')
                with patch.object(sys,'argv',['main.py','--dry-run']), patch.object(main,'sheet_inbox',return_value=[]), patch.object(main,'arbeitnow',return_value=[]), patch.object(main,'fetch',return_value=[direct]), patch('job_boards.all_boards',return_value=([summary,fresh],0)), patch.dict(os.environ,{'JOB_BOARDS':'1'}):
                    main.main()
                with open('preview.csv') as f:rows=list(csv.DictReader(f))
                self.assertEqual(len(rows),2)
                self.assertEqual({r['Source'] for r in rows},{'greenhouse','jobicy'})
            finally:
                os.chdir(previous)
    def test_untrusted_redirect_and_long_rate_limit(self):
        s=MagicMock()
        self.assertEqual(jb._resolve_go(s,'https://example.com/go'),'')
        s.get.assert_not_called()
        s.get.return_value=Resp(status=429,headers={'Retry-After':'99999'})
        with patch('job_boards.time.sleep') as sleep:
            with self.assertRaises(jb.requests.HTTPError):
                jb._get(s,'https://freehire.me/api/v1/jobs/search')
            sleep.assert_not_called()

if __name__ == '__main__':
    unittest.main()
