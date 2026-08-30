import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException

from backend.auth.firebase_auth import dev_profile_from_auth_user, verify_firebase_token
from backend.core.config import settings
from backend.database.neo4j_client import db_client
from backend.llm.responses import build_response


router = APIRouter()


def _duration_ms(started_at: float) -> int:
    return int((time.perf_counter() - started_at) * 1000)


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


@router.get("/me")
async def me(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    started_at = time.perf_counter()
    intent = "profile_query"
    uid = None

    try:
        auth_user = verify_firebase_token(authorization)
        uid = auth_user.uid
        profile = dev_profile_from_auth_user(auth_user)
        if profile is None:
            profile = await asyncio.wait_for(
                asyncio.to_thread(db_client.get_user_profile, auth_user),
                timeout=settings.student_tool_timeout_seconds,
            )

        if not profile:
            return build_response(
                status="error",
                intent=intent,
                answer="Your user profile was not found. Please contact the department admin.",
                error="profile_not_found",
                duration_ms=_duration_ms(started_at),
            )

        # Derive meaningful name for faculty/HOD when no explicit name exists
        explicit_name = profile.get("name") or auth_user.display_name or ""
        if not explicit_name and auth_user.email:
            # Extract readable name from email: e.g. faculty@example.edu -> "Faculty"
            email_name = auth_user.email.split("@")[0]
            explicit_name = email_name.replace(".", " ").replace("_", " ").title()
        if not explicit_name and getattr(auth_user, "faculty_id_hint", None):
            # Fall back to faculty_id as readable identifier
            explicit_name = f"{profile.get('role', 'User').title()} {auth_user.faculty_id_hint}"
        if not explicit_name:
            explicit_name = profile.get("role", "user").title() or "Department User"

        safe_profile = {
            "uid": uid,
            "role": str(profile.get("role", "")).lower(),
            "email": profile.get("email") or auth_user.email or "",
            "name": explicit_name,
        }
        
        reg_no = profile.get("reg_no")
        if reg_no:
            safe_profile["reg_no"] = str(reg_no).strip().upper()
            # If student, fetch and include full academic info
            if safe_profile["role"] == "student" and not profile.get("dev_mode"):
                student_data = await asyncio.to_thread(db_client.get_student_data, safe_profile["reg_no"])
                if student_data:
                    safe_profile["academic"] = _json_safe(student_data)

        return build_response(
            status="answered",
            intent=intent,
            answer="Profile loaded successfully.",
            data=safe_profile,
            tool_used="get_user_profile",
            duration_ms=_duration_ms(started_at),
        )

    except asyncio.TimeoutError:
        return build_response(
            status="error",
            intent=intent,
            answer="Request took too long. Please try again.",
            error="timeout",
            duration_ms=_duration_ms(started_at),
        )
    except HTTPException as exc:
        return build_response(
            status="error",
            intent=intent,
            answer=str(exc.detail),
            error="auth_error",
            duration_ms=_duration_ms(started_at),
        )
    except Exception:
        return build_response(
            status="error",
            intent=intent,
            answer="I could not load your profile right now.",
            error="internal_error",
            duration_ms=_duration_ms(started_at),
        )
