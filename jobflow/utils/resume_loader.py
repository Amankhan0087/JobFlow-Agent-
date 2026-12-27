"""
Loads the applicant's real resume from jobflow/resume/base_resume.json.

That file holds personal details (phone, email), so it is git-ignored and never
reaches the public repository. A fresh clone only has base_resume.example.json.
Running the matcher, resume tailoring or apply step on missing or sample details
would produce scores and resumes for someone who does not exist, so they stop instead.
"""

import json
from pathlib import Path
from typing import Any, Dict, Optional, Union

BASE_RESUME_PATH = Path(__file__).parent.parent / "resume" / "base_resume.json"

SAMPLE_NAME = "Your Name"
SAMPLE_EMAIL = "your.email@example.com"


def load_base_resume(path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    resume_path = Path(path) if path else BASE_RESUME_PATH
    if not resume_path.exists():
        raise FileNotFoundError(
            f"Base resume not found at {resume_path}. Copy base_resume.example.json to base_resume.json "
            "in the same folder and fill in your real details (the file is git-ignored, so it never reaches GitHub)."
        )
    with open(resume_path) as f:
        resume = json.load(f)
    if resume.get("name") == SAMPLE_NAME or resume.get("email") == SAMPLE_EMAIL:
        raise ValueError(
            f"{resume_path} still holds the sample details. Replace them with your real resume "
            "before running the matcher, the resume tailoring or the apply step."
        )
    return resume
