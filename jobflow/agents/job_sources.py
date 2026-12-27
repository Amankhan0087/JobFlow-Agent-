"""
JobFlow Job Sources Agent
Fetches real job postings from official APIs and public feeds (see jobflow/sources),
filters them with the rules in the country config and saves them to the jobs table.
Replaces the HTML scraping in job_scraper.py, which stored one-line made-up descriptions.
"""

import logging
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from jobflow.database.db import fetch_all, init_db, insert_row
from jobflow.sources import SOURCES
from jobflow.sources.base import make_client
from jobflow.sources.filters import filter_jobs, load_configs

logger = logging.getLogger(__name__)


def save_jobs(jobs: List[Dict[str, Any]]) -> int:
    """
    Save jobs, skipping ones already stored (same URL, or same company and title).
    Keys that start with "_" are filter hints and are not stored. Returns the number saved.
    """
    saved = 0
    for job in jobs:
        record = {k: v for k, v in job.items() if not k.startswith("_")}
        url = record.get("application_url")
        if url and fetch_all("SELECT id FROM jobs WHERE application_url = ?", (url,)):
            continue
        if fetch_all(
            "SELECT id FROM jobs WHERE LOWER(company_name) = ? AND LOWER(job_title) = ?",
            (record["company_name"].lower(), record["job_title"].lower()),
        ):
            continue
        insert_row("jobs", record)
        saved += 1
    return saved


class JobSources:
    """Runs the API sources listed in each country config."""

    def __init__(self, client: Optional[httpx.Client] = None):
        self._client = client

    def run(self, country_codes: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """
        Fetch, filter and save jobs. Returns, per country config, how many jobs were
        fetched, kept after filtering and newly saved, plus any per-source errors.
        """
        init_db()
        requested = list(country_codes) if country_codes else None
        configs = load_configs(requested)
        client = self._client or make_client()
        results: Dict[str, Any] = {}
        try:
            for code, config in configs.items():
                results[code] = self._run_country(client, config)
        finally:
            if self._client is None:
                client.close()

        for code in requested or []:
            if code.lower() not in configs:
                results[code.lower()] = {"skipped": "no API sources configured for this country yet"}
        total = sum(r.get("saved", 0) for r in results.values())
        logger.info(f"Job sources complete. Total new jobs saved: {total}")
        return results

    def _run_country(self, client: httpx.Client, config: Dict[str, Any]) -> Dict[str, Any]:
        fetched = kept = saved = 0
        errors: List[str] = []
        for name in config["sources"]:
            source_class = SOURCES.get(name)
            if source_class is None:
                errors.append(f"{name}: unknown source")
                continue
            try:
                jobs = source_class(client).fetch(config)
            except Exception as e:
                logger.error(f"Source {name} failed: {e}")
                errors.append(f"{name}: {e}")
                continue
            matching = filter_jobs(jobs, config)
            new = save_jobs(matching)
            logger.info(f"{name}: fetched {len(jobs)}, kept {len(matching)}, saved {new}")
            fetched += len(jobs)
            kept += len(matching)
            saved += new
        return {"fetched": fetched, "kept": kept, "saved": saved, "errors": errors}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(JobSources().run())
