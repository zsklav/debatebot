"""Application composition works without generation keys or a particular CWD."""

from contextlib import chdir
import os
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
            app = create_app(repository=MemoryRepository(), load_environment=False, start_workers=False)
            with TestClient(app) as client:
                for path in ("/", "/review", "/notebook", "/static/notebook.js", "/static/post-review.js", "/static/workspace.css"):
                    self.assertEqual(client.get(path).status_code, 200, path)
                preview = client.post("/api/reviews/prepare", json=SAMPLE)
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.json()["model_requests"], 0)
                self.assertFalse(client.get("/api/reviews/configuration").json()["configured"])
                home = client.get("/", follow_redirects=False)
                self.assertEqual((home.status_code, home.headers["location"]), (307, "/review"))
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
