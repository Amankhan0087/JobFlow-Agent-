"""
Tests for the resume loader (personal data stays out of the repo) and the LLM client.

    python -m unittest discover -s tests -t .
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from jobflow.agents.job_matcher import JobMatcher
from jobflow.utils import resume_loader
from jobflow.utils.llm_client import LLMClient, LLMEmptyResponse
from jobflow.utils.resume_loader import load_base_resume

REPO = Path(__file__).parent.parent


class ResumeLoaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "base_resume.json"
        patcher = mock.patch.object(resume_loader, "BASE_RESUME_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, data):
        self.path.write_text(json.dumps(data))

    def test_missing_file_explains_how_to_create_it(self):
        with self.assertRaises(FileNotFoundError) as ctx:
            load_base_resume()
        self.assertIn("base_resume.example.json", str(ctx.exception))
        self.assertIn("git-ignored", str(ctx.exception))

    def test_sample_details_are_refused(self):
        example = json.loads((REPO / "jobflow" / "resume" / "base_resume.example.json").read_text())
        self.write(example)
        with self.assertRaises(ValueError) as ctx:
            load_base_resume()
        self.assertIn("sample details", str(ctx.exception))

    def test_real_details_load(self):
        self.write({"name": "A. Candidate", "email": "a.candidate@example.org", "skills": ["Python"]})
        self.assertEqual(load_base_resume()["name"], "A. Candidate")

    def test_matcher_stops_instead_of_scoring_against_an_empty_resume(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "dummy"}):
            matcher = JobMatcher()
        with self.assertRaises(FileNotFoundError):
            matcher.score_job({"job_title": "ML Engineer", "company_name": "Acme", "job_description": "x"})

    def test_example_resume_is_tracked_and_the_real_one_is_not(self):
        self.assertTrue((REPO / "jobflow" / "resume" / "base_resume.example.json").exists())
        ignore = (REPO / ".gitignore").read_text()
        self.assertIn("jobflow/resume/*", ignore)
        self.assertIn("!jobflow/resume/base_resume.example.json", ignore)


class LLMClientTests(unittest.TestCase):
    def client(self, handler):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "dummy", "LLM_PROVIDER": "groq"}, clear=False):
            os.environ.pop("GROQ_MODEL", None)
            llm = LLMClient()
        llm.client = httpx.Client(transport=httpx.MockTransport(handler))
        return llm

    def test_default_groq_model_is_the_current_one(self):
        self.assertEqual(self.client(lambda r: httpx.Response(200)).model, "openai/gpt-oss-20b")

    def test_returns_the_answer_text(self):
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]})

        self.assertEqual(self.client(handler).complete("hi"), "hello")
        self.assertEqual(seen[0]["model"], "openai/gpt-oss-20b")

    def test_empty_answer_fails_once_with_a_clear_reason_and_is_not_retried(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"choices": [{"message": {"content": None}, "finish_reason": "length"}]})

        with mock.patch("jobflow.utils.llm_client.time.sleep"):
            with self.assertRaises(LLMEmptyResponse) as ctx:
                self.client(handler).complete("hi")
        self.assertEqual(len(calls), 1)
        self.assertIn("finish_reason=length", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
