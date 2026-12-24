import functools

import httpx
from openai import OpenAI

from backend.core.config import settings

BATCH_SIZE = 256


class Embeddings:
    def __init__(self) -> None:
        # Keep the connection pooled (httpx default drops it after 5s idle, costing a TLS
        # handshake on every query after a pause); backend.main pings it to keep it warm.
        self._client = OpenAI(
            api_key=settings.openai_api_key,
            timeout=10,
            max_retries=1,
            http_client=httpx.Client(
                timeout=10,
                limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=120),
            ),
        )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            response = self._client.embeddings.create(
                model=settings.openai_embedding_model, input=texts[start : start + BATCH_SIZE]
            )
            vectors.extend(item.embedding for item in response.data)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


@functools.lru_cache(maxsize=1)
def get_embeddings() -> Embeddings:
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not set, so documents cannot be indexed or searched.")
    return Embeddings()
