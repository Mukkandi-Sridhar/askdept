from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from backend.core.config import settings

logger = logging.getLogger(__name__)

_client: Any | None = None
_client_init_attempted = False
_missing_key_warning_logged = False
_client_capabilities_logged = False
_current_trace: ContextVar[Any | None] = ContextVar("langfuse_current_trace", default=None)


class _NoOpSpan:
    def end(self, *args: Any, **kwargs: Any) -> None:
        return None

    def update(self, *args: Any, **kwargs: Any) -> None:
        return None

    def score(self, *args: Any, **kwargs: Any) -> None:
        return None

    def span(self, *args: Any, **kwargs: Any) -> "_NoOpSpan":
        return _NoOpSpan()

    def generation(self, *args: Any, **kwargs: Any) -> "_NoOpSpan":
        return _NoOpSpan()

    def __getattr__(self, name: str):
        def _noop(*args: Any, **kwargs: Any) -> None:
            return None

        return _noop


class _NoOpTrace:
    @property
    def id(self) -> str:
        return ""

    def update(self, *args: Any, **kwargs: Any) -> None:
        return None

    def score(self, *args: Any, **kwargs: Any) -> None:
        return None

    def span(self, *args: Any, **kwargs: Any) -> _NoOpSpan:
        return _NoOpSpan()

    def generation(self, *args: Any, **kwargs: Any) -> _NoOpSpan:
        return _NoOpSpan()

    def __getattr__(self, name: str):
        def _noop(*args: Any, **kwargs: Any) -> None:
            return None

        return _noop


def is_enabled() -> bool:
    global _missing_key_warning_logged

    if not settings.langfuse_secret_key:
        if not _missing_key_warning_logged:
            logger.warning("Langfuse disabled: LANGFUSE_SECRET_KEY is not configured.")
            _missing_key_warning_logged = True
        return False

    if not settings.langfuse_public_key:
        if not _missing_key_warning_logged:
            logger.warning("Langfuse disabled: LANGFUSE_PUBLIC_KEY is not configured.")
            _missing_key_warning_logged = True
        return False

    return True


def _get_client() -> Any | None:
    global _client, _client_init_attempted, _client_capabilities_logged

    if _client is not None:
        return _client
    if _client_init_attempted or not is_enabled():
        return None

    _client_init_attempted = True
    try:
        from langfuse import Langfuse

        _client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        if not _client_capabilities_logged:
            logger.info(
                "Langfuse client type: %s, has trace: %s, methods: %s",
                type(_client),
                hasattr(_client, "trace"),
                [m for m in dir(_client) if not m.startswith("_") and "trace" in m.lower()],
            )
            _client_capabilities_logged = True
        return _client
    except Exception as exc:
        logger.debug("Langfuse client initialization failed: %s", exc, exc_info=True)
        return None


def new_trace(name: str, **kwargs: Any) -> Any:
    client = _get_client()
    if client is None:
        return _NoOpTrace()

    try:
        trace = client.trace(
            name=name,
            input=kwargs.get("input"),
            user_id=kwargs.get("user_id"),
            session_id=kwargs.get("session_id"),
            metadata=kwargs.get("metadata"),
            tags=kwargs.get("tags"),
        )
        logger.info("Langfuse trace created via client.trace(): %s", type(trace).__name__)
        return trace
    except Exception as exc:
        logger.debug("Langfuse client.trace() failed: %s", exc, exc_info=True)
        return _NoOpTrace()


def get_current_trace() -> Any | None:
    return _current_trace.get()


@contextmanager
def use_trace(trace: Any | None) -> Iterator[None]:
    token = _current_trace.set(trace)
    try:
        yield
    finally:
        _current_trace.reset(token)


def flush() -> None:
    if _client is None:
        return

    try:
        _client.flush()
    except Exception as exc:
        logger.debug("Langfuse flush failed: %s", exc, exc_info=True)


def flush_on_shutdown() -> None:
    flush()
