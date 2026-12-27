"""
Himalayas adapter (worldwide remote jobs).

Public JSON API, no key needed (a free key raises the rate limit). Data refreshes
daily. Terms: credit Himalayas and use its applicationLink for every Apply.
https://himalayas.app/docs/remote-jobs-api
"""

import os
from typing import Any, Dict, List, Optional

from .base import Source, build_job, html_to_text, to_iso_date


class HimalayasSource(Source):
    name = "himalayas"
    URL = "https://himalayas.app/jobs/api"
    SEARCH_URL = "https://himalayas.app/jobs/api/search"

    def fetch(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        With `queries` set, search for each one: the full feed covers every profession,
        so few of its jobs are AI/ML. Without queries, read the newest jobs in the feed.
        """
        opts = self.options(config)
        pages = int(opts.get("pages", 3))
        queries = opts.get("queries") or []
        items = self._search(queries, pages, opts) if queries else self._browse(pages)
        return [job for job in (self.to_job(item, config) for item in items) if job]

    def _search(self, queries: List[str], pages: int, opts: Dict[str, Any]) -> List[Dict[str, Any]]:
        base: Dict[str, Any] = {"sort": "recent"}
        # `country` returns jobs open to that country plus worldwide ones.
        applicant = os.getenv("APPLICANT_COUNTRY", "").strip()
        if applicant:
            base["country"] = applicant
        else:
            base["worldwide"] = "true"
        if opts.get("hide_ai_training"):
            base["ai_training"] = "hide"

        found: Dict[str, Dict[str, Any]] = {}
        requests = 0
        for query in queries:
            fetched = 0
            for page in range(1, pages + 1):
                if requests:
                    self.pause()
                requests += 1
                data = self.get_json(self.SEARCH_URL, params={**base, "q": query, "page": page})
                items = data.get("jobs") or []
                for item in items:
                    found.setdefault(item.get("guid") or item.get("applicationLink"), item)
                fetched += len(items)
                total = data.get("totalCount")
                if not items or (isinstance(total, int) and fetched >= total):
                    break
        return list(found.values())

    def _browse(self, pages: int) -> List[Dict[str, Any]]:
        jobs: List[Dict[str, Any]] = []
        params: Dict[str, Any] = {"limit": 20}  # the API's maximum
        for page in range(pages):
            if page:
                self.pause()
            data = self.get_json(self.URL, params=params)
            jobs.extend(data.get("jobs") or [])
            if not data.get("nextCursor"):
                break
            params = {**params, "cursor": data["nextCursor"]}
        return jobs

    def to_job(self, item: Dict[str, Any], config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        title = item.get("title")
        url = item.get("applicationLink") or item.get("guid")
        if not title or not url:
            return None
        description = html_to_text(item.get("description")) or html_to_text(item.get("excerpt"))
        # Salaries can be hourly, weekly or monthly; only annual figures are comparable.
        annual = (item.get("salaryPeriod") or "annual") == "annual"
        return build_job(
            platform=self.name,
            country=config.get("country", "Remote"),
            job_title=title,
            company_name=item.get("companyName"),
            job_description=description,
            application_url=url,
            location_type="remote",
            salary_min=item.get("minSalary") if annual else None,
            salary_max=item.get("maxSalary") if annual else None,
            currency=item.get("currency") if annual else None,
            required_skills=item.get("categories") or [],
            posted_date=to_iso_date(item.get("pubDate")),
            raw={k: v for k, v in item.items() if k not in ("description", "excerpt")},
            # An empty list means Himalayas lists the job as open worldwide.
            location_restrictions=[str(r) for r in (item.get("locationRestrictions") or [])],
        )
