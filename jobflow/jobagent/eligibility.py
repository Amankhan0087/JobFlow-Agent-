"""
Rules that read a posting's text: where applicants may live, visa sponsorship,
whether the role is paid, seniority and years of experience asked for.

Everything here is plain text matching, so it is fast, free and testable. The
result lists the reason for every decision so the shortlist can show it.
"""

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional

OPEN_WORLDWIDE = [
    "worldwide", "anywhere in the world", "work from anywhere", "all countries",
    "any country", "global", "globally", "open to candidates from all",
]
OPEN_REGIONS = ["emea", "apac", "asia", "south asia", "middle east", "pakistan", "gmt+5", "pkt"]

RESIDENCY_LOCKS = [
    r"must (?:be|reside|live) (?:located |based )?in the (?:us|u\.s\.|united states|uk|united kingdom|eu|european union)",
    r"(?:us|u\.s\.|usa|united states|uk|canada|eu)[- ]only",
    r"authori[sz]ed to work in the (?:us|u\.s\.|united states|uk|united kingdom|eu|european union|canada)",
    r"(?:us|u\.s\.) citizens?(?:hip)? (?:required|only)",
    r"security clearance",
    r"must be a (?:us|u\.s\.|uk|canadian) (?:citizen|resident)",
    r"latam (?:only|100% remote)",
    r"remote[, ]+(?:within|in) (?:the )?(?:us|u\.s\.|usa|united states|uk|canada|germany|europe|eu)\b",
]

VISA_YES = [
    r"visa sponsorship (?:is )?(?:available|provided|offered)", r"we (?:can |will |do )?sponsor",
    r"sponsor(?:ship)? (?:for |of )?(?:your |work )?visa", r"relocation (?:support|package|assistance)",
    r"blue card", r"skilled worker visa",
]
VISA_NO = [
    r"(?:no|not|unable to|cannot|can't|won't|will not) (?:offer |provide )?(?:visa )?sponsor",
    r"without (?:visa )?sponsorship", r"sponsorship is not available",
]

UNPAID = [r"\bunpaid\b", r"\bvolunteer\b", r"equity[- ]only", r"no salary", r"commission[- ]only"]
PAID_HINTS = [r"\$\s?\d", r"€\s?\d", r"£\s?\d", r"\b(?:usd|eur|gbp)\b", r"salary", r"compensation", r"per (?:hour|month|year)"]

SENIOR_TITLE = re.compile(r"\b(senior|sr\.?|staff|principal|lead|head of|director|manager|vp|architect)\b", re.I)
YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(?:\d{1,2}\s*)?\+?\s*years?", re.I)


def _any(patterns: List[str], text: str) -> Optional[str]:
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return match.group(0)
    return None


def years_required(text: str) -> Optional[int]:
    """
    Years of experience the posting asks for: the largest 'N years' figure that sits near
    the word experience ('2-4 years' counts as 2, '4+ years ... and 3+ years ML' as 4), or None.
    """
    found = []
    for match in YEARS.finditer(text):
        window = text[max(0, match.start() - 60): match.end() + 60].lower()
        if "experience" in window or "industry" in window:
            value = int(match.group(1))
            if 0 < value <= 20:
                found.append(value)
    return max(found) if found else None


DEADLINE = re.compile(r"apply before[: ]+([A-Z][a-z]{2,8}\.? \d{1,2},? \d{4}|\d{4}-\d{2}-\d{2})", re.I)


def closing_date(text: str) -> Optional[date]:
    match = DEADLINE.search(text or "")
    if not match:
        return None
    raw = match.group(1).replace(",", "").replace(".", "")
    for fmt in ("%Y-%m-%d", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def assess(job: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Read one posting and say whether it is open to the applicant.

    job: job_title, job_description, location (free text), salary text fields optional.
    profile: applicant_country, years_experience, needs_visa (bool), accept_senior (bool).
    """
    title = job.get("job_title", "")
    text = " ".join(str(job.get(k) or "") for k in ("job_title", "location", "job_description"))
    low = text.lower()
    reasons: List[str] = []

    country = (profile.get("applicant_country") or "").lower()
    open_world = _any([re.escape(t) for t in OPEN_WORLDWIDE], low)
    open_region = _any([rf"\b{re.escape(t)}\b" for t in OPEN_REGIONS + ([country] if country else [])], low)
    lock = _any(RESIDENCY_LOCKS, low)

    visa_no = _any(VISA_NO, low)
    visa_yes = None if visa_no else _any(VISA_YES, low)

    if lock and not (open_world or open_region):
        region_ok = bool(visa_yes)
        reasons.append(f"location locked ('{lock}')" + (", but offers visa sponsorship" if visa_yes else ""))
    elif open_world or open_region:
        region_ok = True
        reasons.append(f"open to '{open_world or open_region}'")
    else:
        region_ok = None  # not stated: check by hand
        reasons.append("where applicants may live is not stated")

    unpaid = _any(UNPAID, low)
    paid = False if unpaid else (True if _any(PAID_HINTS, low) or job.get("salary_min") else None)
    if unpaid:
        reasons.append(f"not paid ('{unpaid}')")

    years = years_required(job.get("job_description") or "")
    mine = float(profile.get("years_experience") or 0)
    too_senior = False
    if years is not None and years > mine + 1.5:
        too_senior = True
        reasons.append(f"asks for {years}+ years")
    if SENIOR_TITLE.search(title) and not profile.get("accept_senior"):
        too_senior = True
        reasons.append("senior title")

    today = profile.get("today") or date.today()
    closes = closing_date(text)
    closed = bool(closes and closes < today)
    if closed:
        reasons.append(f"closed on {closes.isoformat()}")
    stale = False
    try:
        posted = datetime.strptime(str(job.get("posted_date"))[:10], "%Y-%m-%d").date()
        stale = (today - posted).days > int(profile.get("max_age_days", 45))
        if stale and not closed:
            reasons.append(f"posted {posted.isoformat()}, check it is still open")
    except ValueError:
        pass

    return {
        "closed": closed,
        "stale": stale,
        "region_ok": region_ok,
        "visa_sponsorship": bool(visa_yes),
        "visa_refused": bool(visa_no),
        "paid": paid,
        "years_required": years,
        "too_senior": too_senior,
        "reasons": reasons,
    }
