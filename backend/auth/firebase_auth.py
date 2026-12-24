from dataclasses import dataclass

from fastapi import HTTPException, status

from backend.core.config import settings
from backend.core.firebase_app import initialize_firebase_app


@dataclass(frozen=True)
class AuthUser:
    uid: str
    email: str | None = None
    display_name: str | None = None
    reg_no_hint: str | None = None
    role_hint: str | None = None
    faculty_id_hint: str | None = None
    email_verified: bool = False


def dev_profile_from_auth_user(auth_user: AuthUser) -> dict[str, str | None] | None:
    """Return a complete dev-mode profile without touching Firestore/Neo4j."""
    if settings.auth_mode != "dev" or not auth_user.uid.startswith("dev_"):
        return None

    role = (auth_user.role_hint or "student").lower()
    profile: dict[str, str | None] = {
        "uid": auth_user.uid,
        "role": "faculty" if role in {"faculty", "hod", "admin"} else "student",
        "email": auth_user.email,
        "name": auth_user.display_name or "Dev User",
        "dev_mode": "true",
    }
    if profile["role"] == "student":
        profile["reg_no"] = (auth_user.reg_no_hint or auth_user.uid.removeprefix("dev_")).upper()
    else:
        profile["faculty_id"] = auth_user.faculty_id_hint or "F001"
    return profile


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization must be Bearer <token>",
        )

    return token.strip()


def verify_firebase_token(authorization: str | None) -> AuthUser:
    token = _extract_bearer_token(authorization)

    if settings.auth_mode == "dev" and token.startswith("dev:"):
        val = token.split(":", 1)[1].upper()
        if val == "FACULTY":
            return AuthUser(uid="dev_faculty", email=f"faculty@{settings.email_domain}", role_hint="faculty", faculty_id_hint="F001", display_name="Dev Faculty")
        return AuthUser(uid=f"dev_{val}", email=f"{val}@{settings.email_domain}", role_hint="student", reg_no_hint=val, display_name=f"Dev Student {val}")

    initialize_firebase_app()

    try:
        from firebase_admin import auth
        decoded_token = auth.verify_id_token(token)
        uid = decoded_token.get("uid")
        email = decoded_token.get("email")
        
        # Extract role/reg_no from custom claims if present
        role_hint = decoded_token.get("role")
        reg_no_hint = decoded_token.get("reg_no")
        faculty_id_hint = decoded_token.get("faculty_id")

        return AuthUser(
            uid=uid,
            email=email,
            role_hint=role_hint,
            reg_no_hint=reg_no_hint,
            faculty_id_hint=faculty_id_hint,
            email_verified=bool(decoded_token.get("email_verified")),
            display_name=decoded_token.get("name", email)
        )
    except Exception as exc:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Firebase token verification failed: {exc}")
        
        # Determine if this was a network failure (DNS, etc)
        details = "Invalid Firebase token"
        exc_str = str(exc).lower()
        if "getaddrinfo" in exc_str or "certificatefetcherror" in exc_str or "transporterror" in exc_str:
            details = "Network error during Firebase verification. Please check your internet connection."

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=details,
        ) from exc
