"""Chat endpoint.

Roles:
    student - view own academic data and department documents.
    faculty - access student records, analytics, documents, updates, and audit logs.

Production features:
    - Conversation memory stored by session.
    - Proactive student login alerts at the start of a session.
    - Autonomous tool agent; MCP tool execution enforces RBAC.
"""

import asyncio
import hashlib
import logging
import time
from typing import Any
import json

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from cachetools import TTLCache

from backend.auth.firebase_auth import dev_profile_from_auth_user, verify_firebase_token
from backend.core.config import settings
from backend.database.neo4j_client import db_client
from backend.orchestration import run_chat_graph
from backend.llm.intent import normalize_query
from backend.llm.responses import build_response
from backend.core.policy import is_supported_role, normalize_role

router = APIRouter()
logger = logging.getLogger(__name__)

# Short enough that a role change or an expired token takes effect within a few minutes.
_AUTH_CONTEXT_CACHE: TTLCache = TTLCache(maxsize=1024, ttl=300)
_RECENT_REQUESTS: TTLCache = TTLCache(maxsize=10_000, ttl=60)
MAX_MESSAGE_CHARS = 4000


def _over_rate_limit(uid: str) -> bool:
    now = time.monotonic()
    recent = [t for t in _RECENT_REQUESTS.get(uid, []) if now - t < 60]
    if len(recent) >= settings.chat_requests_per_minute:
        return True
    _RECENT_REQUESTS[uid] = [*recent, now]
    return False


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class ChatHistoryItem(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    stream: bool = True
    history: list[ChatHistoryItem] = Field(default_factory=list)

class FeedbackRequest(BaseModel):
    trace_id: str
    score: int = Field(ge=0, le=1)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _auth_cache_key(authorization: str | None) -> str | None:
    if not authorization:
        return None
    return hashlib.sha256(authorization.encode("utf-8")).hexdigest()

def _get_cached_auth_context(authorization: str | None) -> tuple[Any, dict[str, Any]] | None:
    key = _auth_cache_key(authorization)
    if not key:
        return None
    return _AUTH_CONTEXT_CACHE.get(key)

def _set_cached_auth_context(authorization: str | None, auth_user: Any, profile: dict[str, Any]) -> None:
    key = _auth_cache_key(authorization)
    if key:
        _AUTH_CONTEXT_CACHE[key] = (auth_user, dict(profile))

def _duration_ms(started_at: float) -> int:
    return int((time.perf_counter() - started_at) * 1000)

def _base_log(
    *,
    uid: str | None,
    reg_no: str | None,
    message: str,
    intent: str,
    tool_used: str | None,
    response: dict[str, Any],
) -> dict[str, Any]:
    return {
        "uid": uid,
        "reg_no": reg_no,
        "message": message,
        "intent": intent,
        "tool_used": tool_used,
        "status": response["status"],
        "duration_ms": response["duration_ms"],
        "error": response["error"],
    }

def _do_log(entry: dict[str, Any]) -> None:
    """Saves chat history to Firestore in sessions. Falls back to local JSONL on failure."""
    uid = entry.get("uid")
    session_id = entry.get("session_id")
    if not uid or not session_id:
        return

    try:
        db_client.save_chat_turn(
            uid=uid,
            session_id=session_id,
            message=entry.get("message"),
            answer=entry.get("answer"),
            intent=entry.get("intent"),
            tool_used=entry.get("tool_used")
        )
    except Exception as e:
        logger.warning("Firestore save failed: %s, writing to local fallback", e)
        try:
            settings.local_log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(settings.local_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, default=str) + "\n")
        except Exception as fe:
            logger.error("Local fallback also failed: %s", fe)

async def _async_log(entry: dict[str, Any]) -> None:
    try:
        await asyncio.to_thread(_do_log, entry)
    except Exception as exc:
        logger.debug("Async chat log failed: %s", exc, exc_info=True)

async def _safe_log(entry: dict[str, Any]) -> None:
    asyncio.create_task(_async_log(dict(entry)))

async def _finish(
    *,
    started_at: float,
    uid: str | None,
    reg_no: str | None,
    session_id: str | None,
    message: str,
    intent: str,
    status: str,
    answer: str,
    data: dict[str, Any] | None = None,
    tool_used: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    response = build_response(
        status=status,
        intent=intent,
        answer=answer,
        data=data,
        tool_used=tool_used,
        error=error,
        duration_ms=_duration_ms(started_at),
    )
    
    log_entry = _base_log(
        uid=uid,
        reg_no=reg_no,
        message=message,
        intent=intent,
        tool_used=tool_used,
        response=response,
    )
    log_entry["session_id"] = session_id
    log_entry["answer"] = answer
    await _safe_log(log_entry)
    
    return response

# ---------------------------------------------------------------------------
# Conversation memory helpers
# ---------------------------------------------------------------------------

async def _load_history(uid: str, session_id: str | None, client_history: list[dict[str, str]]) -> list[dict[str, str]]:
    """Loads history from Firestore if session_id is present, otherwise uses client history."""
    if not session_id:
        return client_history[-settings.chat_history_window:]
    
    try:
        db_history = await asyncio.to_thread(db_client.get_chat_session_history, uid, session_id)
        if db_history:
            # Map DB turns to role/content format
            formatted = []
            for turn in db_history:
                formatted.append({"role": "user", "content": turn.get("query", "")})
                formatted.append({"role": "assistant", "content": turn.get("answer", "")})
            return formatted[-settings.chat_history_window:]
    except Exception as e:
        logger.warning("Error loading session history: %s", e)
    
    return client_history[-settings.chat_history_window:]

# ---------------------------------------------------------------------------
# Session history endpoints
# ---------------------------------------------------------------------------

@router.get("/session-history")
async def get_sessions(authorization: str | None = Header(default=None)):
    try:
        auth_user = verify_firebase_token(authorization)
        sessions = await asyncio.to_thread(db_client.get_chat_sessions, auth_user.uid)
        return {"status": "answered", "data": sessions}
    except Exception as e:
        raise HTTPException(status_code=401, detail=str(e))

@router.get("/session-history/{session_id}")
async def get_session_history(session_id: str, authorization: str | None = Header(default=None)):
    try:
        auth_user = verify_firebase_token(authorization)
        history = await asyncio.to_thread(db_client.get_chat_session_history, auth_user.uid, session_id)
        return {"status": "answered", "data": history}
    except Exception as e:
        raise HTTPException(status_code=401, detail=str(e))


@router.post("/feedback")
async def submit_chat_feedback(
    request: FeedbackRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    try:
        verify_firebase_token(authorization)
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc))

    trace_id = request.trace_id
    score = request.score
    comment = "good" if score == 1 else "bad"

    try:
        from backend.core.observability import _get_client

        client = _get_client()
    except Exception as exc:
        logger.debug("Langfuse feedback client lookup failed: %s", exc, exc_info=True)
        client = None

    if client and trace_id:
        try:
            client.create_score(
                trace_id=trace_id,
                name="user-feedback",
                value=float(score),
                comment=comment,
            )
            logger.info(
                "Langfuse feedback score submitted: trace=%s score=%s",
                trace_id, score
            )
        except Exception as exc:
            logger.debug("Langfuse feedback score failed: %s", exc, exc_info=True)

    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Main chat endpoint
# ---------------------------------------------------------------------------

def _sse(event: dict[str, Any] | str) -> str:
    if isinstance(event, str):
        return f"data: {event}\n\n"
    return f"data: {json.dumps(event, ensure_ascii=True, default=str)}\n\n"

@router.post("/chat")
async def chat(
    request: ChatRequest,
    authorization: str | None = Header(default=None),
) -> Any:
    async def event_generator():
        started_at = time.perf_counter()
        intent = "unknown"
        uid: str | None = None
        reg_no: str | None = None
        role: str | None = None
        session_id = request.session_id
        current_tool: str | None = None
        original_message = request.message or ""
        query = normalize_query(original_message)
        client_history = [
            {"role": item.role.strip().lower(), "content": item.content.strip()[:MAX_MESSAGE_CHARS]}
            for item in request.history if item.content.strip()
        ]

        async def emit_answer(
            *,
            text: str,
            data: dict[str, Any] | None = None,
            status: str = "answered",
            error: str | None = None,
            tool_used: str | None = None,
            trace_id: str = "",
        ) -> dict[str, Any]:
            payload = await _finish(
                started_at=started_at,
                uid=uid,
                reg_no=reg_no,
                session_id=session_id,
                message=original_message,
                intent=intent,
                status=status,
                answer=text,
                data=data,
                tool_used=tool_used,
                error=error,
            )
            return {
                "type": "answer",
                "text": text,
                "data": data or {},
                "intent": intent,
                "tool_used": tool_used,
                "duration_ms": payload["duration_ms"],
                "status": status,
                "error": error,
                "trace_id": trace_id,
            }

        if not query:
            intent = "unclear_query"
            yield _sse(await emit_answer(text="Please enter a valid question.", status="needs_clarification"))
            yield _sse({"type": "done"})
            return

        if len(original_message) > MAX_MESSAGE_CHARS:
            yield _sse(await emit_answer(
                text=f"That message is too long. Please keep it under {MAX_MESSAGE_CHARS} characters.",
                status="needs_clarification", error="message_too_long",
            ))
            yield _sse({"type": "done"})
            return

        try:
            checking_step_started = False
            cached_context = _get_cached_auth_context(authorization)
            if cached_context:
                auth_user, profile = cached_context
                uid = auth_user.uid
            else:
                auth_user = verify_firebase_token(authorization)
                uid = auth_user.uid
                profile = dev_profile_from_auth_user(auth_user)
                if profile is None:
                    role_hint = str(auth_user.role_hint or "").strip().lower()
                    if role_hint == "student" and auth_user.reg_no_hint:
                        profile = {
                            "uid": auth_user.uid,
                            "role": "student",
                            "reg_no": auth_user.reg_no_hint,
                            "email": auth_user.email,
                        }
                        # Enrich with Neo4j name/academic data so the agent never
                        # calls get_student_profile just to greet or answer simple
                        # questions the profile already covers.
                        try:
                            neo4j_data = await asyncio.wait_for(
                                asyncio.to_thread(
                                    db_client.get_student_data, auth_user.reg_no_hint
                                ),
                                timeout=5.0,
                            )
                            if neo4j_data and isinstance(neo4j_data, dict):
                                profile.update({
                                    k: v for k, v in neo4j_data.items()
                                    if k not in {"uid", "role"} and v is not None
                                })
                        except Exception as e:
                            import traceback
                            logger.error(f"Enrichment failure: {e}")
                            traceback.print_exc()
                            pass  # enrichment failure is non-fatal
                    elif role_hint in {"faculty", "hod"} and auth_user.faculty_id_hint:
                        profile = {
                            "uid": auth_user.uid,
                            "role": role_hint,
                            "faculty_id": auth_user.faculty_id_hint,
                            "email": auth_user.email,
                        }
                    else:
                        checking_step_started = True
                        yield _sse({"type": "step", "status": "start", "label": "Checking your session"})
                        try:
                            profile = await asyncio.wait_for(
                                asyncio.to_thread(db_client.get_user_profile, auth_user),
                                timeout=settings.student_tool_timeout_seconds,
                            )
                        except asyncio.TimeoutError:
                            yield _sse({"type": "step", "status": "done", "label": "Checking your session", "detail": "profile lookup timed out"})
                            yield _sse(await emit_answer(text="Profile lookup timed out. Please try again.", status="error", error="profile_timeout"))
                            yield _sse({"type": "done"})
                            return

            if not profile:
                if checking_step_started:
                    yield _sse({"type": "step", "status": "done", "label": "Checking your session", "detail": "profile not found"})
                yield _sse(await emit_answer(text="Your user profile was not found. Please contact the department admin.", status="error", error="profile_not_found"))
                yield _sse({"type": "done"})
                return

            role = normalize_role(profile.get("role"))
            reg_no = str(profile.get("reg_no", "")).strip().upper()

            if not is_supported_role(role):
                if checking_step_started:
                    yield _sse({"type": "step", "status": "done", "label": "Checking your session", "detail": f"unsupported role: {role}"})
                yield _sse(await emit_answer(text="This role is not supported in the current version.", status="error", error="role_not_supported"))
                yield _sse({"type": "done"})
                return

            if role == "student" and not reg_no:
                if checking_step_started:
                    yield _sse({"type": "step", "status": "done", "label": "Checking your session", "detail": "student profile not linked"})
                yield _sse(await emit_answer(text="Your student profile is not linked. Please contact the department admin.", status="error", error="profile_not_linked"))
                yield _sse({"type": "done"})
                return

            # Student record enrichment is done during fast-path auth when claims include reg_no.

            if not cached_context:
                _set_cached_auth_context(authorization, auth_user, profile)
                if checking_step_started:
                    identity_detail = f"student {reg_no}" if role == "student" else f"{role} session ready"
                    yield _sse({"type": "step", "status": "done", "label": "Checking your session", "detail": identity_detail})

            if _over_rate_limit(uid):
                yield _sse(await emit_answer(
                    text="You're sending messages too quickly. Please wait a minute and try again.",
                    status="error", error="rate_limited",
                ))
                yield _sse({"type": "done"})
                return

            merged_history = await _load_history(uid, session_id, client_history)

            # Fire student self-alerts in the background so first-answer latency is not tied to alert generation.
            alert_task: asyncio.Task | None = None
            if not merged_history and role == "student" and len(query.strip()) > 10:
                try:
                    from backend.llm.alerts import generate_login_alert
                    alert_task = asyncio.create_task(
                        asyncio.to_thread(generate_login_alert, role, uid, reg_no, profile)
                    )
                except Exception as ae:
                    logger.warning("Alert generation failed: %s", ae)

            queue: asyncio.Queue = asyncio.Queue()

            async def run_graph_and_answer() -> None:
                nonlocal intent, current_tool
                try:
                    graph_result = await run_chat_graph(
                        original_message=original_message,
                        query=query,
                        history=merged_history,
                        uid=uid,
                        reg_no=reg_no,
                        role=role,
                        profile=profile,
                        session_id=session_id,
                        event_queue=queue,
                    )

                    intent = graph_result.get("intent", intent)
                    current_tool = graph_result.get("tool_used")

                    if graph_result.get("status") == "error":
                        await queue.put(await emit_answer(
                            text=graph_result.get("answer", "Error"),
                            status="error",
                            error=graph_result.get("error", "graph_error"),
                            data=graph_result.get("data"),
                            tool_used=current_tool,
                            trace_id=graph_result.get("trace_id", ""),
                        ))
                        return

                    await queue.put(await emit_answer(
                        text=graph_result.get("answer", ""),
                        data=graph_result.get("data"),
                        status=graph_result.get("status", "answered"),
                        tool_used=current_tool,
                        trace_id=graph_result.get("trace_id", ""),
                    ))
                except Exception as exc:
                    logger.error("Chat answer failed: %s", exc, exc_info=True)
                    await queue.put({"type": "error", "text": "Sorry, something went wrong. Please try again."})
                finally:
                    await queue.put(None)

            task = asyncio.create_task(run_graph_and_answer())
            try:
                while True:
                    event = await queue.get()
                    if event is None:
                        break
                    yield _sse(event)

                if alert_task is not None:
                    try:
                        alert_text = await asyncio.wait_for(
                            asyncio.shield(alert_task), timeout=0.1
                        )
                        if alert_text:
                            yield _sse({"type": "alert", "text": alert_text})
                    except (asyncio.TimeoutError, Exception):
                        pass

                yield _sse({"type": "done"})
            finally:
                if not task.done():
                    task.cancel()

        except Exception:
            import traceback
            logger.error("Chat error: %s", traceback.format_exc())
            yield _sse({"type": "error", "text": "Internal Server Error"})
            yield _sse({"type": "done"})

    if not request.stream:
        last_answer: dict[str, Any] | None = None
        last_error: dict[str, Any] | None = None
        async for sse_message in event_generator():
            if not sse_message.startswith("data: "):
                continue
            raw = sse_message[6:].strip()
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except Exception:
                continue
            if event.get("type") == "answer":
                last_answer = event
            elif event.get("type") == "error":
                last_error = event

        if last_answer is not None:
            return {
                "status": last_answer.get("status", "answered"),
                "intent": last_answer.get("intent", "agent"),
                "answer": last_answer.get("text", ""),
                "data": last_answer.get("data", {}),
                "tool_used": last_answer.get("tool_used"),
                "duration_ms": last_answer.get("duration_ms"),
                "error": last_answer.get("error"),
                "trace_id": last_answer.get("trace_id", ""),
            }
        return {
            "status": "error",
            "intent": "error",
            "answer": last_error.get("text", "No response generated.") if last_error else "No response generated.",
            "data": {},
            "tool_used": None,
            "duration_ms": None,
            "error": last_error.get("text", "no_answer") if last_error else "no_answer",
        }

    return StreamingResponse(event_generator(), media_type="text/event-stream")
