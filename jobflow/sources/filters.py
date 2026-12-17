"""
Filters applied to fetched jobs before they are saved.

Rules come from the country config (title_keywords, exclude_title_keywords,
eligible_locations) with AI/ML defaults. Where the applicant lives is read from
the APPLICANT_COUNTRY environment variable (set it in .env), so no personal
detail is stored in the repository.
"""

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

CONFIG_DIR = Path(__file__).parent.parent / "configs"

DEFAULT_TITLE_KEYWORDS = [
    "AI", "ML", "machine learning", "artificial intelligence", "deep learning",
    "data scientist", "NLP", "LLM", "generative", "computer vision", "MLOps",
]
DEFAULT_EXCLUDE_TITLE_KEYWORDS = [
    "senior", "staff", "principal", "lead", "head of", "director", "manager", "vp",
]
DEFAULT_ELIGIBLE_LOCATIONS = ["worldwide", "anywhere", "global"]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[-_/]", " ", text.lower())).strip()


def title_matches(title: str, include: Iterable[str], exclude: Iterable[str]) -> bool:
    """True when the title has an include term (or none are set) and no exclude term. Whole words only."""
    normalized = _normalize(title)

    def has(term: str) -> bool:
        return re.search(r"(?<!\w)" + re.escape(_normalize(term)) + r"(?!\w)", normalized) is not None

    if any(has(term) for term in exclude):
        return False
    include = list(include)
    return not include or any(has(term) for term in include)


def is_eligible(job: Dict[str, Any], config: Dict[str, Any]) -> bool:
    """
    A remote post that names where applicants must live is kept only if it says worldwide
    (or similar) or names the applicant's country. A post with no restriction is kept.
    """
    restrictions = [r.lower() for r in job.get("_location_restrictions") or [] if r]
    if not restrictions:
        return True
    terms = [t.lower() for t in config.get("eligible_locations", DEFAULT_ELIGIBLE_LOCATIONS)]
    applicant = os.getenv("APPLICANT_COUNTRY", "").strip().lower()
    if applicant:
        terms.append(applicant)
    return any(term in restriction for restriction in restrictions for term in terms)


def filter_jobs(jobs: List[Dict[str, Any]], config: Dict[str, Any]) -> List[Dict[str, Any]]:
    include = config.get("title_keywords", DEFAULT_TITLE_KEYWORDS)
    exclude = config.get("exclude_title_keywords", DEFAULT_EXCLUDE_TITLE_KEYWORDS)
    return [
        job for job in jobs
        if title_matches(job["job_title"], include, exclude) and is_eligible(job, config)
    ]


def load_configs(country_codes: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, Any]]:
    """
    Load country configs that list API `sources`. Requested codes match case-insensitively;
    configs marked "always" (worldwide remote) run on every request.
    """
    wanted = {c.lower() for c in country_codes} if country_codes else None
    configs: Dict[str, Dict[str, Any]] = {}
    for path in sorted(CONFIG_DIR.glob("country_*.json")):
        code = path.stem[len("country_"):]
        with open(path) as f:
            config = json.load(f)
        if not config.get("sources"):
            continue
        if wanted is None or code in wanted or config.get("always"):
            configs[code] = config
    return configs
