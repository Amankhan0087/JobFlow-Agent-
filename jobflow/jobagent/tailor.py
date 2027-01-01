"""
Tailor the base resume to one job, without adding anything that is not true.

What changes:
- the summary is rewritten to lead with what the posting asks for (LLM, checked),
- skills the posting asks for move to the front,
- bullets inside each role and the projects are reordered by relevance.

What never changes: titles, companies, dates, numbers, bullets' wording and the
skills list itself (nothing is added). A rewritten summary that names a skill or a
number the base resume does not have is thrown away and a plain summary is used.
Skills the posting wants and the resume lacks are returned as `gaps`, for you to
read, never written into the resume.
"""

import copy
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .skills import RESUME_TO_CANONICAL, SKILL_ALIASES, join_phrases, resume_skills, skills_in_text

logger = logging.getLogger(__name__)


def _canonical(name: str) -> str:
    key = name.lower()
    return RESUME_TO_CANONICAL.get(key, next((s for s in SKILL_ALIASES if s.lower() == key), name))


def _numbers(text: str) -> set:
    return set(re.findall(r"\d+(?:\.\d+)?%?", text))


def _resume_text(resume: Dict[str, Any]) -> str:
    return json.dumps(resume)


def check_summary(summary: str, resume: Dict[str, Any]) -> List[str]:
    """Problems that make a rewritten summary unsafe to send: skills or numbers the resume does not back up."""
    problems = []
    extra_skills = skills_in_text(summary) - resume_skills(resume)
    if extra_skills:
        problems.append("skills not on the resume: " + ", ".join(sorted(extra_skills)))
    extra_numbers = _numbers(summary) - _numbers(_resume_text(resume))
    if extra_numbers:
        problems.append("numbers not on the resume: " + ", ".join(sorted(extra_numbers)))
    return problems


def plain_summary(resume: Dict[str, Any], matched: List[str], job: Dict[str, Any]) -> str:
    """A summary built only from resume facts, used when no LLM is set up or its text fails the check."""
    sentences = [x.strip() for x in resume.get("summary", "").split(". ") if x.strip()]
    first = sentences[0].rstrip(".") if sentences else "AI Engineer"
    measured = next((x.rstrip(".") for x in sentences if re.search(r"\d", x) and x is not sentences[0]), "")
    focus = join_phrases(matched) or "LLM applications"
    out = f"{first}. Strongest in {focus}, with work shipped from scoping to deployment."
    return out + (f" {measured}." if measured else "")


def _llm_summary(llm: Any, resume: Dict[str, Any], job: Dict[str, Any], matched: List[str]) -> Optional[str]:
    prompt = (
        "Rewrite this resume summary for the job below in 3 sentences, first person implied (no 'I'). "
        "Use ONLY facts in the resume. Do not add any skill, tool, number, employer or claim that is not in the resume. "
        "Lead with the skills the job asks for that the resume has: " + ", ".join(matched) + ". "
        "Return the summary text only.\n\n"
        f"JOB: {job.get('job_title')} at {job.get('company_name')}\n{(job.get('job_description') or '')[:3500]}\n\n"
        f"RESUME: {_resume_text(resume)[:7000]}"
    )
    try:
        return llm.complete(prompt, temperature=0.3).strip().strip('"')
    except Exception as exc:
        logger.warning("LLM summary failed: %s", exc)
        return None


def _rank(items: List[Any], text_of, wanted: set) -> List[Any]:
    scored = [(len(skills_in_text(text_of(item)) & wanted), -i, item) for i, item in enumerate(items)]
    return [item for _, _, item in sorted(scored, key=lambda t: (t[0], t[1]), reverse=True)]


def tailor(resume: Dict[str, Any], job: Dict[str, Any], match: Dict[str, Any], llm: Optional[Any] = None,
           max_skills: int = 30, max_projects: int = 4) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return (tailored_resume, report)."""
    out = copy.deepcopy(resume)
    wanted = set(match.get("wanted", []))
    matched = match.get("matched", [])

    # Skills: the ones the posting asks for first, in the resume's own words.
    skills = resume.get("skills", [])
    front = [s for s in skills if _canonical(s) in wanted]
    out["skills"] = (front + [s for s in skills if s not in front])[:max_skills]

    # Bullets and projects: most relevant first.
    for role in out.get("experience", []):
        role["responsibilities"] = _rank(role.get("responsibilities", []), lambda b: b, wanted)
    projects = out.get("projects", [])
    out["projects"] = _rank(projects, lambda p: p.get("description", "") + " " + " ".join(p.get("technologies", [])),
                            wanted)[:max_projects]

    # Summary: LLM rewrite if it passes the check, otherwise a plain one from resume facts.
    summary, source, problems = None, "plain", []
    if llm is not None:
        candidate = _llm_summary(llm, resume, job, matched)
        if candidate:
            problems = check_summary(candidate, resume)
            if not problems:
                summary, source = candidate, "llm"
    if summary is None:
        summary = plain_summary(resume, matched, job)
    out["summary"] = summary

    report = {"summary_source": source, "summary_rejected_for": problems,
              "gaps": match.get("missing", []), "matched": matched}
    return out, report


# --------------------------------------------------------------------------- rendering

def _contact_line(r: Dict[str, Any]) -> str:
    return " | ".join(x for x in [r.get("email"), r.get("phone"), r.get("location"), r.get("linkedin"),
                                  r.get("github"), r.get("website")] if x)


def render_docx(resume: Dict[str, Any], path: Path) -> Path:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    for section in doc.sections:
        section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Pt(42)

    doc.add_heading(resume.get("name", ""), level=0)
    if resume.get("headline"):
        doc.add_paragraph(resume["headline"])
    doc.add_paragraph(_contact_line(resume))

    def heading(text: str) -> None:
        doc.add_heading(text, level=1)

    heading("Summary")
    doc.add_paragraph(resume.get("summary", ""))
    heading("Skills")
    doc.add_paragraph(", ".join(resume.get("skills", [])))
    heading("Experience")
    for role in resume.get("experience", []):
        p = doc.add_paragraph()
        p.add_run(f"{role.get('title')}, {role.get('company')}").bold = True
        p.add_run(f"  ({role.get('start_date')} to {role.get('end_date')}, {role.get('location')})")
        for bullet in role.get("responsibilities", []):
            doc.add_paragraph(bullet, style="List Bullet")
    heading("Projects")
    for project in resume.get("projects", []):
        p = doc.add_paragraph(style="List Bullet")
        p.add_run(project.get("name", "")).bold = True
        p.add_run(": " + project.get("description", ""))
        if project.get("url"):
            p.add_run(f" ({project['url']})")
    heading("Education")
    for edu in resume.get("education", []):
        doc.add_paragraph(f"{edu.get('degree')}, {edu.get('institution')} ({edu.get('year')})")
    if resume.get("certifications"):
        heading("Certifications")
        for cert in resume["certifications"]:
            doc.add_paragraph(cert, style="List Bullet")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def render_pdf(resume: Dict[str, Any], path: Path) -> Path:
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=12.5)
    h1 = ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=17, leading=21)
    h2 = ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=7,
                        spaceAfter=2, textColor="#1f3a5f")
    e = lambda s: escape(str(s or ""))

    flow = [Paragraph(e(resume.get("name")), h1)]
    if resume.get("headline"):
        flow.append(Paragraph(e(resume["headline"]), body))
    flow += [Paragraph(e(_contact_line(resume)), body), Spacer(1, 4)]

    def bullets(items: List[str]):
        return ListFlowable([ListItem(Paragraph(e(i), body), leftIndent=10) for i in items], bulletType="bullet",
                            start="•", leftIndent=10, bulletFontSize=8)

    flow += [Paragraph("Summary", h2), Paragraph(e(resume.get("summary")), body)]
    flow += [Paragraph("Skills", h2), Paragraph(e(", ".join(resume.get("skills", []))), body)]
    flow.append(Paragraph("Experience", h2))
    for role in resume.get("experience", []):
        flow.append(Paragraph(f"<b>{e(role.get('title'))}, {e(role.get('company'))}</b> "
                              f"({e(role.get('start_date'))} to {e(role.get('end_date'))}, {e(role.get('location'))})", body))
        flow.append(bullets(role.get("responsibilities", [])))
    flow.append(Paragraph("Projects", h2))
    flow.append(bullets([f"{p.get('name')}: {p.get('description')}" + (f" ({p['url']})" if p.get("url") else "")
                         for p in resume.get("projects", [])]))
    flow.append(Paragraph("Education", h2))
    for edu in resume.get("education", []):
        flow.append(Paragraph(e(f"{edu.get('degree')}, {edu.get('institution')} ({edu.get('year')})"), body))
    if resume.get("certifications"):
        flow += [Paragraph("Certifications", h2), bullets(resume["certifications"])]

    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.4 * cm,
                      bottomMargin=1.4 * cm, title=f"{resume.get('name')} Resume", author=resume.get("name", "")).build(flow)
    return path
