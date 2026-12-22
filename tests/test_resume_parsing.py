"""Synthetic PDF/link and wrapped-bullet regressions; no real resume or network."""

import base64
import io
import unittest

from pypdf import PdfWriter
from pypdf.annotations import Link

from app.review.claims import MAX_RESUME_CHARS, _with_pdf_links, extract_claims, resume_text
from app.review.code_evidence import find_links


URLS = [
    'https://www.linkedin.com/in/example-person/',
    'https://github.com/example-person',
    'https://leetcode.com/u/example-person/',
    'https://www.codechef.com/users/example-person',
    'https://project-alpha.example.com/docs',
    'https://github.com/example-person/project-alpha',
    'https://github.com/example-person/project-beta',
    'https://huggingface.co/spaces/example-person/project-beta',
]


def pdf_with_links(urls=URLS):
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=400)
    for i, url in enumerate(urls):
        writer.add_annotation(page_number=0, annotation=Link(rect=(0, i * 25, 200, i * 25 + 20), url=url))
    buffer = io.BytesIO()
    writer.write(buffer)
    return base64.b64encode(buffer.getvalue()).decode()


class ResumePdfLinksTests(unittest.TestCase):
    def test_project_link_after_six_social_and_demo_annotations_is_not_dropped(self):
        text = resume_text('resume.pdf', pdf_with_links())
        self.assertEqual(find_links(text)[0], ['example-person/project-alpha', 'example-person/project-beta'])
        self.assertLessEqual(len(text), MAX_RESUME_CHARS)

    def test_repo_limit_and_deduplication_apply_after_classifying_all_links(self):
        text = resume_text('resume.pdf', pdf_with_links(URLS + [
            'https://github.com/example-person/project-alpha',
            'https://github.com/example-person/project-gamma',
            'https://github.com/example-person/project-delta']))
        self.assertEqual(find_links(text)[0], ['example-person/project-alpha', 'example-person/project-beta',
                                              'example-person/project-gamma'])

    def test_links_beyond_the_resume_text_budget_are_preserved_whole(self):
        raw = ('Education and previous experience\n' * 140
               + 'https://github.com/example-person/visible-project\n')
        text = _with_pdf_links(raw, URLS)
        self.assertLessEqual(len(text), MAX_RESUME_CHARS)
        self.assertEqual(find_links(text)[0], ['example-person/visible-project', 'example-person/project-alpha',
                                              'example-person/project-beta'])
        self.assertTrue(text.endswith('https://www.codechef.com/users/example-person'))

    def test_oversized_other_link_cannot_displace_the_repo_links(self):
        links = ['https://example.com/' + 'x' * 5000, *URLS]
        text = _with_pdf_links('Built an API for a small product team.\n', links)
        self.assertLessEqual(len(text), MAX_RESUME_CHARS)
        self.assertEqual(find_links(text)[0], ['example-person/project-alpha', 'example-person/project-beta'])


class WrappedResumeClaimsTests(unittest.TestCase):
    def test_wrapped_bullets_keep_their_complete_wording(self):
        text = ('Projects\n'
                'Project Alpha\n'
                '• Engineered a versioned REST API with search and filters,\n'
                'JWT auth and role-based access; deployed\n'
                'on a hosted PostgreSQL service.\n'
                '• Designed a queue worker with retries; added\n'
                '24-hour idempotency keys shared across instances.\n'
                '• Wrote tests that reduced query time on a\n'
                '20K-row benchmark.\n'
                'Technical Skills\n'
                'Languages: Python, SQL\n')
        self.assertEqual(extract_claims(text), [
            'Engineered a versioned REST API with search and filters, JWT auth and role-based access; deployed on a hosted PostgreSQL service.',
            'Designed a queue worker with retries; added 24-hour idempotency keys shared across instances.',
            'Wrote tests that reduced query time on a 20K-row benchmark.'])

    def test_continuations_do_not_swallow_sections_or_new_claims(self):
        text = ('• Built a retrieval pipeline with local BGE\n'
                'embeddings and exact-quote validation.\n'
                'Projects\n'
                'Project Beta\n'
                'Built a second service for a different team\n'
                'Created a dashboard for support staff\n'
                '\nSkills\nPython, SQL\nLinks:\nhttps://github.com/example-person/project-beta')
        self.assertEqual(extract_claims(text), [
            'Built a retrieval pipeline with local BGE embeddings and exact-quote validation.',
            'Built a second service for a different team', 'Created a dashboard for support staff'])

    def test_limits_and_deduplication_still_apply_to_complete_bullets(self):
        text = ('• Built a service using\nPython and PostgreSQL.\n'
                '• built a service using Python and PostgreSQL.\n'
                '• Created a dashboard for a support team.\n')
        self.assertEqual(len(extract_claims(text)), 2)
        self.assertEqual(len(extract_claims(text, limit=1)), 1)
        self.assertEqual(extract_claims(text, limit=0), [])
        self.assertEqual(extract_claims('• Built a service with\n' + 'many details ' * 40), [])
