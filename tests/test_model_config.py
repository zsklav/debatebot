"""Verify configuration precedence and the actual model sent by each role."""

import json
import os
import unittest
from unittest.mock import Mock, patch

from app.core.model_config import DEFAULT_MODEL, ROLE_ENV, get_model


class ModelConfigTests(unittest.TestCase):
    def setUp(self):
        # Never depend on local credentials or model settings while testing.
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_original_default_for_every_role(self):
        for role in ROLE_ENV:
            self.assertEqual(get_model(role), DEFAULT_MODEL)

    def test_shared_role_and_explicit_precedence(self):
        os.environ["DEBATEBOT_MODEL"] = "shared-test-model"
        self.assertEqual(get_model("debate"), "shared-test-model")
        os.environ["DEBATEBOT_JUDGE_MODEL"] = "judge-test-model"
        self.assertEqual(get_model("judge"), "judge-test-model")
        self.assertEqual(get_model("judge", "explicit-model"), "explicit-model")
        self.assertEqual(get_model("debate"), "shared-test-model")

    def test_environment_is_read_after_import(self):
        self.assertEqual(get_model("debate"), DEFAULT_MODEL)
        os.environ["DEBATEBOT_MODEL"] = " changed-model "
        self.assertEqual(get_model("debate"), "changed-model")

    def test_blank_settings_fail_early(self):
        with self.assertRaises(ValueError):
            get_model("debate", " ")
        os.environ["DEBATEBOT_MODEL"] = ""
        with self.assertRaises(ValueError):
            get_model("judge")
        os.environ["DEBATEBOT_JUDGE_MODEL"] = "valid-model"
        self.assertEqual(get_model("judge"), "valid-model")

