"""
Himalayas adapter (worldwide remote jobs).

Public JSON API, no key needed (a free key raises the rate limit). Data refreshes
daily. Terms: credit Himalayas and use its applicationLink for every Apply.
https://himalayas.app/docs/remote-jobs-api
"""

from typing import Any, Dict, List, Optional

from .base import Source, build_job, html_to_text, to_iso_date


class HimalayasSource(Source):
    name = "himalayas"
    URL = "https://himalayas.app/jobs/api"

    def fetch(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        opts = self.options(config)
        limit = int(opts.get("limit", 20))
        pages = int(opts.get("pages", 5))

        jobs: List[Dict[str, Any]] = []
        offset = 0
        for page in range(pages):
            if page:
                self.pause()
            data = self.get_json(self.URL, params={"limit": limit, "offset": offset})
            items = data.get("jobs") or []
            if not items:
                break
            for item in items:
                job = self.to_job(item, config)
                if job:
                    jobs.append(job)
            # Advance by what the API actually returned: it may cap `limit` below what we asked for.
            offset += len(items)
            total = data.get("totalCount")
            if isinstance(total, int) and offset >= total:
                break
        return jobs

    def to_job(self, item: Dict[str, Any], config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        title = item.get("title")
        url = item.get("applicationLink") or item.get("guid")
        if not title or not url:
            return None
        description = html_to_text(item.get("description")) or html_to_text(item.get("excerpt"))
        return build_job(
            platform=self.name,
            country=config.get("country", "Remote"),
            job_title=title,
            company_name=item.get("companyName"),
            job_description=description,
            application_url=url,
            location_type="remote",
            salary_min=item.get("minSalary"),
            salary_max=item.get("maxSalary"),
            currency=item.get("currency"),
            required_skills=item.get("categories") or [],
            posted_date=to_iso_date(item.get("pubDate")),
            raw={k: v for k, v in item.items() if k not in ("description", "excerpt")},
            # An empty list means Himalayas lists the job as open worldwide.
            location_restrictions=[str(r) for r in (item.get("locationRestrictions") or [])],
        )
