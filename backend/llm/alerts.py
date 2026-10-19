"""backend/llm/alerts.py — Proactive login alert generator.

Faculty alerts are cached in-memory per uid with a 30-minute TTL so that
get_all_students() is only called once per 30 minutes per faculty member,
not on every single chat request.
"""

from __future__ import annotations

import asyncio  # FAST-PATH: bridge async RAG retrieval from the synchronous alert helper.
import time
import logging
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# In-memory cache for faculty alerts
# key: uid  →  (alert_text: str | None, expiry: float)
# ---------------------------------------------------------------------------
_FACULTY_ALERT_CACHE: dict[str, tuple[str | None, float]] = {}
_FACULTY_ALERT_TTL_SECONDS: float = 30 * 60  # 30 minutes


def _get_cached_faculty_alert(uid: str) -> tuple[bool, str | None]:
    """Return (cache_hit, alert_text).  cache_hit=False means re-compute."""
    entry = _FACULTY_ALERT_CACHE.get(uid)
    if entry is None:
        return False, None
    alert_text, expiry = entry
    if time.monotonic() > expiry:
        _FACULTY_ALERT_CACHE.pop(uid, None)
        return False, None
    return True, alert_text


def _set_cached_faculty_alert(uid: str, alert_text: str | None) -> None:
    _FACULTY_ALERT_CACHE[uid] = (alert_text, time.monotonic() + _FACULTY_ALERT_TTL_SECONDS)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_login_alert(
    role: str,
    uid: str,
    reg_no: str | None,
    profile: dict[str, Any],
) -> str | None:
    """Generate a proactive alert shown at the start of a chat session.

    Returns a plain-text alert string, or None if no action is needed.

    Student:
        - >2 backlogs → fetch department remediation policy from RAG and include.
        - CGPA < 6.0 → advise meeting academic advisor.

    Faculty (cached 30 min per uid):
        - List all students, ask GPT-4o-mini to identify at-risk ones
          (CGPA < 6.0 or backlogs > 2).
    """
    role = str(role or "").strip().lower()

    if role == "student":
        return _student_alert(reg_no, profile)
    elif role == "faculty":
        return _faculty_alert(uid)
    return None


# ---------------------------------------------------------------------------
# Student alert
# ---------------------------------------------------------------------------

def _student_alert(reg_no: str | None, profile: dict[str, Any]) -> str | None:
    if not reg_no:
        return None
    try:
        from backend.database.neo4j_client import db_client
        student: dict[str, Any] = db_client.get_student_data(reg_no) or {}
    except Exception as exc:
        logger.warning(f"Alert: Neo4j student fetch failed: {exc}")
        return None

    try:
        backlogs = int(float(student.get("backlogs", 0) or 0))
    except (TypeError, ValueError):
        backlogs = 0

    try:
        cgpa = float(student.get("cgpa", 10.0) or 10.0)
    except (TypeError, ValueError):
        cgpa = 10.0

    alerts: list[str] = []

    if backlogs > 2:
        policy_snippet = _rag_policy("remediation backlogs clearance policy")
        msg = f"⚠️ **Backlog Alert**: You currently have **{backlogs} backlogs**."
        if policy_snippet:
            msg += f"\n\nDepartment Remediation Policy:\n{policy_snippet}"
        alerts.append(msg)

    if cgpa < 6.0:
        alerts.append(
            f"⚠️ **CGPA Alert**: Your CGPA is **{cgpa:.2f}**, which is below the "
            "minimum threshold (6.0). Please meet your academic advisor as soon as possible."
        )

    return "\n\n".join(alerts) if alerts else None


def _rag_policy(query: str) -> str | None:
    """Retrieve the most relevant policy snippet from ChromaDB."""
    try:
        from backend.rag.retrieve import retrieve_documents
        docs = asyncio.run(retrieve_documents(query, k=2, role="student"))  # FAST-PATH: await async retrieval from sync alert generation.
        if docs:
            return docs[0]["text"][:600]
    except Exception as exc:
        logger.warning(f"Alert: RAG policy fetch failed: {exc}")
    return None


# ---------------------------------------------------------------------------
# Faculty alert (with 30-minute TTL cache)
# ---------------------------------------------------------------------------

def _faculty_alert(uid: str) -> str | None:
    cached, alert_text = _get_cached_faculty_alert(uid)
    if cached:
        logger.debug(f"Faculty alert cache hit for uid={uid}")
        return alert_text

    result = _compute_faculty_alert()
    _set_cached_faculty_alert(uid, result)
    return result


def _compute_faculty_alert() -> str | None:
    """Call get_all_students, pass list to GPT-4o-mini for at-risk summary."""
    import json
    from backend.database.neo4j_client import db_client
    from backend.core.config import settings

    try:
        students = db_client.get_all_students()
    except Exception as exc:
        logger.warning(f"Faculty alert: get_all_students failed: {exc}")
        return None

    if not students:
        return None

    # Cap at 100 students to stay within token budget
    sample = students[:100]
    students_json = json.dumps(sample, ensure_ascii=True, default=str)

    try:
        from openai import OpenAI
        client = OpenAI(api_key=settings.openai_api_key, timeout=10, max_retries=1)
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an academic advisor assistant. Identify students who need "
                        "urgent attention: CGPA below 6.0 or backlogs above 2. "
                        "List their names and reg_nos concisely. If none, say so."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Student list:\n{students_json}",
                },
            ],
            max_tokens=200,
            temperature=0,
        )
        summary = response.choices[0].message.content.strip()
        if summary:
            return f"📊 **Department Alert (Faculty View)**:\n{summary}"
    except Exception as exc:
        logger.warning(f"Faculty alert: GPT-4o-mini call failed: {exc}")

    return None
