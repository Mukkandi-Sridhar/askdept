import functools  # FIXED: cache the embedding model singleton per process.

from backend.core.config import settings


@functools.lru_cache(maxsize=1)  # FIXED: construct embeddings only once per process.
def get_embeddings():
    if settings.openai_api_key:
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=settings.openai_embedding_model,
            api_key=settings.openai_api_key,
        )

    from langchain_huggingface import HuggingFaceEmbeddings

    return HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")
