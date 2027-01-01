"""
Company check: is the employer well established?

Facts come, in this order, from:
1. configs/companies.json (facts you or the agent confirmed by hand),
2. the job source itself (some feeds give founding year and size),
3. Wikidata, a free public database (founding date P571, employees P1128).

A company counts as established when it was founded at least `min_age_years` ago
or has at least `min_employees` staff. A younger company is still allowed when it is
in one of `startup_ok_countries` (Germany and the rest of Europe by default) and the
posting is paid. When no source knows the company, the verdict is "unverified", so the
shortlist tells you to look it up instead of silently dropping the job.
"""

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

CONFIG_PATH = Path(os.getenv("JOBAGENT_COMPANIES") or Path(__file__).parent.parent / "configs" / "companies.json")
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
USER_AGENT = "JobFlow-Agent/1.0 (personal job search tool)"

EUROPE = [
    "germany", "netherlands", "france", "spain", "portugal", "ireland", "poland", "sweden",
    "denmark", "finland", "norway", "austria", "switzerland", "belgium", "italy", "czech",
    "estonia", "lithuania", "latvia", "romania", "greece", "united kingdom", "uk", "europe",
]


@dataclass
class CompanyFacts:
    name: str
    founded: Optional[int] = None
    employees: Optional[int] = None
    country: Optional[str] = None
    source: str = "unknown"
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _load_overrides(path: Path = CONFIG_PATH) -> Dict[str, Dict[str, Any]]:
    if not path.exists():
        return {}
    with open(path) as f:
        data = json.load(f)
    return {k.lower(): v for k, v in data.items()}


def _http_get_json(url: str, params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        import httpx
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20) as client:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
    except ImportError:
        import urllib.parse
        import urllib.request
        request = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode())


def _claim_year(claims: Dict[str, Any], prop: str) -> Optional[int]:
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        match = re.match(r"[+-]?(\d{4})", str(value.get("time", "")))
        if match:
            return int(match.group(1))
    return None


def _claim_amount(claims: Dict[str, Any], prop: str) -> Optional[int]:
    best = None
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        try:
            amount = int(float(str(value.get("amount", "")).lstrip("+")))
        except ValueError:
            continue
        best = amount if best is None else max(best, amount)
    return best


def lookup_wikidata(name: str, get_json=_http_get_json) -> Optional[CompanyFacts]:
    """Search Wikidata for a company by name. Returns None when nothing that looks like a company is found."""
    search = get_json(WIKIDATA_API, {
        "action": "wbsearchentities", "search": name, "language": "en", "type": "item", "limit": 5, "format": "json",
    })
    candidates = [c for c in search.get("search", []) if c.get("label", "").lower() == name.lower()]
    candidates = candidates or search.get("search", [])[:1]
    if not candidates:
        return None
    ids = "|".join(c["id"] for c in candidates)
    entities = get_json(WIKIDATA_API, {"action": "wbgetentities", "ids": ids, "props": "claims|descriptions", "format": "json"})
    for entity_id in ids.split("|"):
        entity = entities.get("entities", {}).get(entity_id, {})
        claims = entity.get("claims", {})
        description = entity.get("descriptions", {}).get("en", {}).get("value", "")
        founded = _claim_year(claims, "P571")
        employees = _claim_amount(claims, "P1128")
        if founded or employees:
            return CompanyFacts(name=name, founded=founded, employees=employees, source="wikidata",
                                notes=[description] if description else [])
    return None


def get_facts(name: str, from_source: Optional[Dict[str, Any]] = None, use_web: bool = True,
              overrides: Optional[Dict[str, Dict[str, Any]]] = None) -> CompanyFacts:
    overrides = _load_overrides() if overrides is None else overrides
    known = overrides.get(name.lower())
    if known:
        return CompanyFacts(name=name, founded=known.get("founded"), employees=known.get("employees"),
                            country=known.get("country"), source=known.get("source", "companies.json"),
                            notes=known.get("notes", []))
    if from_source and (from_source.get("founded") or from_source.get("employees")):
        return CompanyFacts(name=name, founded=from_source.get("founded"), employees=from_source.get("employees"),
                            country=from_source.get("country"), source=from_source.get("source", "job source"))
    if use_web:
        try:
            facts = lookup_wikidata(name)
            if facts:
                return facts
        except Exception as exc:  # network errors must not stop the shortlist
            return CompanyFacts(name=name, source="unknown", notes=[f"lookup failed: {exc}"])
    return CompanyFacts(name=name)


def verdict(facts: CompanyFacts, paid: Optional[bool], rules: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    """Return {'status': 'established' | 'startup_ok' | 'too_young' | 'unverified', 'reason': str}."""
    today = today or date.today()
    min_age = int(rules.get("min_age_years", 5))
    min_staff = int(rules.get("min_employees", 50))
    startup_countries = [c.lower() for c in rules.get("startup_ok_countries", EUROPE)]

    age = today.year - facts.founded if facts.founded else None
    if (age is not None and age >= min_age) or (facts.employees and facts.employees >= min_staff):
        parts = []
        if age is not None:
            parts.append(f"founded {facts.founded} ({age} years)")
        if facts.employees:
            parts.append(f"{facts.employees:,} staff")
        return {"status": "established", "reason": ", ".join(parts) + f" [{facts.source}]"}
    if age is None and not facts.employees:
        return {"status": "unverified", "reason": "no founding year or size found, check by hand"}
    in_europe = (facts.country or "").lower() in startup_countries
    if in_europe and paid:
        return {"status": "startup_ok", "reason": f"young company in {facts.country}, paid role"}
    return {"status": "too_young", "reason": f"founded {facts.founded}, under {min_age} years" if facts.founded
            else f"only {facts.employees} staff"}
