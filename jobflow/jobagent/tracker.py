"""
Tracker: one row per job the agent has seen, from found to submitted.

Kept in its own SQLite file (JOBAGENT_DB in .env, default jobagent.db, git-ignored)
and exported to CSV and Excel with `python -m jobflow.jobagent tracker --export`.

Statuses: found -> shortlisted / skipped -> prepared -> approved -> submitted,
or needs_you (the apply step stopped for something only you can do) or failed.
"""

import csv
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

COLUMNS = [
    "id", "source", "job_title", "company_name", "location", "job_url", "apply_url", "apply_type", "posted_date",
    "salary", "match_score", "bucket", "matched_skills", "missing_skills", "region_ok", "visa_sponsorship", "paid",
    "years_required", "company_status", "company_reason", "reasons", "status", "resume_pdf", "resume_docx",
    "cover_letter", "notes", "created_at", "updated_at", "approved_at", "submitted_at", "job_description",
]

STATUSES = ["found", "shortlisted", "skipped", "prepared", "approved", "submitted", "needs_you", "failed"]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


def job_key(job: Dict[str, Any]) -> str:
    basis = job.get("job_url") or f"{job.get('company_name', '').lower()}|{job.get('job_title', '').lower()}"
    return hashlib.sha1(basis.encode()).hexdigest()[:10]


class Tracker:
    def __init__(self, path: Optional[str] = None):
        self.path = path or os.getenv("JOBAGENT_DB", "jobagent.db")
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        cols = ", ".join(f"{c} TEXT" for c in COLUMNS if c != "id")
        self.conn.execute(f"CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, {cols})")
        self.conn.commit()

    def upsert(self, row: Dict[str, Any]) -> str:
        row = dict(row)
        row["id"] = row.get("id") or job_key(row)
        row["updated_at"] = _now()
        existing = self.get(row["id"])
        if existing is None:
            row.setdefault("created_at", _now())
            row.setdefault("status", "found")
        data = {k: (json.dumps(v) if isinstance(v, (list, dict)) else (None if v is None else str(v)))
                for k, v in row.items() if k in COLUMNS}
        if existing is None:
            keys = ", ".join(data)
            self.conn.execute(f"INSERT INTO applications ({keys}) VALUES ({', '.join('?' for _ in data)})", list(data.values()))
        else:
            sets = ", ".join(f"{k} = ?" for k in data if k != "id")
            self.conn.execute(f"UPDATE applications SET {sets} WHERE id = ?", [v for k, v in data.items() if k != "id"] + [row["id"]])
        self.conn.commit()
        return row["id"]

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        found = self.conn.execute("SELECT * FROM applications WHERE id = ?", (job_id,)).fetchone()
        return dict(found) if found else None

    def set_status(self, job_id: str, status: str, note: Optional[str] = None) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status}")
        row = {"id": job_id, "status": status}
        if status == "approved":
            row["approved_at"] = _now()
        if status == "submitted":
            row["submitted_at"] = _now()
        if note:
            old = (self.get(job_id) or {}).get("notes") or ""
            row["notes"] = (old + "\n" if old else "") + f"[{_now()}] {note}"
        self.upsert(row)

    def list(self, statuses: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM applications")]
        if statuses:
            wanted = set(statuses)
            rows = [r for r in rows if r["status"] in wanted]
        return sorted(rows, key=lambda r: -float(r.get("match_score") or 0))

    def export(self, folder: str = "output") -> Dict[str, str]:
        out = Path(folder)
        out.mkdir(parents=True, exist_ok=True)
        rows = self.list()
        columns = [c for c in COLUMNS if c != "job_description"]
        csv_path = out / "applications.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        paths = {"csv": str(csv_path)}
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
            wb = Workbook()
            ws = wb.active
            ws.title = "Applications"
            ws.append(columns)
            for cell in ws[1]:
                cell.font = Font(bold=True)
            for r in rows:
                ws.append([r.get(c) for c in columns])
            ws.freeze_panes = "A2"
            xlsx_path = out / "applications.xlsx"
            wb.save(xlsx_path)
            paths["xlsx"] = str(xlsx_path)
        except ImportError:
            pass
        return paths
