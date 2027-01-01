"""
python -m jobflow.jobagent <command>

  login                 open LinkedIn in the agent's browser so you can sign in yourself (once)
  search                search LinkedIn with the keywords and locations in configs/jobagent.json
  feeds                 fetch jobs from the free job APIs (Remotive, Himalayas, Arbeitnow) too
  import FILE.json      add jobs from a JSON list (title, company, url, description, location)
  shortlist             check each new job (location, pay, seniority, company) and score the fit
  prepare [IDS]         tailored resume (PDF + DOCX) and cover letter for shortlisted jobs
  approve IDS|prepared  mark jobs you said yes to; only these can be applied to
  apply [--submit]      fill LinkedIn applications for approved jobs; --submit presses Submit
  tracker [--export]    show every job and its status; --export writes CSV and Excel
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

from . import company, cover_letter, eligibility, matcher, tailor
from .tracker import Tracker, job_key

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "configs" / "jobagent.json"
ANSWERS = ROOT / "configs" / "answers.json"


def load_config() -> Dict[str, Any]:
    with open(CONFIG) as f:
        return json.load(f)


def load_answers() -> Dict[str, Any]:
    if not ANSWERS.exists():
        return {}
    with open(ANSWERS) as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def make_llm():
    import os
    if not (os.getenv("GROQ_API_KEY") or os.getenv("MISTRAL_API_KEY")):
        return None
    try:
        from jobflow.utils.llm_client import LLMClient
        return LLMClient()
    except Exception as exc:
        print(f"LLM not available ({exc}); using the rule-based versions.")
        return None


def years_of_experience(answers: Dict[str, Any], resume: Dict[str, Any]) -> float:
    try:
        return float(answers.get("years_experience"))
    except (TypeError, ValueError):
        match = re.search(r"(\d+(?:\.\d+)?)\+?\s*years", resume.get("summary", ""))
        return float(match.group(1)) if match else 0.0


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]


# ---------------------------------------------------------------- commands

def cmd_import(args, tracker: Tracker, cfg) -> None:
    with open(args.file) as f:
        jobs = json.load(f)
    added = 0
    for job in jobs:
        row = {**job, "source": job.get("source", "import")}
        row["id"] = job_key(row)
        if tracker.get(row["id"]) is None:
            tracker.upsert(row)
            added += 1
    print(f"Imported {added} new jobs ({len(jobs) - added} already tracked).")


def cmd_search(args, tracker: Tracker, cfg) -> None:
    from .linkedin import LinkedIn
    s = cfg["search"]
    added = 0
    with LinkedIn() as li:
        li.ensure_signed_in()
        for keywords in s["keywords"]:
            for location in s["locations"]:
                for job in li.search(keywords, location, s.get("days", 7), s.get("per_search", 25)):
                    if job.get("error") or not job.get("job_title"):
                        continue
                    job["id"] = job_key(job)
                    if tracker.get(job["id"]) is None:
                        tracker.upsert(job)
                        added += 1
    print(f"Found {added} new LinkedIn jobs.")


def cmd_login(args, tracker: Tracker, cfg) -> None:
    from .linkedin import LinkedIn
    with LinkedIn() as li:
        li.ensure_signed_in()
    print("Signed in. The session is saved in the agent's browser profile.")


def cmd_feeds(args, tracker: Tracker, cfg) -> None:
    from jobflow.agents.job_sources import JobSources
    from jobflow.database.db import fetch_all
    print(JobSources().run())
    added = 0
    for job in fetch_all("SELECT * FROM jobs WHERE status = 'new'"):
        row = {"source": job["platform"], "job_title": job["job_title"], "company_name": job["company_name"],
               "job_url": job["application_url"], "location": job.get("location_type"),
               "job_description": job["job_description"], "posted_date": job.get("posted_date"),
               "salary": f"{job.get('salary_min') or ''}-{job.get('salary_max') or ''} {job.get('currency') or ''}".strip(" -"),
               "apply_type": "external"}
        row["id"] = job_key(row)
        if tracker.get(row["id"]) is None:
            tracker.upsert(row)
            added += 1
    print(f"Added {added} feed jobs to the tracker.")


def evaluate(job: Dict[str, Any], resume: Dict[str, Any], cfg: Dict[str, Any], answers: Dict[str, Any],
             llm=None, use_web: bool = True, company_facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    profile = {**cfg["profile"], "years_experience": years_of_experience(answers, resume)}
    elig = eligibility.assess(job, profile)
    facts = company.get_facts(job.get("company_name", ""), from_source=company_facts, use_web=use_web)
    comp = company.verdict(facts, elig["paid"], cfg["company_rules"])
    fit = matcher.score(resume, job, elig, profile["years_experience"], cfg["thresholds"], llm)

    blockers = []
    if elig["region_ok"] is False:
        blockers.append("not open to applicants in " + profile["applicant_country"])
    if elig["closed"]:
        blockers.append("posting closed")
    if elig["paid"] is False:
        blockers.append("not paid")
    if elig["too_senior"]:
        blockers.append("too senior")
    if comp["status"] == "too_young":
        blockers.append("company too young")
    if fit["bucket"] == "skip":
        blockers.append(f"fit {fit['score']}%")
    status = "skipped" if blockers else "shortlisted"
    checks = []
    if elig["region_ok"] is None:
        checks.append("check where applicants may live")
    if comp["status"] == "unverified":
        checks.append("check the company")
    return {
        "match_score": fit["score"], "bucket": fit["bucket"], "matched_skills": fit["matched"],
        "missing_skills": fit["missing"], "region_ok": elig["region_ok"], "visa_sponsorship": elig["visa_sponsorship"],
        "paid": elig["paid"], "years_required": elig["years_required"], "company_status": comp["status"],
        "company_reason": comp["reason"], "reasons": elig["reasons"] + blockers + checks, "status": status,
    }


def cmd_shortlist(args, tracker: Tracker, cfg) -> None:
    from jobflow.utils.resume_loader import load_base_resume
    resume, answers, llm = load_base_resume(), load_answers(), make_llm()
    for row in tracker.list(["found"]):
        tracker.upsert({"id": row["id"], **evaluate(row, resume, cfg, answers, llm)})
    print_table(tracker.list(["shortlisted"]))


def cmd_prepare(args, tracker: Tracker, cfg) -> None:
    from jobflow.utils.resume_loader import load_base_resume
    resume, llm = load_base_resume(), make_llm()
    rows = [tracker.get(i) for i in args.ids] if args.ids else tracker.list(["shortlisted"])
    for row in filter(None, rows):
        folder = prepare_one(row, resume, cfg, llm)
        tracker.upsert({"id": row["id"], "status": "prepared", "resume_pdf": str(folder / "resume.pdf"),
                        "resume_docx": str(folder / "resume.docx"), "cover_letter": str(folder / "cover_letter.txt")})
        print(f"{row['id']}  {row['company_name']}: {folder}")


def prepare_one(row: Dict[str, Any], resume: Dict[str, Any], cfg: Dict[str, Any], llm=None) -> Path:
    match = matcher.skill_overlap(resume, f"{row.get('job_title')}\n{row.get('job_description')}")
    tailored, report = tailor.tailor(resume, row, match, llm)
    letter = cover_letter.write_letter(resume, row, match, llm)
    folder = Path(cfg.get("output_dir", "output")) / "applications" / f"{row['id']}-{slug(row.get('company_name', ''))}"
    tailor.render_pdf(tailored, folder / "resume.pdf")
    tailor.render_docx(tailored, folder / "resume.docx")
    (folder / "cover_letter.txt").write_text(letter["text"], encoding="utf-8")
    notes = {"tailoring": report, "letter_source": letter["source"], "posting_asks": letter["instructions"]}
    (folder / "notes.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")
    return folder


def cmd_approve(args, tracker: Tracker, cfg) -> None:
    ids = [r["id"] for r in tracker.list(["prepared"])] if args.ids == ["prepared"] else args.ids
    for job_id in ids:
        if tracker.get(job_id):
            tracker.set_status(job_id, "approved", "approved by you")
            print(f"approved {job_id}")


def cmd_apply(args, tracker: Tracker, cfg) -> None:
    from .linkedin import LinkedIn
    answers = load_answers()
    rows = [r for r in tracker.list(["approved"]) if "linkedin.com" in (r.get("job_url") or "")]
    rows = rows[: int(cfg.get("daily_apply_limit", 10))]
    if not rows:
        print("No approved LinkedIn jobs. Run prepare, then approve the ones you want.")
        return
    with LinkedIn() as li:
        li.ensure_signed_in()
        for row in rows:
            letter = Path(row["cover_letter"]).read_text(encoding="utf-8") if row.get("cover_letter") else ""
            try:
                result = li.apply(row, row["resume_pdf"], letter, answers, submit=args.submit)
            except Exception as exc:
                result = {"status": "failed", "note": str(exc)}
            status = {"ready": "approved"}.get(result["status"], result["status"])
            tracker.set_status(row["id"], status, result.get("note"))
            if result.get("apply_url"):
                tracker.upsert({"id": row["id"], "apply_url": result["apply_url"]})
            print(f"{row['company_name']} - {row['job_title']}: {result['status']} ({result.get('note', '')})")
            li.pause(20, 60)


def print_table(rows: List[Dict[str, Any]]) -> None:
    for r in rows:
        print(f"{r['id']}  {r.get('match_score', ''):>3}%  {r.get('company_name', '')[:24]:24}  {r.get('job_title', '')[:40]:40}  "
              f"{r.get('company_status', '')}  {r.get('status', '')}")


def cmd_tracker(args, tracker: Tracker, cfg) -> None:
    print_table(tracker.list())
    if args.export:
        print(tracker.export(cfg.get("output_dir", "output")))


def main(argv: Optional[List[str]] = None) -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="python -m jobflow.jobagent", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    sub.add_parser("search")
    sub.add_parser("feeds")
    p = sub.add_parser("import"); p.add_argument("file")
    sub.add_parser("shortlist")
    p = sub.add_parser("prepare"); p.add_argument("ids", nargs="*")
    p = sub.add_parser("approve"); p.add_argument("ids", nargs="+")
    p = sub.add_parser("apply"); p.add_argument("--submit", action="store_true")
    p = sub.add_parser("tracker"); p.add_argument("--export", action="store_true")
    args = parser.parse_args(argv)
    cfg = load_config()
    handler = globals()[f"cmd_{args.cmd}"]
    handler(args, Tracker(), cfg)


if __name__ == "__main__":
    main(sys.argv[1:])
