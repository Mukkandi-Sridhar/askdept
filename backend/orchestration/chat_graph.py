from __future__ import annotations

import asyncio
import logging
from typing import Any

from backend.llm.brain import run_agent
from backend.orchestration.confirm import WRITE_TOOLS, WriteGuard

logger = logging.getLogger(__name__)


async def _tool_executor(
    tool_name: str,
    args: dict[str, Any],
    *,
    uid: str | None = None,
    role: str | None = None,
    reg_no: str | None = None,
    prefetched_documents: list[dict[str, Any]] | None = None,
) -> str:
    """Execute an agent-selected MCP tool with RBAC at the tool boundary."""
    from mcp.types import TextContent
    from backend.mcp.server import process_tool_call

    actor_role = (role or "student").lower()
    actor_uid = uid or "internal"
    tool_args = dict(args or {})

    if actor_role == "student":
        if tool_name == "get_student_profile":
            if not reg_no:
                return "Permission denied: your student profile is not linked."
            requested = str(tool_args.get("query", "")).strip().upper()
            if requested and requested != reg_no and any(ch.isdigit() for ch in requested):
                return "Permission denied: You can only access your own academic records."
            # Tool-layer ownership enforcement: student profile lookups are forced to self.
            tool_args["query"] = reg_no
        elif tool_name not in {"search_department_documents", "list_documents", "search_resumes"}:
            return "Permission denied for this tool."

    results = await process_tool_call(
        tool_name,
        tool_args,
        actor_uid=actor_uid,
        actor_role=actor_role,
        actor_reg_no=reg_no,
        prefetched_documents=prefetched_documents,
    )
    texts = [item.text for item in results if isinstance(item, TextContent)]
    return "\n".join(texts)


async def run_chat_graph(
    *,
    original_message: str,
    query: str,
    history: list[dict[str, str]] | None,
    uid: str | None,
    reg_no: str | None,
    role: str | None,
    profile: dict[str, Any] | None = None,
    session_id: str | None = None,
    event_queue=None,
    document_prefetch: asyncio.Task | None = None,
) -> dict[str, Any]:
    """document_prefetch: an already-running department-document search for this question,
    started in parallel with the first LLM call. If the agent then calls
    search_department_documents, it gets these results without waiting for a fresh search."""
    from backend.core.observability import new_trace

    actor_role = (role or "student").lower()
    if actor_role == "student" and not reg_no:
        return {
            "status": "error",
            "intent": "error",
            "answer": (
                "Your student registration number is not linked to your account. "
                "Please contact your department admin to set up your profile."
            ),
            "tool_used": None,
            "data": {},
            "answer_prompt": None,
            "error": "reg_no_not_linked",
        }

    try:
        trace = new_trace(
            name="chat-request",
            input=original_message,
            user_id=uid,
            session_id=session_id,
            metadata={"role": role, "reg_no": reg_no},
        )
    except Exception as exc:
        logger.debug("Langfuse trace creation failed in run_chat_graph: %s", exc, exc_info=True)
        trace = None

    try:
        prefetch_unused = document_prefetch is not None
        guard = WriteGuard(uid, session_id, original_message)

        async def execute(tool_name: str, args: dict[str, Any]) -> str:
            nonlocal prefetch_unused
            if tool_name in WRITE_TOOLS:
                confirmed_args, reply = await guard.check(tool_name, args, actor_role)
                if confirmed_args is None:
                    return reply
                args = confirmed_args
            prefetched = None
            if tool_name == "search_department_documents" and prefetch_unused:
                prefetch_unused = False  # only the first search reuses it; later searches run fresh
                try:
                    prefetched = await document_prefetch
                except Exception:
                    prefetched = None
            return await _tool_executor(
                tool_name, args, uid=uid, role=role, reg_no=reg_no, prefetched_documents=prefetched
            )

        result = await run_agent(
            query=original_message or query,
            role=role or "student",
            reg_no=reg_no,
            history=history,
            profile=profile,
            session_id=session_id,
            tool_executor=execute,
            event_queue=event_queue,
            trace=trace,
        )
        return {
            "status": "answered",
            "intent": "agent",
            "answer": result.get("answer", ""),
            "tool_used": result.get("tool_used"),
            "data": result.get("data", {}),
            "answer_prompt": None,
            "error": None,
            "trace_id": getattr(trace, "id", "") or "",
        }
    except Exception as exc:
        try:
            if trace is not None:
                trace.update(output=str(exc), metadata={"error": True})
        except Exception as trace_exc:
            logger.debug("Langfuse error trace update failed: %s", trace_exc, exc_info=True)
        try:
            from backend.core.observability import flush
            flush()
        except Exception as flush_exc:
            logger.debug("Langfuse flush failed after graph error: %s", flush_exc, exc_info=True)
        logger.error("Agent error: %s", exc, exc_info=True)
        return {
            "status": "error",
            "intent": "error",
            "answer": "Sorry, something went wrong while answering that. Please try again.",
            "tool_used": None,
            "data": {},
            "answer_prompt": None,
            "error": "agent_error",
            "trace_id": getattr(trace, "id", "") or "",
        }
