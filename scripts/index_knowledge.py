"""Index the college knowledge base into department document search (web chat + Alexa).

Indexes:
  - The college profile: KNOWLEDGE_FILE, by default knowledge/example_college_profile.txt.
  - A faculty directory generated from faculty_data.json (private, gitignored).
    Phone numbers, emails, dates of birth and membership IDs are left out because answers
    can be spoken aloud in public.

Every blank-line-separated block / faculty block is indexed as its own section, so one
person's facts never share a chunk with another's. Re-running replaces the previous chunks.

Usage: python scripts/index_knowledge.py
"""

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

from backend.core.config import settings
from backend.rag.ingest import _index_sections

PROFILE_SOURCE = ROOT / (os.getenv("KNOWLEDGE_FILE") or "knowledge/example_college_profile.txt")
FACULTY_DATA = Path(os.getenv("FACULTY_DATA_PATH", ROOT / "faculty_data.json"))
DEPARTMENT = settings.department_name
COLLEGE = settings.college_short_name


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


DIRECTORY_NAME = f"{_slug(COLLEGE)}_{_slug(DEPARTMENT)}_faculty_directory.txt"

PUBLICATION_LABELS = {
    "text_books": "text books",
    "book_chapters": "book chapters",
    "international_journals": "international journal papers",
    "sci": "SCI indexed papers",
    "esci": "ESCI indexed papers",
    "scopus": "Scopus indexed papers",
    "international_conferences": "international conference papers",
    "national_journals": "national journal papers",
    "workshops_conferences_symposia": "workshops, conferences and symposia",
    "patents": "patents",
    "sponsored_projects_ongoing": "ongoing sponsored projects",
    "sponsored_projects_completed": "completed sponsored projects",
    "research_funding_projects_ongoing": "ongoing funded research projects",
    "research_funding_projects_completed": "completed funded research projects",
    "consultancy_works_ongoing": "ongoing consultancy works",
    "consultancy_works_completed": "completed consultancy works",
}
_MEMBERSHIP_ID = re.compile(r",?\s*(Membership No|Member ID|ID)\s*:?\s*[A-Za-z0-9]+", re.IGNORECASE)


def _blocks(text: str) -> list[str]:
    return [" ".join(block.split()) for block in re.split(r"\n\s*\n", text) if block.strip()]


def _qualification(q: dict) -> str:
    parts = [q.get("degree") or ""]
    if q.get("specialization"):
        parts.append(f"in {q['specialization']}")
    if q.get("institution"):
        parts.append(f"from {q['institution']}")
    text = " ".join(p for p in parts if p)
    if q.get("status"):
        return f"{text} ({str(q['status']).lower()})"
    return f"{text} ({q['year']})" if q.get("year") else text


def _faculty_sections(f: dict) -> list[str]:
    name = f["name"]
    is_hod = str(f.get("role", "")).lower() == "hod"
    title = "Professor and Head of the Department (HOD)" if is_hod else f.get("designation", "Faculty member")
    # Questions often name the role, not the person ("achievements of the HOD"), so each of the
    # HOD's sections says so; otherwise the search can't connect "HOD" to these facts.
    label = f"{name}, HOD of {DEPARTMENT}" if is_hod else name
    profile = [
        f"{DEPARTMENT} FACULTY PROFILE - {label}.",
        f"Question: Tell me about {name}.",
        f"{name} is {title} in the {DEPARTMENT} department at {COLLEGE} ({settings.college_name}).",
    ]
    if f.get("experience_text"):
        profile.append(f"{name} has {f['experience_text']} of teaching experience.")
    quals = [_qualification(q) for q in f.get("qualifications") or []]
    if quals:
        profile.append(f"Qualifications of {name}: " + "; ".join(quals) + ".")
    pubs = [
        f"{count} {label}"
        for key, label in PUBLICATION_LABELS.items()
        if isinstance(count := (f.get("research_publications") or {}).get(key), (int, float)) and count
    ]
    if pubs:
        profile.append(f"Research and publications of {name}: " + ", ".join(pubs) + ".")

    roles = [_MEMBERSHIP_ID.sub("", r).strip(" ,") for r in f.get("memberships_roles") or []]
    teaching = [
        f"{DEPARTMENT} FACULTY - {label}: subjects, roles, achievements and awards.",
        f"Question: What does {name} teach? What are the achievements of {'the HOD' if is_hod else name}?",
    ]
    if f.get("courses"):
        teaching.append(f"{name} teaches: " + ", ".join(f["courses"]) + ".")
    if roles:
        teaching.append(f"Roles and memberships of {name}: " + "; ".join(roles) + ".")
    if f.get("awards"):
        teaching.append(f"Awards and recognitions of {name}: " + "; ".join(f["awards"]) + ".")
    if f.get("organized_events_count"):
        teaching.append(f"{name} has organized {f['organized_events_count']} events.")

    sections = [" ".join(profile)]
    if len(teaching) > 2:
        sections.append(" ".join(teaching))
    return sections


def main() -> None:
    upload_dir = settings.upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)

    profile_path = upload_dir / PROFILE_SOURCE.name
    shutil.copyfile(PROFILE_SOURCE, profile_path)
    profile_sections = [{"text": block, "page": 0} for block in _blocks(PROFILE_SOURCE.read_text(encoding="utf-8"))]
    result = _index_sections(profile_path, profile_sections, "student", None)
    print(f"Indexed {result['file']}: {result['chunks']} chunks")

    if not FACULTY_DATA.exists():
        print(f"Skipped faculty directory: {FACULTY_DATA} not found (see faculty_data.example.json).")
        return
    faculty = json.loads(FACULTY_DATA.read_text(encoding="utf-8"))
    faculty_sections = [section for f in faculty for section in _faculty_sections(f)]
    directory_path = upload_dir / DIRECTORY_NAME
    directory_path.write_text("\n\n".join(faculty_sections) + "\n", encoding="utf-8")
    result = _index_sections(directory_path, [{"text": s, "page": 0} for s in faculty_sections], "student", None)
    print(f"Indexed {result['file']}: {result['chunks']} chunks ({len(faculty)} faculty)")


if __name__ == "__main__":
    argparse.ArgumentParser(description="Index the college profile and faculty directory.").parse_args()
    main()
