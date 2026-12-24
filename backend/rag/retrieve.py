import asyncio
import logging
import math
import re
import time
from typing import Any

from backend.core.config import settings
from backend.core.observability import get_current_trace
from backend.rag.chroma_store import COLLECTION_NAME, get_chroma_client
from backend.rag.embeddings import get_embeddings

logger = logging.getLogger(__name__)

# exp(-L2) similarity floor. Short spoken questions ("who is the principal") score ~0.32-0.34
# against the right section, so 0.35 dropped correct answers; the reranker orders what passes.
MIN_SIMILARITY = 0.28
# One-word queries ("principal") embed poorly (~0.24 even for the right section); accept a weaker
# vector match when the chunk literally contains a query term.
MIN_KEYWORD_SIMILARITY = 0.2

# Load reranker at module import - runs once when server starts
_reranker = None
try:
    from sentence_transformers import CrossEncoder

    _reranker = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2")
    # The first predict initializes the device kernels (~1-2s, vs ~0.01s after); pay it at startup
    # instead of on the first user question, which matters for Alexa's ~8s response budget.
    _reranker.predict([("warm up", "warm up")], show_progress_bar=False)
    logger.info("Cross-encoder reranker loaded successfully")
except Exception as exc:
    logger.warning("Reranker load failed, reranking disabled: %s", exc)
    _reranker = None


async def _rerank(query: str, docs: list[dict]) -> list[dict]:
    if len(docs) <= 1 or _reranker is None:
        return docs
    try:
        pairs = [(query, doc["text"]) for doc in docs]
        scores = await asyncio.to_thread(_reranker.predict, pairs, show_progress_bar=False)
        for doc, score in zip(docs, scores):
            doc["rerank_score"] = round(float(score), 4)
        reranked = sorted(
            docs, key=lambda d: d.get("rerank_score", 0), reverse=True
        )
        return reranked[:min(3, len(reranked))]
    except Exception as exc:
        logger.warning("Reranking failed, returning original: %s", exc)
        return docs


STOPWORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "can",
    "document",
    "does",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "pdf",
    "say",
    "the",
    "this",
    "to",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "with",
}


def _query_terms(query: str) -> set[str]:
    return {
        term
        for term in re.findall(r"[a-z0-9]+", query.lower())
        if len(term) >= 3 and term not in STOPWORDS
    }


def _similarity_from_distance(distance: float | None) -> float | None:
    if distance is None:
        return None
    return round(math.exp(-float(distance)), 4)


def student_visible_sources() -> set[str]:
    """Names of the indexed documents that students may see."""
    client = get_chroma_client()
    if client is None:
        return set()
    try:
        rows = client.get_collection(name=COLLECTION_NAME).get(
            where={"visibility": "student"}, include=["metadatas"]
        )
    except Exception:
        return set()
    return {str(metadata.get("source")) for metadata in rows.get("metadatas") or []}


async def retrieve_documents(query: str, k: int = 3, role: str = "student", trace=None) -> list[dict[str, Any]]:
    trace = trace if trace is not None else get_current_trace()
    logger.debug("RAG retrieve trace: %s", type(trace).__name__ if trace is not None else "None")
    start = time.time()

    def _record_retrieval(docs: list[dict[str, Any]], original_count: int) -> None:
        if trace is None:
            return

        try:
            output = {
                "chunks_returned": len(docs),
                "zero_result": len(docs) == 0,
                "top_score": docs[0]["score"] if docs else 0.0,
                "sources": [(doc.get("source") or {}).get("document") for doc in docs],
                "latency_ms": int((time.time() - start) * 1000),
                "reranking_applied": any("rerank_score" in d for d in docs),
                "original_chunks_from_chroma": original_count,
                "chunks_after_reranking": len(docs),
                "chunks": [
                    {
                        "rank": i + 1,
                        "source": (doc.get("source") or {}).get("document", "unknown"),
                        "chroma_score": doc.get("score"),
                        "rerank_score": doc.get("rerank_score"),
                        "content_preview": doc.get("text", "")[:100],
                    }
                    for i, doc in enumerate(docs)
                ],
            }
        except Exception as exc:
            logger.debug("Langfuse RAG retrieval output build failed: %s", exc, exc_info=True)
            return

        try:
            span = trace.span(
                name="rag-retrieval",
                input={"query": query, "k": k, "role": role},
                output=output,
            )
            try:
                span.end(output=output)
            except Exception as exc:
                logger.debug("Langfuse RAG retrieval span end failed: %s", exc, exc_info=True)
        except Exception as exc:
            logger.debug("Langfuse RAG retrieval span failed: %s", exc, exc_info=True)

        if output["zero_result"]:
            try:
                trace.score(name="rag-zero-result", value=1.0)
            except Exception as exc:
                logger.debug("Langfuse RAG zero-result score failed: %s", exc, exc_info=True)

    def _finish(docs: list[dict[str, Any]], original_count: int | None = None) -> list[dict[str, Any]]:
        _record_retrieval(docs, len(docs) if original_count is None else original_count)
        return docs

    def _load_candidates() -> tuple[list[dict[str, Any]], int]:
        if not settings.chroma_dir.exists():
            return [], 0

        client = get_chroma_client()
        if client is None:
            return [], 0
        try:
            collection = client.get_collection(name=COLLECTION_NAME)
        except Exception:
            return [], 0

        if collection.count() == 0:
            return [], 0

        normalized_role = str(role or "student").strip().lower()
        embeddings = get_embeddings()
        query_embedding = embeddings.embed_query(query)
        result = collection.query(
            query_embeddings=[query_embedding],
            n_results=k,
            # Filter in the query, so staff-only chunks don't use up a student's k results.
            where={"visibility": "student"} if normalized_role == "student" else None,
            include=["documents", "metadatas", "distances"],
        )

        documents = result.get("documents", [[]])[0]
        metadatas = result.get("metadatas", [[]])[0]
        distances = result.get("distances", [[]])[0]

        query_terms = _query_terms(query)
        candidate_docs: list[dict[str, Any]] = []

        for text, metadata, distance in zip(documents, metadatas, distances):
            text = str(text or "").strip()
            if not text:
                continue

            metadata = metadata or {}
            visibility = str(metadata.get("visibility", "faculty")).strip().lower()
            if normalized_role == "student" and visibility != "student":
                continue

            similarity = _similarity_from_distance(distance)
            matched_terms = sorted(
                term for term in query_terms if term in text.lower()
            )
            min_similarity = MIN_KEYWORD_SIMILARITY if matched_terms else MIN_SIMILARITY
            if similarity is not None and similarity < min_similarity:
                continue

            candidate_docs.append(
                {
                    "text": text,
                    "score": _similarity_from_distance(distance),
                    "matched_terms": matched_terms,
                    "source": {
                        "document": metadata.get("source", "Unknown"),
                        "page": metadata.get("page"),
                        "chunk_index": metadata.get("chunk_index"),
                        "visibility": visibility,
                    },
                }
            )

        return candidate_docs, len(candidate_docs)

    docs, original_count = await asyncio.to_thread(_load_candidates)
    docs = await _rerank(query, docs)
    return _finish(docs, original_count)
