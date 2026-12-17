"""
Arbeitnow adapter (Germany).

Public JSON feed of jobs in Germany with a remote flag. No API key.
Terms: free for personal use, so it suits this personal tool.
https://www.arbeitnow.com/blog/job-board-api
"""

from typing import Any, Dict, List, Optional

from .base import Source, build_job, html_to_text, to_iso_date


class ArbeitnowSource(Source):
    name = "arbeitnow"
    URL = "https://www.arbeitnow.com/api/job-board-api"

    def fetch(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        opts = self.options(config)
        pages = int(opts.get("pages", 2))
        params: Dict[str, Any] = {}
        if opts.get("visa_sponsorship"):
            params["visa_sponsorship"] = "true"

        jobs: List[Dict[str, Any]] = []
        for page in range(1, pages + 1):
            if page > 1:
                self.pause()
            data = self.get_json(self.URL, params={**params, "page": page})
            items = data.get("data") or []
            for item in items:
                job = self.to_job(item, config, visa_filter=bool(params))
                if job:
                    jobs.append(job)
            if not items or not (data.get("links") or {}).get("next"):
                break
        return jobs

    def to_job(self, item: Dict[str, Any], config: Dict[str, Any], visa_filter: bool) -> Optional[Dict[str, Any]]:
        title, url = item.get("title"), item.get("url")
        if not title or not url:
            return None
        raw = {k: v for k, v in item.items() if k != "description"}
        raw["_visa_filter_requested"] = visa_filter
        explicit_visa = item.get("visa_sponsorship")
        return build_job(
            platform=self.name,
            country=config.get("country", "Germany"),
            job_title=title,
            company_name=item.get("company_name"),
            job_description=html_to_text(item.get("description")),
            application_url=url,
            location_type="remote" if item.get("remote") else "unknown",
            visa_sponsorship=bool(explicit_visa) if explicit_visa is not None else False,
            required_skills=item.get("tags") or [],
            posted_date=to_iso_date(item.get("created_at")),
            raw=raw,
        )
