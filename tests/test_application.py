"""Application composition works without generation keys or a particular CWD."""

from contextlib import chdir
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.api.application import create_app
from app.review.demo import SAMPLE
from app.storage import MemoryRepository


class ApplicationTests(unittest.TestCase):
    def test_keyless_source_preview_and_assets_work_from_another_directory(self):
        with patch.dict(os.environ, {"DEBATEBOT_AUTH_REQUIRED": "0"}, clear=True), \
                tempfile.TemporaryDirectory() as folder, chdir(folder):
            web = Path(folder) / "dist"
            (web / "assets").mkdir(parents=True)
            (web / "index.html").write_text('<div id="root"></div>', encoding="utf-8")
            (web / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
            (web / "logo.svg").write_text("<svg/>", encoding="utf-8")
            app = create_app(repository=MemoryRepository(), load_environment=False, start_workers=False, web_dir=web)
            with TestClient(app) as client:
                for path in ("/", "/check", "/review", "/notebook", "/assets/app.js", "/logo.svg"):
                    self.assertEqual(client.get(path).status_code, 200, path)
                self.assertIn('id="root"', client.get("/notebook").text)
                preview = client.post("/api/reviews/prepare", json=SAMPLE)
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.json()["model_requests"], 0)
                self.assertFalse(client.get("/api/reviews/configuration").json()["configured"])
                home = client.get("/", follow_redirects=False)
                self.assertEqual((home.status_code, home.headers["location"]), (307, "/check"))
                self.assertEqual(client.get("/api/debate/any").status_code, 404)  # Debate bot removed.

    def test_factory_instances_do_not_share_private_records(self):
        with patch.dict(os.environ, {"DEBATEBOT_AUTH_REQUIRED": "0"}, clear=True):
            first_repository, second_repository = MemoryRepository(), MemoryRepository()
            first = create_app(repository=first_repository, client=Mock(), load_environment=False, start_workers=False)
            second = create_app(repository=second_repository, client=Mock(), load_environment=False, start_workers=False)
            first_repository.save_run("r1", "post_interview_review", "private", {"run_id": "r1"}, owner_id="local-demo")
            with TestClient(first) as a, TestClient(second) as b:
                self.assertEqual(a.get("/api/reviews/r1").status_code, 200)
                self.assertEqual(b.get("/api/reviews/r1").status_code, 404)

    def test_missing_interface_build_is_a_clear_error_not_a_crash(self):
        with patch.dict(os.environ, {"DEBATEBOT_AUTH_REQUIRED": "0"}, clear=True), tempfile.TemporaryDirectory() as folder:
            app = create_app(repository=MemoryRepository(), load_environment=False, start_workers=False, web_dir=folder)
            with TestClient(app) as client:
                response = client.get("/review")
                self.assertEqual(response.status_code, 503)
                self.assertIn("npm run build", response.text)
                self.assertEqual(client.get("/api/health").status_code, 200)
