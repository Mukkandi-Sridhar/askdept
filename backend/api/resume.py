import asyncio
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile, status

from backend.auth.firebase_auth import AuthUser, dev_profile_from_auth_user, verify_firebase_token
from backend.core.config import settings
from backend.core.policy import normalize_role
from backend.database.neo4j_client import db_client
from backend.rag.chroma_store import get_chroma_client
from backend.rag.embeddings import get_embeddings
from backend.rag.ingest import _chunk_text, _extract_pdf


router = APIRouter(prefix="/api/resume")

RESUME_COLLECTION = "student_resumes"
MAX_RESUME_BYTES = 5 * 1024 * 1024
FACULTY_ROLES = {"faculty", "hod", "admin"}


def _get_resume_collection():
    """Get or create the student_resumes ChromaDB collection."""
    client = get_chroma_client(required=True)
    return client.get_or_create_collection(
        name=RESUME_COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )


def _resolve_resume_dir() -> Path:
    d = settings.upload_dir / "resumes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_reg_no(value: str | None) -> str:
    reg_no = re.sub(r"[^A-Za-z0-9_-]", "", str(value or "").strip()).upper()
    if not reg_no:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration number is required.",
        )
    return reg_no


async def _resolve_auth_context(authorization: str | None) -> tuple[AuthUser, dict[str, Any], str]:
    auth_user = verify_firebase_token(authorization)
    profile = dev_profile_from_auth_user(auth_user)
    if profile is None:
        if auth_user.role_hint == "student" and auth_user.reg_no_hint:
            profile = {
                "uid": auth_user.uid,
                "role": "student",
                "reg_no": auth_user.reg_no_hint,
                "email": auth_user.email,
                "name": auth_user.display_name,
            }
        elif auth_user.role_hint in FACULTY_ROLES and auth_user.faculty_id_hint:
            profile = {
                "uid": auth_user.uid,
                "role": "faculty" if auth_user.role_hint in {"hod", "admin"} else auth_user.role_hint,
                "faculty_id": auth_user.faculty_id_hint,
                "email": auth_user.email,
                "name": auth_user.display_name,
            }
        else:
            profile = await asyncio.to_thread(db_client.get_user_profile, auth_user)

    role = normalize_role(str((profile or {}).get("role") or auth_user.role_hint or "student"))
    if role in {"hod", "admin"}:
        role = "faculty"
    return auth_user, dict(profile or {}), role


def _student_reg_no(profile: dict[str, Any], auth_user: AuthUser) -> str:
    return _clean_reg_no(profile.get("reg_no") or auth_user.reg_no_hint)


def _student_name_from_record(student: dict[str, Any] | None, fallback: str | None = None) -> str:
    if isinstance(student, dict):
        name = str(student.get("name") or "").strip()
        if name:
            return name
    return str(fallback or "Student").strip() or "Student"


def _validate_resume_file(file: UploadFile, content: bytes) -> None:
    filename = Path(file.filename or "").name
    content_type = str(file.content_type or "").split(";", 1)[0].strip().lower()
    if Path(filename).suffix.lower() != ".pdf" or content_type not in {"application/pdf", "application/octet-stream", ""}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF resumes are supported.",
        )
    if len(content) > MAX_RESUME_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Resume must be 5MB or smaller.",
        )


def _ingest_resume_to_collection(
    file_path: Path, reg_no: str, student_name: str
) -> dict[str, Any]:
    """
    Extract and index a student resume into the isolated resume collection.
    """
    sections, _pages = _extract_pdf(file_path)
    embeddings = get_embeddings()
    collection = _get_resume_collection()

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict[str, Any]] = []

    for section in sections or [{"text": file_path.name, "page": 0}]:
        chunks = _chunk_text(str(section.get("text") or file_path.name)) or [file_path.name]
        for chunk in chunks:
            chunk_index = len(documents) + 1
            ids.append(f"resume-{reg_no}-c{chunk_index}")
            documents.append(chunk)
            metadatas.append(
                {
                    "reg_no": reg_no,
                    "student_name": student_name,
                    "source": file_path.name,
                    "chunk_index": chunk_index,
                    "visibility": "resume",
                }
            )

    try:
        collection.delete(where={"reg_no": reg_no})
    except Exception:
        pass

    if documents:
        vectors = embeddings.embed_documents(documents)
        collection.add(
            ids=ids,
            documents=documents,
            metadatas=metadatas,
            embeddings=vectors,
        )

    return {
        "status": "indexed",
        "reg_no": reg_no,
        "student_name": student_name,
        "chunks": len(documents),
        "file": file_path.name,
    }


def _strip_resume_pii(text: str) -> str:
    cleaned = re.sub(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", "[email]", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\+?[\d\s\-().]{10,15}", "[phone]", cleaned)
    return cleaned


def _search_resumes(query: str, role: str = "student", k: int = 5) -> list[dict[str, Any]]:
    """
    Vector search over student_resumes with role-specific redaction.
    """
    query = str(query or "").strip()
    if not query:
        return []

    collection = _get_resume_collection()
    vector = get_embeddings().embed_query(query)
    result = collection.query(
        query_embeddings=[vector],
        n_results=max(1, int(k) * 4),
        include=["documents", "metadatas", "distances"],
    )

    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    faculty_view = normalize_role(role) in FACULTY_ROLES
    # One entry per student (best chunk first, up to 2 snippets): callers count results as
    # students, so returning raw chunks over-counted students with several matching chunks.
    by_student: dict[str, dict[str, Any]] = {}

    for text, metadata, distance in zip(documents, metadatas, distances):
        distance_value = float(distance)
        if distance_value > 1.5:
            continue
        metadata = metadata or {}
        display_text = str(text or "")
        if not faculty_view:
            display_text = _strip_resume_pii(display_text)[:200]
        key = str(metadata.get("reg_no") or metadata.get("student_name") or "")
        if key in by_student:
            snippets = by_student[key]["snippets"]
            if len(snippets) < 2:
                snippets.append(display_text)
            continue
        if len(by_student) >= k:
            continue
        item = {
            "student_name": metadata.get("student_name", "Student"),
            "reg_no": metadata.get("reg_no", ""),
            "snippets": [display_text],
            "score": round(max(0.0, 1.0 - distance_value), 4),
            "chunk_index": metadata.get("chunk_index"),
        }
        if faculty_view:
            item["source"] = metadata.get("source", "")
        by_student[key] = item

    matches = list(by_student.values())
    for item in matches:
        item["text"] = " … ".join(item.pop("snippets"))
    return matches


def _list_resumes() -> list[dict[str, Any]]:
    """
    Return unique uploaders from the resume collection.
    """
    collection = _get_resume_collection()
    result = collection.get(include=["metadatas"])
    metadatas = result.get("metadatas") or []
    grouped: dict[str, dict[str, Any]] = {}

    for metadata in metadatas:
        metadata = metadata or {}
        reg_no = str(metadata.get("reg_no") or "").strip().upper()
        if not reg_no:
            continue
        entry = grouped.setdefault(
            reg_no,
            {
                "reg_no": reg_no,
                "student_name": metadata.get("student_name", "Student"),
                "chunk_count": 0,
                "filename": metadata.get("source", f"{reg_no}.pdf"),
            },
        )
        entry["chunk_count"] += 1
        if metadata.get("source"):
            entry["filename"] = metadata["source"]

    return sorted(grouped.values(), key=lambda item: str(item.get("reg_no", "")))


@router.post("/upload")
async def upload_resume(
    file: UploadFile = File(...),
    reg_no: str | None = Form(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    auth_user, profile, role = await _resolve_auth_context(authorization)

    if role == "student":
        target_reg_no = _student_reg_no(profile, auth_user)
    elif role in FACULTY_ROLES:
        target_reg_no = _clean_reg_no(reg_no)
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students and faculty can upload resumes.",
        )

    student = await asyncio.to_thread(db_client.get_student_data, target_reg_no)
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student {target_reg_no} was not found.",
        )

    content = await file.read()
    _validate_resume_file(file, content)

    student_name = _student_name_from_record(student, profile.get("name") or auth_user.display_name)
    resume_dir = _resolve_resume_dir()
    file_path = resume_dir / f"{target_reg_no}.pdf"
    await asyncio.to_thread(file_path.write_bytes, content)

    result = await asyncio.to_thread(
        _ingest_resume_to_collection,
        file_path,
        target_reg_no,
        student_name,
    )

    uploaded_at = datetime.now(timezone.utc).isoformat()
    updated = await asyncio.to_thread(
        db_client.update_student_data,
        target_reg_no,
        {
            "has_resume": True,
            "resume_filename": f"{target_reg_no}.pdf",
            "resume_uploaded_at": uploaded_at,
        },
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Resume was indexed, but the student record could not be updated.",
        )

    return {
        "status": "indexed",
        "reg_no": result["reg_no"],
        "student_name": result["student_name"],
        "chunks": result["chunks"],
    }


@router.delete("/mine")
async def delete_my_resume(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    auth_user, profile, role = await _resolve_auth_context(authorization)
    if role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can delete their own resume.",
        )

    reg_no = _student_reg_no(profile, auth_user)
    file_path = _resolve_resume_dir() / f"{reg_no}.pdf"
    deleted_file = False
    if file_path.exists():
        await asyncio.to_thread(file_path.unlink)
        deleted_file = True

    collection = _get_resume_collection()
    try:
        collection.delete(where={"reg_no": reg_no})
    except Exception:
        pass

    await asyncio.to_thread(
        db_client.update_student_data,
        reg_no,
        {
            "has_resume": False,
            "resume_filename": None,
            "resume_uploaded_at": None,
        },
    )

    return {"status": "deleted", "reg_no": reg_no, "deleted_file": deleted_file}


@router.get("/list")
async def list_resumes(
    authorization: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    _auth_user, _profile, role = await _resolve_auth_context(authorization)
    if role not in FACULTY_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty can list uploaded resumes.",
        )
    return await asyncio.to_thread(_list_resumes)


@router.get("/mine")
async def get_my_resume(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    auth_user, profile, role = await _resolve_auth_context(authorization)
    if role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can view their own resume status.",
        )

    reg_no = _student_reg_no(profile, auth_user)
    student = await asyncio.to_thread(db_client.get_student_data, reg_no)
    student = student or {}
    return {
        "has_resume": bool(student.get("has_resume")),
        "filename": student.get("resume_filename"),
        "uploaded_at": student.get("resume_uploaded_at"),
    }
