"""
Tests for the job source adapters. Run from the project root:

    python -m unittest discover -s tests -t .

The fixtures below are synthetic: they follow the field names each API uses but hold no
real postings. `python -m jobflow.sources.check` tests the adapters against the live APIs.
"""

import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import httpx

from jobflow.agents.job_sources import JobSources
from jobflow.database import db
from jobflow.sources import ArbeitnowSource, HimalayasSource, RemotiveSource
from jobflow.sources.base import html_to_text, parse_salary, to_iso_date
from jobflow.sources.filters import is_eligible, title_matches

TIMESTAMP = 1765900000
TIMESTAMP_DATE = datetime.fromtimestamp(TIMESTAMP, tz=timezone.utc).date().isoformat()


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def arbeitnow_item(n, title, remote=True):
    return {
        "slug": f"job-{n}",
        "company_name": f"Acme {n} GmbH",
        "title": title,
        "description": f"<p>Build <b>ML</b> systems &amp; pipelines {n}.</p>",
        "remote": remote,
        "url": f"https://www.arbeitnow.com/jobs/companies/acme-{n}/job-{n}",
        "tags": ["Python", "Machine Learning"],
        "job_types": ["full time"],
        "location": "Berlin",
        "created_at": TIMESTAMP,
    }


def remotive_item(job_id, title, location, salary=""):
    return {
        "id": job_id,
        "url": f"https://remotive.com/remote-jobs/software-dev/job-{job_id}",
        "title": title,
        "company_name": f"RemoteCo {job_id}",
        "category": "Software Development",
        "tags": ["python", "ml"],
        "job_type": "full_time",
        "publication_date": "2026-12-15T10:00:00",
        "candidate_required_location": location,
        "salary": salary,
        "description": f"<p>Work on models {job_id}.</p>",
    }


def himalayas_item(n, title, restrictions, **extra):
    item = {
        "title": title,
        "companyName": f"HimCo {n}",
        "companySlug": f"himco-{n}",
        "excerpt": "Short summary.",
        "salaryPeriod": "annual",
        "employmentType": "Full Time",
        "minSalary": 60000,
        "maxSalary": 90000,
        "currency": "EUR",
        "seniority": ["Mid-level"],
        "timezoneRestrictions": [0, 1],
        "parentCategories": ["Engineering"],
        "expiryDate": TIMESTAMP + 5_000_000,
        "locationRestrictions": restrictions,
        "categories": ["Machine-Learning"],
        "description": f"<p>Ship LLM features {n}.</p>",
        "pubDate": TIMESTAMP,
        "applicationLink": f"https://himalayas.app/companies/himco-{n}/jobs/job-{n}",
        "guid": f"https://himalayas.app/companies/himco-{n}/jobs/job-{n}",
    }
    item.update(extra)
    return item


class HelperTests(unittest.TestCase):
    def test_html_to_text_strips_tags_and_entities(self):
        self.assertEqual(html_to_text("<p>Build <b>ML</b> &amp; AI</p><ul><li>Python</li></ul>"), "Build ML & AI Python")
        self.assertEqual(html_to_text(None), "")

    def test_parse_salary(self):
        self.assertEqual(parse_salary("$90k - $120k"), (90000, 120000, "USD"))
        self.assertEqual(parse_salary("€60,000-80,000"), (60000, 80000, "EUR"))
        self.assertEqual(parse_salary("60k-80k GBP"), (60000, 80000, "GBP"))
        self.assertEqual(parse_salary("Competitive"), (None, None, None))
        self.assertEqual(parse_salary("$50 - $70 / hour"), (None, None, "USD"))
        self.assertEqual(parse_salary("$35,3k- $52k"), (35300, 52000, "USD"))
        self.assertEqual(parse_salary("$3.5k–$5k/month"), (None, None, "USD"))

    def test_to_iso_date(self):
        self.assertEqual(to_iso_date(TIMESTAMP), TIMESTAMP_DATE)
        self.assertEqual(to_iso_date(TIMESTAMP * 1000), TIMESTAMP_DATE)
        self.assertEqual(to_iso_date("2026-12-15T10:00:00"), "2026-12-15")
        self.assertIsNone(to_iso_date(None))
        self.assertIsNone(to_iso_date("yesterday"))

    def test_title_matches_whole_words_only(self):
        include = ["AI", "ML", "machine learning"]
        exclude = ["senior", "lead", "head of"]
        self.assertTrue(title_matches("AI/ML Engineer", include, exclude))
        self.assertTrue(title_matches("Machine-Learning Engineer (m/f/d)", include, exclude))
        self.assertFalse(title_matches("Email Marketing Specialist", include, exclude))
        self.assertFalse(title_matches("Senior ML Engineer", include, exclude))
        self.assertFalse(title_matches("Head of AI", include, exclude))
        self.assertTrue(title_matches("Anything", [], []))

    def test_is_eligible(self):
        config = {}
        self.assertTrue(is_eligible({"_location_restrictions": []}, config))
        self.assertTrue(is_eligible({"_location_restrictions": ["Worldwide"]}, config))
        self.assertTrue(is_eligible({"_location_restrictions": ["Anywhere in the world"]}, config))
        self.assertFalse(is_eligible({"_location_restrictions": ["USA Only"]}, config))
        with mock.patch.dict(os.environ, {"APPLICANT_COUNTRY": "Norway"}):
            self.assertTrue(is_eligible({"_location_restrictions": ["Norway", "Sweden"]}, config))
            self.assertFalse(is_eligible({"_location_restrictions": ["United States"]}, config))


class AdapterTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch("jobflow.sources.base.time.sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_arbeitnow_follows_pages_and_normalizes(self):
        pages = {
            1: {"data": [arbeitnow_item(1, "Machine Learning Engineer"), arbeitnow_item(2, "Sales Manager", remote=False)],
                "links": {"next": "https://www.arbeitnow.com/api/job-board-api?page=2"}},
            2: {"data": [arbeitnow_item(3, "AI Engineer")], "links": {"next": None}},
        }
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=pages[int(request.url.params["page"])])

        config = {"country": "Germany", "source_options": {"arbeitnow": {"pages": 5, "visa_sponsorship": True, "delay": 0}}}
        jobs = ArbeitnowSource(client_for(handler)).fetch(config)

        self.assertEqual(len(jobs), 3)
        self.assertEqual([r.url.params["page"] for r in requests], ["1", "2"])
        self.assertTrue(all(r.url.params["visa_sponsorship"] == "true" for r in requests))

        first, second = jobs[0], jobs[1]
        self.assertEqual(first["platform"], "arbeitnow")
        self.assertEqual(first["country"], "Germany")
        self.assertEqual(first["job_title"], "Machine Learning Engineer")
        self.assertEqual(first["company_name"], "Acme 1 GmbH")
        self.assertEqual(first["application_url"], "https://www.arbeitnow.com/jobs/companies/acme-1/job-1")
        self.assertEqual(first["job_description"], "Build ML systems & pipelines 1.")
        self.assertEqual(first["location_type"], "remote")
        self.assertEqual(second["location_type"], "unknown")
        self.assertEqual(first["posted_date"], TIMESTAMP_DATE)
        self.assertEqual(first["status"], "new")
        self.assertEqual(first["visa_sponsorship"], 0)
        self.assertIn("Python", first["required_skills"])
        self.assertNotIn("description", first["raw_data"])
        self.assertIn('"_visa_filter_requested": true', first["raw_data"])

    def test_remotive_dedupes_queries_and_waits_between_calls(self):
        payloads = {
            "machine learning": [remotive_item(101, "ML Engineer", "Worldwide", "$90k - $120k"), remotive_item(102, "AI Engineer", "USA Only")],
            "ai engineer": [remotive_item(102, "AI Engineer", "USA Only"), remotive_item(103, "NLP Engineer", "")],
        }
        queries = []

        def handler(request):
            queries.append(request.url.params["search"])
            return httpx.Response(200, json={"job-count": 2, "jobs": payloads[request.url.params["search"]]})

        config = {"country": "Remote", "source_options": {"remotive": {"queries": ["machine learning", "ai engineer"], "limit": 50, "delay": 5}}}
        jobs = RemotiveSource(client_for(handler)).fetch(config)

        self.assertEqual(queries, ["machine learning", "ai engineer"])
        self.sleep.assert_called_once_with(5.0)
        self.assertEqual([j["job_title"] for j in jobs], ["ML Engineer", "AI Engineer", "NLP Engineer"])
        ml, usa_only, no_location = jobs
        self.assertEqual((ml["salary_min"], ml["salary_max"], ml["currency"]), (90000, 120000, "USD"))
        self.assertEqual(ml["location_type"], "remote")
        self.assertEqual(ml["country"], "Remote")
        self.assertEqual(ml["_location_restrictions"], ["Worldwide"])
        self.assertEqual(usa_only["_location_restrictions"], ["USA Only"])
        self.assertEqual(no_location["_location_restrictions"], [])
        self.assertEqual(ml["job_description"], "Work on models 101.")
        self.assertEqual(ml["posted_date"], "2026-12-15")

    def test_himalayas_feed_follows_the_cursor(self):
        responses = {
            None: {"nextCursor": "abc", "jobs": [
                himalayas_item(1, "Machine Learning Engineer", []),
                himalayas_item(2, "Data Scientist", ["United States"]),
            ]},
            "abc": {"jobs": [
                himalayas_item(3, "AI Engineer", [], description=""),
                himalayas_item(4, "ML Engineer", [], salaryPeriod="hourly"),
            ]},
        }
        cursors = []

        def handler(request):
            self.assertEqual(request.url.path, "/jobs/api")
            cursors.append(request.url.params.get("cursor"))
            return httpx.Response(200, json=responses[cursors[-1]])

        config = {"country": "Remote", "source_options": {"himalayas": {"pages": 10, "delay": 0}}}
        jobs = HimalayasSource(client_for(handler)).fetch(config)

        self.assertEqual(cursors, [None, "abc"])
        first, restricted, excerpt_only, hourly = jobs
        self.assertEqual(first["application_url"], "https://himalayas.app/companies/himco-1/jobs/job-1")
        self.assertEqual((first["salary_min"], first["salary_max"], first["currency"]), (60000, 90000, "EUR"))
        self.assertEqual(first["_location_restrictions"], [])
        self.assertEqual(restricted["_location_restrictions"], ["United States"])
        self.assertEqual(excerpt_only["job_description"], "Short summary.")
        self.assertEqual(first["posted_date"], TIMESTAMP_DATE)
        self.assertEqual((hourly["salary_min"], hourly["salary_max"], hourly["currency"]), (None, None, None))

    def test_himalayas_searches_each_query_and_dedupes(self):
        items = [himalayas_item(n, "AI Engineer", []) for n in (1, 2, 3)]
        results = {"machine learning": items[:2] + items[2:], "ai engineer": items[1:2]}
        seen = []

        def handler(request):
            self.assertEqual(request.url.path, "/jobs/api/search")
            params = dict(request.url.params)
            seen.append(params)
            start = (int(params["page"]) - 1) * 2
            found = results[params["q"]]
            return httpx.Response(200, json={"totalCount": len(found), "jobs": found[start:start + 2]})

        options = {"queries": ["machine learning", "ai engineer"], "pages": 5, "hide_ai_training": True, "delay": 0}
        config = {"country": "Remote", "source_options": {"himalayas": options}}
        with mock.patch.dict(os.environ, {"APPLICANT_COUNTRY": ""}):
            jobs = HimalayasSource(client_for(handler)).fetch(config)

        self.assertEqual(len(jobs), 3)
        self.assertEqual([(p["q"], p["page"]) for p in seen],
                         [("machine learning", "1"), ("machine learning", "2"), ("ai engineer", "1")])
        self.assertTrue(all(p["worldwide"] == "true" and p["ai_training"] == "hide" for p in seen))

        seen.clear()
        with mock.patch.dict(os.environ, {"APPLICANT_COUNTRY": "Norway"}):
            HimalayasSource(client_for(handler)).fetch(config)
        self.assertTrue(all(p["country"] == "Norway" and "worldwide" not in p for p in seen))


class JobSourcesRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(db, "DATABASE_PATH", os.path.join(tmp.name, "test.db")),
            mock.patch("jobflow.sources.base.time.sleep"),
            mock.patch.dict(os.environ, {"APPLICANT_COUNTRY": ""}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.failing_hosts = set()

    def handler(self, request):
        host = request.url.host
        if host in self.failing_hosts:
            return httpx.Response(500, json={"error": "boom"})
        if host == "www.arbeitnow.com":
            return httpx.Response(200, json={
                "data": [
                    arbeitnow_item(1, "Machine Learning Engineer"),
                    arbeitnow_item(2, "Senior ML Engineer"),
                    arbeitnow_item(3, "Sales Manager"),
                ],
                "links": {"next": None},
            })
        if host == "remotive.com":
            return httpx.Response(200, json={"jobs": [
                remotive_item(101, "AI Engineer", "Worldwide"),
                remotive_item(102, "ML Engineer", "USA Only"),
            ]})
        if host == "himalayas.app":
            return httpx.Response(200, json={"totalCount": 2, "jobs": [
                himalayas_item(1, "LLM Engineer", []),
                himalayas_item(2, "Data Scientist", ["Germany"]),
            ]})
        return httpx.Response(404)

    def run_sources(self, codes=("germany",)):
        return JobSources(client_for(self.handler)).run(list(codes))

    def test_run_filters_saves_and_dedupes(self):
        first = self.run_sources()
        self.assertEqual(first["germany"], {"fetched": 3, "kept": 1, "saved": 1, "errors": []})
        self.assertEqual(first["remote"], {"fetched": 4, "kept": 2, "saved": 2, "errors": []})

        rows = db.fetch_all("SELECT platform, job_title, status, job_description, raw_data FROM jobs ORDER BY platform")
        self.assertEqual([(r["platform"], r["job_title"]) for r in rows], [
            ("arbeitnow", "Machine Learning Engineer"),
            ("himalayas", "LLM Engineer"),
            ("remotive", "AI Engineer"),
        ])
        self.assertTrue(all(r["status"] == "new" and r["job_description"] and r["raw_data"] for r in rows))

        second = self.run_sources()
        self.assertEqual(second["germany"]["saved"], 0)
        self.assertEqual(second["remote"]["saved"], 0)
        self.assertEqual(db.fetch_one("SELECT COUNT(*) AS n FROM jobs")["n"], 3)

    def test_applicant_country_opens_restricted_remote_jobs(self):
        with mock.patch.dict(os.environ, {"APPLICANT_COUNTRY": "Germany"}):
            results = self.run_sources()
        self.assertEqual(results["remote"]["kept"], 3)
        self.assertEqual(results["remote"]["saved"], 3)

    def test_one_failing_source_does_not_stop_the_others(self):
        self.failing_hosts.add("remotive.com")
        results = self.run_sources()
        self.assertEqual(results["germany"]["saved"], 1)
        self.assertEqual(results["remote"]["saved"], 1)
        self.assertEqual(len(results["remote"]["errors"]), 1)
        self.assertTrue(results["remote"]["errors"][0].startswith("remotive:"))

    def test_country_without_api_sources_is_reported_and_remote_still_runs(self):
        results = self.run_sources(("uae",))
        self.assertIn("skipped", results["uae"])
        self.assertEqual(results["remote"]["saved"], 2)
        self.assertNotIn("germany", results)


if __name__ == "__main__":
    unittest.main()
