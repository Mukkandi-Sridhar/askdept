"""backend/api/upload.py — Document upload & version management (faculty-only)."""

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile, status

from backend.auth.firebase_auth import dev_profile_from_auth_user, verify_firebase_token
from backend.core.config import settings
from backend.llm.responses import build_response
from backend.core.policy import can_manage_documents, normalize_role
from backend.database.neo4j_client import db_client


router = APIRouter()

SUPPORTED_DOCUMENT_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".txt",
    ".csv",
    ".jpg",
    ".jpeg",
    ".png",
}

SUPPORTED_DOCUMENT_CONTENT_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/plain",
    "image/jpeg",
    "image/png",
    "text/csv",
}

GENERIC_UPLOAD_CONTENT_TYPES = {"", "application/octet-stream"}

SUPPORTED_DOCUMENT_MESSAGE = "Supported: PDF, Word, PPT, Excel, TXT, CSV, Images."


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _verify_token_only(authorization: str | None) -> "AuthUser":
    """Verify Firebase token only. Role check happens in each endpoint."""
    return verify_firebase_token(authorization)


def _faculty_only(authorization: str | None) -> "AuthUser":
    """Backward-compatible verifier for the legacy /upload_pdf route."""
    return _verify_token_only(authorization)


def _resolve_upload_dir() -> Path:
    """Return the upload directory, creating it if necessary."""
    d = settings.upload_dir
    d.mkdir(parents=True, exist_ok=True)
    return d


def _upload_content_type(file: UploadFile) -> str:
    return str(file.content_type or "").split(";", 1)[0].strip().lower()


def _validate_supported_document(file: UploadFile) -> str:
    filename = (file.filename or "").strip()
    safe_name = Path(filename).name
    ext = Path(safe_name).suffix.lower()
    content_type = _upload_content_type(file)
    if (
        not safe_name
        or ext not in SUPPORTED_DOCUMENT_EXTENSIONS
        or content_type not in SUPPORTED_DOCUMENT_CONTENT_TYPES | GENERIC_UPLOAD_CONTENT_TYPES
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=SUPPORTED_DOCUMENT_MESSAGE,
        )
    return safe_name


def _version_existing_file(file_path: Path) -> str | None:
    """If file_path exists, rename it to {stem}_v{timestamp}{ext}.

    Returns the versioned filename (stem only) if the file was renamed, else None.
    """
    if not file_path.exists():
        return None
    ts = int(datetime.now(timezone.utc).timestamp())
    versioned = file_path.with_name(f"{file_path.stem}_v{ts}{file_path.suffix}")
    file_path.rename(versioned)
    return versioned.name


def _write_doc_version_record(
    db,
    filename: str,
    version_timestamp: str,
    uploaded_by_uid: str,
    chunks_indexed: int,
) -> None:
    """Write a doc_versions record to Firestore (silently degrades on error)."""
    try:
        db.collection("doc_versions").add({
            "filename": filename,
            "version_timestamp": version_timestamp,
            "uploaded_by_uid": uploaded_by_uid,
            "chunks_indexed": chunks_indexed,
        })
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning(f"doc_versions write failed: {exc}")


def _log_upload_audit(
    faculty_uid: str,
    faculty_name: str,
    filename: str,
) -> None:
    """Log a document upload event to the audit_logs collection."""
    db_client.log_audit({
        "faculty_uid": faculty_uid,
        "faculty_name": faculty_name,
        "action": "document_upload",
        "filename": filename,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def _document_manager_profile(authorization: str | None) -> tuple["AuthUser", dict[str, Any], str]:
    auth_user = verify_firebase_token(authorization)
    from backend.database.neo4j_client import db_client as _db
    profile = dev_profile_from_auth_user(auth_user)
    if profile is None:
        try:
            profile = await asyncio.wait_for(
                asyncio.to_thread(_db.get_user_profile, auth_user),
                timeout=settings.student_tool_timeout_seconds,
            )
        except Exception:
            profile = {"role": auth_user.role_hint, "uid": auth_user.uid}
    role = normalize_role((profile or {}).get("role", auth_user.role_hint))
    return auth_user, profile or {}, role


def _document_stats_from_storage() -> dict[str, Any]:
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    files = [
        path
        for path in sorted(settings.upload_dir.iterdir())
        if path.is_file() and path.suffix.lower() in SUPPORTED_DOCUMENT_EXTENSIONS
    ]
    stats: dict[str, Any] = {
        "total_docs": len(files),
        "total_chunks": 0,
        "student_docs": 0,
        "faculty_docs": 0,
        "total_bytes": sum(path.stat().st_size for path in files),
        "by_extension": {},
        "by_visibility": {"student": 0, "faculty": 0},
    }

    try:
        from backend.rag.chroma_store import COLLECTION_NAME, get_chroma_client
        client = get_chroma_client()
        collection = client.get_or_create_collection(COLLECTION_NAME) if client else None
    except Exception:
        collection = None

    for file_path in files:
        extension = file_path.suffix.lower().lstrip(".")
        stats["by_extension"][extension] = stats["by_extension"].get(extension, 0) + 1
        visibility = "student"
        chunk_count = 0

        if collection is not None:
            try:
                chunk_rows = collection.get(where={"source": file_path.name}, include=[])
                chunk_count = len(chunk_rows.get("ids") or [])
            except Exception:
                chunk_count = 0
            try:
                metadata_rows = collection.get(where={"source": file_path.name}, include=["metadatas"])
                metadatas = metadata_rows.get("metadatas") or []
                first_visibility = next(
                    (
                        str(metadata.get("visibility") or "").strip().lower()
                        for metadata in metadatas
                        if isinstance(metadata, dict) and metadata.get("visibility")
                    ),
                    "",
                )
                if first_visibility in {"student", "faculty"}:
                    visibility = first_visibility
            except Exception:
                pass

        stats["total_chunks"] += chunk_count
        stats["by_visibility"][visibility] = stats["by_visibility"].get(visibility, 0) + 1
        if visibility == "faculty":
            stats["faculty_docs"] += 1
        else:
            stats["student_docs"] += 1

    return stats


def _document_rows_from_storage() -> list[dict[str, Any]]:
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    files = [
        path
        for path in sorted(settings.upload_dir.iterdir())
        if path.is_file() and path.suffix.lower() in SUPPORTED_DOCUMENT_EXTENSIONS
    ]
    try:
        from backend.rag.chroma_store import COLLECTION_NAME, get_chroma_client
        client = get_chroma_client()
        collection = client.get_or_create_collection(COLLECTION_NAME) if client else None
    except Exception:
        collection = None

    rows: list[dict[str, Any]] = []
    for file_path in files:
        visibility = "-"
        chunks_indexed = 0
        sample_chunk = ""
        chunk_metadata: dict[str, Any] = {}
        if collection is not None:
            try:
                chunk_rows = collection.get(
                    where={"source": file_path.name},
                    include=["documents", "metadatas"],
                )
                ids = chunk_rows.get("ids") or []
                documents = chunk_rows.get("documents") or []
                metadatas = chunk_rows.get("metadatas") or []
                chunks_indexed = len(ids)
                sample_chunk = str(documents[0] or "")[:600] if documents else ""
                first_metadata = next((item for item in metadatas if isinstance(item, dict)), {})
                chunk_metadata = dict(first_metadata or {})
                metadata_visibility = str(chunk_metadata.get("visibility") or "").strip().lower()
                if metadata_visibility in {"student", "faculty"}:
                    visibility = metadata_visibility
            except Exception:
                pass
        rows.append({
            "filename": file_path.name,
            "latest_upload": datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc).isoformat(),
            "total_versions": 1,
            "uploaded_by": "local",
            "chunks_indexed": chunks_indexed,
            "visibility": visibility,
            "size_bytes": file_path.stat().st_size,
            "extension": file_path.suffix.lower().lstrip("."),
            "sample_chunk": sample_chunk,
            "metadata": chunk_metadata,
        })
    return rows


# ---------------------------------------------------------------------------
# POST /upload  — new unified upload endpoint (faculty only)
# ---------------------------------------------------------------------------

@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    visibility: str = Form("student"),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    started_at = time.perf_counter()

    auth_user = _verify_token_only(authorization)

    from backend.database.neo4j_client import db_client as _db
    profile = await asyncio.to_thread(_db.get_user_profile, auth_user)
    role = normalize_role((profile or {}).get("role", auth_user.role_hint))
    faculty_name = (profile or {}).get("name") or auth_user.display_name or auth_user.email or "Unknown"

    if not can_manage_documents(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty accounts can upload department documents.",
        )

    safe_name = _validate_supported_document(file)
    upload_dir = _resolve_upload_dir()
    file_path = upload_dir / safe_name

    # Version existing file if it exists
    _version_existing_file(file_path)

    # Save new file
    content = await file.read()
    file_path.write_bytes(content)

    # Ingest into ChromaDB
    try:
        from backend.rag.ingest import ingest_document
        result = await asyncio.wait_for(
            asyncio.to_thread(ingest_document, file_path, visibility),
            timeout=settings.rag_tool_timeout_seconds,
        )
    except asyncio.TimeoutError:
        return build_response(
            status="error",
            intent="document_query",
            answer="Document indexing took too long. Please try again.",
            error="timeout",
            duration_ms=int((time.perf_counter() - started_at) * 1000),
        )
    except RuntimeError as exc:
        return build_response(
            status="error",
            intent="document_query",
            answer=str(exc),
            error="rag_unavailable",
            duration_ms=int((time.perf_counter() - started_at) * 1000),
        )

    chunks_indexed = int(result.get("chunks", 0))
    version_timestamp = datetime.now(timezone.utc).isoformat()

    # Write Firestore version record
    try:
        from backend.core.firebase_app import get_firestore_client
        _write_doc_version_record(
            get_firestore_client(),
            filename=safe_name,
            version_timestamp=version_timestamp,
            uploaded_by_uid=auth_user.uid,
            chunks_indexed=chunks_indexed,
        )
    except Exception:
        pass  # Non-fatal

    # Audit log for upload
    _log_upload_audit(
        faculty_uid=auth_user.uid,
        faculty_name=faculty_name,
        filename=safe_name,
    )

    return {
        "status": "success",
        "filename": safe_name,
        "chunks_indexed": chunks_indexed,
        "visibility": result.get("visibility", visibility),
        "version_timestamp": version_timestamp,
    }


# ---------------------------------------------------------------------------
# POST /upload_pdf  — backward-compatible alias (faculty only)
# ---------------------------------------------------------------------------

@router.post("/upload_pdf")
async def upload_pdf_legacy(
    file: UploadFile = File(...),
    visibility: str = Form("student"),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Backward-compatible alias for /upload."""
    started_at = time.perf_counter()

    auth_user = _faculty_only(authorization)

    from backend.database.neo4j_client import db_client as _db
    profile = await asyncio.to_thread(_db.get_user_profile, auth_user)
    role = normalize_role((profile or {}).get("role", auth_user.role_hint))
    faculty_name = (profile or {}).get("name") or auth_user.display_name or auth_user.email or "Unknown"

    if not can_manage_documents(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty accounts can upload or change department documents.",
        )

    safe_name = _validate_supported_document(file)

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    file_path = upload_dir / safe_name

    content = await file.read()
    file_path.write_bytes(content)

    try:
        from backend.rag.ingest import ingest_document
        result = await asyncio.wait_for(
            asyncio.to_thread(ingest_document, file_path, visibility),
            timeout=settings.rag_tool_timeout_seconds,
        )
    except asyncio.TimeoutError:
        return build_response(
            status="error",
            intent="document_query",
            answer="Document indexing took too long. Please try again.",
            error="timeout",
            duration_ms=int((time.perf_counter() - started_at) * 1000),
        )
    except RuntimeError as exc:
        return build_response(
            status="error",
            intent="document_query",
            answer=str(exc),
            error="rag_unavailable",
            duration_ms=int((time.perf_counter() - started_at) * 1000),
        )

    chunks = int(result.get("chunks", 0))
    version_timestamp = datetime.now(timezone.utc).isoformat()

    try:
        from backend.core.firebase_app import get_firestore_client
        _write_doc_version_record(
            get_firestore_client(),
            filename=safe_name,
            version_timestamp=version_timestamp,
            uploaded_by_uid=auth_user.uid,
            chunks_indexed=chunks,
        )
    except Exception:
        pass

    # Audit log for legacy upload too
    _log_upload_audit(
        faculty_uid=auth_user.uid,
        faculty_name=faculty_name,
        filename=safe_name,
    )

    return build_response(
        status="answered",
        intent="document_query",
        answer=f"Document indexed successfully. Extracted {chunks} pieces of information.",
        data=result,
        tool_used="ingest_document",
        duration_ms=int((time.perf_counter() - started_at) * 1000),
    )


# ---------------------------------------------------------------------------
# DELETE /documents/{filename}  — faculty only
# ---------------------------------------------------------------------------

@router.delete("/documents/{filename}")
async def delete_document(
    filename: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    started_at = time.perf_counter()
    auth_user = verify_firebase_token(authorization)

    from backend.database.neo4j_client import db_client as _db
    profile = await asyncio.to_thread(_db.get_user_profile, auth_user)
    role = normalize_role((profile or {}).get("role", auth_user.role_hint))

    if not can_manage_documents(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty accounts can delete department documents.",
        )

    safe_name = Path(filename).name
    file_path = Path(settings.upload_dir) / safe_name
    removed_file = False
    if file_path.exists():
        file_path.unlink()
        removed_file = True

    try:
        from backend.rag.chroma_store import COLLECTION_NAME, get_chroma_client
        client = get_chroma_client()
        if client is None:
            raise RuntimeError("ChromaDB is not available.")
        collection = client.get_collection(name=COLLECTION_NAME)
        collection.delete(where={"source": safe_name})
    except Exception:
        pass

    if removed_file:
        answer = f"Document {safe_name} deleted successfully."
    else:
        answer = f"Document {safe_name} was not found. Index cleanup attempted."
    return build_response(
        status="answered",
        intent="document_query",
        answer=answer,
        data={"filename": safe_name, "deleted": removed_file},
        tool_used="delete_document",
        duration_ms=int((time.perf_counter() - started_at) * 1000),
    )


# ---------------------------------------------------------------------------
# GET /documents  — faculty only, returns version history
# ---------------------------------------------------------------------------

@router.get("/documents/stats")
async def document_stats(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth_user, _profile, role = await _document_manager_profile(authorization)
    if not can_manage_documents(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty accounts can view document stats.",
        )
    stats = await asyncio.wait_for(
        asyncio.to_thread(_document_stats_from_storage),
        timeout=settings.rag_tool_timeout_seconds,
    )
    return {"status": "success", "stats": stats}


@router.get("/documents")
async def list_documents(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    auth_user = verify_firebase_token(authorization)

    from backend.database.neo4j_client import db_client as _db
    profile = dev_profile_from_auth_user(auth_user)
    if profile is None:
        try:
            profile = await asyncio.wait_for(
                asyncio.to_thread(_db.get_user_profile, auth_user),
                timeout=settings.student_tool_timeout_seconds,
            )
        except Exception:
            profile = {"role": auth_user.role_hint, "uid": auth_user.uid}
    role = normalize_role((profile or {}).get("role", auth_user.role_hint))

    if not can_manage_documents(role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty accounts can view the document list.",
        )

    documents = await asyncio.wait_for(
        asyncio.to_thread(_document_rows_from_storage),
        timeout=settings.rag_tool_timeout_seconds,
    )
    return {"status": "success", "documents": documents}
