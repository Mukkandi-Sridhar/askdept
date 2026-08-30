import json
import re
from typing import Any


FIELD_ALIASES = {
    "attandance": "attendance",
    "attendence": "attendance",
    "attendance_percentage": "attendance",
    "attendance_percent": "attendance",
    "backlog": "backlogs",
}

PROTECTED_UPDATE_FIELDS = {
    "reg_no",
    "uid",
    "role",
    "password",
    "token",
    "api_key",
    "secret",
}


def _normalize_field_name(field: str) -> str:
    key = str(field or "").strip().lower()
    key = FIELD_ALIASES.get(key, key)
    key = re.sub(r"[^a-z0-9_ -]", "", key)
    key = re.sub(r"[\s-]+", "_", key)
    key = re.sub(r"_+", "_", key).strip("_")
    return FIELD_ALIASES.get(key, key)


def _coerce_value(field: str, value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value

    if isinstance(value, (list, tuple)):
        return [_coerce_value(field, item) for item in value]

    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=True, default=str)

    text = str(value).strip()
    lower = text.lower()
    if lower in {"true", "yes"}:
        return True
    if lower in {"false", "no"}:
        return False

    numeric_text = text[:-1].strip() if text.endswith("%") else text
    if re.fullmatch(r"-?\d+", numeric_text):
        number = int(numeric_text)
        if field == "backlogs":
            return max(0, number)
        return number
    if re.fullmatch(r"-?\d+\.\d+", numeric_text):
        number = float(numeric_text)
        if field == "cgpa":
            return max(0.0, min(10.0, number))
        if field == "attendance":
            return max(0.0, min(100.0, number))
        return number

    return text


def sanitize_student_fields(
    fields: dict[str, Any] | None,
    *,
    allow_identity_fields: bool = False,
) -> dict[str, Any]:
    """Sanitize arbitrary Student properties without forcing a fixed schema."""
    sanitized: dict[str, Any] = {}
    for raw_key, raw_value in (fields or {}).items():
        key = _normalize_field_name(raw_key)
        if not key:
            continue
        if not allow_identity_fields and key in PROTECTED_UPDATE_FIELDS:
            continue
        sanitized[key] = _coerce_value(key, raw_value)
    return sanitized


def validate_student(data: dict[str, Any] | None) -> dict[str, Any]:
    """Sanitize a full student record while preserving dynamic properties."""
    sanitized = sanitize_student_fields(data, allow_identity_fields=True)
    reg_no = str((data or {}).get("reg_no", "")).strip().upper()
    if re.match(r"^[A-Z0-9]{10}$", reg_no):
        sanitized["reg_no"] = reg_no
    return sanitized


def validate_student_update(fields: dict[str, Any]) -> dict[str, Any]:
    """Sanitize a partial update; arbitrary non-protected properties are allowed."""
    return sanitize_student_fields(fields, allow_identity_fields=False)
