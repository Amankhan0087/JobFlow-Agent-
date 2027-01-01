"""Tests for the job agent's checks, scoring, tailoring, letters and tracker. No network, no LLM, no browser."""

import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path

sys.modules.setdefault("httpx", types.ModuleType("httpx"))

from jobflow.jobagent import company, cover_letter, eligibility, matcher, tailor
from jobflow.jobagent.linkedin import answer_for, search_url
from jobflow.jobagent.tracker import Tracker

RESUME = {
    "name": "Test Person", "location": "Karachi, Pakistan", "github": "github.com/test",
    "summary": "AI Engineer with 1+ years of experience building LLM applications and RAG systems. Cut hallucination rate by ~38% in a live assistant.",
    "skills": ["Python", "RAG", "LangChain", "FastAPI", "Docker", "LLM Applications"],
    "experience": [{"title": "AI Engineer", "company": "Example Co", "start_date": "Jan 2026", "end_date": "Present",
                    "location": "Remote", "responsibilities": ["Built a RAG pipeline served through FastAPI.",
                                                               "Shipped Docker deployments with CI."]}],
    "projects": [{"name": "DocQA", "description": "Tool-calling agent over PDFs with citations.", "technologies": ["Python"]}],
    "education": [{"degree": "BS", "institution": "Uni", "year": "2026"}],
}
PROFILE = {"applicant_country": "Pakistan", "years_experience": 1.5, "accept_senior": False, "today": date(2027, 1, 2)}


def job(description, title="AI Engineer", **extra):
    return {"job_title": title, "company_name": "Acme", "job_description": description, **extra}


class EligibilityTests(unittest.TestCase):
    def test_worldwide_is_open(self):
        self.assertTrue(eligibility.assess(job("Remote, work from anywhere."), PROFILE)["region_ok"])

    def test_us_only_is_closed_unless_sponsored(self):
        self.assertFalse(eligibility.assess(job("Must be authorized to work in the United States."), PROFILE)["region_ok"])
        sponsored = eligibility.assess(job("Remote within the US. Visa sponsorship available."), PROFILE)
        self.assertTrue(sponsored["region_ok"])
        self.assertTrue(sponsored["visa_sponsorship"])

    def test_refused_sponsorship_is_not_sponsorship(self):
        result = eligibility.assess(job("We are unable to sponsor visas."), PROFILE)
        self.assertFalse(result["visa_sponsorship"])
        self.assertTrue(result["visa_refused"])

    def test_unstated_location_needs_a_check(self):
        self.assertIsNone(eligibility.assess(job("Great team."), PROFILE)["region_ok"])

    def test_years_takes_the_biggest_requirement(self):
        self.assertEqual(eligibility.years_required("4+ years of experience building software and 3+ years with ML"), 4)
        self.assertEqual(eligibility.years_required("2-4 years of software engineering experience"), 2)

    def test_too_senior(self):
        self.assertTrue(eligibility.assess(job("5+ years of industry experience"), PROFILE)["too_senior"])
        self.assertTrue(eligibility.assess(job("x", title="Senior AI Engineer"), PROFILE)["too_senior"])
        self.assertFalse(eligibility.assess(job("2+ years of experience"), PROFILE)["too_senior"])

    def test_unpaid_and_closed(self):
        self.assertFalse(eligibility.assess(job("This is an unpaid internship."), PROFILE)["paid"])
        self.assertTrue(eligibility.assess(job("Apply before Dec 05, 2026."), PROFILE)["closed"])


class CompanyTests(unittest.TestCase):
    RULES = {"min_age_years": 5, "min_employees": 50, "startup_ok_countries": ["germany"]}

    def test_old_or_big_is_established(self):
        self.assertEqual(company.verdict(company.CompanyFacts("A", founded=2006), None, self.RULES, date(2027, 1, 1))["status"], "established")
        self.assertEqual(company.verdict(company.CompanyFacts("B", founded=2024, employees=900), None, self.RULES, date(2027, 1, 1))["status"], "established")

    def test_young_german_paid_startup_is_ok(self):
        facts = company.CompanyFacts("C", founded=2024, employees=12, country="Germany")
        self.assertEqual(company.verdict(facts, True, self.RULES, date(2027, 1, 1))["status"], "startup_ok")
        self.assertEqual(company.verdict(facts, None, self.RULES, date(2027, 1, 1))["status"], "too_young")

    def test_unknown_is_unverified(self):
        self.assertEqual(company.verdict(company.CompanyFacts("D"), True, self.RULES)["status"], "unverified")

    def test_wikidata_parsing(self):
        def fake(url, params):
            if params["action"] == "wbsearchentities":
                return {"search": [{"id": "Q1", "label": "GitLab"}]}
            return {"entities": {"Q1": {"claims": {
                "P571": [{"mainsnak": {"datavalue": {"value": {"time": "+2011-10-08T00:00:00Z"}}}}],
                "P1128": [{"mainsnak": {"datavalue": {"value": {"amount": "+2130"}}}}]}}}}
        facts = company.lookup_wikidata("GitLab", get_json=fake)
        self.assertEqual((facts.founded, facts.employees), (2011, 2130))


class MatchAndTailorTests(unittest.TestCase):
    JOB = job("We build RAG systems and LLM agents in Python with FastAPI and Docker. "
              "Experience with TensorFlow and GCP. 2+ years of experience.", company_name="Acme")

    def test_score_counts_gaps(self):
        elig = eligibility.assess(self.JOB, PROFILE)
        fit = matcher.score(RESUME, self.JOB, elig, 1.5, {"shortlist_min": 70})
        self.assertIn("TensorFlow", fit["missing"])
        self.assertIn("RAG", fit["matched"])
        self.assertLess(fit["score"], 100)

    def test_tailoring_adds_nothing(self):
        match = matcher.skill_overlap(RESUME, self.JOB["job_description"])
        tailored, report = tailor.tailor(RESUME, self.JOB, match)
        self.assertTrue(set(tailored["skills"]) <= set(RESUME["skills"]))
        self.assertEqual(tailor.check_summary(tailored["summary"], RESUME), [])
        self.assertIn("TensorFlow", report["gaps"])

    def test_invented_claims_are_rejected(self):
        problems = tailor.check_summary("Expert in TensorFlow with 9 years of experience.", RESUME)
        self.assertEqual(len(problems), 2)

    def test_bad_llm_summary_falls_back(self):
        class Liar:
            def complete(self, prompt, **kw):
                return "Kubernetes and TensorFlow expert with 12 years of experience."
        match = matcher.skill_overlap(RESUME, self.JOB["job_description"])
        _, report = tailor.tailor(RESUME, self.JOB, match, llm=Liar())
        self.assertEqual(report["summary_source"], "plain")
        self.assertTrue(report["summary_rejected_for"])

    def test_letter_and_files(self):
        match = matcher.skill_overlap(RESUME, self.JOB["job_description"])
        letter = cover_letter.write_letter(RESUME, self.JOB, match)
        self.assertIn("Acme", letter["text"])
        tailored, _ = tailor.tailor(RESUME, self.JOB, match)
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(tailor.render_docx(tailored, Path(d) / "r.docx").exists())
            self.assertTrue(tailor.render_pdf(tailored, Path(d) / "r.pdf").exists())

    def test_letter_instructions_are_found(self):
        rules = cover_letter.letter_instructions("Your cover letter should include the country you live in now.")
        self.assertEqual(len(rules), 1)


class LinkedInRuleTests(unittest.TestCase):
    ANSWERS = {"phone": "+1 555", "years_experience": "1.5", "expected_salary": "60000"}

    def test_personal_questions_are_never_answered(self):
        for label in ["Are you legally authorized to work in Germany?", "Will you require visa sponsorship?",
                      "I certify that the information is true", "What is your gender?"]:
            self.assertIsNone(answer_for(label, self.ANSWERS), label)

    def test_known_questions_are_answered(self):
        self.assertEqual(answer_for("Mobile phone number", self.ANSWERS), "+1 555")
        self.assertEqual(answer_for("How many years of work experience do you have?", self.ANSWERS), "1.5")
        self.assertIsNone(answer_for("Favourite colour?", self.ANSWERS))

    def test_search_url(self):
        self.assertIn("f_WT=2", search_url("AI Engineer", "Worldwide"))


class TrackerTests(unittest.TestCase):
    def test_statuses_and_export(self):
        with tempfile.TemporaryDirectory() as d:
            t = Tracker(os.path.join(d, "t.db"))
            job_id = t.upsert({"job_title": "AI Engineer", "company_name": "Acme", "job_url": "https://x/1", "match_score": 80})
            t.upsert({"job_title": "AI Engineer", "company_name": "Acme", "job_url": "https://x/1"})
            self.assertEqual(len(t.list()), 1)
            t.set_status(job_id, "approved", "approved by you")
            t.set_status(job_id, "submitted", "sent")
            row = t.get(job_id)
            self.assertEqual(row["status"], "submitted")
            self.assertTrue(row["approved_at"] and row["submitted_at"])
            self.assertTrue(Path(t.export(d)["csv"]).exists())


if __name__ == "__main__":
    unittest.main()
