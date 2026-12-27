"""
Remotive adapter (worldwide remote jobs).

Public JSON API, no key. Terms to respect:
- call it only a few times a day (more than 2 calls a minute is blocked), so a
  run makes one call per query and waits between them;
- jobs are delayed by 24 hours;
- credit Remotive and link back to its job page (we store that page as the job URL).

In a live check (December 2026) `search` was ignored: two different queries returned
the same jobs. So the config sets no queries and the title filter does the matching.
https://remotive.com/remote-jobs/api
"""

from typing import Any, Dict, List, Optional

from .base import Source, build_job, html_to_text, parse_salary, to_iso_date


class RemotiveSource(Source):
    name = "remotive"
    URL = "https://remotive.com/api/remote-jobs"

    def __init__(self, client):
        super().__init__(client)
        self.delay = 31.0

    def fetch(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        opts = self.options(config)
        limit = int(opts.get("limit", 100))
        queries = opts.get("queries") or [None]

        seen = set()
        jobs: List[Dict[str, Any]] = []
        for index, query in enumerate(queries):
            if index:
                self.pause()
            params: Dict[str, Any] = {"limit": limit}
            if opts.get("category"):
                params["category"] = opts["category"]
            if query:
                params["search"] = query
            data = self.get_json(self.URL, params=params)
            for item in data.get("jobs") or []:
                if item.get("id") in seen:
                    continue
                seen.add(item.get("id"))
                job = self.to_job(item, config)
                if job:
                    jobs.append(job)
        return jobs

    def to_job(self, item: Dict[str, Any], config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        title, url = item.get("title"), item.get("url")
        if not title or not url:
            return None
        salary_min, salary_max, currency = parse_salary(item.get("salary"))
        location = (item.get("candidate_required_location") or "").strip()
        return build_job(
            platform=self.name,
            country=config.get("country", "Remote"),
            job_title=title,
            company_name=item.get("company_name"),
            job_description=html_to_text(item.get("description")),
            application_url=url,
            location_type="remote",
            salary_min=salary_min,
            salary_max=salary_max,
            currency=currency,
            required_skills=item.get("tags") or [],
            posted_date=to_iso_date(item.get("publication_date")),
            raw={k: v for k, v in item.items() if k != "description"},
            location_restrictions=[location] if location else [],
        )
