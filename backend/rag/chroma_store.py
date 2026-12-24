from __future__ import annotations

import threading
from typing import Any

from backend.core.config import settings


COLLECTION_NAME = "department_docs"
_chroma_client: Any | None = None
_chroma_lock = threading.Lock()


def get_chromadb(*, required: bool = False):
    try:
        import chromadb
    except ImportError as exc:
        if required:
            raise RuntimeError(
                "Document indexing is unavailable because chromadb is not installed."
            ) from exc
        return None

    return chromadb


def get_chroma_client(*, required: bool = False):
    global _chroma_client
    with _chroma_lock:
        if _chroma_client is None:
            chromadb = get_chromadb(required=required)
            if chromadb is None:
                return None
            _chroma_client = chromadb.PersistentClient(path=str(settings.chroma_dir))
        return _chroma_client
