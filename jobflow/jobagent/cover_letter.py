"""
Cover letter for one job, from resume facts only.

If the posting says what the letter must contain (for example "include the country
you live in" or a keyword), those lines are passed to the LLM and checked for. A
letter that names a skill or number the resume does not have is replaced by the
plain letter built from resume bullets.
"""

import logging
import re
from typing import Any, Dict, List, Optional

from .skills import join_phrases, skills_in_text
from .tailor import check_summary

logger = logging.getLogger(__name__)

INSTRUCTION = re.compile(r"[^.]*\b(?:cover letter|application)\b[^.]*\b(?:should|must|include|mention)\b[^.]*\.", re.I)


def letter_instructions(description: str) -> List[str]:
    return [m.group(0).strip() for m in INSTRUCTION.finditer(description or "")][:3]


def _sentence(text: str) -> str:
    text = text.strip().rstrip(".")
    return text[0].lower() + text[1:] if text else text


def _evidence(resume: Dict[str, Any], wanted: set, count: int = 2) -> List[str]:
    """The strongest bullets for this job: at most one per employer, then a project. Measured results rank higher."""
    picks = []
    for role in resume.get("experience", []):
        best = max(role.get("responsibilities", []) or [""],
                   key=lambda b: (len(skills_in_text(b) & wanted) + (1 if re.search(r"\d", b) else 0), -len(b)))
        if best:
            where = ("As a freelance AI engineer" if role.get("company", "").lower() in ("independent", "freelance", "self-employed")
                     else f"At {role['company']}")
            picks.append((len(skills_in_text(best) & wanted) + (1 if re.search(r"\d", best) else 0),
                          f"{where}, I {_sentence(best)}."))
    picks.sort(key=lambda t: t[0], reverse=True)
    lines = [text for _, text in picks[:count]]
    projects = sorted(resume.get("projects", []), reverse=True,
                      key=lambda p: len(skills_in_text(p.get("description", "") + " " + " ".join(p.get("technologies", []))) & wanted))
    if projects:
        p = projects[0]
        name = p["name"].split(":")[0]
        lines.append(f"On my own, I built {name}, a {_sentence(p['description'])}.")
    return lines


def plain_letter(resume: Dict[str, Any], job: Dict[str, Any], match: Dict[str, Any]) -> str:
    wanted = set(match.get("wanted", []))
    evidence = _evidence(resume, wanted)
    focus = join_phrases(match.get("matched", [])) or "LLM applications"
    company = job.get("company_name", "your team")
    title = job.get("job_title", "this role")
    body = [
        f"Dear {company} hiring team,",
        f"I'm applying for the {title} role. I'm an AI engineer in {resume.get('location', '')}, and {focus} "
        "are the core of what I build.",
        " ".join(evidence),
        "I work remotely with teams across time zones and keep regular overlap hours. "
        f"My projects are on GitHub at {resume.get('github', '')}, and I'd be glad to walk you through any of them on a call.",
        "Thank you for your time,",
        resume.get("name", ""),
    ]
    return "\n\n".join(p for p in body if p.strip())


def write_letter(resume: Dict[str, Any], job: Dict[str, Any], match: Dict[str, Any], llm: Optional[Any] = None) -> Dict[str, Any]:
    rules = letter_instructions(job.get("job_description", ""))
    if llm is not None:
        prompt = (
            "Write a cover letter (170 to 230 words, 4 short paragraphs, first person, plain and specific, no cliches, "
            "no dashes) for this job. Use ONLY facts in the resume; do not add any skill, tool, number or claim it "
            "does not have. Open with why this role, then two concrete pieces of evidence from the resume that match "
            "the job, then availability for remote work across time zones. Sign with the candidate's name.\n"
            + (("The posting asks: " + " ".join(rules) + "\n") if rules else "")
            + f"\nJOB: {job.get('job_title')} at {job.get('company_name')}\n{(job.get('job_description') or '')[:3500]}\n"
            f"\nRESUME: {resume}"[:9000]
        )
        try:
            text = llm.complete(prompt, temperature=0.4).strip()
            problems = check_summary(text, resume)
            if not problems:
                return {"text": text, "source": "llm", "instructions": rules, "rejected_for": []}
            logger.warning("LLM letter rejected: %s", problems)
            return {"text": plain_letter(resume, job, match), "source": "plain", "instructions": rules,
                    "rejected_for": problems}
        except Exception as exc:
            logger.warning("LLM letter failed: %s", exc)
    return {"text": plain_letter(resume, job, match), "source": "plain", "instructions": rules, "rejected_for": []}
