"""
LinkedIn in your own Chrome window, driven by Playwright.

- You sign in yourself, once, in the window this opens. The agent never types or
  stores your password; the session stays in a local browser profile folder
  (LINKEDIN_PROFILE_DIR in .env, default ~/.jobflow/linkedin-profile).
- `search` reads job search results and each job's page.
- `apply` runs only for jobs you approved. It fills the Easy Apply form from your
  resume and answers.json, uploads the tailored PDF and, only with --submit, presses
  Submit. It stops and waits for you whenever a question is about you that it must
  not answer for you (work authorisation, visa, legal status, age, health, anything
  you certify or agree to) or whenever it meets a question it has no answer for.
- A job whose Apply button leads to the company's own site opens that site in a new
  tab and is marked needs_you with the address, so you can finish it there.

LinkedIn's User Agreement does not allow automated activity on the site, so an
account that applies this way can be restricted. Keep the daily limit low
(daily_apply_limit in configs/jobagent.json) and watch the window while it runs.
"""

import os
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote_plus

BASE = "https://www.linkedin.com"
DEFAULT_PROFILE_DIR = Path.home() / ".jobflow" / "linkedin-profile"

# Questions that are the applicant's own to answer: never filled by the agent.
PERSONAL = re.compile(
    r"authori[sz]ed|authori[sz]ation|sponsor|visa|citizen|legal(ly)?|right to work|criminal|conviction|"
    r"disab|veteran|gender|race|ethnic|age\b|date of birth|health|pregnan|religio|"
    r"certify|attest|declare|agree|acknowledge|consent|terms|privacy|true and (correct|accurate)",
    re.I,
)

# Label pattern -> key in answers.json
ANSWER_RULES = [
    (r"mobile|phone", "phone"),
    (r"city|location", "city"),
    (r"(years|how many).*(python)", "years_python"),
    (r"(years|how many).*(machine learning|ml\b|ai\b|llm|generative|data scien)", "years_ai"),
    (r"(years|how many).*experience", "years_experience"),
    (r"notice", "notice_period"),
    (r"salary|compensation|expected (pay|rate)", "expected_salary"),
    (r"linkedin", "linkedin"),
    (r"github", "github"),
    (r"website|portfolio", "website"),
    (r"english", "english_level"),
    (r"relocat", "willing_to_relocate"),
    (r"remote", "ok_with_remote"),
    (r"start|available|availability", "availability"),
    (r"time ?zone|overlap", "timezone_overlap"),
]


def answer_for(label: str, answers: Dict[str, Any]) -> Optional[str]:
    """The answer for a form question, or None when it is personal or unknown."""
    if PERSONAL.search(label):
        return None
    for pattern, key in ANSWER_RULES:
        if re.search(pattern, label, re.I) and answers.get(key) not in (None, ""):
            return str(answers[key])
    return None


def search_url(keywords: str, location: str, remote: bool = True, days: int = 7) -> str:
    url = f"{BASE}/jobs/search/?keywords={quote_plus(keywords)}&location={quote_plus(location)}"
    if remote:
        url += "&f_WT=2"
    if days:
        url += f"&f_TPR=r{days * 86400}"
    return url


class LinkedIn:
    def __init__(self, profile_dir: Optional[str] = None, headless: bool = False,
                 wait_for_you: Callable[[str], None] = lambda msg: input(msg + "\nPress Enter here when done... ")):
        self.profile_dir = Path(profile_dir or os.getenv("LINKEDIN_PROFILE_DIR") or DEFAULT_PROFILE_DIR)
        self.headless = headless
        self.wait_for_you = wait_for_you
        self._pw = None
        self.context = None
        self.page = None

    # ------------------------------------------------------------------ session
    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        kwargs = dict(user_data_dir=str(self.profile_dir), headless=self.headless, viewport={"width": 1280, "height": 900})
        try:
            self.context = self._pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
        except Exception:
            self.context = self._pw.chromium.launch_persistent_context(**kwargs)
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        return self

    def __exit__(self, *exc):
        if self.context:
            self.context.close()
        if self._pw:
            self._pw.stop()

    def pause(self, low: float = 2.0, high: float = 5.0) -> None:
        time.sleep(random.uniform(low, high))

    def signed_in(self) -> bool:
        self.page.goto(f"{BASE}/feed/", wait_until="domcontentloaded")
        self.pause(2, 3)
        return "/feed" in self.page.url and "login" not in self.page.url

    def ensure_signed_in(self) -> None:
        if self.signed_in():
            return
        self.page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        self.wait_for_you("Sign in to LinkedIn yourself in the browser window (the agent does not type passwords).")
        if not self.signed_in():
            raise RuntimeError("Still not signed in to LinkedIn.")

    # ------------------------------------------------------------------ search
    def search(self, keywords: str, location: str = "Worldwide", days: int = 7, limit: int = 25) -> List[Dict[str, Any]]:
        self.page.goto(search_url(keywords, location, True, days), wait_until="domcontentloaded")
        self.pause(3, 5)
        ids: List[str] = []
        for _ in range(6):
            for el in self.page.query_selector_all("[data-job-id], [data-occludable-job-id]"):
                job_id = el.get_attribute("data-job-id") or el.get_attribute("data-occludable-job-id")
                if job_id and job_id.isdigit() and job_id not in ids:
                    ids.append(job_id)
            if len(ids) >= limit:
                break
            self.page.mouse.wheel(0, 2500)
            self.pause(1.5, 3)
        jobs = []
        for job_id in ids[:limit]:
            try:
                jobs.append(self.job_details(job_id))
            except Exception as exc:
                jobs.append({"job_url": f"{BASE}/jobs/view/{job_id}/", "error": str(exc)})
            self.pause()
        return jobs

    def _text(self, selectors: List[str]) -> str:
        for selector in selectors:
            el = self.page.query_selector(selector)
            if el:
                text = (el.inner_text() or "").strip()
                if text:
                    return text
        return ""

    def job_details(self, job_id: str) -> Dict[str, Any]:
        url = f"{BASE}/jobs/view/{job_id}/"
        self.page.goto(url, wait_until="domcontentloaded")
        self.pause(2, 4)
        more = self.page.query_selector("button[aria-label*='see more' i], button.jobs-description__footer-button")
        if more:
            more.click()
        title = self._text(["h1", ".job-details-jobs-unified-top-card__job-title"])
        company = self._text([".job-details-jobs-unified-top-card__company-name a",
                              ".job-details-jobs-unified-top-card__company-name", "a[href*='/company/']"])
        meta = self._text([".job-details-jobs-unified-top-card__primary-description-container",
                           ".job-details-jobs-unified-top-card__tertiary-description-container"])
        description = self._text(["#job-details", ".jobs-description__content", ".jobs-box__html-content"])
        apply_btn = self.page.query_selector("button.jobs-apply-button, .jobs-apply-button--top-card button")
        apply_label = (apply_btn.inner_text().strip() if apply_btn else "")
        return {
            "source": "linkedin", "job_url": url, "job_title": title, "company_name": company,
            "location": meta.split("·")[0].strip() if meta else "", "posted_info": meta,
            "job_description": description[:12000],
            "apply_type": "easy_apply" if "easy" in apply_label.lower() else ("external" if apply_btn else "none"),
        }

    # ------------------------------------------------------------------ apply
    def apply(self, job: Dict[str, Any], resume_pdf: str, cover_letter: str, answers: Dict[str, Any],
              submit: bool = False) -> Dict[str, Any]:
        """Returns {'status': 'submitted' | 'ready' | 'needs_you' | 'failed', 'note': str, 'apply_url': str}."""
        self.page.goto(job["job_url"], wait_until="domcontentloaded")
        self.pause(2, 4)
        button = self.page.query_selector("button.jobs-apply-button, .jobs-apply-button--top-card button")
        if not button:
            return {"status": "failed", "note": "no Apply button (closed, or already applied)"}
        if "easy" not in button.inner_text().lower():
            with self.context.expect_page() as new_tab:
                button.click()
            site = new_tab.value
            site.wait_for_load_state("domcontentloaded")
            return {"status": "needs_you", "apply_url": site.url,
                    "note": "applies on the company's own site; opened it in a new tab for you"}
        button.click()
        self.pause(2, 3)
        return self._easy_apply(resume_pdf, cover_letter, answers, submit)

    def _dialog(self):
        return self.page.query_selector("div[role='dialog']")

    def _easy_apply(self, resume_pdf: str, cover_letter: str, answers: Dict[str, Any], submit: bool) -> Dict[str, Any]:
        for _ in range(15):
            dialog = self._dialog()
            if dialog is None:
                return {"status": "failed", "note": "Easy Apply window closed unexpectedly"}
            self._upload(dialog, resume_pdf)
            stop = self._fill_fields(dialog, cover_letter, answers)
            if stop:
                self.wait_for_you(f"The form needs you: {stop}. Answer it in the browser window.")
                dialog = self._dialog()
                if dialog is None:
                    return {"status": "needs_you", "note": stop}
            self._untick_follow(dialog)

            submit_btn = dialog.query_selector("button[aria-label*='Submit application']")
            if submit_btn:
                if not submit:
                    return {"status": "ready", "note": "filled and left open at the Submit step (run with --submit to send)"}
                submit_btn.click()
                self.pause(3, 5)
                body = self.page.inner_text("body").lower()
                if "application was sent" in body or "applied" in body:
                    self._close_dialog()
                    return {"status": "submitted", "note": "LinkedIn confirmed the application was sent"}
                return {"status": "needs_you", "note": "pressed Submit but saw no confirmation; check the window"}

            nxt = dialog.query_selector("button[aria-label*='Review'], button[aria-label*='next' i], button[aria-label*='Continue' i]")
            if not nxt:
                return {"status": "needs_you", "note": "no Next or Submit button found"}
            nxt.click()
            self.pause(1.5, 3)
            errors = dialog.query_selector_all(".artdeco-inline-feedback--error")
            if errors:
                self.wait_for_you("LinkedIn shows an error on the form: " + "; ".join(e.inner_text() for e in errors)[:300])
        return {"status": "needs_you", "note": "Easy Apply had more steps than expected"}

    def _upload(self, dialog, resume_pdf: str) -> None:
        for field in dialog.query_selector_all("input[type='file']"):
            label = (field.get_attribute("aria-label") or field.get_attribute("name") or "").lower()
            if "cover" in label:
                continue
            try:
                field.set_input_files(resume_pdf)
            except Exception:
                pass

    def _label(self, dialog, field) -> str:
        field_id = field.get_attribute("id")
        if field_id:
            label = dialog.query_selector(f"label[for='{field_id}']")
            if label:
                return label.inner_text().strip()
        return (field.get_attribute("aria-label") or field.get_attribute("placeholder") or "").strip()

    def _fill_fields(self, dialog, cover_letter: str, answers: Dict[str, Any]) -> Optional[str]:
        """Fill what it can. Returns the first question only you can answer, or None."""
        for field in dialog.query_selector_all("input[type='text'], input[type='tel'], input[type='number'], textarea, select"):
            if not field.is_visible():
                continue
            label = self._label(dialog, field)
            tag = field.evaluate("e => e.tagName").lower()
            current = field.input_value() if tag != "select" else field.evaluate("e => e.value")
            if current and "select" not in str(current).lower():
                continue
            if tag == "textarea" and re.search(r"cover|message|why", label, re.I):
                field.fill(cover_letter)
                continue
            value = answer_for(label, answers)
            if value is None:
                return label or "an unlabelled question"
            if tag == "select":
                options = [o.inner_text().strip() for o in field.query_selector_all("option")]
                pick = next((o for o in options if o.lower().startswith(value.lower())), None)
                if not pick:
                    return label
                field.select_option(label=pick)
            else:
                field.fill(value)
        for group in dialog.query_selector_all("fieldset"):
            legend = (group.inner_text() or "").split("\n")[0]
            if group.query_selector("input:checked"):
                continue
            if PERSONAL.search(legend) or group.query_selector("input[type='checkbox']"):
                return legend
            value = answer_for(legend, answers)
            if value is None:
                return legend
            option = group.query_selector(f"label:has-text('{value}')")
            if not option:
                return legend
            option.click()
        return None

    def _untick_follow(self, dialog) -> None:
        box = dialog.query_selector("input#follow-company-checkbox, input[id*='follow-company']")
        if box and box.is_checked():
            dialog.query_selector("label[for='follow-company-checkbox'], label[for*='follow-company']").click()

    def _close_dialog(self) -> None:
        close = self.page.query_selector("button[aria-label='Dismiss'], button[aria-label*='Done']")
        if close:
            close.click()
