from __future__ import annotations

import threading  # FIXED: guard singleton Chroma client initialization across threads.
from typing import Any

from backend.core.config import settings


COLLECTION_NAME = "department_docs"
_chroma_client: Any | None = None
_chroma_lock = threading.Lock()  # FIXED: prevent concurrent first-request client construction.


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
    with _chroma_lock:  # FIXED: make singleton check/create atomic.
        if _chroma_client is None:  # FIXED: only one thread should observe and initialize the missing client.
            chromadb = get_chromadb(required=required)  # FIXED: resolve chromadb inside the lock for first initialization.
            if chromadb is None:  # FIXED: preserve optional-client behavior when chromadb is unavailable.
                return None  # FIXED: return no client instead of constructing.
            _chroma_client = chromadb.PersistentClient(path=str(settings.chroma_dir))  # FIXED: assign singleton while holding the lock.
        return _chroma_client  # FIXED: return the initialized singleton from the protected section.
