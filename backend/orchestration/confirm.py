"""Hold every data change until the user confirms it in their next message.

The model can be talked into a change by text it reads in a resume or document, or can mishear
a command. So a write tool called by the agent only records what would change. It runs if the
user's next message is a plain "yes", and with the values that were read out to them.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from cachetools import TTLCache

from backend.core.policy import can_manage_documents, can_mutate_student_data
from backend.database.neo4j_client import db_client
from backend.database.validation import validate_student, validate_student_update

WRITE_TOOLS = {"update_student_data", "add_student", "remove_student", "delete_department_document"}

_YES = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "confirmed", "proceed", "correct", "go", "do"}
_FILLER = {"please", "ahead", "it", "that", "thats", "is", "right", "and", "save", "update", "delete", "remove", "add"}

Pending = dict[str, Any]
_pending: TTLCache = TTLCache(maxsize=1024, ttl=300)


def is_yes(message: str) -> bool:
    """True for "yes", "ok go ahead" and the like, but not for "yes but make it 90"."""
    words = re.findall(r"[a-z]+|\d+", message.lower().replace("'", ""))
    return bool(words) and bool(_YES & set(words)) and set(words) <= _YES | _FILLER


class WriteGuard:
    """Tracks confirmation for one user message."""

    def __init__(self, uid: str | None, session_id: str | None, message: str) -> None:
        self._key = (uid or "", session_id or "")
        waiting: list[Pending] = _pending.pop(self._key, [])
        self._confirmed = waiting if is_yes(message) else []

    async def check(self, tool: str, args: dict[str, Any], role: str) -> tuple[dict[str, Any] | None, str]:
        """Return (arguments to run, "") if confirmed, or (None, text for the model) if not."""
        allowed = can_manage_documents(role) if tool == "delete_department_document" else can_mutate_student_data(role)
        if not allowed:
            return None, "Permission denied for this tool."

        prepared, summary = await _prepare(tool, args)
        if prepared is None:
            return None, summary

        same_tool = [item for item in self._confirmed if item["tool"] == tool]
        match = next((item for item in same_tool if item["args"] == prepared), None)
        if match is not None:
            self._confirmed.remove(match)
            return match["args"], ""

        waiting = _pending.get(self._key, [])
        if not any(item["tool"] == tool and item["args"] == prepared for item in waiting):
            _pending[self._key] = [*waiting, {"tool": tool, "args": prepared}]
        return None, (
            f"NOT DONE YET. This needs the user's confirmation: {summary}. "
            "Read this back to the user and ask them to reply yes. Don't say it has been done. "
            "When they say yes, call this tool again with the same values."
        )


async def _prepare(tool: str, args: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Resolve names and values, and describe the change."""
    if tool == "update_student_data":
        from backend.mcp.server import _normalize_update_arguments

        reg_no, raw_fields, error = await _normalize_update_arguments(args)
        if error:
            return None, error
        fields = validate_student_update(raw_fields)
        if not fields:
            return None, "Error: no valid fields to update. Register number, role and login fields can't be changed."
        student = await asyncio.to_thread(db_client.get_student_data, reg_no)
        if not student:
            return None, f"No student found with register number {reg_no}."
        changes = ", ".join(f"{key} from {student.get(key, 'empty')} to {value}" for key, value in fields.items())
        return {"reg_no": reg_no, "fields": fields}, f"change {student.get('name', 'student')} ({reg_no}): {changes}"

    if tool == "add_student":
        data = validate_student(args.get("data") if isinstance(args.get("data"), dict) else {})
        reg_no = data.get("reg_no")
        if not reg_no:
            return None, "Error: a valid 10-character register number is required."
        if await asyncio.to_thread(db_client.get_student_data, reg_no):
            return None, f"A student with register number {reg_no} already exists. Use update_student_data instead."
        details = ", ".join(f"{key} {value}" for key, value in data.items() if key != "reg_no")
        return {"data": data}, f"add student {reg_no} ({details})"

    if tool == "remove_student":
        reg_no = str(args.get("reg_no") or "").strip().upper()
        student = await asyncio.to_thread(db_client.get_student_data, reg_no)
        if not student:
            return None, f"No student found with register number {reg_no or '(none given)'}."
        return {"reg_no": reg_no}, f"permanently delete the record of {student.get('name', 'student')} ({reg_no})"

    filename = Path(str(args.get("filename") or "").strip()).name
    if not filename:
        return None, "Error: filename required."
    return {"filename": filename}, f"permanently delete the document {filename}"
