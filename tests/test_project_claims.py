"""Section-aware claims and repository isolation. All data and repos are synthetic."""

import base64
from copy import deepcopy
import unittest
import zipfile
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.storage import MemoryRepository
from app.review.claims import extract_context, claim_payload
from app.review.claim_context import Project, ResumeClaim, code_counts
from app.review.scoped_code import check_projects
from app.review.routes import build_router
from app.review import demo
from tests.test_post_review import Encoder
from app.review.council import evaluate


RESUME = '''Experience
Example Company
• Built a Redis caching layer for product lookups.
Projects
Project Alpha | Python | https://github.com/example/alpha
• Built a Redis caching layer for product lookups.
• Added monitoring and dashboards for the service.
• Wrote automated tests for the Redis cache.
Project Beta
https://github.com/example/beta
• Implemented RabbitMQ retry processing for background jobs.
Skills
Python, Redis
Links: https://github.com/example/unlocated
'''


class ProjectExtractionTests(unittest.TestCase):
    def test_sections_projects_and_repeated_wording_keep_distinct_context(self):
        parsed=extract_context(RESUME)
        details=parsed['claim_details']; projects=parsed['projects']
        self.assertEqual([c['section'] for c in details],['experience','project','project','project'])
        self.assertEqual(details[0]['text'],details[1]['text'])
        self.assertNotEqual(details[0]['id'],details[1]['id'])
        self.assertIsNone(details[0]['project_id'])
        self.assertEqual([p['name'] for p in projects],['Project Alpha','Project Beta'])
        self.assertEqual([p['repo'] for p in projects],['https://github.com/example/alpha','https://github.com/example/beta'])
        self.assertEqual(details[1]['project_id'],details[2]['project_id'])
        self.assertNotEqual(details[2]['project_id'],details[3]['project_id'])

    def test_global_hidden_links_do_not_guess_a_project_mapping(self):
        parsed=extract_context('Projects\nProject Alpha\n• Built a queue processing service for the team.\nLinks: https://github.com/example/alpha')
        self.assertIsNone(parsed['projects'][0]['repo'])
        self.assertEqual(extract_context('Built a cache service for a product team.')['claim_details'][0]['section'],'other')
        self.assertEqual(extract_context(RESUME,limit=0),{'claim_details':[],'projects':[]})

    def test_request_context_must_match_selected_text_and_existing_projects(self):
        parsed=extract_context(RESUME)
        context=deepcopy(parsed['claim_details'][1]); projects=parsed['projects']
        with self.assertRaises(ValueError):
            claim_payload(demo.CLAIM_TRANSCRIPT,RESUME,['Built a completely different service.'],claim_contexts=[context],projects=projects)
        context['project_id']='project_unknown'
        with self.assertRaises(ValueError):
            claim_payload(demo.CLAIM_TRANSCRIPT,RESUME,[context['text']],claim_contexts=[context],projects=projects)

    def test_context_identifier_fits_the_review_criterion_contract(self):
        text='Built a cache service for a product team.'
        context=ResumeClaim(id='claim_'+'a'*26,text=text)
        payload=claim_payload(demo.CLAIM_TRANSCRIPT,'',[text],claim_contexts=[context])
        self.assertEqual(payload.criteria[0].id,context.id)
        with self.assertRaises(ValueError):
            ResumeClaim(id='claim_'+'a'*27,text=text)


class ScopedCodeTests(unittest.TestCase):
    def setup_data(self):
        projects=[Project(id='project_a',name='Alpha',repo='https://github.com/example/alpha'),
                  Project(id='project_b',name='Beta',repo='https://github.com/example/beta')]
        text='Built a Redis caching layer for product lookups'
        contexts=[ResumeClaim(id='claim_1',text=text,section='experience'),
                  ResumeClaim(id='claim_2',text=text,section='project',project_id='project_a'),
                  ResumeClaim(id='claim_3',text=text,section='project',project_id='project_b'),
                  ResumeClaim(id='claim_4',text='Developed a worker for processing background tasks',section='project')]
        return projects,contexts

    def test_each_claim_sees_only_its_project_and_experience_is_never_checked(self):
        projects,contexts=self.setup_data()
        def fetch(name):
            content={'app/cache.py':'Redis caching product lookups'} if name.endswith('/alpha') else {'app/queue.py':'RabbitMQ retries'}
            return {'name':name,'files_scanned':1},content
        result=check_projects([c.text for c in contexts],contexts,projects,fetch=fetch)
        self.assertEqual([c['status'] for c in result['claims']],['not_checked','in_code','not_found','not_checked'])
        self.assertEqual(result['score'],{'found':1,'total':2})
        self.assertTrue(result['claims'][1]['file'].startswith('example/alpha/'))
        self.assertEqual(result['claims'][2]['repo'],'https://github.com/example/beta')

    def test_missing_inaccessible_and_empty_repositories_are_excluded(self):
        projects,contexts=self.setup_data()
        projects[0].repo=None
        for error in (ValueError('synthetic unavailable'),zipfile.BadZipFile('synthetic bad archive')):
            with patch('app.review.code_evidence.fetch_repo',side_effect=error) as fetch:
                result=check_projects([c.text for c in contexts],contexts,projects)
            self.assertEqual(fetch.call_count,1)
            self.assertTrue(all(not c['checked'] for c in result['claims']))
            self.assertEqual(result['score'],{'found':0,'total':0})
        result=check_projects([contexts[2].text],[contexts[2]],projects,fetch=lambda n:({'name':n},{}))
        self.assertEqual(result['claims'][0]['status'],'not_checked')

    def test_legacy_requests_without_mapping_do_not_search_all_repos(self):
        with patch('app.review.code_evidence.fetch_repo') as fetch:
            result=check_projects(['Built a cache service for a product team.'],[],[])
        fetch.assert_not_called()
        self.assertEqual(result['score'],{'found':0,'total':0})

    def test_legacy_saved_statuses_count_checked_claims_and_ignore_duplicates(self):
        code={'claims':[{'claim':'Built A','status':'in_code'},{'claim':'Built A','status':'in_code'},
                        {'claim':'Built B','status':'not_found'},{'claim':'Built C','status':'not_checked'}]}
        self.assertEqual(code_counts(code,['Built A','Built B','Built C','Built D']),{'found':1,'total':2})


class ProjectRouteTests(unittest.TestCase):
    def setUp(self):
        self.repo=MemoryRepository()
        self.router=build_router(self.repo,lambda:'alice')
        app=FastAPI();app.include_router(self.router)
        self.client=TestClient(app)
        self.addCleanup(self.client.close)

    def test_extraction_and_code_route_use_corrected_project_mapping(self):
        r=self.client.post('/api/reviews/claims/extract',json={'filename':'synthetic.txt','content_base64':base64.b64encode(RESUME.encode()).decode()})
        self.assertEqual(r.status_code,200)
        parsed=r.json(); details=parsed['claim_details']; projects=parsed['projects']
        projects[0]['repo']=None
        with patch('app.review.code_evidence.fetch_repo',return_value=({'name':'example/beta','files_scanned':1},{'queue.py':'RabbitMQ retry processing background jobs'})) as fetch:
            r=self.client.post('/api/reviews/claims/code',json={'claims':[c['text'] for c in details],'claim_contexts':details,'projects':projects})
        self.assertEqual(r.status_code,200)
        fetch.assert_called_once_with('example/beta')
        self.assertEqual(r.json()['score'],{'found':1,'total':1})
        bad=deepcopy(details);bad[0]['project_id']='project_1'
        with patch('app.review.code_evidence.fetch_repo') as fetch:
            r=self.client.post('/api/reviews/claims/code',json={'claims':[c['text'] for c in bad],'claim_contexts':bad,'projects':projects})
        self.assertEqual(r.status_code,422);fetch.assert_not_called()

    def test_job_report_and_history_preserve_context_and_checked_denominator(self):
        parsed=extract_context(demo.CLAIM_RESUME)
        code=self.client.post('/api/reviews/claims/code/sample',json={}).json()
        job=self.client.post('/api/reviews/claims/jobs/demo',json={'candidate_name':'Synthetic scoped check',
            'claim_contexts':parsed['claim_details'],'projects':parsed['projects'],'code':code}).json()
        with patch('app.review.routes.evaluate',side_effect=lambda *a,**k:evaluate(*a,encoder=Encoder(),**k)):
            self.router.review_jobs.tick()
        report=self.client.get('/api/reviews/'+job['id']).json()
        self.assertEqual(report['claim_contexts'],parsed['claim_details'])
        self.assertEqual(report['projects'],parsed['projects'])
        saved=self.client.post('/api/reviews/claims/save',json={'candidate_name':'Synthetic scoped check','run_id':job['id'],'code':code}).json()
        self.assertEqual(saved['code'],{'found':2,'total':3})
        reopened=self.client.get('/api/reviews/claims/history/'+saved['id']).json()
        self.assertEqual(reopened['report']['claim_contexts'],report['claim_contexts'])
        self.assertEqual(reopened['check']['code'],{'found':2,'total':3})

    def test_stale_repo_result_cannot_count_after_mapping_changed(self):
        parsed=extract_context(demo.CLAIM_RESUME)
        code=self.client.post('/api/reviews/claims/code/sample',json={}).json()
        with patch('app.review.routes.evaluate',side_effect=lambda *a,**k:evaluate(*a,encoder=Encoder(),**k)):
            report=self.client.post('/api/reviews/claims/demo',json={}).json()
        code['claims'][0]['repo']='https://github.com/example/wrong'
        saved=self.client.post('/api/reviews/claims/save',json={'candidate_name':'Synthetic stale mapping','run_id':report['run_id'],'code':code}).json()
        self.assertEqual(saved['code'],{'found':1,'total':2})
