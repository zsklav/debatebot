"""Code proof contracts. A fake GitHub transport is used; no network access."""

import io
import unittest
from unittest.mock import patch
import zipfile

import httpx

from app.review import code_evidence, demo
from app.review.claims import extract_claims


def fake_github(request):
    url = str(request.url)
    if url == "https://api.github.com/repos/a/r":
        return httpx.Response(200, json={"default_branch": "main", "fork": True, "language": "Python"})
    if url == "https://codeload.github.com/a/r/zip/refs/heads/main":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as bundle:
            bundle.writestr("r-main/README.md", "Uses Redis.")
            bundle.writestr("r-main/src/cache.py", "import redis\nclient.setex(key, 60, v)  # caching\n")
            bundle.writestr("r-main/node_modules/x.js", "skip me")
            bundle.writestr("r-main/logo.png", "not text")
        return httpx.Response(200, content=buffer.getvalue())
    if url == "https://api.github.com/repos/a/missing":
        return httpx.Response(404)
    return httpx.Response(500)


class CodeEvidenceTests(unittest.TestCase):
    def client(self):
        return httpx.Client(transport=httpx.MockTransport(fake_github))

    def test_links_and_repo_names_are_read_from_the_resume(self):
        repos, links = code_evidence.find_links(demo.CLAIM_RESUME)
        self.assertEqual(repos, ["asha-rao-sample/shop-api"])
        self.assertEqual(links, ["https://shop-api-sample.example.com"])
        self.assertEqual(code_evidence.repo_name("https://github.com/a/r.git"), "a/r")
        with self.assertRaises(ValueError):
            code_evidence.repo_name("https://gitlab.com/a/r")

    def test_fetch_reads_only_small_text_files_and_reports_forks(self):
        meta, files = code_evidence.fetch_repo("a/r", self.client())
        self.assertTrue(meta["fork"])
        self.assertEqual(sorted(files), ["README.md", "src/cache.py"])
        with self.assertRaises(ValueError):
            code_evidence.fetch_repo("a/missing", self.client())

    def test_code_beats_readme_and_one_shared_word_is_only_partial(self):
        files = {"README.md": "Built with Redis caching.", "src/cache.py": "import redis\n# caching layer\n"}
        found = code_evidence.match_claims(["Built a Redis caching layer", "Handled Redis cluster failover"], files)
        self.assertEqual((found[0]["status"], found[0]["file"]), ("in_code", "src/cache.py"))
        self.assertEqual(found[1]["status"], "partial")  # only "redis" of redis, cluster, failover
        self.assertIn(found[0]["line"], files[found[0]["file"]])  # The shown line really exists.

    def test_sample_gives_each_kind_of_result(self):
        statuses = [r["status"] for r in code_evidence.match_claims(extract_claims(demo.CLAIM_RESUME), demo.SAMPLE_FILES)]
        self.assertEqual(statuses, ["in_code", "not_found", "in_code", "readme_only"])

    def test_link_check_refuses_private_addresses_and_plain_http(self):
        self.assertFalse(code_evidence.check_link("http://example.com")["ok"])
        with patch("socket.getaddrinfo", return_value=[(None, None, None, None, ("127.0.0.1", 443))]):
            self.assertEqual(code_evidence.check_link("https://internal.test")["detail"], "not a public address")
        with patch("socket.getaddrinfo", return_value=[(None, None, None, None, ("93.184.216.34", 443))]):
            ok = code_evidence.check_link("https://demo.test", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))))
        self.assertTrue(ok["ok"])


if __name__ == "__main__":
    unittest.main()


class DocsAreNotCodeTests(unittest.TestCase):
    def test_a_plan_in_docs_is_not_code(self):
        files = {"docs/ROADMAP.md": "Later: deploy on Kubernetes clusters.", "app/main.py": "print('hi')"}
        found = code_evidence.match_claims(["Deployed Kubernetes clusters on AWS"], files)[0]
        self.assertEqual(found["status"], "readme_only")


class HiddenPdfLinkTests(unittest.TestCase):
    def test_clickable_links_in_a_pdf_are_found(self):
        import base64
        from pypdf import PdfWriter
        from pypdf.annotations import Link
        from app.review.claims import resume_text
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        for i, url in enumerate(["https://github.com/a/shop-api", "https://github.com/a/notes-app"]):
            writer.add_annotation(page_number=0, annotation=Link(rect=(0, i * 30, 100, i * 30 + 20), url=url))
        buffer = io.BytesIO()
        writer.write(buffer)
        text = resume_text("cv.pdf", base64.b64encode(buffer.getvalue()).decode())
        self.assertEqual(code_evidence.find_links(text)[0], ["a/shop-api", "a/notes-app"])
