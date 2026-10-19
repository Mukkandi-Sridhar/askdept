import functools  # FIXED: cache the embedding model singleton per process.

from backend.core.config import settings


@functools.lru_cache(maxsize=1)  # FIXED: construct embeddings only once per process.
def get_embeddings():
    if settings.openai_api_key:
        import httpx
        from langchain_openai import OpenAIEmbeddings

        # Keep the connection pooled (httpx default drops it after 5s idle, costing a TLS
        # handshake on every query after a pause); backend.main pings it to keep it warm.
        return OpenAIEmbeddings(
            model=settings.openai_embedding_model,
            api_key=settings.openai_api_key,
            timeout=10,
            max_retries=1,
            http_client=httpx.Client(
                timeout=10,
                limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=120),
            ),
        )

    from langchain_huggingface import HuggingFaceEmbeddings

    return HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")
