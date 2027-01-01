"""
Fit score between the base resume and one job, 0 to 100.

score = share of the skills the posting asks for that the resume backs up,
minus a penalty when the posting wants more years than the applicant has.
With an LLM available, its 0-100 judgement is averaged in, but the skill
overlap always counts for half, so a confident model cannot invent a fit.

Buckets (thresholds in configs/jobagent.json):
  apply  >= shortlist_min + 10 : the resume already fits; tailoring only reorders
  tailor >= shortlist_min      : about 80% fits; the summary and order are tailored to the gap
  skip   below shortlist_min
"""

import json
import logging
from typing import Any, Dict, Optional

from .skills import ordered, resume_skills, skills_in_text

logger = logging.getLogger(__name__)


def skill_overlap(resume: Dict[str, Any], job_text: str) -> Dict[str, Any]:
    wanted = skills_in_text(job_text)
    have = resume_skills(resume)
    matched = wanted & have
    missing = wanted - have
    coverage = (len(matched) / len(wanted)) if wanted else 0.0
    return {"wanted": ordered(wanted), "matched": ordered(matched), "missing": ordered(missing), "coverage": coverage}


def score(resume: Dict[str, Any], job: Dict[str, Any], eligibility: Dict[str, Any], years_mine: float,
          thresholds: Dict[str, Any], llm: Optional[Any] = None) -> Dict[str, Any]:
    text = f"{job.get('job_title', '')}\n{job.get('job_description', '')}"
    overlap = skill_overlap(resume, text)
    base = overlap["coverage"] * 100

    penalty = 0
    years = eligibility.get("years_required")
    if years is not None and years > years_mine:
        penalty = min(40, int(round((years - years_mine) * 10)))
    rule_score = max(0, round(base - penalty))

    llm_score = None
    if llm is not None:
        llm_score = _llm_score(llm, resume, job)
    final = rule_score if llm_score is None else round((rule_score + llm_score) / 2)

    shortlist_min = int(thresholds.get("shortlist_min", 70))
    if final >= shortlist_min + 10:
        bucket = "apply"
    elif final >= shortlist_min:
        bucket = "tailor"
    else:
        bucket = "skip"
    return {
        "score": final, "rule_score": rule_score, "llm_score": llm_score, "years_penalty": penalty,
        "bucket": bucket, **overlap,
    }


def _llm_score(llm: Any, resume: Dict[str, Any], job: Dict[str, Any]) -> Optional[int]:
    prompt = (
        "Score from 0 to 100 how well this candidate fits the job. Judge only from the resume facts. "
        "Answer JSON only: {\"score\": int, \"reason\": str}.\n\n"
        f"JOB: {job.get('job_title')} at {job.get('company_name')}\n{(job.get('job_description') or '')[:5000]}\n\n"
        f"RESUME: {json.dumps({k: resume.get(k) for k in ('summary', 'skills', 'experience', 'projects')})[:6000]}"
    )
    try:
        raw = llm.complete(prompt, json_mode=True, temperature=0.1)
        value = int(json.loads(raw)["score"])
        return max(0, min(100, value))
    except Exception as exc:
        logger.warning("LLM score failed, using the skill overlap alone: %s", exc)
        return None
