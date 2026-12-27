"""
Job source adapters.

One small class per job API or feed. Each adapter returns job dicts shaped like
rows of the `jobs` table, with the full posting text (HTML stripped), so the
matcher and the resume tailoring read the real description.

Keys that start with "_" are transient hints for the filters in
jobflow/sources/filters.py and are never written to the database.
"""

import json
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from bs4 import BeautifulSoup

USER_AGENT = "JobFlow-Agent/1.0 (personal job search tool)"
MAX_DESCRIPTION_CHARS = 8000

_CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP"}
_CURRENCY_CODES = ("USD", "EUR", "GBP", "CAD", "AUD", "CHF", "SGD", "AED", "SAR")
_NOT_ANNUAL = re.compile(
    r"(/\s*|\bper\s+)(hour|hr|day|week|wk|month|mo)\b|\b(hourly|daily|weekly|monthly)\b", re.IGNORECASE
)


def make_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=30,
        follow_redirects=True,
    )


def html_to_text(html: Optional[str], limit: int = MAX_DESCRIPTION_CHARS) -> str:
    """Strip HTML tags from a posting and collapse whitespace."""
    if not html:
        return ""
    text = BeautifulSoup(html, "lxml").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def to_iso_date(value: Any) -> Optional[str]:
    """Convert a unix timestamp (seconds or milliseconds) or an ISO string to YYYY-MM-DD."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        try:
            seconds = float(value)
            if seconds > 1e11:
                seconds /= 1000.0
            return datetime.fromtimestamp(seconds, tz=timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            return None
    match = re.match(r"\d{4}-\d{2}-\d{2}", str(value))
    return match.group(0) if match else None


def parse_salary(text: Optional[str]) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """
    Parse free text such as '$90k - $120k' or '€60,000-80,000' into (min, max, currency).
    Numbers below 1000 are ignored: they are usually hourly rates or years, not annual pay.
    Hourly, daily, weekly and monthly pay yields no amounts.
    """
    if not text:
        return None, None, None
    currency = next((code for symbol, code in _CURRENCY_SYMBOLS.items() if symbol in text), None)
    if currency is None:
        upper = text.upper()
        currency = next((c for c in _CURRENCY_CODES if re.search(rf"\b{c}\b", upper)), None)

    if _NOT_ANNUAL.search(text):
        return None, None, currency

    amounts: List[float] = []
    for number, k_suffix in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([kK])?", text):
        # '35,3k' is 35.3 thousand: a comma before one or two digits is a decimal comma.
        if k_suffix and re.fullmatch(r"\d+,\d{1,2}", number):
            number = number.replace(",", ".")
        try:
            value = float(number.replace(",", ""))
        except ValueError:
            continue
        amounts.append(value * 1000 if k_suffix else value)
    amounts = [a for a in amounts if a >= 1000][:2]
    if not amounts:
        return None, None, currency
    return min(amounts), max(amounts), currency


def build_job(
    *,
    platform: str,
    country: str,
    job_title: str,
    company_name: Optional[str],
    job_description: str,
    application_url: str,
    location_type: str = "unknown",
    visa_sponsorship: bool = False,
    salary_min: Optional[float] = None,
    salary_max: Optional[float] = None,
    currency: Optional[str] = None,
    required_skills: Optional[List[str]] = None,
    posted_date: Optional[str] = None,
    raw: Optional[Dict[str, Any]] = None,
    location_restrictions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Build a job dict in the shape of the `jobs` table."""
    return {
        "id": str(uuid.uuid4()),
        "platform": platform,
        "country": country,
        "job_title": job_title.strip(),
        "company_name": (company_name or "Unknown Company").strip(),
        "job_description": job_description,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "currency": currency,
        "location_type": location_type,
        "visa_sponsorship": int(bool(visa_sponsorship)),
        "accommodation_provided": 0,
        "required_skills": json.dumps(required_skills or []),
        "application_url": application_url,
        "posted_date": posted_date or datetime.now(timezone.utc).date().isoformat(),
        "status": "new",
        "raw_data": json.dumps(raw) if raw is not None else None,
        "_location_restrictions": location_restrictions or [],
    }


class Source:
    """Base class: one subclass per job API."""

    name = ""  # stored in jobs.platform

    def __init__(self, client: httpx.Client):
        self.client = client
        self.delay = 1.0

    def options(self, config: Dict[str, Any]) -> Dict[str, Any]:
        opts = (config.get("source_options") or {}).get(self.name, {})
        self.delay = float(opts.get("delay", self.delay))
        return opts

    def pause(self) -> None:
        """Wait between two requests to the same API."""
        if self.delay > 0:
            time.sleep(self.delay)

    def get_json(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        response = self.client.get(url, params=params)
        response.raise_for_status()
        return response.json()

    def fetch(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        raise NotImplementedError
